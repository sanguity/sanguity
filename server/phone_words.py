"""The words of scans, photos and PDFs in the phone app, read in the background so that a search finds the document. In
phone mode only; what's read is a guess, kept as ocr.py keeps it on a server (document_text) and never made a record.

One thread, one document at a time, the newest first (ocr._next), each by the phone app's reader (ocr.read_handed through
sandbox.run), and only while nothing else is read or added: whatever else wants the reader has it at once (gives_way). What was
being read then is read again later, and isn't counted as a try. Neither is one the app ended by pause, nor one there was no
reader or no room for. One whose reading was begun ocr.TRIES times without an answer that will do is marked failed, and the
next is read. What the reader says is checked (_sound): a file may have taken it over.

  start(), stop()     with the engine
  pause(), go_on()    as the app leaves the screen, and is back
  said(db, pid)       how many of a profile's documents wait for it, in words
"""
import logging, threading

from . import crypto, db as dbm, handed, ocr, phone_backup, sandbox

SECONDS = ocr.MAX_SECONDS + 60   # the reader stops between two pages by itself; this ends one that doesn't
ANSWER_MOST = 2 * 1024 ** 2      # bytes: ocr.MAX_CHARS characters, whatever they are, and what's around them
PAGES_MOST = 100_000
WHYS = ("unreadable", "too_big", "time", "encrypted", "nopypdf")
log = logging.getLogger("sanguity.words")
_thread, _ending = None, threading.Event()   # (_ending: that thread's own)
_paused = threading.Event()
_stuck = False   # there was no reader, nothing to read words with, or no room: tried again when woken, or in ocr.TICK


def start():
    global _thread, _ending, _stuck
    _ending, _stuck = threading.Event(), False
    _paused.clear()
    _thread = threading.Thread(target=_loop, args=(_ending,), name="sanguity-words", daemon=True)
    _thread.start()


def stop(timeout=5):
    global _thread
    _ending.set()
    sandbox.give_way()
    ocr.wake()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None


def pause():
    """Nothing is read from here on; what's being read ends at once."""
    _paused.set()
    sandbox.give_way()


def go_on():
    _paused.clear()
    ocr.wake()


def said(db, pid):
    if _thread is None or _paused.is_set() or _stuck or sandbox.reader is None:
        return None
    n = db.execute(f"""SELECT COUNT(*) FROM documents d LEFT JOIN document_text t ON t.doc_id = d.id WHERE d.profile_id=?
                       AND d.ext IN ({ocr._TYPES_SQL}) AND (t.doc_id IS NULL OR (t.state = 'reading' AND t.tries < ?))""",
                   (pid, *ocr.TYPES, ocr.TRIES)).fetchone()[0]
    return f"Reading the words in {n:,} document{'' if n == 1 else 's'}" if n else None


# ---------------------------------------------------------------- the thread

def _loop(ending):
    def may():
        return not ending.is_set() and not _paused.is_set()
    while not ending.is_set():
        again = False
        if sandbox.quiet(may):
            try:
                db = dbm.connect()
                try:
                    again = _turn(db, may)
                finally:
                    db.close()
            except Exception as e:   # weakened: said in the log by its kind, and tried again later
                log.error("reading documents' words failed: %s", type(e).__name__)
        if not again:   # (woken by a document added, go_on and stop)
            ocr._wake.wait(ocr.TICK)
            ocr._wake.clear()


def _turn(db, may):
    """The next document read. Whether to look for another at once."""
    global _stuck
    r = ocr._next(db)
    if r is None:
        return False
    doc, codes = r["id"], ocr.in_use()
    if not ocr.begin(db, doc):
        return True
    try:
        got = _sound(_asked(r["path"], r["ext"], codes, may))
    except sandbox.GaveWay:
        _not_a_try(db, doc)
        return True
    except (sandbox.NoReader, _Stuck) as e:
        _not_a_try(db, doc)
        _stuck = True
        log.info("no words are read for now: %s", type(e).__name__)
        return False
    except ValueError as e:   # (sandbox.Refused, Late too) the reader died or said what it never would of an honest file
        return _died(db, doc, codes, e, "time" if isinstance(e, sandbox.Late) else "error")
    except sandbox.Crashed as e:
        return _died(db, doc, codes, e, "error")
    _stuck = False
    ocr.keep(db, doc, got, codes)
    return True


class _Stuck(Exception):
    pass


def _not_a_try(db, doc):
    db.execute("UPDATE document_text SET tries=tries-1 WHERE doc_id=? AND state='reading' AND tries > 0", (doc,))


def _died(db, doc, codes, e, why):
    r = db.execute("SELECT tries FROM document_text WHERE doc_id=?", (doc,)).fetchone()
    log.warning("a document's words couldn't be read: %s", type(e).__name__)
    if r and r["tries"] >= ocr.TRIES:
        ocr.keep(db, doc, {"state": "failed", "why": why}, codes)
    return True


def _asked(path, ext, codes, may):
    """What the reader says of a document's file."""
    try:
        path = crypto.dec(path)
    except (crypto.KeyError_, ValueError):
        return {"state": "failed", "why": "missing"}
    size = crypto.plain_size(path)
    if size is None or size > ocr.MAX_BYTES:
        return {"state": "failed", "why": "missing" if size is None else "too_big"}
    try:
        with sandbox.nameless() as (f, fd):
            pieces = crypto.iter_file(path)
            while True:
                try:
                    piece = next(pieces, None)
                except (crypto.KeyError_, OSError):   # damaged, or gone meanwhile
                    return {"state": "failed", "why": "missing"}
                if piece is None:
                    break
                if not may():
                    raise sandbox.GaveWay()
                f.write(piece)
            size = f.tell()
            f.close()
            return sandbox.run("server.ocr:read_handed", handed.Handed(fd, 0, size, f"document.{ext}"), ext, codes,
                               seconds=SECONDS, most=ANSWER_MOST, gives_way=may)
    except OSError as e:   # no room for the copy, or no more files may be open: not the document's fault
        raise _Stuck("full" if phone_backup._is_full(e) else "an error") from None


def _sound(got):
    """What the reader said, with nothing in it that ocr.read wouldn't say, or ValueError."""
    if got == {"state": "off"}:
        raise _Stuck("nothing to read with")
    if not isinstance(got, dict) or set(got) - {"state", "source", "why", "text", "pages", "read", "capped"}:
        raise ValueError("not an answer")
    state, text = got.get("state"), got.get("text")

    def among(value, those):
        return isinstance(value, str) and value in those

    def number(value, most):
        return value is None or type(value) is int and 0 <= value <= most
    found = state == "found"
    if not (among(state, ("found", "none", "failed"))
            and (among(got.get("source"), ("ocr", "layer")) if found else got.get("source") is None)
            and (among(got.get("why"), (*WHYS, "missing")) if state == "failed" else got.get("why") is None)
            and (got.get("capped") is None or among(got["capped"], ("pages", "time")))
            and number(got.get("pages"), PAGES_MOST) and number(got.get("read"), ocr.MAX_PAGES)):
        raise ValueError("not an answer")
    if not (isinstance(text, str) and 0 < len(text) <= ocr.MAX_CHARS and text == ocr._plain(text) if found else text is None):
        raise ValueError("not a text")
    return got
