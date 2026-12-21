#!/usr/bin/env python3
"""Lab spreadsheet column matching (#1383, #1671): csv_labs.sniff(), columns preview state, reread validation,
remembered maps read automatically with Undo semantics, match_again, refusals, template route, permissions,
formula-injection safety, counts_only cleanup, and look.py integration.

Fictional data only.

  /opt/venv/bin/python3 tests/test_csv_mapper.py
"""
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-csv-mapper-test-")
os.environ.update(
    SANGUITY_DATA=TMP,
    SANGUITY_RECORDS=os.path.join(TMP, "records"),
    SANGUITY_BUILD=os.path.join(TMP, "no-build"),
    SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"),
    SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
    PASSWORD_MIN_LENGTH="12",
    SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
)
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crypto, csvmap, db as dbm, jobs, look, main, profiles as prof, uploads   # noqa: E402
from server.importers import csv_labs   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
logging.getLogger("sanguity.jobs").setLevel(logging.CRITICAL)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}

SAMPLE_CSV = "Drawn on,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n2025-03-15,Glucose (fictional),92,mg/dL\n"
SAMPLE_CSV_2 = "Drawn on,Lab test,Number,Unit\n2025-04-01,Hemoglobin (fictional),13.9,g/dL\n"


def client():
    return TestClient(main.app, base_url="http://testserver")


