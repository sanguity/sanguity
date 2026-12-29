#!/usr/bin/env python3
"""Import history with undo (#24: server/history.py, server/routes_imports.py, watch_store's per-import summaries).

Done when undoing an import restores the profile's timeline, trends and costs (/data), its Health tab (/watch) and
settings to exactly what they were before it. Also: undoing one of two keeps the other, an Apple Health import undone
beside a receiver's file leaves the receiver's data alone, roles, raw files kept while another import uses them, setup
build imports refused, command-line imports undone with a note, the activity log, and the start-up migration of
watch data imported before #24. Fictional data only.

  python3 tests/test_import_history.py
"""
import datetime, io, json, os, shutil, sys, tempfile, time, unittest, unittest.mock, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-history-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import (accounts, activity, brought, crossmatch, crypto, csvmap, db as dbm, documents, edits, export, history, jobs, labmap, main, med_log,   # noqa: E402
                    med_reminders, medications, notify, oop, pdfdoc, profiles as prof, records, rowprint, supply, unitchoices, uploads, watch_store)
from tests.pagejs import page_js   # noqa: E402
from tests.whole_records import whole   # noqa: E402  records with every record's details (#217)
import logging   # noqa: E402
from server import clock   # noqa: E402  (#2139)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
_doc = pdfdoc.Document(title="A fictional letter")   # a real one-page PDF: a file attached is checked as a document's is
_doc.page().text(50, 740, "A fictional letter", size=12)
TYPED_PDF = _doc.output()
H = {"X-Sanguity": "1"}
PW = {"ines": "harbour lantern pebble crow", "tomas": "seventeen quiet orange kites", "vera": "maple tunnel brisk saddle"}
FIX = os.path.join(ROOT, "tests", "fixtures")
SANGUITY = os.path.join(FIX, "importers", "sanguity", "export")
FHIR = os.path.join(FIX, "importers", "fhir", "bundle")
APPLE = os.path.join(FIX, "apple_health", "apple_health_export", "export.xml")

# an export's records, and the corrections of each kind another one brings on them (fictional)
BASE = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional file",
        "events": [{"id": n, "t": t, "k": k, "title": title, "sub": "", "key": key} for n, (t, k, title, key) in enumerate((
            ("2025-04-01T09:00:00", "visit", "Annual physical (fictional)", "f:v1"),
            ("2025-04-11T09:00:00", "visit", "Follow-up (fictional)", "f:v2"),
            ("2025-04-12T09:05:00", "visit", "Clinic visit (fictional)", "f:v3"),
            ("2025-04-13T09:00:00", "visit", "First desk (fictional)", "f:v4"),
            ("2025-04-13T10:00:00", "visit", "Second desk (fictional)", "f:v5"),
            ("2025-04-15T09:00:00", "letter", "Results letter (fictional)", "f:l1"),
            ("2025-04-20", "med", "Fictionamide 10 mg tablet", "f:m1")), 1)],
        "details": {}, "costs": [],
        "labs": [{"name": "Hemoglobin", "unit": "g/dL", "loinc": "718-7", "key": "f:hgb", "panel": "CBC", "pts": [["2025-04-01T09:00:00", 13.5, 12, 16, "", "13.5"]]},
                 {"name": "HGB-X", "unit": "g/dL", "key": "f:hgbx", "panel": "CBC", "pts": [["2025-05-01T09:00:00", 13.1, 12, 16, "", "13.1"]]}]}
EXTRA = {"id": 90, "t": "2025-07-01T09:00:00", "k": "visit", "title": "New visit (fictional)", "sub": "", "key": "f:v9"}


def was(key):
    e = next(e for e in BASE["events"] if e["key"] == key)
    return {k: e[k] for k in ("t", "k", "title")}


BROUGHT = {
    "edits": [{"action": "hide", "key": "f:v1", "value": {"was": was("f:v1")}, "at": 1700000000, "by": "robin"},
              {"action": "rename", "key": "f:v2", "value": {"was": was("f:v2"), "title": "Not a follow-up"}, "at": 1700000001},   # the person has their own
              {"action": "date", "key": "f:v3", "value": {"was": was("f:v3"), "t": "2020-01-01T09:00:00"}, "at": 1700000002},
              {"action": "merge", "key": "f:v4", "other": "f:v5", "value": {"was": was("f:v4"), "other": was("f:v5")}, "at": 1700000003},
              {"action": "kind_rule", "key": "rule:fictional", "moved": ["f:l1"], "at": 1700000004,
               "value": {"k": "contact", "from": "letter", "title": "Results letter (fictional)", "source": "fictional file", "label": "Fictional"}},
              {"action": "rename", "key": "f:m1", "value": {"was": was("f:m1"), "title": "Otheramide 5 mg tablet"}, "at": 1700000005}],
    "same": [{"a": "f:one", "b": "f:two", "same": False, "value": {}, "at": 1700000006}],
    "marks": [{"key": "pay:h:fictional", "value": {"hsa": "HSA"}, "at": 1700000007}],
    "look": [{"kind": "date_ok", "of": "event", "key": "f:v2", "at": 1700000008,
              "value": {"batch": "ab12", "title": "Follow-up", "t": "2025-04-11", "why": None, "label": None, "n": 1}}],
    "labmaps": [{"importer": "csv", "name": "HGB-Y", "unit": "g/dL", "loinc": "", "target": "Hemoglobin", "checked": True, "at": 1700000009}],
    "refiled": [{"key": "f:hgbx", "name": "HGB-X", "unit": "g/dL", "as": "Hemoglobin"}],
    "columns": [{"headers": ["Day", "Name", "Number"], "columns": {"0": "date", "1": "test", "2": "value"}, "at": 1700000010}],
    "units": [{"test": "HGB-X", "unit": "g/dL", "loinc": None, "choice": "apart", "to_unit": "g/L", "at": 1700000011}]}


def folder_files(top, prefix=""):
    out = {}
    for d, _, names in os.walk(top):
        for n in names:
            p = os.path.join(d, n)
            with open(p, "rb") as f:
                out[prefix + os.path.relpath(p, top).replace(os.sep, "/")] = f.read()
    return out


def apple_files():
    with open(APPLE, "rb") as f:
        return {"apple_health_export/export.xml": f.read()}


def summary(metrics, exercise=()):
    return {"updated": "2024-01-01T00:00:00+00:00", "tz": "UTC", "last_payload": None,
            "metrics": [{"key": k, "name": k, "unit": "u", "group": "Activity", "pts": sorted(p.items())} for k, p in metrics.items()],
            "exercise": list(exercise)}


