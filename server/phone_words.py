"""The words of scans, photos and PDFs in the phone app, read in the background so that a search finds the document. In
phone mode only; what's read is a guess, kept as ocr.py keeps it on a server (document_text) and never made a record.

One thread, one document at a time, each by the phone app's reader (ocr.read_handed through sandbox.run), and only while
nothing else is read or added: whatever else wants the reader has it at once (gives_way). What the reader says is checked
(_Partly, _ended): a file may have taken it over.

Whose turn it is (_next): one that hasn't had one, the newest first, then the one whose last turn is the longest ago, before the app was
last ended too: a page that takes longer than the app is ever open holds no other up.
- Cut off, by something else or by pause: no try is counted, and it goes on at the first page not read.
- What's read is written down in its document_text, sealed, as it's cut off, and while it's read every EACH pages or AFTER seconds: so
  an app that's ended goes on there too, whoever opens it for a minute at a time. It's of the file it was read from (_Partly.content),
  and of no other the document may have by then. No search looks in it until all is read.
- Its reader died: a try of the page it was at, and the next only after AGAIN seconds of the app being open, or SOON seconds after it's
  opened again. After ocr.TRIES that page is given up, counted as one that couldn't be read, and the next one's turn it is. After
  GIVEN_UP such pages, or where the reader never got as far as opening it, the document is done with, whatever else it has: its words are those there are, and with none it's marked failed.
  Where it's the whole app that ended, all that's known is what was written down. The next time each page is, so one that ends
  the app is tried once more at most.
- Each time one died, the reader is given an empty page of the app's own (_own) before anything else is read. Where it dies of that too,
  it's the phone, not the document, and no try is counted: nothing is read until the thread is woken, or for ocr.TICK. So too where
  no reader starts. Where it reads that, the try counts, whatever else waits and however that ends: so the tries of each come to an end.
- Its file can't be opened or copied for now, or there's nothing here to read a picture with: passed over until then, and no try.

- The database can't be written (a full phone, or it's busy for too long): no try, and what was read is saved once it can be.

  start(), stop()     with the engine
  pause(), go_on()    as the app leaves the screen, and is back
  said(db, pid)       how many of a profile's documents wait for it, in words
  forget(docs, pid)   the pages in memory of these documents, of a profile, or all of them
"""
import functools, hashlib, json, logging, os, sqlite3, struct, threading, time, zlib

from . import crypto, db as dbm, handed, ocr, phone_backup, sandbox, steady

ENDS = 60                        # seconds past a document's own: the reader stops between two pages, this ends one that doesn't
ANSWER_MOST = 2 * 1024 ** 2      # bytes: ocr.MAX_CHARS characters, whatever they are, and what's around them
PAGES_MOST = 100_000
SECONDS = 900                    # one document's reading, over all the times it's read on (a server's: ocr.MAX_SECONDS): it gives way to all else
AGAIN = 600                      # seconds of the app being open before a document whose reader died is tried again
SOON = 20                        # ... and after it's opened again: whoever opens it a minute at a time has it read too, and first has these
UNREAD = "unread:"               # document_text's why, of one that was read but for so many pages
EACH, AFTER, HOLD = 5, 10, 1     # pages, seconds: what's read is written down so often; and the seconds that waits for another's write
OWN = 1240, 1754                 # the page the reader is tried with, wide and high: A4 at 150 dots an inch
GIVEN_UP = 3                     # pages given up before a document is
KEPT_MOST = 25                   # documents read in part that are kept in memory; of one more, it is as it's written down
WHYS = ("unreadable", "too_big", "time", "encrypted", "nopypdf")
MANY = ("pdf", "tif", "tiff")   # those that can have more pages than one
MISSING = {"state": "failed", "why": "missing"}
log = logging.getLogger("sanguity.words")


class _Open:
    """How long the app has been open: the seconds since start, without those it was paused."""
    def __init__(self):
        self.before, self.since = 0.0, time.monotonic()

    def __call__(self):
        return self.before + (time.monotonic() - self.since if self.since is not None else 0)

    def pause(self):
        self.before, self.since = self(), None

    def go_on(self):
        if self.since is None:
            self.since = time.monotonic()


