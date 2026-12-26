"""Adding documents on the Documents page (documents 2, #1400).

The browser sends the files as one upload (routes_uploads.py, as every upload) and then asks for them to be added,
each a document of its own or, by a choice in the dialog, one PDF of photos as pages in their order (Scan pages sends
those). Each file is checked here before anything is stored, in this order (check):
  1. its size, from the upload's manifest, before a byte of it is read: empty, or over max_bytes() (the upload's own
     cap or ocr.MAX_BYTES, the most the text reader takes, whichever is smaller), is refused;
  2. its type, from its bytes, never its name: a JPEG (with a frame header) or a PNG (with its IHDR) by its signature
     at byte 0, tested first (a JPEG/PDF polyglot is a picture, stripped), else a PDF ("%PDF-" in its first 1024
     bytes); a HEIC or AVIF photo, or anything else, is refused saying what to send. The stored ext is the bytes'
     (pdf, jpg, png);
  3. a picture: its size from its own header (none, or a side of 0: damaged; over ocr.MAX_PIXELS: too large), then its
     metadata taken out (journal_photos.strip: where it was taken, the camera, the time), which is the file stored. A
     page of one document must be a JPEG pdfdoc.from_jpegs can put in as it is (pdfdoc.check_page);
  4. a PDF: opened in the PDF reader's own process (ocr.pdf_count), never in this one; one that's protected by a
     password, damaged or of no pages is refused, and with no PDF reader nothing is added (503). It's stored as sent.
Every refusal is Refused, its words for the person and its HTTP status; a file's name in them is cut short (shown).
An upload a saved document's file is stored in, or one an import has read (taken), is refused (IN_USE_WORDS), asked
again under the write lock: an Add discards the upload it was sent, and those files must stay.

The Add (add) builds on these checks: at most MAX_FILES files, their PDFs counted within CHECK_SECONDS altogether, so
one request is never held for long; the same file twice in one Add refused (by its bytes as stored, a page's too); each document written to an upload of its
own; then, under the write lock, a file already here by its keyed hash (documents.sha, within the profile) refused
naming the document it matched, one shown before one hidden (or skipped, when asked), and each of the rest stored as an import of its own (origin
"manual", format FORMAT, LABEL in the import history) with the upload that holds it. All or nothing: a refusal or a
failure adds no row and leaves no new file; the upload that was sent is kept for the person's next choice. The checks
read files and start the PDF reader's process: add is called from a route the server runs in its worker threads,
never on the event loop (routes_documents.documents_add, a plain def).

Delete (delete) takes a document added on its own with every copy of it: it undoes the document's import
(history.undo), which removes its record, its row, its recognised text and the upload holding its sealed file. Only
a document that is its import's alone can go (why_not): one an Add made, or a letter or document typed in by itself;
one that came with an import holding other records (a portal's, an export's, a save of other records typed in with
it), one a record of another import links to, and a bill's or a payment's file on Costs are refused, saying why,
asked again under the undo's write lock.
"""
import collections, datetime, io, os, re, time, unicodedata

from . import clock, config, crypto, db as dbm, importers as registry, journal_photos, ocr, pdfdoc
from . import activity, doc_sha, doccat, documents, edits, history, kinds, profiles as prof, records, uploads, watch_store

MAX_PAGES = 100
MAX_FILES = 100   # files in one Add (as many as one document's pages): each is read, a PDF in a process of its own
CHECK_SECONDS = 120   # the most the PDF checks of one Add take altogether (each at most ocr.pdf_count's own 60)
TITLE_MAX = 200
NAME_SHOWN = 80   # a file's name in a refusal's words, at most (longer ones cut, with "…")
FORMAT = "documents"
LABEL = "Added on Documents"

Checked = collections.namedtuple("Checked", "name ext data rotate")


class Refused(Exception):
    """An Add refused, with its words for the person, its HTTP status and, for a file already here, what it matched."""
    def __init__(self, message, status=400, known=None):
        super().__init__(message)
        self.status = status
        self.known = known


def max_bytes():
    """The most a document can be: the upload's own cap or the text reader's, the smaller (read at each use)."""
    return min(uploads.max_file(), ocr.MAX_BYTES)


def _broken_picture(name):
    return Refused(f"{name} is damaged or isn't a whole picture, so it can't be added.")


