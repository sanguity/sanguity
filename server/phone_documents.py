"""The phone app's Documents (routes_phone_documents.py): a profile's documents as pages of rows with the search, one document
in words with the records it belongs to, a page of it as a picture, and a plain copy for the phone's save sheet. The screens
hold no rule: what's listed, in what order, and every sentence is worked out here.

The list is the Documents page's (www/js/documents.js docRows, docMatch): each document a record there links to, once, newest
first, its title, day and icon its first record's, its Kind the catalogue's. How many are of each Kind counts what the search
finds, as the phone's Timeline does (the page counts all of them). A
search finds what that page's does: each word in a title, a Kind, a source, a tag, From or a note, or in the document's text.
tests/test_phone_documents.py runs the page's own code beside it. A search is logged nowhere.

A page is drawn by the phone's own code (ocr.picture_of), called through sandbox.run: on Android the file is only ever opened
in the reader's own process. What comes back is a PNG by its first 33 bytes or it isn't shown. The last pages drawn are kept in
memory, never on disk, until forget(). How many pages there are is counted there too, and only when that is asked for (count).

The copy is plain on purpose, for wherever the person keeps it. It's in FOLDER of the temporary folder, one at a time, until
the app says it's done with it, the next is made, its document goes with an import that's undone, its profile is removed, or the
next start (clear), whatever a stop left.

Nothing here logs a title, a name, a path or a search.
"""
import base64, codecs, collections, contextlib, json, logging, os, re, shutil, sqlite3, struct, threading, zlib

from . import bidi, crypto, documents, handed, keydocs, ocr, phone_add, phone_backup, phone_damage, phone_timeline, phone_words, records, sandbox, series
from . import steady, summary, uploads
from .phone_backup import NoRoom, Refused
from .phone_timeline import BadCursor, PAGE, PAGE_BYTES, QUERY_MOST, TITLE_MOST, _dict, _list
from .plainwords import cut, line, plain

# a record's kind: its icon's name in Lucide, util-app.js KIND_ICON
ICONS = {"stay": "bed", "visit": "stethoscope", "contact": "clipboard", "lab": "test-tube-diagonal", "labitem": "test-tube-diagonal",
         "imaging": "scan-line", "procedure": "bandage", "immunization": "syringe", "study": "microscope", "message": "message-square",
         "appt_msg": "message-square", "auto_msg": "message-square", "letter": "mail", "document": "file-text", "med": "pill", "rx": "pill",
         "claim": "banknote", "watch": "watch", "exercise": "watch", "ecg": "activity", "rhythm": "activity", "journal": "notebook",
         "mood": "smile", "cycle": "droplet"}
MANY = phone_words.MANY   # the types that can have more pages than one
TEXTS = ("txt", "xml")        # the types the web page shows as plain text (main.DOC_TYPES)
TEXT_BYTES = 150_000          # what a text may come to in an answer
LINE_MOST = 2_000             # characters of a line of the catalogue
STEP, WIDTH_LEAST, WIDTH_MOST = 200, 200, 2000   # a page's width in pixels
SIDE_MOST, PICTURE_BYTES = 4096, 12 * 2**20      # what's taken of a page's picture
KEPT_BYTES = 30 * 2**20       # the pages kept
PAGES_MOST = 100_000          # no document has more
WAIT, SECONDS = 10, 30        # seconds a page waits its turn for the reader, and then may take
COUNT_WAIT, COUNT_SECONDS = 5, 10   # and the count of a document's pages
UNREAD = ("off", "waiting")   # ocr.text_state of one whose words nobody has read yet
UNCOUNTED = -1                # kept in _counts for one whose pages couldn't be counted
FOLDER, PART = "document", "making"   # the copy's folder, and its name until it's whole

