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

from server import accounts, crypto, db as dbm, doc_add, documents, history, importers as reg, jobs, main, ocr, pdfdoc, profiles as prof, uploads  # noqa: E402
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
    STEP = next(i for i, s in enumerate(dbm.SCHEMA) if "ADD COLUMN aside" in s)   # its own step, not the last (owner OK 2026-12-17)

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
        for v, sql in enumerate(dbm.SCHEMA[:self.STEP], start=1):   # built to the step before, as tests/test_ids.py:449-451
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
        with mock.patch.object(doc_add, "max_bytes", return_value=len(LETTER) - 1):  # weakened: size cap test
            self.assertEqual(jobs.aside_candidates(self.files({"letter.pdf": LETTER})), [])

    def test_at_most_max_files(self):
        got = jobs.aside_candidates(self.files({f"l{i:03}.pdf": LETTER for i in range(101)}))
        self.assertEqual((len(got), got[0], got[-1]), (doc_add.MAX_FILES, "l000.pdf", "l099.pdf"))

    def test_a_symlink_is_left(self):   # only regular files, as importers.files_in skips a symlink
        files = self.files({"letter.pdf": LETTER})
        os.symlink(files["letter.pdf"], os.path.join(os.path.dirname(files["letter.pdf"]), "link.pdf"))
        files["link.pdf"] = os.path.join(os.path.dirname(files["letter.pdf"]), "link.pdf")
        self.assertEqual(jobs.aside_candidates(files), ["letter.pdf"])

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


# ---------------------------------------------------------------- a review sets aside what wasn't read

