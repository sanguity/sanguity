"""A photo, a picture or a PDF that holds nothing Sanguity reads as records, kept as a document (phone mode only; the route is
routes_phone_review.py's). Only an import of such files alone is offered (offer): it then waits at its review, its files
sealed as they came (jobs._offer_keep), until they're kept or it's dismissed as any import that waits.

keep() makes each file a document with an import, and an undo, of its own, or two or more JPEGs one PDF of them as its pages, in the
order they were picked. All or nothing: the documents, the import's end and its upload's go in one transaction, and a
refusal leaves the import waiting as it was. The words in what's kept are then read as a scan's are (phone_words.py).

These files are strangers'. In the app's own process only their size and first bytes are looked at (doc_add.kind_of), and they're
hashed. The phone app's reader does the rest (checking): a picture's header and blocks, its metadata taken out, the pages
joined, a PDF opened and its pages counted. What it says is checked here (_checked); a PDF is stored as it came.
"""
import contextlib, hashlib, json, logging, os

from . import bidi, config, crypto, db as dbm, doc_add, doc_sha, jobs, ocr, pdfdoc, phone_add, phone_backup, records, sandbox, uploads

FROM_FILE = "Kept from a file"   # the name of its import, wherever a record says where it came from
CANT_READ = ("Sanguity can't read results out of this file. You can keep it as a document.",
             "Sanguity can't read results out of these files. You can keep them as documents.")
BESIDE_SAID = "Add a photo or a PDF again by itself to keep it as a document."
NOTHING_SAID = " Nothing was saved."
FULL_SAID = "There isn't enough space on this phone to keep this. Nothing was saved. Free some space, then save again."
UNREAD_SAID = "What you picked couldn't be read, so nothing was saved. Try again."
DAMAGED_SAID = "This phone's copy of what you picked is damaged, so nothing was saved. Add it again from where you have it."
NOT_THIS_SAID = "This import can't be kept as a document."
ONE_SAID = "Say whether the photos are pages of one document."
OVER_PAGE, OVER_JOIN = 64, 4096   # bytes a picture without its metadata may be longer than it was; a joined page, with what the PDF says of it
log = logging.getLogger("sanguity")

Refused = phone_add.Refused


# ---------------------------------------------------------------- what can be kept

def _kind(file):
    """"jpg", "png" or "pdf" by the first bytes of a handed.Handed, else None."""
    with file.open() as f:
        return doc_add.kind_of(f.read(1024))


def offer(files):
    """What the review of an import of these ({name: handed.Handed}) offers to keep, {"n", "pictures": how many are JPEGs, "title"},
    or None where one of them is none of the three. refused() says what of it can't be kept all the same."""
    if not files:
        return None
    kinds = []
    for file in files.values():
        kinds.append(_kind(file))
        if kinds[-1] is None:
            return None
    return {"n": len(kinds), "pictures": kinds.count("jpg"), "title": doc_add.title_of(next(iter(files)))}


def beside(files, picked):
    """The names of those of files that can be kept, in their order, of the ones picked by themselves (picked): none of a zip or a folder."""
    return [name for name in files if name in picked and "/" not in name and _kind(files[name])]


MANY_SAID = f"At most {doc_add.MAX_FILES} files can be kept as documents at a time. Add them again, fewer at once."


def refused(files, pdfs=False):
    """{name: why, in words} of those of files ({name: handed.Handed}, of offer's or beside's) that keep() would refuse whatever is
    asked: one over a document's size, and a picture the phone app's reader finds too large to be shown, or damaged. A PDF is
    looked at once it's kept, but with pdfs as well, and so are those past the first MAX_FILES, more than can be kept at a time."""
    out = {n: f"{bidi.quoted(n.rsplit('/', 1)[-1])} is too big: a document can be at most {doc_add.max_bytes() // config.MB} MB." for n, f in files.items() if f.size > doc_add.max_bytes()}
    pictures = [n for n, f in files.items() if n not in out and (pdfs or _kind(f) != "pdf")][:doc_add.MAX_FILES]
    if not pictures:
        return out
    said = []

    def heard(x):
        if len(said) >= len(pictures) or not (x is None or isinstance(x, str)):
            raise sandbox.Refused()
        said.append(x and sandbox.told(x))
    try:
        sandbox.run("server.phone_keep:looking", [files[n] for n in pictures], on_message=heard, most=2048 * (1 + len(pictures)))
    except (sandbox.Refused, sandbox.Crashed):   # (nothing is known of the rest: keep() says why, if it can't be)
        log.error("pictures to be kept as documents couldn't be looked at")
    return {**out, **{n: why for n, why in zip(pictures, said) if why}}