NO_SHOW_SAID = "This can't be shown. You can still save it to open it elsewhere."
PAGE_SAID = "This page can't be shown."
NO_PAGE_SAID = "This document has no such page."
DAMAGED_SAID = "This document can't be read: its file is damaged or missing on this phone."
CUT_SAID = "This document is longer than what's shown here."
NO_WORDS_SAID = "No words could be read in this scan, so search finds it by its title and details only."
FAILED_SAID = "The words in this document couldn't be read, so search finds it by its title and details only."
UNREAD_PAGES_SAID = "Some words on {} of {} pages couldn't be read, so search may not find them."
UNREAD_OF_THOSE_SAID = "Some words on {} of those couldn't be read."
CUT_WORDS_SAID = "Some words on this page couldn't be read, so search may not find it by them."
PARTLY_SAID = "Only the words on its first {} were read, so search doesn't find it by what's on the others."
NONE_ON_THOSE_SAID = "No words were found on its first {}, and the others weren't read, so search finds it by its title and details only."
UNREAD_SAID = "The words in this document haven't been read yet, so search finds it by its title and details only."
DAMAGED_WORDS_SAID = "The words read in this document are damaged, so search finds it by its title and details only."
SHARED_SAID = "Anyone with this file can read it."
COPYING_SAID = "A copy is already being made."
NOT_COPIED_SAID = "The copy didn't come out right, so it wasn't saved. Try again."
GONE = "That document isn't here any more."
log = logging.getLogger("sanguity")


# ---------------------------------------------------------------- the list

class _Ready:
    """The page's rows (documents.js docRows), kept with the records (records.made)."""
    def __init__(self, data, listed, times):
        events = {e["id"]: e for e in _list(data.get("events")) if isinstance(e, dict) and isinstance(e.get("id"), int)}
        imports = _dict(data.get("imports"))
        self.tags = {t["id"]: line(t.get("name")) for t in _list(data.get("docTags")) if isinstance(t, dict)}
        self.rules = {r["id"]: line(r.get("label")) for r in _list(data.get("docRules")) if isinstance(r, dict)}
        self.rows = []
        for doc, x in listed.items():
            e = next((events[i] for i in x["events"] if i in events), None)
            at = e and times.instant(e.get("t"))
            if at is None:
                continue
            cat, imp = _dict(x["cat"]), _dict(imports.get(str(e.get("imp"))))
            title, kind = line(e.get("title")), x["kind"] if x["kind"] in documents.KINDS else "other"
            words = [title, documents.KINDS[kind], line(imp.get("name")) or line(imp.get("label")),
                     *(self.tags[t] for t in _list(cat.get("tags")) if t in self.tags), line(cat.get("from")), line(cat.get("note"))]
            self.rows.append({"id": doc, "title": title or "Document", "kind": kind, "at": at, "day": times.day(at),
                              "icon": ICONS.get(e.get("k"), "file-text"), "words": documents.unaccented(" ".join(words).lower())})
        self.rows.sort(key=_place)
        self.by_id = {r["id"]: r for r in self.rows}


def _place(r):
    """Newest first. Of two at one moment, whichever has the lower id: a random one, so it only keeps their order the same."""
    return -r["at"], r["id"]


def _ready(db, pid, uid):
    with records._snapshot(db):
        tz = summary.time_zone(db, uid)
        listed = (records.document_list(db, pid) or (None, {}))[1]
        return series.made(db, pid, ("documents", uid), [str(tz)],
                           lambda page, ids: _Ready(steady.loads(page), listed, phone_timeline._Times(tz)))


def _held(db, pid):
    """{document id: its row and what's known of its text}: a document of the list without a row isn't shown, as on the page."""
    return {r["id"]: r for r in db.execute("""SELECT d.id, d.ext, t.pages, t.state, t.tries, t.read, t.why FROM documents d LEFT JOIN document_text t ON t.doc_id = d.id
                                              WHERE d.profile_id=?""", (pid,))}


def _found(db, pid, q):
    """{document id: the words of q its text has}. The last search's are kept with the records, as the Timeline's are: made
    again when a text was read since. No text is kept."""
    texts = [tuple(r) for r in db.execute("""SELECT t.doc_id, t.at, t.tries FROM document_text t JOIN documents d ON d.id = t.doc_id
                                             WHERE d.profile_id=? AND t.state='found' ORDER BY t.doc_id""", (pid,))]
    return records.made(db, pid, "documents search", (q, texts), lambda page, ids: ocr.words_found(db, pid, q)["words"]) or {}


