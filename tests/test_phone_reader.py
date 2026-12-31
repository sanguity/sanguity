#!/usr/bin/env python3
"""The phone app's file reader (server/reader.py, sandbox.run in phone mode): the engine reads a person's file through it
alone, and takes nothing it says as it is.

Two readers: a thread (reader.in_thread, an iPhone's) and a process given two open files, no environment and no path of the
data folder (as Android's is).

- The same files read by it and by the self-hosted app give the same review, and once saved the same data.json.
- What it's given holds no path, key or profile's name, and the app's own process never unpacks or parses a file.
- Whatever else a reader says is refused: too much, in the wrong place, of a shape, a name or a kind it can't be. Then
  nothing is kept, no plain file is left, and the next file is read as ever.
- One that never starts, takes too long or is stopped ends in words of its own, and nothing is read.

Fictional data only.

  python3 tests/test_phone_reader.py
"""
import atexit, base64, contextlib, fcntl, gzip, io, json, logging, os, re, shutil, sqlite3, struct, subprocess, sys, tempfile, threading, tracemalloc, unittest, zipfile, zlib
import xml.etree.ElementTree as ElementTree
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-phone-reader-test-")
atexit.register(shutil.rmtree, TMP, True)
PLAIN = os.path.join(TMP, "temporary")   # the app's temporary folder: only what a read leaves is ever in it
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for folder in ("records", "keys", "temporary"):
    os.makedirs(os.path.join(TMP, folder))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import pypdf   # noqa: E402

from server import accounts, config, crypto, cycle_tracking, db as dbm, doc_add, ecg, export, handed, importers as reg, jobs, journal_photos, ocr, phone_review   # noqa: E402
from server import profiles as prof, reader, records, sandbox, unitreview, uploads   # noqa: E402

from server.importers import _ofx, _payments, csv_labs, pdf_labs   # noqa: E402
from server.importers.fhir import Decimal   # noqa: E402
from server.phone import PERSON_META   # noqa: E402
import given, job_fakes   # noqa: E402,F401  (job_fakes: named to the readers)
import test_handed   # noqa: E402

logging.getLogger("sanguity.jobs").setLevel(logging.CRITICAL)   # failures are expected here
NAME = "Rosalind Fictional"
KEY = b"k" * 32   # made up
MYCHART = os.path.join(ROOT, "tests", "fixtures", "importers", "epic-mychart", "willowbrook-export")
ECG_HEAD = "Name,A\nDate of Birth,1 Jan 1980\nRecorded Date,2026-03-01 08:00:00 -0600\nClassification,Sinus Rhythm\n" \
           "Symptoms,\nSoftware Version,2.0\nDevice,\"Watch6,1\"\nSample Rate,512 hertz\n\n\nLead,Lead I\nUnit,µV\n\n"
SGML, QIF = (open(os.path.join(ROOT, "tests", "fixtures", "importers", *path), "rb").read() for path in (
    ("payments-ofx", "qfx", "statement.qfx"), ("payments-qif", "quicken-categories", "export.qif")))
CSV = b"Date,Test,Result,Unit,Range\n2025-04-01,Ferritin,41,ng/mL,20-200\n2025-05-01,Ferritin,44,ng/mL,20-200\n"

# an Android reader's process: nothing is given to it but where the code is and three open files
PROCESS = "import sys; sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']; from server import reader; reader.serve(*map(int, sys.argv[2:5]), True)"


def in_process(job_fd, files_fd):
    r, w = os.pipe()
    try:
        p = REAL_POPEN([sys.executable, "-I", "-B", "-c", PROCESS, ROOT, str(job_fd), str(files_fd), str(w)], env={},
                       pass_fds=(job_fd, files_fd, w), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        os.close(w)

    def stop():
        p.kill()
        p.wait()
    return r, stop


REAL_POPEN = subprocess.Popen
READERS = {"thread": reader.in_thread, "process": in_process}


HEALTH = (b'<?xml version="1.0"?>\n<!DOCTYPE HealthData>\n<HealthData locale="en_US">\n'
          b' <Record type="HKQuantityTypeIdentifierStepCount" unit="count" value="900" sourceName="Test Phone" '
          b'startDate="2026-05-01 08:00:00 -0500" endDate="2026-05-01 08:10:00 -0500"/>\n'
          b' <Record type="HKCategoryTypeIdentifierMenstrualFlow" sourceName="Test Phone" '
          b'startDate="2026-05-01 00:00:00 -0500" endDate="2026-05-01 00:00:00 -0500" value="HKCategoryValueMenstrualFlowLight"/>\n'
          b' <Record type="HKCategoryTypeIdentifierSexualActivity" sourceName="Test Phone" '
          b'startDate="2026-05-01 00:00:00 -0500" endDate="2026-05-01 00:00:00 -0500" value="0"/>\n</HealthData>\n')


def no_process(*_, **__):
    raise AssertionError("a process was started")


@contextlib.contextmanager
def uploads_sealed(files):
    """{name: a sealed file of its bytes}, in a folder of their own."""
    with tempfile.TemporaryDirectory(dir=TMP) as d:
        out = {}
        for n, (name, raw) in enumerate(files.items()):
            out[name] = os.path.join(d, str(n))
            crypto.write_file(out[name], raw)
        yield out


def frame(kind, body=b""):
    return reader.HEAD.pack(1 + len(body), kind) + body


def message(value):
    return frame(b"m", reader.encode(value))


def result(value):
    return frame(b"o", reader.encode(value))


def saying(*frames, hold=False):
    """A reader that a file has taken over: it says these bytes, whatever it was asked. hold: then nothing, its pipe open."""
    def start(job_fd, files_fd):
        r, w = os.pipe()
        over = threading.Event()

        def talk():
            with contextlib.suppress(BrokenPipeError):
                for f in frames:
                    view = memoryview(f)
                    while view:
                        view = view[os.write(w, view):]
                if hold:
                    over.wait(60)
            os.close(w)
        t = threading.Thread(target=talk, daemon=True)
        t.start()

        def stop():
            over.set()
            t.join(10)
        return r, stop
    return start


UP = frame(b"u")


@contextlib.contextmanager
def phone(with_reader=reader.in_thread):
    with (mock.patch.object(config, "PHONE", True),   # weakened: config.PHONE is the switch under test, read at call time
          mock.patch.object(sandbox, "reader", with_reader)):   # weakened: the phone app's to set; None until it does
        yield


@contextlib.contextmanager
def database():
    db = dbm.connect()
    try:
        yield db
    finally:
        db.close()


def setUpModule():
    tempfile.tempdir = PLAIN
    with open(config.KEY_FILE, "w", encoding="ascii") as f:   # the self-hosted app's child reads it from there
        f.write(base64.b64encode(KEY).decode() + "\n")
    crypto.keyring.hand_over([KEY])   # as the phone app does
    dbm.init()
    with database() as db:
        global PERSON
        PERSON = accounts.create(db, "rosalind", pw_hash="none")[0]
        with dbm.transaction(db):
            dbm.meta_set(db, PERSON_META, str(PERSON))   # as a phone's first start notes whose it is


def tearDownModule():
    tempfile.tempdir = None


def new_profile():
    with database() as db:
        return prof.create_profile(db, NAME, owner_id=PERSON)


def zipped(files, **kw):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, **kw) as z:
        for name, raw in files.items():
            z.writestr(name, raw)
    return out.getvalue()


def folder_files(folder):
    out = {}
    for rel, path in reg.files_in(folder).items():
        with open(path, "rb") as f:
            out[rel] = f.read()
    return out


def sent(pid, files):
    """An upload of files, finished as the route does it."""
    with database() as db:
        up = uploads.create(db, pid, PERSON)
        for rel, raw in files.items():
            uploads.add_file(db, pid, up, rel, io.BytesIO(raw))
        uploads.finish(db, pid, up)
        cycle_tracking.strip_uploads(db, pid, up, on=cycle_tracking.is_on(db, pid))
        export.strip_uploads(db, pid, up)
        return up


def read(pid, up, importer=None):
    """The upload's import run to its review, or its end, as jobs.get tells it."""
    with database() as db:
        jid = jobs.submit(db, pid, up, PERSON, importer)
    jobs.run(jid)
    return told(pid, jid)


def told(pid, jid):
    with database() as db:
        return jobs.get(db, pid, jid, PERSON)


def saved(pid, job):
    """A review saved, each question answered with what it offers first."""
    picks = {q["ref"]: {"choice": next(c for c in unitreview.offers(q) if c != "other")} for q in job.get("units") or []}
    with database() as db:
        jobs.confirm(db, pid, job["id"], PERSON, units=picks)
    jobs.run(job["id"])
    return told(pid, job["id"])