_thread, _ending = None, threading.Event()   # (_ending: that thread's own)
_paused, _open = threading.Event(), _Open()
_lock = threading.Lock()   # held to read or change the rest, but for _turns and _round, the thread's own
_partly = {}               # {document: its _Partly}, of those cut off
_reads = None              # the _Partly being read
_later = {}                # {document: when it may be tried again, by _open}, of those whose reader died
_aside = {}                # {document: the _round it was passed over in}
_no_eyes = None            # the _round it was found in that no picture can be read here
_stuck = False             # nothing can be read for now
_turns = {}                # {document: which turn of all was its last}
_round = 0                 # another each time the thread is woken
_owed = {}                 # {document: its _Partly}, of those that are still to be written down as they are, no try begun
_unsure = None             # (its _Partly, its type, the languages, why) of the one whose reader died, until it's known whether that's the phone


def start():
    global _thread, _ending, _open
    stop()
    _ending, _open = threading.Event(), _Open()
    _paused.clear()
    _thread = threading.Thread(target=_loop, args=(_ending,), name="sanguity-words", daemon=True)
    _thread.start()


def stop(timeout=5):
    global _thread, _stuck, _no_eyes, _unsure
    _ending.set()
    sandbox.give_way()
    ocr.wake()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None
    forget()
    with _lock:
        _later.clear()
        _aside.clear()
        _stuck, _no_eyes = False, None
        _owed.clear()
        _unsure = None
    _turns.clear()


def pause():
    """Nothing is read from here on; what's being read ends at once."""
    with _lock:
        _paused.set()
        _open.pause()
    sandbox.give_way()
    steady.all()


def go_on():
    with _lock:
        if _paused.is_set():
            _open.go_on()
            for doc in _later:
                _later[doc] = min(_later[doc], _open() + SOON)
        _paused.clear()
    ocr.wake()


def forget(docs=None, pid=None):
    """The pages kept in memory go, and what's being read isn't read on: of these documents, or of a profile, or of all."""
    every = docs is None and pid is None

    def its(p):
        return every or p.pid == pid or p.doc in (docs or ())
    with _lock:
        for p in [p for p in _partly.values() if its(p)]:
            del _partly[p.doc]
            p.forget()
        for p in (*(_unsure or ())[:1], *_owed.values()):
            if its(p):
                p.forget()
        cut = _reads is not None and its(_reads)
        if cut:
            _reads.forget()
    if cut:
        sandbox.give_way()


def said(db, pid):
    """Those it can read now: not one passed over, or whose reader died lately."""
    if _thread is None or _paused.is_set() or _stuck or sandbox.reader is None:
        return None
    waiting = _waiting(db, pid)
    with _lock:
        n = sum(_reads is not None and r["id"] == _reads.doc or not (r["id"] in _aside or _too_soon(r) or _no_eyes is not None and r["ext"] != "pdf") for r in waiting)
    return f"Reading the words in {n:,} document{'' if n == 1 else 's'}" if n else None


def unread(why):
    """How many pages of a document that was read couldn't be, by its document_text's why."""
    n = str(why or "").removeprefix(UNREAD)
    return int(n) if n != why and n.isdecimal() else 0


# ---------------------------------------------------------------- the thread

def _loop(ending):
    global _round

    def may():
        return not ending.is_set() and not _paused.is_set()
    while not ending.is_set():
        wait = ocr.TICK
        if sandbox.quiet(may):
            try:
                db = dbm.connect()
                try:
                    wait = _turn(db, may)
                finally:
                    db.close()
            except Exception as e:   # weakened: said in the log by its kind, and tried again later
                log.error("reading documents' words failed: %s", type(e).__name__)
        if wait:   # (woken by a document added, go_on and stop)
            ocr._wake.wait(wait)
            ocr._wake.clear()
            _round += 1


def _waiting(db, pid=None):
    """The documents whose words are still to be read, the newest first."""
    return db.execute(f"""SELECT d.id, d.profile_id, d.ext, t.tries, t.at FROM documents d LEFT JOIN document_text t ON t.doc_id = d.id
                          WHERE d.ext IN ({ocr._TYPES_SQL}) AND (t.doc_id IS NULL OR t.state = 'reading')
                          AND (? IS NULL OR d.profile_id = ?) ORDER BY d.rowid DESC""", (*ocr.TYPES, pid, pid)).fetchall()


def _too_soon(r):
    """Whether its reader died lately: with a try counted that nobody here knows of, before this start."""
    return _open() < _again_at(r)


def _again_at(r):
    return _later.get(r["id"], SOON if r["tries"] else 0)