def _cursor(r):
    return base64.urlsafe_b64encode(f"{r['at']}.{r['id']}".encode()).decode().rstrip("=")


def _after(text):
    try:
        m = re.fullmatch(r"(-?\d{1,18})\.([\w-]{1,64})", base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True).decode(), re.ASCII)
    except ValueError:
        m = None
    if not m:
        raise BadCursor("Start the list again from the top.")
    return -int(m[1]), m[2]


def _unread(r):
    """Whether the words of a document (its row in _held) can be read and haven't been yet, so a search doesn't know them."""
    return ocr.text_state(r["ext"], r["state"], r["tries"]) in UNREAD


def _lost(state, unread, read, pages):
    """Whether there's no word of a document that was read as each page of it that was tried couldn't be. read: those tried, where it's known."""
    return state == "failed" or state == "none" and unread >= (read or pages or 1)


def _row_said(r):
    """What a document's row (its in _held) says of words that couldn't be read. A page with none on it is no such."""
    state, n = ocr.text_state(r["ext"], r["state"], r["tries"]), phone_words.unread(r["why"])
    if _lost(state, n, r["read"], r["pages"]):
        return ", its words couldn't be read"
    return "" if not n else f", some words on {n:,}{'' if r['pages'] else ' page' if n == 1 else ' pages'} couldn't be read" if (r["pages"] or r["read"] or 1) > 1 else ", some of its words couldn't be read"


def _words_said(d):
    """Why a search may not find a document by all that's written in it, or None."""
    if d.text in UNREAD:
        return UNREAD_SAID
    if _lost(d.text, d.unread, d.read, d.pages):
        return FAILED_SAID
    if d.text == "found" and not phone_damage.opens(d.body):
        return DAMAGED_WORDS_SAID
    if d.unread and (d.pages or d.read or 1) == 1:
        return CUT_WORDS_SAID
    if d.read and (d.pages is None or d.read < d.pages):   # only its first so many
        said = (PARTLY_SAID if d.text == "found" else NONE_ON_THOSE_SAID).format("page" if d.read == 1 else f"{d.read:,} pages")
        return said + (" " + UNREAD_OF_THOSE_SAID.format(f"{d.unread:,}") if d.unread else "")
    if d.unread and d.pages:
        return UNREAD_PAGES_SAID.format(f"{d.unread:,}", f"{d.pages:,}")
    return NO_WORDS_SAID if d.text == "none" else None


def _none_said(q, kind, any_at_all, edits, unread):
    """documents.js docDraw: why nothing is listed; and how many documents (unread) a search couldn't look into."""
    if not any_at_all:
        return "No documents yet. Letters, scans and reports that come with your records show here." if edits \
            else "Documents added to this profile show here."
    if not q:
        return "No documents with these filters."
    said = f"Nothing matches “{q}”{' with these filters' if kind else ''}."
    return said + (f" The words in {unread:,} document{'' if unread == 1 else 's'} haven't been read yet." if unread else "")