def exported(pid):
    """The JSON files of its Export everything, data.json among them."""
    with database() as db:
        p = export.plan(db, pid, reader=PERSON)
    with zipfile.ZipFile(io.BytesIO(b"".join(export.stream(p, "rosalind", uid=PERSON)))) as z:
        return {n: json.loads(z.read(n)) for n in z.namelist() if n.endswith(".json") and not n.startswith(("uploads/", "originals/"))}


class Reading(unittest.TestCase):
    """Each test ends with no plain file left and nothing being read."""

    def setUp(self):
        self.addCleanup(lambda: self.assertEqual(os.listdir(PLAIN), [], "a plain file was left"))
        self.addCleanup(lambda: self.assertEqual(sandbox._answers, set()))

    def each_reader(self):
        for name, start in READERS.items():
            with self.subTest(reader=name), phone(start):
                yield start

    def still_reads(self):
        """The app goes on: the next file is read and shown."""
        with phone():
            pid = new_profile()
            job = read(pid, sent(pid, {"labs.csv": CSV}))
        self.assertEqual((job["state"], job["counts"]["results"]), ("preview", 2), job)


# ------------------------------------------------------------------ values, and what's given

class Values(unittest.TestCase):
    def test_what_goes_comes_back(self):
        v = {"a": [1, -2.5, True, None, "é \ud800 \U0001f600", Decimal("2.0"), Decimal("1e3"), b"\x00\xff", {}, []], "": {"b": (1, 2)}}
        back = reader.decode(reader.encode(v))
        self.assertEqual(back, {"a": v["a"], "": {"b": [1, 2]}})
        self.assertEqual([x.text for x in back["a"][5:7]], ["2.0", "1e3"])
        self.assertEqual([type(x) for x in back["a"][5:8]], [Decimal, Decimal, bytes])

    def test_nothing_else_goes(self):
        for v in ({1: 2}, {"\0n": "1"}, {"\0": 1}, {1, 2}, object(), float("nan"), [float("inf")], 1 << 100000, {"a": {None: 1}}):
            with self.subTest(v=type(v)), self.assertRaises(TypeError):
                reader.encode(v)

    def test_a_span_stays_inside_the_file(self):
        with tempfile.TemporaryFile(dir=TMP) as f:
            f.write(b"0123456789")
            f.flush()
            fd = f.fileno()
            span = reader.decode(reader.encode(handed.Handed(fd, 2, 8, "a.csv")), fd)
            self.assertEqual((span.at, span.size, span.name), (2, 8, "a.csv"))
            with span.open() as s:
                self.assertEqual(s.read(), b"23456789")
            for at in ([-1, 2, "a"], [0, -1, "a"], [2, 9, "a"], [11, 0, "a"], [0, 1 << 80, "a"], [0.0, 1, "a"], [True, 1, "a"], [0, 1, 2], [0, 1]):
                with self.subTest(at=at), self.assertRaises(ValueError):
                    reader.decode(json.dumps({"\0f": at}).encode(), fd)
            with self.assertRaises(ValueError):   # an answer holds none at all
                reader.decode(reader.encode(span))

    def test_what_encode_never_writes_is_refused(self):
        for raw in (b"", b"nul", b"NaN", b"[Infinity]", b'{"\\u0000x":1}', b'{"\\u0000n":"1","a":1}', b'{"\\u0000n":"one"}', b'{"\\u0000n":1}',
                    b'{"\\u0000b":"*"}', b'{"\\u0000b":7}', b"\xff\xfe"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                reader.decode(raw)
        with self.assertRaises((ValueError, RecursionError)):
            reader.decode(b"[" * 100_000 + b"]" * 100_000)

    def test_every_importers_answer_goes_as_it_is(self):
        with mock.patch.object(test_handed.apple_health, "datetime", test_handed.Noon):   # weakened: only its now() is held
            for i, upload in enumerate(test_handed.samples()):
                with self.subTest(i=i), tempfile.TemporaryDirectory(dir=TMP) as d:
                    files = {}
                    for n, (rel, raw) in enumerate(upload):
                        files[rel] = os.path.join(d, str(n) + os.path.splitext(rel)[1])
                        with open(files[rel], "wb") as f:
                            f.write(raw)
                    try:
                        out = reg.as_text(lambda m: None, "server.importers:read", (None, files, True))
                    except ValueError:
                        continue
                    raw = reader.encode(out)
                    self.assertEqual(reader.encode(reader.decode(raw)), raw)

    def test_each_importer_says_what_it_brings(self):
        self.assertEqual(set(reg.BRINGS) | {"sanguity"}, {m.NAME for m in reg.importers()})

    def test_a_phones_limits(self):
        code = "from server import config; print([config.VARS['UPLOAD_MAX_' + n].default for n in ('FILE_MB', 'TOTAL_MB', 'FILES')])"
        for on, limits in (("1", [1000, 2000, 5000]), ("", [4096, 16384, 20000])):
            r = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, env={**os.environ, "SANGUITY_PHONE": on}, capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), str(limits), r.stderr)


# ------------------------------------------------------------------ what an honest reader reads

def some_samples():
    """Every fixture folder, and one in SOME of the uploads the importers' tests make."""
    fixtures = sum(e.is_dir() for name in os.listdir(test_handed.FIXTURES + "/importers") for e in os.scandir(f"{test_handed.FIXTURES}/importers/{name}"))
    every = test_handed.samples()
    return [dict(u) for u in every[:fixtures] + every[fixtures::SOME]]


def unread_pdf(upload):
    """Whether an upload is one PDF of no layout that's known: a server sets it aside, and a phone offers to keep it. A
    PDF by what it holds, as a server tells one (doc_add.kind_of): a file only named one is refused like any other."""
    if len(upload) != 1 or not all(n.lower().endswith(".pdf") and doc_add.kind_of(body[:1024]) == "pdf" for n, body in upload.items()):
        return False
    with tempfile.TemporaryDirectory(dir=TMP) as d:
        (name, body), = upload.items()
        with open(path := os.path.join(d, "one.pdf"), "wb") as f:
            f.write(body)
        return pdf_labs.detect({name: path}) <= 0.3


SOME = 15
WHO = {"id": 1, "username": "rosalind"}   # the one account there is
COLUMNS = {"mapped.csv": b"When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n2025-05-02,Ferritin,43,ng/mL\n"}   # columns to match by hand
CHOOSE = os.path.join(ROOT, "tests", "fixtures", "payments-choose", "actual-budget.csv")
TIMES = {"created", "started", "finished", "updated", "at", "profile_id"}   # when it was read, and an id no profile gets twice


RANDOM = re.compile(r"(?:^|(?<=/))(?:[A-Za-z0-9_-]{22}|[0-9a-f]{32})(?=/|#|$)")


def a_photo():
    """A small PNG with a text chunk, which isn't kept."""
    def chunk(t, body):
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)) + chunk(b"tEXt", b"Comment\x00fictional") \
        + chunk(b"IDAT", zlib.compress(bytes(14))) + chunk(b"IEND", b"")


def with_photos(picture, second=NotImplemented):
    """An export of Sanguity's with two photos in its journal (the second's bytes: second, None for none) and one of a card."""
    data = {"events": [{"id": 1, "t": "2025-04-01T10:00:00", "k": "visit", "title": "A visit"}], "details": {}, "labs": [], "costs": [],
            "journal": [{"kind": "note", "t": "2025-04-02T10:00", "title": "A note", "note": "Fictional words", "by": "rosalind", "at": 1743580800,
                         "photos": [{"file": f"journal/photos/{n}.png", "alt": "A fictional patch"} for n in (1, 2)]}],
            "insurance": [{"name": "Fictional Health", "member": "M1", "front": "insurance/1-front.png"}]}
    files = {"README.txt": b"Sanguity export: a fictional one\n", "data.json": json.dumps(data).encode(), "journal/photos/1.png": picture,
             "journal/photos/2.png": picture if second is NotImplemented else second, "insurance/1-front.png": picture}
    return {k: v for k, v in files.items() if v is not None}


def as_seen(v):
    """v without its times, and each random id (a document's) as the how-manieth it is."""
    seen = {}

    def walk(x):
        if isinstance(x, dict):
            return {walk(k): walk(y) for k, y in x.items() if k not in TIMES}
        if isinstance(x, list):
            return [walk(y) for y in x]
        if isinstance(x, str):
            return RANDOM.sub(lambda m: seen.setdefault(m[0], f"id{len(seen)}"), x)
        return x
    return walk(v)


# an importer's note of what it leaves out (common.LeftOut), on a server, and in the app
LEFT_OUT = re.compile(r"(?:(\d+) (?:lab )?(?:results?|letters?|files?|entr(?:y|ies)) .*|\S+ (?:couldn't be read|isn't the JSON object) .*)(?:was|were) left out\.", re.S)
CANT_ADD = re.compile(r"(?:([\d,]+) |“.*” (?:has|have) no ).*, so (?:it can't be added|they can't be added|it's added once|each is added once)\b.*", re.S)


