#!/usr/bin/env python3
"""A PDF of one day's lab results (#1258; server/labday.py, the route in server/routes_summary.py): every result of the
day with its value, unit, range (saying which: its report's or one from settings) and flag in words; the person's name
and birth date, the lab and who ordered it; a history chart for each lab ticked or added, over the span chosen, up to
that day only; the units this person chose (converted, the reported value beside it); a day with no flagged result; a
lab with a single result; the same day from two imports once; who may make one (owners, editors and viewers; someone
the profile isn't shared with gets a 404; a share link can't); nothing kept (no file), one log line with no lab or value. The PDF's text read
back with pypdf, as tests/test_summary.py does. Fictional data only.

  python3 tests/test_lab_day_pdf.py
"""
import io, json, os, re, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-labday-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config", "profiles"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402
from pypdf import PdfReader   # noqa: E402

from server import accounts, crypto, db as dbm, labday, main, pdfdoc, profiles as prof, records, summary   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle",
      "zed": "a stranger to every profile"}
DAY, CALM = "2025-06-10", "2025-01-05"   # the lab day; a day with nothing flagged


def at(day, hour=8):
    return f"{day}T{hour:02d}:30:00"


CLINIC = {
    "built": "2025-10-01T09:00:00", "source": "fictional",
    "events": [{"id": 10, "t": at(DAY), "k": "lab", "title": "Lab day"},
               {"id": 11, "t": at(DAY), "k": "labitem", "title": "Basic metabolic panel"},
               {"id": 12, "t": at(CALM), "k": "labitem", "title": "CBC"}],
    "details": {"10": {"type": "labday", "ids": [11]},
                "11": {"type": "result", "lab": "Maple Street Lab", "provider": "Dr. Rowan Vale", "rows": []},
                "12": {"type": "result", "lab": "Maple Street Lab", "provider": "Dr. Rowan Vale", "rows": []}},
    "labs": [
        {"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "txt": [],
         "pts": [[at("2019-01-15"), 13.5, 12.0, 15.5, "", "13.5"], [at("2024-01-10"), 12.4, 12.0, 15.5, "", "12.4"],
                 [at(CALM), 12.2, 12.0, 15.5, "", "12.2"], [at(DAY), 11.4, 12.0, 15.5, "L", "11.4"],
                 [at("2025-09-01"), 12.8, 12.0, 15.5, "", "12.8"]]},   # after the day: never on its chart
        {"name": "Glucose", "unit": "mg/dL", "panel": "BMP", "txt": [],
         "pts": [[at("2024-12-01"), 95, 70, 99, "", "95"], [at(DAY), 126, 70, 99, "H", "126"]]},
        {"name": "Sodium, Blood", "unit": "mmol/L", "panel": "BMP", "txt": [], "pts": [[at(DAY), 140, 135, 145, "", "140"]]},
        # in SI, its range is 0.658–0.905 mmol/L, printed as stored (not rounded to 0.66–0.91)
        {"name": "Magnesium", "unit": "mg/dL", "panel": "BMP", "txt": [], "pts": [[at(DAY), 1.9, 1.6, 2.2, "", "1.9"]]},
        # no range on its report: judged against the one set in Labs and ranges
        {"name": "Potassium", "unit": "mmol/L", "panel": "BMP", "txt": [], "pts": [[at(DAY), 5.6, None, None, "", "5.6"]]},
        # a single result, ever: above its report's range, with no flag given
        {"name": "Ferritin", "unit": "ng/mL", "panel": "Iron", "txt": [], "pts": [[at(DAY), 210, 20, 200, "", "210"]]},
        {"name": "Vitamin D, 25-OH", "unit": "ng/mL", "panel": "", "txt": [],
         "pts": [[at("2023-03-01"), 22, 30, 100, "L", "22"], [at("2025-03-01"), 34, 30, 100, "", "34"]]},
        {"name": "TSH", "unit": "mIU/L", "panel": "", "txt": [], "pts": [[at("2018-05-01"), 2.0, 0.4, 4.0, "", "2.0"]]},
        # drawn at 9 pm in Chicago, kept in UTC (an import's "Z"): the evening before's in America/Chicago
        {"name": "Phosphorus", "unit": "mg/dL", "panel": "", "txt": [],
         "pts": [["2026-06-11T02:00:00+00:00", 3.1, 2.5, 4.5, "", "3.1"]]},
    ],
    "costs": [], "upcoming": [],
}
# a second import giving the same day: the sodium again (one result), and a CRP of its own
OUTSIDE = {"events": [{"id": 1, "t": at(DAY, 9), "k": "labitem", "title": "CRP"}],
           "details": {"1": {"type": "result", "lab": "Harbor Outside Lab", "provider": "", "rows": []}}, "costs": [],
           "labs": [{"name": "Sodium, Blood", "unit": "mmol/L", "panel": "BMP", "txt": [], "pts": [[at(DAY), 140, 135, 145, "", "140"]]},
                    {"name": "CRP", "unit": "mg/L", "panel": "", "txt": [], "pts": [[at(DAY, 9), 3.0, None, 5.0, "", "3.0"]]}]}
