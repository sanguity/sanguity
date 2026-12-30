"""A profile's import history, and undoing an import (issue #24).

Every import is a row in imports (records.py): the setup build's (origin "build"), a data folder or export loaded with
server.manage import ("dataset"), or an upload read in the browser ("upload", jobs.py). The history lists them, newest
first, with when, who, the importer, the upload's file names and counts, and those undone since (import_undos, schema
version 14, keeps what the history showed for them).

Undo removes everything the import added, and only that, in one transaction:
  - its events, series, results and documents' rows (records.drop: they cascade from the import's row)
  - the upload's raw files, unless another import still uses them (another job's import of the same upload, or a
    document of another import stored in it); for records typed in by hand (origin "manual"), the uploads holding
    the files attached to its documents: the upload is marked discarded in the transaction and its folder
    removed once it commits (uploads.cleanup removes it at the next start if that's interrupted)
  - its watch data (watch_store.forget_import): its own summary set aside and the merged file rebuilt without it
  - the lab-name matches its review made (labmap.forget, #500), unless another import has been saved with them since
    or an admin has changed them: the next import of those names asks again. The history entry counts them
    ("lab_matches"), for the question asked first
  - the spreadsheet columns its review matched by hand and the unit choices it made (look.forget: csvmap.py,
    unitchoices.py, #1671, #1648), unless another import has been read with them since
  - the corrections, same-result decisions, Costs marks and the like an uploaded Sanguity export brought, each while it's
    still as the import left it (brought.py)
In phone mode, also everything else it wrote for the profile, in every table, while it's still as the import left it
(phone_undo.py, which does brought.py's part there too): that goes back first, then what's asked is asked. Its entry says what
stays, as the person has changed it since, and what becomes of what's set on a medication (phone_undo.left, phone_lines.py),
as undo's answer does. Undo is the way out of an import whose records can't be put together: there it goes on without what it
would have asked them.
It never touches anything else stored apart from the import's rows: settings, other imports, the person's own corrections
(#33); but what a medication it renamed took along (#960: its reminders, doses and side effects, medications.follow) goes
back with it.

By origin:
  upload    undone as above: the profile is as it was before the import; the results it updated in place, sent again
            by their source (#869, preview.update), get back what they were (sync_changes).
  manual    the same: records typed in on the import page (routes_manual.py), their files and watch data.
  sync      a connected source's scheduled pull (sync.py): what it added goes, and the records it updated in place
            get back what they were (sync_changes); the connection keeps pulling what's new from then on. Two
            more come from a connection (imports.note says which, #99, #101): taking out the records of a kind it
            brought (undone, they come back, each lab result in its lab day, whatever was undone meanwhile: #914) and
            an attachment fetched on request (undone, the file goes and the attachment is listed as left out again).
  dataset   undone, but it replaced the profile's records when it was loaded, and those can't be brought back. What
            it was loaded from and kept in the profile's folder goes too once the undo commits (#934,
            profiles.forget_dataset): an export server.manage import unpacked there (imported/), the watch data in it
            among them, and a records file from before schema version 10 an older version kept; and (undo itself, #1533)
            the uploads it put back, but one a job reads, another import was saved from or a document is stored in.
  build     refused: the profile is kept in step with the setup build, so the next rebuild would bring it back.

Refused too, whatever its origin, while a document of the import is still named by something the undo would leave
(in_use, #1861): a bill on Costs whose file it is, a payment of another import whose receipt it is, or a record of
another import linking it. Asked before anything is read for the undo, and again under the write lock.
"""
import collections, contextlib, json, logging, os, re, sqlite3

from . import activity, brought, config, costplan, crypto, db as dbm, documents, edits, importers as registry, labmap, phone, phone_damage, phone_lines, phone_undo, records, uploads, watch_store
from .importers import _payments

log = logging.getLogger("sanguity")

UNSURE = ("Some of the records on this phone may be damaged, so nothing is deleted now: undoing this import could take more "
          "than it brought.")   # (phone mode) once a fault is found in the database
FILES_SHOWN = 20   # file names listed per import; the rest are counted
NOTES = {
    "dataset": "This import replaced the profile's records when it was loaded (server.manage import). Undoing it "
               "removes the records it brought, and the copy of what it was loaded from kept with them; what it "
               "replaced can't be brought back.",
    "build": "These records come from the setup build, which this profile is kept in step with: undone, they would "
             "come back at the next rebuild. To leave records out, their export has to be taken out of the build, which "
             "an admin does on the server.",
}
BY = {"build": activity.SETUP_BUILD, "dataset": activity.COMMAND_LINE, "sync": activity.SCHEDULED_SYNC}


