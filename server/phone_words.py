"""The words of scans, photos and PDFs in the phone app, read in the background so that a search finds the document. In
phone mode only; what's read is a guess, kept as ocr.py keeps it on a server (document_text) and never made a record.

One thread, one document at a time, each by the phone app's reader (ocr.read_handed through sandbox.run), and only while
nothing else is read or added: whatever else wants the reader has it at once (gives_way). What the reader says is checked
(_Partly, _ended): a file may have taken it over.

Whose turn it is (_next): one that hasn't had one, the newest first, then the one whose last turn is the longest ago.
- Cut off, by something else or by pause: no try is counted. Its pages so far are kept in memory (_Partly), and it goes on
  from there. They go with the document or its profile, at a restore and at a stop (forget).
- Its reader died: a try, and the next only after AGAIN seconds of the app being open. After ocr.TRIES it's marked failed.
- Two different ones died, with no picture read in between: that's the phone, not them, and counts for neither. Nothing is read
  until the thread is woken, or for ocr.TICK. So too where no reader starts.
- Its file can't be opened or copied for now, or there's nothing here to read a picture with: passed over until then, and no try.

  start(), stop()     with the engine
  pause(), go_on()    as the app leaves the screen, and is back
  said(db, pid)       how many of a profile's documents wait for it, in words
  forget(docs, pid)   the pages in memory of these documents, of a profile, or all of them
"""
import logging, os, threading, time

from . import crypto, db as dbm, handed, ocr, phone_backup, sandbox

ENDS = 60                        # seconds past a document's own: the reader stops between two pages, this ends one that doesn't
ANSWER_MOST = 2 * 1024 ** 2      # bytes: ocr.MAX_CHARS characters, whatever they are, and what's around them
PAGES_MOST = 100_000
AGAIN = 600                      # seconds of the app being open before a document whose reader died is tried again
KEPT_MOST = 25                   # documents read in part that are kept in memory; one more starts at its first page again
WHYS = ("unreadable", "too_big", "time", "encrypted", "nopypdf")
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
_lock = threading.Lock()   # held to read or change the rest, but for _turns, _round and _died, the thread's own
_partly = {}               # {document: its _Partly}, of those cut off
_reads = None              # the _Partly being read
_later = {}                # {document: when it may be tried again, by _open}, of those whose reader died
_aside = {}                # {document: the _round it was passed over in}
_no_eyes = None            # the _round it was found in that no picture can be read here
_stuck = False             # nothing can be read for now
_turns = {}                # {document: which turn of all was its last}
_round = 0                 # another each time the thread is woken
_died = None               # (document, its tries before) of the last whose reader died, with no picture read since


def start():
    global _thread, _ending, _open
    stop()
    _ending, _open = threading.Event(), _Open()
    _paused.clear()
    _thread = threading.Thread(target=_loop, args=(_ending,), name="sanguity-words", daemon=True)
    _thread.start()


def stop(timeout=5):
    global _thread, _stuck, _no_eyes, _died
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
    _turns.clear()
    _died = None


def pause():
    """Nothing is read from here on; what's being read ends at once."""
    with _lock:
        _paused.set()
        _open.pause()
    sandbox.give_way()


def go_on():
    with _lock:
        _open.go_on()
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
        cut = _reads is not None and its(_reads)
        if cut:
            _reads.gone = True
            _reads.texts.clear()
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
    return db.execute(f"""SELECT d.id, d.profile_id, d.ext, t.tries FROM documents d LEFT JOIN document_text t ON t.doc_id = d.id
                          WHERE d.ext IN ({ocr._TYPES_SQL}) AND (t.doc_id IS NULL OR (t.state = 'reading' AND t.tries < ?))
                          AND (? IS NULL OR d.profile_id = ?) ORDER BY d.rowid DESC""", (*ocr.TYPES, ocr.TRIES, pid, pid)).fetchall()


def _too_soon(r):
    """Whether its reader died less than AGAIN ago: with a try counted that nobody here knows of, before this start."""
    return _open() < _later.get(r["id"], AGAIN if r["tries"] else 0)