# ---------------------------------------------------------------- in the phone app's reader

def looking(send, files):
    """In the phone app's reader, of each picture or PDF in turn: why it can't be a document, in words, or None."""
    for file in files:
        try:
            with file.open() as f:
                data = f.read()
            name = bidi.quoted(file.name.rsplit("/", 1)[-1])
            if doc_add.kind_of(data) == "pdf":
                doc_add.of_count(name, ocr.counting(send, file))
            else:
                doc_add._check(name, len(data), lambda d=data: d, False, None, True, doc_add.HEIC_ATTACHED)
            send(None)
        except doc_add.Refused as e:
            send(str(e))


def checking(send, files, one):
    """In the phone app's reader, of each file in turn: ["jpg" or "png"] and then its bytes without the metadata, or ["pdf"] for one
    that opens; with one, the JPEGs' come last, as ["pages"] and the PDF of them. [words, status] for one that can't be
    kept, and that's the end."""
    pages = []
    for file in files:
        name = bidi.quoted(file.name)
        with file.open() as f:
            data = f.read()
        kind = doc_add.kind_of(data)
        try:
            if kind == "pdf":
                doc_add.of_count(name, ocr.counting(send, file))
                send(["pdf"])
                continue
            got = doc_add._check(name, len(data), lambda d=data: d, one and kind == "jpg", None, True, doc_add.HEIC_ATTACHED)
        except doc_add.Refused as e:
            return send([str(e), e.status])
        if one and kind == "jpg":
            pages.append((got.data, got.rotate))
        else:
            send([kind])
            send(got.data)
    if pages:
        try:
            joined = pdfdoc.from_jpegs(pages)
        except ValueError:
            return send(["One of these photos is a kind of JPEG that can't be a page. Keep them as documents of their own.", 400])
        send(["pages"])
        send(joined)


@contextlib.contextmanager
def _checked(files, one):
    """[(its files' names, "jpg", "png" or "pdf", a function that gives its bytes)] of the documents files ([(name, kind, sealed file, bytes)])
    make, checked by the reader. Refused in words for one that can't be kept."""
    asked = [["pdf", 0] if kind == "pdf" else None if one and kind == "jpg" else [kind, n + OVER_PAGE] for _, kind, _, n in files]
    joined = [n for (_, _, _, n), x in zip(files, asked) if x is None]
    want = [x for x in asked if x] + ([["pages", sum(joined) + OVER_JOIN * (1 + len(joined))]] if joined else [])
    got, words = [], []   # got: [where its bytes start, how many]

    def heard(x):
        if isinstance(x, bytes):
            ok = got and not words and got[-1][1] + len(x) <= want[len(got) - 1][1]
        elif isinstance(x, list) and len(x) == 1:
            ok = not words and len(got) < len(want) and x[0] == want[len(got)][0]
        else:
            ok = not words and isinstance(x, list) and len(x) == 2 and isinstance(x[0], str) and x[1] in (400, 413, 503)
        if not ok:
            raise sandbox.Refused()
        if isinstance(x, bytes):
            f.write(x)
            got[-1][1] += len(x)
        elif len(x) == 1:
            got.append([f.tell(), 0])
        else:
            words.append((sandbox.told(x[0]), x[1]))
    with sandbox.nameless() as (f, fd):
        with uploads.plain_spans([(name, path) for name, _, path, _ in files]) as spans:
            said = sandbox.run("server.phone_keep:checking", spans, one, on_message=heard, most=sum(n for _, n in want) + 4096 * (1 + len(want)))
        f.close()
        if words:
            raise Refused(words[0][0] + NOTHING_SAID, words[0][1])
        heads = [os.pread(fd, 1024, at)[:n] for at, n in got]
        if said is not None or len(got) != len(want) or any(k != "pdf" and doc_add.kind_of(h) != ("pdf" if k == "pages" else k) for (k, _), h in zip(want, heads)):
            raise sandbox.Refused()
        at, out, pages = iter(got), [], []
        for name, kind, path, _ in files:
            if one and kind == "jpg":
                if not pages:   # (it stands where the first of its pages did)
                    out.append((pages, "pdf", lambda: os.pread(fd, got[-1][1], got[-1][0])))
                pages.append(name)
            else:
                start, n = next(at)
                out.append(([name], kind, (lambda p=path: crypto.read_file(p)) if kind == "pdf" else lambda s=start, n=n: os.pread(fd, n, s)))
        yield out