def _next(waiting):
    with _lock:
        for doc in [d for d in _partly if d not in {r["id"] for r in waiting}]:
            del _partly[doc]
        can = [r for r in waiting if _aside.get(r["id"]) != _round and not _too_soon(r) and (r["ext"] == "pdf" or _no_eyes != _round)]
    return min(can, key=lambda r: (_turns.get(r["id"], 0), r["at"] or 0), default=None)   # (the first of those with the least: the newest)


def _turn(db, may):
    """The next document read, or read on. How long to wait before another is, unless woken: 0 for not at all."""
    global _reads, _stuck, _no_eyes, _unsure
    if sandbox.reader is None:
        return ocr.TICK
    if _owed:
        _settle(db)
    if _unsure:
        return _judged(db, may)
    waiting = _waiting(db)
    r = _next(waiting)
    if r is None:
        with _lock:   # until the first whose reader died may be tried again
            soon = [_again_at(r) - _open() for r in waiting if _too_soon(r)]
        return max(1, min(ocr.TICK, *soon)) if soon else ocr.TICK
    doc, codes = r["id"], ocr.in_use()
    _turns[doc] = max(_turns.values(), default=0) + 1
    with _lock:
        its = _reads = _partly.pop(doc, None) or _Partly(doc, r["profile_id"], r["tries"] or 0)
    begun = []

    def begin():
        if not _begin(db, its):
            raise sandbox.GaveWay()   # it went meanwhile
        begun.append(True)

    def back():
        if begun:
            _take_back(db, its)
        _keep(its)
    try:
        if its.last is None:
            its.last = _asked(db, r["ext"], codes, its, may, begin)
        else:   # read to its end, and not saved yet
            begin()
        got = its.done_with("error") if its.last is None else its.answer()   # (None: the app ended with its last page once too often)
        ocr.keep(db, doc, got, codes)
    except sandbox.GaveWay:
        back()
        return 0
    except _PassedOver as e:
        its.last = None
        back()
        log.info("a document's words aren't read for now: %s", e.why)
        with _lock:
            _aside[doc] = _round
            if e.no_eyes and r["ext"] != "pdf":
                _no_eyes = _round
        return 0
    except (sandbox.NoReader, sqlite3.Error) as e:
        log.warning("no words are read for now: %s", type(e).__name__)
        back()
        _stuck = True
        return ocr.TICK
    except (ValueError, sandbox.Crashed) as e:   # (sandbox.Refused, Late too) it died, or said what it never would of an honest file
        log.warning("a document's words couldn't be read: %s", type(e).__name__)
        its.last = None
        _keep(its)
        with _lock:
            _later[doc] = _open() + AGAIN
            _unsure = its, r["ext"], codes, "time" if isinstance(e, sandbox.Late) else "error"
        return 0
    finally:
        with _lock:
            _reads = None
    _stuck = False
    with _lock:
        _aside.pop(doc, None)
        _later.pop(doc, None)
    _turns.pop(doc, None)
    return 0


def _keep(its):
    with _lock:
        if (its.opened or its.last) and not its.gone and len(_partly) < KEPT_MOST:   # (never one out for another: each would start again for ever)
            _partly[its.doc] = its


def _turn_noted(db, its):
    """Its turn begins, before its file is copied: False when it went meanwhile. at: later than any other's that waits, whatever the clock
    says, as at the next opening that tells whose turn it is."""
    try:
        db.execute("""INSERT INTO document_text(doc_id, state, tries, at) VALUES(?, 'reading', ?,
                      MAX(?, (SELECT IFNULL(MAX(at), 0) + 1 FROM document_text WHERE state='reading'))) ON CONFLICT(doc_id) DO UPDATE SET at=excluded.at""",
                   (its.doc, its.tries, dbm.now()))
    except sqlite3.IntegrityError:
        return False
    return True


def _begin(db, its):
    """A reading begins, and is counted: False when its document went meanwhile."""
    if not db.execute("UPDATE document_text SET state='reading', tries=?, body=? WHERE doc_id=?", (its.tries + 1, its.sealed(), its.doc)).rowcount:
        return False
    its.noted()
    return True