class SniffUnit(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sanguity-sniff-")
        self.addCleanup(shutil.rmtree, self.d, True)

    def write(self, rel, body):
        p = os.path.join(self.d, rel)
        with open(p, "wb") as f:
            f.write(body.encode("utf-8") if isinstance(body, str) else body)
        return {rel: p}

    def test_sniff_headers_samples_guesses_and_bounds(self):
        rows = "\n".join(f"2025-03-{i:02d},Test {i},{i}.5,g/dL" for i in range(1, 9))
        files = self.write("labs.csv", f"Drawn on,Lab test,Number,Unit,Collection Dte\n{rows}\n")
        got = csv_labs.sniff(files)
        self.assertIsNotNone(got)
        info = got["labs.csv"]
        self.assertEqual(info["headers"], ["Drawn on", "Lab test", "Number", "Unit", "Collection Dte"])
        self.assertEqual(len(info["sample"]), 5)
        self.assertEqual(info["guess"]["1"], {"field": "test", "guessed": False})
        self.assertEqual(info["guess"]["3"], {"field": "unit", "guessed": False})
        self.assertEqual(info["guess"]["4"], {"field": "date", "guessed": True})
        assigned = [v["field"] for v in info["guess"].values()]
        self.assertEqual(len(assigned), len(set(assigned)), "no field assigned twice")

    def test_sniff_strips_controls_and_truncates(self):
        long_h = "H" * 100 + "\u202e\x07"
        long_c = "=cmd|' /C calc'!A0 " + "x" * 80 + "\u2066\x1b"
        files = self.write("weird.csv", f"{long_h},Lab test,Number\n{long_c},Hemoglobin,14.2\n")
        info = csv_labs.sniff(files)["weird.csv"]
        self.assertEqual(len(info["headers"][0]), 80)
        self.assertNotIn("\u202e", info["headers"][0])
        self.assertNotIn("\x07", info["headers"][0])
        self.assertEqual(len(info["sample"][0][0]), 60)
        self.assertTrue(info["sample"][0][0].startswith("=cmd|' /C calc'!A0"))
        self.assertNotIn("\u2066", info["sample"][0][0])

    def test_sniff_returns_none_for_non_lab_candidates(self):
        self.assertIsNone(csv_labs.sniff(self.write("one.csv", "Notes\nHello\n")))
        self.assertIsNone(csv_labs.sniff(self.write("two.csv", "When,What\n2025-03-14,14.2\n")))
        self.assertIsNone(csv_labs.sniff(self.write("empty.csv", "Drawn on,Lab test,Number,Unit\n")))
        mixed = {**self.write("a.csv", SAMPLE_CSV), **self.write("b.pdf", b"%PDF-1.4 fake")}
        self.assertIsNone(csv_labs.sniff(mixed))


class CsvMapperAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=cls.uids["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uids["kim"], cls.pid))
        cls.other_pid = prof.create_profile(db, "Lee (fictional)", owner_id=cls.uids["lee"])
        db.close()
        cls.robin, cls.kim, cls.lee = cls.login("robin"), cls.login("kim"), cls.login("lee")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def upload(self, files, pid=None):
        db = dbm.connect()
        try:
            pid = pid or self.pid
            up = uploads.create(db, pid, self.uids["robin"])
            for rel, data in files.items():
                uploads.add_file(db, pid, up, rel, io.BytesIO(data.encode("utf-8") if isinstance(data, str) else data))
            uploads.finish(db, pid, up)
            return up
        finally:
            db.close()

    def start(self, up, pid=None, who=None):
        c = who or self.robin
        r = c.post(f"/api/profiles/{pid or self.pid}/uploads/{up}/import", headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        return r.json()["id"]

    def wait(self, jid, pid=None, who=None, timeout=15):
        c = who or self.robin
        end = time.time() + timeout
        while time.time() < end:
            r = c.get(f"/api/profiles/{pid or self.pid}/jobs/{jid}")
            self.assertEqual(r.status_code, 200, r.text)
            j = r.json()
            if j["state"] in ("preview", "done", "failed", "discarded"):
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} did not settle")

    def fresh_profile(self, name="Fresh (fictional)"):
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, name, owner_id=self.uids["robin"])
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uids["kim"], pid))
            return pid
        finally:
            db.close()

    def test_columns_preview_validation_save_remember_match_again_and_undo(self):
        pid = self.fresh_profile("Mapper Flow (fictional)")
        # 1. Upload unrecognised 4-col CSV -> preview with columns, guesses filled
        jid = self.start(self.upload({"drawn.csv": SAMPLE_CSV}, pid=pid), pid=pid)
        j = self.wait(jid, pid=pid)
        self.assertEqual((j["state"], j["importer"], j["new"]), ("preview", "csv", False))
        info = j["columns"]["drawn.csv"]
        self.assertEqual(info["headers"], ["Drawn on", "Lab test", "Number", "Unit"])
        self.assertEqual(info["guess"]["1"], {"field": "test", "guessed": False})
        self.assertEqual(info["guess"]["3"], {"field": "unit", "guessed": False})
        # Sealed in jobs.summary
        db = dbm.connect()
        try:
            raw_sum = db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()[0]
            self.assertNotIn("Drawn on", raw_sum)
            self.assertNotIn("Hemoglobin", raw_sum)
            self.assertFalse(look.nothing(j))
            imps = look.imports(db, pid)
            row = next(x for x in imps if x["id"] == jid)
            self.assertEqual(row["question"], "columns")
        finally:
            db.close()

        # Cannot confirm while waiting for column matching
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={}, headers=H)
        self.assertEqual(r.status_code, 400, r.text)

        # Viewer 403, non-member 404
        for c, code in ((self.kim, 403), (self.lee, 404)):
            rv = c.post(f"/api/profiles/{pid}/jobs/{jid}/reread",
                        json={"columns": {"drawn.csv": {"0": "date", "1": "test", "2": "value"}}}, headers=H)
            self.assertEqual(rv.status_code, code, rv.text)

        # 2. Invalid reread payloads refused (400)
        for bad in (
            {"columns": {"drawn.csv": {"0": "date", "1": "test"}}},                     # missing value
            {"columns": {"drawn.csv": {"0": "date", "1": "date", "2": "value"}}},       # duplicate field
            {"columns": {"drawn.csv": {"0": "date", "1": "test", "9": "value"}}},       # invalid index
            {"columns": {"drawn.csv": {"0": "date", "1": "test", "2": "bogus"}}},       # invalid field
            {"columns": {"wrong.csv": {"0": "date", "1": "test", "2": "value"}}},       # wrong file
        ):
            rr = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread", json=bad, headers=H)
            self.assertEqual(rr.status_code, 400, f"{bad}: {rr.status_code} {rr.text}")

        # 3. Valid reread -> normal preview
        good_cols = {"drawn.csv": {"0": "date", "1": "test", "2": "value", "3": "unit"}}
        rr = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread", json={"columns": good_cols}, headers=H)
        self.assertEqual(rr.status_code, 202, rr.text)
        j = self.wait(jid, pid=pid)
        self.assertEqual((j["state"], j["importer"], j["new"]), ("preview", "csv", True))
        self.assertIsNone(j["columns"])
        self.assertEqual(j["counts"]["results"], 2)

        # Save import 1 -> remembers csv_map
        rc = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={}, headers=H)
        self.assertEqual(rc.status_code, 202, rc.text)
        saved1 = self.wait(jid, pid=pid)
        self.assertEqual(saved1["state"], "done")
        iid1 = saved1["import_id"]
        self.assertIsNotNone(iid1)

        db = dbm.connect()
        try:
            self.assertIsNotNone(csvmap.find(db, pid, ["Drawn on", "Lab test", "Number", "Unit"]))
        finally:
            db.close()

        # 4. Upload 2nd file with same headers -> read automatically with csv_map_used!
        jid2 = self.start(self.upload({"second.csv": SAMPLE_CSV_2}, pid=pid), pid=pid)
        j2 = self.wait(jid2, pid=pid)
        self.assertEqual((j2["state"], j2["importer"], j2["new"]), ("preview", "csv", True))
        self.assertIsNone(j2["columns"])
        self.assertIn("second.csv", j2["csv_map_used"])
        self.assertEqual(j2["csv_map_used"]["second.csv"]["columns"], {"0": "date", "1": "test", "2": "value", "3": "unit"})

        # 5. match_again re-enters mapper with previous choices preselected
        rm = self.robin.post(f"/api/profiles/{pid}/jobs/{jid2}/reread", json={"match_again": True}, headers=H)
        self.assertEqual(rm.status_code, 202, rm.text)
        j2m = self.wait(jid2, pid=pid)
        self.assertEqual(j2m["state"], "preview")
        self.assertIn("second.csv", j2m["columns"])
        self.assertEqual(j2m["columns"]["second.csv"]["guess"], {
            "0": {"field": "date", "guessed": False},
            "1": {"field": "test", "guessed": False},
            "2": {"field": "value", "guessed": False},
            "3": {"field": "unit", "guessed": False},
        })
        # Re-read again and save import 2 (marks map as used via csvmap.used on a fresh remembered read)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid2}/reread",
                                         json={"columns": {"second.csv": {"0": "date", "1": "test", "2": "value", "3": "unit"}}},
                                         headers=H).status_code, 202)
        self.assertEqual(self.wait(jid2, pid=pid)["state"], "preview")
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid2}/confirm", json={}, headers=H).status_code, 202)
        saved2 = self.wait(jid2, pid=pid)
        self.assertEqual(saved2["state"], "done")

        # 6. Upload 3rd file with same headers and save WITHOUT match_again -> calls csvmap.used on import 2's map
        jid3 = self.start(self.upload({"third.csv": "Drawn on,Lab test,Number,Unit\n2025-05-01,Hemoglobin (fictional),14.0,g/dL\n"}, pid=pid), pid=pid)
        j3 = self.wait(jid3, pid=pid)
        self.assertIn("third.csv", j3["csv_map_used"])
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid3}/confirm", json={}, headers=H).status_code, 202)
        self.assertEqual(self.wait(jid3, pid=pid)["state"], "done")

        # Undo import 2 -> map is KEPT because import 3 used it since!
        ru = self.robin.post(f"/api/profiles/{pid}/imports/{saved2['import_id']}/undo", headers=H)
        self.assertEqual(ru.status_code, 200, ru.text)
        db = dbm.connect()
        try:
            self.assertIsNotNone(csvmap.find(db, pid, ["Drawn on", "Lab test", "Number", "Unit"]))
        finally:
            db.close()

    def test_undo_forgets_unused_map(self):
        pid = self.fresh_profile("Undo Map (fictional)")
        jid = self.start(self.upload({"only.csv": SAMPLE_CSV}, pid=pid), pid=pid)
        self.wait(jid, pid=pid)
        self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread",
                        json={"columns": {"only.csv": {"0": "date", "1": "test", "2": "value", "3": "unit"}}}, headers=H)
        self.wait(jid, pid=pid)
        self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={}, headers=H)
        saved = self.wait(jid, pid=pid)
        db = dbm.connect()
        try:
            self.assertIsNotNone(csvmap.find(db, pid, ["Drawn on", "Lab test", "Number", "Unit"]))
        finally:
            db.close()
        ru = self.robin.post(f"/api/profiles/{pid}/imports/{saved['import_id']}/undo", headers=H)
        self.assertEqual(ru.status_code, 200, ru.text)
        db = dbm.connect()
        try:
            self.assertIsNone(csvmap.find(db, pid, ["Drawn on", "Lab test", "Number", "Unit"]))
        finally:
            db.close()

    def test_refusals_and_counts_only_and_template(self):
        pid = self.fresh_profile("Refusal (fictional)")
        # 1-column CSV gets refusal wording
        j1 = self.wait(self.start(self.upload({"one.csv": "Notes\nHello\n"}, pid=pid), pid=pid), pid=pid)
        self.assertEqual((j1["state"], j1["importer"]), ("failed", "csv"))
        self.assertIn(csv_labs.NEEDS, j1["message"])
        self.assertNotIn("didn't recognise", j1["message"])
        # Header-only CSV gets refusal wording
        j2 = self.wait(self.start(self.upload({"hdr.csv": "Drawn on,Lab test,Number,Unit\n"}, pid=pid), pid=pid), pid=pid)
        self.assertEqual((j2["state"], j2["importer"]), ("failed", "csv"))
        self.assertIn(csv_labs.NEEDS, j2["message"])
        # Non-spreadsheet gets format list (or pdf-labs refusal for an unreadable PDF)
        j3 = self.wait(self.start(self.upload({"photo.jpg": b"\xff\xd8not records"}, pid=pid), pid=pid), pid=pid)
        self.assertEqual((j3["state"], j3["importer"]), ("failed", None))
        self.assertIn("didn't recognise these files", j3["message"])
        # Template route returns csv_labs.TEMPLATE
        rt = self.robin.get("/api/import/templates/lab-results.csv")
        self.assertEqual(rt.status_code, 200)
        self.assertEqual(rt.headers.get("content-disposition"), 'attachment; filename="lab-results.csv"')
        self.assertEqual(rt.text, csv_labs.TEMPLATE)
        # Discard clears summary.columns via counts_only
        jc = self.start(self.upload({"disc.csv": SAMPLE_CSV}, pid=pid), pid=pid)
        self.assertIn("disc.csv", self.wait(jc, pid=pid)["columns"])
        rd = self.robin.post(f"/api/profiles/{pid}/jobs/{jc}/discard", headers=H)
        self.assertEqual(rd.status_code, 200, rd.text)
        db = dbm.connect()
        try:
            raw = db.execute("SELECT summary FROM jobs WHERE id=?", (jc,)).fetchone()[0]
            self.assertNotIn("columns", json.loads(crypto.dec(raw)) if raw else {})
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