def _next(waiting):
    with _lock:
        for doc in [d for d in _partly if d not in {r["id"] for r in waiting}]:
            del _partly[doc]
        can = [r for r in waiting if _aside.get(r["id"]) != _round and not _too_soon(r) and (r["ext"] == "pdf" or _no_eyes != _round)]
    return min(can, key=lambda r: _turns.get(r["id"], 0), default=None)   # (the first of those with the least: the newest)


def _turn(db, may):
    """The next document read, or read on. How long to wait before another is, unless woken: 0 for not at all."""
    global _reads, _stuck, _no_eyes, _died
    if sandbox.reader is None:
        return ocr.TICK
    waiting = _waiting(db)
    r = _next(waiting)
    if r is None:
        with _lock:   # until the first whose reader died may be tried again
            soon = [_later.get(r["id"], AGAIN) - _open() for r in waiting if _too_soon(r)]
        return max(1, min(ocr.TICK, *soon)) if soon else ocr.TICK
    doc, codes = r["id"], ocr.in_use()
    _turns[doc] = max(_turns.values(), default=0) + 1
    with _lock:
        its = _reads = _partly.pop(doc, None) or _Partly(doc, r["profile_id"])
    begun = []

    def begin():
        if not ocr.begin(db, doc):
            raise sandbox.GaveWay()   # it went meanwhile
        begun.append(True)

    def back():
        """As if it hadn't been begun."""
        if begun:
            with dbm.transaction(db):
                db.execute("DELETE FROM document_text WHERE doc_id=? AND state='reading' AND tries < 2", (doc,))
                db.execute("UPDATE document_text SET tries=tries-1 WHERE doc_id=? AND state='reading'", (doc,))
    try:
        got = its.answer(_asked(db, doc, r["ext"], codes, its, may, begin))
    except sandbox.GaveWay:
        back()
        _keep(its)
        return 0
    except _PassedOver as e:
        back()
        _keep(its)
        log.info("a document's words aren't read for now: %s", e)
        with _lock:
            _aside[doc] = _round
            if e.no_eyes and r["ext"] != "pdf":
                _no_eyes = _round
        return 0
    except sandbox.NoReader:
        back()
        _keep(its)
        _stuck = True
        return ocr.TICK
    except (ValueError, sandbox.Crashed) as e:   # (sandbox.Refused, Late too) it died, or said what it never would of an honest file
        log.warning("a document's words couldn't be read: %s", type(e).__name__)
        _keep(its)
        return _its_reader_died(db, doc, codes, "time" if isinstance(e, sandbox.Late) else "error")
    finally:
        with _lock:
            _reads = None
    _stuck = False
    if _died and _died[0] == doc:
        _died = None
    with _lock:
        _aside.pop(doc, None)
        _later.pop(doc, None)
    _turns.pop(doc, None)
    ocr.keep(db, doc, got, codes)
    return 0


def _keep(its):
    with _lock:
        if its.texts and not its.gone and len(_partly) < KEPT_MOST:   # (never one out for another: each would start again for ever)
            _partly[its.doc] = its


def _its_reader_died(db, doc, codes, why):
    global _died, _stuck
    r = db.execute("SELECT tries FROM document_text WHERE doc_id=?", (doc,)).fetchone()
    tries = r["tries"] if r else 0
    with _lock:
        _later[doc] = _open() + AGAIN
    was, _died = _died, (doc, tries - 1)
    if was and was[0] != doc:
        for one, before in (was, _died):
            db.execute("UPDATE document_text SET state='reading', why=NULL, tries=? WHERE doc_id=?", (max(0, before), one))
        _stuck = True
        return ocr.TICK
    if tries >= ocr.TRIES:
        ocr.keep(db, doc, {"state": "failed", "why": why}, codes)
    return 0


# ---------------------------------------------------------------- one document

class _PassedOver(Exception):
    """Why a document isn't read for now, by no fault of its own; no_eyes: nothing here reads pictures."""
    def __init__(self, said, no_eyes=False):
        super().__init__(said)
        self.no_eyes = no_eyes