def listing(db, pid, uid, kind="", q="", after="", edits=True):
    """{"rows": [{"id", "title", "under", "day", "icon"}], "next", "counts": [{"kind", "said", "n"}], "none"}: PAGE rows, newest
    first. next: the `after` of the next page, or null. counts: how many the search finds of each Kind there is, whichever
    is chosen, as the Timeline's. none: why there's no row at all, else null. edits: whether the person may add any. Raises
    BadCursor, and KeyError for a Kind there isn't."""
    if kind and kind not in documents.KINDS:
        raise KeyError(kind)
    after, q = _after(after) if after else None, q[:QUERY_MOST].strip()
    got, held = _ready(db, pid, uid), _held(db, pid)
    rows = [r for r in got.rows if r["id"] in held] if got else []
    everything, have = rows, {r["kind"] for r in rows}
    if words := documents.unaccented(q.lower()).split():
        found = _found(db, pid, q) if len(q) >= ocr.MIN_QUERY else {}
        rows = [r for r in rows if all(w in r["words"] or w in found.get(r["id"], ()) for w in words)]
    n = collections.Counter(r["kind"] for r in rows)
    out = {"rows": [], "next": None, "counts": [{"kind": k, "said": said, "n": n[k]} for k, said in documents.KINDS.items() if k in have], "none": None}
    rows = [r for r in rows if not kind or r["kind"] == kind]
    if not rows:
        unread = sum(_unread(held[r["id"]]) for r in everything if not kind or r["kind"] == kind)
        out["none"] = _none_said(cut(bidi.strip(q), QUERY_MOST), kind, bool(everything), edits, unread)
    rows, size, last = [r for r in rows if after is None or _place(r) > after], 0, None
    for r in rows[:PAGE]:
        pages = held[r["id"]]["pages"]
        row = {"id": r["id"], "title": cut(r["title"], TITLE_MOST), "day": r["day"], "icon": r["icon"],
               "under": documents.KINDS[r["kind"]] + (f", {pages:,} page{'' if pages == 1 else 's'}" if pages else "") + _row_said(held[r["id"]])}
        size += len(records._dumps(row))
        if last and size > PAGE_BYTES:
            break
        out["rows"].append(row)
        last = r
    if last and last is not rows[-1]:
        out["next"] = _cursor(last)
    return out


# ---------------------------------------------------------------- one document in words

class _Doc:
    """A document of the list, by its own row in this profile: Refused(404) for any other."""
    def __init__(self, db, pid, uid, doc):
        got, listed = _ready(db, pid, uid), records.document_list(db, pid)
        self.shown, self.listed = got and got.by_id.get(doc), listed and listed[1].get(doc)
        r = self.shown and self.listed and db.execute("""SELECT d.path, d.ext, t.state, t.tries, t.pages, t.read, t.why, t.body
                                         FROM documents d LEFT JOIN document_text t ON t.doc_id = d.id WHERE d.id=? AND d.profile_id=?""", (doc, pid)).fetchone()
        if not r:
            raise Refused(404, GONE)
        self.id, self.pid, self.got, self.ext = doc, pid, got, r["ext"]
        self.read = r["read"]   # how many of its pages were
        self.unread = phone_words.unread(r["why"])
        self.body = r["body"] if r["state"] == "found" else None   # its words, sealed
        self.text, self.pages = ocr.text_state(r["ext"], r["state"], r["tries"]), r["pages"] or (None if r["ext"] in MANY else 1)
        try:
            self.path = crypto.dec(r["path"])
        except (crypto.KeyError_, ValueError):
            self.path = None
        self.size = crypto.plain_size(self.path) if self.path else None
        self.name = documents.file_name(self.listed["title"], self.listed["t"], self.ext)

    def pieces(self):
        """Its file, a piece at a time, whole or Refused in words."""
        try:
            if self.size is None:
                raise FileNotFoundError
            yield from crypto.iter_file(self.path)
        except (crypto.KeyError_, OSError):
            raise Refused(409, DAMAGED_SAID) from None

    def opens(self):
        for _ in self.pieces():
            pass

    @contextlib.contextmanager
    def handed(self):
        """Its file as the reader is given it: open, and with no name."""
        with sandbox.nameless() as (f, fd):
            for piece in self.pieces():
                f.write(piece)
            size = f.tell()
            f.close()
            yield handed.Handed(fd, 0, size, f"document.{self.ext}")

    def drawn(self):
        """Whether it's of a type a page of can be drawn, and no bigger than a file that's read may be."""
        return self.ext in ocr.TYPES and (self.size or 0) <= ocr.MAX_BYTES