def _broken_pdf(name):
    return Refused(f"{name} is damaged or isn't a whole PDF, so it can't be added.")


def shown(name):
    """A file's name as a refusal says it: at most NAME_SHOWN characters, a longer one cut with "…"."""
    name = name if isinstance(name, str) else ""
    return name if len(name) <= NAME_SHOWN else name[:NAME_SHOWN - 1] + "…"


def _monotonic():
    """time.monotonic(), as the PDF checks' budget reads it (a test moves it)."""
    return time.monotonic()


def _too_long():
    return Refused("These files took too long to check, so nothing was added: add fewer at once.")


# what a HEIC photo's refusal says to do: on the Documents page, and where a file is attached to a record typed in
HEIC_PAGE = "add it with Scan pages, or choose it from the browser's own picker, which sends a JPEG."
HEIC_ATTACHED = "save it as a JPEG and attach that."


def check(name, size, read, one, deadline=None, full=True, heic=HEIC_PAGE):
    """Checked(name, ext, the bytes as they'll be stored, the page's rotation) for one file of an Add, or Refused. size
    is the manifest's, checked before read() is called; one: the file is a page of one document of photos; deadline:
    the time.monotonic() by which a PDF's count must be in (an Add's CHECK_SECONDS), None for ocr.pdf_count's own.
    full False: only its size and type (read() may give just its first 1024 bytes), nothing opened or stripped, the
    data None."""
    return _check(shown(name), size, read, one, deadline, full, heic)._replace(name=name)


def kind_of(head):
    """"jpg", "png" or "pdf" for a file whose first bytes are head (its first 1024 are enough), None for any other: the
    signature tests _check adds a file by, which jobs.aside_candidates also reads to say which files an import's read
    sets aside (#1863, the design's owner answer 2: the generic rule). A picture's signature at byte 0 is tested before a
    PDF's header (which may be anywhere in the first 1024 bytes): a JPEG holding "%PDF-" in a comment with a PDF after
    its end is a picture, stripped, never stored as sent."""
    if head[:3] == b"\xff\xd8\xff":
        return "jpg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if b"%PDF-" in head[:1024]:
        return "pdf"
    return None


def _check(name, size, read, one, deadline, full, heic):
    if size == 0:
        raise Refused(uploads.empty(name))
    if size > max_bytes():
        raise Refused(f"{name} is too big: a document can be at most {max_bytes() // config.MB} MB.", 413)
    data = read()
    if not data:
        raise Refused(uploads.empty(name))
    if len(data) > max_bytes():   # the manifest said less than the file holds
        raise Refused(f"{name} is too big: a document can be at most {max_bytes() // config.MB} MB.", 413)
    kind = kind_of(data)
    if kind and not full:
        return Checked(name, kind, None, 0)
    if kind == "jpg":
        if not ocr._jpeg(data):   # its start says so, its frame header is missing
            raise _broken_picture(name)
        return _picture(name, data, "jpg", one)
    if kind == "png":
        if data[12:16] != b"IHDR":
            raise _broken_picture(name)
        if one:
            raise Refused("Pages for one document must be photos (JPEG). Add PNGs as documents of their own.")
        return _picture(name, data, "png", one)
    if kind == "pdf":
        if one:
            raise Refused("PDFs can't be joined into one document: add them as documents of their own.")
        return _pdf(name, data, deadline)
    if journal_photos.is_heic(data):
        raise Refused(f"{name} is a HEIC or AVIF photo: {heic}")
    raise Refused(f"{name} isn't a PDF, a JPEG photo or a PNG picture, so it can't be added as a document.")


def _picture(name, data, ext, one):
    size = ocr.dimensions(data)
    if not size or len(size) != 1 or not size[0][0] or not size[0][1]:
        raise _broken_picture(name)
    if size[0][0] * size[0][1] > ocr.MAX_PIXELS:
        raise Refused(f"{name} is too large a picture (more than {ocr.MAX_PIXELS // 1_000_000} million pixels) to add.")
    try:
        clean, _, _ = journal_photos.strip(data)
    except journal_photos.PhotoError:
        raise _broken_picture(name) from None
    if ext != "jpg":
        return Checked(name, ext, clean, 0)
    rotate = journal_photos.ROTATE.get(journal_photos.orientation(clean), 0)
    if one:
        try:
            w, h, _, _ = pdfdoc._frame(clean)
            if w > pdfdoc.MAX_SIDE or h > pdfdoc.MAX_SIDE:
                raise Refused(f"{name} is too long a picture to be a page: add it as a document of its own.")
            pdfdoc.check_page(clean, rotate)
        except ValueError:
            raise Refused(f"{name} is a kind of JPEG that can't be a page: add it as a document of its own.") from None
    return Checked(name, ext, clean, rotate)