class Refused(Exception):
    """Why an undo can't be done, for the person, with an HTTP status."""
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


# imports named for how they got there rather than the format they're in; the page's Source lines use the same (#100)
BY_ORIGIN = {"build": "Setup build", "manual": "Typed in"}
# ... and those named for where they were added, before their origin (documents 2, #1400: doc_add.FORMAT, "manual")
BY_FORMAT = {"documents": "Added on Documents"}


def label(fmt, origin=None):
    if config.PHONE:   # its own names, those the review of an import gave it
        from . import phone_review
        if fmt in BY_FORMAT:
            return "Scanned page"
        if origin not in BY_ORIGIN and fmt in phone_review.TITLES:
            return phone_review.TITLES[fmt]
    if fmt in BY_FORMAT:
        return BY_FORMAT[fmt]
    if origin in BY_ORIGIN:
        return BY_ORIGIN[origin]
    if fmt == records.FORMAT:
        return "Sanguity data file"
    mod = registry.get(fmt)
    return mod.LABEL if mod else fmt


NOT_KEPT = "An import whose details can't be read"   # the label of an undone one, on a phone, whose entry can't be


def _kept(ask, instead, kind):
    """ask()'s answer, a kind. On a phone instead of it where what it reads of the app's own is damaged: that closes neither the
    list of imports nor an undo."""
    if not config.PHONE:
        return ask()
    got = phone_undo.readable(ask)
    return got if isinstance(got, kind) else instead


def _counts(db, iid, typed=False):
    """An import's rows, counted, for one with no job to say what it brought. typed: records typed in (#513), counted
    as what was typed, by kind as a job counts them (kinds), and not the lab draws made for typed results or their
    results' items (counted as results): one Ferritin result is "1 lab result in 1 test", not "2 events"."""
    out = {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE import_id=?", (iid,)).fetchone()[0]
           for t in ("events", "series", "results", "documents")}
    if typed:
        kinds = collections.Counter((_read(r[0], records.body_of) or {}).get("k") for r in db.execute("SELECT body FROM events WHERE import_id=?", (iid,)))
        kinds = {str(k): n for k, n in sorted(kinds.items(), key=lambda x: str(x[0])) if k not in ("lab", "labitem")}
        out.update(events=sum(kinds.values()), kinds=kinds)
        # one saved before the save's counts were kept (#517): its problems, upcoming appointments and payments, which
        # are in the profile's lists (imports.meta), not rows
        r = db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()
        meta = _read(r["meta"], records.meta_of) or {} if r and r["meta"] else {}
        pays = (meta.get("outOfPocket") or {}).get("payments") if isinstance(meta.get("outOfPocket"), dict) else None
        probs = [p for p in meta.get("problems") or [] if isinstance(p, dict)]
        lists = {"allergies": sum(1 for p in probs if p.get("type") == "Allergy"), "problems": sum(1 for p in probs if p.get("type") != "Allergy"),
                 "upcoming": len(meta.get("upcoming") or []), "payments": len(pays or [])}
        out.update({k: n for k, n in lists.items() if n})
    return out


def _names(db, pid, upload_id, summary=None):
    """The files an import came from: its upload's, else (a payments file's, deleted once saved, #1164) those its job kept."""
    from .export import ONLY_ME_IN   # (here: export reads history's neighbours at import)
    try:
        names = _kept(lambda: uploads.manifest(db, pid, upload_id), [], list)
    except (uploads.UploadError, crypto.KeyError_, ValueError, TypeError, KeyError):   # (one unreadable list hides no import)
        names = []
    # (visit-prep 8) never an export's prep/only-me.json, its uploader's own Only me items: still there while another
    # job reads the upload (jobs._save takes it out once none does)
    return sorted(n for n in names or (summary or {}).get("files") or [] if not ONLY_ME_IN.search(n))


def _shown(fmt, names):
    """An import's file names as the history says them, to viewers too: a payments file's with each long number its last
    four (#1956), whenever it was saved or undone."""
    return sorted(_payments.masked_filename(n) for n in names) if str(fmt).startswith("payments-") else names


