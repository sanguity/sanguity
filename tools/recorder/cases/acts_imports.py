"""Acts (acts.py): imports. Every importer's upload from its first file to its undo, the same records again, an export
loaded back, a scanned page decided value by value, files set aside, what a review is answered with, cancelling at each
state, a stop at each stage and the next start, refused zips and limits, and a disk that fills.

A step that isn't a request is a step of its own name, which a second writer does its own way: "stop.<where>" runs the
queued job until the app stops there, "start" is what the next start does of uploads, jobs and cycle records,
"read_results" starts a document's scanned read, "manage.import" loads an export on the command line. Beside them,
{"fault": name, "on": bool} is a disk that is full, {"limits": {name: value}} the server's settings from there on,
{"ocr.layout": got} what text recognition says of the page, and {"archive": base64} the zip the next step loads."""
import base64, collections, contextlib, datetime, errno, importlib.util, io, json, logging, os, re, sqlite3, struct, urllib.parse
import tempfile, zipfile, zlib

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
NIGHT = AT - 9 * 3600   # 03:00 UTC: still the evening before in New York
HERE = os.path.dirname(os.path.abspath(__file__))
IMPORTERS = os.path.join(HERE, "..", "..", "..", "tests", "fixtures", "importers")

MODULES = ("routes_uploads", "routes_jobs", "routes_imports", "uploads", "jobs", "history")
ROUTES = ("uploads", "jobs", "imports")
UNREACHED = {
    "only the phone app's reading of a file reaches it": (
        "uploads._unzip: raise",
        "uploads._unzip: raise full() from None",
        "uploads.__exit__: raise UploadError(PHONE_FULL_SAID.format(_size(self.size + shutil.disk_usage(self.dest).free)), 507) from None",
        "uploads.heard: raise sandbox.Refused()", "uploads.heard: raise sandbox.Refused() (2)", "uploads.heard: raise sandbox.Refused() (3)",
        "uploads._unzip_apart: raise UploadError(sandbox.told(said[0]), said[1])",
        "uploads._unzip_apart: raise sandbox.Refused()",
        "uploads._unzip_apart: raise UploadError(str(e), 503) from e",
        "uploads._unzip_apart: raise UploadError(str(e), 409) from e",
        "uploads._unzip_apart: raise UploadError(str(e), 422) from e",
        "uploads._unzip_apart: raise UploadError(_named(zname) + HALF_SAID, 422) from e",
        "uploads.open_plain: raise UploadError(no_room(need, free), 507) from None",
        "uploads._rewritten_apart: raise RewriteFailed(\"Unreadable\")",
        "uploads._rewritten_apart: raise sandbox.Refused()",
        "uploads._rewritten_apart: raise RewriteFailed(type(e).__name__) from e",
        "uploads._rewritten_apart: raise",
        "uploads.put: raise sandbox.Refused()   # nobody reads any more: run() stops the child",
        "uploads.handed_on: raise x[0]",
        "uploads._handed_apart: raise OSError(\"The file couldn't be read.\")",
    ),
    "met only by a file sent while another of the same upload is stored: the count and the name, asked again under "
    "the write lock": (
        "uploads.add_file: raise UploadError(f\"An upload can hold at most {config.setting('UPLOAD_MAX_FILES')} files.\", 413) (2)",
        "uploads.add_file: raise UploadError(f\"{_named(rel)} is in this upload already.\", 409) from None",
    ),
    "the first of the two lines is the phone app's; the disk case brings about the other": (
        "uploads.open_plain: raise",
    ),
    "passes on a failure that isn't a full disk from closing a file already given up: it needs two faults at once": (
        "uploads.__exit__: raise e",
    ),
    "runs in the child that writes a file again, whose lines aren't seen: the disk case sends an export cut short, "
    "which raises it there": (
        "uploads.rewritten: raise",
    ),
    "its callers hand it an upload that holds files": (
        "uploads.ready_in: raise UploadError(\"Nothing was uploaded.\")",
    ),
    "a path is cleaned before it is kept, so none an upload lists leads outside its folder": (
        "uploads.open_plain: raise UploadError(f\"{e['p']} would be outside the upload's folder.\")",
    ),
    "only the phone app reaches it: what it does with a database it found damaged or a review it holds, with files no "
    "importer reads, trying a save first, or reading a file with its own reader": (
        "jobs._import: raise Failed(phone_review.NOT_KNOWN.replace(phone_keep.NOTHING_SAID, f\" {phone_keep.BESIDE_SAID}{phone_keep.NOTHING_SAID}\")) from None",
        "jobs._offer_keep: raise Failed(phone_keep.MANY_SAID + phone_keep.NOTHING_SAID) from None",
        "jobs._offer_keep: raise Failed(\" \".join(cant[:NAMED]) + more + others + phone_keep.NOTHING_SAID) from None",
        "jobs._save: raise _Moved",
        "jobs._save: raise _Tried", "jobs._save: raise _Tried (2)",
        "jobs._save: raise Failed(phone_try.CANT) from None",
        "jobs._refuse_not_preview: raise Refused(KEPT_SAID)",
        "jobs.sure: raise Failed(MADE_UP)",
        "jobs._check_answer: raise Failed(MADE_UP) from None", "jobs._check_answer: raise Failed(MADE_UP) from None (2)",
        "jobs._check_answer: raise Failed(phone_try.CANT) from None",
        "jobs._names_quoted: raise", "jobs._names_quoted: raise (2)",
        "jobs._names_quoted: raise ValueError(re.sub(rf\"(?<![\\w“\\\"'])(?:{rx})(?!\\w)|“[^“”]*”\", lambda m: m[0] if m[0][0] == \"“\" and m[0] not in there else bidi.quoted(m[0], 200), text)) from None",
        "jobs.picked: raise Failed(MADE_UP)",
        "history.undo: raise Refused(UNSURE)",
        "history.undo: raise Refused(phone_undo.UNREADABLE)",
        "history.undo: raise Refused(phone_undo.UNREADABLE) from None",
    ),
    "passes on a failure that isn't the one answered: no request brings one about, and no fault here is one": (
        "jobs._each: raise",
        "jobs.run: raise",
        "jobs._prep_own: raise",
    ),
    "the reader's answer would have to be other than an importer makes it": (
        "jobs._read: raise Failed(\"This spreadsheet couldn't be opened for column matching.\")", "jobs._read: raise Failed(\"This spreadsheet couldn't be opened for column matching.\") (2)",
        "jobs._read: raise Failed(f\"The {mod.LABEL} importer returned records Sanguity can't load: {registry.SCAN_SHAPE}\")",
    ),
    "the small files sent here hold no number too large to keep": (
        "jobs._import: raise Failed(NOT_FINITE) from None",
    ),
    "no records here fail their check once the duplicates are taken out, or a value of the page is decided": (
        "jobs._save: raise Failed(f\"Without the duplicates, the {label} records couldn't be loaded: \" + \"; \".join(problems[:5]) + \".\")",
        "jobs.decide: raise Refused(str(e), 400) from None",
        "jobs.decide: raise Refused(NOT_RECORDS, 400)",
    ),
    "asked again as it saves, after the confirm has asked the same: nothing here changes the review's file between "
    "the two": (
        "jobs._save: raise Failed(SCAN_UNDECIDED)",
    ),
    "the route's model refuses such a body first": (
        "jobs._decided: raise Refused(DECISION_SHAPE, 400)",
    ),
    "met only when the document is deleted or read again while it is being copied": (
        "jobs.read_results: raise Refused(\"Document not found.\", 404)   # deleted since it was read",
        "jobs.read_results: raise Refused(READING_ALREADY, 409) (2)",
        "jobs.read_results: raise Refused(\"Document not found.\", 404) from None",
    ),
    "an upload is refused as unfinished or holding nothing before a job can read it empty": (
        "jobs._read: raise Failed(\"The upload is empty.\")",
    ),
    "the import is refused an unknown importer's name before a job is made": (
        "jobs._read: raise Failed(f\"There's no importer called {name!r}.\")",
    ),
    "met only by a request that lands between the first ask and the write lock": (
        "history.undo: raise Refused(\"No such import. It may have been undone already.\", 404)",
    ),
    "needs records that can't be put together, and the recorder damages none": (
        "history.undo: raise Refused(UNDO_NO_HELP) from e",
        "history.undo: raise Refused(why)   # (all of it is put back: the transaction's)",
    ),
    "met by the phone app, which asks there in its own way, and where records can't be put together (the last of "
    "the three lines), which the recorder makes none of": (
        "history.undo: raise Refused(why) (3)",
    ),
    "the first of the three lines passes on a change that can't be undone where the records can't be put together, "
    "which needs damaged ones: the disk case brings about the other two": (
        "history.undo: raise",
    ),
}
REFUSED_WRITES = (
    (507, r"/uploads/\d+/finish$", "an Apple Health export that can't be written again without what isn't kept is "
     "removed, and that is said"),
    (413, r"/documents/\w+/read-results$", "the copy made of a document to be read is removed, its upload left "
     "discarded"),
    (500, r"/documents/\w+/read-results$", "the same, where the disk is full"),
    (500, r"/imports/\d+/undo$", "an undo saved whose watch data couldn't be tidied up stays done"),
)


def cases(fixtures):
    return []   # record.py's cases: none of these is one


def acts_cases():
    return [*((f"acts/{name}", "UTC", AT, play) for name, play in (
        ("records", records), ("money", money), ("again", again),
        ("changed", changed), ("export", export_back), ("aside", aside), ("answers", answers), ("states", states),
        ("stops", stops), ("zips", zips), ("disk", disk), ("rebuild", rebuild), ("units", units), ("brought", brought),
        ("receipts", receipts))),
        ("acts/scan", "America/New_York", NIGHT, scan)]


# ---------------------------------------------------------------- made-up files and the ways of sending them

def folder(*parts):
    """[(path inside, bytes)] of a folder of tests/fixtures/importers."""
    top = os.path.join(IMPORTERS, *parts)
    found = []
    for at, dirs, names in os.walk(top):
        dirs.sort()
        for name in sorted(names):
            with open(os.path.join(at, name), "rb") as f:
                found.append((os.path.relpath(os.path.join(at, name), top).replace(os.sep, "/"), f.read()))
    return found