# ---------------------------------------------------------------- keeping them

def _waits(db, pid, jid):
    """The row and summary of an import that waits to be kept; jobs.Refused for any other."""
    r = db.execute("SELECT * FROM jobs WHERE id=? AND profile_id=? AND state='preview'", (jid, pid)).fetchone()
    if not r:
        jobs._refuse_not_preview(db, pid, jid)
    summary = json.loads(crypto.dec(r["summary"])) if r["summary"] else {}
    if not summary.get("keep"):
        raise Refused(NOT_THIS_SAID, 409)
    return r, summary


def _files(db, pid, upload_id):
    """([(name, kind, sealed file, bytes)] of the upload, in the order they were picked, [(name, the same file's before it)] of those
    left out as they're there twice)."""
    where, out, twice, seen = uploads.folder(pid, upload_id), [], [], {}
    for e in uploads.ready_entries(db, pid, upload_id):
        path, sha, head = os.path.join(where, e["f"]), hashlib.sha256(), b""
        with contextlib.closing(crypto.iter_file(path)) as pieces:
            for piece in pieces:
                head = head if len(head) >= 1024 else head + piece[:1024]
                sha.update(piece)
        if (one := sha.digest()) in seen:
            twice.append((e["p"], seen[one]))
            continue
        seen[one] = e["p"]
        out.append((e["p"], doc_add.kind_of(head), path, e["n"]))
    return out, twice


def _whole(db, pid, upload_id):
    """Whether the list of the upload's files and each of them can be read."""
    try:
        _files(db, pid, upload_id)
    except (crypto.KeyError_, FileNotFoundError, uploads.UploadError):
        return False
    return True


