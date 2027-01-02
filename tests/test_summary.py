#!/usr/bin/env python3
"""The visit summary PDF (server/summary.py, server/pdfdoc.py, server/routes_summary.py, issue #48): the PDF opens
and its text (read back with pypdf) holds every section, out-of-range results are judged against their own
report's range (two sources of one test with different ranges), the visit's questions and notes (visit prep, #1668:
the chosen appointment's, or those for none, as the person making it sees them, never another's private ones; boxes
and lines for the answers; the old section id read as the new; the drafts' route gone), who may make one (viewers too; not someone the profile isn't shared with), each one is logged,
the download's headers, nothing is written to disk, and it stays within two pages. Fictional data only, dated from
today so the "upcoming" appointments stay upcoming.

  python3 tests/test_summary.py
"""
import datetime, io, json, os, re, shutil, subprocess, sys, tempfile, unittest, zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-summary-test-")
BUILD = os.path.join(TMP, "build")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config", "profiles"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402
from pypdf import PdfReader   # noqa: E402

from server import accounts, clock, crypto, cycle_tracking, db as dbm, main, measures, medications, pdfdoc, profiles as prof, records, settings, summary, units, watch_store   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle",
      "zed": "a stranger to every profile"}
TODAY = datetime.date.today()


def day(n, hour=9):
    return (TODAY + datetime.timedelta(days=n)).isoformat() + f"T{hour:02d}:00:00"


def d(n):
    return (TODAY + datetime.timedelta(days=n)).isoformat()


SINCE = d(-30)   # the last visit
# the first import: the clinic's portal export
CLINIC = {
    "built": day(0), "source": "fictional",
    "events": [
        {"id": 1, "t": day(-120), "k": "visit", "title": "Office visit", "sub": "Dr. Rowan Vale · Maple Street Clinic"},
        {"id": 2, "t": day(-30), "k": "visit", "title": "Follow-up visit", "sub": "Dr. Rowan Vale · Maple Street Clinic"},
        {"id": 3, "t": day(-200), "k": "med", "title": "Lisinopril 10 mg tablet", "sub": "Take 1 tablet every morning · Active"},
        {"id": 4, "t": day(-90), "k": "med", "title": "Amoxicillin 500 mg capsule", "sub": "Completed"},
        {"id": 5, "t": day(-80), "k": "med", "title": "Cetirizine 10 mg tablet", "end": day(-40)},
        {"id": 6, "t": day(-15), "k": "med", "title": "Vitamin D3 1000 unit capsule"},
    ],
    "details": {"3": {"type": "med", "instructions": "Take 1 tablet every morning", "status": "Active", "src": "Maple Street Clinic"},
                "4": {"type": "med", "instructions": "Take 1 capsule 3 times a day", "status": "Completed", "src": "Maple Street Clinic"},
                "5": {"type": "med", "instructions": "Take 1 tablet daily"},
                "6": {"type": "med", "instructions": "Take 1 capsule daily"}},
    "labs": [
        {"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 3, "txt": [],
         "pts": [[day(-60), 12.1, 12.0, 15.5, "", "12.1"], [day(-25), 11.4, 12.0, 15.5, "L", "11.4"], [day(-5), 11.8, 12.0, 15.5, "L", "11.8"]]},
        # in range by this lab's report (20-200)? No: 210 is high by its own range, with no flag given
        {"name": "Ferritin", "unit": "ng/mL", "panel": "Iron", "n": 1, "txt": [], "pts": [[day(-20), 210, 20, 200, "", "210"]]},
        {"name": "Glucose", "unit": "mg/dL", "panel": "BMP", "n": 1, "txt": [], "pts": [[day(-5), 105, 70, 99, "H", "105"]]},
        {"name": "Sodium, Blood", "unit": "mmol/L", "panel": "BMP", "n": 1, "txt": [], "pts": [[day(-100), 133, 135, 145, "L", "133"]]},
        # a key lab in a unit as its report codes it: said as people write it, 10³/µL (#1103)
        {"name": "Platelet Count", "unit": "10*3/uL", "panel": "CBC", "n": 2, "txt": [], "pts": [[day(-60), 240, 150, 400, "", "240"], [day(-5), 251, 150, 400, "", "251"]]},
    ],
    "costs": [],
    "upcoming": [{"t": d(60), "title": "Annual physical", "who": "Dr. Rowan Vale", "where": "Maple Street Clinic"},
                 {"t": d(10), "title": "Follow-up visit", "who": "Dr. Rowan Vale", "where": "Maple Street Clinic"},
                 {"t": d(-3), "title": "A past appointment", "who": "", "where": ""}],
}
# the second import: an outside lab whose ferritin range is wider, so 250 is in range on its own report
OUTSIDE_LAB = {"events": [], "details": {}, "costs": [],
               "labs": [{"name": "Ferritin", "unit": "ng/mL", "panel": "Iron", "n": 1, "txt": [],
                         "pts": [[day(-10), 250, 30, 400, "", "250"]]}]}
QUESTIONS = "Should I keep taking lisinopril in the morning?\n- Is the ferritin (high) result worth rechecking?\n\n"
ALL = [s for s, _ in summary.SECTIONS]


def utc(n, hour):
    return f"{d(n)}T{hour:02d}:00:00+00:00"


# #225: a fictional phone's readings (the watch summary's shape, watch/receiver.py), the last visit 30 days ago
PHONE = {"updated": utc(0, 6), "tz": "UTC", "last_payload": None, "exercise": [], "metrics": [
    {"key": "spo2_avg", "name": "SpO2, daily average", "unit": "%", "group": "Oxygen & breathing", "pts": [[d(-40), 95.0], [d(-10), 97.2], [d(-5), 96.4]]},
    {"key": "spo2_min", "name": "SpO2, daily low", "unit": "%", "group": "Oxygen & breathing", "pts": [[d(-10), 91.0], [d(-5), 93.0]]},
    {"key": "resp", "name": "Respiratory rate", "unit": "breaths/min", "group": "Oxygen & breathing", "pts": [[d(-10), 14.2], [d(-5), 15.0]]},
    {"key": "vo2max", "name": "Cardio fitness (VO2 max)", "unit": "mL/(kg·min)", "group": "Heart", "pts": [[d(-20), 41.3]]},
    {"key": "weight", "name": "Weight", "unit": "lb", "group": "Body", "pts": [[d(-12), 165.0], [d(-3), 164.2]]},
    {"key": "glucose_meter", "name": "Blood glucose, meter readings", "unit": "mg/dL", "group": "Glucose",
     "pts": [[d(-4) + "T07:12", 104.0], [d(-4) + "T19:40", 131.0]]},
    *({"key": "glucose_" + k, "name": k, "unit": "", "group": "Glucose", "pts": [[d(-6), a], [d(-5), b]]} for k, a, b in (
        ("avg", 120.0, 131.0), ("min", 70.0, 62.0), ("max", 190.0, 212.0), ("n", 96, 288), ("hours", 8.0, 24.0),
        ("lt54", 2.0, 0.03), ("lt70", 8.0, 4.0), ("in", 70.0, 78.0), ("gt180", 22.0, 18.0))),
    # #234: the day's CGM readings by whole mg/dL (glucose.py): 12 at 62, 200 at 120, 76 at 190
    {"key": "glucose_dist", "name": "CGM readings by whole mg/dL", "unit": "readings", "group": "Glucose",
     "pts": [[d(-5), [62, 12, *[0] * 57, 200, *[0] * 69, 76]]]}],
    "bp_readings": [[utc(-40, 8), 150, 95, 70, "Fictional cuff", "Health Connect"], [utc(-9, 8), 132, 84, 68, "Fictional cuff", "Health Connect"],
                    [utc(-2, 20), 126, 80, None, None, "Apple Health"]],
    "temp_readings": [[utc(-8, 7), 37.4, "Fictional thermometer", "Health Connect"], [utc(-7, 7), 36.8, None, "Apple Health"]],
    "ecg": [{"key": "ecg:0123456789abcdef", "type": "ecg", "start": utc(-6, 10), "classification": "Sinus Rhythm", "avg_hr": 72,
             "device": "Fictional Watch"},
            {"key": "rhythm:fedcba9876543210", "type": "irregular_rhythm", "start": utc(-50, 3), "device": "Fictional Watch"}]}
# #232: readings typed in at home (#224, local wall times, as manual_items keeps them) beside a phone's, in New York
TYPED = {"updated": utc(0, 6), "tz": "America/New_York", "last_payload": None, "exercise": [], "metrics": [
    {"key": "spo2_avg", "name": "SpO2, daily average", "unit": "%", "group": "Oxygen & breathing", "pts": [[d(-6), 95.5]]},
    {"key": "spo2_min", "name": "SpO2, daily low", "unit": "%", "group": "Oxygen & breathing", "pts": [[d(-6), 92.0]]},
    {"key": "glucose_meter", "name": "Blood glucose, meter readings", "unit": "mg/dL", "group": "Glucose", "pts": [[d(-4) + "T07:12", 104.0]]}],
    "glucose_readings": [[d(-4) + "T07:12:00", 104.0, None, "Typed in", None],          # the phone's own reading, typed too: once
                         [d(-3) + "T07:45:00", 104.49, None, "Typed in", "before"],     # 5.8 mmol/L, kept in mg/dL
                         [d(-2) + "T19:10:00", 151.0, None, "Typed in", "after"]],
    "spo2_readings": [[d(-2) + "T08:05:00", 97, None, "Typed in"], [d(-1) + "T22:30:00", 94, None, "Typed in"]],
    "bp_readings": [[d(-2) + "T07:30:00", 128, 82, 64, None, "Typed in"]]}
MEASURED = {"built": day(0), "source": "fictional", "labs": [], "costs": [], "upcoming": [],
            "events": [{"id": 1, "t": day(-30), "k": "visit", "title": "Follow-up visit", "sub": ""},
                       {"id": 2, "t": day(-400), "k": "immunization", "title": "Tetanus vaccine (fictional)"},
                       {"id": 3, "t": day(-60), "k": "immunization", "title": "Influenza vaccine (fictional)"}],
            "details": {"3": {"dose": "0.5 mL", "where": "Maple Street Clinic"}}}

COND = {"type": "Diagnosis"}
# #1373: a profile with problems, and one result so the out-of-range section has a row
PROBLEMS = {"built": day(0), "source": "fictional", "events": [], "details": {}, "costs": [], "upcoming": [],
            "labs": [{"name": "Ferritin", "unit": "ng/mL", "panel": "Iron", "n": 1, "txt": [], "pts": [[day(-5), 250, 20, 200, "H", "250"]]}],
            "problems": [
                {**COND, "name": "Hodgkin lymphoma", "status": "In remission", "date": "2015-04-02", "src": "Maple Street Clinic"},   # (owner OK 2026-12-23: was Active; records that disagree have their own test)
                {**COND, "name": "hodgkin lymphoma", "status": "In remission", "date": "2019-06-01", "src": "Riverside Oncology"},
                {**COND, "name": "Hypothyroidism", "status": "Active", "date": "2018", "src": "Maple Street Clinic"},
                {**COND, "name": "Psoriasis", "status": "", "src": "Maple Street Clinic"},
                {**COND, "name": "Gout", "status": "Entered in error", "src": "Maple Street Clinic"},
                {"type": "Allergy", "name": "Allergy: Penicillin (Hives)", "substance": "Penicillin", "reactions": ["Hives"], "severity": "Severe",
                 "criticality": "High", "status": "Active", "date": "2016-01-01", "src": "Maple Street Clinic"},
                {"type": "Allergy", "name": "Allergy: Latex", "substance": "Latex", "status": "Resolved", "src": "Maple Street Clinic"}]}


def client():
    return TestClient(main.app, base_url="http://testserver")


def text_of(pdf):
    r = PdfReader(io.BytesIO(pdf))
    return r, "\n".join(p.extract_text() for p in r.pages)


def files_under(root):
    out = {}
    for base, _, names in os.walk(root):
        for n in names:
            p = os.path.join(base, n)
            out[p] = os.path.getsize(p)
    return out