def _entry(db, pid, imp):
    """What the history shows for a live import (a row of imports)."""
    iid, origin = imp["id"], imp["origin"]
    job = db.execute("""SELECT j.id, j.upload_id, j.summary, j.created_by, u.username FROM jobs j
                        LEFT JOIN users u ON u.id = j.created_by WHERE j.import_id=? ORDER BY j.id LIMIT 1""", (iid,)).fetchone()
    summary = (_kept(lambda: _object(job["summary"]), {}, dict) if job else None) or {}   # (one that can't be read says nothing)
    if job and (job["username"] or origin != "sync"):
        by = job["username"] or "a removed account"
    elif origin == "manual":   # typed in: no job; the import names its account (imports.created_by, #325). None for one
        # typed in before that was kept, or once the account is removed: no name, never "command line"
        a = db.execute("SELECT u.username FROM imports i JOIN users u ON u.id = i.created_by WHERE i.id=?", (iid,)).fetchone()
        by = a["username"] if a else None
    else:
        by = BY.get(origin, activity.COMMAND_LINE)
    names = _names(db, pid, job["upload_id"], summary) if job else []
    # (#1671) what was in the upload but not read is never listed as what came in. A payments file's saved names are
    # masked, and the upload's, when another job still holds it, aren't: compared masked
    key = _payments.masked_filename if str(imp["format"]).startswith("payments-") else str
    missed = {key(n) for n in summary.get("unread_files") or []}
    not_read = sorted(_payments.masked_filename(n) for n in summary.get("unread") or [])   # long numbers always
    names = _shown(imp["format"], [n for n in names if key(n) not in missed])
    note = None
    if origin in ("sync", "manual"):   # typed in: the save's own counts, of what was typed (routes_manual.py, #517)
        r = db.execute("SELECT note FROM imports WHERE id=?", (iid,)).fetchone()
        note = _kept(lambda: _object(r["note"]), None, dict) if r else None
    if note:
        summary = {**summary, "counts": note.get("counts")}
    counted = lambda: _kept(lambda: _counts(db, iid, origin == "manual"), None, dict) or _counts(db, iid)   # noqa: E731  (by rows, where one typed in can't be read)
    if not summary.get("counts") and watch_store.has_import(pid, iid):   # typed in (no job): its watch data counted too (#224)
        summary = {**summary, "counts": {**counted(), **watch_store.import_counts(pid, iid)}}
    own = db.execute("SELECT name FROM imports WHERE id=?", (iid,)).fetchone()   # its own name (#38), if given
    return {"id": iid, "name": _kept(lambda: crypto.dec(own["name"]), None, str) if own and own["name"] else None, "at": imp["at"], "origin": origin, "format": imp["format"],
            **({"kept": note["file"]} if note and isinstance(note.get("file"), str) else {}),   # (phone mode) kept as a document from a file of this name (phone_keep.py)
            **({"title": _document(db, pid, iid)} if config.PHONE and imp["format"] in BY_FORMAT else {}),
            "label": (note or {}).get("label") or label(imp["format"], origin), "removal": bool(note and note.get("removed")),
            "by": by, "job": job["id"] if job else None, "upload": job["upload_id"] if job else None,
            "files": names[:FILES_SHOWN], "file_count": len(names),
            **({"not_read": not_read[:FILES_SHOWN], "not_read_count": len(not_read)} if not_read else {}),
            "counts": summary.get("counts") or counted(), "range": summary.get("range"),
            "watch": watch_store.has_import(pid, iid), "lab_matches": labmap.forgettable(db, iid),   # (#500)
            "connection": _source(db, imp["connection_id"]), "connection_id": imp["connection_id"],   # (#1309: its row on Portals)
            "changed": summary.get("changed"),
            **{k: summary[k] for k in ("takes_back", "takes_back_meds") if summary.get(k)},   # the corrections and changes to medications it brought (brought.py)
            "state": "active", "can_undo": origin != "build",
            **(_left(db, pid, iid) if config.PHONE and (origin == "upload" or phone_undo.cant_put_back(db, iid)) else {"note": NOTES.get(origin)})}


def _left(db, pid, iid):
    """What undoing the import leaves and changes: as one text ("note"), and each sentence of it where there's any ("notes"); "can_undo" too, false, where it
    can't be undone."""
    notes, note = phone_undo.left(db, pid, iid)
    return {"note": note, **({"notes": notes} if notes else {}), **({"can_undo": False} if note == phone_undo.CANT_SAID else {})}


def _document(db, pid, iid):
    """(phone mode) The title the one document of an import has now, whatever it was called when it was added; None where there are
    several, where it's hidden, and where that can't be read."""
    docs = [r["id"] for r in db.execute("SELECT id FROM documents WHERE import_id=? AND profile_id=? LIMIT 2", (iid, pid))]
    title = ((_kept(lambda: (records.document_list(db, pid) or (None, {}))[1], {}, dict).get(docs[0]) or {}).get("title")) if len(docs) == 1 else None
    return _payments.clean(title, 200) or None if isinstance(title, str) else None


def _called(db, pid, e):
    """(phone mode) What an import (its entry) goes by: "file", _file's, and for one document, which has a "title", that: in "file" for one kept
    from a file, in "name" for a scan, which came from none."""
    file, title = _file(db, pid, e), e.get("title")
    if not isinstance(title, str) or not title:
        return {"file": file}
    return {"file": title} if file else {"file": None, "name": title}