def _counted(data, **kw):
    """ocr.pdf_count, with why the phone app's reader couldn't count (phone mode) as a Refused: none, one that was
    stopped, or one that couldn't read the file."""
    try:
        return ocr.pdf_count(data, **kw)
    except ValueError as e:
        raise Refused(str(e), 503) from None


def _pdf(name, data, deadline=None):
    if deadline is None:
        got = _counted(data)
    else:
        left = deadline - _monotonic()
        if left <= 0:
            raise _too_long()
        got = _counted(data, seconds=min(60, left))
        if got == "unreadable" and _monotonic() >= deadline:   # cut off by the Add's budget, not found damaged
            raise _too_long()
    of_count(name, got)
    return Checked(name, "pdf", data, 0)


def of_count(name, got):
    """Refused for a PDF that can't be added by what counting its pages gave (ocr.pdf_count's)."""
    if got == "nopypdf":
        raise Refused("This server can't check PDFs: its PDF reader is missing.", 503)
    if got == "encrypted":
        raise Refused(f"{name} is protected by a password, so it can't be added: save a copy without the password and "
                      "add that.")
    if type(got) is not int or got < 1:
        raise _broken_pdf(name)


_BLANK = "\u115f\u1160\u2800\u3164\uffa0"   # letters and signs that show nothing
_EXT = re.compile(r"\.(?:pdf|jpe?g|png|heic|heif)$", re.IGNORECASE)   # only a document's own: "Visit 12.2024" stays


def title_of(name):
    """A document's title from a file's name: without its extension (only one of _EXT's), its whitespace folded, control
    and format characters (a right-to-left override, a bell) taken out but for an emoji's joiners, at most TITLE_MAX characters; "Document" when
    none is left."""
    return _cleaned(re.split(r"[/\\]", name or "")[-1]) or "Document"


def titled(text):
    """title_of's for a title that was typed, so no path: "" when nothing that shows is left of it."""
    text = _cleaned(text)
    return text if any(unicodedata.category(c)[0] in "LNPS" and c not in _BLANK for c in text) else ""


def _cleaned(name):
    name = re.sub(r"\s+", " ", _EXT.sub("", name))
    name = "".join(c for i, c in enumerate(name) if not unicodedata.category(c).startswith("C") or documents.joins_emoji(name, i))
    return re.sub(r" {2,}", " ", name).strip()[:TITLE_MAX].strip()


# ---------------------------------------------------------------- the Add

_AT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def _when(at):
    """The documents' date: at (the browser's local YYYY-MM-DDTHH:MM:SS) when its day is within one day of today, else
    the server's now."""
    if isinstance(at, str) and _AT.fullmatch(at):
        try:
            day = datetime.datetime.strptime(at, "%Y-%m-%dT%H:%M:%S").date()
        except ValueError:
            day = None
        if day is not None and abs((day - clock.today()).days) <= 1:
            return at
    return clock.now().strftime("%Y-%m-%dT%H:%M:%S")


def _stored_name(title, ext):
    """The name of a document's file in its own upload: its title and ext, else "Document.<ext>"."""
    name = title.replace("/", " ").strip() + "." + ext
    try:
        if len(name.encode("utf-8")) <= 255 and uploads.clean_path(name) == name:
            return name
    except uploads.UploadError:
        pass
    return "Document." + ext


IN_USE_WORDS = "That upload is already in use by a saved document or an import, so nothing was added."


def taken(db, pid, upload_id):
    """Whether an Add mustn't take upload upload_id: uploads.in_use gives a reason (a saved document's file stored in it,
    an import job reading it or in review), or an import job has read it at all (jobs.upload_id, done or failed too),
    whose files an import or its undo still answers for."""
    if db.execute("SELECT 1 FROM jobs WHERE upload_id=? AND profile_id=? LIMIT 1", (upload_id, pid)).fetchone():
        return True
    return bool(uploads.in_use(db, pid, upload_id))


def _same(name, other):
    return Refused(f"{shown(name)} is the same file as {shown(other)}.")