# a third import of the day whose lab event the person hid by hand (#950): its zinc on no lab day, so in no day's table
HIDDEN = {"events": [{"id": 1, "t": at(DAY, 10), "k": "labitem", "title": "Zinc, sent out"}],
          "details": {"1": {"type": "result", "lab": "Faraway Lab", "provider": "", "rows": [["Zinc", "88", "ug/dL", "60-120", ""]]}},
          "costs": [], "labs": [{"name": "Zinc", "unit": "ug/dL", "panel": "", "txt": [], "pts": [[at(DAY, 10), 88, 60, 120, "", "88"]]}]}
POTASSIUM_RANGE = {"lab": "Potassium", "unit": "mmol/L", "sex": "any", "ageFrom": None, "ageTo": None, "low": 3.5, "high": 5.1}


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


class LabDayPdf(unittest.TestCase):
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
            records.store(db, cls.pid, OUTSIDE, "upload", fmt="fhir")
            records.store(db, cls.pid, HIDDEN, "upload", fmt="fhir")
        zinc = next(e["id"] for e in records.assemble(db, cls.pid)["events"] if e.get("title") == "Zinc, sent out")
        db.close()
        cls.c = {}
        for n in PW:
            c = client()
            r = c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c
        r = cls.c["robin"].post(f"/api/profiles/{cls.pid}/edits", json={"event": zinc, "action": "hide"}, headers=H)
        assert r.status_code == 201, r.text
        r = cls.c["robin"].put(f"/api/profiles/{cls.pid}/person", json={"birthDate": "1980-04-30"}, headers=H)
        assert r.status_code == 200, r.text
        r = cls.c["robin"].put(f"/api/profiles/{cls.pid}/settings/ranges.overrides", json={"value": [POTASSIUM_RANGE]}, headers=H)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    def post(self, who="robin", **kw):
        return self.c[who].post(f"/api/profiles/{self.pid}/summary/lab-day", json={"day": DAY, **kw}, headers=H)

    def pdf(self, who="robin", **kw):
        r = self.post(who, **kw)
        self.assertEqual(r.status_code, 200, r.text[:300])
        return text_of(r.content)[1]

    def build(self, **kw):
        db = dbm.connect()
        try:
            return labday.build(db, self.pid, self.uid["robin"], "Robin (fictional)", {"day": DAY, **kw})
        finally:
            db.close()

    def test_the_days_results(self):
        r = self.post(charts=["Hemoglobin", "Glucose", "Ferritin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertEqual(r.headers["content-disposition"], f'attachment; filename="lab-results-Robin-fictional-{DAY}.pdf"')
        self.assertEqual(r.headers["cache-control"], "no-store")
        t = text_of(r.content)[1]
        flat = " ".join(t.split())
        for words in ("Lab results", "Robin (fictional)", "born Apr 30, 1980", "Day: Jun 10, 2025",
                      "Lab: Maple Street Lab; Harbor Outside Lab", "Ordered by: Dr. Rowan Vale", "Results of Jun 10, 2025 (7)",
                      "isn't medical advice", "Page 1 of"):
            self.assertIn(words, flat)
        # every result of the day, from both imports, the sodium once: value and unit, flag in words, its range
        self.assertRegex(flat, r"Hemoglobin 11\.4 g/dL Low 12–15\.5")
        self.assertRegex(flat, r"Glucose 126 mg/dL High 70–99")
        self.assertRegex(flat, r"Ferritin 210 ng/mL High 20–200")   # worked out against its report's range
        self.assertRegex(flat, r"Potassium 5\.6 mmol/L High 3\.5–5\.1 \(settings\)")   # its report gave none
        self.assertRegex(flat, r"CRP 3\.0 mg/L <= 5")   # (≤ written "<=" in the PDF's fonts)
        self.assertEqual(len(re.findall(r"Sodium 140 mmol/L", flat)), 1, "the same result from two imports once")
        self.assertIn("(settings): a range from settings", flat)
        self.assertNotIn("Vitamin D", flat, "nothing of a lab not drawn that day unless it's added")
        s = self.build()
        self.assertEqual([(x["label"], x["flag"]) for x in s["results"]],
                         [("CRP", None), ("Ferritin", "High"), ("Glucose", "High"), ("Hemoglobin", "Low"), ("Magnesium", None), ("Potassium", "High"),
                          ("Sodium", None)])
        self.assertEqual([x["own"] for x in s["results"]][:6], ["report range"] * 5 + ["settings range"])

    def test_labs_by_sanguitys_names(self):   # #1332
        """each lab by the name the pages show it by, in the table, its chart and its "No results of": the user's
        (Settings → Names; the record's own name given as one: that name), else Sanguity's, else the record's"""
        c, path = self.c["robin"], f"/api/profiles/{self.pid}/settings/labNicknames"
        try:
            for nick, want in (({"Fictional Marker Q": "Marker Q"}, "Sodium"), ({"Sodium, Blood": "Natrium (fictional)"}, "Natrium (fictional)"),
                               ({"Sodium, Blood": "Sodium, Blood"}, "Sodium, Blood")):
                r = c.put(path, json={"value": nick}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                s = self.build(charts=["Sodium, Blood"])
                self.assertEqual(([x["label"] for x in s["results"] if x["name"] == "Sodium, Blood"], [x["label"] for x in s["charts"]]),
                                 ([want], [want]), nick)
                self.assertIn(f"{want} (mmol/L)", " ".join(self.pdf(charts=["Sodium, Blood"]).split()))
        finally:
            c.delete(path, headers=H)

    def test_a_hidden_lab_event(self):
        s = self.build(more=["Zinc"])
        self.assertNotIn("Zinc", [r["name"] for r in s["results"]], "its lab event hidden by hand: on no lab day, as its drawer")
        self.assertEqual([p[0] for p in s["charts"][0]["spark"]], [DAY], "charted still, as Labs shows it")

    def test_charts_span_and_added_labs(self):
        s = self.build(charts=["Hemoglobin", "Ferritin"], more=["Vitamin D, 25-OH", "TSH"], span="1y")
        days = {c["name"]: [p[0] for p in c["spark"]] for c in s["charts"]}
        self.assertEqual(days["Hemoglobin"], [CALM, DAY], "a year back, up to the day: never after it")
        self.assertEqual(days["Ferritin"], [DAY], "a lab with a single result is charted")
        self.assertEqual(days["Vitamin D, 25-OH"], ["2025-03-01"])
        self.assertEqual(s["missing"], ["TSH"])
        self.assertEqual([c["added"] for c in s["charts"]], [False, False, True])
        everything = self.build(charts=["Hemoglobin"], more=["TSH"], span="all")
        self.assertEqual([p[0] for p in everything["charts"][0]["spark"]], ["2019-01-15", "2024-01-10", CALM, DAY])
        self.assertEqual(everything["missing"], [])
        self.assertEqual([p[0] for p in self.build(charts=["Hemoglobin"])["charts"][0]["spark"]], ["2024-01-10", CALM, DAY],
                         "two years by default")
        self.assertEqual([p[0] for p in self.build(charts=["Hemoglobin"], span="6m")["charts"][0]["spark"]], [CALM, DAY])
        self.assertEqual([p[0] for p in self.build(charts=["Hemoglobin"], span="5y")["charts"][0]["spark"]][0], "2024-01-10")
        flat = " ".join(self.pdf(charts=["Hemoglobin", "Ferritin"], more=["Vitamin D, 25-OH", "TSH"], span="1y").split())
        self.assertIn("History, 1 year to Jun 10, 2025 (3)", flat)
        for words in ("Hemoglobin (g/dL)", "Ferritin (ng/mL)", "Vitamin D, 25-OH (ng/mL)", "No results of TSH in this span.",
                      "Charts: each result from Jun 10, 2024 to Jun 10, 2025, the dashed line that day",
                      "a red triangle pointing up or down", "on report"):
            self.assertIn(words, flat)
        self.assertNotIn("History", " ".join(self.pdf().split()), "no charts unless asked for")
        # an added lab last drawn before the day: its chart runs to the day's dashed line, and says that day at its right end
        flat = " ".join(self.pdf(more=["Vitamin D, 25-OH"], span="5y").split())
        self.assertRegex(flat, r"Vitamin D, 25-OH \(ng/mL\) .* Mar 1, 2023 Jun 10, 2025 Charts:", "the first result's day and the day's")
        self.assertNotIn("Mar 1, 2025", flat, "not the last result's, under the dashed line")

    def test_the_band_label_clear_of_the_days_line(self):
        calls = []

        class Page:   # a page that notes what's drawn on it
            def __init__(self, page):
                self.page = page

            def __getattr__(self, name):
                def draw(*a, **k):
                    calls.append((name, a, k))
                    return getattr(self.page, name)(*a, **k)
                return draw

        row = {"spark": [["2024-01-10", 12.4, None, 12.0, 15.5, None, "12.4", ""], [DAY, 11.4, "Low", 12.0, 15.5, None, "11.4", ""]]}
        summary._chart(Page(pdfdoc.Document(title="t").page()), row, ["Hemoglobin (g/dL)"], 46, 700, 250, labday.CHART_H, DAY, labday.stored)
        line = next(a[0] for n, a, k in calls if n == "line" and k.get("dash"))
        label = next(a[0] for n, a, k in calls if n == "text_right" and "on report" in a[2])
        self.assertLessEqual(label, line - 2.9, "the band's words end left of the day's dashed line, not through it")

    def test_in_this_persons_units(self):
        c = self.c["robin"]
        c.put("/api/settings/user/units", json={"value": {"lab": "si"}}, headers=H)
        try:
            flat = " ".join(self.pdf(charts=["Glucose", "Magnesium"]).split())
            self.assertRegex(flat, r"Magnesium 0\.782 mmol/L \(reported 1\.9 mg/dL\) 0\.658–0\.905 ", "its range as stored")
            self.assertIn("0.658–0.905 on report", flat, "the chart's band said as stored too")
            self.assertRegex(flat, r"Glucose 6\.99 mmol/L \(reported 126 mg/dL\) High 3\.89–5\.5 ")
            self.assertRegex(flat, r"Hemoglobin 114 g/L \(reported 11\.4 g/dL\) Low 120–155")
            self.assertIn("Glucose (mmol/L)", flat)
            self.assertIn("Reported: the value as its report gave it", flat)
            self.assertRegex(flat, r"Sodium 140 mmol/L 135–145", "one with no conversion as reported")
        finally:
            c.put("/api/settings/user/units", json={"value": {}}, headers=H)
        self.assertRegex(" ".join(self.pdf(who="kim").split()), r"Glucose 126 mg/dL High", "each person's own units")

    def test_a_day_with_nothing_flagged(self):
        r = self.post(day=CALM, charts=["Hemoglobin"])
        self.assertEqual(r.status_code, 200, r.text)
        flat = " ".join(text_of(r.content)[1].split())
        self.assertIn("Results of Jan 5, 2025 (1)", flat)
        self.assertRegex(flat, r"Hemoglobin 12\.2 g/dL 12–15\.5")
        self.assertNotRegex(flat, r"\d (High|Low) ")
        self.assertIn("History, 2 years to Jan 5, 2025 (1)", flat)

    def test_a_far_date_is_no_500(self):   # a placeholder date (9999-12-31) can't be moved into a zone: left out, not a 500
        db = dbm.connect()
        pid = prof.create_profile(db, "Far dates (fictional)", owner_id=self.uid["robin"])
        far = {"events": [{"id": 1, "t": t, "k": "labitem", "title": "Far"} for t in ("9999-12-31T23:59:59Z", "0001-01-01T00:30:00+01:00")],
               "details": {}, "costs": [], "upcoming": [],
               "labs": [{"name": "Sodium, Blood", "unit": "mmol/L", "panel": "BMP", "txt": [],
                         "pts": [["9999-12-31T23:59:59Z", 140, 135, 145, "", "140"], [at(DAY), 139, 135, 145, "", "139"]]}]}
        with dbm.transaction(db):
            records.store(db, pid, far, "dataset")
        db.close()
        c = self.c["robin"]
        c.put("/api/settings/user/dates.timeZone", json={"value": "Europe/Berlin"}, headers=H)
        try:
            for kw in ({}, {"span": "all"}):
                r = c.post(f"/api/profiles/{pid}/summary/lab-day", json={"day": DAY, "charts": ["Sodium, Blood"], **kw}, headers=H)
                self.assertEqual(r.status_code, 200, r.text[:300])
        finally:
            c.put("/api/settings/user/dates.timeZone", json={"value": ""}, headers=H)

    def _own_profile(self, data):
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Odd records (fictional)", owner_id=self.uid["robin"])
            with dbm.transaction(db):
                records.store(db, pid, data, "dataset")
        finally:
            db.close()
        return pid

    def test_odd_records_are_no_500(self):   # an imported file's dates, numbers and shapes: the PDF is made or refused in words
        lab = lambda d, v, lo=None, hi=None: {"name": "Glucose, Blood", "unit": "mmol/L", "panel": "", "txt": [],
                                              "pts": [[d + "T08:00:00", v, lo, hi, "", str(v)]]}
        cases = {
            "year 1": ("0001-01-01", {"events": [{"id": 1, "t": "0001-01-01", "k": "labitem", "title": "Glucose"}], "details": {},
                                       "costs": [], "upcoming": [], "labs": [lab("0001-01-01", 5.0, 3.9, 5.5)]}),
            "huge value": (DAY, {"events": [], "details": {}, "costs": [], "upcoming": [],
                                  "labs": [lab(DAY, 1e308, 0, 1e308)]}),
            "ids not a list": (DAY, {"events": [{"id": 1, "t": at(DAY), "k": "labitem", "title": "Glucose"},
                                                 {"id": 2, "t": at(DAY), "k": "labitem", "title": "Glucose"}],
                                      "details": {"1": {"type": "labday", "ids": 7}, "2": {"type": "labday", "ids": ["3"]}, "3": "text"},
                                      "costs": [], "upcoming": [], "labs": [lab(DAY, 5.0, 3.9, 5.5)]}),
        }
        c = self.c["robin"]
        c.put("/api/settings/user/units", json={"value": {"lab": "conventional"}}, headers=H)
        try:
            for name, (day, data) in cases.items():
                pid = self._own_profile(data)
                r = c.post(f"/api/profiles/{pid}/summary/lab-day", json={"day": day}, headers=H)
                self.assertEqual(r.status_code, 200, name + ": " + r.text[:200])
        finally:
            c.put("/api/settings/user/units", json={"value": {}}, headers=H)

    def test_the_persons_day(self):
        c = self.c["robin"]
        c.put("/api/settings/user/dates.timeZone", json={"value": "America/Chicago"}, headers=H)
        try:
            r = self.post(day="2026-06-10")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertRegex(" ".join(text_of(r.content)[1].split()), r"Phosphorus 3\.1 mg/dL 2\.5–4\.5",
                             "a result at 02:00 UTC is the evening before's in Chicago, as its drawer says")
            self.assertEqual(self.post(day="2026-06-11").status_code, 400, "and not the next day's")
        finally:
            c.put("/api/settings/user/dates.timeZone", json={"value": ""}, headers=H)

    def test_refused(self):
        for body, words in (({"day": "2025-06-11"}, "no lab results on that day"), ({"day": "June 10"}, "must be a date"),
                            ({"day": "2025-02-30"}, "must be a date"), ({"span": "3y"}, "span must be"),
                            ({"more": ["Unobtainium"]}, "no lab called “Unobtainium”"), ({"more": ["X"] * 21}, "")):
            r = self.c["robin"].post(f"/api/profiles/{self.pid}/summary/lab-day", json={"day": DAY, **body}, headers=H)
            self.assertIn(r.status_code, (400, 422), body)
            self.assertIn(words, r.text, body)

    def test_who_may_make_one(self):
        for who in ("robin", "lee", "kim"):   # owners, editors and viewers: it only reads
            self.assertEqual(self.post(who).status_code, 200, who)
        self.assertEqual(self.post("zed").status_code, 404, "not shared with them")
        self.assertEqual(client().post(f"/api/profiles/{self.pid}/summary/lab-day", json={"day": DAY}, headers=H).status_code, 401)
        # a share link is no session: its token gets nothing here, in the body or as a header
        link = self.c["robin"].post(f"/api/profiles/{self.pid}/links", json={"sections": ["results"]}, headers=H)
        self.assertEqual(link.status_code, 200, link.text)
        token = link.json()["path"].split("#", 1)[1]
        anon = client()
        r = anon.post(f"/api/profiles/{self.pid}/summary/lab-day", json={"day": DAY, "token": token},
                      headers={**H, "Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 401)
        self.assertNotEqual(r.headers.get("content-type"), "application/pdf")

    def test_what_the_pdf_cannot_print_is_said(self):
        """check: which lines the PDF's fonts can't show, for the page to say with the download; no PDF made, none logged."""
        pid = prof.create_profile(db := dbm.connect(), "Oda (fictional)", owner_id=db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0])
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "problems": [], "labs": [
                {"name": "Витамин D", "unit": "ng/mL", "pts": [[at(DAY), 18, 30, 100, "L"]]}, {"name": "Sodium", "unit": "mmol/L", "pts": [[at(DAY), 140, 135, 145, ""]]}]},
                "upload", fmt="fhir")
        logged = db.execute("SELECT COUNT(*) FROM activity").fetchone()[0]
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/lab-day", json={"day": DAY, "check": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        (line,) = r.json()["pdfLines"]
        self.assertEqual((line["text"], line["prints"]), ("Витамин D", "??????? D"))
        self.assertEqual(self.post(check=True).json(), {"pdfChanged": [], "pdfLines": [], "pdfMore": 0})
        self.assertEqual(db.execute("SELECT COUNT(*) FROM activity").fetchone()[0], logged)
        self.assertEqual(client().post(f"/api/profiles/{pid}/summary/lab-day", json={"day": DAY, "check": True}, headers=H).status_code, 401)
        self.assertEqual(self.c["zed"].post(f"/api/profiles/{pid}/summary/lab-day", json={"day": DAY, "check": True}, headers=H).status_code, 404)
        db.close()

    def test_nothing_kept(self):
        db = dbm.connect()
        logged = db.execute("SELECT COUNT(*) FROM activity").fetchone()[0]
        before = files_under(TMP)
        self.assertEqual(self.post(charts=["Hemoglobin"], more=["Vitamin D, 25-OH"]).status_code, 200)
        rows = db.execute("SELECT action, detail FROM activity ORDER BY id").fetchall()[logged:]
        self.assertEqual([(k, json.loads(crypto.dec(d))) for k, d in rows],
                         [("summary", {"kind": "lab-day", "day": DAY, "results": 7, "charts": 2, "span": "2y"})],
                         "one log line: the day, the counts and the span, never a lab's name or a value")
        db.close()
        after = files_under(TMP)
        self.assertEqual(set(after) - set(before), set(), "no file written")
        self.assertFalse([p for p in after if p.endswith(".pdf")])


if __name__ == "__main__":
    unittest.main(verbosity=1)