def _catalogue(d):
    """Its lines, as doc-details.js docDetailsPart has them, but not of Filed, nor a kind that says nothing."""
    cat, got, kind = _dict(d.listed["cat"]), d.got, d.shown["kind"]
    ruled = _dict(cat.get("ruled"))
    by = [f"{said}, by the rule “{got.rules[ruled[k]]}”" for k, said in (("kind", "Kind"), ("from", "From")) if ruled.get(k) in got.rules]
    by += [f"Tag {got.tags[int(t)]}, by the rule “{got.rules[r]}”" for t, r in _dict(ruled.get("tags")).items()
           if str(t).isdigit() and int(t) in got.tags and r in got.rules]
    lines = [("Kind", documents.KINDS[kind] if kind != "other" else None), ("Legal kind", keydocs.KINDS.get(cat.get("keyKind")) if kind == "key" else None),
             ("From", line(cat.get("from"))), ("Tags", ", ".join(got.tags[t] for t in _list(cat.get("tags")) if t in got.tags)),
             ("Note", plain(cat.get("note"))), ("Kept at", line(cat.get("kept"))), ("Set by a rule", "\n".join(by))]
    return [{"label": label, "said": cut(said, LINE_MOST)} for label, said in lines if said]


def _belongs(db, d, uid):
    """The records it's a file of or is linked to, as the Timeline shows them (phone_timeline.record's docs, the other way
    round), newest first, as far as BESIDE_BYTES goes."""
    of = {*d.listed["events"], *(x["id"] for x in d.listed.get("links") or () if x.get("type") == "event" and "id" in x)}
    got = phone_timeline._ready(db, d.pid, uid)
    out = [{"event": r["id"], "title": cut(r["title"], TITLE_MOST), "day": r["day"]} for r in got.rows
           if r["id"] in of or any(x["id"] in of for x, _ in got.listed.get(r["id"], ()))]
    return phone_timeline._some(out[::-1])[::-1]


_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")   # all but a tab and a line break