# a made-up health summary of one problem, and a patient portal's download of one result
SUMMARY = [("summary.xml", b'<?xml version="1.0"?><ClinicalDocument xmlns="urn:hl7-org:v3">'
            b'<templateId root="2.16.840.1.113883.10.20.22.1.1"/><title>Made-up summary</title><component><structuredBody>'
            b'<component><section><code code="11450-4" codeSystem="2.16.840.1.113883.6.1"/><title>Problems</title><entry>'
            b'<act classCode="ACT" moodCode="EVN"><id root="1.2.3" extension="p1"/><entryRelationship typeCode="SUBJ">'
            b'<observation classCode="OBS" moodCode="EVN"><id root="1.2.3" extension="o1"/><effectiveTime>'
            b'<low value="20260101"/></effectiveTime><value xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            b'xsi:type="CD" displayName="Made-up condition"/></observation></entryRelationship></act></entry></section>'
            b'</component></structuredBody></component></ClinicalDocument>')]
# one made-up result, for the cases that are about something else than what is read
ONE = [("one.csv", b"Date,Test,Result,Units\n2025-01-08,Glucose,104,mg/dL\n")]


def few(value):
    """value with every list of objects in it cut to its first."""
    if isinstance(value, dict):
        return {k: few(v) for k, v in value.items()}
    if not isinstance(value, list):
        return value
    return [few(v) for v in (value[:1] if value and isinstance(value[0], dict) else value)]


def cut(files):
    """An importer's made-up files, shortened to a record or two of each kind."""
    out = []
    for path, data in files:
        end = path.rpartition(".")[2]
        if end == "json":
            data = json.dumps(few(json.loads(data)), separators=(",", ":")).encode()
        elif end == "csv":
            data = b"\n".join(data.split(b"\n")[:2]) + b"\n"
        elif end == "qif":
            data = b"^".join(data.split(b"^")[:4]) + b"^\n"
        elif end == "qfx":
            data = re.sub(rb"(?s)(<STMTTRN>.*?</STMTTRN>\s*)(?:<STMTTRN>.*?</STMTTRN>\s*)*", rb"\1", data)
        elif end == "ndjson":
            data = data.split(b"\n")[0] + b"\n"
        elif path.endswith("export.xml"):
            data = re.sub(rb"(?s)<!DOCTYPE.*?\]>\s*|<!--.*?-->\s*", b"", data)
        elif end == "xml":
            part = rb"<v3:component>\s*<v3:section>.*?</v3:section>\s*</v3:component>\s*"
            first = re.search(rb"(?s)" + part, data)
            data = data[:first.end()] + re.sub(rb"(?s)" + part, b"", data[first.end():])
        out.append((path, data))
    return out


def _generate():
    """tests/fixtures/importers/pdf-labs/generate.py, which makes the made-up lab reports."""
    spec = importlib.util.spec_from_file_location("made_reports", os.path.join(IMPORTERS, "pdf-labs", "generate.py"))
    generate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generate)
    return generate


def _report(s):
    """A made-up lab report of two results."""
    generate = _generate()
    path = os.path.join(s.work_dir, "tmp", "made-report.pdf")
    generate.write(path, generate.quest(rows=generate.QUEST_ROWS[:3]))
    with open(path, "rb") as f:
        return f.read()


