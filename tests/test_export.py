#!/usr/bin/env python3
"""Export everything, loaded into another profile (server/export.py, issue #589): the records come back with the
corrections made to them (a hidden record, a merge, a rename, a change of category kept for new imports), a
same-result decision, the journal with a photo, the medication log and a reminder, all of them still undoable
there; both ways of loading it (server.manage import, and an upload on the import page); and the activity log only
in an owner's export. Fictional data only.

  python3 tests/test_export.py
"""
import contextlib, io, json, os, re, struct, sys, tempfile, time, unittest, zipfile, zlib
from datetime import date, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-export-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

import logging   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crypto, db as dbm, export, main, manage, med_reminders, med_supply, profiles as prof, records, settings, units, uploads   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "lee": "maple tunnel brisk saddle"}
D = lambda n: (date.today() + timedelta(days=n)).isoformat()

# two sources: a file (visits, a medication, a letter, a haemoglobin result) and a FHIR pull with the same result in
# other units, so the page flags them as possibly the same
FILE = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional file",
        "events": [{"id": 1, "t": D(-60) + "T09:00:00", "k": "visit", "title": "Annual physical (fictional)", "sub": "", "key": "f:v1"},
                   {"id": 2, "t": D(-50) + "T09:00:00", "k": "visit", "title": "Follow-up (fictional)", "sub": "", "key": "f:v2"},
                   {"id": 3, "t": D(-50) + "T09:05:00", "k": "visit", "title": "Clinic visit (fictional)", "sub": "", "key": "f:v3"},
                   {"id": 4, "t": D(-40) + "T10:00:00", "k": "visit", "title": "Telehealth (fictional)", "sub": "", "key": "f:v4"},
                   {"id": 5, "t": D(-200), "k": "med", "title": "Fictionamide 10 mg tablet", "sub": "", "key": "f:m1"}],
        "details": {"2": {"type": "visit", "note": "Fictional follow-up"}, "3": {"type": "visit", "who": "Dr Example (fictional)"},
                    "5": {"type": "med", "instructions": "One tablet by mouth"}},
        "labs": [{"name": "Hemoglobin", "unit": "g/dL", "loinc": "718-7", "key": "f:hgb", "panel": "CBC",
                  "pts": [[D(-60) + "T09:00:00", 13.5, 12, 16, "", "13.5"]]}],
        "costs": []}
PULL = {"events": [{"id": 1, "t": D(-30) + "T11:00:00", "k": "letter", "title": "Results letter (fictional)", "sub": "", "key": "p:l1"},
                   {"id": 2, "t": D(-20) + "T11:00:00", "k": "letter", "title": "Results letter (fictional)", "sub": "", "key": "p:l2"}],
        "details": {"1": {"type": "letter", "text": "Fictional letter"}, "2": {"type": "letter", "text": "Another fictional letter"}},
        "labs": [{"name": "Hemoglobin", "unit": "g/L", "loinc": "718-7", "key": "p:hgb", "panel": "CBC",
                  "pts": [[D(-60) + "T09:00:00", 135, 120, 160, "", "135"]]}], "costs": []}


def png():
    """A 2x2 PNG, with a text chunk that's taken out when it's sent."""
    def chunk(t, body):
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x10\x80\xc0" * 2 for _ in range(2))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
            + chunk(b"tEXt", b"Comment\x00fictional") + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def client():
    return TestClient(main.app, base_url="http://testserver")


def shown(data):
    """What the page shows of the records and what people wrote, ids aside."""
    return {"events": sorted((e["t"], e["k"], e["title"]) for e in data["events"]),
            "points": sorted((s["name"], s["unit"], tuple(map(tuple, s["pts"]))) for s in data["labs"]),
            "merged": sorted((x["title"], x["k"]) for d in data["details"].values() if isinstance(d, dict) for x in d.get("merged") or []),
            "edits": sorted((x["action"], x["found"], x["by"], json.dumps(x["was"], sort_keys=True)) for x in data.get("edits") or []),
            "same": sorted((x["same"], x["found"], x["by"]) for x in data.get("same") or []),
            "journal": [(e["kind"], e["t"], e["title"], e["severity"], e["note"], e.get("where"), e["by"], e["at"],
                         [(p["alt"], p["type"], p["bytes"]) for p in e.get("photos") or []]) for e in data.get("journal") or []],
            "doses": [(d["med"], d["t"], d["status"], d["note"], d["by"], d["at"]) for d in data.get("doses") or []],
            "reminders": [(r["med"], r["times"], r["days"], r["from"], r["on"], r["by"], r["at"]) for r in data.get("reminders") or []],
            # (#1091) the medications of the profile's own, and its changes to the records'
            "meds": sorted((m["name"], m["key"] if m.get("own") else "", m["spans"][-1]["dose"], (m.get("own") or m.get("change") or {}).get("by"))
                           for m in data.get("medications") or [])}


