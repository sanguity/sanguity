#!/usr/bin/env python3
"""Corrections in the app (server/edits.py, server/routes_edits.py, issue #33): each kind of edit applied to the
records, edits surviving a rebuild of the setup build (new ids, same content) and the undo and redo of a keyed
import, an edit whose event is gone reported as not found, roles, the CSRF check, the activity log, encryption at
rest, and corrections.json moving into edits once. Fictional data only.

  python3 tests/test_edits.py
"""
import io, json, os, re, shutil, sys, tempfile, time, unittest, zipfile
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-edits-test-")
BUILD = os.path.join(TMP, "build")
CORR = os.path.join(TMP, "config", "corrections.json")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=CORR)
for d in ("records", "keys", "build", "config"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crossmatch, crypto, db as dbm, edits, export, fhir_export, main, profiles as prof, ranges, records, summary   # noqa: E402
from tests.pagejs import page_js   # noqa: E402
from tests.whole_records import whole   # noqa: E402  records with every record's details (#217)
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}

# a setup build as build.py writes it: no source keys, ids that are only positions
BUILT = {
    "built": "2026-11-01T00:00:00+00:00", "source": "fictional",
    "events": [
        {"id": 1, "t": "2026-02-10T09:15:00", "k": "visit", "title": "Outpatient visit", "sub": "Dr. Fictional"},
        {"id": 2, "t": "2026-03-01T14:00:00", "k": "visit", "title": "Hospital admission", "sub": "Example Health",
         "end": "2026-03-01T18:00:00"},
        {"id": 3, "t": "2026-03-01T14:00:00", "k": "stay", "title": "Hospital stay · Example Health",
         "sub": "Ward 3 · same day", "end": "2026-03-01T23:59:00"},
        {"id": 4, "t": "2026-04-02T08:00:00", "k": "lab", "title": "Lab draw", "sub": "2 results"},
        {"id": 5, "t": "2026-04-02T08:00:00", "k": "labitem", "title": "CBC", "sub": ""},
        {"id": 6, "t": "2026-04-02T08:00:00", "k": "labitem", "title": "Ferritin", "sub": "", "abn": True},
        {"id": 7, "t": "2026-04-05T00:00:00", "k": "claim", "title": "Claim · Imaging", "sub": "$120"},
        {"id": 8, "t": "2026-05-20T10:00:00", "k": "visit", "title": "Follow-up visit", "sub": "", "end": "2026-05-20T11:30:00"},
        {"id": 9, "t": "2026-05-20T10:05:00", "k": "document", "title": "Follow-up note", "sub": ""},
    ],
    "details": {
        "2": {"type": "visit", "who": "Dr. Example", "where": "Example Health", "src": "visit-records/a.xml"},
        "3": {"type": "stay", "admit": "2026-03-01", "discharge": "2026-03-01", "where": "Ward 3", "how": "C-CDA encounter"},
        "4": {"type": "labday", "ids": [5, 6]},
        "5": {"type": "result", "order": "CBC", "rows": []},
        "6": {"type": "result", "order": "Ferritin", "rows": []},
        "8": {"type": "visit", "who": "Dr. Fictional"},
        "9": {"type": "visit", "where": "Clinic B", "dx": "Fictional diagnosis"},
    },
    "labs": [], "upcoming": [], "problems": [], "milestones": [],
    "costs": [{"id": 7, "d": "2026-04-05", "billed": 120, "paid": 100, "owe": 20}],
}