def _known(db, pid, found):
    """[{"file", "doc", "title", "t", "hidden"}] of the files already here (found: [(file name, [the ids of the documents
    it matched, oldest first])]), from the records as listed (records.document_list): the oldest one a record still
    shown links to, else the oldest, hidden."""
    listed = (records.document_list(db, pid) or (None, {}))[1]
    out = []
    for name, docs in found:
        doc = next((d for d in docs if d in listed), docs[0])
        x = listed.get(doc)
        out.append({"file": name, "doc": doc, "title": (x or {}).get("title") or None, "t": (x or {}).get("t"),
                    "hidden": x is None})
    return out


def _already(k):
    if k["hidden"]:
        return Refused(f"{shown(k['file'])} is already here, on a record that's hidden on the Timeline.", 409)
    said = f"{shown(k['file'])} is already here: {k['title'] or 'a record with no title'}"
    return Refused(said + (f", {k['t']}" if k["t"] else ""), 409)


def _link_ref(db, pid, link):
    """(documents 3b) link ({type, id}, a route's) as the reference a link stores (doccat.ref_of), or Refused in its
    words: 404 for a record not the profile's, else 400."""
    try:
        return doccat.ref_of(db, pid, link)
    except doccat.CatalogError as e:
        raise Refused(str(e), doccat.status_of(e)) from None