class Summary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbm.init()
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["lee"], cls.pid))
        os.makedirs(os.path.join(TMP, "dataset"), exist_ok=True)
        with open(os.path.join(TMP, "dataset", "data.json"), "w", encoding="utf-8") as f:
            json.dump(CLINIC, f)
        prof.import_dataset(db, cls.pid, os.path.join(TMP, "dataset"))
        with dbm.transaction(db):
            records.store(db, cls.pid, OUTSIDE_LAB, "upload", fmt="fhir")
        db.close()
        cls.c = {}
        for n in PW:
            c = client()
            r = c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c
        # (visit-prep 5, #1668; owner OK 2026-12-17) the questions are appointment 0's visit prep's, shared, as robin wrote them
        ident = cls.c["robin"].get(f"/api/profiles/{cls.pid}/summary").json()["upcoming"][0]["ident"]
        r = cls.c["robin"].post(f"/api/profiles/{cls.pid}/prep", json={"appt_ident": ident}, headers=H)
        assert r.status_code == 201, r.text
        cls.prep = r.json()["id"]
        for q in summary.question_list(QUESTIONS):
            r = cls.c["robin"].post(f"/api/profiles/{cls.pid}/prep/{cls.prep}/items", json={"kind": "question", "text": q, "private": False}, headers=H)
            assert r.status_code == 201, r.text

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    def opts(self, **kw):
        return {"appointment": 0, "since": None, "sections": ALL, "labs": [], **kw}   # (visit-prep 5: no questions sent; owner OK 2026-12-17)

    def pdf(self, who="robin", status=200, **kw):
        r = self.c[who].post(f"/api/profiles/{self.pid}/summary/pdf", json=self.opts(**kw), headers=H)
        self.assertEqual(r.status_code, status, r.text[:300])
        return r

    def preview(self, who="robin", **kw):
        r = self.c[who].post(f"/api/profiles/{self.pid}/summary/preview", json=self.opts(**kw), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_options(self):
        r = self.c["robin"].get(f"/api/profiles/{self.pid}/summary")
        self.assertEqual(r.status_code, 200, r.text)
        o = r.json()
        self.assertEqual([u["date"] for u in o["upcoming"]], [d(10), d(60)], "upcoming only, soonest first")
        self.assertEqual(o["visits"][0]["date"], SINCE, "the last visit is the default since point")
        self.assertIn("Hemoglobin", o["keyLabs"])
        self.assertIn({"name": "Ferritin", "label": "Ferritin"}, o["labs"])
        self.assertEqual([s["id"] for s in o["sections"]][:len(ALL)], ALL)
        self.assertIn("isn't medical advice", o["notice"])

    def test_pdf_holds_every_section(self):
        r = self.pdf()
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertTrue(r.headers["content-disposition"].startswith("attachment; filename=\"visit-summary-Robin-fictional-"))
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertTrue(r.content.startswith(b"%PDF-1.4"))
        reader, text = text_of(r.content)
        self.assertIn(len(reader.pages), (1, 2))
        for want in ("Visit summary", "Robin (fictional)", "For: Follow-up visit on", "Dr. Rowan Vale",
                     "Out of range since", "Ferritin", "Glucose", "High", "Low",
                     "Trends since", "Hemoglobin", "Current medications", "Lisinopril 10 mg tablet",
                     "Take 1 tablet every morning", "Vitamin D3", "Upcoming appointments", "Annual physical", "(this visit)",
                     "Questions and notes", "Should I keep taking lisinopril in the morning?", "Is the ferritin (high) result worth rechecking?",
                     "isn't medical advice", "Page 1 of"):
            self.assertIn(want, text)
        for gone in ("Amoxicillin", "Cetirizine", "A past appointment"):
            self.assertNotIn(gone, text, "stopped medications and past appointments are left out")
        self.assertIn("Sodium (mmol/L) 133", text, "a key lab with no result since: its last one, as a trend")
        # (#1103) a unit as people write it, by units.said (the page's unitSaid): 10³/µL, not 10*3/uL
        self.assertIn("Platelets (10³/µL) 240", text)
        self.assertNotIn("10*3/uL", text)
        self.assertIn("no new result", text)
        self.assertIn(f"Since: {summary.fmt_date(SINCE)} (Follow-up visit)", text)

    def test_dates_are_the_persons_own(self):
        """#42: "today" is the person's own day (here UTC+14, which is tomorrow for most of the world) and dates are
        written in their format; the questions and notes and sections are unchanged."""
        import datetime, zoneinfo
        c = self.c["lee"]
        for k, v in (("dates.timeZone", "Pacific/Kiritimati"), ("dates.format", "ymd")):
            r = c.put(f"/api/settings/user/{k}", json={"value": v}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        try:
            try:
                day = datetime.datetime.now(zoneinfo.ZoneInfo("Pacific/Kiritimati")).date().isoformat()
            except zoneinfo.ZoneInfoNotFoundError:   # no time zone database here (Windows): the server's day, as the app does
                day = datetime.date.today().isoformat()
            s = self.preview("lee")
            self.assertEqual(s["prepared"], day)
            self.assertEqual(s["date_format"], "ymd")
            _, text = text_of(self.pdf("lee").content)
            self.assertIn(f"Prepared {day}", text)
            self.assertIn(f"Since: {SINCE}", text, "written as YYYY-MM-DD")
            self.assertNotIn(summary.fmt_date(SINCE), text.replace(f"Since: {SINCE}", ""), "no other format left")
            c.put("/api/settings/user/dates.format", json={"value": "dmy"}, headers=H)
            _, text = text_of(self.pdf("lee").content)
            x = datetime.date.fromisoformat(SINCE)
            self.assertIn(f"Since: {x.day} {x.strftime('%b')} {x.year}", text)
        finally:
            for k in ("dates.timeZone", "dates.format"):
                c.put(f"/api/settings/user/{k}", json={"value": ""}, headers=H)

    def test_times_on_the_previews_clock(self):
        """#549: a reading's time in the PDF (blood pressure, temperature, the medication log) on the preview's 12-hour
        clock, in each date format (it was "Nov 12 08:30" to the preview's "Nov 12, 2026, 8:30 AM")."""
        want = {"mdy": ("Nov 12, 8:30 AM", "Nov 12, 2:05 PM", "Mar 1, 2025, 12:15 AM"),
                "dmy": ("12 Nov, 8:30 AM", "12 Nov, 2:05 PM", "1 Mar 2025, 12:15 AM"),
                "ymd": ("2026-11-12 8:30 AM", "2026-11-12 2:05 PM", "2025-03-01 12:15 AM")}
        for f, (am, pm, before) in want.items():
            token = summary._DATES.set((f, 2026))
            try:
                self.assertEqual([summary._cell("time", t) for t in ("2026-11-12T08:30", "2026-11-12T14:05", "2025-03-01T00:15")],
                                 [am, pm, before], f)
                self.assertEqual(summary._cell("time", "2026-11-12T12:00"), am.replace("8:30 AM", "12:00 PM"), f)
            finally:
                summary._DATES.reset(token)

    def test_ranges_are_each_reports_own(self):
        s = self.preview()
        rows = {r["name"]: r for r in s["out_of_range"]}
        self.assertEqual(set(rows), {"Ferritin", "Glucose", "Hemoglobin"})
        f = rows["Ferritin"]   # 210 against 20-200 is high; 250 against its own 30-400 isn't, though it's higher
        self.assertEqual((f["value"], f["range"], f["flag"], f["out"], f["of"], f["date"]), ("210", "20–200", "High", 1, 2, d(-20)))
        self.assertEqual((rows["Glucose"]["flag"], rows["Glucose"]["range"]), ("High", "70–99"))
        self.assertEqual((rows["Hemoglobin"]["out"], rows["Hemoglobin"]["of"]), (2, 2))
        self.assertEqual(s["out_of_range"][0]["name"], "Hemoglobin", "the key labs first")
        hb = next(t for t in s["trends"] if t["name"] == "Hemoglobin")
        self.assertEqual((hb["then"], hb["now"]["value"], hb["now"]["flag"], hb["change"], hb["since"]),
                         ({"value": "12.1", "date": d(-60), "flag": None}, "11.8", "Low", "-0.3", 2))
        self.assertEqual([p[2:] for p in hb["spark"]], [[None, 12.0, 15.5, None, "12.1", ""], ["Low", 12.0, 15.5, None, "11.4", ""], ["Low", 12.0, 15.5, None, "11.8", ""]],
                         "each with its flag and its own range, for the sparkline (#299), from its report (#649), its value as given "
                         "(#718) and its range's edge (none: a range of two limits keeps both, #780)")
        # both sources' ferritin are one trend, each result with its own range
        s = self.preview(labs=["Ferritin", "Not a lab"])
        fe = next(t for t in s["trends"] if t["name"] == "Ferritin")
        self.assertEqual((fe["then"], fe["now"]["value"], fe["now"]["range"], fe["now"]["flag"], fe["since"]), (None, "250", "30–400", None, 2))
        self.assertNotIn("Not a lab", [t["name"] for t in s["trends"]])
        reader, text = text_of(self.pdf(labs=["Ferritin"]).content)
        self.assertIn("20–200", text)
        self.assertIn("30–400", text)
        # an earlier since point: the sodium from before the last visit is now included
        s = self.preview(since=d(-150))
        self.assertIn("Sodium, Blood", {r["name"] for r in s["out_of_range"]})
        self.assertEqual(next(r for r in s["out_of_range"] if r["name"] == "Sodium, Blood")["label"], "Sodium",
                         "the profile's lab nicknames are used")

    def test_labs_by_sanguitys_names(self):   # #1332
        """each lab by the name the pages show: the user's (Settings → Names; one the same as the record's name: that
        name), else Sanguity's (lab-aliases.json's display), unless it reads as a name the user gave another lab"""
        c, path = self.c["robin"], f"/api/profiles/{self.pid}/settings/labNicknames"
        label = lambda rows, n: next(r["label"] for r in rows if r["name"] == n)
        try:
            for nick, want in (({"Fictional Marker Q": "Marker Q"}, ("Platelets", "Sodium")),   # neither renamed: Sanguity's
                               ({"Platelet Count": "Thrombocytes", "Sodium, Blood": "Sodium, Blood"}, ("Thrombocytes", "Sodium, Blood")),
                               ({"Glucose": "PLATELETS."}, ("Platelet Count", "Sodium"))):   # (it reads as Glucose's)
                r = c.put(path, json={"value": nick}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                o = c.get(f"/api/profiles/{self.pid}/summary").json()
                s = self.preview(since=d(-150))
                self.assertEqual((label(o["labs"], "Platelet Count"), label(o["labs"], "Sodium, Blood")), want, nick)
                self.assertEqual((label(s["trends"], "Platelet Count"), label(s["out_of_range"], "Sodium, Blood")), want, nick)
                self.assertEqual([x["label"] for x in o["labs"]], sorted((x["label"] for x in o["labs"]), key=str.lower), "sorted by it")
            _, text = text_of(self.pdf().content)
            self.assertIn("Platelet Count (", text, "the PDF's trend, by the same name")
        finally:
            c.delete(path, headers=H)

    def test_now_says_high_or_low(self):
        # a trend's out-of-range Now value says High or Low in words, not by red alone, so a black-and-white print
        # shows it (#213); the fonts have no ▲ ▼, so words; and the Now column holds it with an earlier year's date
        reader, text = text_of(self.pdf().content)
        hb = next(t for t in self.preview()["trends"] if t["name"] == "Hemoglobin")
        self.assertIn(f"11.8 Low  {summary._short(d(-5))}", text)
        self.assertIn("High or Low (in red)", text)
        s = self.preview(labs=["Ferritin"])
        fe = next(t for t in s["trends"] if t["name"] == "Ferritin")
        self.assertIn(f"250  {summary._short(d(-10))}", text_of(self.pdf(labs=["Ferritin"]).content)[1],
                      "an in-range Now has no word")
        self.assertIsNone(fe["now"]["flag"])
        now_w = dict(summary.TREND_COLS)["NOW"]
        for flag in ("High", "Low"):
            worst = {**hb["now"], "value": "123.4", "flag": flag, "date": "2024-09-30"}
            cell = summary.now_cell(worst)[0]
            self.assertLessEqual(pdfdoc.width(cell, 9, True), now_w - 6, cell)
            big = {**s, "trends": [{**hb, "now": worst}]}
            self.assertIn(cell, text_of(summary.render(big)[0])[1], "not cut short")
        self.assertEqual(sum(w for _, w in summary.TREND_COLS if w), 432, "the columns still fit the page")

    def test_a_stored_series_of_odd_shapes_loads(self):
        """(0.3.0 security pass) a series stored before importers.check refused odd shapes ("unlisted": ["0"], a name,
        unit or reported name given as a list, "same" or "apart" a list): the profile's records page, Visit summary
        and lab-day PDF answered 500. They load again, each series kept: a name, unit or reported name not in text is
        read as text (a list's words joined, anything else as written in JSON), a txt that isn't a list as none."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Odd shapes (fictional)", owner_id=self.uid["robin"])
        pt = [[day(-10), 95, 70, 99, "", "95"]]
        odd = {"Glucose": {"unlisted": ["0"]}, "Sodium": {"reported": ["Na"]}, "Potassium": {"apart": ["0"]},
               "Chloride": {"same": ["0"]}, "Calcium": {"unit": ["mg/dL"]}, "Urea": {"name": ["Urea"]},
               "Albumin": {"unlisted": "0", "uk": ["x"], "conv": ["x"]}, "Iron": {"txt": 5}, "Zinc": {"name": {"a": 1}}}
        with dbm.transaction(db):
            records.store(db, pid, {"events": [{"id": 1, "t": day(-10), "k": "labitem", "title": "Glucose"}],
                                    "details": {"1": {"type": "result", "lab": "Maple", "rows": [["Glucose", "95", "mg/dL", "70-99", ""]]}},
                                    "costs": [], "labs": [{"name": n, "unit": "mg/dL", "txt": [], "pts": pt} for n in odd]}, "upload", fmt="sanguity")
            for r in db.execute("SELECT id, body FROM series WHERE profile_id=?", (pid,)).fetchall():
                b = records._dec(r["body"])
                db.execute("UPDATE series SET body=? WHERE id=?", (records._enc({**b, **odd[b["name"]]}), r["id"]))
            records._bump(db, pid)
        db.close()
        c = self.c["robin"]
        r = c.get(f"/api/profiles/{pid}/data")
        self.assertEqual(r.status_code, 200, r.text[:300])
        labs = {s["name"]: s for s in r.json()["labs"]}
        self.assertEqual(sorted(labs), sorted(set(odd) - {"Zinc"} | {'{"a": 1}'}), "each series kept, under a name in text")
        self.assertEqual((labs["Calcium"]["unit"], len(labs["Urea"]["pts"]), len(labs['{"a": 1}']["pts"])), ("mg/dL", 1, 1))
        r = c.get(f"/api/profiles/{pid}/summary")
        self.assertEqual(r.status_code, 200, r.text[:300])
        r = c.post(f"/api/profiles/{pid}/summary/preview", json=self.opts(appointment=None, since=d(-30), sections=["trends"], labs=list(odd)), headers=H)
        self.assertEqual(r.status_code, 200, r.text[:300])
        r = c.post(f"/api/profiles/{pid}/summary/lab-day", json={"day": d(-10)}, headers=H)
        self.assertEqual(r.status_code, 200, r.text[:300])

    def test_no_change_from_a_bound(self):
        """#718: a value given as "<5" isn't 5. C-Reactive Protein "<5" then 6 showed Change "+1" in the preview and the PDF,
        and its chart's mark was titled "5 mg/L": the change isn't worked out from a value given as a bound, either way
        (Troponin 0.04 then "<0.01"), said as the lab panel says it, and each chart point carries its value as given."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Bounds (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, {"built": day(0), "source": "fictional", "events": [], "details": {}, "costs": [], "upcoming": [], "labs": [
                {"name": "C-Reactive Protein", "unit": "mg/L", "panel": "", "n": 2, "txt": [],
                 "pts": [[day(-60), 5, 0, 5, "", "<5"], [day(-10), 6, 0, 5, "H", "6"]]},
                {"name": "Troponin I", "unit": "ng/mL", "panel": "", "n": 2, "txt": [],
                 "pts": [[day(-60), 0.04, None, 0.04, "", "0.04"], [day(-10), 0.01, None, 0.04, "", "<0.01"]]},
                {"name": "Albumin", "unit": "g/dL", "panel": "", "n": 2, "txt": [],
                 "pts": [[day(-60), 4.1, 3.5, 5.0, "", "4.1"], [day(-10), 4.3, 3.5, 5.0, "", "4.3"]]}]}, "upload", fmt="csv")
        db.close()
        try:
            body = {**self.opts(appointment=None, since=d(-30), sections=["trends"], labs=["C-Reactive Protein", "Troponin I", "Albumin"])}
            r = self.c["robin"].post(f"/api/profiles/{pid}/summary/preview", json=body, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            t = {x["name"]: x for x in r.json()["trends"]}
            crp = t["C-Reactive Protein"]
            self.assertEqual((crp["then"]["value"], crp["now"]["value"], crp["change"]), ("<5", "6", "not worked out"), "not +1")
            self.assertEqual(t["Troponin I"]["change"], "not worked out", "nor to one")
            self.assertEqual(t["Albumin"]["change"], "+0.2", "between two values as measured, as before")
            self.assertEqual([p[6] for p in crp["spark"]], ["<5", "6"], "each chart point's value as given, for its title")
            r = self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=body, headers=H)
            self.assertEqual(r.status_code, 200, r.text[:300])
            text = " ".join(text_of(r.content)[1].split())
            self.assertIn(f"C-Reactive Protein (mg/L) <5 {summary._short(d(-60))} 6 High {summary._short(d(-10))} not worked out 1", text)
            self.assertIn("Change: not worked out from a value given as “<5” or “>90”.", text, "why, under the table")
            self.assertNotIn("+1", text)
        finally:
            db = dbm.connect()
            prof.delete_profile(db, pid)
            db.close()
        self.assertNotIn("Change: not worked out", " ".join(text_of(self.pdf().content)[1].split()), "said only where a change isn't given")

    def items(self, who, prep=None):
        """(id, text, rev) of each item of the prep (appointment 0's; "general") as this person sees it."""
        v = self.c[who].get(f"/api/profiles/{self.pid}/prep", headers=H).json()
        its = v["general"]["items"] if prep == "general" else next(p for p in v["preps"] if p["id"] == (prep or self.prep))["items"]
        return [(i["id"], i["text"], i["rev"]) for i in its]

    def add(self, who, body, prep=None):
        r = self.c[who].post(f"/api/profiles/{self.pid}/prep/{prep or self.prep}/items", json=body, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def drop(self, who, iid, prep=None):
        self.assertEqual(self.c[who].delete(f"/api/profiles/{self.pid}/prep/{prep or self.prep}/items/{iid}", headers=H).status_code, 200)

    @staticmethod
    def ops(pdf):
        return b"".join(zlib.decompress(re.search(rb"stream\n(.*?)\nendstream", o, re.S)[1]) for o in pdf.split(b" obj")
                        if b"/FlateDecode" in o)

    def test_options_give_each_appointment_its_identity_and_the_prep(self):   # visit-prep 5 (#1668)
        o = self.c["robin"].get(f"/api/profiles/{self.pid}/summary").json()
        self.assertEqual(o["upcoming"][0]["ident"], "upcoming|" + f"{d(10)}|Follow-up visit|Maple Street Clinic")
        self.assertEqual(o["prep"]["role"], "owner")
        self.assertEqual([i["text"] for i in o["prep"]["preps"][0]["items"]], summary.question_list(QUESTIONS))
        self.assertNotIn("questions", o, "no draft any more")

    def test_the_prep_section_prints_questions_with_boxes_notes_and_mentions(self):
        note = self.add("robin", {"kind": "note", "text": "Bring the home readings (fictional)", "private": False})
        ref = self.add("robin", {"kind": "result", "ref": {"name": "Ferritin", "unit": "ng/mL", "d": d(-10)}, "private": False})
        try:
            pdf = self.pdf(sections=["prep"]).content
            text = text_of(pdf)[1]
            for want in ("Questions and notes (4)", "1.", "2.", "Should I keep taking lisinopril in the morning?",
                         "Is the ferritin (high) result worth rechecking?", "Notes", "Bring the home readings (fictional)",
                         "To mention", "Result · "):
                self.assertIn(want, text)
            self.assertEqual(self.ops(pdf).count(b" re S"), 2, "a box to tick for each question")
            ruled = rf" 0.4 w {summary.MARGIN + 28:.2f} [\d.]+ m {pdfdoc.WIDTH - summary.MARGIN:.2f} [\d.]+ l S".encode()
            self.assertEqual(len(re.findall(ruled, self.ops(pdf))), 2, "a ruled line under each question for what's said")
            s = self.preview(sections=["prep"])
            self.assertEqual((s["sections"], len(s["prep"]["questions"]), s["prep"]["notes"]),
                             (["prep"], 2, [{"text": "Bring the home readings (fictional)"}]))
            self.assertEqual([(m["kind"], m["target"]["value"], m["target"]["flag"]) for m in s["prep"]["mention"]], [("result", "250", None)],
                             "the result as its report has it")
        finally:
            self.drop("robin", note)
            self.drop("robin", ref)

    def test_an_asked_questions_answer_prints(self):
        iid, _, rev = self.items("robin")[0]
        url = f"/api/profiles/{self.pid}/prep/{self.prep}/items/{iid}"
        r = self.c["robin"].put(url, json={"state": "asked", "answer": "Recheck in 3 months (fictional)", "was": rev}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        try:
            self.assertIn("Answer: Recheck in 3 months (fictional)", text_of(self.pdf(sections=["prep"]).content)[1])
            self.assertEqual(self.preview(sections=["prep"])["prep"]["questions"][0],
                             {"text": "Should I keep taking lisinopril in the morning?", "answer": "Recheck in 3 months (fictional)"})
        finally:
            rev = self.items("robin")[0][2]
            self.assertEqual(self.c["robin"].put(url, json={"state": "open", "answer": "", "was": rev}, headers=H).status_code, 200)

    def test_the_old_questions_id_is_the_prep_section(self):   # §5.5: a page from before sends it, for one release
        s = self.preview(sections=["questions"])
        self.assertEqual((s["sections"], [q["text"] for q in s["prep"]["questions"]]), (["prep"], summary.question_list(QUESTIONS)))

    def test_another_persons_private_items_never_print(self):
        mine = self.add("lee", {"kind": "question", "text": "Lee's own (fictional)", "private": True})
        try:
            for who in ("robin", "kim"):
                self.assertNotIn("Lee's own", json.dumps(self.preview(who)), who)
                self.assertNotIn("Lee's own", text_of(self.pdf(who).content)[1], who)
                self.assertNotIn("Lee's own", self.c[who].get(f"/api/profiles/{self.pid}/summary").text, who)
            self.assertIn({"text": "Lee's own (fictional)"}, self.preview("lee")["prep"]["questions"])
            self.assertIn("Lee's own (fictional)", text_of(self.pdf("lee").content)[1])
        finally:
            self.drop("lee", mine)

    def test_no_appointment_prints_the_general_prep(self):
        iid = self.add("robin", {"kind": "note", "text": "Any visit (fictional)", "private": False}, prep="general")
        try:
            self.assertEqual(self.preview(appointment=None)["prep"], {"questions": [], "notes": [{"text": "Any visit (fictional)"}], "mention": []})
            self.assertEqual(len(self.preview()["prep"]["questions"]), 2, "appointment 0's: not the general one")
        finally:
            self.drop("robin", iid, prep="general")

    def test_the_draft_route_is_gone(self):   # (visit-prep 5: the drafts moved into visit prep)
        r = self.c["robin"].put(f"/api/profiles/{self.pid}/summary/questions", json={"text": "x"}, headers=H)
        self.assertEqual((r.status_code, r.json()), (404, {"detail": "Not Found"}))

    def test_roles_and_log(self):
        for who in ("robin", "lee", "kim"):   # owners, editors and viewers
            self.assertTrue(self.pdf(who).content.startswith(b"%PDF"))
        self.pdf("zed", 404)
        for path in ("summary", ):
            self.assertEqual(self.c["zed"].get(f"/api/profiles/{self.pid}/{path}").status_code, 404)
        self.assertEqual(client().get(f"/api/profiles/{self.pid}/summary").status_code, 401)
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/summary/pdf", json=self.opts())   # no X-Sanguity
        self.assertEqual(r.status_code, 403)
        log = self.c["robin"].get(f"/api/profiles/{self.pid}/activity?action=summary").json()
        self.assertGreaterEqual(len(log), 3)
        self.assertEqual({e["actor"] for e in log} >= {"robin", "lee", "kim"}, True)
        e = log[0]["detail"]
        self.assertEqual((e["since"], e["for"], e["sections"], e["prep"]), (SINCE, d(10), ALL, 2))   # (visit-prep 5; owner OK 2026-12-17)
        self.assertNotIn("questions", e)
        self.assertNotIn("lisinopril", json.dumps(log).lower(), "the questions are never logged")
        # previews are not logged
        n = len(log)
        self.preview()
        self.assertEqual(len(self.c["robin"].get(f"/api/profiles/{self.pid}/activity?action=summary").json()), n)

    def test_nothing_on_disk(self):
        before = files_under(TMP)
        tmp_before = set(os.listdir(tempfile.gettempdir()))
        pdf = self.pdf(questions="A fictional question about ferritin").content
        after = files_under(TMP)
        new = set(after) - set(before)
        self.assertFalse({p for p in new if not os.path.basename(p).startswith("sanguity.db")}, "no new files")
        self.assertFalse({n for n in set(os.listdir(tempfile.gettempdir())) - tmp_before if "summary" in n or n.endswith(".pdf")})
        for p in after:
            with open(p, "rb") as f:
                blob = f.read()
            self.assertNotIn(b"%PDF", blob, p)
            self.assertNotIn(pdf[-200:], blob, p)

    def test_options_refused(self):
        url = f"/api/profiles/{self.pid}/summary/pdf"
        for bad in ({"sections": []}, {"sections": ["nonsense"]}, {"appointment": 7}, {"since": d(1)}, {"since": "soon"},
                    {"labs": ["x"] * 30}):
            r = self.c["robin"].post(url, json=self.opts(**bad), headers=H)
            self.assertIn(r.status_code, (400, 422), (bad, r.text))
        # no appointment chosen, one section
        reader, text = text_of(self.pdf(appointment=None, sections=["medications"]).content)
        self.assertIn("For: no particular appointment", text)
        self.assertNotIn("Out of range since", text)
        self.assertIn("Notes from the visit", text, "room left on the page: lines for notes")

    def test_two_pages_at_most(self):
        qs = [{"text": f"Question {i}: a fairly long fictional question about the results, the plan and what comes next?"} for i in range(30)]
        s = self.preview(labs=["Ferritin", "Glucose"])
        self.assertLessEqual(s["pages"], 2)
        # far more than two pages hold: the rest is left out, and the page is told what (visit-prep 5: the 30 questions
        # in the prep section, as the preview no longer reads them from the request; owner OK 2026-12-17)
        big = {**s, "prep": {"questions": qs, "notes": [], "mention": []}, "medications": [{"name": f"Fictional medication {i}", "instructions": "Take 1 daily", "since": d(-i),
                                     "source": "Maple Street Clinic"} for i in range(120)]}
        pdf, fit = summary.render(big)
        self.assertEqual((fit["pages"], fit["fits"]), (2, False))
        self.assertGreater(fit["left_out"]["medications"], 0)
        self.assertEqual(fit["left_out"]["prep"], 30, "the sections after it are left out whole")
        reader, text = text_of(pdf)
        self.assertEqual(len(reader.pages), 2)
        self.assertIn("Page 2 of 2", text)
        self.assertIn("isn't medical advice", reader.pages[1].extract_text(), "the notice is on every page")

    def test_two_pages_cut_inside_questions_and_notes(self):   # visit-prep 5 (#1668, review)
        """The prep section begun with room left, its notes running past page 2: what's printed is the questions in full,
        the Notes sub-heading with the notes that fit, and the page told how many rows (of the section's) are left out."""
        s = self.preview(labs=["Ferritin"])
        qs = [{"text": f"Question {i}: a fictional question?"} for i in range(10)]
        ns = [{"text": f"Fictional note {i} for the visit"} for i in range(80)]
        big = {**s, "prep": {"questions": qs, "notes": ns, "mention": [{"kind": "result", "text": "", "gone": False,
                                                                         "target": {"name": "Ferritin", "value": "250", "unit": "ng/mL", "d": d(-10), "flag": None}}]}}
        pdf, fit = summary.render(big)
        self.assertEqual((fit["pages"], fit["fits"]), (2, False))
        out = fit["left_out"]["prep"]
        self.assertTrue(2 <= out <= 80, out)   # (the mention and some notes; never a question)
        text = text_of(pdf)[1]
        printed = sum(f"Fictional note {i} for the visit" in text for i in range(80))
        self.assertEqual((printed + out, "Question 9: a fictional question?" in text, "Notes" in text, "To mention" in text),
                         (81, True, True, False), "the notes printed and those left out are the section's rows after the questions")

    def test_a_name_that_ends_with_its_unit_says_it_once(self):   # #1695
        """a trend whose name ends with its unit in brackets ("Band neutrophils (%)" in %) is named so once in the PDF's
        trends table and over its chart, not "(%) (%)"; one without it has its unit after its name"""
        s = self.preview()
        self.assertIs(s["charts"], True)
        hb = next(t for t in s["trends"] if t["name"] == "Hemoglobin")
        self.assertGreater(len(hb["spark"]), 1, "charted")
        said = units.said(hb["unit"])
        hb["label"] = f"Fictional marker ({said})"
        text = text_of(summary.render(s)[0])[1]
        self.assertGreaterEqual(text.count(f"Fictional marker ({said})"), 2, "in the table and over its chart")
        self.assertNotIn(f"({said}) ({said})", text.replace("\n", " "))
        hb["label"] = "Fictional marker"
        self.assertGreaterEqual(text_of(summary.render(s)[0])[1].count(f"Fictional marker ({said})"), 2, "its unit after it")

    def test_trends_charts(self):   # #302: a chart per trend of two results or more, under the table, only where it all fits
        s = self.preview()
        self.assertIs(s["charts"], True)
        pdf, fit = summary.render(s)
        reader, text = text_of(pdf)
        self.assertIn("Charts: the last result on or before that day", text)
        self.assertNotIn("from settings", text, "each band a report's own range, none said to be from settings (#649)")
        hb = next(t for t in s["trends"] if t["name"] == "Hemoglobin")
        self.assertIn(summary._short(hb["spark"][0][0]), text, "a chart's first day under it")
        ops = b"".join(zlib.decompress(re.search(rb"stream\n(.*?)\nendstream", o, re.S)[1]) for o in pdf.split(b" obj")
                       if b"/FlateDecode" in o)
        self.assertGreaterEqual(ops.count(b" h f"), sum(1 for t in s["trends"] if len(t["spark"]) > 1 for p in t["spark"] if p[2]),
                                "each flagged result a triangle (the fonts have no ▲ ▼)")
        # a summary that fits only without its charts is made without them, the preview told so; one that doesn't fit
        # either way is too, its sections left out as before
        made = None
        for n in range(0, 80, 2):
            big = {**s, "medications": [{"name": f"Fictional medication {i}", "instructions": "Take 1 daily", "since": d(-i),
                                         "source": "Maple Street Clinic"} for i in range(n)]}
            with_charts = summary._render(big, True)[1]
            if not with_charts["fits"]:
                made = summary.render(big)[1]
                break
        self.assertIsNotNone(made)
        self.assertEqual((made["charts"], made["fits"]), (False, True), "made again without the charts, it fits")
        self.assertNotIn("Charts:", text_of(summary.render(big)[0])[1])
        self.assertEqual(summary._ticks(11.2, 16.3, 3), [12.0, 14.0, 16.0])

    def test_cells_wrap_whole(self):   # #535: a table's cells wrap, a row as tall as its tallest cell, never cut
        s = self.preview(labs=["Ferritin"])
        long = "Take 1 tablet every 8 hours as needed for nausea, with food, and no more than 3 in a day"
        big = {**s, "sections": ["out_of_range", "medications"],
               "medications": [{"name": "Ondansetron 4 mg tablet (fictional)", "instructions": long, "since": d(-9),
                                "source": "Maple Street Clinic"}],
               "out_of_range": [{"label": "Lymphocytes (absolute)", "name": "Lymphocytes (absolute)", "out": 9, "of": 12,
                                 "value": "0.7", "unit": "10*3/uL", "flag": "Low", "range": "1.0–4.8", "date": d(-5),
                                 "source": "Maple Street Clinic"}]}
        pdf, fit = summary.render(big)
        self.assertTrue(fit["fits"])
        text = text_of(pdf)[1]
        self.assertNotIn("…", text, "no cell is cut")
        words = " ".join(text.split())
        for part in ("Take 1 tablet every 8 hours", "needed for nausea", "no more than 3 in a day", "Lymphocytes (absolute)",
                     "(9 of 12)", "Ondansetron 4 mg tablet (fictional)"):
            self.assertIn(part, words)
        word = "a-word-far-too-long-for-its-column-to-hold-on-one-line"
        lines = pdfdoc.wrap(word, 9, 60)
        self.assertTrue(len(lines) > 1 and all(pdfdoc.width(x, 9) <= 60 for x in lines))
        self.assertEqual("".join(lines), word, "a long word is broken across lines, not cut")

    def test_for_since_and_extra_lines_wrap_whole(self):   # #540: For, Since and an extra section's rows were cut to one line
        s = self.preview()
        big = {**s, "sections": ["x540"],
               "for": {"title": "Pediatric hematology follow-up for the iron infusion plan (fictional)", "date": d(10),
                       "who": "Dr. Alexandra Rivera-Castellanos", "where": "Maple Street Children's Hospital, Building C, Floor 4"},
               "since": {**s["since"], "label": "Pediatric hematology follow-up after the second infusion, with the bloodwork reviewed"},
               "extra": [{"id": "x540", "label": "Extra (fictional)", "rows": [{"when": d(-3), "title": "A long row",
                          "text": "a line of words long enough to run well past the width of one printed line on a Letter page, ending here"}]}]}
        pdf, fit = summary.render(big)
        self.assertTrue(fit["fits"])
        text = text_of(pdf)[1]
        self.assertNotIn("…", text, "nothing is cut")
        words = " ".join(text.split())
        for part in ("Dr. Alexandra Rivera-Castellanos", "Maple Street Children's Hospital, Building C, Floor 4",
                     "with the bloodwork reviewed)", "on a Letter page, ending here"):
            self.assertIn(part, words)

    def test_a_typed_medications_strength(self):   # a medication added with a strength shows it, as the drawer does
        db = dbm.connect()
        pid = prof.create_profile(db, "Typed (fictional)", owner_id=self.uid["robin"])
        db.close()
        r = self.c["robin"].post(f"/api/profiles/{pid}/medications/own", headers=H,
                                 json={"name": "Lisinopril", "strength": "10 mg tablet", "dose": "Take 1 tablet daily", "start": d(-5)})
        self.assertEqual(r.status_code, 201, r.text)
        opts = self.opts(appointment=None, sections=["medications"])
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/preview", json=opts, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([(m["name"], m["instructions"]) for m in r.json()["medications"]],
                         [("Lisinopril 10 mg tablet", "Take 1 tablet daily")], "the preview: the strength typed, after the name")
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=opts, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("Lisinopril 10 mg tablet", text_of(r.content)[1], "the PDF too")

    def test_no_records(self):
        db = dbm.connect()
        pid = prof.create_profile(db, "Empty (fictional)", owner_id=self.uid["robin"])
        db.close()
        o = self.c["robin"].get(f"/api/profiles/{pid}/summary").json()
        self.assertEqual((o["upcoming"], o["visits"], o["has_records"]), ([], [], False))
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=self.opts(appointment=None), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        reader, text = text_of(r.content)
        self.assertIn("No current medications in the records.", text)
        self.assertIn(f"the last {summary.DEFAULT_DAYS} days", text)

    def test_no_results_says_so(self):   # #1567: not "nothing outside its range", which reads like a clean result
        db = dbm.connect()
        pid = prof.create_profile(db, "No results (fictional)", owner_id=self.uid["robin"])
        db.close()
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/preview", json=self.opts(appointment=None), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["out_of_range"], r.json()["results"]), ([], {"since": 0, "all": 0}))
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=self.opts(appointment=None), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        text = text_of(r.content)[1]
        self.assertIn("No results in the records yet.", text)
        self.assertNotIn("outside the reference range", text)
        self.assertIsNone(re.search(r"(Out of range|Trends) since .*\(0\)", text), "no empty result sections")
        self.assertIn("No current medications in the records.", text, "the other sections as they were")
        # results, none since the chosen day: said so, with the day; the key labs' trends still listed
        s = self.preview(since=d(-2))
        self.assertEqual(s["results"]["since"], 0)
        self.assertGreater(s["results"]["all"], 0)
        text = text_of(self.pdf(since=d(-2)).content)[1]
        self.assertRegex(text, r"No results since [A-Z][a-z]{2} \d{1,2}, \d{4}\.")
        self.assertNotIn("outside the reference range", text)
        self.assertIn("Trends since", text)
        # a result since then: as before
        s = self.preview()
        self.assertGreater(s["results"]["since"], 0)
        self.assertNotIn("No results", text_of(self.pdf().content)[1])

    def test_no_key_labs_says_where_theyre_set(self):   # Settings until #1166, the profile's own page since
        with mock.patch.object(summary, "picked", lambda series, names: []):   # weakened: none of the key labs has a result; the summary itself runs unmocked
            text = " ".join(text_of(self.pdf().content)[1].split())
        self.assertIn("Pick labs on the summary page, or set the key labs on the profile's page, under Dashboard.", text)

    # ---------------------------------------------------------------- the phone's and watch's measures (#225)

    @classmethod
    def measures_profile(cls):
        """A profile with a phone's readings (a fictional watch summary), immunizations and a height: made once."""
        if getattr(cls, "mpid", None):
            return cls.mpid
        db = dbm.connect()
        path = os.path.join(TMP, "phone", "daily.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps(PHONE).encode())
        cls.mpid = prof.create_profile(db, "Sam (fictional)", owner_id=cls.uid["robin"], watch_file=path)
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["kim"], cls.mpid))
        with dbm.transaction(db):
            records.store(db, cls.mpid, MEASURED, "dataset")
        db.close()
        c = cls.c["robin"]
        assert c.post(f"/api/profiles/{cls.mpid}/person/heights", json={"date": d(-300), "cm": 175}, headers=H).status_code == 200
        return cls.mpid

    def mpreview(self, who="robin", **kw):
        pid = self.measures_profile()
        r = self.c[who].post(f"/api/profiles/{pid}/summary/preview", json=self.opts(appointment=None, **kw), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_measures_offered_only_when_present_and_unticked(self):
        o = self.c["robin"].get(f"/api/profiles/{self.pid}/summary").json()
        self.assertFalse(set(measures.IDS) & {s["id"] for s in o["sections"]}, "a profile without them isn't offered them")
        o = self.c["kim"].get(f"/api/profiles/{self.measures_profile()}/summary").json()   # viewers too: they read them already
        secs = {s["id"]: s for s in o["sections"]}
        has = [s for s in measures.IDS if s not in ("targets", "medlog")]   # targets (#234): only once one is entered; the medication log (#235): only with doses logged
        self.assertEqual([s for s in measures.IDS if s in secs], has, "each one this profile has")
        self.assertTrue(all(secs[s].get("off") for s in has), "unticked unless the person ticks them")
        self.assertFalse(any(secs[s].get("off") for s in ALL), "the summary's own sections stay ticked")
        self.assertNotIn("cycle", secs, "cycle tracking is off here: not offered (#183 has its own section)")
        self.assertEqual(len(o["sections"]), len(secs), "no section twice")

    def test_measures_since_the_last_visit(self):
        s = self.mpreview(sections=measures.IDS)
        self.assertEqual(s["since"]["date"], d(-30))
        m = s["measures"]
        bp = m["home_bp"]
        self.assertEqual([r[1] for r in bp["rows"]], ["126/80", "132/84"], "newest first; the reading before the visit left out")
        self.assertEqual(bp["lead"], ["2 readings · average 129/82 mmHg · highest systolic 132, highest diastolic 84"])
        self.assertEqual(bp["rows"][1], [d(-9) + "T08:00", "132/84", "68", "Fictional cuff (Health Connect)"])
        self.assertEqual(m["temperature"]["lead"], ["2 readings · average 37.1 °C · highest 37.4 °C"])
        self.assertEqual([r[0] for r in m["oxygen"]["rows"]], [d(-5), d(-10)])
        self.assertEqual(m["oxygen"]["lead"], ["2 days · average 96.8% · lowest 91%"])
        self.assertEqual(m["respiratory"]["rows"], [[d(-5), "15"], [d(-10), "14.2"]])
        self.assertEqual(m["vo2max"]["rows"], [[d(-20), "41.3"]])
        g = m["glucose"]
        self.assertEqual([r[:2] for r in g["rows"]], [[d(-4), "Meter: 2"], [d(-5), "CGM: 288 in 24 h"],
                                                     [d(-6), "CGM: 96 in 8 h"]])
        self.assertEqual(g["rows"][1][2:], ["62–212", "131", "78%", "4%", "under 0.1%", "18%"])
        self.assertIn("time in the standard ranges: 76% 70–180, 5% below 70 (0.5% below 54), 19% above 180", g["lead"][0])
        self.assertIn("standard published ranges", g["note"])
        self.assertIn("not anyone's own targets", g["note"])
        self.assertEqual([r[1] for r in m["immunizations"]["rows"]], ["Influenza vaccine (fictional)", "Tetanus vaccine (fictional)"],
                         "every immunization, not only since the visit")
        self.assertTrue(m["immunizations"]["history"])
        self.assertEqual(m["ecg"]["rows"], [[d(-6), "ECG: Sinus Rhythm", "72 bpm average · Fictional Watch"]], "since the visit only")
        self.assertEqual([r[1:3] for r in m["bmi"]["rows"]], [["BMI", "24.3 kg/m²"], ["BMI", "24.4 kg/m²"]])
        self.assertNotIn("samples", json.dumps(s))

    def test_targets_of_your_own(self):   # #234
        pid, c = self.measures_profile(), self.c["robin"]
        put = lambda t: c.put(f"/api/profiles/{pid}/person", json={"targets": t}, headers=H)
        try:
            self.assertEqual(self.mpreview(sections=["targets"])["measures"]["targets"]["rows"], [], "none entered: none listed")
            r = put({"bp": {"sysHigh": 130, "diaHigh": 82, "by": "Dr. Rowan Vale (fictional)", "on": d(-60)},
                     "glucose": {"low": 80, "high": 120, "unit": "mg/dL"}, "cgm": {"low": 3.9, "high": 7.8, "unit": "mmol/L"},
                     "temp": {"high": 37.2, "unit": "C"}, "spo2": {"low": 95}, "weight": {"high": 164.5, "unit": "lb"}, "steps": {"low": 8000}})
            self.assertEqual(r.status_code, 200, r.text)
            o = self.c["kim"].get(f"/api/profiles/{pid}/summary").json()
            self.assertTrue(next(x for x in o["sections"] if x["id"] == "targets").get("off"), "offered once entered, unticked")
            m = self.mpreview(sections=[x for x in measures.IDS if x != "targets"])["measures"]
            self.assertNotIn("targets", m, "only when ticked")
            self.assertNotIn("your target", json.dumps(m).lower())
            b = self.mpreview(sections=["targets"])["measures"]["targets"]
            rows = {r_[0]: r_[1:] for r_ in b["rows"]}
            self.assertEqual(rows["Blood pressure"], ["up to 130/82 mmHg", "Dr. Rowan Vale (fictional)", d(-60), "1 of 2 readings above it"])
            self.assertEqual(rows["Glucose (meter)"][0::3], ["80–120 mg/dL", "1 of 2 readings above it"])
            self.assertEqual(rows["CGM time in range"][0::3], ["70–141 mg/dL", "69% in it, 1 CGM day"], "3.9–7.8 mmol/L, in this person's mg/dL")
            self.assertEqual(b["lead"][1], "CGM time in your own range (70–141 mg/dL, your target): 69% of readings over 1 CGM day, 4.2% below "
                                           "it and 26% above it; in the standard published range (70–180 mg/dL): 76%. 1 of the CGM days "
                                           "came before Sanguity kept what this needs.")
            self.assertEqual(rows["Temperature"][0::3], ["up to 37.2 °C", "1 of 2 readings above it"])
            self.assertEqual(rows["Blood oxygen"][0::3], ["at least 95%", "None of 2 outside it"])
            self.assertEqual(rows["Weight"][0::3], ["up to 164.5 lb", "1 of 2 weights above it"])
            self.assertEqual(rows["Steps a day"][0::3], ["at least 8,000 steps", "No days"], "#298: no steps on file")
            self.assertIn("Sanguity doesn't suggest targets", b["lead"][0])
            self.assertIn("as the person's care team gave it", b["lead"][0])
            self.assertIn("The readings taken at home in this period, and each day's steps counted by the phone, are compared", b["lead"][0],
                          "a steps target's days, as the section's line says (#650)")
            self.assertIn("Not medical advice", b["note"])
            c.put("/api/settings/user/units", json={"value": {"lab": "si", "weight": "kg"}}, headers=H)
            b = self.mpreview(sections=["targets"])["measures"]["targets"]
            rows = {r_[0]: r_[1:] for r_ in b["rows"]}
            self.assertEqual((rows["CGM time in range"][0], rows["Weight"][0]), ("3.9–7.8 mmol/L", "up to 74.6 kg"), "in this person's units")
            self.assertIn("(3.9–10.0 mmol/L): 76%", b["lead"][1])
            r = c.post(f"/api/profiles/{pid}/summary/pdf", json=self.opts(appointment=None, sections=["targets"]), headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            text = text_of(r.content)[1]
            self.assertIn("Your targets for home readings since", text)
            self.assertIn("Dr. Rowan Vale", text)
            self.assertIn("CGM time in your own range (3.9–7.8 mmol/L, your target)", text)
        finally:
            c.put("/api/settings/user/units", json={"value": {}}, headers=H)
            put({k: None for k in ("bp", "glucose", "cgm", "temp", "spo2", "weight", "steps")})
        self.assertNotIn("targets", {x["id"] for x in self.c["kim"].get(f"/api/profiles/{pid}/summary").json()["sections"]}, "cleared: gone")

    def test_measures_in_the_persons_units(self):
        c = self.c["robin"]
        try:
            c.put("/api/settings/user/units", json={"value": {"lab": "si", "temperature": "F", "weight": "kg"}}, headers=H)
            m = self.mpreview(sections=["glucose", "temperature", "bmi"])["measures"]
            self.assertEqual(m["glucose"]["cols"][2][0], "Low–high (mmol/L)")
            self.assertEqual(m["glucose"]["rows"][1][2:4], ["3.4–11.8", "7.3"])
            self.assertIn("3.9–10.0 mmol/L", m["glucose"]["note"])
            self.assertEqual(m["temperature"]["rows"][0][1], "98.2")
            self.assertIn("weight 74.5 kg", m["bmi"]["rows"][0][4])
        finally:
            c.put("/api/settings/user/units", json={"value": {}}, headers=H)

    def test_a_far_ecg_date_is_no_500(self):   # 9999-12-31 / year 1 can't be moved into a zone: the ECG shows on its written day
        far = [{"key": f"ecg:{i:016x}", "type": "ecg", "start": t, "classification": "Sinus Rhythm", "avg_hr": 60}
               for i, t in enumerate(("9999-12-31T23:59:59+00:00", "0001-01-01T00:30:00-05:00"), 1)]
        path = os.path.join(TMP, "phone", "far-ecg.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps({**PHONE, "tz": "Europe/Berlin", "ecg": far}).encode())
        db = dbm.connect()
        pid = prof.create_profile(db, "Far ECG (fictional)", owner_id=self.uid["robin"], watch_file=path)
        db.close()
        c = self.c["robin"]
        r = c.post(f"/api/profiles/{pid}/summary/pdf", json=self.opts(appointment=None, sections=["ecg"]), headers=H)
        self.assertEqual(r.status_code, 200, r.text[:200])
        r = c.post(f"/api/profiles/{pid}/links", json={"label": "ECG", "sections": ["ecg"], "hours": 24}, headers=H)
        self.assertEqual(r.status_code, 200, r.text[:200])
        v = client().post("/api/share/view", json={"token": r.json()["path"].split("#", 1)[1]}, headers=H)
        self.assertEqual(v.status_code, 200, v.text[:200])

    def test_measures_in_the_pdf(self):
        pid = self.measures_profile()
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=self.opts(appointment=None, sections=measures.IDS), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        reader, text = text_of(r.content)
        self.assertLessEqual(len(reader.pages), 2)
        for want in (f"Blood pressure at home since {summary.fmt_date(d(-30))} (2)", "2 readings · average 129/82 mmHg", "132/84",
                     "Fictional cuff (Health Connect)", "Body temperature at home", "37.4", "Blood glucose at home since",
                     "CGM: 288 in 24 h", "under 0.1%", "standard published ranges", "Blood oxygen at home since",
                     "Respiratory rate", "VO2 max", "Immunizations (2)", "Influenza vaccine (fictional)", "ECG: Sinus Rhythm",
                     "BMI and growth", "24.3 kg/m²", "isn't medical advice"):
            self.assertIn(want, text)
        self.assertNotIn("150/95", text, "before the visit")

    @classmethod
    def typed_profile(cls):
        """A profile with readings typed in at home (#232) beside a phone's: made once."""
        if getattr(cls, "tpid", None):
            return cls.tpid
        db = dbm.connect()
        path = os.path.join(TMP, "typed", "daily.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps(TYPED).encode())
        cls.tpid = prof.create_profile(db, "Alex (fictional)", owner_id=cls.uid["robin"], watch_file=path)
        with dbm.transaction(db):
            records.store(db, cls.tpid, MEASURED, "dataset")
        db.close()
        return cls.tpid

    def test_typed_glucose_and_oxygen(self):
        """#232: glucose and blood oxygen typed in at home are in the summary's sections, in the preview and the PDF:
        glucose as meter readings each with its time and meal note, one the phone sent too once; oxygen one by one
        beside the watch's days; the times as they were typed (wall times, not moved by the summary's zone)."""
        pid = self.typed_profile()
        o = self.c["robin"].get(f"/api/profiles/{pid}/summary").json()
        self.assertTrue({"glucose", "oxygen", "home_bp"} <= {s["id"] for s in o["sections"]})
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/preview", json=self.opts(appointment=None, sections=measures.IDS), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        m = r.json()["measures"]
        g = m["glucose"]
        self.assertEqual([c[0] for c in g["cols"]], ["Date", "Readings", "Low–high (mg/dL)", "Average (mg/dL)"], "no CGM: no ranges' columns")
        self.assertEqual(g["rows"], [[d(-2), "Typed in, 19:10, after a meal", "151", "151"],
                                     [d(-3), "Typed in, 07:45, before a meal", "104", "104"],
                                     [d(-4), "Meter: 1", "104", "104"]], "the reading the phone sent too, once: the phone's")
        self.assertEqual(g["lead"], ["3 meter readings (2 typed in) · average 120 mg/dL · lowest 104, highest 151"])
        self.assertIn("sent by a phone app or typed in", g["note"].lower())
        o2 = m["oxygen"]
        self.assertEqual([c[0] for c in o2["cols"]], ["Date", "Readings", "SpO2 (%)", "Lowest (%)"])
        self.assertEqual(o2["rows"], [[d(-1), "Typed in, 22:30", "94", ""], [d(-2), "Typed in, 08:05", "97", ""],
                                      [d(-6), "Watch, the day's average", "95.5", "92"]])
        self.assertEqual(o2["lead"], ["1 day · average 95.5% · lowest 92%", "2 readings typed in · average 95.5% · lowest 94%"])
        self.assertIn("typed in at home", o2["note"])
        self.assertEqual(m["home_bp"]["rows"], [[d(-2) + "T07:30", "128/82", "64", "Typed in"]], "07:30 as typed, in New York")
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=self.opts(appointment=None, sections=["glucose", "oxygen"]), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        text = text_of(r.content)[1]
        for want in ("Typed in, 19:10, after a meal", "Typed in, 07:45, before a meal", "Meter: 1", "3 meter readings (2 typed in)",
                     "Typed in, 22:30", "Watch, the day's average", "2 readings typed in · average 95.5%", "or typed in"):
            self.assertIn(want, text)
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=self.opts(appointment=None, sections=["home_bp"]), headers=H)
        text = text_of(r.content)[1]
        self.assertIn(f"{summary._short(d(-2))}, 7:30 AM", text, "on the preview's clock (#549)")
        self.assertNotIn("07:30", text)

    def test_measures_listed_at_most_so_many(self):
        many = {**PHONE, "bp_readings": [[f"{d(-1 - i // 4)}T{8 + i % 4:02d}:00:00+00:00", 120 + i % 9, 80, None, None, "Apple Health"]
                                         for i in range(60)]}
        c = measures.Ctx(many, {}, {})
        b = measures.blocks(c, ["home_bp"], lambda x: True, most=measures.SUMMARY_MOST)["home_bp"]
        self.assertEqual((len(b["rows"]), b["total"]), (measures.SUMMARY_MOST, 60))
        self.assertTrue(b["lead"][0].startswith("60 readings"))
        pdf, fit = summary.render({"profile": "x", "prepared": d(0), "date_format": "", "for": None, "since": {"date": d(-30), "label": ""},
                                   "sections": ["home_bp"], "notice": summary.NOTICE, "measures": {"home_bp": b}, "extra": []})
        self.assertIn(f"The latest {measures.SUMMARY_MOST} of 60", text_of(pdf)[1])
        # #535: targets' counts as the leads write theirs, with a separator (the page writes them in its own way)
        self.assertEqual(measures._outside(["high"] * 1200 + [""] * 100), "1,200 of 1,300 readings above it")
        self.assertEqual(measures._outside(["high"] * 1000 + ["low"] * 2), "1,000 of 1,002 readings above, 2 below")
        self.assertEqual(measures._outside([""] * 1500), "None of 1,500 outside it")

    def test_a_childs_growth_percentiles(self):
        """#196's percentiles on the server (growth.py, as growth.js): a child's weights, heights and BMI, each on the
        WHO's chart to 2 years or the CDC's from 2, for age and sex; an adult's BMI is the number only."""
        cfg = {"person": {"birthDate": d(-365 * 6), "sex": "female", "heights": [{"date": d(-20), "cm": 116.0, "unit": "cm"}]}}
        kid = {"metrics": [{"key": "weight", "unit": "lb", "pts": [[d(-10), 46.0]]}]}
        b = measures.blocks(measures.Ctx(kid, {}, cfg), ["bmi"], lambda x: True)["bmi"]
        rows = {r[1]: r for r in b["rows"]}
        self.assertEqual(set(rows), {"Weight", "Height", "BMI"})
        for r in rows.values():
            self.assertRegex(r[3], r"^\d+(st|nd|rd|th)$")
            self.assertIn("CDC chart" if r[1] != "BMI" else "height 116 cm", r[4])
        self.assertEqual(rows["BMI"][2], "15.5 kg/m²")
        self.assertIn("CDC growth charts", b["note"])
        baby = {"person": {"birthDate": d(-200), "sex": "male", "heights": [{"date": d(-5), "cm": 67.0, "unit": "cm"}]}}
        rows = measures.blocks(measures.Ctx({"metrics": [{"key": "weight", "unit": "lb", "pts": [[d(-3), 17.0]]}]}, {}, baby),
                               ["bmi"], lambda x: True)["bmi"]["rows"]
        self.assertEqual(sorted(r[1] for r in rows), ["Length", "Weight"], "no BMI before 2 years")
        self.assertTrue(all("WHO chart" in r[4] for r in rows))
        from server import growth
        self.assertAlmostEqual(growth.pct(growth.tables(), "weight", "male", 100, 8.1), 96.711, 2)   # the page's own number
        self.assertEqual([growth.pct_text(p) for p in (0.2, 1, 2.4, 22.6, 99.7)], ["below the 1st", "1st", "2nd", "23rd", "above the 99th"])

    def test_scale_weights_left_out(self):
        """#754: a scale's weight more than 12% from the median of the other weights (the scale's and the visits'),
        less than 90 days either side, where there are 3 or more, is left out of BMI and a weight target's count, as
        Body, the Overview and the overview strip leave it out (store.js weightsOut, the same rule: the browser check
        compares them at these edges), and each section says how many were left out and why; a visit's weight fills
        the day of one left out, as it fills any day without a scale's."""
        out = lambda scale, clinic=(): measures.scale_left_out(list(scale), list(clinic))
        flat = [("2026-01-01", 100), ("2026-01-02", 100), ("2026-01-03", 100)]
        self.assertEqual(out(flat + [("2026-01-04", 112), ("2026-01-05", 112.1)]), {"2026-01-05"}, "12% from the median kept, past it not")
        self.assertEqual(out(flat + [("2026-01-04", 88)]), set(), "below it too")
        self.assertEqual(out(flat + [("2026-01-04", 87.9)]), {"2026-01-04"})
        visits = lambda *days: [(x, 100) for x in days]
        self.assertEqual(out([("2026-01-01", 150)], visits("2025-10-03", "2025-10-04", "2025-10-05")), set(), "90 days before isn't near: 2 others")
        self.assertEqual(out([("2026-01-01", 150)], visits("2025-10-04", "2025-10-05", "2025-10-06")), {"2026-01-01"}, "89 days is")
        self.assertEqual(out([("2026-01-01", 150)], visits("2026-04-01", "2026-03-31", "2026-03-30")), set(), "nor 90 days after")
        self.assertEqual(out([("2026-01-01", 150)], visits("2026-03-31", "2026-03-30", "2026-03-29")), {"2026-01-01"})
        self.assertEqual(out([("2026-01-01", 100), ("2026-01-10", 300)]), set(), "fewer than 3 others: kept")
        self.assertEqual(out([("2026-01-01", 100), ("2026-01-02", 100), ("2026-01-03", 130), ("2026-01-04", 130), ("2026-01-05", 0)],
                             [("2026-01-06", 130)]), {"2026-01-01", "2026-01-02", "2026-01-05"}, "of an even count, the upper middle; none above 0")
        self.assertEqual(out([("2026-03-01", 180), ("2026-03-02", 181), ("2026-03-03", 140)], [("2026-03-03", 180.5), ("2026-02-01", 179)]),
                         {"2026-03-03"}, "the visits' weights are among the others")
        self.assertEqual(out([("2026-03-01", 180), ("2026-03-02", 181), ("2026-03-03", 140)]), set())
        # the sections: 60 days of a scale's weights, two left out (one high, the latest low), a visit's weight that day
        pts = [[d(i), {-30: 212.0, -1: 141.0}.get(i, 176.5 + i % 3 / 10)] for i in range(-60, 0)]
        c = lambda: measures.Ctx({"metrics": [{"key": "weight", "unit": "lb", "pts": pts}]},
                                 {"clinicWeights": [[d(-1) + "T09:30:00", 176.0, "Lakeside Clinic (fictional)"]]},
                                 {"person": {"heights": [{"date": d(-400), "cm": 178.0, "unit": "cm"}], "targets": {"weight": {"high": 90.0, "unit": "lb"}}}})
        b = measures.blocks(c(), ["bmi", "targets"], lambda x: True)
        rows = {r[0]: r for r in b["bmi"]["rows"]}
        self.assertEqual((len(rows), b["bmi"]["total"]), (59, 59), "58 of the scale's weights and the visit's")
        self.assertNotIn(d(-30), rows)
        self.assertIn("weight 176 lb (clinic visit (Lakeside Clinic (fictional)))", rows[d(-1)][4], "the visit's weight on the day left out")
        self.assertNotIn("141", json.dumps(b))
        why = "2 weights from the smart scale left out: each more than 12% from the median of the weights within 90 days of it."
        self.assertEqual(b["bmi"]["lead"][1:], [why])
        weight = next(r for r in b["targets"]["rows"] if r[0] == "Weight")
        self.assertEqual(weight[1::3], ["up to 198.4 lb", "None of 58 outside it; 2 left out"], "212 lb, above it, isn't counted")
        self.assertIn(why, b["targets"]["lead"])
        b = measures.blocks(c(), ["bmi", "targets"], lambda x: x >= d(-10))
        self.assertEqual(b["bmi"]["lead"][1:], ["1 weight from the smart scale left out: more than 12% from the median of the weights within 90 days of it."],
                         "the period's only")
        self.assertEqual(next(r for r in b["targets"]["rows"] if r[0] == "Weight")[4], "None of 9 outside it; 1 left out")
        b = measures.blocks(c(), ["bmi", "targets"], lambda x: x < d(-40))
        self.assertEqual((b["bmi"]["lead"][1:], next(r for r in b["targets"]["rows"] if r[0] == "Weight")[4]), ([], "None of 20 outside it"), "none in the period: nothing said")

    def test_typed_and_child_weights_kept(self):
        """#783: the rule only for a scale's weights, never one typed in on Sources (the weight series' "typed" days,
        watch_store.mark_typed) nor one taken before 18 (About this person's birth date: growth charts judge a child's
        weights, not a median), though both are among the others; those typed in are said as typed in, never as the
        smart scale's. A baby's 20 weekly weights typed in were 14 left out, and said as the scale's."""
        out = lambda scale, typed=(), born="": measures.scale_left_out(list(scale), [], set(typed), born)
        four = [("2026-03-01", 180), ("2026-03-02", 181), ("2026-03-03", 182), ("2026-03-04", 140)]
        self.assertEqual(out(four), {"2026-03-04"}, "a scale's")
        self.assertEqual(out(four, ["2026-03-04"]), set(), "typed in: kept")
        self.assertEqual(out([("2026-03-01", 180), ("2026-03-02", 140), ("2026-03-03", 140), ("2026-03-04", 140)], ["2026-03-02", "2026-03-03", "2026-03-04"]),
                         {"2026-03-01"}, "those typed in are among the others")
        self.assertEqual(out(four, born="2008-03-05"), set(), "17 that day: a child's, kept")
        self.assertEqual(out(four, born="2008-03-04"), {"2026-03-04"}, "18 that day")
        self.assertEqual(out([("2026-03-01", 18), ("2026-03-02", 0)], born="2026-01-01"), {"2026-03-02"}, "0 is no weight, a child's or not")
        # a baby boy's 20 weekly weights, growing steadily (about the 26th percentile): typed in, or a scale's
        days = [(datetime.date(2026, 7, 1) + datetime.timedelta(days=7 * i)).isoformat() for i in range(20)]
        pts = [[x, round((3.3 + i * 0.2) / 0.45359237, 1)] for i, x in enumerate(days)]
        baby = lambda typed, born: measures.Ctx({"metrics": [{"key": "weight", "unit": "lb", "pts": pts, **({"typed": days} if typed else {})}]}, {},
                                                {"person": {"birthDate": born, "sex": "male", "heights": [{"date": "2026-07-01", "cm": 50.0, "unit": "cm"}]}})
        b = measures.blocks(baby(True, "2026-07-01"), ["bmi"], lambda x: True)["bmi"]
        self.assertEqual(([r[0] for r in b["rows"] if r[1] == "Weight"], b["lead"]), (days[::-1], []), "every one, none said left out")
        self.assertEqual({r[4] for r in b["rows"] if r[1] == "Weight"}, {"typed in; WHO chart"})
        b = measures.blocks(baby(False, "2026-07-01"), ["bmi"], lambda x: True)["bmi"]
        self.assertEqual(({r[4] for r in b["rows"] if r[1] == "Weight"}, b["total"], b["lead"]), ({"smart scale; WHO chart"}, 21, []), "a baby scale's: a child's, kept")
        b = measures.blocks(baby(False, ""), ["bmi"], lambda x: True)["bmi"]
        self.assertEqual(b["lead"][1:], ["14 weights from the smart scale left out: each more than 12% from the median of the weights within 90 days of it."],
                         "with no birth date, a scale's are judged as an adult's")
        # an adult's scale, with two weights typed in among its own on days it has none, far from them: kept, said as
        # typed in, a weight target counting them; the scale's own high one left out
        pts = sorted([[d(i), {-30: 212.0}.get(i, 176.5 + i % 3 / 10)] for i in range(-60, 0) if i not in (-45, -10)] + [[d(-45), 150.0], [d(-10), 205.0]])
        c = measures.Ctx({"metrics": [{"key": "weight", "unit": "lb", "pts": pts, "typed": [d(-45), d(-10)]}]}, {},
                         {"person": {"birthDate": "1980-05-05", "heights": [{"date": d(-400), "cm": 178.0, "unit": "cm"}], "targets": {"weight": {"high": 90.0, "unit": "lb"}}}})
        b = measures.blocks(c, ["bmi", "targets"], lambda x: True)
        rows = {r[0]: r for r in b["bmi"]["rows"]}
        self.assertEqual(len(rows), 59, "60 days less the scale's 212 lb")
        self.assertEqual([rows[d(i)][4].split(", height")[0] for i in (-45, -10, -1)], ["weight 150 lb (typed in)", "weight 205 lb (typed in)", "weight 176.7 lb (smart scale)"])
        self.assertEqual(b["bmi"]["lead"][1:], ["1 weight from the smart scale left out: more than 12% from the median of the weights within 90 days of it."])
        self.assertEqual(next(r for r in b["targets"]["rows"] if r[0] == "Weight")[4], "1 of 59 weights above it; 1 left out", "205 lb typed in, above it")
        self.assertIn("weight, the smart scale's and those typed in;", b["targets"]["note"])

    def problems_profile(self, name, problems):
        db = dbm.connect()
        pid = prof.create_profile(db, name, owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, {**PROBLEMS, "problems": problems}, "upload", fmt="fhir")
        db.close()
        return pid

    def preview_of(self, pid, **kw):
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/preview", json=self.opts(appointment=None, **kw), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_impossible_lab_day_is_left_out(self):   # #1930: "2026-11-99" fits the pattern, no calendar has it; never a 500
        data = json.loads(json.dumps(CLINIC))
        hb = next(x for x in data["labs"] if x["name"] == "Hemoglobin")
        hb["pts"].insert(1, ["2026-11-99T09:00:00", 13.0, 12.0, 15.5, "", "13.0"])
        hb["n"] = len(hb["pts"])
        folder = os.path.join(TMP, "bad-day")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        db = dbm.connect()
        pid = prof.create_profile(db, "Bad day (fictional)", owner_id=self.uid["robin"])
        prof.import_dataset(db, pid, folder)
        db.close()
        o = self.opts(appointment=None, labs=["Hemoglobin"])
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/preview", json=o, headers=H)
        self.assertEqual(r.status_code, 200, r.text[:300])
        hb = next(t for t in r.json()["trends"] if t["name"] == "Hemoglobin")
        self.assertEqual(len(hb["spark"]), 3, "the impossible day's point is left out of the trend")
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=o, headers=H)
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertIsNone(summary._day("2026-11-99"))
        self.assertEqual(summary._day("2026-02-28T10:00"), "2026-02-28")

    def test_allergies_and_conditions_first_and_ticked(self):   # #1373
        self.assertEqual(ALL[:2], ["allergies", "conditions"])
        o = self.c["robin"].get(f"/api/profiles/{self.pid}/summary").json()
        self.assertEqual([(x["id"], x.get("off")) for x in o["sections"][:2]], [("allergies", None), ("conditions", None)])
        self.assertEqual(o["conditions"], [], "the main fixture lists none")
        pid = self.problems_profile("Problems (fictional)", PROBLEMS["problems"])
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/summary").json()["conditions"],
                         [{"name": "Hypothyroidism", "status": "Active"}, {"name": "Psoriasis", "status": ""},
                          {"name": "Hodgkin lymphoma", "status": "In remission"}])

    def test_allergies_and_conditions_built(self):   # #1373
        pid = self.problems_profile("Problems built (fictional)", PROBLEMS["problems"])
        s = self.preview_of(pid, sections=["allergies", "conditions"])
        a, c = s["allergies"], s["conditions"]
        self.assertEqual([(r["name"], r["reactions"], r["level"], r["src"]) for r in a["rows"]],
                         [("Penicillin", ["Hives"], "Severe · Criticality: High", "Maple Street Clinic")], "a resolved one left out")
        self.assertEqual((a["nka"], a["empty"]), ("", ""))
        self.assertEqual([(x["name"], x["status"], x["since"]) for x in c["current"]], [("Hypothyroidism", "Active", "2018"), ("Psoriasis", "", "")])
        self.assertEqual([(x["name"], x["status"], x["since"], x["source"]) for x in c["other"]],
                         [("Hodgkin lymphoma", "In remission", "2015-04-02", "Maple Street Clinic, Riverside Oncology")])
        self.assertEqual((c["more"], c["unticked"]), (0, 0))
        self.assertEqual(s["notes"]["conditions"], "As the records list them, with the status each gives.")
        self.assertNotIn("allergies", s["notes"])
        self.assertNotIn("Gout", json.dumps(s), "entered in error: nowhere")

    def test_a_condition_left_out(self):   # #1373: case and spacing aside; an unknown name ignored
        pid = self.problems_profile("Left out (fictional)", PROBLEMS["problems"])
        s = self.preview_of(pid, sections=["allergies", "conditions"], leave_out=["  HODGKIN   lymphoma ", "psoriasis", "Not a condition here"])
        self.assertEqual([x["name"] for x in s["conditions"]["current"] + s["conditions"]["other"]], ["Hypothyroidism"])
        self.assertEqual(s["conditions"]["unticked"], 2)
        self.assertNotIn("odgkin", json.dumps(s))
        self.assertNotIn("soriasis", json.dumps(s))

    def test_no_allergies_and_none_known(self):   # #1373
        s = self.preview_of(self.problems_profile("No problems (fictional)", []), sections=["allergies", "conditions"])
        self.assertEqual(s["allergies"], {"rows": [], "nka": "", "nka_src": "", "empty": "No allergies in the records."})
        self.assertEqual(s["notes"]["allergies"], "As recorded; none listed doesn't mean none.")
        self.assertEqual((s["conditions"]["current"], s["conditions"]["other"]), ([], []))
        nka = [{"type": "Allergy", "name": "Allergy: NKDA", "substance": "NKDA", "src": "Maple Street Clinic"}]
        s = self.preview_of(self.problems_profile("None known (fictional)", nka), sections=["allergies"])
        self.assertEqual((s["allergies"]["nka"], s["allergies"]["empty"]), ("NKDA", "NKDA (as recorded by Maple Street Clinic)"))
        self.assertNotIn("allergies", s["notes"])

    def test_other_conditions_capped(self):   # #1373: 16 not active, 15 listed and a count
        rows = [{**COND, "name": f"Fictional condition {i:02d}", "status": "Resolved", "src": "Maple Street Clinic"} for i in range(1, 17)]
        c = self.preview_of(self.problems_profile("Many (fictional)", rows), sections=["conditions"])["conditions"]
        self.assertEqual((len(c["other"]), c["more"], c["other"][-1]["name"]), (15, 1, "Fictional condition 15"))


    def test_allergies_and_conditions_in_the_pdf(self):   # #1373
        pid = self.problems_profile("Problems PDF (fictional)", PROBLEMS["problems"])
        url = f"/api/profiles/{pid}/summary/pdf"
        r = self.c["robin"].post(url, json=self.opts(appointment=None, sections=["out_of_range", "allergies", "conditions", "medications"]), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        text = text_of(r.content)[1]
        for want in ("Allergies (1)", "Penicillin", "Hives", "Severe", "Criticality: High", "Conditions (3)", "Hypothyroidism",
                     "not given", "Not active, as recorded", "In remission", "Riverside Oncology",
                     "As the records list them, with the status each gives."):
            self.assertIn(want, text)
        self.assertLess(text.index("Allergies (1)"), text.index("Conditions (3)"))
        self.assertLess(text.index("Conditions (3)"), text.index("Out of range since"), "the order the sections are given in: first by default")
        r = self.c["robin"].post(url, json=self.opts(appointment=None, sections=ALL, leave_out=["Psoriasis"]), headers=H)
        text = text_of(r.content)[1]
        self.assertIn("Conditions (2)", text)
        self.assertNotIn("Psoriasis", text)

    def test_a_condition_whose_records_disagree(self):   # #1373: each status with its source, under the current ones, on the page and the PDF
        rows = [{**COND, "name": "Asthma", "status": "Resolved", "date": "2021-05-01", "src": "Riverside Oncology"},
                {**COND, "name": "asthma", "status": "Active", "date": "2010-06-01", "src": "Maple Street Clinic"}]
        pid, said = self.problems_profile("Two statuses (fictional)", rows), "Active (Maple Street Clinic), Resolved (Riverside Oncology)"
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/summary").json()["conditions"], [{"name": "Asthma", "status": said}])
        c = self.preview_of(pid, sections=["conditions"])["conditions"]
        self.assertEqual(([(x["name"], x["status"], x["since"]) for x in c["current"]], c["other"]), ([("Asthma", said, "2010-06-01")], []))
        text = text_of(self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", json=self.opts(appointment=None, sections=["conditions"]), headers=H).content)[1]
        for want in (said, "Conditions (1)"):
            self.assertIn(want, " ".join(text.split()))
        self.assertNotIn("Not active, as recorded", text)

    def test_allergies_none_and_none_known_in_the_pdf(self):   # #1373
        text = text_of(self.c["robin"].post(f"/api/profiles/{self.problems_profile('No problems PDF (fictional)', [])}/summary/pdf",
                                            json=self.opts(appointment=None, sections=["allergies", "conditions"]), headers=H).content)[1]
        for want in ("Allergies (0)", "No allergies in the records.", "As recorded; none listed doesn't mean none.",
                     "Conditions (0)", "No conditions in the records."):
            self.assertIn(want, text)
        self.assertEqual(summary.allergy_none({"rows": [], "nka": "No known allergies", "nka_src": ""}), "No known allergies (as recorded)")
        self.assertEqual([summary.allergy_level({"severity": s, "criticality": c}) for s, c in (("", ""), ("Mild", ""), ("", "High"))],
                         ["", "Mild", "Criticality: High"], "never a dangling label")

    def labs_profile(self, name, *labs):
        db = dbm.connect()
        pid = prof.create_profile(db, name, owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, {**PROBLEMS, "problems": [], "labs": [{"unit": "", "src": "Lab", **x} for x in labs]}, "upload", fmt="fhir")
        db.close()
        return pid

    def test_what_the_pdf_cannot_print_is_said(self):
        """A name in a script the PDF's fonts lack prints as "?": the preview gives each such line, with its part and as it
        prints, and the page says them; nothing to say, nothing said."""
        peanut, name = "حساسية الفول السوداني", "Łukasz (fictional)"
        pid = self.problems_profile(name, [{"type": "Allergy", "status": "Active", "name": "Allergy: " + peanut, "substance": peanut, "severity": "Severe", "src": "Clinic A"},
                                           {**COND, "name": "Asthma ≥ mild", "status": "Active", "src": "Clinic A"}])
        s = self.preview_of(pid, sections=["allergies", "conditions"])
        self.assertEqual(s["pdfLines"], [{"part": "Name", "text": name, "prints": "?ukasz (fictional)"},
                                         {"part": "Allergies", "text": peanut, "prints": pdfdoc.plain(peanut)}])
        self.assertIn({"char": "Ł", "prints": "?"}, s["pdfChanged"])
        self.assertNotIn("≥", [x["char"] for x in s["pdfChanged"]], "said the same way: not listed")
        clean = self.preview()
        self.assertEqual((clean["pdfChanged"], clean["pdfLines"], clean["pdfMore"]), ([], [], 0))
        many = self.preview_of(self.problems_profile("Many (fictional)", [{**COND, "name": f"Болезнь {i:02d}", "status": "Active"} for i in range(30)]), sections=["conditions"])
        self.assertEqual((len(many["pdfLines"]), many["pdfMore"]), (20, 10))
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            said = page_js(f"[{json.dumps(s)}, {json.dumps(clean)}, {json.dumps(many)}].map(pdfCharsSaid)", ["util-app.js"], "document.querySelector = () => null;")
            self.assertIn(f"Allergies: “{peanut}” prints as “{pdfdoc.plain(peanut)}”", said[0])
            self.assertEqual(said[1], "")
            self.assertIn("and 10 more", said[2])

    def test_results_with_no_range_are_said(self):
        """With nothing out of range, how many of the results came with no range to be judged by, in the preview, its headline
        and the PDF: results typed without one never read as within it."""
        bare = [{"name": n, "pts": [[day(-3), v, None, None, None]]} for n, v in (("Hemoglobin", 6.1), ("Potassium", 7.4))]
        ranged = {"name": "Sodium", "pts": [[day(-40), 140, None, None, None], [day(-3), 140, 135, 145, None]]}
        for labs, note, find in ((bare, "2 results since then, none with a reference range.", "2 results since Sep 11, 2026, none with a reference range."),
                                 (bare[:1], "1 result since then, with no reference range.", "1 result since Sep 11, 2026, with no reference range."),
                                 ([*bare, ranged], "No results since then are outside the reference range on their own report. 2 of 3 results came with no reference range.",
                                  "Nothing since Sep 11, 2026 is outside its reference range or flagged on its report; 2 of 3 results came with no reference range."),
                                 ([ranged], "No results since then are outside the reference range on their own report.",
                                  "Nothing since Sep 11, 2026 is outside its reference range or flagged on its report.")):
            pid = self.labs_profile("No range (fictional)", *labs)
            s = self.preview_of(pid, sections=["out_of_range"], since=d(-30))
            self.assertEqual(s["none_out"], note)
            self.assertEqual(PreviewHeadline.find(self, s)[0], find)
            text = text_of(self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", headers=H,
                                                json=self.opts(appointment=None, sections=["out_of_range"], since=d(-30))).content)[1]
            self.assertIn(note, " ".join(text.split()))

    def test_ranges_are_printed_with_their_own_digits(self):
        """A range's limits as the report gives them, not rounded: a value a little outside one never sits beside a range that
        holds it. A small change isn't "+0"."""
        pid = self.labs_profile("Digits (fictional)", *({"name": n, "pts": [[day(-40), a, lo, hi, None], [day(-3), b, lo, hi, None]]} for n, a, b, lo, hi in (
            ("BCR-ABL1", 0.0032, 0.0041, None, 0.0032), ("Osmolality", 280, 299.6, 275.5, 299.5), ("Specific gravity", 1.01, 1.003, 1.005, 1.03),
            ("TSH", 1.5, 3.745, 0.358, 3.74), ("Sodium", 140, 150, 135.0, 145.0))))
        s = self.preview_of(pid, sections=["out_of_range", "trends"], since=d(-30), labs=["BCR-ABL1"])
        want = {"BCR-ABL1": "≤ 0.0032", "Osmolality": "275.5–299.5", "Specific gravity": "1.005–1.03", "TSH": "0.358–3.74", "Sodium": "135–145"}
        self.assertEqual({r["name"]: r["range"] for r in s["out_of_range"]}, want)
        self.assertEqual({r["name"]: r["value"] for r in s["out_of_range"] if r["name"] in ("BCR-ABL1", "Sodium")}, {"BCR-ABL1": "0.0041", "Sodium": "150"})
        (t,) = s["trends"]
        self.assertEqual((t["then"]["value"], t["now"]["range"], t["change"]), ("0.0032", "≤ 0.0032", "+0.0009"))
        text = text_of(self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf", headers=H,
                                            json=self.opts(appointment=None, sections=["out_of_range", "trends"], since=d(-30), labs=["BCR-ABL1"])).content)[1]
        for x in ("275.5–299.5", "1.005–1.03", "0.358–3.74", "<= 0.0032 on report"):
            self.assertIn(x, text)
        self.assertEqual([summary.fmt_num(v) for v in (0, 0.0, 0.0041, -0.0009, 0.00001234, 0.01, 0.126, 5)], ["0", "0", "0.0041", "-0.0009", "0.000012", "0.01", "0.13", "5"])

    def test_conditions_capped_and_never_dropped_silently(self):   # #1373
        rows = [{**COND, "name": f"Fictional condition {i:02d}", "status": "Resolved", "src": "Maple Street Clinic"} for i in range(1, 17)]
        pid = self.problems_profile("Many PDF (fictional)", rows)
        self.assertIn("and 1 more in the records", text_of(self.c["robin"].post(f"/api/profiles/{pid}/summary/pdf",
                      json=self.opts(appointment=None, sections=["conditions"]), headers=H).content)[1])
        s = self.preview_of(pid, sections=["allergies", "conditions", "medications"])
        big = {**s, "conditions": {**s["conditions"], "current": [{"name": f"Fictional current {i}", "status": "Active", "since": "",
                                                                    "source": "Maple Street Clinic", "active": True} for i in range(200)]}}
        _, fit = summary.render(big)
        self.assertFalse(fit["fits"])
        self.assertGreater(fit["left_out"]["conditions"], 0)
        self.assertEqual(fit["left_out"]["medications"], 0)
        self.assertNotIn("allergies", fit["left_out"], "first, so never the one cut")

    def test_leave_out_bounded_and_logged_as_a_count(self):   # #1373
        pid = self.problems_profile("Logged (fictional)", PROBLEMS["problems"])
        url = f"/api/profiles/{pid}/summary/pdf"
        for bad in (["x"] * 201, ["x" * 301]):
            self.assertEqual(self.c["robin"].post(url, json=self.opts(appointment=None, leave_out=bad), headers=H).status_code, 422)
        self.assertEqual(self.c["robin"].post(url, json=self.opts(appointment=None, leave_out=["x" * 300] * 200), headers=H).status_code, 200)
        self.assertEqual(self.c["kim"].post(url, json=self.opts(appointment=None, leave_out=["Psoriasis"]), headers=H).status_code, 404,
                         "kim isn't on this profile")
        self.c["robin"].post(url, json=self.opts(appointment=None, sections=["medications"], leave_out=["Psoriasis"]), headers=H)
        self.c["robin"].post(url, json=self.opts(appointment=None, leave_out=["Psoriasis", "hypothyroidism", "Not here"]), headers=H)
        log = self.c["robin"].get(f"/api/profiles/{pid}/activity?action=summary").json()
        self.assertEqual([e["detail"]["left_out_conditions"] for e in log[:2]], [2, 0], "newest first; unticked Conditions counts none")
        self.assertFalse(re.search(r"(?i)psoriasis|hypothyroid|not here", json.dumps(log)), "never a name")

    def test_every_condition_left_out_leaves_the_section_out(self):   # #1373 fix round: never "No conditions in the records."
        pid = self.problems_profile("All left out (fictional)", PROBLEMS["problems"])
        every = ["Hypothyroidism", "psoriasis", "HODGKIN LYMPHOMA"]
        s = self.preview_of(pid, sections=["allergies", "conditions"], leave_out=every)
        self.assertEqual(s["sections"], ["allergies"], "as if its box were unticked")
        self.assertNotIn("conditions", s)
        self.assertNotIn("conditions", s["notes"])
        self.assertNotIn("No conditions in the records.", json.dumps(s))
        url = f"/api/profiles/{pid}/summary/pdf"
        r = self.c["robin"].post(url, json=self.opts(appointment=None, sections=["allergies", "conditions"], leave_out=every), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        text = text_of(r.content)[1]
        self.assertIn("Allergies (1)", text)
        for gone in ("Conditions", "No conditions in the records.", "Hypothyroidism", "Psoriasis", "odgkin"):
            self.assertNotIn(gone, text)
        e = self.c["robin"].get(f"/api/profiles/{pid}/activity?action=summary").json()[0]["detail"]
        self.assertEqual((e["sections"], e["left_out_conditions"]), (["allergies"], 3), "the count only")
        r = self.c["robin"].post(url, json=self.opts(appointment=None, sections=["conditions"], leave_out=every), headers=H)
        self.assertEqual((r.status_code, r.json().get("detail")), (400, "Every condition is unticked. Tick one, or pick another section."),
                         "nothing else ticked: said as it is, not 'Pick at least one section.' beside a ticked box")
        # a profile that really has none still says so
        self.assertIn("No conditions in the records.", text_of(self.c["robin"].post(
            f"/api/profiles/{self.problems_profile('Really none (fictional)', [])}/summary/pdf",
            json=self.opts(appointment=None, sections=["conditions"]), headers=H).content)[1])

    def test_a_left_out_name_with_a_comma(self):   # #1373 fix round
        rows = PROBLEMS["problems"] + [{**COND, "name": "Asthma, mild intermittent", "status": "Active", "src": "Maple Street Clinic"}]
        s = self.preview_of(self.problems_profile("Comma (fictional)", rows), sections=["conditions"], leave_out=["  asthma,  MILD intermittent "])
        self.assertEqual((s["conditions"]["unticked"], [x["name"] for x in s["conditions"]["current"]]), (1, ["Hypothyroidism", "Psoriasis"]))
        self.assertNotIn("sthma", json.dumps(s))

    def test_conditions_left_out_counted_whole(self):   # #1373 fix round: current, not active and "more" alike
        cond = lambda name, active: {"name": name, "status": "Active" if active else "Resolved", "since": "", "source": "Maple Street Clinic", "active": active}   # noqa: E731
        s = self.preview_of(self.problems_profile("Counted (fictional)", []), sections=["conditions", "medications"])
        big = {**s, "conditions": {"current": [cond(f"Fictional current {i:03d}", True) for i in range(200)],
                                   "other": [cond(f"Fictional other {i:02d}", False) for i in range(15)], "more": 5, "unticked": 0}}
        pdf, fit = summary.render(big)
        text = text_of(pdf)[1]
        drawn = sum(f"Fictional current {i:03d}" in text for i in range(200))
        self.assertTrue(0 < drawn < 200, drawn)
        self.assertEqual(fit["left_out"]["conditions"], 200 - drawn + 15 + 5, "every row not drawn")
        # with every row drawn and only the "and N more" line or the note out of room: the rows drawn aren't counted
        small = {"current": [cond(f"Fictional current {i}", True) for i in range(3)], "other": [], "more": 4, "unticked": 0}
        meds = lambda n: [{"name": f"Fictional medication {i:03d}", "instructions": "Take 1 daily", "since": "", "source": "Maple Street Clinic"} for i in range(n)]   # noqa: E731
        seen = set()
        for n in range(0, 90):
            pdf, fit = summary.render({**s, "sections": ["medications", "conditions"], "medications": meds(n), "conditions": small})
            text = text_of(pdf)[1]
            if "conditions" in fit["left_out"] and all(f"Fictional current {i}" in text for i in range(3)):
                more = "and 4 more in the records" in text
                self.assertEqual(fit["left_out"]["conditions"], 0 if more else 4, (n, more))
                seen.add(more)
        self.assertTrue(seen, "some length leaves only the line or the note out")

    # ------------------------------------------------------------- records that can't be read

    UNREAD = "Some of the records couldn't be read, so this summary may leave something out."
    NOT_ALL = "Some of the records couldn't be read, so this can't be said to be all."
    NONE_WORDS = ("No known allergies", "No allergies in the records", "No results", "No conditions", "No current medications",
                  "No family history", "No upcoming appointments", "No questions or notes", "None of the key labs", "No doses logged",
                  "No readings", "No ECGs", "No immunizations")
    WHOLE = {"built": day(0), "source": "fictional", "costs": [],
             "events": [{"id": 1, "t": day(-30), "k": "visit", "title": "Follow-up visit"},
                        {"id": 2, "t": day(-20), "k": "med", "title": "Zinc 10 mg tablet"}],
             "details": {"2": {"type": "med", "status": "Active"}},
             "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "BMP", "n": 1, "txt": [], "pts": [[day(-5), 105, 70, 99, "H", "105"]]}],
             "upcoming": [{"t": d(10), "title": "Follow-up visit"}],
             "problems": [{"type": "Allergy", "name": "Allergy: Latex", "substance": "Latex"}, {"type": "Diagnosis", "name": "Gout", "status": "Active"}],
             "familyHistory": [{"relation": "Mother", "key": "fh:m", "conditions": [{"name": "Stroke"}]}]}
    CORE = ["allergies", "conditions", "out_of_range", "trends", "medications", "family", "appointments", "prep"]

    def stored(self, **data):
        """A new profile of robin's with WHOLE's records, data's parts in place of its own."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Unread (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, json.loads(json.dumps({**self.WHOLE, **data})), "upload", fmt="fhir")
        db.close()
        return pid

    def row(self, pid, table, value, column="body", where="1=1"):
        """The profile's first row of table (matching where) holding value, as it's sealed."""
        db = dbm.connect()
        rid = db.execute(f"SELECT id FROM {table} WHERE profile_id=? AND {where} ORDER BY id LIMIT 1", (pid,)).fetchone()[0]
        db.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (crypto.enc(json.dumps(value)), rid))
        db.close()
        records.forget(pid)

    def added(self, pid, table, value, **columns):
        db = dbm.connect()
        cols = {"profile_id": pid, "body": crypto.enc(json.dumps(value)), "created_by": self.uid["robin"], "created_name": "robin",
                "created": 1, **columns}
        db.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", tuple(cols.values()))
        db.close()
        records.forget(pid)

    def summary_of(self, pid, sections=None, who="robin"):
        """(the preview's JSON, the PDF's text with its lines run together)"""
        body = {"appointment": None, "sections": sections or self.CORE, "labs": ["Glucose"]}
        r = self.c[who].post(f"/api/profiles/{pid}/summary/preview", json=body, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        p = self.c[who].post(f"/api/profiles/{pid}/summary/pdf", json=body, headers=H)
        self.assertEqual(p.status_code, 200, p.text)
        return r.json(), " ".join(text_of(p.content)[1].split())

    def assert_said(self, got, what):
        s, text = got
        self.assertEqual(s.get("unread"), {"top": self.UNREAD, "none": self.NOT_ALL}, what)
        self.assertEqual(text.count(self.UNREAD), 1, what)
        self.assertLess(text.index(self.UNREAD), text.index("Since:") + 200, what)
        for words in self.NONE_WORDS:
            self.assertNotIn(words, text, what)

    def test_unread_whole_records_say_nothing_new(self):
        s, text = self.summary_of(self.stored())
        self.assertNotIn("unread", s)
        self.assertNotIn("couldn't be read", text + json.dumps(s))
        s, text = self.summary_of(self.stored(problems=[], familyHistory=[], upcoming=[]))
        self.assertNotIn("unread", s)
        self.assertEqual(s["allergies"]["empty"], "No allergies in the records.")
        self.assertIn("No family history in the records.", text)

    def test_unread_empty_sections_never_say_none(self):
        # every section's rows unreadable, and a readable record of no known allergies beside an allergy that isn't
        pid = self.stored(labs=[], events=[], details={}, upcoming=[7], familyHistory=[7],
                          problems=[7, {"type": "Allergy", "name": "No known allergies", "src": "Maple Street Clinic"}])
        s, text = got = self.summary_of(pid)
        self.assert_said(got, "empty sections")
        self.assertEqual((s["allergies"]["empty"], s["allergies"]["nka"], s["allergies"]["nka_src"]), (self.NOT_ALL, "", ""))
        self.assertEqual(s["none_out"], self.NOT_ALL)
        # allergies, conditions, results, trends, medications, family, appointments, prep
        self.assertEqual(text.count(self.NOT_ALL), 8, text)

    def test_unread_records_are_said_whatever_was_left_out(self):
        visit, med = self.WHOLE["events"]
        cases = {
            "an event that isn't one": lambda p: self.row(p, "events", [1]),
            "a lab series that isn't one": lambda p: self.row(p, "series", [1]),
            "a result that isn't one": lambda p: self.row(p, "results", [1]),
            "a lab series with no name": lambda p: self.row(p, "series", {"unit": "mg/dL"}),
            "an import's lists": lambda p: self.row(p, "imports", [1], "meta"),
            "a medication's details": lambda p: self.row(p, "events", [1], "detail", "detail IS NOT NULL"),
            "a medication with no title": lambda p: self.row(p, "events", {"t": med["t"], "k": "med"}, where="cost IS NULL AND detail IS NOT NULL"),
            "a medication's day": lambda p: self.row(p, "events", {**med, "t": "20 Dec 2026"}, where="detail IS NOT NULL"),
            "a visit's day": lambda p: self.row(p, "events", {**visit, "t": "last Tuesday"}),
            "a relative's conditions": lambda p: self.added(p, "family_entries", {"own": True, "key": "own:1", "relation": "Father", "conditions": ["Stroke"]}),
        }
        for what, damage in cases.items():
            with self.subTest(what):
                pid = self.stored()
                damage(pid)
                self.assert_said(self.summary_of(pid), what)
        cond = {"type": "Diagnosis", "status": "Active"}
        for what, data in {"a problem that isn't one": {"problems": [7]}, "an allergy with no name": {"problems": [{"type": "Allergy", "severity": "severe"}]},
                           "a condition with no name": {"problems": [cond]}, "an appointment that isn't one": {"upcoming": [7]},
                           "an appointment's day": {"upcoming": [{"t": "20 Dec", "title": "Visit"}]},
                           "a relative's conditions": {"familyHistory": [{"relation": "Mother", "key": "fh:m", "conditions": 7}]},
                           "a relative's condition with no name": {"familyHistory": [{"relation": "Mother", "key": "fh:m", "conditions": [{"note": "x"}]}]}}.items():
            with self.subTest(what):
                s, text = self.summary_of(self.stored(**data))
                self.assertIn("unread", s, what)
                self.assertIn(self.UNREAD, text, what)
                self.assertNotIn("none recorded", text, what)

    def test_unread_only_where_it_belongs_in_the_summary(self):
        s, _ = self.summary_of(self.stored(problems=[7]), sections=["medications"])
        self.assertNotIn("unread", s, "an allergy isn't part of a summary of medications")
        s, _ = self.summary_of(self.stored(costs=[{"billed": []}]))
        self.assertNotIn("unread", s, "a cost isn't part of the summary")

    def test_unread_visit_prep_is_the_persons_own_view(self):
        pid = self.stored()
        db = dbm.connect()
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uid["lee"], pid))
        db.close()
        self.added(pid, "visit_prep_items", [1], position=0, private_to=self.uid["lee"])
        s, _ = self.summary_of(pid)
        self.assertNotIn("unread", s, "another's private item is hidden, not unread")
        self.assert_said(self.summary_of(pid, who="lee"), "their own item")
        pid = self.stored()
        self.added(pid, "visit_prep_items", {"kind": 7, "text": "x"}, position=0)
        self.assert_said(self.summary_of(pid), "a shared item of no known kind")

    def test_unread_doses_and_watch_readings(self):
        pid = self.stored()
        key = self.summary_of(pid, sections=["medications"])[0]["medications"] and medications.med_key("Zinc 10 mg tablet")
        self.added(pid, "med_doses", {"med": key, "status": "taken"})
        s, _ = self.summary_of(pid)
        self.assertNotIn("unread", s, "the medication log isn't ticked")
        self.assert_said(self.summary_of(pid, sections=[*self.CORE, "medlog"]), "a dose with no day")
        for content in (b"{", b'{"bp_readings": [7]}'):
            with self.subTest(content):
                pid = self.stored()
                path = watch_store.side_path(pid)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(content)
                s, _ = self.summary_of(pid)
                self.assertNotIn("unread", s, "no reading is ticked")
                got = self.summary_of(pid, sections=[*self.CORE, "home_bp"])
                self.assert_said(got, content)
                self.assertEqual(got[0]["measures"]["home_bp"]["empty"], self.NOT_ALL)

    def test_unread_cycle_records(self):
        pid = self.stored()
        db = dbm.connect()
        with dbm.transaction(db):
            cycle_tracking._store(db, pid, {"on": True, "since": d(-100)}, self.uid["robin"])
        path = cycle_tracking.path(db, pid)
        db.close()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for content in (b"{", json.dumps({"on": True, "records": [{"kind": "flow", "day": 5}]}).encode()):
            with self.subTest(content):
                with open(path, "wb") as f:
                    f.write(content)
                s, _ = self.summary_of(pid)
                self.assertNotIn("unread", s, "cycle tracking isn't ticked")
                got = self.summary_of(pid, sections=[*self.CORE, "cycle"])
                self.assert_said(got, content)
                self.assertIn(self.NOT_ALL, got[1])


class PreviewHeadline(unittest.TestCase):
    """(#1567) The preview's headline (www/js/summary.js sumFind) with no results since the "since" day says so, as the
    PDF does; in node, ranges.js and summary.js loaded as the page loads them, the page around them a stand-in"""

    def find(self, s):
        js = ("const vm = require('vm'), fs = require('fs');"
              "const stub = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => '' : stub, apply: () => stub, set: () => true});"
              "const el = (tag, attrs, ...kids) => ({text: (attrs || {}).text, kids: kids.flat()});"
              "const ctx = vm.createContext({$: () => stub, document: stub, window: stub, MutationObserver: stub, ResizeObserver: stub, el, CFG: {units: {}}});"
              "for (const f of ['ranges.js', 'summary.js']) vm.runInContext(fs.readFileSync(process.argv[1] + f, 'utf8'), ctx, {filename: f});"
              "const said = n => n.text ?? n.kids.map(k => typeof k === 'string' ? k : said(k)).join('');"
              "console.log(JSON.stringify(vm.runInContext('sumFind', ctx)(JSON.parse(process.argv[2]), 'Sep 11, 2026', {}).map(said)));")
        r = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", ""), json.dumps(s)], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    def test_a_trends_count_is_headed_as_one(self):
        """The preview's trends: how many results a lab has since the day is under "How many since", not "Since" over a 1."""
        from pagejs import page_js
        page = ("var stub = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => '' : stub, apply: () => stub, set: () => true});"
                "document = stub; var window = stub, MutationObserver = stub, ResizeObserver = stub, CFG = {units: {}}, BOX = null;"
                "var el = (tag, attrs, ...kids) => ({tag, text: (attrs || {}).text, kids: kids.flat(Infinity).filter(Boolean)}), scrollBox = (a, t) => t, thHidden = t => el('th', {text: t}),"
                " keepDates = t => [t], fmtD = d => d, dayTs = d => d, unitsSaid = x => x, unitAfter = (l, u) => u, sayIn = () => {}, pdfCharsSaid = () => '', labelCells = () => {}, ckSpark = () => null, ckPosStrip = () => null, ckPt = (...a) => a, zParse = d => d;"
                "$ = q => q === '#prevBody' ? {replaceChildren: (...k) => { BOX = k; }, querySelectorAll: () => []} : stub; var present = (...a) => a.filter(Boolean);")
        side = {"value": "4.1", "flag": "", "date": "2026-09-20", "range": "3.5\u20135.1"}
        s = {"profile": "Robin (fictional)", "prepared": "2026-10-01", "since": {"date": "2026-09-11", "label": ""}, "pages": 1, "fits": True, "for": None, "sections": ["trends"], "charts": False,
             "results": {"since": 1, "all": 2}, "notice": "", "notes": {},
             "trends": [{"label": "Potassium", "unit": "mmol/L", "then": side, "now": side, "change": "0", "since": 1, "spark": []}]}
        got = page_js("(OPTS = {sections: [{id: 'trends', label: 'Trends'}]}, renderPreview(%s), (go => go(BOX))(function go(x) { return !x || typeof x !== 'object' ? [] : Array.isArray(x) ? x.flatMap(go)"
                      " : [...(x.tag === 'th' ? [x.text] : []), ...go(x.kids)]; }))" % json.dumps(s), ["ranges.js", "summary.js"], page)
        self.assertEqual(got, ["Test", "Then", "Now", "Change", "How many since", "Chart", "Now's range"])

    def test_unread_records_are_said_on_the_page(self):
        from pagejs import page_js
        page = ("var stub = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => '' : stub, apply: () => stub, set: () => true});"
                "document = stub; var window = stub, MutationObserver = stub, ResizeObserver = stub, CFG = {units: {}}, BOX = null;"
                "var el = (tag, attrs, ...kids) => ({tag, text: (attrs || {}).text, kids: kids.flat(Infinity).filter(Boolean)}), scrollBox = (a, t) => t, thHidden = t => el('th', {text: t}),"
                " keepDates = t => [t], fmtD = d => d, dayTs = d => d, unitsSaid = x => x, unitAfter = (l, u) => u, sayIn = () => {}, pdfCharsSaid = () => '', labelCells = () => {}, ckSpark = () => null, ckPosStrip = () => null, ckPt = (...a) => a, zParse = d => d;"
                "$ = q => q === '#prevBody' ? {replaceChildren: (...k) => { BOX = k; }, querySelectorAll: () => []} : stub; var present = (...a) => a.filter(Boolean);")
        unread = {"top": "Some of the records couldn't be read, so this summary may leave something out.",
                  "none": "Some of the records couldn't be read, so this can't be said to be all."}
        s = {"profile": "Robin (fictional)", "prepared": "2026-10-01", "since": {"date": "2026-09-11", "label": ""}, "pages": 1, "fits": True, "for": None,
             "sections": ["allergies", "conditions", "out_of_range", "trends", "medications", "family", "appointments", "prep", "cycle"], "charts": False,
             "results": {"since": 0, "all": 0}, "notice": "", "notes": {}, "unread": unread, "none_out": unread["none"],
             "allergies": {"rows": [], "nka": "", "nka_src": "", "empty": unread["none"]}, "conditions": {"current": [], "other": [], "more": 0, "unticked": 0},
             "out_of_range": [], "trends": [], "medications": [], "family": [], "appointments": [], "prep": {"questions": [], "notes": [], "mention": []},
             "extra": [{"id": "cycle", "label": "Cycle tracking", "rows": []}]}
        got = page_js("(OPTS = {sections: []}, renderPreview(%s), (go => go(BOX))(function go(x) { return typeof x === 'string' ? [x] : !x || typeof x !== 'object' ? []"
                      " : Array.isArray(x) ? x.flatMap(go) : [...(x.text ? [x.text] : []), ...go(x.kids)]; }))" % json.dumps(s), ["ranges.js", "summary.js"], page)
        self.assertEqual(got[0], unread["top"], got[:4])
        self.assertEqual(got.count(unread["none"]), 9, got)
        said = " ".join(got)
        for words in ("No ", "Nothing ", "no current", "no family"):
            self.assertNotIn(words, said)

    def test_no_results_said_first(self):
        s = {"out_of_range": [], "trends": [], "medications": [], "sections": ["out_of_range", "trends", "medications"]}
        # the empty trends section isn't shown then, so the line under the headline doesn't name it
        self.assertEqual(self.find({**s, "results": {"since": 0, "all": 0}}), ["No results in the records yet.", "With no current medications."])
        self.assertEqual(self.find({**s, "results": {"since": 0, "all": 4}}), ["No results since Sep 11, 2026.", "With no current medications."])
        self.assertEqual(self.find({**s, "results": {"since": 2, "all": 4}}),
                         ["Nothing since Sep 11, 2026 is outside its reference range or flagged on its report.", "With no trends and no current medications."])

    def test_allergies_and_conditions_counted(self):   # #1373
        s = {"sections": ["allergies", "conditions", "medications"], "medications": [], "results": {"since": 2, "all": 4},
             "allergies": {"rows": [{"name": "Penicillin"}], "nka": "", "nka_src": "", "empty": ""},
             "conditions": {"current": [{"name": "A"}], "other": [{"name": "B"}, {"name": "C"}], "more": 4, "unticked": 0}}
        self.assertEqual(self.find(s)[1], "With 1 allergy listed, 7 conditions and no current medications.")
        s = {**s, "allergies": {"rows": [], "nka": "", "nka_src": "", "empty": "No allergies in the records."},
             "conditions": {"current": [], "other": [], "more": 0, "unticked": 0}}
        self.assertEqual(self.find(s)[1], "With no allergies listed, no conditions and no current medications.")


class SharedDraftMoves(unittest.TestCase):
    """(#219) Schema step 31 moves each profile's shared draft (the settings key summary.questions) once: to whoever
    kept it last and, unless that was a viewer, to every owner and editor; a viewer never gets someone else's."""
    STEP = next(i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE summary_drafts" in s)

    def test_shared_drafts_move_to_the_people_who_saw_them(self):
        import sqlite3
        path = os.path.join(TMP, "step36.db")
        db = sqlite3.connect(path, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            for v, sql in enumerate(dbm.SCHEMA[:self.STEP], start=1):
                db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
            for uid, name in enumerate(("owner", "editor", "viewer", "viewer2", "gone"), start=1):
                db.execute("INSERT INTO users(id, username, pw_hash, created) VALUES(?, ?, 'x', 0)", (uid, name))
            for pid in (1, 2, 3):
                db.execute("INSERT INTO profiles(id, name, created) VALUES(?, ?, 0)", (pid, f"P{pid} (fictional)"))
                for uid, role in ((1, "owner"), (2, "editor"), (3, "viewer"), (4, "viewer")):
                    db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (uid, pid, role))
            sealed = {pid: f"enc:fictional-sealed-{pid}" for pid in (1, 2, 3)}   # copied as it is, never opened
            # 1: kept last by the editor; 2: by a viewer; 3: by an account that's gone (changed_by NULL)
            for pid, by in ((1, 2), (2, 3), (3, None)):
                db.execute("""INSERT INTO settings(key, profile_id, user_id, value, sealed, changed, changed_by)
                              VALUES('summary.questions', ?, NULL, NULL, ?, 5, ?)""", (pid, sealed[pid], by))
            db.executescript("BEGIN;" + dbm.SCHEMA[self.STEP] + "COMMIT;")
            got = {}
            for r in db.execute("SELECT profile_id, user_id, sealed, changed FROM summary_drafts"):
                got.setdefault(r["profile_id"], set()).add(r["user_id"])
                self.assertEqual((r["sealed"], r["changed"]), (sealed[r["profile_id"]], 5), "the sealed value as it was")
            self.assertEqual(got, {1: {1, 2}, 2: {3}, 3: {1, 2}})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM settings WHERE key='summary.questions'").fetchone()[0], 0)
            db.execute("DELETE FROM memberships WHERE user_id=2 AND profile_id=1")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM summary_drafts WHERE user_id=2").fetchone()[0], 1,
                             "leaving a profile removes that profile's draft only")
        finally:
            db.close()
            os.remove(path)


class Writer(unittest.TestCase):
    def test_text_and_widths(self):
        self.assertEqual(pdfdoc.plain("≤ 5 · µg “ok” ▲ naïve 日"), "<= 5 · µg “ok” ^ naïve ?")
        self.assertAlmostEqual(pdfdoc.width("Hi", 10), (722 + 222) / 100)
        self.assertGreater(pdfdoc.width("Hi", 10, bold=True), pdfdoc.width("Hi", 10))
        lines = pdfdoc.wrap("one two three four five six seven eight nine ten", 10, 80)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(pdfdoc.width(l, 10) <= 80 for l in lines))

    def test_escapes_read_back(self):
        doc = pdfdoc.Document(title="Test (fictional)")
        p = doc.page()
        p.text(50, 700, r"Brackets (and) a back\slash, café – 5 µg")
        p.polyline([(50, 650), (100, 660), (150, 640)])
        p.dot(100, 660)
        reader, text = text_of(doc.output())
        self.assertIn(r"Brackets (and) a back\slash, café – 5 µg", text)
        self.assertEqual(reader.metadata.title, "Test (fictional)")


class OwnUnit(unittest.TestCase):
    """#1102: a C-CDA vital's value as reported keeps its own unit ("37 Cel", stored as 98.6 in °F): said as the number
    in the series' unit, never "37 Cel" with "°F" after it."""

    def test_value_said_in_the_series_unit(self):
        said = lambda text, v: summary.value_text(summary._pt(["2026-03-02T12:00:00", v, None, None, "", text, "ECC"]))  # noqa: E731
        self.assertEqual([said("37 Cel", 98.6), said("175 cm", 68.9), said("72 /min", 72), said("82 mm[Hg]", 82)],
                         ["98.6", "68.9", "72", "82"])
        self.assertEqual([said("<0.5", 0.5), said("4,5", 4.5), said("Negative", None), said("5 to 10", 5)],
                         ["<0.5", "4,5", "Negative", "5 to 10"], "a value with no unit of its own as reported")


class JoinedUnit(unittest.TestCase):
    """#1540: a result in a unit that converts exactly to its test's first series' unit (131 g/L of hemoglobin typed in
    beside a clinic's g/dL) is one trend on the page; the visit summary, share links (both summary._series) and the
    lab-day PDF (labday._in_units) showed it as a second one of the same test. It's in that series there too, converted,
    what was reported kept beside it; the person's own unit choice still has the last word in the lab-day PDF."""

    def test_one_trend_in_the_first_series_unit(self):
        from server import labday, units
        lab = lambda unit, pts, **kw: {"name": "Hemoglobin", "unit": unit, "panel": "CBC", "n": len(pts), "pts": pts, "txt": [], **kw}
        data = units.annotate({"imports": {}, "events": [], "details": {}, "labs": [
            lab("g/dL", [["2026-10-02T08:10:00", 14.1, 13.5, 17.5, "", "14.1"]], imp=1),
            lab("g/L", [["2026-11-05T09:00:00", 131.0, 135, 175, "L", "131", "Typed in"]], imp=2)]})
        series = summary._series(data)
        hb = series["Hemoglobin"]
        self.assertEqual((hb["unit"], hb["also"]), ("g/dL", []))
        got = lambda s: [[round(p["v"], 9), p["text"], round(p["lo"], 9), round(p["hi"], 9), p["flag"], p.get("reported")] for p in s["pts"]]
        self.assertEqual(got(hb), [[14.1, "14.1", 13.5, 17.5, "", None], [13.1, "13.1", 13.5, 17.5, "L", "131 g/L"]])
        self.assertEqual([summary.value_text(p) for p in hb["pts"]], ["14.1", "13.1"])
        shown = labday._in_units(summary._series(data), data, {"lab": "reported"})["Hemoglobin"]
        self.assertEqual((shown["unit"], got(shown)), ("g/dL", got(hb)))
        si = labday._in_units(summary._series(data), data, {"lab": "si"})["Hemoglobin"]
        self.assertEqual((si["unit"], si["also"]), ("g/L", []))
        self.assertEqual(got(si), [[141.0, "141", 135.0, 175.0, "", "14.1 g/dL"], [131.0, "131", 135.0, 175.0, "L", None]],
                         "in the unit it was typed in, nothing said beside it")
        # a unit with no exact conversion is a trend of its own, as before
        data["labs"].append(lab("mmol/L", [["2026-11-20T09:00:00", 8.4, None, None, "", "8.4", "Typed in"]], imp=3))
        units.annotate(data)
        hb = summary._series(data)["Hemoglobin"]
        self.assertEqual([(s["unit"], len(s["pts"])) for s in summary.each({"Hemoglobin": hb})], [("mmol/L", 1), ("g/dL", 2)])


class TypedOnce(unittest.TestCase):
    """A reading typed in (#224) that a phone sent too is listed once in the summary and share links (#225)."""

    def test_typed_and_sent_counted_once(self):
        rows = [["2026-11-02T07:10:00-05:00", 128, 82, 64, "Fictional Cuff", "Health Connect"],
                ["2026-11-02T07:11:00-05:00", 128, 82, 64, None, "Typed in"],      # the same reading, typed a minute later
                ["2026-11-03T07:00:00-05:00", 131, 84, None, None, "Typed in"]]   # typed only
        kept = measures._once_typed(rows, (1, 2), 5)
        self.assertEqual([r[0][:10] for r in kept], ["2026-11-02", "2026-11-03"])
        self.assertEqual(kept[0][5], "Health Connect")
        temps = [["2026-11-02T21:00:00Z", 37.1, "Fictional Thermometer", "Health Connect"],
                 ["2026-11-02T21:00:30Z", 37.4, None, "Typed in"]]   # a different value: both stay
        self.assertEqual(len(measures._once_typed(temps, (1,), 3)), 2)

    def test_typed_glucose_and_oxygen_in_the_persons_units(self):
        """#232: typed glucose in mmol/L when chosen (#41), beside a CGM's days in the ranges' columns; a profile with
        only readings typed in is offered both sections; a typed glucose the phone sent too (5.8 mmol/L either way) once."""
        w = {"tz": "UTC", "metrics": [
            {"key": "glucose_meter", "unit": "mg/dL", "pts": [["2026-11-02T07:12", 104.0]]},
            *({"key": "glucose_" + k, "unit": "", "pts": [["2026-11-03", v]]} for k, v in (("avg", 131.0), ("min", 62.0), ("max", 212.0),
                                                                                       ("n", 288), ("hours", 24.0), ("in", 78.0)))],
             "glucose_readings": [["2026-11-02T07:13:00", 104.6, None, "Typed in", "before"],   # 5.8 mmol/L, as the phone's 104
                                  ["2026-11-03T21:00:00", 151.0, None, "Typed in", "other"]]}
        g = measures.blocks(measures.Ctx(w, {}, {"units": {"lab": "si"}}), ["glucose"], lambda x: True)["glucose"]
        self.assertEqual(len(g["cols"]), 8, "with CGM days, the ranges' columns")
        self.assertEqual([r[:4] for r in g["rows"]], [["2026-11-03", "CGM: 288 in 24 h", "3.4–11.8", "7.3"],
                                                      ["2026-11-03", "Typed in, 21:00, other", "8.4", "8.4"],
                                                      ["2026-11-02", "Meter: 1", "5.8", "5.8"]])
        self.assertEqual(g["lead"][1], "2 meter readings (1 typed in) · average 7.1 mmol/L · lowest 5.8, highest 8.4")
        self.assertIn("standard published ranges", g["note"])
        g = measures.blocks(measures.Ctx(w, {}, {}), ["glucose"], lambda x: True)["glucose"]
        self.assertEqual(len(g["rows"]), 4, "in mg/dL, 104.6 isn't the phone's 104 (more than .5 apart): both")
        only = {"glucose_readings": w["glucose_readings"], "spo2_readings": [["2026-11-03T08:00:00", 96, None, "Typed in"]]}
        c = measures.Ctx(only, {}, {})
        self.assertEqual(measures.offered(c), ["glucose", "oxygen"])
        b = measures.blocks(c, ["glucose", "oxygen"], lambda x: x >= "2026-11-03")
        self.assertEqual(b["glucose"]["rows"], [["2026-11-03", "Typed in, 21:00, other", "151", "151"]])
        self.assertEqual(b["glucose"]["lead"], ["1 meter reading typed in · average 151 mg/dL · lowest 151, highest 151"])
        self.assertEqual(b["oxygen"]["rows"], [["2026-11-03", "Typed in, 08:00", "96", ""]])
        self.assertEqual(b["oxygen"]["lead"], ["1 reading typed in · average 96%"])
        self.assertEqual(measures.blocks(c, ["oxygen"], lambda x: x < "2026-11-03")["oxygen"]["empty"], "No blood oxygen in this period.")

    def test_a_typed_reading_is_its_wall_time(self):
        """A reading typed in has no offset: it's the time on the person's clock (manual_items), so the summary lists it
        at that time and finds the phone's copy (an instant) in the summary's zone (#232)."""
        w = {"tz": "America/New_York",
             "bp_readings": [["2026-11-02T12:10:00+00:00", 128, 82, 64, "Fictional Cuff", "Health Connect"],   # 07:10 in New York
                             ["2026-11-02T07:10:00", 128, 82, 64, None, "Typed in"],    # the same, typed: once
                             ["2026-11-02T21:40:00", 131, 84, None, None, "Typed in"]]}
        rows = measures.blocks(measures.Ctx(w, {}, {}), ["home_bp"], lambda x: True)["home_bp"]["rows"]
        self.assertEqual([r[0] for r in rows], ["2026-11-02T21:40", "2026-11-02T07:10"])
        self.assertEqual(rows[1][3], "Fictional Cuff (Health Connect)")


class SayTrue(unittest.TestCase):
    """What the summary says of a test in two units, of days in the person's own time zone and of results in words."""
    NG = {"name": "Vitamin D, 25-OH", "unit": "ng/mL", "panel": "Vitamins", "loinc": "1989-3", "txt": [],
          "pts": [["2026-08-01T08:00:00", 41, 30, 100, ""], ["2026-10-01T08:00:00", 38, 30, 100, ""]]}
    NMOL = {**NG, "unit": "nmol/L", "pts": [["2026-12-15T08:00:00", 31, 75, 250, "L"]]}
    K = {"name": "Potassium", "unit": "mmol/L", "panel": "BMP", "txt": [], "pts": [["2026-12-15T08:00:00", 4.1, 3.5, 5.1, ""]]}
    VISIT = {"id": 1, "t": "2026-11-12T09:00:00", "k": "visit", "title": "Office visit (fictional)", "sub": ""}

    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        cls.db = dbm.connect()
        n = cls.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        cls.uid = accounts.create(cls.db, f"sayer{n}", password="harbour lantern pebble crow")[0]

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.ctx.__exit__(None, None, None)

    def setUp(self):
        clock.start("2026-12-17T12:00:00+00:00")
        self.addCleanup(clock.start, None)
        self.zone("UTC")

    def zone(self, z):
        with dbm.transaction(self.db):
            settings.put(self.db, "dates.timeZone", z, uid=self.uid)

    def profile(self, *files):
        pid = prof.create_profile(self.db, "Sam (fictional)", owner_id=self.uid)
        with dbm.transaction(self.db):
            for f in files:
                records.store(self.db, pid, {"events": [], "details": {}, "costs": [], "labs": [], **f}, "upload", fmt="fhir")
        return pid

    def build(self, pid, sections=("out_of_range", "trends", "appointments"), **opts):
        s = summary.build(self.db, pid, self.uid, "Sam (fictional)", {"sections": list(sections), **opts})
        return s, " ".join(text_of(summary.render(s)[0])[1].split())

    # ---- a pick is its test (#1648)
    def test_a_picked_lab_and_a_key_lab_bring_each_units_series(self):
        pid = self.profile({"events": [self.VISIT], "labs": [self.NG, self.K]}, {"labs": [self.NMOL]})
        want = [("Vitamin D, 25-OH", "ng/mL", "38", None), ("Vitamin D, 25-OH (nmol/L)", "nmol/L", None, "31")]
        rows = lambda s: [(r["name"], r["unit"], (r["then"] or {}).get("value"), (r["now"] or {}).get("value")) for r in s["trends"]]   # noqa: E731
        self.assertEqual(rows(self.build(pid, labs=["Vitamin D, 25-OH"])[0]), want)
        self.assertEqual(rows(self.build(pid, labs=["Vitamin D, 25-OH (nmol/L)"])[0]), want[1:], "the unit's own series alone")
        with dbm.transaction(self.db):
            settings.put(self.db, "overview.keyLabs", ["Vitamin D, 25-OH"], pid=pid)
        s, _ = self.build(pid)
        self.assertEqual(rows(s), want)
        self.assertEqual([(r["name"], r["key"]) for r in s["out_of_range"]], [("Vitamin D, 25-OH (nmol/L)", True)])
        self.assertEqual(summary.options(self.db, pid, self.uid)["keyLabs"], [w[0] for w in want])

    # ---- the person's own days
    def test_appointments_and_results_are_on_the_persons_day(self):
        up = lambda t: {"t": t, "title": "Cardiology visit (fictional)", "who": "", "where": ""}   # noqa: E731
        lab = lambda t: {**self.K, "pts": [[t, 5.9, 3.5, 5.1, "H"]]}   # noqa: E731
        #    zone, now, the appointment, its day, the draw, its day
        for zone, now, t, on, drawn, day_ in (
                ("Australia/Sydney", "2026-12-22T21:00:00+00:00", "2026-12-22T23:00:00Z", "2026-12-23", "2026-12-20T22:00:00Z", "2026-12-21"),
                ("America/Los_Angeles", "2026-12-23T18:00:00+00:00", "2026-12-24T00:30:00Z", "2026-12-23", "2026-12-19T01:00:00Z", "2026-12-18"),
                # both ends of a day
                ("Australia/Sydney", "2026-12-22T13:00:00+00:00", "2026-12-23T12:59:00Z", "2026-12-23", "2026-12-21T13:00:00Z", "2026-12-22"),
                ("America/Los_Angeles", "2026-12-23T08:00:00+00:00", "2026-12-24T07:59:00Z", "2026-12-23", "2026-12-23T07:59:00Z", "2026-12-22"),
                # the day the clocks change: 23:30 is UTC-7 on Oct 31, UTC-8 on Nov 1
                ("America/Los_Angeles", "2026-11-01T20:00:00+00:00", "2026-11-02T07:30:00Z", "2026-11-01", "2026-11-01T06:30:00Z", "2026-10-31"),
                ("Australia/Sydney", "2026-10-03T20:00:00+00:00", "2026-10-04T12:30:00Z", "2026-10-04", "2026-10-03T13:30:00Z", "2026-10-03"),
                # a day without a time is that day everywhere
                ("Australia/Sydney", "2026-12-22T21:00:00+00:00", "2026-12-23", "2026-12-23", "2026-12-20", "2026-12-20"),
                ("America/Los_Angeles", "2026-12-23T18:00:00+00:00", "2026-12-23", "2026-12-23", "2026-12-20", "2026-12-20")):
            with self.subTest(zone=zone, t=t):
                clock.start(now)
                self.zone(zone)
                pid = self.profile({"labs": [lab(drawn)], "upcoming": [up(t)]})
                self.assertEqual([u["date"] for u in summary.options(self.db, pid, self.uid)["upcoming"]], [on])
                s, text = self.build(pid, appointment=0)
                self.assertEqual((s["for"]["date"], s["appointments"][0]["date"], s["out_of_range"][0]["date"]), (on, on, day_))
                self.assertIn(f"For: Cardiology visit (fictional) on {summary.fmt_date(on)}", text)

    def test_an_appointment_past_on_the_persons_day_isnt_upcoming(self):
        clock.start("2026-12-24T09:00:00+00:00")   # 01:00 on Dec 24 in Los Angeles
        self.zone("America/Los_Angeles")
        pid = self.profile({"upcoming": [{"t": "2026-12-24T07:00:00Z", "title": "Late visit (fictional)", "who": "", "where": ""}]})
        self.assertEqual(self.build(pid)[0]["appointments"], [], "it was at 23:00 on Dec 23")

    def test_the_last_visit_is_on_the_persons_day(self):
        self.zone("America/Los_Angeles")
        pid = self.profile({"events": [{**self.VISIT, "t": "2026-11-13T00:30:00Z"}], "labs": [self.K]})
        self.assertEqual(self.build(pid)[0]["since"]["date"], "2026-11-12")

    # ---- results given in words
    def words(self, value, flag, name="C. difficile toxin", t="2026-12-15T08:00:00", rng="Not detected"):
        """A result in words as an import brings it: its series, and its report's row in a lab event."""
        return {"events": [{"id": 1, "t": t, "k": "labitem", "title": name, "sub": "", "hidden": 1}],
                "details": {"1": {"type": "result", "name": name, "rows": [[name, value, "", rng, flag]]}},
                "labs": [{"name": name, "unit": "", "panel": "", "pts": [], "txt": [[t, value]]}]}

    def test_a_result_dated_ahead_is_never_now(self):   # release app test a4: a year typed wrong was the trend's "Now"
        k = {"name": "Potassium", "unit": "mmol/L", "panel": "", "pts": [["2026-10-01", 4.1, 3.5, 5.1, ""], ["2026-11-20", 5.6, 3.5, 5.1, "H"],
                                                                          ["2099-05-01", 4.4, 3.5, 5.1, ""]]}
        pid = self.profile({"events": [self.VISIT], "labs": [k]})
        s, text = self.build(pid, labs=["Potassium"])
        r = s["trends"][0]
        self.assertEqual((r["then"]["value"], r["now"]["value"], r["change"], r["since"]), ("4.1", "5.6", "+1.5", 1))
        self.assertEqual([p[0] for p in r["spark"]], ["2026-10-01", "2026-11-20"])
        said = "Dated ahead of today, so not in Then, Now or Change: Potassium (1 result)."
        self.assertIn(said, s["notes"]["trends"])
        self.assertIn(said, text)
        self.assertNotIn("May 1, 2099", text)

    def test_a_flagged_result_dated_ahead_isnt_the_rows_latest(self):
        na = {"name": "Sodium", "unit": "mmol/L", "panel": "", "pts": [["2099-05-01", 160, 135, 145, "H"]]}
        k = {"name": "Potassium", "unit": "mmol/L", "panel": "", "pts": [["2026-11-20", 5.6, 3.5, 5.1, "H"], ["2099-05-01", 6.4, 3.5, 5.1, "H"]]}
        pid = self.profile({"events": [self.VISIT], "labs": [k, na]})
        s, text = self.build(pid, labs=["Potassium", "Sodium"])
        rows = {r["name"]: (r["value"], r["date"], r["out"]) for r in s["out_of_range"]}
        self.assertEqual(rows, {"Potassium": ("5.6", "2026-11-20", 2), "Sodium": ("160", "2099-05-01", 1)})
        said = "Dated ahead of today: Potassium (1 result), Sodium (1 result)."
        self.assertIn(said, s["notes"]["out_of_range"])
        self.assertIn(said, text)
        na_row = next(r for r in s["trends"] if r["name"] == "Sodium")   # all of it ahead: no Then, Now or line
        self.assertEqual((na_row["then"], na_row["now"], na_row["since"], na_row["spark"]), (None, None, 0, []))

    def test_a_row_dated_ahead_isnt_listed_as_the_newest(self):   # #2033
        k = {"name": "Potassium", "unit": "mmol/L", "panel": "", "pts": [["2026-11-20", 5.6, 3.5, 5.1, "H"]]}
        c = {"name": "Calcium", "unit": "mg/dL", "panel": "", "pts": [["2099-05-01", 12, 8, 10, "H"]]}
        z = {"name": "Zinc", "unit": "ug/dL", "panel": "", "pts": [["2026-12-01", 200, 60, 120, "H"]]}
        s, _ = self.build(self.profile({"events": [self.VISIT], "labs": [k, c, z]}))
        self.assertEqual([r["name"] for r in s["out_of_range"] if not r["key"]], ["Zinc", "Potassium", "Calcium"])

    def test_the_unit_shown_first_isnt_picked_by_a_result_dated_ahead(self):   # #2033
        """A lab with a unit in one report and none in another: the one with the latest result up to today is the row's, not one a year typed wrong puts ahead."""
        old = {"name": "Factor X", "unit": "", "panel": "", "pts": [["2026-10-01", 5.0, 3, 6, ""], ["2099-05-01", 5.2, 3, 6, ""]]}
        new = {"name": "Factor X", "unit": "mg/dL", "panel": "", "pts": [["2026-10-15", 90, 70, 100, ""], ["2026-11-20", 95, 70, 100, ""]]}
        ss = summary._series({"labs": [old, new], "events": [], "details": {}}, now="2026-12-19")["Factor X"]
        self.assertEqual((ss["unit"], [x["unit"] for x in ss["also"]]), ("mg/dL", [""]))
        s, _ = self.build(self.profile({"events": [self.VISIT], "labs": [old, new]}), labs=["Factor X"])
        self.assertEqual([r["unit"] for r in s["trends"]], ["mg/dL", ""])

    def test_a_result_in_words_dated_ahead_is_never_now(self):
        w = self.words("Detected", "A", name="Urine nitrite", t="2099-05-01T08:00:00")
        w["labs"][0]["pts"] = [["2026-11-20", 1, None, None, ""]]
        pid = self.profile({"events": [self.VISIT]}, w)
        s, text = self.build(pid, labs=["Urine nitrite"])
        r = s["trends"][0]
        self.assertEqual((r["now"]["value"], r["since"]), ("1", 1))
        self.assertIn("Urine nitrite (1 result)", s["notes"]["trends"])
        self.assertIn("Dated ahead of today: Urine nitrite (1 result).", s["notes"]["out_of_range"])

    def test_a_result_in_words_beside_another_expected_value_is_named(self):   # release app test a5
        for name, value, rng in (("SARS-CoV-2 RNA", "Detected", "Not detected"), ("Urine nitrite", "Positive", "Negative")):
            pid = self.profile({"events": [self.VISIT]}, self.words(value, "", name=name, rng=rng))
            s, text = self.build(pid)
            self.assertEqual((s["out_of_range"], s.get("not_judged")), ([], [name]))
            self.assertIn(f"Given in words, not judged here: {name}: {value}.", text)
        pid = self.profile({"events": [self.VISIT]}, self.words("Yellow", "", name="Urine color", rng="Yellow, Straw"))
        s, text = self.build(pid)
        self.assertIsNone(s.get("not_judged"))
        self.assertNotIn("judged here", text)

    def reports(self, *tests, **extra):
        """Results in words with no flag, each [(name, time, words, its report's range)], as one import's records."""
        events = [{"id": n, "t": t, "k": "labitem", "title": name, "sub": "", "hidden": 1} for n, (name, t, _, _) in enumerate(tests, 2)]
        details = {str(n): {"type": "result", "name": name, "rows": [[name, value, "", rng, ""]]} for n, (name, _, value, rng) in enumerate(tests, 2)}
        labs = [{"name": name, "unit": "", "panel": "", "pts": [], "txt": [[t, value] for x, t, value, _ in tests if x == name]}
                for name in dict.fromkeys(t[0] for t in tests)]
        return {"events": [self.VISIT, *events], "details": details, "labs": labs, **extra}

    URINE = (("Bacteria", "Many", "None seen"), ("Clarity", "Cloudy", "Clear"), ("Leukocyte esterase", "Large", "Negative"),
             ("Nitrite", "Positive", "Negative"), ("Protein", "Trace", "Negative"))

    def test_every_mismatch_is_named_with_its_words(self):   # fix round: three names cut "Nitrite" from the PDF
        d = "2026-12-01T08:00:00"
        pid = self.profile(self.reports(*((n, d, v, r) for n, v, r in self.URINE)))
        for sections in (("out_of_range",), ("trends",), ("out_of_range", "trends")):
            s, text = self.build(pid, sections=sections)
            said = "Given in words, not judged here: " + "; ".join(f"{n}: {v}" for n, v, _ in self.URINE) + "."
            self.assertEqual(s["not_judged_said"], said, sections)
            self.assertEqual(text.count(said), 1, (sections, text))

    def test_a_mismatch_later_followed_says_its_day(self):
        pid = self.profile(self.reports(("Nitrite", "2026-12-01T08:00:00", "Positive", "Negative"),
                                        ("Nitrite", "2026-12-05T08:00:00", "Negative", "Negative")))
        s, _ = self.build(pid)
        self.assertEqual(s["not_judged_said"], "Given in words, not judged here: Nitrite: Positive on Dec 1, 2026.")

    def test_the_only_result_dated_ahead_doesnt_read_as_clean(self):   # fix round
        for flag, sections in (("", ("out_of_range",)), ("", ("out_of_range", "trends")), ("H", ("out_of_range",))):
            pid = self.profile({"events": [self.VISIT], "labs": [{"name": "Sodium", "unit": "mmol/L", "panel": "",
                                                                  "pts": [["2099-05-01", 160, 135, 145, flag]]}]})
            s, text = self.build(pid, sections=sections)
            self.assertEqual(s["results"]["since"], 0, (flag, sections))
            self.assertIn("No results since Nov 12, 2026.", text)
            self.assertNotIn("No results since then are outside", text)
            self.assertIn("Dated ahead of today: Sodium (1 result).", text, (flag, sections))
            self.assertIn("dated ahead of today", s["lead_ahead"].lower())

    def test_every_test_dated_ahead_is_named(self):   # fix round: not three, and one that isn't a trend or flagged
        names = ["Calcium", "Chloride", "Magnesium", "Potassium", "Sodium"]
        labs = [{"name": n, "unit": "mmol/L", "panel": "", "pts": [["2026-12-01", 1, None, None, ""], ["2099-05-01", 2, None, None, ""]]} for n in names]
        pid = self.profile({"events": [self.VISIT], "labs": labs})
        said = "Dated ahead of today: " + ", ".join(f"{n} (1 result)" for n in names) + "."
        s, text = self.build(pid, sections=("out_of_range",))
        self.assertIn(said, text)
        s, text = self.build(pid, sections=("trends",))   # (a key lab among them is a trend: said with those, the rest after)
        for n in names:
            self.assertEqual(text.count(f"{n} (1 result)"), 1, n)
        s, text = self.build(pid, sections=("trends",), labs=["Sodium"])
        self.assertIn("so not in Then, Now or Change: Magnesium (1 result), Sodium (1 result).", text)   # (Magnesium: a key lab)
        self.assertIn("Dated ahead of today: Calcium (1 result), Chloride (1 result), Potassium (1 result).", text)

    def test_a_csvs_expected_words_with_a_hyphen(self):   # fix round 2: end to end
        from server.importers import csv_labs
        path = os.path.join(TMP, "hyphen.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("Date,Test,Value,Unit,Range\n2026-12-01,SARS-CoV-2 RNA,Detected,,Not-Detected\n")
        _, text = self.build(self.profile({"events": [self.VISIT]}, csv_labs.parse({"hyphen.csv": path})["data"]))
        self.assertIn("Given in words, not judged here: SARS-CoV-2 RNA: Detected.", text)
        self.assertNotIn("No results since then are outside the reference range on their own report. Made", text)

    def test_a_copy_with_no_range_doesnt_hide_the_other_copys_expected_words(self):   # fix round 2
        one = lambda rng, flag="": self.reports(("Nitrite", "2026-12-01T08:00:00", "Positive", rng))   # noqa: E731
        flagged = self.reports(("Nitrite", "2026-12-01T08:00:00", "Positive", ""))
        flagged["details"]["2"]["rows"][0][4] = "A"
        for turn in (1, -1):
            pid = self.profile(*(one("Negative"), one(""))[::turn])
            s, _ = self.build(pid)
            self.assertEqual(s.get("not_judged_said"), "Given in words, not judged here: Nitrite: Positive.", turn)
            pid = self.profile(*(one("Negative"), flagged)[::turn])
            s, _ = self.build(pid)
            self.assertEqual(([r["flag"] for r in s["out_of_range"]], s.get("not_judged")), (["Flagged"], None), turn)

    def test_each_mismatch_since_is_said(self):   # fix round 2: only the newest was
        t = lambda d, v: ("Nitrite", f"2026-{d}T08:00:00", v, "Negative")   # noqa: E731
        two = [t("11-20", "Positive"), t("12-05", "Trace")]
        s, _ = self.build(self.profile(self.reports(*two)))
        self.assertEqual(s["not_judged_said"], "Given in words, not judged here: Nitrite: Positive on Nov 20, 2026, Trace on Dec 5, 2026.")
        five = [t(f"12-0{n}", f"Positive {n}") for n in range(1, 6)]
        s, _ = self.build(self.profile(self.reports(*five)))
        self.assertEqual(s["not_judged_said"], "Given in words, not judged here: Nitrite: Positive 3 on Dec 3, 2026, "
                         "Positive 4 on Dec 4, 2026, Positive 5 on Dec 5, 2026 and 2 more.")

    def test_a_later_number_says_the_mismatchs_day(self):   # fix round 2
        data = self.reports(("HCV RNA", "2026-12-01T08:00:00", "Detected", "Not detected"))
        data["labs"].append({"name": "HCV RNA", "unit": "IU/mL", "panel": "", "pts": [["2026-12-08T08:00:00", 15, None, None, ""]]})
        s, _ = self.build(self.profile(data))
        self.assertEqual(s["not_judged_said"], "Given in words, not judged here: HCV RNA: Detected on Dec 1, 2026.")

    def test_long_words_are_cut_at_200(self):   # fix round 2
        culture = "No Salmonella, Shigella or Campylobacter isolated. Many Clostridioides difficile isolated; toxin B gene detected."
        for words, said in ((culture, culture), ("x" * 250, "x" * 199 + "…")):
            s, _ = self.build(self.profile(self.reports(("Stool culture", "2026-12-01T08:00:00", words, "No growth"))))
            self.assertEqual(s["not_expected"][0][1][-1][0], said)

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, as test_share_links' (in CI a missing node fails)
    def test_the_pages_copies_keep_the_expected_words(self):   # fix round 2
        from pagejs import page_js
        series = lambda imp, mark: f"{{name: 'Nitrite', unit: '', imp: {imp}, pts: [], txt: [['2026-12-01', 'Positive']], txtFlags: {mark}}}"   # noqa: E731
        other, none, flag = "{0: {unknown: 1, other: 1}}", "{}", "{0: {flag: 'A'}}"
        said = "joinSeries([%s, %s])[0].txt.map(p => [p.flag, p.unknown, p.other])"
        for a, b, want in ((other, none, [["", True, True]] * 2), (none, other, [["", True, True]] * 2),
                           (other, flag, [["", False, False], ["A", False, False]]), (none, none, [["", False, False]] * 2)):
            self.assertEqual(page_js(said % (series(1, a), series(2, b)), ["same.js"]), want, (a, b))

    def test_a_result_in_words_its_report_flags_is_listed(self):
        pid = self.profile({"events": [self.VISIT]}, self.words("Detected", "A"))
        s, text = self.build(pid)
        self.assertEqual(s["results"], {"since": 1, "all": 1})
        self.assertEqual([(r["name"], r["value"], r["unit"], r["flag"], r["range"], r["date"], r["out"], r["of"]) for r in s["out_of_range"]],
                         [("C. difficile toxin", "Detected", "", "Flagged", "Not detected", "2026-12-15", 1, 1)])
        self.assertNotIn("No results since", text)
        self.assertNotIn("No results since then are outside", text)
        self.assertIn("Out of range or flagged since Nov 12, 2026 (1)", text)
        self.assertIn("A result given in words is listed where its own report flags it.", text)

    def test_a_word_result_flagged_high_isnt_said_to_be_outside_a_range(self):
        pid = self.profile({"events": [self.VISIT]}, self.words("Large", "H"))
        s, text = self.build(pid)
        self.assertEqual((s["out_of_range"][0]["value"], s["out_of_range"][0]["flag"]), ("Large", "High"), "its words, its flag")
        self.assertIn("Out of range or flagged since", text)

    def test_a_result_in_words_not_flagged_is_counted_and_never_judged(self):
        for flag in ("", "N"):
            pid = self.profile({"events": [self.VISIT]}, self.words("Detected", flag))
            s, text = self.build(pid)
            self.assertEqual((s["results"], s["out_of_range"]), ({"since": 1, "all": 1}, []), flag)
            self.assertNotIn("No results since Nov", text)

    def test_one_word_result_from_two_imports_counts_once(self):
        pid = self.profile({"events": [self.VISIT]}, self.words("Detected", ""), self.words("Detected", "A"))
        s, _ = self.build(pid)
        self.assertEqual((s["results"], [(r["flag"], r["of"]) for r in s["out_of_range"]]), ({"since": 1, "all": 1}, [("Flagged", 1)]))

    def test_a_flagged_word_result_whose_report_is_hidden_is_listed(self):
        """Hidden by hand from the Timeline, a result stays in summaries (the drawer says so): its report's flag too."""
        from server import crossmatch
        w = self.words("Detected", "A")
        data = {"events": [], "details": {}, "labs": [{**w["labs"][0], "imp": 1}]}
        crossmatch.word_flags(data, {"events": [{**w["events"][0], "imp": 1}], "details": w["details"]})
        self.assertEqual(data["labs"][0]["txtFlags"], {"0": {"flag": "A", "range": "Not detected"}})

    def report(self, eid, t, *rows):
        """A result event dated t with these report rows, and its details."""
        return ({"id": eid, "t": t, "k": "labitem", "title": rows[0][0], "sub": "", "hidden": 1}, {"type": "result", "name": rows[0][0], "rows": list(rows)})

    def said_by(self, texts, *reports):
        """The summary over results in words [(name, time, words)] and report events, its flagged ones and its text."""
        pid = self.profile({"events": [self.VISIT]}, {
            "events": [e for e, _ in reports], "details": {str(e["id"]): d for e, d in reports},
            "labs": [{"name": n, "unit": "", "panel": "", "pts": [], "txt": [[t, w]]} for n, t, w in texts]})
        s, text = self.build(pid)
        return [(r["name"], r["flag"]) for r in s["out_of_range"]], text

    def test_a_word_results_flag_is_its_own_reports_whatever_its_day(self):
        d14, d15 = "2026-12-14T08:00:00", "2026-12-15T08:00:00"
        got, text = self.said_by([("Blood culture", d14, "Detected")], self.report(1, d15, ["Blood culture", "Detected", "", "", "A"]))
        self.assertEqual(got, [("Blood culture", "Flagged")], "its report is dated the day after it was drawn")
        # never another test's: Rh Factor's own row, on its report's day, has none
        got, text = self.said_by([("Rh Factor", d14, "Positive"), ("Influenza A", d14, "Positive")],
                                 self.report(1, d15, ["Rh Factor", "Positive", "", "", ""]), self.report(2, d14, ["Influenza A", "Positive", "", "", "A"]))
        self.assertEqual(got, [("Influenza A", "Flagged")])
        self.assertNotIn("judged here", text)

    def test_a_word_result_charted_by_its_code_takes_the_only_row_it_can_be(self):
        """FHIR's "HEP C AB" is charted as Hepatitis C Virus Antibody by its code: its report's row has the other name."""
        from server.importers import fhir
        obs = {"resourceType": "Observation", "id": "a", "status": "final", "effectiveDateTime": "2026-12-14T08:00:00Z", "valueString": "Reactive",
               "code": {"text": "HEP C AB", "coding": [{"system": "http://loinc.org", "code": "16128-1"}]},
               "category": [{"coding": [{"code": "laboratory"}]}], "interpretation": [{"coding": [{"code": "A"}]}]}
        path = os.path.join(TMP, "hcv.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": obs}]}, f)
        s, text = self.build(self.profile({"events": [self.VISIT]}, fhir.parse({"hcv.json": path})["data"]))
        self.assertEqual([(r["name"], r["value"], r["flag"]) for r in s["out_of_range"]], [("Hepatitis C Virus Antibody", "Reactive", "Flagged")])
        self.assertNotIn("not judged here", text)

    def fhir(self, *results):
        """The importer's reading of results in words [((test, LOINC code), day drawn, day reported, flag, range)], each in a report
        of its own, or in none (None: not in a DiagnosticReport); a day alone is at 08:00, "14T09" at 09:00."""
        from server.importers import fhir
        out, path = [], os.path.join(TMP, "late.json")
        at = lambda d: f"2026-12-{d if 'T' in str(d) else f'{d}T08'}:00:00Z"   # noqa: E731
        for i, ((name, code), day, reported, flag, *rng) in enumerate(results):
            o = {"resourceType": "Observation", "id": f"o{i}", "status": "final", "effectiveDateTime": at(day),
                 "valueString": "Reactive", "code": {"text": name, "coding": [{"system": "http://loinc.org", "code": code}]},
                 "category": [{"coding": [{"code": "laboratory"}]}], **({"referenceRange": [{"text": rng[0]}]} if rng and rng[0] else {})}
            out += [{**o, "interpretation": [{"coding": [{"code": flag}]}]} if flag else o]
            if reported is not None:
                out += [{"resourceType": "DiagnosticReport", "id": f"r{i}", "status": "final", "code": {"text": name},
                         "effectiveDateTime": at(reported), "result": [{"reference": f"Observation/o{i}"}]}]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in out]}, f)
        return fhir.parse({"late.json": path})["data"]

    def test_a_report_dated_a_day_late_gives_no_other_result_its_flag(self):
        """Charted by their codes, as FHIR reads them: each result's row is on its report's day, the next one's drawn."""
        hbv, hcv, late = ("HBSAG SCR", "5196-1"), ("HEP C AB", "16128-1"), {13: 14, 14: 15}
        for why, results, listed, named in (
                ("another test's, flagged", [(hbv, 13, late[13], "A"), (hcv, 14, late[14], "")], [], ["Hepatitis B", "Hepatitis C"]),
                ("its own of the day before, not flagged", [(hcv, 13, late[13], ""), (hcv, 14, late[14], "A")], [], ["Hepatitis C"]),
                ("its own of the day before, flagged", [(hcv, 13, late[13], "A"), (hcv, 14, late[14], "")], [], ["Hepatitis C"]),
                ("the row of the day before's own day is a third test's", [(("RPR", ""), 13, 13, ""), (hbv, 13, late[13], "A"), (hcv, 14, late[14], "")],
                 [], ["Hepatitis B", "Hepatitis C"]),
                ("each on its own day", [(hbv, 13, 13, ""), (hcv, 14, 14, "A")], ["Hepatitis C Virus Antibody"], [])):
            for turn in (1, -1):
                with self.subTest(why, turn=turn):
                    pid = self.profile({"events": [self.VISIT]}, self.fhir(*results[::turn]))
                    s, text = self.build(pid)
                    self.assertEqual([r["name"] for r in s["out_of_range"]], listed)
                    self.assertEqual([" ".join(n.split()[:2]) for n in s.get("not_judged") or []], named)
                    for x in records.assemble(self.db, pid)["labs"]:
                        if any(x["name"].startswith(n) for n in named):
                            self.assertEqual(x.get("txtFlags"), {str(n): {"unknown": 1} for n in range(len(x["txt"]))}, x["name"])
                    self.assertEqual("not judged here" in text, bool(named))
                    self.assertNotIn("No results since then are outside", text)

    def test_a_late_report_with_the_tests_own_name_gives_no_other_result_its_flag(self):
        """The same where the rows have the test's name: a row on a result's day may be the one of the result before."""
        name, code = "Hepatitis C Virus Antibody", "16128-1"
        hcv, coded, unknown, a = (name, code), ("HEP C AB", code), {"unknown": 1}, {"flag": "A", "range": ""}
        early, late = [(hcv, 10, 10, ""), (hcv, 11, 11, "A")], [(hcv, 13, 14, "A"), (hcv, 14, 15, "")]
        for why, files, want in (   # want: each import's flags, by day drawn (none: not flagged)
                ("the first flagged", [late], [{13: unknown, 14: unknown}]),
                ("the second flagged", [[(hcv, 13, 14, ""), (hcv, 14, 15, "A")]], [{13: unknown, 14: unknown}]),
                ("both flagged", [[(hcv, 13, 14, "A"), (hcv, 14, 15, "A")]], [{13: a, 14: a}]),
                ("neither flagged", [[(hcv, 13, 14, ""), (hcv, 14, 15, "")]], [{}]),
                ("the day's row is the one before's, its own has another name", [[(hcv, 13, 14, "A"), (coded, 14, 15, "")]], [{13: unknown, 14: unknown}]),
                ("each on its own day", [early], [{11: a}]),
                ("one, reported late", [[(hcv, 13, 14, "A")]], [{13: a}]),
                ("two imports, one late", [late, early], [{13: unknown, 14: unknown}, {11: a}]),
                ("two imports, a day apart", [[(hcv, 13, 14, "A")], [(hcv, 14, 15, "")]], [{13: a}, {}])):
            for turn in (1, -1):
                with self.subTest(why, turn=turn):
                    pid = self.profile({"events": [self.VISIT]}, *(self.fhir(*f[::turn]) for f in files))
                    got = [{int(x["txt"][int(n)][0][8:10]): m for n, m in (x.get("txtFlags") or {}).items()}
                           for x in sorted(records.assemble(self.db, pid)["labs"], key=lambda x: x["imp"])]
                    self.assertEqual(got, want)
                    s, text = self.build(pid)
                    marks = [m for w in want for m in w.values()]
                    self.assertEqual([r["name"] for r in s["out_of_range"]], [name] if a in marks else [])
                    self.assertEqual("not judged here" in text, unknown in marks)
                    self.assertEqual("No results since then are outside" in text, not marks)
        # a result whose report has no row, beside one that may be the other's
        d = "2026-12-{}T08:00:00".format
        for flag in ("A", ""):
            got, text = self.said_by([(name, d(13), "Reactive"), (name, d(14), "Reactive")], self.report(1, d(14), [name, "Reactive", "", "", flag]))
            self.assertEqual(got, [])
            self.assertIn("not judged here", text)

    def test_results_of_one_day_keep_only_their_own_reports_flag(self):
        """Two results of a test with the same words on one day: whose row is whose is told by their times, where those are
        the same, each once. Else they're told only by what all the day's rows say."""
        bc, a, unknown = ("Blood culture", "600-7"), {"flag": "A", "range": ""}, {"unknown": 1}
        lost = {"flag": "A", "range": "", "rangeUnknown": 1}
        for why, results, want in (
                ("in no report: both rows at the first's time", [(bc, "14T08", None, "A"), (bc, "14T09", None, "")], {8: unknown, 9: unknown}),
                ("the second flagged", [(bc, "14T08", None, ""), (bc, "14T09", None, "A")], {8: unknown, 9: unknown}),
                ("reported at the next one's time", [(bc, "14T08", "14T10", ""), (bc, "14T10", "14T12", "A")], {8: unknown, 10: unknown}),
                ("the same, the first flagged", [(bc, "14T08", "14T10", "A"), (bc, "14T10", "14T12", "")], {8: unknown, 10: unknown}),
                ("each at its report's time", [(bc, "14T08", "14T08", "", "Reactive"), (bc, "14T10", "14T10", "A", "No growth")], {10: {"flag": "A", "range": "No growth"}}),
                ("the same, the first beside other words than it expects", [(bc, "14T08", "14T08", "", "None seen"), (bc, "14T10", "14T10", "A", "No growth")],
                 {8: {**unknown, "other": 1}, 10: {"flag": "A", "range": "No growth"}}),
                ("each at its own, both flagged", [(bc, "14T08", "14T08", "H", "None seen"), (bc, "14T10", "14T10", "A", "No growth")],
                 {8: {"flag": "H", "range": "None seen"}, 10: {"flag": "A", "range": "No growth"}}),
                ("both flagged", [(bc, "14T08", None, "A"), (bc, "14T09", None, "A")], {8: a, 9: a}),
                ("both flagged, one range", [(bc, "14T08", None, "A", "No growth"), (bc, "14T09", None, "A", "No growth")],
                 {h: {"flag": "A", "range": "No growth"} for h in (8, 9)}),
                ("both flagged, two ranges", [(bc, "14T08", None, "A", "No growth"), (bc, "14T09", None, "A", "None seen")], {8: lost, 9: lost}),
                ("two flags", [(bc, "14T08", None, "A", "No growth"), (bc, "14T09", None, "H", "No growth")], {8: lost, 9: lost}),
                ("two flags, no range printed", [(bc, "14T08", None, "A"), (bc, "14T09", None, "H")], {8: a, 9: a}),
                ("two flags, reported a day late", [(bc, 13, 14, "A", "No growth"), (bc, "14T09", "15T09", "H", "None seen")], {8: lost, 9: lost}),
                ("neither flagged", [(bc, "14T08", None, ""), (bc, "14T09", None, "")], {})):
            for turn in (1, -1):
                with self.subTest(why, turn=turn):
                    pid = self.profile({"events": [self.VISIT]}, self.fhir(*results[::turn]))
                    x, = records.assemble(self.db, pid)["labs"]
                    self.assertEqual({int(x["txt"][int(n)][0][11:13]): m for n, m in (x.get("txtFlags") or {}).items()}, want)
                    s, text = self.build(pid)
                    flagged = [m for m in want.values() if "unknown" not in m]
                    self.assertEqual([r["flag"] for r in s["out_of_range"]], ["Flagged"] if flagged else [])
                    self.assertEqual("not judged here" in text, any("unknown" in m for m in want.values()))
                    self.assertEqual("No results since then are outside" in text, not want)
                    if flagged:   # a range that can't be told is said so, never as one its report didn't give
                        rng = max(want.items())[1]
                        self.assertEqual(("not known" in text, "not given" in text), (rng == lost, rng == a), text)
                        self.assertEqual(bool(s["out_of_range"][0].get("range_unknown")), rng == lost)
        # one result with two rows on its day: as both flag it, else not known (a row may be another's, brought again without its result)
        for flags, want in (("AA", [("Culture", "Flagged")]), (("", "A"), [])):
            got, text = self.said_by([("Culture", "2026-12-14T08:00:00", "Growth")], *(self.report(n, f"2026-12-14T{n + 7:02}:00:00", ["Culture", "Growth", "", "", f])
                                                                                     for n, f in enumerate(flags, 1)))
            self.assertEqual((got, "not judged here" in text), (want, not want))

    def test_a_row_brought_again_in_a_second_upload_gives_no_new_result_its_flag(self):
        """The second file's report holds a result already here and a new one: the first isn't saved twice, its row comes with the report."""
        from server import preview
        from server.importers import ccda, fhir

        def fhir_file(obs, reports):   # obs: [(id, day and hour, flag)]; reports: [(id, day and hour, ids)]
            at = "2026-12-{}:00:00Z".format
            rs = [{"resourceType": "Observation", "id": i, "status": "final", "effectiveDateTime": at(t), "valueString": "Growth",
                   "code": {"text": "Blood culture", "coding": [{"system": "http://loinc.org", "code": "600-7"}]}, "category": [{"coding": [{"code": "laboratory"}]}],
                   **({"interpretation": [{"coding": [{"code": f}]}]} if f else {})} for i, t, f in obs]
            rs += [{"resourceType": "DiagnosticReport", "id": i, "status": "final", "code": {"text": "Blood culture"}, "effectiveDateTime": at(t),
                    "result": [{"reference": f"Observation/{x}"} for x in ids]} for i, t, ids in reports]
            return fhir, "again.json", json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": x} for x in rs]})

        def ccda_file(*organizers):   # each (id, [(hour, flag)])
            one = lambda h, f: (f'<component><observation classCode="OBS" moodCode="EVN"><code code="600-7" codeSystem="2.16.840.1.113883.6.1" displayName="Blood culture"/>'   # noqa: E731
                                f'<statusCode code="completed"/><effectiveTime value="20261214{h}0000"/><value xsi:type="ST">Growth</value>'
                                + (f'<interpretationCode code="{f}" codeSystem="2.16.840.1.113883.5.83"/>' if f else "") + "</observation></component>")
            orgs = "".join(f'<entry><organizer classCode="BATTERY" moodCode="EVN"><id root="2.16.840.1.113883.19.5.7" extension="{i}"/>'
                           f'<code code="600-7" codeSystem="2.16.840.1.113883.6.1" displayName="Blood culture"/><statusCode code="completed"/>'
                           f'<effectiveTime value="20261214{obs[0][0]}0000"/>{"".join(one(*o) for o in obs)}</organizer></entry>' for i, obs in organizers)
            return ccda, "again.xml", ('<?xml version="1.0" encoding="UTF-8"?><ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                                       '<typeId root="2.16.840.1.113883.1.3" extension="POCD_HD000040"/><id root="2.16.840.1.113883.19.5" extension="doc-1"/>'
                                       '<code code="34133-9" codeSystem="2.16.840.1.113883.6.1"/><effectiveTime value="20261214"/><component><structuredBody><component>'
                                       '<section><code code="30954-2" codeSystem="2.16.840.1.113883.6.1"/><title>Results</title>'
                                       f'{orgs}</section></component></structuredBody></component></ClinicalDocument>')
        a, unknown = {"flag": "A", "range": ""}, {"unknown": 1}
        p = ("p", "14T08", ["a"])
        for name, build, later in (
                ("FHIR, one day", lambda x, y, t: (fhir_file([("a", "14T08", x)], [p]), fhir_file([("a", "14T08", x), ("b", t, y)], [p, ("r", t, ["a", "b"])])), "14T10"),
                ("FHIR, a day later", lambda x, y, t: (fhir_file([("a", "14T08", x)], [p]), fhir_file([("a", "14T08", x), ("b", t, y)], [p, ("r", t, ["a", "b"])])), "15T10"),
                ("FHIR, first in no report", lambda x, y, t: (fhir_file([("a", "14T08", x)], []), fhir_file([("a", "14T08", x), ("b", t, y)], [("r", t, ["a", "b"])])), "14T10"),
                ("C-CDA", lambda x, y, t: (ccda_file(("p", [("08", x)])), ccda_file(("r", [("08", x), ("10", y)]))), "14T10")):
            for x, y, want in (("A", "", unknown), ("", "A", unknown), ("A", "A", a), ("", "", None)):
                with self.subTest(name, first=x, new=y):
                    pid = self.profile({"events": [self.VISIT]})
                    for mod, path, body in build(x, y, later):
                        full = os.path.join(TMP, path)
                        with open(full, "w", encoding="utf-8") as f:
                            f.write(body)
                        data = mod.parse({path: full})["data"]
                        with dbm.transaction(self.db):
                            records.store(self.db, pid, preview.trim(data, preview.find(self.db, pid, mod.NAME, data)), "upload", fmt=mod.NAME)
                    got = {(s["imp"], t[8:13]): (s.get("txtFlags") or {}).get(str(n)) for s in records.assemble(self.db, pid)["labs"] for n, (t, _) in enumerate(s["txt"])}
                    self.assertEqual([m for _, m in sorted(got.items(), key=lambda q: q[0])], [a if x else None, want], got)
                    s, text = self.build(pid)
                    self.assertEqual((len(s["out_of_range"]), "not judged here" in text), (1 if x or want == a else 0, want == unknown))

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, as test_share_links' (in CI a missing node fails)
    def test_the_page_says_a_range_not_known_apart_from_one_not_given(self):
        from pagejs import page_js
        page = ("var stub = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => '' : stub, apply: () => stub, set: () => true});"
                "$ = () => stub; document = stub; var window = stub, MutationObserver = stub, ResizeObserver = stub, CFG = {units: {}};")
        self.assertEqual(page_js("[{range: 'No growth'}, {range: ''}, {range: '', range_unknown: true}].map(sumRange)", ["ranges.js", "summary.js"], page),
                         ["No growth", "not given", "not known"])

    def test_a_word_result_never_takes_another_tests_row(self):
        d, hcv, shown = "2026-12-14T08:00:00", "Hepatitis C Virus Antibody", "Hepatitis C antibody"   # (its name in the records, and as Sanguity says it)
        row = self.report(1, d, ["HEP C AB", "Reactive", "", "", "A"])
        for why, texts, reports in (
                ("a series has the row's name", [(hcv, d, "Reactive"), ("HEP C AB", "2026-12-01T08:00:00", "Nonreactive")], [row]),
                ("another result could be the row's", [(hcv, d, "Reactive"), ("Syphilis screen", d, "Reactive")], [row]),
                ("two rows it could be", [(hcv, d, "Reactive")], [row, self.report(2, d, ["RPR", "Reactive", "", "", ""])]),
                ("a result of the day before has no row left that day", [("RPR", "2026-12-13T08:00:00", "Reactive"), ("RPR", "2026-12-13T09:00:00", "Reactive"),
                                                                         (hcv, d, "Reactive")], [row, self.report(2, "2026-12-13", ["RPR", "Reactive", "", "", ""])]),
                ("another day's row", [(hcv, "2026-12-13T08:00:00", "Reactive")], [row])):
            with self.subTest(why):
                got, text = self.said_by(texts, *reports)
                self.assertEqual(got, [])
                self.assertIn(shown, text[text.index("on their own report."):text.index("given in words, not judged here")])
        # the row's test is known from another import
        pid = self.profile({"events": [self.VISIT], "labs": [{"name": "HEP C AB", "unit": "", "panel": "", "pts": [], "txt": [["2026-10-01T08:00:00", "Nonreactive"]]}]},
                           {"events": [row[0]], "details": {"1": row[1]}, "labs": [{"name": hcv, "unit": "", "panel": "", "pts": [], "txt": [[d, "Reactive"]]}]})
        s, _ = self.build(pid)
        self.assertEqual((s["out_of_range"], s["not_judged"]), ([], [shown]))

    def test_word_results_whose_flag_cant_be_told_are_named(self):
        d = "2026-12-14T08:00:00"
        flu = self.report(1, d, ["Influenza A", "Positive", "", "", "A"])
        got, text = self.said_by([("Rh Factor", d, "Positive"), ("Influenza A", d, "Positive")], flu)
        self.assertEqual(got, [("Influenza A", "Flagged")])
        self.assertIn("Rh Factor: given in words, not judged here.", text)
        got, text = self.said_by([("Rh Factor", d, "Positive")])
        self.assertEqual(got, [])
        self.assertIn("No results given in numbers since then are outside the reference range on their own report. Rh Factor: given in words, not judged here.", text)
        self.assertNotIn("No results since then are outside", text)
        two = self.report(1, "2026-12-13", ["Culture", "Growth", "", "", "A"]), self.report(2, "2026-12-12", ["Culture", "Growth", "", "", ""])
        self.assertIn("Culture: given in words, not judged here", self.said_by([("Culture", d, "Growth")], *two)[1], "two reports of it, which one unknown")
        _, text = self.said_by([(f"Marker {x}", d, "Seen") for x in "EDCBA"])
        self.assertIn("Marker A, Marker B, Marker C and 2 more: given in words, not judged here.", text)

    def test_a_newer_result_in_words_is_a_trends_now(self):
        """Never an older number, whichever side of the last visit's day it's on."""
        w = self.words("Detected", "A", name="Hepatitis C RNA")
        w["labs"][0].update(unit="IU/mL", pts=[["2026-11-20T08:00:00", 12, 0, 15, ""]])
        s, text = self.build(self.profile({"events": [self.VISIT]}, w), labs=["Hepatitis C RNA"])
        r = s["trends"][0]
        self.assertEqual((r["now"]["value"], r["now"]["date"], r["now"]["flag"], r["change"], r["since"]), ("Detected", "2026-12-15", "Flagged", None, 2))
        w["labs"][0]["pts"] = [["2026-12-16T08:00:00", 12, 0, 15, ""]]
        s, _ = self.build(self.profile({"events": [self.VISIT]}, w), labs=["Hepatitis C RNA"])
        self.assertEqual((s["trends"][0]["now"]["value"], s["trends"][0]["now"]["date"]), ("12", "2026-12-16"), "a newer number is")

    def test_results_of_one_day_are_in_the_persons_own_time(self):
        self.zone("America/Los_Angeles")
        for a in ("2026-12-15T20:00:00", "2026-12-15T20:00:00-08:00"):   # after 17:00 there, written 01:00Z the next day
            pid = self.profile({"events": [self.VISIT], "labs": [{**self.K, "pts": [[a, 5.9, 3.5, 5.1, "H"], ["2026-12-16T01:00:00Z", 4.0, 3.5, 5.1, ""]]}]})
            self.assertEqual(self.build(pid, labs=["Potassium"])[0]["trends"][0]["now"]["value"], "5.9", a)

    def test_a_trend_with_only_words_since_says_them(self):
        pid = self.profile({"events": [self.VISIT], "labs": [{**self.K, "pts": [["2026-11-01T08:00:00", 4.1, 3.5, 5.1, ""]]}]},
                           self.words("Hemolyzed", "", name="Potassium", rng=""))
        s, text = self.build(pid, labs=["Potassium"])
        self.assertEqual((s["trends"][0]["now"]["value"], s["trends"][0]["since"], s["trends"][0]["change"]), ("Hemolyzed", 1, None))
        self.assertNotIn("no new result", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