class Export(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()   # lifespan: database, key, the import worker
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Mira Example (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["lee"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, FILE, "dataset")
            records.store(db, cls.pid, PULL, "upload", fmt="fhir")
        db.close()
        cls.c = {}
        for n in PW:
            c = client()
            assert c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
            cls.c[n] = c
        cls.robin, cls.lee = cls.c["robin"], cls.c["lee"]
        cls.correct()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @classmethod
    def data(cls, pid=None):
        from whole_records import whole
        return whole(cls.robin, pid or cls.pid)

    @classmethod
    def correct(cls):
        """Hide a visit, merge one into another, rename one, move the letter to Documents for new imports too, link
        the two haemoglobin results, write a journal entry with a photo, log a dose and set a reminder."""
        p = f"/api/profiles/{cls.pid}"
        d = cls.data()
        ev = {e["title"]: e["id"] for e in d["events"]}
        for body in ({"event": ev["Annual physical (fictional)"], "action": "hide"},
                     {"event": ev["Follow-up (fictional)"], "action": "merge", "other": ev["Clinic visit (fictional)"]},
                     {"event": ev["Telehealth (fictional)"], "action": "rename", "title": "Video visit (fictional)"},
                     {"event": ev["Results letter (fictional)"], "action": "kind", "k": "document", "rule": True}):
            r = cls.lee.post(p + "/edits", json=body, headers=H)
            assert r.status_code == 201, r.text
        ref = cls.data()["possible"][0]["ref"]
        assert cls.lee.post(p + "/same", json={"ref": ref, "same": True}, headers=H).status_code == 201
        sent = cls.lee.put(p + "/journal/photos", content=png(), headers={**H, "Content-Type": "application/octet-stream"}).json()
        r = cls.lee.post(p + "/journal", json={"kind": "symptom", "t": D(-5), "title": "Rash (fictional)", "severity": 4,
                                                "note": "Fictional note", "where": ["l-forearm"],
                                                "photos": [{"id": sent["id"], "alt": "Fictional patch"}]}, headers=H)
        assert r.status_code == 201, r.text
        med = cls.data()["medications"][0]["key"]
        r = cls.lee.post(p + "/medications/doses", json={"med": med, "t": D(-1) + "T08:00", "status": "late", "note": "Fictional"}, headers=H)
        assert r.status_code == 201, r.text
        r = cls.robin.post(p + "/medications/reminders", json={"med": med, "times": ["08:00"], "days": ["mo", "we", "fr"],
                                                               "start": D(-10), "tz": "Europe/London"}, headers=H)
        assert r.status_code == 201, r.text
        r = cls.lee.post(p + "/medications/own", json={"name": "Calmora (fictional)", "dose": "1 tablet", "start": D(-20)}, headers=H)
        assert r.status_code == 201, r.text
        r = cls.lee.put(p + "/medications/listed", json={"key": med, "dose": "Fictional new dose", "was": ""}, headers=H)   # (#1563) none changed yet
        assert r.status_code == 200, r.text

    def export(self, who="robin"):
        r = self.c[who].get(f"/api/profiles/{self.pid}/export")
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.content

    def new_profile(self, name):
        db = dbm.connect()
        try:
            return prof.create_profile(db, name, owner_id=self.uid["robin"])
        finally:
            db.close()

    def check_copy(self, pid, before):
        """The copy shows what the original does, and each correction can be undone there."""
        copy = self.data(pid)
        got = shown(copy)
        # the rule's records arrive from another source than the rule names: the one it moved is moved on its own too,
        # and the rule is kept for new imports from its source, finding nothing here itself
        extra = [x for x in got["edits"] if x not in before["edits"]]
        self.assertEqual([x[:3] for x in extra], [("kind", True, "lee"), ("kind_rule", False, "lee")])
        self.assertIn(("kind_rule", True) + extra[1][2:], before["edits"])
        self.assertEqual({**got, "edits": [x for x in got["edits"] if x not in extra]},
                         {**before, "edits": [x for x in before["edits"] if x[0] != "kind_rule"]})
        titles = {e["title"] for e in copy["events"]}
        self.assertNotIn("Annual physical (fictional)", titles)
        self.assertNotIn("Clinic visit (fictional)", titles)
        self.assertIn("Video visit (fictional)", titles)
        self.assertEqual([e["k"] for e in copy["events"] if e["title"] == "Results letter (fictional)"], ["document", "document"])
        self.assertEqual([len(s["pts"]) for s in copy["labs"]], [1])   # the same result, shown once
        photo = copy["journal"][0]["photos"][0]
        got = self.robin.get(f"/api/profiles/{pid}/journal/photos/{photo['id']}")
        self.assertEqual(got.status_code, 200)
        db = dbm.connect()
        try:
            from server import journal_photos
            self.assertEqual(got.content, journal_photos.strip(png())[0])
        finally:
            db.close()
        # undoing each correction there brings back what it changed
        p = f"/api/profiles/{pid}"
        by = {x["action"]: x["id"] for x in copy["edits"]}
        for action in ("hide", "merge", "rename", "kind_rule"):
            self.assertEqual(self.robin.request("DELETE", f"{p}/edits/{by[action]}", headers=H).status_code, 200, action)
        self.assertEqual(self.robin.request("DELETE", f"{p}/same/{copy['same'][0]['id']}", headers=H).status_code, 200)
        undone = self.data(pid)
        titles = {e["title"]: e["k"] for e in undone["events"]}
        self.assertTrue({"Annual physical (fictional)", "Clinic visit (fictional)", "Telehealth (fictional)"} <= set(titles), titles)
        self.assertNotIn("Video visit (fictional)", titles)
        self.assertEqual([e["k"] for e in undone["events"] if e["title"] == "Results letter (fictional)"], ["letter", "letter"])
        self.assertEqual(sorted(len(s["pts"]) for s in undone["labs"]), [1, 1])
        self.assertFalse(undone.get("edits") or undone.get("same"))

    def test_moved_with_the_command_line(self):
        before = shown(self.data())
        self.assertEqual((len(before["edits"]), len(before["same"]), len(before["journal"]), len(before["doses"]), len(before["reminders"])),
                         (5, 1, 1, 1, 1))
        self.assertEqual([x[3] for x in before["meds"] if x[3]], ["lee", "lee"], "an own medication and a change")
        z = zipfile.ZipFile(io.BytesIO(self.export()))
        data = json.loads(z.read("data.json"))
        # the records as they were imported: the hidden and merged-in ones are there, under their own titles
        titles = {e["title"] for e in data["events"]}
        self.assertTrue({"Annual physical (fictional)", "Clinic visit (fictional)", "Telehealth (fictional)"} <= titles, titles)
        self.assertEqual(sorted(x["action"] for x in data["corrections"]["edits"]), ["hide", "kind", "kind_rule", "merge", "rename"])
        archive = os.path.join(TMP, "moved.zip")
        with open(archive, "wb") as f:
            f.write(z.fp.getvalue())
        pid = self.new_profile("Moved (fictional)")
        db = dbm.connect()
        try:
            export.import_archive(db, pid, archive)
            # loading it again over itself adds nothing twice
            export.import_archive(db, pid, archive)
        finally:
            db.close()
        self.check_copy(pid, before)

    def test_a_series_of_odd_shapes_comes_back_with_its_results(self):   # 0.3.0 security pass
        """A series stored before importers.check refused odd shapes (a name or unit given as a list) is exported under
        its name in text and loaded back in with its results, none lost."""
        src = self.new_profile("Odd shapes (fictional)")
        pt = [[D(-10) + "T08:00:00", 95, 70, 99, "", "95"]]
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, src, {"events": [], "details": {}, "costs": [],
                                        "labs": [{"name": "Urea", "unit": "mg/dL", "txt": [], "pts": pt}]}, "dataset")
                for r in db.execute("SELECT id, body FROM series WHERE profile_id=?", (src,)).fetchall():
                    b = records._dec(r["body"])
                    db.execute("UPDATE series SET body=? WHERE id=?", (records._enc({**b, "name": ["Urea", "Nitrogen"], "unit": ["mg/dL"]}), r["id"]))
                records._bump(db, src)
        finally:
            db.close()
        r = self.robin.get(f"/api/profiles/{src}/export")
        self.assertEqual(r.status_code, 200, r.text[:300])
        archive = os.path.join(TMP, "odd-shapes.zip")
        with open(archive, "wb") as f:
            f.write(r.content)
        pid = self.new_profile("Odd shapes, moved (fictional)")
        db = dbm.connect()
        try:
            export.import_archive(db, pid, archive)
        finally:
            db.close()
        got = [(s["name"], s["unit"], [p[1] for p in s["pts"]]) for s in self.data(pid)["labs"]]
        self.assertEqual(got, [("Urea Nitrogen", "mg/dL", [95])])

    def test_an_unrated_symptom_comes_back_unrated(self):   # #1362: a symptom's severity is optional
        """A symptom saved with no severity (the new entry form's default) is exported and loaded back with none: not
        refused (the whole export with it), not given one."""
        src = self.new_profile("Unrated (fictional)")
        r = self.robin.post(f"/api/profiles/{src}/journal", json={"kind": "symptom", "t": D(-3), "title": "Itch (fictional)", "severity": None}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        r = self.robin.get(f"/api/profiles/{src}/export")
        self.assertEqual(r.status_code, 200, r.text[:300])
        archive = os.path.join(TMP, "unrated.zip")
        with open(archive, "wb") as f:
            f.write(r.content)
        pid = self.new_profile("Unrated, moved (fictional)")
        db = dbm.connect()
        try:
            export.import_archive(db, pid, archive)
        finally:
            db.close()
        got = [(e["kind"], e["title"], e["severity"]) for e in self.data(pid)["journal"]]
        self.assertEqual(got, [("symptom", "Itch (fictional)", None)])

    def test_a_line_edited_since_the_copy_doesnt_double_its_days_there(self):
        """A schedule edited keeps its earlier days as a line of their own, made when it was: loaded into a copy that has the
        line from before the edit, neither is added, so no past day has its doses twice. A new profile gets both"""
        db = dbm.connect()
        try:
            data = export.plan(db, self.pid)["data"]
            line = {**data["reminders"][0], "times": ["08:00"], "amounts": [None], "from": D(-30), "until": None}
            def load(pid, lines):
                with dbm.transaction(db):
                    return export.restore(db, pid, {**data, "reminders": lines}, lambda f: None, [])["reminders"]
            edited = [{**line, "times": ["09:00"], "from": D(0)}, {**line, "until": D(-1)}]
            copy, new = (prof.create_profile(db, f"{n} (fictional)", owner_id=self.uid["robin"]) for n in ("Copy", "New"))
            self.assertEqual((load(copy, [line]), load(copy, edited), load(copy, edited)), (1, 0, 0))
            self.assertEqual([(x["times"], x["from"], x["until"]) for x in med_reminders.listing(db, copy)], [(["08:00"], D(-30), None)])
            self.assertEqual((load(new, edited), load(new, edited)), (2, 0))
            # another medication's line set at the same moment is one of its own: put back when it isn't there
            other = {**line, "med": "calmora", "name": "Calmora 5 mg tablet"}
            both = prof.create_profile(db, "Both (fictional)", owner_id=self.uid["robin"])
            self.assertEqual((load(both, [line]), load(both, [*edited, other]), load(both, [*edited, other])), (1, 1, 0))
            self.assertEqual([(x["med"], x["times"]) for x in med_reminders.listing(db, both)], [(line["med"], ["08:00"]), ("calmora", ["08:00"])])
        finally:
            db.close()

    def test_an_older_export_of_the_same_profile_adds_no_second_copy(self):   # #1214
        """An export from last month uploaded to the same profile added the old version of every entry written here and
        changed since beside the new one (a schedule line twice: two doses a day, two reminders), as entries were
        matched by their whole body. They're matched by who made them and when: one here is left as it is, changed or
        not, and none comes twice; two made by the same person at the same moment (a schedule's two lines) are two."""
        db = dbm.connect()
        try:
            data = export.plan(db, self.pid)["data"]
            line = data["reminders"][0]
            data["reminders"] = [line, {**line, "times": ["20:00"], "amounts": [None]}]   # saved together: one moment
            data["followups"] = [{"text": "Book the MRI (fictional)", "done": False, "due": D(30), "by": "lee", "at": 1764000000}]
            data["requests"] = [{"to": "Riverside Clinic (fictional)", "rule": "hipaa", "sent": D(-3), "status": "waiting",
                                 "how": "portal", "format": "any", "extended": False, "name": "", "kinds": "", "note": "",
                                 "by": "lee", "at": 1764000100}]
            pid = prof.create_profile(db, "Same profile again (fictional)", owner_id=self.uid["robin"])
            with dbm.transaction(db):
                n = export.restore(db, pid, data, lambda f: None, [])
            got = {k: n[k] for k in ("journal", "doses", "reminders", "followups", "requests")}
            self.assertEqual(got, {"journal": 1, "doses": 1, "reminders": 2, "followups": 1, "requests": 1})
            # each changed here since: a note reworded, a dose's note, a line's time, a follow-up's words, a request's place
            changes = {"journal": ("note", "Reworded since (fictional)"), "med_doses": ("note", "Changed since (fictional)"),
                       "med_reminders": ("times", ["09:00"]), "followups": ("text", "Book the MRI and the X-ray (fictional)"),
                       "records_requests": ("to", "Lakeside Hospital (fictional)")}
            with dbm.transaction(db):
                for table, (field, value) in changes.items():
                    r = db.execute(f"SELECT id, body FROM {table} WHERE profile_id=? ORDER BY id LIMIT 1", (pid,)).fetchone()
                    body = json.loads(crypto.dec(r["body"]))
                    db.execute(f"UPDATE {table} SET body=? WHERE id=?", (crypto.enc(json.dumps({**body, field: value})), r["id"]))
            with dbm.transaction(db):
                n = export.restore(db, pid, data, lambda f: None, [])
            self.assertEqual({k: n[k] for k in got}, {k: 0 for k in got}, "none added again")
            for table, (field, value) in changes.items():
                rows = [json.loads(crypto.dec(b))[field] for (b,) in db.execute(f"SELECT body FROM {table} WHERE profile_id=? ORDER BY id", (pid,))]
                self.assertEqual(rows[0], value, table)
                self.assertEqual(len(rows), 2 if table == "med_reminders" else 1, table)
        finally:
            db.close()

    def test_supply_settings_go_out_and_come_back_by_medication(self):   # refill 3 (#1667)
        """Each medication's supply settings (med_supply) are the export's "supply", and loading it puts them back by the
        medication's key, who set them and when kept; one for a medication with its own here already is left as the
        profile has it ("here"). A profile with nothing imported carries them too; README.txt counts them."""
        db = dbm.connect()
        try:
            lee = {"id": self.uid["lee"], "username": "lee"}
            src = prof.create_profile(db, "Supply source (fictional)", owner_id=self.uid["robin"])
            with dbm.transaction(db):
                records.store(db, src, FILE, "dataset")
                med_supply.put(db, src, lee, med_supply.clean({"med": "fictionamide", "name": "Fictionamide 10 mg tablet", "usual_days": 30,
                                                                "usual_qty": {"amount": 30, "unit": "tablets"}, "lead": 5, "remind": True,
                                                                "counts": [{"day": "2026-12-01", "amount": 12, "unit": "tablets"}]}))
            plain = lambda xs: [{k: v for k, v in x.items() if k not in ("id", "rev")} for x in xs]   # noqa: E731
            want = plain(med_supply.listing(db, src))
            data = export.plan(db, src)["data"]
            self.assertEqual(plain(data["supply"]), want)
            self.assertEqual(export.brings(data).get("supply"), 1)
            readme = zipfile.ZipFile(io.BytesIO(self.robin.get(f"/api/profiles/{src}/export").content)).read("README.txt").decode()
            self.assertIn('each medication\'s supply settings ("supply": 1)', readme)
            dst = prof.create_profile(db, "Supply copy (fictional)", owner_id=self.uid["robin"])
            with dbm.transaction(db):
                n = export.restore(db, dst, data, lambda f: None, [])
            self.assertEqual((n["supply"], n["here"]), (1, 0))
            self.assertEqual(plain(med_supply.listing(db, dst)), want, "by lee, at the moment lee set them")
            with dbm.transaction(db):
                n = export.restore(db, dst, {**data, "supply": [{**data["supply"][0], "usual_days": 90}]}, lambda f: None, [])
            self.assertEqual((n["supply"], n["here"]), (0, 1))
            self.assertEqual([x["usual_days"] for x in med_supply.listing(db, dst)], [30], "the profile's own kept")
            alone = prof.create_profile(db, "Supply alone (fictional)", owner_id=self.uid["robin"])   # nothing imported
            with dbm.transaction(db):
                med_supply.put(db, alone, lee, med_supply.clean({"med": "fictionamide", "off": True}))
            self.assertEqual([x["off"] for x in export.plan(db, alone)["data"]["supply"]], [True])
            for p in (src, dst, alone):
                prof.delete_profile(db, p)
        finally:
            db.close()

    def test_a_supply_setting_that_cant_be_kept_refuses_the_export(self):   # refill 3: refused whole, saying which and why
        with self.assertRaises(ValueError) as r:
            export.check_parts({"events": [], "supply": [{"med": "fictionamide", "usual_days": 30}, {"med": "fictionamide", "usual_days": 401}]})
        self.assertEqual(str(r.exception), "The export's medication supply setting 2 can't be loaded: "
                                           "Give the usual days' supply as a whole number from 1 to 400.")

    def test_moved_by_upload(self):
        before = shown(self.data())
        pid = self.new_profile("Uploaded (fictional)")
        db = dbm.connect()
        try:
            up = uploads.create(db, pid, None)
            uploads.add_file(db, pid, up, "sanguity-export.zip", io.BytesIO(self.export()))
            uploads.finish(db, pid, up)
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        jid = r.json()["id"]
        end = time.time() + 30
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] == "preview":
                self.assertEqual(j.get("restores"), {"corrections": 6, "journal": 1, "photos": 1, "doses": 1, "reminders": 1, "medEntries": 2}, j)
                self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H).status_code, 202)
            elif j["state"] in ("done", "failed", "discarded"):
                break
            time.sleep(0.05)
        self.assertEqual(j["state"], "done", j)
        self.check_copy(pid, before)

    def test_1899_a_loaded_export_reports_the_links_it_left_out(self):
        """Document links whose records the export doesn't hold are dropped and counted; the finished job says how many
        ("links_dropped"), and a job that dropped none doesn't have the key."""
        def load(name, links, followup=True, end_state="done"):
            pid = self.new_profile(name)
            data = {"events": [], "details": {}, "costs": []}
            if followup:
                data["followups"] = [{"text": "Book the MRI (fictional)", "done": False, "due": D(30), "by": "lee", "at": 1764000000}]
            if links:
                data["docLinks"] = links
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("data.json", json.dumps(data))
            db = dbm.connect()
            try:
                up = uploads.create(db, pid, None)
                uploads.add_file(db, pid, up, "sanguity-export.zip", io.BytesIO(buf.getvalue()))
                uploads.finish(db, pid, up)
            finally:
                db.close()
            jid = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", headers=H).json()["id"]
            end = time.time() + 30
            while time.time() < end:
                j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
                if j["state"] == "preview":
                    self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H)
                elif j["state"] in ("done", "failed", "discarded"):
                    break
                time.sleep(0.05)
            self.assertEqual(j["state"], end_state, j)
            return j
        j = load("Dropped 1899 (fictional)", [{"doc": "k" * 8, "rec": {"type": "followup", "id": 77}, "state": "linked"},
                                              {"doc": "k" * 8, "rec": {"type": "journal", "id": 78}, "state": "linked"}])
        self.assertEqual(j.get("links_dropped"), 2, j)
        self.assertEqual(j["restored"], {"followups": 1}, j)
        self.assertNotIn("links_dropped", load("Kept 1899 (fictional)", None))
        # nothing else new: cancelled as nothing new, and still saying the links left out
        j = load("Only links 1899 (fictional)", [{"doc": "k" * 8, "rec": {"type": "followup", "id": 77}, "state": "linked"}], followup=False, end_state="discarded")
        self.assertEqual(j.get("links_dropped"), 1, j)
        self.assertNotIn("restored", j)

    def test_lab_name_matches_and_refiled_labs_go_with_it(self):   # #1097
        """A profile's lab name matches, and its labs re-filed under another test, come back with its export, loaded
        either way: Labs shows the same, the match is listed and used, and a series is found by its key and name."""
        src = self.new_profile("Matched 1097 (fictional)")
        labs = {"events": [], "details": {}, "costs": [], "labs": [
            {"name": "Hemoglobin", "unit": "g/dL", "key": "x:hgb", "panel": "CBC", "pts": [[D(-30) + "T09:00:00", 13.1, 12, 16, "", "13.1"]]},
            {"name": "HGB-X 1097", "unit": "g/dL", "key": "x:hgbx", "panel": "CBC", "pts": [[D(-20) + "T09:00:00", 12.0, 12, 16, "L", "12.0"]]}]}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, src, labs, "upload", fmt="csv")
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{src}/labmaps", json={"name": "HGB-X 1097", "target": "Hemoglobin", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        labs_of = lambda pid: sorted((s["name"], p[0][:10]) for s in self.data(pid)["labs"] for p in s["pts"])  # noqa: E731
        before = labs_of(src)
        self.assertEqual([n for n, _ in before], ["Hemoglobin", "Hemoglobin"])
        r = self.robin.get(f"/api/profiles/{src}/export")
        z = zipfile.ZipFile(io.BytesIO(r.content))
        fixes = json.loads(z.read("data.json"))["corrections"]
        self.assertEqual(([(m["name"], m["target"], m["importer"]) for m in fixes["labmaps"]], [(x["key"], x["name"], x["as"]) for x in fixes["refiled"]]),
                         ([("HGB-X 1097", "Hemoglobin", "csv")], [("x:hgbx", "HGB-X 1097", "Hemoglobin")]))
        archive = os.path.join(TMP, "matched-1097.zip")
        with open(archive, "wb") as f:
            f.write(r.content)
        by_command = self.new_profile("Matched copy 1097 (fictional)")
        db = dbm.connect()
        try:
            export.import_archive(db, by_command, archive)
            export.import_archive(db, by_command, archive)   # again: nothing twice
        finally:
            db.close()
        by_upload = self.new_profile("Matched upload 1097 (fictional)")
        db = dbm.connect()
        try:
            up = uploads.create(db, by_upload, None)
            uploads.add_file(db, by_upload, up, "sanguity-export.zip", io.BytesIO(r.content))
            uploads.finish(db, by_upload, up)
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{by_upload}/uploads/{up}/import", headers=H)
        jid, end = r.json()["id"], time.time() + 30
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{by_upload}/jobs/{jid}").json()
            if j["state"] == "preview":
                self.assertEqual(j.get("restores"), {"corrections": 2}, j)
                self.robin.post(f"/api/profiles/{by_upload}/jobs/{jid}/confirm", headers=H)
            elif j["state"] in ("done", "failed", "discarded"):
                break
            time.sleep(0.05)
        self.assertEqual(j["state"], "done", j)
        for pid in (by_command, by_upload):
            self.assertEqual(labs_of(pid), before, pid)
            got = self.robin.get(f"/api/profiles/{pid}/labmaps").json()["matches"]
            self.assertEqual([(m["name"], m["target"], m["check"]) for m in got], [("HGB-X 1097", "Hemoglobin", False)], pid)
            db = dbm.connect()
            try:
                from server import labmap
                now = {r[0] for r in db.execute("SELECT id FROM series WHERE profile_id=?", (pid,))}   # (loaded again: the series anew)
                self.assertEqual(len(set(labmap.charted(db, pid)) & now), 1, pid)
            finally:
                db.close()

    COLUMNS_1671 = (["Drawn on (fictional)", "Analyte (fictional)", "Reading (fictional)"], {"0": "date", "1": "test", "2": "value"})

    def answered(self, name):
        """(#1671) A profile of its own with a record dated 0001-01-01 and a day two years ahead of two lab results, both
        answered "The date is right" in Waiting for you, and a spreadsheet's columns matched: (its id, its export)."""
        from server import csvmap
        src, ahead = self.new_profile(name), f"{date.today().year + 2}-03-04"
        data = {"events": [{"id": 1, "t": "0001-01-01", "k": "visit", "title": "Placeholder visit (fictional)", "sub": "", "key": "a:v1"},
                           {"id": 2, "t": ahead + "T08:00:00", "k": "lab", "title": "Lab draw", "sub": "", "key": "a:lab"}],
                "details": {}, "costs": [],
                "labs": [{"name": "Glucose", "unit": "mg/dL", "key": "a:glu", "panel": "Chem",
                          "pts": [[ahead + "T08:00:00", 91, None, None, "", "91"], [ahead + "T08:30:00", 93, None, None, "", "93"]]}]}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, src, data, "upload", fmt="csv")
                csvmap.remember(db, src, None, *self.COLUMNS_1671, None)
        finally:
            db.close()
        items = self.robin.get(f"/api/profiles/{src}/look").json()["dates"]
        self.assertEqual(sorted((x["kind"], x["n"]) for x in items), [("lab", 2), ("visit", 1)])
        for x in items:
            r = self.robin.post(f"/api/profiles/{src}/look/marks", json={"ref": x["ref"], "kind": "date_ok"}, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
        r = self.robin.get(f"/api/profiles/{src}/export")
        self.assertEqual(r.status_code, 200)
        return src, r.content

    def test_waiting_for_you_answers_and_column_matches_go_with_it(self):   # needs-a-look 2 (#1671)
        """A profile's answers "The date is right" (a record's, and a day's of two lab results: one each) and its matched
        spreadsheet columns come back with its export, loaded either way: the dates stay answered, Your answers lists
        them, the columns are found by their header row; loaded again, nothing is added twice."""
        from server import csvmap
        src, content = self.answered("Answered 1671 (fictional)")
        z = zipfile.ZipFile(io.BytesIO(content))
        data = json.loads(z.read("data.json"))
        fixes = data["corrections"]
        self.assertEqual(sorted(x["of"] for x in fixes["look"]), ["event", "result", "result"])
        self.assertTrue(all(isinstance(x["key"], str) and x["key"] and x["kind"] == "date_ok" for x in fixes["look"]))
        self.assertEqual(len({x["value"]["batch"] for x in fixes["look"] if x["of"] == "result"}), 1, "the day's one answer")
        self.assertEqual([(x["headers"], x["columns"]) for x in fixes["columns"]], [self.COLUMNS_1671])
        self.assertNotIn("edits", [k for k, v in fixes.items() if v], "nothing else")
        self.assertIn("2 Waiting for you answers, 1 spreadsheet column matches", " ".join(z.read("README.txt").decode().split()), "answers, not the rows of a day's results (review M1)")
        archive = os.path.join(TMP, "answered-1671.zip")
        with open(archive, "wb") as f:
            f.write(content)
        by_command = self.new_profile("Answered copy 1671 (fictional)")
        db = dbm.connect()
        try:
            export.import_archive(db, by_command, archive)
            export.import_archive(db, by_command, archive)   # again: nothing twice
            with dbm.transaction(db):
                again = export.restore(db, by_command, data, lambda name: None, [])
        finally:
            db.close()
        self.assertEqual((again["corrections"], again["here"]), (0, 4), "a third time: each one here already")
        by_upload = self.new_profile("Answered upload 1671 (fictional)")
        db = dbm.connect()
        try:
            up = uploads.create(db, by_upload, None)
            uploads.add_file(db, by_upload, up, "sanguity-export.zip", io.BytesIO(content))
            uploads.finish(db, by_upload, up)
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{by_upload}/uploads/{up}/import", headers=H)
        jid, end = r.json()["id"], time.time() + 30
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{by_upload}/jobs/{jid}").json()
            if j["state"] == "preview":
                self.assertEqual(j.get("restores"), {"corrections": 4}, j)
                self.robin.post(f"/api/profiles/{by_upload}/jobs/{jid}/confirm", headers=H)
            elif j["state"] in ("done", "failed", "discarded"):
                break
            time.sleep(0.05)
        self.assertEqual(j["state"], "done", j)
        for pid in (by_command, by_upload):
            got = self.robin.get(f"/api/profiles/{pid}/look").json()
            self.assertEqual((got["dates"], got["said"]["n"]), ([], 2), pid)
            self.assertEqual(sorted((x["title"], x["n"]) for x in got["said"]["items"]),
                             [("Lab results", 2), ("Placeholder visit (fictional)", 1)], pid)
            db = dbm.connect()
            try:
                self.assertEqual(csvmap.find(db, pid, self.COLUMNS_1671[0])["columns"], {0: "date", 1: "test", 2: "value"}, pid)
                self.assertEqual([db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0] for t in ("look_marks", "csv_maps")],
                                 [3, 1], pid)
                self.assertEqual(db.execute("SELECT import_id, used FROM csv_maps WHERE profile_id=?", (pid,)).fetchone()[:], (None, 0), "no Undo takes it")
            finally:
                db.close()
        # Ask again in a copy: the day's answer whole
        said = next(x for x in self.robin.get(f"/api/profiles/{by_upload}/look").json()["said"]["items"] if x["n"] == 2)
        self.assertEqual(self.robin.delete(f"/api/profiles/{by_upload}/look/marks/{said['id']}", headers=H).json(), {"ok": True, "n": 2})
        self.assertEqual([x["n"] for x in self.robin.get(f"/api/profiles/{by_upload}/look").json()["dates"]], [2])

    def test_a_damaged_answer_or_column_match_refuses_the_export_whole(self):   # needs-a-look 2 (#1671)
        from server import security
        src, content = self.answered("Damaged 1671 (fictional)")
        z = zipfile.ZipFile(io.BytesIO(content))
        data = json.loads(z.read("data.json"))
        with mock.patch.object(security, "_pepper", None):   # weakened: no pepper, as in the importer's sandboxed child
            self.assertEqual(export.brings(data), {"corrections": 4})
        bad_look = json.loads(json.dumps(data))
        bad_look["corrections"]["look"][0]["of"] = "x"
        bad_columns = json.loads(json.dumps(data))
        bad_columns["corrections"]["columns"][0]["columns"] = {"0": "date"}
        for bad, said in ((bad_look, "The export's Waiting for you answer 1 can't be loaded: it isn't one Waiting for you keeps."),
                          (bad_columns, "The export's spreadsheet column match 1 can't be loaded: it doesn't match a column to the test name and the result value.")):
            with self.assertRaises(ValueError) as e:
                export.check_parts(bad)
            self.assertEqual(str(e.exception), said)
            path = os.path.join(TMP, "bad-1671.zip")
            with zipfile.ZipFile(path, "w") as out:
                for name in z.namelist():
                    out.writestr(name, json.dumps(bad) if name == "data.json" else z.read(name))
            pid = self.new_profile("Refused 1671 (fictional)")
            db = dbm.connect()
            try:
                with self.assertRaisesRegex(ValueError, "can't be loaded"):
                    export.import_archive(db, pid, path)
                self.assertIsNone(records.assemble(db, pid))
                self.assertEqual([db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0] for t in ("look_marks", "csv_maps")], [0, 0])
            finally:
                db.close()

    def unit_chosen(self, name):
        """(#1648) A profile of its own with Vitamin D in ng/mL then nmol/L, and Glucose in mg/dL then "mg per dL",
        answered in Waiting for you: Vitamin D's nmol/L kept apart, "mg per dL" the same unit as mg/dL. (its id, its
        export)."""
        src = self.new_profile(name)
        lab = lambda n, unit, key, t, v, **kw: {"name": n, "unit": unit, "key": key, "panel": "", "txt": [], **kw,   # noqa: E731
                                                "pts": [[t, v, None, None, "", str(v)]]}
        db = dbm.connect()
        try:
            for x, unit_d, unit_g, t in (("a", "ng/mL", "mg/dL", D(-60) + "T09:00:00"), ("b", "nmol/L", "mg per dL", D(-30) + "T09:00:00")):
                with dbm.transaction(db):
                    records.store(db, src, {"events": [], "details": {}, "costs": [], "labs": [
                        lab("Vitamin D, 25-OH", unit_d, f"{x}:vitd", t, 30 if x == "a" else 75, loinc="1989-3"),
                        lab("Glucose", unit_g, f"{x}:glu", t, 95 if x == "a" else 92)]}, "upload", fmt="csv")
        finally:
            db.close()
        items = {x["test"]: x for x in self.robin.get(f"/api/profiles/{src}/look").json()["units"]}
        self.assertEqual(sorted(items), ["Glucose", "Vitamin D, 25-OH"])
        for test, choice in (("Vitamin D, 25-OH", "apart"), ("Glucose", "alias")):
            r = self.robin.post(f"/api/profiles/{src}/look/units", json={"ref": items[test]["ref"], "choice": choice}, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
        r = self.robin.get(f"/api/profiles/{src}/export")
        self.assertEqual(r.status_code, 200)
        return src, r.content

    def charted_units(self, pid):
        """Each lab series as served: (name, unit, join, chosen)."""
        return sorted((s["name"], s["unit"], s.get("join"), (s.get("unitAsk") or {}).get("chosen")) for s in self.data(pid)["labs"])

    def test_unit_choices_go_with_it(self):   # needs-a-look 4 (#1648)
        """A profile's unit choices (Keep apart, the same unit written another way) come back with its export, loaded
        either way, by test and unit: nothing asked again, the charts as in the source; loaded again, nothing twice."""
        src, content = self.unit_chosen("Units 1648 (fictional)")
        z = zipfile.ZipFile(io.BytesIO(content))
        data = json.loads(z.read("data.json"))
        got = sorted(data["corrections"]["units"], key=lambda x: x["test"])
        self.assertEqual([{k: v for k, v in x.items() if k not in ("at", "by")} for x in got],
                         [{"test": "Glucose", "unit": "mg per dL", "loinc": units._code({"name": "Glucose"}), "choice": "alias", "to_unit": "mg/dL"},
                          {"test": "Vitamin D, 25-OH", "unit": "nmol/L", "loinc": "1989-3", "choice": "apart", "to_unit": "ng/mL"}])
        self.assertTrue(all(isinstance(x["at"], int) and x["by"] == "robin" for x in got))
        self.assertIn("0 spreadsheet column matches, 2 unit choices", " ".join(z.read("README.txt").decode().split()))
        want = self.charted_units(src)
        self.assertIn(("Vitamin D, 25-OH (nmol/L)", "nmol/L", None, "apart"), want)
        self.assertIn(("Glucose", "mg per dL", ["mg/dL", 1.0], None), want)
        archive = os.path.join(TMP, "units-1648.zip")
        with open(archive, "wb") as f:
            f.write(content)
        by_command = self.new_profile("Units copy 1648 (fictional)")
        db = dbm.connect()
        try:
            export.import_archive(db, by_command, archive)
            export.import_archive(db, by_command, archive)   # again: nothing twice
            with dbm.transaction(db):
                again = export.restore(db, by_command, data, lambda name: None, [])
        finally:
            db.close()
        self.assertEqual((again["corrections"], again["here"]), (0, 2), "a third time: each one here already")
        by_upload = self.new_profile("Units upload 1648 (fictional)")
        db = dbm.connect()
        try:
            up = uploads.create(db, by_upload, None)
            uploads.add_file(db, by_upload, up, "sanguity-export.zip", io.BytesIO(content))
            uploads.finish(db, by_upload, up)
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{by_upload}/uploads/{up}/import", headers=H)
        jid, end = r.json()["id"], time.time() + 30
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{by_upload}/jobs/{jid}").json()
            if j["state"] == "preview":
                self.assertEqual(j.get("restores"), {"corrections": 2}, j)
                self.robin.post(f"/api/profiles/{by_upload}/jobs/{jid}/confirm", headers=H)
            elif j["state"] in ("done", "failed", "discarded"):
                break
            time.sleep(0.05)
        self.assertEqual(j["state"], "done", j)
        for pid in (by_command, by_upload):
            look_now = self.robin.get(f"/api/profiles/{pid}/look").json()
            self.assertEqual((look_now["units"], look_now["counts"]["units"], look_now["said"]["n"]), ([], 0, 2), pid)
            self.assertEqual(self.charted_units(pid), want, pid)
            db = dbm.connect()
            try:
                self.assertEqual([tuple(r) for r in db.execute("SELECT import_id, used FROM unit_choices WHERE profile_id=?", (pid,))],
                                 [(None, 0), (None, 0)], "no Undo takes them")
            finally:
                db.close()

    def test_a_damaged_unit_choice_refuses_the_export_whole(self):   # needs-a-look 4 (#1648)
        from server import security
        src, content = self.unit_chosen("Units damaged 1648 (fictional)")
        z = zipfile.ZipFile(io.BytesIO(content))
        data = json.loads(z.read("data.json"))
        with mock.patch.object(security, "_pepper", None):   # weakened: no pepper, as in the importer's sandboxed child
            self.assertEqual(export.brings(data), {"corrections": 2})
        data["corrections"]["units"][0]["choice"] = "other"
        with self.assertRaises(ValueError) as e:
            export.check_parts(data)
        self.assertEqual(str(e.exception), "The export's unit choice 1 can't be loaded: its choice isn't one Sanguity keeps.")
        path = os.path.join(TMP, "bad-1648.zip")
        with zipfile.ZipFile(path, "w") as out:
            for name in z.namelist():
                out.writestr(name, json.dumps(data) if name == "data.json" else z.read(name))
        pid = self.new_profile("Units refused 1648 (fictional)")
        db = dbm.connect()
        try:
            with self.assertRaisesRegex(ValueError, "unit choice 1 can't be loaded"):
                export.import_archive(db, pid, path)
            self.assertIsNone(records.assemble(db, pid))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        finally:
            db.close()

    def test_a_loaded_exports_match_covers_its_results(self):   # #1549
        """After an Export everything load, a lab name match covers the loaded results it filed: the load is one import
        of the data file's format, so a match (keyed on its importer, "csv") covered none of them: it counted 0 results,
        and Change or Keep as its own test moved nothing, the lab staying charted under the other test. Each loaded
        series keeps the importer it came from (its "src_fmt", which the page isn't sent), and an export of the loaded
        profile keeps it again."""
        src = self.new_profile("Matched 1549 (fictional)")
        labs = {"events": [], "details": {}, "costs": [], "labs": [
            {"name": "Hemoglobin", "unit": "g/dL", "key": "x:hgb", "panel": "CBC", "pts": [[D(-30) + "T09:00:00", 13.1, 12, 16, "", "13.1"]]},
            {"name": "Hematocrit", "unit": "%", "key": "x:hct", "panel": "CBC", "pts": [[D(-30) + "T09:00:00", 40.0, 36, 46, "", "40.0"]]},
            {"name": "HGB-X 1549", "unit": "g/dL", "key": "x:hgbx", "panel": "CBC", "pts": [[D(-20) + "T09:00:00", 12.0, 12, 16, "L", "12.0"]]}]}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, src, labs, "upload", fmt="csv")
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{src}/labmaps", json={"name": "HGB-X 1549", "target": "Hemoglobin", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        charted = lambda pid: sorted(units.test_of(s) for s in self.data(pid)["labs"] for _ in s["pts"])  # noqa: E731  (its test's, #1648)  # owner OK 2026-12-18 (Q5's pattern)
        matches = lambda pid: [(m["name"], m["target"], m["results"]) for m in self.robin.get(f"/api/profiles/{pid}/labmaps").json()["matches"]]  # noqa: E731

        def load(archive):   # an Export everything zip loaded into a profile of its own: (that profile, its match's id)
            pid = self.new_profile("Matched copy 1549 (fictional)")
            db = dbm.connect()
            try:
                export.import_archive(db, pid, archive)
            finally:
                db.close()
            return pid, self.robin.get(f"/api/profiles/{pid}/labmaps").json()["matches"][0]["id"]

        def exported(pid, name):
            path = os.path.join(TMP, name)
            with open(path, "wb") as f:
                f.write(self.robin.get(f"/api/profiles/{pid}/export").content)
            return path
        pid, mid = load(exported(src, "matched-1549.zip"))
        self.assertEqual(charted(pid), ["Hematocrit", "Hemoglobin", "Hemoglobin"])
        self.assertEqual(matches(pid), [("HGB-X 1549", "Hemoglobin", 1)], "the loaded result counted")
        self.assertFalse(any("src_fmt" in s for s in self.data(pid)["labs"]), "not sent to the page")
        r = self.robin.patch(f"/api/profiles/{pid}/labmaps/{mid}", json={"target": "Hematocrit", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        self.assertEqual(charted(pid), ["Hematocrit", "Hematocrit", "Hemoglobin"], "Change moves the loaded result")
        r = self.robin.patch(f"/api/profiles/{pid}/labmaps/{mid}", json={"target": None, "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        self.assertEqual(charted(pid), ["HGB-X 1549", "Hematocrit", "Hemoglobin"], "Keep as its own test moves it")
        again, _ = load(exported(pid, "matched-1549-again.zip"))   # the loaded profile's export: its importer kept again
        self.assertEqual(matches(again), [("HGB-X 1549", None, 1)])

    def test_an_uploaded_exports_match_covers_its_results(self):   # #1549
        """The same for an Export everything zip uploaded on the import page (the "sanguity" importer, which leaves out
        each record's import of the exporting install): the match counts the loaded result and Change and Keep as its
        own test move it; and the uploaded profile's export, uploaded again, keeps the importer the lab first came from
        (not the upload's)."""
        src = self.new_profile("Matched upload 1549 (fictional)")
        labs = {"events": [], "details": {}, "costs": [], "labs": [
            {"name": "Hemoglobin", "unit": "g/dL", "key": "x:hgb", "panel": "CBC", "pts": [[D(-30) + "T09:00:00", 13.1, 12, 16, "", "13.1"]]},
            {"name": "Hematocrit", "unit": "%", "key": "x:hct", "panel": "CBC", "pts": [[D(-30) + "T09:00:00", 40.0, 36, 46, "", "40.0"]]},
            {"name": "HGB-Y 1549", "unit": "g/dL", "key": "x:hgby", "panel": "CBC", "pts": [[D(-20) + "T09:00:00", 12.0, 12, 16, "L", "12.0"]]}]}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, src, labs, "upload", fmt="csv")
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{src}/labmaps", json={"name": "HGB-Y 1549", "target": "Hemoglobin", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        charted = lambda pid: sorted(units.test_of(s) for s in self.data(pid)["labs"] for _ in s["pts"])  # noqa: E731  (its test's, #1648)  # owner OK 2026-12-18 (Q5's pattern)
        listed = lambda pid: self.robin.get(f"/api/profiles/{pid}/labmaps").json()["matches"]  # noqa: E731

        def uploaded(of):   # of's Export everything zip uploaded on the import page of a profile of its own, and saved
            pid, zipped = self.new_profile("Uploaded copy 1549 (fictional)"), self.robin.get(f"/api/profiles/{of}/export").content
            db = dbm.connect()
            try:
                up = uploads.create(db, pid, None)
                uploads.add_file(db, pid, up, "sanguity-export.zip", io.BytesIO(zipped))
                uploads.finish(db, pid, up)
            finally:
                db.close()
            r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", headers=H)
            jid, end = r.json()["id"], time.time() + 30
            while time.time() < end:
                j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
                if j["state"] == "preview":
                    self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H)
                elif j["state"] in ("done", "failed", "discarded"):
                    break
                time.sleep(0.05)
            self.assertEqual(j["state"], "done", j)
            return pid
        pid = uploaded(src)
        self.assertEqual(charted(pid), ["Hematocrit", "Hemoglobin", "Hemoglobin"])
        self.assertEqual([(m["name"], m["target"], m["results"]) for m in listed(pid)], [("HGB-Y 1549", "Hemoglobin", 1)], "the uploaded result counted")
        self.assertFalse(any("src_fmt" in s for s in self.data(pid)["labs"]), "not sent to the page")
        mid = listed(pid)[0]["id"]
        r = self.robin.patch(f"/api/profiles/{pid}/labmaps/{mid}", json={"target": "Hematocrit", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        self.assertEqual(charted(pid), ["Hematocrit", "Hematocrit", "Hemoglobin"], "Change moves the uploaded result")
        r = self.robin.patch(f"/api/profiles/{pid}/labmaps/{mid}", json={"target": None, "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        self.assertEqual(charted(pid), ["HGB-Y 1549", "Hematocrit", "Hemoglobin"], "Keep as its own test moves it")
        again = uploaded(pid)   # the uploaded profile's export, uploaded: the lab's first importer, "csv", kept
        self.assertEqual([(m["name"], m["target"], m["results"], m["importer"]) for m in listed(again)], [("HGB-Y 1549", None, 1, "csv")])

    def test_a_costs_mark_of_another_kind_refuses_the_export(self):
        def marks(*values):
            return export.check_parts({"events": [], "corrections": {"marks": [{"key": f"m{n}", "value": v, "at": 5} for n, v in enumerate(values)]}})["marks"]
        kept = [{"hsa": "HSA"}, {"hsa": "FSA"}, {"hsa": ""}, {"claim": "f:c1"}, {"claim": ""}, {"same": True}, {"same": False, "hsa": "HSA", "claim": "f:c1"}]
        self.assertEqual([v for _, (_, v) in marks(*kept)], kept, "each the Costs tab makes")
        for v in ({"hsa": 5}, {"hsa": True}, {"hsa": ["a"]}, {"hsa": {"a": 1}}, {"hsa": "text"}, {"claim": 5}, {"claim": ["a"]}, {"claim": {"a": 1}}, {"same": 1}, {"same": "no"}):
            with self.subTest(v), self.assertRaises(ValueError) as r:
                marks({"hsa": "HSA"}, v)
            self.assertEqual(str(r.exception), "The export's Costs mark 2 can't be loaded: it isn't a mark the Costs tab makes.")

    def test_a_correction_that_says_what_was_there_in_another_kind_refuses_the_export(self):
        def sent(**value):
            return export.check_parts({"events": [], "corrections": {"edits": [
                {"action": "hide", "key": "f:v1", "value": {"was": {"k": "visit", "t": D(-60), "title": "Visit (fictional)"}}, "at": 5},
                {"action": "hide", "key": "f:v2", "value": value, "at": 5}]}})["edits"]
        self.assertEqual([len(sent()), len(sent(was=None))], [2, 2], "one that doesn't say loads")
        for was in ("text", 5, True, ["a"], []):
            with self.subTest(was), self.assertRaises(ValueError) as r:
                sent(was=was)
            self.assertEqual(str(r.exception), "The export's correction 2 can't be loaded: what it changed can't be read.")

    def test_a_saved_time_past_the_calendar_is_left_out(self):
        """An entry whose "at" or "changed" no date can be made of loads as one that says none: its records open, on a link
        that ends on a day too."""
        from server import share_links, summary
        day, now = int(time.time()) - 9 * 86400, int(time.time())
        for far in (2**42 - 1, now * 1000, 253402300800):   # (the last: 10000-01-01)
            with self.subTest(far):
                pid = self.new_profile(f"Far times {far} (fictional)")
                who = {"by": "robin", "at": far, "changed": far, "changed_by": "robin"}
                data = {"events": [{**FILE["events"][4], "imp": 1}], "details": {"5": FILE["details"]["5"]}, "labs": [], "costs": [],
                        "medEntries": [{"key": "fictionamide", "own": False, "note": "with food", **who}],
                        "doses": [{"med": "fictionamide", "name": "Fictionamide 10 mg", "t": D(-3) + "T08:08", "status": "taken", "slot": "08:00", **who}],
                        "familyEntries": [{"key": "own:0123456789abcdef", "own": True, "relation": "Aunt", "conditions": [], "deceased": True, **who}],
                        "prep": [{"appt": None, "visit": None, "done": False, "items": [], **who}],
                        "corrections": {"units": [{"test": "Fictionol", "unit": "mg/dL", "loinc": None, "choice": "apart", "to_unit": "g/L", "at": far}],
                                        "columns": [{"headers": ["When", "Test", "Value"], "columns": {"0": "date", "1": "test", "2": "value"}, "at": far}],
                                        "labmaps": [{"importer": "csv", "name": "Fictionol", "unit": "mg/dL", "loinc": "", "target": None, "checked": True, "at": far}],
                                        "look": [{"kind": "date_ok", "of": "event", "key": "f:v1", "at": far,
                                                  "value": {"batch": "0123456789abcdef", "why": "ahead", "n": 1, "title": "T", "label": "L", "t": "2026-01-02"}}]}}
                db = dbm.connect()
                try:
                    with dbm.transaction(db):
                        records.store(db, pid, data, "upload", fmt="sanguity")
                        export.restore(db, pid, data, lambda name: None, [])
                    for table, column in (("med_entries", "created"), ("med_doses", "created"), ("family_entries", "created"), ("unit_choices", "created"),
                                          ("csv_maps", "created"), ("labmaps", "created"), ("look_marks", "created")):
                        (at,), = db.execute(f"SELECT {column} FROM {table} WHERE profile_id=?", (pid,)).fetchall()
                        self.assertTrue(now <= at < now + 600, f"{table}: when it was loaded")
                    self.assertEqual(db.execute("SELECT changed FROM med_doses WHERE profile_id=?", (pid,)).fetchone()[0], None)
                finally:
                    db.close()
                p = f"/api/profiles/{pid}"
                r = self.robin.post(p + "/summary/preview", json={"sections": ["family", "medications"]}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(self.robin.get(p + "/data").status_code, 200)
                r = self.robin.post(p + "/links", json={"sections": ["medications"], "labs": [], "from": None, "to": D(-1), "hours": 1,
                                                        "seen_as": None, "label": "far", "internet": False}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                r = client().post("/api/share/view", json={"token": r.json()["path"].split("#", 1)[1]}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(export._who({"by": "robin", "at": day, "changed": now}), ("robin", day, now, None), "an ordinary one is kept")

    def test_a_damaged_export_is_refused_whole(self):
        z = zipfile.ZipFile(io.BytesIO(self.export()))
        data = json.loads(z.read("data.json"))
        data["doses"][0]["status"] = "maybe"
        bad = os.path.join(TMP, "bad.zip")
        with zipfile.ZipFile(bad, "w") as out:
            for name in z.namelist():
                out.writestr(name, json.dumps(data) if name == "data.json" else z.read(name))
        pid = self.new_profile("Refused (fictional)")
        db = dbm.connect()
        try:
            with self.assertRaisesRegex(ValueError, "logged dose 1 can't be loaded"):
                export.import_archive(db, pid, bad)
            self.assertIsNone(records.assemble(db, pid))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM journal WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        finally:
            db.close()

    def test_an_export_loaded_as_a_picture_is_refused(self):   # #1484
        """An imported HTML record's <img src="…/export"> loaded the export as a picture, and so logged an export in
        the activity of whoever opened it: a request the browser says is for anything but a page or a fetch
        (Sec-Fetch-Dest) is refused, and nothing is logged; a page's, a fetch's and one that doesn't say are as before."""
        def exports():
            db = dbm.connect()
            try:
                return db.execute("SELECT COUNT(*) FROM activity WHERE action='export' AND profile_id=?", (self.pid,)).fetchone()[0]
            finally:
                db.close()
        before = exports()
        for dest in ("image", "iframe", "style", "script", "font", "video", "object", "embed"):
            for q in ("", "?cycle=1", "?format=fhir"):
                r = self.robin.get(f"/api/profiles/{self.pid}/export{q}", headers={"Sec-Fetch-Dest": dest})
                self.assertEqual(r.status_code, 403, (dest, q))
                self.assertNotIn(b"PK", r.content[:2])
        self.assertEqual(exports(), before, "a refused export logs nothing")
        for dest in ("document", "empty", None):
            r = self.robin.get(f"/api/profiles/{self.pid}/export", headers={"Sec-Fetch-Dest": dest} if dest else {})
            self.assertEqual((r.status_code, r.content[:2]), (200, b"PK"), dest)
        self.assertEqual(exports(), before + 3)

    def test_activity_log_only_in_an_owners_export(self):
        self.assertEqual(self.lee.get(f"/api/profiles/{self.pid}/activity").status_code, 403)
        mine = zipfile.ZipFile(io.BytesIO(self.export("robin")))
        theirs = zipfile.ZipFile(io.BytesIO(self.export("lee")))
        self.assertIn("activity.json", mine.namelist())
        self.assertTrue(json.loads(mine.read("activity.json")))
        self.assertIn("activity.json      who opened", mine.read("README.txt").decode())
        self.assertNotIn("activity.json", theirs.namelist())
        self.assertNotIn("activity.json", theirs.read("README.txt").decode())
        # the rest is the same
        self.assertEqual(sorted(n for n in mine.namelist() if n != "activity.json"), sorted(theirs.namelist()))

    def upload(self, pid, files):
        """An upload of {path: bytes} into profile pid as the import page sends one: {path: bytes} of what it keeps."""
        up = self.robin.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
        for path, blob in files.items():
            r = self.robin.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": path}, content=blob,
                               headers={**H, "Content-Type": "application/octet-stream"})
            self.assertEqual(r.status_code, 200, r.text)
        r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        db = dbm.connect()
        try:
            kept = uploads.manifest(db, pid, up)
            self.assertEqual(r.json()["files"], len(kept), "the reply counts what's kept")
            with uploads.open_plain(db, pid, up) as plain:
                out = {}
                for k, v in plain.items():
                    with open(v, "rb") as f:
                        out[k] = f.read()
                return up, out
        finally:
            db.close()

    def test_an_uploaded_export_keeps_only_what_its_profile_imports(self):
        """#918: an owner's export uploaded on another profile's import page (as Sharing says, to move a profile) kept
        every file of its zip as the upload's, and an upload is in every editor's Export everything: the activity log,
        owners only where it came from (#589: who opened it, from where), was then downloaded by the new profile's
        editors; and its cycle records stayed whatever cycle tracking was there. Now the upload keeps no activity.json,
        and cycle/cycle.json only while cycle tracking is on there, until it's turned off or the cycle data deleted."""
        from server import cycle_tracking
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                cycle_tracking.turn(db, self.pid, True, self.uid["robin"])
            r = self.robin.get(f"/api/profiles/{self.pid}/export?cycle=1")   # an owner's, with the cycle records ticked
            with dbm.transaction(db):
                cycle_tracking.turn(db, self.pid, False, self.uid["robin"])
            self.assertEqual(r.status_code, 200, r.text[:300])
            blob = r.content
            self.assertTrue({"activity.json", "cycle/cycle.json", "data.json", "README.txt"} <= set(zipfile.ZipFile(io.BytesIO(blob)).namelist()))
            pid = self.new_profile("Moved by upload (fictional)")
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uid["lee"], pid))
            # alone, unpacked at the top; beside another file, in a folder of its own: neither keeps the activity log,
            # nor, with tracking off here, the cycle records
            _, alone = self.upload(pid, {"sanguity-export.zip": blob})
            _, beside = self.upload(pid, {"sanguity-export.zip": blob, "notes.txt": b"fictional"})
            self.assertTrue({"data.json", "README.txt", "settings.json"} <= set(alone), sorted(alone))
            self.assertFalse([p for p in alone if p.endswith(("activity.json", "cycle.json"))], sorted(alone))
            self.assertTrue({"sanguity-export/data.json", "notes.txt"} <= set(beside), sorted(beside))
            self.assertFalse([p for p in beside if p.endswith(("activity.json", "cycle.json"))], sorted(beside))
            self.assertFalse([p for p in alone.values() if b'"action": "view"' in p], "no file holds the log")
            # a zip that only looks like one (no README of an export's) is kept whole: nothing of the person's is lost
            other = io.BytesIO()
            with zipfile.ZipFile(other, "w") as z:
                z.writestr("data.json", '{"events": []}')
                z.writestr("activity.json", "[]")
            hand, kept = self.upload(pid, {"hand-made.zip": other.getvalue()})
            self.assertEqual(sorted(kept), ["activity.json", "data.json"])
            # so the new profile's editor, who can't read its activity log, finds none of the old one's either
            self.assertEqual(self.lee.get(f"/api/profiles/{pid}/activity").status_code, 403)
            theirs = zipfile.ZipFile(io.BytesIO(self.lee.get(f"/api/profiles/{pid}/export").content)).namelist()
            self.assertEqual([n for n in theirs if n.startswith("uploads/") and n.endswith(("activity.json", "cycle.json"))],
                             [f"uploads/{hand}/activity.json"], "only the hand-made zip's, which no export made")
            # one an older version kept whole loses them at the next start (strip_all, main.py), and an export loaded
            # with the command line keeps neither its own activity log nor its uploads' (import_archive)
            old = uploads.create(db, pid, None)
            uploads.add_file(db, pid, old, "sanguity-export.zip", io.BytesIO(blob))
            uploads.finish(db, pid, old)
            self.assertIn("activity.json", uploads.manifest(db, pid, old))
            with dbm.transaction(db):   # (an export holds a data.json once something's imported)
                records.store(db, pid, {"events": [FILE["events"][0]], "details": {}, "labs": [], "costs": []}, "dataset")
            archive = os.path.join(TMP, "with-uploads.zip")
            with open(archive, "wb") as f:
                f.write(self.robin.get(f"/api/profiles/{pid}/export").content)
            moved = self.new_profile("Moved again (fictional)")
            export.import_archive(db, moved, archive)
            self.assertFalse(os.path.exists(os.path.join(prof.profile_dir(moved), "imported", "activity.json")))
            held = [p for (u,) in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state='ready'", (moved,))
                    for p in uploads.manifest(db, moved, u) if p.endswith(("activity.json", "cycle.json"))]
            self.assertEqual(held, ["activity.json"], "the hand-made zip's alone")
            self.assertGreaterEqual(export.strip_all(db), 1)
            self.assertNotIn("activity.json", uploads.manifest(db, pid, old))
            self.assertIn("data.json", uploads.manifest(db, pid, old))
            # with cycle tracking on here, its cycle records stay (still never its log), until tracking is turned off
            with dbm.transaction(db):
                cycle_tracking.turn(db, pid, True, self.uid["robin"])
            up, on = self.upload(pid, {"sanguity-export.zip": blob})
            self.assertIn("cycle/cycle.json", on)
            self.assertNotIn("activity.json", on)
            self.assertEqual(self.robin.put(f"/api/profiles/{pid}/cycle", json={"on": False}, headers=H).status_code, 200)
            self.assertNotIn("cycle/cycle.json", uploads.manifest(db, pid, up))
            self.assertIn("data.json", uploads.manifest(db, pid, up))
        finally:
            db.close()

    def test_an_export_loaded_before_loses_its_activity_log_at_start(self):   # #948
        """Since #918 an export loaded with the command line keeps neither its activity log nor its cycle records; one
        loaded before still held them in the profile's imported/ (its old one's history, owners only where it came from,
        in every backup). The start's sweep removes them, from an older version's imported/ and from an import's own
        folder, and nothing else of what it was loaded from."""
        archive = os.path.join(TMP, "for-948.zip")
        with open(archive, "wb") as f:
            f.write(self.export())
        older, newer = self.new_profile("Loaded long ago (fictional)"), self.new_profile("Loaded before #918 (fictional)")
        db = dbm.connect()
        try:
            for pid in (older, newer):
                export.import_archive(db, pid, archive)
            old = prof.imported_dir(older)   # as an older version unpacked it: straight into imported/
            for n in os.listdir(prof.imported_dir(older, records.imports(db, older)[0])):
                os.replace(os.path.join(prof.imported_dir(older, records.imports(db, older)[0]), n), os.path.join(old, n))
            os.rmdir(prof.imported_dir(older, records.imports(db, older)[0]))
            folders = [old, prof.imported_dir(newer, records.imports(db, newer)[0])]
            for d in folders:   # what #918 left out, as it was kept before
                crypto.write_file(os.path.join(d, "activity.json"), b'[{"action": "view", "actor": "someone"}]')
                os.makedirs(os.path.join(d, "cycle"), exist_ok=True)
                crypto.write_file(os.path.join(d, "cycle", "cycle.json"), b'{"records": []}')
            had = {d: sorted(os.listdir(d)) for d in folders}
            self.assertGreaterEqual(prof.sweep_imported(db), 2)
            for d in folders:
                self.assertFalse(os.path.exists(os.path.join(d, "activity.json")), d)
                self.assertFalse(os.path.exists(os.path.join(d, "cycle", "cycle.json")), d)
                self.assertEqual(sorted(os.listdir(d)), [n for n in had[d] if n not in ("activity.json", "cycle")], "the rest kept")
        finally:
            db.close()

    def test_an_upload_with_both_exports_keeps_only_what_its_profile_imports(self):
        """#918 with #555: an upload holding an export of Sanguity's (its activity log and cycle records) beside an Apple
        Health export.xml (sexual activity, cycle records): wherever an upload is kept or changed, both strips run.
        Finished with cycle tracking off here, it keeps neither the log nor sexual activity, nor either's cycle records;
        with tracking on, both's cycle records stay until it's turned off; put back from an export loaded with the
        command line (import_archive), as an older version kept it whole, it keeps none of them either."""
        from server import cycle_tracking
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            health = f.read()
        cycle_hk, never_hk = b"hkcategorytypeidentifiermenstrualflow", b"hkcategorytypeidentifiersexualactivity"
        self.assertTrue(cycle_hk in health.lower() and never_hk in health.lower())
        db = dbm.connect()

        def held(pid, up):
            with uploads.open_plain(db, pid, up) as plain:
                out = {}
                for k, v in plain.items():
                    with open(v, "rb") as f:
                        out[k] = f.read()
                return out

        def says(files):   # what an upload holds of each: the log, the export's cycle records, the export.xml's
            xml = files["apple_health_export/export.xml"].lower()
            return {"log": any(p.endswith("activity.json") for p in files), "cycle": any(p.endswith("cycle.json") for p in files),
                    "hk cycle": cycle_hk in xml, "hk sexual activity": never_hk in xml}
        try:
            src = self.new_profile("Both exports' source (fictional)")   # (turned off again, its cycle data would be
            with dbm.transaction(db):                                    # waiting to be deleted, so never exported)
                records.store(db, src, FILE, "dataset")
                cycle_tracking.turn(db, src, True, self.uid["robin"])
            r = self.robin.get(f"/api/profiles/{src}/export?cycle=1")   # an owner's, with the cycle records ticked
            self.assertEqual(r.status_code, 200, r.text[:300])
            self.assertTrue({"activity.json", "cycle/cycle.json"} <= set(zipfile.ZipFile(io.BytesIO(r.content)).namelist()))
            both = {"sanguity-export.zip": r.content, "apple_health_export/export.xml": health}
            pid = self.new_profile("Both exports (fictional)")
            # off here: finished, it keeps neither the log nor sexual activity, nor any cycle record
            _, off = self.upload(pid, both)
            self.assertIn("sanguity-export/data.json", off)
            self.assertEqual(says(off), {"log": False, "cycle": False, "hk cycle": False, "hk sexual activity": False})
            # on: the cycle records of both stay, never the log nor sexual activity; turned off, they go from both
            with dbm.transaction(db):
                cycle_tracking.turn(db, pid, True, self.uid["robin"])
            up, on = self.upload(pid, both)
            self.assertEqual(says(on), {"log": False, "cycle": True, "hk cycle": True, "hk sexual activity": False})
            self.assertEqual(self.robin.put(f"/api/profiles/{pid}/cycle", json={"on": False}, headers=H).status_code, 200)
            self.assertEqual(says(held(pid, up)), {"log": False, "cycle": False, "hk cycle": False, "hk sexual activity": False})
            # an upload an older version kept whole, in an export loaded with the command line: put back without them
            whole = uploads.create(db, pid, None)
            for path, blob in both.items():
                uploads.add_file(db, pid, whole, path, io.BytesIO(blob))
            uploads.finish(db, pid, whole)
            self.assertEqual(says(held(pid, whole)), {"log": True, "cycle": True, "hk cycle": True, "hk sexual activity": True})
            with dbm.transaction(db):   # (an export holds a data.json once something's imported)
                records.store(db, pid, {"events": [FILE["events"][0]], "details": {}, "labs": [], "costs": []}, "dataset")
            archive = os.path.join(TMP, "with-both-uploads.zip")
            with open(archive, "wb") as f:
                f.write(self.robin.get(f"/api/profiles/{pid}/export").content)
            moved = self.new_profile("Both exports, moved (fictional)")
            export.import_archive(db, moved, archive)
            back = [held(moved, u) for (u,) in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state='ready'", (moved,))]
            self.assertEqual(len(back), 3)
            for files in back:
                self.assertEqual(says(files), {"log": False, "cycle": False, "hk cycle": False, "hk sexual activity": False})
        finally:
            db.close()

    def test_an_export_uploaded_again_updates_its_records_in_place(self):
        """#920 beside #918: a profile's export uploaded on another profile's import page (kept without its activity log),
        then its next export, after the first profile's portal file stopped a medication and resolved a problem: the
        same records, from the same source, are updated in place there too, nothing added beside them, and the upload
        still keeps no activity log."""
        def bundle(*resources):
            return json.dumps({"resourceType": "Bundle", "type": "collection",
                               "entry": [{"fullUrl": f"https://portal.example/fhir/{r['resourceType']}/{r['id']}", "resource": r} for r in resources]})
        status = lambda code: {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": code}]}   # noqa: E731
        pat = {"resourceType": "Patient", "id": "p1", "name": [{"family": "Example", "given": ["Pat"]}], "birthDate": "1980-02-02"}
        med = {"resourceType": "MedicationRequest", "id": "mr-1", "status": "active", "intent": "order", "subject": {"reference": "Patient/p1"},
               "medicationCodeableConcept": {"text": "Metoprolol succinate 25 mg tablet"}, "authoredOn": "2026-03-01"}
        cond = {"resourceType": "Condition", "id": "c-1", "subject": {"reference": "Patient/p1"}, "code": {"text": "Atrial fibrillation"},
                "clinicalStatus": status("active"), "onsetDateTime": "2026-02-20", "recordedDate": "2026-02-20"}

        def imported(pid, files):   # uploaded and saved, as the import page does: the job
            up, kept = self.upload(pid, files)
            r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
            self.assertEqual(r.status_code, 202, r.text)
            jid, end = r.json()["id"], time.time() + 30
            while time.time() < end:
                j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
                if j["state"] == "preview":
                    self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={"keep": []}, headers=H).status_code, 202)
                elif j["state"] in ("done", "failed", "discarded"):
                    break
                time.sleep(0.05)
            self.assertEqual(j["state"], "done", j)
            return j, kept

        def said(pid):
            d = self.data(pid)
            return ([(m["name"], m["spans"][-1]["open"]) for m in d.get("medications") or []],
                    [(x.get("name"), x.get("status")) for x in d.get("problems") or []])
        src, dst = self.new_profile("Portal's (fictional)"), self.new_profile("Moved by upload again (fictional)")
        imported(src, {"portal-2026-03.json": bundle(pat, med, cond).encode()})
        _, kept = imported(dst, {"sanguity-export.zip": self.robin.get(f"/api/profiles/{src}/export").content})
        self.assertNotIn("activity.json", kept)
        self.assertEqual(said(dst), ([("Metoprolol succinate 25 mg tablet", True)], [("Atrial fibrillation", "Active")]))
        imported(src, {"portal-2026-11.json": bundle(pat, {**med, "status": "stopped"},
                                                     {**cond, "clinicalStatus": status("resolved"), "abatementDateTime": "2026-10-15"}).encode()})
        job, kept = imported(dst, {"sanguity-export.zip": self.robin.get(f"/api/profiles/{src}/export").content})
        self.assertNotIn("activity.json", kept)
        self.assertEqual(job["counts"].get("changed"), 2, job["counts"])
        self.assertEqual(said(dst), ([("Metoprolol succinate 25 mg tablet", False)], [("Atrial fibrillation", "Resolved")]),
                         "updated in place: the medication stopped, the problem resolved, nothing added beside")


    def test_records_without_source_keys_are_found_again_in_an_export(self):   # #1190
        """A profile kept in step with the setup build (its records have no source keys, as build.py writes them): its
        export uploaded on another profile's import page is all new once and all already there the second time; and on
        its own import page, all already there. Nothing is added twice."""
        built = {"events": [{"id": 1, "t": D(-70) + "T09:00:00", "k": "visit", "title": "Build visit (fictional)", "sub": "Dr Example"},
                            {"id": 2, "t": D(-65) + "T08:00:00", "k": "lab", "title": "Lab draw", "sub": "1 result"},
                            {"id": 3, "t": D(-65) + "T08:00:00", "k": "labitem", "title": "Ferritin", "sub": ""}],
                 "details": {"2": {"type": "labday", "ids": [3]},
                             "3": {"type": "result", "order": "Ferritin", "rows": [["Ferritin", "40", "ug/L", "", ""]]}},
                 "labs": [{"name": "Ferritin", "unit": "ug/L", "panel": "Iron", "pts": [[D(-65) + "T08:00:00", 40, 20, 200, "", "40"]]}],
                 "costs": []}
        a, b = self.new_profile("Built (fictional)"), self.new_profile("Built, copied (fictional)")
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, a, json.loads(json.dumps(built)), "build")
        finally:
            db.close()
        r = self.robin.get(f"/api/profiles/{a}/export")
        self.assertEqual(r.status_code, 200)
        z = zipfile.ZipFile(io.BytesIO(r.content))
        files = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}

        def job(pid, jid, states):
            end = time.time() + 30
            while time.time() < end:
                j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
                if j["state"] in states:
                    return j
                time.sleep(0.05)
            self.fail(j)

        def previewed(pid):
            up, _ = self.upload(pid, files)
            r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
            self.assertEqual(r.status_code, 202, r.text)
            return job(pid, r.json()["id"], ("preview", "done", "failed", "discarded"))

        def saved(pid, j):
            r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", json={"keep": []}, headers=H)
            self.assertEqual(r.status_code, 202, r.text)
            return job(pid, j["id"], ("done", "failed", "discarded"))

        def count(pid):
            d = self.data(pid)
            return len(d["events"]), sum(len(s["pts"]) for s in d.get("labs") or [])

        j = previewed(b)
        self.assertTrue(j.get("new"), j)
        self.assertEqual(saved(b, j)["state"], "done")
        self.assertEqual(count(b), (3, 1))
        j = previewed(b)   # the same export again
        self.assertFalse(j.get("new"), j)
        self.assertEqual(j["duplicates"]["events"], 3, j["duplicates"])
        self.assertIn(saved(b, j)["state"], ("done", "discarded"))   # (nothing new: nothing to save)
        self.assertEqual(count(b), (3, 1), "nothing added twice")
        j = previewed(a)   # the profile's own export, on its own import page
        self.assertFalse(j.get("new"), j)
        self.assertEqual(j["duplicates"]["events"], 3, j["duplicates"])
        self.assertEqual(count(a), (3, 1))

    # (#1401) Export everything names each document by its date and title; loading an export keeps none of that on disk
    BEFORE = os.path.join(ROOT, "tests", "fixtures", "export", "before-names.zip")   # made by Export everything at dev e8c2a59

    def loaded(self, archive, name):
        """archive loaded into a new profile named name with the command line's import_archive: (pid, {title: (its
        link in the records, the bytes it serves)}, every file and folder name in the profile's folder)."""
        pid = self.new_profile(name)
        db = dbm.connect()
        try:
            export.import_archive(db, pid, archive)
        finally:
            db.close()
        d = self.data(pid)
        titles = {e["id"]: e["title"] for e in d["events"]}
        docs = {titles[int(k)]: (x["url"], self.robin.get("/" + x["url"].split("#")[0]).content)
                for k, x in d["details"].items() if isinstance(x, dict) and x.get("type") == "file" and x.get("url")}
        on_disk = [n for _, dirs, files in os.walk(prof.profile_dir(pid)) for n in dirs + files]
        return pid, docs, on_disk

    def test_an_export_from_before_its_names_loads(self):
        pid, docs, on_disk = self.loaded(self.BEFORE, "Before names (fictional)")
        letter, note = docs["Letter from Dr. Lin (fictional)"], docs["Visit note (fictional)"]
        self.assertEqual(letter[1], b"%PDF-1.4 fictional letter\n%%EOF\n")
        self.assertTrue(letter[0].endswith("#page=1"), letter[0])
        self.assertEqual(note[1], b'<p>Fictional visit note</p><img src="note_files/a.png">')
        self.assertTrue(note[0].endswith("/note.htm"), note[0])
        self.assertNotIn("letter-lin.pdf", on_disk, "the stored name isn't kept on disk")
        self.assertIn("note.htm", on_disk, "an HTML record keeps its name: its pages link by it")
        self.assertIn("a.png", on_disk)
        db = dbm.connect()
        try:
            names = sorted(os.path.basename(crypto.dec(r[0])) for r in db.execute("SELECT path FROM documents WHERE profile_id=?", (pid,)))
            first = sorted(r[0] for r in db.execute("SELECT id FROM documents WHERE profile_id=?", (pid,)))
            export.import_archive(db, pid, self.BEFORE)   # the same export again: the same documents
            again = sorted(r[0] for r in db.execute("SELECT id FROM documents WHERE profile_id=?", (pid,)))
        finally:
            db.close()
        self.assertRegex(names[0], r"^[0-9a-f]{32}\.pdf$")
        self.assertEqual(names[1], "note.htm")
        self.assertEqual(again, first)

    def test_an_export_named_by_titles_keeps_no_title_on_disk(self):
        named = os.path.join(TMP, "titles-1401.zip")
        with zipfile.ZipFile(self.BEFORE) as z, zipfile.ZipFile(named, "w") as out:   # as Export everything names them now
            for n in z.namelist():
                body = z.read(n)
                if n == "data.json":
                    body = body.replace(b"letter-lin.pdf", b"2026-10-26 Letter from Dr. Lin (fictional).pdf")
                out.writestr(n.replace("letter-lin.pdf", "2026-10-26 Letter from Dr. Lin (fictional).pdf"), body)
        _, docs, on_disk = self.loaded(named, "Titles (fictional)")
        self.assertEqual(docs["Letter from Dr. Lin (fictional)"][1], b"%PDF-1.4 fictional letter\n%%EOF\n")
        self.assertFalse([n for n in on_disk if "Lin" in n], on_disk)

    def test_a_lone_surrogate_in_an_exports_parts_is_kept_as_fffd(self):   # #1892
        """A hand-edited data.json whose follow-up's or journal's text holds a lone surrogate loads: export.restore keeps
        it as U+FFFD, as records.store keeps a record's."""
        db = dbm.connect()
        try:
            data = export.plan(db, self.pid)["data"]
            data["followups"] = [{"text": "Book the MRI \ud83d", "done": False, "due": D(30), "by": "lee\udfff", "at": 1764000000}]
            pid = prof.create_profile(db, "Lone surrogate parts (fictional)", owner_id=self.uid["robin"])
            with dbm.transaction(db):
                n = export.restore(db, pid, data, lambda f: None, [])
            self.assertEqual(n["followups"], 1)
            (b,) = [json.loads(crypto.dec(b)) for (b,) in db.execute("SELECT body FROM followups WHERE profile_id=?", (pid,))]
            self.assertEqual(b["text"], "Book the MRI \ufffd")
        finally:
            db.close()

    def test_an_export_whose_data_holds_a_lone_surrogate_loads(self):
        # a "\ud800" escape in data.json, beside a linked document: its links are moved without writing it as UTF-8.
        # (In a record's own text it loads as U+FFFD since #1892: test_a_lone_surrogate_in_an_exports_parts_is_kept_as_fffd.)
        lone = os.path.join(TMP, "surrogate-1401.zip")
        with zipfile.ZipFile(self.BEFORE) as z, zipfile.ZipFile(lone, "w") as out:
            for n in z.namelist():
                body = z.read(n)
                if n == "data.json":
                    body = body.replace(b'"labs":[]', b'"labNames":{"x":"Fictional \\ud800 lab"},"labs":[]')
                    self.assertIn(b"\\ud800", body)
                out.writestr(n, body)
        _, docs, _ = self.loaded(lone, "Lone surrogate (fictional)")
        self.assertEqual(docs["Letter from Dr. Lin (fictional)"][1], b"%PDF-1.4 fictional letter\n%%EOF\n")

    def dataset(self, name, files, events, details):
        """A new profile named name, with the records events and details imported from a folder holding files."""
        src = os.path.join(TMP, "".join(c if c.isalnum() else "-" for c in name))
        for rel, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(src, *rel.split("/"))), exist_ok=True)
            with open(os.path.join(src, *rel.split("/")), "wb") as f:
                f.write(body)
        with open(os.path.join(src, "data.json"), "w", encoding="utf-8") as f:
            json.dump({"events": events, "details": details, "labs": [], "costs": []}, f)
        pid = self.new_profile(name)
        db = dbm.connect()
        try:
            prof.import_dataset(db, pid, src)
        finally:
            db.close()
        return pid

    def stored_docs(self, pid):
        """The profile's documents: [the stored file's name]."""
        db = dbm.connect()
        try:
            return [os.path.basename(crypto.dec(r[0])) for r in db.execute("SELECT path FROM documents WHERE profile_id=?", (pid,))]
        finally:
            db.close()

    def test_two_records_linking_one_document_export_it_once(self):
        pid = self.dataset("One file, two records (fictional)", {"docs/a.pdf": b"%PDF-1.4 fictional shared"},
                           [{"id": 1, "t": "2026-10-26T09:00:00", "k": "letter", "title": "Letter (fictional)", "key": "n:1"},
                            {"id": 2, "t": "2026-10-27T09:00:00", "k": "document", "title": "Same letter (fictional)", "key": "n:2"}],
                           {"1": {"type": "file", "url": "docs/a.pdf", "ext": "pdf"}, "2": {"type": "file", "url": "docs/a.pdf#page=2", "ext": "pdf"}})
        self.assertEqual(len(self.stored_docs(pid)), 1)
        archive = os.path.join(TMP, "shared-1401.zip")
        with open(archive, "wb") as f:
            f.write(self.robin.get(f"/api/profiles/{pid}/export").content)
        z = zipfile.ZipFile(archive)
        entries = [n for n in z.namelist() if n.startswith("documents/")]
        self.assertEqual(len(entries), 1, entries)
        links = [d["url"] for d in json.loads(z.read("data.json"))["details"].values() if isinstance(d, dict) and d.get("type") == "file"]
        self.assertEqual(sorted(u.split("#")[0] for u in links), [entries[0]] * 2, links)
        self.assertEqual(z.read(entries[0]), b"%PDF-1.4 fictional shared")
        back, docs, _ = self.loaded(archive, "One file, loaded (fictional)")
        self.assertEqual(len(self.stored_docs(back)), 1)
        self.assertEqual({b for _, b in docs.values()}, {b"%PDF-1.4 fictional shared"})
        self.assertEqual(len(docs), 2)

    def test_a_document_whose_ext_file_names_cant_add_keeps_its_stored_name(self):
        # (Q3b) an ext of 9 or 10 characters: kept on load (_kept_names), but too long for documents.file_name's
        pid = self.dataset("Long ext (fictional)", {"docs/scan-a.abcdefghi": b"fictional nine", "docs/scan-b.abcdefghij": b"fictional ten"},
                           [{"id": 1, "t": "2026-10-26T09:00:00", "k": "document", "title": "Scan nine (fictional)", "key": "n:1"},
                            {"id": 2, "t": "2026-10-27T09:00:00", "k": "document", "title": "Scan ten (fictional)", "key": "n:2"}],
                           {"1": {"type": "file", "url": "docs/scan-a.abcdefghi", "ext": "abcdefghi"},
                            "2": {"type": "file", "url": "docs/scan-b.abcdefghij", "ext": "abcdefghij"}})
        stored = sorted(self.stored_docs(pid))
        self.assertEqual([os.path.splitext(n)[1] for n in stored], [".abcdefghi", ".abcdefghij"])
        z = zipfile.ZipFile(io.BytesIO(self.robin.get(f"/api/profiles/{pid}/export").content))
        names = sorted(n.split("/", 2)[2] for n in z.namelist() if n.startswith("documents/"))
        self.assertEqual(names, stored)
        self.assertFalse([n for n in names if "fictional" in n], names)

    def test_hostile_document_links_on_load_are_left_unmoved(self):
        missing = os.path.join(TMP, "missing-link-1401.zip")   # a link to an entry the zip doesn't hold
        with zipfile.ZipFile(self.BEFORE) as z, zipfile.ZipFile(missing, "w") as out:
            for n in z.namelist():
                body = z.read(n)
                if n == "data.json":
                    d = json.loads(body)
                    d["events"].append({"id": 3, "t": "2026-11-03T09:00:00", "k": "letter", "title": "Gone (fictional)", "key": "f:g1", "imp": 1})
                    d["details"]["3"] = {"type": "file", "url": "documents/Zz9fictional/gone.pdf", "ext": "pdf"}
                    self.assertEqual(sorted(export._kept_names(d, set(z.namelist()))), ["documents/E1AoLeCEKrNyYhlf3jveAQ/letter-lin.pdf"])
                    body = json.dumps(d).encode()
                out.writestr(n, body)
        pid, docs, on_disk = self.loaded(missing, "Missing link (fictional)")
        self.assertEqual(docs["Letter from Dr. Lin (fictional)"][1], b"%PDF-1.4 fictional letter\n%%EOF\n")
        self.assertEqual(self.robin.get("/" + docs["Gone (fictional)"][0]).status_code, 404)   # as before #1401: its link opens nothing
        self.assertFalse([n for n in on_disk if n.startswith("gone")], on_disk)

        up = os.path.join(TMP, "up-link-1401.zip")   # a link and an entry out of documents/: refused, nothing written
        with zipfile.ZipFile(self.BEFORE) as z, zipfile.ZipFile(up, "w") as out:
            for n in z.namelist():
                body = z.read(n)
                if n == "data.json":
                    body = body.replace(b"documents/E1AoLeCEKrNyYhlf3jveAQ/letter-lin.pdf", b"documents/../x.pdf")
                out.writestr(n.replace("documents/E1AoLeCEKrNyYhlf3jveAQ/letter-lin.pdf", "documents/../x.pdf"), body)
        self.assertIn("documents/../x.pdf", zipfile.ZipFile(up).namelist())
        pid = self.new_profile("Up link (fictional)")
        top = os.path.dirname(prof.profile_dir(pid))
        before = sorted(os.path.join(r, n) for r, _, files in os.walk(top) for n in files)
        db = dbm.connect()
        try:
            with self.assertRaisesRegex(ValueError, r"unexpected entry in the zip: documents/\.\./x\.pdf"):
                export.import_archive(db, pid, up)
        finally:
            db.close()
        after = sorted(os.path.join(r, n) for r, _, files in os.walk(top) for n in files)
        self.assertEqual(after, before)
        self.assertEqual(os.listdir(prof.imported_dir(pid)), [], "its unpack folder is gone too")

    def test_each_document_is_named_by_its_date_and_title(self):
        src = os.path.join(TMP, "named-1401")
        os.makedirs(os.path.join(src, "docs", "note_files"), exist_ok=True)
        files = {"docs/a.pdf": b"%PDF-1.4 fictional A", "docs/b.png": b"\x89PNG fictional B", "docs/c.pdf": b"%PDF-1.4 fictional C",
                 "docs/note.htm": b'<img src="note_files/p.png">', "docs/note_files/p.png": b"\x89PNG fictional P",
                 "docs/e.pdf": b"%PDF-1.4 fictional E"}
        for rel, body in files.items():
            with open(os.path.join(src, *rel.split("/")), "wb") as f:
                f.write(body)
        with open(os.path.join(src, "data.json"), "w", encoding="utf-8") as f:
            json.dump({"events": [{"id": 1, "t": "2026-10-26T09:00:00", "k": "letter", "title": "Letter from Dr. Lin (fictional)", "key": "n:1"},
                                  {"id": 2, "t": "2026-11-05T09:00:00", "k": "document", "title": "Scan 1/2 (fictional)", "key": "n:2"},
                                  {"id": 3, "t": "2026-11-06T09:00:00", "k": "document", "title": "", "key": "n:3"},
                                  {"id": 4, "t": "2026-11-07T09:00:00", "k": "visit", "title": "Visit note (fictional)", "key": "n:4"},
                                  {"id": 5, "t": "2026-09-01T09:00:00", "k": "letter", "title": "Old letter (fictional)", "key": "n:5"}],
                       "details": {"1": {"type": "file", "url": "docs/a.pdf#page=2", "ext": "pdf"}, "2": {"type": "file", "url": "docs/b.png", "ext": "png"},
                                   "3": {"type": "file", "url": "docs/c.pdf", "ext": "pdf"}, "4": {"type": "file", "url": "docs/note.htm", "ext": "htm"},
                                   "5": {"type": "file", "url": "docs/e.pdf", "ext": "pdf"}},
                       "labs": [], "costs": []}, f)
        pid = self.new_profile("Named documents (fictional)")
        db = dbm.connect()
        try:
            prof.import_dataset(db, pid, src)
        finally:
            db.close()
        ev = {e["title"]: e["id"] for e in self.data(pid)["events"]}
        for body in ({"event": ev["Letter from Dr. Lin (fictional)"], "action": "rename", "title": "Letter from Dr. Lin, renamed (fictional)"},
                     {"event": ev["Old letter (fictional)"], "action": "hide"}):
            r = self.robin.post(f"/api/profiles/{pid}/edits", json=body, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
        z = zipfile.ZipFile(io.BytesIO(self.robin.get(f"/api/profiles/{pid}/export").content))
        names = sorted(n.split("/", 2)[2] for n in z.namelist() if n.startswith("documents/"))
        self.assertEqual(names, ["2026-09-01 Old letter (fictional).pdf",   # only a hidden record links to it: as imported
                                 "2026-10-26 Letter from Dr. Lin, renamed (fictional).pdf",   # the title as the page shows it
                                 "2026-11-05 Scan 1 2 (fictional).png", "2026-11-06 Document.pdf",
                                 "note.htm", "note_files/p.png"])   # an HTML record keeps its own name and folder
        self.assertTrue(all(n.count("/") == 2 for n in z.namelist() if n.startswith("documents/") and "note_files" not in n))
        links = sorted(d["url"].split("/", 2)[2] for d in json.loads(z.read("data.json"))["details"].values()
                       if isinstance(d, dict) and d.get("type") == "file")
        self.assertEqual(links, ["2026-09-01 Old letter (fictional).pdf", "2026-10-26 Letter from Dr. Lin, renamed (fictional).pdf#page=2",
                                 "2026-11-05 Scan 1 2 (fictional).png", "2026-11-06 Document.pdf", "note.htm"])
        archive = os.path.join(TMP, "named-1401.zip")   # loaded again: every document, none of the titles on disk
        with open(archive, "wb") as f:
            f.write(self.robin.get(f"/api/profiles/{pid}/export").content)
        _, docs, on_disk = self.loaded(archive, "Named, loaded (fictional)")
        self.assertEqual(sorted(b for _, b in docs.values()), sorted(v for k, v in files.items() if k != "docs/note_files/p.png" and k != "docs/e.pdf"))
        self.assertFalse([n for n in on_disk if "fictional" in n], on_disk)


class SeveralImports(unittest.TestCase):
    """(#2041, #2042) An Export everything zip of a profile filled by several imports, uploaded on a new profile's import
    page: every record of each comes back, whatever keys their imports share."""
    HEALTH = os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml")
    SHEET = "Date,Test,Result,Units,Reference Range,Flag,Panel\n"

    upload, new_profile = Export.upload, Export.new_profile

    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        r = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()
        cls.uid = {"robin": r[0] if r else accounts.create(db, "robin", password=PW["robin"])[0]}
        db.close()
        cls.robin, cls.pid = client(), None
        assert cls.robin.post("/api/login", json={"username": "robin", "password": PW["robin"]}, headers=H).status_code == 200

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @classmethod
    def data(cls, pid):
        from whole_records import whole
        return whole(cls.robin, pid)

    def job(self, pid, files, keep=(), end="done"):
        """files uploaded on pid's import page and saved: (its review, the job as it ended)."""
        up, _ = self.upload(pid, files)
        r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        jid, stop, seen = r.json()["id"], time.time() + 30, None
        while time.time() < stop:
            j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] == "preview" and seen is None:
                seen = j
                self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={"keep": list(keep)}, headers=H).status_code, 202)
            elif j["state"] in ("done", "failed", "discarded"):
                break
            time.sleep(0.05)
        self.assertEqual(j["state"], end, j)
        return seen, j

    def sheet(self, *rows):
        return {"labs.csv": (self.SHEET + "".join(r + "\n" for r in rows)).encode()}

    def zipped(self, pid):
        r = self.robin.get(f"/api/profiles/{pid}/export")
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.content

    def post(self, pid, path, body, status=201):
        r = self.robin.post(f"/api/profiles/{pid}/{path}", json=body, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def by_command(self, blob, name):
        pid, path = self.new_profile(name), os.path.join(TMP, "several-imports.zip")
        with open(path, "wb") as f:
            f.write(blob)
        db = dbm.connect()
        try:
            export.import_archive(db, pid, path)
        finally:
            db.close()
        return pid

    def made(self, name, *imports):
        """A profile with each of imports (data.json shapes) saved as an import of its own."""
        pid = self.new_profile(name)
        db = dbm.connect()
        try:
            for x in imports:
                with dbm.transaction(db):
                    records.store(db, pid, json.loads(json.dumps(x)), "upload", fmt="csv")
        finally:
            db.close()
        return pid

    @staticmethod
    def drawn(pre, day, *tests, hour="09"):
        """An import of one lab day: each test (name, value) a lab event of its own."""
        t = f"{day}T{hour}:00:00"
        items = [{"id": n, "t": t, "k": "labitem", "title": name, "sub": "", "hidden": 1, "key": f"{pre}:item:{day}:{name}"}
                 for n, (name, _) in enumerate(tests, 1)]
        ids = [e["id"] for e in items]
        n = len(tests)
        return {"events": items + [{"id": 99, "t": t, "k": "lab", "title": f"{n} lab result{'s' if n != 1 else ''}",
                                    "sub": ", ".join(sorted(x for x, _ in tests)), "key": f"{pre}:labday:{day}"}],
                "details": {**{str(i): {"type": "result", "order": name, "rows": [[name, str(v), "mg/dL", "", ""]]}
                               for i, (name, v) in zip(ids, tests)}, "99": {"type": "labday", "ids": ids}},
                "labs": [{"name": name, "unit": "mg/dL", "key": f"t:{name}", "panel": "", "pts": [[t, v, None, None, "", str(v)]]}
                         for name, v in tests], "costs": []}

    def results(self, pid):
        return sorted((s["name"], p[0][:10], p[5]) for s in self.data(pid)["labs"] for p in s["pts"])

    def days(self, pid):
        """The lab days shown: [(day, title, the tests its drawer lists)], with nothing wrong with any."""
        from server import crossmatch
        d = self.data(pid)
        self.assertEqual(crossmatch.lab_faults(d), [])
        return sorted((e["t"][:10], e["title"], sorted(r[0] for i in d["details"][str(e["id"])]["ids"] for r in d["details"][str(i)]["rows"]))
                      for e in d["events"] if e["k"] == "lab")

    def test_2041_two_spreadsheets_and_a_typed_result_come_back(self):
        src = self.new_profile("Two sheets 2041 (fictional)")
        self.job(src, self.sheet("2024-03-14,Hemoglobin,12.9,g/dL,13.5 - 17.5,L,CBC", "2024-03-14,Glucose,91,mg/dL,70-99,,CMP"))
        self.job(src, self.sheet("2025-03-14,Hemoglobin,13.9,g/dL,13.5 - 17.5,,CBC"))
        self.post(src, "manual", {"save": True, "rows": [{"date": "2025-09-01", "test": "Hemoglobin", "value": "14.1", "unit": "g/dL"}]}, 200)
        blob, want = self.zipped(src), self.results(src)
        self.assertEqual(len(want), 4)
        to = self.new_profile("Two sheets, loaded 2041 (fictional)")
        _, j = self.job(to, {"export.zip": blob})
        self.assertEqual(self.results(to), want)
        self.assertEqual(self.days(to), self.days(src))
        again, _ = self.job(to, {"export.zip": blob}, end="discarded")   # the same zip: all here already
        self.assertFalse(again["new"], again)
        self.assertEqual(self.results(to), want)
        iid = next(x["id"] for x in self.robin.get(f"/api/profiles/{to}/imports").json()["imports"])
        self.post(to, f"imports/{iid}/undo", {}, 200)   # and undone, nothing of any of them is left
        db = dbm.connect()
        try:
            self.assertEqual([db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (to,)).fetchone()[0]
                              for t in ("events", "series", "results", "documents")], [0, 0, 0, 0])
        finally:
            db.close()

    def test_2041_two_lab_days_of_one_date_become_one_however_its_loaded(self):
        src = self.new_profile("One day 2041 (fictional)")
        self.job(src, self.sheet("2024-01-05,Glucose,91,mg/dL,70-99,,CMP"))
        self.job(src, self.sheet("2024-01-05,Zorbase (fictional),7,U/L,1-9,,Other"))
        self.assertEqual(len(self.days(src)), 2)
        blob, to = self.zipped(src), self.new_profile("One day, loaded 2041 (fictional)")
        self.job(to, {"export.zip": blob})
        cmd = self.by_command(blob, "One day, by command 2041 (fictional)")
        for pid in (to, cmd):
            self.assertEqual(self.results(pid), self.results(src))
            (day, title, tests), = self.days(pid)
            self.assertEqual((day, title, len(tests)), ("2024-01-05", "2 lab results", 2))

    def test_2041_what_names_either_lab_day_finds_the_one_they_become(self):
        src = self.made("Named days 2041 (fictional)", self.drawn("a", "2024-01-05", ("Glucose", 91)),
                        self.drawn("b", "2024-01-05", ("Zorbase", 7), hour="15"), self.drawn("b", "2024-02-06", ("Zorbase", 8)))
        up, _ = self.upload(src, {"scan.png": png()})
        doc = self.post(src, "documents/add", {"upload": up, "files": ["scan.png"]})
        d = self.data(src)
        a, b = [e["id"] for e in sorted((e for e in d["events"] if e["k"] == "lab" and e["t"][:10] == "2024-01-05"), key=lambda e: e["t"])]
        doc = next(x["url"].split("/")[4] for x in d["details"].values() if isinstance(x, dict) and x.get("type") == "file")
        self.post(src, f"documents/{doc}/links", {"rec": {"type": "event", "id": b}})
        self.post(src, "edits", {"event": b, "action": "rename", "title": "Clinic draw (fictional)"})
        glu = next(s for s in d["labs"] if s["name"] == "Glucose")
        self.post(src, "edits/result-day", {"imp": glu["imp"], "test": "Glucose", "unit": "mg/dL", "t": glu["pts"][0][0],
                                            "value": "91", "day": "2024-01-09"})
        blob, to = self.zipped(src), self.new_profile("Named days, loaded 2041 (fictional)")
        self.job(to, {"export.zip": blob})
        for pid in (to, self.by_command(blob, "Named days, by command 2041 (fictional)")):
            self.assertEqual(self.results(pid), self.results(src))
            self.assertEqual([(t, n) for t, _, n in self.days(pid)], [("2024-01-05", ["Zorbase"]), ("2024-01-09", ["Glucose"]), ("2024-02-06", ["Zorbase"])])
            d = self.data(pid)
            self.assertTrue(all(x["found"] for x in d["edits"]), d["edits"])
            day = next(e for e in d["events"] if e["k"] == "lab" and e["t"][:10] == "2024-01-05")
            self.assertEqual(day["title"], "Clinic draw (fictional)")
            listed = self.robin.get(f"/api/profiles/{pid}/documents").text
            self.assertIn(day["id"], [x.get("id") for f in json.loads(listed).values() for g in (f if isinstance(f, list) else [])
                                      if isinstance(g, dict) for x in g.get("links") or []], listed)

    def test_2041_a_hidden_lab_day_hides_its_own_results_alone(self):
        for how in ("one", "both"):
            src = self.made(f"Hidden day {how} 2041 (fictional)", self.drawn("a", "2024-01-05", ("Glucose", 91), ("Sodium", 140)),
                            self.drawn("b", "2024-01-05", ("Zorbase", 7)))
            for e in [e for e in self.data(src)["events"] if e["k"] == "lab"][:1 if how == "one" else 2]:
                self.post(src, "edits", {"event": e["id"], "action": "hide"})
            want = [n for _, _, n in self.days(src)]
            self.assertEqual(want, [["Zorbase"]] if how == "one" else [])
            blob, to = self.zipped(src), self.new_profile(f"Hidden day {how}, loaded 2041 (fictional)")
            self.job(to, {"export.zip": blob})
            for pid in (to, self.by_command(blob, f"Hidden day {how}, by command 2041 (fictional)")):
                self.assertEqual([n for _, _, n in self.days(pid)], want)
                self.assertEqual(self.results(pid), self.results(src))   # still in Labs, as there
            p = f"/api/profiles/{to}"
            if how == "one":   # shown again with one Undo, as it was hidden with one press
                self.assertEqual(self.robin.request("DELETE", f"{p}/edits/{self.data(to)['edits'][0]['id']}", headers=H).status_code, 200)
                self.assertEqual(sorted(n for _, _, n in self.days(to)), [["Glucose", "Sodium"], ["Zorbase"]])

    def test_2041_two_hides_under_one_key_both_come_back(self):
        """Two imports' lab events sharing a key, each hidden: both corrections come back, not the first alone."""
        one, two = self.drawn("a", "2024-01-05", ("Glucose", 91)), self.drawn("a", "2024-01-05", ("Zorbase", 7))
        two["events"][0]["key"] = one["events"][0]["key"] = "a:item:2024-01-05"
        src = self.made("Two hides 2041 (fictional)", one, two)
        for e in [e for e in self.data(src)["events"] if e["k"] == "labitem"]:
            self.post(src, "edits", {"event": e["id"], "action": "hide"})
        self.assertEqual(self.days(src), [])
        blob, to = self.zipped(src), self.new_profile("Two hides, loaded 2041 (fictional)")
        self.job(to, {"export.zip": blob})
        self.assertEqual(self.days(to), [])
        self.assertEqual([x["found"] for x in self.data(to)["edits"]], [True, True])
        self.job(to, {"export.zip": blob}, end="discarded")
        self.assertEqual(len(self.data(to)["edits"]), 2)

    def test_2041_merged_lab_days_of_one_date_load(self):
        """Two lab days a person merged into one are one already once loaded: no merge of a day into itself is left."""
        src = self.made("Merged days 2041 (fictional)", self.drawn("a", "2024-01-05", ("Glucose", 91)), self.drawn("b", "2024-01-05", ("Zorbase", 7)))
        a, b = [e["id"] for e in self.data(src)["events"] if e["k"] == "lab"]
        self.post(src, "edits", {"event": a, "action": "merge", "other": b})
        want, blob, to = self.days(src), self.zipped(src), self.new_profile("Merged days, loaded 2041 (fictional)")
        self.job(to, {"export.zip": blob})
        self.assertEqual(self.days(to), want)
        self.assertEqual(self.days(self.by_command(blob, "Merged days, by command 2041 (fictional)")), want)

    def shown(self, pid):
        """The Timeline's lab days and Labs' results, as the page has them: ([(day, title, tests listed, results its
        badge counts)], results())."""
        from server import crossmatch
        d = self.data(pid)
        self.assertEqual(crossmatch.lab_faults(d), [])
        days, by = [e for e in d["events"] if e["k"] == "lab"], {e["id"]: e for e in d["events"]}
        badge = crossmatch._draws(by, d["details"], days, list(enumerate(d["labs"])))
        return (sorted((e["t"][:10], e["title"], sorted(r[0] for i in d["details"][str(e["id"])]["ids"] for r in d["details"][str(i)]["rows"]),
                        sorted(d["labs"][n]["name"] for n, _ in badge[e["id"]])) for e in days), self.results(pid))

    def test_2041_a_corrected_lab_day_stays_its_own(self):
        """(review I1) A lab day moved, merged or renamed isn't made one with another import's of its date: only its own
        results go with the correction, loaded either way, and Labs keeps each result's day."""
        for n, how in enumerate(("moved", "merged", "merged into", "renamed", "both renamed", "other renamed")):
            src = self.new_profile(f"Corrected {n} 2041 (fictional)")
            self.job(src, self.sheet("2024-01-05,Glucose,91,mg/dL,70-99,,CMP"))
            self.job(src, self.sheet("2024-01-05,Zorbase (fictional),7,U/L,1-9,,Other"))
            self.job(src, self.sheet("2024-01-04,Sodium,140,mmol/L,135-145,,CMP"))
            d = self.data(src)
            at = {r[0].split()[0]: e["id"] for e in d["events"] if e["k"] == "lab" for i in d["details"][str(e["id"])]["ids"]
                  for r in d["details"][str(i)]["rows"]}
            glu, zor, sod = at["Glucose"], at["Zorbase"], at["Sodium"]
            for e, body in {"moved": [(glu, {"action": "date", "t": "2023-01-05T09:00"})],
                            "merged": [(sod, {"action": "merge", "other": glu})], "merged into": [(glu, {"action": "merge", "other": sod})],
                            "renamed": [(glu, {"action": "rename", "title": "Clinic draw (fictional)"})],
                            "other renamed": [(zor, {"action": "rename", "title": "Clinic draw (fictional)"})],
                            "both renamed": [(glu, {"action": "rename", "title": "Clinic draw (fictional)"}),
                                             (zor, {"action": "rename", "title": "Home draw (fictional)"})]}[how]:
                self.post(src, "edits", {"event": e, **body})
            want, blob = self.shown(src), self.zipped(src)
            if how == "moved":
                self.assertEqual([(t, tests) for t, _, tests, _ in want[0]],
                                 [("2023-01-05", ["Glucose"]), ("2024-01-04", ["Sodium"]), ("2024-01-05", ["Zorbase (fictional)"])])
            to = self.new_profile(f"Corrected {n}, loaded 2041 (fictional)")
            self.job(to, {"export.zip": blob})
            for pid in (to, self.by_command(blob, f"Corrected {n}, by command 2041 (fictional)")):
                with self.subTest(how=how, by="upload" if pid == to else "command"):
                    self.assertEqual(self.shown(pid), want)
                    self.assertTrue(all(x["found"] for x in self.data(pid)["edits"]))

    def test_2041_a_result_moved_and_its_lab_day_hidden_come_back_as_they_were(self):
        """(review, minor) Whether the lab day hidden went with the result or stayed where it was."""
        for n, tests in enumerate(([("Glucose", 91)], [("Glucose", 91), ("Sodium", 140)])):
            src = self.made(f"Moved and hidden {n} 2041 (fictional)", self.drawn("a", "2024-01-05", *tests), self.drawn("b", "2024-01-05", ("Zorbase", 7)))
            d = self.data(src)
            day, glu = next(e["id"] for e in d["events"] if e["k"] == "lab"), next(s for s in d["labs"] if s["name"] == "Glucose")
            self.post(src, "edits/result-day", {"imp": glu["imp"], "test": "Glucose", "unit": "mg/dL", "t": glu["pts"][0][0], "value": "91", "day": "2024-01-09"})
            self.post(src, "edits", {"event": day, "action": "hide"})
            want, blob, to = self.shown(src), self.zipped(src), self.new_profile(f"Moved and hidden {n}, loaded 2041 (fictional)")
            self.job(to, {"export.zip": blob})
            for pid in (to, self.by_command(blob, f"Moved and hidden {n}, by command 2041 (fictional)")):
                self.assertEqual(self.shown(pid), want)

    def test_2041_a_file_sent_again_after_the_load_takes_nothing_from_another_sources_result(self):
        """(review I2) A FHIR result with no range and a spreadsheet's copy with its range and High, one import's once
        loaded: the FHIR file uploaded again is all here already, and the spreadsheet's keeps its range and flag."""
        t = "2024-01-05T12:00:00"
        fhir = {"events": [{"id": 1, "t": t, "k": "labitem", "title": "Glucose", "sub": "", "hidden": 1, "key": "fhir:Observation/g1"},
                           {"id": 2, "t": t, "k": "lab", "title": "1 lab result", "sub": "Glucose", "key": "fhir:labday:2024-01-05"}],
                "details": {"1": {"type": "result", "order": "Glucose", "rows": [["Glucose", "126", "mg/dL", "", ""]], "keys": ["fhir:Observation/g1"]},
                            "2": {"type": "labday", "ids": [1]}},
                "labs": [{"name": "Glucose", "unit": "mg/dL", "key": "loinc:2345-7", "panel": "", "pts": [[t, 126, None, None, "", "126"]]}], "costs": []}
        sheet = json.loads(json.dumps(fhir))
        sheet["events"][0]["key"], sheet["events"][1]["key"] = "csv:labitem:x", "csv:labday:2024-01-05"
        sheet["details"]["1"] = {"type": "result", "order": "Glucose", "rows": [["Glucose", "126", "mg/dL", "70-99", "H"]]}
        sheet["labs"][0]["pts"] = [[t, 126, 70, 99, "H", "126"]]
        src = self.made("Sent again 2041 (fictional)", fhir, sheet)
        blob, to = self.zipped(src), self.new_profile("Sent again, loaded 2041 (fictional)")
        self.job(to, {"export.zip": blob})
        kept = lambda pid: sorted(((s["name"], p[1:6]) for s in json.loads(zipfile.ZipFile(io.BytesIO(self.zipped(pid))).read("data.json"))["labs"]   # noqa: E731
                                   for p in s["pts"]), key=str)
        want = kept(src)
        self.assertEqual(len(want), 2)
        self.assertEqual(kept(to), want)
        from server import preview
        db = dbm.connect()
        try:
            for name, pid in (("source", src), ("loaded", to)):
                dups = preview.find(db, pid, "fhir", json.loads(json.dumps(fhir)))
                self.assertEqual((dups["updates"], dups["points"][0]), ({}, {0}), name)
            # the hospital's own amended since (a value, a range): its own result's alone, as in the profile exported
            for q, row in (([t, 130, None, None, "", "130"], ["Glucose", "130", "mg/dL", "", ""]),
                           ([t, 126, 60, 140, "", "126"], ["Glucose", "126", "mg/dL", "60-140", ""])):
                now = json.loads(json.dumps(fhir))
                now["labs"][0]["pts"], now["details"]["1"]["rows"] = [q], [row]
                for name, pid in (("source", src), ("loaded", to)):
                    dups = preview.find(db, pid, "fhir", json.loads(json.dumps(now)))
                    at = [u["result"] for u in dups["updates"][0][0]]
                    self.assertEqual([records._dec(db.execute("SELECT body FROM results WHERE id=?", (i,)).fetchone()[0])[2:5] for i in at],
                                     [[None, None, ""]], (name, q))
        finally:
            db.close()

    def many(self, n, points=3):
        """n imports' copies of one series, each with its lab day, records of one key: (events, labs, details)."""
        events, labs, details = [], [], {}
        for i in range(n):
            pts = []
            for m in range(points):
                t, a, r = f"2024-0{m + 1}-05T12:00:00", 10 * (i * points + m) + 1, f"fhir:Observation/{m}"
                events += [{"id": a, "t": t, "k": "labitem", "title": "Glucose", "sub": "", "hidden": 1, "key": r, "imp": i},
                           {"id": a + 1, "t": t, "k": "lab", "title": "1 lab result", "sub": "Glucose", "key": f"fhir:labday:{t[:10]}", "imp": i}]
                details[str(a)] = {"type": "result", "order": "Glucose", "rows": [["Glucose", "90", "mg/dL", "", ""]], "keys": [r]}
                details[str(a + 1)] = {"type": "labday", "ids": [a]}
                pts.append([t, 90, 50 + i, 1000 + i, "", "90"])
            labs.append({"name": "Glucose", "unit": "mg/dL", "key": "loinc:2345-7", "panel": "", "imp": i, "pts": pts})
        return events, labs, details

    def test_2041_many_series_of_one_key_are_compared_with_whats_here_once(self):
        """(review C1) What an upload costs grows with its size, not with its series times the results stored: each stored
        series is read and decrypted once, however many of the upload's series share its key."""
        from server import one_import, preview
        from unittest import mock

        def calls(f):
            n = [0]
            def one(frame, event, arg):   # noqa: E306
                n[0] += event in ("call", "c_call")
            sys.setprofile(one)
            try:
                f()
            finally:
                sys.setprofile(None)
            return n[0]
        ev, labs, det = self.many(60)
        pid = self.made("Many here 2041 (fictional)", *({"events": [e for e in ev if e["imp"] == i], "labs": [labs[i]], "costs": [],
                                                         "details": {str(e["id"]): det[str(e["id"])] for e in ev if e["imp"] == i}} for i in range(60)))
        db = dbm.connect()
        try:
            for shift in (0, 5000):   # what's here already, and as many other versions of the same records
                read, work = [], []
                for n in (60, 240):
                    e, s, d = self.many(n)
                    for x in s:
                        x["pts"] = [[p[0], p[1], p[2], p[3] + shift, *p[4:]] for p in x["pts"]]
                    data, seen = {"events": e, "labs": s, "details": d, "costs": []}, records._dec
                    # weakened: the real one runs, counted
                    with mock.patch.object(records, "_dec", side_effect=seen) as dec:
                        preview.find(db, pid, "sanguity", json.loads(json.dumps(data)))
                    read.append(dec.call_count)
                    work.append(calls(lambda: preview.find(db, pid, "sanguity", json.loads(json.dumps(data)))))   # noqa: B023
                self.assertEqual(read[0], read[1], "each stored record read once")
                self.assertLess(work[1], 6 * work[0], "four times the series, about four times the work")
        finally:
            db.close()
        work = []
        for n in (100, 400):   # and joining their lab days, each with a correction that names them all
            e, s, d = self.many(n)
            data = {"events": e, "labs": s, "details": d, "costs": [], "corrections": {"edits": [
                {"action": "rename", "key": "fhir:labday:2024-01-05", "value": {"title": "x", "holds": [f"fhir:Observation/{i % 9}"]}} for i in range(n)]}}
            work.append(calls(lambda: one_import.join(data)))   # noqa: B023
        self.assertLess(work[1], 6 * work[0])

    def test_2041_how_many_of_an_exports_imports_may_share_a_key_has_a_bound(self):
        from server import importers as reg
        v = lambda n: {"data": {"events": [{"id": i, "t": "2024-01-05", "k": "visit", "title": "V", "key": "x:v", "imp": i} for i in range(n)],   # noqa: E731
                                "details": {}, "labs": [{"name": "L", "key": "x:l", "pts": [], "imp": i} for i in range(n)], "costs": []}, "warnings": []}
        self.assertEqual(reg.check(v(reg.KEY_SHARED), imports=True), [])
        said = reg.check(v(reg.KEY_SHARED + 40), imports=True)
        self.assertEqual(len(said), 2, said)   # (said once for the events, once for the series)
        self.assertIn("more than 5,000 imports", said[0])

    def test_2041_settings_an_upload_leaves_out_are_said(self):
        """(review I3)"""
        from server import settings
        born = [{"date": "2024-01-01", "label": "Began (fictional)"}]
        for n, (own, want, never) in enumerate((({"milestones": born}, ["settings"], ["emergency", "watch"]),
                                                ({"milestones": born, "person.bloodType": "O+"}, ["settings", "emergency card"], ["watch"]),
                                                ({}, [], ["settings", "zip"]))):
            src = self.made(f"Settings {n} 2041 (fictional)", self.drawn("a", "2024-01-05", ("Glucose", 91)))
            db = dbm.connect()
            try:
                with dbm.transaction(db):
                    for k, v in own.items():
                        settings.put(db, k, v, "profile", src)
            finally:
                db.close()
            review, _ = self.job(self.new_profile(f"Settings {n}, loaded 2041 (fictional)"), {"export.zip": self.zipped(src)})
            said = " ".join(review["warnings"])
            for w in [*want, *(["keep the zip"] if want else [])]:
                self.assertIn(w, said)
            for w in never:
                self.assertNotIn(w, said)

    # ---- the zip is anyone's: what it says of its imports never lets a record take another's place

    def crafted(self, events, labs=(), details=None):
        return {"README.txt": b"Sanguity export: made by hand", "data.json": json.dumps(
            {"events": events, "details": details or {}, "labs": list(labs), "costs": []}).encode()}

    def test_2041_a_key_twice_in_one_import_is_still_refused(self):
        v = lambda i, **kw: {"id": i, "t": "2024-01-05", "k": "visit", "title": f"Visit {i}", "sub": "", "key": "x:v", **kw}   # noqa: E731
        s = lambda **kw: {"name": "L", "unit": "", "key": "x:l", "pts": [], **kw}   # noqa: E731
        for n, files in enumerate((self.crafted([v(1), v(2)]), self.crafted([v(1, imp=4), v(2, imp=4), v(3, imp=5)]),
                                   self.crafted([v(1, imp=4)], [s(imp=5), s(imp=5)]), self.crafted([v(1, imp=[4]), v(2, imp=[4]), v(3, imp={})]))):
            pid = self.new_profile(f"Refused {n} 2041 (fictional)")
            up, _ = self.upload(pid, files)
            jid, stop = self.post(pid, f"uploads/{up}/import", {}, 202)["id"], time.time() + 30
            while (j := self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json())["state"] in ("queued", "running") and time.time() < stop:
                time.sleep(0.05)
            self.assertEqual((j["state"], "is used twice" in str(j)), ("failed", True), (n, j))

    def test_2041_records_sharing_a_key_never_take_each_others_place(self):
        """Two records of one key from two imports, on a profile that has one of them: the other is added beside it, what's
        here stays as it is, and a second upload finds both."""
        v = lambda i, title, **kw: {"id": i, "t": "2024-01-05", "k": "visit", "title": title, "sub": "", "key": "x:v", **kw}   # noqa: E731
        note = lambda x: {"type": "visit", "note": x}   # noqa: E731
        pid = self.made("Beside 2041 (fictional)", {"events": [v(1, "Mine (fictional)")], "details": {"1": note("mine")}, "labs": [], "costs": []})
        files = self.crafted([v(1, "Mine (fictional)", imp=1), v(2, "Another (fictional)", imp=2)], details={"1": note("mine"), "2": note("another")})
        seen = lambda: sorted((e["title"], self.data(pid)["details"][str(e["id"])]["note"]) for e in self.data(pid)["events"])   # noqa: E731
        first, _ = self.job(pid, files)
        self.assertEqual(first["duplicates"]["changed"]["n"], 0, first["duplicates"])
        want = [("Another (fictional)", "another"), ("Mine (fictional)", "mine")]
        self.assertEqual(seen(), want)
        again, _ = self.job(pid, files, end="discarded")
        self.assertFalse(again["new"], again)
        self.assertEqual(seen(), want)

    def test_2041_two_versions_of_one_result_never_take_each_others_place(self):
        """One Observation as two imports have it, at one time with two values, on a profile that has the first: the
        second is added with its row, the first stays."""
        def draw(imp, base, v, lo=None, hi=None):
            t, k = "2024-01-05T09:00:00", {"key": "fhir:Observation/1"}
            return ([{"id": base, "t": t, "k": "labitem", "title": "Glucose", "sub": "", "hidden": 1, "imp": imp, **k},
                     {"id": base + 1, "t": t, "k": "lab", "title": "1 lab result", "sub": "Glucose", "imp": imp, "key": "fhir:labday:2024-01-05"}],
                    {str(base): {"type": "result", "order": "Glucose", "rows": [["Glucose", str(v), "mg/dL", "", ""]], "keys": ["fhir:Observation/1"]},
                     str(base + 1): {"type": "labday", "ids": [base]}},
                    [{"name": "Glucose", "unit": "mg/dL", "key": "loinc:2345-7", "panel": "", "imp": imp, "pts": [[t, v, lo, hi, "", str(v)]]}])
        for n, b in enumerate((draw(2, 11, 95), draw(2, 11, 90, 70, 99))):   # another value, or another range
            a = draw(1, 1, 90)
            pid = self.made(f"Two versions {n} 2041 (fictional)", {"events": a[0], "details": a[1], "labs": a[2], "costs": []})
            files = self.crafted(a[0] + b[0], a[2] + b[2], {**a[1], **b[1]})
            kept = lambda: [p[1:4] for s in json.loads(zipfile.ZipFile(io.BytesIO(self.zipped(pid))).read("data.json"))["labs"] for p in s["pts"]]   # noqa: B023, E731
            want = [p[1:4] for p in (a[2][0]["pts"][0], b[2][0]["pts"][0])]
            self.job(pid, files)
            self.assertEqual(sorted(kept(), key=str), sorted(want, key=str), n)
            self.days(pid)
            self.job(pid, files, end="discarded")
            self.assertEqual(len(kept()), 2, n)

    # ---- #2042: an export holding another format's upload

    def test_2042_an_export_holding_an_apple_health_upload_is_read_as_sanguitys(self):
        src = self.made("Health 2042 (fictional)", FILE)
        with open(self.HEALTH, "rb") as f:
            health = f.read()
        self.job(src, {"apple_health_export/export.xml": health})
        self.post(src, "journal", {"kind": "note", "t": D(-5), "title": "Kept (fictional)", "note": "Fictional note"})
        blob = self.zipped(src)
        self.assertTrue(any(n.endswith("apple_health_export/export.xml") for n in zipfile.ZipFile(io.BytesIO(blob)).namelist()))
        for files in ({"export.zip": blob},):
            to = self.new_profile("Health, loaded 2042 (fictional)")
            review, j = self.job(to, files)
            self.assertEqual(review["importer"], "sanguity")
            self.assertNotIn("also look like", " ".join(review["warnings"]))
            # what an upload of an export leaves out is said, not left to be found missing
            self.assertIn("watch", " ".join(review["warnings"]))
            self.assertEqual(sorted(e["title"] for e in self.data(to)["events"]), sorted(e["title"] for e in self.data(src)["events"]))
            self.assertEqual([x["title"] for x in self.data(to)["journal"]], ["Kept (fictional)"])

    def test_2042_other_uploads_are_picked_as_before(self):
        from server import importers as reg
        with open(self.HEALTH, "rb") as f:
            health = f.read()
        xml, readme = "apple_health_export/export.xml", b"Sanguity export: Someone (fictional)"
        data = json.dumps({"events": [], "details": {}, "labs": [], "costs": []}).encode()
        for n, (files, want, tied) in enumerate((
                ({xml: health}, "apple-health", []),
                ({xml: health, "README.txt": readme}, "apple-health", []),                          # no data.json beside it
                ({xml: health, "README.txt": b"Notes", "data.json": data}, "apple-health", []),     # someone else's README
                ({xml: health, "notes/README.txt": readme, "data.json": data}, "apple-health", []),   # not beside it
                ({"x/README.txt": readme, "x/data.json": data, xml: health}, "apple-health", ["sanguity"]),   # two exports, side by side
                ({"README.txt": readme, "data.json": data, "uploads/3/" + xml: health}, "sanguity", []),
                ({"x/README.txt": readme, "x/data.json": data, "x/uploads/3/" + xml: health, "__MACOSX/._x": b"0"}, "sanguity", []))):
            root = tempfile.mkdtemp(dir=TMP)
            for rel, blob in files.items():
                os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
                with open(os.path.join(root, rel), "wb") as f:
                    f.write(blob)
            hit = reg.match(reg.files_in(root))
            self.assertEqual((hit["importer"].NAME, [m.NAME for m in hit["tied"]]), (want, tied), n)

    # ---- all of it at once, there and back

    def same(self, blob):
        """An export's data.json as it must come back: the records by their keys, their ids, imports and versions aside,
        the lab days of a date as one, and what the person wrote and decided."""
        d = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
        key = {str(e["id"]): e["key"] for e in d["events"]}
        own = lambda x: {k: v for k, v in x.items() if k not in ("id", "imp", "ver", "rev")}   # noqa: E731
        # (one put back says who made it in its value too, as their account is on the other install)
        said = lambda x: {**own(x), "value": {k: v for k, v in x["value"].items() if k != "by"}} if "value" in x else own(x)   # noqa: E731
        docs = lambda x: {**x, "url": x["url"] and x["url"].rsplit("/", 1)[-1]} if isinstance(x, dict) and "url" in x else x   # noqa: E731
        held = {}
        for e in d["events"]:
            if e["k"] == "lab":
                held.setdefault(e["t"][:10], set()).update(key[str(i)] for i in d["details"][str(e["id"])]["ids"])
        return {"events": sorted((json.dumps([own(e), docs(d["details"].get(str(e["id"])))], sort_keys=True) for e in d["events"] if e["k"] != "lab")),
                "lab days": {k: sorted(v) for k, v in held.items()},
                "labs": sorted(json.dumps([s["key"], s["name"], s["unit"], p]) for s in d["labs"] for p in [*s["pts"], *(s.get("txt") or [])]),
                "corrections": {k: sorted(json.dumps(said(x), sort_keys=True) for x in v) for k, v in d["corrections"].items()},
                "links": [(x["doc"], x["rec"], x["state"]) for x in d["docLinks"]],
                "catalogue": sorted(json.dumps(own(x), sort_keys=True) for x in d["docCatalog"]), "tags": d["docTags"],
                "journal": [own(x) for x in d["journal"]], "bills": [own(x) for x in d["costBills"]]}

    def test_2041_there_and_back_everything_is_the_same(self):
        src = self.new_profile("There and back (fictional)")
        self.job(src, self.sheet("2024-03-14,Hemoglobin,12.9,g/dL,13.5 - 17.5,L,CBC", "2024-03-14,Glucose,91,mg/dL,70-99,,CMP",
                                 '2024-03-14,"Vitamin D, 25-OH",30,ng/mL,30-100,,Vitamins'))
        self.job(src, self.sheet("2025-03-14,Hemoglobin,13.9,g/dL,13.5 - 17.5,,CBC", '2025-03-14,"Vitamin D, 25-OH",75,nmol/L,75-250,,Vitamins'))
        self.job(src, self.sheet("2024-03-14,Zorbase (fictional),Negative,,,,Other"))   # a second file on one day
        self.post(src, "manual", {"save": True, "rows": [{"date": "2025-09-01", "test": "Hemoglobin", "value": "14.1", "unit": "g/dL"}]}, 200)
        with open(self.HEALTH, "rb") as f:
            self.job(src, {"apple_health_export/export.xml": f.read()})
        self.post(src, "journal", {"kind": "note", "t": D(-5), "title": "Kept (fictional)", "note": "Fictional note"})
        up, _ = self.upload(src, {"bill.png": png()})
        got = self.post(src, "manual", {"save": True, "items": [{"kind": "document", "date": "2025-02-02", "title": "Bill (fictional)", "doctype": "document",
                                                                 "upload": str(up), "file": "bill.png"}]}, 200)
        self.post(src, "costs/bills", {"service": "2025-02-01", "provider": "Harbor Imaging (fictional)", "amount": 120, "file_import": got["import_id"]})
        d = self.data(src)
        doc = next(x["url"].split("/")[4] for x in d["details"].values() if isinstance(x, dict) and x.get("type") == "file")
        tag = self.post(src, "doc-tags", {"name": "Kept (fictional)", "colour": 1})
        r = self.robin.post(f"/api/profiles/{src}/documents/bulk", json={"docs": [doc], "add_tags": [tag["tag"]["id"]]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        days = [e for e in d["events"] if e["k"] == "lab" and e["t"][:10] == "2024-03-14"]
        self.assertEqual(len(days), 2)
        self.post(src, f"documents/{doc}/links", {"rec": {"type": "event", "id": days[1]["id"]}})
        ask = self.robin.get(f"/api/profiles/{src}/look").json()["units"]
        for x in ask:
            self.post(src, "look/units", {"ref": x["ref"], "choice": "apart"})
        glu = next(s for s in d["labs"] if s["name"].startswith("Glucose"))
        self.post(src, "edits/result-day", {"imp": glu["imp"], "test": glu["name"], "unit": "mg/dL", "t": glu["pts"][0][0], "value": "91", "day": "2024-03-20"})
        blob, to = self.zipped(src), self.new_profile("There and back, loaded (fictional)")
        self.job(to, {"export.zip": blob})
        back = self.zipped(to)
        self.maxDiff = None
        a, b = self.same(blob), self.same(back)
        self.assertEqual((len(a["corrections"]["edits"]), len(a["corrections"]["units"]), len(a["links"]), len(a["bills"])), (1, 1, 1, 1))
        for part in a:
            self.assertEqual(b[part], a[part], part)
        self.assertEqual(self.results(to), self.results(src))
        self.days(to)
        names = zipfile.ZipFile(io.BytesIO(back)).namelist()
        self.assertEqual(sum(n.startswith("documents/") for n in names), 1)


class PrepExport(unittest.TestCase):
    """(visit-prep 8, #1668) Visit prep in Export everything: every prep with its shared items in data.json, the
    exporting account's own Only me items in prep/only-me.json, never another's; loaded again, shared items come back
    shared and the own ones only for the account that uploaded the export, never through the command line."""
    APPT = {"t": D(10) + "T09:00:00", "title": "Check-up (fictional)", "who": "Dr. Fictional Rowe", "where": "Clinic (fictional)"}

    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uid = {}
        for n, pw in {**PW, "vic": "violet anchor drizzle moss"}.items():
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r[0] if r else accounts.create(db, n, password=pw)[0]
        cls.pw = {**PW, "vic": "violet anchor drizzle moss"}
        cls.pid = prof.create_profile(db, "Prep Example (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor'), (?, ?, 'editor')",
                   (cls.uid["lee"], cls.pid, cls.uid["vic"], cls.pid))   # (Export everything is an editor's: vic writes nothing)
        with dbm.transaction(db):
            records.store(db, cls.pid, {**FILE, "upcoming": [cls.APPT]}, "dataset")
        db.close()
        cls.c = {}
        for n in cls.pw:
            c = client()
            assert c.post("/api/login", json={"username": n, "password": cls.pw[n]}, headers=H).status_code == 200
            cls.c[n] = c
        from server import visitprep
        cls.ident = visitprep.ident(cls.APPT)
        p = f"/api/profiles/{cls.pid}/prep"
        r = cls.c["lee"].post(p, json={"appt_ident": cls.ident}, headers=H)
        assert r.status_code == 201, r.text
        cls.prep = r.json()["id"]
        for who, text, kind, private in (("lee", "Shared 1668x (fictional)?", "question", False),
                                         ("lee", "Lee only 1668x (fictional)?", "question", True),
                                         ("robin", "Robin only 1668x (fictional)", "note", True)):
            r = cls.c[who].post(f"{p}/{cls.prep}/items", json={"kind": kind, "text": text, "private": private}, headers=H)
            assert r.status_code == 201, r.text

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def export(self, who="robin", pid=None):
        r = self.c[who].get(f"/api/profiles/{pid or self.pid}/export")
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.content

    def entries(self, blob):
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            return {n: z.read(n) for n in z.namelist()}

    def test_an_owners_export_holds_the_shared_preps_and_their_own_only(self):
        z = self.entries(self.export("robin"))
        prep = json.loads(z["data.json"])["prep"]
        self.assertEqual([(p["appt"]["ident"] if p["appt"] else None, [i["text"] for i in p["items"]]) for p in prep],
                         [(self.ident, ["Shared 1668x (fictional)?"])])
        own = json.loads(z["prep/only-me.json"])
        self.assertEqual([(g["appt_ident"], [i["text"] for i in g["items"]]) for g in own], [(self.ident, ["Robin only 1668x (fictional)"])])
        self.assertFalse([n for n, b in z.items() if b"Lee only 1668x" in b], "never another account's")
        z = self.entries(self.export("lee"))
        self.assertEqual([i["text"] for g in json.loads(z["prep/only-me.json"]) for i in g["items"]], ["Lee only 1668x (fictional)?"])
        self.assertFalse([n for n, b in z.items() if b"Robin only 1668x" in b])

    def test_an_export_without_own_items_has_no_only_me_file(self):
        z = self.entries(self.export("vic"))
        self.assertNotIn("prep/only-me.json", z)
        self.assertIn(b"Shared 1668x", z["data.json"])
        self.assertFalse([n for n, b in z.items() if b"only 1668x" in b])

    def test_the_readme_names_the_parts(self):
        readme = self.entries(self.export("robin"))["README.txt"].decode()
        self.assertIn('"prep": 1', readme)
        line = [x for x in readme.splitlines() if x.startswith("  prep/only-me.json")]
        self.assertEqual(len(line), 1, readme)
        self.assertNotRegex(line[0], r"\d", "no count: the README stays in an upload of it (re-review N4)")
        self.assertEqual([x for x in self.entries(self.export("vic"))["README.txt"].decode().splitlines() if "only-me" in x],
                         [x for x in readme.splitlines() if "only-me" in x], "the same whether one has any or not")

    def test_fhir_has_no_prep(self):
        db = dbm.connect()
        try:
            p = export.plan(db, self.pid, shown=True, reader=self.uid["robin"])
        finally:
            db.close()
        self.assertNotIn("prep", p["data"])
        self.assertEqual(p["prepOwn"], [])

    def test_check_parts_and_brings(self):
        data = json.loads(self.entries(self.export("robin"))["data.json"])
        self.assertEqual(export.brings(data).get("prep"), 1)
        bad = {**data, "prep": [{**data["prep"][0], "items": [{"kind": "photo", "text": "x"}]}]}
        with self.assertRaises(ValueError) as e:
            export.check_parts(bad)
        self.assertTrue(str(e.exception).startswith("The export's visit prep 1 can't be loaded: That isn't something"), e.exception)
        many = {**data, "prep": [{"appt": {"ident": f"upcoming|k{i}"}, "items": []} for i in range(201)]}
        with self.assertRaises(ValueError) as e:
            export.check_parts(many)
        self.assertEqual(str(e.exception), "The export has 201 visit preps, and a profile keeps at most 200 visit preps. "
                                           "Remove some in the profile it came from, then export it again.")
        with self.assertRaises(ValueError) as e:
            export.check_parts({**data, "prep": {"not": "a list"}})

    def new_profile(self, name, editor=True):
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, name, owner_id=self.uid["robin"])
            if editor:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uid["lee"], pid))
            return pid
        finally:
            db.close()

    def items(self, pid):
        """Every item of the profile, whoever's: [(text, private_to)]."""
        from server import visitprep
        db = dbm.connect()
        try:
            return sorted((visitprep._open(b)["text"], p) for b, p in
                          db.execute("SELECT body, private_to FROM visit_prep_items WHERE profile_id=?", (pid,)))
        finally:
            db.close()

    def test_the_command_line_brings_back_shared_items_only(self):
        archive = os.path.join(TMP, "prep-1668.zip")
        with open(archive, "wb") as f:
            f.write(self.export("robin"))
        pid = self.new_profile("Prep, command line (fictional)")
        for _ in range(2):   # a second load adds nothing
            db = dbm.connect()
            try:
                export.import_archive(db, pid, archive)
            finally:
                db.close()
            self.assertEqual(self.items(pid), [("Shared 1668x (fictional)?", None)])

    def test_an_upload_put_back_by_the_command_line_keeps_no_only_me_file(self):   # (an export holding an uploaded export)
        z = self.entries(self.export("robin"))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as out:
            for n, b in z.items():
                out.writestr(n, b)
                if n in ("README.txt", "data.json", "prep/only-me.json"):
                    out.writestr(f"uploads/7/old/{n}", b)
        archive = os.path.join(TMP, "prep-put-back-1668.zip")
        with open(archive, "wb") as f:
            f.write(buf.getvalue())
        pid = self.new_profile("Prep, put back (fictional)")
        db = dbm.connect()
        try:
            export.import_archive(db, pid, archive)
            names = [rel for _, rel, _ in uploads.stored_files(db, pid)]
        finally:
            db.close()
        self.assertEqual(sorted(names), ["old/README.txt", "old/data.json"])
        self.assertEqual(self.items(pid), [("Shared 1668x (fictional)?", None)])

    def test_records_never_store_prep(self):
        self.assertIn("prep", records.SERVED)
        pid = self.new_profile("Prep, stored (fictional)")
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                iid = records.store(db, pid, {**PULL, "prep": [{"appt": None, "items": []}]}, "upload", fmt="sanguity")
            meta = db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()[0]
        finally:
            db.close()
        self.assertNotIn("prep", records._dec(meta) or {})

    # ---- the import page (visit-prep 8): the uploader's own items, for them alone

    def upload(self, pid, blob, by="robin"):
        db = dbm.connect()
        try:
            up = uploads.create(db, pid, self.uid[by])
            uploads.add_file(db, pid, up, "sanguity-export.zip", io.BytesIO(blob))
            uploads.finish(db, pid, up)
            return up
        finally:
            db.close()

    def wait(self, pid, jid, who, states):
        end = time.time() + 30
        while time.time() < end:
            j = self.c[who].get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] in states:
                return j
            time.sleep(0.05)
        self.fail(j)

    def start(self, pid, up, who="lee"):
        r = self.c[who].post(f"/api/profiles/{pid}/uploads/{up}/import", headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        return r.json()["id"], self.wait(pid, r.json()["id"], who, ("preview", "done", "failed", "discarded"))

    def confirm(self, pid, jid, who="lee"):
        self.assertEqual(self.c[who].post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H).status_code, 202)
        return self.wait(pid, jid, who, ("done", "failed", "discarded"))

    def loaded_by_upload(self, name, before=None):
        """robin's export of the class profile uploaded by robin to a new profile (robin owner, lee editor), started by
        lee; before(pid, upload id, job id), with it in review; confirmed by lee. -> (pid, upload id, job id, lee's read)"""
        pid = self.new_profile(name)
        up = self.upload(pid, self.export("robin"))
        jid, j = self.start(pid, up)
        self.assertEqual(j["state"], "preview", j)
        if before:
            before(pid, up, jid)
        return pid, up, jid, self.confirm(pid, jid)

    def shown_to(self, pid, who):
        v = self.c[who].get(f"/api/profiles/{pid}/prep").json()
        return sorted((i["text"], i["private"]) for x in [v["general"], *v["preps"]] for i in x["items"])

    def test_round_trip_with_two_accounts_private_items(self):
        pid, up, jid, j = self.loaded_by_upload("Prep, uploaded (fictional)")
        self.assertEqual(j["state"], "done", j)
        self.assertEqual(self.shown_to(pid, "robin"), [("Robin only 1668x (fictional)", True), ("Shared 1668x (fictional)?", False)])
        self.assertEqual(self.shown_to(pid, "lee"), [("Shared 1668x (fictional)?", False)])
        self.assertFalse([t for t, _ in self.items(pid) if "Lee only" in t], "another account's never")
        self.assertEqual(dict(self.items(pid))["Robin only 1668x (fictional)"], self.uid["robin"])
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/jobs/{jid}").json()["restored"], {"prep": 1, "prepOwn": 1})
        self.assertEqual(j["restored"], {"prep": 1}, "lee confirmed it: robin's count is robin's alone")
        for who in ("robin", "lee"):   # the list of jobs tells no one
            listed = self.c[who].get(f"/api/profiles/{pid}/jobs").json()
            self.assertNotIn("prepOwn", json.dumps(listed), who)
        db = dbm.connect()
        try:
            for (d,) in db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='import'", (pid,)):
                detail = json.loads(crypto.dec(d))
                self.assertEqual(detail.get("restored"), {"prep": 1})
                self.assertNotIn("prepOwn", json.dumps(detail))
        finally:
            db.close()

    def test_the_only_me_file_leaves_the_upload_once_saved(self):
        pid, up, _, j = self.loaded_by_upload("Prep, taken out (fictional)")
        db = dbm.connect()
        try:
            names = uploads.manifest(db, pid, up) if db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0] == "ready" else []
        finally:
            db.close()
        self.assertFalse([n for n in names if n.endswith("prep/only-me.json")], names)
        self.assertTrue(names, "the rest of the upload kept (the import's)")
        z = self.entries(self.export("robin", pid))
        self.assertFalse([n for n, b in z.items() if b"Robin only 1668x" in b and n != "prep/only-me.json"])

    def test_before_the_save_no_other_editor_exports_it(self):
        def before(pid, up, jid):
            z = self.entries(self.export("lee", pid))
            self.assertTrue([n for n in z if n.startswith(f"uploads/{up}/")], "the upload is in it")
            self.assertFalse([n for n in z if n.endswith("prep/only-me.json")], sorted(z))
            self.assertFalse([n for n, b in z.items() if b"Robin only 1668x" in b])
            z = self.entries(self.export("robin", pid))   # nor the uploader's: theirs comes back as it's saved
            self.assertFalse([n for n in z if n.endswith("prep/only-me.json")])
            for who in ("robin", "lee"):
                self.assertNotIn("Robin only 1668x", self.c[who].get(f"/api/profiles/{pid}/jobs/{jid}").text)
            from server import jobs
            self.assertNotIn(b"Robin only 1668x", crypto.read_file(jobs.preview_path(pid, jid)))
        _, _, _, j = self.loaded_by_upload("Prep, in review (fictional)", before)
        self.assertEqual(j["state"], "done")

    def test_an_uploader_no_longer_a_member_gets_none(self):
        def before(pid, up, jid):
            db = dbm.connect()
            try:
                db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (self.uid["robin"], pid))
            finally:
                db.close()
        pid, up, jid, j = self.loaded_by_upload("Prep, uploader gone (fictional)", before)
        self.assertEqual((j["state"], j["restored"]), ("done", {"prep": 1}))
        self.assertEqual(self.items(pid), [("Shared 1668x (fictional)?", None)])
        db = dbm.connect()
        try:
            names = uploads.manifest(db, pid, up)
        finally:
            db.close()
        self.assertFalse([n for n in names if n.endswith("prep/only-me.json")], "taken out all the same")

    def test_a_second_upload_adds_nothing(self):
        pid, _, _, j = self.loaded_by_upload("Prep, twice (fictional)")
        before = self.items(pid)
        up = self.upload(pid, self.export("robin"))
        jid, j = self.start(pid, up)
        self.assertEqual(j.get("restores"), {"prep": 1}, j)
        j = self.confirm(pid, jid)
        self.assertEqual((j["state"], j.get("restored")), ("discarded", None), j)
        from server import jobs
        self.assertEqual(j["message"], jobs.NOTHING_NEW)
        self.assertEqual(self.items(pid), before)

    def test_an_export_of_only_own_items_ends_as_nothing_new_for_everyone_else(self):   # (re-review concern 1)
        archive = os.path.join(TMP, "prep-own-1668.zip")
        blob = self.export("robin")
        with open(archive, "wb") as f:
            f.write(blob)
        pid = self.new_profile("Prep, own only (fictional)")
        db = dbm.connect()
        try:
            export.import_archive(db, pid, archive)   # everything shared is here already: only robin's own is new
        finally:
            db.close()
        up = self.upload(pid, blob)
        jid, j = self.start(pid, up)
        j = self.confirm(pid, jid)
        from server import jobs
        self.assertEqual((j["state"], j["message"], j.get("restored")), ("discarded", jobs.NOTHING_NEW, None), j)
        self.assertEqual(self.told(pid, jid), {"robin": ({"prepOwn": 1}, None), "lee": (None, None)})
        self.assertEqual(self.items(pid), [("Robin only 1668x (fictional)", self.uid["robin"]), ("Shared 1668x (fictional)?", None)])
        self.assertEqual(self.logged(pid, jid), [("discard", {"importer": "sanguity", "job": jid, "upload": up})])

    def with_only_me(self, body):
        """robin's export with its prep/only-me.json's bytes swapped for body."""
        src = zipfile.ZipFile(io.BytesIO(self.export("robin")))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for n in src.namelist():
                z.writestr(n, body if n == "prep/only-me.json" else src.read(n))
        return out.getvalue()

    def told(self, pid, jid):
        """What robin (the uploader) and lee (who confirmed) are told of robin's own: {who: (restored, prepOwnNote)}."""
        out = {}
        for who in ("robin", "lee"):
            j = self.c[who].get(f"/api/profiles/{pid}/jobs/{jid}").json()
            out[who] = (j.get("restored"), j.get("prepOwnNote"))
            self.assertNotIn("prepOwn", json.dumps(self.c[who].get(f"/api/profiles/{pid}/jobs").json()), who)
        return out

    def taken_out(self, pid, up):
        db = dbm.connect()
        try:
            return not [n for n in uploads.manifest(db, pid, up) if n.endswith("prep/only-me.json")]
        finally:
            db.close()

    def load_made(self, name, blob, before=None):
        """blob uploaded by robin to a new profile (robin owner, lee editor), started and confirmed by lee; before(pid,
        upload id, job id) with it in review."""
        pid = self.new_profile(name)
        up = self.upload(pid, blob)
        jid, j = self.start(pid, up)
        self.assertEqual(j["state"], "preview", j)
        if before:
            before(pid, up, jid)
        return pid, up, jid, self.confirm(pid, jid)

    def logged(self, pid, jid):
        """The activity log's entries about job jid: [(action, detail)]."""
        db = dbm.connect()
        try:
            rows = [(a, json.loads(crypto.dec(d))) for a, d in
                    db.execute("SELECT action, detail FROM activity WHERE profile_id=? ORDER BY id", (pid,))]
        finally:
            db.close()
        return [(a, d) for a, d in rows if isinstance(d, dict) and d.get("job") == jid]

    def test_a_bad_group_in_the_only_me_file_is_left_out_and_only_its_uploader_told(self):   # (fix round 1, I2)
        from server import jobs
        good = {"appt_ident": self.ident, "items": [{"kind": "note", "text": "Robin kept 1668y (fictional)", "at": "2026-12-01T10:00:00"}]}
        pid, up, jid, j = self.load_made("Prep, bad group (fictional)", self.with_only_me(json.dumps(
            [{"appt_ident": None, "items": [{"kind": "photo", "text": "x"}]}, good, "not a group"])))
        self.assertEqual((j["state"], j.get("restored"), j.get("prepOwnNote")), ("done", {"prep": 1}, None), j)
        self.assertEqual(self.told(pid, jid), {"robin": ({"prep": 1, "prepOwn": 1}, jobs.ONLY_ME_SOME), "lee": ({"prep": 1}, None)})
        self.assertEqual(self.items(pid), [("Robin kept 1668y (fictional)", self.uid["robin"]), ("Shared 1668x (fictional)?", None)])
        self.assertTrue(self.taken_out(pid, up))

    def test_an_only_me_file_that_cant_be_read_never_fails_the_import(self):   # (fix round 1, I2)
        from server import jobs
        for k, body in enumerate((b"[{not json", b"\xff\xfe\x00junk", json.dumps({"not": "a list"}), b"",
                                 b"[" * 200_000 + b"]" * 200_000)):   # (the last: RecursionError, re-review N3)
            with self.subTest(k=k):
                pid, up, jid, j = self.load_made(f"Prep, unreadable {k} (fictional)", self.with_only_me(body))
                self.assertEqual((j["state"], j.get("restored"), j.get("prepOwnNote")), ("done", {"prep": 1}, None), j)
                self.assertEqual(self.told(pid, jid), {"robin": ({"prep": 1}, jobs.ONLY_ME_ALL), "lee": ({"prep": 1}, None)})
                self.assertEqual(self.items(pid), [("Shared 1668x (fictional)?", None)])
                self.assertTrue(self.taken_out(pid, up))

    def test_a_costly_only_me_file_is_refused_before_its_parsed(self):   # (fix round 1, I3: #1186's guard, never json.load)
        from unittest import mock
        from server import jobs
        from server.importers import common
        pid = self.new_profile("Prep, costly (fictional)")
        up = self.upload(pid, self.with_only_me(json.dumps([{"appt_ident": None, "items": [
            {"kind": "note", "text": "\u00e9" * 40, "at": "2026-12-01T10:00:00"}]}] * 400)))
        jid, j = self.start(pid, up)
        self.assertEqual(j["state"], "preview", j)
        parsed, load = [], common.json.load
        def spy(f, *a, **kw):
            parsed.append(getattr(f, "name", ""))
            return load(f, *a, **kw)
        costs, cost = [], common.json_cost
        def counted(path):
            costs.append(path)
            return cost(path)
        with mock.patch.object(common, "JSON_MEMORY", 100_000), mock.patch.object(common.json, "load", spy), \
                mock.patch.object(common, "json_cost", counted):
            j = self.confirm(pid, jid)
        self.assertEqual((j["state"], j.get("restored")), ("done", {"prep": 1}), j)
        self.assertTrue([p for p in costs if p.endswith("only-me.json")], costs)
        self.assertFalse([p for p in parsed if p.endswith("only-me.json")], parsed)
        self.assertEqual(self.told(pid, jid)["robin"], ({"prep": 1}, jobs.ONLY_ME_ALL))
        self.assertEqual(self.items(pid), [("Shared 1668x (fictional)?", None)])
        self.assertTrue(self.taken_out(pid, up))

    def test_a_profile_of_only_own_items_exports_and_loads_back(self):   # (fix round 1, M1)
        pid = self.new_profile("Prep, nothing but own (fictional)")
        r = self.c["robin"].post(f"/api/profiles/{pid}/prep/general/items",
                                 json={"kind": "question", "text": "Robin alone 1668z (fictional)?", "private": True}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        z = self.entries(self.export("robin", pid))
        self.assertIn("data.json", z)
        self.assertIn("prep/only-me.json", z)
        self.assertIn(b"Robin alone 1668z", z["prep/only-me.json"])
        self.assertFalse([n for n, b in z.items() if b"Robin alone 1668z" in b and n != "prep/only-me.json"])
        self.assertNotIn("prep/only-me.json", self.entries(self.export("lee", pid)))
        # (re-review 2) uploaded, it ends as any upload of nothing does for everyone else, at once: robin's own put back
        from server import jobs
        seen = {}
        blob = self.export("robin", pid)
        src = zipfile.ZipFile(io.BytesIO(blob))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:   # the same export without robin's own: a data.json of nothing
            for n in src.namelist():
                if n != "prep/only-me.json":
                    z.writestr(n, src.read(n))
        for name, blob in (("own", blob), ("control", out.getvalue())):
            to = self.new_profile(f"Prep, own loaded back, {name} (fictional)")
            up = self.upload(to, blob)
            jid, j = self.start(to, up)
            self.assertEqual((j["state"], j["message"]), ("discarded", jobs.NOTHING), j)
            seen[name] = (to, up, jid, self.normal(self.c["lee"].get(f"/api/profiles/{to}/jobs/{jid}").json()),
                          [self.normal(x) for x in self.listed(to, "lee")], [(a, self.normal(d)) for a, d in self.logged(to, jid)])
        (to, up, jid, *own), (_, _, _, *control) = seen["own"], seen["control"]
        self.assertEqual(own, control, "to lee, the same as an upload of nothing")
        self.assertEqual(self.told(to, jid), {"robin": ({"prepOwn": 1}, None), "lee": (None, None)})
        self.assertEqual(self.items(to), [("Robin alone 1668z (fictional)?", self.uid["robin"])])
        self.assertEqual(self.shown_to(to, "lee"), [])
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "discarded")
        finally:
            db.close()

    def normal(self, x):
        """A job's read or a log entry without what differs between any two (ids and times)."""
        return {k: v for k, v in x.items() if k not in ("id", "profile_id", "upload_id", "upload", "job", "created", "started",
                                                         "finished", "import_id")}

    def listed(self, pid, who):
        got = self.c[who].get(f"/api/profiles/{pid}/jobs").json()
        return got if isinstance(got, list) else got.get("jobs", [])

    def test_own_items_beside_records_already_here_are_new_to_the_uploader_alone(self):   # (re-review concern 1)
        from server import jobs
        pid = self.new_profile("Prep, records and own (fictional)")
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, pid, FILE, "dataset")
        finally:
            db.close()
        r = self.c["robin"].post(f"/api/profiles/{pid}/prep/general/items",
                                 json={"kind": "note", "text": "Robin beside records 1668w (fictional)", "private": True}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        blob = self.export("robin", pid)
        to = self.new_profile("Prep, records here already (fictional)")
        archive = os.path.join(TMP, "prep-records-1668.zip")
        with open(archive, "wb") as f:
            f.write(blob)
        db = dbm.connect()
        try:
            export.import_archive(db, to, archive)   # its records here already: only robin's own is new
        finally:
            db.close()
        up = self.upload(to, blob)
        jid, j = self.start(to, up)
        self.assertEqual(j["state"], "preview", j)
        seen = {w: self.c[w].get(f"/api/profiles/{to}/jobs/{jid}").json() for w in ("robin", "lee")}
        self.assertEqual((seen["robin"]["new"], seen["robin"].get("ownFile")), (True, True))
        self.assertEqual((bool(seen["lee"]["new"]), seen["lee"].get("ownFile")), (False, None))
        for w in ("robin", "lee"):
            self.assertNotIn("ownF", json.dumps(self.listed(to, w)))
            self.assertFalse([x for x in self.listed(to, w) if x.get("id") == jid and x.get("new")])
        j = self.confirm(to, jid)
        self.assertEqual((j["state"], j["message"], j.get("restored")), ("discarded", jobs.NOTHING_NEW, None), j)
        self.assertEqual(self.told(to, jid), {"robin": ({"prepOwn": 1}, None), "lee": (None, None)})
        self.assertEqual([a for a, _ in self.logged(to, jid)], ["discard"])
        self.assertIn(("Robin beside records 1668w (fictional)", self.uid["robin"]), self.items(to))

    def test_the_decrypted_copy_is_in_a_folder_the_start_up_sweep_removes(self):   # (re-review N2)
        from server import jobs
        made, real = [], uploads.plain_folder

        @contextlib.contextmanager
        def watched(prefix):
            with real(prefix) as tmp:
                made.append((prefix, tmp, os.listdir(tmp)))
                yield tmp
        for k, body in enumerate((None, b"[{not json")):
            pid = self.new_profile(f"Prep, temp copy {k} (fictional)")
            up = self.upload(pid, self.export("robin") if body is None else self.with_only_me(body))
            made.clear()
            db = dbm.connect()
            try:
                with mock.patch.object(uploads, "plain_folder", watched):   # weakened: a wrapper that calls the real plain_folder unchanged and records the folder, so its removal can be checked
                    own, rels, unread = jobs._prep_own(db, pid, up, "sanguity")
            finally:
                db.close()
            self.assertEqual((own is not None, unread), (body is None, body is not None))
            self.assertEqual(len(made), 1, made)
            prefix, tmp, _ = made[0]
            self.assertTrue(prefix.startswith(uploads.PLAIN) and os.path.basename(tmp).startswith(uploads.PLAIN), made)
            self.assertFalse(os.path.exists(tmp), "removed once read, or once it couldn't be")

    def test_another_editor_never_sees_the_only_me_file_nor_its_count(self):   # (re-review N4)
        def traces(z):
            return ([n for n in z if "only-me" in n],
                    [n for n, b in z.items() if n.endswith("README.txt") and re.search(rb"only-me\.json[^\n]*\d", b)],
                    [n for n, b in z.items() if b"Robin only 1668x" in b])

        def before(pid, up, jid):
            seen = {w: self.c[w].get(f"/api/profiles/{pid}/uploads/{up}").json() for w in ("robin", "lee")}
            self.assertTrue([p for p in seen["robin"]["paths"] if p.endswith("prep/only-me.json")], seen["robin"])
            self.assertFalse([p for p in seen["lee"]["paths"] if "only-me" in p], seen["lee"])
            self.assertEqual(seen["lee"]["files"], seen["robin"]["files"] - 1)
            z = self.entries(self.export("lee", pid))
            self.assertEqual(traces(z), ([], [], []))
            mine = {n: b for n, b in z.items() if n.startswith(f"uploads/{up}/")}   # (re-review 2, B) nor its size
            self.assertEqual((seen["lee"]["files"], seen["lee"]["bytes"]), (len(mine), sum(map(len, mine.values()))))
            self.assertLess(seen["lee"]["bytes"], seen["robin"]["bytes"])
        pid, up, jid, j = self.loaded_by_upload("Prep, another editor (fictional)", before)
        self.assertEqual(j["state"], "done", j)
        self.assertEqual(traces(self.entries(self.export("lee", pid))), ([], [], []))

    def test_the_upload_log_entry_leaves_the_only_me_file_out(self):   # (re-review 2: owners read the log)
        pid = self.new_profile("Prep, upload logged (fictional)")
        up = self.c["robin"].post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
        r = self.c["robin"].put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": "sanguity-export.zip"},
                                content=self.export("robin"), headers=H)
        self.assertLess(r.status_code, 300, r.text)
        done = self.c["robin"].post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H).json()
        robin, lee = (self.c[w].get(f"/api/profiles/{pid}/uploads/{up}").json() for w in ("robin", "lee"))
        self.assertEqual((done["files"], done["bytes"]), (robin["files"], robin["bytes"]), "the uploader's own answer as it was")
        db = dbm.connect()
        try:
            logged = [json.loads(crypto.dec(d)) for (d,) in db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='upload'", (pid,))]
        finally:
            db.close()
        self.assertEqual(logged, [{"upload": up, "files": lee["files"], "bytes": lee["bytes"]}])
        self.assertEqual(lee["files"], robin["files"] - 1)

    def test_the_history_never_names_the_only_me_file(self):   # (visit-prep 8, round 3 sweep)
        from server import history
        with mock.patch.object(uploads, "manifest", lambda db, pid, up: ["x/data.json", "x/prep/only-me.json", "x/README.txt"]):   # weakened: the upload's file list stood in so the history's names can be checked without another job; nothing checked is skipped
            self.assertEqual(history._names(None, 1, 1), ["x/README.txt", "x/data.json"])

    def test_an_export_past_what_a_profile_keeps_loads_what_fits(self):   # (re-review N1)
        from server import jobs, visitprep
        data = {"prep": [{"appt": None, "items": [{"id": k, "kind": "note", "text": f"N{k}", "by": "robin", "at": 10 + k} for k in range(2)]},
                         {"appt": {"ident": "upcoming|k1"}, "items": [{"id": 9, "kind": "note", "text": "N9", "by": "robin", "at": 30}]}]}
        with mock.patch.object(visitprep, "ALL_ITEMS_MOST", 2):   # weakened: the cap lowered to 2 so a test can reach it; the code under test is unchanged
            got = export.check_parts(data)
            self.assertEqual(([len(b["items"]) for _, b in got["prep"]], got["prepLeft"]), ([2, 0], 1))
            self.assertEqual(export.brings(data), {"prep": 2, "prepLeft": 1})
        with mock.patch.object(visitprep, "ALL_ITEMS_MOST", 1):   # the class's export: 1 shared, 1 of robin's own   # weakened: the cap lowered to 1 so a test can reach it; the code under test is unchanged
            pid, up, jid, j = self.loaded_by_upload("Prep, no room (fictional)")
        self.assertEqual((j["state"], j.get("restored"), j.get("prepOwnNote"), j.get("prepMost")), ("done", {"prep": 1}, None, None), j)
        self.assertEqual(self.told(pid, jid), {"robin": ({"prep": 1}, jobs.ONLY_ME_ROOM.format(n=1, most=visitprep.ALL_ITEMS_MOST)), "lee": ({"prep": 1}, None)})
        self.assertEqual(self.items(pid), [("Shared 1668x (fictional)?", None)])
        self.assertTrue(self.taken_out(pid, up))
        with mock.patch.object(visitprep, "ALL_ITEMS_MOST", 0):   # (re-review 2) the limit sent with what was left out   # weakened: the cap lowered to 0 so a test can reach it; the code under test is unchanged
            pid, up, jid, j = self.loaded_by_upload("Prep, no room at all (fictional)")
        self.assertEqual((j["state"], j.get("restored"), j.get("prepMost")), ("done", {"prepLeft": 1}, 0), j)   # (the patched)
        j = self.c["lee"].get(f"/api/profiles/{pid}/jobs/{jid}").json()
        self.assertEqual((j.get("restored"), j.get("prepMost")), ({"prepLeft": 1}, visitprep.ALL_ITEMS_MOST), j)


class HtmlParts(unittest.TestCase):
    """(#1881) An HTML record's pictures and styles in Export everything: one file linked two ways is one zip entry."""

    def test_a_part_linked_two_ways_is_one_entry(self):
        folder = os.path.join(TMP, "html-parts", "page")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "visit.html"), "wb") as f:
            f.write(b'<html><img src="x.png"><img src="./x.png"><p>A fictional visit summary.</p></html>')
        with open(os.path.join(folder, "x.png"), "wb") as f:
            f.write(b"\x89PNG a fictional scan")
        self.assertEqual(export._parts(os.path.join(folder, "visit.html")), ["x.png"])
        p = {"data": {"details": {"1": {"type": "file", "url": "api/profiles/1/documents/d1"}}},
             "docs": {"d1": (os.path.join(folder, "visit.html"), "html")}, "settings": {}, "watch": None, "waves": {},
             "uploads": [], "activity": None, "name": "Mira Example (fictional)"}
        with zipfile.ZipFile(io.BytesIO(b"".join(export.stream(p, "robin")))) as z:
            got = [n for n in z.namelist() if n.startswith("documents/")]
        self.assertEqual(got, ["documents/d1/visit.html", "documents/d1/x.png"])