def _note(db, its, now=False):
    """What's read of it so far, written down now and then while it's read (EACH, AFTER), each page of one that ended before without a
    word, or now. Not waited for long: else at the next page."""
    n = len(its.texts)
    if not (now or its.careful or n - its.at >= EACH or time.monotonic() - its.when >= AFTER) or its.of == n:
        return
    try:
        db.execute(f"PRAGMA busy_timeout={HOLD * 1000}")
        try:
            db.execute("UPDATE document_text SET tries=?, body=? WHERE doc_id=? AND state='reading'", (its.tries + 1, its.sealed(), its.doc))
            its.noted()
        finally:
            db.execute(f"PRAGMA busy_timeout={int(dbm.PHONE_WAIT * 1000)}")
    except sqlite3.Error as e:
        log.info("what's read of a document isn't written down yet: %s", type(e).__name__)


def _take_back(db, *those):
    """These documents as they are, and no reading of them begun. At once, or as the next round begins where the database can't be
    written now."""
    with _lock:
        _owed.update((its.doc, its) for its in those)
    try:
        _settle(db)
    except sqlite3.Error as e:
        log.warning("a try couldn't be taken back yet: %s", type(e).__name__)


def _settle(db):
    with dbm.transaction(db):
        for doc, its in list(_owed.items()):
            only = " AND state='reading'" if its.gone else ""   # (what's there of one that went may be another's)
            db.execute(f"""UPDATE document_text SET state='reading', tries=?, source=NULL, why=NULL, pages=NULL, read=NULL, capped=NULL,
                           body=? WHERE doc_id=?{only}""", (its.tries, its.sealed(), doc))   # (its row stays, though nothing's read: it had a turn)
    with _lock:
        _owed.clear()


def _judged(db, may):
    """Whether the document whose reader died has one try less for it, or it was the phone. As _turn: how long to wait."""
    global _unsure, _stuck
    try:
        well = _reads_its_own(may)
    except sandbox.GaveWay:   # asked again before anything else is read
        return 0
    try:
        if well:
            _stuck = _counted(db, *_unsure)
        else:
            _take_back(db, _unsure[0])
            _stuck = True
    finally:
        with _lock:
            _unsure = None
    return ocr.TICK if _stuck else 0


def _counted(db, its, ext, codes, why):
    """One try less for the page it's at, or the page given up after the last, and the document with it where there's no other to read. Whether
    that can't be saved for now."""
    its.tries += 1
    full = False
    if its.tries >= ocr.TRIES and not its.gone:
        its.give_up(ext)
        if its.over(ext):
            try:
                ocr.keep(db, its.doc, its.done_with(why), codes)
                return False
            except sqlite3.Error:
                full = True
        with _lock:   # another page, or only to be saved: its turn needn't wait
            _later.pop(its.doc, None)
    _take_back(db, its)
    return full


def _reads_its_own(may):
    """Whether the reader gets through the app's own page, whatever it makes of it."""
    try:
        with sandbox.nameless() as (f, fd):
            size = f.write(_own())
            f.close()
            _ended(sandbox.run("server.ocr:read_handed", handed.Handed(fd, 0, size, "document.png"), "png", ocr.in_use(), seconds=ocr.WORDS_SECONDS + ENDS,
                               most=ANSWER_MOST, gives_way=may))
        return True
    except sandbox.GaveWay:
        raise
    except (OSError, ValueError, sandbox.Crashed) as e:   # (sandbox.NoReader, Refused, Late too; and no room for it)
        log.warning("no words are read for now: %s", type(e).__name__)
        return False


@functools.cache
def _own():
    """An empty page as a PNG, as large as a scanned one: what's too much for the phone with that isn't a document's doing."""
    def part(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    wide, high = OWN
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 0, 0, 0, 0))
            + part(b"IDAT", zlib.compress((b"\0" + b"\xff" * wide) * high)) + part(b"IEND", b""))


# ---------------------------------------------------------------- one document

class _PassedOver(Exception):
    """Why a document isn't read for now, by no fault of its own; no_eyes: nothing here reads pictures."""
    def __init__(self, said, no_eyes=False):
        super().__init__(said)
        self.why, self.no_eyes = said, no_eyes   # why: this module's own words, or an error's type: nothing of the document