def counted(job, note):
    """A job with those of its notes that note matches counted: how many things they leave out."""
    if not (isinstance(job, dict) and "warnings" in job):
        return job
    left = [m for w in job["warnings"] or [] if (m := note.fullmatch(w))]
    kept = [w for w in job["warnings"] or [] if not note.fullmatch(w)]
    said = re.sub(r"(Nothing in the Epic MyChart export could be read\.) .*", r"\1", job["message"]) if job.get("message") else job.get("message")
    many = lambda m: int(m[1].replace(",", "")) if m[1] else len(re.findall("“[^”]*”", m[0])) or 1   # noqa: E731  (a few are named, not counted)
    return {**job, "warnings": kept, "message": said, "left out": sum(map(many, left))}


def as_phone(v):
    """What a server says, v, with each import's and each job's kind under the name the phone has for it."""
    if isinstance(v, list):
        return [as_phone(x) for x in v]
    if not isinstance(v, dict):
        return v
    of = v.get("format") if "origin" in v else v.get("importer")
    named = {"label": phone_review.TITLES[of]} if "label" in v and isinstance(of, str) and of in phone_review.TITLES else {}
    return {k: as_phone(x) for k, x in v.items()} | named


_LEFT = r"“(?:notes\.txt|not-ccda\.xml|all-sources\.json|expected-all\.json|expected\.json|sources\.json)”"
NOT_NAMED = re.compile(rf"Not read in this import: {_LEFT}(?:(?:, | and ){_LEFT})*\. Sanguity couldn't tell what (?:it is|they are)\.")   # (files in the samples that nothing reads: a server says nothing of them)
UNREAD_KIND = re.compile(r"[\d,]+ [a-z ]+ (?:isn't|aren't) read by this version, so (?:it|they) can't be added\.")   # (nor of what an Apple Health file has that nothing reads)


def no_mark(v):
    """What a phone says, v, without NOT_NAMED, UNREAD_KIND and the mark of a problem's date whose file gives no day, "dated": "2010", which only a phone keeps (common.dated)."""
    if isinstance(v, list):
        return [no_mark(x) for x in v]
    if not isinstance(v, dict):
        return v
    if isinstance(v.get("dated"), str):
        assert re.fullmatch(r"\d{4}(-\d\d)?", v["dated"]) and v["date"].startswith(v["dated"]), v
        v = {k: x for k, x in v.items() if k != "dated"}
    more = [x for x in v.get("warnings") or () if isinstance(x, str) and (NOT_NAMED.fullmatch(x) or UNREAD_KIND.fullmatch(x))]
    return {k: no_mark(x) for k, x in v.items() if k == "warnings" or not (isinstance(x, list) and len(x) == 1 and isinstance(x[0], str) and NOT_NAMED.fullmatch(x[0]))} | ({"warnings": [x for x in v["warnings"] if x not in more]} if more else {})


def life(files):
    """All a person sees of an upload: refused, or its review, its save and the profile's data.json."""
    pid = new_profile()
    try:
        up = sent(pid, files)
    except (uploads.UploadError, ValueError) as e:
        return [str(e)]
    job = read(pid, up)
    out = [job]
    if job["state"] == "preview" and job.get("columns"):
        with database() as db:
            jobs.reread(db, pid, job["id"], None, columns={rel: dict(zip("0123", ("date", "test", "value", "unit")[:len(c["headers"])])) for rel, c in job["columns"].items()}, who=WHO)
        jobs.run(job["id"])
        out.append(job := told(pid, job["id"]))
    if job["state"] == "preview" and job.get("choices"):
        first = (job["choices"]["lists"] or [{"key": "words", "items": [{"name": "a"}]}])[0]
        with database() as db:
            jobs.reread(db, pid, job["id"], None, choose={first["key"]: [i["name"] for i in first["items"]]}, who=WHO)
        jobs.run(job["id"])
        out.append(job := told(pid, job["id"]))
    if job["state"] == "preview":
        out.append(saved(pid, job))
    return out + [exported(pid)]


@contextlib.contextmanager
def the_same_database():
    """The database as it was once this is over, so what's saved in it next gets the ids what was saved here did."""
    with database() as db, contextlib.closing(sqlite3.connect(":memory:")) as kept:
        db.backup(kept)
        try:
            yield
        finally:
            kept.backup(db)
            records._cache.clear()


class Same(Reading):
    maxDiff = 4000

    def compare(self, uploads_, start):
        # weakened: one key in place of each profile's own, which a payments file's accounts are told apart and sorted by
        held = mock.patch.object(jobs, "_account_key", lambda db, pid: "a" * 64)
        held.start()
        self.addCleanup(held.stop)
        with the_same_database():
            server = [life(u) for u in uploads_]
        with the_same_database(), phone(start):
            for i, (u, there) in enumerate(zip(uploads_, server)):
                with self.subTest(i=i, files=list(u)[:5]):
                    if there == ["bad.zip can't be unpacked (File is not a zip file)."]:   # the one a phone says otherwise: the name in quotes, none of Python's words
                        there = ["“bad.zip” can't be unpacked. It may be incomplete: get it again, then add it. Nothing was saved."]
                    there = [{**x, "message": x["message"].replace("This export.xml declares", "This “export.xml” declares")} if isinstance(x, dict) and x.get("message") else x for x in there]   # (a reader's own reason: the same)
                    for name in u:   # (a failed read that names a file)
                        there = [{**x, "message": re.sub(rf"(?<!“){re.escape(name)} (?=contains a DOCTYPE|couldn't be read|isn't readable JSON)", f"“{name}” ", x["message"])}
                                 if isinstance(x, dict) and x.get("state") == "failed" else x for x in there]
                    there = json.loads(json.dumps(there).replace("Columns found: words.", "Columns found: \\u201cwords\\u201d."))   # (and the columns it lists)
                    self.assertEqual(as_seen([counted(no_mark(x), CANT_ADD) for x in life(u)]), as_seen([counted(x, LEFT_OUT) for x in as_phone(there)]))
        return server

    def test_same_answers(self):
        server = self.compare([u for u in some_samples() if not unread_pdf(u)] + [{"labs.zip": zipped({"a/labs.csv": CSV, "a/b.txt": b"words"})}, COLUMNS,
                                                {"ecg.zip": zipped({"apple_health_export/export.xml": b"<HealthData></HealthData>",
                                                                    "apple_health_export/electrocardiograms/ecg_1.csv": (ECG_HEAD + "1.5\n2.5\n" * 400).encode()})},
                                                {"bad.zip": zipped({"a.csv": CSV})[:-40]}], reader.in_thread)
        for u in filter(unread_pdf, some_samples()):   # each alone, as a server keeps such a one apart in an upload of its own, which moves the ids that follow
            with self.subTest(files=list(u)):
                (name,) = u
                with the_same_database():
                    there = life(u)
                with the_same_database(), phone():
                    here = life(u)
                self.assertEqual((there[0]["state"], there[0]["aside"]["files"], here[0]["state"], here[0]["aside"], here[0]["message"]), ("failed", [name], "preview", None, None))
                self.assertRegex(there[0]["message"], f"^{re.escape(name)} (?:isn't a lab report layout Sanguity knows|has no text in it)")
                differs = {"state", "aside", "message", "stage", "label"}
                self.assertEqual(*(as_seen({k: x for k, x in of[0].items() if k not in differs}) for of in (here, there)))
                self.assertEqual(as_seen(here[-1]), as_seen(there[-1]), "nothing of it is in the records")
        read_by = {x["importer"] for life_ in server for x in life_ if isinstance(x, dict) and "state" in x and x["state"] == "done"}
        self.assertEqual(read_by, {m.NAME for m in reg.importers()} - {"scan-labs"}, "an importer whose records weren't saved")
        self.assertTrue(any("choice" in x and x["choice"] for life_ in server for x in life_ if isinstance(x, dict)))
        self.assertTrue(any("csv_columns" in x and x["csv_columns"] for life_ in server for x in life_ if isinstance(x, dict)))

    def test_same_answers_from_a_process(self):
        self.compare([{"export.zip": zipped(folder_files(MYCHART))}, {"labs.csv": CSV},
                      folder_files(os.path.join(ROOT, "tests", "fixtures", "importers", "apple-health", "ecg"))], in_process)