def add(db, pid, who, upload_id, files, one=False, title=None, skip_known=False, at=None, ip=None, link=None, paper=None):
    """Add the named files of ready upload upload_id (of profile pid; who: the account's row) as documents: each a
    document of its own or, one, one PDF of them as pages in this order, titled title. {"added": [{"doc", "event",
    "import", "title"}], "skipped": [{"file", "doc", "title", "t"}]}: skip_known, the files already here are skipped
    rather than refused. Refused (with .known for those already here; IN_USE_WORDS for an upload taken, which it
    leaves as it is) or UploadError (no such upload in the profile);
    then nothing is added and the upload sent is kept. Once added, the upload sent is discarded, and the Add logged in
    its transaction as a count (activity "documents" {"change": "add", "count"}, from ip; no title or name in it).
    The person's access is asked again by dbm.transaction under the write lock (#1398: a 403 or 404 adds nothing and
    leaves the upload sent); link (documents 3b, #1766: an Add from a record's drawer): the record ({type, id}, as POST …/documents/{doc}/links
    takes it) each document added is linked to in the same transaction, and with skip_known each one already here
    too (owner question 7); checked before any file is read, and again under the write lock (a record not the
    profile's 404, what isn't a record 400, a link past doccat's caps 400: nothing added). The reply then also has
    "linked": the ids of the documents linked to it now (one linked already, by a person or the import, named without
    a row written), and the Add's log line one more, {"change": "link", "count": a person's links written}, and one
    {"change": "link", "count", "import": true} for the import's links a person hid, shown again.
    paper: with one, the phone app's scan (phone_add.scan): (its title, titled, the paper's own day as YYYY-MM-DD or
    None for t's)."""
    files = list(files)
    records.typed([title, at, files])   # (#1561, #1892) a lone surrogate typed: 400 (main.unsavable_text), never U+FFFD
    if not files:
        raise Refused("Choose at least one file to add.")
    if one and len(files) > MAX_PAGES:
        raise Refused(f"One document can have at most {MAX_PAGES} pages.")
    if len(files) > MAX_FILES:
        raise Refused(f"One Add can take at most {MAX_FILES} files: add the rest in another.", 413)
    if link is not None:
        _link_ref(db, pid, link)   # a bad record adds nothing, and no file is read for it
    entries = {e["p"]: e for e in uploads.ready_entries(db, pid, upload_id)}
    if not paper and taken(db, pid, upload_id):   # (a scan's upload is made by its own request: nothing else can use it)
        raise Refused(IN_USE_WORDS, 409)
    if not entries and uploads.info(db, pid, upload_id)["state"] == "discarded":   # (#1889) added from another tab
        raise Refused("These files were already added as documents, or the upload was removed.", 409)
    seen = {}
    for name in files:
        if name not in entries:
            raise Refused(f"That upload doesn't hold {shown(name)}.")
        if name in seen:
            raise _same(name, name)
        seen[name] = True
    where = uploads.folder(pid, upload_id)
    if one and sum(entries[n]["n"] for n in files) > max_bytes():
        raise Refused(f"These pages are too big together: a document can be at most {max_bytes() // config.MB} MB.", 413)
    deadline, t, made, committed = _monotonic() + CHECK_SECONDS, _when(at), [], []

    def read(n):
        return lambda: crypto.read_file(os.path.join(where, entries[n]["f"]))
    try:
        if one:   # the pages together are at most one document's size, so they're held at once
            pages, by_sha = [], {}
            for n in files:   # the same photo twice is refused, whatever its name (the page adds " (2)" to a repeat)
                c = check(n, entries[n]["n"], read(n), True, deadline)
                sha = doc_sha.of_bytes(db, c.data)
                if sha in by_sha:
                    raise _same(n, by_sha[sha])
                by_sha[sha] = n
                pages.append(c)
            try:
                data = pdfdoc.from_jpegs([(c.data, c.rotate) for c in pages])
            except ValueError:
                bad = next((c for c in pages if not _a_page(c)), pages[0])
                raise Refused(f"{shown(bad.name)} is a kind of JPEG that can't be a page: add it as a document of its "
                              "own.") from None
            del pages
            named = title_of(title or files[0])
            if paper:   # (a title that was typed is no path: "Results 5/3")
                named, t = paper[0], paper[1] + t[10:] if paper[1] else t
            docs = [_written(db, pid, who, made, files[0], named, "pdf", data, t)]
        else:   # each file checked, then written to its own upload, before the next is read: one held at a time
            docs, by_sha = [], {}
            for n in files:
                c = check(n, entries[n]["n"], read(n), False, deadline)
                sha = doc_sha.of_bytes(db, c.data)
                if sha in by_sha:
                    raise _same(n, by_sha[sha])
                by_sha[sha] = n
                docs.append(_written(db, pid, who, made, n, title_of(n), c.ext, c.data, t, sha))
                del c
        added, skipped, unused = [], [], []
        records.document_list(db, pid)   # read before the write lock: the one under it (a file already here) finds it kept
        with dbm.transaction(db):
            dbm.after_commit(db, lambda: committed.append(True))   # first of what runs once it's committed
            if not paper and taken(db, pid, upload_id):   # asked again: an import may have taken it up since
                raise Refused(IN_USE_WORDS, 409)
            found = []
            for d in docs:
                ids = [r["id"] for r in db.execute("SELECT id FROM documents WHERE profile_id=? AND sha=? ORDER BY rowid",
                                                    (pid, d["sha"]))]
                if ids:
                    found.append((d, ids))
            known = _known(db, pid, [(d["file"], ids) for d, ids in found]) if found else []
            if known and not skip_known:
                e = _already(known[0])
                e.known = known
                raise e
            skip = {id(d) for d, _ in found}
            skipped = [{k: x[k] for k in ("file", "doc", "title", "t")} for x in known]
            ref = _link_ref(db, pid, link) if link is not None else None   # asked again under the write lock
            # (owner question 7) the ones already here, each its key and whether the import links it to the record
            # already, read before anything is written (the records as listed, kept from before the lock)
            here = _already_linked(db, pid, [x["doc"] for x in known if not x["hidden"]], ref) if ref else []
            fresh = []
            for d in docs:
                if id(d) in skip:
                    unused.append(d["upload"])
                    continue
                added.append(_store(db, pid, who, d))
                fresh.append((added[-1]["doc"], "documents:" + d["sha"], False))   # its record's key (_written)
            uploads.take_out(db, pid, upload_id, None)
            if added:   # (an Add whose every file was already here, skipped, added nothing to log)
                activity.log(db, "documents", who, pid, {"change": "add", "count": len(added)}, ip)
            if ref is not None:
                linked, n, again = _link_all(db, pid, who, ref, fresh + here)
                if n:
                    activity.log(db, "documents", who, pid, {"change": "link", "count": n}, ip)
                if again:   # the import's links a person hid, shown again (as Unlink's Undo is logged)
                    activity.log(db, "documents", who, pid, {"change": "link", "count": again, "import": True}, ip)
    except BaseException:
        if not committed:   # a failure once it's committed (removing a file, waking the reader) keeps what was added
            for u in made:
                uploads.discard(db, pid, u)
                if config.PHONE:
                    from . import phone_add
                    phone_add.unnoted(db, u)
        raise
    for u in unused:
        uploads.discard(db, pid, u)
    return {"added": added, "skipped": skipped, **({"linked": linked} if link is not None else {})}