class _Partly:
    """What's read of a document so far."""
    def __init__(self, doc, pid, tries=0):
        self.doc, self.pid, self.gone = doc, pid, False
        self.tries = tries   # those of the page it's at that ended badly
        self.careful = False   # each page is written down, as it isn't known at which it ended
        self.at, self.when = 0, time.monotonic()   # so many pages are written down, since then
        self.last = None   # _ended's of a whole reading
        self._empty()

    def _empty(self):
        self.content = None   # what the file it's read from held (_copied)
        self.texts, self.seen, self.unread, self.dead, self.spent, self.began = [], False, 0, 0, 0.0, None   # (dead: of the unread, those given up)
        self.of, self.opened, self.told = None, False, False   # how many pages it has; whether the reader got as far as that ever, and whether it's been said this time, or can't be any more

    def forget(self):
        self.gone = True
        self.texts.clear()

    def of_file(self, db, content):
        """Goes on with what there is of a file that holds this, here or written down, else begins anew."""
        if not self.opened:
            r = db.execute("SELECT body FROM document_text WHERE doc_id=? AND state='reading'", (self.doc,)).fetchone()
            self._opened(r and r["body"])
        if self.content != content:
            if self.content is not None:   # another file: none of its tries are this one's
                self.tries, self.last = 0, None
            self._empty()
            self.content = content
        self.careful = self.tries > 0

    def _opened(self, body):
        """sealed()'s, or nothing where it can't be read."""
        try:
            got = json.loads(crypto.dec(body)) if body else None
            if got is None:
                return
            texts = got["texts"]
            if not (isinstance(texts, list) and len(texts) <= ocr.MAX_PAGES and all(isinstance(t, str) for t in texts) and sum(map(len, texts)) <= ocr.MAX_CHARS):
                return
            opened = got["opened"] is True
            of, seen, unread, dead, spent = got["of"], bool(got["seen"]), int(got["unread"]), int(got["dead"]), float(got["spent"])
            if not _pages(of):
                return
            self.opened = opened
            self.content, self.texts, self.of, self.seen, self.unread, self.dead, self.spent = str(got["content"]), texts, of, seen, unread, dead, max(0.0, spent)
        except (crypto.KeyError_, ValueError, TypeError, KeyError, AttributeError):
            pass

    def sealed(self):
        """What's read of it, as it's written down; None for nothing."""
        with _lock:
            return crypto.enc(json.dumps({k: getattr(self, k) for k in ("content", "texts", "opened", "of", "seen", "unread", "dead", "spent")})) \
                if (self.texts or self.opened) and not self.gone else None

    def noted(self):
        self.at, self.when = len(self.texts), time.monotonic()

    def give_up(self, ext):
        """The page it's at is one that can't be read (or it ended after its last: then none is)."""
        self.tries = 0
        if not self.texts or ext in MANY and (self.of is None or len(self.texts) < self.of):
            self.texts.append("")
            self.unread, self.dead = self.unread + 1, self.dead + 1

    def over(self, ext):
        """Whether there's no other page to go on with, or it's given up. One that never was opened has none that's known."""
        n = len(self.texts)
        return ext not in MANY or not self.opened or self.of is not None and n >= self.of or n >= ocr.MAX_PAGES or self.dead >= GIVEN_UP

    def done_with(self, why):
        """ocr.read's answer, of the pages there are, some given up; failed for this where there's no word on them."""
        got = self._told({"texts": self.texts, "ocr": self.seen, "pages": self.of, "read": len(self.texts)})
        return got if got["state"] == "found" or self.unread < len(self.texts) and len(self.texts) == self.of else {"state": "failed", "why": why}

    def page(self, got):
        """The reader's word on the next page, or on how many there are, before the first; or ValueError for anything ocr.read_handed
        wouldn't send. Whether it's known only now that it can be opened."""
        global _no_eyes, _stuck
        if self.gone:
            raise sandbox.GaveWay()
        if isinstance(got, dict) and set(got) == {"of"}:
            of, news = got["of"], not self.opened
            if self.told or not _pages(of) or of is not None and of < len(self.texts):
                raise ValueError("not a number of pages")
            with _lock:
                self.of, self.opened, self.told = of, True, True
            return news
        text = got.get("text") if isinstance(got, dict) and set(got) == {"page", "of", "text", "seen", "whole"} else None
        if not (isinstance(text, str) and len(text) <= self.left() and text == ocr._plain(text) and isinstance(got["seen"], bool) and isinstance(got["whole"], bool)
                and type(got["page"]) is int and got["page"] == len(self.texts) < ocr.MAX_PAGES and _pages(got["of"])
                and (got["of"] is None or got["of"] > got["page"])):
            raise ValueError("not a page")
        now = time.monotonic()
        with _lock:
            if self.gone:
                raise sandbox.GaveWay()
            self.texts.append(text)
            self.of, self.opened, self.told = got["of"], True, True
            self.seen = self.seen or got["seen"]
            self.unread += not got["whole"]
            self.spent, self.began = self.spent + now - self.began, now
            self.tries = 0
            if got["seen"]:   # so pictures can be read here
                _no_eyes, _stuck = None, False
        return False

    def left(self):
        return ocr.MAX_CHARS - sum(map(len, self.texts))

    def _told(self, got):
        return {**ocr._told(got), **({"why": f"{UNREAD}{self.unread}"} if self.unread else {})}

    def answer(self):
        """ocr.read's answer, of the pages and the reader's last word."""
        last = self.last
        if last["state"] == "off":
            raise _PassedOver("nothing to read pictures with", no_eyes=True)
        if last["state"] == "failed":
            return last
        with _lock:
            texts, gone = [*self.texts], self.gone
        if gone:
            raise sandbox.GaveWay()
        n = len(texts)
        if last["pages"] is not None and n > last["pages"]:
            raise ValueError("more pages than there are")
        return self._told({"texts": texts, "ocr": self.seen, "pages": last["pages"], "capped": last["capped"],
                          "read": None if last["pages"] is None and n < 2 else n})