class Walled(Reading):
    def test_the_reader_is_given_nothing_else(self):
        """All the app does with files: unpacked, cycle records left out, read, saved, exported, a PDF counted. The jobs that
        go out for it hold no path of the app's, no key and no profile's name, and both files are read-only and nameless."""
        given_ = []

        def noted(job_fd, files_fd):
            for fd in (job_fd, files_fd):
                self.assertEqual(os.fstat(fd).st_nlink, 0, "a file with a name")
                self.assertEqual(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE, os.O_RDONLY)
            given_.append(os.pread(job_fd, 1 << 24, 0))
            return reader.in_thread(job_fd, files_fd)
        with phone(noted):
            pid = new_profile()
            saved(pid, read(pid, sent(pid, {"export.zip": zipped(folder_files(MYCHART))})))
            up = sent(pid, {"apple_health_export/export.xml": HEALTH})
            read(pid, up)
            exported(pid)
            life(folder_files(os.path.join(ROOT, "tests", "fixtures", "importers", "payments-csv", "actual-budget")))
            ocr.pdf_count(test_handed.a_pdf())
        targets = {json.loads(j)["target"] for j in given_}
        self.assertEqual(targets, {"server.uploads:unpacking", "server.uploads:rewriting", "server.importers:as_text",
                                   "server.ocr:counting", "server.uploads:handing"})
        for j in given_:
            self.assertEqual(set(json.loads(j)), {"target", "args", "settings", "clock"})
            self.assertEqual(set(json.loads(j)["settings"]), {"UPLOAD_MAX_FILE_MB", "UPLOAD_MAX_TOTAL_MB", "UPLOAD_MAX_FILES", "UPLOAD_MAX_ZIP_RATIO"})
            for secret in (TMP, NAME, "Rosalind", KEY.decode(), base64.b64encode(KEY).decode(), KEY.hex()):
                self.assertNotIn(secret.encode(), j)

    def test_a_zip_is_never_opened_in_the_app(self):
        def never(*_, **__):
            raise AssertionError("read in the app's own process")
        load = json.load

        def own(f, **kw):   # its own lists, which come with it (server/explanations.py's)
            return load(f, **kw) if str(getattr(f, "name", "")).startswith(os.path.join(ROOT, "server") + os.sep) else never()
        upload = {"export.zip": zipped(folder_files(MYCHART))}
        with (phone(in_process), mock.patch.object(zipfile, "ZipFile", never),   # weakened: these raise, to show the app calls none of them
              mock.patch.object(json, "load", own),   # weakened: as above
              mock.patch.object(pypdf, "PdfReader", never), mock.patch.object(ElementTree, "iterparse", never)):   # weakened: as above
            pid = new_profile()
            job = read(pid, sent(pid, upload))
            self.assertEqual((job["state"], job["importer"], (job["counts"] or {}).get("events")), ("preview", "epic-mychart", 13), job)
            job = saved(pid, job)
        self.assertEqual(job["state"], "done", job)

    def test_an_added_pdf_is_counted_by_the_reader(self):
        with open(os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "quest", "quest-report.pdf"), "rb") as f:
            report = f.read()
        w = pypdf.PdfWriter()
        w.add_blank_page(200, 200)
        w.encrypt("fictional-pass", algorithm="RC4-128")
        locked = io.BytesIO()
        w.write(locked)
        three, damaged = test_handed.a_pdf(3), b"%PDF-1.4\nnothing a PDF holds"
        for name, start in READERS.items():
            with self.subTest(reader=name), phone(start), mock.patch.object(subprocess, "Popen", no_process):   # weakened: a phone can start none
                self.assertEqual([ocr.pdf_count(x) for x in (three, report, locked.getvalue(), damaged)],
                                 [3, len(pypdf.PdfReader(io.BytesIO(report)).pages), "encrypted", "unreadable"])
                pid = new_profile()
                job = read(pid, sent(pid, {"labs.csv": CSV, "letter.pdf": three}))
                self.assertEqual((job["state"], job["aside"]), ("preview", None), job)   # (nothing's set aside on a phone)
                with database() as db:
                    who = db.execute("SELECT * FROM users WHERE id=?", (PERSON,)).fetchone()
                    self.assertEqual(len(doc_add.add(db, pid, who, sent(pid, {"letter.pdf": three}), ["letter.pdf"])["added"]), 1)
                    up = sent(pid, {"locked.pdf": locked.getvalue(), "damaged.pdf": damaged, "own.pdf": test_handed.a_pdf(2, "Own")})
                    said = []
                    for one in ("locked.pdf", "damaged.pdf"):
                        with self.assertRaises(doc_add.Refused) as e:
                            doc_add.add(db, pid, who, up, [one])
                        said.append(str(e.exception))
                    self.assertIn("password", said[0])
                    self.assertNotIn("password", said[1])
                    self.assertEqual(len(doc_add.add(db, pid, who, up, ["own.pdf"])["added"]), 1)
        with phone(None), database() as db:   # and without a reader it isn't called damaged
            pid = new_profile()
            up = sent(pid, {"own.pdf": three})
            with self.assertRaises(doc_add.Refused) as e:
                doc_add.add(db, pid, db.execute("SELECT * FROM users WHERE id=?", (PERSON,)).fetchone(), up, ["own.pdf"])
            self.assertEqual((str(e.exception), e.exception.status), (sandbox.NO_READER_SAID, 503))

    def test_apple_healths_cycle_records_stay_out(self):
        for _ in self.each_reader():
            pid = new_profile()
            with database() as db:
                stored = {rel: crypto.read_file(p) for _, rel, p in uploads.stored_files(db, pid)
                          } if (up := sent(pid, {"apple_health_export/export.xml": HEALTH})) else {}
            xml = stored["apple_health_export/export.xml"]
            self.assertNotIn(b"Menstrual", xml)
            self.assertNotIn(b"SexualActivity", xml)
            self.assertEqual(xml.count(b"<Record"), 1)
            job = saved(pid, read(pid, up))
            self.assertEqual((job["state"], job.get("cycle")), ("done", None), job)

    def test_only_me_items_are_read_by_the_reader(self):
        files = {"README.txt": b"Sanguity export: a fictional one\n", "data.json": b'{"events": [], "details": {}, "labs": [], "costs": []}',
                 export.ONLY_ME: b'{"items": [1, "two"]}'}
        for raw in (files[export.ONLY_ME], b"[" * 100_000, b"no"):
            said = []
            for ctx in (contextlib.nullcontext(), phone(), phone(in_process)):
                with ctx, database() as db:
                    pid = new_profile()
                    said.append(jobs._prep_own(db, pid, sent(pid, {**files, export.ONLY_ME: raw}), "sanguity"))
            self.assertEqual(said, said[:1] * 3)
            self.assertEqual(said[0][1:], ([export.ONLY_ME], raw != files[export.ONLY_ME]))

    def test_only_me_items_at_a_save(self):
        """No reader, or one that was stopped, ends the save; one that couldn't read them leaves their file in the upload."""
        def stopped(job_fd, files_fd):
            threading.Timer(0.05, sandbox.stop).start()
            return saying(UP, hold=True)(job_fd, files_fd)
        item = {"kind": "question", "text": "Is it a fictional question?"}
        files = {"README.txt": b"Sanguity export: a fictional one\n", "data.json": json.dumps({
            "events": [{"id": 1, "t": "2025-04-01T10:00:00", "k": "visit", "title": "A visit"}], "details": {}, "labs": [], "costs": []}).encode(),
                 export.ONLY_ME: json.dumps([{"appt_ident": None, "items": [item]}]).encode()}
        again = "Your own Only me questions and notes in this export couldn't be read, so they weren't put back. Adding this export again tries once more."
        unread = again + " Everything else in it was imported as shown."
        for start, words, kept in ((None, sandbox.NO_READER_SAID, None), (stopped, "You stopped it.", None), (reader.in_thread, None, False),
                                   (saying(UP, frame(b"r")), unread, True), (saying(UP, frame(b"c", b'""')), unread, True)):
            with self.subTest(words=words, kept=kept):
                with phone():
                    pid = new_profile()
                    job = read(pid, sent(pid, files))
                with phone(start):
                    job = saved(pid, job)
                with database() as db:
                    stored = {rel for _, rel, _ in uploads.stored_files(db, pid)}
                    events = db.execute("SELECT COUNT(*) FROM events WHERE profile_id=?", (pid,)).fetchone()[0]
                if kept is None:
                    self.assertEqual((job["state"], job["message"], events), ("failed", words + " Nothing was saved.", 0))
                else:
                    self.assertEqual((job["state"], job.get("prepOwnNote"), events), ("done", words, 1), job)
                    self.assertEqual(export.ONLY_ME in stored, kept)
                if kept:   # added again, with nothing else new in it: it doesn't say that anything was imported
                    with phone():
                        job = read(pid, sent(pid, files))
                    with phone(start):
                        job = saved(pid, job)
                    self.assertEqual((job["state"], job.get("prepOwnNote")), ("discarded", again), job)

    def test_an_exports_photos_are_taken_by_the_reader(self):
        """A save's: the journal's and the insurance cards', in one job, never taken apart by the app itself."""
        picture = a_photo()
        real, jobs_ = journal_photos._png, []

        def apart(data):
            self.assertEqual(threading.current_thread().name, "sanguity-reader", "taken apart by the app itself")
            return real(data)

        def noted(job_fd, files_fd):
            jobs_.append(json.loads(os.pread(job_fd, 1 << 20, 0))["target"])
            return reader.in_thread(job_fd, files_fd)
        kept = []
        for ctx in (contextlib.nullcontext(), phone(in_process), phone(noted)):
            with ctx, mock.patch.object(journal_photos, "_png", apart if config.PHONE else real):   # weakened: the real one, and who calls it
                pid = new_profile()
                job = saved(pid, read(pid, sent(pid, with_photos(picture))))
                self.assertEqual((job["state"], job["restored"]["photos"]), ("done", 3), job)
                kept.append(self.pictures(pid))
        self.assertEqual(kept[0], [journal_photos.strip(picture)[0]] * 3)
        self.assertEqual(kept, kept[:1] * 3)
        self.assertEqual(jobs_.count("server.journal_photos:stripping"), 1)

    @staticmethod
    def pictures(pid):
        return [crypto.read_file(os.path.join(d, n)) for sub in ("journal", "insurance")
                for d, _, names in os.walk(os.path.join(prof.profile_dir(pid), sub)) for n in names]

    def test_a_photo_that_cant_be_kept_at_a_save(self):
        picture = a_photo()
        for what, raw in {"cut": picture[:-20], "a HEIC": b"\x00\x00\x00\x18ftypheic" + bytes(40), "words": b"words", "none": b"", "missing": None}.items():
            said = []
            for ctx in (contextlib.nullcontext(), phone(), phone(in_process)):
                with ctx:
                    pid = new_profile()
                    job = saved(pid, read(pid, sent(pid, with_photos(picture, raw))))
                    said.append((job["state"], job["message"], (job.get("restored") or {}).get("photos"), len(self.pictures(pid))))
            with self.subTest(what=what):
                self.assertEqual(said, said[:1] * 3)
                self.assertEqual(said[0][0], "done" if raw is None else "failed", said)
        with phone(), mock.patch.object(journal_photos, "max_bytes", lambda: len(picture) - 1):   # weakened: a cap a small picture passes
            pid = new_profile()
            job = saved(pid, read(pid, sent(pid, with_photos(picture))))
            self.assertRegex(job["message"], "^A photo in the export's journal .* is larger than this server keeps")

    def test_a_reader_that_says_no_photo(self):
        picture = a_photo()
        clean = journal_photos.strip(picture)[0]
        whole = [message("png"), frame(b"p", clean)] * 3
        with phone():
            pid = new_profile()
            job = read(pid, sent(pid, with_photos(picture)))
        for what, start, words in (
                ("no reader", None, sandbox.NO_READER_SAID),
                ("another kind", saying(UP, message("jpeg"), frame(b"p", clean), *whole[2:], result(None)), None),
                ("not a picture", saying(UP, message("png"), frame(b"p", b"words"), *whole[2:], result(None)), None),
                ("longer than it was", saying(UP, message("png"), frame(b"p", clean + bytes(4096)), *whole[2:], result(None)), None),
                ("nothing of one", saying(UP, message("png"), *whole[2:], result(None)), None),
                ("fewer", saying(UP, *whole[:4], result(None)), None), ("more", saying(UP, *whole, message("png"), result(None)), None),
                ("bytes of none", saying(UP, frame(b"p", clean), result(None)), None), ("a list", saying(UP, message([1]), result(None)), None),
                ("refused", saying(UP, frame(b"r")), None), ("a crash", saying(UP, frame(b"c", b'""')), None)):
            with self.subTest(what=what), the_same_database(), phone(start):
                with database() as db:
                    copy = {rel: crypto.read_file(p) for _, rel, p in uploads.stored_files(db, pid)}
                with mock.patch.object(sandbox, "reader", reader.in_thread):   # weakened: an honest reader for the review
                    other = new_profile()
                    again = read(other, sent(other, copy))
                done = saved(other, again)
                self.assertEqual(done["state"], "failed", done)
                self.assertTrue(done["message"].startswith(words or "A photo in the export's journal ("), done["message"])
                self.assertTrue(done["message"].endswith(" Nothing was saved."))
                self.assertEqual(self.pictures(other), [])
        self.assertEqual(job["state"], "preview")

    def test_what_goes_with_a_file(self):
        """The words, the account code and the remembered choice go with a file named as a payments file is, or that starts
        as a bank's does, alone: never a PDF, a zip, another format or a file of an export."""
        given_ = []

        def noted(job_fd, files_fd):
            given_.append(os.pread(job_fd, 1 << 24, 0))
            return reader.in_thread(job_fd, files_fd)
        self.assertEqual(set(_payments.ENDINGS), {*csv_labs.EXTENSIONS, *_ofx.SUFFIXES, ".qif"})
        with (phone(noted), mock.patch.object(jobs, "_payee_words", lambda db, pid: ["fictionword"]),   # weakened: values to look for
              mock.patch.object(jobs, "_account_key", lambda db, pid: "c0de" * 16),   # weakened: as above
              mock.patch.object(jobs, "_remembered", lambda db, pid: {"firefly": {"categories": ["Fictional choice"]}})):   # weakened: as above
            ours = {"README.txt": b"Sanguity export: a fictional one\n", "data.json": b'{"events": [], "details": {}, "labs": [], "costs": []}'}
            for files, goes in (({"download": SGML}, True), ({"download": b"\xef\xbb\xbf\n" + SGML}, True), ({"download": b"<OFX><SIGNONMSGSRSV1>"}, True),
                                ({"download": b'<?xml version="1.0"?>\n<!-- a bank -->\n<?OFX OFXHEADER="200"?>\n<OFX></OFX>'}, True),
                                ({"download": QIF}, True), ({"download": b"\r\n" + QIF}, True), ({"download": QIF.decode("latin-1").encode("utf-16")}, True),
                                ({"download": b"%PDF-1.4\n<OFX>\nOFXHEADER:100\n!Type:Bank\n"}, False), ({"a.pdf": b"%PDF-1.4\n<OFX>\n"}, False),
                                ({"a.csv": b"%PDF-1.4\n<OFX>\n"}, False), ({"download": b"PK\x03\x04<OFX>"}, False),
                                ({"download": b"\x89PNG\r\n\x1a\n<OFX>"}, False), ({"download": b'{"note": "<OFX>"}'}, False),
                                ({"download": HEALTH.replace(b"\n<Health", b"\n<!-- <OFX> --><Health")}, False),
                                ({"download": b"words " * 200 + b"<OFX>"}, False), ({"download": b"a note\n!Type:Bank\n"}, False),
                                (ours, False), ({**ours, "uploads/1/bank.csv": CSV, "uploads/1/download": SGML}, False), ({**{f"e/{k}": v for k, v in ours.items()}, "bank": SGML}, True),
                                ({"letter.pdf": test_handed.a_pdf()}, False), ({"export.xml": HEALTH}, False), ({"a.JSON": b"{}", "b": b"x"}, False),
                                ({"labs.csv": CSV}, True), ({"a/B.QIF": b"!Type:Bank\nD1/2/2026\nT-5\n^\n", "letter.pdf": b"%PDF-1.4"}, True)):
                pid = new_profile()
                up = sent(pid, files)
                given_.clear()
                read(pid, up)
                for value in (b"fictionword", b"c0de", b"Fictional choice"):
                    looked = [j for j in given_ if json.loads(j)["target"] == "server.phone_keep:looking"]   # (a picture beside, or alone: whether it could be kept)
                    self.assertEqual([value in j for j in given_ if j not in looked], [goes], (list(files), value))
                    self.assertFalse([j for j in looked if value in j])

    def test_a_bank_file_without_an_ending(self):
        """Its accounts are offered and what was chosen before is applied, as on a server."""
        before = {"ofx": {"codes": True, "words": ["clinic"]}, "qif": {"categories": ["Medical"]}}
        for raw, fmt in ((SGML, "ofx"), (QIF, "qif")):
            seen = []
            for ctx in (contextlib.nullcontext(), phone(in_process), phone()):
                with (the_same_database(), ctx, mock.patch.object(jobs, "_account_key", lambda db, pid: "a" * 64),   # weakened: one key in place of each profile's own
                      mock.patch.object(jobs, "_remembered", lambda db, pid: before)):   # weakened: a choice made before
                    pid = new_profile()
                    job = read(pid, sent(pid, {"download": raw}))
                self.assertEqual(job["state"], "preview", job)
                self.assertTrue(job["choices"]["lists"], job)
                self.assertTrue(job["choice"]["kept"], job)
                self.assertEqual(job["choice"]["applied"], {**job["choice"]["applied"], **before[fmt]})
                seen.append(as_seen(as_phone(job)))
            self.assertEqual(seen[1:], seen[:1] * 2)

    def test_no_reader_reads_nothing(self):
        def cannot(job_fd, files_fd):
            raise OSError(12, "no")
        with phone():
            pid = new_profile()
            up = sent(pid, {"labs.csv": CSV})
            health = sent(pid, {"notes.txt": b"words", "labs.csv": CSV})
        for start in (None, cannot, saying(), saying(message(1)), saying(frame(b"u", b"x"))):
            with phone(start):
                with self.assertRaises(sandbox.NoReader) as e:
                    sandbox.run("job_fakes:spins", 1)
                self.assertEqual(str(e.exception), "Sanguity couldn't open its file reader on this phone, so nothing was read.")
        with phone(None), mock.patch.object(reg, "read", side_effect=AssertionError("read by the app itself")):   # weakened: made to raise, to show the app never reads
            job = read(pid, up)
            self.assertEqual((job["state"], job["message"]), ("failed", sandbox.NO_READER_SAID + " Nothing was saved."))
            for files, kind, status in (({"a.zip": zipped({"labs.csv": CSV})}, uploads.UploadError, 503),
                                        ({"export.xml": HEALTH}, cycle_tracking.NotRewritten, 422)):
                with self.assertRaises(kind) as e:
                    sent(new_profile(), files)
                self.assertIn(sandbox.NO_READER_SAID, str(e.exception))
                self.assertEqual(e.exception.status, status)
            self.assertEqual(read(pid, health)["state"], "failed")
        with (phone(saying(hold=True)), mock.patch.object(sandbox, "START_SECONDS", 0.05), mock.patch.object(sandbox, "SLICE", 0.01),   # weakened: 30 s made short
              self.assertRaises(sandbox.NoReader)):
            sandbox.run("job_fakes:spins", 1)
        self.still_reads()


