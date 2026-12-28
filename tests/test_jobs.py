#!/usr/bin/env python3
"""Background imports (server/jobs.py, server/routes_jobs.py): an upload imported through the registry, the message
when nothing recognises it, nothing left behind by a failed import, roles, jobs a stop interrupted, the API staying
responsive while a slow importer runs, and documents from an upload opening through the document route.

Uploads go through server/uploads.py (#19), as the import page's do. Fictional data only.

  python3 tests/test_jobs.py
"""
import contextlib, csv, io, json, os, shutil, sys, tempfile, threading, time, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-jobs-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from server import crypto, profiles as prof   # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "importers", "sanguity", "export")


from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, backup_jobs, db as dbm, importers as reg, jobs, look, main, records, settings, uploads, watch_store   # noqa: E402
from server.importers import _payments, csv_labs   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
logging.getLogger("sanguity.jobs").setLevel(logging.CRITICAL)   # failures are expected here; their tracebacks are noise
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}


# ---------------------------------------------------------------- stand-in importers, alongside the real ones
# in job_fakes.py, which the child process an upload is read in imports too (sandbox.PRELOAD)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import job_fakes   # noqa: E402
from job_fakes import GATE   # noqa: E402
from server import sandbox   # noqa: E402


def client():
    return TestClient(main.app, base_url="http://testserver")


def count(pid):
    db = dbm.connect()
    try:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0]
                for t in ("imports", "events", "series", "results", "documents")}
    finally:
        db.close()