class History(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()   # lifespan: database, key, the worker
        cls.db = dbm.connect()
        cls.uids = {n: accounts.create(cls.db, n, password=pw)[0] for n, pw in PW.items()}
        cls.ines, cls.tomas, cls.vera = (cls.login(n) for n in ("ines", "tomas", "vera"))

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, ignore_errors=True)

    @staticmethod
    def login(name):
        c = TestClient(main.app, base_url="http://testserver")
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    # ---------------------------------------------------------------- helpers

    def profile(self, watch_file=None):
        """A profile Ines owns, Tomas views and Vera can't see."""
        pid = prof.create_profile(self.db, "Ines (fictional)", owner_id=self.uids["ines"], watch_file=watch_file)
        self.db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uids["tomas"], pid))
        return pid

    def upload(self, pid, files):
        up = uploads.create(self.db, pid, self.uids["ines"])
        for rel, data in files.items():
            uploads.add_file(self.db, pid, up, rel, io.BytesIO(data))
        uploads.finish(self.db, pid, up)
        return up

    def wait(self, pid, jid, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            j = self.ines.get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] == "preview":   # since #22 an import waits at its preview: save it, as the page's Save does,
                # keeping any duplicates (these tests import the same files more than once on purpose)
                keep = [i["ref"] for i in ((j.get("duplicates") or {}).get("items") or []) if i["ref"]]   # (a list's entry has none, #497)
                r = self.ines.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={"keep": keep}, headers=H)
                self.assertEqual(r.status_code, 202, r.text)
            elif j["state"] in ("done", "failed"):
                self.assertEqual(j["state"], "done", j)
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} didn't finish")

    def imported(self, pid, files):
        """Upload files and import them through the API, as the page does. Returns the job."""
        up = self.upload(pid, files)
        r = self.ines.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        return self.wait(pid, r.json()["id"])

    def state(self, pid):
        """What the profile's pages read: records (timeline, trends, costs), watch summary, settings."""
        out = {}
        for part in ("data", "watch", "settings"):
            r = self.ines.get(f"/api/profiles/{pid}/{part}")
            self.assertIn(r.status_code, (200, 204), r.text)
            out[part] = (r.status_code, (whole(self.ines, pid) if part == "data" else r.json()) if r.status_code == 200 else None)   # #217
        return out

    def undo(self, pid, iid, c=None, status=200):
        r = (c or self.ines).post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def history(self, pid, c=None):
        r = (c or self.ines).get(f"/api/profiles/{pid}/imports")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # ---------------------------------------------------------------- done when

    def test_undo_restores_exactly_what_was_there(self):
        pid = self.profile()
        empty = self.state(pid)
        self.assertEqual(empty["data"][0], 204)
        a = self.imported(pid, folder_files(SANGUITY))
        one = self.state(pid)
        self.assertTrue(one["data"][1]["costs"], "the fixture has costs, so the Costs tab is compared too")
        b = self.imported(pid, folder_files(FHIR, "fhir-export/"))
        c = self.imported(pid, apple_files())
        three = self.state(pid)
        self.assertNotEqual(three["data"], one["data"])
        self.assertEqual(three["watch"][0], 200)

        self.undo(pid, c["import_id"])   # the Apple Health one: the watch summary goes, records stay
        after_c = self.state(pid)
        self.assertEqual(three["data"][1]["imports"].pop(str(c["import_id"]))["label"], "Apple Health (export.xml)")
        self.assertEqual(after_c["data"], three["data"])   # only its entry in the list of sources (#100) is gone
        self.assertEqual(after_c["watch"][0], 204)
        self.undo(pid, b["import_id"])
        self.assertEqual(self.state(pid), one)   # exactly as before the FHIR import: the JSON compares equal
        self.undo(pid, a["import_id"])
        self.assertEqual(self.state(pid), empty)
        self.assertIsNone(self.db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()[0])
        for t in ("imports", "events", "series", "results", "documents"):
            self.assertEqual(self.db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0], 0, t)

    def test_undoing_the_first_of_two_keeps_the_second(self):
        pid = self.profile()
        a = self.imported(pid, folder_files(SANGUITY))
        b = self.imported(pid, folder_files(FHIR, "fhir-export/"))
        before = self.state(pid)
        self.undo(pid, a["import_id"])
        self.assertEqual(records.imports(self.db, pid), [b["import_id"]])
        data = self.state(pid)["data"][1]
        fhir_titles = {e["title"] for e in before["data"][1]["events"]} - {e["title"] for e in self.sanguity_events()}
        self.assertTrue(fhir_titles and fhir_titles <= {e["title"] for e in data["events"]})
        kept = {r[0] for r in self.db.execute("SELECT id FROM events WHERE import_id=?", (b["import_id"],))}
        self.assertEqual({e["id"] for e in data["events"]}, kept)   # the FHIR import's events, and only those
        self.assertEqual(len(data["labs"]), self.db.execute("SELECT COUNT(*) FROM series WHERE import_id=?", (b["import_id"],)).fetchone()[0])
        # the FHIR import's attachments still open
        doc = next(d for d in data["details"].values() if isinstance(d, dict) and d.get("type") == "file" and d.get("url"))
        self.assertEqual(self.ines.get("/" + doc["url"].split("#")[0]).status_code, 200)

    @staticmethod
    def sanguity_events():
        with open(os.path.join(SANGUITY, "data.json"), encoding="utf-8") as f:
            return json.load(f)["events"]

    # ---------------------------------------------------------------- watch data

    def receiver(self, data):
        d = tempfile.mkdtemp(prefix="receiver-", dir=TMP)
        path = os.path.join(d, "daily.json")
        crypto.write_file(path, json.dumps(data).encode())
        return path

    def test_apple_health_undone_beside_a_receiver(self):
        rx = self.receiver(summary({"steps": {"2024-03-09": 5000, "2024-03-10": 6000}, "hr_rest": {"2024-03-10": 52}}))
        with open(rx, "rb") as f:
            rx_bytes = f.read()
        pid = self.profile(watch_file=rx)
        before = self.state(pid)
        self.assertEqual(before["watch"][0], 200)
        a = self.imported(pid, apple_files())
        self.assertNotEqual(self.state(pid)["watch"], before["watch"])
        self.assertTrue(os.path.isfile(watch_store.layer_path(pid, a["import_id"])))
        self.undo(pid, a["import_id"])
        self.assertEqual(self.state(pid), before)
        self.assertEqual(self.db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()[0], rx)
        with open(rx, "rb") as f:
            self.assertEqual(f.read(), rx_bytes)   # the receiver's file is never written to
        self.assertFalse(os.path.exists(watch_store.side_path(pid)))
        self.assertFalse(os.path.exists(watch_store.layer_path(pid, a["import_id"])))

    def test_overlapping_watch_imports_undo_to_the_earlier(self):
        pid = self.profile()
        first = summary({"steps": {"2024-03-01": 100, "2024-03-02": 200}})
        second = summary({"steps": {"2024-03-02": 250, "2024-03-03": 300}})
        ids = []
        for s in (first, second):
            with dbm.transaction(self.db):
                iid = records.store(self.db, pid, {"events": []}, "upload", fmt="apple-health")
                watch_store.save_import(self.db, pid, s, import_id=iid)
            ids.append(iid)
        merged = self.state(pid)
        self.undo(pid, ids[1])
        got = self.state(pid)["watch"][1]
        self.assertEqual(dict(got["metrics"][0]["pts"]), {"2024-03-01": 100, "2024-03-02": 200})   # the earlier days back
        self.undo(pid, ids[0])
        self.assertEqual(self.state(pid)["watch"][0], 204)
        self.assertNotEqual(merged["watch"][0], 204)

    def test_an_undo_rebuilds_the_watch_file_under_the_write_lock(self):   # #938
        """An undo sets its import's watch summary aside in its transaction, and once that's committed rebuilt the
        merged file without the write lock: an import saving at that moment (its summary written and the merged file
        rebuilt with it, its row not yet committed) had its days written over by a merged file without them, hidden
        until the next rebuild. Now the rebuild waits for the lock, so it sees the import that held it."""
        import threading
        pid = self.profile()
        with dbm.transaction(self.db):
            a = records.store(self.db, pid, {"events": []}, "upload", fmt="apple-health")
            watch_store.save_import(self.db, pid, summary({"steps": {"2024-06-01": 100}}), import_id=a)
        other, real = dbm.connect(), watch_store.forget_import

        def forget(db, p, iid):   # the undo's, with an import saved on another connection as it commits
            done = real(db, p, iid)

            def finish(committed):
                other.execute("BEGIN IMMEDIATE")
                b = records.store(other, pid, {"events": []}, "upload", fmt="apple-health")
                watch_store.save_import(other, pid, summary({"steps": {"2024-06-02": 200}}), import_id=b)
                threading.Timer(0.5, lambda: other.execute("COMMIT")).start()
                done(committed)
            return finish
        watch_store.forget_import = forget
        try:
            history.undo(self.db, pid, a, {"id": self.uids["ines"], "username": "ines"})
        finally:
            watch_store.forget_import = real
            while other.in_transaction:
                time.sleep(0.05)
            other.close()
        got = self.state(pid)["watch"]
        self.assertEqual(got[0], 200)
        self.assertEqual(dict(got[1]["metrics"][0]["pts"]), {"2024-06-02": 200}, "the import saved meanwhile is shown")

    def test_watch_data_from_before_is_kept_and_cant_be_undone(self):
        pid = self.profile()
        own = watch_store.own_path(pid)
        os.makedirs(os.path.dirname(own), exist_ok=True)
        crypto.write_file(own, json.dumps(summary({"steps": {"2023-12-01": 999}})).encode())   # as save_import wrote it before #24
        self.db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (own, pid))
        before = self.state(pid)
        self.assertGreaterEqual(watch_store.migrate(self.db), 1)
        self.assertTrue(os.path.isfile(watch_store.layer_path(pid)))
        self.assertEqual(self.state(pid), before)
        a = self.imported(pid, apple_files())
        self.undo(pid, a["import_id"])
        self.assertEqual(self.state(pid), before)   # the legacy data stays
        self.assertEqual(watch_store.migrate(self.db), 0)   # once only

    def test_start_up_drops_summaries_of_imports_that_are_gone(self):
        pid = self.profile()
        with dbm.transaction(self.db):
            iid = records.store(self.db, pid, {"events": []}, "upload", fmt="apple-health")
            watch_store.save_import(self.db, pid, summary({"steps": {"2024-05-01": 1}}), import_id=iid)
        records.drop(self.db, pid, [iid])   # as if its saving had failed after the file was written
        watch_store.migrate(self.db)
        self.assertFalse(os.path.exists(watch_store.layer_path(pid, iid)))
        self.assertEqual(self.state(pid)["watch"][0], 204)

    # ---------------------------------------------------------------- who may

    def test_roles(self):
        pid = self.profile()
        a = self.imported(pid, folder_files(SANGUITY))
        h = self.history(pid, self.tomas)   # a viewer sees the history...
        self.assertFalse(h["can_undo"])
        self.assertEqual([e["id"] for e in h["imports"]], [a["import_id"]])
        self.undo(pid, a["import_id"], self.tomas, 403)   # ...but can't undo
        self.assertEqual(self.vera.get(f"/api/profiles/{pid}/imports").status_code, 404)   # a stranger sees nothing
        self.undo(pid, a["import_id"], self.vera, 404)
        self.assertEqual(TestClient(main.app).get(f"/api/profiles/{pid}/imports").status_code, 401)
        r = self.ines.post(f"/api/profiles/{pid}/imports/{a['import_id']}/undo")   # no X-Sanguity: the CSRF check
        self.assertEqual(r.status_code, 403)
        self.assertEqual(records.imports(self.db, pid), [a["import_id"]])   # still there
        other = self.profile()
        self.undo(other, a["import_id"], status=404)   # an import of another profile
        self.assertTrue(self.history(pid)["can_undo"])

    # ---------------------------------------------------------------- what the history says

    def test_history_lists_and_keeps_undone_imports(self):
        pid = self.profile()
        a = self.imported(pid, folder_files(SANGUITY, "my-export/"))
        b = self.imported(pid, apple_files())
        h = self.history(pid)["imports"]
        self.assertEqual([e["id"] for e in h], [b["import_id"], a["import_id"]])   # newest first
        e = h[1]
        self.assertEqual((e["origin"], e["format"], e["by"], e["state"]), ("upload", "sanguity", "ines", "active"))
        self.assertEqual(e["label"], "Sanguity data or export")
        self.assertIn("my-export/data.json", e["files"])
        self.assertEqual(e["counts"], a["counts"])
        self.assertTrue(e["can_undo"])
        self.assertTrue(h[0]["watch"])
        undone = self.undo(pid, a["import_id"])
        self.assertEqual(undone["state"], "undone")
        h = self.history(pid)["imports"]
        self.assertEqual([(x["id"], x["state"]) for x in h], [(b["import_id"], "active"), (a["import_id"], "undone")])
        self.assertEqual(h[1]["undone_by"], "ines")
        self.assertIn("my-export/data.json", h[1]["files"])   # though the upload itself is gone
        self.undo(pid, a["import_id"], status=404)   # not twice
        # logged
        log = activity.for_profile(self.db, pid, action="undo")
        self.assertEqual(len(log), 1)
        self.assertEqual((log[0]["actor"], log[0]["detail"]["import"], log[0]["detail"]["importer"]), ("ines", a["import_id"], "sanguity"))
        # kept encrypted
        raw = self.db.execute("SELECT entry FROM import_undos WHERE profile_id=?", (pid,)).fetchone()[0]
        self.assertNotIn("my-export", raw)

    def test_a_payments_files_name_stored_whole_is_masked(self):   # #1956
        """A payments file's name saved before long numbers in it were masked shows its last four, to a viewer too: from
        its upload, kept as 0.3.7 kept it, from its job's summary once the upload is gone, and once it's undone."""
        pid, whole_name, last_four = self.profile(), "card 4111_1111_1111_1111.csv", "card …1111.csv"
        a = self.imported(pid, {**folder_files(SANGUITY, "my-export/"), whole_name: b"kept beside it"})
        iid = a["import_id"]
        files = lambda: self.history(pid, self.tomas)["imports"][0]["files"]   # noqa: E731
        self.assertIn(whole_name, files(), "another kind of import names its files as they were")
        self.db.execute("UPDATE imports SET format='payments-csv' WHERE id=?", (iid,))
        self.assertIn(last_four, files())
        self.assertNotIn(whole_name, files())
        job = self.db.execute("SELECT id, upload_id, summary FROM jobs WHERE import_id=?", (iid,)).fetchone()
        self.db.execute("UPDATE uploads SET state='discarded', manifest=NULL WHERE id=?", (job["upload_id"],))
        self.db.execute("UPDATE jobs SET summary=? WHERE id=?",
                        (crypto.enc(json.dumps({**json.loads(crypto.dec(job["summary"])), "files": [whole_name]})), job["id"]))
        self.assertEqual(files(), [last_four])
        self.assertEqual(self.undo(pid, iid)["files"], [last_four])
        gone = self.db.execute("SELECT rowid, entry FROM import_undos WHERE profile_id=?", (pid,)).fetchone()
        self.assertEqual(json.loads(crypto.dec(gone["entry"]))["files"], [last_four])
        # one undone before then keeps the name it was sealed with
        self.db.execute("UPDATE import_undos SET entry=? WHERE profile_id=?",
                        (crypto.enc(json.dumps({**json.loads(crypto.dec(gone["entry"])), "files": [whole_name]})), pid))
        h = self.history(pid, self.tomas)["imports"][0]
        self.assertEqual((h["state"], h["files"]), ("undone", [last_four]))

    def test_an_undone_imports_id_never_comes_again(self):   # #512
        pid = self.profile()
        a = self.imported(pid, apple_files())
        self.undo(pid, a["import_id"])
        b = self.imported(pid, apple_files())
        self.assertGreater(b["import_id"], a["import_id"], "the next import has an id of its own, not the undone one's")
        r = self.ines.post(f"/api/profiles/{pid}/imports/{a['import_id']}/undo", headers=H)   # a stale Undo of A
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "This import was undone already."))
        self.assertEqual(records.imports(self.db, pid), [b["import_id"]], "B is left as it was")
        at = next(e["at"] for e in self.history(pid)["imports"] if e["id"] == b["import_id"])
        r = self.ines.post(f"/api/profiles/{pid}/imports/{b['import_id']}/undo?at={at - 1}", headers=H)   # not the one asked
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(records.imports(self.db, pid), [b["import_id"]])
        r = self.ines.post(f"/api/profiles/{pid}/imports/{b['import_id']}/undo?at={at}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([(e["id"], e["state"]) for e in self.history(pid)["imports"]],
                         [(b["import_id"], "undone"), (a["import_id"], "undone")])

    def test_an_undo_racing_its_profiles_deletion(self):   # #542
        """The profile deleted between the import being read and its undo's transaction: refused as gone (404), not
        a failed insert (500)."""
        pid = self.profile()
        a = self.imported(pid, apple_files())
        real = history._entry

        def deleted_meanwhile(db, p, imp):
            out = real(db, p, imp)
            other = dbm.connect()
            try:
                prof.delete_profile(other, p)
            finally:
                other.close()
            return out
        history._entry = deleted_meanwhile
        try:
            r = self.ines.post(f"/api/profiles/{pid}/imports/{a['import_id']}/undo", headers=H)
        finally:
            history._entry = real
        self.assertEqual(r.status_code, 404, r.text)

    # ---------------------------------------------------------------- documents and raw files

    def test_raw_files_go_with_the_import(self):
        pid = self.profile()
        a = self.imported(pid, folder_files(FHIR, "fhir-export/"))
        up = a["upload_id"]
        docs = [d["url"] for d in self.state(pid)["data"][1]["details"].values() if isinstance(d, dict) and d.get("url")]
        self.assertTrue(docs)
        self.undo(pid, a["import_id"])
        self.assertEqual(self.db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "discarded")
        self.assertFalse(os.path.exists(uploads.folder(pid, up)))
        for url in docs:
            self.assertEqual(self.ines.get("/" + url.split("#")[0]).status_code, 404)

    def test_raw_files_kept_while_another_import_uses_them(self):
        pid = self.profile()
        first = self.imported(pid, folder_files(FHIR, "fhir-export/"))
        up = first["upload_id"]
        second = self.wait(pid, self.second_import(pid, up))   # the same upload imported again (not offered by the page)
        self.undo(pid, first["import_id"])
        self.assertEqual(self.db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "ready")
        self.assertTrue(os.listdir(uploads.folder(pid, up)))
        data = self.state(pid)["data"][1]
        urls = [d["url"] for d in data["details"].values() if isinstance(d, dict) and d.get("url")]
        self.assertTrue(urls)
        for url in urls:   # the second import's documents, stored in that upload, still open
            self.assertEqual(self.ines.get("/" + url.split("#")[0]).status_code, 200)
        self.undo(pid, second["import_id"])
        self.assertFalse(os.path.exists(uploads.folder(pid, up)))

    def second_import(self, pid, up):
        jid = jobs.submit(self.db, pid, up, self.uids["ines"])
        return jid

    # ---------------------------------------------------------------- by origin

    def test_setup_build_imports_are_refused(self):
        pid = self.profile()
        with open(os.path.join(SANGUITY, "data.json"), encoding="utf-8") as f:
            data = json.load(f)
        with dbm.transaction(self.db):
            iid = records.store(self.db, pid, data, "build")
        e = self.history(pid)["imports"][0]
        self.assertEqual((e["origin"], e["by"], e["can_undo"]), ("build", "setup build", False))
        self.assertIn("rebuild", e["note"])
        before = self.state(pid)
        r = self.ines.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H)
        self.assertEqual(r.status_code, 409)
        self.assertIn("setup build", r.json()["detail"])
        self.assertEqual(self.state(pid), before)

    def test_command_line_imports_undo_with_a_note(self):
        pid = self.profile()
        prof.import_dataset(self.db, pid, SANGUITY)
        e = self.history(pid)["imports"][0]
        self.assertEqual((e["origin"], e["by"], e["can_undo"]), ("dataset", "command line", True))
        self.assertIn("can't be brought back", e["note"])
        self.assertEqual(e["counts"]["events"], 5)
        self.undo(pid, e["id"])
        self.assertEqual(self.state(pid)["data"][0], 204)

    def test_undoing_a_dataset_import_deletes_what_it_was_loaded_from(self):   # #934
        """server.manage import of an export unpacks it into the profile's folder (imported/: its data.json holds every
        record, beside its documents and the phone's summary); undoing that import deletes it, and the watch data it
        brought is no longer shown, an upload's kept. A records file from before schema version 10 isn't kept once it's
        loaded; one an older version kept goes at the next start, and with an undo."""
        from server import export
        pid = self.profile()
        zpath = os.path.join(TMP, "export-934.zip")   # an export as Export everything writes it, with the phone's summary
        with zipfile.ZipFile(zpath, "w") as z:
            for root, _, names in os.walk(SANGUITY):
                for n in names:
                    z.write(os.path.join(root, n), os.path.relpath(os.path.join(root, n), SANGUITY).replace(os.sep, "/"))
            z.writestr("watch/daily.json", json.dumps(summary({"steps": {"2026-01-05": 4321}})))
        export.import_archive(self.db, pid, zpath)
        src = os.path.join(prof.profile_dir(pid), "imported")
        own = prof.imported_dir(pid, records.imports(self.db, pid)[0])   # its own folder in it (#945)
        self.assertTrue(all(os.path.isfile(os.path.join(own, n)) for n in ("data.json", "watch/daily.json")))
        self.assertRegex(" ".join(os.listdir(os.path.join(own, "documents", "3"))), r"^[0-9a-f]{32}\.pdf$")   # (#1401) no name on disk
        old = os.path.join(prof.profile_dir(pid), prof.MIGRATED)   # as a version before #934 left it
        crypto.write_file(old, json.dumps({"events": [{"id": 1, "t": "2020-01-01", "k": "visit", "title": "Old visit"}]}).encode())
        self.imported(pid, apple_files())   # an upload's watch data: kept beside the export's
        alone = self.profile()
        self.imported(alone, apple_files())
        steps = lambda w: dict(next((m["pts"] for m in w["metrics"] if m["key"] == "steps"), []))
        self.assertEqual(steps(self.state(pid)["watch"][1]).get("2026-01-05"), 4321)
        e = next(e for e in self.history(pid)["imports"] if e["origin"] == "dataset")
        self.undo(pid, e["id"])
        self.assertFalse(os.path.exists(src), "the unpacked export goes with its import")
        self.assertFalse(os.path.exists(old))
        self.assertFalse(os.path.exists(watch_store.side_path(pid)))
        self.assertIn("the copy of what it was loaded from", e["note"], "the history says so")
        after, mine = self.state(pid)["watch"][1], self.state(alone)["watch"][1]
        self.assertNotIn("2026-01-05", steps(after))
        self.assertEqual({m["key"]: m["pts"] for m in after["metrics"]}, {m["key"]: m["pts"] for m in mine["metrics"]},
                         "the upload's watch data, as it is without the export's")
        from server import backup
        path = backup.create(dest=os.path.join(TMP, "backups-934"))
        self.assertFalse([n for n in backup.verify(path)["files"] if n.startswith(f"profiles/{pid}/imported/")])
        # the records file from before schema version 10: loaded, then deleted, at the next start
        crypto.write_file(old, b"{}")
        crypto.write_file(prof.data_path(pid), json.dumps({"events": [{"id": 1, "t": "2020-01-01", "k": "visit", "title": "Old visit"}],
                                                           "details": {}, "labs": [], "costs": []}).encode())
        other = self.profile()
        crypto.write_file(prof.data_path(other), json.dumps({"events": [], "details": {}}).encode())
        self.assertEqual(prof.migrate_files(self.db), 1)   # (pid has imports: its data.json is taken as loaded already)
        for p in (old, prof.data_path(pid), prof.data_path(other), os.path.join(prof.profile_dir(other), prof.MIGRATED)):
            self.assertFalse(os.path.exists(p), p)

    def test_each_command_line_import_keeps_its_own_folder(self):   # #945
        """server.manage import of an export unpacked it into imported/, and a later one emptied that folder before its
        own import was saved (one that failed left the earlier import's documents without their files); a later import
        of a folder left the earlier export's there, its data.json holding every record, until that later import was
        undone. Now each export is unpacked into a folder of its import's own, imported/<import id>/: a later import
        replacing its records takes it away once it's saved (the watch data in it no longer shown), one that fails
        leaves it as it was, and undoing it deletes it; what an older version unpacked straight into imported/ goes
        with the next. A document keeps its id when the same export is loaded again."""
        from server import export
        pid = self.profile()
        zpath = os.path.join(TMP, "export-945.zip")
        with zipfile.ZipFile(zpath, "w") as z:
            for root, _, names in os.walk(SANGUITY):
                for n in names:
                    z.write(os.path.join(root, n), os.path.relpath(os.path.join(root, n), SANGUITY).replace(os.sep, "/"))
            z.writestr("watch/daily.json", json.dumps(summary({"steps": {"2026-01-05": 4321}})))
        base = os.path.join(prof.profile_dir(pid), "imported")
        os.makedirs(os.path.join(base, "documents"))   # as an older version unpacked an export, straight into imported/
        crypto.write_file(os.path.join(base, "data.json"), b'{"events": []}')
        docs = lambda: {crypto.dec(r["path"]): r["id"] for r in self.db.execute("SELECT id, path FROM documents WHERE profile_id=?", (pid,))}   # noqa: E731
        export.import_archive(self.db, pid, zpath)
        (a,) = records.imports(self.db, pid)
        self.assertEqual(sorted(os.listdir(base)), [str(a)], "its own folder, the older one's gone with it")
        first = docs()
        self.assertTrue(first and all(p.startswith(os.path.realpath(prof.imported_dir(pid, a)) + os.sep) for p in first), first)
        export.import_archive(self.db, pid, zpath)   # the same export again: it replaces the first, its own folder
        (b,) = records.imports(self.db, pid)
        self.assertEqual(sorted(os.listdir(base)), [str(b)])
        self.assertEqual(sorted(docs().values()), sorted(first.values()), "each document keeps its id")
        report = next(d for p, d in first.items() if p.endswith(".pdf"))   # (the export's one file: its scan.png isn't in it)
        self.assertEqual(self.ines.get(f"/api/profiles/{pid}/documents/{report}").status_code, 200)
        self.assertEqual(self.state(pid)["watch"][0], 200)
        real = export.restore

        def broken(*args, **kw):   # a load that fails once unpacked: the import before it stays as it was
            raise RuntimeError("the disk filled up")
        export.restore = broken
        try:
            with self.assertRaises(RuntimeError):
                export.import_archive(self.db, pid, zpath)
        finally:
            export.restore = real
        self.assertEqual((records.imports(self.db, pid), sorted(os.listdir(base))), ([b], [str(b)]))
        self.assertEqual(self.ines.get(f"/api/profiles/{pid}/documents/{report}").status_code, 200)
        for left in (prof.UNPACKING + "0a0b0c0d", "9999"):   # what a stop left: one half unpacked, one whose import is gone
            os.makedirs(os.path.join(base, left))
            crypto.write_file(os.path.join(base, left, "data.json"), b'{"events": []}')
        self.assertEqual(prof.sweep_imported(self.db), 2, "the start's sweep")
        self.assertEqual(sorted(os.listdir(base)), [str(b)])
        prof.import_dataset(self.db, pid, SANGUITY)   # a folder replacing its records: the export's folder goes
        self.assertFalse(os.listdir(base) if os.path.isdir(base) else [], "nothing of the export it replaced")
        self.assertEqual(self.state(pid)["watch"][0], 204, "nor the watch data in it")
        export.import_archive(self.db, pid, zpath)
        (c,) = records.imports(self.db, pid)
        self.undo(pid, c)
        self.assertFalse(os.path.exists(base), "undone, its folder goes")

    def test_undo_rolls_back_whole(self):
        pid = self.profile()
        a = self.imported(pid, apple_files())
        before = self.state(pid)
        real = activity.log

        def broken(*args, **kw):
            raise RuntimeError("the disk filled up")
        activity.log = broken
        try:
            with self.assertRaises(RuntimeError):
                history.undo(self.db, pid, a["import_id"], {"id": self.uids["ines"], "username": "ines"})
        finally:
            activity.log = real
        self.assertEqual(self.state(pid), before)
        self.assertTrue(os.path.isfile(watch_store.layer_path(pid, a["import_id"])))
        self.assertEqual(self.db.execute("SELECT state FROM uploads WHERE id=?", (a["upload_id"],)).fetchone()[0], "ready")

        def failing_rebuild(db, p, **kw):   # the watch step itself fails: its summary is put back
            raise OSError("no space left")
        real_rebuild, watch_store.rebuild = watch_store.rebuild, failing_rebuild
        try:
            with self.assertRaises(OSError):
                history.undo(self.db, pid, a["import_id"], {"id": self.uids["ines"], "username": "ines"})
        finally:
            watch_store.rebuild = real_rebuild
        self.assertEqual(self.state(pid), before)
        self.assertTrue(os.path.isfile(watch_store.layer_path(pid, a["import_id"])))
        self.assertEqual(records.imports(self.db, pid), [a["import_id"]])
        self.undo(pid, a["import_id"])   # and it can still be undone
        self.assertEqual(self.state(pid)["watch"][0], 204)

    # ---------------------------------------------------------------- what a stored row holds

    def test_an_undo_reads_a_lab_days_list_within_the_profile(self):
        """What a lab day lists is asked among its own profile's records."""
        lab = {"events": [{"id": 1, "t": "2026-03-02", "k": "lab", "title": "1 lab result", "sub": "Ferritin"},
                          {"id": 2, "t": "2026-03-02", "k": "labitem", "title": "Ferritin", "hidden": 1}],
               "details": {"1": {"type": "labday", "ids": [2]}, "2": {"type": "result", "rows": [["Ferritin", "41", "ng/mL", "", ""]]}}}
        def saved(pid):   # noqa: E306
            with dbm.transaction(self.db):
                iid = records.store(self.db, pid, lab, "upload", fmt="sanguity")
            return iid, [r[0] for r in self.db.execute("SELECT id FROM events WHERE import_id=? ORDER BY id", (iid,))]
        rows = lambda pid: [tuple(r) for r in self.db.execute(   # noqa: E731
            "SELECT id, profile_id, import_id, body, detail FROM events WHERE profile_id=? OR import_id IN (SELECT id FROM imports WHERE profile_id=?)", (pid, pid))]
        other, mine = self.profile(), self.profile()
        theirs = saved(other)
        before = rows(other), self.history(other)
        for ids in (theirs[1], [str(theirs[1][1]), True, 2 ** 70, 1.5, None, [theirs[1][1]]], {str(theirs[1][1]): 1}):
            with self.subTest(ids=ids):
                iid, (day, item) = saved(mine)
                self.db.execute("UPDATE events SET detail=? WHERE id=?", (crypto.enc(json.dumps({"type": "labday", "ids": ids})), day))
                records.forget(mine)
                self.undo(mine, iid)
                self.assertEqual((rows(other), self.history(other)), before)
                self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE id IN (?, ?)", (day, item)).fetchone()[0], 0)

    def test_a_lab_day_that_lists_one_result_many_times_is_undone(self):
        data = {"events": [{"id": 1, "t": "2026-03-02", "k": "lab", "title": "1 lab result", "sub": "Ferritin"},
                           {"id": 2, "t": "2026-03-02", "k": "labitem", "title": "Ferritin", "hidden": 1}],
                "details": {"1": {"type": "labday", "ids": [2] * 300_000}, "2": {"type": "result", "rows": [["Ferritin", "41", "ng/mL", "", ""]]}},
                "labs": [], "costs": []}
        pid = self.profile()
        j = self.imported(pid, {"README.txt": b"Sanguity export: a fictional one\n", "data.json": json.dumps(data).encode()})
        got = whole(self.ines, pid)
        day, item = (next(e["id"] for e in got["events"] if e["k"] == k) for k in ("lab", "labitem"))
        self.assertEqual(got["details"][str(day)]["ids"], [item])
        self.undo(pid, j["import_id"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        for ids in ([item] * 300_000, list(range(10 ** 6, 10 ** 6 + 300_000))):   # (as a row saved before may have it)
            with dbm.transaction(self.db):
                iid = records.store(self.db, pid, data, "upload", fmt="sanguity")
            day = self.db.execute("SELECT MIN(id) FROM events WHERE import_id=?", (iid,)).fetchone()[0]
            self.db.execute("UPDATE events SET detail=? WHERE id=?", (crypto.enc(json.dumps({"type": "labday", "ids": ids})), day))
            records.forget(pid)
            self.undo(pid, iid)

    LAB = {"date": "2026-08-12", "test": "Ferritin", "value": "41", "unit": "ng/mL", "range": "15-150"}

    def spoiled(self, pid, iid, table="results", col="body", how=None, rid=0):
        """One stored row of import iid with its text cut by a character, or as how(text) makes it. Returns what mends it."""
        rid, was = self.db.execute(f"SELECT id, {col} FROM {table} WHERE {'id' if table == 'imports' else 'import_id'}=? AND {col} IS NOT NULL AND id >= ? ORDER BY id", (iid, rid)).fetchone()
        def put(v):   # noqa: E306
            self.db.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (v, rid))
            records.forget(pid)
        put(how(was) if how else was[:-1])
        with self.assertRaises(ValueError):
            records.page(self.db, pid)
        return lambda: put(was)

    def test_undo_where_a_stored_row_cant_be_read(self):
        """The records are put together again without the import before it goes for good: refused with all of it kept where that
        doesn't help, done where it does."""
        lab = lambda name: {"events": [], "labs": [{"name": name, "unit": "ng/mL", "pts": [["2026-03-01", 41]]}]}   # noqa: E731
        for how in (None, lambda was: crypto.enc("[")):
            pid = self.profile()
            sound = self.typed(pid, [{"kind": "document", "date": "2026-07-01", "title": "Referral letter", "file": 1}])
            with dbm.transaction(self.db):
                plain, odd = (records.store(self.db, pid, lab(n), "manual", fmt="manual") for n in ("Ferritin", "Iron"))
            before = [self.kept(pid, i) for i in (sound, plain, odd)]
            self.spoiled(pid, odd, how=how)
            for iid in (sound, plain):
                self.assertEqual(self.undo(pid, iid, status=409)["detail"],
                                 "The records still can't be shown without this import, so nothing was removed.")
            self.assertEqual([self.kept(pid, i) for i in (sound, plain, odd)], before)
            self.assertEqual(self.undo(pid, odd)["state"], "undone")
            self.assertEqual([s["name"] for s in json.loads(records.served(self.db, pid))["labs"]], ["Ferritin"])
            self.assertEqual(self.kept(pid, sound), before[0])
            self.undo(pid, sound)   # (asked as ever again)

    def test_undo_of_an_import_with_any_row_that_cant_be_read(self):
        """Each of an import's own rows, typed in or uploaded: listed in the history still, and undone. One the key doesn't
        open is no such case: refused, all kept."""
        items, rows = [{"kind": "document", "date": "2026-07-01", "title": "Referral letter", "file": 1}], [self.LAB]
        for table, col in (("events", "body"), ("events", "detail"), ("series", "body"), ("results", "body"), ("imports", "meta")):
            for how in ("typed", "uploaded"):
                with self.subTest(table=table, col=col, how=how):
                    pid = self.profile()
                    iid = self.typed(pid, items, rows=rows) if how == "typed" else self.imported(pid, folder_files(FHIR))["import_id"]
                    self.spoiled(pid, iid, table, col)
                    self.assertEqual([e["state"] for e in self.history(pid)["imports"]], ["active"])
                    self.undo(pid, iid)
                    self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        pid = self.profile()
        iid = self.typed(pid, items, rows=rows)
        before = self.kept(pid, iid)
        good = self.db.execute("SELECT body FROM results WHERE import_id=?", (iid,)).fetchone()[0]
        self.db.execute("UPDATE results SET body=? WHERE import_id=?", (good[:-6] + ("AAAAAA" if good[-6:] != "AAAAAA" else "BBBBBB"), iid))
        records.forget(pid)
        with self.assertRaises(crypto.KeyError_):
            history.undo(self.db, pid, iid, {"id": self.uids["ines"], "username": "ines"})
        self.assertEqual(self.kept(pid, iid), before)

    def test_undo_asks_what_names_a_document_where_a_row_cant_be_read(self):
        """A bill, another import's payment or record, or a merge with one names the import's document: refused as ever, its
        file kept, whichever row can't be read."""
        doc = {"kind": "document", "date": "2027-02-01", "title": "Bill: Harbor Imaging", "file": 1}
        def bill(pid, iid, eid):   # noqa: E306
            r = self.ines.post(f"/api/profiles/{pid}/costs/bills", headers=H, json={
                "service": "2027-02-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "file_import": iid})
            self.assertEqual(r.status_code, 201, r.text)
        def key(eid):   # noqa: E306
            return edits.keys_of(records.body_of(self.db.execute("SELECT body FROM events WHERE id=?", (eid,)).fetchone()[0]))[0]
        def other(pid, data):   # noqa: E306
            with dbm.transaction(self.db):
                return records.store(self.db, pid, {"events": [], **data}, "upload", fmt="csv")
        def payment(pid, iid, eid):   # noqa: E306
            other(pid, {"outOfPocket": {"payments": [{"d": "2027-02-01", "payee": "Harbor", "amount": 5, "key": "csv:1", "receipt": key(eid)}]}})
        def link(pid, iid, eid):   # noqa: E306
            url = json.loads(crypto.dec(self.db.execute("SELECT detail FROM events WHERE id=?", (eid,)).fetchone()[0]))["url"]
            other(pid, {"events": [{"id": 1, "t": "2027-02-02", "k": "document", "title": "The same", "key": "csv:2"}], "details": {"1": {"type": "file", "url": url, "ext": "pdf"}}})
        def merge(pid, iid, eid):   # noqa: E306
            other(pid, {"events": [{"id": 1, "t": "2027-02-01", "k": "document", "title": "Another", "key": "csv:3"}], "details": {"1": {"type": "file"}}})
            theirs = self.db.execute("SELECT MAX(id) FROM events WHERE profile_id=?", (pid,)).fetchone()[0]
            r = self.ines.post(f"/api/profiles/{pid}/edits", json={"event": theirs, "action": "merge", "other": eid}, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
        for name, make, said in (("bill", bill, history.UNDO_BILL), ("payment", payment, history.UNDO_RECEIPT), ("link", link, history.UNDO_LINKED),
                                 ("merge", merge, history.UNDO_MERGED)):
            for table, col in (("results", "body"), ("events", "body"), ("events", "detail")):
                with self.subTest(name=name, table=table, col=col):
                    pid = self.profile()
                    iid = self.typed(pid, [doc], rows=[self.LAB])
                    eid = next(e["id"] for e in json.loads(records.served(self.db, pid))["events"] if e["k"] == "document")
                    make(pid, iid, eid)
                    before = self.kept(pid, iid)
                    self.assertEqual((before["active"], before["files"]), (["active"], [True]))
                    sound = self.undo(pid, iid, status=409)["detail"]
                    self.assertTrue(sound.endswith(said[2:]), sound)
                    mend = self.spoiled(pid, iid, table, col, rid=eid if table == "events" else 0)   # (the document's own)
                    self.assertIn(self.undo(pid, iid, status=409)["detail"],
                                  (said.format('Its document "Bill: Harbor Imaging"'), said.format("One of its documents")))
                    self.assertEqual(self.kept(pid, iid), before)
                    mend()
                    self.assertEqual(self.undo(pid, iid, status=409)["detail"], sound)

    def test_undo_asks_of_a_document_whose_record_gives_no_key(self):
        """Neither its body nor a hash says its key: held by a bill that names a key no record left has, and not by one that
        names another's."""
        def bill(pid, iid):   # noqa: E306
            r = self.ines.post(f"/api/profiles/{pid}/costs/bills", headers=H, json={
                "service": "2027-02-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "file_import": iid})
            self.assertEqual(r.status_code, 201, r.text)
        doc = {"kind": "document", "date": "2027-02-01", "title": "Bill: Harbor Imaging", "file": 1}
        for of in ("its own", "another's"):
            with self.subTest(of=of):
                pid = self.profile()
                iid, other = self.typed(pid, [doc]), self.typed(pid, [{**doc, "title": "Another"}], data=TYPED_PDF + b"\n")
                bill(pid, iid if of == "its own" else other)
                (eid,) = self.db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchone()
                self.db.execute("UPDATE events SET key_hash='' WHERE id=?", (eid,))
                before = self.kept(pid, iid)
                self.spoiled(pid, iid, "events", "body")
                if of == "its own":
                    self.assertEqual(self.undo(pid, iid, status=409)["detail"], history.UNDO_BILL.format("One of its documents"))
                    self.assertEqual(self.kept(pid, iid), before)
                else:
                    self.undo(pid, iid)
                    self.assertEqual(self.kept(pid, other)["files"], [True])

    def test_a_record_of_another_import_that_says_it_has_a_documents_keys(self):
        """The app's own name for a record's keys (edits.IDENT), in a file: the bill's document is still its import's."""
        pid = self.profile()
        iid = self.sent(pid, {**BASE, "events": [{"id": 1, "t": "2025-07-01T09:00:00", "k": "letter", "title": "Letter (fictional)", "sub": "", "key": "d:1"}],
                              "labs": [], "details": {"1": {"type": "file", "url": "documents/a/letter.pdf"}},
                              "costBills": [{"service": "2025-07-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "file": "d:1"}]},
                        files={"documents/a/letter.pdf": TYPED_PDF})["import_id"]
        self.sent(pid, {**BASE, "events": [{"id": 1, "t": "2025-08-01", "k": "visit", "title": "Visit (fictional)", "sub": "", "key": "v:1", edits.IDENT: ["d:1"]}], "labs": []})
        before = self.kept(pid, iid)
        self.assertEqual(self.undo(pid, iid, status=409)["detail"], history.UNDO_BILL.format('Its document "Letter (fictional)"'))
        self.spoiled(pid, iid, "events", "detail")
        self.assertEqual(self.undo(pid, iid, status=409)["detail"], history.UNDO_BILL.format('Its document "Letter (fictional)"'))
        self.assertEqual(self.kept(pid, iid)["files"], before["files"])

    # ---------------------------------------------------------------- a document something else still uses (#1861)

    def typed(self, pid, items, name="file.pdf", data=TYPED_PDF, rows=()):
        """Records typed in (routes_manual), a document's or a receipt's file sent first as an upload: the import's id."""
        up = self.upload(pid, {name: data})
        items = [{**x, "upload": str(up), "file": name} if x.get("file") else x for x in items]
        r = self.ines.post(f"/api/profiles/{pid}/manual", json={"save": True, "keep_duplicates": True, "items": items, "rows": [*rows]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["import_id"]

    def kept(self, pid, iid):
        """What an undo refused must leave: the import, its records, its documents and their files."""
        docs = self.db.execute("SELECT id, path FROM documents WHERE import_id=?", (iid,)).fetchall()
        return {"active": [e["state"] for e in self.history(pid)["imports"] if e["id"] == iid],
                "events": self.db.execute("SELECT COUNT(*) FROM events WHERE import_id=?", (iid,)).fetchone()[0],
                "docs": sorted(d["id"] for d in docs),
                "files": [os.path.isfile(crypto.dec(d["path"])) for d in docs]}

    def test_undo_refused_while_a_bill_on_costs_names_its_document(self):   # #1861
        pid = self.profile()
        iid = self.typed(pid, [{"kind": "document", "date": "2027-02-01", "title": "Bill: Harbor Imaging", "file": 1}])
        r = self.ines.post(f"/api/profiles/{pid}/costs/bills", headers=H, json={
            "service": "2027-02-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "file_import": iid})
        self.assertEqual(r.status_code, 201, r.text)
        before = self.kept(pid, iid)
        self.assertEqual((before["active"], before["files"]), (["active"], [True]))
        detail = self.undo(pid, iid, status=409)["detail"]
        self.assertEqual(detail, 'Its document "Bill: Harbor Imaging" is the file of a bill on Costs, so this import '
                                 "can't be undone. Take the file off that bill on Costs first.")
        self.assertEqual(self.kept(pid, iid), before)
        with self.assertRaises(history.Refused):   # every caller, not only the route
            history.undo(self.db, pid, iid, {"id": self.uids["ines"], "username": "ines"})
        self.assertEqual(self.kept(pid, iid), before)
        bill = self.ines.get(f"/api/profiles/{pid}/data").json()["oop"]["bills"][0]
        r = self.ines.put(f"/api/profiles/{pid}/costs/bills/{bill['id']}", headers=H, json={
            "service": "2027-02-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "drop_file": True, "was": bill["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.undo(pid, iid)   # its file taken off the bill: undone
        self.assertEqual(self.kept(pid, iid), {"active": ["undone"], "events": 0, "docs": [], "files": []})

    def test_a_payment_and_its_receipt_typed_together_undo_together(self):
        pid = self.profile()
        iid = self.typed(pid, [{"kind": "payment", "date": "2026-05-03", "payee": "Lakeside Clinic (fictional)",
                                "amount": "$45.00", "file": 1}], name="receipt.pdf")
        (doc,) = self.kept(pid, iid)["docs"]
        self.assertEqual({d["doc"]: d["delete"] for d in documents.listing(self.db, pid)["docs"]}[doc], "bill")   # a receipt
        self.undo(pid, iid)
        self.assertEqual(self.kept(pid, iid), {"active": ["undone"], "events": 0, "docs": [], "files": []})

    def test_a_receipt_lent_to_the_same_payment_counted_instead_doesnt_hold_its_undo(self):
        """The same payment typed in twice, the later with its receipt: the earlier one is counted and shows that
        receipt (oop._same_payments). Undoing the later takes the receipt off it; nothing is left naming a lost file."""
        pid = self.profile()
        pay = {"kind": "payment", "date": "2026-05-03", "payee": "Lakeside Clinic (fictional)", "amount": "$45.00"}
        first = self.typed(pid, [pay])
        later = self.typed(pid, [{**pay, "file": 1}], name="receipt.pdf")
        (doc,) = self.kept(pid, later)["docs"]
        pays = {p["imp"]: p for p in self.ines.get(f"/api/profiles/{pid}/data").json()["oop"]["payments"]}
        self.assertEqual((pays[later]["dup"], pays[first]["receipt"]), (pays[first]["i"], pays[later]["receipt"]))
        self.assertIsNotNone(pays[first]["receipt"])
        self.undo(pid, later)
        self.assertEqual(self.kept(pid, later), {"active": ["undone"], "events": 0, "docs": [], "files": []})
        self.assertIsNone(self.ines.get(f"/api/profiles/{pid}/data").json()["oop"]["payments"][0]["receipt"])

    def test_undo_refused_while_a_record_of_another_import_links_its_document(self):
        """No route links a record to another import's document today (test_documents_add's
        test_a_record_of_another_import_linking_it); were one to (a record written so here), Undo refuses as Delete does."""
        pid = self.profile()
        iid = self.typed(pid, [{"kind": "document", "date": "2026-07-01", "title": "Referral letter", "file": 1}])
        url = json.loads(crypto.dec(self.db.execute("SELECT detail FROM events WHERE import_id=?", (iid,)).fetchone()["detail"]))["url"]
        with dbm.transaction(self.db):
            other = records.store(self.db, pid, {"events": [{"id": 1, "t": "2026-07-04T09:00:00", "k": "visit", "title": "Visit (fictional)"}],
                                                 "details": {"1": {"type": "file", "url": url}}, "labs": [], "costs": []}, "manual", fmt="manual")
        before = self.kept(pid, iid)
        detail = self.undo(pid, iid, status=409)["detail"]
        self.assertEqual(detail, 'Its document "Referral letter" is also attached to a record that came another way, so '
                                 "this import can't be undone. Undo the import that brought that record first.")
        self.assertEqual(self.kept(pid, iid), before)
        self.undo(pid, other)   # the record linking it undone first: then it can be
        self.undo(pid, iid)
        self.assertEqual(self.kept(pid, iid)["docs"], [])

    def test_a_bill_saved_meanwhile_is_found_under_the_lock(self):   # asked again in the undo's transaction
        pid = self.profile()
        iid = self.typed(pid, [{"kind": "document", "date": "2027-03-01", "title": "Bill: meanwhile", "file": 1}])
        real, calls = history.in_use, []

        def stale(db, p, i):   # the first ask read before the bill was saved
            calls.append(1)
            if len(calls) == 1:
                r = self.ines.post(f"/api/profiles/{pid}/costs/bills", headers=H, json={
                    "service": "2027-03-01", "provider": "Harbor Imaging (fictional)", "amount": 75, "file_import": iid})
                self.assertEqual(r.status_code, 201, r.text)
                return None
            return real(db, p, i)
        before = self.kept(pid, iid)
        with unittest.mock.patch.object(history, "in_use", stale):   # weakened: a race
            self.undo(pid, iid, status=409)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.kept(pid, iid), before)


    def test_a_lone_surrogate_in_a_records_text_is_kept_as_a_replacement_character(self):   # #1892
        """A file whose text holds a lone surrogate escape (a portal's message cut mid-emoji) imports: the half character
        is stored as U+FFFD, and a whole one escaped as its pair stays the character it was."""
        pid = self.profile()
        cond = lambda i, text: {"resource": {"resourceType": "Condition", "id": f"c{i}", "recordedDate": "2025-03-04",  # noqa: E731
                                             "clinicalStatus": {"coding": [{"code": "active"}]}, "code": {"text": text}}}
        bundle = {"resourceType": "Bundle", "type": "collection",
                  "entry": [cond(1, "Asthma \ud83d"), cond(2, "Hay fever \ud83d\ude00 \ude00 dust")]}
        job = self.imported(pid, {"b.json": json.dumps(bundle).encode()})
        self.assertEqual(job["state"], "done")
        text = json.dumps(whole(self.ines, pid), ensure_ascii=False)
        self.assertIn("Asthma \ufffd", text)
        self.assertIn("Hay fever \U0001f600 \ufffd dust", text)

    def test_a_lone_surrogate_in_records_stored_another_way_is_a_replacement_character(self):   # #1892
        """records.store, as a data.json's load and a source's pull call it: a lone surrogate in a record's text, its
        details and the import's meta is stored as U+FFFD, the load not failed."""
        pid = self.profile()
        with dbm.transaction(self.db):
            records.store(self.db, pid, {"events": [{"id": 1, "t": "2026-07-04T09:00:00", "k": "visit", "title": "Visit \ud83d"}],
                                         "details": {"1": {"type": "visit", "notes": "cut \udfff off"}}, "labs": [], "costs": [],
                                         "source": "Portal \ud800"}, "dataset")
        data = whole(self.ines, pid)
        (e,) = data["events"]
        self.assertEqual(e["title"], "Visit \ufffd")
        self.assertEqual(data["details"][str(e["id"])]["notes"], "cut \ufffd off")
        self.assertEqual(data["source"], "Portal \ufffd")

    def test_undo_where_a_row_holds_another_kind_of_value(self):
        """As above, of a row that opens but holds a list, a number or a text where an object is kept."""
        rows = [(t, t, col, "profile_id") for t in brought.TABLES for col in sorted(rowprint.sealed(t)) if col in ("value", "body")]
        for table, of, col, by in (*rows, ("note", "imports", "note", "id"), ("summary", "jobs", "summary", "import_id")):
            for odd in ("[1]", "5", '"x"', '{"brought": [1], "hung": 5, "counts": [2], "series": [1]}'):
                with self.subTest(table=table, col=col, odd=odd):
                    pid, _ = self.there_before()
                    iid = self.sent(pid, {**BASE, "events": [EXTRA], "corrections": BROUGHT, "medEntries": [{"key": "fictionamide", "own": False, "hidden": True, "at": 6}],
                                          "supply": [{"med": "fictionamide", "name": "Fictionamide", "off": True, "at": 7}]})["import_id"]
                    r = self.db.execute(f"SELECT id FROM {of} WHERE {by}=? AND {col} IS NOT NULL ORDER BY id DESC",
                                        (pid if by == "profile_id" else iid,)).fetchone()
                    self.db.execute(f"UPDATE {of} SET {col}=? WHERE id=?", (crypto.enc(odd), r["id"]))
                    records.forget(pid)
                    self.assertIn(iid, [e["id"] for e in self.history(pid)["imports"]])
                    r2 = self.ines.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H)
                    self.assertIn(r2.status_code, (200, 409), r2.text[:200])
                    if of not in ("imports", "jobs"):
                        self.assertIsNotNone(self.db.execute(f"SELECT 1 FROM {of} WHERE id=?", (r["id"],)).fetchone())

    def test_undo_where_only_the_counts_of_what_was_noted_cant_be_read(self):
        """The corrections noted are taken back all the same, and the log says that a part couldn't be read."""
        for odd in (5, [1], {"edits": 5}, {"edits": {"1": "x"}}):
            with self.subTest(odd=odd):
                pid, _ = self.there_before()
                before = self.corrected(pid)
                iid = self.sent(pid, {**BASE, "events": BASE["events"] + [EXTRA], "corrections": BROUGHT})["import_id"]
                note = records._dec(self.db.execute("SELECT note FROM imports WHERE id=?", (iid,)).fetchone()[0])
                self.db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({**note, "counts": odd}), iid))
                with self.assertLogs("sanguity.brought", "WARNING"):
                    self.undo(pid, iid)
                self.assertEqual(self.corrected(pid)["edits"], before["edits"])

    def test_a_correction_brought_here_keeps_nothing_of_what_it_moved_there(self):
        """What a rename took along (moved) names rows of the install it was made on: no correction brought here keeps it, and
        each can be undone."""
        pid, _ = self.there_before(own=False)
        odd = {"reminders": [[1, "a", "b"]], "entries": 5}
        sent = [{**e, "value": {**e["value"], "moved": odd}} for e in BROUGHT["edits"]]
        self.sent(pid, {**BASE, "corrections": {"edits": sent}})
        rows = self.db.execute("SELECT id, action, value FROM edits WHERE profile_id=? ORDER BY id", (pid,)).fetchall()
        self.assertGreaterEqual({r["action"] for r in rows}, {"hide", "rename", "date", "merge", "kind_rule"})
        for r in rows:
            with self.subTest(r["action"]):
                self.assertNotIn("moved", records._dec(r["value"]))
                got = self.ines.delete(f"/api/profiles/{pid}/edits/{r['id']}", headers=H)
                self.assertIn(got.status_code, (200, 404), got.text[:200])   # (404: gone with its rule)

    # ---------------------------------------------------------------- the corrections an export brought

    TABLES = ("edits", "same_results", "cost_marks", "look_marks", "labmaps", "labmap_changes", "csv_maps", "unit_choices")

    def sent(self, pid, data, c=None, files=None, reviews=None):
        """An export's data.json uploaded and saved as the page's Save does, what the profile has already left out. reviews:
        a list its review is added to."""
        c = c or self.ines
        up = self.upload(pid, {"data.json": json.dumps(data).encode(), **(files or {})})
        jid = c.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H).json()["id"]
        end = time.time() + 30
        while time.time() < end:
            j = c.get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] == "preview":
                if reviews is not None:
                    reviews.append(j)
                self.assertEqual(c.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={"keep": []}, headers=H).status_code, 202)
            elif j["state"] in ("done", "failed", "discarded"):
                self.assertEqual(j["state"], "done", j)
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} didn't finish")

    def corrected(self, pid):
        """The records as the page is served them, and the rows of every kind of correction, opened."""
        rows = {t: [{k: v for k, v in rowprint.opened(t, dict(r)).items() if k != "used"}
                    for r in self.db.execute(f"SELECT * FROM {t} WHERE profile_id=? ORDER BY id", (pid,))] for t in self.TABLES}
        return {"served": json.loads(records.served(self.db, pid)), **rows}

    def there_before(self, own=True):
        """A profile with BASE's records; own: with a correction, a decision and a mark of the person's own. -> it, {key: event id}"""
        pid = self.profile()
        self.sent(pid, BASE)
        ids = {records._dec(r["body"])["key"]: r["id"] for r in self.db.execute("SELECT id, body FROM events WHERE profile_id=?", (pid,))}
        with dbm.transaction(self.db):
            if own:
                edits.add(self.db, pid, self.uids["ines"], "rename", ids["f:v2"], title="My own title")
                crossmatch.decide(self.db, pid, self.uids["ines"], "f:three", "f:four", True, [])
                oop.set_mark(self.db, pid, self.uids["ines"], "pay:h:mine", hsa="FSA")
        return pid, ids

    def titles(self, pid):
        return {e["title"]: e["k"] for e in json.loads(records.served(self.db, pid))["events"]}

    def test_undo_takes_back_the_corrections_an_export_brought(self):
        for what, more in (("with a new record", [EXTRA]), ("with nothing else new", [])):
            with self.subTest(what):
                pid, _ = self.there_before()
                before = self.corrected(pid)
                j = self.sent(pid, {**BASE, "events": BASE["events"] + more, "corrections": BROUGHT})
                self.assertIsNotNone(j["import_id"], "something to undo")
                now, titles = self.corrected(pid), self.titles(pid)
                self.assertNotIn("Annual physical (fictional)", titles)
                self.assertNotIn("Second desk (fictional)", titles, "merged")
                self.assertEqual((titles["My own title"], titles["Otheramide 5 mg tablet"], titles["Results letter (fictional)"]), ("visit", "med", "contact"))
                self.assertIn("2020-01-01T09:00:00", [e["t"] for e in now["served"]["events"]])
                for t in self.TABLES:
                    self.assertGreater(len(now[t]), len(before[t]), t)
                self.undo(pid, j["import_id"])
                self.assertEqual(self.corrected(pid), before)

    def test_undo_by_another_member_takes_them_back_too(self):
        pid, _ = self.there_before()
        self.db.execute("UPDATE memberships SET role='editor' WHERE user_id=? AND profile_id=?", (self.uids["tomas"], pid))
        before = self.corrected(pid)
        j = self.sent(pid, {**BASE, "corrections": BROUGHT})
        self.undo(pid, j["import_id"], self.tomas)
        self.assertEqual(self.corrected(pid), before)

    def test_the_corrections_undo_takes_back_are_counted_for_its_question(self):
        """On the saved job and its Import history entry; none for an import that brought none."""
        pid, _ = self.there_before()
        (base,) = self.history(pid)["imports"]
        self.assertNotIn("takes_back", base)
        j = self.sent(pid, {**BASE, "corrections": BROUGHT})
        e = next(e for e in self.history(pid)["imports"] if e["id"] == j["import_id"])
        self.assertEqual((j["takes_back"], e["takes_back"]), (j["restored"]["corrections"],) * 2)
        self.undo(pid, j["import_id"])
        j = self.sent(pid, {**BASE, "corrections": {"refiled": BROUGHT["refiled"]}})
        self.assertEqual(j["takes_back"], 1, "a lab re-filed alone")

    def page(self, expr):
        """expr, with the import card's restoredLine and undoAsks as import-jobs.js has them, a node its text."""
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            js = f.read()
        cut = lambda a, b: js[js.index(a):js.index(b, js.index(a))]   # noqa: E731
        return page_js(expr, [], "var node = (t, a) => a.text, EXTRA = [], importCounts = () => 'No records', day = t => t.slice(0, 10);"
                       + cut("  const plural = ", "  // a time's day") + cut("  const RESTORED = ", "  // (visit-prep 8) the uploader's own")
                       + cut("  function undoAsks(e) {", "  /* an import saved or undone"))

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: the page's own words, in node; skipped only off CI
    def test_the_page_says_the_corrections_go_with_the_undo_and_the_rest_stays(self):
        review, saved, old, alone, none = self.page("""[restoredLine({corrections: 1, journal: 2}, false), restoredLine({corrections: 2, journal: 1}, true, true),
            restoredLine({corrections: 2, journal: 1}, true, false), restoredLine({corrections: 2}, true, true), restoredLine({journal: 1, prepOwn: 3}, true, true)]""")
        self.assertTrue(review.endswith("; undoing the import keeps them, but for the correction, which goes with it unless it was changed since."), review)
        self.assertTrue(saved.endswith("and undoing this import keeps them, but for the corrections, which go with it unless they were changed since."), saved)
        self.assertTrue(old.endswith("They belong to the profile, so undoing this import keeps them."), old)
        self.assertTrue(alone.endswith("undoing this import takes them back, unless changed since."), alone)
        self.assertEqual(none, "Put back from the export: 1 journal entry. They belong to the profile, so undoing this import keeps them.")
        asks = self.page("[3, 1, undefined].map(n => undoAsks({label: 'Sanguity export', counts: {}, takes_back: n}))")
        self.assertIn(" The 3 corrections it brought go too, but for any changed since.", asks[0])
        self.assertIn(" The correction it brought goes too, unless it was changed since.", asks[1])
        self.assertNotIn("correction", asks[2])
        meds, both = self.page("[[0, 1], [2, 3]].map(([n, m]) => undoAsks({label: 'Sanguity export', counts: {}, takes_back: n, takes_back_meds: m}))")
        self.assertIn(" The change to a medication it brought goes too, unless it was changed since.", meds)
        self.assertIn(" The 2 corrections and 3 changes to medications it brought go too, but for any changed since.", both)
        lines = self.page("""[restoredLine({corrections: 2, medEntries: 2, supply: 1}, false, true, 2), restoredLine({medEntries: 1}, true, false, 1),
            restoredLine({medEntries: 1}, false, true, 1)]""")
        self.assertTrue(lines[2].endswith("What this profile has already is left as it is; undoing the import takes back what it put in, unless changed since."), lines[2])
        self.assertTrue(lines[0].endswith("undoing the import keeps them, but for the corrections and the changes to medications, which go with it unless they were changed since."), lines[0])
        self.assertTrue(lines[1].endswith("undoing this import takes it back, unless changed since."), lines[1])

    def review(self, pid, data):
        """The review's report of an export's data.json, not saved."""
        up = self.upload(pid, {"data.json": json.dumps(data).encode()})
        jid = self.ines.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H).json()["id"]
        end = time.time() + 30
        while time.time() < end:
            j = self.ines.get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] in ("preview", "failed"):
                self.assertEqual(j["state"], "preview", j)
                self.assertEqual(self.ines.post(f"/api/profiles/{pid}/jobs/{jid}/discard", headers=H).status_code, 200)
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} wasn't ready")

    def test_the_review_names_the_records_an_exports_corrections_change(self):
        """Those that change a record the profile has, the file holding it too or not; not one the profile corrected itself."""
        pid, _ = self.there_before()
        got = self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": BROUGHT})["corrects"]
        self.assertEqual(got, {"n": 5, "items": [
            {"do": "hide", "title": "Annual physical (fictional)", "t": "2025-04-01T09:00:00"},
            {"do": "merge", "title": "Second desk (fictional)", "t": "2025-04-13T10:00:00", "to": "First desk (fictional)"},
            {"do": "date", "title": "Clinic visit (fictional)", "t": "2025-04-12T09:05:00", "to": "2020-01-01T09:00:00"},
            {"do": "rename", "title": "Fictionamide 10 mg tablet", "t": "2025-04-20", "to": "Otheramide 5 mg tablet"},
            {"do": "refiled", "title": "HGB-X", "to": "Hemoglobin"}]})
        whole_file = self.review(pid, {**BASE, "corrections": BROUGHT})["corrects"]   # the file's own letter, moved by its rule, too
        self.assertEqual((whole_file["n"], [x["do"] for x in whole_file["items"]]), (6, ["hide", "merge", "date", "kind_rule", "rename"]))
        self.sent(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": BROUGHT})
        self.assertNotIn("corrects", self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": BROUGHT}), "all here now")

    def test_the_review_names_the_results_marks_and_rules_that_reach_the_profile(self):
        pid, _ = self.there_before()
        raw = records.assemble(self.db, pid, raw=True)
        hgb, hgbx = (crossmatch.point_key(s, s["pts"][0]) for s in sorted(raw["labs"], key=lambda s: s["key"]))
        imp = next(iter(raw["imports"].values()))
        rule = {"k": "contact", "from": "letter", "title": "results letter (fictional)", "source": edits.source_of(imp), "label": "Fictional"}
        far = {"was": {"t": "2025-04-01T09:00:00", "name": "Hemoglobin"}, "day": "2025-04-03", "days": 2, "mins": 0}
        got = self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {
            "edits": [{"action": "kind_rule", "key": "rule:own", "value": rule, "at": 1}, {"action": "result_day", "key": hgb, "value": far, "at": 2},
                      {"action": "hide", "key": "f:nowhere", "value": {}, "at": 3}],
            "same": [{"a": hgb, "b": hgbx, "same": True, "at": 4}], "marks": [{"key": "f:v3", "value": {"hsa": "HSA"}, "at": 5}]}})["corrects"]
        self.assertEqual(got, {"n": 4, "items": [
            {"do": "same", "title": "HGB-X", "t": "2025-05-01T09:00:00"},
            {"do": "result_day", "title": "Hemoglobin", "t": "2025-04-01T09:00:00", "to": "2025-04-03T09:00:00"},
            {"do": "kind_rule", "title": "results letter (fictional)", "to": "contact", "n": 1},
            {"do": "mark", "title": "Clinic visit (fictional)", "t": "2025-04-12T09:05:00"}]})

    def test_the_review_names_a_unit_choice_that_reaches_the_profiles_labs(self):
        """Joined as the same unit, or kept a chart of its own; not one already chosen here, nor of a test not here."""
        titer = lambda unit, day: {"name": "Fictional titer", "unit": unit, "key": f"f:{unit}", "panel": "P",   # noqa: E731
                                   "pts": [[f"2025-04-0{day}T09:00:00", 13.5, 12, 16, "", "13.5"]]}
        pid = self.profile()
        self.sent(pid, {**BASE, "labs": [titer("AU/mL", 1), titer("BAU/mL", 2)]})
        choice = lambda **x: {"test": "Fictional titer", "unit": "BAU/mL", "loinc": None, "choice": "alias", "to_unit": "AU/mL", "at": 1, **x}   # noqa: E731
        review = lambda *units: self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {   # noqa: E731
            "edits": [BROUGHT["edits"][0]], "units": list(units)}})["corrects"]
        got = review(choice(), choice(test="Nowhere"))
        self.assertEqual((got["n"], got["items"][0]), (2, {"do": "unit_alias", "title": "Fictional titer", "unit": "BAU/mL", "to": "AU/mL"}))
        self.assertEqual(review(choice(choice="apart"))["items"][0], {"do": "unit_apart", "title": "Fictional titer", "unit": "BAU/mL", "to": "AU/mL"})
        old_name = self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {"units": [choice(test="New titer")], "refiled": [
            {"key": f"f:{u}", "name": "Fictional titer", "unit": u, "as": "New titer"} for u in ("AU/mL", "BAU/mL")]}})["corrects"]
        self.assertEqual((old_name["n"], old_name["items"][0]), (3, {"do": "unit_alias", "title": "New titer", "unit": "BAU/mL", "to": "AU/mL"}), "under the test the file charts it under")
        with dbm.transaction(self.db):
            self.db.execute(
                "INSERT INTO unit_choices(profile_id, lookup, value, used, created) VALUES(?, ?, ?, 0, 1)",
                (pid, unitchoices.lookup("Fictional titer", None, "BAU/mL"), records._enc({"choice": "apart", "to_unit": "AU/mL"})))
        self.assertEqual(review(choice())["n"], 1, "the hide alone")

    def meds_now(self, pid):
        """The medications as served, the rows of their changes and supply settings, and the day each reminder ends."""
        data = json.loads(records.served(self.db, pid))
        meds = {m["key"]: m for m in data.get("medications") or []}
        rows = {t: [rowprint.opened(t, dict(r)) for r in self.db.execute(f"SELECT * FROM {t} WHERE profile_id=? ORDER BY id", (pid,))]
                for t in ("med_entries", "med_supply", "med_reminders")}
        return {"meds": meds, "hidden": data.get("hiddenMeds"), **rows,
                "ends": [med_reminders.ends(r, meds.get(r["med"]) or {}) for r in med_reminders.listing(self.db, pid)]}

    def test_an_exports_changes_to_a_medication_are_named_first_and_go_back_with_its_undo(self):
        """Hidden, stopped, started again, edited, its supply settings: a medication there before, the file holding a new visit."""
        key = "fictionamide"
        for what, change, item in (
                ("hidden", {"hidden": True}, {"do": "med_hide"}),
                ("stopped", {"stop": "2025-05-01", "status": "Stopped"}, {"do": "med_stop", "t": "2025-05-01"}),
                ("again", {"stop": "2025-05-01", "status": "Stopped", "again": [{"from": "2025-06-01", "to": "", "reason": ""}]}, {"do": "med_again", "t": "2025-06-01"}),
                ("edited", {"dose": "2 tablets at night"}, {"do": "med_change"}),
                ("renamed", {"name": "Another name"}, {"do": "med_change", "to": "Another name"})):
            with self.subTest(what):
                pid, _ = self.there_before(own=False)
                me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
                with dbm.transaction(self.db):
                    med_reminders.add(self.db, pid, me, {"med": key, "name": "Fictionamide", "times": ["08:00"], "days": [], "tz": "UTC"})
                before = self.meds_now(pid)
                own = {"key": "own:0123456789abcdef", "own": True, "name": "Homeamide", "start": "2025-01-01", "at": 5}
                data = {**BASE, "events": [EXTRA], "labs": [], "medEntries": [{"key": key, "own": False, **change, "at": 6}, own],
                        "supply": [{"med": key, "name": "Fictionamide", "off": True, "at": 7}, {"med": own["key"], "name": "Homeamide", "usual_days": 30, "at": 8}],
                        "corrections": {"edits": [BROUGHT["edits"][0]]}}
                j = self.review(pid, data)
                name = before["meds"][key]["name"]
                self.assertEqual((j["corrects"]["n"], j["corrects"]["items"][:2]), (3, [{**item, "title": name}, {"do": "med_supply", "title": name}]))
                self.assertEqual(j["med_changes"], 2)
                j = self.sent(pid, data)
                self.assertNotEqual({k: v for k, v in self.meds_now(pid)["meds"].items() if k == key}, before["meds"])
                self.assertEqual((j["takes_back"], j["takes_back_meds"]), (1, 2))
                e = self.history(pid)["imports"][0]
                self.assertEqual((e["takes_back"], e["takes_back_meds"]), (1, 2))
                self.undo(pid, j["import_id"])
                now = self.meds_now(pid)
                self.assertIsNotNone(now["meds"].pop(own["key"], None), "one of the person's own the export brought stays")
                for t in ("med_entries", "med_supply"):
                    self.assertEqual(len(now[t]), 1, "with its own supply settings")
                    now[t] = []
                self.assertEqual(now, before)
                detail = json.loads(crypto.dec(self.db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='undo' ORDER BY id DESC", (pid,)).fetchone()[0]))
                self.assertEqual((detail["corrections"], detail["med_changes"]), (1, 2))

    def test_a_medication_change_the_person_made_or_changed_since_stays(self):
        pid, _ = self.there_before(own=False)
        me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
        data = {**BASE, "events": [EXTRA], "labs": [], "medEntries": [{"key": "fictionamide", "own": False, "hidden": True, "at": 6}]}
        j = self.sent(pid, data)
        with dbm.transaction(self.db):
            medications.set_change(self.db, pid, me, "fictionamide", medications.record_listed(self.db, pid, "fictionamide"), fields={"dose": "1 daily"})
        self.undo(pid, j["import_id"])
        (kept,) = medications.listing(self.db, pid)
        self.assertEqual((kept["hidden"], kept["dose"]), (True, "1 daily"), "theirs since")
        review = self.review(pid, data)
        self.assertEqual((review.get("corrects"), review.get("med_changes")), (None, 1), "left as the profile has it")

    def test_a_medication_change_under_a_name_the_export_gives_is_named(self):
        """Its rename brought with it: the medication is found by the name it's to have."""
        pid, _ = self.there_before(own=False)
        got = self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {"edits": [BROUGHT["edits"][5]]},
                                "medEntries": [{"key": "otheramide", "own": False, "hidden": True, "at": 6}]})["corrects"]
        self.assertEqual([x["do"] for x in got["items"]], ["med_hide", "rename"])

    # (what's here, the file's records, its corrections, the key its change is under): each way a change finds its medication
    MED = staticmethod(lambda title, key="f:m1", day="20": {"id": int(key[-1]), "t": f"2025-04-{day}", "k": "med", "title": title, "sub": "", "key": key})
    FOUND_BY = {
        "its key": (["Fictionamide 10 mg tablet"], [], None, "fictionamide"),
        "an old key": (["Vitamin B12 500 mcg tablet"], ["Vitamin B12 500 mcg tablet"], None, "vitamin b"),
        "a title that starts with a number": (["Fictionamide 10 mg tablet"], [None, None, "-5 Fictionamide"], None, "-5 fictionamide"),
        "a rename in the file": (["Fictionamide 10 mg tablet"], [], "Otheramide 5 mg tablet", "otheramide"),
        "a rename in the file, its name before": (["Fictionamide 10 mg tablet"], [], "Otheramide 5 mg tablet", "fictionamide"),
        "a record updated in place": (["Fictionamide 10 mg tablet"], ["Otheramide 5 mg tablet"], None, "otheramide"),
        "a record updated in place, its title before": (["Fictionamide 10 mg tablet"], ["Otheramide 5 mg tablet"], None, "fictionamide"),
        "a rename and an old key": (["Fictionamide 10 mg tablet"], ["Fictionamide 10 mg tablet"], "Vitamin B12 500 mcg tablet", "vitamin b"),
        "a record updated in place and an old key": (["Fictionamide 10 mg tablet"], ["Vitamin B12 500 mcg tablet"], None, "vitamin b"),
        "a record updated in place and a rename": (["Fictionamide 10 mg tablet"], ["Thirdamide 5 mg tablet"], "Otheramide 5 mg tablet", "otheramide"),
        "a record updated in place, its new title renamed": (["Fictionamide 10 mg tablet"], ["Thirdamide 5 mg tablet"], "Otheramide 5 mg tablet", "thirdamide"),
        "a rename to one that's here": (["Fictionamide 10 mg tablet", "Otheramide 5 mg tablet"], [], "Otheramide 5 mg tablet", "otheramide"),
        "a record updated in place to one that's here": (["Fictionamide 10 mg tablet", "Otheramide 5 mg tablet"], ["Otheramide 5 mg tablet"], None, "fictionamide"),
        "two updated in place, each to the other's": (["Fictionamide 10 mg tablet", "Otheramide 5 mg tablet"], ["Otheramide 5 mg tablet", "Fictionamide 10 mg tablet"], None, "fictionamide")}

    def meds_by_record(self, pid):
        """What Medications says of each medication record's medication, but for its name; none for one it doesn't list."""
        data = json.loads(records.served(self.db, pid))
        supply = {x["med"]: {k: v for k, v in x.items() if k in ("off", "usual_days")} for x in data.get("supply") or []}
        return {i: {"stop": m.get("stop"), "held": m.get("held"), "again": any(s.get("again") for s in m["spans"]),
                    "dose": medications.lead(m["spans"])["dose"], "supply": supply.get(m["key"])}
                for m in data.get("medications") or [] for s in m["spans"] for i in s["ids"]}

    def named_and_changed(self, pid, data):
        """The review, then the save -> (its lines on medications, {the medication: what it was, what it is} of each that changed)."""
        names = {i: m["name"] for m in json.loads(records.served(self.db, pid))["medications"] for s in m["spans"] for i in s["ids"]}
        before, reviews = self.meds_by_record(pid), []
        self.sent(pid, data, reviews=reviews)
        after = self.meds_by_record(pid)
        said = [x for x in (reviews[-1].get("corrects") or {"items": []})["items"] if x["do"].startswith("med_")]
        return said, {names[i]: (x, after.get(i)) for i, x in before.items() if after.get(i) != x}

    def test_every_medication_the_save_changes_is_named_however_the_change_finds_it(self):
        again = {"stop": "2025-05-01", "status": "Stopped", "again": [{"from": "2025-06-01", "to": "", "reason": ""}]}
        changes = [({"med_hide"}, {"hidden": True}, []), ({"med_stop", "med_supply"}, {"stop": "2025-05-01", "status": "Stopped"}, [True]),
                   ({"med_again"}, again, [])]
        for way, (here, file, name, key) in self.FOUND_BY.items():
            for do, change, off in changes if any(file) else changes[:2]:
                with self.subTest(way, change=sorted(do)):
                    pid = self.profile()
                    laid = lambda titles: [self.MED(t, f"f:m{n}", str(20 + n)) for n, t in enumerate(titles, 1) if t]   # noqa: E731
                    self.sent(pid, {**BASE, "labs": [], "events": [*laid(here), self.MED("Stillamide 5 mg tablet", "f:m9")]})
                    rename = [{"action": "rename", "key": "f:m1", "value": {"title": name}, "at": 1}] if name else []
                    data = {**BASE, "events": [EXTRA, *laid(file)], "labs": [], "corrections": {"edits": rename},
                            "medEntries": [{"key": key, "own": False, **change, "at": 6}],
                            "supply": [{"med": key, "name": "Fictional", "off": x, "at": 7} for x in off]}
                    said, changed = self.named_and_changed(pid, data)
                    self.assertEqual({x["title"] for x in said} & set(changed), set(changed))
                    self.assertNotIn("Stillamide 5 mg tablet", {x["title"] for x in said})
                    if do == {"med_again"} and way.startswith(("a record updated", "two updated")):
                        continue   # (it stays by the old title, and may be named for a record ticked to leave as it is)
                    self.assertEqual({x["title"] for x in said}, set(changed))
                    self.assertEqual({x["do"] for x in said}, do if changed else set())
                    self.assertEqual(not changed, way in ("a rename in the file, its name before", "a record updated in place, its new title renamed"))

    def test_a_change_here_that_a_new_name_has_reach_another_medication_is_named(self):
        """The person hid Otheramide; the file renames Fictionamide to that name, by a correction or by the record sent again."""
        for way, file, edits_ in (("a rename", [], [{"action": "rename", "key": "f:m1", "value": {"title": "Otheramide 5 mg tablet"}, "at": 1}]),
                                  ("a record updated in place", [self.MED("Otheramide 5 mg tablet")], [])):
            with self.subTest(way):
                pid = self.profile()
                me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
                self.sent(pid, {**BASE, "labs": [], "events": [self.MED("Fictionamide 10 mg tablet"), self.MED("Otheramide 5 mg tablet", "f:m2")]})
                with dbm.transaction(self.db):
                    medications.set_change(self.db, pid, me, "otheramide", medications.record_listed(self.db, pid, "otheramide"), hidden=True)
                said, changed = self.named_and_changed(pid, {**BASE, "events": [EXTRA, *file], "labs": [], "corrections": {"edits": [BROUGHT["edits"][0], *edits_]}})
                self.assertEqual((said, set(changed)), ([{"do": "med_hide", "title": "Fictionamide 10 mg tablet"}], {"Fictionamide 10 mg tablet"}))

    def test_a_rename_the_profile_has_its_own_of_names_no_medication(self):
        """The person's name stays, so a change under the file's reaches nothing."""
        pid, ids = self.there_before(own=False)
        with dbm.transaction(self.db):
            edits.add(self.db, pid, self.uids["ines"], "rename", ids["f:m1"], title="Thirdamide 5 mg tablet")
        self.assertEqual(self.named_and_changed(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {"edits": [BROUGHT["edits"][5]]},
                                                      "medEntries": [{"key": "otheramide", "own": False, "hidden": True, "at": 6}]}), ([], {}))

    def test_a_medication_of_the_persons_own_thats_here_isnt_counted_as_brought(self):
        """Its supply settings, which it hasn't here, are: they go with the undo, so the review doesn't say all of it stays."""
        pid = self.profile()
        own = {"key": "own:0123456789abcdef", "own": True, "name": "Homeamide", "start": "2025-01-01", "at": 5}
        data = {**BASE, "labs": [], "events": [EXTRA], "medEntries": [own]}
        self.assertNotIn("med_changes", self.review(pid, data), "brought, so it stays")
        self.sent(pid, data)
        data["supply"] = [{"med": own["key"], "name": "Homeamide", "usual_days": 30, "at": 8}]
        j = self.review(pid, data)
        self.assertEqual((j["med_changes"], j["corrects"]["items"]), (2, [{"do": "med_supply", "title": "Homeamide"}]))
        self.assertEqual(self.sent(pid, data)["takes_back_meds"], 1)

    def test_a_medication_on_hold_or_completed_is_said_as_that(self):
        pid, _ = self.there_before(own=False)
        for change, item in (({"status": "Completed"}, {"do": "med_status", "to": "Completed"}),
                             ({"status": "On hold", "stop": "2025-05-01"}, {"do": "med_status", "to": "On hold", "t": "2025-05-01"}),
                             ({"status": "Stopped"}, {"do": "med_stop"}), ({"stop": "2025-05-01"}, {"do": "med_stop", "t": "2025-05-01"})):
            with self.subTest(change):
                got = self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "medEntries": [{"key": "fictionamide", "own": False, **change, "at": 6}]})
                self.assertEqual(got["corrects"]["items"], [{**item, "title": "Fictionamide 10 mg tablet"}])

    def test_a_rename_to_the_same_title_isnt_named_and_a_stays_new_title_is(self):
        pid = self.profile()
        stay = {**EXTRA, "k": "stay", "title": "Fictional stay", "key": "f:s1", "end": "2025-07-03"}
        self.sent(pid, {**BASE, "events": [*BASE["events"], stay]})
        got = self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {"edits": [
            {"action": "rename", "key": "f:v1", "value": {"title": "Annual physical (fictional)"}, "at": 1},
            {"action": "date", "key": "f:v3", "value": {"t": "2025-04-12T09:05:00"}, "at": 2},
            {"action": "not_stay", "key": "f:s1", "value": {"title": "Day visit"}, "at": 3}]}})["corrects"]
        self.assertEqual(got, {"n": 1, "items": [{"do": "not_stay", "title": "Fictional stay", "t": "2025-07-01T09:00:00", "to": "Day visit"}]})

    def test_many_rules_are_worked_out_from_one_grouping(self):
        """What a rule moves is found by its kind, title and source, not by going through every record for each."""
        from server import corrected_here
        pid, _ = self.there_before(own=False)
        imp = edits.source_of(next(iter(records.assemble(self.db, pid, raw=True)["imports"].values())))
        rule = lambda n: {"action": "kind_rule", "key": f"rule:{n}", "at": 1, "moved": ["f:l1"],   # noqa: E731
                          "value": {"k": "contact", "from": "letter", "title": "Results letter (fictional)", "source": imp, "label": "Fictional"}}
        calls, real = [], corrected_here._title
        with unittest.mock.patch.object(corrected_here, "_title", lambda t: calls.append(1) or real(t)):   # weakened: counts the work, the real one still does it
            got = corrected_here.found(self.db, pid, {**BASE, "corrections": {"edits": [rule(n) for n in range(300)]}})
        self.assertEqual((got["n"], got["items"][0]["n"]), (300, 1))
        self.assertLess(len(calls), 1000)

    def test_thousands_of_corrections_of_one_record_dont_hold_up_a_file(self):
        """Each told apart by what its record held: the review and the save take each once, not with every other."""
        from server import corrected_here
        pid, _ = self.there_before(own=False)
        value = lambda held: {"was": {"title": "x"}, "holds": [held]}   # noqa: E731
        with dbm.transaction(self.db):
            for n in range(12000):
                edits._insert(self.db, pid, None, "hide", "f:v1", value(f"here {n}"))
        began = time.monotonic()
        new = export.edits_new(self.db, pid)
        self.assertEqual([new("hide", "f:v1", None, value(f"{w} {n}")) for w in ("here", "sent", "sent") for n in range(12000)].count(True), 12000, "each of the file's, once")
        self.assertFalse(new("hide", "f:v1", None, {}), "one that doesn't say what its record held")
        corrected_here.found(self.db, pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {
            "edits": [{"action": "hide", "key": "f:v1", "value": value(f"sent {n}"), "at": 1} for n in range(12000)]}})
        self.assertLess(time.monotonic() - began, 10)

    def test_a_correction_made_meanwhile_has_the_review_read_again(self):
        pid, ids = self.there_before(own=False)
        was_ = jobs._stamp(self.db, pid)
        with dbm.transaction(self.db):
            edits.add(self.db, pid, self.uids["ines"], "hide", ids["f:v1"])
        self.assertNotEqual(jobs._stamp(self.db, pid), was_)

    def test_an_export_that_only_refiles_a_lab_says_what_it_put_back(self):
        pid, _ = self.there_before()
        j = self.sent(pid, {**BASE, "corrections": {"refiled": BROUGHT["refiled"]}})
        self.assertEqual((j["restored"], j["takes_back"]), ({"corrections": 1}, 1))

    def test_the_review_counts_what_it_doesnt_name_and_tidies_a_files_text(self):
        pid, _ = self.there_before(own=False)
        sent = [{"action": "rename", "key": e["key"], "value": {"title": "\u202eA\n\tb " + "x" * 200}, "at": 1} for e in BASE["events"]]
        got = self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {"edits": sent}})["corrects"]
        self.assertEqual((got["n"], len(got["items"])), (7, 5))
        to = got["items"][0]["to"]
        self.assertTrue(to.startswith("A b xxx") and to.endswith("x…") and len(to) == 120, to)

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: the page's own words, in node; skipped only off CI
    def test_the_page_names_the_records_the_corrections_change(self):
        items = [{"do": "hide", "title": "Office visit", "t": "2025-03-04"}, {"do": "rename", "title": "X-ray", "t": "2025-03-05", "to": "X-ray of the hand"}]
        two, one, more, none, unknown = self.page("[%s, null, {n: 1, items: [{do: 'constructor'}]}].map(correctsLine)" % ", ".join(
            json.dumps(x) for x in ({"n": 2, "items": items}, {"n": 1, "items": [{"do": "kind_rule", "title": "Letter", "to": "contact", "n": 3}]}, {"n": 5, "items": items})))
        self.assertEqual(two, "2 of the corrections change records you have already: hides “Office visit”, 2025-03-04; renames “X-ray” to “X-ray of the hand”.")
        self.assertEqual(one, "1 of the corrections changes a record you have already: moves 3 entries named “Letter” to Chart activity.")
        self.assertTrue(more.endswith("“X-ray of the hand”, and 3 more."), more)
        self.assertEqual((none, unknown), (None, None))
        said = self.page("correctsLine({n: 10, items: %s})" % json.dumps([
            {"do": "med_hide", "title": "A"}, {"do": "med_stop", "title": "B", "t": "2025-05-01"}, {"do": "med_again", "title": "C", "t": "2025-06-01"},
            {"do": "med_status", "title": "H", "to": "On hold", "t": "2025-05-01"}, {"do": "med_status", "title": "I", "to": "Completed"}, {"do": "med_change", "title": "D"}, {"do": "med_change", "title": "E", "to": "F"}, {"do": "med_supply", "title": "G"},
            {"do": "unit_alias", "title": "Titer", "unit": "BAU/mL", "to": "AU/mL"}, {"do": "unit_apart", "title": "Titer", "unit": "BAU/mL", "to": "AU/mL"}]))
        self.assertEqual(said, "10 of the corrections and changes to medications change records you have already: hides the medication “A”; marks the medication “B” stopped on 2025-05-01; "
                         "marks the medication “C” as taken again from 2025-06-01; marks the medication “H” as “On hold” on 2025-05-01; marks the medication “I” as “Completed”; changes the medication “D”; renames the medication “E” to “F”; "
                         "changes the supply settings of “G”; charts “Titer” in BAU/mL together with AU/mL, as the same unit; "
                         "keeps “Titer” in BAU/mL on a chart of its own.")

    def test_what_the_person_corrected_since_stays(self):
        pid, ids = self.there_before()
        j = self.sent(pid, {**BASE, "corrections": BROUGHT})
        me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
        with dbm.transaction(self.db):
            edits.add(self.db, pid, me["id"], "date", ids["f:v3"], t="2021-02-03")      # in place of the one brought
            edits.add(self.db, pid, me["id"], "hide", ids["f:v5"])                       # one of their own
            crossmatch.decide(self.db, pid, me["id"], "f:one", "f:two", True, [])
            (brought_id,) = [r["id"] for r in self.db.execute("SELECT id, target_key FROM cost_marks WHERE profile_id=?", (pid,))
                             if crypto.dec(r["target_key"]) == "pay:h:fictional"]
            oop.set_mark(self.db, pid, me["id"], "pay:h:fictional", hsa="FSA")           # its id given again
            self.assertEqual(self.db.execute("SELECT MAX(id) FROM cost_marks").fetchone()[0], brought_id)
            unitchoices.write(self.db, pid, me, "HGB-X", None, "g/dL", "alias", "g/L")   # changed in place
            csvmap.remember(self.db, pid, me, ["Day", "Name", "Number"], {0: "date", 2: "test", 1: "value"}, None)
            (match,) = self.db.execute("SELECT id FROM labmaps WHERE profile_id=?", (pid,)).fetchone()
            labmap.change(self.db, match, "HGB-X", me)
        theirs = {t: self.corrected(pid)[t] for t in ("cost_marks", "csv_maps", "unit_choices", "labmaps")}
        self.undo(pid, j["import_id"])
        now = self.corrected(pid)
        self.assertEqual(sorted((x["action"], x["target_key"]) for x in now["edits"]), [("date", "f:v3"), ("hide", "f:v5"), ("rename", "f:v2")])
        self.assertEqual(sorted((x["a_key"], x["same"]) for x in now["same_results"]), [("f:one", 1), ("f:three", 1)])
        self.assertEqual({t: now[t] for t in theirs}, theirs)
        self.assertEqual((now["look_marks"], now["labmap_changes"]), ([], []))

    def test_undo_where_a_correction_or_what_was_noted_cant_be_read(self):
        """A row among those an export brought, the note of them or its import's own summary: Undo goes through or says why not,
        and what can't be read stays. The history lists the import still."""
        rows = [(t, t, col, "profile_id") for t in brought.TABLES for col in sorted(rowprint.sealed(t))]
        for table, of, col, by in (*rows, ("note", "imports", "note", "id"), ("summary", "jobs", "summary", "import_id")):
            with self.subTest(table=table, col=col):
                pid, _ = self.there_before()
                iid = self.sent(pid, {**BASE, "events": [EXTRA], "corrections": BROUGHT, "medEntries": [{"key": "fictionamide", "own": False, "hidden": True, "at": 6}],
                                      "supply": [{"med": "fictionamide", "name": "Fictionamide", "off": True, "at": 7}]})["import_id"]
                r = self.db.execute(f"SELECT id, {col} FROM {of} WHERE {by}=? AND {col} IS NOT NULL ORDER BY id DESC",
                                    (pid if by == "profile_id" else iid,)).fetchone()
                self.assertIsNotNone(r)
                self.db.execute(f"UPDATE {of} SET {col}=? WHERE id=?", (r[col][:-1], r["id"]))
                records.forget(pid)
                self.assertIn(iid, [e["id"] for e in self.history(pid)["imports"]])
                r2 = self.ines.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H)
                self.assertIn(r2.status_code, (200, 409), r2.text[:200])
                if r2.status_code == 409:
                    self.assertEqual(r2.json()["detail"], history.UNDO_NO_HELP)
                if of not in ("imports", "jobs"):
                    self.assertIsNotNone(self.db.execute(f"SELECT 1 FROM {of} WHERE id=?", (r["id"],)).fetchone())

    def test_two_exports_with_the_same_corrections_undone_in_either_order(self):
        """The second finds them there: they go with the first, which brought them, as a record both files had does."""
        for first in (True, False):
            with self.subTest("the first undone first" if first else "the second undone first"):
                pid, _ = self.there_before()
                before = self.corrected(pid)
                a = self.sent(pid, {**BASE, "corrections": BROUGHT})["import_id"]
                b = self.sent(pid, {**BASE, "events": BASE["events"] + [EXTRA], "corrections": BROUGHT})["import_id"]
                corrections = {t: self.corrected(pid)[t] for t in self.TABLES}
                self.undo(pid, a if first else b)
                self.assertEqual({t: self.corrected(pid)[t] for t in self.TABLES}, {t: before[t] for t in self.TABLES} if first else corrections)
                self.undo(pid, b if first else a)
                self.assertEqual(self.corrected(pid), before)

    def test_corrections_removed_and_brought_again_are_the_later_imports(self):
        for first in (True, False):
            with self.subTest("the first undone first" if first else "the second undone first"):
                pid, _ = self.there_before(own=False)
                before = self.corrected(pid)
                a = self.sent(pid, {**BASE, "corrections": BROUGHT})["import_id"]
                with dbm.transaction(self.db):
                    for t in self.TABLES:
                        self.db.execute(f"DELETE FROM {t} WHERE profile_id=?", (pid,))
                b = self.sent(pid, {**BASE, "events": BASE["events"] + [EXTRA], "corrections": BROUGHT})["import_id"]
                brought = {t: self.corrected(pid)[t] for t in self.TABLES}
                self.undo(pid, a if first else b)
                self.assertEqual({t: self.corrected(pid)[t] for t in self.TABLES}, brought if first else {t: [] for t in self.TABLES})
                self.undo(pid, b if first else a)
                self.assertEqual(self.corrected(pid), before)

    def test_corrections_a_rebuild_moved_are_taken_back(self):
        """A record of the setup build, corrected by an export, comes back with another title: the correction, the answer
        and the re-filed lab follow it, and are still the import's."""
        pid, folder = self.profile(), tempfile.mkdtemp(dir=TMP)

        def rebuilt(title):
            with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
                json.dump({"built": "2026-11-01T00:00:00+00:00", "events": [{"id": 1, "t": "2025-04-01T09:00:00", "k": "visit", "title": title}],
                           "details": {}, "costs": [], "labs": [{**x, "key": None} for x in BASE["labs"]]}, f)
            prof.import_dataset(self.db, pid, folder, origin="build")
        rebuilt("Check-up (fictional)")
        key = edits.content_key("visit", "2025-04-01T09:00:00", "Check-up (fictional)")
        j = self.sent(pid, {"built": BASE["built"], "events": [EXTRA], "details": {}, "costs": [], "labs": [], "corrections": {
            "edits": [{"action": "hide", "key": key, "value": {"was": {"k": "visit", "t": "2025-04-01T09:00:00", "title": "Check-up (fictional)"}}}],
            "look": [{**BROUGHT["look"][0], "key": key}], "refiled": [{**BROUGHT["refiled"][0], "key": None}]}})
        before = self.corrected(pid)
        rebuilt("Yearly check-up (fictional)")
        moved = self.corrected(pid)
        for t in ("edits", "look_marks", "labmap_changes"):
            self.assertEqual((len(before[t]), len(moved[t])), (1, 1), t)
            self.assertNotEqual(moved[t], before[t], t)
        self.assertNotIn("Yearly check-up (fictional)", self.titles(pid), "still hidden")
        self.undo(pid, j["import_id"])
        self.assertIn("Yearly check-up (fictional)", self.titles(pid))
        self.assertEqual({t: self.corrected(pid)[t] for t in self.TABLES}, {t: [] for t in self.TABLES})

    def test_an_import_from_before_its_corrections_were_noted(self):
        pid, _ = self.there_before()
        j = self.sent(pid, {**BASE, "events": BASE["events"] + [EXTRA], "corrections": BROUGHT})
        note = self.db.execute("SELECT note FROM imports WHERE id=?", (j["import_id"],)).fetchone()[0]
        self.assertTrue(note.startswith(crypto.FIELD), "sealed")
        self.db.execute("UPDATE imports SET note=NULL WHERE id=?", (j["import_id"],))
        rows = {t: self.corrected(pid)[t] for t in self.TABLES}
        self.undo(pid, j["import_id"])
        self.assertEqual({t: self.corrected(pid)[t] for t in self.TABLES}, rows)
        self.assertNotIn("New visit (fictional)", self.titles(pid))

    def letter(self, pid, *edits_, **more):
        """An export with a new letter, its file, a hide of a record there before, and these edits. -> its import"""
        new = {"id": 90, "t": "2025-07-01T09:00:00", "k": "letter", "title": "New letter (fictional)", "sub": "", "key": "f:d9"}
        return self.sent(pid, {**BASE, "events": [new], "labs": [], "details": {"90": {"type": "file", "url": "documents/a/letter.pdf"}},
                               "corrections": {"edits": [BROUGHT["edits"][0], *edits_]}, **more}, files={"documents/a/letter.pdf": TYPED_PDF})["import_id"]

    MERGE = {"action": "merge", "key": "f:l1", "other": "f:d9", "value": {"was": was("f:l1")}, "at": 1700000003}

    def test_a_merge_an_export_brought_doesnt_hold_its_own_undo(self):
        """Its letter merged into one there before, which shows its file then: taken back before the undo asks who has it."""
        pid, _ = self.there_before()
        before = self.corrected(pid)
        iid = self.letter(pid, self.MERGE)
        self.assertNotIn("New letter (fictional)", self.titles(pid), "merged")
        self.undo(pid, iid)
        self.assertEqual(self.corrected(pid), before)

    def test_a_merge_the_person_made_holds_the_undo_and_says_the_way_out(self):
        """The refusal, asked once the corrections are taken back, leaves them; the merge undone, the undo goes through."""
        pid, ids = self.there_before()
        before = self.corrected(pid)
        iid = self.letter(pid)
        (new,) = [r["id"] for r in self.db.execute("SELECT id FROM events WHERE import_id=?", (iid,))]
        with dbm.transaction(self.db):
            edits.add(self.db, pid, self.uids["ines"], "merge", ids["f:l1"], other_id=new)
        then, kept = self.corrected(pid), self.kept(pid, iid)
        self.assertEqual(self.undo(pid, iid, status=409)["detail"],
                         'Its document "Results letter (fictional)" is also shown on a record that came another way, which one of this import '
                         "was merged into, so this import can't be undone. Undo that merge under All edits first.")
        self.assertEqual((self.corrected(pid), self.kept(pid, iid)), (then, kept))
        (mine,) = [e["id"] for e in then["edits"] if e["action"] == "merge"]
        with dbm.transaction(self.db):
            edits.remove(self.db, pid, mine)
        self.undo(pid, iid)
        self.assertEqual(self.corrected(pid), before)

    def test_a_bill_an_export_brought_with_its_file_holds_the_undo(self):
        """The bill stays the profile's, as all it typed in on Costs: its file is taken off it first, as for any bill."""
        pid, _ = self.there_before()
        iid = self.letter(pid, costBills=[{"service": "2025-07-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "file": "f:d9"}])
        then = self.corrected(pid)
        self.assertEqual(self.undo(pid, iid, status=409)["detail"], 'Its document "New letter (fictional)" is the file of a bill on Costs, so this '
                         "import can't be undone. Take the file off that bill on Costs first.")
        self.assertEqual(self.corrected(pid), then, "the corrections with it")
        bill = self.ines.get(f"/api/profiles/{pid}/data").json()["oop"]["bills"][0]
        r = self.ines.put(f"/api/profiles/{pid}/costs/bills/{bill['id']}", headers=H, json={
            "service": "2025-07-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "drop_file": True, "was": bill["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.undo(pid, iid)
        self.assertIn("Annual physical (fictional)", self.titles(pid))

    def test_the_undos_log_entry_counts_the_corrections_taken_back(self):
        """As many as the review, the saved card and the question say, a lab re-filed one of them and a rule with the
        entries it moved one; none said for an import that brought none; no name in it."""
        pid, _ = self.there_before()
        j = self.sent(pid, {**BASE, "corrections": BROUGHT})
        self.undo(pid, j["import_id"])
        (base,) = [e["id"] for e in self.history(pid)["imports"] if e["state"] == "active"]
        self.undo(pid, base)
        last, first = [json.loads(crypto.dec(r["detail"])) for r in self.db.execute(
            "SELECT detail FROM activity WHERE profile_id=? AND action='undo' ORDER BY id DESC", (pid,))]
        said = j["restored"]["corrections"]
        self.assertEqual((first["corrections"], j["takes_back"], "corrections" in last), (said, said, False))
        self.assertEqual(said, sum(len(x) for x in BROUGHT.values()) - 1, "all but the rename the person had made")
        self.assertNotIn("fictional)", json.dumps(first))

    def test_what_hangs_on_a_medication_goes_back_when_its_newest_listing_goes_too(self):
        pid, _ = self.there_before(own=False)
        me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
        rename = BROUGHT["edits"][5]
        newer = {"id": 91, "t": "2025-06-20", "k": "med", "title": "Fictionamide 10 mg tablet", "sub": "", "key": "f:m2"}
        j = self.sent(pid, {**BASE, "events": BASE["events"] + [newer], "corrections": {"edits": [rename, {**rename, "key": "f:m2"}]}})
        with dbm.transaction(self.db):
            rid = med_reminders.add(self.db, pid, me, {"med": "otheramide", "name": "Otheramide", "times": ["08:00"], "days": [], "tz": "UTC"})
            since = {"med_reminders": rid, **{t: self.db.execute(
                f"INSERT INTO {t}(profile_id, body, created_name, created) VALUES(?, ?, 'ines', 1700000000)", (pid, records._enc(b))).lastrowid
                for t, b in (("med_doses", {"med": "otheramide", "name": "Otheramide", "t": "2025-07-01T08:00", "status": "taken"}),
                             ("med_supply", {"med": "otheramide", "usual": 30}),
                             ("journal", {"kind": "side_effect", "t": "2025-07-01T09:00", "title": "Fictional rash", "med": "Otheramide"}))}}
        self.undo(pid, j["import_id"])
        self.assertEqual({t: records._dec(self.db.execute(f"SELECT body FROM {t} WHERE id=?", (i,)).fetchone()[0])["med"].lower().split()[0]
                          for t, i in since.items()}, dict.fromkeys(since, "fictionamide"))

    def test_what_hangs_on_a_medication_a_correction_renamed_goes_back_with_it(self):
        """What was added under the brought name; what was kept by that name before the import stays there."""
        pid, _ = self.there_before()
        me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()

        def kept(name):
            med = name.lower()
            with dbm.transaction(self.db):
                rid = med_reminders.add(self.db, pid, me, {"med": med, "name": name, "times": ["08:00"], "days": [], "tz": "UTC"})
                return {"med_reminders": rid, **{t: self.db.execute(
                    f"INSERT INTO {t}(profile_id, body, created_name, created) VALUES(?, ?, 'ines', 1700000000)", (pid, records._enc(b))).lastrowid
                    for t, b in (("med_doses", {"med": med, "name": name, "t": "2025-05-01T08:00", "status": "taken"}),
                                 ("journal", {"kind": "side_effect", "t": "2025-05-01T09:00", "title": "Fictional rash", "med": name}))}}

        def on(ids):
            return [records._dec(self.db.execute(f"SELECT body FROM {t} WHERE id=?", (i,)).fetchone()[0])["med"].lower().split()[0] for t, i in ids.items()]

        def supply(med):
            with dbm.transaction(self.db):
                return self.db.execute("INSERT INTO med_supply(profile_id, body, created_name, created) VALUES(?, ?, 'ines', 1700000000)",
                                       (pid, records._enc({"med": med, "usual": 30}))).lastrowid
        old, other = kept("Fictionamide"), kept("Otheramide")
        j = self.sent(pid, {**BASE, "corrections": BROUGHT})
        since, sup = kept("Otheramide"), {"med_supply": supply("otheramide")}
        self.undo(pid, j["import_id"])
        self.assertEqual((on(old), on(other), on(since), on(sup)), (["fictionamide"] * 3, ["otheramide"] * 3, ["fictionamide"] * 3, ["fictionamide"]))

    def test_a_medication_that_ends_on_a_day_no_calendar_has(self):
        """An export's medication whose days aren't on the calendar: read by their text, as Today counts them, so its schedule's
        last day is the last real one up to its end, and the calendar feed, the supply count and Today are served."""
        day = datetime.date.today
        line = {"times": ["08:00"], "amounts": [{"amount": 1, "unit": "tablet"}], "days": list(med_reminders.DAYS), "from": day().isoformat(), "until": None, "tz": "UTC", "on": True}
        cases = (("2031-13-45", None, ["20311231"]), ("2031-02-30", None, ["20310228"]), ("2031-00-10", None, ["20301231"]),
                 ("9999-13-45", None, [None]), ("0000-00-00", None, []), ("2020-13-45", None, []),
                 ("2020-02-30", "2031-02-30", ["20310331"]))   # (listed again from a day that isn't one either)
        for end, again, untils in cases:
            with self.subTest(end=end, again=again):
                pid = self.profile()
                meds = [("2020-01-05", end)] + ([(again, "2031-03-99")] if again else [])
                self.sent(pid, {**BASE, "events": [{"id": 90 + i, "t": t, "k": "med", "title": "Fictorin 5 mg tablet", "sub": ""} for i, (t, _) in enumerate(meds)],
                                "labs": [], "details": {str(90 + i): {"type": "med", "status": "Stopped" if e[:4] < "2031" else "Active", "end": e} for i, (_, e) in enumerate(meds)},
                                "reminders": [{"med": "fictorin", "name": "Fictorin", "at": 1700000000, **line}],
                                "supply": [{"med": "fictorin", "name": "Fictorin", "remind": True, "at": 1700000000}]})
                served = json.loads(records.served(self.db, pid))
                [m] = served["medications"]
                [r] = [{**x, "on": True} for x in med_reminders.listing(self.db, pid)]
                self.db.execute("UPDATE med_reminders SET remind=1, paused=0 WHERE profile_id=?", (pid,))
                events, _ = med_reminders.feed_events(self.db, pid, True, day())
                got = [next((p[6:14] for p in x["lines"][-1].split(";") if p.startswith("UNTIL=")), None) for x in events]
                self.assertEqual(got, untils)
                if got and got[0]:   # as Today and the counts give it
                    last = datetime.datetime.strptime(got[0], "%Y%m%d").date()
                    gives = lambda d: len(med_log.scheduled([r], d, m.get("stop"), medications.gaps(m), m["start"], m.get("ended"), m.get("ended_by")))   # noqa: E731
                    self.assertEqual([gives(last), gives(last + datetime.timedelta(days=1))], [1, 0])
                supply.feed_events(self.db, pid, True, day())
                supply.remind_due(self.db, pid, day())
                now = time.time()
                notify._open_doses(self.db, pid, notify._dose_times(self.db, pid, now - 86400, now))

    def test_an_exports_journal_and_doses_stay_after_its_undo(self):
        pid, _ = self.there_before()
        j = self.sent(pid, {**BASE, "corrections": BROUGHT, "journal": [{"kind": "note", "t": "2025-05-01T09:00", "title": "A fictional note",
                                                                      "note": "Slept well", "at": 1700000000, "by": "robin"}]})
        self.assertEqual(j["restored"]["journal"], 1, j)
        self.undo(pid, j["import_id"])
        self.assertEqual([x["title"] for x in json.loads(records.served(self.db, pid))["journal"]], ["A fictional note"])

    def ringing(self, pid):
        """The schedule lines a calendar is given reminders of now, by id."""
        return {int(e["ident"].split("|")[1]) for e in med_reminders.feed_events(self.db, pid, True, clock.today())[0]}

    def scheduled(self, pid, key, active=True, **more):
        me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
        with dbm.transaction(self.db):
            return med_reminders.add(self.db, pid, me, {"med": key, "name": key, "times": ["08:00"], "days": list(med_reminders.DAYS),
                                                        "from": "2025-04-20", "tz": "UTC", **more}, active=active)

    @staticmethod
    def renames(key, title):
        return {"action": "rename", "key": key, "value": {"title": title}, "at": 1}

    def test_the_review_says_whose_reminders_an_exports_rename_stops(self):
        """#2139: a schedule stays by its medication's old name; every one that no longer reminds is named, and Undo has it remind again."""
        fic, other = "Fictionamide 10 mg tablet", "Otheramide 5 mg tablet"
        one, two = [self.MED(fic)], [self.MED(fic), self.MED(other, "f:m2", "21")]
        older = [self.MED(fic), self.MED(fic, "f:m2", "25")]
        ended = {**self.MED(fic, "f:m1", "10"), "over": True}
        gone = {"title": fic, "to": other, "reminds": True}
        merge = {"action": "merge", "key": "f:m1", "other": "f:m2", "value": {}, "at": 1}
        for what, events, keys, sent, more, said in (
                ("a rename", one, ["fictionamide"], [self.renames("f:m1", other)], [], [gone]),
                ("two under one name, one with a schedule", two, ["fictionamide"], [self.renames("f:m1", other)], [], [gone]),
                ("two under one name, the other with one", two, ["otheramide"], [self.renames("f:m1", other)], [], []),
                ("two under one name, both with one", two, ["fictionamide", "otheramide"], [self.renames("f:m1", other)], [], [gone]),
                ("two merged, both with one", two, ["fictionamide", "otheramide"], [merge], [], None),
                ("each to the other's name", two, ["fictionamide", "otheramide"], [self.renames("f:m1", other), self.renames("f:m2", fic)], [], []),
                ("one of its two records", older, ["fictionamide"], [self.renames("f:m2", other)], [], []),
                ("the one of its two still taken", [ended, older[1]], ["fictionamide"], [self.renames("f:m2", other)], [], [gone]),
                ("the file lists it by the old name too", one, ["fictionamide"], [self.renames("f:m1", other)], [self.MED(fic, "f:m5", "26")], []),
                ("another strength", one, ["fictionamide"], [self.renames("f:m1", "Fictionamide 20 mg tablet")], [], []),
                ("hidden by it", one, ["fictionamide"], [{"action": "hide", "key": "f:m1", "value": {}, "at": 1}], [], [{"title": fic, "reminds": True}]),
                ("no schedule", one, [], [self.renames("f:m1", other)], [], [])):
            with self.subTest(what):
                pid = self.profile()
                details = {str(e["id"]): {"type": "med", "status": "Stopped", "end": "2025-04-12"} for e in events if e.get("over")}
                self.sent(pid, {**BASE, "labs": [], "events": [{k: v for k, v in e.items() if k != "over"} for e in events], "details": details})
                name = {self.scheduled(pid, k): {"fictionamide": fic, "otheramide": other}[k] for k in keys}
                before = self.meds_now(pid)
                self.assertEqual(self.ringing(pid), set(name))
                reviews = []
                j = self.sent(pid, {**BASE, "labs": [], "events": [EXTRA, *more], "corrections": {"edits": sent}}, reviews=reviews)
                got = reviews[-1].get("schedules") or []
                self.assertEqual({x["title"] for x in got if x["reminds"]}, {name[i] for i in set(name) - self.ringing(pid)}, "as it turned out")
                if said is None:
                    self.assertEqual(len(got), 1)
                else:
                    self.assertEqual(got, said)
                self.assertNotIn("schedules", j, "the review's alone")
                self.undo(pid, j["import_id"])
                self.assertEqual((self.meds_now(pid), self.ringing(pid)), (before, set(name)))

    def test_every_stopped_schedule_is_named_past_the_corrections_named(self):
        pid = self.profile()
        titles = [f"Fiction{x}amide 5 mg tablet" for x in "abcdefg"]
        self.sent(pid, {**BASE, "labs": [], "events": [self.MED(t, f"f:m{n}") for n, t in enumerate(titles, 1)]})
        for t in titles:
            self.scheduled(pid, t.split()[0].lower())
        got = self.review(pid, {**BASE, "labs": [], "events": [EXTRA],
                                "corrections": {"edits": [self.renames(f"f:m{n}", f"Other{t}") for n, t in enumerate(titles, 1)]}})
        self.assertEqual((len(got["corrects"]["items"]), [x["title"] for x in got["schedules"]]), (5, titles))

    def test_a_schedule_that_doesnt_remind_is_said_to_stay_not_to_stop_reminding(self):
        """Hidden here, paused, As needed or with Remind me off: its schedule is left behind all the same. One that's over isn't named."""
        def hide(pid):
            me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
            self.scheduled(pid, "fictionamide")
            with dbm.transaction(self.db):
                medications.set_change(self.db, pid, me, "fictionamide", medications.record_listed(self.db, pid, "fictionamide"), hidden=True)

        def pause(pid):
            me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
            med_reminders.change(self.db, pid, self.scheduled(pid, "fictionamide"), me, paused=True)
            self.db.commit()
        for what, make, n in (("hidden", hide, 1), ("paused", pause, 1), ("off", lambda pid: self.scheduled(pid, "fictionamide", active=False), 1),
                              ("as needed", lambda pid: self.scheduled(pid, "fictionamide", times=[], asneeded=True), 1),
                              ("over", lambda pid: self.scheduled(pid, "fictionamide", until="2025-05-01"), 0)):
            with self.subTest(what):
                pid, _ = self.there_before(own=False)
                make(pid)
                before, reviews = self.meds_now(pid), []
                j = self.sent(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {"edits": [BROUGHT["edits"][5]]}}, reviews=reviews)
                self.assertEqual(reviews[-1].get("schedules") or [], [{"title": "Fictionamide 10 mg tablet", "to": "Otheramide 5 mg tablet", "reminds": False}] * n)
                self.undo(pid, j["import_id"])
                self.assertEqual(self.meds_now(pid), before)

    def test_a_record_its_source_renames_takes_its_schedule_and_isnt_named(self):
        """Updated in place (#960), the schedule goes along; with another renamed by a correction, that one alone is named."""
        pid = self.profile()
        self.sent(pid, {**BASE, "labs": [], "events": [self.MED("Fictionamide 10 mg tablet"), self.MED("Stillamide 5 mg tablet", "f:m2")]})
        ids, reviews = [self.scheduled(pid, k) for k in ("fictionamide", "stillamide")], []
        self.sent(pid, {**BASE, "labs": [], "events": [self.MED("Otheramide 5 mg tablet")], "corrections": {"edits": [self.renames("f:m2", "Newamide 5 mg tablet")]}},
                  reviews=reviews)
        self.assertEqual(reviews[-1]["schedules"], [{"title": "Stillamide 5 mg tablet", "to": "Newamide 5 mg tablet", "reminds": True}])
        self.assertEqual(self.ringing(pid), {ids[0]})

    def test_a_schedule_changed_before_the_undo_keeps_the_change(self):
        """A guard: it held before #2139 too, as nothing moves a schedule at an export's import."""
        pid, _ = self.there_before(own=False)
        rid = self.scheduled(pid, "fictionamide")
        j = self.sent(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {"edits": [BROUGHT["edits"][5]]}})
        self.assertEqual(self.ringing(pid), set())
        me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
        with dbm.transaction(self.db):
            med_reminders.change(self.db, pid, rid, me, {**med_reminders.body(self.db, pid, rid), "times": ["21:00"]})
        self.undo(pid, j["import_id"])
        (line,) = med_reminders.listing(self.db, pid)
        self.assertEqual((line["med"], line["times"], self.ringing(pid)), ("fictionamide", ["21:00"], {rid}))

    def test_the_review_says_whose_reminders_anything_else_an_export_brings_stops(self):
        """Its changes to a medication, its records and corrected dates: whatever the cause, and only for a Sanguity export's."""
        fic, other = "Fictionamide 10 mg tablet", "Otheramide 5 mg tablet"
        stopped = {"type": "med", "status": "Stopped", "end": "2025-05-01"}
        entry = lambda key="fictionamide", **x: {"medEntries": [{"key": key, "own": False, "at": 6, **x}]}   # noqa: E731
        edit = lambda *x: {"corrections": {"edits": list(x)}}   # noqa: E731
        date = {"action": "date", "key": "f:m1", "value": {"t": "2031-04-20"}, "at": 1}
        two = [self.MED(fic), self.MED(fic, "f:m2", "25")]
        for what, here, file, details, more, said in (
                ("hidden", None, [], {}, entry(hidden=True), {}),
                ("stopped", None, [], {}, entry(stop="2025-05-01", status="Stopped"), {}),
                ("on hold", None, [], {}, entry(status="On hold"), {}),
                ("stopped, to come", None, [], {}, entry(stop="2031-05-01", status="Stopped"), {"t": "2031-05-01"}),
                ("renamed, and stopped by the new name", None, [], {}, {**edit(self.renames("f:m1", other)), **entry("otheramide", stop="2025-05-01", status="Stopped")}, {"to": other}),
                ("another dose", None, [], {}, entry(dose="2 at night"), None),
                ("a record that says it stopped", None, [self.MED(fic, "f:m5", "26")], {"5": stopped}, {}, {}),
                ("a record that says it goes on", None, [self.MED(fic, "f:m5", "26")], {}, {}, None),
                ("one of two strengths stopped", None, [self.MED("Fictionamide 20 mg tablet", "f:m5", "26")], {"5": stopped}, {}, {}),
                ("its date moved to one to come", None, [], {}, edit(date), {"from": "2031-04-20"}),
                ("the older hidden, the newer to come", [two[0], {**two[1], "t": "2031-04-25"}], [], {}, edit({"action": "hide", "key": "f:m1", "value": {}, "at": 1}), {"from": "2031-04-25"})):
            with self.subTest(what):
                pid = self.profile()
                self.sent(pid, {**BASE, "labs": [], "events": here or [self.MED(fic)]})
                rid = self.scheduled(pid, "fictionamide")
                before, reviews = self.meds_now(pid), []
                j = self.sent(pid, {**BASE, "labs": [], "events": [EXTRA, *file], "details": details, **more}, reviews=reviews)
                self.assertEqual(reviews[-1].get("schedules") or [], [] if said is None else [{"title": fic, "reminds": True, **said}])
                self.undo(pid, j["import_id"])
                self.assertEqual((self.meds_now(pid), self.ringing(pid)), (before, {rid}))

    def test_what_the_review_says_of_the_reminders_is_right_for_all_the_lines(self):
        """A date only where it holds for every line; no word of a listing, nor of whether it's still taken."""
        fic, day = "Fictionamide 10 mg tablet", lambda n: (clock.today() + datetime.timedelta(days=n)).isoformat()
        start = lambda n: {"corrections": {"edits": [{"action": "date", "key": "f:m1", "value": {"t": day(n)}, "at": 1}]}}   # noqa: E731
        entry = lambda **x: {"medEntries": [{"key": "fictionamide", "own": False, "at": 6, **x}]}   # noqa: E731
        ends = [{**self.MED("Fictionamide 20 mg tablet", "f:m5"), "t": day(-1)}]
        again = entry(stop=day(3), status="Stopped", again=[{"from": day(9), "to": "", "reason": ""}])
        for what, lines, file, details, more, said in (
                ("a start past its Until", [{"until": day(20)}], [], {}, start(40), {}),
                ("a start past one's Until, where the other goes on", [{"until": day(20)}, {}], [], {}, start(40), {"from": day(40)}),
                ("a new record with an end, beside one still taken", [{}], ends, {"5": {"type": "med", "end": day(20)}}, {}, {"t": day(20)}),
                ("a stop, then a restart", [{}], [], {}, again, {"some": True}),
                ("two lines, a start ahead", [{}, {}], [], {}, start(40), {"from": day(40)}),
                ("two lines, one from later on", [{}, {"from": day(45)}], [], {}, start(40), {"from": day(40)}),
                ("two lines, one over sooner by itself", [{}, {"until": day(5)}], [], {}, entry(stop=day(9), status="Stopped"), {"t": day(9)}),
                ("a paused line beside", [{}, {"paused": True, "until": day(20)}], [], {}, start(40), {"from": day(40)})):
            with self.subTest(what):
                pid = self.profile()
                self.sent(pid, {**BASE, "labs": [], "events": [self.MED(fic)]})
                for line in lines:
                    rid = self.scheduled(pid, "fictionamide", **{k: v for k, v in line.items() if k != "paused"})
                    if line.get("paused"):
                        with dbm.transaction(self.db):
                            self.db.execute("UPDATE med_reminders SET paused=1 WHERE id=?", (rid,))
                got = self.review(pid, {**BASE, "labs": [], "events": [EXTRA, *file], "details": details, **more})
                self.assertEqual(got.get("schedules"), [{"title": fic, "reminds": True, **said}])

    def test_a_schedule_that_stops_only_where_an_update_is_left_out_is_said_so(self):
        """The file hides Fictionamide and names Stillamide that: with Stillamide's record left as it is, no Fictionamide is listed."""
        pid = self.profile()
        self.sent(pid, {**BASE, "labs": [], "events": [self.MED("Fictionamide 10 mg tablet"), self.MED("Stillamide 5 mg tablet", "f:m2")]})
        self.scheduled(pid, "fictionamide")
        got = self.review(pid, {**BASE, "labs": [], "events": [EXTRA, self.MED("Fictionamide 5 mg tablet", "f:m2")],
                                "corrections": {"edits": [{"action": "hide", "key": "f:m1", "value": {}, "at": 1}]}})
        self.assertEqual(got["schedules"], [{"title": "Fictionamide 10 mg tablet", "reminds": True, "left": True}])

    def test_what_differs_where_an_update_is_left_out_is_said_beside_what_the_save_does(self):
        """Fictionamide goes, and the file names Otheramide's record that: it goes on by that record, unless that's left as it is."""
        fic, day = "Fictionamide 10 mg tablet", lambda n: (clock.today() + datetime.timedelta(days=n)).isoformat()
        hide, away = {"action": "hide", "key": "f:m1", "value": {}, "at": 1}, self.renames("f:m1", "Newamide 5 mg tablet")
        named = self.MED("Fictionamide 5 mg tablet", "f:m2")
        ending = {"2": {"type": "med", "end": day(20)}}
        for what, lines, file, details, edit, said in (
                ("after", [{}], named, ending, hide, [{"t": day(20)}, {"left": True}]),
                ("until", [{}], {**named, "t": day(40)}, {}, hide, [{"from": day(40)}, {"left": True}]),
                ("some", [{}, {"until": day(50)}, {"from": day(45), "until": day(60)}], {**named, "t": day(40)}, {"2": {"type": "med", "end": day(47)}}, hide,
                 [{"some": True}, {"left": True}]),
                ("the new name", [{}], named, ending, away, [{"t": day(20)}, {"to": "Newamide 5 mg tablet", "left": True}]),
                ("the same either way", [{}], self.MED("Stillamide 5 mg tablet", "f:m2"), {}, hide, [{}])):
            with self.subTest(what):
                pid = self.profile()
                self.sent(pid, {**BASE, "labs": [], "events": [self.MED(fic), self.MED("Otheramide 5 mg tablet", "f:m2")]})
                for line in lines:
                    self.scheduled(pid, "fictionamide", **line)
                got = self.review(pid, {**BASE, "labs": [], "events": [EXTRA, file], "details": details, "corrections": {"edits": [edit]}})
                self.assertEqual(got.get("schedules"), [{"title": fic, "reminds": True, **x} for x in said])

    def test_a_medication_marked_stopped_today_has_no_reminders_left_to_stop(self):
        pid, _ = self.there_before(own=False)
        self.scheduled(pid, "fictionamide", times=["23:59"])
        me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
        with dbm.transaction(self.db):
            medications.mark_stopped(self.db, pid, me, "fictionamide", clock.today().isoformat())
        got = self.review(pid, {**BASE, "events": [EXTRA], "labs": [], "corrections": {"edits": [{"action": "hide", "key": "f:m1", "value": {}, "at": 1}]}})
        self.assertNotIn("schedules", got)

    def test_a_schedule_set_or_changed_meanwhile_has_the_review_read_again(self):
        pid, _ = self.there_before(own=False)
        stamps = [jobs._stamp(self.db, pid)]
        rid = self.scheduled(pid, "fictionamide")
        stamps.append(jobs._stamp(self.db, pid))
        self.db.execute("UPDATE med_reminders SET paused=1, changed=created+60 WHERE id=?", (rid,))
        self.db.commit()
        stamps.append(jobs._stamp(self.db, pid))
        self.assertEqual(len(set(stamps)), 3)

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: the page's own words, in node; skipped only off CI
    def test_the_page_says_whose_reminders_stop(self):
        items = [{"title": "A", "to": "B", "reminds": True}, {"title": "C", "to": "D", "reminds": False}, *(
            {"title": f"{n}{r}", "reminds": r == "r", **x} for r in "rs" for n, x in enumerate(({}, {"t": "2031-02-03"}, {"from": "2031-02-03"}, {"some": True}), 1)),
            {"title": "K", "reminds": True, "left": True}]
        said, none = self.page("[schedulesLine(%s), schedulesLine(undefined)]" % json.dumps(items))
        self.assertEqual(said, "The schedule of “A” stays under that name, not “B”, so its reminders stop. The schedule of “C” stays under that name, not “D”. "
                         "The reminders of “1r” stop. The reminders of “2r” stop after 2031-02-03. The reminders of “3r” stop until 2031-02-03. Some reminders of “4r” stop. "
                         "The schedule of “1s” stops. The schedule of “2s” stops after 2031-02-03. The schedule of “3s” stops until 2031-02-03. Part of the schedule of “4s” stops. "
                         "If you leave the records it updates as they are: The reminders of “K” stop. Undoing the import brings them back.")
        self.assertIsNone(none)

    def test_an_undo_that_fails_leaves_the_corrections(self):
        pid, _ = self.there_before()
        j = self.sent(pid, {**BASE, "corrections": BROUGHT})
        before = self.corrected(pid)
        me = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["ines"],)).fetchone()
        with self.assertRaises(KeyError):   # its log entry, near the end, can't be written
            history.undo(self.db, pid, j["import_id"], {k: me[k] for k in ("id",)})
        self.assertEqual(self.corrected(pid), before)


class Schema(unittest.TestCase):
    def test_version_37_keeps_every_import_and_what_points_at_it(self):   # #512
        import sqlite3
        d = tempfile.mkdtemp(prefix="sanguity-schema37-")
        self.addCleanup(shutil.rmtree, d, True)
        db = sqlite3.connect(os.path.join(d, "schema-36.db"), isolation_level=None)
        db.execute("PRAGMA foreign_keys=ON")   # as the app's connections have it
        for v, sql in enumerate(dbm.SCHEMA[:36], start=1):
            db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        db.execute("INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'ines', 'x', 1)")
        db.execute("INSERT INTO profiles(id, name, created) VALUES(1, 'Fictional', 1)")
        for iid in (1, 2, 4):
            db.execute("INSERT INTO imports(id, profile_id, at, origin, format, meta, name, created_by) VALUES(?, 1, ?, 'upload', 'csv', 'm', 'n', 1)", (iid, 10 * iid))
        db.execute("INSERT INTO events(id, profile_id, import_id, body) VALUES(7, 1, 2, 'e')")
        db.execute("INSERT INTO series(id, profile_id, import_id, body) VALUES(8, 1, 2, 's')")
        db.execute("INSERT INTO results(id, profile_id, import_id, series_id, body) VALUES(9, 1, 2, 8, 'r')")
        db.execute("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES('doc', 1, 'p', 'pdf', 4)")
        db.execute("INSERT INTO uploads(id, profile_id, created, state) VALUES(1, 1, 1, 'ready')")
        db.execute("INSERT INTO jobs(id, profile_id, upload_id, state, import_id, created) VALUES(1, 1, 1, 'done', 2, 1)")
        db.execute("INSERT INTO labmaps(lookup, importer, source, created_name, created, import_id) VALUES('l', 'csv', 's', 'ines', 1, 4)")
        db.execute("INSERT INTO import_undos(profile_id, import_id, at, by_name, entry) VALUES(1, 6, 60, 'ines', 'gone')")   # the newest, undone
        db.execute("INSERT INTO activity(at, profile_id, actor, action, detail) VALUES(60, 1, 'ines', 'undo', '{}')")
        tables = ("imports", "events", "series", "results", "documents", "jobs", "labmaps", "import_undos", "activity")
        cols = {t: ", ".join(r[1] for r in db.execute(f"PRAGMA table_info({t})")) for t in tables}   # (later versions add some)
        before = {t: db.execute(f"SELECT {cols[t]} FROM {t} ORDER BY 1").fetchall() for t in tables}

        dbm.upgrade(db)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1, "foreign keys on again")
        self.assertEqual({t: db.execute(f"SELECT {cols[t]} FROM {t} ORDER BY 1").fetchall() for t in tables}, before)
        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual({r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE tbl_name='imports' AND type='index'")},
                         {"imports_profile", "imports_connection"})
        self.assertNotIn("imports_37", "".join(r[0] or "" for r in db.execute("SELECT sql FROM sqlite_master")))
        new = db.execute("INSERT INTO imports(profile_id, at, origin, format) VALUES(1, 70, 'upload', 'csv')").lastrowid
        self.assertEqual(new, 7, "after the highest id there has been, the undone one's included")
        db.execute("DELETE FROM imports WHERE id=?", (new,))
        self.assertEqual(db.execute("INSERT INTO imports(profile_id, at, origin, format) VALUES(1, 80, 'upload', 'csv')").lastrowid, 8)
        db.execute("DELETE FROM imports WHERE id=2")   # the references still cascade (and set null) from the new table
        self.assertEqual([db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("events", "series", "results")], [0, 0, 0])
        self.assertIsNone(db.execute("SELECT import_id FROM jobs WHERE id=1").fetchone()[0])
        db.execute("DELETE FROM imports WHERE id=4")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 0)
        self.assertIsNone(db.execute("SELECT import_id FROM labmaps").fetchone()[0])
        db.close()


if __name__ == "__main__":
    unittest.main()