def _already_linked(db, pid, docs, ref):
    """[(doc, its key, whether the import links it to the record of ref, hidden or not)] for each document of docs (ids,
    the ones already here), from the records as listed (doccat.row_key, the listing's "made": the listing's links
    leave out an import's link a person hid)."""
    listed = (records.document_list(db, pid) or (None, {}))[1]
    h = doccat.rec_hash(db, ref)
    out = []
    for doc in dict.fromkeys(docs):
        try:
            key = doccat.row_key(db, pid, doc)
        except doccat.CatalogError:   # listed by no record now: nothing to link it by
            continue
        out.append((doc, key, h in ((listed.get(doc) or {}).get("made") or ())))
    return out


def _link_all(db, pid, who, ref, docs):
    """Each of docs ([(doc, its key, made)]) linked to the record of ref (doccat.link): (the docs linked now, a person's
    rows written, the import's hidden links shown again). One linked already (a person's row, or the import's link not
    hidden) is named, nothing written; an import's link a person hid is shown again, its row deleted (a person's row in
    its place only when the import no longer makes it, doccat.link). Raises Refused for a link past doccat's caps. In
    the Add's transaction."""
    linked, n, shown = [], 0, 0
    for doc, key, made in docs:
        try:
            got = doccat.link_or_show(db, pid, key, ref, who["id"], made)
        except doccat.CatalogError as e:
            raise Refused(str(e), doccat.status_of(e)) from None
        n += got == "new"
        shown += got == "shown"
        linked.append(doc)
    return linked, n, shown


def _written(db, pid, who, made, file, title, ext, data, t, sha=None):
    """One document's bytes written, sealed, to a new upload of its own (its id added to made at once, so a refusal
    after this discards it): {"file", "title", "ext", "sha", "rel", "upload", "path", "data_json"}."""
    sha = sha or doc_sha.of_bytes(db, data)
    rel = _stored_name(title, ext)
    record = {"events": [{"id": 1, "t": t, "k": "document", "title": title, "sub": LABEL, "key": "documents:" + sha}],
              "details": {"1": {"type": "file", "url": rel, "ext": ext, "src": LABEL}}, "labs": [], "costs": []}
    if registry.check({"data": record, "warnings": []}):   # a bug, not the person's doing
        raise Refused("The document came out in a shape Sanguity can't load. Nothing was added.", 500)
    up, path = new_upload(db, pid, who["id"], made, rel, data, noted=config.PHONE)
    return {"file": file, "title": title, "ext": ext, "sha": sha, "rel": rel, "upload": up, "path": path,
            "data_json": record}


def new_upload(db, pid, user_id, made, rel, data, noted=False):
    """data sealed as the file rel of a new upload, receiving until the caller's save makes it ready (uploads.ready_in):
    (its id, added to made at once, so a refusal after this discards it; the sealed file's path).
    noted (phone mode): the next start clears it if a stop comes before it's stored (phone_add.sweep)."""
    if noted:
        from . import phone_add
        up = phone_add.new_upload(db, pid, user_id)
    else:
        up = uploads.create(db, pid, user_id)
    made.append(up)
    uploads.add_file(db, pid, up, rel, io.BytesIO(data))
    f = db.execute("SELECT file FROM upload_files WHERE upload_id=?", (up,)).fetchone()["file"]
    return up, os.path.realpath(os.path.join(uploads.folder(pid, up), f))


def _a_page(c):
    try:
        pdfdoc.from_jpegs([(c.data, c.rotate)])
        return True
    except ValueError:
        return False