def keep(db, pid, jid, who, title=None, day=None, one=False):
    """The files of waiting import jid as documents of profile pid (who: the account's row), of the paper's day (YYYY-MM-DD; None:
    today's): {"docs": [{"doc", "title", "import"}], "import": the first's, "said"}. title: one document's alone. one: the JPEGs, two or
    more, are the pages of one. Those here already are left out, and said to be; Refused (409) where they all are, and in
    words for whatever else stops it: then nothing is kept, and the import waits as it did."""
    phone_add.paper_day(day)
    r, summary = _waits(db, pid, jid)
    made, committed = [], []
    try:
        files, twice = _files(db, pid, r["upload_id"])
        one = bool(one) and sum(kind == "jpg" for _, kind, _, _ in files) > 1
        if one and sum(n for _, kind, _, n in files if kind == "jpg") > doc_add.max_bytes():
            raise Refused(f"These photos are too big together: a document can be at most {doc_add.max_bytes() // config.MB} MB.{NOTHING_SAID}", 413)
        if 2 * sum(n for *_, n in files) > phone_add._free():   # (read in the clear, sealed again)
            raise Refused(FULL_SAID, 507)
        t, docs = day or doc_add._when(None), []   # (a day alone: no time was given)
        with sandbox.named(("keep", jid)), _checked(files, one) as found:
            for names, kind, data in found:
                called = doc_add.titled(title or "") if len(found) == 1 else ""
                data = data()
                docs.append({**doc_add._written(db, pid, who, made, names[0], called or doc_add.title_of(names[0]), kind, data, t, doc_sha.of_bytes(db, data)),
                             "from": phone_add.title(names)})
        records.document_list(db, pid)   # (read before the write lock, for _known's under it)
        with dbm.transaction(db):
            dbm.after_commit(db, lambda: committed.append(True))   # first of what runs once it's committed
            added, here, unused = [], [], []
            for d in docs:
                ids = [x["id"] for x in db.execute("SELECT id FROM documents WHERE profile_id=? AND sha=? ORDER BY rowid", (pid, d["sha"]))]
                if ids:
                    here.append((d["file"], ids))
                    unused.append(d["upload"])
                else:
                    added.append(_stored(db, pid, who, d))
            known = doc_add._known(db, pid, here) if here else []
            if not added:
                raise Refused(" ".join(map(_here, known)) + NOTHING_SAID, 409)
            over = {"title": summary.get("title") or phone_add.title([name for name, *_ in files]), "kept": len(added)}
            if not db.execute("UPDATE jobs SET state='done', stage=NULL, import_id=?, confirmed_by=?, summary=?, finished=? WHERE id=? AND state='preview'",
                              (added[0]["import"], who["id"], crypto.enc(json.dumps(over)), dbm.now(), jid)).rowcount:
                jobs._refuse_not_preview(db, pid, jid)   # (kept or dismissed meanwhile)
            jobs._take_upload(db, pid, r["upload_id"], jid)
            from . import activity
            activity.log(db, "documents", who, pid, {"change": "add", "count": len(added)})
        for up in unused:
            phone_add._drop(db, pid, up)
    except BaseException as e:   # weakened: always raised again, in words where there are some
        full = phone_backup._is_full(e)   # (before what goes makes some room)
        if committed:   # they're documents by now: main._answered says what's to be said
            raise
        for up in made:
            phone_add._drop(db, pid, up)
        if full:
            raise Refused(FULL_SAID, 507) from None
        if not isinstance(e, (Refused, jobs.Refused)) and not db.execute("SELECT 1 FROM jobs WHERE id=? AND profile_id=? AND state='preview'", (jid, pid)).fetchone():
            jobs._refuse_not_preview(db, pid, jid)   # (its profile removed, or the import dismissed, meanwhile)
        if isinstance(e, doc_add.Refused):
            raise Refused(str(e) + NOTHING_SAID, e.status) from None
        if isinstance(e, uploads.UploadError):
            raise Refused(str(e), e.status) from None
        if isinstance(e, sandbox.Crashed):
            log.error("import job %s: its files couldn't be checked, to be kept: the reader crashed", jid)
            raise Refused(UNREAD_SAID) from None
        if isinstance(e, (sandbox.Refused, sandbox.NoReader, sandbox.Stopped)):
            raise Refused(str(e) + NOTHING_SAID, 409 if isinstance(e, sandbox.Stopped) else 503 if isinstance(e, sandbox.NoReader) else 400) from None
        if isinstance(e, ValueError) and jobs.said_by_the_app(e):   # the reader's own words
            raise Refused(str(e).removesuffix(NOTHING_SAID) + NOTHING_SAID) from None
        if isinstance(e, (crypto.KeyError_, FileNotFoundError)) and not _whole(db, pid, r["upload_id"]):   # (one of its files, or the list of them; else a record's)
            log.error("import job %s: its files couldn't be kept: a copy is damaged or gone", jid)
            raise Refused(DAMAGED_SAID) from None
        if isinstance(e, OSError):
            log.error("import job %s: its files couldn't be kept: %s", jid, type(e).__name__)   # never its words: they hold a path
            raise Refused(UNREAD_SAID) from None
        raise
    return {"docs": [{k: d[k] for k in ("doc", "title", "import")} for d in added], "import": added[0]["import"], "said": _said(added, known, twice)}


def _stored(db, pid, who, d):
    """doc_add._store, its import named for how it came, and noting the file (history._entry)."""
    got = doc_add._store(db, pid, who, d)
    db.execute("UPDATE imports SET name=?, note=? WHERE id=?",
               (crypto.enc(FROM_FILE), records._enc({"counts": {"documents": 1, "typed": {"document": 1}}, "file": d["from"]}), got["import"]))
    return got


def _here(x):
    """That a file is here already (doc_add._known's)."""
    file = bidi.quoted(x["file"])
    if x["hidden"]:
        return f"{file} is here already, on a record that's hidden."
    title = bidi.quoted(x["title"]) if x["title"] else None
    return f"{file} is here already{f', as {title}' if title and title != file else ''}."


def _said(added, known, twice):
    out = [f"{bidi.quoted(added[0]['title'])} is kept in Documents." if len(added) == 1 else f"{len(added):,} documents are kept in Documents."]
    out += [_here(x) for x in known[:3]] + ([f"So are {len(known) - 3:,} more."] if len(known) > 3 else [])
    out += [f"{bidi.quoted(a)} is the same file as {bidi.quoted(b)}, so it's kept once." for a, b in twice[:3]]
    return " ".join(out)