def _asked(db, ext, codes, its, may, begin):
    """The reader's last word on a document, its pages with its; None for one whose last page is given up. begin is called once there's its
    file to read."""
    row = db.execute("SELECT profile_id, path FROM documents WHERE id=?", (its.doc,)).fetchone()
    if row is None or not _turn_noted(db, its):
        raise sandbox.GaveWay()
    try:
        with sandbox.nameless() as (f, fd):
            size, content = _copied(db, row["profile_id"], row["path"], f, may)
            if content:
                its.of_file(db, content)
                if ended := its.tries >= ocr.TRIES:   # the app did with it, each time
                    its.give_up(ext)
                if (ended or its.dead) and its.over(ext):   # (dead: given up before, and not saved then)
                    return None
            begin()
            if isinstance(size, dict):
                return size

            def heard(got):
                _note(db, its, its.page(got))
            seconds, its.began = max(0, SECONDS - its.spent), time.monotonic()
            its.told = False
            return _ended(sandbox.run("server.ocr:read_handed", handed.Handed(fd, 0, size, f"document.{ext}"), ext, codes, len(its.texts),
                                      seconds, its.left(), on_message=heard, seconds=seconds + ENDS, most=ANSWER_MOST, gives_way=may))
    except OSError as e:   # no room for the copy, too many files open, a file that can't be read now: not the document's fault
        raise _PassedOver("the phone is full" if phone_backup._is_full(e) else type(e).__name__) from None


def _copied(db, pid, path, f, may):
    """A document's file copied to f, which is closed: its size and the hash of what it holds, or ocr.read's
    answer for one there's nothing to read of, and None."""
    from . import profiles
    try:
        path = profiles.document_path(db, pid, path)
    except (crypto.KeyError_, ValueError):
        return MISSING, None
    try:
        os.stat(path)   # (plain_size doesn't say why it can't)
        if (crypto.plain_size(path) or 0) > ocr.MAX_BYTES:
            return {"state": "failed", "why": "too_big"}, None
        size, content = 0, hashlib.sha256()
        for piece in crypto.iter_file(path):
            if not may():
                raise sandbox.GaveWay()
            size += f.write(piece)
            content.update(piece)
    except (crypto.KeyError_, FileNotFoundError):   # it doesn't decrypt, or isn't there
        return MISSING, None
    f.close()
    return size, content.hexdigest()


def _pages(n):
    return n is None or type(n) is int and 0 <= n <= PAGES_MOST


def _ended(got):
    """The reader's last word, or ValueError for anything ocr.read_handed wouldn't end with."""
    def among(value, those):
        return isinstance(value, str) and value in those
    if got in ({"state": "off"}, {"state": "failed", "why": "missing"}):
        return got
    if isinstance(got, dict) and (set(got) == {"state", "why"} and among(got["state"], ("failed",)) and among(got["why"], WHYS) or
                                  set(got) == {"state", "pages", "capped"} and among(got["state"], ("read",))
                                  and (got["capped"] is None or among(got["capped"], ("pages", "time")))
                                  and _pages(got["pages"])):
        return got
    raise ValueError("not an answer")