def zipped(*entries, method=zipfile.ZIP_DEFLATED):
    """A zip of (name or ZipInfo, bytes) with one time for each entry, so the same every time."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in entries:
            info = name if isinstance(name, zipfile.ZipInfo) else zipfile.ZipInfo(name, (2026, 11, 1, 0, 0, 0))
            info.compress_type = info.compress_type or method
            zf.writestr(info, data)
    return out.getvalue()


def png(width=1):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" + b"\xff\x00\x00" * width)) + chunk(b"IEND", b""))


def new(s, by="editor"):
    return s.ask(by, "POST", "uploads")["id"]


def put(s, up, path, data, by="editor", want=200):
    return s.ask(by, "PUT", f"uploads/{up}/files?path={urllib.parse.quote(path)}", data, want=want)


def send(s, files, by="editor"):
    """An upload of files, finished: its id."""
    up = new(s, by)
    for path, data in files:
        put(s, up, path, data, by)
    s.ask(by, "POST", f"uploads/{up}/finish")
    return up


def queue(s, up, by="editor", **body):
    return s.ask(by, "POST", f"uploads/{up}/import", body or None, want=202)["id"]


def look(s, jid, by="editor"):
    return s.ask(by, "GET", f"jobs/{jid}")


def read(s, files, by="editor", **body):
    """Uploaded, queued, read and looked at: (the job's id, what the page is shown)."""
    jid = queue(s, send(s, files, by), by, **body)
    s.work()
    return jid, look(s, jid, by)


def uploaded(s, files, by="editor", queue_it=False):
    """send as one step, "upload" (queue_it: queued too, "upload.queued"), where what the requests answer is recorded
    already: the upload's id, or the job's."""
    from server import jobs, uploads

    def make(db):
        uid = db.execute("SELECT id FROM users WHERE username=?", ("recorder" if by == "owner" else by,)).fetchone()[0]
        up = uploads.create(db, s.pid, uid)
        for path, data in files:
            uploads.add_file(db, s.pid, up, path, iter([data]))
        uploads.finish(db, s.pid, up)
        return jobs.submit(db, s.pid, up, uid, None) if queue_it else up
    return s.step("upload.queued" if queue_it else "upload", make)


def queued(s, files, by="editor"):
    return uploaded(s, files, by, queue_it=True)


def unseen(s, jid):
    """What the page is shown of a job, asked without recording it."""
    return json.loads(s._call("editor", "GET", f"/api/profiles/{s.pid}/jobs/{jid}", b"", None, {})[2])


def taken(s, files):
    """queued, read and shown, none of it recorded but the two steps' rows: (the job's id, what the page is shown)."""
    jid = queued(s, files)
    s.work()
    return jid, unseen(s, jid)


def confirm(s, jid, body=None, by="editor"):
    s.ask(by, "POST", f"jobs/{jid}/confirm", body, want=202)
    s.work()


def latest(s, table="imports"):
    return s.db.execute(f"SELECT MAX(id) FROM {table}").fetchone()[0]


def undo(s, iid=None, by="editor", want=200, query=""):
    return s.ask(by, "POST", f"imports/{iid or latest(s)}/undo{query}", want=want)


def once(s, files, shown=False, body=None):
    """One upload saved and undone."""
    jid = queued(s, files)
    s.work()
    state, message = s.db.execute("SELECT state, message FROM jobs WHERE id=?", (jid,)).fetchone()
    if state != "preview":
        from server import crypto
        raise RuntimeError(f"the read ended {state}: {message and crypto.dec(message)}")
    if shown:
        look(s, jid)
    confirm(s, jid, body)
    undo(s)


def note(s, **entry):
    """A step that only says what a second writer is to be given."""
    s._begin()
    s.steps.append(entry)


@contextlib.contextmanager
def expected():
    """A read that fails is logged by the server, as it should be: not held against the case."""
    logged = logging.getLogger("sanguity.jobs")
    logged.disabled = True
    try:
        yield
    finally:
        logged.disabled = False


@contextlib.contextmanager
def replaced(module, name, value):
    was = getattr(module, name)
    setattr(module, name, value)
    try:
        yield was
    finally:
        setattr(module, name, was)


# ---------------------------------------------------------------- every importer once

def records(s):
    health = folder("apple-health", "health-records")
    once(s, cut([f for f in health if "clinical" not in f[0] or "Observation-FICT1" in f[0]]))
    once(s, SUMMARY)
    once(s, cut(folder("fhir", "ndjson")[1:2]), shown=True)
    once(s, cut([f for f in folder("carespace", "full") if f[0].startswith("api/")]))
    once(s, cut([f for f in folder("epic-mychart", "willowbrook-export") if f[0].startswith("letters/")]))
    s.ask("viewer", "GET", "imports")


def _pick(choices):
    """What is chosen of what a payments file offers: the first of each list, or with no lists the first word."""
    if lists := [x for x in choices.get("lists") or [] if x["items"]]:
        return {x["key"]: [x["items"][0]["name"]] for x in lists}
    if suggested := (choices.get("words") or {}).get("suggested"):
        return {"words": [suggested[0]["word"]]}
    return {"all": True}


def money(s):
    """The lab spreadsheet and report, claims, and payments, one of each kind of file."""
    once(s, cut(folder("csv", "us_comma")), shown=False)
    once(s, [("report.pdf", _report(s))])
    once(s, cut(folder("bcbs", "member-export")))
    once(s, cut(folder("uhc", "member-export")))
    once(s, [(n, b"\n".join(d.split(b"\n")[:3]) + b"\n") for n, d in folder("claims-csv", "eob")])
    bank = [(n, b"\n".join([*d.split(b"\n")[:3], d.split(b"\n")[6]]) + b"\n") for n, d in folder("payments-csv", "bank-download")]   # a refund too
    for files in (bank, folder("payments-ofx", "qfx"), folder("payments-firefly", "v6-2"),
                  folder("payments-qif", "bank-no-categories")):
        name, data = files[0]
        shown = data.split(b"\n")
        # its header and two rows of care, of the file whose first rows are the accounts' opening
        files = [(name, b"\n".join([shown[0], *shown[3:5]]) + b"\n")] if "firefly" in name else files if files is bank else cut(files)
        if "qif" in name:   # named by its account's number, as a bank names a download
            files = [("checking 000123456789.qif", files[0][1])]
        jid = queued(s, files)
        s.work()
        def shown():
            return json.loads(s._call("editor", "GET", f"/api/profiles/{s.pid}/jobs/{jid}", b"", None, {})[2])
        job = look(s, jid) if "firefly" in files[0][0] else shown()
        if job.get("choices") and not job.get("choice"):
            if "firefly" in files[0][0]:
                s.ask("editor", "POST", f"jobs/{jid}/confirm", want=400)
                s.ask("editor", "POST", f"jobs/{jid}/reread", {"choose": {"made": True}}, want=400)
            s.ask("editor", "POST", f"jobs/{jid}/reread",
                  {"choose": _pick(job["choices"])}, want=202)
            s.work()
        if signs := shown().get("signs"):   # a file's money out read the other way
            turned = {k: "negative" if v["out"] == "positive" else "positive" for k, v in signs.items()}
            s.ask("editor", "POST", f"jobs/{jid}/reread", {"money_out": turned}, want=202)
            s.work()
        confirm(s, jid)
        undo(s)


# ---------------------------------------------------------------- the same records again

def again(s):
    """The same file twice, and two reviews of one file, both saved."""
    from server import db as dbm, settings
    with dbm.transaction(s.db):   # the owner wants to hear of new records
        settings.put(s.db, "notify.url", "https://ntfy.example")
    _quiet(s, "owner", "PUT", "/api/me/notify", {"profile": s.pid, "kind": "results", "on": True})
    jid, _ = taken(s, ONE)
    confirm(s, jid)
    first = latest(s)
    jid, _ = taken(s, ONE)   # all of it is here
    confirm(s, jid)
    other = [("two.csv", ONE[0][1].replace(b"104", b"92").replace(b"01-08", b"04-09"))]
    one = queued(s, other)
    two = queued(s, other)
    s.work()
    confirm(s, one)
    look(s, two)   # read again against what is there now
    confirm(s, two)
    up = send(s, other, by="owner")
    jid = queue(s, up, by="owner")
    s.ask("owner", "POST", f"uploads/{up}/import", want=202)   # queued already: the same job
    s.work()
    s.ask("editor", "POST", f"uploads/{up}/import", want=202)   # waiting already: the same job
    keep = [d["ref"] for group in (look(s, jid).get("samples") or {}).values()
            for d in group if isinstance(d, dict) and d.get("ref")]
    s.ask("owner", "POST", f"jobs/{jid}/confirm", {"keep": keep or ["x:1", "e:1"]}, want=202)
    s.work()
    s.ask("editor", "POST", f"uploads/{up}/import", want=202 if s.db.execute(
        "SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0] == "discarded" else 409)
    s.ask("viewer", "GET", "imports")
    undo(s, first, query="?at=1", want=404)   # another import had this number
    at = s.db.execute("SELECT at FROM imports WHERE id=?", (first,)).fetchone()[0]
    undo(s, first, query=f"?at={at}")
    undo(s, first, want=404)


def _bundle(value, status="active", day="08", only=None):
    """A made-up source's records, each at an address of the source's own, so one sent again is the same record: a
    result, a medication and a condition. only: the resource types it holds."""
    def entry(resource):
        return {"fullUrl": f"https://made.example/r4/{resource['resourceType']}/{resource['id']}",
                "resource": {**resource, "meta": {"lastUpdated": f"2026-02-{day}T00:00:00Z"}}}
    resources = [
        {"resourceType": "Patient", "id": "p1", "name": [{"family": "Fictional", "given": ["Made"]}]},
        {"resourceType": "Observation", "id": "o1", "status": "final",
         "category": [{"coding": [{"code": "laboratory"}]}], "code": {"text": "Glucose"},
         "effectiveDateTime": "2026-01-08T07:15:00Z", "valueQuantity": {"value": value, "unit": "mg/dL"}},
        {"resourceType": "MedicationStatement", "id": "m1", "status": status,
         "medicationCodeableConcept": {"text": "Examplol 5 MG"}, "effectiveDateTime": "2026-01-02"},
        {"resourceType": "Condition", "id": "c1", "code": {"text": "Made-up condition"},
         "clinicalStatus": {"coding": [{"code": status if status == "active" else "resolved"}]},
         "recordedDate": "2026-01-03"},
    ]
    return json.dumps({"resourceType": "Bundle", "type": "collection", "timestamp": f"2026-02-{day}T00:00:00Z",
                       "entry": [entry(r) for r in resources if only is None or r["resourceType"] in only]}).encode()


def changed(s):
    """A result sent again changed and a medication that stopped update what is there; the later import, undone, puts
    it back. Then the stopped medication sent alone: an update and nothing new."""
    jid, _ = taken(s, [("bundle.json", _bundle(104))])
    confirm(s, jid)
    first = latest(s)
    jid, _ = read(s, [("bundle.json", _bundle(99, "completed", "09"))])
    confirm(s, jid)
    look(s, jid)
    second = latest(s)
    s.ask("editor", "PUT", f"imports/{second}/name", {"name": "  The   made-up update "})
    s.ask("editor", "PUT", f"imports/{second}/name", {"name": "x" * 81}, want=400)
    s.ask("owner", "PUT", f"imports/{second}/name", {"name": ""})
    s.ask("editor", "PUT", "imports/999/name", {"name": "x"}, want=404)
    s.ask("editor", "PUT", f"imports/{second}/name", {"name": 2}, want=422)
    s.ask("editor", "PUT", f"imports/{second}/name", {"name": "x" * 80})
    s.ask("editor", "PUT", f"imports/{first}/name", {"name": "The first"})   # each is undone with its name
    undo(s, second, by="owner")
    jid, _ = taken(s, [("stopped.json", _bundle(104, "completed", "10", only=("Patient", "MedicationStatement")))])
    confirm(s, jid)
    undo(s)
    undo(s, first)
    s.ask("viewer", "GET", "imports")


# ---------------------------------------------------------------- an export loaded back

def _quiet(s, by, method, path, body=None, kind="application/json"):
    """A request before the first step, whose rows the case starts from."""
    if not path.startswith("/"):
        path = f"/api/profiles/{s.pid}/{path}"
    s._seed()
    data = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
    status, _, raw = s._call(by, method, path, data, body, {})
    if status >= 300:
        raise RuntimeError(f"{method} {path}: {status} {raw[:300]!r}")
    return json.loads(raw) if kind == "application/json" else raw


def _everything(s):
    """Before the first step: a profile with something of each kind an export carries, and that export."""
    s.records({"events": [
        {"id": 1, "k": "claim", "t": "2026-10-01T09:00:00", "title": "Made-up claim", "key": "made:1"},
        {"id": 2, "k": "rx", "t": "2026-10-01T10:00:00", "title": "Examplol", "key": "made:2"}],
        "details": {"2": {"type": "med", "status": "Active"}}, "labs": [
            {"name": "Made-up marker", "panel": "Made-up", "unit": "u", "ref": "1-9",
             "pts": [["2026-09-01", 4], ["2026-10-01", 5]]}],
        "costs": [{"id": 1, "d": "2026-10-01", "billed": 200, "paid": 150, "owe": 50, "prov": "Made Clinic"}],
        "outOfPocket": {"payments": [{"d": "2026-10-08", "amount": 50, "payee": "Made Clinic", "key": "manual:made-1"}]},
        "familyHistory": [{"relation": "Father", "code": "FTH", "src": "Made Clinic", "key": "made:father",
                           "conditions": [{"name": "Made-up condition", "onset": "52"}]}]})
    photo = _quiet(s, "owner", "PUT", "journal/photos", png())["id"]
    for path, body in (
        ("journal", {"kind": "note", "t": "2026-11-10T09:00", "title": "A note", "note": "Made up",
                     "photos": [{"id": photo, "alt": "A square", "spot": "Arm"}]}),
        ("family/own", {"relation": "Mother", "status": "living"}),
        ("followups", {"text": "Ask about it", "due": "2026-12-01"}),
        ("costs/plans", {"start": "2026-01-01", "deductible": 500, "oop": 3000}),
        ("medications/own", {"name": "Madeupine", "dose": "1 tablet", "start": "2026-01-01"}),
    ):
        _quiet(s, "owner", "POST", path, body)
    from server import records
    claim = records.assemble(s.db, s.pid)["costs"][0]["id"]
    _quiet(s, "owner", "POST", "appeals", {"claim": claim, "care": "after", "denied": "2026-10-10"})
    _quiet(s, "owner", "PUT", "settings/journal.groups",
           {"value": [{"name": "Made day", "symptoms": ["Made-up ache"]}]})
    _quiet(s, "owner", "POST", "prep/general/items", {"kind": "question", "text": "A made-up question", "private": True})
    up = _quiet(s, "owner", "POST", "uploads")["id"]
    _quiet(s, "owner", "PUT", f"uploads/{up}/files?path=kept.txt", b"made up")
    _quiet(s, "owner", "POST", f"uploads/{up}/finish")   # its files go with the export
    raw = _quiet(s, "owner", "GET", "export", kind="application/zip")
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        return zipped(*((name, zf.read(name)) for name in sorted(zf.namelist())))


def export_back(s):
    """Into the profile it came from, then into an empty one, on the page and on the command line."""
    from server import export, profiles
    data = _everything(s)
    s.db.execute("DELETE FROM visit_prep_items WHERE private_to IS NOT NULL")   # the owner's own: the export has it
    mine = s.pid
    jid, _ = read(s, [("made-export.zip", data)], by="owner")
    look(s, jid)   # by another: nothing of the uploader's Only me file
    confirm(s, jid, by="owner")

    def empty(db):
        who = db.execute("SELECT id FROM users WHERE username='recorder'").fetchone()[0]
        return profiles.create_profile(db, "Another", who)
    s.pid = s.step("profile.create", empty)

    def manage(db):
        path = os.path.join(s.work_dir, "tmp", "made-export.zip")
        with open(path, "wb") as f:
            f.write(data)
        export.import_archive(db, s.pid, path)
    note(s, archive=base64.b64encode(data).decode("ascii"))
    s.step("manage.import", manage)
    undo(s, by="owner")   # the uploads the export put back go with it
    # an export whose uploads this server can't keep is refused before anything is replaced
    data = zipped(("data.json", b'{"built":"2026-11-01T00:00:00+00:00","events":[]}'), ("uploads/1/a.csv", b"abc"),
                  ("uploads/1/A.csv", b"abcdef"))
    note(s, archive=base64.b64encode(data).decode("ascii"))
    for limits_ in ({"UPLOAD_MAX_FILES": 1}, {"UPLOAD_MAX_FILE_MB": 4}, {"UPLOAD_MAX_TOTAL_MB": 8}, {}):
        with _limits(s, **({"MB": 1, "UPLOAD_MAX_FILE_MB": 100, "UPLOAD_MAX_TOTAL_MB": 100, **limits_} if limits_ else {})):
            def refused(db):
                try:
                    manage(db)
                except ValueError as e:
                    return str(e)
            said = s.step("manage.import", refused)
            note(s, refused=said)
    s.pid = mine


# ---------------------------------------------------------------- what an import's undo takes back, and what holds it

def brought(s):
    """An export that brings corrections, a lab match and a bill: its undo is held while a merge of one's own or a bill
    on Costs uses its document, and takes back what it brought, what hangs on a medication it renamed following."""
    from server import medications
    was = {"t": "2026-04-01T09:00:00", "k": "visit", "title": "Made visit"}
    med = {"t": "2026-04-02", "k": "med", "title": "Examplol 10 mg tablet"}
    base = s.records({"events": [{"id": 1, **was, "key": "made:v"}, {"id": 2, **med, "key": "made:m"},
                                 {"id": 3, "t": "2026-07-01T09:00:00", "k": "letter", "title": "Made letter", "key": "made:l"}]})[0]
    data = {"built": "2026-11-01T00:00:00+00:00",
            "events": [{"id": 90, "t": "2026-07-01T09:00:00", "k": "letter", "title": "Made letter brought", "key": "made:d"}],
            "details": {"90": {"type": "file", "url": "documents/a/letter.pdf"}},
            "corrections": {"edits": [{"action": "hide", "key": "made:v", "value": {"was": was}, "at": 1700000000},
                                      {"action": "rename", "key": "made:m", "value": {"was": med, "title": "Otheramide 5 mg tablet"},
                                       "at": 1700000001}]},
            "labmaps": [{"importer": "csv", "name": "Made-Y", "unit": "u", "loinc": "", "target": "Made marker",
                         "checked": True, "at": 1700000002}],
            "costBills": [{"service": "2026-07-01", "provider": "Made Clinic", "amount": 5, "file": "made:d"}]}
    jid, _ = taken(s, [("made.zip", zipped(("data.json", json.dumps(data).encode()), ("documents/a/letter.pdf", _pdf())))])
    confirm(s, jid)
    iid = latest(s)
    s.ask("editor", "POST", "medications/reminders", {"med": medications.med_key("Otheramide 5 mg tablet"), "times": ["09:00"],
                                                      "days": ["mo"], "start": "2026-11-01"}, want=201)
    mine = s.db.execute("SELECT id FROM events WHERE import_id=? AND id IN (SELECT MAX(id) FROM events WHERE import_id=?)",
                        (base, base)).fetchone()[0]
    theirs = s.db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchone()[0]
    s.ask("editor", "POST", "edits", {"event": mine, "action": "merge", "other": theirs}, want=201)
    undo(s, iid, want=409)   # its document shows on a record of one's own
    s.ask("editor", "DELETE", f"edits/{latest(s, 'edits')}")
    undo(s, iid, want=409)   # and is a bill's file
    s.ask("editor", "DELETE", f"costs/bills/{latest(s, 'cost_bills')}")
    undo(s, iid)


def receipts(s):
    """Payments typed with a file: the undo is held while a payment that came another way has the file as its receipt,
    and the upload stays while another import's document lies in it."""
    from server import manual_items
    up = send(s, [("receipt.pdf", _pdf())])

    def typed(amount):
        s.ask("editor", "POST", "manual", {"save": True, "items": [{
            "kind": "payment", "date": "2026-10-02", "payee": "Made Clinic", "amount": amount, "upload": str(up),
            "file": "receipt.pdf"}]})
        return latest(s)
    first, second = typed("50"), typed("60")
    key = manual_items._hkey("receipt", "2026-10-02", "Made Clinic", 50.0, "receipt.pdf")
    paid = {"built": "2026-11-01T00:00:00+00:00", "events": [], "outOfPocket": {"payments": [
        {"d": "2026-10-03", "payee": "Other Clinic", "amount": 20, "key": "made:paid", "receipt": key}]}}
    jid, _ = taken(s, [("data.json", json.dumps(paid).encode())])
    confirm(s, jid)
    undo(s, first, want=409)
    undo(s)
    undo(s, first)   # the other payment's receipt lies in the same upload, which stays
    undo(s, second)


# ---------------------------------------------------------------- a scanned read

def _layout(dated=True):
    """What text recognition says of a made-up report's first page: its words where they were printed, one of them
    read with little confidence. dated False: without the line saying when it was collected."""
    from server import ocr_lines
    generate = _generate()
    rows = [*generate.QUEST_ROWS[:4], "NOT A RESULT 12 in a line of its own", "ANOTHER LINE 7.5 ng/mL"]
    words, scale, across = [], 200 / 72, 5.0
    for x, y, text, size, _ in generate.quest(rows=rows)[0]:
        if not dated and text.startswith("Collected"):
            continue
        at = 0
        for word in text.split(" "):
            if word:
                wide = across
                words.append({"text": word, "left": round((x + at * wide) * scale), "top": round((792 - y - size * 0.7) * scale),
                              "width": round(len(word) * wide * scale), "height": round(size * 0.7 * scale),
                              "conf": 40 if word == "88" else 95})
            at += len(word) + 1
    lines = ocr_lines.lines(words)
    return {"state": "read", "why": None, "count": 1, "capped": False, "pages": [
        {"n": 1, "source": "ocr", "lines": lines, "size": [1700, 2200], "picture": ("image/png", png(2)), "none": None}]}


def _stored(s, data, ext):
    """Before the first step: a document of the profile's, its file sealed -> its id."""
    from server import crypto
    doc = f"madedocument{ext}"
    path = os.path.join(s.work_dir, "records", f"{doc}.{ext}")
    crypto.write_file(path, data)
    s.db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, ?)", (doc, s.pid, crypto.enc(path), ext))
    return doc


def _recognising(s, got, said=None):
    """Text recognition replaced by what got says, until the block ends; said: the note of it, where it is short."""
    from server import ocr
    note(s, **{"ocr.layout": said or json.loads(json.dumps(got, default=lambda b: {"base64": base64.b64encode(b).decode()}))})

    @contextlib.contextmanager
    def held():
        with replaced(ocr, "layout", lambda *a, **k: got), replaced(ocr, "available", lambda: True):
            yield
    return held()


def _read_results(s, doc):
    from server import jobs

    def start(db):
        who = db.execute("SELECT id FROM users WHERE username='editor'").fetchone()[0]
        return jobs.read_results(db, s.pid, doc, who)
    return s.step("read_results", start)


def _added(s, name, data):
    """Before the first step: a document added on its own -> its id."""
    up = _quiet(s, "editor", "POST", "uploads")["id"]
    _quiet(s, "editor", "PUT", f"uploads/{up}/files?path={name}", data)
    _quiet(s, "editor", "POST", f"uploads/{up}/finish")
    _quiet(s, "editor", "POST", "documents/add", {"upload": up, "files": [name]})
    return s.db.execute("SELECT id FROM documents ORDER BY rowid DESC LIMIT 1").fetchone()[0]


def scan(s):
    from acts import Parts
    _quiet(s, "editor", "PUT", "/api/settings/user/dates.timeZone", {"value": "Pacific/Kiritimati"})   # a day ahead
    paged = _added(s, "report.pdf", _report(s))
    added = latest(s)
    doc = _stored(s, png(), "png")
    text = _stored(s, b"made up", "txt")
    from server import crypto, jobs, ocr
    s.ask("editor", "POST", "documents/nothing/read-results", want=404)
    s.ask("editor", "POST", f"documents/{text}/read-results", want=400)
    s.ask("editor", "POST", f"documents/{doc}/read-results", want=409)   # no text recognition here
    with _recognising(s, _layout()):
        note(s, fault="ocr.max-bytes", on=True)
        with replaced(ocr, "MAX_BYTES", 1):
            s.ask("editor", "POST", f"documents/{doc}/read-results", want=400)
        note(s, fault="ocr.max-bytes", on=False)
        with _limits(s, MB=1, UPLOAD_MAX_FILE_MB=4):
            s.ask("editor", "POST", f"documents/{doc}/read-results", want=413)
        with _full(s, "disk.copy", crypto.StreamWriter, "write"):
            s.ask("editor", "POST", f"documents/{doc}/read-results", want=500)
        jid = _read_results(s, doc)
        s.ask("editor", "POST", f"documents/{doc}/read-results", want=409)
        s.work()
        job = look(s, jid)
        rows, unread, head = job["scan"]["rows"], job["scan"]["unread"], "h1"
        url = f"jobs/{jid}/scan"
        s.ask("viewer", "GET", f"{url}/page/1", want=403)
        s.ask("editor", "GET", f"{url}/page/1")
        s.ask("editor", "GET", f"{url}/page/2", want=404)
        s.ask("editor", "GET", "jobs/999/scan/page/1", want=404)
        marked = [r["ref"] for r in rows if r["checks"]]
        plain = [r["ref"] for r in rows if not r["checks"]]
        lines = [u["ref"] for u in unread]
        if len(plain) != 2 or len(marked) != 1 or len(lines) != 2:
            raise RuntimeError(f"the made-up page reads otherwise: {len(plain)} {len(marked)} {len(lines)}")
        (one, three), two = plain, marked[0]
        s.ask("editor", "POST", f"jobs/{jid}/confirm", want=409)   # nothing decided yet
        for by, want in ((None, 401), ("viewer", 403), ("none", 404), ("admin", 404)):
            s.ask(by, "POST", url, {"confirm": [one]}, want=want)
        typed = {"value": "91", "flag": "H", "unit": "mg/dL", "range": "65-99"}
        for body in ({"confirm": [two, one]}, {"change": {two: {}}}, {"change": {head: {"provider": "x"}}}):
            s.ask("editor", "POST", url, body, want=400)
        with _full(s, "disk.summary", jobs, "_asked", sqlite3.OperationalError("database or disk is full")):
            s.ask("editor", "POST", url, {"confirm": [one]}, want=500)   # the page's file is put back as it was
        s.ask("editor", "POST", url, {"confirm": [one], "leave": [three, lines[0]]})
        for said in ({"provider": "P" * 81}, {"specimen": "zx 9182"}, {"specimen": "x" * 41}):
            s.ask("editor", "POST", url, {"change": {head: {"provider": "LIN", "specimen": "", **said}}}, want=400)
        s.ask("editor", "POST", url, {"confirm": [head, lines[0]]}, want=400)   # the header is confirmed alone
        read_day = job["scan"]["report"]["dates"][0]   # the day it was collected, corrected
        s.ask("owner", "POST", url, {
            "add": {lines[1]: {"name": "M" * 80, **typed, "flag": "LL", "date": "11/15/2026"}},   # tomorrow, on the server
            "change": {two: {**typed, "flag": "HH"},
                       head: {"provider": "P" * 60, "specimen": "ZX918273A", "dates": {read_day: "03/12/2026"}}}})
        new = {"name": "x", **typed}
        for body in ({}, {"confirm": ["nothing"]}, {"leave": [head]}, {"undo": ["r"]}, {"confirm": [one]}, {"confirm": [two, "x"]},
                     {"confirm": [one, one]}, {"add": {lines[0]: {**new, "name": ""}}},
                     {"add": {lines[0]: new}}):
            s.ask("editor", "POST", url, body, want=400)
        s.ask("editor", "POST", url, {"undo": [lines[0]]})
        for said in ({"name": ""}, {"name": "n" * 81}, {"value": "not one!"}):
            s.ask("editor", "POST", url, {"add": {lines[0]: {**new, **said}}}, want=400)
        for said in ({"value": "x" * 201}, {"range": "x" * 201}, {"unit": "x" * 41}, {"flag": "Q"},
                     {"date": "14/03/2026"}, {"date": "11/16/2026"}):
            s.ask("editor", "POST", url, {"add": {lines[0]: {**new, **said}}}, want=400)
        s.ask("editor", "POST", url, {"confirm": ["r" * 41]}, want=422)
        s.ask("editor", "POST", "jobs/999/scan", {"confirm": [one]}, want=404)
        many = Parts((b'{"confirm":["r"', 1), (b',"r"', 9_999), (b'],"leave":["r"]}', 1))
        s.ask("editor", "POST", url, many, want=422, headers={"content-type": "application/json"})

        def gone(*a, **k):
            raise FileNotFoundError(errno.ENOENT, "made up")
        for name, read in (("page.gone", gone), ("page.other", lambda *a, **k: b"GIF89a")):
            note(s, fault=name, on=True)
            with replaced(crypto, "read_file", read):
                s.ask("editor", "GET", f"{url}/page/1", want=404)
                if name == "page.gone":
                    s.ask("editor", "POST", url, {"leave": [lines[0]]}, want=409)
            note(s, fault=name, on=False)
        # a line added with no date: the other rows' day
        s.ask("editor", "POST", url, {"add": {lines[0]: {"name": "Made undated", **typed, "flag": "A"}}})
        confirm(s, jid)
        s.ask("editor", "POST", url, {"leave": [lines[0]]}, want=409)
        s.ask("editor", "GET", f"{url}/page/1", want=409)
        look(s, jid)
        undo(s)
    queue(s, send(s, [("1.png", png()), ("2.png", png(2))]), importer="scan-labs")   # a page at a time only
    with expected():
        s.work()
    jid = _read_results(s, paged)   # a document's page with its own text: read as it says, nothing to take back
    s.work()
    job = look(s, jid)
    s.ask("editor", "POST", f"jobs/{jid}/scan", {"undo": [job["scan"]["rows"][0]["ref"]]}, want=400)
    confirm(s, jid)
    undo(s, added)   # the document's import: the copy its results were read from goes with it
    with _recognising(s, _layout(dated=False), {"as": "the first, without its line starting Collected"}):   # a page that says no day: an added line has to give its own
        jid = _read_results(s, doc)
        s.work()
        line = look(s, jid)["scan"]["unread"][0]["ref"]
        s.ask("editor", "POST", f"jobs/{jid}/scan", {"add": {line: {"name": "Made marker", "value": "9", "flag": "",
                                                                    "unit": "u", "range": ""}}}, want=400)

        def earlier(db):   # the review's file as one before values could be decided left it
            path = jobs.preview_path(s.pid, jid)
            held = json.loads(crypto.read_file(path))
            held.pop("scan")
            crypto.write_file(path, json.dumps(held).encode())
        note(s, review="without the scan")
        s.step("review.earlier", earlier)
        s.ask("editor", "POST", f"jobs/{jid}/scan", {"confirm": [line]}, want=409)
        s.ask("editor", "POST", f"jobs/{jid}/discard")
    with _recognising(s, {"state": "failed", "why": "unreadable"}):   # text recognition can't read it
        jid = _read_results(s, doc)
        with expected():
            s.work()
        look(s, jid)


# ---------------------------------------------------------------- files set aside

def aside(s):
    """A picture sent beside a spreadsheet isn't read: it is offered as a document and kept, or goes with the import."""
    files = ONE + [("photo.png", png())]
    jid, job = read(s, files)
    held = s.db.execute("SELECT aside FROM jobs WHERE id=?", (jid,)).fetchone()[0]
    confirm(s, jid)
    look(s, jid)
    s.ask("editor", "GET", f"uploads/{held}")
    s.ask("editor", "POST", "documents/add", {"upload": held, "files": ["photo.png"]}, want=201)
    s.ask("editor", "GET", "imports")
    undo(s, by="owner")
    jid, job = taken(s, files)
    s.ask("editor", "POST", f"jobs/{jid}/discard")
    queued(s, [("notes.txt", b"nothing any importer knows\n"), ("photo.png", png())])
    with expected():
        s.work()   # the read fails: the picture is set aside all the same


# ---------------------------------------------------------------- what a review is answered with

def _person(s, key, value):
    """The editor sets a setting of their own."""
    s.ask("editor", "PUT", f"/api/settings/user/{key}", {"value": value})


def answers(s):
    """A name matched to a series already here, dates that read either way, and columns chosen by hand."""
    jid = queued(s, ONE)
    s.work()
    confirm(s, jid)
    text = b"Date,Test,Result,Units\n2025-06-01,Glucose (made up),99,mg/dL\n"
    jid, job = taken(s, [("more.csv", text)])
    s.ask("editor", "POST", f"jobs/{jid}/reread", {"columns": {"more.csv": {"0": "date"}}}, want=400)
    s.ask("editor", "POST", f"jobs/{jid}/scan", {"confirm": ["x"]}, want=409)   # not a scanned read
    refs = [e["ref"] for e in job.get("labs") or []]
    s.ask("editor", "POST", f"jobs/{jid}/confirm", {"labs": {refs[0]: "Nothing offered"}}, want=400)
    s.ask("editor", "POST", f"jobs/{jid}/confirm", {"units": {"u:9": {"choice": "sideways"}}}, want=422)
    confirm(s, jid, {"labs": {refs[0]: job["labs"][0].get("target")}, "same": ["m:nothing"]})
    undo(s)   # the name's match goes with it
    _person(s, "dates.format", "dmy")   # which an ambiguous date is read by from here on
    jid, job = read(s, cut(folder("csv", "ambiguous_dates")))
    s.ask("editor", "POST", f"jobs/{jid}/reread", {"dates": {"nothing.csv": {"/": "day first"}}}, want=400)
    asked = job.get("dates") or {}
    s.ask("editor", "POST", f"jobs/{jid}/reread",
          {"dates": {name: {sep: "day first" for sep in found} for name, found in asked.items()}}, want=202)
    s.work()
    jid = queue(s, send(s, [("odd.csv", b"When,What,How much\n01/02/2025,Made marker,4\n")]))
    s.work()
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=400)
    for body in ({"columns": {"odd.csv": []}}, {"columns": {"other.csv": {}}}, {"columns": {"odd.csv": {"0": "nothing"}}}, {"money_out": {"odd.csv": "negative"}},
                 {"choose": {"all": True}}, {"match_again": True}):
        s.ask("editor", "POST", f"jobs/{jid}/reread", body, want=400)
    columns = {"columns": {"odd.csv": {"0": "date", "1": "test", "2": "value"}}}
    s.ask("editor", "POST", f"jobs/{jid}/reread", columns, want=202)
    s.work()
    asked = unseen(s, jid).get("dates") or {}   # which way its dates read: answered, then the columns chosen again
    s.ask("editor", "POST", f"jobs/{jid}/reread",
          {"dates": {name: {sep: "month first" for sep in found} for name, found in asked.items()}}, want=202)
    s.work()
    s.ask("editor", "POST", f"jobs/{jid}/reread", {"match_again": True}, want=202)
    s.work()
    look(s, jid)
    s.ask("editor", "POST", f"jobs/{jid}/reread", columns, want=202)
    s.work()
    confirm(s, jid)
    first = latest(s)
    jid, _ = taken(s, [("odd.csv", b"When,What,How much\n03/04/2025,Made marker,5\n")])   # the columns are remembered
    confirm(s, jid)
    undo(s, first)   # used since: kept
    undo(s)


# ---------------------------------------------------------------- the setup build, and what follows its records

def _built(s, title, at):
    """The setup build written: one claim of that title, with no key of its own, its file's time at."""
    from server import config
    data = json.dumps({"events": [{"id": 1, "t": "2026-04-10T10:00:00", "k": "claim", "title": title, "sub": "Made Clinic"}],
                       "details": {"1": {"type": "claim", "billed": 50, "paid": 0, "owe": 50, "status": "PAID"}},
                       "costs": [{"id": 1, "d": "2026-04-10", "ins": "Made Plan", "billed": 50, "paid": 0, "owe": 50,
                                  "status": "PAID", "kind": "medical", "prov": "Made Clinic", "title": title}]}).encode()

    def write(db):
        os.makedirs(config.BUILD_DIR, exist_ok=True)
        path = os.path.join(config.BUILD_DIR, "data.json")
        with open(path, "wb") as f:
            f.write(data)
        os.utime(path, (at, at))
    s.step("setup.build", write)


def _load_build(s):
    """What the app does on finding a newer setup build than a linked profile's."""
    from server import profiles
    s.step("load_build", profiles.sync_build)


def rebuild(s):
    """The setup build loaded, rebuilt and loaded again: its import can't be undone, and an appeal follows its claim as
    the claim's key changes with its title (appeals.move_keys). One that can't be moved stops that load, which keeps
    the build before."""
    from server import appeals
    s.db.execute("UPDATE profiles SET linked_build=1 WHERE id=?", (s.pid,))
    _built(s, "Office visit", int(AT) - 300)
    _load_build(s)
    undo(s, want=409)
    claim = s.db.execute("SELECT id FROM events WHERE profile_id=?", (s.pid,)).fetchone()[0]
    s.ask("editor", "POST", "appeals", {"claim": claim, "care": "after"}, want=201)
    _built(s, "Office visit, corrected", int(AT) - 200)
    _load_build(s)
    s.ask("editor", "GET", "appeals")

    def refuse(body):
        raise ValueError("made up")
    _built(s, "Office visit, corrected again", int(AT) - 100)
    note(s, fault="appeals.move", on=True)
    logged = logging.getLogger("sanguity.profiles")
    logged.disabled = True
    with replaced(appeals, "_enc", refuse):
        _load_build(s)
    logged.disabled = False
    note(s, fault="appeals.move", on=False)
    s.ask("editor", "GET", "appeals")


# ---------------------------------------------------------------- which unit a result is in

def units(s):
    """A test sent in two units that can't be told apart without being asked: which it is has to be said before it is
    saved, only with what was offered, and on a review that still asks it as it is asked now."""
    from server import crypto
    from server import db as dbm
    jid = queued(s, [("one.csv", b"Date,Test,Result,Units\n2025-01-08,Quixotin,12,ng/mL\n")])
    s.work()
    confirm(s, jid)
    jid, job = read(s, [("two.csv", b"Date,Test,Result,Units\n2025-02-09,QUIXOTIN,9,mg/L\n")])
    asked = job["units"][0]
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=400)
    s.ask("editor", "POST", f"jobs/{jid}/confirm", {"units": {asked["ref"]: {"choice": "other", "target": "Nothing"}}}, want=400)

    def earlier(db):
        shown = json.loads(crypto.dec(db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()[0]))
        shown["units"] = [{k: v for k, v in e.items() if k != "sure"} for e in shown["units"]]
        with dbm.transaction(db):
            db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps(shown)), jid))
    note(s, review="planned before a question said whether it is sure")
    s.step("review.earlier", earlier)
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=409)
    s.ask("editor", "POST", f"jobs/{jid}/discard")
    def three(day, name, unit):
        return [(f"{unit[:2]}{day[:2]}.csv", f"Date,Test,Result,Units\n2025-{day},{name},4,{unit}\n".encode())]
    for name, unit, choice, twice in (("QUIXOTIN", "mg/L", "together", False), ("Quixotin", "IU/L", "apart", True),
                                      ("Quixotin", "mmol/L", "apart", False)):
        jid, job = taken(s, three("03-10", name, unit))
        confirm(s, jid, {"units": {job["units"][0]["ref"]: {"choice": choice}}})
        if twice:   # the answer is remembered: the same again asks nothing, and the answer is then in use
            first = latest(s)
            jid, job = taken(s, three("04-11", name, unit))
            confirm(s, jid)
            undo(s)
            undo(s, first)
        else:   # its answer, used by nothing since, goes with it
            undo(s)