class _Partly:
    """What's read of a document so far."""
    def __init__(self, doc, pid):
        self.doc, self.pid, self.gone = doc, pid, False
        self.texts, self.seen, self.spent, self.began = [], False, 0.0, None

    def page(self, got):
        """The reader's word on the next page, or ValueError for anything ocr.read_handed wouldn't send."""
        global _died, _no_eyes, _stuck
        if self.gone:
            raise sandbox.GaveWay()
        text = got.get("text") if isinstance(got, dict) and set(got) == {"page", "text", "seen"} else None
        if not (isinstance(text, str) and len(text) <= self.left() and text == ocr._plain(text) and isinstance(got["seen"], bool)
                and type(got["page"]) is int and got["page"] == len(self.texts) < ocr.MAX_PAGES):
            raise ValueError("not a page")
        now = time.monotonic()
        with _lock:
            if self.gone:
                raise sandbox.GaveWay()
            self.texts.append(text)
            self.seen = self.seen or got["seen"]
            self.spent, self.began = self.spent + now - self.began, now
            if got["seen"]:   # so pictures can be read here
                _died = _no_eyes = None
                _stuck = False

    def left(self):
        return ocr.MAX_CHARS - sum(map(len, self.texts))

    def answer(self, last):
        """ocr.read's answer, of the pages and the reader's last word (_ended)."""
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
        return ocr._told({"texts": texts, "ocr": self.seen, "pages": last["pages"], "capped": last["capped"],
                          "read": None if last["pages"] is None and n < 2 else n})


def _asked(db, doc, ext, codes, its, may, begin):
    """The reader's last word on a document, its pages with its. begin is called once there's its file to read."""
    row = db.execute("SELECT path FROM documents WHERE id=?", (doc,)).fetchone()
    if row is None:
        raise sandbox.GaveWay()
    try:
        with sandbox.nameless() as (f, fd):
            size = _copied(row["path"], f, may)
            begin()
            if isinstance(size, dict):
                return size
            seconds, its.began = max(0, ocr.MAX_SECONDS - its.spent), time.monotonic()
            return _ended(sandbox.run("server.ocr:read_handed", handed.Handed(fd, 0, size, f"document.{ext}"), ext, codes, len(its.texts),
                                      seconds, its.left(), on_message=its.page, seconds=seconds + ENDS, most=ANSWER_MOST, gives_way=may))
    except OSError as e:   # no room for the copy, too many files open, a file that can't be read now: not the document's fault
        raise _PassedOver("the phone is full" if phone_backup._is_full(e) else type(e).__name__) from None


def _copied(path, f, may):
    """A document's file copied to f, which is closed: its size, or ocr.read's answer for one there's nothing to read of."""
    try:
        path = crypto.dec(path)
    except (crypto.KeyError_, ValueError):
        return MISSING
    try:
        os.stat(path)   # (plain_size doesn't say why it can't)
        if (crypto.plain_size(path) or 0) > ocr.MAX_BYTES:
            return {"state": "failed", "why": "too_big"}
        size = 0
        for piece in crypto.iter_file(path):
            if not may():
                raise sandbox.GaveWay()
            size += f.write(piece)
    except (crypto.KeyError_, FileNotFoundError):   # it doesn't decrypt, or isn't there
        return MISSING
    f.close()
    return size


def _ended(got):
    """The reader's last word, or ValueError for anything ocr.read_handed wouldn't end with."""
    def among(value, those):
        return isinstance(value, str) and value in those
    if got in ({"state": "off"}, {"state": "failed", "why": "missing"}):
        return got
    if isinstance(got, dict) and (set(got) == {"state", "why"} and among(got["state"], ("failed",)) and among(got["why"], WHYS) or
                                  set(got) == {"state", "pages", "capped"} and among(got["state"], ("read",))
                                  and (got["capped"] is None or among(got["capped"], ("pages", "time")))
                                  and (got["pages"] is None or type(got["pages"]) is int and 0 <= got["pages"] <= PAGES_MOST)):
        return got
    raise ValueError("not an answer")
