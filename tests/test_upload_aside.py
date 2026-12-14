#!/usr/bin/env python3
"""The files an upload's read sets aside (#1863): schema step UPLOAD-ASIDE's jobs.aside, which files qualify and the
fixtures each importer would offer, setting them aside on a review, a failure and nothing to import, the review's
Cancel, adding them as documents, cleanup and undo. Fictional data only.

  python3 tests/test_upload_aside.py
"""
import contextlib, glob, io, json, os, sqlite3, sys, tempfile, types, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-aside-test-")   # not "sanguity-upload-...": start-up sweeps those (uploads.PLAIN)
os.environ.pop("SANGUITY_SAVED_SETTINGS", None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_TESSERACT=os.path.join(TMP, "bin", "no-tesseract"), SANGUITY_TESSDATA=os.path.join(TMP, "tessdata"))
for d in ("records", "keys", "bin", "tessdata", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, db as dbm, doc_add, importers as reg, jobs, main, ocr, pdfdoc, profiles as prof, uploads  # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
logging.getLogger("sanguity.jobs").setLevel(logging.CRITICAL)   # failures are expected here; their tracebacks are noise

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "importers")
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites"}

gen = types.ModuleType("pdf_fixture_generator")   # run from source: no __pycache__ among the fixtures
gen.__file__ = os.path.join(FIXTURES, "pdf-labs", "generate.py")
with open(gen.__file__, encoding="utf-8") as _f:
    exec(compile(_f.read(), gen.__file__, "exec"), gen.__dict__)


def _bytes(*parts):
    with open(os.path.join(*parts), "rb") as f:
        return f.read()


LETTER = pdfdoc.Document(title="A fictional letter")
LETTER.page().text(50, 740, "A fictional letter about a crown", size=12)
LETTER = LETTER.output()
PHOTO = _bytes(ROOT, "tests", "fixtures", "ocr", "scan.jpg")
PNG = _bytes(ROOT, "tests", "fixtures", "ocr", "scan.png")
LAB_CSV = _bytes(FIXTURES, "csv", "us_comma", "us_comma.csv")
QUEST = _bytes(FIXTURES, "pdf-labs", "quest", "quest-report.pdf")
gen.write(os.path.join(TMP, "pending.pdf"), gen.quest(collected="pending"))
PENDING = _bytes(TMP, "pending.pdf")


def _empty_export():
    d = json.loads(_bytes(FIXTURES, "sanguity", "export", "data.json"))
    for k in ("events", "details", "labs", "costs", "milestones"):
        d[k] = type(d[k])() if k in d else []
    return {"data.json": json.dumps(d).encode(), "README.txt": _bytes(FIXTURES, "sanguity", "export", "README.txt")}


EMPTY_EXPORT = _empty_export()

db = ROBIN = KIM = robin = kim = None


def _login(name):
    c = TestClient(main.app, base_url="http://testserver")
    r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
    assert r.status_code == 200, r.text
    return c


def setUpModule():
    global db, ROBIN, KIM, robin, kim
    # weakened: the text-recognition worker isn't started; no test here reads a scan's text
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):
        setUpModule.ctx = TestClient(main.app).__enter__()
    p = mock.patch.object(jobs, "_q", None)   # weakened: each job run here, in turn (run), not on the worker queue
    p.start()
    setUpModule.patch = p
    db = dbm.connect()
    uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
    ROBIN = dict(db.execute("SELECT id, username FROM users WHERE id=?", (uids["robin"],)).fetchone())
    KIM = uids["kim"]
    robin, kim = _login("robin"), _login("kim")


def tearDownModule():
    db.close()
    setUpModule.patch.stop()
    setUpModule.ctx.__exit__(None, None, None)


# ---------------------------------------------------------------- helpers

def fresh():
    """A new profile owned by robin, Kim a viewer of it."""
    pid = prof.create_profile(db, "Robin (fictional)", owner_id=ROBIN["id"])
    db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (KIM, pid))
    return pid


def send(pid, files):
    up = uploads.create(db, pid, ROBIN["id"])
    for rel, data in files.items():
        uploads.add_file(db, pid, up, rel, io.BytesIO(data))
    uploads.finish(db, pid, up)
    return up


def submit(pid, up, importer=None):
    return jobs.submit(db, pid, up, ROBIN["id"], importer)


def run(pid, jid):
    jobs.run(jid)
    return jobs.get(db, pid, jid, ROBIN["id"])


def read(pid, files, importer=None):
    return run(pid, submit(pid, send(pid, files), importer))


def save(pid, j):
    jobs.confirm(db, pid, j["id"], ROBIN["id"])
    out = run(pid, j["id"])
    assert out["state"] == "done", out
    return out


def count(pid):
    return {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0]
            for t in ("imports", "events", "documents")}


def zipped(folder):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for rel, path in reg.files_in(folder).items():
            z.write(path, rel)
    return out.getvalue()


def upload_of(jid):
    return db.execute("SELECT upload_id FROM jobs WHERE id=?", (jid,)).fetchone()[0]


def aside_id(jid):
    return db.execute("SELECT aside FROM jobs WHERE id=?", (jid,)).fetchone()[0]


def aside_names(pid, jid):
    """The names in the job's aside upload, read from the database (never the job's description)."""
    a = aside_id(jid)
    if a is None:
        return []
    r = db.execute("SELECT state FROM uploads WHERE id=? AND profile_id=?", (a, pid)).fetchone()
    return sorted(uploads.manifest(db, pid, a)) if r and r["state"] == "ready" else []


def sealed_path(pid, up, name):
    e = next(e for e in uploads.ready_entries(db, pid, up) if e["p"] == name)
    return os.path.join(uploads.folder(pid, up), e["f"])