class Jobs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patch = mock.patch.object(reg, "importers", job_fakes.importers)
        cls.patch.start()
        cls.preload = mock.patch.object(sandbox, "PRELOAD", [(os.path.dirname(os.path.abspath(__file__)), "job_fakes")])
        cls.preload.start()
        cls.ctx = client().__enter__()   # lifespan: database, key, the worker
        db = dbm.connect()
        uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=uids["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uids["kim"], cls.pid))
        cls.other = prof.create_profile(db, "Lee (fictional)", owner_id=uids["lee"])
        db.close()
        cls.robin, cls.kim, cls.lee = cls.login("robin"), cls.login("kim"), cls.login("lee")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        cls.patch.stop()
        cls.preload.stop()
        GATE.set()

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def upload(self, files, pid=None, finish=True):
        db = dbm.connect()
        try:
            pid = pid or self.pid
            up = uploads.create(db, pid, None)
            for rel, data in files.items():
                uploads.add_file(db, pid, up, rel, io.BytesIO(data if isinstance(data, bytes) else data.encode()))
            if finish:
                uploads.finish(db, pid, up)
            return up
        finally:
            db.close()

    def fixture_upload(self):
        files = {}
        for d, _, names in os.walk(FIXTURE):
            for n in names:
                p = os.path.join(d, n)
                with open(p, "rb") as f:
                    files[os.path.relpath(p, FIXTURE).replace(os.sep, "/")] = f.read()
        return self.upload(files)

    def start(self, up, c=None, body=None, pid=None):
        r = (c or self.robin).post(f"/api/profiles/{pid or self.pid}/uploads/{up}/import", json=body, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        return r.json()["id"]

    def wait(self, jid, timeout=20, confirm=True):
        """The job once it's done, failed or cancelled; a preview is confirmed (saved) on the way, unless confirm is False."""
        end = time.time() + timeout
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
            if j["state"] == "preview" and confirm:
                r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/confirm", headers=H)
                self.assertEqual(r.status_code, 202, r.text)
                continue
            if j["state"] in ("done", "failed", "discarded") or (j["state"] == "preview" and not confirm):
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} didn't finish: {j}")

    # ---------------------------------------------------------------- the tests

    def test_apple_health_upload_goes_to_the_watch_summary(self):   # wearable data isn't stored as records
        path = os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml")
        with open(path, "rb") as f:
            up = self.upload({"apple_health_export/export.xml": f.read()})
        j = self.wait(self.start(up))
        self.assertEqual((j["state"], j["importer"]), ("done", "apple-health"), j)
        self.assertGreater(j["counts"]["watch_days"], 0)
        self.assertGreater(j["counts"]["workouts"], 0)
        w = self.robin.get(f"/api/profiles/{self.pid}/watch")
        self.assertEqual(w.status_code, 200)
        self.assertTrue({m["key"] for m in w.json()["metrics"]} >= {"steps"})
        self.assertNotIn("watch", self.robin.get(f"/api/profiles/{self.pid}/data").json())   # not copied into the records
        self.assertEqual(self.kim.post(f"/api/profiles/{self.pid}/uploads/{up}/import", headers=H).status_code, 403)

    def test_readings_are_not_days_of_activity(self):   # #534
        """A wearable's days of activity data are its activity metrics' days: home readings' daily summaries (blood
        pressure, body temperature, glucose) are counted as readings, once."""
        w = {"metrics": [{"key": k, "pts": [["2026-11-09", 1]]} for k in ("bp_sys", "bp_n", "body_temp", "glucose_meter")]
             + [{"key": "steps", "pts": [["2026-11-10", 5000], ["2026-11-11", 6000]]}],
             "bp_readings": [["2026-11-09T14:00:00+00:00", 118, 76, None, "Cuff", "Apple Health"]],
             "temp_readings": [["2026-11-09T12:05:00+00:00", 36.8, None, "Apple Health"]]}
        self.assertEqual(jobs._watch_counts(w), {"watch_days": 2, "workouts": 0, "bp_readings": 1, "temp_readings": 1, "glucose_readings": 1})
        self.assertEqual(jobs._watch_counts({**w, "metrics": w["metrics"][:3]})["watch_days"], 0)

    def test_a_text_result_is_a_result(self):   # #1103
        """A lab's text results ("Negative") count as results beside its numbers: a test holding only text was "5 lab
        results in 6 tests"."""
        data = {"events": [], "labs": [{"name": "A", "pts": [["2026-11-09", 1], ["2026-11-10", 2]], "txt": []},
                                       {"name": "B", "pts": [], "txt": [["2026-11-09", "Negative"]]}]}
        self.assertEqual({k: jobs.summarise(data)["counts"][k] for k in ("series", "results")}, {"series": 2, "results": 3})

    def test_the_review_questions_a_result_after_today_and_a_value_not_a_number(self):   # #1356, C-F10
        """A spreadsheet's result dated after today and a value that isn't a number went into the review with no word
        ("Latest Mar 1, 2027", "Sodium, Blood abc"): the review says both, and saves nothing until it's confirmed."""
        from datetime import date, timedelta
        ahead = (date.today() + timedelta(days=400)).isoformat()
        csv = ("Date,Test,Value,Unit,Range\n"
               f"{ahead},Potassium,4.1,mmol/L,3.5-5.1\n"
               f"{ahead},\"Sodium, Blood\",abc,mmol/L,135-145\n"
               "2026-01-05,Potassium,4.0,mmol/L,3.5-5.1\n")
        before = count(self.pid)
        j = self.wait(self.start(self.upload({"labs.csv": csv})), confirm=False)
        self.assertEqual((j["state"], j["importer"]), ("preview", "csv"), j)
        self.assertIn(f"2 lab results are dated after today ({ahead}). If those dates are a typo, cancel and correct the "
                      f"file: saved, they would be shown as dated ahead of today.", j["warnings"])
        self.assertIn("1 value isn't a number, so it was kept as a text result, not charted: labs.csv line 3 ('abc').",
                      j["warnings"])
        self.assertEqual(count(self.pid), before)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{j['id']}/discard", headers=H).status_code, 200)
        today = reg.ahead_of_today({"labs": [{"pts": [["2026-03-01T12:00:00", 1]], "txt": []}]}, date(2026, 2, 28))
        self.assertEqual(today, [])   # a day's slack for a time zone ahead
        self.assertEqual(len(reg.ahead_of_today({"labs": [{"pts": [], "txt": [["2026-03-02T12:00:00", "x"]]}]}, date(2026, 2, 28))), 1)

    def test_imports_through_the_registry(self):
        before = count(self.pid)
        jid = self.start(self.fixture_upload())
        j = self.wait(jid)
        self.assertEqual(j["state"], "done", j)
        self.assertEqual((j["importer"], j["label"]), ("sanguity", reg.get("sanguity").LABEL))
        self.assertIsNone(j["message"])
        self.assertEqual(j["counts"]["documents"], 1)   # the fixture links two; scan.png isn't in it (a warning says so)
        self.assertTrue(any("not in the upload" in w for w in j["warnings"]), j["warnings"])
        self.assertGreater(j["counts"]["events"], 0)
        self.assertGreater(j["counts"]["results"], 0)
        self.assertRegex(j["range"]["from"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertLessEqual(j["range"]["from"], j["range"]["to"])
        after = count(self.pid)
        self.assertEqual(after["imports"], before["imports"] + 1)
        self.assertEqual(after["documents"], before["documents"] + 1)

        data = self.robin.get(f"/api/profiles/{self.pid}/data").json()
        with open(os.path.join(FIXTURE, "data.json"), encoding="utf-8") as f:
            titles = {e["title"] for e in json.load(f)["events"]}
        self.assertTrue(titles <= {e["title"] for e in data["events"]})

        db = dbm.connect()
        try:
            r = db.execute("SELECT origin, format FROM imports WHERE id=?", (j["import_id"],)).fetchone()
            self.assertEqual(tuple(r), ("upload", "sanguity"))
            # logged, with the importer and counts
            a = [x for x in activity.for_profile(db, self.pid, action="import")
                 if x["detail"].get("job") == jid]
            self.assertEqual(len(a), 1)
            self.assertEqual(a[0]["actor"], "robin")
            self.assertEqual(a[0]["detail"]["importer"], "sanguity")
            self.assertEqual(a[0]["detail"]["counts"], j["counts"])
        finally:
            db.close()

        # listed, newest first
        listed = self.robin.get(f"/api/profiles/{self.pid}/jobs").json()
        self.assertIn(jid, [x["id"] for x in listed])
        # the same upload isn't imported twice
        r = self.robin.post(f"/api/profiles/{self.pid}/uploads/{j['upload_id']}/import", headers=H)
        self.assertEqual(r.status_code, 409)

    def test_lab_report_pdf_upload(self):   # a PDF on its own reaches the PDF lab importer (#95)
        base = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs")
        with open(os.path.join(base, "quest", "quest-report.pdf"), "rb") as f:
            up = self.upload({"Quest results.pdf": f.read()})
        before = count(self.pid)
        j = self.wait(self.start(up))
        self.assertEqual((j["state"], j["importer"], j["warnings"]), ("done", "pdf-labs", []), j)
        after = count(self.pid)
        self.assertEqual(after["results"] - before["results"], 26)   # 27 results; the text one is kept with its series
        self.assertEqual(after["documents"] - before["documents"], 1)   # the report itself opens beside its results
        with open(os.path.join(base, "unrecognised.pdf"), "rb") as f:
            j = self.wait(self.start(self.upload({"letter.pdf": f.read()})))
        self.assertEqual((j["state"], j["importer"]), ("failed", "pdf-labs"), j)
        self.assertIn("letter.pdf isn't a lab report layout Sanguity knows", j["message"])
        self.assertEqual(count(self.pid), after)

    def test_uploads_add_to_the_records(self):
        first = self.wait(self.start(self.upload({"withdoc.txt": "x", "notes/visit.txt": "Fictional note."})))
        n = len(self.robin.get(f"/api/profiles/{self.pid}/data").json()["events"])
        second = self.wait(self.start(self.upload({"withdoc.txt": "x", "notes/visit.txt": "Another fictional note."})))
        self.assertEqual((first["state"], second["state"]), ("done", "done"))
        self.assertEqual(len(self.robin.get(f"/api/profiles/{self.pid}/data").json()["events"]), n + 1)

    def test_documents_open_through_the_document_route(self):
        up = self.upload({"withdoc.txt": "x", "notes/visit.txt": "A fictional visit note."})
        j = self.wait(self.start(up))
        self.assertEqual(j["state"], "done", j)
        self.assertEqual(j["warnings"], ["one warning"])
        db = dbm.connect()
        try:
            rows = db.execute("SELECT id, path FROM documents WHERE import_id=?", (j["import_id"],)).fetchall()
            event = db.execute("SELECT detail FROM events WHERE import_id=?", (j["import_id"],)).fetchone()
        finally:
            db.close()
        db = dbm.connect()
        try:
            sealed = [os.path.realpath(p) for i, rel, p in uploads.stored_files(db, self.pid) if i == up and rel == "notes/visit.txt"]
        finally:
            db.close()
        self.assertEqual([crypto.dec(r["path"]) for r in rows], sealed)   # the stored copy, not the temporary one
        self.assertEqual(len(sealed), 1)
        sealed = sealed[0]
        self.assertTrue(crypto.file_is_encrypted(sealed))
        url = json.loads(crypto.dec(event["detail"]))["url"]
        self.assertEqual(url, f"api/profiles/{self.pid}/documents/{rows[0]['id']}")
        r = self.robin.get("/" + url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "text/plain; charset=utf-8")
        self.assertEqual(r.content, b"A fictional visit note.")
        self.assertIn("script-src 'none'", r.headers["content-security-policy"])
        self.assertEqual(self.kim.get("/" + url).status_code, 200)   # viewers read the records, documents included
        self.assertEqual(self.lee.get("/" + url).status_code, 404)
        # an upload that isn't finished, or was discarded since, fails with uploads.py's own message
        j = self.wait(self.start(self.upload({"withdoc.txt": "x"}, finish=False)))
        self.assertEqual((j["state"], j["message"]), ("failed", "This upload isn't finished. Nothing was saved."))
        gone = self.upload({"withdoc.txt": "x"})
        db = dbm.connect()
        uploads.discard(db, self.pid, gone)
        db.close()
        self.assertEqual(self.wait(self.start(gone))["message"], "This upload was discarded. Nothing was saved.")

    def test_unrecognised_upload(self):
        before = count(self.pid)
        up = self.upload({"holiday.jpg": b"\xff\xd8not records"})
        j = self.wait(self.start(up))
        self.assertEqual(j["state"], "failed")
        for _ in range(100):   # (removed just after the job says it failed: its files go once that's saved)
            if not os.path.exists(uploads.folder(self.pid, up)):
                break
            time.sleep(.05)
        self.assertFalse(os.path.exists(uploads.folder(self.pid, up)), "its upload is removed (#547)")
        self.assertIn("didn't recognise these files", j["message"])
        self.assertIn("C-CDA" if reg.get("ccda") else reg.get("sanguity").LABEL, j["message"])
        self.assertIn("https://github.com/sanguity/sanguity/issues/new?template=portal-export.yml", j["message"])
        self.assertIn("anonymised sample", j["message"])
        self.assertIsNone(j["importer"])
        self.assertEqual(count(self.pid), before)

    def test_a_spreadsheet_nothing_reads_says_what_it_lacks(self):   # #1383
        before = count(self.pid)
        for rel, head, body, lacks in (
                ("lab 1383.csv", "Date,Lab test", "2025-03-14,Hemoglobin (fictional)", "the result value"),   # two cols
                ("drawn 1383.csv", "Drawn on,Lab test", "2025-03-14,Hemoglobin (fictional)", "the date or the result value"),
                ("one 1383.csv", "Notes", "2025-03-14", "the date, the test name or the result value"),   # one column
                ("empty 1383.csv", "Drawn on,Lab test,Number,Unit", "", "the date or the result value")):   # no data rows
            csv_text = head + ("\n" + body + "\n" if body else "\n")
            j = self.wait(self.start(self.upload({rel: csv_text})))
            self.assertEqual((j["state"], j["importer"]), ("failed", "csv"), rel)
            self.assertEqual(j["message"], f"{rel} has no column for {lacks}, so it can't be read as a lab spreadsheet. "
                                           f"Columns found: {', '.join(head.split(','))}. {csv_labs.NEEDS} Nothing was saved.")
            self.assertNotIn("didn't recognise", j["message"])
        self.assertEqual(count(self.pid), before)
        j = self.wait(self.start(self.upload({"lab 1383.csv": "Date,Lab test,Number,Unit\n2025-03-14,A,1,g/dL\n",
                                              "photo.jpg": b"\xff\xd8not records"})))   # not spreadsheets alone
        self.assertEqual((j["state"], j["importer"], j["message"]), ("failed", None, jobs.no_match_message() + " Nothing was saved."))

    def test_the_page_names_the_same_issue_form(self):   # #1383: Still stuck?'s link under a refused lab spreadsheet
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            self.assertIn(f'const ISSUES = "{jobs.ISSUES}";', f.read())

    def test_failures_leave_nothing_behind(self):
        cases = {"raises in parse": ({"boom.txt": "x"}, None),
                 "check() refuses it": ({"badshape.txt": "x"}, None),
                 "raises while saving": ({"withdoc.txt": "x", "notes/visit.txt": "Fictional."}, "save")}
        real_store = records.store
        for name, (files, when) in cases.items():
            with self.subTest(name):
                before = count(self.pid)
                up = self.upload(files)

                def store_then_fail(*a, **k):
                    real_store(*a, **k)   # rows and document rows written, then...
                    raise OSError("disk trouble, made up for the test")

                with mock.patch.object(records, "store", store_then_fail) if when == "save" else contextlib.nullcontext():
                    j = self.wait(self.start(up))
                self.assertEqual(j["state"], "failed")
                self.assertIn("Nothing was saved", j["message"])
                self.assertNotIn("Traceback", j["message"])
                self.assertNotIn("disk trouble", j["message"])
                self.assertNotIn("an importer bug", j["message"])
                self.assertEqual(count(self.pid), before)
                if name == "check() refuses it":
                    self.assertIn("can't load", j["message"])
                if when == "save":
                    self.assertIn("couldn't be saved", j["message"])
                # its upload goes with it (#547): nothing would show it, nor start it again. The job is marked failed
                # before its upload is discarded (jobs.run), so wait() can see "failed" first: wait for that too
                self.upload_gone(up)
                self.assertFalse(os.path.exists(uploads.folder(self.pid, up)))
                self.assertEqual(self.upload_state(up), "discarded")

    def test_a_number_no_browser_can_read_is_refused(self):   # #1218
        """An importer's records holding Infinity or NaN were sealed into the preview and saved as they were, and the
        profile's records then held bare Infinity, which the page can't parse. Such an upload is refused with words:
        by importers.check where it reads them, and by the sealing of the preview for records that came by a path
        that doesn't check them (here, the fake importer's records handed over unchecked)."""
        before = count(self.pid)
        fake = next(m for m in job_fakes.FAKES if m.NAME == "nonfinite")

        def unchecked(_fn, _name, files, *a, found=None, **k):
            found(fake.NAME)
            return {"importer": fake.NAME, "tied": [], "problems": [], "cycle": False, "signs": None,
                    "data": fake.parse(files)["data"], "warnings": []}

        with mock.patch.object(reg, "in_child", unchecked):
            j = self.wait(self.start(self.upload({"nonfinite.txt": "x"})))
        self.assertEqual(j["state"], "failed")
        self.assertEqual(j["message"], "These files hold a number too large to keep or not a number at all (such as "
                                       "Infinity or NaN), so they weren't read. Nothing was saved.")
        self.assertEqual(count(self.pid), before)

    def until(self, jid, states, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
            if j["state"] in states:
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} never reached {states}: {j}")

    def upload_gone(self, up, timeout=10):
        """Until the upload is discarded and its folder removed (uploads.discard: the row, then the files), or timeout."""
        end = time.time() + timeout
        while time.time() < end and (self.upload_state(up) != "discarded" or os.path.exists(uploads.folder(self.pid, up))):
            time.sleep(0.05)

    def upload_state(self, up):
        db = dbm.connect()
        try:
            return db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0]
        finally:
            db.close()

    def test_a_save_keeping_nothing_removes_its_upload(self):   # #547
        """The same file in two reviews, one added, then the other: all of it is here by now, so there's no import, and
        nothing to undo or remove its upload by. It's cancelled, saying so, with its upload, unless another job uses
        it; and an upload no job holds any more goes at the next start (uploads.cleanup)."""
        files = {"withdoc.txt": "x", "notes/visit.txt": "Seen twice."}
        first, second, third = self.upload(files), self.upload(files), self.upload(files)
        a, b, c = self.start(first), self.start(second), self.start(third)
        for jid in (a, b, c):
            self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
        self.assertEqual(self.wait(a)["state"], "done")
        before = count(self.pid)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{b}/confirm", headers=H).status_code, 202)
        j = self.until(b, ("done", "failed", "discarded"))
        self.assertEqual((j["state"], j["import_id"], j["message"]), ("discarded", None, jobs.NOTHING_NEW), j)
        self.assertEqual(j["message"], "Nothing new to add, so the upload was removed.")
        self.assertEqual(count(self.pid), before)
        self.assertEqual(self.upload_state(second), "discarded")
        self.assertFalse(os.path.exists(uploads.folder(self.pid, second)))
        self.assertTrue(os.path.isdir(uploads.folder(self.pid, first)))   # the import's raw files
        self.assertFalse(os.path.exists(jobs.preview_path(self.pid, b)))
        # one whose upload another job uses (waiting in review): kept, and said so
        db = dbm.connect()
        try:
            other = db.execute("INSERT INTO jobs(profile_id, upload_id, state, created) VALUES(?, ?, 'preview', ?)",
                               (self.pid, third, dbm.now())).lastrowid
        finally:
            db.close()
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{c}/confirm", headers=H).status_code, 202)
        j = self.until(c, ("done", "failed", "discarded"))
        self.assertEqual((j["state"], j["message"]), ("discarded", jobs.ALL_HERE), j)
        self.assertEqual(self.upload_state(third), "ready")
        # that job ended too, without an import: at the next start nothing holds the upload, and it goes
        db = dbm.connect()
        try:
            db.execute("UPDATE jobs SET state='failed' WHERE id=?", (other,))
            self.assertEqual(uploads.orphaned(db), [third])
            uploads.cleanup(db)
            self.assertEqual(uploads.orphaned(db), [])
        finally:
            db.close()
        self.assertEqual(self.upload_state(third), "discarded")
        self.assertFalse(os.path.exists(uploads.folder(self.pid, third)))
        self.assertTrue(os.path.isdir(uploads.folder(self.pid, first)))   # held by its import
        self.assertEqual(self.upload_state(first), "ready")

    def test_an_import_ended_without_saving_keeps_only_its_counts(self):   # #591
        """A review cancelled, or a save that failed, keeps only how many records it held: never the samples, lab
        names, possible matches or dates the review showed, for anyone who opens the job afterwards, nor sealed in its
        row; and one from before keeps only its counts once the app starts."""
        csv = ("Date,Test,Result,Units,Reference Range,Flag,Panel,LOINC\n"
               "2026-03-05,Fictional marker quant,40,copies/mL,<20,H,Fictional panel,\n")

        def sealed(jid):
            db = dbm.connect()
            try:
                s = db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()[0]
                return json.loads(crypto.dec(s)) if s else None
            finally:
                db.close()

        def nothing_shown(j):
            for k in ("samples", "labs", "lab_targets", "lab_names", "range", "duplicates", "skipped", "total", "new", "linked"):
                self.assertIsNone(j[k], k)
            self.assertEqual(j["possible"], [])
            self.assertNotIn("Fictional marker", json.dumps(j))

        jid = self.start(self.upload({"labs.csv": csv}))
        j = self.wait(jid, confirm=False)
        self.assertEqual(j["state"], "preview")
        self.assertIn("Fictional marker", json.dumps(j))   # the review shows it, while it waits
        counts = j["counts"]
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/discard", headers=H).status_code, 200)
        j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
        self.assertEqual((j["state"], j["counts"]), ("discarded", counts))
        nothing_shown(j)
        self.assertEqual(sealed(jid), {"counts": counts})
        listed = next(x for x in self.robin.get(f"/api/profiles/{self.pid}/jobs").json() if x["id"] == jid)
        nothing_shown(listed)
        # a save that failed (its preview gone): the same
        jid = self.start(self.upload({"labs.csv": csv.replace("40", "41")}))
        self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
        os.remove(jobs.preview_path(self.pid, jid))
        j = self.wait(jid)
        self.assertEqual(j["state"], "failed")
        nothing_shown(j)
        self.assertEqual(set(sealed(jid)), {"counts"})
        # one cancelled before this kept everything: not shown, and only its counts once the app starts (recover)
        db = dbm.connect()
        try:
            old = db.execute("INSERT INTO jobs(profile_id, upload_id, state, summary, created) VALUES(?, ?, 'discarded', ?, ?)",
                             (self.pid, j["upload_id"], crypto.enc(json.dumps({"counts": counts, "samples": [{"name": "Fictional marker"}],
                                                                                 "labs": [{"name": "Fictional marker quant"}]})),
                              dbm.now())).lastrowid
        finally:
            db.close()
        nothing_shown(self.robin.get(f"/api/profiles/{self.pid}/jobs/{old}").json())
        db = dbm.connect()
        try:
            jobs.recover(db)
        finally:
            db.close()
        self.assertEqual(sealed(old), {"counts": counts})

    def test_importer_override(self):
        up = self.upload({"holiday.jpg": b"\xff\xd8"})
        r = self.robin.post(f"/api/profiles/{self.pid}/uploads/{up}/import", json={"importer": "nope"}, headers=H)
        self.assertEqual(r.status_code, 400)
        j = self.wait(self.start(self.upload({"notes.txt": "x", "notes/visit.txt": "Read as asked."}), body={"importer": "withdoc"}))
        self.assertEqual((j["state"], j["importer"]), ("done", "withdoc"))

    def test_previews_left_open_are_listed(self):   # Sources' "Waiting for you" (#283)
        jid = self.start(self.upload({"withdoc.txt": "x", "notes/visit.txt": "y"}))
        self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
        done = self.wait(self.start(self.upload({"withdoc.txt": "x", "notes/other.txt": "z"})))["id"]
        db = dbm.connect()
        try:   # older than the 20 latest jobs: still listed by its state
            up = db.execute("SELECT upload_id FROM jobs WHERE id=?", (done,)).fetchone()[0]
            for _ in range(jobs.RECENT + 1):
                db.execute("INSERT INTO jobs(profile_id, upload_id, state, created) VALUES(?, ?, 'failed', 0)", (self.pid, up))
        finally:
            db.close()
        url = f"/api/profiles/{self.pid}/jobs"
        self.assertNotIn(jid, [j["id"] for j in self.robin.get(url).json()])
        waiting = self.robin.get(url, params={"state": "preview"}).json()
        self.assertIn(jid, [j["id"] for j in waiting])
        self.assertEqual({j["state"] for j in waiting}, {"preview"})
        self.assertEqual(self.robin.get(url, params={"state": "nope"}).status_code, 400)
        self.assertEqual(self.kim.get(url, params={"state": "preview"}).status_code, 403)   # owners' and editors', as the list is
        self.assertEqual(self.robin.post(f"{url}/{jid}/discard", headers=H).status_code, 200)
        self.assertNotIn(jid, [j["id"] for j in self.robin.get(url, params={"state": "preview"}).json()])

    def test_roles(self):
        up = self.upload({"withdoc.txt": "x", "notes/visit.txt": "Roles."})
        url = f"/api/profiles/{self.pid}/uploads/{up}/import"
        self.assertEqual(self.kim.post(url, headers=H).status_code, 403)      # a viewer can't start one
        self.assertEqual(self.lee.post(url, headers=H).status_code, 404)      # a stranger isn't told it exists
        self.assertEqual(self.robin.post(url).status_code, 403)               # the CSRF header, as for every change
        self.assertEqual(client().post(url, headers=H).status_code, 401)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/uploads/nope/import", headers=H).status_code, 404)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/uploads/9999/import", headers=H).status_code, 404)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/uploads/..%2f..%2fx/import", headers=H).status_code, 404)
        lee_up = self.upload({"withdoc.txt": "x"}, pid=self.other)   # another profile's upload, by its id
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/uploads/{lee_up}/import", headers=H).status_code, 404)
        jid = self.start(up)
        self.wait(jid)
        for path in (f"/api/profiles/{self.pid}/jobs/{jid}", f"/api/profiles/{self.pid}/jobs"):
            self.assertEqual(self.kim.get(path).status_code, 403)
            self.assertEqual(self.lee.get(path).status_code, 404)             # a stranger can't read one
        self.assertEqual(self.lee.get(f"/api/profiles/{self.other}/jobs/{jid}").status_code, 404)   # nor by its own profile

    def test_api_answers_while_a_slow_import_runs(self):
        GATE.clear()
        try:
            jid = self.start(self.upload({"slow.txt": "x"}))
            end = time.time() + 10
            while self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()["stage"] != "parsing":
                self.assertLess(time.time(), end, "the slow job never started parsing")
                time.sleep(0.02)
            for _ in range(5):
                t = time.time()
                self.assertEqual(self.robin.get("/api/me").status_code, 200)
                self.assertIn(self.robin.get(f"/api/profiles/{self.pid}/data").status_code, (200, 204))
                self.assertLess(time.time() - t, 2)
            j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
            self.assertEqual((j["state"], j["stage"], j["importer"]), ("running", "parsing", "slow"))
            # a second job waits its turn
            second = self.start(self.upload({"withdoc.txt": "x", "notes/visit.txt": "Waiting its turn."}))
            self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/jobs/{second}").json()["state"], "queued")
        finally:
            GATE.set()
        self.assertEqual(self.wait(jid)["state"], "done")
        self.assertEqual(self.wait(second)["state"], "done")

    def test_crafted_files_are_read_apart_from_the_server(self):
        """(#1186) an upload is read in a child process (server.sandbox): while each file the reviews crafted is read,
        the server answers another client's /api/healthz within a second of its last answer, and a file that needs
        more memory or time than the child may take is refused in plain words, the server going on. Each of these held
        the server, or ran it out of memory, when it was read in the server's own process."""
        import struct, zlib
        ccda_head, ccda_foot = b'<ClinicalDocument xmlns="urn:hl7-org:v3">', b"</ClinicalDocument>"

        def padded(data, ratio=190):   # raw deflate, padded with empty blocks to pass the zip-bomb rule
            c, out, size, i = zlib.compressobj(9, zlib.DEFLATED, -15), [], 0, 0
            while size < len(data) // ratio:
                out.append(c.compress(data[i:i + 1]) + c.flush(zlib.Z_SYNC_FLUSH))
                size, i = size + len(out[-1]), i + 1
            return b"".join(out) + c.compress(data[i:]) + c.flush()

        def one_member_zip(name, data):
            stream, fn, crc = padded(data), name.encode(), zlib.crc32(data)
            local = struct.pack("<4sHHHHHIIIHH", b"PK\x03\x04", 20, 0, 8, 0, 0x21, crc, len(stream), len(data), len(fn), 0) + fn + stream
            central = struct.pack("<4sHHHHHHIIIHHHHHII", b"PK\x01\x02", 20, 20, 0, 8, 0, 0x21, crc, len(stream), len(data),
                                  len(fn), 0, 0, 0, 0, 0, 0) + fn
            return local + central + struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, 1, 1, len(central), len(local), 0)

        mychart = os.path.join(ROOT, "tests", "fixtures", "importers", "epic-mychart", "willowbrook-export")
        export = {}
        for d, _, names in os.walk(mychart):
            for n in names:
                with open(os.path.join(d, n), "rb") as f:
                    export[os.path.relpath(os.path.join(d, n), mychart).replace(os.sep, "/")] = f.read()
        results = "test-results/willowbrook_test_results_raw.json"
        data = {"events": [{"id": 1, "t": "2025-03-01", "k": "rx", "title": "Fictional fill", "sub": "1" * 40_000}],
                "details": {}, "labs": [], "costs": []}
        emoji = '{"resourceType": "Bundle", "x": "\U0001f600' + "a" * 40_000_000 + '"}'
        files = [   # (what, upload, the job's state, its message or None)
            ("MyChart's test results of 16 MB of lists", {**export, results: export[results].rstrip()[:-1] + b', "pad": [' + b"[]," * 5_600_000 + b"[]]}"},
             "failed", "would take more of the server's memory to read than a health record does"),
            ("a C-CDA of 24 MB of lines", {"summary.xml": ccda_head + b"xy\n" * 8_000_000 + ccda_foot}, "failed",
             "would take more of the server's memory to read than a health summary does"),
            ("a MyChart visit record of 16 MB of bare tags, padded inside its zip",
             {**export, "visit-records/records.zip": one_member_zip("visit0.xml", ccda_head + b"<a/>xy" * 2_780_000 + ccda_foot)},
             "done", None),
            ("a FHIR bundle of one long string with an emoji", {"bundle.json": emoji + "a" * 32_000_000}, "failed",
             "would take more of the server's memory to read than a health record does"),
            ("a Sanguity export whose fill's sub is 40,000 digits", {"data.json": json.dumps(data)}, "done", None),
            ("a pattern that holds the interpreter for seconds", {"hog.txt": "x"}, "done", None),
        ]
        slow, stop = [], threading.Event()

        def poll():   # the time from one answer to the next, sleep and all: a thread that sleeps while the server's
            c = client()   # interpreter is held wakes only once it's free, and its next request is answered quickly
            last = time.time()
            while not stop.is_set():
                r = c.get("/api/healthz")
                now = time.time()
                if r.status_code != 204 or now - last > 1:
                    slow.append((r.status_code, round(now - last, 2)))
                last = now
                time.sleep(0.05)

        poller = threading.Thread(target=poll, daemon=True)
        poller.start()
        try:
            for what, up, state, message in files:
                with self.subTest(what):
                    j = self.wait(self.start(self.upload(up)), timeout=120)
                    self.assertEqual(j["state"], state, j["message"])
                    if message:
                        self.assertIn(message, j["message"])
                    if what.startswith("a Sanguity"):   # the records put together with it, as each page asks
                        t = time.time()
                        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/data").status_code, 200)
                        self.assertLess(time.time() - t, 2)
            # over the child's limits: refused, saying so
            refused = "This file needs more time or memory to read than this server allows. Nothing was saved."
            with mock.patch.object(sandbox, "MEMORY", 300 * 1024 ** 2):   # within the JSON's bound, past the child's
                j = self.wait(self.start(self.upload({"bundle.json": emoji})), timeout=120)
            self.assertEqual((j["state"], j["message"]), ("failed", refused))
            with mock.patch.object(sandbox, "SECONDS", 1):
                t = time.time()
                j = self.wait(self.start(self.upload({"hog.txt": "x"})), timeout=60)
            self.assertEqual((j["state"], j["message"]), ("failed", refused))
            self.assertLess(time.time() - t, 2.5)
        finally:
            stop.set()
            poller.join(10)
        self.assertEqual(slow, [], "/api/healthz was slow or failed while these were read")

    def test_long_text_and_what_the_child_sends_back_are_bounded(self):
        """(#1186) the child bounds the parse, and what it sends back is read whole here, in the server: a Sanguity
        export whose visit's sub was 100 million letters after an escaped emoji (a 552 KB zip) took the server up by
        1.1 GB as it came back. Now a text over MAX_TEXT is refused in the child, and so is anything it would send
        back of more than MAX_RESULT, 64 MB pickled."""
        sub = "\U0001f600" + "a" * (2 * 1024 ** 2)
        data = {"events": [{"id": 1, "t": "2025-03-01", "k": "visit", "title": "Fictional visit", "sub": sub}],
                "details": {}, "labs": [], "costs": []}
        body = json.dumps(data)
        self.assertIn("\\ud83d", body)
        j = self.wait(self.start(self.upload({"data.json": body})), timeout=60)
        self.assertEqual(j["state"], "failed")
        self.assertIn(f"holds a text longer than {reg.MAX_TEXT:,} characters", j["message"])
        self.assertLessEqual(sandbox.MAX_RESULT, 64 * 1024 ** 2)
        self.assertEqual(len(sandbox.run("job_fakes:big", 1000)), 1000)
        with self.assertRaises(sandbox.Refused):
            sandbox.run("job_fakes:big", 80 * 1024 ** 2)

    def test_an_export_with_a_thousand_ecgs_reaches_its_preview(self):
        """(#1186) each 30-second ECG recording (15,360 samples, as Apple writes them) is about 132 KB of the child's
        pickled result: an export with some 485 of them (an ECG a day for 16 months) was past MAX_RESULT and refused,
        "Nothing was saved". Now each recording's samples come back on their own, packed, and are put back as they
        were: 1,200 recordings reach the preview, every sample with them."""
        from datetime import datetime, timedelta
        fx = os.path.join(ROOT, "tests", "fixtures", "importers", "apple-health", "ecg", "apple_health_export")
        with open(os.path.join(fx, "export.xml"), "rb") as f:
            files = {"apple_health_export/export.xml": f.read()}
        with open(os.path.join(fx, "electrocardiograms", "ecg_2026-09-12.csv"), encoding="utf-8") as f:
            csv = f.read()
        at, n = datetime(2023, 1, 1, 8, 15, 4), 1200
        self.assertIn("Recorded Date,2026-09-12 08:15:04 -0400", csv)
        for i in range(n):
            t = at + timedelta(hours=18 * i)
            files[f"apple_health_export/electrocardiograms/ecg_{t:%Y-%m-%d}_{i}.csv"] = csv.replace(
                "Recorded Date,2026-09-12 08:15:04 -0400", f"Recorded Date,{t:%Y-%m-%d %H:%M:%S} -0400")
        samples = [ln for ln in csv.split("\n\n", 1)[1].split("\n") if ln.strip()]
        self.assertEqual(len(samples), 15360)
        jid = self.start(self.upload(files))
        del files
        j = self.wait(jid, timeout=240, confirm=False)
        self.assertEqual((j["state"], j.get("message")), ("preview", None))
        self.assertEqual(j["counts"]["ecgs"], n)
        from server import ecg
        with jobs.preview_lock(jid):
            held = json.loads(crypto.read_file(jobs.preview_path(self.pid, jid)))
        waves = held["watch"]["ecg_waves"]
        self.assertEqual(len(waves), n)
        want = [ecg._compact(float(v)) for v in samples]
        self.assertTrue(all(isinstance(w, str) for w in waves.values()), "kept packed (#1186)")
        self.assertEqual([k for k, w in waves.items() if ecg.waveform(w)["samples"] != want], [])
        del held, waves
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/discard", headers=H).status_code, 200)

    def test_what_the_child_started_goes_with_it(self):
        """(#1186) a child past its time is killed with whatever it started: pdf_labs' reader, whose own time limit
        died with the child, ran on as an orphan for as long as pypdf took."""
        pidfile = os.path.join(TMP, "started.pid")
        with self.assertRaises(sandbox.Refused):
            sandbox.run("job_fakes:starts", pidfile, seconds=2)
        with open(pidfile) as f:
            pid = int(f.read())
        end = time.time() + 5
        while True:
            try:
                with open(f"/proc/{pid}/stat") as f:
                    gone = f.read().rsplit(")", 1)[1].split()[0] in ("Z", "X")
            except (FileNotFoundError, ProcessLookupError):   # (gone between the open and the read: ESRCH, as CI's run had it)
                gone = True
            if gone or time.time() > end:
                break
            time.sleep(0.05)
        self.assertTrue(gone, "the process the child started is still running")

    def test_an_importers_error_is_logged_where_it_happened(self):
        """(#1186) an importer that fails in the child is logged where it failed, its file and function, as when it ran
        in the server, and still without its message; the person is told the details are in the app's log."""
        out = io.StringIO()
        h = logging.StreamHandler(out)
        h.addFilter(main.QuietTracebacks())   # as main's own handler has
        jobs.log.addHandler(h)
        self.addCleanup(jobs.log.removeHandler, h)
        was, jobs.log.propagate = jobs.log.propagate, False   # only here, not on the test's own output too
        self.addCleanup(setattr, jobs.log, "propagate", was)
        self.addCleanup(jobs.log.setLevel, jobs.log.level)
        jobs.log.setLevel(logging.ERROR)
        j = self.wait(self.start(self.upload({"boom.txt": "x"})))
        self.assertEqual(j["state"], "failed")
        self.assertIn("The details are in the app's log.", j["message"])
        text = out.getvalue()
        self.assertIn("job_fakes.py", text)
        self.assertIn("in _boom", text)
        self.assertIn("builtins.RuntimeError", text)
        self.assertNotIn("boom.txt", text)   # the message, which quotes the file's name

    def test_a_busy_server_still_reads(self):
        """(#1186) with more than 1,024 files and sockets open in the server (anyone who can reach it can hold that
        many connections), an upload is still read: select() refused the pipe's descriptor past 1,023."""
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if hard != resource.RLIM_INFINITY and hard < 1200:
            self.skipTest("this system allows too few open files")
        if soft != resource.RLIM_INFINITY and soft < 1200:
            resource.setrlimit(resource.RLIMIT_NOFILE, (min(4096, hard) if hard != resource.RLIM_INFINITY else 4096, hard))
            self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        held = [open(os.devnull) for _ in range(1100)]
        try:
            self.assertEqual(len(sandbox.run("job_fakes:big", 10)), 10)
        finally:
            for f in held:
                f.close()

    CHOOSING = os.path.join(ROOT, "tests", "fixtures", "payments-choose", "actual-budget.csv")
    MINE = {"categories": ["Dental", "Medical", "Pharmacy"], "accounts": [], "deposits": True, "words": []}

    def chooser(self):
        with open(self.CHOOSING, "rb") as f:
            return self.upload({"budget-1164.csv": f.read()})

    FIREFLY = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-firefly", "v6-2", "firefly-export.csv")
    FF_MINE = {"categories": ["Dental", "Medical", "Pharmacy"], "tags": [], "budgets": [], "deposits": True}

    def firefly(self, path=None, name="firefly-1164.csv"):
        with open(path or self.FIREFLY, "rb") as f:
            return self.upload({name: f.read()})

    OFX = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-ofx", "sgml-102", "statement.ofx")
    OFX_XML = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-ofx", "xml-211", "statement.ofx")

    def ofx(self, path=None, name="statement-1164.ofx"):
        with open(path or self.OFX, "rb") as f:
            return self.upload({name: f.read()})

    def remember(self, value):
        db = dbm.connect()
        try:
            settings.put(db, "costs.paymentChoices", value, pid=self.pid) if value else settings.clear(db, ["costs.paymentChoices"], "profile", self.pid)
        finally:
            db.close()

    QIFF = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-qif")
    QIF = os.path.join(QIFF, "quicken-categories", "export.qif")
    QIF_BANK = os.path.join(QIFF, "bank-no-categories", "checking.qif")
    QIF_CARD = os.path.join(QIFF, "card-dates-either-way", "card.qif")
    QIF_FEB = ("!Account\nNEveryday Checking\nTBank\n^\n!Type:Bank\n"
               "D1/20'26\nU15.00\nT15.00\nPLAKESIDE CLINIC (FICTIONAL)\nMRefund of overpayment\nLMedical:Doctor\n^\n"
               "D2/ 3'26\nU-60.00\nT-60.00\nPLAKESIDE CLINIC (FICTIONAL)\nMFollow-up visit\nLMedical:Doctor\n^\n")

    def qif(self, path=None, name="export-1164.qif", body=None):
        if body is None:
            with open(path or self.QIF, "rb") as f:
                body = f.read()
        return self.upload({name: body})

    def remembered(self):
        db = dbm.connect()
        try:
            return settings.stored(db, "profile", self.pid).get("costs.paymentChoices")
        finally:
            db.close()

    def discard(self, jid):
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/discard", headers=H).status_code, 200)

    def nothing_kept(self, j, up, words, amounts, caught, files, remembered, unchosen=()):
        """Design 7 "Nothing else kept", after a chosen save: the upload discarded and its folder gone, the choice
        remembered, none of `words` (nor `amounts`) in the database, none of `words` in the app's log, the profile's
        files or an Export everything; the history names `files`; the import undone with its file gone. `unchosen`, the
        unchosen category, budget or tag names (spec 6): none in the import's history, the activity log, the app's log,
        the profile's files or an Export everything (not the job's summary: its choices hold them, sealed, by design)."""
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "discarded")
            self.assertFalse(os.path.exists(uploads.folder(self.pid, up)))
            self.assertEqual(settings.stored(db, "profile", self.pid)["costs.paymentChoices"], remembered, "remembered at confirm")
            history = json.dumps(records._dec(db.execute("SELECT meta FROM imports WHERE id=?", (j["import_id"],)).fetchone()["meta"]))
            activity = [crypto.dec(r[0]) for r in db.execute("SELECT detail FROM activity WHERE profile_id=? AND detail IS NOT NULL", (self.pid,))]
            said = [history]
            said += [crypto.dec(r[0]) for r in db.execute("SELECT summary FROM jobs WHERE id=?", (j["id"],))]
            said += activity
            said += [crypto.dec(r[0]) for r in db.execute("SELECT sealed FROM settings WHERE profile_id=? AND sealed IS NOT NULL", (self.pid,))]
        finally:
            db.close()
        self.assertEqual([x for x in words + amounts for s in said if x in s], [], "database")
        self.assertEqual([x for x in unchosen for s in [history, *activity] if x in s], [], "unchosen names in the history or the activity log")
        self.assertEqual([x for x in words for m in caught if x in m], [], "the app's log")
        self.assertEqual([x for x in unchosen for m in caught if x in m], [], "unchosen names in the app's log")
        kept = []
        for d, _, names in os.walk(prof.profile_dir(self.pid)):
            for n in names:
                try:
                    kept.append(crypto.read_file(os.path.join(d, n)))
                except Exception:   # not sealed (a .tmp, a lock): as it is
                    with open(os.path.join(d, n), "rb") as f:
                        kept.append(f.read())
        self.assertEqual([x for x in words for b in kept if x.encode() in b], [], "the profile's files")
        self.assertEqual([x for x in unchosen for b in kept if x.encode() in b], [], "unchosen names in the profile's files")
        z = zipfile.ZipFile(io.BytesIO(self.robin.get(f"/api/profiles/{self.pid}/export").content))
        self.assertEqual([(x, n) for n in z.namelist() for x in words if x.encode() in z.read(n)], [], "Export everything")
        self.assertEqual([(x, n) for n in z.namelist() for x in unchosen if x.encode() in z.read(n)], [], "unchosen names in Export everything")
        mine = next(h for h in self.robin.get(f"/api/profiles/{self.pid}/imports").json()["imports"] if h["id"] == j["import_id"])
        self.assertEqual((mine["files"], mine["file_count"]), (files, len(files)), "the history names the file it came from")
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{j['import_id']}/undo", headers=H).status_code, 200, "undone with its file gone")

    def test_1164_a_first_read_waits_with_its_choices_and_no_payments(self):
        self.remember(None)
        jid = self.start(self.chooser())
        j = self.wait(jid, confirm=False)
        self.assertEqual((j["state"], j["importer"], j["label"], j["choice"]), ("preview", "choosing-test", "Choosing test format", None))
        self.assertEqual([x["key"] for x in j["choices"]["lists"]], ["categories", "accounts"])
        held = json.loads(crypto.read_file(jobs.preview_path(self.pid, jid)))
        self.assertEqual(held["data"]["outOfPocket"]["payments"], [])
        db = dbm.connect()
        try:
            self.assertIn(jid, [x["id"] for x in look.imports(db, self.pid)], "Waiting for you lists it")
        finally:
            db.close()
        self.discard(jid)
        db = dbm.connect()
        try:
            self.assertNotIn("costs.paymentChoices", settings.stored(db, "profile", self.pid), "a discard remembers nothing")
        finally:
            db.close()

    def test_1164_a_remembered_choice_reads_at_once_even_keeping_nothing(self):
        self.remember({"actual": self.MINE})
        j = self.wait(self.start(self.chooser()), confirm=False)
        self.assertEqual((j["state"], j["counts"]["payments"], j["choice"]["read"], j["choice"]["kept"], j["choice"]["applied"]),
                         ("preview", 4, 9, 4, self.MINE))
        self.discard(j["id"])
        self.remember({"actual": {"categories": ["Renamed since"], "words": ["gone-since"]}})
        j = self.wait(self.start(self.chooser()), confirm=False)
        self.assertEqual((j["state"], j["choice"]["kept"], (j["counts"] or {}).get("payments")), ("preview", 0, None),
                         "it waits with its form, never cancelled as holding nothing")
        self.assertEqual([x["key"] for x in j["choices"]["lists"]], ["categories", "accounts"])
        db = dbm.connect()
        try:
            self.assertIn(j["id"], [x["id"] for x in look.imports(db, self.pid)], "and Waiting for you still lists it")
        finally:
            db.close()
        self.discard(j["id"])
        self.remember(None)

    def test_1164_a_review_read_again_keeps_its_choices(self):
        self.remember(None)
        jid = self.start(self.chooser())
        before = self.wait(jid, confirm=False)
        self.wait(self.start(self.upload({"withdoc.txt": "x", "notes/visit.txt": "1164: the profile changes"})))
        after = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
        self.assertEqual((after["choices"], after["choice"]), (before["choices"], None))
        self.discard(jid)

    def test_1164_hints_from_the_profiles_claims(self):
        served = json.dumps({"costs": [{"prov": "Lakeside Clinic (fictional)"}] * 3 + [{"prov": "Northfield Dental Group (fictional)"}, {"title": "x"}]}).encode()
        db = dbm.connect()
        try:
            with mock.patch.object(records, "served", return_value=served):
                self.assertEqual(jobs._payee_words(db, self.pid), ["lakeside", "dental", "northfield"])
            with mock.patch.object(records, "served", return_value=None):
                self.assertEqual(jobs._payee_words(db, self.pid), [])
        finally:
            db.close()

    def test_1164_the_claims_are_read_only_for_a_file_that_may_be_chosen_from(self):
        db = dbm.connect()
        try:
            # weakened: a spy: the test asserts it isn't called for a file that may be chosen from
            with mock.patch.object(jobs, "_payee_words", return_value=[]) as words:
                jobs._read(db, 0, "sanguity", self.fixture_files(), self.pid)
                self.assertEqual(words.call_count, 0, "an importer that doesn't choose isn't given the claims' words")
                jobs._read(db, 0, "choosing-test", {"a.csv": self.CHOOSING}, self.pid)
                self.assertEqual(words.call_count, 1)
        finally:
            db.close()

    def fixture_files(self):
        return {os.path.relpath(os.path.join(d, n), FIXTURE).replace(os.sep, "/"): os.path.join(d, n)
                for d, _, names in os.walk(FIXTURE) for n in names}

    def until_that(self, jid, ok, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
            if ok(j):
                return j
            time.sleep(0.05)
        self.fail(f"job {jid}: {j}")

    def test_1164_read_again_with_a_choice_and_its_refusals(self):
        self.remember(None)
        jid = self.start(self.chooser())
        self.wait(jid, confirm=False)
        url = f"/api/profiles/{self.pid}/jobs/{jid}/reread"
        for body in ({"choose": {"categories": ["Groceries!"]}}, {"choose": {"tags": []}}, {"choose": {"words": ["w"] * 61}},
                     {"choose": {"words": ["x" * 41]}}, {"choose": []}, {"choose": "Medical"},
                     {"choose": {"categories": ["Medical"]}, "money_out": {"budget-1164.csv": "positive"}}):
            r = self.robin.post(url, json=body, headers=H)
            self.assertEqual(r.status_code, 400, body)
            self.assertEqual(r.json()["detail"], "Choose only from what this file's review offered.", "never the text sent")
        self.assertEqual(self.kim.post(url, json={"choose": {"categories": ["Medical"]}}, headers=H).status_code, 403, "a viewer can't")
        r = self.robin.post(url, json={"choose": {"categories": ["Medical", "Dental", "Pharmacy"]}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        j = self.until_that(jid, lambda j: j["state"] == "preview" and j.get("choice"))
        self.assertEqual((j["choice"]["read"], j["choice"]["kept"], j["counts"]["payments"], j["choice"]["applied"]), (9, 4, 4, self.MINE))
        db = dbm.connect()
        try:
            # (flaky tests) the worker logs the reread just after its review commits (jobs._import): under load the poll
            # above can see the review first, so the entry is waited for, then compared whole
            end = time.time() + 20
            while True:
                row = db.execute("SELECT actor, detail FROM activity WHERE profile_id=? AND action='import' ORDER BY id DESC LIMIT 1", (self.pid,)).fetchone()
                if (row and json.loads(crypto.dec(row["detail"])).get("job") == jid) or time.time() > end:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(row, "the reread's activity entry")
            self.assertEqual((row["actor"], json.loads(crypto.dec(row["detail"]))),
                             ("robin", {"action": "choose", "importer": "choosing-test", "job": jid, "read": 9, "kept": 4}))
            self.assertNotIn("costs.paymentChoices", settings.stored(db, "profile", self.pid), "a reread alone isn't remembered")
        finally:
            db.close()
        self.discard(jid)
        self.assertEqual(self.robin.post(url, json={"choose": {"categories": ["Medical"]}}, headers=H).status_code, 409, "cancelled: not read again")

    def test_1164_only_a_file_chosen_from_takes_a_choice(self):
        jid = self.start(self.upload({"withdoc.txt": "x", "notes/visit.txt": "1164: not chosen from"}))
        self.wait(jid, confirm=False)
        r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/reread", json={"choose": {"categories": ["Medical"]}}, headers=H)
        self.assertEqual(r.status_code, 400, r.text)
        self.discard(jid)

    def test_1164_a_review_with_nothing_chosen_is_not_saved(self):
        self.remember(None)
        jid = self.start(self.chooser())
        self.wait(jid, confirm=False)
        r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/confirm", headers=H)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()["state"], "preview", "still waiting")
        self.discard(jid)

    def test_1164_saved_keeps_only_the_chosen_and_drops_the_file(self):
        """Design 7 "Nothing else kept": after the save, none of the rows not chosen is in the database, the profile's
        files, the activity log, the app's log or an Export everything; the file is gone; the history still names it."""
        self.remember(None)
        caught = []
        catch = logging.Handler()
        catch.emit = lambda rec: caught.append(rec.getMessage())
        logging.getLogger().addHandler(catch)
        try:
            up = self.chooser()
            jid = self.start(up)
            self.wait(jid, confirm=False)
            self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/reread", json={"choose": {"categories": ["Medical", "Dental", "Pharmacy"]}}, headers=H)
            self.until_that(jid, lambda j: j["state"] == "preview" and j.get("choice"))
            j = self.wait(jid)
        finally:
            logging.getLogger().removeHandler(catch)
        self.assertEqual((j["state"], j["counts"]["payments"]), ("done", 4), j)
        payees, amounts = ("Harbor Market", "Maple Court", "Example Employer", "Transfer from", "Transfer to"), ("1450", "86.2", "2300")
        # weakened: moved into nothing_kept, assertions unchanged
        self.nothing_kept(j, up, payees, amounts, caught, ["budget-1164.csv"], {"actual": self.MINE})
        self.remember(None)

    def test_1164_left_waiting_7_days_is_discarded_with_its_file(self):
        self.remember(None)
        up = self.chooser()
        jid = self.start(up)
        self.wait(jid, confirm=False)
        other = self.start(self.upload({"withdoc.txt": "x", "notes/visit.txt": "1164: waits too"}))
        self.wait(other, confirm=False)
        db = dbm.connect()
        try:
            self.assertEqual(jobs.sweep_waiting(db, now=dbm.now() + 6 * 86400), 0)
            self.assertEqual(jobs.sweep_waiting(db, now=dbm.now() + 7 * 86400 + 60), 1, "only the file chosen from")
            r = db.execute("SELECT state, message FROM jobs WHERE id=?", (jid,)).fetchone()
            self.assertEqual((r["state"], crypto.dec(r["message"])), ("discarded", jobs.WAITED))
            self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "discarded")
            a = db.execute("SELECT actor, detail FROM activity WHERE action='discard' ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual((a["actor"], json.loads(crypto.dec(a["detail"]))["waited"]), (activity.TIME_LIMIT, 7))
            # weakened: a spy: the test asserts the hourly sweep calls it
            with mock.patch.object(jobs, "sweep_waiting", return_value=0) as swept:
                backup_jobs._sweep_uploads(db)
            swept.assert_called_once()
        finally:
            db.close()
        self.discard(other)

    def test_1164_a_confirmed_job_put_back_by_a_restart_is_not_swept(self):
        self.remember(None)
        jid = self.start(self.chooser())
        self.wait(jid, confirm=False)
        db = dbm.connect()
        try:
            db.execute("UPDATE jobs SET created=?, confirmed_by=? WHERE id=?", (dbm.now() - 8 * 86400, 1, jid))
            db.commit()
            self.assertEqual(jobs.sweep_waiting(db), 0, "its confirm was saving when the app stopped")
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0], "preview")
            db.execute("UPDATE jobs SET confirmed_by=NULL WHERE id=?", (jid,))
            db.commit()
            self.assertEqual(jobs.sweep_waiting(db), 1, "unconfirmed, it still goes")
        finally:
            db.close()

    def test_1164_one_failing_sweep_does_not_stop_the_other(self):
        db = dbm.connect()
        try:
            # weakened: the failure is injected; the test is that the other sweep still runs
            with mock.patch.object(uploads, "sweep_stale", side_effect=RuntimeError("x")), \
                    mock.patch.object(jobs, "sweep_waiting", return_value=0) as swept:   # weakened: a spy: the test asserts it still runs after the other fails
                backup_jobs._sweep_uploads(db)
            swept.assert_called_once()
            # weakened: the failure is injected; the test is that the other sweep still runs
            with mock.patch.object(jobs, "sweep_waiting", side_effect=RuntimeError("x")), \
                    mock.patch.object(uploads, "sweep_stale", return_value=0) as stale:   # weakened: a spy: the test asserts it ran before the other failed
                backup_jobs._sweep_uploads(db)
            stale.assert_called_once()
        finally:
            db.close()

    def test_1164_export_everything_leaves_a_waiting_file_out(self):
        self.remember(None)
        up = self.chooser()
        jid = self.start(up)
        self.wait(jid, confirm=False)
        z = zipfile.ZipFile(io.BytesIO(self.robin.get(f"/api/profiles/{self.pid}/export").content))
        self.assertNotIn(f"uploads/{up}/budget-1164.csv", z.namelist())
        self.assertEqual([n for n in z.namelist() if "budget-1164" in n], [])
        db = dbm.connect()
        try:
            self.assertIn(up, jobs.held_back(db, self.pid))
        finally:
            db.close()
        self.discard(jid)

    def chosen_review(self, up, again=False):
        if again:   # a second job on an upload (the route allows one: this is submit's, as a second reading of it would be)
            db = dbm.connect()
            try:
                jid = jobs.submit(db, self.pid, up, db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0])
            finally:
                db.close()
        else:
            jid = self.start(up)
        self.wait(jid, confirm=False)
        r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/reread", json={"choose": {"categories": ["Medical", "Dental", "Pharmacy"]}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.until_that(jid, lambda j: j["state"] == "preview" and j.get("choice"))
        return jid

    def test_1164_a_save_finding_everything_here_still_remembers_the_choice(self):
        self.remember(None)
        a, b = self.chosen_review(self.chooser()), self.chosen_review(self.chooser())
        done = self.wait(a)
        self.assertEqual(done["state"], "done")
        self.remember(None)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{b}/confirm", headers=H).status_code, 202)
        self.until(b, ("discarded",))
        db = dbm.connect()
        try:
            self.assertEqual(settings.stored(db, "profile", self.pid).get("costs.paymentChoices"), {"actual": self.MINE})
        finally:
            db.close()
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{done['import_id']}/undo", headers=H).status_code, 200)
        self.remember(None)

    def test_a_payments_file_from_before_they_were_deleted_is_kept(self):
        """0.3.7 kept a payments import's file with it, and said so: it stays, at a start and as its upload is read again,
        until its import is undone. (Its job's summary doesn't name its files, as each save's since does.)"""
        up = self.upload({"withdoc.txt": "x", "notes/visit.txt": "Seen, kept from before."})
        done = self.wait(self.start(up))
        self.assertEqual(done["state"], "done")
        db = dbm.connect()
        try:
            db.execute("UPDATE jobs SET importer='payments-csv' WHERE upload_id=?", (up,))
            uploads.cleanup(db)
            self.assertEqual(self.upload_state(up), "ready")
            self.assertTrue(os.listdir(uploads.folder(self.pid, up)))
            jobs._take_upload(db, self.pid, up, 0)
            self.assertEqual(self.upload_state(up), "ready")
            self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{done['import_id']}/undo", headers=H).status_code, 200)
            self.assertEqual(self.upload_state(up), "discarded")
        finally:
            db.close()

    def test_1164_two_reviews_of_one_upload_the_file_goes_with_the_last(self):
        self.remember(None)
        up = self.chooser()
        a = self.chosen_review(up)
        b = self.chosen_review(up, again=True)
        j = self.wait(a)
        self.assertEqual((j["state"], j["message"]), ("done", None))
        self.discard(b)
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "discarded")
            self.assertEqual(uploads.orphaned(db), [], "nothing left for the sweep either")
        finally:
            db.close()
        self.assertFalse(os.path.exists(uploads.folder(self.pid, up)))
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{j['import_id']}/undo", headers=H).status_code, 200)
        self.remember(None)

    def test_1164_the_file_goes_with_the_saves_done(self):
        """(flaky tests, #1164) The file read is out of its upload in the transaction that says "done", not after it: once
        the job is done Export everything no longer holds the upload back, so one taken in between would carry every row
        of the file, the ones not chosen too. Seen as the job's preview is removed, the first thing after the commit."""
        self.remember(None)
        up = self.chooser()
        jid = self.chosen_review(up)
        seen, remove, looked = [], jobs._remove, threading.Event()

        def look_then_remove(path):
            if path == jobs.preview_path(self.pid, jid):
                db = dbm.connect()
                try:
                    seen.append((db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0], self.upload_state(up),
                                 [rel for u, rel, _ in uploads.stored_files(db, self.pid) if u == up]))
                finally:
                    db.close()
                    looked.set()
            remove(path)

        # weakened: a spy: it calls the real _remove; the test reads the rows at the moment the save has committed
        with mock.patch.object(jobs, "_remove", side_effect=look_then_remove):
            j = self.wait(jid)
            self.assertTrue(looked.wait(20), "the save removed its preview")   # after its commit: maybe after the poll saw "done"
        self.assertEqual(j["state"], "done", j)
        self.addCleanup(self.remember, None)   # undone even if the assert below fails, so the next save isn't "all here"
        self.addCleanup(self.robin.post, f"/api/profiles/{self.pid}/imports/{j['import_id']}/undo", headers=H)
        self.assertEqual(seen, [("done", "discarded", [])], "the job done, its file already out of what Export takes")
        self.remember(None)

    def test_1164_firefly_saved_keeps_only_the_chosen_and_drops_the_file(self):
        """Design §7 "Nothing else kept", with a Firefly III export: 12 rows read, 5 chosen and saved; nothing of the
        other 7 (payees, amounts, memos), no IBAN and no note is in the database, the profile's files, the log or an
        Export everything; the file is gone; the choice remembered under "firefly"."""
        self.remember(None)
        caught = []
        catch = logging.Handler()
        catch.emit = lambda rec: caught.append(rec.getMessage())
        logging.getLogger().addHandler(catch)
        try:
            up = self.firefly()
            jid = self.start(up)
            first = self.wait(jid, confirm=False)
            self.assertEqual((first["importer"], first["label"], [x["key"] for x in first["choices"]["lists"]]),
                             ("payments-firefly", "Firefly III", ["categories", "tags", "budgets"]))
            r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/reread", json={"choose": {"categories": ["Medical", "Dental", "Pharmacy"]}}, headers=H)
            self.assertEqual(r.status_code, 202, r.text)
            self.until_that(jid, lambda j: j["state"] == "preview" and j.get("choice"))
            j = self.wait(jid)
        finally:
            logging.getLogger().removeHandler(catch)
        self.assertEqual((j["state"], j["counts"]["payments"]), ("done", 5), j)
        not_kept = ("Harbor Market", "Maple Court", "Example Employer", "Apotheke", "Weekly shop", "March rent", "Salary",
                    "Snacks", "NL00FICT", "Card ending 4471", "HSA contribution")
        self.nothing_kept(j, up, not_kept, ("1450", "86.2", "2300"), caught, ["firefly-1164.csv"], {"firefly": self.FF_MINE},
                          unchosen=("Groceries", "Rent", "Income", "Household", "dental-2026"))   # the unchosen categories, budget and tag
        self.remember(None)

    def test_1164_firefly_an_overlapping_export_adds_only_whats_new(self):
        """The same install exported again as 6.1, from 2026-03-20 on, with one later visit: the three chosen rows
        already here are found by their keys (Firefly's ids and the day), and only the new visit is added."""
        self.remember({"firefly": self.FF_MINE})
        self.addCleanup(self.remember, None)
        first = self.wait(self.start(self.firefly()), confirm=False)
        self.assertEqual((first["state"], first["choice"]["kept"]), ("preview", 5), "read at once with the remembered choice")
        saved = self.wait(first["id"])
        self.addCleanup(lambda: self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{saved['import_id']}/undo", headers=H).status_code, 200))
        # the 6.1 export of the same install, from 2026-03-20 on, with one payment more (a later visit)
        with open(os.path.join(ROOT, "tests", "fixtures", "importers", "payments-firefly", "v6-1", "firefly-export.csv"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        later = [l for l in lines[1:] if l.split(",")[2] in {"206", "207", "208", "209", "210", "212"}]   # journal_id is column 3
        extra = io.StringIO()
        header = next(csv.reader([lines[0]]))
        new = {"user_id": "1", "group_id": "113", "journal_id": "213", "type": "Withdrawal", "amount": "25.00", "currency_code": "USD",
               "description": "Follow-up visit", "date": "2026-04-02T00:00:00-04:00", "source_name": "Checking (fictional)",
               "destination_name": "Lakeside Clinic (fictional)", "category": "Medical"}
        csv.writer(extra).writerow([new.get(h, "") for h in header][:-1])
        body = ("\n".join([lines[0], *later]) + "\n" + extra.getvalue()).encode()
        j = self.wait(self.start(self.upload({"firefly-later.csv": body})), confirm=False)
        self.addCleanup(self.discard, j["id"])
        self.assertEqual((j["choice"]["kept"], j["counts"]["payments"], j["duplicates"]["other"]), (4, 1, 3), j)

    def test_1164_ofx_accounts_keyed_per_profile(self):
        """An account's lookup is the profile's own (jobs._account_key, from the pepper), never stored: the first read
        offers it by label, and the job's summary holds no account number, routing number or key."""
        from server.importers import payments_ofx
        db = dbm.connect()
        try:
            mine, again, theirs = jobs._account_key(db, self.pid), jobs._account_key(db, self.pid), jobs._account_key(db, self.other)
        finally:
            db.close()
        self.assertEqual((len(mine), set(mine) <= set("0123456789abcdef"), mine == again, mine == theirs, jobs._account_key(None, None)),
                         (64, True, True, False, None))
        self.remember(None)
        j = self.wait(self.start(self.ofx()), confirm=False)
        self.addCleanup(self.discard, j["id"])
        self.assertEqual([(i["name"], i["label"], i["n"]) for i in j["choices"]["lists"][0]["items"]],
                         [(payments_ofx.lookup(mine, "999999999", "000123454471"), "Checking …4471", 6),
                          (payments_ofx.lookup(mine, "", "XXXXXXXXXXXX0921"), "Card …0921", 2)])
        db = dbm.connect()
        try:
            summary = crypto.dec(db.execute("SELECT summary FROM jobs WHERE id=?", (j["id"],)).fetchone()[0])
        finally:
            db.close()
        self.assertEqual([x for x in ("000123454471", "00012345", "999999999", "XXXXXXXXXXXX", mine) if x in summary], [])

    NOT_KEPT_OFX = ("MAPLE COURT", "HARBOR MARKET", "EXAMPLE EMPLOYER", "TRANSFER TO HSA", "FSA DEPOSIT", "MONTHLY SERVICE FEE",
                    "INTEREST PAID", "CARD FEE", "CAFÉ", "October rent", "Payroll", "Groceries", "Lunch", "Election top-up",
                    "HSA contribution", "Example Bank", "000123454471", "00012345", "999999999", "XXXXXXXXXXXX", "202610010001")

    def test_1164_ofx_saved_keeps_only_the_chosen_and_drops_the_file(self):
        """Design §7 "Nothing else kept", with an OFX download: 15 rows read, 6 chosen (the card whole, three words) and
        saved; nothing of the other 9, no account or routing number, no FITID, balance or bank name is in the database,
        the profile's files, the log or an Export everything; the file is gone; the choice remembered under "ofx" with
        the card's label; the unchosen account's lookup named nowhere but the job's own sealed summary. The profile's
        account key (whole or either half) and a chosen row's FITID are nowhere either, with the app and the import jobs
        (quieted for the rest of this file) logging at Trace (review M4)."""
        self.remember(None)
        caught = []
        catch = logging.Handler()
        catch.emit = lambda rec: caught.append(rec.getMessage())
        logging.getLogger().addHandler(catch)
        main.set_log_level("trace")
        quiet = jobs.log.level
        jobs.log.setLevel(main.TRACE)
        try:
            up = self.ofx()
            jid = self.start(up)
            first = self.wait(jid, confirm=False)
            items = first["choices"]["lists"][0]["items"]
            card = next(i["name"] for i in items if i["label"] == "Card …0921")
            chk = next(i["name"] for i in items if i["label"] == "Checking …4471")
            self.assertEqual((first["importer"], first["label"], [x["key"] for x in first["choices"]["lists"]], first["choices"]["flags"]),
                             ("payments-ofx", "OFX or QFX", ["whole"], []))
            r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/reread",
                                json={"choose": {"whole": [card], "words": ["clinic", "dental", "pharmacy"]}}, headers=H)
            self.assertEqual(r.status_code, 202, r.text)
            self.until_that(jid, lambda j: j["state"] == "preview" and j.get("choice"))
            j = self.wait(jid)
        finally:
            main.set_log_level()
            jobs.log.setLevel(quiet)
            logging.getLogger().removeHandler(catch)
        self.assertEqual((j["state"], j["counts"]["payments"]), ("done", 6), j)
        db = dbm.connect()
        try:
            key = jobs._account_key(db, self.pid)
        finally:
            db.close()
        self.assertEqual(len(key), 64)
        secret = [key, key[:32], key[32:], "202610020001"]   # the key, never stored or logged; a chosen row's FITID
        self.nothing_kept(j, up, list(self.NOT_KEPT_OFX) + secret, ["1450.0", "86.2", "2300.0", "23.75", "2450.17"], caught, ["statement-1164.ofx"],
                          {"ofx": {"whole": [card], "words": ["clinic", "dental", "pharmacy"], "labels": [f"{card} Card …0921"]}},
                          unchosen=(chk,))
        self.remember(None)

    def test_1164_ofx_an_overlapping_download_adds_only_whats_new(self):
        """The same checking account downloaded again as OFX 2 (2 Oct to 3 Dec): the three chosen rows already here are
        found by their keys (the account's lookup and the FITID in one hash), and only the 3 Dec visit is added."""
        from server.importers import payments_ofx
        db = dbm.connect()
        try:
            card = payments_ofx.lookup(jobs._account_key(db, self.pid), "", "XXXXXXXXXXXX0921")
        finally:
            db.close()
        self.remember({"ofx": {"whole": [card], "words": ["clinic", "dental", "pharmacy"]}})
        self.addCleanup(self.remember, None)
        first = self.wait(self.start(self.ofx()), confirm=False)
        self.assertEqual((first["state"], first["choice"]["kept"]), ("preview", 6), "read at once with the remembered choice")
        saved = self.wait(first["id"])
        self.addCleanup(lambda: self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{saved['import_id']}/undo", headers=H).status_code, 200))
        j = self.wait(self.start(self.ofx(self.OFX_XML, "statement-1164-dec.ofx")), confirm=False)
        self.addCleanup(self.discard, j["id"])
        self.assertEqual((j["choice"]["kept"], j["counts"]["payments"], j["duplicates"]["other"]), (4, 1, 3), j)

    def test_1164_an_importer_remembers_only_its_own_keys(self):
        """(finance 5) A QIF choice keeps its categories and its words, each over the one remembered before, so a file
        with categories and one without each find theirs; never its files or accounts ticked as all care, nor how its
        dates read; an emptied list forgets, and with nothing left the kind's entry goes. An importer with no REMEMBERS
        keeps its whole choice, as before."""
        from types import SimpleNamespace as NS
        qif, ofx = NS(CHOOSES="qif", REMEMBERS=("categories", "words")), NS(CHOOSES="ofx")
        self.remember({"qif": {"categories": ["Medical"]}, "ofx": {"words": ["clinic"]}})
        self.addCleanup(self.remember, None)
        seen = []
        db = dbm.connect()
        try:
            for mod, applied in ((qif, {"whole": ["checking.qif"], "words": ["clinic"], "dates": ["day first"]}),
                                 (qif, {"categories": ["Dental"], "dates": ["month first"]}),
                                 (qif, {"whole": [], "words": []}),
                                 (qif, {"categories": []}),
                                 (ofx, {"whole": ["ab" * 8], "words": []})):
                with dbm.transaction(db):
                    jobs._remember_choice(db, self.pid, mod, applied, None)
                seen.append(settings.stored(db, "profile", self.pid)["costs.paymentChoices"])
        finally:
            db.close()
        self.assertEqual(seen, [
            {"qif": {"categories": ["Medical"], "words": ["clinic"]}, "ofx": {"words": ["clinic"]}},
            {"qif": {"categories": ["Dental"], "words": ["clinic"]}, "ofx": {"words": ["clinic"]}},
            {"qif": {"categories": ["Dental"]}, "ofx": {"words": ["clinic"]}},
            {"ofx": {"words": ["clinic"]}},
            {"ofx": {"whole": ["ab" * 8], "words": []}}])

    NOT_KEPT_QIF = ("MAPLE COURT", "EXAMPLE EMPLOYER", "CAFÉ", "CASH WITHDRAWAL", "PAYMENT TO CARD", "THANK YOU", "Opening Balance",
                    "January rent", "Payroll", "Lunch", "Weekly shop", "Harbor Road", "Springfield", "INDEX FUND", "Brokerage",
                    "FICTIONAL checking", "household")

    def test_1164_qif_saved_keeps_only_the_chosen_and_drops_the_file(self):
        """Design §7 "Nothing else kept", with a Quicken export: 13 records read, 6 chosen by the category Medical (one
        of them the pharmacy part of a split) and saved; nothing of the other 7, of the split's groceries part, of a
        check's address, the account list or the investment account is in the database, the profile's files, the log
        or an Export everything; the file is gone; the choice remembered under "qif"; the unchosen categories named
        nowhere but the job's own sealed summary."""
        self.remember(None)
        caught = []
        catch = logging.Handler()
        catch.emit = lambda rec: caught.append(rec.getMessage())
        logging.getLogger().addHandler(catch)
        try:
            up = self.qif()
            jid = self.start(up)
            first = self.wait(jid, confirm=False)
            self.assertEqual((first["importer"], first["label"], [x["key"] for x in first["choices"]["lists"]], first["choices"]["words"]),
                             ("payments-qif", "QIF", ["categories"], None))
            r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/reread", json={"choose": {"categories": ["Medical"]}}, headers=H)
            self.assertEqual(r.status_code, 202, r.text)
            self.until_that(jid, lambda j: j["state"] == "preview" and j.get("choice"))
            j = self.wait(jid)
        finally:
            logging.getLogger().removeHandler(catch)
        self.assertEqual((j["state"], j["counts"]["payments"]), ("done", 6), j)
        self.nothing_kept(j, up, list(self.NOT_KEPT_QIF), ["1450.0", "2300.0", "23.75", "57.6", "45.1"], caught, ["export-1164.qif"],
                          {"qif": {"categories": ["Medical"]}}, unchosen=("Groceries", "Housing", "Dining", "Salary"))
        self.remember(None)

    def test_1164_qif_remembers_categories_and_words_never_files_or_dates(self):
        """(finance 5) Categories remembered, then a bank's download with none: it waits with its own choices (a choice by
        category isn't one for it), and its words are remembered beside the categories. A card's download whose dates
        could be read either way is then read at once with those words, its unsettled rows not read and said so; read
        again with month first and the card file ticked as all care, and saved: the categories and the new words are
        remembered, the card's file and the dates' answer never."""
        self.remember({"qif": {"categories": ["Medical"]}})
        self.addCleanup(self.remember, None)
        bank = self.wait(self.start(self.qif(self.QIF_BANK, "checking-1164.qif")), confirm=False)
        self.assertEqual((bank["state"], bank.get("choice"), [x["key"] for x in bank["choices"]["lists"]]), ("preview", None, ["whole"]))
        r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{bank['id']}/reread",
                            json={"choose": {"whole": [], "words": ["clinic", "pharmacy"]}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.until_that(bank["id"], lambda j: j["state"] == "preview" and j.get("choice"))
        saved = self.wait(bank["id"])
        self.assertEqual((saved["state"], saved["counts"]["payments"]), ("done", 3))
        self.addCleanup(lambda: self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{saved['import_id']}/undo", headers=H).status_code, 200))
        self.assertEqual(self.remembered(), {"qif": {"categories": ["Medical"], "words": ["clinic", "pharmacy"]}})
        card = self.wait(self.start(self.qif(self.QIF_CARD, "card-1164.qif")), confirm=False)
        self.assertEqual((card["choice"]["kept"], card["choice"]["applied"]), (1, {"words": ["clinic", "pharmacy"]}), "read at once with the words")
        self.assertIn("Choose which under Change to read those rows.", " ".join(card["warnings"]))
        r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{card['id']}/reread",
                            json={"choose": {"dates": ["month first"], "whole": ["card-1164.qif"], "words": ["clinic", "lab"]}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.until_that(card["id"], lambda j: j["state"] == "preview" and (j.get("choice") or {}).get("kept") == 6)
        done = self.wait(card["id"])
        self.assertEqual((done["state"], done["counts"]["payments"]), ("done", 6))
        self.addCleanup(lambda: self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{done['import_id']}/undo", headers=H).status_code, 200))
        self.assertEqual(self.remembered(), {"qif": {"categories": ["Medical"], "words": ["clinic", "lab"]}})

    def test_1164_qif_reads_with_no_remembered_dates_or_files_even_written_by_hand(self):
        """(finance 5) A QIF choice written into the setting by hand, holding what one is never remembered with (how
        its dates read, a file ticked as all care): a card's download is read with its words alone, its unsettled rows
        still not read and said so, never by a remembered answer."""
        self.remember({"qif": {"dates": ["day first"], "whole": ["card-1164.qif"], "words": ["clinic", "lab"]}})
        self.addCleanup(self.remember, None)
        card = self.wait(self.start(self.qif(self.QIF_CARD, "card-1164.qif")), confirm=False)
        self.addCleanup(self.discard, card["id"])
        self.assertEqual(card["choice"]["applied"], {"words": ["clinic", "lab"]})
        self.assertIn("Choose which under Change to read those rows.", " ".join(card["warnings"]))

    def test_1164_qif_an_overlapping_export_adds_only_whats_new(self):
        """A later Quicken export of the checking account (20 Jan to 3 Feb), its rows keyed by date, account, payee,
        amount and memo: the refund already here is found by its key, and only the 3 Feb visit is added."""
        self.remember({"qif": {"categories": ["Medical"]}})
        self.addCleanup(self.remember, None)
        first = self.wait(self.start(self.qif()), confirm=False)
        self.assertEqual((first["state"], first["choice"]["kept"]), ("preview", 6), "read at once with the remembered choice")
        saved = self.wait(first["id"])
        self.addCleanup(lambda: self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{saved['import_id']}/undo", headers=H).status_code, 200))
        j = self.wait(self.start(self.qif(name="export-1164-feb.qif", body=self.QIF_FEB.encode())), confirm=False)
        self.addCleanup(self.discard, j["id"])
        self.assertEqual((j["choice"]["kept"], j["counts"]["payments"], j["duplicates"]["other"]), (2, 1, 1), j)

    BANK = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-csv", "bank-download", "transactions.csv")
    BANK_WORDS = ["clinic", "dental", "pharmacy"]

    def bank(self, name="bank-1164.csv"):
        with open(self.BANK, "rb") as f:
            return self.upload({name: f.read()})

    def bank_by_words(self, up):
        """(finance 7) A bank's spreadsheet read whole, then again with Every row is care unticked and the care words."""
        jid = self.start(up)
        self.wait(jid, confirm=False)
        r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/reread", json={"choose": {"all": False, "words": self.BANK_WORDS}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        return jid, self.until_that(jid, lambda j: j["state"] == "preview" and (j.get("choice") or {}).get("kept") == 4)

    def test_1164_csv_a_first_read_keeps_every_row_with_its_choice(self):
        """(finance 7) A payments spreadsheet waits read whole, every row a payment, with what its review offers."""
        self.remember(None)
        j = self.wait(self.start(self.bank()), confirm=False)
        self.addCleanup(self.discard, j["id"])
        self.assertEqual((j["state"], j["importer"], j["counts"]["payments"], j["choice"]),
                         ("preview", "payments-csv", 8, {"applied": {"all": True}, "read": 8, "kept": 8, "left_out": []}))
        self.assertEqual(([(w["word"], w["n"]) for w in j["choices"]["words"]["suggested"]], j["choices"]["lists"], j["choices"]["flags"]),
                         ([("clinic", 2), ("dental", 1), ("pharmacy", 1)], [], [{"key": "all", "label": "Every row is care", "on": True}]))

    def test_1164_csv_saved_by_words_keeps_only_those_and_drops_the_file(self):
        """(finance 7) Design §7 "Nothing else kept" for a bank's spreadsheet chosen from by payee words: nothing of the
        rows not chosen, nor the card's or account's number, is kept anywhere; the file is gone; the words remembered."""
        self.remember(None)
        caught = []
        catch = logging.Handler()
        catch.emit = lambda rec: caught.append(rec.getMessage())
        logging.getLogger().addHandler(catch)
        try:
            up = self.bank()
            jid, _ = self.bank_by_words(up)
            j = self.wait(jid)
        finally:
            logging.getLogger().removeHandler(catch)
        self.assertEqual((j["state"], j["counts"]["payments"]), ("done", 4), j)
        self.nothing_kept(j, up, ["HARBOR MARKET", "MAPLE COURT", "PAYROLL EXAMPLE", "RIVERSIDE FUEL", "4111111111111111", "000123454471"],
                          ["86.2", "1450.0", "2500.0", "38.4"], caught, ["bank-1164.csv"], {"csv": {"words": self.BANK_WORDS}})
        self.remember(None)

    def test_1164_csv_a_flip_keeps_the_choice_and_a_choice_keeps_the_flip(self):
        """(finance 7, design §5.2 "money_out still works beside") Reading the signs the other way keeps the words
        chosen, and choosing again keeps the signs chosen."""
        self.remember(None)
        jid, _ = self.bank_by_words(self.bank())
        self.addCleanup(self.discard, jid)
        url = f"/api/profiles/{self.pid}/jobs/{jid}/reread"
        r = self.robin.post(url, json={"money_out": {"bank-1164.csv": "positive"}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        j = self.until_that(jid, lambda j: j["state"] == "preview" and (j.get("signs") or {}).get("bank-1164.csv", {}).get("chosen"))
        self.assertEqual((j["choice"]["applied"], j["signs"]["bank-1164.csv"]),
                         ({"all": False, "words": self.BANK_WORDS}, {"out": "positive", "payments": 1, "refunds": 3, "chosen": True}))
        r = self.robin.post(url, json={"choose": {"all": False, "words": self.BANK_WORDS}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        j = self.until_that(jid, lambda j: j["state"] == "preview" and j.get("choice"))
        self.assertEqual((j["choice"]["applied"], j["signs"]["bank-1164.csv"]),
                         ({"all": False, "words": self.BANK_WORDS}, {"out": "positive", "payments": 1, "refunds": 3, "chosen": True}))

    def test_1164_csv_every_row_is_never_remembered_and_words_only_prefill(self):
        """(finance 7) Words remembered from an earlier choice never choose by themselves: the next spreadsheet is read
        whole, the words beside it for Change; saved so, it leaves the remembered words as they were."""
        self.remember({"csv": {"words": ["clinic"]}})
        self.addCleanup(self.remember, None)
        j = self.wait(self.start(self.bank()), confirm=False)
        self.assertEqual((j["choice"]["kept"], j["choice"]["applied"]), (8, {"all": True, "words": ["clinic"]}))
        r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{j['id']}/reread", json={"choose": {"all": True, "words": ["dental"]}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.until_that(j["id"], lambda j: j["state"] == "preview" and (j.get("choice") or {}).get("applied", {}).get("words") == ["dental"])
        done = self.wait(j["id"])
        self.assertEqual((done["state"], done["counts"]["payments"]), ("done", 8))
        self.addCleanup(lambda: self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{done['import_id']}/undo", headers=H).status_code, 200))
        self.assertEqual(self.remembered(), {"csv": {"words": ["clinic"]}}, "words read with every row ticked aren't remembered")

    def test_1164_csv_reads_whole_even_with_every_row_off_written_by_hand(self):
        """(finance 7) A payments spreadsheet's choice written into the setting by hand with Every row is care off: the
        next file is read whole all the same, the words beside it for Change; "all" is never read from the setting."""
        self.remember({"csv": {"all": False, "words": ["dental"]}})
        self.addCleanup(self.remember, None)
        j = self.wait(self.start(self.bank()), confirm=False)
        self.addCleanup(self.discard, j["id"])
        self.assertEqual((j["choice"]["kept"], j["choice"]["applied"]), (8, {"all": True, "words": ["dental"]}))

    def test_1164_csv_left_waiting_7_days_is_discarded_and_held_back_meanwhile(self):
        """(finance 7, design §5.4) A payments spreadsheet waiting is left out of Export everything, and discarded with
        its file after 7 days."""
        self.remember(None)
        up = self.bank()
        jid = self.start(up)
        self.wait(jid, confirm=False)
        db = dbm.connect()
        try:
            self.assertIn(up, jobs.held_back(db, self.pid))
            self.assertEqual(jobs.sweep_waiting(db, now=dbm.now() + 6 * 86400), 0)
            self.assertEqual(jobs.sweep_waiting(db, now=dbm.now() + 7 * 86400 + 60), 1)
            r = db.execute("SELECT state, message FROM jobs WHERE id=?", (jid,)).fetchone()
            self.assertEqual((r["state"], crypto.dec(r["message"])), ("discarded", jobs.WAITED))
            self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "discarded")
        finally:
            db.close()

    def test_1164_csv_a_category_the_review_didnt_offer_is_refused(self):
        self.remember(None)
        jid = self.start(self.bank())
        self.wait(jid, confirm=False)
        self.addCleanup(self.discard, jid)
        r = self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/reread", json={"choose": {"all": False, "categories": ["Medical"]}}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, _payments.REFUSED))

    def test_1164_a_long_number_in_a_payments_files_name_keeps_its_last_four(self):   # (finance 6, #1956)
        from server import history
        self.remember(None)
        self.addCleanup(self.remember, None)
        up = self.bank("statement-000123454471.csv")
        jid, _ = self.bank_by_words(up)
        j = self.wait(jid)
        self.assertEqual(j["state"], "done")
        self.addCleanup(lambda: self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{j['import_id']}/undo", headers=H).status_code, 200))
        db = dbm.connect()
        try:
            self.assertEqual(history.entries(db, self.pid)[0]["files"], ["statement-…4471.csv"])
            row = db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()
            self.assertNotIn("000123454471", crypto.dec(row["summary"]))
        finally:
            db.close()

    def test_1164_separators_in_a_payments_files_name_are_masked(self):   # (#1956)
        from server import history
        self.remember(None)
        self.addCleanup(self.remember, None)
        for name, want in (("statement_0001_2345_4471.csv", "statement_…4471.csv"),
                           ("statement.0001.2345.4471.csv", "statement.…4471.csv")):
            with self.subTest(name=name):
                up = self.bank(name)
                jid, _ = self.bank_by_words(up)
                j = self.wait(jid)
                self.assertEqual(j["state"], "done")
                try:
                    db = dbm.connect()
                    try:
                        self.assertEqual(history.entries(db, self.pid)[0]["files"], [want])
                        row = db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()
                        self.assertNotIn("2345", crypto.dec(row["summary"]))
                    finally:
                        db.close()
                finally:
                    self.assertEqual(
                        self.robin.post(f"/api/profiles/{self.pid}/imports/{j['import_id']}/undo", headers=H).status_code, 200)

    def seen_at_commit(self, up, act):
        """(#1826) act() with a spy on the preview removal of up's job, the first thing after the commit that ends the
        job: what the rows said then, (the job's state, its upload's, the upload's files Export everything would take)."""
        seen, remove, looked = [], jobs._remove, threading.Event()
        folder = os.path.dirname(jobs.preview_path(self.pid, 1))

        def look_then_remove(path):
            if os.path.dirname(path) == folder and not looked.is_set():
                db = dbm.connect()
                try:
                    r = db.execute("SELECT state, upload_id FROM jobs WHERE id=?", (int(os.path.basename(path)),)).fetchone()
                    if r and r["upload_id"] == up:
                        seen.append((r["state"], self.upload_state(up),
                                     [rel for u, rel, _ in uploads.stored_files(db, self.pid) if u == up]))
                        looked.set()
                finally:
                    db.close()
            remove(path)

        # weakened: a spy: it calls the real _remove; the test reads the rows at the moment the job's end has committed
        with mock.patch.object(jobs, "_remove", side_effect=look_then_remove):
            act()
            self.assertTrue(looked.wait(20), "the job removed its preview")
        return seen

    def test_1826_an_upload_goes_with_the_job_that_ends_it(self):
        """(#1826) A job ended without an import (Discard, the 7-day sweep, a save that finds nothing new, a read that
        failed, a first pull that kept nothing; Disconnect's cancel in test_connections) takes its upload out in the transaction that ends it, not after it: once the job is over Export everything
        no longer holds the upload back, so one taken in between would carry the whole file (a payments file's rows not
        chosen too), and a reader polling the job could find it over with the upload still there."""
        self.remember(None)
        self.addCleanup(self.remember, None)
        with self.subTest("Discard of a payments file's review"):
            up = self.chooser()
            jid = self.chosen_review(up)
            seen = self.seen_at_commit(up, lambda: self.discard(jid))
            self.assertEqual(seen, [("discarded", "discarded", [])], "the job discarded, its file already out")
        with self.subTest("a save that finds nothing new"):
            files = {"withdoc.txt": "x", "notes/visit.txt": "Seen as its save commits (#1826)."}
            first, second = self.upload(files), self.upload(files)
            a, b = self.start(first), self.start(second)
            for jid in (a, b):
                self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
            done = self.wait(a)
            self.assertEqual(done["state"], "done", done)
            self.addCleanup(self.robin.post, f"/api/profiles/{self.pid}/imports/{done['import_id']}/undo", headers=H)
            got = {}

            def save_again():
                self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{b}/confirm", headers=H).status_code, 202)
                got.update(self.until(b, ("done", "failed", "discarded")))

            seen = self.seen_at_commit(second, save_again)
            self.assertEqual((got["state"], got["message"]), ("discarded", jobs.NOTHING_NEW), got)
            self.assertEqual(seen, [("discarded", "discarded", [])], "the job discarded, its upload already out")
        with self.subTest("a read that failed"):
            up = self.upload({"boom.txt": "x"})
            got = {}
            seen = self.seen_at_commit(up, lambda: got.update(self.wait(self.start(up))))
            self.assertEqual(got["state"], "failed", got)
            self.assertEqual(seen, [("failed", "discarded", [])], "the job failed, its upload already out")
        with self.subTest("the 7-day sweep"):
            up = self.chooser()
            jid = self.start(up)
            self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")

            def sweep():
                db = dbm.connect()
                try:
                    self.assertGreaterEqual(jobs.sweep_waiting(db, now=dbm.now() + 8 * 86400), 1)
                finally:
                    db.close()

            seen = self.seen_at_commit(up, sweep)
            self.assertEqual(seen, [("discarded", "discarded", [])], "the job discarded, its file already out")
        with self.subTest("a first pull that kept nothing"):
            files = {"withdoc.txt": "x", "notes/visit.txt": "A first pull that kept nothing (#1826)."}
            first, second = self.upload(files), self.upload(files)
            a, b = self.start(first), self.start(second)
            for jid in (a, b):
                self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
            done = self.wait(a)
            self.assertEqual(done["state"], "done", done)
            self.addCleanup(self.robin.post, f"/api/profiles/{self.pid}/imports/{done['import_id']}/undo", headers=H)
            db = dbm.connect()
            try:   # b, a connected source's first pull (one that never syncs: not active), all of it here by now
                cid = db.execute("""INSERT INTO connections(profile_id, source, issuer, fhir_base, state, created, first_job)
                                    VALUES(?, 'Fictional portal', 'https://fhir.example.test/1826', 'https://fhir.example.test/1826',
                                    'needs reconnect', 0, ?)""", (self.pid, b)).lastrowid
            finally:
                db.close()

            def gone():
                db = dbm.connect()
                try:
                    db.execute("DELETE FROM connections WHERE id=?", (cid,))
                finally:
                    db.close()
            self.addCleanup(gone)
            got = {}
            seen = self.seen_at_commit(second, lambda: got.update(self.wait(b)))
            self.assertEqual((got["state"], got["import_id"]), ("done", None), got)
            self.assertEqual(seen, [("done", "discarded", [])], "the first pull saved, its upload already out")

    def test_1826_an_upload_that_cant_be_taken_out_still_lets_its_job_end(self):
        """(#1826) The upload's take-out reads its manifest; one that can't be taken out (unreadable, a database error)
        never keeps its job going: a failed read still ends "failed" (never left "running" for the page to poll), a
        Discard still answers, and the 7-day sweep goes on to the next job. Its upload is discarded after the commit, as
        before #1826. And a failure is logged even if what runs after its commit raises."""
        self.remember(None)
        self.addCleanup(self.remember, None)
        bad, take_out = set(), uploads.take_out

        def unreadable(db, pid, upload_id, rels=None):
            if upload_id in bad:
                raise ValueError("an unreadable manifest, made up for the test")
            return take_out(db, pid, upload_id, rels)

        # weakened: the failure is injected; the test is that the job still ends and the others still go
        with mock.patch.object(uploads, "take_out", side_effect=unreadable):
            with self.subTest("a failed read"):
                up = self.upload({"boom.txt": "x"})
                bad.add(up)
                j = self.wait(self.start(up))
                self.assertEqual(j["state"], "failed", j)
                self.upload_gone(up)
                self.assertEqual(self.upload_state(up), "discarded")
            with self.subTest("Discard"):
                up = self.chooser()
                jid = self.start(up)
                self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
                bad.add(up)
                self.discard(jid)
                self.assertEqual(self.until(jid, ("discarded",))["state"], "discarded")
                self.assertEqual(self.upload_state(up), "discarded")
            with self.subTest("the 7-day sweep, one bad upload among good ones"):
                ups = [self.chooser() for _ in range(3)]
                jids = [self.start(u) for u in ups]
                for jid in jids:
                    self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
                bad.add(ups[0])   # the first swept
                db = dbm.connect()
                try:
                    self.assertGreaterEqual(jobs.sweep_waiting(db, now=dbm.now() + 8 * 86400), 3)
                    self.assertEqual([db.execute("SELECT state FROM jobs WHERE id=?", (j,)).fetchone()[0] for j in jids],
                                     ["discarded"] * 3)
                finally:
                    db.close()
                self.assertEqual([self.upload_state(u) for u in ups], ["discarded"] * 3)
        with self.subTest("a failure logged though what runs after its commit raises"):
            up = self.upload({"boom.txt": "x"})
            remove = jobs._remove

            def refuses(path):
                if os.path.dirname(path) == os.path.dirname(jobs.preview_path(self.pid, 1)):
                    raise OSError("a preview that can't be removed, made up for the test")
                remove(path)

            # weakened: the failure is injected; the test is that the job's failure is still logged
            with mock.patch.object(jobs, "_remove", side_effect=refuses), self.assertLogs("sanguity.jobs", "ERROR") as logged:
                j = self.wait(self.start(up))
                end = time.time() + 10
                while time.time() < end and not any("failed while" in m for m in logged.output):
                    time.sleep(0.05)
            self.assertEqual(j["state"], "failed", j)
            self.assertTrue(any(f"import job {j['id']} " in m and "failed while" in m for m in logged.output), logged.output)

    def test_a_saved_import_keeps_its_file(self):
        """An import that's saved is done and keeps its upload and document, whatever fails while tidying up after it."""
        remove, store = jobs._remove, records.store

        def refuses(path):
            if os.path.dirname(path) == os.path.dirname(jobs.preview_path(self.pid, 1)):
                raise OSError("a preview that can't be removed, made up for the test")
            remove(path)

        def store_then(db, *a, **k):
            dbm.after_commit(db, lambda: refuses(jobs.preview_path(self.pid, 1)))
            return store(db, *a, **k)

        # weakened: the failure is injected; the test is that what was saved stays whole
        for name, patch in (("its preview", lambda: mock.patch.object(jobs, "_remove", side_effect=refuses)),
                            ("what runs after its commit", lambda: mock.patch.object(records, "store", store_then))):   # weakened: the failure is injected; the real store still runs
            with self.subTest(name):
                up = self.upload({"withdoc.txt": "x", "notes/visit.txt": f"Fictional, {name}."})
                jid = self.start(up)
                self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
                with patch(), self.assertLogs("sanguity.jobs", "ERROR"):
                    self.assertEqual(self.wait(jid)["state"], "done")
                    self.wait(self.start(self.upload({"boom.txt": "x"})))   # (one job at a time: the first is over by now)
                self.assertEqual(self.wait(jid)["state"], "done")
                self.assertEqual(self.upload_state(up), "ready")
                self.assertTrue(os.listdir(uploads.folder(self.pid, up)))

    def test_a_save_whose_commit_fails_is_a_failure(self):
        """The commit itself refused, its transaction left open: nothing is saved, and the job fails at once, its upload gone."""
        store, before = records.store, count(self.pid)

        def store_then(db, *a, **k):   # a row pointing at nothing, found only as it commits
            db.execute("PRAGMA defer_foreign_keys=ON")
            db.execute("INSERT INTO imports(profile_id, at, origin, format) VALUES(987654, 0, 'upload', 'x')")
            return store(db, *a, **k)
        up = self.upload({"withdoc.txt": "x", "notes/visit.txt": "Fictional, a commit refused."})
        jid = self.start(up)
        self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
        # weakened: the failure is injected; the test is how the job ends
        with mock.patch.object(records, "store", store_then):
            j = self.wait(jid)
        self.assertEqual(j["state"], "failed", j)
        self.wait(self.start(self.upload({"boom.txt": "x"})))   # (one job at a time: the first is over by now)
        self.assertEqual(count(self.pid), before)
        self.assertEqual(self.upload_state(up), "discarded")

    def test_a_saved_import_keeps_the_photos_it_wrote(self):
        """A journal photo an export brings stays when what runs after the save's commit fails."""
        from server import export, journal_photos
        restore, wrote = export.restore, []

        def restore_then(db, pid, data, photo, written, **k):
            out = restore(db, pid, data, photo, written, **k)
            name = "fictional-photo"
            os.makedirs(journal_photos.folder(pid), exist_ok=True)
            crypto.write_file(os.path.join(journal_photos.folder(pid), name), b"a fictional photo")
            written.append(name)
            wrote.append(os.path.join(journal_photos.folder(pid), name))

            def fails():
                raise OSError("made up for the test")
            dbm.after_commit(db, fails)
            return out
        entry = {"kind": "note", "t": "2025-05-01T09:00", "title": "A fictional note", "note": "Slept well", "at": 1700000000, "by": "robin"}
        up = self.upload({"data.json": json.dumps({"built": "2026-11-01T00:00:00+00:00", "source": "fictional file", "journal": [entry], "labs": [], "details": {},
                                                   "events": [{"id": 1, "t": "2019-04-01T09:00:00", "k": "visit", "title": "Fictional visit", "sub": ""}]})})
        # weakened: the failure is injected; the test is that what was saved stays whole
        with mock.patch.object(export, "restore", restore_then), self.assertLogs("sanguity.jobs", "ERROR"):
            j = self.wait(self.start(up))
            self.assertEqual(j["state"], "done", j)
            self.wait(self.start(self.upload({"boom.txt": "x"})))   # (one job at a time: the first is over by now)
        self.assertEqual([os.path.isfile(p) for p in wrote], [True])

    def test_a_save_that_failed_leaves_none_of_its_activity_data(self):
        """An import whose save fails after its activity data was written: neither the Health tab nor a later import has it."""
        def export(day):
            rec = "".join(f'<Record type="HKQuantityTypeIdentifierStepCount" sourceName="Fictional" unit="count" value="{n}" '
                          f'startDate="{day} 0{n}:00:00 +0000" endDate="{day} 0{n}:10:00 +0000" creationDate="{day} 09:00:00 +0000"/>' for n in (1, 2))
            return {"apple_health_export/export.xml": f'<?xml version="1.0"?><HealthData locale="en_US">{rec}</HealthData>'}

        def steps():
            w = self.robin.get(f"/api/profiles/{self.pid}/watch").json()
            return {str(d)[:10] for m in w["metrics"] if m["key"] == "steps" for d, _ in m["pts"]}
        self.assertEqual(self.wait(self.start(self.upload(export("2019-02-03"))))["state"], "done")
        before = steps()
        self.assertIn("2019-02-03", before)
        kept = sorted(os.listdir(watch_store.imports_dir(self.pid)))
        jid = self.start(self.upload(export("2019-02-04")))
        self.assertEqual(self.wait(jid, confirm=False)["state"], "preview")
        # weakened: the failure is injected; the test is what's left after it
        with mock.patch.object(jobs.labmap, "remember", side_effect=OSError("disk trouble, made up for the test")):
            j = self.wait(jid)
        self.assertEqual(j["state"], "failed", j)
        self.wait(self.start(self.upload({"boom.txt": "x"})))   # (one job at a time: the first is over by now)
        self.assertEqual(steps(), before)
        self.assertEqual(sorted(os.listdir(watch_store.imports_dir(self.pid))), kept)

    def test_z_interrupted_jobs_fail_at_start_up(self):   # last: it restarts the app
        db = dbm.connect()
        try:
            up, held, left = self.upload({"withdoc.txt": "x"}), self.upload({"withdoc.txt": "y"}), self.upload({"withdoc.txt": "z"})
            ids = [db.execute("INSERT INTO jobs(profile_id, upload_id, state, stage, created, started) VALUES(?, ?, ?, ?, ?, ?)",
                              (self.pid, u, state, stage, dbm.now(), dbm.now())).lastrowid
                   for u, state, stage in ((up, "running", "saving"), (up, "queued", None), (held, "queued", None),
                                           (held, "preview", None), (left, "failed", None))]
        finally:
            db.close()
        type(self).ctx.__exit__(None, None, None)
        type(self).ctx = client().__enter__()
        for jid in ids[:3]:
            j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
            self.assertEqual(j["state"], "failed")
            self.assertIn("interrupted; nothing was saved", j["message"])
            self.assertIsNone(j["stage"])
        # their uploads go with them (#547), unless another job uses one (here, a review waiting); and one a failed job
        # left from before goes too (uploads.cleanup)
        self.assertEqual([self.upload_state(u) for u in (up, held, left)], ["discarded", "ready", "discarded"])
        self.assertFalse(os.path.exists(uploads.folder(self.pid, up)))
        self.assertFalse(os.path.exists(uploads.folder(self.pid, left)))
        self.assertTrue(os.path.isdir(uploads.folder(self.pid, held)))
        # and the new worker takes jobs
        self.assertEqual(self.wait(self.start(self.upload({"withdoc.txt": "x", "notes/visit.txt": "After the restart."})))["state"], "done")


if __name__ == "__main__":
    try:
        ok = unittest.main(exit=False, verbosity=2).result.wasSuccessful()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(not ok)