def _words(d):
    """(a text file's words, whether there's more of them than TEXT_BYTES has room for). It's read to its end, so a damaged
    one is never shown in part, but no more of it is kept than may be shown."""
    raw, more = bytearray(), False
    for piece in d.pieces():
        room = 2 * TEXT_BYTES - len(raw)
        more = more or len(piece) > room
        raw += piece[:room]
    code = "utf-16" if raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE) else "utf-8-sig"
    try:
        text = codecs.getincrementaldecoder(code)().decode(bytes(raw), final=not more)
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    text = _CONTROLS.sub("", bidi.strip(crypto.mended(text)).replace("\r\n", "\n").replace("\r", "\n")).rstrip()
    while (size := len(records._dumps(text))) > TEXT_BYTES:
        text, more = text[:len(text) * TEXT_BYTES // size - 1], True
    return text + "…" * more, more


class Busy(Refused):
    """It may go better another time: another file was being read or another page drawn, or the reader didn't start or ran out
    of time."""
    def __init__(self, said):
        super().__init__(409, str(said))


def _known(d):
    """How many pages it has, as far as that's known without asking the reader: a number, 0 for one with a password or no
    page, UNCOUNTED, or None."""
    with _lock:
        return d.pages or _counts.get((d.pid, d.id, d.path))


def count(db, pid, uid, doc):
    """{"pages"}: how many pages a document has, counted by the reader where it isn't known; null for one of a type that isn't
    drawn, and one that couldn't be counted, which is kept as its number is. Refused where the file is damaged, for one with a
    password or no page, in page()'s words, and with no turn in time (Busy)."""
    d = _Doc(db, pid, uid, doc)
    if not d.drawn():
        return {"pages": None}
    if (n := _known(d)) is None:
        with _lock:
            asked = _asked
        n = _counted(d)
        with _lock:
            if n is not None and asked is _asked:
                _counts[pid, doc, d.path] = n
    if n == 0:
        raise Refused(409, NO_SHOW_SAID)
    return {"pages": n if n != UNCOUNTED else None}


def _counted(d):
    """As _known, but None where nothing was found out of the file itself: no reader, or no room to hand it over."""
    try:
        with d.handed() as file:
            n = sandbox.run("server.ocr:counted", file, seconds=COUNT_SECONDS, most=0, wait=COUNT_WAIT)
    except sandbox.Busy as e:
        raise Busy(e) from None
    except sandbox.NoReader:
        return None
    except (sandbox.Crashed, ValueError):
        return UNCOUNTED
    except OSError as e:
        log.error("a document's pages couldn't be counted: %s", type(e).__name__)
        return None
    return 0 if n == "encrypted" else n if type(n) is int and 0 <= n <= PAGES_MOST else UNCOUNTED


def document(db, pid, uid, doc):
    """{"title", "day", "lines": [{"label", "said"}], "records": [{"event", "title", "day"}], "pages", "show", "text", "said",
    "file": {"name", "size_said", "said"}, "saves", "words_said"}. show: "pages", "text" (text has its words) or "no". said: why it
    isn't shown, or that there's more of its text. pages: null where they weren't counted (count). It never waits for the reader.
    saves: whether its file can be copied: not one that's damaged or missing."""
    d, pages, text, said, saves = _Doc(db, pid, uid, doc), None, None, None, True
    show = "text" if d.ext in TEXTS else "pages" if d.drawn() else "no"
    try:
        if show == "text":
            text, more = _words(d)
            said = CUT_SAID if more else None
        elif show == "pages":
            pages = _known(d)
        if show != "text":
            d.opens()
    except Refused as e:   # its file doesn't open
        show, said, saves = "no", e.said, False
    if pages == 0 or show == "no":
        show, said = "no", said or NO_SHOW_SAID
    pages = pages if show == "pages" and pages != UNCOUNTED else None
    return {"title": cut(d.shown["title"], TITLE_MOST), "day": d.shown["day"], "lines": _catalogue(d), "records": _belongs(db, d, uid),
            "pages": pages, "show": show, "text": text, "said": said,
            "file": {"name": d.name, "size_said": None if d.size is None else uploads._size(d.size), "said": SHARED_SAID}, "saves": saves,
            "words_said": _words_said(d)}


# ---------------------------------------------------------------- a page as a picture

_lock = threading.Lock()   # held to read or change the three below
_pictures = collections.OrderedDict()   # {(profile, document, path, page, width): its PNG}, the last asked for last
_counts = {}               # {(profile, document, path): its pages}
_asked = object()          # another after each forget(), so what was being drawn then isn't kept


def forget(pid=None):
    """The pages kept go, and one being drawn isn't kept: at a lock, and as the app stops. With pid, that profile's alone,
    and its copy too: it's being removed."""
    global _asked
    with _lock:
        _asked = object()
        for kept in (_pictures, _counts):
            for k in [k for k in kept if pid is None or k[0] == pid]:
                del kept[k]
    if pid is not None:
        done(pid)


def _keep(key, png, asked):
    with _lock:
        if asked is _asked and len(png) <= KEPT_BYTES:
            _pictures[key] = png
            _pictures.move_to_end(key)
            while sum(map(len, _pictures.values())) > KEPT_BYTES:
                _pictures.popitem(last=False)


_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}   # a PNG's kinds of colour