def job_url(pid, j):
    return f"/api/profiles/{pid}/jobs/{j['id']}"


# ---------------------------------------------------------------- schema

class Schema(unittest.TestCase):
    def test_the_column(self):
        col = {r[1]: r for r in db.execute("PRAGMA table_info(jobs)")}["aside"]
        self.assertEqual((col[2], col[3], col[4]), ("INTEGER", 0, None))
        fk = [r for r in db.execute("PRAGMA foreign_key_list(jobs)") if r[3] == "aside"]
        self.assertEqual([(r[2], r[4], r[6]) for r in fk], [("uploads", "id", "SET NULL")])
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))

    def test_an_upgrade_keeps_the_jobs(self):
        old = sqlite3.connect(os.path.join(tempfile.mkdtemp(dir=TMP), "before.db"), isolation_level=None)
        self.addCleanup(old.close)
        old.execute("PRAGMA foreign_keys=ON")
        for v, sql in enumerate(dbm.SCHEMA[:-1], start=1):   # built to the step before, as tests/test_ids.py:449-451
            old.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        old.execute("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        old.execute("INSERT INTO uploads(id, profile_id, created, state) VALUES(11, 2, 1, 'ready')")
        old.execute("INSERT INTO jobs(id, profile_id, upload_id, state, created) VALUES(12, 2, 11, 'failed', 1)")
        dbm.upgrade(old)
        self.assertEqual(old.execute("SELECT profile_id, upload_id, state, aside FROM jobs WHERE id=12").fetchone(), (2, 11, "failed", None))
        self.assertEqual(old.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))


# ---------------------------------------------------------------- which files qualify

class _Files:
    def files(self, named):
        """Each {name: bytes} written under a temporary folder: {name: its path}."""
        top = tempfile.mkdtemp(dir=TMP)
        out = {}
        for name, data in named.items():
            path = os.path.join(top, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            out[name] = path
        return out


class Rule(_Files, unittest.TestCase):
    def test_top_level_pdfs_and_pictures(self):
        got = jobs.aside_candidates(self.files({"letter.pdf": LETTER, "scan.jpg": PHOTO, "c.png": PNG,
                                                "labs.csv": LAB_CSV, "documents/visit.pdf": LETTER}))
        self.assertEqual(got, ["c.png", "letter.pdf", "scan.jpg"])

    def test_by_bytes_not_name(self):
        got = jobs.aside_candidates(self.files({"notes.pdf": b"plain fictional notes", "scan.txt": PHOTO,
                                                "blank.png": b"", "late.pdf": b"x" * 10 + LETTER}))
        self.assertEqual(got, ["late.pdf", "scan.txt"])   # "%PDF-" within its first 1024 bytes, as doc_add reads it

    def test_too_big_is_left(self):
        with mock.patch.object(doc_add, "max_bytes", return_value=len(LETTER) - 1):
            self.assertEqual(jobs.aside_candidates(self.files({"letter.pdf": LETTER})), [])

    def test_at_most_max_files(self):
        got = jobs.aside_candidates(self.files({f"l{i:03}.pdf": LETTER for i in range(101)}))
        self.assertEqual((len(got), got[0], got[-1]), (doc_add.MAX_FILES, "l000.pdf", "l099.pdf"))

    def test_linked(self):
        self.assertEqual(jobs.linked({"details": {"1": {"type": "file", "url": "q.pdf#page=2"}, "2": {"type": "note"},
                                                  "3": {"type": "file", "url": 7}}}), {"q.pdf"})

    def test_kind_of_is_the_checks_own(self):
        self.assertEqual([doc_add.kind_of(b) for b in (PHOTO, PNG, LETTER, b"\xff\xd8not", b"GIF89a")],
                         ["jpg", "png", "pdf", None, None])


class Pinned(unittest.TestCase):
    # Pinned (design owner answer 2): every case folder under FIXTURES/<importer>/<case>/ (none whose name starts with
    # "_" or ".": pdf-labs/__pycache__ once generate.py is imported), read as an upload unpacked at its top
    # (reg.files_in, as one zip sent alone is), by reg.run in this process
    PINNED = {}   # case -> what it would set aside: none for any zip or folder export today

    def test_each_importers_fixtures(self):
        seen = {}
        for case in sorted(glob.glob(os.path.join(FIXTURES, "*", "*", ""))):
            if os.path.basename(os.path.normpath(case))[:1] in "_.":
                continue
            files = reg.files_in(case)
            try:
                data = reg.run(files)["data"]
            except ValueError:
                data = None
            cands = jobs.aside_candidates(files)
            got = cands if data is None else [n for n in cands if n not in jobs.linked(data)]
            seen[os.path.relpath(case, FIXTURES)] = got
        self.assertLessEqual({"epic-mychart/willowbrook-export", "sanguity/export", "sanguity/folder", "carespace/full",
                              "fhir/bundle", "pdf-labs/quest", "pdf-labs/labcorp"}, set(seen))
        self.assertEqual({k: v for k, v in seen.items() if v}, self.PINNED)
        self.assertEqual(jobs.aside_candidates(reg.files_in(os.path.join(FIXTURES, "pdf-labs", "quest"))),
                         ["quest-report.pdf"])   # a candidate, linked

    def test_the_loose_pdf_labs_fixtures(self):
        for name in ("unrecognised.pdf", "scanned.pdf"):   # each refused by pdf-labs: offered whole
            files = {name: os.path.join(FIXTURES, "pdf-labs", name)}
            with self.assertRaises(ValueError):
                reg.run(files)
            self.assertEqual(jobs.aside_candidates(files), [name])


if __name__ == "__main__":
    unittest.main()