def _file(db, pid, e):
    """(phone mode) The name of the file picked for an import (its entry), "MyChart.zip" or "MyChart.zip and 2 more", as its
    job keeps it (phone_add.title), without a folder; None for what was typed or scanned, and where it can't be read."""
    r = db.execute("SELECT summary FROM jobs WHERE id=? AND profile_id=?", (e["job"], pid)).fetchone() if isinstance(e.get("job"), int) else None
    name = e["kept"] if isinstance(e.get("kept"), str) else (_kept(lambda: _read(r["summary"], records._dec), {}, dict) if r and r["summary"] else {}).get("title")
    if not isinstance(name, str):
        return None
    name = re.split(r"[/\\]", name)[-1]
    name = _payments.clean(_payments.masked_filename(name) if str(e.get("format")).startswith("payments-") else name, 201)
    return (name if len(name) <= 200 else name[:199].rstrip() + "…") or None


def _source(db, cid):
    """The connected source (#91) an import came from, by name, or None."""
    r = db.execute("SELECT source FROM connections WHERE id=?", (cid,)).fetchone() if cid else None
    return r["source"] if r else None


def entries(db, pid):
    """The profile's imports, newest first: those it has, then (in the same order of time) those undone. "also": how many
    of a live one's allergies, results, problems and other records the file of an import saved since had too
    (preview.held_by): undone, they go from both, which Undo's question says. "file" and, for one document, "title" and "name" (phone mode): _called's. "requests": how
    many records requests linked to a live one are marked received (they stay so when it's undone, which the question says too)."""
    live = [_entry(db, pid, r) for r in db.execute("SELECT id, at, origin, format, connection_id FROM imports WHERE profile_id=?", (pid,))]
    also = {}
    for r in db.execute("""SELECT j.summary FROM jobs j JOIN imports i ON i.id = j.import_id
                           WHERE i.profile_id=? AND j.profile_id=? AND j.summary IS NOT NULL""", (pid, pid)):
        kept = _kept(lambda: _object(r["summary"]), {}, dict) or {}
        for iid, n in (_kept(lambda: {int(i): n for i, n in kept["held_by"].items()}, {}, dict) if kept.get("held_by") else {}).items():
            n = n if isinstance(n, dict) else {}
            also[iid] = max(also.get(iid, {}), n, key=lambda x: sum(x.values()))
    from . import rec_requests
    got = _kept(lambda: rec_requests.received_by(db, pid), {}, dict)
    for e in live:
        if also.get(e["id"]):
            e["also"] = also[e["id"]]
        if got.get(e["id"]):
            e["requests"] = got[e["id"]]
    gone = []
    for r in db.execute("SELECT import_id, at, by_name, entry FROM import_undos WHERE profile_id=?", (pid,)):
        e = _kept(lambda: json.loads(crypto.dec(r["entry"])), None, dict) or _unkept(r)
        e["files"] = _shown(e.get("format"), e.get("files") or [])   # (one undone before its name was masked)
        gone.append({**e, "state": "undone", "can_undo": False, "undone_at": r["at"], "undone_by": r["by_name"]})
    if config.PHONE:
        for e in live + gone:
            e.update(_called(db, pid, e))
    return sorted(live + gone, key=lambda e: (e["at"], e["id"], e["state"] == "active"), reverse=True)


def _unkept(r):
    """The entry of an undone import (a row of import_undos) whose own can't be read: which, when it was undone and by whom are
    known. When it was added isn't: at is when it was undone."""
    return {"id": r["import_id"], "name": None, "at": r["at"], "origin": None, "format": None, "label": NOT_KEPT, "removal": False, "by": None, "job": None,
            "upload": None, "files": [], "file_count": 0, "counts": {}, "range": None, "watch": False, "lab_matches": 0, "connection": None,
            "connection_id": None, "changed": None, "note": None}


def _path(r):
    """Where a document (a row with its path) is stored; None on a phone where that can't be read."""
    if config.PHONE and not phone_damage.opens(r["path"]):
        return None
    return os.path.realpath(crypto.dec(r["path"]))


def _still_used(db, pid, iid, upload_id):
    """Whether an import other than iid uses the upload's files: its own import of them, or a document stored there, or that may be."""
    if db.execute("SELECT 1 FROM jobs WHERE upload_id=? AND import_id IS NOT NULL AND import_id != ?", (upload_id, iid)).fetchone():
        return True
    root = os.path.realpath(uploads.folder(pid, upload_id))
    for r in db.execute("SELECT path FROM documents WHERE profile_id=? AND import_id IS NOT ?", (pid, iid)):
        path = _path(r)
        if path is None or path == root or path.startswith(root + os.sep):
            return True
    return False