def is_picture(png):
    """Whether these bytes begin as a PNG of a size that's shown: its signature and its whole header. What follows is the
    phone's own decoder's to read."""
    if not 33 < len(png) <= PICTURE_BYTES or png[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR":
        return False
    w, h, depth, colour, packed, filtered, laced, crc = struct.unpack(">IIBBBBBI", png[16:33])
    return 1 <= w <= SIDE_MOST and 1 <= h <= SIDE_MOST and depth in _DEPTHS.get(colour, ()) and (packed, filtered) == (0, 0) \
        and laced in (0, 1) and crc == zlib.crc32(png[12:29])


def page(db, pid, uid, doc, n, width):
    """Page n, from 1, as a PNG about width pixels wide (WIDTH_LEAST to WIDTH_MOST, up to a STEP). Refused in words."""
    d, width = _Doc(db, pid, uid, doc), min(max(-(-width // STEP) * STEP, WIDTH_LEAST), WIDTH_MOST)
    known = _known(d)
    with _lock:
        key, asked = (pid, doc, d.path, n, width), _asked
        if (png := _pictures.get(key)) is not None:
            _pictures.move_to_end(key)
            return png
    if not 1 <= n <= (known if known and known > 0 else PAGES_MOST):
        raise Refused(404, NO_PAGE_SAID)
    if known == 0 or not d.drawn():
        raise Refused(409, NO_SHOW_SAID)
    png = _draw(d, n, width)
    if not is_picture(png):
        raise Refused(409, PAGE_SAID)
    _keep(key, png, asked)
    return png


def _draw(d, n, width):
    png, said = bytearray(), PAGE_SAID
    try:
        with d.handed() as file:
            sandbox.run("server.ocr:drawn", file, n - 1, width, on_message=png.extend, seconds=SECONDS, most=PICTURE_BYTES, wait=WAIT)
        return bytes(png)
    except sandbox.Busy as e:
        raise Busy(e) from None
    except (sandbox.Late, sandbox.NoReader):
        raise Busy(PAGE_SAID) from None
    except (sandbox.Refused, sandbox.Crashed):
        pass
    except ValueError:   # its own refusal, whose words may be the file's
        said = NO_SHOW_SAID
    except OSError as e:
        if phone_backup._is_full(e):
            raise NoRoom(None, None) from None
        log.error("a page couldn't be shown: %s", type(e).__name__)
    raise Refused(409, said)


# ---------------------------------------------------------------- a copy for the save sheet

_copying = threading.Lock()   # held while a copy is made, and while one goes
_copied = None   # the copy the app was told of: (profile, document)


def _folder():
    """None with no temporary folder, as on a full phone: never one of this name wherever the app runs."""
    folder = phone_add._temporary()
    return os.path.join(folder, FOLDER) if folder else None


def _empty():
    if folder := _folder():
        shutil.rmtree(folder, ignore_errors=True)


def clear():
    """At a start: whatever a stop left goes."""
    global _copied
    with _copying:
        _copied = None
        _empty()


def done(pid, doc=None):
    """The app is finished with this document's copy, or its profile is removed: it's deleted. Another's stays."""
    global _copied
    with _copying:   # (one being made is waited for, then goes)
        if _copied and _copied[0] == pid and doc in (None, _copied[1]):
            _copied = None
            _empty()


def undone(db, pid, uid):
    """An import of the profile is undone: the copy goes where its document isn't listed any more."""
    global _copied
    with _copying:
        if not _copied or _copied[0] != pid:
            return
        try:
            _Doc(db, pid, uid, _copied[1])
        except (Refused, sqlite3.Error, ValueError, TypeError, LookupError, AttributeError, crypto.KeyError_):   # (or its records can't be read)
            _copied = None
            _empty()


def copy(db, pid, uid, doc):
    """{"name"}: the document's file, plain, at FOLDER/name of the temporary folder, in place of the copy before it. Whatever
    stops it, nothing of it is left."""
    global _copied
    d = _Doc(db, pid, uid, doc)
    if not _copying.acquire(timeout=1):
        raise Refused(409, COPYING_SAID)
    error = None
    try:
        _copied = None
        _empty()
        try:
            _write(d)
            _copied = (pid, doc)
        except Refused as e:
            error = e
        except (OSError, MemoryError, sqlite3.Error) as e:   # raised below, so e, whose words hold a path, isn't kept behind it
            if phone_backup._is_full(e):
                error = NoRoom(None, None)
            else:
                log.error("a document's copy failed: %s", type(e).__name__)
                error = Refused(500, NOT_COPIED_SAID)
        finally:
            if _copied is None:
                _empty()
    finally:
        _copying.release()
    if error:
        raise error
    return {"name": d.name}


def _write(d):
    if d.size is not None and (free := phone_backup._free()) < d.size:
        raise NoRoom(d.size, free)
    if (folder := _folder()) is None:
        raise FileNotFoundError
    os.makedirs(folder, mode=0o700)   # one still there couldn't be cleared: an error
    part = os.path.join(folder, PART)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        for piece in d.pieces():
            f.write(piece)
        crypto.replace_synced(f, part, os.path.join(folder, d.name))