class Review(unittest.TestCase):
    def setUp(self):
        self.pid = fresh()

    def test_lab_csv_and_a_letter(self):
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        self.assertEqual((j["state"], j["importer"]), ("preview", "csv"))   # csv_labs.NAME
        self.assertEqual(uploads.manifest(db, self.pid, upload_of(j["id"])), ["labs.csv"])   # taken out of the import's
        self.assertEqual(aside_names(self.pid, j["id"]), ["letter.pdf"])
        sealed = sealed_path(self.pid, aside_id(j["id"]), "letter.pdf")
        self.assertTrue(crypto.file_is_encrypted(sealed))   # sealed at rest, as tests/test_jobs.py:271 checks
        self.assertEqual(crypto.read_file(sealed), LETTER)
        save(self.pid, j)
        self.assertEqual(count(self.pid)["documents"], 0)

    def test_a_lab_pdf_and_a_letter(self):
        j = read(self.pid, {"quest-report.pdf": QUEST, "letter.pdf": LETTER})
        self.assertEqual(j["importer"], "pdf-labs")
        self.assertTrue(any(w.startswith("Not read: letter.pdf") for w in j["warnings"]))
        self.assertEqual(aside_names(self.pid, j["id"]), ["letter.pdf"])   # the lab report is linked: imported as today
        self.assertEqual(uploads.manifest(db, self.pid, upload_of(j["id"])), ["quest-report.pdf"])
        save(self.pid, j)
        self.assertEqual(count(self.pid)["documents"], 1)

    def test_a_lab_pdf_recognised_with_no_results(self):   # design owner answer 4
        j = read(self.pid, {"quest-report.pdf": QUEST, "pending.pdf": PENDING})
        self.assertTrue(any(w.startswith("Not read: pending.pdf looks like a Quest Diagnostics report") for w in j["warnings"]))
        self.assertEqual(aside_names(self.pid, j["id"]), ["pending.pdf"])

    def test_an_export_zip_sets_nothing_aside(self):
        for case in ("epic-mychart/willowbrook-export", "sanguity/export"):
            j = read(self.pid, {"export.zip": zipped(os.path.join(FIXTURES, case))})   # one zip alone: unpacked at the top
            self.assertIn(j["state"], ("preview", "discarded"), case)
            self.assertIsNone(aside_id(j["id"]), case)

    def test_every_file_unread_sets_nothing_aside(self):   # pre-flight F7: never an empty import upload under a waiting review
        with mock.patch.object(jobs, "linked", return_value=set()):  # weakened: nothing linked
            j = read(self.pid, {"quest-report.pdf": QUEST})
        self.assertEqual(j["state"], "preview")
        self.assertIsNone(aside_id(j["id"]))
        self.assertEqual(uploads.manifest(db, self.pid, upload_of(j["id"])), ["quest-report.pdf"])

    def test_two_jobs_queued_on_one_upload_set_nothing_aside(self):
        up = send(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        first, second = submit(self.pid, up), submit(self.pid, up)   # both queued before either runs
        run(self.pid, first)
        run(self.pid, second)
        self.assertEqual((aside_id(first), aside_id(second)), (None, None))
        self.assertEqual(sorted(uploads.manifest(db, self.pid, up)), ["labs.csv", "letter.pdf"])

    def test_a_job_submitted_on_the_upload_while_it_reads_sets_nothing_aside(self):   # (final review 2) the recheck under the lock
        up = send(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        jid, real, second = submit(self.pid, up), jobs._read, []

        def another_meanwhile(*a, **kw):   # a second import of the same upload queued after _sets_aside said yes
            second.append(submit(self.pid, up))
            return real(*a, **kw)
        with mock.patch.object(jobs, "_read", side_effect=another_meanwhile):  # weakened: wraps the real _read
            j = run(self.pid, jid)
        self.assertEqual((j["state"], len(second)), ("preview", 1))
        self.assertIsNone(aside_id(jid))
        self.assertEqual(sorted(uploads.manifest(db, self.pid, up)), ["labs.csv", "letter.pdf"])   # the second job's to read
        self.assertEqual([r[0] for r in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state != 'discarded'", (self.pid,))], [up])
        db.execute("UPDATE jobs SET state='failed' WHERE id=?", (second[0],))

    def test_sets_aside_says_no_where_the_design_does(self):
        def job(importer=None):   # each case on an upload of its own, so only the last is "used elsewhere"
            return db.execute("SELECT * FROM jobs WHERE id=?", (submit(self.pid, send(self.pid, {"letter.pdf": LETTER}), importer),)).fetchone()
        self.assertTrue(jobs._sets_aside(db, job(), None))   # the control
        self.assertFalse(jobs._sets_aside(db, job("scan-labs"), None))   # READS_SCAN
        self.assertFalse(jobs._sets_aside(db, job(), {"money_out": {"a.csv": "negative"}}))   # a reread's options
        pull = job("fhir")
        client = db.execute("""INSERT INTO smart_clients(name, vendor, issuer, client_id, auth, scopes, created)
                               VALUES('Fictional portal', 'v', 'i', 'c', 'public', 's', 1)""").lastrowid
        db.execute("""INSERT INTO connections(profile_id, client_id, source, issuer, fhir_base, state, first_job, created)
                      VALUES(?, ?, 'fictional', 'i', 'f', 'active', ?, 1)""", (self.pid, client, pull["id"]))
        self.assertFalse(jobs._sets_aside(db, pull, None))   # a connection's first pull
        up = send(self.pid, {"letter.pdf": LETTER})
        submit(self.pid, up)
        self.assertFalse(jobs._sets_aside(db, db.execute("SELECT * FROM jobs WHERE id=?", (submit(self.pid, up),)).fetchone(), None))
        db.execute("UPDATE jobs SET state='failed' WHERE profile_id=? AND state='queued'", (self.pid,))

    def test_a_copy_that_fails_never_stops_the_job(self):
        up = send(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})   # sent before the patch: only the copy fails
        with mock.patch.object(uploads, "add_file", side_effect=OSError(28, "No space left on device")):  # weakened: fault
            j = run(self.pid, submit(self.pid, up))
        self.assertEqual(j["state"], "preview")
        self.assertIsNone(aside_id(j["id"]))
        self.assertEqual(sorted(uploads.manifest(db, self.pid, up)), ["labs.csv", "letter.pdf"])   # nothing taken out
        self.assertEqual([r[0] for r in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state != 'discarded'", (self.pid,))], [up])

    def test_a_later_copy_fails_keeps_the_earlier(self):
        up = send(self.pid, {"labs.csv": LAB_CSV, "a.pdf": LETTER, "b.pdf": LETTER})   # sent before the patch
        real, calls = uploads.add_file, []

        def second_fails(*a, **kw):
            calls.append(a[3])
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real(*a, **kw)
        with mock.patch.object(uploads, "add_file", side_effect=second_fails):  # weakened: fault
            j = run(self.pid, submit(self.pid, up))
        self.assertEqual(j["state"], "preview")
        self.assertEqual(calls, ["a.pdf", "b.pdf"])
        self.assertEqual(aside_names(self.pid, j["id"]), ["a.pdf"])
        self.assertEqual(sorted(uploads.manifest(db, self.pid, up)), ["b.pdf", "labs.csv"])   # only the one copied taken out
        self.assertEqual(db.execute("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state='receiving'", (self.pid,)).fetchone()[0], 0)

    def test_a_take_out_that_fails_keeps_the_aside(self):
        up = send(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        with mock.patch.object(uploads, "take_out", side_effect=RuntimeError("fictional")):  # weakened: fault
            j = run(self.pid, submit(self.pid, up))
        self.assertEqual(j["state"], "preview")   # the review still waits
        self.assertEqual(aside_names(self.pid, j["id"]), ["letter.pdf"])
        self.assertEqual(sorted(uploads.manifest(db, self.pid, up)), ["labs.csv", "letter.pdf"])   # in both uploads
        self.assertEqual(crypto.read_file(sealed_path(self.pid, up, "letter.pdf")), LETTER)

    def test_a_removal_that_fails_after_the_commit_leaves_the_review(self):   # (final review 1) as doc_add's committed
        up = send(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})   # sent before the patch: only the take-out's removal fails
        with mock.patch.object(uploads, "_remove", side_effect=PermissionError(13, "Permission denied")):  # weakened: fault
            j = run(self.pid, submit(self.pid, up))
        self.assertEqual(j["state"], "preview")
        self.assertTrue(os.path.isfile(jobs.preview_path(self.pid, j["id"])))
        self.assertEqual(aside_names(self.pid, j["id"]), ["letter.pdf"])
        self.assertEqual(uploads.manifest(db, self.pid, up), ["labs.csv"])
        save(self.pid, j)

    def test_a_removal_that_fails_after_nothing_commits_leaves_the_aside(self):   # (final review 1) NOTHING's transaction
        up = send(self.pid, {**EMPTY_EXPORT, "letter.pdf": LETTER})
        with mock.patch.object(uploads, "_rmtree", side_effect=PermissionError(13, "Permission denied")):  # weakened: fault
            j = run(self.pid, submit(self.pid, up))
        self.assertEqual((j["state"], j["message"]), ("discarded", jobs.NOTHING))
        self.assertEqual(aside_names(self.pid, j["id"]), ["letter.pdf"])


# ---------------------------------------------------------------- a failure and nothing to import set aside every candidate

class Failing(unittest.TestCase):
    def setUp(self):
        self.pid = fresh()

    def test_a_letter_alone(self):
        j = read(self.pid, {"letter.pdf": LETTER})
        self.assertEqual((j["state"], j["importer"]), ("failed", "pdf-labs"))
        state = db.execute("SELECT state FROM uploads WHERE id=?", (upload_of(j["id"]),)).fetchone()[0]
        self.assertEqual(state, "discarded")   # the import's upload goes with the failure, as today (#1826)
        self.assertEqual(aside_names(self.pid, j["id"]), ["letter.pdf"])
        self.assertEqual(crypto.read_file(sealed_path(self.pid, aside_id(j["id"]), "letter.pdf")), LETTER)

    def test_a_photo_alone_with_and_without_text_recognition(self):
        # no importer's detect asks for text recognition (scan-labs' is 0): the "with" half pins that nothing changes
        for on in (False, True):
            with mock.patch.object(ocr, "available", return_value=on):
                j = read(self.pid, {"scan.jpg": PHOTO})
            self.assertEqual((j["state"], j["message"]), ("failed", jobs.no_match_message() + " Nothing was saved."), on)
            self.assertEqual(aside_names(self.pid, j["id"]), ["scan.jpg"], on)

    def test_nothing_to_import(self):
        j = read(self.pid, {**EMPTY_EXPORT, "letter.pdf": LETTER})
        self.assertEqual((j["state"], j["message"]), ("discarded", jobs.NOTHING))
        self.assertEqual(aside_names(self.pid, j["id"]), ["letter.pdf"])

    def test_a_failure_after_the_read_offers_them_all(self):
        with mock.patch.object(jobs, "_report", side_effect=RuntimeError("fictional")):  # weakened: fault
            j = read(self.pid, {"quest-report.pdf": QUEST, "letter.pdf": LETTER})
        self.assertEqual(j["state"], "failed")
        self.assertEqual(aside_names(self.pid, j["id"]), ["letter.pdf", "quest-report.pdf"])   # the one it read too: nothing was imported
        self.assertEqual(db.execute("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state='receiving'", (self.pid,)).fetchone()[0], 0)

    def test_a_job_cancelled_while_it_ran_keeps_nothing_aside(self):
        jid = submit(self.pid, send(self.pid, {"letter.pdf": LETTER}))

        def cancelled_then_fails(*a, **kw):   # a Cancel saved while the read runs, then the read fails
            other = dbm.connect()
            try:
                other.execute("UPDATE jobs SET state='discarded' WHERE id=?", (jid,))
            finally:
                other.close()
            raise ValueError("fictional")
        with mock.patch.object(reg, "in_child", side_effect=cancelled_then_fails):
            jobs.run(jid)
        self.assertIsNone(aside_id(jid))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state != 'discarded'", (self.pid,)).fetchone()[0], 0)

    def test_the_failed_summary_stays_counts_only(self):
        j = read(self.pid, {"letter.pdf": LETTER})
        r = db.execute("SELECT summary, keep, labs, same, aside FROM jobs WHERE id=?", (j["id"],)).fetchone()   # the raw columns
        if r["summary"] is not None:
            self.assertEqual(set(json.loads(crypto.dec(r["summary"]))), {"counts"})   # (#591)
        self.assertEqual((r["keep"], r["labs"], r["same"]), (None, None, None))
        self.assertIsInstance(r["aside"], int)   # an id; the names stay in the aside upload's sealed manifest

    def test_setting_aside_that_fails_never_stops_the_failure(self):   # (Task 4 review) only the aside rolled back
        up = send(self.pid, {"letter.pdf": LETTER})
        jid = submit(self.pid, up)
        # weakened: _drop_upload (the fallback's discard after the commit) stubbed, so a discarded upload can only be
        # the in-transaction take-out's
        with mock.patch.object(uploads, "ready_in", side_effect=RuntimeError("fictional")), \
                mock.patch.object(jobs, "_drop_upload") as after:  # weakened: spy
            j = run(self.pid, jid)
        self.assertEqual(j["state"], "failed")
        after.assert_not_called()   # never the fallback: the failure saved with its take-out
        self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "discarded")
        self.assertIsNone(aside_id(jid))
        self.assertIsNone(j["aside"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state != 'discarded'", (self.pid,)).fetchone()[0], 0)


# ---------------------------------------------------------------- describe() offers it, and the review's Cancel drops it

class Offer(unittest.TestCase):
    def setUp(self):
        self.pid = fresh()

    def test_the_review_says_what_was_set_aside(self):
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER, "scan.jpg": PHOTO})
        got = robin.get(job_url(self.pid, j)).json()
        self.assertEqual(got["aside"], {"upload": aside_id(j["id"]), "files": ["letter.pdf", "scan.jpg"]})
        listed = robin.get(f"/api/profiles/{self.pid}/jobs", params={"state": "preview"}).json()
        self.assertEqual(next(x for x in listed if x["id"] == j["id"])["aside"], got["aside"])
        looked = robin.get(f"/api/profiles/{self.pid}/look").json()   # Waiting for you carries the job as GET …/jobs does
        self.assertIn(got["aside"], [x.get("aside") for x in looked.get("imports") or []])
        self.assertEqual(kim.get(job_url(self.pid, j)).status_code, 403)   # editors only, as before

    def test_a_failure_and_nothing_say_it_too(self):
        failed = read(self.pid, {"letter.pdf": LETTER})
        self.assertEqual(robin.get(job_url(self.pid, failed)).json()["aside"]["files"], ["letter.pdf"])
        nothing = read(self.pid, {**EMPTY_EXPORT, "scan.jpg": PHOTO})
        got = robin.get(job_url(self.pid, nothing)).json()
        self.assertEqual((got["state"], got["aside"]["files"]), ("discarded", ["scan.jpg"]))

    def test_none_without_one(self):
        j = read(self.pid, {"labs.csv": LAB_CSV})
        self.assertIsNone(robin.get(job_url(self.pid, j)).json()["aside"])

    def test_an_aside_that_wont_read_is_none(self):   # (final review 3) never a failed GET of the profile's jobs
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        sealed = crypto.enc("[]")   # sealed, then the end of its sealed form changed: it won't decrypt
        bad = sealed[:-4] + ("AAAA" if sealed[-4:] != "AAAA" else "BBBB")
        db.execute("UPDATE uploads SET manifest=? WHERE id=?", (bad, aside_id(j["id"])))
        with self.assertLogs("sanguity.jobs", "ERROR") as said:
            listed = robin.get(f"/api/profiles/{self.pid}/jobs", params={"state": "preview"})
        self.assertEqual(listed.status_code, 200)
        self.assertIsNone(next(x for x in listed.json() if x["id"] == j["id"])["aside"])
        self.assertIn(f"import job {j['id']}: its aside upload {aside_id(j['id'])} couldn't be read", said.output[0])
        self.assertNotIn("letter", "".join(said.output))

    def test_cancel_drops_it(self):
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        aside = aside_id(j["id"])
        self.assertEqual(robin.post(f"/api/profiles/{self.pid}/jobs/{j['id']}/discard", headers=H).status_code, 200)
        self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (aside,)).fetchone()[0], "discarded")
        self.assertFalse(os.path.exists(uploads.folder(self.pid, aside)))
        self.assertIsNone(robin.get(job_url(self.pid, j)).json()["aside"])

    def test_cancel_after_an_add_keeps_the_documents(self):
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        (added,) = doc_add.add(db, self.pid, ROBIN, aside_id(j["id"]), ["letter.pdf"])["added"]
        self.assertEqual(robin.post(f"/api/profiles/{self.pid}/jobs/{j['id']}/discard", headers=H).status_code, 200)
        self.assertIn(added["doc"], {d["doc"] for d in documents.listing(db, self.pid)["docs"]})

    def test_saved_its_offer_stays(self):
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        save(self.pid, j)
        self.assertEqual(robin.get(job_url(self.pid, j)).json()["aside"],
                         {"upload": aside_id(j["id"]), "files": ["letter.pdf"]})   # done: the offer stays until the files are added or swept (#1887)
        (added,) = doc_add.add(db, self.pid, ROBIN, aside_id(j["id"]), ["letter.pdf"])["added"]
        self.assertEqual(added["title"], "letter")
        self.assertIsNone(robin.get(job_url(self.pid, j)).json()["aside"])


class Added(unittest.TestCase):
    def setUp(self):
        self.pid = fresh()

    def test_added_as_documents(self):
        j = read(self.pid, {"letter.pdf": LETTER, "scan.jpg": PHOTO})   # failed: both set aside
        got = doc_add.add(db, self.pid, ROBIN, aside_id(j["id"]), ["letter.pdf", "scan.jpg"])
        self.assertEqual([x["title"] for x in got["added"]], ["letter", "scan"])
        self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (aside_id(j["id"]),)).fetchone()[0], "discarded")
        self.assertIsNone(robin.get(job_url(self.pid, j)).json()["aside"])

    def test_already_here_names_the_file(self):
        doc_add.add(db, self.pid, ROBIN, send(self.pid, {"letter.pdf": LETTER}), ["letter.pdf"])
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER, "scan.jpg": PHOTO})
        with self.assertRaises(doc_add.Refused) as r:
            doc_add.add(db, self.pid, ROBIN, aside_id(j["id"]), ["letter.pdf", "scan.jpg"])
        self.assertEqual(r.exception.status, 409)
        self.assertTrue(str(r.exception).startswith("letter.pdf is already here: letter"))
        self.assertEqual(r.exception.known[0]["file"], "letter.pdf")
        got = doc_add.add(db, self.pid, ROBIN, aside_id(j["id"]), ["letter.pdf", "scan.jpg"], skip_known=True)
        self.assertEqual(([x["title"] for x in got["added"]], [x["file"] for x in got["skipped"]]), (["scan"], ["letter.pdf"]))

    def test_the_imports_own_upload_is_still_taken(self):
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        self.assertTrue(doc_add.taken(db, self.pid, upload_of(j["id"])))
        self.assertFalse(doc_add.taken(db, self.pid, aside_id(j["id"])))
        with self.assertRaises(doc_add.Refused) as r:
            doc_add.add(db, self.pid, ROBIN, upload_of(j["id"]), ["labs.csv"])
        self.assertEqual((str(r.exception), r.exception.status), (doc_add.IN_USE_WORDS, 409))

    def test_cleanup_sweeps_an_unused_aside(self):
        j = read(self.pid, {"letter.pdf": LETTER})   # failed
        self.assertNotIn(aside_id(j["id"]), uploads.orphaned(db))
        self.assertIn(aside_id(j["id"]), uploads.orphaned(db, dbm.now() + uploads.STALE + 1))

    def test_cleanup_keeps_an_aside_while_its_review_waits(self):   # owner ruling 1
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        later = dbm.now() + uploads.STALE + 1
        self.assertNotIn(aside_id(j["id"]), uploads.orphaned(db, later))
        jobs.confirm(db, self.pid, j["id"], ROBIN["id"])   # (final review 2) queued to be saved: still kept
        self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (j["id"],)).fetchone()[0], "queued")
        self.assertNotIn(aside_id(j["id"]), uploads.orphaned(db, later))
        self.assertEqual(run(self.pid, j["id"])["state"], "done")
        self.assertIn(aside_id(j["id"]), uploads.orphaned(db, later))

    def test_undo_of_the_import_leaves_the_added_documents(self):
        j = read(self.pid, {"labs.csv": LAB_CSV, "letter.pdf": LETTER})
        done = save(self.pid, j)
        (added,) = doc_add.add(db, self.pid, ROBIN, aside_id(j["id"]), ["letter.pdf"])["added"]
        history.undo(db, self.pid, done["import_id"], ROBIN)
        self.assertEqual({d["doc"] for d in documents.listing(db, self.pid)["docs"]}, {added["doc"]})
        self.assertIsNotNone(db.execute("SELECT 1 FROM imports WHERE id=?", (added["import"],)).fetchone())

    def test_the_activity_log_holds_counts_only(self):
        j = read(self.pid, {"letter.pdf": LETTER, "scan.jpg": PHOTO})
        doc_add.add(db, self.pid, ROBIN, aside_id(j["id"]), ["letter.pdf", "scan.jpg"])
        rows = [json.loads(crypto.dec(r["detail"])) for r in db.execute(
            "SELECT detail FROM activity WHERE profile_id=? AND detail IS NOT NULL", (self.pid,))]
        self.assertFalse([d for d in rows if "letter" in json.dumps(d) or "scan.jpg" in json.dumps(d)])
        self.assertIn({"change": "add", "count": 2}, rows)