def _document_uploads(db, pid, iid):
    """The uploads that hold the files of an import's documents without a job of that import reading them: a
    document typed in by hand (routes_manual.py) is a file sent on its own through the upload routes."""
    paths = [p for r in db.execute("SELECT path FROM documents WHERE import_id=?", (iid,)) if (p := _path(r))]
    if not paths:
        return []
    out = []
    for r in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state='ready'", (pid,)):
        root = os.path.realpath(uploads.folder(pid, r["id"]))
        if any(p.startswith(root + os.sep) for p in paths):
            out.append(r["id"])
    return out


# (#1861) what an undo is refused in while a document of its import is still named elsewhere ({}: the document)
UNDO_BILL = "{} is the file of a bill on Costs, so this import can't be undone. Take the file off that bill on Costs first."
UNDO_RECEIPT = ("{} is the receipt of a payment on Costs that came another way, so this import can't be undone. Undo the "
                "import that brought that payment first.")
UNDO_LINKED = ("{} is also attached to a record that came another way, so this import can't be undone. Undo the import "
               "that brought that record first.")
UNDO_MERGED = ("{} is also shown on a record that came another way, which one of this import was merged into, so this import "
               "can't be undone. Undo that merge under All edits first.")
UNDO_NO_HELP = "The records still can't be shown without this import, so nothing was removed."

# what putting the records together from what's stored may raise; a database error or a missing key is no such case
UNREADABLE = (TypeError, ValueError, LookupError, AttributeError)


def _read(text, how):
    """What how (records.body_of, detail_of or meta_of) reads of a stored row's text, or None where it can't be read."""
    try:
        return how(text)
    except UNREADABLE:
        return None


def _object(text):
    """_read's, of a job's summary or an import's note: None too where it holds something other than an object."""
    v = _read(text, records._dec)
    return v if isinstance(v, dict) else None


def _can_show(db, pid):
    """Whether the profile's records can be put together from what's stored."""
    try:
        records.document_list(db, pid)
        return True
    except UNREADABLE:
        return False


def _documents_named(db, pid, iid):
    """What the import's documents are found by once it's gone: ([(how a sentence names it, its id, the keys of its
    record, those keys' hashes)], their ids). A record that can't be read counts as one of them, by its key's hash; with no
    hash either, it has neither keys nor hashes."""
    ids = {r[0] for r in db.execute("SELECT id FROM documents WHERE import_id=? AND profile_id=?", (iid, pid))}
    out = []
    for r in db.execute("SELECT body, detail, key_hash FROM events WHERE import_id=?", (iid,)).fetchall() if ids else ():
        body, d = _read(r["body"], records.body_of), _read(r["detail"], records.detail_of) if r["detail"] is not None else {}
        at = documents.DOC_URL.search(d["url"]) if d and isinstance(d.get("url"), str) else None
        if d is not None and not (at and at.group(1) in ids):
            continue
        title = (body or {}).get("title", "").strip()
        keys = set(edits.keys_of(body)) if body else set()
        out.append((_document_said(title), at and at.group(1), keys, {r["key_hash"], *records.key_hashes(db, keys).values()} - {None, ""}))
    return out, ids


def _document_said(title):
    return f'Its document "{title}"' if title else "One of its documents"


def _still_named(db, pid, held):
    """in_use's question of an import that's gone already, its documents as _documents_named found them (held): why one of
    them is still named by what's left, or None. A key another record left has too isn't one of theirs; one
    no record left has may be that of a record of theirs which neither its body nor a hash gives the key of."""
    named, ids = held
    if not ids:
        return None
    left = {}
    for r in db.execute("SELECT id, body FROM events WHERE profile_id=?", (pid,)).fetchall():
        for k in edits.keys_of(records.body_of(r["body"])):
            left[k] = r["id"]
    unknown = next((name for name, _, keys, hashes in named if not keys and not hashes), None)
    find = lambda k: None if not isinstance(k, str) or not k or k in left else next(   # noqa: E731
        (name for name, _, keys, hashes in named if k in keys or records.key_hashes(db, [k]).get(k) in hashes), unknown)
    for b in costplan.bills(db, pid):
        if name := find(b.get("file")):
            return UNDO_BILL.format(name)
    for r in db.execute("SELECT meta FROM imports WHERE profile_id=?", (pid,)).fetchall():
        for p in (records.meta_of(r["meta"]).get("outOfPocket") or {}).get("payments") or []:
            if name := find(p.get("receipt")):
                return UNDO_RECEIPT.format(name)
    for doc in ids & set(records.document_list(db, pid)[1]):
        return UNDO_LINKED.format(next((name for name, one, _, _ in named if one == doc), _document_said(None)))
    for r in db.execute("SELECT target_key, other_key FROM edits WHERE profile_id=? AND action='merge'", (pid,)).fetchall():
        one, two = _read(r["target_key"], crypto.dec), _read(r["other_key"] or "", crypto.dec)
        if name := find(one) if two in left else find(two) if one in left else None:
            return UNDO_MERGED.format(name)
    return None


