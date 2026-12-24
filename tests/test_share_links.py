#!/usr/bin/env python3
"""Share links (server/share_links.py, server/routes_share_links.py, issue #47): a link shows only the sections, labs
and date range its owner chose, and nothing else (no documents, no report text, no other section or profile); it is
read-only; only its token's hash is stored, with its name and scope encrypted; it stops working when it expires, when
it's revoked, or when its maker stops being an owner; anything refused is the same bare 404; viewers get no cookie
and theirs are ignored; views are throttled; every view is logged in the profile's activity without the token; only
owners make, list and revoke links. Fictional data only.

  python3 tests/test_share_links.py
"""
import json, os, re, sys, tempfile, types, unittest
from datetime import date, datetime, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-share-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

import logging, shutil   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crypto, db as dbm, edits, main, measures, medications, profiles as prof, records, settings, share_links   # noqa: E402
import given   # noqa: E402  (#1158: a setting as the app holds it)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle",
      "ash": "willow kettle amber stone", "zed": "a stranger to every profile"}
TODAY = date.today()
D = lambda n: (TODAY + timedelta(days=n)).isoformat()

# a fictional person: visits inside and outside the range, two labs, a medication, a procedure, claims, appointments
DATA = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
        "events": [{"id": 1, "t": D(-30) + "T09:00:00", "k": "visit", "title": "Annual physical", "sub": "Dr. Fictional Example"},
                   {"id": 2, "t": D(-400), "k": "visit", "title": "Long-ago visit OLDVISIT", "sub": ""},
                   {"id": 3, "t": D(-60), "k": "procedure", "title": "Fictional colonoscopy", "sub": ""},
                   {"id": 4, "t": D(-90), "k": "med", "title": "Examplecillin 250 mg", "sub": ""},
                   {"id": 5, "t": D(-20), "k": "imaging", "title": "Chest X-ray", "sub": ""},
                   {"id": 6, "t": D(-10), "k": "visit", "title": "Hidden visit HIDDENVISIT", "sub": "", "hidden": True}],
        "details": {"3": {"text": "REPORTTEXT the full report of the procedure"}, "4": {"instructions": "Take one daily", "status": "active"},
                    "1": {"note": "DETAILNOTE private visit note"}},
        "costs": [{"id": 1, "d": D(-30), "billed": 200.0, "paid": 150.0, "owe": 50.0, "title": "Office visit CLAIMTITLE", "prov": "Riverside Clinic"}],
        "labs": [{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 2, "txt": [],
                  "pts": [[D(-30) + "T08:00:00", 11.1, 12, 16, "L"], [D(-400) + "T08:00:00", 13.5, 12, 16, ""]]},
                 {"name": "SodiumSECRET", "unit": "mmol/L", "panel": "BMP", "n": 1, "txt": [], "pts": [[D(-30) + "T08:00:00", 140, 135, 145, ""]]}],
        "upcoming": [{"t": D(12) + "T10:30:00", "title": "Follow-up visit", "who": "Dr. Fictional Example", "where": "Riverside Clinic"},
                     {"t": D(-3), "title": "Already happened PASTAPPT", "who": "", "where": ""}]}


# #225: a fictional phone's readings, in the watch summary's shape (watch/receiver.py)
U = lambda n, h: f"{D(n)}T{h:02d}:00:00+00:00"
PHONE = {"tz": "UTC", "exercise": [], "metrics": [
    {"key": "spo2_avg", "unit": "%", "pts": [[D(-10), 97.2], [D(-1), 96.0]]},
    {"key": "glucose_meter", "unit": "mg/dL", "pts": [[D(-4) + "T07:12", 104.0]]},
    *({"key": "glucose_" + k, "unit": "", "pts": [[D(-5), v]]} for k, v in (("avg", 131.0), ("min", 62.0), ("max", 212.0), ("n", 288),
                                                                          ("hours", 24.0), ("lt54", 0.0), ("lt70", 4.0), ("in", 78.0), ("gt180", 18.0)))],
    "bp_readings": [[U(-40, 8), 150, 95, 70, "Fictional cuff", "Health Connect"], [U(-9, 8), 132, 84, 68, "Fictional cuff", "Health Connect"],
                    [U(-2, 20), 126, 80, None, None, "Apple Health"]],
    "temp_readings": [[U(-8, 7), 37.4, None, "Health Connect"]],
    "ecg": [{"key": "ecg:0123456789abcdef", "type": "ecg", "start": U(-6, 10), "classification": "Sinus Rhythm", "avg_hr": 72}]}

# #232: glucose and blood oxygen typed in at home (#224: local wall times, glucose in mg/dL with a meal note), beside the
# phone's daily blood oxygen; one glucose the phone's meter sent too
TYPED = {"tz": "America/New_York", "exercise": [], "metrics": [
    {"key": "spo2_avg", "unit": "%", "pts": [[D(-8), 96.5]]}, {"key": "spo2_min", "unit": "%", "pts": [[D(-8), 93.0]]},
    {"key": "glucose_meter", "unit": "mg/dL", "pts": [[D(-6) + "T07:12", 99.0]]}],
    "glucose_readings": [[D(-6) + "T07:12:00", 99.0, None, "Typed in", None], [D(-5) + "T07:45:00", 104.49, None, "Typed in", "before"],
                         [D(-30) + "T08:00:00", 140.0, None, "Typed in", "after"]],
    "spo2_readings": [[D(-4) + "T08:05:00", 97, None, "Typed in"], [D(-40) + "T08:05:00", 91, None, "Typed in"]]}


# #581: a profile with each kind of source: a device's and an app's readings, one at a time, an ECG's and a notification's
# device, a phone's dose with its app and amount, a CGM's day; stays transferred between hospitals, one told from
# inpatient results, and a pharmacy claim (its service the medicine)
SOURCES = {"tz": "UTC", "exercise": [], "metrics": [
    {"key": "spo2_avg", "unit": "%", "pts": [[D(-10), 97.2]]}, {"key": "spo2_min", "unit": "%", "pts": [[D(-10), 92.0]]},
    {"key": "glucose_meter", "unit": "mg/dL", "pts": [[D(-4) + "T07:12", 104.0]]},
    *({"key": "glucose_" + k, "unit": "", "pts": [[D(-5), v]]} for k, v in (("avg", 131.0), ("min", 62.0), ("max", 212.0), ("n", 288),
                                                                          ("hours", 23.5), ("lt54", 0.0), ("lt70", 4.0), ("in", 78.0), ("gt180", 18.0))),
    {"key": "steps", "unit": "count", "pts": [[D(-6), 9400], [D(-5), 4100]]},   # each day's count from the phone (#298)
    # #719: the CGM day's readings by whole mg/dL (glucose.py): 12 at 62, 200 at 120, 76 at 190, for a CGM target
    {"key": "glucose_dist", "unit": "readings", "pts": [[D(-5), [62, 12, *[0] * 57, 200, *[0] * 69, 76]]]}],
    "bp_readings": [[U(-9, 8), 132, 84, 68, "Fictional cuff", "Health Connect"], [D(-2) + "T20:00:00", 126, 80, None, None, "Typed in"]],
    "temp_readings": [[U(-8, 7), 37.4, "Fictional thermometer", "Health Connect"]],
    "spo2_readings": [[U(-4, 8), 95, "FICTIONAL-OXIMETER-X1", "Health Connect"], [D(-3) + "T09:00:00", 97, None, "Typed in"]],
    "glucose_readings": [[D(-6) + "T07:45:00", 104.0, None, "Typed in", "before"]],
    "ecg": [{"key": "ecg:0123456789abcdef", "type": "ecg", "start": U(-6, 10), "classification": "Sinus Rhythm", "avg_hr": 72,
             "device": "FICTIONAL-WATCH-DEVICE"},
            {"key": "rhythm:0123456789abcdee", "type": "irregular_rhythm", "start": U(-7, 3), "end": U(-7, 4), "device": "FICTIONAL-WATCH-DEVICE"}],
    "med_doses": [[U(-5, 9), "Fictionalol 10 mg tablet", "taken", 2, "FICTIONAL-UNITS", "FICTIONAL-APP"]]}
# #650: its targets, a steps target among them (#298), against each day's count from the phone (SOURCES' steps); and a
# CGM target (#719), against its CGM day
SOURCES_TARGETS = {"bp": {"sysHigh": 130, "diaHigh": 80, "by": "Dr. Fictional Example"}, "steps": {"low": 8000, "by": "Dr. Fictional Example"},
                   "cgm": {"low": 70, "high": 140, "unit": "mg/dL", "by": "Dr. Fictional Example"}}
SOURCES_DATA = {"events": [
    {"id": 1, "t": D(-15) + "T00:00:00", "end": D(-12) + "T23:59:00", "k": "stay", "title": "Hospital stay · Fictional General",
     "sub": "Ward 5 · 3 nights · transferred to Other Fictional Hospital"},
    {"id": 2, "t": D(-12) + "T00:00:00", "end": D(-10) + "T23:59:00", "k": "stay", "title": "Hospital stay · Other Fictional Hospital",
     "sub": "2 nights · transferred from Fictional General"},
    {"id": 3, "t": D(-50) + "T00:00:00", "end": D(-48) + "T23:59:00", "k": "stay", "title": "Hospital stay",
     "sub": f"Admitted {D(-50)} · last inpatient result {D(-48)}"},
    {"id": 4, "t": D(-25) + "T09:00:00", "k": "med", "title": "Fictionalol 10 mg tablet"}],
    "labs": [], "details": {"4": {"instructions": "Once daily", "status": "Active"}},
    "costs": [{"id": 4, "d": D(-25), "billed": 40.0, "paid": 30.0, "owe": 10.0, "kind": "pharmacy", "cat": "Pharmacy",
               "title": "Fictionalol 10 mg tablet", "prov": "Fictional Corner Pharmacy"}]}

def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def client():
    return TestClient(main.app, base_url="http://testserver")


class ShareLinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin Example (fictional)", owner_id=cls.uid["robin"])
        cls.other = prof.create_profile(db, "Another (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["lee"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (cls.uid["ash"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "dataset")
            records.store(db, cls.other, {**DATA, "events": [{"id": 1, "t": D(-5), "k": "visit", "title": "OTHERPROFILE visit", "sub": ""}],
                                          "labs": [], "costs": [], "upcoming": []}, "dataset")
        db.close()
        cls.c = {}
        for n in PW:
            c = client()
            r = c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c
        r = cls.c["robin"].post(f"/api/profiles/{cls.pid}/journal", json={"kind": "symptom", "t": D(-15), "title": "Headache",
                                                                          "severity": 4, "note": "JOURNALNOTE after lunch"}, headers=H)
        assert r.status_code == 201, r.text
        r = cls.c["robin"].post(f"/api/profiles/{cls.pid}/journal", json={"kind": "side_effect", "t": D(-16), "title": "Nausea",
                                                                          "severity": 3, "med": "Examplecillin 250 mg"}, headers=H)
        assert r.status_code == 201, r.text

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    def setUp(self):
        share_links.throttle._fails.clear()

    def make(self, who="robin", pid=None, status=200, **body):
        body = {"sections": ["visits"], **body}
        r = self.c[who].post(f"/api/profiles/{pid or self.pid}/links", json=body, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        if status != 200:
            return r
        j = r.json()
        self.assertTrue(j["path"].startswith("share.html#"))
        return j["path"].split("#", 1)[1], j["link"]

    def view(self, token, status=200, c=None):
        r = (c or client()).post("/api/share/view", json={"token": token}, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r

    def assert_bare(self, r):
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.text, "Not found.\n")
        self.assertTrue(r.headers["content-type"].startswith("text/plain"))
        self.assertNotIn("set-cookie", r.headers)

    def test_made_at_the_public_address_where_one_is_set(self):   # #1009
        """A link is given at the public address where one is set (the first https:// one of PUBLIC_ORIGINS by name,
        else the first), as "base" beside its path, which the page makes the link from in place of its own address;
        without one, none, and the page uses its own, as before. Read at each link: set or changed, it applies at once."""
        from unittest import mock
        with given.settings(PUBLIC_ORIGINS="https://records.example.org"):
            self.assertEqual(self.c["robin"].get(f"/api/profiles/{self.pid}/links").json()["base"], "https://records.example.org/", "the form knows it beforehand")
        with given.settings(PUBLIC_ORIGINS=""):
            self.assertNotIn("base", self.c["robin"].get(f"/api/profiles/{self.pid}/links").json())
            r = self.c["robin"].post(f"/api/profiles/{self.pid}/links", json={"sections": ["visits"]}, headers=H).json()
            self.assertNotIn("base", r)
        for origins, base in (("http://sanguity.lan:8730, https://health.example.test, https://zz-second.example.test", "https://health.example.test/"),
                              ("http://sanguity.lan:8730", "http://sanguity.lan:8730/")):
            with given.settings(PUBLIC_ORIGINS=origins):
                r = self.c["robin"].post(f"/api/profiles/{self.pid}/links", json={"sections": ["visits"]}, headers=H).json()
                self.assertEqual((r["base"], r["path"][:11]), (base, "share.html#"))
                self.view(r["path"].split("#", 1)[1])   # the same link, wherever it's opened

    # ---------------------------------------------------------------- what a link shows

    def test_a_merged_visit_says_nothing_of_one_outside_the_dates(self):
        """A visit with no clinician or clinic of its own shows those of the one merged into it, but on a link only where
        that one's own day is in the link's dates; one merged into that one before, by its own day."""
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = prof.create_profile(db, "Merged visits (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, {"events": [
                {"id": 1, "t": D(-5) + "T10:00:00", "k": "visit", "title": "Clinic visit", "sub": ""},
                {"id": 2, "t": D(-4) + "T10:00:00", "k": "visit", "title": "Visit two", "sub": ""},
                {"id": 3, "t": D(-2) + "T10:00:00", "k": "visit", "title": "Visit three", "sub": "Dr. OUTSIDE (fictional)"}],
                "labs": [], "costs": [], "details": {}}, "dataset")
        ids = {e["title"]: e["id"] for e in json.loads(records.served(db, pid))["events"]}
        visits = lambda **dates: [(v["title"], v["sub"]) for v in self.view(self.make(pid=pid, **dates)[0]).json()["visits"]]   # noqa: E731
        for a, b in (("Visit two", "Visit three"), ("Clinic visit", "Visit two")):
            with dbm.transaction(db):
                edits.add(db, pid, self.uid["robin"], "merge", ids[a], other_id=ids[b])
        self.assertEqual(visits(), [("Clinic visit", "Dr. OUTSIDE (fictional)")])
        self.assertEqual(visits(**{"from": D(-6), "to": D(-2)}), [("Clinic visit", "Dr. OUTSIDE (fictional)")])
        self.assertEqual(visits(**{"from": D(-6), "to": D(-3)}), [("Clinic visit", "")], "its own day is after the link's dates")

    def test_only_the_chosen_sections_labs_and_range(self):
        token, link = self.make(label="Dr. Rivera", sections=["visits", "results", "procedures"], labs=["Hemoglobin"],
                                **{"from": D(-100), "to": D(0)})
        self.assertEqual(link["state"], "active")
        r = self.view(token)
        j = r.json()
        self.assertEqual(j["profile"], "Robin Example (fictional)")
        self.assertEqual([s["id"] for s in j["sections"]], ["visits", "results", "procedures"])
        for k in ("medications", "costs", "journal", "appointments", "events", "details", "labs", "imports", "documents"):
            self.assertNotIn(k, j)
        self.assertEqual([v["title"] for v in j["visits"]], ["Annual physical"])
        self.assertEqual(j["visits"][0]["sub"], "Dr. Fictional Example")
        self.assertEqual(sorted(p["title"] for p in j["procedures"]), ["Chest X-ray", "Fictional colonoscopy"])
        self.assertEqual([s["name"] for s in j["results"]], ["Hemoglobin"])
        pts = j["results"][0]["results"]
        self.assertEqual(len(pts), 1, "only the result inside the range")
        self.assertEqual((pts[0]["value"], pts[0]["range"], pts[0]["flag"]), ("11.1", "12–16", "Low"))
        for word in ("OLDVISIT", "HIDDENVISIT", "SodiumSECRET", "REPORTTEXT", "DETAILNOTE", "CLAIMTITLE", "Examplecillin",
                     "JOURNALNOTE", "Follow-up", "OTHERPROFILE", "Dr. Rivera", token):
            self.assertNotIn(word, r.text)

    def test_every_section(self):
        token, _ = self.make(sections=list(share_links.SECTION_IDS), **{"from": D(-100)})
        j = self.view(token).json()
        self.assertEqual(j["medications"], [{"name": "Examplecillin 250 mg", "instructions": "Take one daily", "since": D(-90),
                                             "until": None, "status": "active"}])
        self.assertEqual([a["title"] for a in j["appointments"]], ["Follow-up visit"], "only appointments from today on")
        self.assertEqual(j["journal"][0]["note"], "JOURNALNOTE after lunch")
        self.assertNotIn("by", j["journal"][0], "not who wrote it")
        self.assertNotIn("med", j["journal"][0], "a symptom with no medication: none sent")
        self.assertEqual((j["journal"][1]["kind"], j["journal"][1]["med"]), ("side_effect", "Examplecillin 250 mg"),
                         "a side effect's medication, which it's about (#518)")
        self.assertEqual(j["costs"][0]["owe"], 50.0)
        self.assertEqual(sorted(s["name"] for s in j["results"]), ["Hemoglobin", "SodiumSECRET"], "no labs picked: every lab")
        self.assertNotIn("REPORTTEXT", json.dumps(j))
        self.assertNotIn("DETAILNOTE", json.dumps(j))

    def test_a_typed_strength_is_sent(self):   # #1358
        """A medication typed in with a strength ("10 mg") shows it on the share page, as the app's drawer does (it
        was left out: the own entry's name is the name alone). A change of strength to a record's listing too. One
        with none sends no strength, and nothing else of the entry (route, note, prescriber) goes with it."""
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Strength (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        p, c = f"/api/profiles/{pid}", self.c["robin"]
        for body in ({"name": "Lisinopril", "strength": "10 mg", "dose": "1 tablet once a day", "start": D(-20),
                      "route": "ROUTESECRET", "note": "NOTESECRET", "prescriber": "PRESCRIBERSECRET"},
                     {"name": "Plainmed", "dose": "As needed", "start": D(-10)}):
            r = c.post(p + "/medications/own", headers=H, json=body)
            self.assertEqual(r.status_code, 201, r.text)
        token, _ = self.make(pid=pid, sections=["medications"])
        r = self.view(token)
        meds = {m["name"]: m for m in r.json()["medications"]}
        self.assertEqual(meds["Lisinopril"].get("strength"), "10 mg")
        self.assertEqual(meds["Lisinopril"]["instructions"], "1 tablet once a day")
        self.assertNotIn("strength", meds["Plainmed"], "none typed: none sent")
        for word in ("ROUTESECRET", "NOTESECRET", "PRESCRIBERSECRET"):
            self.assertNotIn(word, r.text)

    def test_a_medicine_no_longer_listed_has_the_day_it_was(self):
        """One last on an earlier visit's list goes to that day, said in its status: a link from a later day has none of it.
        Beside a strength still listed, that one alone is shared."""
        last, med = "Last on a visit's list " + D(-30), lambda i, n, t, status: ({"id": i, "t": D(n), "k": "med", "title": t}, {"type": "med", "instructions": "1 daily", "status": status})
        rows = [med("a", -90, "Fictorin 5 mg tablet", last), med("b", -90, "Examplol 5 mg tablet", "Active"), med("c", -60, "Examplol 10 mg tablet", last)]
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Last listed (fictional)", owner_id=self.uid["robin"])
            with dbm.transaction(db):
                records.store(db, pid, {"events": [e for e, _ in rows], "details": {e["id"]: d for e, d in rows}}, "upload")
        finally:
            db.close()
        shared = lambda **more: [(m["name"], m["since"], m["until"], m["status"]) for m in self.view(self.make(pid=pid, sections=["medications"], **more)[0]).json()["medications"]]   # noqa: E731
        self.assertEqual(shared(), [("Examplol 5 mg tablet", D(-90), None, "Active"), ("Fictorin 5 mg tablet", D(-90), D(-30), last)])
        self.assertEqual(shared(**{"from": D(-40)})[1:], [("Fictorin 5 mg tablet", D(-90), D(-30), last)])
        self.assertEqual(shared(**{"from": D(-20)}), [("Examplol 5 mg tablet", D(-90), None, "Active")])

    def records_of(self, name, data):
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, name, owner_id=self.uid["robin"])
            with dbm.transaction(db):
                records.store(db, pid, data, "dataset")
        finally:
            db.close()
        return pid

    def test_a_link_that_ends_on_a_day_shows_medications_as_they_were_then(self):
        """Its dose, strength and status by the last day chosen; a stop, a status or a listing after it isn't sent.
        One given again unchanged since keeps the status it had by then. Without a last day, each as it is now."""
        meds = {1: ("Changedol 10 mg tablet", -200, {"instructions": "One daily", "status": "Active"}),
                2: ("Changedol 40 mg tablet", -20, {"instructions": "LATERDOSE four daily", "status": "Stopped", "end": D(-10)}),
                3: ("Stoppedol 5 mg", -200, {"instructions": "At night", "status": "Completed", "end": D(-20)}),
                4: ("Againol 5 mg", -200, {"instructions": "Weekly", "status": "Active"}),
                5: ("Againol 5 mg", -20, {"instructions": "Weekly", "status": "Stopped", "end": D(-15)}),
                6: ("Endedol 5 mg", -200, {"instructions": "At noon", "status": "Stopped", "end": D(-60)}),
                7: ("Laterol 5 mg", -20, {"instructions": "Daily", "status": "Active"}),
                8: ("Longagol 5 mg", -300, {"instructions": "Daily", "status": "Stopped", "end": D(-250)}),
                9: ("Longagol 5 mg", -20, {"instructions": "Daily", "status": "Active"})}
        pid = self.records_of("As it was (fictional)", {
            **DATA, "labs": [], "costs": [], "upcoming": [],
            "events": [{"id": i, "t": D(n), "k": "med", "title": t, "sub": ""} for i, (t, n, _) in meds.items()],
            "details": {str(i): d for i, (_, _, d) in meds.items()}})
        p, c = f"/api/profiles/{pid}", self.c["robin"]
        r = c.post(p + "/medications/own", headers=H, json={"name": "Typedol", "strength": "10 mg", "dose": "One", "start": D(-100),
                                                            "stop": D(-20), "status": "Stopped"})
        self.assertEqual(r.status_code, 201, r.text)
        got = lambda **span: [tuple(m.get(k) for k in ("name", "strength", "instructions", "since", "until", "status")) for m in
                              self.view(self.make(pid=pid, sections=["medications"], **span)[0]).json()["medications"]]
        self.assertEqual(got(**{"from": D(-150), "to": D(-50)}), [
            ("Againol 5 mg", None, "Weekly", D(-200), None, "Active"),
            ("Changedol 10 mg tablet", None, "One daily", D(-200), None, "Active"),
            ("Endedol 5 mg", None, "At noon", D(-200), D(-60), "Stopped"),
            ("Stoppedol 5 mg", None, "At night", D(-200), None, ""),
            ("Typedol", "10 mg", "One", D(-100), None, "")])
        self.assertEqual(got(**{"from": D(-150)}), [
            ("Againol 5 mg", None, "Weekly", D(-200), D(-15), "Stopped"),
            ("Changedol 10 mg tablet", None, "One daily", D(-200), None, "Active"),
            ("Endedol 5 mg", None, "At noon", D(-200), D(-60), "Stopped"),
            ("Laterol 5 mg", None, "Daily", D(-20), None, "Active"),
            ("Longagol 5 mg", None, "Daily", D(-300), None, "Active"),
            ("Stoppedol 5 mg", None, "At night", D(-200), D(-20), "Completed"),
            ("Typedol", "10 mg", "One", D(-100), D(-20), "Stopped")])

    def test_each_strength_is_as_it_was_on_the_links_last_day(self):
        """Several strengths of one medication at once, each by itself: which were listed by then, the day each was, its end,
        status and instructions, and the sentence about them only where more than one ran on that day. Nothing says a later
        day. Without a last day, as the app shows them now."""
        last = lambda n: "Last on a visit's list " + D(n)   # noqa: E731
        both = lambda *days: [(f"Testol {mg} mg tablet", f"{mg} mg daily", D(n), None, "Active", D(seen), True) for mg, n, seen in days]   # noqa: E731
        one = lambda mg, n, until=None, status="Active", dose=None: [(f"Testol {mg} mg tablet", dose or f"{mg} mg daily", D(n), until and D(until), status, None, False)]   # noqa: E731
        for what, listings, to, want in (   # listings: (day, mg, status, end)
                ("each listed again since", [(-300, 5, "Active", None), (-290, 1, "Active", None), (-20, 5, "Active", None), (-10, 1, "Active", None)],
                 -100, both((1, -290, -290), (5, -300, -300))),
                ("each listed again by then", [(-300, 5, "Active", None), (-290, 1, "Active", None), (-120, 5, "Active", None), (-10, 1, "Active", None)],
                 -100, both((5, -120, -120), (1, -290, -290))),
                ("one stopped since, on a day given", [(-300, 5, "Active", None), (-290, 1, "Stopped", -30)], -100,
                 [(*r[:4], "" if "1 mg" in r[0] else "Active", *r[5:]) for r in both((1, -290, -290), (5, -300, -300))]),
                ("one stopped by then", [(-300, 5, "Active", None), (-290, 1, "Stopped", -150)], -100, [(*one(5, -300)[0][:5], D(-300), False)]),   # (its day, and medications.LATER)
                ("one begun since", [(-300, 5, "Active", None), (-20, 1, "Active", None)], -100, one(5, -300)),
                ("one begun on that day", [(-300, 5, "Active", None), (-100, 1, "Active", None)], -100, both((1, -100, -100), (5, -300, -300))),
                ("one no longer listed since", [(-300, 5, "Active", None), (-290, 1, last(-30), None)], -100,
                 [(*r[:4], "" if "1 mg" in r[0] else "Active", *r[5:]) for r in both((1, -290, -290), (5, -300, -300))]),
                ("one no longer listed by then", [(-300, 5, "Active", None), (-290, 1, last(-150), None)], -100, one(5, -300)),
                ("the only one, no longer listed since", [(-300, 5, last(-30), None)], -100, one(5, -300, status="")),
                ("the only one, no longer listed by then", [(-300, 5, last(-150), None)], -100, one(5, -300, -150, last(-150))),
                ("no last day, both", [(-300, 5, "Active", None), (-20, 1, "Active", None)], None, both((1, -20, -20), (5, -300, -300)))):
            with self.subTest(what):
                pid = self.records_of(f"Strengths, {what} (fictional)", {
                    **DATA, "labs": [], "costs": [], "upcoming": [],
                    "events": [{"id": i, "t": D(n), "k": "med", "title": f"Testol {mg} mg tablet", "sub": ""} for i, (n, mg, _, _) in enumerate(listings)],
                    "details": {str(i): {"instructions": f"{mg} mg daily", "status": st, **({"end": D(end)} if end else {})} for i, (_, mg, st, end) in enumerate(listings)}})
                got = self.view(self.make(pid=pid, sections=["medications"], to=to and D(to))[0]).json()["medications"]
                self.assertEqual([(m["name"], m["instructions"], m["since"], m["until"], m["status"], m.get("listed"), m.get("note") == medications.SEVERAL) for m in got], want)

    def test_a_strength_changed_on_a_later_listing_stays_off_an_earlier_day(self):
        pid = self.records_of("Changed since (fictional)", {
            **DATA, "labs": [], "costs": [], "upcoming": [],
            "events": [{"id": 1, "t": D(-200), "k": "med", "title": "Changedol", "sub": ""}, {"id": 2, "t": D(-20), "k": "med", "title": "Changedol", "sub": ""}],
            "details": {"1": {"instructions": "One daily", "status": "Active"}, "2": {"instructions": "Two daily", "status": "Active"}}})
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                medications._save(db, pid, {"id": self.uid["robin"], "username": "robin"}, {"key": "changedol", "strength": "77 mg", "dose": "LATERDOSE"})
        finally:
            db.close()
        for to, want in ((D(-50), (None, "One daily")), (None, ("77 mg", "LATERDOSE"))):
            m = self.view(self.make(pid=pid, sections=["medications"], to=to)[0]).json()["medications"]
            self.assertEqual([(x.get("strength"), x["instructions"]) for x in m], [want])

    def changed_med(self, pid, saved=None, **fields):
        """A change saved in the app's form for the only medication of pid, the rest of the form as it opened (saved: the day)."""
        db = dbm.connect()
        try:
            m = json.loads(records.served(db, pid))["medications"][0]
            known = medications.lead(m["spans"]) if m["spans"] else {}
            r = self.c["robin"].put(f"/api/profiles/{pid}/medications/listed", headers=H, json={
                "key": m["key"], "was": medications.change_rev(db, pid, m["key"]), "name": m["name"], "dose": known.get("dose") or "",
                "start": m["start"], "stop": m.get("stop") or "", "status": known.get("status") or "", **fields})
            self.assertEqual(r.status_code, 200, r.text)
            if saved:
                at = int(datetime.fromisoformat(saved + "T12:00:00+00:00").timestamp())
                with dbm.transaction(db):
                    db.execute("UPDATE med_entries SET created=?, changed=NULL WHERE profile_id=?", (at, pid))
                records.forget(pid)
        finally:
            db.close()

    def listings(self, name, *rows, k="med"):
        """A profile whose records list these: (day, title, instructions, status, end or None)."""
        return self.records_of(name, {
            **DATA, "labs": [], "costs": [], "upcoming": [],
            "events": [{"id": i, "t": D(n), "k": k, "title": title, "sub": ""} for i, (n, title, *_) in enumerate(rows)],
            "details": {str(i): {"instructions": dose, "status": st, **({"end": D(end)} if end else {})} for i, (_, _, dose, st, end) in enumerate(rows)}})

    def meds_on(self, pid, to, *more):
        """The medications on a link of pid that ends on the day to: (name, *more, since, until, status)."""
        got = self.view(self.make(pid=pid, sections=["medications"], to=D(to))[0]).json()["medications"]
        return [tuple(m.get(x) for x in ("name", *more, "since", "until", "status")) for m in got]

    def test_one_taken_before_its_first_record_is_on_a_link_that_ends_between(self):
        """The start the person gave is by the link's last day, every record of it since."""
        def doses(pid):
            for n in (-60, -10):
                r = self.c["robin"].post(f"/api/profiles/{pid}/medications/doses", headers=H, json={"med": "laterol", "t": D(n) + "T08:00", "status": "taken"})
                self.assertIn(r.status_code, (200, 201), r.text)
        for k in ("med", "rx"):   # listed, or only filled at the pharmacy
            with self.subTest(k):
                pid = self.listings(f"Taken before, {k} (fictional)", (-20, "Laterol 5 mg tablet", "One daily", "Active", None), k=k)
                self.changed_med(pid, start=D(-200), dose="One daily", status="Active")
                self.assertEqual([m[:2] + m[3:] for m in self.meds_on(pid, -50)], [("Laterol 5 mg tablet", D(-200), "Active")])
                self.assertIsNone(self.meds_on(pid, -50)[0][2])
                self.assertEqual(self.meds_on(pid, -201), [])
                doses(pid)
                log = self.view(self.make(pid=pid, sections=["medlog"], to=D(-50))[0]).json()["medlog"]
                self.assertEqual([r[1] for r in log["rows"]], ["Laterol 5 mg tablet"])
        with self.subTest("its end since isn't said"):
            pid = self.listings("Taken before, stopped since (fictional)", (-20, "Laterol 5 mg tablet", "One daily", "Stopped", -5))
            self.changed_med(pid, start=D(-200))
            self.assertEqual(self.meds_on(pid, -50), [("Laterol 5 mg tablet", D(-200), None, "")])
        for what, again, want in (("started again", {}, (D(-180), None, "Active")), ("stopped again too", {"to": D(-100)}, (D(-180), D(-100), "Stopped")),
                                  ("stopped again since", {"to": D(-30)}, (D(-180), None, "Active"))):
            with self.subTest(what):   # the listing it was stopped on is in the records no longer
                pid = self.listings(f"Taken again, {what} (fictional)", (-20, "Laterol 5 mg tablet", "One daily", "Active", None))
                db = dbm.connect()
                try:
                    with dbm.transaction(db):
                        medications._save(db, pid, {"id": self.uid["robin"], "username": "robin"}, {
                            "key": "laterol", "stop": D(-190), "status": "Stopped", "again": [{"from": D(-180), "to": "", "reason": "", **again}]})
                    records.forget(pid)
                finally:
                    db.close()
                self.assertEqual(self.meds_on(pid, -50), [("Laterol 5 mg tablet", *want)])

    def test_the_time_between_a_stop_and_started_again_is_said(self):
        """One stopped and started again: from its first day, and the days between when it wasn't taken, on a link of now and
        on one that ends after them; not on one that ends before, nor for one started again the day it stopped or the next."""
        for what, again, want in (("a gap", [-15], [(-34, -15)]), ("two", [-25, -10], [(-34, -25), (-20, -10)]), ("the same day", [-34], None), ("the next", [-33], None)):
            pid = self.listings(f"Started again, {what} (fictional)", (-90, "Laterol 5 mg tablet", "One daily", "Active", None))
            db = dbm.connect()
            try:
                with dbm.transaction(db):
                    medications._save(db, pid, {"id": self.uid["robin"], "username": "robin"}, {"key": "laterol", "stop": D(-34), "status": "Stopped",
                        "again": [{"from": D(a), "to": D(-20) if len(again) > 1 and a == again[0] else "", "reason": ""} for a in again]})
                records.forget(pid)
            finally:
                db.close()
            want = want and [{"stopped": D(a), "again": D(b)} for a, b in want]
            with self.subTest(what):
                m, = self.view(self.make(pid=pid, sections=["medications"])[0]).json()["medications"]
                self.assertEqual((m["since"], m["until"], m.get("gaps")), (D(-90), None, want))
                self.assertEqual(self.meds_on(pid, -5, "gaps"), [("Laterol 5 mg tablet", want, D(-90), None, m["status"])])
                self.assertEqual(self.meds_on(pid, -50, "gaps"), [("Laterol 5 mg tablet", None, D(-90), None, "Active")], "a link of before: nothing of it said")

    def test_a_stop_day_nobody_gave_isnt_said(self):
        """Started again from a stop with no day of its own: the day it was started again alone; and nothing where the records list it
        again by themselves, or a stored end is no day."""
        row = lambda n, status, end=None: (n, "Laterol 5 mg tablet", "One daily", status, end)   # noqa: E731
        for what, rows, change, want in (
                ("on hold, no day", [row(-90, "Active")], {"status": "On hold"}, [{"again": D(-15)}]),
                ("the records' stop, no day", [row(-90, "Stopped")], {}, [{"again": D(-15)}]),
                ("the records' stop, its day", [row(-90, "Stopped", -40)], {}, [{"stopped": D(-40), "again": D(-15)}]),
                ("listed again by the records", [row(-90, "Stopped", -40), row(-15, "Active")], None, None)):
            pid = self.listings(f"No day given, {what} (fictional)", *rows)
            db = dbm.connect()
            try:
                with dbm.transaction(db):
                    if change is not None:
                        medications._save(db, pid, {"id": self.uid["robin"], "username": "robin"},
                                          {"key": "laterol", **change, "again": [{"from": D(-15), "to": "", "reason": ""}]})
                records.forget(pid)
            finally:
                db.close()
            with self.subTest(what):
                m, = self.view(self.make(pid=pid, sections=["medications"])[0]).json()["medications"]
                self.assertEqual((m["since"], m.get("gaps")), (D(-90), want))
        bad = {"events": [{"id": n, "t": t, "k": "med", "title": "Laterol 5 mg tablet", "sub": ""} for n, t in ((1, "2026-01-05"), (2, D(-20)))],
               "details": {"1": {"status": "Stopped", "end": "2026-02-30"}, "2": {"status": "Active"}}, "labs": [], "costs": []}
        self.assertEqual(self.view(self.make(pid=self.records_of("No such day (fictional)", bad), sections=["medications"])[0]).status_code, 200)

    def test_what_was_typed_for_one_strength_stays_on_it_on_an_earlier_day(self):
        rows = ((-200, "Changedol 10 mg tablet", "One daily", "Active", None), (-100, "Changedol 20 mg tablet", "Two daily", "Stopped", -20))
        ten, twenty = ("Changedol 10 mg tablet", None, "One daily", D(-200), None, "Active"), ("Changedol 20 mg tablet", None, "Two daily", D(-100), None, "")
        for what, fields, saved, want in (
                ("instructions", {"dose": "Half in the morning"}, None, [("Changedol 10 mg tablet", None, "Half in the morning", D(-200), None, "Active"), twenty]),
                ("a strength", {"name": "Changedol", "strength": "12 mg"}, None, [("Changedol", "12 mg", "One daily", D(-200), None, "Active"), twenty]),
                ("instructions by that day, when it was known by the 20 mg", {"dose": "Half in the morning"}, D(-60),
                 [("Changedol 20 mg tablet", None, "Half in the morning", D(-100), None, ""), ten])):
            with self.subTest(what):
                pid = self.listings(f"Two strengths, {what} (fictional)", *rows)
                self.changed_med(pid, saved, **fields)
                self.assertCountEqual(self.meds_on(pid, -50, "strength", "instructions"), want)

    def test_a_course_whose_end_was_known_doesnt_stand_for_the_strength_that_goes_on(self):
        """The records gave the 20 mg its end from the start, so the app knew the medicine by the 5 mg on the link's last day."""
        five, twenty = "Coursol 5 mg tablet", "Coursol 20 mg tablet"
        def rows(end):
            return (-200, five, "One daily", "Active", None), (-30, twenty, "Two daily", "Active", end)
        for end in (10, -5):   # still to come today, or over since the link's last day
            with self.subTest("the medication log", end=end):
                pid = self.listings(f"A course, logged, {end} (fictional)", *rows(end))
                for n in (-60, -20):
                    r = self.c["robin"].post(f"/api/profiles/{pid}/medications/doses", headers=H, json={"med": "coursol", "t": D(n) + "T08:00", "status": "taken"})
                    self.assertIn(r.status_code, (200, 201), r.text)
                log = self.view(self.make(pid=pid, sections=["medlog"], to=D(-10))[0]).json()["medlog"]
                self.assertEqual([r[1] for r in log["rows"]], [five, five])
                self.assertNotIn(twenty, json.dumps(log))
            with self.subTest("instructions typed by that day", end=end):
                pid = self.listings(f"A course, typed, {end} (fictional)", *rows(end))
                self.changed_med(pid, D(-25), dose="Half in the morning")
                self.assertCountEqual(self.meds_on(pid, -10, "instructions"), [
                    (five, "Half in the morning", D(-200), None, "Active"), (twenty, "Two daily", D(-30), None, "Active")])
        with self.subTest("an end only a listing after that day gave"):   # known by the 20 mg until then
            pid = self.listings("A course, its end since (fictional)", *rows(None), (-3, twenty, "Two daily", "Active", 10))
            self.changed_med(pid, D(-25), dose="Half in the morning")
            self.assertCountEqual(self.meds_on(pid, -10, "instructions"), [
                (twenty, "Half in the morning", D(-30), None, "Active"), (five, "One daily", D(-200), None, "Active")])

    def test_a_visit_after_the_links_last_day_doesnt_end_a_medication(self):
        """The visit's list of 200 days ago has it, the next one's, 100 days ago, hasn't."""
        ll = "Last on a visit's list " + D(-200)
        pid = self.records_of("Visits' lists (fictional)", {
            **DATA, "labs": [], "costs": [], "upcoming": [],
            "events": [{"id": 1, "t": D(-300), "k": "med", "title": "Warfarin 5 mg tablet", "sub": ""},
                       *({"id": i, "t": D(n), "k": "visit", "title": "Fictional visit", "sub": ""} for i, n in ((2, -200), (3, -100), (4, -150)))],
            "details": {"1": {"instructions": "One daily", "status": ll, "src": "A"}, "2": {"src": "A"}, "3": {"src": "A"}, "4": {"src": "B"}}})
        for to, want in ((-120, (None, "")), (-101, (None, "")), (-100, (D(-200), ll)), (-50, (D(-200), ll))):   # (another source's visit between says nothing of it)
            with self.subTest(to=to):
                self.assertEqual(self.meds_on(pid, to), [("Warfarin 5 mg tablet", D(-300), *want)])
        r = self.view(self.make(pid=pid, sections=["medications"], to=D(-120), **{"from": D(-130)})[0]).json()["medications"]
        self.assertEqual([m["name"] for m in r], ["Warfarin 5 mg tablet"])

    def test_one_on_hold_with_a_stop_day_to_come_reads_so_with_no_day(self):
        holdol = "Holdol 5 mg tablet"
        for status in ("On hold", "Completed"):
            for to in (0, -50):
                with self.subTest(status, to=to):
                    pid = self.listings(f"{status} typed, {to} (fictional)", (-200, holdol, "One daily", "Active", None))
                    self.changed_med(pid, status=status, stop=D(20))
                    self.assertEqual(self.meds_on(pid, to), [(holdol, D(-200), None, status)])
                    pid = self.listings(f"{status} by a record, {to} (fictional)", (-200, holdol, "One daily", "Active", None), (-100, holdol, "One daily", status, 20))
                    self.assertEqual(self.meds_on(pid, to), [(holdol, D(-200), D(-100), status)])   # (from the day of the record that says so, as in the app)
                    pid = self.records_of(f"{status}, one's own, {to} (fictional)", {**DATA, "events": [], "details": {}, "labs": [], "costs": [], "upcoming": []})
                    r = self.c["robin"].post(f"/api/profiles/{pid}/medications/own", headers=H, json={
                        "name": "Ownol", "strength": "5 mg", "dose": "One daily", "start": D(-200), "status": status, "stop": D(20)})
                    self.assertIn(r.status_code, (200, 201), r.text)
                    self.assertEqual(self.meds_on(pid, to), [("Ownol", D(-200), None, status)])
        with self.subTest("a stop to come: the person's isn't one yet, a record's says it stopped already"):
            pid = self.listings("Stopping (fictional)", (-200, holdol, "One daily", "Active", None))
            self.changed_med(pid, status="Stopped", stop=D(20))
            self.assertEqual(self.meds_on(pid, 0), [(holdol, D(-200), None, "Active")])
            pid = self.listings("Stopping by a record (fictional)", (-200, holdol, "One daily", "Stopped", 20))
            self.assertEqual(self.meds_on(pid, 0), [(holdol, D(-200), D(-200), "Stopped")])

    def test_a_dated_link_reads_the_events_once_however_many_medications(self):
        """Counted, not timed: how often a view goes through the records' events doesn't grow with the medications listed
        again and again."""
        class Events(list):
            read = 0

            def __iter__(self):
                Events.read += 1
                return super().__iter__()

        def loads(text):
            got = json.loads(text)
            return {**got, "events": Events(got["events"])} if isinstance(got, dict) and "events" in got else got

        def reads(n):
            pid = self.records_of(f"{n} medications (fictional)", {
                **DATA, "labs": [], "costs": [], "upcoming": [],
                "events": [{"id": i, "t": D(-200 + 100 * (i % 2)), "k": "med", "title": f"Fictional{chr(97 + i // 2)}ol 10 mg", "sub": ""} for i in range(2 * n)],
                "details": {str(i): {"instructions": "One daily", "status": "Active"} for i in range(2 * n)}})
            token, _ = self.make(pid=pid, sections=["medications"], to=D(-150))
            Events.read = 0
            with mock.patch.object(share_links, "json", types.SimpleNamespace(loads=loads, dumps=json.dumps)):
                self.assertEqual([m["status"] for m in self.view(token).json()["medications"]], ["Active"] * n)
            return Events.read
        self.assertGreater(reads(2), 0)
        self.assertEqual(reads(2), reads(20))

    def test_a_dose_names_its_medication_as_it_was_then(self):
        """On a link with a last day, in the medication log (its rows and the line over them): one
        written since carries the name of that day, one of a medication first listed since no strength. Without a last
        day, each as it was written."""
        ev = lambda i, n, title: {"id": i, "t": D(n), "k": "med", "title": title, "sub": ""}
        pid = self.records_of("Doses (fictional)", {
            **DATA, "labs": [], "costs": [], "upcoming": [], "details": {},
            "events": [ev(1, -200, "Changedol 10 mg tablet"), ev(2, -20, "Changedol 40 mg tablet"), ev(3, -20, "Laterol 40 mg tablet")]})
        p, c = f"/api/profiles/{pid}", self.c["robin"]
        for key, t in (("changedol", -60), ("changedol", -55), ("laterol", -58)):
            r = c.post(p + "/medications/doses", json={"med": key, "t": D(t) + "T08:00", "status": "taken"}, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
        db = dbm.connect()
        try:   # one dose written on its day, with the name of then
            with dbm.transaction(db):
                row = db.execute("SELECT id, body FROM med_doses WHERE profile_id=? ORDER BY id", (pid,)).fetchone()
                body = {**json.loads(crypto.dec(row["body"])), "name": "Changedol 10 mg tabs"}
                db.execute("UPDATE med_doses SET body=?, created=? WHERE id=?", (crypto.enc(json.dumps(body)), dbm.now() - 60 * 86400, row["id"]))
                records.keep_doses(db, pid)
        finally:
            db.close()

        def got(to):
            token, _ = self.make(pid=pid, sections=["medications", "medlog"], to=to)
            j = self.view(token).json()
            return [m["name"] for m in j["medications"]], j["medlog"]["lead"], [r[1] for r in j["medlog"]["rows"]]
        self.assertEqual(got(D(-50)), (
            ["Changedol 10 mg tablet"], ["Changedol 10 mg tablet: 2 of 2 logged doses taken", "Laterol: 1 of 1 logged dose taken"],
            ["Changedol 10 mg tablet", "Laterol", "Changedol 10 mg tabs"]))
        self.assertEqual(got(None), (
            ["Changedol 40 mg tablet", "Changedol 10 mg tablet", "Laterol 40 mg tablet"], ["Changedol 40 mg tablet: 2 of 2 logged doses taken", "Laterol 40 mg tablet: 1 of 1 logged dose taken"],
            ["Changedol 40 mg tablet", "Laterol 40 mg tablet", "Changedol 10 mg tabs"]))
        for name, bare in (("Laterol 40 mg tablet", "Laterol"), ("Vitamin B12 500 mcg", "Vitamin B12"), ("Potassium chloride 20 mEq", "Potassium chloride"),
                           ("Amlodipine 5 mg-benazepril 20 mg", "Amlodipine-benazepril"), ("Laterol", "Laterol"), ("40 mg", "Medication"), ("", "Medication")):
            self.assertEqual(medications.bare_name(name), bare)

    def test_a_journal_entry_keeps_the_medication_its_person_picked(self):
        """With or without a last day on the link, whichever strength it was and whenever the entry was written or saved: its
        own day, corrected today, saved again unchanged, or written today about a day long past. One picked under a name
        the records have dropped since keeps it too; one hidden by hand is left out as ever."""
        ev = lambda i, n, title: {"id": i, "t": D(n), "k": "med", "title": title, "sub": ""}   # noqa: E731
        data = {**DATA, "labs": [], "costs": [], "upcoming": [], "details": {}, "events": [
            ev(1, -200, "Changedol 10 mg tablet"), ev(2, -100, "Changedol 20 mg tablet"), ev(3, -20, "Changedol 40 mg tablet"), ev(4, -20, "Laterol 5 mg")]}
        pid = self.records_of("Picked (fictional)", data)
        p, c, want = f"/api/profiles/{pid}/journal", self.c["robin"], {}
        r = c.post(f"/api/profiles/{pid}/medications/own", headers=H, json={"name": "Ownol 5 mg", "start": D(-200), "status": "Active"})
        self.assertEqual(r.status_code, 201, r.text)
        entry = lambda title, n, med, note="": {"kind": "side_effect", "t": D(n), "title": title, "severity": 3, "med": med, "note": note}   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        for title, n, med, saved in (("on its day", -150, "Changedol 10 mg tablet", None), ("corrected", -149, "Changedol 10 mg tablet", "put right"),
                                     ("saved again", -148, "Changedol 10 mg tablet", ""), ("the later one by then", -60, "Changedol 20 mg tablet", ""),
                                     ("written today", -147, "Changedol 10 mg tablet", 0), ("picked as listed since", -61, "Changedol 40 mg tablet", 0),
                                     ("first listed since", -62, "Laterol 5 mg", 0), ("typed in", -63, "Ownol 5 mg", 0)):
            r = c.post(p, json=entry(title, n, med), headers=H)
            self.assertEqual(r.status_code, 201, r.text)
            jid = db.execute("SELECT max(id) FROM journal WHERE profile_id=?", (pid,)).fetchone()[0]
            if saved != 0:   # written on its day, and saved again today where that's said
                db.execute("UPDATE journal SET created=? WHERE id=?", (dbm.now() + n * 86400, jid))
                if saved is not None:
                    self.assertEqual(c.put(f"{p}/{jid}", json=entry(title, n, med, saved), headers=H).status_code, 200)
            want[title] = med
        with dbm.transaction(db):
            records._bump(db, pid)
        got = lambda to: {e["title"]: e.get("med") for e in self.view(self.make(pid=pid, sections=["journal"], to=to)[0]).json()["journal"]}   # noqa: E731
        self.assertEqual(got(D(-50)), want)
        self.assertEqual(got(None), want)

    def test_a_change_typed_in_after_the_links_last_day_is_shown_and_the_form_says_so(self):
        pid = self.records_of("Typed since (fictional)", {
            **DATA, "labs": [], "costs": [], "upcoming": [], "events": [{"id": 1, "t": D(-200), "k": "med", "title": "Recordol", "sub": ""}],
            "details": {"1": {"instructions": "One daily", "status": "Active"}}})
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                medications._save(db, pid, {"id": self.uid["robin"], "username": "robin"}, {"key": "recordol", "strength": "20 mg", "dose": "Two daily"})
        finally:
            db.close()
        m = self.view(self.make(pid=pid, sections=["medications"], to=D(-50))[0]).json()["medications"]
        self.assertEqual([(x["strength"], x["instructions"]) for x in m], [("20 mg", "Two daily")])
        line = {s["id"]: s["what"] for s in self.c["robin"].get(f"/api/profiles/{pid}/links").json()["sections"]}["medications"]
        self.assertTrue(line.endswith("as it was on the last of them, with any change typed in to it since"), line)

    def test_a_stay_that_ended_after_the_links_last_day_shows_no_later_day(self):
        told = [{"id": 90, "t": D(-30) + "T00:00:00", "end": D(-28) + "T23:59:00", "k": "stay", "title": "Told from results",
                 "sub": f"Ward 7 · Inpatient results {D(-30)} – {D(-28)}"}]   # (a source with no admissions, importers/common.py)
        pid = self.records_of("Stays (fictional)", {**SOURCES_DATA, "events": SOURCES_DATA["events"] + told})
        view = lambda to: {v["title"]: (v["t"], v["end"], v["sub"]) for v in
                           self.view(self.make(pid=pid, sections=["visits"], to=to)[0]).json()["visits"]}
        self.assertEqual(view(D(-29))["Told from results"], (D(-30), None, "Ward 7"))
        self.assertEqual(view(D(-28))["Told from results"], (D(-30) + "T00:00:00", D(-28) + "T23:59:00", f"Ward 7 · Inpatient results {D(-30)} – {D(-28)}"))
        self.assertEqual(view(D(-14)), {"Hospital stay · Fictional General": (D(-15), None, "Ward 5"),
                                        "Told from results": (D(-30) + "T00:00:00", D(-28) + "T23:59:00", f"Ward 7 · Inpatient results {D(-30)} – {D(-28)}"),
                                        "Hospital stay": (D(-50) + "T00:00:00", D(-48) + "T23:59:00", f"Admitted {D(-50)} · last inpatient result {D(-48)}")})
        self.assertEqual(view(D(-49)), {"Hospital stay": (D(-50), None, f"Admitted {D(-50)}")})
        self.assertEqual(view(D(-12))["Hospital stay · Fictional General"],
                         (D(-15) + "T00:00:00", D(-12) + "T23:59:00", "Ward 5 · 3 nights · transferred to Other Fictional Hospital"))

    def test_a_target_set_after_the_links_last_day_isnt_shown(self):
        pid = self.phone_profile()
        r = self.c["robin"].put(f"/api/profiles/{pid}/settings/person.targets", headers=H, json={"value": {
            "bp": {"sysHigh": 133, "by": "Dr. Fictional Example", "on": D(-1)}, "spo2": {"low": 91, "on": D(-30)}, "temp": {"high": 38}}})
        self.assertEqual(r.status_code, 200, r.text)
        self.addCleanup(self.c["robin"].delete, f"/api/profiles/{pid}/settings/person.targets", headers=H)
        rows = lambda **span: [x[0] for x in self.view(self.make(pid=pid, sections=["targets"], **span)[0]).json()["targets"]["rows"]]
        self.assertEqual(rows(**{"from": D(-20), "to": D(-3)}), ["Temperature", "Blood oxygen"])
        self.assertEqual(rows(**{"from": D(-20)}), ["Blood pressure", "Temperature", "Blood oxygen"])

    def test_direction_controls_in_a_name_are_left_out(self):   # #1747
        """A name with a right-to-left override (or another direction control) typed in is kept without it, so what's
        shown is what was typed, never letters turned round; one only of controls is no name. A name already stored
        with one, in the records or the profile's, is sent to the share page without it (the stored data unchanged).
        Right-to-left letters themselves (Arabic, Hebrew) are kept as typed."""
        db = dbm.connect()
        try:
            # a phone's readings with a device named with an override (the measures' blocks), and a lab named with one
            path = os.path.join(TMP, "bidi", "daily.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            crypto.write_file(path, json.dumps({**SOURCES, "bp_readings": [[U(-9, 8), 132, 84, 68, "Cuff‮ gnp.exe 1747", "Health Connect"]]}).encode())
            pid = prof.create_profile(db, "Rob‮in Example (fictional)", owner_id=self.uid["robin"], watch_file=path)
            with dbm.transaction(db):
                records.store(db, pid, {**DATA, "events": [{"id": 4, "t": D(-90), "k": "med", "title": "Stored‮ gnp.exe 1747", "sub": ""}],
                                        "details": {"4": {"instructions": "Take ⁦one⁩ daily", "status": "active"}},
                                        "labs": [{**DATA["labs"][0], "name": "Hemo‮nibolg 1747", "panel": "C‮BC"}]}, "dataset")
        finally:
            db.close()
        p, c = f"/api/profiles/{pid}", self.c["robin"]
        r = c.post(p + "/journal", headers=H, json={"kind": "note", "t": D(-15), "title": "Note‮ 1747", "note": "Said‮ gnp.exe 1747"})
        self.assertEqual(r.status_code, 201, r.text)
        r = c.post(p + "/insurance", headers=H, json={"name": "Plan‮ gnp.exe 1747", "member": "M‮1747", "group": "G1"})
        self.assertIn(r.status_code, (200, 201), r.text)
        typed = {"Asp‮niri 1747": "Aspniri 1747", "‪Em‫bed‬ ‭LRO‎‏؜ 1747": "Embed LRO 1747",
                 "أسبرين 1747": "أسبرين 1747",
                 "אספירין⁧ 1747⁩": "אספירין 1747"}
        for name in typed:
            r = c.post(p + "/medications/own", headers=H, json={"name": name, "dose": "Take ‮1 daily", "start": D(-10)})
            self.assertEqual(r.status_code, 201, r.text)
        r = c.post(p + "/medications/own", headers=H, json={"name": "‮⁦", "start": D(-10)})
        self.assertEqual((r.status_code, r.json().get("detail")), (400, "Give the medication's name."), "only controls: no name")
        kept = {e["name"]: e for e in c.get(p + "/medications/entries", headers=H).json()["entries"] if e.get("own")}
        self.assertEqual(sorted(kept), sorted(typed.values()))
        self.assertEqual({e["dose"] for e in kept.values()}, {"Take 1 daily"})
        token, _ = self.make(pid=pid, sections=["medications"])
        j = self.view(token).json()
        self.assertEqual(j["profile"], "Robin Example (fictional)")
        meds = {m["name"]: m for m in j["medications"]}
        self.assertEqual(sorted(meds), sorted([*typed.values(), "Stored gnp.exe 1747"]))
        self.assertEqual(meds["Stored gnp.exe 1747"]["instructions"], "Take one daily")
        # (review) every section, the labs', the journal's, the insurance plans' and the measures' blocks among them
        token, _ = self.make(pid=pid, sections=list(share_links.SECTION_IDS), **{"from": D(-100)})
        j = self.view(token).json()
        whole = json.dumps(j, ensure_ascii=False)
        self.assertIsNone(re.search("[؜‎‏‪-‮⁦-⁩]", whole), "no direction control sent anywhere")
        self.assertEqual([(x["name"], x["panel"]) for x in j["results"]], [("Hemonibolg 1747", "CBC")])
        self.assertIn("Said gnp.exe 1747", [x.get("note") for x in j["journal"]])
        self.assertEqual([(x["name"], x["member"]) for x in j["insurance"]], [("Plan gnp.exe 1747", "M1747")])
        self.assertIn("Cuff gnp.exe 1747", json.dumps(j["home_bp"], ensure_ascii=False))
        db = dbm.connect()
        try:
            self.assertEqual(json.loads(records.served(db, pid))["events"][0]["title"], "Stored‮ gnp.exe 1747", "stored data unchanged")
        finally:
            db.close()

    # #576: what each section sends, by field (a measure's block: by column), and the words of its line on the owner's
    # form (and the link's page) that name it. A field sent but not here, or named here but not in its line, fails
    SENT = {
        "visits": {"t": ["date"], "end": ["first and last days"], "kind": ["hospital stay"], "title": ["the title"],
                   "sub": ["the clinician and clinic", "where it was", "how many nights", "reason for admission", "admission type"]},
        "procedures": {"t": ["the date"], "kind": ["the kind"], "title": ["the title"]},
        "medications": {"name": ["the name"], "strength": ["its strength"], "status": ["status"], "instructions": ["the instructions"],
                        "since": ["started"], "until": ["stopped"], "gaps": ["started", "stopped"], "gaps.stopped": ["stopped"], "gaps.again": ["started"]},
        "results": {"label": ["the profile's name for it"], "renamed": ["the profile's name for it"], "name": ["its reports' name"], "panel": ["panel"], "unit": ["unit"],
                    "results": ["how many there are"], "results.t": ["date"], "results.value": ["value"],
                    "results.v": ["a trend line"], "results.range": ["reference range"], "results.lo": ["reference range"],
                    "results.hi": ["reference range"], "results.flag": ["flag"],
                    "texts": ["or its words"], "texts.t": ["each result's date"], "texts.value": ["or its words"]},   # #1236
        "appointments": {"t": ["the date and time"], "title": ["the title"], "who": ["with whom"], "where": ["where"]},
        "journal": {"t": ["date and time"], "kind": ["notes, symptoms, side effects and moods"], "title": ["its title"],
                    "note": ["what it says"], "severity": ["severity"], "mood": ["mood and energy"], "energy": ["mood and energy"],
                    "med": ["the medication an entry is linked to"], "where": ["where on the body"],
                    "group": ["the symptom group it was logged with"], "photos": ["the photos attached"],   # (photos: Photos in
                    "photos.id": ["the photos attached"], "photos.alt": ["with what each shows"]},       # the journal's line)
        "journal_photos": {"photos": ["the photos attached"]},   # (sent in the journal's entries, above)
        "costs": {"t": ["date"], "title": ["the service or medicine it was for"], "provider": ["the provider"], "billed": ["what was billed"],
                  "paid": ["what insurance paid"], "owe": ["your share"]},
        "insurance": {"id": ["the photos of the card's front and back"], "name": ["each insurance plan's name"],   # #1137
                      "member": ["its member ID"], "group": ["group number"], "phones": ["the phone numbers on its card"],
                      "phones.label": ["the phone numbers on its card"], "phones.number": ["the phone numbers on its card"],
                      "front": ["the photos of the card's front and back"], "back": ["the photos of the card's front and back"],
                      "kind": ["its type"], "order": ["primary or secondary"], "holder": ["the policyholder"],   # (#1168)
                      "relation": ["the policyholder"], "start": ["its dates"], "end": ["its dates"], "rxbin": ["pharmacy numbers"],
                      "rxpcn": ["pharmacy numbers"], "rxgroup": ["pharmacy numbers"], "payer": ["payer ID"], "website": ["website"]},
        "about": {"birthDate": ["the birth date"], "sex": ["the sex labs base reference ranges on"], "heights": ["each height"],
                  "heights.date": ["with its date"], "heights.cm": ["each height"], "heights.text": ["each height"]},
        # the measures (measures.py): by each column's heading, its unit and a glucose range's numbers left out
        "home_bp": {"Date and time": ["the date and time"], "Systolic/diastolic": ["both pressures"], "Pulse": ["the pulse"],
                    "Device": ["the device"]},
        "glucose": {"Date": ["each day"], "Readings": ["each reading"], "Low–high": ["lowest and highest"], "Average": ["the average"],
                    "#–#": ["time in the standard published ranges"], "Below #": ["time in the standard published ranges"],
                    "Above #": ["time in the standard published ranges"]},
        "temperature": {"Date and time": ["the date and time"], "Temperature": ["the temperature"], "Device": ["the device"]},
        "oxygen": {"Date": ["each day"], "Readings": ["each reading sent one at a time or typed in"], "Average": ["average"], "Lowest": ["lowest"]},
        "respiratory": {"Date": ["each day"], "Rate": ["rate"]},
        "vo2max": {"Date": ["its date"], "VO2 max": ["each estimate"]},
        "immunizations": {"Date": ["the date"], "Vaccine": ["the vaccine"], "Dose": ["the dose"], "Where or by whom": ["where or by whom"]},
        "ecg": {"Date": ["the date"], "What the watch said": ["what the watch said"], "Details": ["average heart rate", "the device that made it"]},
        "bmi": {"Date": ["on its day"], "Measure": ["each weight", "the BMI", "each measurement"], "Value": ["each weight", "the BMI"],
                "Percentile": ["growth charts"], "From": ["where each weight came from"]},
        "targets": {"Measure": ["each target"], "Your target": ["each target"], "Set by": ["who set it"], "Set on": ["and when"],
                    "In this period": ["how many readings at home", "or days of steps counted by the phone", "were above or below it"]},
        "medlog": {"Date and time": ["the date and time"], "Medication": ["the medication"], "What happened": ["taken, taken late or skipped"],
                   "Note": ["its note"], "From": ["where it came from"]},
    }

    def test_each_sections_line_names_what_it_sends(self):   # #576
        lines = {s: w for s, _, w in share_links.SECTIONS}
        self.assertEqual(set(self.SENT), set(lines), "every section is here")
        for s, fields in self.SENT.items():
            line = lines[s] + (" " + lines["journal_photos"] if s == "journal" else "")
            for f, words in fields.items():
                for w in words:
                    self.assertIn(w, line, f"{s}: {f} is said in its line as “{w}”")
        # sent: a journal with a mood, and a symptom with where on the body and its group; a phone's measures
        pc = self.c["robin"]
        ids = [pc.post(f"/api/profiles/{self.pid}/journal", json=e, headers=H).json()["id"] for e in
               ({"kind": "mood", "t": D(-14), "mood": 6, "energy": 4},
                {"kind": "symptom", "t": D(-13), "title": "Rash", "severity": 2, "where": ["chest"], "group": "Fictional group"})]
        plan = pc.post(f"/api/profiles/{self.pid}/insurance", headers=H, json={"name": "Fictional Plan", "member": "M1", "group": "G1",   # #1137
                                                                               "phones": [{"label": "Claims", "number": "555-0100"}]}).json()["id"]
        try:
            token, _ = self.make(sections=[s for s in share_links.SECTION_IDS if s not in measures.IDS], **{"from": D(-100)})
            j = self.view(token).json()
        finally:
            for i in ids:
                pc.delete(f"/api/profiles/{self.pid}/journal/{i}", headers=H)
            pc.delete(f"/api/profiles/{self.pid}/insurance/{plan}", headers=H)
        ptoken, _ = self.make(pid=self.phone_profile(), sections=list(measures.IDS))
        j.update({k: v for k, v in self.view(ptoken).json().items() if k in measures.IDS})

        def keys(rows, at=""):
            got = set()
            for r in rows if isinstance(rows, list) else [rows]:
                for k, v in r.items():
                    got.add(at + k)
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        got |= keys(v, at + k + ".")
            return got
        head = lambda c: re.sub(r"\b\d[\d.]*", "#", re.sub(r" \(.*\)$", "", c[0]))
        for s in self.SENT:
            if s == "journal_photos":   # (with the journal's entries)
                continue
            sent = {head(c) for c in j[s]["cols"]} if s in measures.IDS else keys(j[s])
            self.assertTrue(sent or s in ("journal",), s)
            self.assertLessEqual(sent, set(self.SENT[s]), f"{s} sends only what its line names")
        self.assertTrue({"mood", "energy", "where", "group", "severity", "note"} <= keys(j["journal"]), keys(j["journal"]))
        self.assertTrue(j["procedures"])
        for p in j["procedures"]:
            self.assertEqual(set(p), {"t", "kind", "title"}, "a procedure's page shows its date, kind and title: no sub, no end")

    # #581: what a column holds, not only its heading: each kind of thing a section's page can show (a cell of a measure's
    # table, a visit's details, a claim's service), as SOURCES' profile has it, and the words of its line that name it
    KINDS = [
        ("home_bp", "Fictional cuff (Health Connect)", ["the device and app that sent it"]),
        ("home_bp", "Typed in", ["(or “Typed in”)"]),
        ("temperature", "Fictional thermometer (Health Connect)", ["the device and app that sent it"]),
        ("oxygen", "Watch, the day's average", ["the watch's average"]),
        ("oxygen", "FICTIONAL-OXIMETER-X1 (Health Connect), 08:00", ["sent one at a time", "its time", "the device and app that sent it"]),
        ("oxygen", "Typed in, 09:00", ["typed in at home", "(or “Typed in”)"]),
        ("glucose", "CGM: 288 in 23.5 h", ["a continuous monitor's", "how many readings there were", "hours worn"]),
        ("glucose", "Meter: 1", ["a meter's", "how many readings there were"]),
        ("glucose", "Typed in, 07:45, before a meal", ["typed in at home", "its time and meal note"]),
        ("ecg", "72 bpm average · FICTIONAL-WATCH-DEVICE", ["average heart rate", "the device that made it"]),
        ("ecg", "FICTIONAL-WATCH-DEVICE", ["notification", "the device that made it"]),
        ("medlog", "FICTIONAL-APP, 2 FICTIONAL-UNITS", ["the app that sent it", "the dose taken"]),
        ("medlog", "Typed in", ["“Typed in”"]),
        ("visits", "transferred to Other Fictional Hospital", ["a transfer to or from another hospital"]),
        ("visits", "transferred from Fictional General", ["a transfer to or from another hospital"]),
        ("visits", "last inpatient result", ["the date of its last inpatient result"]),
        ("costs", "Fictionalol 10 mg tablet", ["the service or medicine it was for"]),   # a pharmacy claim's: the medicine
        ("targets", "1 of 2 readings above it", ["how many readings at home", "were above or below it"]),
        ("targets", "Steps a day", ["days of steps counted by the phone"]),   # a steps target (#298) and its days (#650)
        ("targets", "1 of 2 days below it", ["how many", "days of steps counted by the phone", "were above or below it"]),
        ("targets", "69% in it, 1 CGM day", ["for a CGM target", "the share of the CGM readings in it", "over how many days"]),   # (#719)
    ]
    # #719: and the lines a block leads with: every one of the targets' (a CGM target's sent the time in the standard
    # published range, which the line didn't name), each by what it holds and the words of the line that name that
    LEADS = [
        ("targets", "Each target as the person's care team gave it", ["each target typed in as the care team gave it"]),
        ("targets", "CGM time in your own range (70–140 mg/dL, your target): 69% of readings over 1 CGM day, 4.2% below it and 26% above it",
         ["for a CGM target", "the share of the CGM readings in it, below it and above it, over how many days"]),
        ("targets", "in the standard published range (70–180 mg/dL): 78%", ["their share in the standard published range"]),
    ]
    # and where each measure's readings came from, in its line
    SOURCE = {"home_bp": "the device and app that sent it", "temperature": "the device and app that sent it",
              "oxygen": "the device and app that sent it", "glucose": "sent by a phone app", "respiratory": "from the watch or phone",
              "vo2max": "the watch made", "immunizations": "the records say", "ecg": "the device that made it",
              "bmi": "where each weight came from", "targets": "typed in", "medlog": "where it came from"}

    def test_each_sections_line_names_what_its_columns_hold(self):   # #581
        lines = {s: w for s, _, w in share_links.SECTIONS}
        self.assertEqual(set(self.SOURCE), set(measures.IDS), "every measure")
        for s, w in self.SOURCE.items():
            self.assertIn(w, lines[s], f"{s}: its line says where each reading came from")
        path = os.path.join(TMP, "sources", "daily.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps(SOURCES).encode())
        db = dbm.connect()
        pid = prof.create_profile(db, "Every source (fictional)", owner_id=self.uid["robin"], watch_file=path)
        with dbm.transaction(db):
            records.store(db, pid, SOURCES_DATA, "dataset")
        db.close()
        try:   # and a dose typed in, and the targets
            r = self.c["robin"].put(f"/api/profiles/{pid}/person", json={"targets": SOURCES_TARGETS}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            r = self.c["robin"].post(f"/api/profiles/{pid}/medications/doses", headers=H,
                                     json={"med": medications.med_key("Fictionalol 10 mg tablet"), "t": D(-4) + "T08:00", "status": "late"})
            self.assertEqual(r.status_code, 201, r.text)
            token, _ = self.make(pid=pid, sections=list(share_links.SECTION_IDS), **{"from": D(-100)})
            j = self.view(token).json()
        finally:
            db = dbm.connect()
            prof.delete_profile(db, pid)
            db.close()
        for s, shown, words in self.KINDS:
            got = ([v for r in j[s]["rows"] for v in r] if s in measures.IDS else
                   [r["sub"] for r in j[s]] if s == "visits" else [r["title"] for r in j[s]])
            self.assertTrue(any(shown == v or s == "visits" and shown in v for v in got), f"{s} shows “{shown}”: {got}")
            for w in words:
                self.assertIn(w, lines[s], f"{s}: “{shown}” is said in its line as “{w}”")
        for s in {s for s, _, _ in self.LEADS}:   # (#719) each line the block leads with is one of these
            for lead in j[s]["lead"]:
                self.assertTrue(any(shown in lead for t, shown, _ in self.LEADS if t == s), f"{s} leads with “{lead}”, which its line should name")
        for s, shown, words in self.LEADS:
            self.assertTrue(any(shown in lead for lead in j[s]["lead"]), f"{s} leads with “{shown}”: {j[s]['lead']}")
            for w in words:
                self.assertIn(w, lines[s], f"{s}: “{shown}” is said in its line as “{w}”")

    def test_no_issue_number_in_any_sections_words(self):   # #650: the Lab results line ended "(#302)"
        for s, label, line in share_links.SECTIONS:
            self.assertNotRegex(f"{label} {line}", r"#\d", f"{s}: its label and line, on the owner's form and the link's page")

    def test_the_link_page_gets_a_short_line_the_form_the_long_one(self):   # #1375
        """A link's page is sent each section's one short line (SHORT, beside its long one), never the owner's form's
        long line; the form's sections still carry the long one."""
        short = getattr(share_links, "SHORT", {})
        self.assertEqual(set(short), set(share_links.SECTION_IDS), "a short line for every section")
        longs = {s: w for s, _, w in share_links.SECTIONS}
        for s, line in short.items():
            self.assertTrue(0 < len(line) < 120 and line != longs[s], f"{s}: “{line}”")
            self.assertNotRegex(line, r"#\d", s)
        token, _ = self.make(sections=list(share_links.SECTION_IDS), **{"from": D(-100)})
        r = self.view(token)
        self.assertEqual({s["id"]: s["what"] for s in r.json()["sections"]}, short)
        for s, w in longs.items():
            self.assertNotIn(w, r.text, f"{s}: the form's long line isn't sent to the link's page")
        form = {s["id"]: s["what"] for s in self.c["robin"].get(f"/api/profiles/{self.pid}/links").json()["sections"]}
        self.assertTrue(form and all(form[s] == longs[s] for s in form), "the owner's form keeps the long line")

    def test_labs_by_the_profiles_names_with_their_panels(self):   # #289: the clinician's page
        r = self.c["robin"].put(f"/api/profiles/{self.pid}/settings/labNicknames/name", json={"name": "SodiumSECRET", "to": "Sodium"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        try:
            token, link = self.make(sections=["results"])
            j = self.view(token).json()
            self.assertEqual([(s["label"], s["name"], s["panel"]) for s in j["results"]],
                             [("Hemoglobin", "Hemoglobin", "CBC"), ("Sodium", "SodiumSECRET", "BMP")], "by the owner's name, sorted by it")
            self.assertEqual([s.get("renamed") for s in j["results"]], [None, True], "the owner's rename said so (#1332)")
            self.assertEqual([(p["value"], p["v"], p["flag"]) for p in j["results"][0]["results"]],
                             [("11.1", 11.1, "Low"), ("13.5", 13.5, None)], "newest first, each with its number for the sparkline")
            log = self.c["robin"].get(f"/api/profiles/{self.pid}/activity?action=link").json()
            self.assertEqual(len([e for e in log if e["detail"].get("change") == "view" and e["detail"].get("link") == link["id"]]), 1,
                             "the view is still logged")
        finally:
            self.c["robin"].put(f"/api/profiles/{self.pid}/settings/labNicknames/name", json={"name": "SodiumSECRET"}, headers=H)

    def test_results_given_in_words(self):   # #1236
        """A profile whose only lab results are text ("No growth", "Negative") had none in a share link's Lab results:
        "No lab results in this range". Each test's text results in the link's dates are listed, date and text, newest
        first; one outside them, or a lab not picked, isn't sent; a test with numbers and text has both."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Text results (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "costs": [], "labs": [
                {"name": "Fictional culture", "unit": "", "panel": "Microbiology", "pts": [],
                 "txt": [[D(-400) + "T08:00:00", "OLDTEXT growth"], [D(-50) + "T08:00:00", "Light growth"], [D(-20) + "T08:00:00", "No growth"]]},
                {"name": "Fictional qualitative marker", "unit": "", "pts": [], "txt": [[D(-10) + "T09:00:00", "Negative"]]},
                {"name": "Fictional mixed marker", "unit": "mg/L", "pts": [[D(-30) + "T08:00:00", 4.0, None, None, ""]],
                 "txt": [[D(-15) + "T08:00:00", "Hemolyzed"]]}]}, "dataset")
        db.close()
        token, _ = self.make(pid=pid, sections=["results"], **{"from": D(-100)})
        j = self.view(token).json()
        got = {s["name"]: ([p["value"] for p in s["results"]], s.get("texts")) for s in j["results"]}
        self.assertEqual(got, {"Fictional culture": ([], [{"t": D(-20) + "T08:00:00", "value": "No growth"}, {"t": D(-50) + "T08:00:00", "value": "Light growth"}]),
                               "Fictional qualitative marker": ([], [{"t": D(-10) + "T09:00:00", "value": "Negative"}]),
                               "Fictional mixed marker": (["4"], [{"t": D(-15) + "T08:00:00", "value": "Hemolyzed"}])}, got)
        self.assertNotIn("OLDTEXT", json.dumps(j), "outside the link's dates")
        self.assertEqual(next(s for s in j["results"] if s["name"] == "Fictional culture")["panel"], "Microbiology")
        token, _ = self.make(pid=pid, sections=["results"], labs=["Fictional qualitative marker"], **{"from": D(-100)})
        self.assertEqual([s["name"] for s in self.view(token).json()["results"]], ["Fictional qualitative marker"], "only the lab picked")

    def test_results_dated_ahead_are_marked(self):
        """A release app test (a4): a result dated ahead of today (a year typed wrong) stood first under its test, as its
        latest, unmarked. It's sent marked, numbers and words alike."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Dated ahead (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "costs": [], "labs": [
                {"name": "Fictional potassium", "unit": "mmol/L", "pts": [[D(-30) + "T08:00:00", 5.6, 3.5, 5.1, "H"], ["2099-05-01", 4.4, 3.5, 5.1, ""]],
                 "txt": [["2099-05-02", "Hemolyzed"], [D(-30) + "T08:00:00", "Clotted"]]}]}, "dataset")
        db.close()
        token, _ = self.make(pid=pid, sections=["results"])
        lab = self.view(token).json()["results"][0]
        self.assertEqual([(p["value"], p.get("ahead")) for p in lab["results"]], [("4.4", True), ("5.6", None)])
        self.assertEqual([(w["value"], w.get("ahead")) for w in lab["texts"]], [("Hemolyzed", True), ("Clotted", None)])

    def test_words_their_report_expects_otherwise_are_named_first(self):
        """Fix round of the a5 finding: the headline names three, so those whose report expects other words come first."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Words expected (fictional)", owner_id=self.uid["robin"])
        t = D(-10) + "T08:00:00"
        rows = {"Aardvark culture": ["Growth", ""], "Nitrite": ["Positive", "Negative"]}
        events = [{"id": n, "t": t, "k": "labitem", "title": x, "sub": "", "hidden": 1} for n, x in enumerate(rows, 1)]
        details = {str(n): {"type": "result", "name": x, "rows": [[x, v, "", r, ""]]} for n, (x, (v, r)) in enumerate(rows.items(), 1)}
        # (the first's two reports of it, one flagged: which is this one's can't be told)
        events.append({**events[0], "id": 3})
        details["3"] = {"type": "result", "name": "Aardvark culture", "rows": [["Aardvark culture", "Growth", "", "", "A"]]}
        with dbm.transaction(db):
            records.store(db, pid, {"events": events, "details": details, "costs": [], "labs": [
                {"name": x, "unit": "", "panel": "", "pts": [], "txt": [[t, v]]} for x, (v, _) in rows.items()]}, "dataset")
        db.close()
        token, _ = self.make(pid=pid, sections=["results"])
        got = self.view(token).json()
        self.assertEqual(got["notJudged"], ["Nitrite", "Aardvark culture"])
        self.assertFalse([w for s in got["results"] for w in s["texts"] if "other" in w or "unknown" in w])

    def test_a_copy_with_no_range_doesnt_hide_the_expected_words(self):
        """Fix round 2: a result imported twice, once with no range, was named by no share link."""
        db = dbm.connect()
        t = D(-10) + "T08:00:00"
        for turn in (1, -1):
            pid = prof.create_profile(db, f"Twice {turn} (fictional)", owner_id=self.uid["robin"])
            with dbm.transaction(db):
                for rng in ("Negative", "")[::turn]:
                    records.store(db, pid, {"events": [{"id": 1, "t": t, "k": "labitem", "title": "Nitrite", "sub": "", "hidden": 1}],
                                            "details": {"1": {"type": "result", "name": "Nitrite", "rows": [["Nitrite", "Positive", "", rng, ""]]}},
                                            "costs": [], "labs": [{"name": "Nitrite", "unit": "", "panel": "", "pts": [], "txt": [[t, "Positive"]]}]}, "upload", fmt="csv")
            token, _ = self.make(pid=pid, sections=["results"])
            self.assertEqual(self.view(token).json().get("notJudged"), ["Nitrite"], turn)
        db.close()

    def test_a_stored_series_of_odd_shapes(self):
        """(0.3.0 security pass) a series stored before importers.check refused odd shapes ("unlisted": ["0"], a name
        or reported name given as a list): every share link with Lab results answered its holder 500. It opens, each
        series kept, one named by a list under its words joined."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Odd shapes (fictional)", owner_id=self.uid["robin"])
        pt = [[D(-10) + "T08:00:00", 95, 70, 99, "", "95"]]
        odd = {"Glucose": {"unlisted": ["0"]}, "Sodium": {"reported": ["Na"]}, "Potassium": {"apart": ["0"]},
               "Chloride": {"same": ["0"]}, "Urea": {"name": ["Urea"]}}
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "costs": [],
                                    "labs": [{"name": n, "unit": "mg/dL", "txt": [], "pts": pt} for n in odd]}, "dataset")
            for r in db.execute("SELECT id, body FROM series WHERE profile_id=?", (pid,)).fetchall():
                b = records._dec(r["body"])
                db.execute("UPDATE series SET body=? WHERE id=?", (records._enc({**b, **odd[b["name"]]}), r["id"]))
            records._bump(db, pid)
        db.close()
        token, _ = self.make(pid=pid, sections=["results"], **{"from": D(-100)})
        j = self.view(token).json()
        self.assertEqual(sorted(s["name"] for s in j["results"]), ["Chloride", "Glucose", "Potassium", "Sodium", "Urea"])

    def test_labs_by_sanguitys_names(self):   # #1332
        """a lab the owner didn't rename goes by Sanguity's name for it (lab-aliases.json's display), worked out over
        the profile's labs, not said to be renamed; the owner's rename still wins; the series' name stays as it is"""
        db = dbm.connect()
        pid = prof.create_profile(db, "Sanguity's names (fictional)", owner_id=self.uid["robin"])
        pt = lambda v: [[D(-30) + "T08:00:00", v, None, None, ""]]
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "costs": [],
                                    "labs": [{"name": "Platelet Count", "unit": "K/uL", "panel": "CBC", "txt": [], "pts": pt(250)},
                                             {"name": "Glucose, Blood", "unit": "mg/dL", "panel": "BMP", "txt": [], "pts": pt(90)},
                                             {"name": "Glucose", "unit": "mg/dL", "panel": "BMP", "txt": [], "pts": pt(91)},
                                             {"name": "Eosinophils %", "unit": "%", "panel": "CBC", "txt": [], "pts": pt(2)}]}, "dataset")
        db.close()
        path = f"/api/profiles/{pid}/settings/labNicknames"
        for nick, want in (({"Fictional Marker Q": "Marker Q"}, [("Eosinophils (%)", None), ("Glucose", None), ("Glucose, Blood", None),
                                                                  ("Platelets", None)]),
                           ({"Platelet Count": "Thrombocytes", "Eosinophils %": "Eosinophils %"},
                            [("Eosinophils %", None), ("Glucose", None), ("Glucose, Blood", None), ("Thrombocytes", True)]),
                           # (#1335) a name that reads as Sanguity's (the default "Platelets", one only recased) is no rename
                           ({"Platelet Count": "Platelets", "Eosinophils %": "eosinophils (%)", "Glucose, Blood": "Blood glucose"},
                            [("Blood glucose", True), ("eosinophils (%)", None), ("Glucose", None), ("Platelets", None)])):
            r = self.c["robin"].put(path, json={"value": nick}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            token, _ = self.make(pid=pid, sections=["results"])
            j = self.view(token).json()
            self.assertEqual([(s["label"], s.get("renamed")) for s in j["results"]], want, f"{nick}: beside a series named Glucose, "
                             "Glucose, Blood keeps its own name")
            self.assertNotIn("labNames", json.dumps(j), "Sanguity's names for the profile's labs aren't sent whole")
            # (#1335) the link's form lists them as the link will show them, by the same names in the same order, each
            # with its series' name (what the link keeps), "renamed" where it's the owner's rename
            listed = self.c["robin"].get(f"/api/profiles/{pid}/links").json()["labs"]
            self.assertEqual([(x["label"], x.get("renamed")) for x in listed], want, f"{nick}: the form's labs")
            self.assertEqual(sorted(x["name"] for x in listed), ["Eosinophils %", "Glucose", "Glucose, Blood", "Platelet Count"])
            self.assertEqual({x["name"] for x in listed if x["label"] in ("Platelets", "Thrombocytes")}, {"Platelet Count"})

    def test_no_end_date_and_no_start(self):
        token, _ = self.make(sections=["visits"])
        self.assertEqual(sorted(v["title"] for v in self.view(token).json()["visits"]), ["Annual physical", "Long-ago visit OLDVISIT"])

    def test_a_long_section_sends_its_latest_rows_and_show_all_the_rest(self):   # #498
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Many claims (fictional)", owner_id=self.uid["robin"])
            with dbm.transaction(db):
                records.store(db, pid, {"events": [{"id": i, "t": D(-i), "k": "visit", "title": f"Visit {i}", "sub": ""} for i in range(1, 46)],
                                        "costs": [{"id": i, "d": D(-i), "billed": 10.0 * i, "title": f"Claim {i}", "prov": "Riverside Clinic"}
                                                  for i in range(1, 46)],
                                        "labs": [], "details": {}}, "dataset")
        finally:
            db.close()
        few, many = share_links.FIRST, share_links.MANY
        token, link = self.make(pid=pid, sections=["visits", "costs", "medications"], label="Long")
        r = self.view(token)
        j = r.json()
        self.assertEqual(j["cut"], {"visits": 45, "costs": 45}, "the long ones, with how many rows they have")
        self.assertEqual([c["title"] for c in j["costs"]], [f"Claim {i}" for i in range(1, few + 1)], "the latest rows only")
        self.assertEqual(len(j["visits"]), few)
        self.assertNotIn(f"Claim {few + 1}", r.text)
        all_ = client().post("/api/share/view", json={"token": token, "section": "costs"}, headers=H)
        self.assertEqual(all_.status_code, 200, all_.text)
        self.assertEqual(list(all_.json()), ["costs"], "that section and nothing else")
        self.assertEqual([c["title"] for c in all_.json()["costs"]], [f"Claim {i}" for i in range(1, 46)])
        for section in ("medications", "results", "journal", "nonsense", ""):   # not long, not in the link, or no section
            self.assert_bare(client().post("/api/share/view", json={"token": token, "section": section}, headers=H))
        self.assert_bare(client().post("/api/share/view", json={"token": "y" * 43, "section": "costs"}, headers=H))
        # each view logged: the opening, and the Show all as a view of its section (not another opening)
        log = self.c["robin"].get(f"/api/profiles/{pid}/activity?action=link").json()
        views = [e["detail"] for e in log if e["detail"].get("change") == "view" and e["detail"].get("link") == link["id"]]
        self.assertEqual(sorted(views, key=lambda d: "all" in d), [{"change": "view", "link": link["id"], "label": "Long"},
                                                                   {"change": "view", "link": link["id"], "label": "Long", "all": "Costs and claims"}])
        listed = {l["id"]: l for l in self.c["robin"].get(f"/api/profiles/{pid}/links").json()["links"]}
        self.assertEqual(listed[link["id"]]["views"], 1)
        token, _ = self.make(pid=pid, sections=["costs"], **{"from": D(-many)})   # 40 claims: all of them, nothing cut
        j = self.view(token).json()
        self.assertEqual((len(j["costs"]), j["cut"]), (many, {}))

    # ---------------------------------------------------------------- the token and what's stored

    def test_only_the_hash_is_stored_and_the_rest_is_encrypted(self):
        token, link = self.make(label="Dr. Rivera", sections=["results"], labs=["Hemoglobin"])
        db = dbm.connect()
        try:
            row = dict(db.execute("SELECT * FROM share_links WHERE id=?", (link["id"],)).fetchone())
            dump = json.dumps(row)
            self.assertNotIn(token, dump)
            self.assertNotIn("Rivera", dump)
            self.assertNotIn("Hemoglobin", dump)
            self.assertTrue(row["label"].startswith(crypto.FIELD) and row["scope"].startswith(crypto.FIELD))
            self.assertEqual(len(row["token_hash"]), 64)
            self.assertGreaterEqual(len(token), 43, "256 bits")
        finally:
            db.close()
        listed = self.c["robin"].get(f"/api/profiles/{self.pid}/links").json()
        self.assertNotIn(token, json.dumps(listed))
        self.assertIn({"name": "Hemoglobin", "label": "Hemoglobin"}, listed["labs"])
        self.assertEqual([s["id"] for s in listed["sections"]], [s for s in share_links.SECTION_IDS if s not in measures.IDS and s not in ("journal_photos", "insurance")],
                         "every section, but a measure, the journal's photos (#161) or insurance cards (#1137), only when the profile has some (#225)")

    def test_the_name_they_see(self):   # #1678
        """The link's page is headed by the name its maker chose for the person ("seen_as"), kept in the link's
        encrypted scope; spaces collapsed and direction controls left out; at most a profile name's 80 characters; an
        empty one, or the profile's own name, keeps nothing, and the page is headed by the profile's name as it reads
        at each view, as a link made before it was asked is."""
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "My records", owner_id=self.uid["robin"])   # its own: links' MAX_ACTIVE
        finally:
            db.close()
        token, link = self.make(pid=pid, seen_as="  Ana ‮Ruiz  ")
        self.assertEqual(self.view(token).json()["profile"], "Ana Ruiz")
        self.assertEqual(link["seenAs"], "Ana Ruiz", "the owners' list says it")
        db = dbm.connect()
        try:
            row = dict(db.execute("SELECT * FROM share_links WHERE id=?", (link["id"],)).fetchone())
            self.assertNotIn("Ruiz", json.dumps(row), "encrypted, with the rest of the link's choices")
            self.assertEqual(json.loads(crypto.dec(row["scope"]))["seenAs"], "Ana Ruiz")
        finally:
            db.close()
        for typed in ("", "   ", None, " My  records "):
            token, link = self.make(pid=pid, seen_as=typed)
            self.assertEqual(self.view(token).json()["profile"], "My records")
            self.assertNotIn("seenAs", link, "nothing kept: the profile's name, as it reads at each view")
        # (review) control and format characters alone (zero-width space, word joiner, BOM, NUL, BEL) are no name: the
        # profile's, not a blank heading; inside a name they're left out, and another kind of space is a plain one
        for typed in ("\u200b", "\ufeff\u2060", "\x00\x07", " \u200b \u00a0\u2003 "):
            r = self.c["robin"].post(f"/api/profiles/{pid}/links", json={"sections": ["visits"], "seen_as": typed}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("seenAs", r.json()["link"], repr(typed))
            self.assertEqual(self.view(r.json()["path"].split("#", 1)[1]).json()["profile"], "My records", repr(typed))
        token, link = self.make(pid=pid, seen_as="An\u200ba\u00a0Ru\x07iz\ufeff")
        self.assertEqual((link["seenAs"], self.view(token).json()["profile"]), ("Ana Ruiz", "Ana Ruiz"))
        token, _ = self.make(pid=pid, seen_as="x" * 80)
        self.assertEqual(self.view(token).json()["profile"], "x" * 80)
        for bad, status in (("x" * 81, 400), ("x" * 500, 422), (["Ana"], 422)):
            r = self.make(pid=pid, status=status, seen_as=bad)
            if status == 400:
                self.assertIn("name they'll see", r.json()["detail"])
        r = self.c["robin"].post(f"/api/profiles/{pid}/links", content=b'{"sections": ["visits"], "seen_as": "Ana \\ud800"}',
                                 headers={**H, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 400, "the app's own check of every body's text (main)")
        token, link = self.make(pid=pid)   # made as before it was asked: nothing kept, headed by the profile's name
        db = dbm.connect()
        try:
            self.assertNotIn("seenAs", json.loads(crypto.dec(db.execute("SELECT scope FROM share_links WHERE id=?", (link["id"],)).fetchone()[0])))
            db.execute("UPDATE profiles SET name='Ana Ruiz (renamed)' WHERE id=?", (pid,))
        finally:
            db.close()
        self.assertEqual(self.view(token).json()["profile"], "Ana Ruiz (renamed)")

    def test_no_cookie_is_set_and_none_is_read(self):
        token, _ = self.make()
        r = self.view(token)
        self.assertNotIn("set-cookie", r.headers)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(r.headers["referrer-policy"], "no-referrer")
        # a signed-in browser opening it is still just a holder of the link: the view is logged as the link, not them
        self.view(token, c=self.c["kim"])
        log = self.c["robin"].get(f"/api/profiles/{self.pid}/activity?action=link").json()
        self.assertEqual(log[0]["actor"], "share link")
        self.assertIsNone(log[0]["actor_id"])
        self.assertFalse(log[0]["actor_removed"])

    # ---------------------------------------------------------------- refusals: always the same bare 404

    def test_wrong_malformed_and_missing_tokens(self):
        token, _ = self.make()
        for bad in [token[:-1] + ("A" if token[-1] != "A" else "B"), "x" * 43, "short", "x" * 200, "../../etc", ""]:
            self.assert_bare(self.view(bad, 404))
        share_links.throttle._fails.clear()
        for body in [b"not json", b"[1, 2]", b'{"token": 5}', b"{}", b'{"token": "' + b"a" * 2000 + b'"}']:
            r = client().post("/api/share/view", content=body, headers={**H, "Content-Type": "application/json"})
            self.assert_bare(r)
        self.assertEqual(client().get("/api/share/view").status_code, 405)
        self.assertEqual(client().post("/api/share/view", json={"token": token}).status_code, 403, "the cross-site check applies")

    def test_revoked_expired_and_maker_no_longer_owner(self):
        token, link = self.make(who="ash")
        self.view(token)
        r = self.c["robin"].delete(f"/api/profiles/{self.pid}/links/{link['id']}", headers=H)   # any owner can revoke
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["link"]["state"], "revoked")
        self.assertEqual(r.json()["link"]["revoked_by"], "robin")
        self.assert_bare(self.view(token, 404))
        self.assertEqual(self.c["robin"].delete(f"/api/profiles/{self.pid}/links/{link['id']}", headers=H).status_code, 404)

        token, link = self.make()
        db = dbm.connect()
        try:
            db.execute("UPDATE share_links SET expires=? WHERE id=?", (dbm.now() - 1, link["id"]))
            self.assert_bare(self.view(token, 404))
            states = {l["id"]: l["state"] for l in self.c["robin"].get(f"/api/profiles/{self.pid}/links").json()["links"]}
            self.assertEqual(states[link["id"]], "expired")

            # its maker no longer an owner, however that came about: stopped for good, as it's looked at (#590: it
            # opened again once they were an owner again)
            token, link = self.make(who="ash")
            db.execute("UPDATE memberships SET role='editor' WHERE user_id=? AND profile_id=?", (self.uid["ash"], self.pid))
            self.assert_bare(self.view(token, 404))
            db.execute("UPDATE memberships SET role='owner' WHERE user_id=? AND profile_id=?", (self.uid["ash"], self.pid))
            self.assert_bare(self.view(token, 404))
            token, link = self.make(who="ash")
            db.execute("UPDATE users SET disabled=1 WHERE id=?", (self.uid["ash"],))
            self.assert_bare(self.view(token, 404))
            db.execute("UPDATE users SET disabled=0 WHERE id=?", (self.uid["ash"],))
            self.assert_bare(self.view(token, 404))
            states = {l["id"]: l["state"] for l in self.c["robin"].get(f"/api/profiles/{self.pid}/links").json()["links"]}
            self.assertEqual(states[link["id"]], "maker_not_owner")
        finally:
            db.close()

    def test_a_link_stopped_with_its_maker_stays_stopped(self):   # #590
        states = lambda: {l["id"]: l["state"] for l in self.c["robin"].get(f"/api/profiles/{self.pid}/links").json()["links"]}
        put = lambda role: self.assertEqual(self.c["robin"].put(f"/api/profiles/{self.pid}/members", json={"username": "ash", "role": role},
                                                                headers=H).status_code, 200)
        # made a viewer, then an owner again
        token, link = self.make(who="ash")
        self.view(token)
        put("viewer")
        self.assertEqual(states()[link["id"]], "maker_not_owner")
        put("owner")
        self.assert_bare(self.view(token, 404))
        self.assertEqual(states()[link["id"]], "maker_not_owner")
        self.assertEqual(self.c["robin"].delete(f"/api/profiles/{self.pid}/links/{link['id']}", headers=H).status_code, 404)   # nothing left to revoke
        # taken off the profile, then given it back as an owner
        token, link = self.make(who="ash")
        r = self.c["robin"].delete(f"/api/profiles/{self.pid}/members/{self.uid['ash']}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        put("owner")
        self.assert_bare(self.view(token, 404))
        self.assertEqual(states()[link["id"]], "maker_not_owner")
        # one stopped before this fix, never looked at since: it stays stopped when its maker is an owner again
        token, link = self.make(who="ash")
        db = dbm.connect()
        try:
            db.execute("UPDATE memberships SET role='editor' WHERE user_id=? AND profile_id=?", (self.uid["ash"], self.pid))
            put("owner")
            self.assert_bare(self.view(token, 404))
        finally:
            db.close()
        # an owner's other links, and other owners' links, are untouched
        token, link = self.make()
        put("editor")
        put("owner")
        self.view(token)

    def test_throttled(self):
        for _ in range(share_links.ShareThrottle.FREE["bad"]):
            self.view("y" * 43, 404)
        r = self.view("y" * 43, 429)
        self.assertIn("retry-after", r.headers)
        token, _ = self.make()
        self.view(token)   # a working link still opens from that address (#203: it may be a shared proxy's)
        share_links.throttle._fails.clear()
        for _ in range(share_links.ShareThrottle.FREE["link"]):
            self.view(token)
        self.view(token, 429)

    # ---------------------------------------------------------------- logging

    def test_every_view_is_logged_without_the_token(self):
        token, link = self.make(label="For Mum")
        for _ in range(3):
            self.view(token)
        log = self.c["robin"].get(f"/api/profiles/{self.pid}/activity?action=link").json()
        views = [e for e in log if e["detail"].get("change") == "view" and e["detail"].get("link") == link["id"]]
        self.assertEqual(len(views), 3)
        self.assertEqual(views[0]["detail"]["label"], "For Mum")
        self.assertTrue(views[0]["ip"])
        made = [e for e in log if e["detail"].get("change") == "create" and e["detail"].get("link") == link["id"]]
        self.assertEqual(made[0]["actor"], "robin")
        self.assertNotIn(token, json.dumps(log))
        listed = {l["id"]: l for l in self.c["robin"].get(f"/api/profiles/{self.pid}/links").json()["links"]}
        self.assertEqual(listed[link["id"]]["views"], 3)
        self.assertIsNotNone(listed[link["id"]]["last_viewed"])

    def test_the_security_log_never_holds_a_token(self):
        seen = []
        h = logging.Handler()
        h.emit = lambda rec: seen.append(rec.getMessage())
        lg = logging.getLogger("sanguity.security")
        lg.addHandler(h)
        old = lg.level
        lg.setLevel(logging.INFO)
        try:
            token, _ = self.make()
            self.view(token)
            self.view("z" * 43, 404)
        finally:
            lg.removeHandler(h)
            lg.setLevel(old)
        self.assertTrue(any("share.refused" in m for m in seen))
        self.assertFalse(any(token in m or "z" * 43 in m for m in seen))

    # ---------------------------------------------------------------- who manages links, and what they may ask for

    def test_only_owners_manage_links(self):
        token, link = self.make()
        for who, status in (("kim", 403), ("lee", 403), ("zed", 404)):
            self.assertEqual(self.c[who].get(f"/api/profiles/{self.pid}/links").status_code, status, who)
            self.make(who=who, status=status)
            self.assertEqual(self.c[who].delete(f"/api/profiles/{self.pid}/links/{link['id']}", headers=H).status_code, status, who)
        self.assertEqual(client().get(f"/api/profiles/{self.pid}/links").status_code, 401)
        # a link of one profile can't be revoked through another
        self.assertEqual(self.c["robin"].delete(f"/api/profiles/{self.other}/links/{link['id']}", headers=H).status_code, 404)
        self.view(token)

    def test_checks_what_it_is_asked_for(self):
        for body in ({"sections": []}, {"sections": ["everything"]}, {"sections": ["visits"], "labs": ["Hemoglobin"]},
                     {"from": D(0), "to": D(-5)}, {"from": "2026-02-30"}, {"from": "yesterday"}, {"hours": 0},
                     {"hours": share_links.MAX_HOURS + 1}, {"label": "x" * 81}):
            self.make(status=400, **body)
        self.make(status=422, hours="a week")
        token, link = self.make(hours=1)
        self.assertLessEqual(link["expires"] - link["created"], 3600)

    def test_at_most_so_many_working_links(self):
        db = dbm.connect()
        try:
            db.execute("UPDATE share_links SET revoked=? WHERE profile_id=?", (dbm.now(), self.other))
        finally:
            db.close()
        for _ in range(share_links.MAX_ACTIVE):
            self.make(pid=self.other)
        r = self.make(pid=self.other, status=400)
        self.assertIn("Revoke one first", r.json()["detail"])
        db = dbm.connect()
        try:
            db.execute("UPDATE share_links SET revoked=? WHERE profile_id=?", (dbm.now(), self.other))
        finally:
            db.close()
        self.make(pid=self.other)

    def test_ended_links_are_pruned_after_a_while(self):
        token, link = self.make()
        db = dbm.connect()
        try:
            db.execute("UPDATE share_links SET revoked=? WHERE id=?", (dbm.now() - (share_links.KEEP_ENDED_DAYS + 1) * 86400, link["id"]))
            self.make()   # (its row id may be the pruned one's again)
            from server import security as sec
            self.assertIsNone(db.execute("SELECT 1 FROM share_links WHERE token_hash=?", (sec.token_hash(token),)).fetchone())
        finally:
            db.close()

    def test_deleting_the_profile_deletes_its_links(self):
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Short-lived (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        token, _ = self.make(pid=pid)
        r = self.c["robin"].request("DELETE", f"/api/profiles/{pid}", json={"confirm_name": "Short-lived (fictional)"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assert_bare(self.view(token, 404))
        db = dbm.connect()
        try:
            self.assertIsNone(db.execute("SELECT 1 FROM share_links WHERE profile_id=?", (pid,)).fetchone())
        finally:
            db.close()

    # ---------------------------------------------------------------- the page and the web server

    # ---------------------------------------------------------------- the phone's and watch's measures (#225)

    @classmethod
    def phone_profile(cls):
        if getattr(cls, "ppid", None):
            return cls.ppid
        path = os.path.join(TMP, "phone", "daily.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps(PHONE).encode())
        db = dbm.connect()
        cls.ppid = prof.create_profile(db, "Sam Example (fictional)", owner_id=cls.uid["robin"], watch_file=path)
        with dbm.transaction(db):
            records.store(db, cls.ppid, {"events": [{"id": 1, "t": D(-200), "k": "immunization", "title": "Hepatitis B vaccine FICTIONAL"}],
                                         "labs": [], "details": {"1": {"dose": "1 mL"}}}, "dataset")
        db.close()
        return cls.ppid

    def test_measures_offered_when_present_and_only_when_ticked(self):
        pid = self.phone_profile()
        offered = [s["id"] for s in self.c["robin"].get(f"/api/profiles/{pid}/links").json()["sections"]]
        self.assertEqual([s for s in offered if s in measures.IDS], ["home_bp", "glucose", "temperature", "oxygen", "immunizations", "ecg"])
        self.assertNotIn("cycle", share_links.SECTION_IDS, "cycle tracking is never offered for a link (#183)")
        token, _ = self.make(pid=pid, sections=["visits", "results", "medications", "about"])   # the form's usual ones: none ticked
        text = self.view(token).text
        for word in ("Fictional cuff", "132/84", "Sinus", "Hepatitis", "glucose", "SpO2", "home_bp"):
            self.assertNotIn(word, text)

    def test_measures_in_a_link_and_its_range(self):
        pid = self.phone_profile()
        token, link = self.make(pid=pid, sections=["home_bp", "glucose", "temperature", "oxygen", "immunizations", "ecg"],
                                **{"from": D(-20), "to": D(-3)})
        self.assertEqual(link["sections"], ["home_bp", "glucose", "temperature", "oxygen", "immunizations", "ecg"])
        j = self.view(token).json()
        self.assertEqual([s["id"] for s in j["sections"]], link["sections"])
        self.assertTrue(all(s["what"] for s in j["sections"]))
        self.assertEqual(j["home_bp"]["rows"], [[D(-9) + "T08:00", "132/84", "68", "Fictional cuff (Health Connect)"]],
                         "only the readings in the range: not the one 40 days ago, nor the one 2 days ago")
        self.assertEqual(j["home_bp"]["lead"], ["1 reading · average 132/84 mmHg · highest systolic 132, highest diastolic 84"])
        self.assertEqual([r[0] for r in j["glucose"]["rows"]], [D(-4), D(-5)])
        self.assertIn("standard published ranges", j["glucose"]["note"])
        self.assertEqual(j["temperature"]["rows"][0][1], "37.4", "°C: the units of the owner who made it")
        self.assertEqual(j["oxygen"]["rows"], [[D(-10), "97.2", ""]])
        self.assertEqual(j["immunizations"]["rows"], [], "the vaccine was given before the range")
        self.assertEqual(j["ecg"]["rows"], [[D(-6), "ECG: Sinus Rhythm", "72 bpm average"]])
        for k in ("metrics", "bp_readings", "ecg_waves", "samples", "tz", "last_payload"):
            self.assertNotIn(f'"{k}"', json.dumps(j))
        token, _ = self.make(pid=pid, sections=["immunizations"])
        self.assertEqual(self.view(token).json()["immunizations"]["rows"], [[D(-200), "Hepatitis B vaccine FICTIONAL", "1 mL", ""]])

    def test_targets_only_when_ticked(self):   # #234
        pid = self.phone_profile()
        offered = lambda: [s["id"] for s in self.c["robin"].get(f"/api/profiles/{pid}/links").json()["sections"]]
        self.assertNotIn("targets", offered(), "none entered: not offered")
        put = lambda t: self.c["robin"].put(f"/api/profiles/{pid}/person", json={"targets": t}, headers=H)
        self.assertEqual(put({"bp": {"sysHigh": 130, "diaHigh": 80, "by": "Dr. Fictional Example"}}).status_code, 200)
        try:
            self.assertIn("targets", offered())
            token, _ = self.make(pid=pid, sections=["home_bp"], **{"from": D(-20), "to": D(-3)})
            text = self.view(token).text
            self.assertNotIn("Dr. Fictional Example", text, "not ticked: not shown")
            self.assertNotIn("targets", self.view(token).json())
            token, _ = self.make(pid=pid, sections=["home_bp", "targets"], **{"from": D(-20), "to": D(-3)})
            j = self.view(token).json()
            self.assertEqual(j["targets"]["rows"], [["Blood pressure", "up to 130/80 mmHg", "Dr. Fictional Example", "", "1 of 1 reading above it"]])
            self.assertIn("Sanguity doesn't suggest targets", j["targets"]["lead"][0])
        finally:
            put({"bp": None})

    def test_typed_glucose_and_oxygen_in_a_link(self):
        """#232: glucose and blood oxygen typed in at home are in a link's sections, in its dates and in the units of the
        owner who made it: glucose each with its time and meal note (one the phone sent too, once), oxygen one by one."""
        path = os.path.join(TMP, "typed", "daily.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps(TYPED).encode())
        db = dbm.connect()
        pid = prof.create_profile(db, "Alex Example (fictional)", owner_id=self.uid["robin"], watch_file=path)
        db.close()
        offered = [s["id"] for s in self.c["robin"].get(f"/api/profiles/{pid}/links").json()["sections"]]
        self.assertEqual([s for s in offered if s in measures.IDS], ["glucose", "oxygen"])
        token, _ = self.make(pid=pid, sections=["glucose", "oxygen"], **{"from": D(-20), "to": D(-3)})
        j = self.view(token).json()
        g, o = j["glucose"], j["oxygen"]
        self.assertEqual(g["rows"], [[D(-5), "Typed in, 07:45, before a meal", "104", "104"], [D(-6), "Meter: 1", "99", "99"]],
                         "in the range only; the reading the phone sent too, once")
        self.assertEqual(g["lead"], ["2 meter readings (1 typed in) · average 102 mg/dL · lowest 99, highest 104"])
        self.assertIn("typed in", g["note"])
        self.assertEqual(o["rows"], [[D(-4), "Typed in, 08:05", "97", ""], [D(-8), "Watch, the day's average", "96.5", "93"]])
        self.assertEqual(o["lead"], ["1 day · average 96.5% · lowest 93%", "1 reading typed in · average 97%"])
        self.assertIn("typed in at home", o["note"])
        self.assertNotIn("glucose_readings", json.dumps(j))
        c = self.c["robin"]
        try:   # the owner's units (#41) at the time of viewing
            c.put("/api/settings/user/units", json={"value": {"lab": "si"}}, headers=H)
            g = self.view(token).json()["glucose"]
            self.assertEqual(g["cols"][2][0], "Low–high (mmol/L)")
            self.assertEqual(g["rows"][0][1:], ["Typed in, 07:45, before a meal", "5.8", "5.8"])
        finally:
            c.put("/api/settings/user/units", json={"value": {}}, headers=H)

    def test_page_and_nginx_routes(self):
        html = read("www", "share.html")
        self.assertIn('<script src="js/share.js" defer></script>', html)
        self.assertIn('<script src="js/dates.js" defer></script>', html)
        self.assertNotRegex(html, r"<script>(?!</script>)", "no inline script (CSP)")
        js = read("www", "js", "share.js")
        self.assertIn('credentials: "omit"', js)
        self.assertNotIn("innerHTML", js)
        self.assertIn("location.hash", js)
        conf = read("nginx.conf")
        self.assertIn("location = /share.html { }", conf)
        block = re.search(r"location = /api/share/view \{(.*?)\n    \}", conf, re.S).group(1)
        self.assertIn('proxy_set_header Cookie "";', block)
        self.assertIn("limit_except POST", block)
        self.assertIn("client_max_body_size 1k;", block)
        self.assertNotIn("add_header Content-Security-Policy", block)


NEEDS_NODE = unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
@NEEDS_NODE
class PageOrder(unittest.TestCase):
    """www/js/share.js: what a link's page shows first, and its claims"""

    def test_medications_and_labs_first_and_claims_folded(self):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import DOM_PAGE, page_html, page_js
        got = page_js("""(async () => { for (let i = 0; i < 60; i++) { runTimers(); await null; }
          const b = document.querySelector('.share-unfold'), f = document.getElementById('shareFold'), now = () => [b.getAttribute('aria-expanded'), f.classList.contains('open')];
          const out = [document.querySelectorAll('#shareBody section').map(s => s.id), document.querySelectorAll('#shareBar .chip').map(c => c.textContent), b.textContent, f.querySelectorAll('tbody tr').length, now()];
          b.click(); out.push(now()); b.click(); out.push(now()); document.querySelectorAll('#shareBar .chip').at(-1).click(); return [...out, now()]; })()""",
                      ["util.js", "util-app.js", "dates.js", "ranges.js", "chartkit.js", "units.js", "lab-ledger.js", "share.js"],
                      DOM_PAGE + page_html("share.html") + """
            document.fonts = {addEventListener() {}}; history.replaceState = () => {}; location.hash = "#" + "a".repeat(30); N.prototype.getBoundingClientRect = () => ({width: 1, top: 0, bottom: 9});
            var scrollY = 0, getComputedStyle = () => ({}), fetch = async () => ({ok: true, status: 200, json: async () => ({profile: "Ana (fictional)", expires: 1, visits: [], results: [], medications: [],
              sections: ["visits", "results", "medications", "journal", "costs"].map(id => ({id, label: id, what: ""})), journal: [], cut: {costs: 45},
              costs: [{t: "2026-01-02", title: "Visit", provider: "Clinic", billed: 5, paid: 3, owe: 2}]})});""")
        order = ["medications", "results", "visits", "journal", "costs"]
        self.assertEqual(got[:4], [["share-" + s for s in order], order, "45 claims", 1])
        self.assertEqual(got[4:], [["false", False], ["true", True], ["false", False], ["true", True]], "shut; opened and shut by its button; opened by its chip")
        css = read("www", "css", "share.css")
        self.assertIn("@media screen{.share-fold:not(.open){display:none}}", css, "on paper the claims are always there")

    def test_a_medication_started_again_says_when_it_wasnt_taken(self):
        from pagejs import DOM_PAGE, page_html, page_js
        row = {"name": "Fictarin 1 mg", "status": "", "instructions": "Daily", "since": "2026-11-01", "until": None}
        got = page_js(f"""[{{}}, {{gaps: [{{stopped: "2026-11-20", again: "2026-12-15"}}]}}, {{gaps: [{{again: "2026-12-15"}}]}}, {{gaps: [{{stopped: "2026-11-20", again: "2999-12-15"}}]}}].map(x => {{ const box = new N("div"); box.append(SH_DRAW.medications([{{...{json.dumps(row)}, ...x}}]));
          return [...box.querySelectorAll("tbody td, tbody th")].map(c => c.textContent.replaceAll("\u00a0", " ")); }})""",
                      ["util.js", "util-app.js", "dates.js", "ranges.js", "chartkit.js", "units.js", "lab-ledger.js", "share.js"],
                      DOM_PAGE + page_html("share.html") + """document.fonts = {addEventListener() {}}; history.replaceState = () => {}; location.hash = ""; var scrollY = 0, getComputedStyle = () => ({}), fetch = async () => ({ok: false, status: 404, json: async () => ({})});""")
        self.assertEqual(got, [["Fictarin 1 mg", "Daily", "Nov 1, 2026", "—"], *(["Fictarin 1 mg", "Daily", "Nov 1, 2026; " + x, "—"] for x in (
            "stopped Nov 20, 2026, started again Dec 15, 2026", "started again Dec 15, 2026", "stopped Nov 20, 2026, starts again Dec 15, 2999"))])


# share-links.js's globals at load, and el() as a plain tree, for its #1679 note
LOCAL_PAGE = ("var matchMedia = () => ({matches: false}), ME = null;"
              "var el = (tag, attrs, ...kids) => ({tag, attrs: attrs || {}, kids: kids.flat(Infinity).filter(k => k != null && k !== false)});"
              "var said = x => typeof x === 'string' ? x : (x.attrs.text || '') + x.kids.map(said).join('');")


@NEEDS_NODE
class LocalAddress(unittest.TestCase):
    """(#1679) A share link made at the app's local address (127.0.0.1, a LAN IP, a home-network name) was offered with
    no word that someone outside can't open it. localAddress(hostname) decides, from the link's own URL; localLinkNote
    is the note beside the link: none for a public address."""

    def local(self, hosts):
        from pagejs import page_js
        return page_js(f"{json.dumps(hosts)}.map(h => localAddress(new URL('http://' + h + ':8000/share.html#x').hostname))",
                       ["share-links.js"], LOCAL_PAGE)

    def test_local_and_private_addresses(self):
        hosts = ["localhost", "app.localhost", "localhost.", "127.0.0.1", "127.8.9.10", "0.0.0.0", "[::1]", "10.0.0.5", "10.255.1.1",
                 "172.16.0.1", "172.31.255.254", "192.168.1.20", "169.254.3.4", "100.64.0.1", "100.127.9.9",
                 "[fc00::1]", "[fd12:3456::1]", "[fe80::1]", "[febf::9]", "[::ffff:192.168.1.1]", "[::ffff:127.0.0.1]",
                 "nas", "my-server", "nas.local", "box.lan", "box.home.arpa", "host.docker.internal", "sanguity-dev.test", "NAS.LOCAL"]
        self.assertEqual(dict(zip(hosts, self.local(hosts))), {h: True for h in hosts})

    def test_public_addresses(self):
        hosts = ["records.example.com", "8.8.8.8", "172.15.0.1", "172.32.0.1", "192.169.0.1", "11.0.0.1", "169.255.0.1", "100.63.0.1",
                 "100.128.0.1", "[2001:db8::1]", "[fc::1]", "[::ffff:8.8.8.8]", "fcbank.com", "fd.example.com", "febfoo.org",
                 "localhost.example.com", "local.example.com", "test.example.org", "mytest.com"]
        self.assertEqual(dict(zip(hosts, self.local(hosts))), {h: False for h in hosts})

    def note(self, url, admin):
        from pagejs import page_js
        return page_js(f"(n => n && [said(n), JSON.stringify(n)])(localLinkNote({json.dumps(url)}))", ["share-links.js"],
                       LOCAL_PAGE + f"ME = {{user: {{is_admin: {json.dumps(admin)}}}}};")

    def test_note_beside_a_local_link(self):
        for url in ("http://127.0.0.1:8740/share.html#tok", "http://192.168.68.54:8740/share.html#tok", "http://nas.local/share.html#tok"):
            for admin in (True, False):
                text, tree = self.note(url, admin)
                self.assertIn("This link uses a local address, so it opens only on this computer or its network. "
                              "Someone outside, like a doctor's office, can't open it.", text, url)
                self.assertIn("Settings → Install → General → Host", text)
                # an admin, who can set it, gets a link there; anyone else is told an admin sets it, with no link
                self.assertEqual('"href":"settings.html#gen-host"' in tree, admin, (url, admin, tree))
                self.assertEqual("an admin" in text, not admin, (url, admin, text))

    def test_the_note_offers_the_sharing_port_too(self):   # (#1339) not only the whole app at a public address
        for admin in (True, False):
            text, tree = self.note("http://192.168.68.54:8740/share.html#tok", admin)
            self.assertIn("Settings → Install → General → Sharing port", text)
            self.assertIn("it opens only the links and feeds you mark, not the rest of Sanguity.", text)
            self.assertEqual('"href":"settings.html#gen-sharing"' in tree, admin, (admin, tree))

    def test_a_local_sharing_address_is_never_called_the_internet(self):
        """(#1339) A sharing address may be a local one (http://192.168.1.20:8732): a link there, or left off it, has
        the note, which points to where the sharing address is set; ticking the box wouldn't make it open anywhere."""
        from pagejs import page_js
        def note(url, address, admin):   # noqa: E306
            return page_js(f"(n => n && [said(n), JSON.stringify(n)])(localLinkNote({json.dumps(url)}, {json.dumps(address)}))", ["share-links.js"],
                           LOCAL_PAGE + f"ME = {{user: {{is_admin: {json.dumps(admin)}}}}};")
        local, out = "http://192.168.1.20:8732", "https://share.example.org"
        for url in (local + "/share.html#tok", "http://192.168.1.20:8730/share.html#tok"):
            for admin in (True, False):
                text, tree = note(url, local, admin)
                self.assertIn("This link uses a local address", text)
                self.assertIn("Settings → Install → General → Sharing port", text)
                self.assertNotIn("tick", text)
                self.assertEqual('"href":"settings.html#gen-sharing"' in tree, admin, (admin, tree))
        self.assertIn("tick “Can be opened from the internet”", note("http://192.168.1.20:8730/share.html#tok", out, True)[0])
        self.assertIsNone(note(out + "/share.html#tok", out, True))
        self.assertEqual(self.reach({"state": "active", "internet": True}, {"address": local}), " · On the sharing port")
        hints = page_js(f"[{json.dumps(out)}, {json.dumps(local)}].map(slNetHint)", ["share-links.js"], LOCAL_PAGE)
        rest = " Without it, the link opens only where Sanguity itself can be reached."
        self.assertEqual(hints, [f"Opens at {out}." + rest, f"Opens at {local}, a local address: only on this computer or its network." + rest])

    def reach(self, link, sharing):
        """What the list says of where a link opens (slReach), "" for nothing."""
        from pagejs import page_js
        return page_js(f"slReach({json.dumps(link)}, {json.dumps(sharing)}) || ''", ["share-links.js"], LOCAL_PAGE)

    def test_the_list_says_where_each_link_opens(self):
        """(#1339) "Home network only" was untrue with a public address set: an unmarked link opens there too."""
        on, marked, plain = {"address": "https://share.example.org"}, {"state": "active", "internet": True}, {"state": "active", "internet": False}
        self.assertEqual([self.reach(marked, on), self.reach(plain, on), self.reach(marked, None), self.reach(plain, None)],
                         [" · From the internet", " · Not on the sharing port", " · From the internet, once a sharing port is on", ""])
        for state in ("expired", "revoked", "maker_not_owner"):   # one that ended opens nowhere
            self.assertEqual([self.reach({**l, "state": state}, s) for l in (marked, plain) for s in (on, None)], [""] * 4, state)

    def test_the_form_says_what_may_still_come_from_after_the_last_day(self):
        from pagejs import page_js
        got = page_js("[slLater('2026-02-14'), slLater(null)].map(p => p && said(p))", ["share-links.js"], LOCAL_PAGE)
        self.assertEqual(got, ["With a last day, a few details can still come from what was added or changed after it: the group a test is listed under, "
                               "a change typed in to a medication, its status left blank, how many doses were scheduled, the medication and strength a "
                               "journal entry names, a claim's amounts, which of the scale's weights are left out as unlikely, and the name the phone "
                               "gives a dose.", None])
        self.assertIn("slLater(c.to)", read("www", "js", "share-links.js"), "said with what a holder of the link sees")

    def test_no_note_beside_a_public_link(self):
        for url in ("https://records.example.com/share.html#tok", "https://records.example.com/sanguity/share.html#tok", "http://8.8.8.8/share.html#tok"):
            self.assertIsNone(self.note(url, True), url)


class PickedByTest(unittest.TestCase):
    """(#1648) A lab picked for a link is its test: its results in a unit that can't be converted to its chart's, a
    series named for its unit since ("Vitamin D, 25-OH (nmol/L)"), are the pick's too. A link showed only the old unit's,
    an old in-range value as the latest, while a newer one was low. That's for a link made before a unit's own series was
    offered in the form; one made since shows the series ticked, by the names they were ticked under, and nothing else."""
    NG = {"name": "Vitamin D, 25-OH", "unit": "ng/mL", "panel": "Vitamins", "loinc": "1989-3", "txt": [],
          "pts": [[D(-250) + "T08:00:00", 41, 30, 100, ""], [D(-200) + "T08:00:00", 38, 30, 100, ""]]}
    NMOL = {**NG, "unit": "nmol/L", "pts": [[D(-5) + "T08:00:00", 31, 75, 250, "L"]]}
    SODIUM = {"name": "Sodium", "unit": "mmol/L", "panel": "BMP", "txt": [], "pts": [[D(-5) + "T08:00:00", 140, 135, 145, ""]]}
    NAME, APART = "Vitamin D, 25-OH", "Vitamin D, 25-OH (nmol/L)"

    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        cls.db = dbm.connect()
        n = cls.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        cls.who = {"id": accounts.create(cls.db, f"picker{n}", password="harbour lantern pebble crow")[0], "username": f"picker{n}"}

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.ctx.__exit__(None, None, None)

    def profile(self, *files):
        pid = prof.create_profile(self.db, "Picks (fictional)", owner_id=self.who["id"])
        for labs in files:
            self.store(pid, labs)
        return pid

    def store(self, pid, labs, **more):
        with dbm.transaction(self.db):
            return records.store(self.db, pid, {"events": [], "details": {}, "costs": [], "labs": labs, **more}, "upload", fmt="fhir")

    def link(self, pid, labs, sections=("results",), as_=None, **scope):
        """A link to these labs, as this version makes it; as_: as an older one kept it (its labsAs, None: without)."""
        _, scope = share_links.clean("", list(sections), labs, scope.get("start"), scope.get("end"), 24)
        with dbm.transaction(self.db):
            _, lid = share_links.create(self.db, pid, self.who, "", scope, 24)
            if as_ is not None:
                self.db.execute("UPDATE share_links SET scope=? WHERE id=?",
                                (crypto.enc(json.dumps({**scope, **({"labsAs": as_} if as_ else {})})), lid))
        return lid

    def shown(self, pid, lid):
        r = self.db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id=l.profile_id WHERE l.id=?", (lid,)).fetchone()
        return {(s["name"], s["unit"]): [(p["value"], p["flag"]) for p in s["results"]] for s in share_links.build(self.db, r)["results"]}

    NG_ROWS, NMOL_ROWS = [("38", None), ("41", None)], [("31", "Low")]

    def test_an_older_links_pick_brings_each_units_series(self):
        pid = self.profile([self.NG, self.SODIUM], [self.NMOL])
        for as_ in ("charted", ""):   # 0.3.7's, and one from before that
            with self.subTest(as_=as_):
                self.assertEqual(self.shown(pid, self.link(pid, [self.NAME], as_=as_)),
                                 {(self.NAME, "ng/mL"): self.NG_ROWS, (self.APART, "nmol/L"): self.NMOL_ROWS}, "as 0.3.7 showed, each in its own unit")

    def test_a_unit_left_unticked_stays_off_the_link(self):
        pid = self.profile([self.NG], [self.NMOL])
        lid = self.link(pid, [self.NAME])
        self.assertEqual(self.shown(pid, lid), {(self.NAME, "ng/mL"): self.NG_ROWS})
        self.store(pid, [{**self.NMOL, "unit": "NMOL/L", "pts": [[D(-2) + "T08:00:00", 33, 75, 250, "L"]]}])
        self.assertEqual(self.shown(pid, lid), {(self.NAME, "ng/mL"): self.NG_ROWS}, "nor its later results, however the unit is spelled")

    def test_a_link_keeps_its_picks_by_name_and_nothing_else(self):
        """No import times, row numbers or list of what was left out: only how its picks are read (labsAs)."""
        pid = self.profile([self.NG], [self.NMOL])
        lid = self.link(pid, [self.NAME])
        scope = json.loads(crypto.dec(self.db.execute("SELECT scope FROM share_links WHERE id=?", (lid,)).fetchone()[0]))
        self.assertEqual((set(scope), scope["labs"]), ({"sections", "labs", "from", "to", "labsAs"}, [self.NAME]))

    def test_a_unit_that_first_comes_later_is_said_to_the_owner_only(self):
        """A new link shows the series ticked: the owner's list says the test has results in a unit it doesn't show, and
        nothing on the link does; its words are the same on every link."""
        pid = self.profile([self.NG, self.SODIUM])
        lid, every = self.link(pid, [self.NAME]), self.link(pid, [])
        view = lambda n: share_links.build(self.db, self.db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id=l.profile_id WHERE l.id=?", (n,)).fetchone())   # noqa: E731
        listed = lambda: {x["id"]: x.get("otherUnits") for x in share_links.listing(self.db, pid, self.who["id"])}   # noqa: E731
        before = view(lid)
        self.assertEqual(listed(), {lid: None, every: None})
        self.store(pid, [self.NMOL])
        self.assertEqual(listed(), {lid: [{"lab": self.NAME, "unit": "nmol/L"}], every: None})
        self.assertEqual({k: v for k, v in view(lid).items()}, before, "the link says nothing of it")
        self.assertEqual([x["what"] for x in view(lid)["sections"]], ["Each test's latest result, in the unit shown. A test's name opens its history."])
        self.assertEqual(view(every)["sections"], view(lid)["sections"])
        self.assertIn("in the unit shown", next(w for i, _, w in share_links.SECTIONS if i == "results"), "as the owner's form says")

    def test_the_owners_list_says_only_what_another_link_would_show(self):
        """Not results outside the link's dates, nor for a link that shows every unit, or that has ended."""
        pid = self.profile([self.NG], [self.NMOL])
        one, old, both = self.link(pid, [self.NAME], end=D(-100)), self.link(pid, [self.NAME], as_="charted"), self.link(pid, [self.NAME, self.APART])
        ended = self.link(pid, [self.NAME])
        with dbm.transaction(self.db):
            share_links.revoke(self.db, pid, ended, self.who)
        self.assertEqual({x["id"]: x.get("otherUnits") for x in share_links.listing(self.db, pid, self.who["id"])}, {one: None, old: None, both: None, ended: None})

    def test_the_unit_named_series_alone_brings_only_itself(self):
        pid = self.profile([self.NG], [self.NMOL])
        self.assertEqual(self.shown(pid, self.link(pid, [self.APART])), {(self.APART, "nmol/L"): self.NMOL_ROWS})

    def test_an_older_links_importer_made_name_brings_what_it_brought(self):
        """An importer named a series "Vitamin D, 25-OH (nmol/L)" itself: picked on an older link, it's that series alone,
        never the test's own results in that unit, which had the test's plain name then."""
        made = {**self.NMOL, "name": self.APART, "loinc": "", "pts": [[D(-300) + "T08:00:00", 99, 75, 250, ""]]}
        pid = self.profile([self.NG, made], [self.NMOL])
        for as_ in ("charted", ""):
            with self.subTest(as_=as_):
                self.assertEqual(self.shown(pid, self.link(pid, [self.APART], as_=as_)), {(self.APART, "nmol/L"): [("99", None)]})

    VITD = {**NG, "name": "Vit D Total", "pts": [[D(-100) + "T08:00:00", 44, 30, 100, ""]]}
    LOW = ("31", "Low")

    def left_out(self, pid, lid, why=""):
        """The result the owner left off isn't on the link, under any name. -> what the link shows."""
        got = self.shown(pid, lid)
        self.assertNotIn(self.LOW, [r for rows in got.values() for r in rows], why)
        return got

    def merge(self, pid, a, b):
        from server import labmap
        with dbm.transaction(self.db):
            return labmap.set_matches(self.db, pid, labmap.charted_as(self.db, pid, a), b, self.who)

    def undo_import(self, pid, n):
        from server import history
        ids = [r[0] for r in self.db.execute("SELECT id FROM imports WHERE profile_id=? ORDER BY id", (pid,))]
        history.undo(self.db, pid, ids[n], self.who)

    def test_left_out_stays_off_once_the_test_has_another_name(self):
        alt = lambda n, u, v, d: {"name": n, "unit": u, "panel": "LFT", "loinc": "1742-6", "txt": [], "pts": [[D(d) + "T08:00:00", v, 5, 50, ""]]}   # noqa: E731
        pid = self.profile([alt("ALT (SGPT)", "U/L", 30, -100)], [alt("ALT (SGPT)", "\u00b5kat/L", 0.5, -50)])
        lid = self.link(pid, ["ALT (SGPT)"])
        self.store(pid, [alt("ALT", "U/L", 33, -3)])   # every ALT is charted as ALT from here
        self.assertEqual(self.shown(pid, lid), {("ALT", "U/L"): [("33", None), ("30", None)]})

    def test_left_out_stays_off_once_its_test_is_merged_into_another(self):
        for picked in ([self.NAME, "Vit D Total"], ["Vit D Total"]):
            with self.subTest(picked=picked):
                pid = self.profile([self.NG, self.VITD], [self.NMOL])
                lid = self.link(pid, picked)
                before = self.left_out(pid, lid)
                self.merge(pid, self.NAME, "Vit D Total")
                self.assertEqual(set(self.left_out(pid, lid)), {("Vit D Total", "ng/mL")})
                from server import labmap
                later = {"events": [], "details": {}, "costs": [], "labs": [{**self.NMOL, "pts": [[D(-2) + "T08:00:00", 33, 75, 250, "L"]]}]}
                self.store(pid, labmap.apply(later, labmap.plan(self.db, pid, "fhir", later)["auto"])["labs"])   # (as an import's job files it, by the match)
                self.assertEqual(set(self.left_out(pid, lid)), {("Vit D Total", "ng/mL")}, "a later one beside it neither")
                with dbm.transaction(self.db):
                    for r in self.db.execute("SELECT id FROM labmap_changes WHERE profile_id=? ORDER BY id DESC", (pid,)).fetchall():
                        labmap.undo(self.db, pid, r["id"])
                self.assertEqual(self.left_out(pid, lid), before, "merged no longer")

    def by_name(self, pid, lid):
        """The rule, from the records as served: the series whose name was ticked (or the lab a ticked name is charted as)."""
        from server import labmap
        picks = set(share_links.get(self.db, pid, lid)["labs"])
        picks |= {to for n, to in labmap.joined_names(self.db, pid).items() if n in picks}
        return {(s["name"], s["unit"]) for s in json.loads(records.served(self.db, pid))["labs"] if s["name"] in picks}

    def test_results_said_to_be_another_ticked_test_are_that_tests(self):
        """The owner says they're the Fictional marker's, which is ticked: the link shows them as it, by its name."""
        from server import look
        pid = self.profile([self.NG, {**self.SODIUM, "name": "Fictional marker", "unit": "nmol/L"}], [self.NMOL])
        lid, only = self.link(pid, [self.NAME, "Fictional marker"]), self.link(pid, [self.NAME])
        item = look.records_part(self.db, pid, self.who["id"])["units"][0]
        with dbm.transaction(self.db):
            look.choose_unit(self.db, pid, self.who, item["ref"], "other", "Fictional marker")
        self.assertEqual(self.left_out(pid, only), {(self.NAME, "ng/mL"): self.NG_ROWS}, "not ticked: not shown")
        got = self.shown(pid, lid)
        self.assertEqual((got[(self.NAME, "ng/mL")], sorted(r for k, rows in got.items() if k[0] == "Fictional marker" for r in rows)),
                         (self.NG_ROWS, [("140", None), ("31", "Low")]))
        self.assertEqual(set(got), self.by_name(pid, lid))

    def test_the_owner_is_told_of_results_left_out_though_the_link_shows_that_unit(self):
        """Two codes' results in nmol/L: only those with the first one's code are named for their unit, so the link of the
        test's own name shows the others, and the newest is still not on it."""
        pid = self.profile([self.NG], [{**self.NMOL, "loinc": "68438-1", "pts": [[D(-30) + "T08:00:00", 80, 75, 250, ""]]}], [self.NMOL])
        lid = self.link(pid, [self.NAME])
        self.assertEqual(self.shown(pid, lid), {(self.NAME, "ng/mL"): self.NG_ROWS, (self.NAME, "nmol/L"): [("80", None)]})
        self.assertEqual(share_links.listing(self.db, pid, self.who["id"])[0].get("otherUnits"), [{"lab": self.NAME, "unit": "nmol/L"}])
        both = self.link(pid, [self.NAME, self.APART])
        self.assertIsNone({x["id"]: x.get("otherUnits") for x in share_links.listing(self.db, pid, self.who["id"])}[both], "everything's on it")

    @NEEDS_NODE
    def test_the_owners_line_is_true_of_every_test_on_a_link(self):
        """A series without a unit, and a test the link shows nothing of (its ticked series has none in the link's dates)."""
        from pagejs import page_js
        line = lambda pid: page_js(f"slOther({json.dumps(share_links.listing(self.db, pid, self.who['id'])[0]['otherUnits'])})", ["share-links.js"], LOCAL_PAGE)   # noqa: E731
        pid = self.profile([self.NG], [self.NMOL])
        lid = self.link(pid, [self.NAME], start=D(-30))
        self.assertEqual(self.shown(pid, lid), {}, "nothing of it in these dates")
        self.assertEqual(line(pid), f"{self.NAME} has results in nmol/L that this link doesn't show. To show them, make a new link.")
        marks = [{"lab": "Marker", "unit": "ng/mL"}, {"lab": "Marker", "unit": ""}, {"lab": "Sodium", "unit": ""}]
        self.assertEqual(page_js(f"slOther({json.dumps(marks)})", ["share-links.js"], LOCAL_PAGE),
                         "Marker has results in ng/mL and without a unit; Sodium has results without a unit that this link doesn't show. To show them, make a new link.")

    def test_left_out_stays_off_when_its_import_is_undone_and_brought_again(self):
        pid = self.profile([self.NG], [self.NMOL])
        lid = self.link(pid, [self.NAME])
        self.undo_import(pid, 1)
        self.store(pid, [self.NMOL])
        self.assertEqual(self.left_out(pid, lid), {(self.NAME, "ng/mL"): self.NG_ROWS})

    def test_once_its_charted_by_the_ticked_name_it_shows_as_that(self):
        """The first import undone, the other unit's series is the test's only one, with its plain name: the rule is the
        name, so the link shows it, and still once the first is brought again, named for its unit now."""
        pid = self.profile([self.NG], [self.NMOL])
        lid = self.link(pid, [self.NAME])
        self.undo_import(pid, 0)
        self.assertEqual(self.shown(pid, lid), {(self.NAME, "nmol/L"): self.NMOL_ROWS})
        self.assertEqual(set(self.shown(pid, lid)), self.by_name(pid, lid))
        self.store(pid, [self.NG])
        self.assertEqual(self.shown(pid, lid), {(self.NAME, "nmol/L"): self.NMOL_ROWS})
        self.assertEqual(share_links.listing(self.db, pid, self.who["id"])[0]["otherUnits"], [{"lab": self.NAME, "unit": "ng/mL"}], "and the owner is told")

    def test_left_out_stays_off_when_the_profiles_own_export_is_loaded(self):
        import io
        from server import export
        pid = self.profile([self.NG], [self.NMOL])
        lid = self.link(pid, [self.NAME])
        export.import_archive(self.db, pid, io.BytesIO(b"".join(export.stream(export.plan(self.db, pid), "t"))))
        self.assertEqual(self.left_out(pid, lid), {(self.NAME, "ng/mL"): self.NG_ROWS})

    def test_a_picked_tests_import_brought_again_still_shows_it(self):
        pid = self.profile([self.NG], [self.NMOL])
        lid = self.link(pid, [self.NAME])
        self.undo_import(pid, 1)
        self.undo_import(pid, 0)
        self.store(pid, [self.NG])
        self.assertEqual(self.shown(pid, lid), {(self.NAME, "ng/mL"): self.NG_ROWS})

    def test_a_new_copy_of_a_left_out_result_said_to_be_the_same_stays_off(self):
        from server import crossmatch
        pid = self.profile([self.NG], [self.NMOL])
        lid = self.link(pid, [self.NAME])
        self.store(pid, [{**self.NMOL, "pts": [[D(-5) + "T09:30:00", 31, 75, 250, "L"]]}])
        a, b = [s for s in json.loads(records.served(self.db, pid))["labs"] if s["name"] == self.APART]
        with dbm.transaction(self.db):
            crossmatch.decide(self.db, pid, self.who["id"], *crossmatch.pair_keys(a, 0, b, 0), True, [])
        self.assertEqual(self.left_out(pid, lid), {(self.NAME, "ng/mL"): self.NG_ROWS})

    def test_a_second_link_keeps_its_own_choice(self):
        """A link can't be changed: another is made. Each keeps what was ticked for it."""
        pid = self.profile([self.NG], [self.NMOL])
        one, both = self.link(pid, [self.NAME]), self.link(pid, [self.NAME, self.APART])
        self.left_out(pid, one)
        self.assertEqual(self.shown(pid, both), {(self.NAME, "ng/mL"): self.NG_ROWS, (self.APART, "nmol/L"): self.NMOL_ROWS})

    def test_results_said_to_be_another_test_arent_drawn_back_in(self):
        from server import look
        pid = self.profile([self.NG, {**self.SODIUM, "name": "Fictional marker", "unit": "nmol/L"}], [self.NMOL])
        item = look.records_part(self.db, pid, self.who["id"])["units"][0]
        self.assertIn("Fictional marker", [t["name"] for t in item["targets"]])
        with dbm.transaction(self.db):
            look.choose_unit(self.db, pid, self.who, item["ref"], "other", "Fictional marker")
        self.assertEqual(self.shown(pid, self.link(pid, [self.NAME], as_="charted")), {(self.NAME, "ng/mL"): self.NG_ROWS})

    def test_days_are_the_makers_own(self):
        """An appointment, a result and a visit are on the day they were for the owner who made the link, at its time there."""
        from datetime import date as day
        settings.put(self.db, "dates.timeZone", "America/Los_Angeles", uid=self.who["id"])
        self.addCleanup(settings.put, self.db, "dates.timeZone", "", uid=self.who["id"])
        pid = self.profile()
        self.store(pid, [{**self.SODIUM, "pts": [["2026-12-19T01:00:00Z", 140, 135, 145, ""], ["2026-12-20", 141, 135, 145, ""]]}],
                   upcoming=[{"t": "2026-12-24T00:30:00Z", "title": "Cardiology visit (fictional)", "who": "", "where": ""},
                             {"t": "2026-12-23T07:59:00Z", "title": "Yesterday (fictional)", "who": "", "where": ""}])
        lid = self.link(pid, [], ("results", "appointments"), end="2026-12-23")
        r = self.db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id=l.profile_id WHERE l.id=?", (lid,)).fetchone()
        got = share_links.build(self.db, r, today=day(2026, 12, 23).isoformat())
        self.assertEqual([a["t"] for a in got["appointments"]], ["2026-12-23T16:30:00"])
        self.assertEqual([p["t"] for p in got["results"][0]["results"]], ["2026-12-20", "2026-12-18T17:00:00"])

    def test_each_time_says_its_offset_and_never_the_zone(self):
        """A time worked out from an instant says the offset it had then, across a change of the clocks; a day alone and a
        time as its record wrote it, whose zone isn't known, none. The zone's name, which can tell the maker's city, is never sent."""
        settings.put(self.db, "dates.timeZone", "America/Los_Angeles", uid=self.who["id"])
        self.addCleanup(settings.put, self.db, "dates.timeZone", "", uid=self.who["id"])
        pid = self.profile()
        times = ["2026-03-08T09:59:00Z", "2026-03-08T10:00:00Z", "2026-11-01T08:30:00+00:00", "2026-11-01T09:30:00Z", "2026-12-01", "2026-12-02T08:00:00"]
        self.store(pid, [{**self.SODIUM, "pts": [[t, 140, 135, 145, ""] for t in times]}],
                   events=[{"id": 1, "t": "2026-07-01T17:00:00Z", "k": "visit", "title": "Office visit (fictional)", "sub": ""}],
                   upcoming=[{"t": D(30) + "T20:00:00Z", "title": "Cardiology visit (fictional)", "who": "", "where": ""}])
        view = lambda *secs: share_links.build(self.db, self.db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id=l.profile_id WHERE l.id=?",   # noqa: E731
                                                                        (self.link(pid, [], secs),)).fetchone())
        got = view("results", "visits", "appointments")
        self.assertEqual([(p["t"], p.get("offset")) for p in got["results"][0]["results"]][::-1], [
            ("2026-03-08T01:59:00", "UTC\u22128"), ("2026-03-08T03:00:00", "UTC\u22127"), ("2026-11-01T01:30:00", "UTC\u22127"),
            ("2026-11-01T01:30:00", "UTC\u22128"), ("2026-12-01", None), ("2026-12-02T08:00:00", None)])
        self.assertEqual((got["visits"][0]["t"], got["visits"][0]["offset"]), ("2026-07-01T10:00:00", "UTC\u22127"))
        self.assertIn("offset", got["appointments"][0])
        self.assertNotIn("Los_Angeles", json.dumps(got))
        self.assertTrue(all(set(x) == {"id", "label", "what"} for x in got["sections"]), got["sections"])
        settings.put(self.db, "dates.timeZone", "Asia/Kolkata", uid=self.who["id"])
        self.assertEqual(view("visits")["visits"][0]["offset"], "UTC+5:30")
        settings.put(self.db, "dates.timeZone", "UTC", uid=self.who["id"])
        self.assertEqual(view("visits")["visits"][0]["offset"], "UTC")

    def test_a_home_readings_own_time_has_no_offset(self):
        settings.put(self.db, "dates.timeZone", "Australia/Sydney", uid=self.who["id"])
        self.addCleanup(settings.put, self.db, "dates.timeZone", "", uid=self.who["id"])
        path = os.path.join(TMP, "phone", "elsewhere.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps({**PHONE, "tz": "America/New_York"}).encode())
        pid = prof.create_profile(self.db, "Away (fictional)", owner_id=self.who["id"], watch_file=path)
        r = self.db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id=l.profile_id WHERE l.id=?", (self.link(pid, [], ("home_bp",)),)).fetchone()
        got = json.dumps(share_links.build(self.db, r))
        self.assertIn("T15:00", got, "its own wall clock")
        for w in ("UTC", "Sydney", "New_York", "zone", "offset"):
            self.assertNotIn(w, got)

    def test_words_that_may_be_flagged_are_named(self):
        pid, t = self.profile(), D(-5) + "T08:00:00"
        rh = {"name": "Rh Factor", "unit": "", "pts": [], "txt": [[t, "Positive"]]}
        view = lambda: share_links.build(self.db, self.db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id=l.profile_id WHERE l.id=?",   # noqa: E731
                                                                  (self.link(pid, []),)).fetchone())
        flu = {"name": "Influenza A", "unit": "", "pts": [], "txt": [[t, "Positive"]]}
        self.store(pid, [rh, flu], events=[{"id": 1, "t": t, "k": "labitem", "title": "Flu", "sub": "", "hidden": 1}],
                   details={"1": {"type": "result", "name": "Flu", "rows": [["Influenza A", "Positive", "", "", "A"]]}})
        got = view()
        self.assertEqual((got["notJudged"], {s["name"]: s["texts"] for s in got["results"]}), (["Rh Factor"], {
            "Rh Factor": [{"t": t, "value": "Positive"}], "Influenza A": [{"t": t, "value": "Positive", "flag": "Flagged"}]}), "never another test's flag")
        self.store(pid, [{**rh, "txt": [[D(-3) + "T08:00:00", "Positive"]]}], events=[{"id": 1, "t": D(-3) + "T08:00:00", "k": "labitem", "title": "Rh", "sub": "", "hidden": 1}],
                   details={"1": {"type": "result", "name": "Rh", "rows": [["Rh Factor", "Positive", "", "", ""]]}})
        self.assertNotIn("notJudged", view(), "its latest's own report has no flag")

    def test_a_result_flagged_critical_is_sent_as_critical(self):
        pid = self.profile()
        t, u = D(-5) + "T08:00:00", D(-6) + "T08:00:00"
        self.store(pid, [{"name": "Potassium", "unit": "mmol/L", "pts": [[t, 6.9, 3.5, 5.1, "HH", "6.9"], [u, 5.6, 3.5, 5.1, "H", "5.6"]], "txt": []}])
        r = self.db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id=l.profile_id WHERE l.id=?", (self.link(pid, []),)).fetchone()
        self.assertEqual([(p["flag"], p.get("critical")) for p in share_links.build(self.db, r)["results"][0]["results"]], [("High", True), ("High", None)])

    def test_words_their_report_flags_are_sent_with_the_flag(self):
        pid = self.profile()
        t, n = D(-5) + "T08:00:00", "C. difficile toxin"
        self.store(pid, [{"name": n, "unit": "", "pts": [], "txt": [[t, "Detected"]]}], events=[{"id": 1, "t": t, "k": "labitem", "title": n, "sub": "", "hidden": 1}],
                   details={"1": {"type": "result", "name": n, "rows": [[n, "Detected", "", "", "A"]]}})
        r = self.db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id=l.profile_id WHERE l.id=?", (self.link(pid, []),)).fetchone()
        self.assertEqual(share_links.build(self.db, r)["results"][0]["texts"], [{"t": t, "value": "Detected", "flag": "Flagged"}])


if __name__ == "__main__":
    unittest.main(verbosity=2)