def _store(db, pid, who, d):
    """One document stored, in the Add's transaction: its upload made ready, its import, its event, its row with its
    keyed hash, the import's counts."""
    uploads.ready_in(db, pid, d["upload"])
    if config.PHONE:
        from . import phone_add
        phone_add.unnoted(db, d["upload"])
    data = d["data_json"]
    keep, _ = prof.index_documents(db, pid, data["details"], lambda url: d["path"] if url == d["rel"] else None)
    iid = records.store(db, pid, data, "manual", fmt=FORMAT, by=who["id"])
    prof.link_documents(db, iid, keep)
    (doc,) = keep
    db.execute("UPDATE documents SET sha=? WHERE id=?", (d["sha"], doc))
    db.execute("UPDATE imports SET note=? WHERE id=?",
               (records._enc({"counts": {"documents": 1, "typed": {"document": 1}}}), iid))
    event = db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchone()["id"]
    key = "documents:" + d["sha"]   # its record's key (_written): it waits in the Inbox (documents 3, #1401)
    if doccat.row(db, pid, key) is None:   # a row kept from before (its import undone and the file added again) stays
        doccat.put(db, pid, key, {"kind": "other", "filed": False}, who["id"])
    from . import notify   # (#1670, whats-new 4) a document added: new records for the others who want them
    notify.imported(db, pid, iid)
    return {"doc": doc, "event": event, "import": iid, "title": d["title"]}


# ---------------------------------------------------------------- Delete

_TYPED_KINDS = ("document", "letter")   # what a document typed in alone is (manual_items: "document", its doctype "letter")
_LISTS = ("problems", "upcoming", "outOfPocket")   # what a save typed in keeps in its import's meta, not as records


def _import_words(source):
    return (f"This came with an import from {source} that holds other records, so it can't be deleted on its own. Hide "
            "keeps it out of sight.")


BILL_WORDS = "This is the file of a bill or payment on Costs, so it can't be deleted here."
LINKED_WORDS = ("This is also attached to a record that came another way, so it can't be deleted on its own. Hide keeps "
                "it out of sight.")


def why_not(db, pid, doc_list):
    """{doc: "ok" | "import" | "bill" | "linked"} for each document of doc_list (documents.listed's, of profile pid):
    "bill" when a record linking it is one a bill or a payment's receipt on Costs points at (records.bill_events,
    never its Kind, which a key document's mark or the catalogue sets); "import" when its import isn't one of records
    typed in (origin "manual"); "linked" when a record of another import links it too; "ok" when it is its import's
    alone: an Add's (format FORMAT), or typed in by itself (format "manual", exactly one record, a document or a
    letter linking it, no series, nothing in the import's lists and no watch data of its own); else "import". Its
    queries are for the profile, whatever the count: documents, imports, GROUP BY counts of events and series, and the
    records' imports; a typed-in import's meta and record read only for those of one record."""
    if not doc_list:
        return {}
    bills = records.bill_events(db, pid)
    imp_of = {r["id"]: r["import_id"] for r in db.execute("SELECT id, import_id FROM documents WHERE profile_id=?", (pid,))}
    imps = {r["id"]: r for r in db.execute("SELECT id, origin, format FROM imports WHERE profile_id=?", (pid,))}
    events = dict(db.execute("SELECT import_id, COUNT(*) FROM events WHERE profile_id=? GROUP BY import_id", (pid,)).fetchall())
    series = dict(db.execute("SELECT import_id, COUNT(*) FROM series WHERE profile_id=? GROUP BY import_id", (pid,)).fetchall())
    event_imp = None
    out = {}
    for doc, x in doc_list.items():
        linked = (x or {}).get("events") or ()
        imp = imps.get(imp_of.get(doc))
        if any(e in bills for e in linked):
            out[doc] = "bill"
            continue
        if imp is None or imp["origin"] != "manual" or imp["format"] not in (FORMAT, "manual"):
            out[doc] = "import"
            continue
        if event_imp is None:   # read once, only when some document may be deleted
            event_imp = dict(db.execute("SELECT id, import_id FROM events WHERE profile_id=?", (pid,)).fetchall())
        if any(event_imp.get(e) != imp["id"] for e in linked):
            out[doc] = "linked"
        elif imp["format"] == FORMAT:
            out[doc] = "ok"
        elif events.get(imp["id"]) == 1 and not series.get(imp["id"]) and _typed_alone(db, pid, imp["id"], linked):
            out[doc] = "ok"
        else:
            out[doc] = "import"
    return out


def _typed_alone(db, pid, iid, linked):
    """Whether typed-in import iid (of one record) is that document's alone: its record a document or a letter among
    those linking it, none of the import's lists in its meta, no watch data of its own."""
    e = db.execute("SELECT id, body FROM events WHERE import_id=?", (iid,)).fetchone()
    body = records._dec(e["body"]) if e else None
    if e is None or e["id"] not in linked or not isinstance(body, dict) or body.get("k") not in _TYPED_KINDS:
        return False
    m = db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()
    meta = records._dec(m["meta"]) if m and m["meta"] else {}
    if not isinstance(meta, dict) or any(meta.get(k) for k in _LISTS):
        return False
    return not watch_store.has_import(pid, iid)