def _tree(*parts):
    """A fixture folder as {relpath: bytes}."""
    root = os.path.join(FIXTURES, *parts)
    return {os.path.relpath(os.path.join(d, n), root).replace(os.sep, "/"): _bytes(d, n)
            for d, _, names in os.walk(root) for n in names}


class Unread(_Files, unittest.TestCase):
    """(#1671) What the person chose (a zip, a loose file, an export's folder) that the importer chosen read nothing of,
    and that would be read by itself, is named."""
    CCD = _bytes(FIXTURES, "ccda", "maple-grove-ccd", "maple-grove-ccd.xml")
    APPLE = _bytes(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml")
    EPIC = _tree("epic-mychart", "willowbrook-export")
    CARE = {n: b for n, b in _tree("carespace", "unnamed").items() if n.startswith("api/")}
    CLAIMS = _bytes(FIXTURES, "uhc", "member-export", "claims.json")
    PAY = b"Date,Paid to,Amount\n2026-03-21,Lakeside Clinic,40.00\n"
    SAID = ("Not read in this import: a.csv, b.csv. Sanguity reads one kind of file at a time: add them again by "
            "themselves.")

    def files(self, *names):
        return {n: self.CCD if n.endswith(".xml") else LAB_CSV for n in names}

    def zip_of(self, entries):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for rel, data in entries.items():
                z.writestr(rel, data)
        return out.getvalue()

    def on_disk(self, files):
        tmp = tempfile.mkdtemp(dir=TMP)
        for rel, data in files.items():
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "wb") as f:
                f.write(data)
        return reg.files_in(tmp)

    def unread_of(self, files, importer=None):
        j = read(fresh(), files, importer)
        self.assertEqual(j["state"], "preview", j)
        return j.get("unread", [])

    def test_named_at_the_review_in_history_and_when_nothing_is_new(self):
        pid = fresh()
        files = self.files("summary.xml", "a.csv", "b.csv")
        j = read(pid, files)
        self.assertEqual((j["importer"], j["unread"]), ("ccda", ["a.csv", "b.csv"]))
        self.assertIn(self.SAID, j["check"])
        save(pid, j)
        e = history.entries(db, pid)[0]
        self.assertEqual((e["files"], e["file_count"], e["not_read"]), (["summary.xml"], 1, ["a.csv", "b.csv"]))

        again = read(pid, files)
        self.assertFalse(again["new"])
        self.assertIn(self.SAID, again["check"])
        jobs.confirm(db, pid, again["id"], ROBIN["id"])
        out = run(pid, again["id"])
        self.assertEqual(out["state"], "discarded")
        self.assertEqual(out["message"], f"{jobs.NOTHING_NEW} {self.SAID}")

    def test_named_when_nothing_can_be_imported(self):
        j = read(fresh(), {**EMPTY_EXPORT, "a.csv": LAB_CSV})
        self.assertEqual(j["state"], "discarded", j)
        self.assertEqual(j["message"], f"{jobs.NOTHING} Not read in this import: a.csv. Sanguity reads one kind of file "
                                       "at a time: add it again by itself.")

    def test_zips_are_named_by_their_own_names(self):   # 1
        epic = self.zip_of(self.EPIC)
        got = self.unread_of({"apple.zip": self.zip_of({"apple_health_export/export.xml": self.APPLE}),
                              "clinicA.zip": epic, "clinicB.zip": epic})
        self.assertEqual(got, ["clinicA.zip", "clinicB.zip"])
        backup = self.zip_of({"exp/" + n: b for n, b in EMPTY_EXPORT.items()})
        self.assertEqual(self.unread_of({"clinic.zip": epic, "backup.zip": backup}), ["backup.zip"])
        alone = read(fresh(), {"clinicB.zip": epic})
        self.assertEqual((alone["importer"], alone.get("unread")), ("epic-mychart", None))

    def test_a_carespace_export_without_a_ccd(self):   # 2
        care = self.zip_of(self.CARE)
        self.assertEqual(self.unread_of({"epic.zip": self.zip_of(self.EPIC), "care.zip": care}), ["care.zip"])
        self.assertEqual(self.unread_of({"one.zip": care, "two.zip": care}), ["two.zip"])

    def test_each_claims_file_is_named(self):   # 3
        got = self.unread_of({"summary.xml": self.CCD, "claims.json": self.CLAIMS, "claims (1).json": self.CLAIMS})
        self.assertEqual(got, ["claims (1).json", "claims.json"])

    def test_a_spreadsheet_the_payments_reader_reads_is_not_named(self):   # 4
        b = b"Date,Description,Amount,Unit\n2026-04-02,Example Pharmacy,12.00,1\n"
        j = read(fresh(), {"pay.csv": self.PAY, "b.csv": b})
        self.assertEqual((j["importer"], j.get("unread")), ("payments-csv", None), j)
        self.assertEqual(j["counts"]["payments"], 2, j["counts"])

    def test_past_the_cap_it_is_said(self):   # 5
        ccda = reg.get("ccda")
        many = self.on_disk({"summary.xml": self.CCD, **{f"l{i:03}.csv": LAB_CSV for i in range(400)}})
        names, unchecked = reg.unread(many, ccda)
        self.assertEqual((len(names), len(unchecked)), (300, 100))
        self.assertIn("l004.csv and 295 more, and other files that weren't checked.",
                      reg.unread_said([(x[0], x[2]) for x in names], True))
        texts = self.on_disk({"summary.xml": self.CCD, "labs.csv": LAB_CSV,
                              **{f"n{i:03}.txt": b"a note\n" for i in range(300)}})
        names, unchecked = reg.unread(texts, ccda)
        self.assertEqual(([x[0] for x in names], len(unchecked)), (["labs.csv"], 1))
        for prefix in ("", "Health/"):
            pdfs = self.on_disk({"summary.xml": self.CCD, **{f"{prefix}{i:02}.pdf": QUEST for i in range(9)}})
            names, unchecked = reg.unread(pdfs, ccda)
            self.assertEqual((len(names), len(unchecked)), (5, 4))
        self.assertEqual(reg.unread_said([], True), "Some files weren't checked, so some may not have been read. "
                         "Sanguity reads one kind of file at a time: add any you're missing again by themselves.")

    def test_pdfs_offered_as_documents_are_not_said_unchecked(self):   # 5: the loose ones have their own offer
        j = read(fresh(), {"summary.xml": self.CCD, **{f"{i:02}.pdf": LETTER for i in range(9)}})
        self.assertNotIn("unread", j)
        self.assertFalse(j.get("unchecked"), j)

    def test_a_dropped_folder(self):   # 6
        got = self.unread_of({"Health/export.xml": self.APPLE, "Health/labs.csv": LAB_CSV,
                              "Health/summary.xml": self.CCD})
        self.assertEqual(got, ["Health/labs.csv", "Health/summary.xml"])
        data = _bytes(FIXTURES, "sanguity", "export", "data.json")
        self.assertEqual(self.unread_of({"data.json": data, "labs.csv": LAB_CSV}), ["labs.csv"])
        for export in (self.EPIC, self.CARE):
            got = self.unread_of({**{"Health/" + n: b for n, b in export.items()}, "Health/labs.csv": LAB_CSV})
            self.assertEqual(got, ["Health/labs.csv"])

    def test_one_zip_is_quiet(self):   # 7
        for inside in ({"CCDA/summary.xml": self.CCD, "Tables/access_log.csv": LAB_CSV,
                        "Tables/CODES.tsv": b"Code\tMeaning\nA\tB\n"},
                       {"summary.xml": self.CCD, "records.json": b'{"resourceType":"Bundle","entry":[]}'}):
            self.assertEqual(self.unread_of({"export.zip": self.zip_of(inside)}), [])

    def test_a_payments_history_masks_what_was_not_read(self):   # 8
        pid = fresh()
        j = read(pid, {"pay.csv": self.PAY, "labs-1234567890123.csv": LAB_CSV})
        self.assertEqual(j["importer"], "payments-csv", j)
        done = save(pid, j)
        e = history.entries(db, pid)[0]
        self.assertEqual((e["files"], e["not_read"]), (["pay.csv"], ["labs-…0123.csv"]))
        self.assertEqual(done["unread"], ["labs-…0123.csv"])

    def test_the_export_card_says_it_for_its_own_format(self):   # 9
        page = " ".join(_bytes(ROOT, "www", "sharing.html").decode().split())
        self.assertIn('<p class="hint" id="exportNotByUpload">Settings (milestones and the like, and the emergency card), '
                      "watch and phone data and home readings come back only with the command in the zip's README.txt, "
                      "not by an upload.</p>", page)
        self.assertIn('$("#exportNotByUpload").hidden = fhir()', _bytes(ROOT, "www", "js", "sharing.js").decode())

    def test_a_failed_read_names_the_others(self):   # 10
        j = read(fresh(), {"summary.xml": self.CCD[:len(self.CCD) // 2], "labs.csv": LAB_CSV})
        self.assertEqual(j["state"], "failed", j)
        self.assertIn("Not read in this import: labs.csv.", j["message"])

    def test_fhir_files_and_zips_inside_zips(self):   # 11
        fhir = b'{"resourceType":"Bundle","type":"collection","entry":[]}'
        self.assertEqual(self.unread_of({"summary.xml": self.CCD, "obs.fhir": fhir}), ["obs.fhir"])
        inner = self.zip_of({"labs.csv": LAB_CSV})
        self.assertEqual(self.unread_of({"all.zip": self.zip_of({"summary.xml": self.CCD, "labs.zip": inner})}),
                         ["labs.zip"])
        self.assertEqual(self.unread_of({"summary.xml": self.CCD, "wrap.zip": self.zip_of({"labs.zip": inner})}),
                         ["labs.zip"])

    def test_pdfs_are_not_extracted_again(self):   # 12
        mod = reg.get("pdf-labs")
        files = self.on_disk({f"r/{i:02}.pdf": QUEST for i in range(40)})
        with mock.patch.object(mod, "_pages", side_effect=AssertionError("extracted")):
            self.assertEqual(reg.unread(files, mod), ([], []))

    def folder(self, at, files):
        return {f"{at}/{n}": b for n, b in files.items()}

    def test_dropped_export_folders_are_named_each_by_its_own_folder(self):
        clinics = {**self.folder("clinicA", self.EPIC), **self.folder("clinicB", self.EPIC)}
        apple = self.zip_of({"apple_health_export/export.xml": self.APPLE})
        self.assertEqual(self.unread_of({"apple.zip": apple, **clinics}), ["clinicA", "clinicB"])
        got = self.unread_of({"Records/export.xml": self.APPLE, **self.folder("Records", clinics)})
        self.assertEqual(got, ["Records/clinicA", "Records/clinicB"])
        self.assertEqual(self.unread_of(self.folder("Epic", self.EPIC)), [])
        self.assertEqual(self.unread_of({"apple.zip": apple, **self.folder("Epic", self.EPIC)}), ["Epic"])

    def test_a_zip_in_a_dropped_folder_is_named_as_the_zip(self):
        got = self.unread_of({"My records/export.xml": self.APPLE, "My records/clinic.zip": self.zip_of(self.EPIC)})
        self.assertEqual(got, ["My records/clinic.zip"])

    def test_a_file_or_export_deep_in_a_dropped_folder(self):
        got = self.unread_of({"My records/summary.xml": self.CCD, "My records/UHC/claims.json": self.CLAIMS,
                              **self.folder("My records/Sanguity export", EMPTY_EXPORT)})
        self.assertEqual(got, ["My records/Sanguity export", "My records/UHC/claims.json"])

    def test_a_spreadsheet_the_reader_could_not_take_is_said_once_and_not_as_read(self):
        pid = fresh()
        files = {"labs.csv": LAB_CSV, "b.csv": b"When,Who,How much\n2026-01-02,Example Clinic,4\n"}
        j = read(pid, files)
        self.assertEqual((j["importer"], j.get("unread")), ("csv", ["b.csv"]), j)
        self.assertEqual([w for w in j["warnings"] if "b.csv" in w], j["check"])
        self.assertEqual(len(j["check"]), 1, j["check"])
        self.assertIn("or upload it on its own to choose its columns by hand", j["check"][0])
        save(pid, j)
        e = history.entries(db, pid)[0]
        self.assertEqual((e["files"], e["not_read"]), (["labs.csv"], ["b.csv"]))
        self.assertEqual(read(pid, files)["unread"], ["b.csv"])

    def test_pdfs_past_those_looked_at_are_said_unchecked(self):
        pdfs = {"a1.pdf": LETTER, "a2.pdf": LETTER, "a3.pdf": LETTER, "z.pdf": QUEST}
        j = read(fresh(), {"s.xml": self.CCD, "labs.zip": self.zip_of(pdfs)})
        self.assertTrue(j.get("unchecked"), j)
        self.assertIn("weren't checked", j["check"][-1])

    def test_a_zip_inside_a_zip_is_said_without_a_promise(self):
        inner = self.zip_of({"scan.dcm": b"x"})
        j = read(fresh(), {"all.zip": self.zip_of({"summary.xml": self.CCD, "images.zip": inner})})
        self.assertEqual(j["check"][-1:], ["images.zip is a zip inside a zip, so it wasn't opened: add it by itself "
                                           "if it holds records."], j["warnings"])
        j = read(fresh(), {"export.zip": self.zip_of({"apple_health_export/export.xml": self.APPLE,
                                                      "apple_health_export/images.zip": inner})})
        self.assertNotIn("unread", j)

    def test_ordinary_folders_are_not_said_unchecked(self):
        other = {f"Health/{i:03}{ext}": b"x" for i in range(100) for ext in (".jpg", ".mov", ".docx", ".xsl")}
        j = read(fresh(), {"Health/summary.xml": self.CCD, **other})
        self.assertEqual((j.get("unread"), j.get("unchecked")), (None, None), j)

    def test_history_masks_long_numbers_of_what_was_not_read(self):
        pid = fresh()
        j = read(pid, {"summary.xml": self.CCD, "labs-1234567890123.csv": LAB_CSV})
        save(pid, j)
        self.assertEqual(history.entries(db, pid)[0]["not_read"], ["labs-…0123.csv"])

    def test_an_upload_made_before_zips_were_noted(self):
        pid = fresh()
        up = send(pid, {"one.zip": self.zip_of({"summary.xml": self.CCD}), "two.zip": self.zip_of({"a.csv": LAB_CSV})})
        r = db.execute("SELECT manifest FROM uploads WHERE id=?", (up,)).fetchone()
        entries = [{k: v for k, v in e.items() if k != "z"} for e in json.loads(crypto.dec(r[0]))]
        db.execute("UPDATE uploads SET manifest=? WHERE id=?", (crypto.enc(json.dumps(entries)), up))
        self.assertEqual(run(pid, submit(pid, up))["unread"], ["two/a.csv"])

    CLAIMS_CSV = (b"Date of Service,Provider,Billed,Plan Paid,You Owe\n2026-03-02,Lakeside Clinic,120.00,80.00,40.00\n")
    SHORT = b"Date of Service,Billed,Plan Paid\n2026-03-02,120.00,80.00\n"   # a claims spreadsheet, two columns missing
    OTHER = b"When,Who,How much\n2026-01-02,Example Clinic,4\n"   # read by matching its columns
    LACKS = "b.csv has no column for the provider and what you owe."

    def test_a_claims_spreadsheet_that_lacks_a_column_fails_with_its_reason_alone(self):
        for files in ({"b.csv": self.SHORT}, {"b.zip": self.zip_of({"b.csv": self.SHORT})}):
            j = read(fresh(), files)
            self.assertEqual((j["state"], j["importer"]), ("failed", "claims-csv"), j)
            self.assertTrue(j["message"].startswith(self.LACKS), j["message"])
            self.assertTrue(j["message"].endswith("Columns found: Date of Service, Billed, Plan Paid. Nothing was saved."),
                            j["message"])
        j = read(fresh(), {"b.csv": self.SHORT, "c.csv": self.SHORT})   # the reason names both
        self.assertNotIn("Not read", j["message"])

    def test_a_claims_spreadsheet_that_lacks_a_column_beside_one_that_is_read(self):
        missing = "Not read in this import: b.csv. Something about it, such as a missing column, keeps Sanguity from reading it."
        for good, importer in ((self.CLAIMS_CSV, "claims-csv"), (self.PAY, "payments-csv"), (LAB_CSV, "csv")):
            pid = fresh()
            files = {"good.csv": good, "b.csv": self.SHORT}
            j = read(pid, files)
            self.assertEqual((j["importer"], j.get("unread")), (importer, ["b.csv"]), j)
            self.assertEqual(len(j["check"]), 1, j["check"])   # said once, in the open, with the reason
            if importer == "csv":   # its note would offer to match the columns, which this file isn't given
                self.assertEqual(j["check"], [missing])
                self.assertFalse([w for w in j["warnings"] if w.startswith("Not read: ")], j["warnings"])
            else:
                self.assertTrue(j["check"][0].startswith("Not read: b.csv has no column for"), j["check"])
                self.assertIn("Columns found: Date of Service, Billed, Plan Paid.", j["check"][0])
            save(pid, j)
            self.assertEqual(history.entries(db, pid)[0]["not_read"], ["b.csv"])
            again = read(pid, files)   # where the review's notes aren't shown, it's named all the same
            jobs.confirm(db, pid, again["id"], ROBIN["id"])
            self.assertTrue(run(pid, again["id"])["message"].endswith(missing))

    def test_no_advice_that_cant_work(self):
        j = read(fresh(), {"summary.xml": self.CCD, "b.csv": self.SHORT})
        self.assertEqual(j["unread"], ["b.csv"])
        self.assertEqual(j["check"][-1], "Not read in this import: b.csv. Something about it, such as a missing column, "
                                         "keeps Sanguity from reading it.")
        j = read(fresh(), {"summary.xml": self.CCD, "a.csv": LAB_CSV, "b.csv": self.SHORT, "c.csv": self.SHORT})
        self.assertEqual(j["check"][-1], "Not read in this import: a.csv. Sanguity reads one kind of file at a time: add it "
                         "again by itself. Also not read: b.csv, c.csv. Something about them, such as a missing "
                         "column, keeps Sanguity from reading them.")

    def test_a_note_that_says_which_columns_to_name_is_kept(self):
        for good, words in ((self.PAY, "Name the columns Date, Paid to and Amount"), (self.CLAIMS_CSV, "Name the columns with")):
            j = read(fresh(), {"good.csv": good, "b.csv": self.OTHER})
            self.assertEqual(j["check"], ["Not read in this import: b.csv. Sanguity reads one kind of file at a time: add it "
                                          "again by itself."])   # one way to go in the open, the columns to name in the notes
            self.assertEqual(len([w for w in j["warnings"] if w.startswith("Not read: b.csv ") and words in w]), 1, j["warnings"])
        j = read(fresh(), {"good.csv": self.CLAIMS_CSV, "labs.csv": LAB_CSV})   # read alone as it is: nothing to name
        self.assertFalse([w for w in j["warnings"] if w.startswith("Not read: ")], j["warnings"])

    def test_many_spreadsheets_not_read_are_a_few_open_lines(self):
        for good, bad, end in ((LAB_CSV, self.OTHER, "add them again by themselves."),
                               (self.CLAIMS_CSV, self.SHORT, "keeps Sanguity from reading them.")):
            j = read(fresh(), {"good.csv": good, **{f"n{i:02}.csv": bad for i in range(30)}})
            self.assertEqual(j["unread"], [f"n{i:02}.csv" for i in range(30)])
            self.assertEqual(len(j["check"]), 6, j["check"])
            self.assertTrue(j["check"][0].startswith("Not read: n00.csv has no column for"), j["check"][0])
            self.assertTrue(j["check"][5].startswith("Not read in this import: n05.csv, n06.csv, n07.csv, n08.csv, n09.csv "
                                                     "and 20 more. "), j["check"][5])
            self.assertTrue(j["check"][5].endswith(end), j["check"][5])
            self.assertEqual(len([w for w in j["warnings"] if w.startswith("Not read: n")]), 30)   # the rest in the notes

    def test_a_spreadsheet_left_out_for_what_it_holds_is_not_read(self):
        big = b"9" * 140_000   # more than the csv module reads of one cell
        for good, head, importer in ((LAB_CSV, b"Date,Test,Result\n2026-01-02,Glucose,", "csv"),
                                     (self.CLAIMS_CSV, b"Date,Provider,Billed,Plan Paid,You Owe\n2026-01-02,A,1,1,", "claims-csv"),
                                     (self.PAY, b"Date,Paid to,Amount\n2026-01-02,A,", "payments-csv")):
            pid = fresh()
            files = {"good.csv": good, "b.csv": head + big + b"\n"}
            j = read(pid, files)
            self.assertEqual((j["importer"], j.get("unread")), (importer, ["b.csv"]), j["warnings"])
            self.assertEqual(len(j["check"]), 1, j["check"])   # the note says why; no advice, as alone it's refused too
            self.assertTrue(j["check"][0].startswith("Not read: b.csv couldn't be read as a spreadsheet"), j["check"])
            save(pid, j)
            e = history.entries(db, pid)[0]
            self.assertEqual((e["files"], e["not_read"]), (["good.csv"], ["b.csv"]))

    def test_the_only_zip_in_a_dropped_folder_is_the_upload(self):
        inside = self.zip_of({**self.EPIC, "Tables/labs.csv": LAB_CSV})
        for files in ({"Folder/v.zip": inside}, {"Folder/v.zip": inside, "Folder/.DS_Store": b"x"}):
            j = read(fresh(), files)
            self.assertEqual((j["importer"], j.get("unread")), ("epic-mychart", None), j["warnings"])

    def test_an_apple_folder_in_another_language(self):
        def named(at):
            return {f"{at}/exportar.xml": self.APPLE, f"{at}/exportar_cda.xml": self.CCD,
                    f"{at}/electrocardiograms/ecg_2026-01-01.csv": LAB_CSV}
        self.assertEqual(self.unread_of(named("ahe")), [])
        self.assertEqual(self.unread_of({**named("ahe"), "labs.csv": LAB_CSV}), ["labs.csv"])
        self.assertEqual(self.unread_of({**named("ahe"), **named("older")}), ["older"])
        # another export file in the same folder is a thing of its own
        got = self.unread_of({"Health/export.xml": self.APPLE, "Health/export 2.xml": self.APPLE})
        self.assertEqual(got, ["Health/export 2.xml"])

    def test_a_note_is_told_from_one_of_a_file_whose_name_starts_the_same(self):
        got = read(fresh(), {"good.csv": self.CLAIMS_CSV, "labs.csv": LAB_CSV, "labs.csv copy.csv": self.SHORT})
        self.assertEqual(got["unread"], ["labs.csv", "labs.csv copy.csv"])
        self.assertTrue(got["check"][0].startswith("Not read: labs.csv copy.csv has no column for the provider"), got["check"])
        self.assertTrue(got["check"][1].startswith("Not read in this import: labs.csv. "), got["check"])

    def test_a_spreadsheet_that_isnt_text_beside_a_good_one(self):
        bad = b"\xff\xfeabc,def\n1\x00\xd8"   # a UTF-16 mark before what isn't UTF-16
        for good, importer in ((self.CLAIMS_CSV, "claims-csv"), (LAB_CSV, "csv"), (self.PAY, "payments-csv")):
            self.assertEqual(self.unread_of({"good.csv": good, "bad.csv": bad}, importer), [])

    def test_what_an_export_upload_leaves_behind_is_shown_open(self):
        d = json.loads(EMPTY_EXPORT["data.json"])
        d["events"] = json.loads(_bytes(FIXTURES, "sanguity", "export", "data.json"))["events"]
        d["details"] = {}
        j = read(fresh(), {**EMPTY_EXPORT, "data.json": json.dumps(d).encode(), "watch/daily.json": b"{}",
                           "settings.json": b'{"milestones": []}'})
        self.assertEqual(j["importer"], "sanguity", j)
        self.assertTrue([w for w in j["check"] if "aren't added by an upload" in w], j)

    def test_one_vendors_export_is_quiet(self):
        xml = {"apple_health_export/export.xml": self.APPLE, "apple_health_export/export_cda.xml": self.CCD,
               "apple_health_export/electrocardiograms/ecg_2026-01-01.csv": LAB_CSV}
        for files in ({"export.zip": self.zip_of(xml)},
                      {"export.zip": self.zip_of({**EMPTY_EXPORT, "uploads/1/a.csv": LAB_CSV})},
                      {"summary.zip": self.zip_of({"IHE_XDM/S/DOC0001.XML": self.CCD, "README.TXT": b"Read me first.\n",
                                                   "IHE_XDM/S/CDA.xsl": b"<xsl/>"})}):
            j = read(fresh(), files)
            self.assertNotIn("unread", j)
            self.assertFalse([w for w in j["warnings"] if w.startswith("Not read in this import")], j)

if __name__ == "__main__":
    unittest.main()