def in_use(db, pid, iid):
    """Why undoing import iid of profile pid would leave something naming a file that's gone, in UNDO_*'s words, or
    None (#1861): a document of the import a bill on Costs names as its file, a payment of another import as its
    receipt (but one lent it by the same payment of this import), or a record of another import links (but one it changed in place, which the undo puts back as
    it was: sync_changes). None too where the records can't be put together: undo asks once the import is gone
    (_still_named). The Delete on Documents asks the same of one document, in its own
    words (doc_add.why_not); a bill, never part of an import, isn't undone with it. What's linked and billed is read
    from the records as served (records.document_list, bill_events, served: kept with the records' revision, so a
    bill saved since is seen); the records' imports in one query, only when the import has a listed document."""
    mine = {r[0] for r in db.execute("SELECT id FROM documents WHERE import_id=? AND profile_id=?", (iid, pid))}
    try:
        listed = (records.document_list(db, pid) or (None, {}))[1] if mine else {}
    except UNREADABLE:
        return None
    docs = [(d, x) for d, x in listed.items() if d in mine]
    if not docs:
        return None
    billed, receipts = set(), set()
    if records.bill_events(db, pid) & {e for _, x in docs for e in x.get("events") or ()}:
        body = records.served(db, pid)
        oop = (json.loads(body).get("oop") if body else None) or {}
        billed = {b.get("file") for b in oop.get("bills") or () if isinstance(b, dict)}
        pays = [p for p in oop.get("payments") or () if isinstance(p, dict)]
        # a receipt one of its own payments lends the same payment counted in its place (oop._same_payments) goes
        # with it: that payment just shows none again
        lent = {(q.get("dup"), q.get("receipt")) for q in pays if q.get("imp") == iid and q.get("dup") is not None}
        receipts = {p.get("receipt") for p in pays if p.get("imp") != iid and (p.get("i"), p.get("receipt")) not in lent}
    event_imp = dict(db.execute("SELECT id, import_id FROM events WHERE profile_id=?", (pid,)).fetchall())
    for (e,) in db.execute("SELECT event_id FROM sync_changes WHERE import_id=?", (iid,)):
        event_imp[e] = iid   # changed in place by it (an attachment fetched, #101): put back as it was (sync.unapply)
    for _, x in docs:
        linked = x.get("events") or ()
        name = _document_said(x.get("title"))
        if any(e in billed for e in linked):
            return UNDO_BILL.format(name)
        if any(e in receipts for e in linked):
            return UNDO_RECEIPT.format(name)
        others = [e for e in linked if event_imp.get(e) != iid]
        if others:
            return (UNDO_MERGED if all(_merged_file(db, pid, e) for e in others) else UNDO_LINKED).format(name)
    return None


def _merged_file(db, pid, eid):
    """Whether record eid shows its file only because another was merged into it: it has none of its own as stored."""
    r = db.execute("SELECT detail FROM events WHERE id=? AND profile_id=?", (eid, pid)).fetchone()
    detail = records._dec(r["detail"]) if r and r["detail"] is not None else None
    if r is None or isinstance(detail, dict) and detail.get("url"):
        return False
    listed = json.loads(records.served(db, pid)).get("edits") or []
    return any(x["action"] == "merge" and x["found"] and eid in x["ids"] for x in listed)