def write_build(data=BUILT):
    path = os.path.join(BUILD, "data.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))   # a rebuild: a new modification time


def client():
    return TestClient(main.app, base_url="http://testserver")


def by_title(data, title):
    return [e for e in data["events"] if e["title"] == title]


class Edits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        write_build()
        cls.ctx = client().__enter__()
        db = dbm.connect()
        uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = db.execute("SELECT id FROM profiles WHERE linked_build=1").fetchone()[0]   # made from the build at start-up
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (uids["robin"], cls.pid))
        prof.create_profile(db, "Lee (fictional)", owner_id=uids["lee"])   # a later profile: corrections.json isn't for it
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uids["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (uids["lee"], cls.pid))
        prof.sync_build(db, cls.pid)
        db.close()
        cls.robin, cls.kim, cls.lee = cls.login("robin"), cls.login("kim"), cls.login("lee")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def setUp(self):
        db = dbm.connect()
        db.execute("DELETE FROM edits")
        records._bump(db, self.pid)
        db.close()

    def data(self, c=None):
        return whole(c or self.robin, self.pid)

    def ev(self, title, data=None):
        hits = by_title(data or self.data(), title)
        self.assertEqual(len(hits), 1, title)
        return hits[0]

    def edit(self, action, event, c=None, status=201, **kw):
        r = (c or self.robin).post(f"/api/profiles/{self.pid}/edits", json={"event": event, "action": action, **kw}, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def rebuild(self):
        before = {e["id"] for e in self.data()["events"]}
        write_build()
        db = dbm.connect()
        self.assertEqual(prof.sync_build(db, self.pid), {})
        db.close()
        after = self.data()
        self.assertFalse(before & {e["id"] for e in after["events"]}, "a rebuild gives every event a new id")
        return after

    def check_all_applied(self, d):
        titles = [e["title"] for e in d["events"]]
        self.assertNotIn("Claim · Imaging", titles)                     # hide
        self.assertEqual(d["costs"], [])                                # ...with its row on the Costs tab
        self.assertNotIn("Ferritin", titles)                            # hide a lab result...
        lab = self.ev("Lab draw", d)
        cbc = self.ev("CBC", d)
        self.assertEqual(d["details"][str(lab["id"])]["ids"], [cbc["id"]])   # ...and its place in the lab day
        self.assertIn("First visit", titles)                            # rename
        self.assertNotIn("Outpatient visit", titles)
        fu = self.ev("Follow-up visit", d)                              # date: the end moves too
        self.assertEqual((fu["t"], fu["end"]), ("2026-05-21T09:00:00", "2026-05-21T10:30:00"))
        self.assertEqual(d["events"], sorted(d["events"], key=lambda e: e["t"]))
        stay = self.ev("Hospital stay · Example Health", d)             # not_stay
        self.assertEqual(stay["k"], "visit")
        self.assertNotIn("end", stay)
        self.assertEqual(d["details"][str(stay["id"])]["type"], "visit")
        self.assertFalse([e for e in d["events"] if e["k"] == "stay"])
        adm = self.ev("Hospital admission", d)                          # merge: the note folds into the visit...
        self.assertNotIn("Follow-up note", titles)
        merged = d["details"][str(fu["id"])]
        self.assertEqual(merged["who"], "Dr. Fictional")                # ...which keeps its own fields
        self.assertEqual((merged["where"], merged["dx"]), ("Clinic B", "Fictional diagnosis"))   # and gains what it lacked
        self.assertEqual(merged["merged"][0]["title"], "Follow-up note")
        self.assertTrue(adm)
        self.assertTrue(all(x["found"] for x in d["edits"]))
        self.assertEqual(len(d["edits"]), 6)

    def test_each_action_survives_a_rebuild(self):
        d = self.data()
        self.edit("hide", self.ev("Claim · Imaging", d)["id"])
        self.edit("hide", self.ev("Ferritin", d)["id"])
        self.edit("rename", self.ev("Outpatient visit", d)["id"], title="Typo title")
        self.edit("rename", self.ev("Outpatient visit", d)["id"], title="  First visit ")   # replaces the first rename
        self.edit("date", self.ev("Follow-up visit", d)["id"], t="2026-05-21T09:00")
        self.edit("not_stay", self.ev("Hospital stay · Example Health", d)["id"])
        self.edit("merge", self.ev("Follow-up visit", d)["id"], other=self.ev("Follow-up note", d)["id"])
        self.check_all_applied(self.data())
        self.check_all_applied(self.rebuild())   # #33's done-when, for events without a source key

    def test_a_lab_day_merged_into_another_lists_both(self):   # #915
        """Merging a lab day into another of its date keeps both lists: results typed in for the day (their own lab day)
        merged by hand into a portal's. _merge filled in only what the first lacked, so the merged lab day listed the
        portal's lab events alone: the typed results' rows were gone from its drawer while its badge still counted their
        flags (util.js labDraws, the typed lab day no longer there). Now it lists both days' lab events, is titled for
        them ("4 lab results", their tests), its badge and drawer agree (crossmatch.lab_faults), and undoing the merge
        gives back both lab days."""
        from server import crossmatch, importers as reg
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = prof.create_profile(db, "Merged lab days (fictional)", owner_id=uid)
        t = "2025-03-04T09:45:00"
        obs = lambda oid, code, name, v, unit, lo, hi, flag: {"resource": {   # noqa: E731
            "resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name}, "effectiveDateTime": t,
            "valueQuantity": {"value": v, "unit": unit}, "referenceRange": [{"low": {"value": lo}, "high": {"value": hi}, "text": f"{lo}-{hi}"}],
            **({"interpretation": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": flag}]}]} if flag else {})}}
        path = os.path.join(TMP, "portal.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [obs("hgb", "718-7", "Hemoglobin", 12.1, "g/dL", 13.5, 17.5, "L"),
                                                                                  obs("plt", "777-3", "Platelet Count", 255, "10*3/uL", 150, 400, None)]}, f)
        try:
            with dbm.transaction(db):
                records.store(db, pid, reg.run({"portal.json": path})["data"], "upload", fmt="fhir")
        finally:
            db.close()
        rows = [{"date": t[:10], "time": "10:30", "test": "Potassium", "value": "5.4", "unit": "mmol/L", "range": "3.5-5.1"},
                {"date": t[:10], "time": "10:30", "test": "Sodium", "value": "139", "unit": "mmol/L", "range": "135-145"}]
        r = self.robin.post(f"/api/profiles/{pid}/manual", json={"rows": rows, "save": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        before = whole(self.robin, pid)
        days = {e["imp"]: e for e in before["events"] if e["k"] == "lab"}
        self.assertEqual(len(days), 2)
        portal, typed = (days[i] for i in sorted(days))
        lists = {e["id"]: before["details"][str(e["id"])]["ids"] for e in days.values()}
        r = self.robin.post(f"/api/profiles/{pid}/edits", json={"event": portal["id"], "action": "merge", "other": typed["id"]}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        d = whole(self.robin, pid)
        merged = [e for e in d["events"] if e["k"] == "lab"]
        self.assertEqual([e["id"] for e in merged], [portal["id"]], "one lab day")
        self.assertEqual(d["details"][str(portal["id"])]["ids"], lists[portal["id"]] + lists[typed["id"]], "both days' lab events")
        self.assertEqual((merged[0]["title"], merged[0]["sub"]), ("4 lab results", "Lab results, Potassium, Sodium"))
        self.assertEqual(crossmatch.lab_faults(d), [], "each result with its row, badge and drawer agreeing")
        self.robin.delete(f"/api/profiles/{pid}/edits/{r.json()['id']}", headers=H)
        after = whole(self.robin, pid)
        self.assertEqual(([e for e in after["events"] if e["k"] == "lab"], crossmatch.lab_faults(after)),
                         ([e for e in before["events"] if e["k"] == "lab"], []), "undone: both lab days as they were")

    def test_a_lab_event_merged_into_another_keeps_both_rows(self):   # #972
        """Merging a lab event (a report) into another, not a lab day: results typed in (their own lab event and lab
        day) merged by hand into a portal's lab event of that day, or of the day before. _merge filled in only what the
        first lacked, so the merged lab event kept the portal's rows alone: the typed results lost their row in the
        drawer (crossmatch.lab_faults: "no row"), and their lab day, listing the portal's lab event in its place, listed
        it twice. Now the lab event lists both's rows, each found by its own result (its import and day, "rowsFrom"),
        the typed lab day that listed nothing else is gone, the portal's lab day is titled for the four, and its badge
        counts what its drawer shows, never another lab day of that day (the event's "folded": util.js labDraws). Undone,
        both as they were."""
        from server import crossmatch, importers as reg
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        t = "2025-03-04T09:45:00"
        obs = lambda oid, code, name, v, unit, lo, hi, flag: {"resource": {   # noqa: E731
            "resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name}, "effectiveDateTime": t,
            "valueQuantity": {"value": v, "unit": unit}, "referenceRange": [{"low": {"value": lo}, "high": {"value": hi}, "text": f"{lo}-{hi}"}],
            **({"interpretation": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": flag}]}]} if flag else {})}}
        path = os.path.join(TMP, "portal-972.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [obs("hgb", "718-7", "Hemoglobin", 12.1, "g/dL", 13.5, 17.5, "L"),
                                                                                  obs("plt", "777-3", "Platelet Count", 255, "10*3/uL", 150, 400, None)]}, f)
        data = reg.run({"portal.json": path})["data"]
        try:
            pids = {}
            for day in (t[:10], "2025-03-05"):
                pids[day] = prof.create_profile(db, f"Merged lab events, typed {day} (fictional)", owner_id=uid)
                with dbm.transaction(db):
                    records.store(db, pids[day], data, "upload", fmt="fhir")
        finally:
            db.close()
        for day, pid in pids.items():
            with self.subTest(typed=day):
                typed = [{"date": day, "time": "10:30", "test": "Potassium", "value": "5.4", "unit": "mmol/L", "range": "3.5-5.1"},
                         {"date": day, "time": "10:30", "test": "Sodium", "value": "139", "unit": "mmol/L", "range": "135-145"}]
                later = [{"date": t[:10], "time": "16:00", "test": "Glucose", "value": "98", "unit": "mg/dL", "range": "70-99"}]
                for rows in (typed, later):   # each its own import: its own lab event and lab day
                    r = self.robin.post(f"/api/profiles/{pid}/manual", json={"rows": rows, "save": True}, headers=H)
                    self.assertEqual(r.status_code, 200, r.text)
                before = whole(self.robin, pid)
                self.assertEqual(crossmatch.lab_faults(before), [])
                items = {}   # import -> its lab events (a typed result is one each)
                for e in before["events"]:
                    if e["k"] == "labitem":
                        items.setdefault(e["imp"], []).append(e)
                (portal,), mine, (other,) = (items[i] for i in sorted(items))
                self.assertEqual(len(mine), 2)
                made = []
                for n, x in enumerate(mine):   # Potassium's, then Sodium's
                    r = self.robin.post(f"/api/profiles/{pid}/edits", json={"event": portal["id"], "action": "merge", "other": x["id"]}, headers=H)
                    self.assertEqual(r.status_code, 201, r.text)
                    made.append(r.json()["id"])
                    d = whole(self.robin, pid)
                    self.assertNotIn(x["id"], [e["id"] for e in d["events"]], "one lab event")
                    held = d["details"][str(portal["id"])]
                    self.assertEqual([row[0] for row in held["rows"]], ["Hemoglobin", "Platelet Count", "Potassium", "Sodium"][:3 + n], "both's rows")
                    self.assertTrue(all(held["series"]), f"each row its result's: {held['series']}")
                    self.assertEqual(crossmatch.lab_faults(d), [], "each result with its row, badge and drawer agreeing")
                    labdays = {e["imp"]: e for e in d["events"] if e["k"] == "lab"}
                    self.assertEqual(labdays[portal["imp"]]["title"], f"{3 + n} lab results")
                    self.assertEqual(d["details"][str(labdays[other["imp"]]["id"])]["ids"], [other["id"]], "the other lab day as it was")
                self.assertEqual(sorted(labdays), sorted([portal["imp"], other["imp"]]), "the typed lab day, listing nothing else, gone")
                db = dbm.connect()   # Export as FHIR: each result once, in the lab event that holds its row
                try:
                    blob = b"".join(fhir_export.stream(fhir_export.plan(db, pid, {"labs"}), "robin", zone="America/New_York"))
                finally:
                    db.close()
                with zipfile.ZipFile(io.BytesIO(blob)) as z:
                    sent = [x["resource"] for x in json.loads(z.read("bundle.json"))["entry"]]
                obs = sorted(o["code"].get("text") or o["code"]["coding"][0].get("display") for o in sent if o["resourceType"] == "Observation")
                self.assertEqual(len(obs), 5, obs)
                report = next(r for r in sent if r["resourceType"] == "DiagnosticReport" and len(r.get("result") or []) == 4)
                self.assertEqual(len({x["reference"] for x in report["result"]}), 4)
                for i in made:
                    self.robin.delete(f"/api/profiles/{pid}/edits/{i}", headers=H)
                after = whole(self.robin, pid)
                self.assertEqual((sorted(e["id"] for e in after["events"]), crossmatch.lab_faults(after)),
                                 (sorted(e["id"] for e in before["events"]), []), "undone: as they were")
                self.assertEqual([e for e in after["events"] if e["k"] in ("lab", "labitem")], [e for e in before["events"] if e["k"] in ("lab", "labitem")])

    def test_a_merged_visit_takes_the_others_line_where_it_has_none(self):
        """The clinician and clinic under a visit's title (what a share link and the Timeline show) come from the visit
        merged in where the first has none; its own is kept, and another kind of record's is never taken."""
        def line(first, second):
            a, b = {"id": 1, "t": "2026-05-20T10:00:00", **first}, {"id": 2, "t": "2026-05-20T10:05:00", **second}
            edits._merge(a, b, {})
            return a.get("sub")
        lin = {"k": "visit", "title": "Visit", "sub": "Dr. Lin (fictional) · Clinic B"}
        self.assertEqual(line({"k": "visit", "title": "Visit", "sub": ""}, lin), "Dr. Lin (fictional) · Clinic B")
        self.assertEqual(line({"k": "visit", "title": "Visit"}, lin), "Dr. Lin (fictional) · Clinic B")
        self.assertEqual(line({"k": "visit", "title": "Visit", "sub": "Clinic A"}, lin), "Clinic A")
        self.assertEqual(line({"k": "visit", "title": "Visit", "sub": ""}, {**lin, "k": "document"}), "")

    def test_only_kinds_that_can_be_one_are_merged(self):   # #1023
        """Merge with… listed every event within a week: a lab event merged into a lab day or a visit left its results
        with no row, a lab day merged into a lab event left its lab events listed by no lab day, and a lab day's badge
        counted what its drawer didn't show. Now a lab day merges only with a lab day and a lab event only with a lab
        event (edits.mergeable, which the drawer offers alone); any other pair is refused, saying so. Every merge of
        every two events here within a week: one allowed leaves crossmatch.lab_faults clean, nothing lost, undone as
        it was; and one of those kinds made before is not applied."""
        from server import crossmatch, importers as reg
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = prof.create_profile(db, "Merges of kinds (fictional)", owner_id=uid)
        t = "2025-03-04T09:45:00"
        obs = lambda oid, code, name, v, unit, lo, hi: {"resource": {   # noqa: E731
            "resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name}, "effectiveDateTime": t,
            "valueQuantity": {"value": v, "unit": unit}, "referenceRange": [{"low": {"value": lo}, "high": {"value": hi}, "text": f"{lo}-{hi}"}]}}
        visit = lambda eid, day: {"resource": {"resourceType": "Encounter", "id": eid, "status": "finished",   # noqa: E731
                                               "class": {"code": "AMB"}, "period": {"start": f"{day}T10:00:00"}}}
        path = os.path.join(TMP, "portal-1023.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [
                obs("hgb", "718-7", "Hemoglobin", 12.1, "g/dL", 13.5, 17.5), obs("plt", "777-3", "Platelet Count", 255, "10*3/uL", 150, 400),
                visit("v1", "2025-03-02"), visit("v2", "2025-03-03")]}, f)
        try:
            with dbm.transaction(db):
                records.store(db, pid, reg.run({"portal.json": path})["data"], "upload", fmt="fhir")
        finally:
            db.close()
        typed = [{"date": "2025-03-06", "time": "10:30", "test": "Potassium", "value": "5.4", "unit": "mmol/L", "range": "3.5-5.1"},
                 {"date": "2025-03-06", "time": "10:30", "test": "Sodium", "value": "139", "unit": "mmol/L", "range": "135-145"}]
        r = self.robin.post(f"/api/profiles/{pid}/manual", json={"rows": typed, "save": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        results = lambda d: sorted((s["name"], p[0]) for s in d["labs"] for p in s["pts"])   # noqa: E731
        before = whole(self.robin, pid)
        evs = sorted(before["events"], key=lambda e: (e["t"], e["k"], e["id"]))
        self.assertEqual(sorted(e["k"] for e in evs), ["lab", "lab", "labitem", "labitem", "labitem", "visit", "visit"])
        self.assertEqual(crossmatch.lab_faults(before), [])
        made = {}
        for a in evs:
            for b in evs:
                if a is b:
                    continue
                with self.subTest(into=(a["k"], a["title"]), merged=(b["k"], b["title"])):
                    r = self.robin.post(f"/api/profiles/{pid}/edits", json={"event": a["id"], "action": "merge", "other": b["id"]}, headers=H)
                    can = a["k"] == b["k"] or "lab" not in a["k"] and "lab" not in b["k"]
                    made[(a["k"], b["k"])] = r.status_code
                    if not can:
                        if r.status_code == 201:   # made after all: what it did said, then undone so the next starts as before
                            print("\n  merged", (a["k"], a["title"]), "<-", (b["k"], b["title"]), crossmatch.lab_faults(whole(self.robin, pid))[:2])
                            self.robin.delete(f"/api/profiles/{pid}/edits/{r.json()['id']}", headers=H)
                        self.assertEqual((r.status_code, r.json().get("detail")), (400, "A lab draw can be merged only with another lab draw, "
                                                                                    "and a lab result only with another lab result."))
                        continue
                    self.assertEqual(r.status_code, 201, r.text)
                    d = whole(self.robin, pid)
                    self.assertNotIn(b["id"], [e["id"] for e in d["events"]], "merged in")
                    self.assertEqual((crossmatch.lab_faults(d), results(d)), ([], results(before)), "each result with its row, nothing lost")
                    self.robin.delete(f"/api/profiles/{pid}/edits/{r.json()['id']}", headers=H)
                    after = whole(self.robin, pid)
                    self.assertEqual(([(e["id"], e["k"], e["title"]) for e in after["events"]], crossmatch.lab_faults(after)),
                                     ([(e["id"], e["k"], e["title"]) for e in before["events"]], []), "undone: as it was")
        self.assertEqual(sorted(k for k, s in made.items() if s == 201), [("lab", "lab"), ("labitem", "labitem"), ("visit", "visit")])
        item, day = next(e for e in evs if e["k"] == "labitem"), next(e for e in evs if e["k"] == "lab" and e["t"][:10] == "2025-03-06")
        db = dbm.connect()   # one made before: a lab event merged into a lab day
        try:
            with dbm.transaction(db):
                edits._insert(db, pid, uid, "merge", edits.key_of(edits._event(db, pid, day["id"])), {"was": edits._was(day)},
                              edits.key_of(edits._event(db, pid, item["id"])))
                edits._bump(db, pid)
        finally:
            db.close()
        d = whole(self.robin, pid)
        self.assertEqual(([(e["id"], e["k"]) for e in d["events"]], crossmatch.lab_faults(d)), ([(e["id"], e["k"]) for e in before["events"]], []),
                         "not applied")
        self.assertEqual([(x["action"], x["found"]) for x in d["edits"]], [("merge", False)], "listed, to undo")

    def test_hiding_one_lab_event_hides_only_it(self):   # #937
        """A lab event's key is its day's ("fhir:labitem:2025-03-04"), and a lab day's too, the same in every import of
        that day. A portal's export uploaded (Hemoglobin, Platelets), then downloaded again with an ALT added: the ALT
        has its row in a lab event of the second import's own (#878), under the same key. Hiding the ALT's lab event
        hid both, so the day's lab day showed no rows at all. Now it hides the ALT's alone; the upload's keeps its
        rows. And with a hospital's file of that day too, hiding the hospital's lab day leaves the portal's. Undoing
        each brings back what was there (crossmatch.lab_faults: none). An edit made again of the same lab event
        replaces its own, never the other one's; a lab event that holds nothing it held is no longer found."""
        from server import crossmatch, uploads
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = prof.create_profile(db, "One lab event hidden (fictional)", owner_id=uid)
        db.close()
        t = "2025-03-04T09:45:00"

        def obs(oid, code, name, v, unit, lo, hi, flag=None):
            return {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                    "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name}, "effectiveDateTime": t,
                    "valueQuantity": {"value": v, "unit": unit}, "referenceRange": [{"low": {"value": lo}, "high": {"value": hi}, "text": f"{lo}-{hi}"}],
                    **({"interpretation": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": flag}]}]} if flag else {})}

        def upload(name, resources):
            body = json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in resources]}).encode()
            db = dbm.connect()
            try:
                up = uploads.create(db, pid, uid)
                uploads.add_file(db, pid, up, name, __import__("io").BytesIO(body))
                uploads.finish(db, pid, up)
            finally:
                db.close()
            r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
            self.assertEqual(r.status_code, 202, r.text)
            jid, end = r.json()["id"], time.time() + 30
            while time.time() < end:
                j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
                if j["state"] == "preview":
                    self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={"keep": []}, headers=H).status_code, 202)
                elif j["state"] in ("done", "failed"):
                    self.assertEqual(j["state"], "done", j)
                    return j
                time.sleep(0.05)
            self.fail("the upload never finished")

        def rows(d):   # each lab day's rows, by its import
            out = {}
            for e in d["events"]:
                if e["k"] == "lab":
                    out[e["imp"]] = sorted(r[0] for i in d["details"][str(e["id"])]["ids"]
                                           for r in d["details"][str(i)]["rows"])
            return out

        def edit(**body):
            r = self.robin.post(f"/api/profiles/{pid}/edits", json=body, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
            return r.json()["id"]

        portal = [obs("hgb", "718-7", "Hemoglobin", 12.1, "g/dL", 13.5, 17.5, "L"), obs("plt", "777-3", "Platelet Count", 255, "10*3/uL", 150, 400)]
        upload("portal-export.json", portal)
        upload("portal-export-2.json", portal + [obs("alt", "1742-6", "ALT", 60, "U/L", 7, 56, "H")])
        before = whole(self.robin, pid)
        items = [e for e in before["events"] if e["k"] == "labitem"]
        self.assertEqual(len({edits.key_of(e) for e in items}), 1, "the day's lab events share its key")
        alt = next(e["id"] for e in items if [r[0] for r in before["details"][str(e["id"])]["rows"]] == ["ALT"])
        self.assertEqual(sorted(sum(rows(before).values(), [])), ["ALT", "Hemoglobin", "Platelet Count"])
        self.assertEqual(crossmatch.lab_faults(before), [])

        hide = edit(event=alt, action="hide")
        d = whole(self.robin, pid)
        self.assertEqual(sorted(sum(rows(d).values(), [])), ["Hemoglobin", "Platelet Count"], "the ALT's alone is hidden")
        self.assertEqual([x["ids"] for x in d["edits"]], [[alt]])
        self.assertEqual(crossmatch.lab_faults(d), [], "its lab day, listing nothing else, hidden with it (#950)")
        again = edit(event=alt, action="hide")   # the same lab event hidden again: its own edit replaced
        self.assertEqual([x["id"] for x in whole(self.robin, pid)["edits"]], [again])
        self.robin.delete(f"/api/profiles/{pid}/edits/{again}", headers=H)
        d = whole(self.robin, pid)
        self.assertEqual((rows(d), crossmatch.lab_faults(d)), (rows(before), []), "shown again: as it was")

        # a hospital's file of the same day: its own lab day, under the same key as the portal's
        upload("hospital.json", [obs("h-na", "2951-2", "Sodium", 139, "mmol/L", 135, 145), obs("h-k", "2823-3", "Potassium", 5.4, "mmol/L", 3.5, 5.1, "H")])
        both = whole(self.robin, pid)
        days = [e for e in both["events"] if e["k"] == "lab"]
        self.assertEqual(len({edits.key_of(e) for e in days}), 1, "the day's lab days share its key")
        hospital = next(e for e in days if "Sodium" in rows(both)[e["imp"]])
        edit(event=alt, action="hide")
        hide = edit(event=hospital["id"], action="hide")
        d = whole(self.robin, pid)
        self.assertEqual(sorted(sum(rows(d).values(), [])), ["Hemoglobin", "Platelet Count"],
                         "the hospital's lab day hidden, the portal's shown, the ALT's lab event hidden still")
        self.assertEqual(crossmatch.lab_faults(d), [], "the hospital's results on no lab day (#950)")
        self.robin.delete(f"/api/profiles/{pid}/edits/{hide}", headers=H)
        d = whole(self.robin, pid)
        self.assertEqual(sorted(sum(rows(d).values(), [])), ["Hemoglobin", "Platelet Count", "Potassium", "Sodium"])
        for x in d["edits"]:
            self.robin.delete(f"/api/profiles/{pid}/edits/{x['id']}", headers=H)
        d = whole(self.robin, pid)
        self.assertEqual((rows(d), crossmatch.lab_faults(d)), (rows(both), []))

    def test_a_hidden_lab_events_results_stay_in_labs_on_no_lab_day(self):   # #950
        """Hiding a lab event (a report) by hand left it out of its lab day's drawer, but its results stayed in Labs (as
        they still do: Hide says so) and were still counted on its lab day's badge, its import's results that day being
        the lab day's (util.js labDraws): 4 against the drawer's 2. Now a result whose every row is in a lab event hidden
        is marked ("unlisted", by the drawer's own match of a row to its result) and counted on no lab day; a lab day all
        of whose lab events are hidden is hidden too, and hiding a lab day hides the lab events it lists. Each time the
        badge counts what the drawer shows (crossmatch.lab_faults: none), every result still in Labs; undone, as it was."""
        from server import crossmatch, uploads
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = prof.create_profile(db, "A hidden report (fictional)", owner_id=uid)
        db.close()
        t = "2025-06-03T08:15:00"

        def obs(oid, code, name, v, unit, lo, hi):
            return {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                    "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name}, "effectiveDateTime": t,
                    "valueQuantity": {"value": v, "unit": unit}, "referenceRange": [{"low": {"value": lo}, "high": {"value": hi}}]}

        def report(rid, name, *ids):
            return {"resourceType": "DiagnosticReport", "id": rid, "status": "final", "code": {"text": name}, "effectiveDateTime": t,
                    "result": [{"reference": f"Observation/{i}"} for i in ids]}

        def upload(name, resources):
            body = json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in resources]}).encode()
            db = dbm.connect()
            try:
                up = uploads.create(db, pid, uid)
                uploads.add_file(db, pid, up, name, __import__("io").BytesIO(body))
                uploads.finish(db, pid, up)
            finally:
                db.close()
            jid = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H).json()["id"]
            end = time.time() + 30
            while time.time() < end:
                j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
                if j["state"] == "preview":
                    self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={"keep": []}, headers=H)
                elif j["state"] in ("done", "failed"):
                    self.assertEqual(j["state"], "done", j)
                    return
                time.sleep(0.05)
            self.fail("the upload never finished")

        def edit(**body):
            r = self.robin.post(f"/api/profiles/{pid}/edits", json=body, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
            return r.json()["id"]

        def seen(d):   # (each lab day's rows, what's wrong with them, the results on no lab day, every result in Labs)
            days = {}
            for e in d["events"]:
                if e["k"] == "lab":
                    days[e["imp"]] = sorted(r[0] for i in d["details"][str(e["id"])]["ids"] for r in d["details"][str(i)]["rows"])
            off = sorted(s["name"] for s in d["labs"] for n in (s.get("unlisted") or {}))
            return days, crossmatch.lab_faults(d), off, sorted(s["name"] for s in d["labs"] if s["pts"])
        upload("portal.json", [obs("hgb", "718-7", "Hemoglobin", 12.1, "g/dL", 13.5, 17.5), obs("plt", "777-3", "Platelet Count", 255, "10*3/uL", 150, 400),
                               obs("alt", "1742-6", "ALT", 60, "U/L", 7, 56), obs("ast", "1920-8", "AST", 30, "U/L", 8, 33),
                               report("cbc", "CBC", "hgb", "plt"), report("lft", "Liver panel", "alt", "ast")])
        upload("hospital.json", [obs("h-na", "2951-2", "Sodium", 139, "mmol/L", 135, 145), report("bmp", "BMP", "h-na")])
        before = whole(self.robin, pid)
        labs = ["ALT", "AST", "Hemoglobin", "Platelet Count", "Sodium, Blood"]
        portal, hospital = sorted({e["imp"] for e in before["events"] if e["k"] == "lab"})
        self.assertEqual(seen(before), ({portal: ["ALT", "AST", "Hemoglobin", "Platelet Count"], hospital: ["Sodium"]}, [], [], labs))
        lft = next(e["id"] for e in before["events"] if e["k"] == "labitem" and [r[0] for r in before["details"][str(e["id"])]["rows"]] == ["ALT", "AST"])
        bmp = next(e["id"] for e in before["events"] if e["k"] == "labitem" and e["imp"] == hospital)
        day = lambda imp: next(e["id"] for e in before["events"] if e["k"] == "lab" and e["imp"] == imp)   # noqa: E731

        one = edit(event=lft, action="hide")   # one of the portal's two reports
        self.assertEqual(seen(whole(self.robin, pid)), ({portal: ["Hemoglobin", "Platelet Count"], hospital: ["Sodium"]}, [], ["ALT", "AST"], labs),
                         "its results on no lab day, still in Labs")
        edit(event=bmp, action="hide")   # the hospital's only report: its lab day goes with it
        d = whole(self.robin, pid)
        self.assertEqual(seen(d), ({portal: ["Hemoglobin", "Platelet Count"]}, [], ["ALT", "AST", "Sodium, Blood"], labs))
        for x in d["edits"]:
            self.robin.delete(f"/api/profiles/{pid}/edits/{x['id']}", headers=H)
        edit(event=day(portal), action="hide")   # a lab day: its reports with it
        d = whole(self.robin, pid)
        self.assertEqual(seen(d), ({hospital: ["Sodium"]}, [], ["ALT", "AST", "Hemoglobin", "Platelet Count"], labs))
        self.assertFalse([e for e in d["events"] if e["k"] == "labitem" and e["imp"] == portal], "its lab events hidden with it")
        for x in whole(self.robin, pid)["edits"]:
            self.robin.delete(f"/api/profiles/{pid}/edits/{x['id']}", headers=H)
        self.assertEqual(seen(whole(self.robin, pid)), seen(before), "undone, as it was")
        self.assertTrue(one)

    def test_replies_carry_the_records(self):
        """#271: an edit, and its undo, answer with the records as the page loads them, so it draws them in place"""
        d = self.data()
        r = self.robin.post(f"/api/profiles/{self.pid}/edits", json={"event": self.ev("Outpatient visit", d)["id"], "action": "rename", "title": "First visit"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        page = self.robin.get(f"/api/profiles/{self.pid}/data")
        got = r.json()
        self.assertEqual(got["records"], page.json())
        self.assertEqual(r.headers["X-Records-Rev"], page.headers["X-Records-Rev"])
        self.assertIn("First visit", [e["title"] for e in got["records"]["events"]])
        r = self.robin.delete(f"/api/profiles/{self.pid}/edits/{got['id']}", headers=H)
        self.assertEqual((r.json()["ok"], r.json()["n"]), (True, 1))
        self.assertEqual(r.json()["records"], self.robin.get(f"/api/profiles/{self.pid}/data").json())
        self.assertIn("Outpatient visit", [e["title"] for e in r.json()["records"]["events"]])

    def test_edits_follow_a_retitled_build_event(self):
        """A rebuild that names an event differently (same kind, same minute) keeps its edits on it; where that minute
        holds two events of the kind (the two lab results), nothing moves, since it can't tell which is which."""
        d = self.data()
        self.edit("hide", self.ev("Outpatient visit", d)["id"])
        self.edit("hide", self.ev("Ferritin", d)["id"])
        self.edit("merge", self.ev("Follow-up visit", d)["id"], other=self.ev("Follow-up note", d)["id"])
        renamed = {"Outpatient visit": "Office visit", "Ferritin": "Ferritin, serum", "CBC": "CBC with differential",
                   "Follow-up note": "Follow-up visit note"}
        try:
            write_build({**BUILT, "events": [{**e, "title": renamed.get(e["title"], e["title"])} for e in BUILT["events"]]})
            db = dbm.connect()
            self.assertEqual(prof.sync_build(db, self.pid), {})
            db.close()
            d = self.data()
            titles = [e["title"] for e in d["events"]]
            self.assertNotIn("Office visit", titles)                       # the hide followed the new title
            self.assertNotIn("Follow-up visit note", titles)               # and so did the merge's second event
            self.assertIn("Ferritin, serum", titles)                       # two lab results at 08:00: left alone
            self.assertEqual(sorted(x["found"] for x in d["edits"]), [False, True, True])
        finally:
            write_build()
            db = dbm.connect()
            prof.sync_build(db, self.pid)
            db.close()

    def test_bad_edits_are_refused(self):
        d = self.data()
        visit = self.ev("Outpatient visit", d)["id"]
        self.edit("not_stay", visit, status=400)
        self.edit("rename", visit, title="   ", status=400)
        self.edit("date", visit, t="next tuesday", status=400)
        self.edit("merge", visit, other=visit, status=400)
        self.edit("hide", 999999, status=400)
        self.edit("explode", visit, status=422)

    def test_keyed_import_undone_and_redone(self):
        upload = {"events": [{"id": "a", "t": "2025-07-01T10:00:00", "k": "visit", "title": "Telehealth visit", "key": "fhir:Encounter/fict-1"},
                             {"id": "b", "t": "2025-07-02T10:00:00", "k": "visit", "title": "Video call", "key": "fhir:Encounter/fict-2"}],
                  "details": {}, "labs": [], "costs": []}

        def store():
            db = dbm.connect()
            with dbm.transaction(db):
                iid = records.store(db, self.pid, json.loads(json.dumps(upload)), "upload", fmt="fhir")
            db.close()
            return iid

        iid = store()
        d = self.data()
        self.edit("rename", self.ev("Telehealth visit", d)["id"], title="Phone visit")
        self.edit("hide", self.ev("Video call", d)["id"])
        d = self.data()
        self.assertTrue(by_title(d, "Phone visit") and not by_title(d, "Video call"))

        db = dbm.connect()
        with dbm.transaction(db):
            records.drop(db, self.pid, [iid])   # the import undone
        db.close()
        listed = self.robin.get(f"/api/profiles/{self.pid}/edits").json()["edits"]
        self.assertEqual(len(listed), 2, "the edits stay when their import goes")
        self.assertEqual([(x["found"], x["ids"]) for x in listed], [(False, []), (False, [])])
        self.assertEqual({x["was"]["title"] for x in listed}, {"Telehealth visit", "Video call"})

        iid = store()   # ...and redone: new ids, same source keys
        d = self.data()
        self.assertTrue(by_title(d, "Phone visit") and not by_title(d, "Video call") and not by_title(d, "Telehealth visit"))
        self.assertTrue(all(x["found"] for x in d["edits"]))
        db = dbm.connect()
        with dbm.transaction(db):
            records.drop(db, self.pid, [iid])
        db.close()

    def test_a_date_fix_with_mixed_offsets_keeps_the_records_loading(self):   # #1190
        """A stay whose start has a UTC offset and whose end has none (FHIR's still admitted: the day's 23:59), or a
        date-only end: Fix date saves and moves the end as far after the start as before, and the records still load.
        An edit that fails on what it finds is listed as not applied, never a 500 for the whole profile."""
        upload = {"events": [{"id": "a", "t": "2025-03-02T10:15:00-06:00", "end": "2025-03-02T23:59:00", "k": "stay",
                              "title": "Hospital stay · Northfield (fictional)", "key": "fhir:Encounter/fict-stay-1"},
                             {"id": "b", "t": "2025-04-02T09:00:00-05:00", "end": "2025-04-03", "k": "visit",
                              "title": "Office visit (fictional)", "key": "fhir:Encounter/fict-amb-1"}],
                  "details": {}, "labs": [], "costs": []}
        db = dbm.connect()
        with dbm.transaction(db):
            iid = records.store(db, self.pid, upload, "upload", fmt="fhir")
        db.close()
        try:
            d = self.data()
            stay, visit = self.ev("Hospital stay · Northfield (fictional)", d), self.ev("Office visit (fictional)", d)
            self.edit("date", stay["id"], t="2025-03-01T10:15", c=self.lee)
            self.edit("date", visit["id"], t="2025-04-01")
            r = self.robin.get(f"/api/profiles/{self.pid}/data")
            self.assertEqual(r.status_code, 200, r.text[:300])
            self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/edits").status_code, 200)
            d = self.data()
            stay, visit = self.ev("Hospital stay · Northfield (fictional)", d), self.ev("Office visit (fictional)", d)
            self.assertEqual((stay["t"], stay["end"]), ("2025-03-01T10:15:00", "2025-03-01T23:59:00"))
            self.assertEqual((visit["t"], visit["end"]), ("2025-04-01T00:00:00", "2025-04-01T15:00:00"))
            self.assertTrue(all(x["found"] for x in d["edits"]))

            from unittest import mock
            real = edits._moved

            def broken(e, t):
                if e.get("k") == "stay":
                    raise TypeError("as an edit stored by an older version could")
                return real(e, t)
            with mock.patch.object(edits, "_moved", broken):
                db = dbm.connect()
                records._bump(db, self.pid)
                db.close()
                r = self.robin.get(f"/api/profiles/{self.pid}/data")
                self.assertEqual(r.status_code, 200, r.text[:300])
                listed = {x["was"]["title"]: x["found"] for x in r.json()["edits"]}
                self.assertEqual(listed, {"Hospital stay · Northfield (fictional)": False, "Office visit (fictional)": True})
        finally:
            db = dbm.connect()
            with dbm.transaction(db):
                records.drop(db, self.pid, [iid])
            db.close()

    def test_missing_target_is_reported(self):
        db = dbm.connect()
        with dbm.transaction(db):
            edits._insert(db, self.pid, None, "hide", edits.content_key("visit", "2020-01-01T10:00:00", "Long gone"),
                          {"was": {"k": "visit", "t": "2020-01-01T10:00:00", "title": "Long gone"}})
            records._bump(db, self.pid)
        db.close()
        d = self.data()
        self.assertEqual(len(d["events"]), len(BUILT["events"]))
        [x] = d["edits"]
        self.assertEqual((x["found"], x["ids"], x["was"]["title"]), (False, [], "Long gone"))

    def test_roles_csrf_and_activity(self):
        d = self.data(self.kim)   # a viewer sees the records, and what was edited in them
        visit = self.ev("Outpatient visit", d)["id"]
        self.edit("hide", visit, c=self.kim, status=403)
        self.assertEqual(self.kim.get(f"/api/profiles/{self.pid}/edits").status_code, 403)
        r = self.robin.post(f"/api/profiles/{self.pid}/edits", json={"event": visit, "action": "hide"})   # no X-Sanguity
        self.assertEqual(r.status_code, 403)
        eid = self.edit("rename", visit, c=self.lee, title="Renamed by an editor")["id"]   # editors may
        self.assertEqual([x["by"] for x in self.data(self.kim)["edits"]], ["lee"])
        self.assertEqual(self.kim.delete(f"/api/profiles/{self.pid}/edits/{eid}", headers=H).status_code, 403)
        self.assertEqual(self.robin.delete(f"/api/profiles/{self.pid}/edits/{eid}", headers=H).status_code, 200)
        self.assertEqual(self.robin.delete(f"/api/profiles/{self.pid}/edits/{eid}", headers=H).status_code, 404)
        self.assertTrue(by_title(self.data(), "Outpatient visit"))
        log = self.robin.get(f"/api/profiles/{self.pid}/activity?action=edit").json()
        entries = log["entries"] if isinstance(log, dict) else log
        details = [e["detail"] for e in entries if e["action"] == "edit"][:2]
        self.assertEqual(details[0], {"action": "rename", "title": "Outpatient visit", "undone": True})
        self.assertEqual(details[1], {"action": "rename", "title": "Outpatient visit", "to": "Renamed by an editor"})

    def test_encrypted_at_rest(self):
        self.edit("rename", self.ev("Outpatient visit")["id"], title="Secret fictional title")
        db = dbm.connect()
        rows = db.execute("SELECT target, target_key, value FROM edits").fetchall()
        db.close()
        self.assertEqual(len(rows), 1)
        for col in ("target_key", "value"):
            self.assertTrue(rows[0][col].startswith(crypto.FIELD), col)
        raw = json.dumps([tuple(r) for r in rows])
        for plain in ("Secret fictional title", "Outpatient visit", edits.CONTENT):
            self.assertNotIn(plain, raw)
        self.assertRegex(rows[0]["target"], r"^[0-9a-f]{32}$")

    def _seed_result_day_profile(self):
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            kid = db.execute("SELECT id FROM users WHERE username='kim'").fetchone()[0]
            pid = prof.create_profile(db, "Lab person (fictional)", owner_id=uid)
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (kid, pid))
            imp = records.store(db, pid, {
                "events": [
                    {"id": 1, "t": "2028-03-04T08:30:00", "k": "lab", "title": "2 lab results", "sub": "CMP", "key": "lab:2028-03-04"},
                    {"id": 2, "t": "2028-03-04T08:30:00", "k": "labitem", "title": "CMP", "sub": "2 results", "key": "labitem:2028-03-04"},
                ],
                "details": {
                    "1": {"type": "labday", "ids": [2]},
                    "2": {"type": "result", "order": "CMP", "keys": ["obs:glu", "obs:hgb"],
                          "rows": [["Glucose", "95", "mg/dL", "70-99", ""], ["Hemoglobin", "14.2", "g/dL", "13.5-17.5", ""]]},
                },
                "labs": [
                    {"name": "Glucose", "unit": "mg/dL", "panel": "CMP", "key": "ser:glu", "n": 1,
                     "pts": [["2028-03-04T08:30:00", 95, 70, 99, "", "95", "lab"]]},
                    {"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "key": "ser:hgb", "n": 1,
                     "pts": [["2028-03-04T08:30:00", 14.2, 13.5, 17.5, "", "14.2", "lab"]]},
                ],
                "costs": [],
            }, "upload", "csv-labs")
        db.close()

        def drop():
            d = dbm.connect()
            with dbm.transaction(d):
                d.execute("DELETE FROM profiles WHERE id=?", (pid,))
            d.close()
        self.addCleanup(drop)
        return pid, imp

    def _assembled(self, pid):
        db = dbm.connect()
        try:
            return records.assemble(db, pid)
        finally:
            db.close()

    def test_result_day_single_splits_lab_day_and_undo_restores(self):
        pid, imp = self._seed_result_day_profile()
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Glucose", "unit": "mg/dL",
            "t": "2028-03-04T08:30:00", "value": "95", "day": "2026-03-04",
        }, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        eid = r.json()["id"]
        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        glu = next(s for s in data["labs"] if s["name"] == "Glucose")
        hgb = next(s for s in data["labs"] if s["name"] == "Hemoglobin")
        self.assertEqual(glu["pts"][0][0], "2026-03-04T08:30:00", "time of day kept")
        self.assertEqual(hgb["pts"][0][0], "2028-03-04T08:30:00", "other result stays")
        self.assertEqual(glu[edits.EDITED_DAY]["0"]["was"], "2028-03-04")
        self.assertEqual(glu[edits.EDITED_DAY]["0"]["id"], eid)
        self.assertEqual(len(data["edits"]), 1)
        self.assertTrue(data["edits"][0]["found"])
        self.assertEqual(data["edits"][0]["action"], "result_day")
        self.assertEqual(data["edits"][0]["value"]["day"], "2026-03-04")
        lab_days = sorted((e["t"][:10], e["title"]) for e in data["events"] if e["k"] == "lab")
        self.assertEqual(lab_days, [("2026-03-04", "1 lab result"), ("2028-03-04", "1 lab result")])

        # Activity log detail never leaks test name or value
        db = dbm.connect()
        row = db.execute("SELECT detail, item FROM activity WHERE profile_id=? AND action='edit' ORDER BY id DESC LIMIT 1",
                         (pid,)).fetchone()
        db.close()
        self.assertIsNone(row["item"])
        self.assertTrue(row["detail"].startswith(crypto.FIELD))
        self.assertEqual(json.loads(crypto.dec(row["detail"])), {"action": "result_day", "day": "2026-03-04", "n": 1})

        # Re-edit the already moved result preserves original was/key
        r2 = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={"edit": eid, "day": "2026-03-05"}, headers=H)
        self.assertEqual(r2.status_code, 201, r2.text)
        eid2 = r2.json()["id"]
        data2 = self._assembled(pid)
        glu2 = next(s for s in data2["labs"] if s["name"] == "Glucose")
        self.assertEqual(glu2["pts"][0][0], "2026-03-05T08:30:00")
        self.assertEqual(glu2[edits.EDITED_DAY]["0"]["was"], "2028-03-04")
        self.assertEqual(crossmatch.lab_faults(data2), [])

        # Undo restores original date and single lab day
        ru = self.robin.delete(f"/api/profiles/{pid}/edits/{eid2}", headers=H)
        self.assertEqual(ru.status_code, 200, ru.text)
        data3 = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data3), [])
        glu3 = next(s for s in data3["labs"] if s["name"] == "Glucose")
        self.assertEqual(glu3["pts"][0][0], "2028-03-04T08:30:00")
        self.assertNotIn(edits.EDITED_DAY, glu3)
        self.assertNotIn("edits", data3)
        self.assertEqual([(e["t"][:10], e["title"]) for e in data3["events"] if e["k"] == "lab"], [("2028-03-04", "2 lab results")])

    def test_result_day_batch_and_batch_undo(self):
        pid, imp = self._seed_result_day_profile()
        db = dbm.connect()
        data = records.assemble(db, pid)
        items = [(crossmatch.point_key(s, s["pts"][0]),
                  {"name": s["name"], "t": s["pts"][0][0], "value": crossmatch._shown(s["pts"][0]), "unit": s["unit"], "imp": imp})
                 for s in data["labs"]]
        with dbm.transaction(db):
            ids = edits.add_result_day_batch(db, pid, 1, items, "2026-03-04")
        db.close()
        self.assertEqual(len(ids), 2)
        after = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(after), [])
        self.assertEqual(sorted(s["pts"][0][0] for s in after["labs"]), ["2026-03-04T08:30:00", "2026-03-04T08:30:00"])
        self.assertEqual([(e["t"][:10], e["title"]) for e in after["events"] if e["k"] == "lab"], [("2026-03-04", "2 lab results")])
        self.assertEqual(after["edits"][0]["value"]["batch"], after["edits"][1]["value"]["batch"])

        ru = self.robin.delete(f"/api/profiles/{pid}/edits/{ids[0]}", headers=H)
        self.assertEqual(ru.status_code, 200, ru.text)
        self.assertEqual(ru.json()["n"], 2)
        restored = self._assembled(pid)
        self.assertEqual(sorted(s["pts"][0][0] for s in restored["labs"]), ["2028-03-04T08:30:00", "2028-03-04T08:30:00"])
        self.assertNotIn("edits", restored)

    def test_result_day_validation_and_roles(self):
        pid, imp = self._seed_result_day_profile()
        for bad_day in ("", "2026-02-30", "2026-3-4", "not-a-date"):
            r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
                "imp": imp, "test": "Glucose", "unit": "mg/dL",
                "t": "2028-03-04T08:30:00", "value": "95", "day": bad_day,
            }, headers=H)
            self.assertEqual(r.status_code, 400, (bad_day, r.text))
        r = self.kim.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Glucose", "unit": "mg/dL",
            "t": "2028-03-04T08:30:00", "value": "95", "day": "2026-03-04",
        }, headers=H)
        self.assertEqual(r.status_code, 403, r.text)

    def test_result_day_export_and_restore_round_trip(self):
        pid, imp = self._seed_result_day_profile()
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Glucose", "unit": "mg/dL",
            "t": "2028-03-04T08:30:00", "value": "95", "day": "2026-03-04",
        }, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        db = dbm.connect()
        p = export.plan(db, pid)
        raw_data = p["data"]
        self.assertEqual(len(raw_data["corrections"]["edits"]), 1)
        self.assertEqual(raw_data["corrections"]["edits"][0]["action"], "result_day")
        bad = json.loads(json.dumps(raw_data))
        bad["corrections"]["edits"][0]["value"]["day"] = "2026-02-30"
        with self.assertRaises(ValueError):
            export.check_parts(bad)
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid2 = prof.create_profile(db, "Restored (fictional)", owner_id=uid)
            records.store(db, pid2, raw_data, "upload", records.FORMAT)
            res = export.restore(db, pid2, raw_data, lambda _: None, [])
        self.assertEqual(res["corrections"], 1)
        restored = records.assemble(db, pid2)
        with dbm.transaction(db):
            db.execute("DELETE FROM profiles WHERE id=?", (pid2,))
        db.close()
        self.assertEqual(crossmatch.lab_faults(restored), [])
        glu = next(s for s in restored["labs"] if s["name"] == "Glucose")
        self.assertEqual(glu["pts"][0][0], "2026-03-04T08:30:00")
        self.assertEqual(glu[edits.EDITED_DAY]["0"]["was"], "2028-03-04")

    def test_result_day_duplicate_values_same_day_different_times(self):
        """Two identical-value draws on the same day at different times: moving one moves only its row."""
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Dup draws (fictional)", owner_id=uid)
            imp = records.store(db, pid, {
                "events": [
                    {"id": 1, "t": "2028-03-04T08:00:00", "k": "lab", "title": "2 lab results", "sub": "CMP", "key": "lab:dup"},
                    {"id": 2, "t": "2028-03-04T08:00:00", "k": "labitem", "title": "CMP 1", "sub": "1 result", "key": "li:dup1"},
                    {"id": 3, "t": "2028-03-04T09:00:00", "k": "labitem", "title": "CMP 2", "sub": "1 result", "key": "li:dup2"},
                ],
                "details": {
                    "1": {"type": "labday", "ids": [2, 3]},
                    "2": {"type": "result", "order": "CMP 1", "keys": ["obs:1"], "rows": [["Glucose", "95", "mg/dL", "70-99", ""]]},
                    "3": {"type": "result", "order": "CMP 2", "keys": ["obs:2"], "rows": [["Glucose", "95", "mg/dL", "70-99", ""]]},
                },
                "labs": [
                    {"name": "Glucose", "unit": "mg/dL", "panel": "CMP", "key": "ser:glu", "n": 2,
                     "pts": [["2028-03-04T08:00:00", 95, 70, 99, "", "95", "lab"],
                             ["2028-03-04T09:00:00", 95, 70, 99, "", "95", "lab"]]},
                ],
                "costs": [],
            }, "upload", "csv-labs")
        db.close()
        self.addCleanup(lambda: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id=?", (pid,)), d.close()))
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Glucose", "unit": "mg/dL",
            "t": "2028-03-04T08:00:00", "value": "95", "day": "2026-03-04",
        }, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        glu = next(s for s in data["labs"] if s["name"] == "Glucose")
        self.assertEqual([p[0] for p in glu["pts"]], ["2026-03-04T08:00:00", "2028-03-04T09:00:00"])
        lab_days = sorted((e["t"][:10], e["title"]) for e in data["events"] if e["k"] == "lab")
        self.assertEqual(lab_days, [("2026-03-04", "1 lab result"), ("2028-03-04", "1 lab result")])
        # Verify synthetic split labitem/labday are excluded from similar()
        synth_ids = [e["id"] for e in data["events"] if e.get("synthetic")]
        for sid in synth_ids:
            self.assertEqual(self.robin.get(f"/api/profiles/{pid}/edits/similar?event={sid}").status_code, 404)

    def test_result_day_txt_and_same_results_remap(self):
        """Text result moves with t0 editedDay mark; same_results dropping an earlier point remaps editedDay indices."""
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Txt & remap (fictional)", owner_id=uid)
            imp1 = records.store(db, pid, {
                "events": [
                    {"id": 1, "t": "2026-01-10T08:00:00", "k": "lab", "title": "1 lab result", "sub": "Panel", "key": "l:1"},
                    {"id": 2, "t": "2026-01-10T08:00:00", "k": "labitem", "title": "Panel", "sub": "1 result", "key": "li:1"},
                ],
                "details": {
                    "1": {"type": "labday", "ids": [2]},
                    "2": {"type": "result", "order": "Panel", "keys": ["o:1"], "rows": [["Glucose", "90", "mg/dL", "70-99", ""]]},
                },
                "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "Panel", "key": "s:g1", "n": 1,
                          "pts": [["2026-01-10T08:00:00", 90, 70, 99, "", "90", "lab"]]}],
                "costs": [],
            }, "upload", "csv-labs")
            imp2 = records.store(db, pid, {
                "events": [
                    {"id": 1, "t": "2026-01-10T08:00:00", "k": "lab", "title": "1 lab result", "sub": "Panel", "key": "l:2"},
                    {"id": 2, "t": "2026-01-10T08:00:00", "k": "labitem", "title": "Panel", "sub": "1 result", "key": "li:2"},
                    {"id": 3, "t": "2028-03-04T08:30:00", "k": "lab", "title": "2 lab results", "sub": "Panel", "key": "l:3"},
                    {"id": 4, "t": "2028-03-04T08:30:00", "k": "labitem", "title": "Panel", "sub": "2 results", "key": "li:3"},
                ],
                "details": {
                    "1": {"type": "labday", "ids": [2]},
                    "2": {"type": "result", "order": "Panel", "keys": ["o:2"], "rows": [["Glucose", "90", "mg/dL", "70-99", ""]]},
                    "3": {"type": "labday", "ids": [4]},
                    "4": {"type": "result", "order": "Panel", "keys": ["o:3", "o:4"],
                          "rows": [["Glucose", "105", "mg/dL", "70-99", ""], ["Culture", "Negative", "", "", ""]]},
                },
                "labs": [
                    {"name": "Glucose", "unit": "mg/dL", "panel": "Panel", "key": "s:g2", "n": 2,
                     "pts": [["2026-01-10T08:00:00", 90, 70, 99, "", "90", "lab"],
                             ["2028-03-04T08:30:00", 105, 70, 99, "", "105", "lab"]]},
                    {"name": "Culture", "unit": "", "panel": "Panel", "key": "s:c", "n": 0, "pts": [],
                     "txt": [["2028-03-04T08:30:00", "Negative"]]},
                ],
                "costs": [],
            }, "upload", "fhir")
            # Link imp1 and imp2's 2026-01-10 Glucose 90 as same result so crossmatch drops index 0 from imp2's series
            ka = crossmatch.point_key({"name": "Glucose", "unit": "mg/dL", "key": "s:g1"}, ["2026-01-10T08:00:00", 90, 70, 99, "", "90"])
            kb = crossmatch.point_key({"name": "Glucose", "unit": "mg/dL", "key": "s:g2"}, ["2026-01-10T08:00:00", 90, 70, 99, "", "90"])
            crossmatch.decide(db, pid, uid, ka, kb, True, [])
        db.close()
        self.addCleanup(lambda: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id=?", (pid,)), d.close()))

        # Move numeric Glucose 105 and txt Culture Negative from 2028-03-04 to 2026-03-04
        r1 = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp2, "test": "Glucose", "unit": "mg/dL", "t": "2028-03-04T08:30:00", "value": "105", "day": "2026-03-04",
        }, headers=H)
        self.assertEqual(r1.status_code, 201, r1.text)
        r2 = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp2, "test": "Culture", "unit": "", "t": "2028-03-04T08:30:00", "value": "Negative", "day": "2026-03-04",
        }, headers=H)
        self.assertEqual(r2.status_code, 201, r2.text)

        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        g2 = next(s for s in data["labs"] if s["name"] == "Glucose" and s["imp"] == imp2)
        self.assertEqual(len(g2["pts"]), 1, "earlier duplicate dropped by same_results")
        self.assertEqual(g2["pts"][0][0], "2026-03-04T08:30:00")
        self.assertEqual(g2[edits.EDITED_DAY]["0"]["was"], "2028-03-04", "editedDay remapped to index 0")
        cult = next(s for s in data["labs"] if s["name"] == "Culture")
        self.assertEqual(cult["txt"][0][0], "2026-03-04T08:30:00")
        self.assertEqual(cult[edits.EDITED_DAY]["t0"]["was"], "2028-03-04")

    def test_result_day_unitless_offsets_leap_and_merge_lab_day(self):
        """Unitless vs with-unit disambiguation, Z/-05:00/date-only/leap-year dates, merging onto an existing lab day,
        no-op 400, non-member 404, and cross-profile edit id 404."""
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Edge dates (fictional)", owner_id=uid)
            other_pid = prof.create_profile(db, "Other profile (fictional)", owner_id=uid)
            imp = records.store(db, pid, {
                "events": [
                    {"id": 1, "t": "2024-02-29T08:00:00", "k": "lab", "title": "1 lab result", "sub": "Existing", "key": "l:ex"},
                    {"id": 2, "t": "2024-02-29T08:00:00", "k": "labitem", "title": "Existing", "sub": "1 result", "key": "li:ex"},
                    {"id": 3, "t": "2028-03-04T08:00:00Z", "k": "lab", "title": "2 lab results", "sub": "Two", "key": "l:z"},
                    {"id": 4, "t": "2028-03-04T08:00:00Z", "k": "labitem", "title": "Two", "sub": "2 results", "key": "li:z"},
                    {"id": 5, "t": "2028-03-05", "k": "lab", "title": "1 lab result", "sub": "Bare", "key": "l:b"},
                    {"id": 6, "t": "2028-03-05", "k": "labitem", "title": "Bare", "sub": "1 result", "key": "li:b"},
                    {"id": 7, "t": "2028-03-06T09:15:00-05:00", "k": "lab", "title": "1 lab result", "sub": "Off", "key": "l:o"},
                    {"id": 8, "t": "2028-03-06T09:15:00-05:00", "k": "labitem", "title": "Off", "sub": "1 result", "key": "li:o"},
                ],
                "details": {
                    "1": {"type": "labday", "ids": [2]},
                    "2": {"type": "result", "order": "Existing", "keys": ["o:0"], "rows": [["Sodium", "140", "mmol/L", "135-145", ""]]},
                    "3": {"type": "labday", "ids": [4]},
                    "4": {"type": "result", "order": "Two", "keys": ["o:1", "o:2"],
                          "rows": [["Score", "7", "", "", ""], ["Score", "7", "pts", "", ""]]},
                    "5": {"type": "labday", "ids": [6]},
                    "6": {"type": "result", "order": "Bare", "keys": ["o:3"], "rows": [["Calcium", "9.2", "mg/dL", "8.5-10.2", ""]]},
                    "7": {"type": "labday", "ids": [8]},
                    "8": {"type": "result", "order": "Off", "keys": ["o:4"], "rows": [["Potassium", "4.1", "mmol/L", "3.5-5.1", ""]]},
                },
                "labs": [
                    {"name": "Sodium", "unit": "mmol/L", "panel": "Existing", "key": "s:na", "n": 1,
                     "pts": [["2024-02-29T08:00:00", 140, 135, 145, "", "140", "lab"]]},
                    {"name": "Score", "unit": "", "panel": "Two", "key": "s:sc0", "n": 1,
                     "pts": [["2028-03-04T08:00:00Z", 7, None, None, "", "7", "lab"]]},
                    {"name": "Score", "unit": "pts", "panel": "Two", "key": "s:sc1", "n": 1,
                     "pts": [["2028-03-04T08:00:00Z", 7, None, None, "", "7", "lab"]]},
                    {"name": "Calcium", "unit": "mg/dL", "panel": "Bare", "key": "s:ca", "n": 1,
                     "pts": [["2028-03-05", 9.2, 8.5, 10.2, "", "9.2", "lab"]]},
                    {"name": "Potassium", "unit": "mmol/L", "panel": "Off", "key": "s:k", "n": 1,
                     "pts": [["2028-03-06T09:15:00-05:00", 4.1, 3.5, 5.1, "", "4.1", "lab"]]},
                ],
                "costs": [],
            }, "upload", "csv-labs")
        db.close()
        self.addCleanup(lambda: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id IN (?, ?)", (pid, other_pid)), d.close()))

        # No-op same-day edit refused with 400
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Calcium", "unit": "mg/dL", "t": "2028-03-05", "value": "9.2", "day": "2028-03-05",
        }, headers=H).status_code, 400)

        # Unitless Score moved onto existing leap-day lab day 2024-02-29 (with-unit Score stays on 2028-03-04)
        rz = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Score", "unit": "", "t": "2028-03-04T08:00:00Z", "value": "7", "day": "2024-02-29",
        }, headers=H)
        self.assertEqual(rz.status_code, 201, rz.text)
        eid = rz.json()["id"]

        # Non-member 404 (kim is not a member of pid) and cross-profile edit id 404
        self.assertEqual(self.kim.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Calcium", "unit": "mg/dL", "t": "2028-03-05", "value": "9.2", "day": "2026-03-05",
        }, headers=H).status_code, 404)
        self.assertEqual(self.robin.post(f"/api/profiles/{other_pid}/edits/result-day", json={
            "edit": eid, "day": "2026-03-05",
        }, headers=H).status_code, 404)

        # Bare date-only and offset (-05:00) timestamps preserved
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Calcium", "unit": "mg/dL", "t": "2028-03-05", "value": "9.2", "day": "2026-03-05",
        }, headers=H).status_code, 201)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Potassium", "unit": "mmol/L", "t": "2028-03-06T09:15:00-05:00", "value": "4.1", "day": "2026-03-06",
        }, headers=H).status_code, 201)

        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        sc0 = next(s for s in data["labs"] if s["name"] == "Score" and s["unit"] == "")
        sc1 = next(s for s in data["labs"] if s["name"] == "Score" and s["unit"] == "pts")
        self.assertEqual(sc0["pts"][0][0], "2024-02-29T08:00:00Z")
        self.assertEqual(sc1["pts"][0][0], "2028-03-04T08:00:00Z")
        ca = next(s for s in data["labs"] if s["name"] == "Calcium")
        k = next(s for s in data["labs"] if s["name"] == "Potassium")
        self.assertEqual(ca["pts"][0][0], "2026-03-05")
        self.assertEqual(k["pts"][0][0], "2026-03-06T09:15:00-05:00")
        leap_day = next(e for e in data["events"] if e["k"] == "lab" and e["t"].startswith("2024-02-29"))
        self.assertEqual(leap_day["title"], "2 lab results", "merged onto existing 2024-02-29 lab day")
        # Split labitem sub counts updated ("1 result" each, not "2 results")
        sc_items = [e for e in data["events"] if e["k"] == "labitem" and e.get("title") == "Two"]
        self.assertEqual(sorted(e["sub"] for e in sc_items), ["1 result", "1 result"])

    # ---- (#1671) a result linked as the same as another source's

    def _draw(self, pid, action="date", status=201, **kw):
        r = self.robin.post(f"/api/profiles/{pid}/edits", json={"action": action, **kw}, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def _dated(self, pid):
        """({test: [its results' times]}, {(kind, day): how many}) of a profile's records, their lab days holding together."""
        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        got, days = {}, {}
        for s in data["labs"]:
            got.setdefault(s["name"], []).extend(p[0] for p in s["pts"])
        for e in data["events"]:
            days[(e["k"], e["t"][:10])] = days.get((e["k"], e["t"][:10]), 0) + 1
        return got, days

    def test_a_draws_date_fixed_moves_its_results(self):
        pid, imp = self._seed_result_day_profile()
        before = self._assembled(pid)
        for k in ("lab", "labitem"):   # the draw, or its one report
            with self.subTest(k):
                e = next(e for e in before["events"] if e["k"] == k)
                eid = self._draw(pid, event=e["id"], t="2026-03-04T09:15")["id"]
                got, days = self._dated(pid)
                self.assertEqual(got, {"Glucose": ["2026-03-04T09:15:00"], "Hemoglobin": ["2026-03-04T09:15:00"]})
                self.assertEqual(days, {("lab", "2026-03-04"): 1, ("labitem", "2026-03-04"): 1})
                data = self._assembled(pid)
                self.assertEqual([(x["action"], x["found"]) for x in data["edits"]], [("date", True)])
                self.assertEqual(set(data["edits"][0]["ids"]), {x["id"] for x in data["events"]}, "said on the draw and its report")
                eid = self._draw(pid, event=e["id"], t="2026-03-05T08:30")["id"]   # again: from where it was, not twice
                self.assertEqual(self._dated(pid)[0], {"Glucose": ["2026-03-05T08:30:00"], "Hemoglobin": ["2026-03-05T08:30:00"]})
                self._undo(pid, "edits", eid)
                self.assertEqual(self._assembled(pid), before, "Undo puts everything back")

    def test_a_result_fixed_after_its_draw_and_the_draw_after_a_result(self):
        pid, imp = self._seed_result_day_profile()
        draw = next(e["id"] for e in self._assembled(pid)["events"] if e["k"] == "lab")
        def glucose(t, day):
            r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
                "imp": imp, "test": "Glucose", "unit": "mg/dL", "t": t, "value": "95", "day": day}, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
            return r.json()["id"]
        self._draw(pid, event=draw, t="2026-03-04T08:30")
        one = glucose("2026-03-04T08:30:00", "2026-02-01")   # one of the moved draw's, on its own
        self.assertEqual(self._dated(pid)[0], {"Glucose": ["2026-02-01T08:30:00"], "Hemoglobin": ["2026-03-04T08:30:00"]})
        self._draw(pid, event=draw, t="2026-03-10T08:30")   # the draw again: what it holds now
        self.assertEqual(self._dated(pid)[0], {"Glucose": ["2026-02-01T08:30:00"], "Hemoglobin": ["2026-03-10T08:30:00"]})
        self._undo(pid, "edits", one)
        self.assertEqual(self._dated(pid)[0], {"Glucose": ["2026-03-10T08:30:00"], "Hemoglobin": ["2026-03-10T08:30:00"]})
        # and back on the very day it was imported with, while its draw is moved
        db = dbm.connect()
        kept = edits._put_result_day(db, pid, 1, crossmatch.point_key(
            next(s for s in records.assemble(db, pid, raw=True)["labs"] if s["name"] == "Glucose"), ["2028-03-04T08:30:00", 95, 70, 99, "", "95"]),
            edits._day_value("2028-03-04", (0, 0), {"t": "2028-03-04T08:30:00"}))
        records._bump(db, pid)
        db.close()
        self.assertIsNotNone(kept)
        self.assertEqual(self._dated(pid)[0], {"Glucose": ["2028-03-04T08:30:00"], "Hemoglobin": ["2026-03-10T08:30:00"]})

    def _file_two_draws(self, zone="", sources=("fhir",)):
        """A profile with two reports of one import's morning and evening on Nov 20 and one of its Sep 15, each time's end
        zone, the same again from each other source -> (its id, {title or "draw" or "early draw": event id, the first
        source's}, the same of the last)."""
        def report(n, t, title, rows):
            return ({"id": n, "t": t + zone, "k": "labitem", "title": title, "sub": "", "key": f"li:{n}"},
                    {"type": "result", "order": title, "rows": [[a, b, "mg/dL", "", ""] for a, b in rows]})
        got = {2: report(2, "2025-11-20T08:00:00", "Morning", [("Glucose", "95"), ("Remark", "Hemolyzed")]),
               3: report(3, "2025-11-20T22:00:00", "Evening", [("Glucose", "95")]), 5: report(5, "2025-09-15T07:00:00", "Earlier", [("Glucose", "88")])}
        data = {"events": [{"id": 1, "t": "2025-11-20T08:00:00" + zone, "k": "lab", "title": "x", "sub": "", "key": "l:1"},
                           {"id": 4, "t": "2025-09-15T07:00:00" + zone, "k": "lab", "title": "x", "sub": "", "key": "l:4"}, *(e for e, _ in got.values())],
                "details": {"1": {"type": "labday", "ids": [2, 3]}, "4": {"type": "labday", "ids": [5]}, **{str(n): d for n, (_, d) in got.items()}},
                "labs": [{"name": "Glucose", "unit": "mg/dL", "key": "s:g", "n": 3, "pts": [
                    ["2025-09-15T07:00:00" + zone, 88, None, None, "", "88", "lab"], ["2025-11-20T08:00:00" + zone, 95, None, None, "", "95", "lab"],
                    ["2025-11-20T22:00:00" + zone, 95, None, None, "", "95", "lab"]]},
                         {"name": "Remark", "unit": "mg/dL", "key": "s:r", "n": 0, "pts": [], "txt": [["2025-11-20T08:00:00" + zone, "Hemolyzed"]]}], "costs": []}
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Two draws (fictional)", owner_id=uid)
            imps = [records.store(db, pid, json.loads(json.dumps(data).replace('"key": "', f'"key": "{src}:')), "upload", src) for src in sources]
        db.close()
        self.addCleanup(lambda: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id=?", (pid,)), d.close()))
        events = self._assembled(pid)["events"]
        ids = [{e["title"] if e["k"] == "labitem" else "draw" if "2025-11" in e["t"] else "early draw": e["id"] for e in events if e["imp"] == i} for i in imps]
        return pid, ids[0], ids[-1]

    def _lab_days(self, pid):
        """{lab day id: [its reports' titles]} of a profile's records, their lab days holding together."""
        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        title = {e["id"]: e["title"] for e in data["events"]}
        return {e["id"]: sorted(title[i] for i in data["details"][str(e["id"])]["ids"]) for e in data["events"] if e["k"] == "lab"}

    def test_thousands_of_reports_of_one_day_each_with_its_date_fixed_dont_hold_up_the_page(self):
        day = lambda n: f"2026-02-{1 + n % 27:02d}"   # noqa: E731
        pid, _ = self._file([("2026-01-03T08:00:00", "Panel", "Glucose", "95")])
        t, many = "2026-01-04T08:00:00", range(8000)
        data = {"events": [{"id": 9000, "t": t, "k": "lab", "title": "x", "sub": "", "key": "m:d"},
                           *({"id": n, "t": t, "k": "labitem", "title": f"Panel {n}", "sub": "", "key": f"m:i:{n}"} for n in many)],
                "details": {"9000": {"type": "labday", "ids": list(many)}, **{str(n): {"type": "result", "rows": [[f"Fictional {n}", "4", "u", "", ""]]} for n in many}},
                "labs": [{"name": f"Fictional {n}", "unit": "u", "key": f"m:s:{n}", "n": 1, "pts": [[t, 4.0, None, None, "", "4", "lab"]]} for n in many], "costs": []}
        db = dbm.connect()
        self.addCleanup(db.close)
        with dbm.transaction(db):
            records.store(db, pid, data, "upload", "fhir")
            for n in many:
                edits._insert(db, pid, None, "date", f"m:i:{n}", {"was": {}, "t": day(n) + "T08:00:00"})
            edits._insert(db, pid, None, "date", "m:d", {"was": {}, "t": "2026-01-10T08:00:00"})
        began = time.monotonic()
        data = records.assemble(db, pid)
        took = time.monotonic() - began
        moved = lambda n: day(n) if day(n) != day(7999) else "2026-01-10"   # noqa: E731   (the lab day went along with the last, then took that day's along)
        self.assertEqual({s["name"]: s["pts"][0][0] for s in data["labs"]},
                         {"Glucose": "2026-01-03T08:00:00", **{f"Fictional {n}": moved(n) + "T08:00:00" for n in many}})
        self.assertLess(took, 8)

    def test_a_report_moved_leaves_the_rest(self):
        pid, ids, _ = self._file_two_draws()
        before = self._assembled(pid)
        eid = self._draw(pid, event=ids["Evening"], t="2025-09-15T22:00")["id"]
        got, days = self._dated(pid)
        self.assertEqual(got["Glucose"], ["2025-09-15T07:00:00", "2025-09-15T22:00:00", "2025-11-20T08:00:00"], "the evening's 95 alone")
        self.assertEqual(days, {("lab", "2025-09-15"): 2, ("labitem", "2025-09-15"): 2, ("lab", "2025-11-20"): 1, ("labitem", "2025-11-20"): 1})
        # the other, too: its lab day goes along, as it holds no more
        two = self._draw(pid, event=ids["Morning"], t="2025-09-15T08:00")["id"]
        self.assertEqual(self._lab_days(pid), {ids["early draw"]: ["Earlier"], ids["draw"]: ["Evening", "Morning"]})
        self._undo(pid, "edits", two)
        self._undo(pid, "edits", eid)
        self.assertEqual(self._assembled(pid), before)
        # the whole draw, its clock 5 hours on: the evening's stays on the draw's day, by its own clock
        eid = self._draw(pid, event=ids["draw"], t="2025-10-01T13:00")["id"]
        self.assertEqual(self._dated(pid)[0]["Glucose"], ["2025-09-15T07:00:00", "2025-10-01T13:00:00", "2025-10-01T22:00:00"])
        self._undo(pid, "edits", eid)
        self.assertEqual(self._assembled(pid), before)

    def test_a_draw_moved_onto_anothers_day_leaves_both_as_they_are(self):
        """The draw already there was dropped, or took the moved one's reports: its name, and a hide of either, went with it."""
        pid, ids, _ = self._file_two_draws()
        both = {ids["early draw"]: ["Earlier"], ids["draw"]: ["Evening", "Morning"]}
        for e, title in (("early draw", "In September"), ("draw", "In November")):
            self._draw(pid, "rename", event=ids[e], title=title)
        self._draw(pid, event=ids["draw"], t="2025-09-15T08:00")
        self.assertEqual(self._lab_days(pid), both)
        self.assertEqual({e["id"]: e["title"] for e in self._assembled(pid)["events"] if e["k"] == "lab"},
                         {ids["early draw"]: "In September", ids["draw"]: "In November"})
        self.assertEqual(self._dated(pid)[0]["Glucose"], ["2025-09-15T07:00:00", "2025-09-15T08:00:00", "2025-09-15T22:00:00"])
        for hide in both:   # one hide hides one
            eid = self._draw(pid, "hide", event=hide)["id"]
            self.assertEqual(self._lab_days(pid), {i: x for i, x in both.items() if i != hide})
            self._undo(pid, "edits", eid)
        self.assertEqual(self._lab_days(pid), both)

    def test_a_hidden_draw_stays_hidden_when_another_moves(self):
        pid, ids, _ = self._file_two_draws()
        self._draw(pid, "hide", event=ids["early draw"])
        self._draw(pid, event=ids["Evening"], t="2025-09-15T22:00")
        self._draw(pid, event=ids["Morning"], t="2025-09-15T08:00")
        self.assertEqual(self._lab_days(pid), {ids["draw"]: ["Evening", "Morning"]})

    def test_a_result_moved_then_its_draw_keeps_the_draw_there(self):
        pid, ids, _ = self._file_two_draws()
        self._draw(pid, "rename", event=ids["early draw"], title="In September")
        glu = next(s for s in self._assembled(pid)["labs"] if s["name"] == "Glucose")
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={"imp": glu["imp"], "test": "Glucose", "unit": "mg/dL",
                                                                           "t": "2025-11-20T22:00:00", "value": "95", "day": "2025-09-15"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self._draw(pid, event=ids["draw"], t="2025-09-15T08:00")
        self.assertEqual(self._dated(pid)[0]["Glucose"], ["2025-09-15T07:00:00", "2025-09-15T08:00:00", "2025-09-15T22:00:00"])
        self.assertIn("In September", {e["title"] for e in self._assembled(pid)["events"] if e["k"] == "lab"})

    def test_a_merged_draw_moves_only_from_the_same_day(self):
        """One from another day, folded into the draw by hand, had its own right dates moved with it."""
        pid, ids, _ = self._file_two_draws()
        merge = self._draw(pid, "merge", event=ids["draw"], other=ids["early draw"])["id"]
        date = self._draw(pid, event=ids["draw"], t="2025-10-01T08:00")["id"]
        self.assertEqual(self._dated(pid)[0]["Glucose"], ["2025-09-15T07:00:00", "2025-10-01T08:00:00", "2025-10-01T22:00:00"])
        self._undo(pid, "edits", date)
        self._undo(pid, "edits", merge)
        self._draw(pid, "merge", event=ids["Morning"], other=ids["Evening"])   # two reports of one day: both
        self._draw(pid, event=ids["Morning"], t="2025-10-01T08:00")
        self.assertEqual(self._dated(pid)[0]["Glucose"], ["2025-09-15T07:00:00", "2025-10-01T08:00:00", "2025-10-01T22:00:00"])

    def test_a_hidden_copy_of_a_moved_draw_stays_one_result(self):
        """The same results from two files, one file's draw hidden and the other's date fixed: each was shown twice in the visit summary, on both days."""
        pid, a, b = self._file_two_draws(sources=("fhir", "csv"))
        shown = lambda: [p["t"] for p in summary._series(self._assembled(pid), ranges.config({}))["Glucose"]["pts"]]   # noqa: E731
        self.assertEqual(len(shown()), 3)
        self._draw(pid, "hide", event=b["draw"])
        self._draw(pid, event=a["draw"], t="2025-10-01T08:00")
        self.assertEqual(shown(), ["2025-09-15T07:00:00", "2025-10-01T08:00:00", "2025-10-01T22:00:00"])
        self.assertEqual(crossmatch.lab_faults(self._assembled(pid)), [])

    def _zone(self, zone):
        self.robin.put("/api/settings/user/dates.timeZone", json={"value": zone}, headers=H).raise_for_status()
        self.addCleanup(lambda: self.robin.delete("/api/settings/user/dates.timeZone", headers=H))

    def _file(self, *files):
        """A profile with an import for each file ([(time, title, test, value[, the result's own time])], a lab day for each
        day written; one with the title None is another result of the report before it) -> (its id, [{title: event id, day: its lab day's id}] of each)."""
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Reports (fictional)", owner_id=uid)
            for f, reports in enumerate(files):
                d, days = {"events": [], "details": {}, "labs": [], "costs": []}, {}
                for n, (t, title, test, value, *own) in enumerate(reports):
                    if title is None:
                        d["details"][str(d["events"][-1]["id"])]["rows"].append([test, value, "mg/dL", "", ""])
                    else:
                        d["events"].append({"id": n, "t": t, "k": "labitem", "title": title, "sub": "", "key": f"{f}:i:{n}"})
                        d["details"][str(n)] = {"type": "result", "order": title, "rows": [[test, value, "mg/dL", "", ""]]}
                        days.setdefault(t[:10], []).append((t, n))
                    d["labs"].append({"name": test, "unit": "mg/dL", "key": f"{f}:s:{n}", "n": 1, "pts": [[*(own or [t]), float(value), None, None, "", value, "lab"]]})
                for n, (day, xs) in enumerate(days.items(), 100):
                    d["events"].append({"id": n, "t": min(xs)[0], "k": "lab", "title": "x", "sub": "", "key": f"{f}:d:{day}"})
                    d["details"][str(n)] = {"type": "labday", "ids": [i for _, i in xs]}
                records.store(db, pid, d, "upload", ("csv-labs", "fhir")[f])
        db.close()
        self.addCleanup(lambda: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id=?", (pid,)), d.close()))
        got = {}
        for e in self._assembled(pid)["events"]:
            got.setdefault(e["imp"], {})[e["title"] if e["k"] == "labitem" else e["t"][:10]] = e["id"]
        return pid, [got[i] for i in sorted(got)]

    def _times(self, pid):
        """({(import, test): [its results' times]}, {lab day: (its time, [its reports])}) of a profile's records."""
        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        got, title = {}, {e["id"]: (e["t"], e["title"]) for e in data["events"]}
        for s in data["labs"]:
            got.setdefault((s["imp"], s["name"]), []).extend(p[0] for p in s["pts"])
        imps = sorted({i for i, _ in got})
        return ({(imps.index(i), name): ts for (i, name), ts in got.items()},
                sorted((e["t"], *sorted(title[i][1] for i in data["details"][str(e["id"])]["ids"])) for e in data["events"] if e["k"] == "lab"))

    def _put(self, pid, test, day):
        """The one result of a test put on another day by its row; no other result moves with it."""
        before = self._times(pid)[0]
        s = next(s for s in self._assembled(pid)["labs"] if s["name"] == test)
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={"imp": s["imp"], "test": test, "unit": s["unit"], "t": s["pts"][0][0],
                                                                           "value": s["pts"][0][5], "day": day}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        after = self._times(pid)[0]
        self.assertEqual([t[:10] for (_, name), ts in after.items() if name == test for t in ts], [day])
        self.assertEqual({k: t for k, t in after.items() if k[1] != test}, {k: t for k, t in before.items() if k[1] != test}, "no other result")

    def _named(self, pid):
        """(its time, [its reports]) of the lab day renamed Yearly labs."""
        data = self._assembled(pid)
        title = {e["id"]: e["title"] for e in data["events"]}
        e = next(e for e in data["events"] if e["title"] == "Yearly labs")
        return e["t"], sorted(title[i] for i in data["details"][str(e["id"])]["ids"])

    def test_a_result_put_elsewhere_by_its_row_moves_no_other(self):
        """Whatever dates were fixed before: its report's, then its draw's; another draw's; the draw's only other report's."""
        with self.subTest("back on its first day"):
            pid, [f] = self._file([("2025-11-15T08:00:00", "CMP", "Potassium", "4.1"), ("2025-11-15T08:00:00", None, "Sodium", "139")])
            self._draw(pid, "rename", event=f["2025-11-15"], title="Yearly labs")
            self._draw(pid, event=f["CMP"], t="2025-11-20T09:15")
            self._draw(pid, event=f["2025-11-15"], t="2025-10-01T08:00")
            self._put(pid, "Potassium", "2025-11-15")
            self.assertEqual(self._named(pid), ("2025-10-01T08:00:00", ["CMP"]))

        with self.subTest("onto the day another draw was imported with"):
            pid, [f] = self._file([("2025-11-20T08:00:00", "One", "Glucose", "95"), ("2025-11-10T08:00:00", "Ten", "Potassium", "4.1")])
            self._draw(pid, event=f["One"], t="2025-09-15T08:00")
            self._draw(pid, event=f["2025-11-20"], t="2025-10-01T08:00")
            self._put(pid, "Potassium", "2025-11-20")
            self.assertEqual(self._times(pid)[1], [("2025-10-01T08:00:00", "One"), ("2025-11-20T08:00:00", "Ten")])

        with self.subTest("the report that kept its draw where it was"):
            pid, [f] = self._file(self.TWO)
            self._draw(pid, event=f["Two"], t="2025-09-15T09:00")
            self._draw(pid, event=f["2025-11-20"], t="2025-10-01T08:00")
            self._put(pid, "Glucose", "2025-11-10")
            self.assertEqual(self._times(pid)[0][0, "Potassium"], ["2025-09-15T09:00:00"])

        with self.subTest("the last of a report whose other result a row put there before"):
            pid, [f] = self._file([("2025-11-15T08:00:00", "CMP", "Potassium", "4.1"), ("2025-11-15T08:00:00", None, "Glucose", "95")])
            self._put(pid, "Glucose", "2025-10-01")
            self._draw(pid, event=f["CMP"], t="2025-10-01T09:15")
            self._put(pid, "Potassium", "2025-10-01")

        with self.subTest("put elsewhere a second time"):
            pid, [f] = self._file([("2025-09-15T08:00:00", "CMP", "Potassium", "4.1"), ("2025-09-15T08:00:00", None, "Glucose", "95")])
            self._put(pid, "Glucose", "2025-10-01")
            self._put(pid, "Potassium", "2025-10-01")
            self._draw(pid, event=f["2025-09-15"], t="2025-11-20T09:15")
            self._put(pid, "Potassium", "2025-11-20")
            shown = self._assembled(pid)
            self.assertNotIn("first", json.dumps(shown["edits"]))
            db = dbm.connect()
            with dbm.transaction(db):   # loaded from an export, after another profile's edits: the same dates
                raw = json.loads(json.dumps(export.plan(db, pid)["data"]))
                uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
                back = prof.create_profile(db, "Restored (fictional)", owner_id=uid)
                records.store(db, back, raw, "upload", records.FORMAT)
                export.restore(db, back, raw, lambda _: None, [])
            again = export.plan(db, back)["data"]["corrections"]["edits"]
            self.assertEqual(self._times(back), self._times(pid))
            self.assertEqual([e["value"].get("first") for e in again], [e["value"].get("first") for e in raw["corrections"]["edits"]])
            db.execute("DELETE FROM profiles WHERE id=?", (back,))
            db.close()

    def test_a_draw_is_where_its_reports_are_never_left_empty(self):
        for order in (("CMP", "Lipids"), ("Lipids", "CMP")):
            with self.subTest("draws a day apart merged, each report then dated the same day", order=order):
                pid, [f, g] = self._file([("2025-11-21T08:00:00", "Lipids", "Potassium", "4.1")], [("2025-11-20T08:00:00", "CMP", "Glucose", "95")])
                ids = {**f, **g}
                self._draw(pid, "rename", event=g["2025-11-20"], title="Yearly labs")
                self._draw(pid, "merge", event=g["2025-11-20"], other=f["2025-11-21"])
                for title in order:
                    self._draw(pid, event=ids[title], t="2025-11-19T08:00")
                self.assertEqual(self._times(pid)[1], [("2025-11-19T08:00:00", "CMP", "Lipids")])
                self.assertEqual(self._named(pid), ("2025-11-19T08:00:00", ["CMP", "Lipids"]))

        with self.subTest("its only report dated after it, then another draw's result put on the day it was imported with"):
            pid, [f] = self._file([("2025-11-20T08:00:00", "One", "Glucose", "95"), ("2025-11-10T08:00:00", "Ten", "Potassium", "4.1")])
            self._draw(pid, "rename", event=f["2025-11-20"], title="Yearly labs")
            self._draw(pid, event=f["2025-11-20"], t="2025-09-15T08:00")
            self._draw(pid, event=f["One"], t="2025-10-01T08:00")
            self._put(pid, "Potassium", "2025-11-20")
            self.assertEqual(self._named(pid), ("2025-10-01T08:00:00", ["One"]))

        with self.subTest("dated again once a report of the draw merged into it is on its day"):
            pid, [f, g] = self._file([("2025-11-15T08:00:00", "Lipids", "Sodium", "139"), ("2025-11-15T09:00:00", "Iron", "Potassium", "4.1")],
                                     [("2025-09-15T08:00:00", "CMP", "Glucose", "95")])
            self._draw(pid, "merge", event=g["2025-09-15"], other=f["2025-11-15"])
            self._draw(pid, event=g["CMP"], t="2025-11-20T08:00")
            self._draw(pid, event=f["Lipids"], t="2025-09-15T09:15")
            self._draw(pid, event=g["2025-09-15"], t="2025-10-01T08:00")
            self.assertEqual(self._times(pid)[1], [("2025-10-01T08:00:00", "Iron", "Lipids"), ("2025-11-20T08:00:00", "CMP")])

    TWO = [("2025-11-20T08:00:00", "One", "Glucose", "95"), ("2025-11-20T09:00:00", "Two", "Potassium", "4")]

    def test_hiding_a_report_or_its_draw_never_moves_a_result(self):
        """A report with no date of its own goes as far as its draw does from the day it was imported with, one dated on
        its own off that day stays there, whichever is hidden: before the dates, between or after them, and shown again."""
        date = lambda e, t: ("date", e, t)   # noqa: E731
        for name, one, two, dates in (
                ("Two on Nov 15, then the draw on Sep 15", "2025-09-15T08:00:00", "2025-11-15T09:00:00", [date("Two", "2025-11-15T09:00"), date("2025-11-20", "2025-09-15T08:00")]),
                ("Two on Sep 15, then the draw on Oct 1", "2025-10-01T08:00:00", "2025-09-15T09:00:00", [date("Two", "2025-09-15T09:00"), date("2025-11-20", "2025-10-01T08:00")]),
                ("Two on Oct 1, then the draw on Nov 15", "2025-11-15T08:00:00", "2025-10-01T09:00:00", [date("Two", "2025-10-01T09:00"), date("2025-11-20", "2025-11-15T08:00")]),
                ("the draw on Nov 15, then Two on Oct 1", "2025-11-15T08:00:00", "2025-10-01T09:00:00", [date("2025-11-20", "2025-11-15T08:00"), date("Two", "2025-10-01T09:00")]),
                ("each, then the draw", "2025-09-15T08:00:00", "2025-10-01T09:00:00", [date("One", "2025-11-01T08:00"), date("Two", "2025-10-01T09:00"), date("One", "2025-10-05T08:00"), date("2025-11-20", "2025-09-15T08:00")]),
                ("both on Oct 1, then the draw", "2025-09-15T08:00:00", "2025-09-15T09:00:00", [date("One", "2025-10-01T08:00"), date("Two", "2025-10-01T09:00"), date("2025-11-20", "2025-09-15T08:00")])):
            want = {(0, "Glucose"): [one], (0, "Potassium"): [two]}
            for hide in ("One", "Two", "2025-11-20"):
                for at in range(len(dates) + 1):
                    with self.subTest(name, hide=hide, at=at):
                        pid, (ids,) = self._file(self.TWO)
                        for n, (_, e, t) in enumerate(dates):
                            if n == at:
                                eid = self._draw(pid, "hide", event=ids[hide])["id"]
                            self._draw(pid, event=ids[e], t=t)
                        if at == len(dates):
                            eid = self._draw(pid, "hide", event=ids[hide])["id"]
                        self.assertEqual(self._times(pid)[0], want)
                        self._undo(pid, "edits", eid)
                        self.assertEqual(self._times(pid)[0], want, "shown again")

    def test_a_draw_hidden_leaves_a_report_that_had_left_it(self):
        pid, (ids,) = self._file(self.TWO)
        self._draw(pid, event=ids["Two"], t="2025-11-15T09:00")
        hide = self._draw(pid, "hide", event=ids["2025-11-20"])["id"]
        self.assertEqual(self._times(pid)[1], [("2025-11-15T09:00:00", "Two")])
        # one hidden before fixed dates moved results keeps hidden what it hid
        db = dbm.connect()
        with dbm.transaction(db):
            v = edits._dec(db.execute("SELECT value FROM edits WHERE id=?", (hide,)).fetchone()[0])
            db.execute("UPDATE edits SET value=? WHERE id=?", (edits._enc({k: x for k, x in v.items() if k != "only"}), hide))
            records._bump(db, pid)
        db.close()
        self.assertEqual(self._times(pid)[1], [])
        self._undo(pid, "edits", hide)
        # and one that left once the draw was hidden (its own fix made again) goes with it
        self._draw(pid, "hide", event=ids["2025-11-20"])
        self._draw(pid, event=ids["Two"], t="2025-11-14T09:00")
        self.assertEqual(self._times(pid)[1], [])

    def test_a_draw_left_with_hidden_reports_alone_goes(self):
        pid, (ids,) = self._file(self.TWO)
        self._draw(pid, "hide", event=ids["One"])
        self._draw(pid, event=ids["Two"], t="2025-09-15T09:00")
        self._draw(pid, event=ids["2025-11-20"], t="2025-10-01T08:00")
        self.assertEqual(self._times(pid)[1], [("2025-09-15T09:00:00", "Two")])
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={"imp": next(iter(self._assembled(pid)["labs"]))["imp"], "test": "Potassium",
                                                                           "unit": "mg/dL", "t": "2025-09-15T09:00:00", "value": "4", "day": "2025-11-20"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self._times(pid), ({(0, "Glucose"): ["2025-10-01T08:00:00"], (0, "Potassium"): ["2025-11-20T09:00:00"]}, [("2025-11-20T09:00:00", "Two")]))

    def test_hiding_merged_draws_never_moves_a_result(self):
        pid, (a, b) = self._file(self.TWO[:1], [("2025-11-20T08:00:00", "Other", "Sodium", "140")])
        self._draw(pid, "merge", event=a["2025-11-20"], other=b["2025-11-20"])
        self._draw(pid, event=a["2025-11-20"], t="2025-09-15T08:00")
        want = {(0, "Glucose"): ["2025-09-15T08:00:00"], (1, "Sodium"): ["2025-09-15T08:00:00"]}
        self.assertEqual(self._times(pid), (want, [("2025-09-15T08:00:00", "One", "Other")]))
        self._draw(pid, "hide", event=a["2025-11-20"])   # (the one merged in is on its own again, as with no date fixed)
        self.assertEqual(self._times(pid), (want, [("2025-09-15T08:00:00", "Other")]))

    def test_a_copy_hidden_after_a_date_was_fixed_stays_where_it_was(self):
        """Hiding says its results stay in Labs: only one hidden before is taken as the one whose date was fixed."""
        glucose = [("2025-11-20T08:00:00", "One", "Glucose", "95")]
        a, b = (0, "Glucose"), (1, "Glucose")
        for first in ("hide", "date"):
            pid, (x, y) = self._file(glucose, glucose)
            hide = lambda pid=pid, y=y: self._draw(pid, "hide", event=y["2025-11-20"])["id"]   # noqa: E731
            eid = hide() if first == "hide" else None
            self._draw(pid, event=x["2025-11-20"], t="2025-09-15T08:00")
            eid = eid or hide()
            both = {a: ["2025-09-15T08:00:00"], b: ["2025-11-20T08:00:00"]}
            self.assertEqual(self._times(pid)[0], both if first == "date" else {a: both[a]})
            self._undo(pid, "edits", eid)
            self.assertEqual(self._times(pid)[0], both, "shown again, at its own time")

    def test_a_draws_results_go_with_it_by_the_clock_as_seen(self):
        """A file whose times are UTC's, seen in Chicago (Sep 15 2 am; Nov 20 2 am and 4 pm): the draw took the time typed,
        its results that time in UTC, hours or a day away."""
        self._zone("America/Chicago")
        pid, ids, _ = self._file_two_draws(zone="+00:00")
        self._draw(pid, event=ids["draw"], t="2025-10-01T02:00")
        got = self._dated(pid)[0]["Glucose"]
        self.assertEqual(got, ["2025-09-15T07:00:00+00:00", "2025-10-01T02:00:00", "2025-10-01T16:00:00"])
        self._draw(pid, event=ids["draw"], t="2025-10-01T19:00")   # its clock too: the other keeps its own, on the day typed
        self.assertEqual(self._dated(pid)[0]["Glucose"][1:], ["2025-10-01T16:00:00", "2025-10-01T19:00:00"])

    def test_times_with_an_offset_and_times_without_one_are_read_on_one_clock(self):
        """A spreadsheet's times have no offset, a portal's are UTC's: 20:00Z is 2 pm in Chicago, 02:00Z 8 pm the evening
        before. Merged, one of them went to 8 pm, or stayed on the old day."""
        self._zone("America/Chicago")
        for plain, utc, to in (("2025-11-20T14:00:00", "2025-11-20T20:00:00+00:00", "2025-09-15T14:00:00"),
                               ("2025-11-20T20:00:00", "2025-11-21T02:00:00+00:00", "2025-09-15T20:00:00")):
            for into in (0, 1):
                with self.subTest(utc, into=into):
                    pid, ids = self._file([(plain, "A", "Glucose", "95")], [(utc, "B", "Sodium", "140")])
                    draw = [next(i for k, i in x.items() if k.startswith("2025")) for x in ids]
                    self._draw(pid, "merge", event=draw[into], other=draw[1 - into])
                    self._draw(pid, event=draw[into], t=to[:16])
                    self.assertEqual(self._times(pid), ({(0, "Glucose"): [to], (1, "Sodium"): [to]}, [(to, "A", "B")]))
        # merged, but the morning after: another day, which stays
        pid, ids = self._file([("2025-11-20T20:00:00", "A", "Glucose", "95")], [("2025-11-21T13:00:00Z", "B", "Sodium", "140")])
        self._draw(pid, "merge", event=ids[0]["2025-11-20"], other=ids[1]["2025-11-21"])
        self._draw(pid, event=ids[0]["2025-11-20"], t="2025-09-15T20:00")
        self.assertEqual(self._times(pid)[0], {(0, "Glucose"): ["2025-09-15T20:00:00"], (1, "Sodium"): ["2025-11-21T13:00:00Z"]})
        # a draw with no time of its own (noon), its result's in UTC
        pid, (ids,) = self._file([("2025-11-20T12:00:00", "A", "Glucose", "95", "2025-11-20T20:00:00+00:00")])
        self._draw(pid, event=ids["2025-11-20"], t="2025-09-15T12:00")
        self.assertEqual(self._times(pid)[0], {(0, "Glucose"): ["2025-09-15T14:00:00"]})

    def test_a_reports_clock_fixed_keeps_it_on_its_draw_in_utc_too(self):
        self._zone("America/Chicago")
        evening = [("2025-11-21T02:00:00+00:00", "One", "Glucose", "95"), ("2025-11-21T02:00:00+00:00", "Two", "Potassium", "4")]   # Nov 20, 8 pm
        pid, (ids,) = self._file(evening)
        self._draw(pid, event=ids["One"], t="2025-11-20T20:15")
        self.assertEqual(self._times(pid)[1], [("2025-11-21T02:00:00+00:00", "One", "Two")])
        self._draw(pid, event=ids["2025-11-21"], t="2025-09-15T20:00")
        self.assertEqual(self._times(pid), ({(0, "Glucose"): ["2025-09-15T20:15:00"], (0, "Potassium"): ["2025-09-15T20:00:00"]},
                                            [("2025-09-15T20:00:00", "One", "Two")]))
        # the zone is kept with the date: another set since changes nothing
        self._zone("Asia/Tokyo")
        self.assertEqual(self._times(pid)[1], [("2025-09-15T20:00:00", "One", "Two")])
        self.assertNotIn("Chicago", json.dumps(self._assembled(pid)))
        self._zone("America/Chicago")
        # the evening before, less than a day away: its own, and it stays there
        pid, (ids,) = self._file(evening)
        self._draw(pid, event=ids["One"], t="2025-11-19T21:00")
        self._draw(pid, event=ids["2025-11-21"], t="2025-09-15T20:00")
        self.assertEqual(self._times(pid), ({(0, "Glucose"): ["2025-11-19T21:00:00"], (0, "Potassium"): ["2025-09-15T20:00:00"]},
                                            [("2025-09-15T20:00:00", "Two"), ("2025-11-19T21:00:00", "One")]))

    def test_a_draws_date_fixed_with_odd_records_still_loads(self):
        """A lab day that lists nothing, or times that read as none: the report goes where it's sent, or the edit is
        listed as not applied; the records load either way."""
        for t in ("", "soon", "9999-12-31T23:59:00", "2025-11-20T03:00:00Z"):
            for ids in ([], None):
                with self.subTest(t=t, ids=ids):
                    db = dbm.connect()
                    with dbm.transaction(db):
                        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
                        pid = prof.create_profile(db, "Odd (fictional)", owner_id=uid)
                        records.store(db, pid, {"events": [{"id": 1, "t": t, "k": "lab", "title": "x", "sub": "", "key": "l:1"},
                                                           {"id": 2, "t": t, "k": "labitem", "title": "y", "sub": "", "key": "i:1"}],
                                                "details": {"1": {"type": "labday", "ids": ids}, "2": {"type": "result", "rows": [["Glucose", "95", "mg/dL", "", ""]]}},
                                                "labs": [{"name": "Glucose", "unit": "mg/dL", "key": "s", "n": 1, "pts": [[t, 95, None, None, "", "95", "lab"]]}],
                                                "costs": []}, "upload", "fhir")
                    db.close()
                    self.addCleanup(lambda pid=pid: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id=?", (pid,)), d.close()))
                    ids_ = {e["k"]: e["id"] for e in self._assembled(pid)["events"]}
                    self._draw(pid, event=ids_["lab"], t="2026-01-02T09:00")   # onto a day of its own first
                    self._draw(pid, event=ids_["labitem"], t="2026-01-02T09:00")
                    self.assertEqual({e["t"][:10] for e in self._assembled(pid)["events"]}, {"2026-01-02"})

    def test_a_merged_visit_takes_the_line_it_had_none_of(self):   # (what a share link says of who and where)
        d = {"events": [{"id": 1, "t": "2026-05-20T10:00:00", "k": "visit", "title": "A", "sub": "", "key": "v:1"},
                        {"id": 2, "t": "2026-05-20T10:00:00", "k": "visit", "title": "B", "sub": "Dr. Folded · Clinic F", "key": "v:2"},
                        {"id": 3, "t": "2026-05-20T10:00:00", "k": "visit", "title": "C", "sub": "Dr. Other", "key": "v:3"},
                        {"id": 4, "t": "2026-05-20T10:00:00", "k": "claim", "title": "D", "sub": "$120", "key": "v:4"},
                        {"id": 5, "t": "2026-05-20T10:00:00", "k": "visit", "title": "E", "sub": "", "key": "v:5"}],
             "details": {}, "labs": [], "costs": []}
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Merged visits (fictional)", owner_id=uid)
            records.store(db, pid, d, "upload", "fhir")
        db.close()
        self.addCleanup(lambda: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id=?", (pid,)), d.close()))
        ids = {e["title"]: e["id"] for e in self._assembled(pid)["events"]}
        for a, b in (("A", "B"), ("A", "C"), ("E", "D")):
            self._draw(pid, "merge", event=ids[a], other=ids[b])
        self.assertEqual({e["title"]: e["sub"] for e in self._assembled(pid)["events"]}, {"A": "Dr. Folded · Clinic F", "E": ""})

    def test_a_draws_date_that_cant_be_right_is_refused(self):
        pid, _ = self._seed_result_day_profile()
        e = next(e["id"] for e in self._assembled(pid)["events"] if e["k"] == "lab")
        for t in ("1850-01-01T08:00", "2999-01-01"):
            self._draw(pid, event=e, t=t, status=400)
        self.assertNotIn("edits", self._assembled(pid))

    def _two_sources(self, day="2025-03-14", other="2025-03-14"):
        """A profile with Glucose 95 at 08:00 from a spreadsheet (on day) and from a FHIR file (on other), and that
        file's Hemoglobin of its day -> (its id, the spreadsheet's import, the FHIR file's)."""
        def file(tag, d, extra=False):
            rows = [["Glucose", "95", "mg/dL", "70-99", ""]] + ([["Hemoglobin", "14.2", "g/dL", "13.5-17.5", ""]] if extra else [])
            n = f"{len(rows)} result" + ("s" if extra else "")
            return {"events": [{"id": 1, "t": f"{d}T08:00:00", "k": "lab", "title": n.replace(" ", " lab "), "sub": "CMP", "key": f"l:{tag}"},
                               {"id": 2, "t": f"{d}T08:00:00", "k": "labitem", "title": "CMP", "sub": n, "key": f"li:{tag}"}],
                    "details": {"1": {"type": "labday", "ids": [2]}, "2": {"type": "result", "order": "CMP", "rows": rows}},
                    "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "CMP", "key": f"s:{tag}", "n": 1,
                              "pts": [[f"{d}T08:00:00", 95, 70, 99, "", "95", "lab"]]}]
                    + ([{"name": "Hemoglobin", "unit": "g/dL", "panel": "CMP", "key": f"h:{tag}", "n": 1,
                         "pts": [[f"{d}T08:00:00", 14.2, 13.5, 17.5, "", "14.2", "lab"]]}] if extra else []), "costs": []}
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Two sources (fictional)", owner_id=uid)
            a = records.store(db, pid, file("csv", day), "upload", "csv-labs")
            b = records.store(db, pid, file("fhir", other, extra=True), "upload", "fhir")
        db.close()
        self.addCleanup(lambda: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id=?", (pid,)), d.close()))
        return pid, a, b

    def _glucose(self, pid):
        """[(day, import)] of the Glucose results shown, the records' lab days holding together."""
        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        return sorted((p[0][:10], s["imp"]) for s in data["labs"] if s["name"] == "Glucose" for p in s["pts"])

    def _decide(self, pid, same=True):
        (x,) = self._assembled(pid)["possible"]
        r = self.robin.post(f"/api/profiles/{pid}/same", json={"ref": x["ref"], "same": same}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def _move_glucose(self, pid, imp, t, day):
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Glucose", "unit": "mg/dL", "t": t, "value": "95", "day": day}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def _undo(self, pid, what, i):
        r = self.robin.delete(f"/api/profiles/{pid}/{what}/{i}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_result_linked_as_the_same_moves_as_one_result(self):   # the drawer's Fix the date…
        pid, a, b = self._two_sources()
        link = self._decide(pid)
        self.assertEqual(self._glucose(pid), [("2025-03-14", a)])
        eid = self._move_glucose(pid, a, "2025-03-14T08:00:00", "2025-03-20")
        self.assertEqual(self._glucose(pid), [("2025-03-20", a)], "the other source's copy doesn't come back on the old day")
        self.assertEqual([x["found"] for x in self._assembled(pid)["same"]], [True])
        self._undo(pid, "edits", eid)   # the date's undone first, then the link
        self.assertEqual(self._glucose(pid), [("2025-03-14", a)])
        self._undo(pid, "same", link)
        self.assertEqual(self._glucose(pid), [("2025-03-14", a), ("2025-03-14", b)])

    def test_undoing_the_link_first_shows_both_and_then_the_date_puts_them_back(self):
        pid, a, b = self._two_sources()
        link = self._decide(pid)
        eid = self._move_glucose(pid, a, "2025-03-14T08:00:00", "2025-03-20")
        self._undo(pid, "same", link)
        self.assertEqual(self._glucose(pid), [("2025-03-14", b), ("2025-03-20", a)])
        self._undo(pid, "edits", eid)
        self.assertEqual(self._glucose(pid), [("2025-03-14", a), ("2025-03-14", b)])
        self.assertEqual(len(self._assembled(pid)["possible"]), 1, "asked about again, as before")

    def test_a_link_made_after_the_move_outlives_its_undoing(self):
        """The spreadsheet's day was wrong: moved to the FHIR file's, the two are linked; the link, and a "not the
        same", is of the two results, whichever day the date fix has them on."""
        for same in (True, False):
            pid, a, b = self._two_sources(day="2025-03-02")
            self.assertNotIn("possible", self._assembled(pid))
            eid = self._move_glucose(pid, a, "2025-03-02T08:00:00", "2025-03-14")
            self._decide(pid, same)
            both = [("2025-03-14", a)] + ([] if same else [("2025-03-14", b)])
            self.assertEqual(self._glucose(pid), both)
            self._undo(pid, "edits", eid)
            data = self._assembled(pid)
            self.assertEqual([(x["same"], x["found"]) for x in data["same"]], [(same, True)])
            self.assertEqual(self._glucose(pid), [("2025-03-02", a)] + ([] if same else [("2025-03-14", b)]))
            self._move_glucose(pid, a, "2025-03-02T08:00:00", "2025-03-14")
            self.assertEqual(self._glucose(pid), both)
            self.assertNotIn("possible", self._assembled(pid), "not asked again")

    def test_waiting_for_yous_fix_of_a_day_with_a_linked_result_clears_it(self):
        pid, a, b = self._two_sources(day="2028-03-04", other="2028-03-04")
        self._decide(pid)
        listed = lambda: self.robin.get(f"/api/profiles/{pid}/look").json()["dates"]   # noqa: E731
        ids = []
        for n in (2, 1):   # each import's day, the older's first: the glucose shown once, and the hemoglobin
            self.assertEqual(len(listed()), n)
            r = self.robin.post(f"/api/profiles/{pid}/look/dates", json={"ref": listed()[0]["ref"], "day": "2026-03-04"}, headers=H)
            self.assertEqual((r.status_code, r.json()["n"]), (201, 1), r.text)
            ids.append(r.json()["id"])
        self.assertEqual(listed(), [])
        self.assertEqual(self._glucose(pid), [("2026-03-04", a)])
        for i in ids:
            self._undo(pid, "edits", i)
        self.assertEqual((len(listed()), self._glucose(pid)), (2, [("2028-03-04", a)]))

    def test_a_date_that_cant_be_right_is_refused(self):   # as Waiting for you lists them (look.dates)
        pid, imp = self._seed_result_day_profile()
        today = date.today()
        body = {"imp": imp, "test": "Glucose", "unit": "mg/dL", "t": "2028-03-04T08:30:00", "value": "95"}
        for day, words in (((today + timedelta(days=2)).isoformat(), "after today"), ("2999-01-01", "after today"),
                           ("0001-01-01", "before 1900"), ("1900-01-01", "before 1900")):
            r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={**body, "day": day}, headers=H)
            self.assertEqual(r.status_code, 400, (day, r.text[:200]))
            self.assertIn(words, r.json()["detail"])
        self.robin.put(f"/api/profiles/{pid}/person", json={"birthDate": "1980-05-01"}, headers=H).raise_for_status()
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={**body, "day": "1979-12-30"}, headers=H)
        self.assertEqual((r.status_code, "birth" in r.text), (400, True), r.text[:200])
        self.assertNotIn("edits", self._assembled(pid))
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={**body, "day": (today + timedelta(days=1)).isoformat()}, headers=H)
        self.assertEqual(r.status_code, 201, "tomorrow: a time zone ahead")
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={"edit": r.json()["id"], "day": "2999-01-01"}, headers=H)
        self.assertEqual(r.status_code, 400, "an edit changed too")

    def test_a_result_moved_back_to_its_own_day_has_no_edit(self):
        pid, imp = self._seed_result_day_profile()
        before = self._assembled(pid)
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
            "imp": imp, "test": "Glucose", "unit": "mg/dL", "t": "2028-03-04T08:30:00", "value": "95", "day": "2026-03-04"}, headers=H)
        db = dbm.connect()   # (by hand: its own day is one the app refuses)
        self.addCleanup(db.close)
        data = records.assemble(db, pid)
        glu = next(s for s in data["labs"] if s["name"] == "Glucose")
        key, was = crossmatch.result_key(glu, 0), data["edits"][0]["was"]
        with dbm.transaction(db):
            self.assertIsNone(edits.add_result_day(db, pid, None, key, "2028-03-04", was))
        self.assertEqual(self._assembled(pid), before)
        with dbm.transaction(db):   # of several at once, those moved elsewhere keep theirs
            edits.add_result_day(db, pid, None, key, "2026-03-04", was)
            hgb = next(s for s in data["labs"] if s["name"] == "Hemoglobin")
            other = {"name": "Hemoglobin", "t": "2028-03-04T08:30:00", "value": "14.2", "unit": "g/dL", "imp": imp}
            self.assertEqual(len(edits.add_result_day_batch(db, pid, None, [(key, was), (crossmatch.result_key(hgb, 0), other, (-10, 0))], "2028-03-04")), 1)
        self.assertEqual([x["was"]["name"] for x in self._assembled(pid)["edits"]], ["Hemoglobin"])

        pid, imp = self._one_glucose("2025-03-15T04:30:00Z")   # and from the drawer
        self._move_glucose(pid, imp, "2025-03-15T04:30:00Z", "2025-03-01")
        eid = self._assembled(pid)["edits"][0]["id"]
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={"edit": eid, "day": "2025-03-14", "days": 0, "mins": 0}, headers=H)
        self.assertEqual((r.status_code, r.json()["id"]), (201, None), r.text[:200])
        self.assertNotIn("edits", r.json()["records"])
        self.assertNotIn("editedDay", r.json()["records"]["labs"][0])
        log = self.robin.get(f"/api/profiles/{pid}/activity?action=edit").json()
        entries = log["entries"] if isinstance(log, dict) else log
        self.assertEqual(entries[0]["detail"], {"action": "result_day", "undone": True, "n": 1})

    # ---- (#1671) the day chosen is the day shown, in the viewer's zone

    SHOWN_DAY = [   # (the viewer's zone, the result's time as imported, the day it shows, the day chosen, its time moved)
        ("America/New_York", "2025-03-15T03:00:00+00:00", "2025-03-14", "2025-03-10", "2025-03-11T03:00:00+00:00"),   # their evening
        ("America/New_York", "2025-03-15T15:00:00Z", "2025-03-15", "2025-03-10", "2025-03-10T15:00:00Z"),
        ("Asia/Tokyo", "2025-03-14T20:00:00Z", "2025-03-15", "2025-03-10", "2025-03-09T20:00:00Z"),   # their next morning
        ("America/New_York", "2025-03-15T04:30:00Z", "2025-03-15", "2025-03-01", "2025-03-01T05:30:00Z"),   # half past midnight, over a clock change
        ("America/New_York", "2025-03-12T04:30:15.5+00:00", "2025-03-12", "2025-03-09", "2025-03-09T05:30:15.5+00:00"),   # onto the day of 23 hours
        ("America/New_York", "2025-01-10T09:15:00-05:00", "2025-01-10", "2025-07-01", "2025-07-01T09:15:00-05:00"),
        ("Asia/Tokyo", "2025-03-14T23:30:00", "2025-03-14", "2025-03-09", "2025-03-09T23:30:00"),   # no offset: the clock where it was drawn
        ("America/New_York", "2025-03-14", "2025-03-14", "2025-03-09", "2025-03-09"),
    ]

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails (as test_store_span)
    def test_the_day_saved_is_the_day_shown(self):
        page = lambda zone, expr: page_js(f"(useDates({json.dumps(zone)}), {expr})", ["dates.js"])   # noqa: E731
        for zone, t, shown, day, want in self.SHOWN_DAY:
            with self.subTest(zone=zone, t=t, day=day):
                j = json.dumps
                self.assertEqual(page(zone, f"isoDay(zParse({j(t)}))"), shown)
                [days, mins] = page(zone, f"dayShift({j(t)}, {j(day)})")
                self.assertEqual(edits.shifted(t, days, mins), want)
                self.assertEqual(page(zone, f"isoDay(zParse({j(want)}))"), day)
                self.assertEqual(page(zone, f"isoDay(shiftedTs({j(t)}, {days}, {mins}))"), day, "what All edits says")
                self.assertEqual(page(zone, f"dayShift({j(t)}, {j(shown)})"), [0, 0])

    def _one_glucose(self, t, item=None, day_t=None):
        """A profile with Glucose 95 at t, its lab event at item and its lab day at day_t (t's, unless given)."""
        day = t[:10]
        db = dbm.connect()
        with dbm.transaction(db):
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Evening draw (fictional)", owner_id=uid)
            imp = records.store(db, pid, {
                "events": [{"id": 1, "t": day_t or t, "k": "lab", "title": "1 lab result", "sub": "CMP", "key": "l:" + day},
                           {"id": 2, "t": item or t, "k": "labitem", "title": "CMP", "sub": "1 result", "key": "li:" + day}],
                "details": {"1": {"type": "labday", "ids": [2]},
                            "2": {"type": "result", "order": "CMP", "rows": [["Glucose", "95", "mg/dL", "70-99", ""]]}},
                "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "CMP", "key": "s:g", "n": 1, "pts": [[t, 95, 70, 99, "", "95", "lab"]]}],
                "costs": []}, "upload", "fhir")
        db.close()
        self.addCleanup(lambda: (d := dbm.connect(), d.execute("DELETE FROM profiles WHERE id=?", (pid,)), d.close()))
        return pid, imp

    def test_a_result_is_moved_as_many_days_as_the_viewer_moved_it(self):
        pid, imp = self._one_glucose("2025-03-15T04:30:00Z")
        send = {"imp": imp, "test": "Glucose", "unit": "mg/dL", "t": "2025-03-15T04:30:00Z", "value": "95", "day": "2025-03-01"}
        for days, mins in ((40, 0), (-14, 5000), (10 ** 9, 0)):   # not the day it says
            r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={**send, "days": days, "mins": mins}, headers=H)
            self.assertEqual(r.status_code, 400, r.text)
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={**send, "days": -14, "mins": 60}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        data = self._assembled(pid)
        self.assertEqual(crossmatch.lab_faults(data), [])
        self.assertEqual({e["t"] for e in data["events"]} | {data["labs"][0]["pts"][0][0]}, {"2025-03-01T05:30:00Z"}, "its lab day with it")
        (e,) = data["edits"]
        self.assertEqual((e["value"]["day"], e["value"]["days"], e["value"]["mins"]), ("2025-03-01", -14, 60))
        # fixed again, counted from its imported day
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={"edit": e["id"], "day": "2025-03-10", "days": -5, "mins": 0}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self._assembled(pid)["labs"][0]["pts"][0][0], "2025-03-10T04:30:00Z")

    def test_a_move_over_a_clock_change_never_stops_the_records_loading(self):
        """The lab day or lab event kept with a bare day, or a time that reads as none, moves with its result by the day."""
        t, day = "2025-01-15T04:30:00Z", "2025-01-15"
        for item, day_t in ((t, day), (day, day), (day, t), ("2025-01-15T04", day), ("2025-01-15T0430Z", "2025-01-15T04:3"),
                            ("2025-01-15T24:61:00Z", "2025-01-15 04:30"), ("2025-01-15Tnoon, or so", "2025-01-15T04:30:00.5+00:00")):
            with self.subTest(item=item, day_t=day_t):
                pid, imp = self._one_glucose(t, item, day_t)
                r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", json={
                    "imp": imp, "test": "Glucose", "unit": "mg/dL", "t": t, "value": "95", "day": "2025-07-01", "days": 168, "mins": -60}, headers=H)
                self.assertEqual(r.status_code, 201, r.text[:200])
                self.assertEqual(self.robin.get(f"/api/profiles/{pid}/data").status_code, 200)
                data = self._assembled(pid)
                self.assertEqual(crossmatch.lab_faults(data), [])
                self.assertEqual(data["labs"][0]["pts"][0][0], "2025-07-02T03:30:00Z")
                self.assertEqual({e["t"][:10] for e in data["events"]}, {"2025-07-02"})

    def test_a_date_fix_that_reads_as_none_is_listed_not_found(self):
        for value in ([], "x", 7, {}, {"day": "2025-03-01"}, {"day": "2025-03-01", "days": "3"}, {"day": "2025-03-01", "days": 10 ** 9},
                      {"day": "2025-03-01", "days": 3_900_000}, {"day": "2025-03-01", "days": -900_000, "mins": 60, "was": "?"}):
            with self.subTest(value=value):
                pid, _ = self._one_glucose("2025-01-15T04:30:00Z")
                db = dbm.connect()
                with dbm.transaction(db):
                    key = crossmatch.result_key(records.assemble(db, pid)["labs"][0], 0)
                    edits._insert(db, pid, None, "result_day", key, value)
                    records._bump(db, pid)
                db.close()
                self.assertEqual(self.robin.get(f"/api/profiles/{pid}/data").status_code, 200)
                data = self._assembled(pid)
                self.assertEqual([x["found"] for x in data["edits"]], [False])
                self.assertEqual(data["labs"][0]["pts"][0][0], "2025-01-15T04:30:00Z")

    def test_a_loaded_exports_date_fix_says_how_far(self):
        pid, imp = self._one_glucose("2025-03-15T04:30:00Z")
        self._move_glucose(pid, imp, "2025-03-15T04:30:00Z", "2025-03-01")
        db = dbm.connect()
        data = export.plan(db, pid)["data"]
        db.close()
        export.check_parts(data)
        for wrong in ({"days": None}, {"days": "3"}, {"days": True}, {"days": 10 ** 9}, {"mins": 5000}):
            bad = json.loads(json.dumps(data))
            bad["corrections"]["edits"][0]["value"].update(wrong)
            with self.assertRaises(ValueError, msg=wrong):
                export.check_parts(bad)
        for was in (None, "2025-03-15", {}, {"t": None}, {"t": 5}, {"t": "last spring"}, {"t": "2025-13-45T04:30:00Z"}, {"t": "0001-01-02T04:30:00Z"}):
            bad = json.loads(json.dumps(data))   # (the last: a day it can't be moved to)
            bad["corrections"]["edits"][0]["value"]["was"] = was
            with self.assertRaisesRegex(ValueError, "it doesn't say when the result was", msg=was):
                export.check_parts(bad)

    def test_an_import_linked_in_its_review_to_a_moved_result_stays_linked(self):
        pid, a, b = self._two_sources(day="2025-03-02")
        eid = self._move_glucose(pid, a, "2025-03-02T08:00:00", "2025-03-14")
        db = dbm.connect()
        labs = [{"name": "Glucose", "unit": "mg/dL", "key": "s:third", "pts": [["2025-03-14T08:00:00", 95, 70, 99, "", "95", "lab"]]}]
        (x,) = [x for x in crossmatch.for_preview(db, pid, {"labs": labs}, {}) if x["other"]["imp"] == a]
        db.close()
        self.assertIn("2025-03-02T08:00:00", x["other_key"], "kept by the result as imported")
        self._undo(pid, "edits", eid)

    def test_z_corrections_json_moves_once(self):   # last: it changes what the build shows
        db = dbm.connect()
        self.assertIsNone(dbm.meta_get(db, edits.MIGRATED), "nothing to move while there's no corrections.json")
        with open(CORR, "w", encoding="utf-8") as f:
            json.dump({"milestones": [{"date": "2026-01-15", "label": "Diagnosis"}],
                       "not_hospital_stays": [{"date": "2026-03-01", "org": "Example Health", "title": "Outpatient CT",
                                               "why": "Coded as inpatient"},
                                              {"date": "2026-06-01", "org": "", "why": "No such stay in these records"}]}, f)
        self.assertEqual(edits.migrate_corrections(db), 4)
        self.assertIsNone(edits.migrate_corrections(db), "only once")
        acts = [r[0] for r in db.execute("SELECT action FROM edits WHERE profile_id=? ORDER BY id", (self.pid,))]
        self.assertEqual(acts, ["not_stay", "rename", "merge", "not_stay"])
        db.close()
        d = self.data()
        ct = self.ev("Outpatient CT", d)   # one visit, as build.py's correction used to leave it
        self.assertEqual(ct["k"], "visit")
        self.assertFalse(by_title(d, "Hospital admission") or by_title(d, "Hospital stay · Example Health"))
        self.assertEqual(d["details"][str(ct["id"])]["who"], "Dr. Example")
        self.assertFalse([e for e in d["events"] if e["k"] == "stay"])
        self.assertEqual([x["found"] for x in d["edits"]], [True, True, True, False])
        self.assertEqual(d["edits"][3]["was"], {"k": "stay", "t": "2026-06-01", "title": "Hospital stay"})
        self.assertEqual(self.ev("Outpatient CT", self.rebuild())["k"], "visit")