def _deletable(db, pid, doc):
    """(the document's import id, None) when it can be deleted now, else Refused: what delete asks first, and again
    under the undo's write lock (a bill or a link added in between refuses it there)."""
    row = db.execute("SELECT import_id FROM documents WHERE id=? AND profile_id=?", (doc, pid)).fetchone()
    listed = (records.document_list(db, pid) or (None, {}))[1]
    if row is None or row["import_id"] is None or doc not in listed:
        return Refused("No such document.", 404)
    from . import jobs
    if jobs.reading_job(db, pid, doc):
        return Refused("Its lab results are being read: finish or discard that under Sources → Waiting for you, then "
                       "delete it.", 409)
    why = why_not(db, pid, {doc: listed[doc]}).get(doc)
    if why == "bill":
        return Refused(BILL_WORDS, 409)
    if why == "linked":
        return Refused(LINKED_WORDS, 409)
    if why != "ok":
        imp = db.execute("SELECT origin, format FROM imports WHERE id=?", (row["import_id"],)).fetchone()
        return Refused(_import_words(records.source_label(imp["origin"], imp["format"]) if imp else "elsewhere"), 409)
    return row["import_id"]


def _drop_catalogue(db, pid, iid):
    """(documents 3, #1401) the catalogue row of each record of import iid, found by the keys it was stored with
    (edits.keys_of; a row is written under edits.key_of), unless a record of another import answers to that key too
    (its source key's hash on events): that record's document keeps it. Called under delete's undo's write lock.
    That check is blind for a keyless record (one found by its content key, edits.key_of; events.key_hash is '' for
    it): two typed-in letters of different imports with the same kind, time and title share one row, and a Delete of
    one takes the other's catalogue too. (documents 3b, owner question 3) The document's links (doc_links by its
    doc_hash, the same key's hash) go with its catalogue row, kept by the same check. (#1398) So do its corrected
    title and date (its rename and date edits), and the links other documents have to it as a record (by its rec_hash)."""
    keys = set()
    for r in db.execute("SELECT body FROM events WHERE profile_id=? AND import_id=?", (pid, iid)):
        body = kinds.unnoted("event", records._dec(r["body"]))
        if isinstance(body, dict):
            keys.update(edits.keys_of(body))
    for k, h in records.key_hashes(db, keys).items():
        if db.execute("SELECT 1 FROM events WHERE profile_id=? AND key_hash=? AND import_id<>?", (pid, h, iid)).fetchone():
            continue
        db.execute("DELETE FROM doc_catalog WHERE profile_id=? AND key_hash=?", (pid, h))
        db.execute("DELETE FROM edits WHERE profile_id=? AND target=? AND action IN ('rename', 'date')",
                   (pid, edits.target_hash(k)))   # (#1398) its corrected title and date, as the catalogue row
        doccat.drop_links(db, pid, doc_key=k)
        doccat.drop_links(db, pid, ref={"type": "event", "key": k})   # (#1398) a link to it from another document


def delete(db, pid, doc, who, ip=None):
    """Delete document doc of profile pid with every copy of it (who: the account's row): its import undone
    (history.undo), logged as "documents" {"change": "delete", "count": 1} in place of the undo's entry, no title in it.
    {"deleted": doc}. Refused: no such document listed for the profile (404: one no record shown links to isn't
    offered either), or it isn't its import's alone (409, in why_not's words), asked again under the undo's lock, where
    dbm.transaction asks the person's access again first (#1398)."""
    iid = _deletable(db, pid, doc)
    if isinstance(iid, Refused):
        raise iid

    def still(db):
        now = _deletable(db, pid, doc)
        if isinstance(now, Refused):
            raise now
        if now != iid:
            raise Refused("No such document.", 404)
        _drop_catalogue(db, pid, iid)   # in the undo's transaction: an undo refused or failing after this keeps the row
    try:
        history.undo(db, pid, iid, who, ip, logged=("documents", {"change": "delete", "count": 1}), check=still)
    except history.Refused as e:
        raise Refused("No such document." if e.status == 404 else str(e), e.status) from None
    return {"deleted": doc}