# ---------------------------------------------------------------- every state, and who may do what

def states(s):
    files = ONE
    for by, want in ((None, 401), ("viewer", 403), ("none", 404), ("admin", 404)):
        s.ask(by, "POST", "uploads", want=want)
    up = new(s, "owner")
    put(s, up, *files[0], by="owner")
    url = f"uploads/{up}"
    for by, want in ((None, 401), ("viewer", 403), ("none", 404), ("admin", 404)):
        put(s, up, "a.txt", b"x", by=by, want=want)
        s.ask(by, "POST", url + "/finish", want=want)
        s.ask(by, "POST", url + "/import", want=want)
        s.ask(by, "DELETE", url, want=want)
    s.ask("editor", "GET", url)
    s.ask("editor", "POST", url + "/import", want=202)   # queued before it is finished: the read says so
    with expected():
        s.work()
    s.ask("owner", "POST", url + "/finish")
    put(s, up, "late.txt", b"x", want=409)
    s.ask("editor", "POST", url + "/finish", want=409)
    s.ask("editor", "POST", url + "/import", {"importer": "nothing"}, want=400)
    s.ask("editor", "POST", "uploads/999/import", want=404)
    for path, body in (("import", {"importer": 5}), ("files?path=", None)):
        s.ask("editor", "POST" if body else "PUT", f"{url}/{path}", body or b"x", want=422 if body else 400)
    s.ask("editor", "GET", "uploads/999", want=404)
    jid = queue(s, up, by="owner", importer="csv")
    for by, want in ((None, 401), ("viewer", 403), ("none", 404), ("admin", 404)):
        for path, body in (("confirm", None), ("discard", None), ("reread", {})):
            s.ask(by, "POST", f"jobs/{jid}/{path}", body, want=want)
        s.ask(by, "GET", "jobs", want=want)
        s.ask(by, "GET", f"jobs/{jid}", want=want)
    for path, body in (("confirm", None), ("discard", None), ("reread", {}), ("scan", {"confirm": ["x"]})):
        s.ask("editor", "POST", f"jobs/{jid}/{path}", body, want=409)   # queued
    s.ask("editor", "DELETE", url, want=409)
    with expected():
        s.work()
    for path, body in (("confirm", {"keep": "x"}), ("confirm", {"same": [1]}), ("reread", {"match_again": 2}),
                       ("scan", {"confirm": "x"})):
        s.ask("editor", "POST", f"jobs/{jid}/{path}", body, want=422)
    s.ask("editor", "GET", "jobs?state=preview")
    s.ask("editor", "GET", "jobs?state=lost", want=400)
    s.ask("editor", "GET", "jobs/999", want=404)
    s.ask("editor", "POST", f"jobs/{jid}/scan", {"confirm": ["x"]}, want=409)   # not a scanned read
    s.ask("editor", "GET", f"jobs/{jid}/scan/page/1", want=409)
    s.ask("editor", "POST", f"jobs/{jid}/reread", {}, want=400)
    s.ask("editor", "DELETE", url, want=409)   # waiting
    s.ask("editor", "POST", f"jobs/{jid}/discard")
    for path, body in (("confirm", None), ("discard", None), ("reread", {})):
        s.ask("owner", "POST", f"jobs/{jid}/{path}", body, want=409)
        s.ask("owner", "POST", f"jobs/999/{path}", body, want=404)
    s.ask("editor", "GET", url)
    # a failed read, a saved one, and uploads discarded while nothing uses them
    jid = queued(s, [("notes.txt", b"nothing any importer knows\n")])
    with expected():
        s.work()
    s.ask("editor", "POST", f"jobs/{jid}/discard", want=409)
    jid = queued(s, files)
    with expected():
        s.work()
    confirm(s, jid)
    for path, body in (("confirm", None), ("discard", None), ("reread", {})):
        s.ask("editor", "POST", f"jobs/{jid}/{path}", body, want=409)
    kept = s.db.execute("SELECT upload_id FROM jobs WHERE id=?", (jid,)).fetchone()[0]
    s.ask("editor", "POST", f"uploads/{kept}/import", want=409)
    s.ask("editor", "DELETE", f"uploads/{kept}")
    iid = latest(s)
    for by, want in ((None, 401), ("viewer", 403), ("none", 404), ("admin", 404)):
        undo(s, iid, by=by, want=want)
        s.ask(by, "PUT", f"imports/{iid}/name", {"name": "x"}, want=want)
    for by, want in ((None, 401), ("none", 404), ("admin", 404)):
        s.ask(by, "GET", "imports", want=want)
    s.ask("owner", "PUT", f"imports/{iid}/name", {"name": "Made"})
    undo(s, iid, by="owner")
    up = uploaded(s, files)
    s.ask("owner", "DELETE", f"uploads/{up}")
    s.ask("editor", "DELETE", f"uploads/{up}")   # removed already: as the first time
    s.ask("editor", "GET", f"uploads/{up}")
    put(s, up, "a.txt", b"x", want=409)
    s.ask("editor", "POST", f"uploads/{up}/import", want=202)   # queued all the same: the read says so
    with expected():
        s.work()
    s.ask("editor", "DELETE", "uploads/999", want=404)
    again = [{"id": 1, "t": "2026-01-01T09:00:00", "k": "visit", "title": t, "key": f"made:{t}"} for t in "ab"]
    queued(s, [("data.json", json.dumps({"built": "2026-11-01T00:00:00+00:00", "events": again}).encode())])
    with expected():
        s.work()   # two records with one number: what the importer returns is refused
    # an undo refused while a document of the import is a bill's file
    up = uploaded(s, [("letter.pdf", _pdf())])
    s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["letter.pdf"]}, want=201)
    iid = latest(s)
    doc = s.db.execute("SELECT id FROM documents WHERE import_id=?", (iid,)).fetchone()[0]
    s.ask("editor", "POST", f"documents/{doc}/read-results", want=202)
    undo(s, iid, want=409)   # its lab results are being read
    with expected():
        s.work()
    jid = queued(s, [("odd.bin", b"\x00\x01made")])   # no importer says a word about it
    with expected():
        s.work()
    s.ask("editor", "POST", "costs/bills", {"service": "2026-10-01", "provider": "Made Clinic", "amount": 50,
                                            "file_import": iid}, want=201)
    undo(s, iid, want=409)