class CommandLineImport(unittest.TestCase):
    """server.manage import over a profile that has records: it says what it replaces, and asks."""

    def test_the_readme_counts_files_that_are_gone(self):
        """An uploaded file or a journal photo gone from the server is counted in the export's README.txt, as a document
        is; one left out on purpose (cycle records not ticked in) isn't."""
        here = os.path.join(TMP, "here.csv")
        with open(here, "w") as f:
            f.write("fictional")
        gone = os.path.join(TMP, "never-there")
        p = {"name": "Zq7", "data": None, "docs": {}, "settings": {}, "watch": None, "activity": None,
             "uploads": [(1, "labs.csv", here), (1, "scan.pdf", gone)], "photos": [(3, "jpg", gone), (4, "png", gone)]}

        def readme(p):
            z = zipfile.ZipFile(io.BytesIO(b"".join(export.stream(p, "robin"))))
            return z.read("README.txt").decode(), z.namelist()
        said, names = readme(p)
        self.assertIn("uploads/1/labs.csv", names)
        self.assertIn("\n1 uploaded file(s) and 2 photo(s) are no longer on the server and are left out.\n", said)
        self.assertNotIn("no longer on the server", readme({**p, "uploads": p["uploads"][:1], "photos": []})[0])

    def test_it_asks_before_replacing_records(self):
        dbm.init()
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = db.execute("INSERT INTO profiles(name, created) VALUES('Asked (fictional)', 1)").lastrowid
        folder = tempfile.mkdtemp(dir=TMP)

        def data(title):
            with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
                json.dump({"events": [{"id": 1, "t": "2026-02-05T09:00:00", "k": "visit", "title": title}], "details": {},
                           "labs": [], "costs": []}, f)
        titles = lambda: [records._dec(r["body"])["title"] for r in db.execute("SELECT body FROM events WHERE profile_id=?", (pid,))]   # noqa: E731

        def run(*args, answer=None):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: answer is not None)), \
                    mock.patch("builtins.input", side_effect=[answer]):
                try:
                    manage.run(["import", *args])
                except SystemExit as e:
                    return out.getvalue(), str(e.code)
            return out.getvalue(), None
        data("First visit")
        said, stopped = run(str(pid), folder)
        self.assertIsNone(stopped, "an empty profile: nothing to ask")
        db.execute("UPDATE profiles SET linked_build=1 WHERE id=?", (pid,))
        data("Second visit")
        for how in ({}, {"answer": "no"}):
            said, stopped = run(str(pid), folder, **how)
            self.assertIn(f'Profile {pid}, "Asked (fictional)", has 1 record and 0 documents.', said)
            self.assertIn("replaces all of them, records typed in or uploaded included", said)
            self.assertEqual(stopped, "Nothing changed. (Add --yes to import without being asked.)")
            self.assertEqual(titles(), ["First visit"])
        self.assertEqual(db.execute("SELECT linked_build FROM profiles WHERE id=?", (pid,)).fetchone()[0], 1)
        self.assertIsNone(run(str(pid), folder, answer="yes")[1])
        self.assertEqual(titles(), ["Second visit"])
        data("Third visit")
        self.assertIsNone(run(str(pid), folder, "--yes")[1])
        self.assertEqual(titles(), ["Third visit"])
        self.assertIn("import PROFILE_ID DIR|EXPORT.zip", run(str(pid), folder, "--force")[1])

        # settings of its own and nothing else: asked when the import has a settings.json, which replaces them
        pid = db.execute("INSERT INTO profiles(name, created) VALUES('Settings only (fictional)', 1)").lastrowid
        mine = [{"date": "2020-01-02", "label": "Mine"}]
        settings.put(db, "milestones", mine, "profile", pid)
        with open(os.path.join(folder, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"milestones": []}, f)
        archive = os.path.join(TMP, "settings-only.zip")
        with zipfile.ZipFile(archive, "w") as z:
            for n in ("data.json", "settings.json"):
                z.write(os.path.join(folder, n), n)
        for src in (folder, archive):
            said, stopped = run(str(pid), src)
            self.assertIn("has 0 records and 0 documents, and settings of its own.", said)
            self.assertEqual(stopped, "Nothing changed. (Add --yes to import without being asked.)")
            self.assertEqual((settings.stored(db, "profile", pid)["milestones"], titles()), (mine, []))
        broken = os.path.join(TMP, "broken.zip")
        with open(broken, "w") as f:
            f.write("not a zip")
        self.assertIn("Couldn't import", run(str(pid), broken)[1])
        os.remove(os.path.join(folder, "settings.json"))
        self.assertIsNone(run(str(pid), folder)[1], "nothing of the profile's is replaced: not asked")
        self.assertEqual(settings.stored(db, "profile", pid)["milestones"], mine)
        self.assertIsNone(run(str(pid), archive, "--yes")[1])
        self.assertNotIn("milestones", {k: v for k, v in settings.stored(db, "profile", pid).items() if v})


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    unittest.main(verbosity=2)