def undo(db, pid, iid, who, ip=None, at=None, logged=None, check=None):
    """Undo import iid of profile pid (who: the signed-in account's row). at: when the import asked about was saved
    (its history entry's "at"), so an id that came again before schema version 37 (#512) never undoes another import
    than the one asked. logged: an (action, detail) logged in place of the undo's own entry, in the same transaction
    (a document deleted on the Documents page, doc_add.delete, documents 2, #1400); check: called with db under the
    write lock before anything is removed, to raise if the undo mustn't go ahead after all (what it raises rolls the
    transaction back and is raised here). Returns the history entry, now undone. Raises Refused when there's no such import, it isn't the one asked, or it can't be undone: a setup build's, or one
    whose document something it leaves still names (in_use, #1861: asked first unless a check is given, the caller
    having asked its own, and under the lock after check, so a caller's words come first). One that brought corrections
    (brought.py) is asked under the lock alone, once they're taken back: a merge of its own never holds its undo. Where the
    records can't be put together, the same is asked of what's left without the import; if that can't be either, it's refused."""
    if phone.faulty():
        raise Refused(UNSURE)
    may = phone.may_clear()   # (where nothing may be deleted by what the database says, the files stay for uploads.cleanup at a start that may)
    imp = db.execute("SELECT id, at, origin, format, connection_id FROM imports WHERE id=? AND profile_id=?", (iid, pid)).fetchone()
    if not imp or (at is not None and imp["at"] != at):
        gone = db.execute("SELECT 1 FROM import_undos WHERE profile_id=? AND import_id=?", (pid, iid)).fetchone()
        raise Refused("This import was undone already." if gone else "No such import. It may have been undone already.", 404)
    if imp["origin"] == "build":
        raise Refused("This import is the setup build's and can't be undone here: " + NOTES["build"])
    # a caller with a check asked its own first (doc_add.delete); in phone mode only once what it brought is taken back
    why = None if check is not None or config.PHONE or brought.noted(db, iid)[0] else in_use(db, pid, iid)
    if why:
        raise Refused(why)
    entry = _entry(db, pid, imp)
    finish_watch, discard, sources = None, [], []
    from . import medications, sync
    try:
        with medications.ahead(db, pid) if config.PHONE else contextlib.nullcontext(), dbm.transaction(db):
            # asked again under the write lock (#542): undone, or its profile deleted, since it was read above
            if not db.execute("SELECT 1 FROM imports WHERE id=? AND profile_id=? AND at=?", (iid, pid, imp["at"])).fetchone():
                raise Refused("No such import. It may have been undone already.", 404)
            if check is not None:
                check(db)
            meds = was = hung = held = None
            fixes = med_changes = 0
            if config.PHONE:   # everything it wrote for the profile, before what's asked next; a refusal rolls it back
                if phone_undo.cant_put_back(db, iid):
                    raise Refused(phone_undo.UNREADABLE)
                was = phone_undo.hanging(db, pid)   # (.ok: whether what can be read of its records can be put together)
                try:
                    noted = phone_undo.noted(db, iid)
                except phone_undo.Unreadable:
                    if was.ok:
                        raise Refused(phone_undo.UNREADABLE) from None
                    noted = {**phone_undo.NONE}   # (undo is the way out)
                stays, bared = phone_undo.take_back(db, pid, iid, noted)
            else:
                mine, hung, counted = brought.noted(db, iid)
                # (#960) a medication it renamed, by a correction it brought too
                meds = medications.of_records(db, pid) if (hung is not None or sync.renamed(db, iid)) and _can_show(db, pid) else None
                fixes, med_changes = brought.take_back(db, pid, iid, mine, counted)   # before what's asked next; a refusal rolls it back
                # records that can't be put together: asked of what's left, once the import is gone
                held = None if _can_show(db, pid) else _documents_named(db, pid, iid)
                if held is not None:
                    meds = None
            # (#1861) a bill or a link saved since the ask above; named: in phone mode, where that can't be asked of all of the records
            why, named = phone_undo.in_use(db, pid, iid) if config.PHONE else (in_use(db, pid, iid), None)
            if why:
                raise Refused(why)
            from . import jobs   # (#1398) a document's lab results read from it: refused while one is open, else its copies go too
            docs = {r[0] for r in db.execute("SELECT id FROM documents WHERE import_id=? AND profile_id=?", (iid, pid))}
            if docs and jobs.reading_jobs(db, pid, docs):   # one pass for the import's every document
                raise Refused("The lab results of one of its documents are being read: finish or discard that under Sources → Waiting for you, "
                              "then undo this.")
            for u in jobs.read_copies(db, pid, docs) if docs else ():
                uploads.take_out(db, pid, u)
            ups = [r[0] for r in db.execute("SELECT DISTINCT upload_id FROM jobs WHERE import_id=?", (iid,))]
            ups += [u for u in _document_uploads(db, pid, iid) if u not in ups]   # hand entry's attached files
            # what it changed in place goes back first: a connected source's sync's, an upload's results sent again (#869)
            try:
                sync.unapply(db, iid)
            except UNREADABLE as e:
                if held is None:
                    raise
                raise Refused(UNDO_NO_HELP) from e
            mid = phone_undo.named_since(db, pid, was) if config.PHONE else None   # while the import's own listings are still here
            if hung is not None and meds is not None:   # found by its newest listing, which may be one of the import's: while that's still here
                medications.follow(db, pid, meds, gone_only=True, leave=hung)
                meds = medications.of_records(db, pid)
            if config.PHONE and imp["origin"] == "manual":
                from . import doc_add
                if imp["format"] == doc_add.FORMAT:   # a scan: there's no Delete on the phone, so this takes what that takes
                    doc_add._drop_catalogue(db, pid, iid)
            forgot = labmap.forget(db, iid)   # before its row goes (labmaps.import_id is set null with it)
            from . import look
            look.forget(db, iid)   # (#1671, #1648) the spreadsheet columns and unit choices its review made, unless used since
            records.drop(db, pid, [iid])   # events, series, results, documents: by cascade
            if held is not None and (why := _still_named(db, pid, held) if _can_show(db, pid) else UNDO_NO_HELP):
                raise Refused(why)   # (all of it is put back: the transaction's)
            if named is not None and (why := phone_undo.still_named(db, pid, named)):   # (asked of each row that can be read)
                raise Refused(why)
            if meds is not None:   # (#960) what hangs on a medication its rename made, set since, follows it back
                medications.follow(db, pid, meds, gone_only=True, leave=hung)
            if config.PHONE:   # the same, each the way it came; what's said of it, and what stays
                notes = phone_lines.listed(phone_undo.settle(db, pid, iid, noted, was, mid, bared), stays)
                entry.pop("notes", None)
                entry.update(note=phone_lines.joined(notes) or (None if imp["origin"] == "upload" else entry["note"]), **({"notes": notes} if notes else {}))
            if imp["origin"] == "dataset":   # what it was loaded from, kept in the profile's folder (#934)
                from . import profiles as prof
                sources = prof.forget_dataset(db, pid, iid)
                # (#1533) and the uploads its export put back, the original files holding its records, but one an
                # import job reads (in review too); below, one another import was saved from or a document is stored in.
                # (#1729) Only its own: a dataset import replaces every import, so only the loaded one can be undone
                ups += [u for (u,) in db.execute("SELECT id FROM uploads WHERE profile_id=? AND put_back=? AND state != 'discarded'",
                                                 (pid, uploads.LOADED)).fetchall() if u not in ups and not uploads.in_use(db, pid, u)]
            for u in ups:
                if _still_used(db, pid, iid, u):
                    continue
                if not may:   # (its files and the list of them stay on the phone)
                    db.execute("UPDATE uploads SET state='discarded' WHERE id=? AND profile_id=?", (u, pid))
                else:
                    db.execute("UPDATE uploads SET state='discarded', manifest=NULL WHERE id=? AND profile_id=?", (u, pid))
                    db.execute("DELETE FROM upload_files WHERE upload_id=?", (u,))
                    discard.append(u)
            kept = {k: v for k, v in entry.items() if k not in ("state", "can_undo")}
            db.execute("INSERT INTO import_undos(profile_id, import_id, at, by_id, by_name, entry) VALUES(?, ?, ?, ?, ?, ?)",
                       (pid, iid, dbm.now(), who["id"], who["username"], crypto.enc(json.dumps(kept, separators=(",", ":")))))
            if logged:
                activity.log(db, logged[0], who, pid, logged[1], ip=ip)
            else:
                activity.log(db, "undo", who, pid, {"import": iid, "origin": imp["origin"], "importer": imp["format"],
                                                    "label": entry["label"], "counts": entry["counts"], "uploads": discard,
                                                    **({"lab_matches": forgot} if forgot else {}),
                                                    **({"corrections": fixes} if fixes else {}),
                                                    **({"med_changes": med_changes} if med_changes else {})}, ip=ip)
            finish_watch = watch_store.forget_import(db, pid, iid)   # last: files can't roll back with the rest
    except BaseException:
        if finish_watch:
            finish_watch(False)
        raise
    if finish_watch:
        try:
            finish_watch(True)
        except (OSError, sqlite3.Error) as e:   # (undone all the same: the next start tidies up, watch_store.migrate)
            from . import phone_backup
            if not config.PHONE or not phone_backup._is_full(e):
                raise
            log.error("an undone import's watch data couldn't be tidied up: %s", type(e).__name__)
    if config.PHONE:   # a plain copy made for the save sheet: its document may have gone
        from . import phone_documents
        phone_documents.undone(db, pid, who["id"])
    for u in discard:
        uploads._rmtree(uploads.folder(pid, u))
    if config.PHONE:
        from . import phone_words
        phone_words.forget(docs)
    if sources:
        from . import profiles as prof
        prof.remove(sources)
    return {**entry, "state": "undone", "can_undo": False, "undone_at": dbm.now(), "undone_by": who["username"],
            **(_called(db, pid, entry) if config.PHONE else {})}