def _pdf():
    with open(os.path.join(IMPORTERS, "pdf-labs", "unrecognised.pdf"), "rb") as f:
        return f.read()


# ---------------------------------------------------------------- a stop at each stage, and the next start

class Stop(BaseException):
    """The app stops here: nothing after it runs."""


def _stop(s, where, module=None, name=None, after=False):
    """The queued job run until the app stops in module.name: before it does anything, or after."""
    from server import jobs

    def run(db):
        def stop(*a, **k):
            if after:
                was(*a, **k)
            raise Stop
        jid = db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY id").fetchone()[0]
        with replaced(module or jobs, name or "_read", stop) as was:
            with contextlib.suppress(Stop):
                jobs.run(jid)
                raise RuntimeError(f"stop.{where}: the job never got there")
    s.step(f"stop.{where}", run)


def start(s):
    """What the app's start does of these, in its order."""
    from server import cycle_tracking, export, jobs, uploads, watch_keys

    def run(db):
        cycle_tracking.restored(db)
        cycle_tracking.forget_done(db)
        watch_keys.publish(db)
        uploads.cleanup(db)
        uploads.sweep_plain()
        export.strip_all(db)
        cycle_tracking.strip_old(db)
        jobs.recover(db, True)
        jobs.sweep_waiting(db)
    s.step("start", run)