# ------------------------------------------------------------------ a reader a file has taken over

def honest(files, name=None):
    """(messages, answer) an honest reader gives for a read of files."""
    said = []
    with phone():
        pid = new_profile()
        up = sent(pid, files)
        with database() as db, uploads.open_plain(db, pid, up) as spans:
            out = reg.as_text(said.append, "server.importers:read", (name, spans, False, None, False))
    return said, json.loads(reader.encode(out))


class Hostile(Reading):
    def refused(self, start, files, said, importer=None):
        with phone():
            pid = new_profile()
            up = sent(pid, files)
        with phone(start):
            job = read(pid, up, importer)
        self.assertEqual((job["state"], job["message"]), ("failed", said + " Nothing was saved."), job)
        self.assertEqual(os.listdir(PLAIN), [])
        with database() as db:
            for table in ("events", "series", "results", "documents", "imports"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table} WHERE profile_id=?", (pid,)).fetchone()[0], 0, table)
            self.assertEqual(uploads.stored_files(db, pid), [])
        self.assertFalse(os.path.exists(jobs.preview_path(pid, job["id"])))
        self.assertEqual([n for _, _, names in os.walk(prof.profile_dir(pid)) for n in names], [], "a file was left")

    def test_frames_that_cant_be(self):
        _, out = honest({"labs.csv": CSV})
        whole = result(out)
        for what, frames in {
                "a frame of 2**63 bytes": [reader.HEAD.pack(2 ** 63, b"o")], "of 2**64 - 1": [reader.HEAD.pack(2 ** 64 - 1, b"m")],
                "past the most": [reader.HEAD.pack(sandbox.MAX_RESULT + 2, b"o")], "of none": [reader.HEAD.pack(0, b"o")],
                "an unknown kind": [frame(b"z")], "up twice": [UP], "refused": [frame(b"r")], "refused with words": [frame(b"r", b"x")],
                "half a head": [whole[:5]], "half an answer": [message("csv"), whole[:-9]], "nothing": [],
                "nested 100,000 deep": [message("csv"), frame(b"o", b"[" * 100_000 + b"]" * 100_000)],
                "not JSON": [frame(b"o", b"{]")], "no UTF-8": [frame(b"o", b'"\xff"')], "a span": [frame(b"o", b'{"\\u0000f":[0,1,"a"]}')],
                "NaN": [frame(b"o", b"[NaN]")], "long words": [frame(b"v", b'"' + b"a" * (1 << 17) + b'"')], "words that aren't": [frame(b"v", b"[1]")],
                "a crash that isn't words": [frame(b"c", b"{}")]}.items():
            with self.subTest(what=what):
                self.refused(saying(UP, *frames), {"labs.csv": CSV}, sandbox.PHONE_REFUSED_SAID)
        self.still_reads()

    def test_more_than_was_asked(self):
        some = b"x" * 100
        with phone(saying(UP, *[frame(b"p", some)] * 11, result(None))):
            got = []
            with self.assertRaises(sandbox.Refused):
                sandbox.run("a:b", on_message=got.append, most=1000)
            self.assertEqual(got, [some] * 10)
        with phone(saying(UP, *[message("")] * 2000, result(None))), self.assertRaises(sandbox.Refused):   # small ones count too
            sandbox.run("a:b", most=1000)
        with phone(saying(UP, *[frame(b"p")] * 2000, result(None))), self.assertRaises(sandbox.Refused):
            sandbox.run("a:b", most=1000)

    def test_answers_that_cant_be(self):
        def changed(**kw):
            return lambda said, out: (said, {**out, **kw})

        def with_data(**kw):
            return lambda said, out: (said, {**out, "data": {**out["data"], **kw}})
        visit = {"id": 1, "t": "2025-04-01T10:00:00", "k": "visit", "title": "A visit"}
        for what, change in {
                "no importer of that name": lambda said, out: (["made-up"], {**out, "importer": "made-up"}),
                "a name that isn't text": lambda said, out: ([["csv"]], out), "none picked": lambda said, out: ([], out),
                "picked twice": lambda said, out: (["csv", "csv"], out), "another than was picked": changed(importer="ccda"),
                "a list": lambda said, out: (said, [out]), "nothing in it": lambda said, out: (said, {}), "text": lambda said, out: (said, "csv"),
                "a visit from a spreadsheet": with_data(events=[visit]),
                "costs from a spreadsheet of labs": with_data(watch={"days": {}}), "family history from it": with_data(familyHistory=[]),
                "warnings that aren't text": changed(warnings=[{}]), "cycle records unasked": changed(cycle=True),
                "records of no shape": changed(data=[]), "events of no shape": with_data(events=[7]), "details of no shape": with_data(details=7),
                "labs of no shape": with_data(labs={"a": 1}), "problems of no shape": changed(problems={"a": 1}),
                "choices nobody offers": changed(choices={"lists": []}), "a choice": changed(choice={"read": 1, "kept": 1, "applied": {}}),
                "details of another shape (1)": with_data(details={"1": ["x"]}), "details of another shape (2)": with_data(details={"1": "x"}),
                "details of another shape (3)": with_data(details={"1": False}), "details of another shape (4)": with_data(details={"1": {"type": ["x"]}}),
                "details of another shape (5)": with_data(details={"1": {"type": {}}}), "details of another shape (6)": with_data(details={"1": {"type": None}}),
                "more warnings than there can be": changed(warnings=[""] * 10_001), "more to check": changed(check=["a"] * 10_001),
                "more it looks like": changed(tied=["csv"] * 100), "more not read": changed(unread=[["a", [], "", False]] * 10_001),
                "an export without its data.json": lambda said, out: (["sanguity"], {**out, "importer": "sanguity"}),
                "people of no shape": changed(people={"name": "A"}), "a person of no shape": changed(people=[7]),
                "a name of no shape": changed(people=[{"name": ["x"]}]), "more people than are kept": changed(people=[{"name": "A"}] * 12),
                "withdrawn records of no shape": changed(withdrawn={"a": 1}), "one of no shape": changed(withdrawn=[{"key": 7}]),
                "signs of another file": changed(signs={"other.csv": {"out": "negative"}})}.items():
            said, out = honest({"labs.csv": CSV})
            said, out = change(said, out)
            with self.subTest(what=what):
                with phone():
                    pid = new_profile()
                    up = sent(pid, {"labs.csv": CSV})
                with phone(saying(UP, *map(message, said), result(out))):
                    job = read(pid, up)
                self.assertEqual(job["state"], "failed", (what, job))
                self.assertRegex(job["message"], "^(" + re.escape(jobs.MADE_UP) + "|" + re.escape(sandbox.PHONE_REFUSED_SAID) + "|.* importer returned records Sanguity can't load: )")
        self.refused(saying(UP, message("csv"), result(honest({"labs.csv": CSV})[1])), {"labs.csv": CSV}, jobs.MADE_UP, importer="ccda")
        said, out = honest({"labs.csv": CSV})
        for d, words in (({"1": ["x"]}, " must be an object"), ({"1": {"type": ["x"]}}, ": its type must be text")):
            self.refused(saying(UP, message("csv"), result({**out, "data": {**out["data"], "details": d}})), {"labs.csv": CSV},
                         f"The Lab results spreadsheet (CSV) importer returned records Sanguity can't load: details['1']{words}.")
        self.still_reads()

    def test_each_kind_only_brings_its_own(self):
        """Every importer's name with records its kind never has: refused, whichever part they're in."""
        event = {"id": 1, "t": "2025-04-01T10:00:00", "k": "visit", "title": "A visit"}
        empty = {"events": [], "details": {}, "labs": [], "costs": []}
        for name, (keys, kinds) in reg.BRINGS.items():
            with self.subTest(name=name):
                self.assertFalse(reg.beyond(name, empty))
                self.assertTrue(reg.beyond(name, {**empty, "journal": []}))
                self.assertTrue(reg.beyond(name, {**empty, "corrections": []}))
                self.assertEqual(reg.beyond(name, {**empty, "watch": {}}), "watch" not in keys)
                self.assertEqual(reg.beyond(name, {**empty, "events": [event]}), kinds is not None)
        self.assertTrue(reg.beyond("made-up", {**empty, "events": [event]}))

    def test_an_ecg_that_unpacks_to_a_gigabyte(self):
        files = folder_files(os.path.join(ROOT, "tests", "fixtures", "importers", "apple-health", "ecg"))
        said, out = honest(files)
        name, waves = said[0], said[1:]
        self.assertEqual((name, len(waves)), ("apple-health", 3))
        mark, key, raw = waves[0]
        megabytes = gzip.compress(b"0," * (8 << 20), 1)
        bomb = gzip.compress(b'{"key":%s,"unit":"\xc2\xb5V","samples":[' % json.dumps(key).encode()) + megabytes * 64 + gzip.compress(b"0]}")
        self.assertLess(len(bomb), 8 << 20)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        with self.assertRaises(ValueError):
            ecg.unpack(bomb)
        self.assertIsNone(ecg.sound(key, bomb))
        self.assertLess(tracemalloc.get_traced_memory()[1], 200 << 20)
        tracemalloc.stop()
        good = ecg.unpack(raw)

        def wave(**kw):
            return ecg.pack({**good, **kw})
        self.assertIsNotNone(ecg.sound(key, wave(lead=None)), "a recording whose lead isn't said")
        for what, more in {"a gigabyte": [[mark, key, bomb]], "not packed": [[mark, key, b"no"]], "no bytes": [[mark, key, "no"]],
                           "another's": [[mark, "other", raw]], "twice": [[mark, key, raw]] * 2, "a key that isn't text": [[mark, 7, raw]],
                           "text for samples": [[mark, key, wave(samples=["1"])]], "true for one": [[mark, key, wave(samples=[True])]],
                           "another unit": [[mark, key, wave(unit="<b>")]]}.items():
            with self.subTest(what=what):
                self.refused(saying(UP, message(name), *map(message, more), result(out)), files, sandbox.PHONE_REFUSED_SAID)
        out["data"]["watch"]["ecg_waves"] = {key: "anything"}   # and none but apart
        self.refused(saying(UP, message(name), result(out)), files, sandbox.PHONE_REFUSED_SAID)
        self.still_reads()

    def test_a_zip_unpacked_into_what_it_isnt(self):
        big = [frame(b"p", bytes(1 << 20))]
        zipfile_ = zipped({"labs.csv": CSV})
        for what, frames in {
                "../x": [message(1), message("../x")], "/x": [message(1), message("/x")], "a//b": [message(1), message("a//b")],
                "a backslash": [message(1), message("a\\b")], "no name": [message(1), message("")], "a name cut in an emoji": [message(1), message("a\ud83d")],
                "outside its folder": None, "twice the same": [message(2), message("a"), frame(b"p", b"1"), message("a"), frame(b"p", b"2"), result(None)],
                "a file and a folder": [message(2), message("a"), frame(b"p", b"1"), message("a/b"), frame(b"p", b"2"), result(None)],
                "more than it said": [message(1), message("a"), message("b"), result(None)], "fewer": [message(2), message("a"), result(None)],
                "more than may be": [message(5001)], "a count below 0": [message(-1)], "a count that's true": [message(True)],
                "the count twice": [message(1), message(1)], "no count": [message("a")], "bytes of no file": [message(1), frame(b"p", b"1")],
                "a file past its most": [message(1), message("a"), *big * 3, result(None)], "a list": [message([1])],
                "far more than a zip holds": [message(1), message("a"), *big * 12, result(None)],
                "an answer": [message(1), message("a"), result("yes")], "half": [message(1), message("a"), frame(b"p", b"1")],
                "words of another status": [result(["no", 200])]}.items():
            limits = {"UPLOAD_MAX_FILE_MB": 2, "UPLOAD_MAX_FILES": 5000}
            if what.startswith("far more"):
                limits = {"UPLOAD_MAX_ZIP_RATIO": 1, "UPLOAD_MAX_FILES": 5000}
            files = {"export.zip": zipfile_}
            if frames is None:   # two zips: each into a folder of its own
                files, frames = {**files, "other.zip": zipfile_}, [message(1), message("other/a"), frame(b"p", b"1"), result(None)]
            with self.subTest(what=what), phone(saying(UP, *frames)), given.settings(**limits), database() as db:
                pid = new_profile()
                up = uploads.create(db, pid, PERSON)
                for rel, raw in files.items():
                    uploads.add_file(db, pid, up, rel, io.BytesIO(raw))
                before = sorted(os.listdir(uploads.folder(pid, up)))
                with self.assertRaises(uploads.UploadError) as e:
                    uploads.finish(db, pid, up)
                if what in ("twice the same", "a file and a folder"):   # finish's own rule, as for any upload
                    self.assertEqual(e.exception.status, 409)
                else:
                    self.assertIsInstance(e.exception.__cause__, sandbox.Refused)
                    self.assertEqual(str(e.exception), sandbox.PHONE_REFUSED_SAID)
                self.assertEqual(sorted(os.listdir(uploads.folder(pid, up))), before, "a file was left")
                self.assertEqual(os.listdir(PLAIN), [])
                with mock.patch.object(sandbox, "reader", reader.in_thread):   # weakened: an honest reader in its place
                    self.assertEqual(uploads.finish(db, pid, up)["files"], len(files))

    def test_a_zips_own_refusals_are_told(self):
        for files, said in (({"a.zip": zipped({"../x": b"1"})}, "a.zip"), ({"a.zip": zipped({"x.csv": bytes(30 << 20)})}, "zip bomb")):
            words = []
            for ctx in (contextlib.nullcontext(), phone(), phone(in_process)):
                with ctx, self.assertRaises(uploads.UploadError) as e:
                    sent(new_profile(), files)
                words.append((re.sub("[“”]", "", str(e.exception)), e.exception.status))   # (a phone has a file's name in quotes)
            self.assertIn(said, words[0][0])
            self.assertEqual(words, words[:1] * 3)

    def test_a_file_written_again_is_never_longer(self):
        with phone():
            for frames in ([frame(b"p", HEALTH), frame(b"p", b"1"), result(1)], [frame(b"p", b"1"), result(-1)], [frame(b"p", b"1"), result(True)],
                           [frame(b"p", b"1"), result("1")], [message("1"), result(1)], [frame(b"p", b"1")]):
                with self.subTest(frames=frames), uploads_sealed({"export.xml": HEALTH}) as files:
                    folder = os.path.dirname(files["export.xml"])
                    with (mock.patch.object(sandbox, "reader", saying(UP, *frames)),   # weakened: the one under test, a hostile one
                          self.assertRaises(sandbox.Refused)):
                        uploads.rewrite_file(files["export.xml"], "server.cycle_tracking:_stripped", [])
                    self.assertEqual(crypto.read_file(files["export.xml"]), HEALTH)
                    self.assertEqual(os.listdir(folder), ["0"])

    def test_words_that_couldnt_be_read_are_said(self):   # a PDF the phone couldn't read isn't a damaged one
        start = saying(UP, frame(b"v", reader.encode(reader.UNREADABLE_SAID)))
        with phone():
            pid = new_profile()
            up = sent(pid, {"own.pdf": test_handed.a_pdf()})
        with phone(start), database() as db, self.assertRaises(doc_add.Refused) as e:
            doc_add.add(db, pid, db.execute("SELECT * FROM users WHERE id=?", (PERSON,)).fetchone(), up, ["own.pdf"])
        self.assertEqual((str(e.exception), e.exception.status), (reader.UNREADABLE_SAID, 503))

    def test_the_readers_words_are_short_and_plain(self):
        said, plain = "Two\nlines\x07\t\x1b[1mof\u202e words\u200f\x85 " + "x" * 60_000, "Two\nlines [1mof words "
        _, out = honest({"labs.csv": CSV})
        with phone(saying(UP, frame(b"v", reader.encode(said)))), self.assertRaises(ValueError) as e:
            sandbox.run("a:b")
        self.assertEqual(str(e.exception), (plain + "x" * 60_000)[:4000])
        for frames in ([frame(b"v", reader.encode(said))], [message("csv"), result({**out, "problems": [said] * 10})],
                       [message("csv"), result({**out, "data": {**out["data"], "details": {said: None}}})]):
            with phone():
                pid = new_profile()
                up = sent(pid, {"labs.csv": CSV})
            with phone(saying(UP, *frames)):
                job = read(pid, up)
            self.assertEqual(job["state"], "failed")
            self.assertLess(len(job["message"]), 4100)
            self.assertNotRegex(job["message"], "[\x00-\x09\x0b-\x1f\x7f-\x9f\u202e\u200f]")
            self.assertTrue(job["message"].endswith(" Nothing was saved."))
        with phone():
            pid = new_profile()
            up = sent(pid, {"labs.csv": CSV})
        with phone(saying(UP, message("csv"), result({**out, "warnings": [said, "b"], "check": [said], "unread": [[said, ["labs.csv"], said, False]]}))):
            job = read(pid, up)
        self.assertEqual(job["state"], "preview", job)
        self.assertEqual(job["warnings"][:2], [(plain + "x" * 60_000)[:4000], "b"])
        self.assertEqual(job["check"][0], job["warnings"][0])
        self.assertNotIn("\u202e", json.dumps(job, ensure_ascii=False))
        with phone(saying(UP, result([said, 400]))), self.assertRaises(uploads.UploadError) as e:
            sent(new_profile(), {"a.zip": zipped({"a": b"1"})})
        self.assertEqual(str(e.exception), (plain + "x" * 60_000)[:4000])

    def test_an_answer_in_small_pieces_takes_its_own_size(self):
        answer = sandbox._Answer()
        self.addCleanup(lambda: (os.close(answer.woken), os.close(answer.wake)))
        n = 200_000
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        with (mock.patch.object(answer, "_wait", lambda limit: True),   # weakened: always something to read
              mock.patch.object(sandbox.os, "read", lambda fd, most: bytes(bytearray(b"ab")))):   # weakened: two bytes at a time
            self.assertEqual(answer._bytes(n, 1), b"ab" * (n // 2))
        self.assertLess(tracemalloc.get_traced_memory()[1], 4 * n)

    def test_a_reads_warnings_without_the_builds(self):
        self.assertEqual(jobs._without(["a", "b", "a", "c", "a"], ["a", "x", "a"]), ["b", "c", "a"])

    def test_a_pdfs_count_is_a_count(self):
        for n in (-1, True, 1.5, "3", ["a"], None, "nopypdfs"):
            with self.subTest(n=n), phone(saying(UP, result(n))):
                self.assertEqual(ocr.pdf_count(test_handed.a_pdf()), "unreadable")

    def test_a_crash_is_logged_as_where_alone(self):
        text = 'Traceback:\n  File "/x/server/reader.py", line 12, in serve\n  File "/x/server/made_up.py", line 3, in a\n' \
               '  File "/x/Rosalind.py", line 4, in b\nRosalind Fictional has a cold'
        with phone(saying(UP, frame(b"c", json.dumps(text).encode()))), self.assertRaises(sandbox.Crashed) as e:
            sandbox.run("a:b")
        self.assertEqual(e.exception.child_traceback, "server/reader.py:12")
        with phone(in_process), self.assertRaises(sandbox.Crashed) as e:
            sandbox.run("job_fakes:crashes", "Rosalind Fictional has a cold")
        self.assertRegex(e.exception.child_traceback, "^server/reader.py:[0-9]+$")

    def test_words_cut_in_an_emoji(self):
        with phone(saying(UP, frame(b"v", b'"cut \\ud83d here"'))), self.assertRaises(ValueError) as e:
            sandbox.run("a:b")
        self.assertEqual(str(e.exception), "cut \ufffd here")


# ------------------------------------------------------------------ time, and stopping

class Time(Reading):
    def test_silence_ends(self):
        with (phone(saying(UP, hold=True)), mock.patch.object(sandbox, "SLICE", 0.01),   # weakened: a wait of 1 s made short
              self.assertRaises(sandbox.Refused) as e):
            sandbox.run("a:b", seconds=0.05)
        self.assertEqual(str(e.exception), "This file needs more time or memory to read than this phone allows.")

    def clock(self, step):
        """sandbox's clock, step seconds later each time it's looked at."""
        looks = []

        def now():
            looks.append(1)
            return len(looks) * step
        return looks, mock.patch.object(sandbox, "_now", now)   # weakened: the clock alone, to be moved by hand

    def test_paused_isnt_slow(self):
        looks, clock = self.clock(3600)   # an hour between any two waits
        with phone(saying(UP, *[message(i) for i in range(5)], result("read"))), clock:
            self.assertEqual(sandbox.run("a:b", seconds=60), "read")
        self.assertGreater(len(looks), 10)

    def test_slow_is_refused(self):
        looks, clock = self.clock(1)
        with (phone(saying(UP, hold=True)), clock, mock.patch.object(sandbox, "SLICE", 0.001),   # weakened: a wait of 1 s made short
              self.assertRaises(sandbox.Refused)):
            sandbox.run("a:b", seconds=60)
        self.assertGreater(len(looks), 60)
        self.assertLess(len(looks), 70)

    def test_a_process_has_only_so_much_memory(self):
        with phone(in_process), self.assertRaises(sandbox.Refused):
            sandbox.run("job_fakes:hogs", 3 << 30)
        self.still_reads()

    def test_stop(self):
        for name, start in READERS.items():
            with self.subTest(reader=name), phone(start):
                begun, ended, stops = threading.Event(), [], []

                def noted(job_fd, files_fd, start=start, stops=stops):
                    r, stop = start(job_fd, files_fd)
                    stops.append(stop)
                    return r, stop

                def reads():
                    try:
                        sandbox.run("job_fakes:spins", 60, on_message=lambda m: begun.set())
                    except Exception as e:   # weakened: whatever it ended with is looked at below
                        ended.append(e)
                with mock.patch.object(sandbox, "reader", noted):   # weakened: the same reader, its stop kept to look at
                    t = threading.Thread(target=reads)
                    t.start()
                    self.assertTrue(begun.wait(30))
                    self.assertTrue(sandbox.stop())
                    t.join(30)
                self.assertFalse(t.is_alive())
                self.assertEqual([(type(e), str(e)) for e in ended], [(sandbox.Stopped, "You stopped it.")])
                stops[0]()   # again: nothing to do
                self.assertEqual([x.name for x in threading.enumerate() if x.name == "sanguity-reader"], [], "the reader goes on")

    def test_stop_when_nothing_is_read(self):
        with phone():
            self.assertFalse(sandbox.stop())
        self.still_reads()

    def test_a_stopped_import_and_unpacking(self):
        def stopped(job_fd, files_fd):
            threading.Timer(0.05, sandbox.stop).start()
            return saying(UP, hold=True)(job_fd, files_fd)
        with phone():
            pid = new_profile()
            up = sent(pid, {"labs.csv": CSV})
        with phone(stopped):
            job = read(pid, up)
            self.assertEqual((job["state"], job["message"]), ("failed", "You stopped it. Nothing was saved."))
            with self.assertRaises(uploads.UploadError) as e:
                sent(pid, {"a.zip": zipped({"labs.csv": CSV})})
            self.assertEqual((str(e.exception), e.exception.status), ("You stopped it.", 409))
            with self.assertRaises(cycle_tracking.NotRewritten) as e:   # never kept with what it mustn't hold
                sent(pid, {"export.xml": HEALTH})
            self.assertEqual(str(e.exception), "You stopped it.")
        self.still_reads()

    def test_a_span_past_the_end_is_never_read(self):
        with open(os.path.join(TMP, "empty"), "w+b") as f:
            for _ in self.each_reader():
                with self.assertRaises(sandbox.Crashed):   # a span past the end never reaches the importer
                    sandbox.run("server.importers:whole_json", handed.Handed(f.fileno(), 0, 9, "a.json"), "a.json")


if __name__ == "__main__":
    unittest.main()