with open(os.path.join(ROOT, "www", "js", "drawer.js"), encoding="utf-8") as f:
    DRAWER = f.read()


def drawer_js(*names):
    """The named functions of www/js/drawer.js (its other parts need the page), as code."""
    return "".join(re.search(rf"^(?:function {n}\(.*?^\}}|const {n} = [^\n]*)\n", DRAWER, re.S | re.M).group(0) for n in names)


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails (as test_store_span)
class FixTheDateOnThePage(unittest.TestCase):
    """(needs-a-look 8, #1671) Which result a drawer row's Fix the date… moves, as the page works it out (drawer.js)."""

    def moves(self, labs, events, zone="America/New_York"):
        """For each event ({"t", "imp", "rows"}), the time of the result each of its rows' Fix the date… would move, or None."""
        pre = drawer_js("rowSaid", "rowResult") + "var DATA = {labs: %s};" % json.dumps(labs)
        return page_js("(useDates(%s), DATA.labs.forEach(s => (s.pts || []).forEach(p => { p.ts = zParse(p[0]); })),"
                       " %s.map(e => e.rows.map((_, i) => rowResult({rows: e.rows, series: e.series, rowsFrom: e.rowsFrom}, i, {...e, ts: zParse(e.t)})?.p[0] ?? null)))"
                       % (json.dumps(zone), json.dumps(events)), ["dates.js", "ranges.js"], pre)

    def test_two_equal_draws_in_a_day_each_move_their_own(self):
        glucose = {"name": "Glucose", "unit": "mg/dL", "imp": 1, "txt": [],
                   "pts": [["2025-03-14T08:00:00", 95, 70, 99, "", "95"], ["2025-03-14T20:00:00", 95, 70, 99, "", "95"]]}
        culture = {"name": "Culture", "unit": "", "imp": 1, "pts": [],
                   "txt": [["2025-03-14T08:00:00", "Negative"], ["2025-03-14T20:00:00", "Negative"]]}
        rows = [["Glucose", "95", "mg/dL", "70-99", ""], ["Culture", "Negative", "", "", ""]]
        got = self.moves([glucose, culture], [{"t": f"2025-03-14T{h}:00:00", "imp": 1, "rows": rows} for h in ("08", "20")])
        self.assertEqual(got, [["2025-03-14T08:00:00"] * 2, ["2025-03-14T20:00:00"] * 2])

    def test_the_box_starts_from_the_time_as_shown(self):   # (a UTC time's own digits are another hour, or day, in New York)
        got = page_js("(useDates('America/New_York'), ['2025-03-15T04:30:00Z', '2025-03-15T08:00:00', 'soon'].map(t => shownAt(zParse(t))))",
                      ["dates.js", "ranges.js"], drawer_js("shownAt"))
        self.assertEqual(got, ["2025-03-15T00:30", "2025-03-15T08:00", ""])

    def test_a_merge_that_hides_a_document_says_so(self):
        x = {"action": "merge", "was": {"title": "Visit"}, "other": {"title": "Letter"}, "value": {}}
        got = page_js("[describeEdit(%s), describeEdit(%s)]" % (json.dumps(x), json.dumps({**x, "hides": True})), [], drawer_js("quoted", "describeEdit"))
        self.assertEqual(got, ["“Letter” merged into “Visit”", "“Letter” merged into “Visit” · its document isn't shown; Undo brings it back"])

    def test_two_draws_on_one_day_each_count_their_own(self):
        """Fix date can put two of an import's draws on one day: a result marked with its own (onDraw) is that one's badge's
        alone, whatever else has its test, one brought twice (joinSeries) each copy's own, a hidden one's none."""
        t = "2025-09-15T08:00:00"
        series = [{"name": "Glucose", "unit": "mg/dL", "imp": 1, "pts": [[t, 95, None, None, "", "95"], [t, 88, None, None, "", "88"], [t, 70, None, None, "", "70"]],
                   "onDraw": {"0": 11, "1": 12, "2": 0}, "unlisted": {"2": 1}},
                  {"name": "Glucose", "unit": "mg/dL", "imp": 2, "pts": [[t, 95, None, None, "", "95"]], "onDraw": {"0": 21}}]
        with open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8") as f:
            lab_draws = re.search(r"^function labDraws\(.*?^\}\n", f.read(), re.S | re.M).group(0)
        draws = [{"id": i, "imp": m, "ts": 0, "at": [0], "items": [[0, m]], "folded": []} for i, m in ((11, 1), (12, 1), (21, 2), (22, 2))]
        got = page_js("(S => (S.forEach(s => s.pts.forEach(p => { p.ts = 0; })), [...labDraws(%s, joinSeries(S), p => p.ts, () => 'd')]"
                      ".map(([id, ps]) => [id, ps.map(([, p]) => p[5])])))(%s)" % (json.dumps(draws), json.dumps(series)), ["same.js"], lab_draws)
        self.assertEqual(got, [[11, ["95"]], [12, ["88"]], [21, ["95"]], [22, []]])

    def test_a_row_never_moves_another_days_or_another_value(self):
        culture = {"name": "Culture", "unit": "", "imp": 1, "pts": [], "txt": [["2025-06-14T15:00:00+00:00", "Negative"]]}
        # (in New York the row's day reads June 14, as the other draw's)
        self.assertEqual(self.moves([culture], [{"t": "2025-06-15T03:00:00+00:00", "imp": 1, "rows": [["Culture", "Negative"]]}]), [[None]])
        glucose = {"name": "Glucose", "unit": "mg/dL", "imp": 1, "txt": [], "pts": [["2025-03-14T08:00:00", 95, 70, 99, "", "95"]]}
        self.assertEqual(self.moves([glucose], [{"t": "2025-03-14T08:00:00", "imp": 1, "rows": [["Glucose", "101", "mg/dL"]]}]), [[None]])

    def test_a_row_that_may_be_either_of_two_offers_none(self):
        glucose = {"name": "Glucose", "unit": "mg/dL", "imp": 1, "txt": [],
                   "pts": [["2025-03-14T08:00:00", 95, 70, 99, "", "95"], ["2025-03-14T20:00:00", 95, 70, 99, "", "95"]]}
        self.assertEqual(self.moves([glucose], [{"t": "2025-03-14T00:00:00", "imp": 1, "rows": [["Glucose", "95", "mg/dL"]]}]), [[None]])

    def test_the_one_result_with_the_value_whatever_its_time_or_the_one_with_the_unit(self):
        hgb = {"name": "Hemoglobin", "unit": "g/dL", "imp": 1, "txt": [], "pts": [["2025-03-14T08:15:00", 14.2, None, None, "", "14.2"]]}
        score = [{"name": "Score", "unit": u, "imp": 1, "txt": [], "pts": [["2025-03-14T08:00:00" + ("" if u else "Z"), 7, None, None, "", "7"]]} for u in ("", "pts")]
        self.assertEqual(self.moves([hgb, *score], [{"t": "2025-03-14T08:00:00", "imp": 1,
                                                     "rows": [["Hemoglobin", "14.2", "g/dL"], ["Score", "7", "pts"], ["Score", "7", ""]]}]),
                         [["2025-03-14T08:15:00", "2025-03-14T08:00:00", "2025-03-14T08:00:00Z"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