def stops(s):
    from server import activity, crypto, jobs
    from server import records as rows
    files = ONE
    _added(s, "letter.pdf", _pdf())

    queue(s, send(s, files))   # never taken
    start(s)
    jid = queued(s, files)
    _stop(s, "reading")
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=409)   # it is still being read
    start(s)
    queued(s, files)
    _stop(s, "preview-written", crypto, "write_file", after=True)
    start(s)
    jid = queued(s, files)
    s.work()
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=202)
    start(s)   # confirmed and never taken: back at its review
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=202)
    _stop(s, "saving", rows, "store", after=True)
    start(s)
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=202)
    _stop(s, "saving-last", activity, "log", after=True)
    start(s)
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=202)
    _stop(s, "saved", jobs, "_remove_preview")
    start(s)
    # a payments file left waiting for its choice is discarded by a start a week on, and not one a day short of it
    waiting = queued(s, cut(folder("payments-csv", "actual-budget")))
    s.work()
    # and one confirmed and stopped as it was saved, which is never discarded for waiting
    confirmed = queued(s, cut(folder("payments-csv", "actual-budget")))
    s.work()
    job = json.loads(s._call("editor", "GET", f"/api/profiles/{s.pid}/jobs/{confirmed}", b"", None, {})[2])
    s.ask("editor", "POST", f"jobs/{confirmed}/reread", {"choose": _pick(job["choices"])}, want=202)
    s.work()
    s.ask("editor", "POST", f"jobs/{confirmed}/confirm", want=202)
    _stop(s, "saving", rows, "store", after=True)
    start(s)
    queued_at = s.db.execute("SELECT created FROM jobs WHERE id=?", (waiting,)).fetchone()[0]
    s.clock(queued_at + 6 * 86400)
    start(s)

    def halfway(db):   # what a stop while a file was written or an upload removed leaves behind
        from server import config
        top = os.path.join(config.DATA_DIR, "profiles", str(s.pid), "uploads")
        live = db.execute("SELECT upload_id FROM jobs WHERE id=?", (waiting,)).fetchone()[0]
        for name in (os.path.join(str(live), "made.tmp"), os.path.join(".discarding-9", "f"), os.path.join("99", "f")):
            os.makedirs(os.path.dirname(os.path.join(top, name)), exist_ok=True)
            with open(os.path.join(top, name), "wb") as f:
                f.write(b"half")
        os.makedirs(os.path.join(tempfile.gettempdir(), "sanguity-unzip-made"), exist_ok=True)   # a zip's readable copy
    note(s, left=["uploads/<the waiting one>/made.tmp", "uploads/.discarding-9/f", "uploads/99/f",
                  "<temporary files>/sanguity-unzip-made"])
    s.step("halfway", halfway)
    start(s)
    note(s, temporary=sorted(n for n in os.listdir(tempfile.gettempdir()) if n.startswith("sanguity-unzip-")))
    s.clock(queued_at + 7 * 86400 + 3600)
    start(s)
    look(s, waiting)
    look(s, confirmed)
    s.clock(AT)
    # a review that waited across a start, and uploads nobody finished
    jid = queued(s, [("two.csv", ONE[0][1].replace(b"104", b"92").replace(b"01-08", b"04-09"))])
    s.work()
    half = new(s)
    put(s, half, "a.csv", b"Date,Test,Result\n")
    unread = send(s, files)
    # a saved document (put there before the first step) and a review with a picture set aside, both to stay
    pictured = queued(s, files + [("photo.png", png())])
    s.work()
    s.clock(AT + 2 * 86400)
    start(s)
    s.ask("editor", "GET", f"uploads/{half}", want=404)
    s.ask("editor", "GET", f"uploads/{unread}")
    look(s, jid)
    confirm(s, jid)
    for days in (3, 40):
        s.clock(AT + days * 86400)
        start(s)
    look(s, pictured)


# ---------------------------------------------------------------- zips, paths and limits

def send_unfinished(s, files):
    up = new(s)
    for path, data in files:
        put(s, up, path, data)
    return up


def _entry(name, **kw):
    info = zipfile.ZipInfo(name, (2026, 11, 1, 0, 0, 0))
    for k, v in kw.items():
        setattr(info, k, v)
    return info


def _flag_encrypted(data):
    """The zip with its first entry marked as password-protected, in both places it says so."""
    out = bytearray(data)
    for mark, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        out[out.find(mark) + at] |= 1
    return bytes(out)


def zips(s):
    limits(s)
    from server import uploads
    up = send_unfinished(s, [("many.zip", zipped(("a", b"1"), ("b", b"2"), ("c", b"3")))])
    note(s, limits={"MAX_ZIP_ENTRIES": 2})
    with replaced(uploads, "MAX_ZIP_ENTRIES", 2):
        s.ask("editor", "POST", f"uploads/{up}/finish", want=413)
    note(s, limits={})
    inside = [("a/one.csv", b"Date,Test,Result\n2025-01-01,Made,4\n"), ("__MACOSX/a/._one.csv", b"junk"), ("a/", b"")]
    up = send(s, [("made.zip", zipped(*inside)), ("inner/other.zip", zipped(("x.txt", b"x")))])
    s.ask("editor", "GET", f"uploads/{up}")
    up = send(s, [("nothing.zip", zipped()), ("b.txt", b"b")])
    half = zipped(("one.txt", b"x" * 100))
    for files in (
        [("link.zip", zipped((_entry("l", external_attr=0o120777 << 16), b"/etc")))],
        [("packed.zip", zipped(("a", b"x" * 100), method=zipfile.ZIP_LZMA))],
        [("locked.zip", _flag_encrypted(zipped(("a", b"x"))))],
        [("up.zip", zipped(("../a", b"x")))],
        [("long.zip", zipped(("x" * 256, b"x")))],
        [("cut.zip", half[:len(half) // 2])],
        [("twice.zip", zipped(("stra\u00dfe", b"1"), ("STRASSE", b"2")))],   # one name, letter case folded
        [("under.zip", zipped(("a", b"1"), ("a/b", b"2")))],
        [("clash.zip", zipped(("c.txt", b"1"))), ("clash/c.txt", b"2")],
        [("bomb.zip", zipped(("z", b"\x00" * 3_000_000)))],
        [("only.zip", zipped())],
        [("empty.txt", b"")],
        [("not.zip", b"made up, and no zip")],
    ):
        up = new(s)
        for path, data in files:
            put(s, up, path, data)
        s.ask("editor", "POST", f"uploads/{up}/finish", want=s_refused(s, up))
    up = new(s)
    s.ask("editor", "POST", f"uploads/{up}/finish", want=400)   # nothing sent
    for path, want in (("", 400), (" ", 400), ("/a", 400), ("C:a", 400), ("a\\b", 400), ("a\x01", 400), ("./", 400),
                       ("a/../b", 400), ("/".join("d" * 33), 400), ("x" * 256, 400), ("y/" * 600, 400)):
        put(s, up, path, b"x", want=want)
    put(s, up, "Folder/./A.txt", b"x")
    put(s, up, "folder//a.txt", b"x", want=409)
    put(s, up, "cafe\u0301.txt", b"x")
    put(s, up, "caf\u00e9.txt", b"x", want=409)
    put(s, up, "Folder", b"x")
    s.ask("editor", "POST", f"uploads/{up}/finish", want=409)
    up = new(s)
    # a name's length is counted in bytes, a path's in characters (535 of them are 1,030 bytes, and taken); DEL is a
    # control character
    for path, want in (("\u00e9" * 128, 400), (("\u00e9" * 100 + "/") * 5 + "x" * 30, 200), (("x" * 200 + "/") * 5 + "x" * 30, 400),
                       ("a\x7f", 400)):
        put(s, up, path, b"x", want=want)
    send(s, [("A.ZIP", zipped(("x/__MACOSX/f", b"1"), ("y.txt", b"2")))])


def s_refused(s, up):
    """The status a refused finish of this upload is to get: its first refusal is the answer's."""
    from server import uploads
    names = [r["p"] for r in uploads._pending(s.db, up)]
    return 413 if "bomb.zip" in names else 409 if any(n in ("twice.zip", "under.zip", "clash.zip") for n in names) else 400


@contextlib.contextmanager
def _limits(s, **values):
    """The server's upload settings as values say, until the block ends."""
    from server import config
    was = config.setting
    note(s, limits=values)
    with replaced(config, "setting", lambda name, *a: values[name] if name in values else was(name, *a)), \
            replaced(config, "MB", values.get("MB", config.MB)):
        yield
    note(s, limits={})


def limits(s):
    with _limits(s, MB=1024, UPLOAD_MAX_FILE_MB=1, UPLOAD_MAX_TOTAL_MB=2, UPLOAD_MAX_FILES=3):
        s.ask("viewer", "GET", "/api/uploads/limits")
        from acts import Parts
        up = new(s)
        put(s, up, "most", Parts((b"\x00" * 64, 16)))
        s.ask("editor", "PUT", f"uploads/{up}/files?path=over", Parts((b"\x00" * 64, 16), (b"\x00", 1)), want=413)
        s.ask("editor", "PUT", f"uploads/{up}/files?path=unsaid", Parts((b"\x00" * 64, 16), (b"\x00", 1)), want=413,
              headers={"content-length": None})
        s.ask("editor", "PUT", f"uploads/{up}/files?path=many", b"x", headers={"content-length": "many"})
        s.ask("editor", "PUT", f"uploads/{up}/files?path=rest", Parts((b"\x00" * 64, 16)),
              want=413)
        put(s, up, "small", b"x")
        put(s, up, "fourth", b"x", want=413)
        s.ask("editor", "DELETE", f"uploads/{up}")
        for files, want in (([("z.zip", zipped(("a", b"1"), ("b", b"2"), ("c", b"3")))], 200),
                            ([("z.zip", zipped(("a", b"1"), ("b", b"2"), ("c", b"3"), ("d", b"4")))], 413),
                            ([("z.zip", zipped(("a", bytes(range(256)) * 9)))], 413)):
            up = new(s)
            for path, data in files:
                put(s, up, path, data)
            s.ask("editor", "POST", f"uploads/{up}/finish", want=want)
            s.ask("editor", "DELETE", f"uploads/{up}")
    up = new(s)
    for name in ("a", "b"):
        put(s, up, name, b"x" * 3)
    for lowered, path in (({"MB": 1, "UPLOAD_MAX_FILES": 1}, None), ({"MB": 1, "UPLOAD_MAX_TOTAL_MB": 4}, "empty")):
        with _limits(s, **lowered):
            if path:
                put(s, up, path, b"", want=413)   # nothing in it, and still past the total
            s.ask("editor", "POST", f"uploads/{up}/finish", want=413)
    with _limits(s, UPLOAD_MAX_ZIP_RATIO=2):
        up = new(s)
        put(s, up, "z.zip", zipped(("a", b"\x00" * 2_000_000)))
        s.ask("editor", "POST", f"uploads/{up}/finish", want=413)


# ---------------------------------------------------------------- a disk that fills

_Usage = collections.namedtuple("usage", "total used free")


@contextlib.contextmanager
def _full(s, name, module, attribute, error=None):
    def raises(*a, **k):
        raise error or OSError(errno.ENOSPC, "made up")
    note(s, fault=name, on=True)
    from server import uploads
    # what a message says is free is the same on every machine
    with expected(), replaced(module, attribute, raises), \
            replaced(uploads.shutil, "disk_usage", lambda path: _Usage(400 * 10**9, 100 * 10**9, 300 * 10**9)):
        yield
    note(s, fault=name, on=False)


def disk(s):
    from server import crypto, uploads
    from server import records as rows
    files = ONE
    up = new(s)
    with _full(s, "disk.upload", crypto.StreamWriter, "write"):
        put(s, up, "a.csv", b"Date\n", want=500)
    put(s, up, "z.zip", zipped(("a.csv", b"Date,Test,Result\n2025-01-01,Made,4\n")))
    with _full(s, "disk.unzip", uploads.crypto, "decrypt_to"):
        s.ask("editor", "POST", f"uploads/{up}/finish", want=507)
    with _full(s, "disk.unpack", crypto.StreamWriter, "write"):
        s.ask("editor", "POST", f"uploads/{up}/finish", want=507)
    with _full(s, "disk.unzip.io", uploads.crypto, "decrypt_to", OSError(errno.EIO, "made up")):
        s.ask("editor", "POST", f"uploads/{up}/finish", want=500)   # not a full disk: passed on
    s.ask("editor", "POST", f"uploads/{up}/finish")
    up = send(s, files)
    jid = queue(s, up)
    with _full(s, "disk.preview", crypto, "write_file"):
        s.work()
    look(s, jid)
    @contextlib.contextmanager
    def no_room():
        note(s, fault="disk.no-room", on=True)
        with expected(), replaced(uploads.shutil, "disk_usage", lambda path: _Usage(1, 1, 0)):
            yield
        note(s, fault="disk.no-room", on=False)
    up = send_unfinished(s, [("z.zip", zipped(("a.csv", b"Date,Test,Result\n2025-01-01,Made,4\n")))])
    with no_room():
        s.ask("editor", "POST", f"uploads/{up}/finish", want=507)
    queued(s, files)
    with no_room():
        s.work()
    queued(s, files)
    with _full(s, "disk.read", crypto, "decrypt_to"):
        s.work()
    # an Apple Health export that can't be written again without what isn't kept, so it isn't kept
    up = send_unfinished(s, [("export.xml", b'<?xml version="1.0"?>\n<HealthData locale="en_US"></HealthData>\n')])
    with _full(s, "disk.rewrite", uploads, "rewrite"):
        s.ask("editor", "POST", f"uploads/{up}/finish", want=507)
    jid = queued(s, files)
    s.work()
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=202)
    with _full(s, "disk.save", rows, "store", sqlite3.OperationalError("database or disk is full")):
        s.work()
    look(s, jid)
    jid = queued(s, files)
    s.work()
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=202)
    with _full(s, "disk.gone", crypto, "read_file", FileNotFoundError(errno.ENOENT, "made up")):   # the review's file
        s.work()
    look(s, jid)
    rolled_back(s)
    passed_on(s)
    rewriting(s)


def rolled_back(s):
    """A disk so full that the database drops the whole change, as the files a read set aside are recorded, or an upload
    is taken out with its job: the failure goes on up, and the next start finishes."""
    from server import uploads
    from server import db as dbm

    def full(db, *a, **k):
        db.execute("ROLLBACK")
        raise sqlite3.OperationalError("database or disk is full")

    @contextlib.contextmanager
    def dropped(name, attribute):
        note(s, fault=name, on=True)
        with expected(), replaced(uploads, attribute, full):
            yield
        note(s, fault=name, on=False)

    def work(db):
        from server import jobs
        jid = db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY id").fetchone()[0]
        with contextlib.suppress(sqlite3.OperationalError):   # weakened: the full disk the step is for, raised on by the job
            jobs.run(jid)
    for fault, attribute, files in (("disk.aside-failed", "ready_in", [("notes.txt", b"nothing any importer knows\n")]),
                                    ("disk.aside", "take_out", ONE)):
        queued(s, files + [("photo.png", png())])
        with dropped(fault, attribute):
            s.step("jobs", work)
        start(s)
    jid = queued(s, ONE)
    s.work()
    with dropped("disk.discard", "take_out"):
        s.ask("editor", "POST", f"jobs/{jid}/discard", want=500)


def passed_on(s):
    """What isn't a full disk is passed on, from unpacking a zip and from copying an upload out to be read; and an undo
    whose watch data can't be tidied up afterwards stays undone."""
    from server import crypto, uploads, watch_store
    other = OSError(errno.EIO, "made up")
    up = send_unfinished(s, [("z.zip", zipped(("a.csv", b"Date,Test,Result\n2025-01-01,Made,4\n")))])
    with _full(s, "disk.unpack.io", crypto.StreamWriter, "write", other):
        s.ask("editor", "POST", f"uploads/{up}/finish", want=500)
    queued(s, ONE)
    with _full(s, "disk.read.io", uploads.crypto, "decrypt_to", other):
        s.work()
    jid = queued(s, [("apple_health_export/export.xml", (
        b'<?xml version="1.0"?>\n<HealthData locale="en_US">\n<ExportDate value="2026-11-13 09:00:00 -0500"/>\n'
        b'<Record type="HKQuantityTypeIdentifierHeartRate" sourceName="Made Phone" unit="count/min" value="61" '
        b'startDate="2026-11-01 07:00:00 -0500" endDate="2026-11-01 07:00:00 -0500"/>\n</HealthData>\n'))])
    s.work()
    confirm(s, jid)

    def tidy(ok):
        if ok:
            raise other
    real = watch_store.forget_import

    def forget(*a):
        done = real(*a)

        def finish(ok):
            if done:
                done(ok)
            tidy(ok)
        return finish
    note(s, fault="disk.watch-tidy", on=True)
    with replaced(watch_store, "forget_import", forget):
        undo(s, want=500)
    note(s, fault="disk.watch-tidy", on=False)


def rewriting(s):
    """An export written again without what isn't kept: one that isn't well formed is left as it came, and one whose
    folder can't be written stays as it was, its deletion still owed."""
    from server import config, uploads
    os.makedirs(os.path.dirname(config.WATCH_KEYS), exist_ok=True)
    export = (b'<?xml version="1.0"?>\n<HealthData locale="en_US">\n<Record type="HKCategoryTypeIdentifierSexualActivity" '
              b'startDate="2026-11-01 07:00:00 -0500" endDate="2026-11-01 07:00:00 -0500"/>\n')
    def cut_short(db):   # not well formed: finished, its records looked for and left
        from server import cycle_tracking
        uid = db.execute("SELECT id FROM users WHERE username='editor'").fetchone()[0]
        up = uploads.create(db, s.pid, uid)
        uploads.add_file(db, s.pid, up, "export.xml", iter([export]))
        uploads.finish(db, s.pid, up)
        cycle_tracking.strip_finished(db, s.pid, up)
    note(s, upload={"export.xml": export.decode()})
    s.step("upload", cut_short)
    s.ask("owner", "PUT", "cycle", {"on": True})
    up = send(s, [("export.xml", export.replace(b"SexualActivity", b"MenstrualFlow") + b"</HealthData>\n")])
    folder_ = uploads.folder(s.pid, up)
    note(s, fault="uploads.read-only", upload=up, on=True)
    os.chmod(folder_, 0o500)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            s.ask("owner", "PUT", "cycle", {"on": False})
    finally:
        os.chmod(folder_, 0o700)
    note(s, fault="uploads.read-only", upload=up, on=False)
    s.ask("editor", "GET", "cycle")
