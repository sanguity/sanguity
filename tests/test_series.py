#!/usr/bin/env python3
"""One person's lab series, ready to show (server/series.py), against the page's own code: www/js's storeRecords run in
node on the same records and settings, then what Labs reads from its series. For every made-up sample (the importers'
fixtures, tools/make_samples.py), the ten-year fixture of the performance tests and made-up records with a case for each
rule: in each choice of units, in three time zones, with ranges of the person's own by sex and age, corrected days, a
result said the same and two said not, joined units and nicknames. Every series' name, its name and code in the records,
its panel, unit and place in the list, and each result's instant, day, value, words, range, flag, place in its range,
source, whether it's new, the places it's printed to and what was reported where that's in another unit.

Then: a reading's day in New York and Tokyo; numbers and times as JavaScript writes and reads them; a lab's key; what's
kept, and till when; how long ten years take. Fictional data only.

  python3 tests/test_series.py
"""
import datetime, itertools, json, os, random, re, shutil, subprocess, sys, tempfile, time, unittest, zoneinfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-series-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "config", "profiles"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "tools")]

from fastapi.testclient import TestClient   # noqa: E402

import make_samples   # noqa: E402
from pagejs import page_js   # noqa: E402
from server import accounts, db as dbm, importers, labmap, latest_seen, main, phone, profiles as prof, records, series, settings, unitchoices, units   # noqa: E402

H = {"X-Sanguity": "1"}
PW = "harbour lantern pebble crow"
END = "2026-11-15"   # the ten-year fixture's last day, as tests/test_performance.py has it
TODAY = datetime.date(2026, 12, 20)
WAYS = [("reported", "America/New_York"), ("conventional", ""), ("si", "Asia/Tokyo")]   # "": this machine's zone
JS = os.path.join(ROOT, "www", "js")


def js(name):
    with open(os.path.join(JS, name), encoding="utf-8") as f:
        return f.read()


def taken(name, pattern):
    """A piece of a page's script whose whole file draws the page as it loads, word for word."""
    return re.search(pattern, js(name), re.S | re.M).group(0) + "\n"


# what the page has around storeRecords: its globals, and the parts of the records that aren't labs left alone
AROUND = """var DAY = 864e5, CFG = {}, ltSeen = null, EV, STAYS, SERIES = [], byId, WATCH = null, STEPS, CYCLE = [], YEARS, H, G, booted = false, state = {},
  STORE_PARTS = [], DETAILS_GOT = new Map(), DETAILS_MISSED = new Map(), storeChanged = () => {}, journalLoad = () => {}, medsLoad = () => {},
  medLogLoad = () => {}, storeSpan = () => {}, labDayWords = () => {}, el = (tag, attrs, ...kids) => ({tag, attrs, kids}), renameButton = () => null;
document.querySelector = () => null; document.body = document.documentElement = {};
"""
FILES = ["dates.js", "util-app.js", "person.js", "ranges.js", "sources.js", "same.js", "units.js"]
READ = """applyUnitsToRows = () => {};   // the drawer's rows, not Labs'
function shown(run) {
  useDates(run.zone, "mdy"); CFG = run.cfg; ltSeen = {new: new Set(run.new)};
  storeRecords(JSON.parse(PAGES[run.page]));
  const labs = SERIES.filter(s => !s.watch), panel = new Map(labGroups(labs).flatMap(g => g.labs.map(s => [s, g.panel])));
  const src = t => [...new Set(t.replace(/, imported .*?(?= \\(same result\\)|; |$)/g, "").split("; "))].join("; ");
  return labs.map(s => ({name: nice(s.name), rec: s.name, code: String(s.loinc || (/^loinc:([\\w-]+)/.exec(s.key || "") || [])[1] || "").trim(), panel: panel.get(s), unit: s.unit ?? "", pts: s.pts.filter(p => isFinite(p.ts)).map(p => ({
      t: p.ts, day: isoDay(p.ts), v: p[1], said: readText(s, p)[0], lo: p[2], hi: p[3], range: refWords(p) || null, dec: labDec(p), orig: ucOrig(s, p) || null, flag: FLAG_OF(p[4])?.word ?? null,
      cx: ckPosStrip(p).kids.at(-1)?.attrs.cx ?? null, src: src(pointSources(s, p)), new: ltIsNew(p)})),
    txt: (s.txt || []).map(x => ({t: zParse(String(x[0])), said: String(x[1] ?? "").trim(), flag: FLAG_OF(x.flag)?.word ?? null, range: x.range || null,
      unknown: !!x.unknown, other: !!x.other, src: src(sourceText(x.imp)), new: ltIsNew(x)})).filter(x => x.said && isFinite(x.t)).map(x => ({...x, day: isoDay(x.t)}))}))
    .filter(s => s.pts.length || s.txt.length);
}
"""


def page_code():
    path = os.path.join(TMP, "page.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(taken("store.js", r"^function storeRecords\(data\) \{.*?^\}") + taken("core.js", r"^const nice = [^\n]*")
                + taken("chartkit.js", r"^const ckPos = [^\n]*") + taken("chartkit.js", r"^function ckPosStrip\(.*?^\}")
                + taken("trends.js", r"^function readText\(s, p\) \{.*?^\}") + taken("latest.js", r"^const ltIsNew = [^\n]*")
                + taken("lab-ledger.js", r"^const labDec = [^\n]*") + READ)
    return [*FILES, path]


def on_the_page(pages, runs):
    path = os.path.join(TMP, "given.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"var PAGES = {json.dumps(pages)}, RUNS = {json.dumps(runs)};")
    return page_js("RUNS.map(shown)", [*page_code(), path], AROUND)


def as_page(ss):
    word = {None: None, "low": "Low", "high": "High", "flagged": "Flagged"}
    return [{"name": s.name, "rec": s.recorded, "code": s.code, "panel": s.panel, "unit": s.unit,
             "pts": [{"t": p.t, "day": p.day, "v": p.value, "said": f"{p.said} {s.unit}", "lo": p.low, "hi": p.high, "range": p.range_said, "dec": p.decimals, "orig": p.reported,
                      "flag": word[p.flag], "cx": p.place, "src": p.source, "new": p.new} for p in s.points],
             "txt": [{"t": x.t, "day": x.day, "said": x.said, "flag": word[x.flag], "range": x.range_said, "unknown": x.unknown,
                      "other": x.other, "src": x.source, "new": x.new} for x in s.texts]} for s in ss]


def lab(name, unit, pts, panel="", txt=(), **kw):
    return {"name": name, "unit": unit, "panel": panel, "pts": [[*p, *[""] * (7 - len(p))] for p in pts], "txt": [list(t) for t in txt], **kw}


CLINIC = [
    # its report's own flag against its range ("H" inside it, "A" that says neither way, "N" that says none), and no flag
    lab("Hemoglobin", "g/dL", [["2025-12-01T08:00:00", 11.4, 12.0, 15.5, "", "11.4"], ["2026-01-10T08:00:00", 13.0, 12.0, 15.5, "H", "13.0"],
                               ["2026-02-10T08:00:00", 13.1, 12.0, 15.5, "A", "13.1"], ["2026-03-10T08:00:00", 16.0, 12.0, 15.5, "N", "16.0"],
                               ["2026-04-10T08:00:00", 40.0, 12.0, 15.5, "HH", "40"]], "CBC W/O DIFF"),
    lab("Platelet Count", "10*3/uL", [["2026-01-10T08:00:00", 250, 150, 400, "", "250"]], "CBC W/O DIFF"),
    lab("Glucose", "mg/dL", [["2026-01-10T08:00:00", 95, 70, 99, "", "95"], ["2026-01-11T08:00:00", 40, 70, 99, "", "<40"],
                             ["2026-01-12T08:00:00", 112.5, 70, 99, "", ""]], "BASIC METABOLIC PANEL"),
    # a range told as "< 200", "> 60", "<= 5": on its limit
    lab("Cholesterol, Total", "mg/dL", [["2026-01-10T08:00:00", 200, None, 200, "", "200", "", "<"], ["2026-02-10T08:00:00", 200, None, 200, "", "200"]], "Lipids"),
    lab("eGFR", "mL/min/1.73m2", [["2026-01-10T08:00:00", 60, 60, None, "", "> OR = 60", "", ">"], ["2026-02-10T08:00:00", 60, 60, None, "", "60", "", ">"]]),
    # no range on its report: the person's own
    lab("Magnesium", "mg/dL", [["2025-06-14T08:00:00", 2.5, None, None, "", "2.5"], ["2025-06-15T08:00:00", 2.5, None, None, "", "2.5"],
                               ["2026-01-10T08:00:00", 1.0, None, None, "", "<1.0"], ["2026-02-10T08:00:00", 2.0, None, None, "A", "2.0"],
                               ["2026-03-10T08:00:00", 2.0, 1.6, 2.2, "", "2.0"]]),
    lab("Sodium, Blood", "mmol/L", [["2026-01-10T08:00:00", 140, None, None, "", "140"], ["2026-02-10T08:00:00", 130, 135, 145, "", "130"]], "BASIC METABOLIC PANEL"),
    # a value with a unit of its own
    lab("Temperature", "°F", [["2026-01-10T08:00:00", 98.6, None, None, "", "37 Cel"], ["2026-01-11T08:00:00", 98.6, None, None, "", "98.6 [degF]"],
                               ["2026-01-12T08:00:00", 98.6, None, None, "", "<37 Cel"]], "Vitals"),
    lab("Calcium", "mg/dL", [["2026-03-10T08:00:00", 9.4, 8.6, 10.2, "", "9.4"], ["2026-03-11T08:00:00", 9.5, 8.6, 10.2, "", "9.5"]]),
    # numbers no two languages write the same
    lab("Marker Q (fictional)", "ng/mL", [["2026-01-10T08:00:00", 0.125, 1e-7, 0.375, "", ""], ["2026-01-11T08:00:00", 1250, 0, 1e21, "", "1,250"],
                                          ["2026-01-12T08:00:00", 4.5, 5, 5, "", "4,5"], ["2026-01-13T08:00:00", 100.5, None, 123456789, "", ""],
                                          ["2026-01-14T08:00:00", -0.001, -1.5, 2.0, "", ""], ["2026-01-15T08:00:00", 10.25, None, None, "", ""]]),
    # times: a day alone, an offset, UTC, the hour the clocks skip, 30 February, and one that's no time
    lab("Ferritin", "ng/mL", [["2026-03-01", 30, 20, 200, "", "30"], ["2026-03-02T23:30:00-05:00", 31, 20, 200, "", "31"], ["2026-03-04T02:00:00Z", 32, 20, 200, "", "32"],
                              ["2026-03-08T02:30:00", 33, 20, 200, "", "33"], ["2026-02-30T09:00:00", 34, 20, 200, "", "34"], ["soon", 35, 20, 200, "", "35"]]),
    lab("HIV 1/2 Antibody", "", [], txt=[["2026-01-10T08:00:00", "Non-reactive"], ["2026-02-10T08:00:00", " "], ["2025-02-10T08:00:00", "Not detected"],
                                          ["2025-03-10T08:00:00", "Negative"]]),
]
OUTSIDE = [
    lab("Glucose", "mmol/L", [["2026-05-01T08:00:00", 5.55, 3.9, 5.5, "", "5.55"], ["2026-05-02T08:00:00", 2.2, 3.9, 5.5, "", "<2.2"],
                               ["2026-05-03T08:00:00", 6.0, None, None, "", "6.0"]], "CMP"),   # its own range in the unit it came in
    lab("Hemoglobin", "g/L", [["2026-01-10T08:00:00", 130, 120, 155, "H", "130"], ["2026-06-10T08:00:00", 131, 120, 155, "", "131"]], "CMP"),
    lab("Hemoglobin", "mmol/L", [["2026-07-10T08:00:00", 8.4, None, None, "", "8.4"]]),   # no exact conversion: a series of its own
    lab("Platelet Count", "K/uL", [["2026-05-01T08:00:00", 140, 150, 400, "L", "140"]]),   # the same unit written another way
    lab("Sodium, Blood", "mmol/L", [["2026-01-10T08:00:00", 140, 141, 145, "L", "140"], ["2026-02-10T08:00:00", 130, 125, 145, "", "130"],
                                    ["2026-03-10T08:00:00", 139, 135, 145, "", "139"], ["2026-03-10T08:00:00", 139, 135, 145, "", "139"]]),
    lab("Potassium", "mmol/L", [["2026-03-10T08:00:00", 4.1, 3.5, 5.1, "", "4.1"]], "CMP"),
    lab("Calcium", "mg/dL", [["2026-03-10T08:00:00", 9.4, 8.6, 10.2, "", "9.4"], ["2026-03-11T08:00:00", 9.5, 8.6, 10.2, "", "9.5"]]),
]
# words its report flags, and words where it expects others; the same came in CLINIC, whose report's rows aren't there
WORDS = {"events": [{"id": 1, "t": "2026-01-10T08:00:00", "k": "labitem", "title": "HIV"}, {"id": 2, "t": "2025-03-10T08:00:00", "k": "labitem", "title": "HIV"}],
         "details": {"1": {"type": "result", "rows": [["HIV 1/2 Antibody", "Non-reactive", "", "Reactive", "A"]]},
                     "2": {"type": "result", "rows": [["HIV 1/2 Antibody", "Negative", "", "Positive", ""]]}},
         "labs": [lab("HIV 1/2 Antibody", "", [], txt=[["2026-01-10T08:00:00", "Non-reactive"], ["2025-03-10T08:00:00", "Negative"]])]}
OWN = [{"lab": "Glucose", "unit": "mmol/L", "sex": "any", "ageFrom": None, "ageTo": None, "low": 4, "high": 5.5},
       {"lab": "Glucose", "unit": "mg/dL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 1, "high": 1000},
       {"lab": "Magnesium", "unit": "mg/dL", "sex": "any", "ageFrom": None, "ageTo": 64, "low": 1.0, "high": 2.4},
       {"lab": "magnesium", "unit": "mg / dL", "sex": "female", "ageFrom": 65, "ageTo": None, "low": 1.5, "high": 3.0},
       {"lab": "Hemoglobin", "unit": "mmol/L", "sex": "any", "ageFrom": None, "ageTo": None, "low": 8.5, "high": None},
       {"lab": "Marker Q (fictional)", "unit": "ng/mL", "sex": "any", "ageFrom": None, "ageTo": None, "low": None, "high": 10.25}]
PERSON = {"person.birthDate": "1960-06-15", "person.sex": "female"}


def setUpModule():
    global DB, UID, CTX, C
    dbm.init()
    CTX = TestClient(main.app, base_url="http://localhost").__enter__()
    DB = dbm.connect()
    UID = accounts.create(DB, "robin", password=PW)[0]
    C = TestClient(main.app, base_url="http://localhost")
    r = C.post("/api/login", json={"username": "robin", "password": PW}, headers=H)
    assert r.status_code == 200, r.text


def tearDownModule():
    DB.close()
    CTX.__exit__(None, None, None)
    shutil.rmtree(TMP, True)


def profile(name="Robin (fictional)", *imports):
    pid = prof.create_profile(DB, name, owner_id=UID)
    for labs in imports:
        bring(pid, labs)
    return pid


def bring(pid, labs, fmt="csv-labs", by=None):
    data = labs if isinstance(labs, dict) else {"events": [], "details": {}, "labs": labs}
    with dbm.transaction(DB):
        return records.store(DB, pid, json.loads(json.dumps(data)), "upload", fmt, by=by)


def put(pid=None, **values):
    with dbm.transaction(DB):
        for k, v in values.items():
            k = k.replace("__", ".")
            settings.put(DB, k, v, pid=pid if settings.get_def(k).scope == "profile" else None, uid=UID)


def seen_as(units="reported", zone="America/New_York"):
    put(units={"lab": units}, dates__timeZone=zone)


def ready(pid):
    return series.ready(DB, pid, TODAY, UID)


class Same(unittest.TestCase):
    maxDiff = 4000

    def agrees(self, pids, ways=WAYS):
        """Each profile's series as the page has them, in each way; returns how many results that was."""
        pages, runs, mine, n = [], [], [], 0
        for name, pid in pids.items():
            got = records.page(DB, pid)
            self.assertIsNotNone(got, name)
            pages.append(got[0].decode())
            for way in ways:
                seen_as(*way)
                runs.append({"page": len(pages) - 1, "zone": way[1], "cfg": settings.merged(DB, pid, UID), "new": latest_seen.state(DB, UID, pid)["new"]})
                mine.append((name, way, as_page(ready(pid))))
        for (name, way, got), page in zip(mine, on_the_page(pages, runs), strict=True):
            self.assertEqual(*([[s[k] for k in ("name", "rec", "code", "panel", "unit")] for s in ss] for ss in (got, page)), (name, way))
            for a, b in zip(got, page, strict=True):
                n += len(a["pts"]) + len(a["txt"])
                # the page keeps the order one import gave; oldest first here
                b["pts"].sort(key=lambda p: p["t"])
                b["txt"].sort(key=lambda p: p["t"])
                for p, q in zip(a["pts"], b["pts"]):
                    at, cx = p.pop("cx"), q.pop("cx")
                    self.assertEqual(at is None, cx is None, (name, way, a["name"], p))
                    if cx is not None:
                        self.assertLess(abs(at * 100 - float(cx[:-1])), .0501, (name, way, a["name"], p))   # the page's to a tenth of a percent
                for k in ("pts", "txt"):
                    self.assertEqual(a[k], b[k], (name, way, a["name"]))
        return n


class Agrees(Same):
    def test_agrees_with_the_page_on_every_sample(self):
        pids, labs = {}, 0
        for imp, case, _ in make_samples.CASES:
            data = importers.run(importers.files_in(os.path.join(make_samples.FIXTURES, imp, case)), name=imp)["data"]
            labs += bool(data.get("labs"))
            pid = pids[f"{imp}/{case}"] = profile(case)
            bring(pid, data, fmt=imp)
            own_ranges(pid)
        self.assertGreater(labs, 12, "samples with labs in them")
        self.assertGreater(self.agrees(pids), 300)

    def test_agrees_with_the_page_on_ten_years(self):
        self.assertGreater(self.agrees({"ten years": ten_years()}), 12000)

    def test_agrees_with_the_page_on_every_rule(self):
        pid = made_up()
        n = self.agrees({"made up": pid})
        # and each rule was there to be held to
        seen_as()
        by = {(s.name, s.unit): s for s in ready(pid)}
        flags = lambda s: [(p.said, p.flag) for p in by[s].points]   # noqa: E731
        # (130 g/L at the time of 13.0 g/dL is that result, once)
        self.assertEqual(flags(("Hb", "g/dL")), [("11.4", "low"), ("13.0", "high"), ("13.1", "flagged"), ("16.0", "high"), ("40", "high"), ("13.1", None)])
        self.assertEqual([p.said for p in by[("Platelets", "10³/µL")].points], ["250", "140"], "one unit written two ways")
        # two copies whose reports print other ranges are two results, the flagged one last; two that agree are one
        self.assertEqual([(p.said, p.range_said, p.flag) for p in by[("Sodium", "mmol/L")].points],
                         [("140", "141–145", "low"), ("130", "125–145", None), ("130", "135–145", "low"), ("139", "135–145", None)])
        self.assertEqual([p.range_said for p in by[("Cholesterol, Total", "mg/dL")].points], ["< 200", "≤ 200"])
        self.assertEqual([p.flag for p in by[("Cholesterol, Total", "mg/dL")].points], ["high", None])
        # her own range by age on the day (65 on 15 June 2025), never over a report's flag or range
        self.assertEqual([(p.range_said, p.flag) for p in by[("Magnesium", "mg/dL")].points],
                         [("1–2.4 (range from settings)", "high"), ("1.5–3 (range from settings)", None), ("1.5–3 (range from settings)", "low"),
                          (None, "flagged"), ("1.6–2.2", None)])
        self.assertIn(("113", "high"), flags(("Glucose", "mg/dL")))
        self.assertIn(("<39.6", "low"), flags(("Glucose", "mg/dL")))
        self.assertEqual([p.said for p in by[("Temperature", "°F")].points], ["98.6", "98.6", "<98.6"])
        self.assertEqual([(p.said, p.range_said, p.flag) for p in by[("Glucose", "mg/dL")].points][-1], ("108", "72.1–99.1 (range from settings)", "high"))
        words = by[("HIV 1/2 Antibody", "")].texts
        self.assertEqual([(x.said, x.flag, x.unknown, x.other) for x in words],
                         [("Not detected", None, True, False)] + [("Negative", None, True, True)] * 2 + [("Non-reactive", None, False, False), ("Non-reactive", "flagged", False, False)])
        self.assertEqual((by[("Glucose", "mg/dL")].panel, by[("Potassium", "mmol/L")].panel), ("Basic metabolic panel", "Other"))
        self.assertEqual([p.place for p in by[("Glucose", "mg/dL")].points][1], 0, "far below its range: at the strip's end")
        self.assertIsNone(by[("Cholesterol, Total", "mg/dL")].points[0].place, "no place in a range with one side")
        self.assertEqual(by[("Hemoglobin (mmol/L)", "mmol/L")].points[0].flag, "low", "an own range is by the test, not its name for a unit")
        self.assertGreater(n, 100)

    def test_what_was_reported_and_the_name_and_code_it_came_with(self):
        pid = profile("Reported", [
            lab("Glucose", "mg/dL", [["2026-01-10T08:00:00", 95, 70, 99, "", "95"], ["2026-01-11T08:00:00", 1250, None, 99, "", "1,250", "", "<"],
                                     ["2026-01-12T08:00:00", 96, None, None, "", ""], ["2026-01-13T08:00:00", 97, None, None, "", "about 97"],
                                     ["2026-01-14T08:00:00", 20, 70, 99, "", "=<20.50"]], loinc="2345-7"),
            lab("Creatinine", "umol/L", [["2026-01-10T08:00:00", 80, None, None, "", "80"]], key="loinc:14682-9|umol/L"),
            lab("Temperature", "°F", [["2026-01-10T08:00:00", 98.6, None, None, "", "37 Cel"]])])
        put(pid, labNicknames={"Glucose": "Sugar"}, ranges__overrides=[
            {"lab": "Creatinine", "unit": "umol/L", "sex": "any", "ageFrom": None, "ageTo": None, "low": 60, "high": 100}])
        self.agrees({"reported": pid})
        seen_as("si")
        by = {s.recorded: s for s in ready(pid)}
        self.assertEqual([(p.said, p.reported) for p in by["Glucose"].points],
                         [("5.27", "95 mg/dL, ref 70–99"), ("69.4", "1,250 mg/dL, ref < 99"), ("5.33", "96 mg/dL"), ("5.38", "about 97"), ("=<1.110", "=<20.50 mg/dL, ref 70–99")])
        self.assertEqual((by["Glucose"].name, by["Glucose"].code, by["Creatinine"].code, by["Temperature"].code), ("Sugar", "2345-7", "14682-9", ""))
        self.assertEqual([p.reported for p in by["Temperature"].points], ["37 °C"], "said in the series' unit, though that isn't converted")
        self.assertEqual([p.reported for p in by["Creatinine"].points], [None])
        seen_as("conventional")
        self.assertEqual([p.reported for s in ready(pid) if s.recorded == "Creatinine" for p in s.points], ["80 µmol/L"], "a range from settings isn't its report's")

    def test_which_results_a_point_stands_for(self):
        pid = made_up()
        zone, labs = series.zone(DB, UID), json.loads(records.page(DB, pid)[0])["labs"]
        there, got = {(i, n) for i, s in enumerate(labs) if not s.get("watch") for n, p in enumerate(s["pts"]) if zone.instant(p[0]) is not None}, []
        for s in ready(pid):
            self.assertEqual({labs[i]["name"] for i in s.labs}, {s.recorded})
            self.assertEqual(list(s.labs), sorted(s.labs))
            for p in s.points:
                self.assertTrue(p.copies)
                self.assertLessEqual({i for i, _ in p.copies}, set(s.labs))
                self.assertEqual({zone.instant(labs[i]["pts"][n][0]) for i, n in p.copies}, {p.t})
                got += p.copies
        self.assertEqual((len(got), set(got)), (len(there), there), "each result of the records on one point")
        two = next(p for s in ready(pid) if s.recorded == "Calcium" for p in s.points)
        self.assertEqual(len({labs[i]["imp"] for i, _ in two.copies}), 2, "one that came in two imports")

    def test_a_unit_they_said_is_the_same(self):
        pid = profile("Said", [lab("Glucose", "mg/dL", [["2026-01-10T08:00:00", 95, 70, 99, "", "95"]], loinc="2345-7")],
                      [lab("Glucose", "mg per dL", [["2026-01-11T08:00:00", 96, 70, 99, "", "96"]], loinc="2345-7")])
        with dbm.transaction(DB):
            unitchoices.write(DB, pid, {"id": UID, "username": "robin"}, "Glucose", "2345-7", "mg per dL", "alias", "mg/dL")
            records._bump(DB, pid)
        self.agrees({"said": pid})
        seen_as()
        s, = ready(pid)
        self.assertEqual([p.reported for p in s.points], [None, "96 mg per dL, ref 70–99; you said it's the same unit as mg/dL"])

    def test_a_result_said_the_same_and_a_day_put_right(self):
        """Two decisions and a correction of the person's, made as the page makes them."""
        pid = made_up()
        page = json.loads(records.page(DB, pid)[0])
        said = {"Hemoglobin": True, "Calcium": False}
        asked = [(x, said[x["a"]["name"]]) for x in page["possible"] if x["a"]["name"] in said and x["a"]["t"] != "2026-03-11T08:00:00"]
        self.assertEqual(len(asked), 2)
        for x, same in asked:
            r = C.post(f"/api/profiles/{pid}/same", json={"ref": x["ref"], "same": same}, headers=H)
            self.assertIn(r.status_code, (200, 201), r.text)
        k = next(s for s in page["labs"] if s["name"] == "Potassium")
        r = C.post(f"/api/profiles/{pid}/edits/result-day", json={"imp": k["imp"], "test": "Potassium", "t": k["pts"][0][0], "value": "4.1", "day": "2026-02-03"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.agrees({"decided": pid})
        seen_as()
        ss = ready(pid)
        self.assertEqual([p.day for s in ss if s.name == "Potassium" for p in s.points], ["2026-02-03"])
        self.assertTrue([p for s in ss for p in s.points if p.source.endswith("(same result)")], "one is shown once, from both")
        self.assertEqual([p.said for s in ss if s.name == "Calcium" for p in s.points], ["9.4", "9.4", "9.5"], "said not the same: two; not asked: once")

    def test_only_what_came_since_is_new(self):
        pid = profile("New", [lab("Zinc", "ug/dL", [["2026-01-10T08:00:00", 80, 60, 120, "", "80"]])])
        self.assertEqual([p.new for p in ready(pid)[0].points], [False], "nothing before a first look")
        latest_seen.leave(DB, UID, pid, 10**9)
        bring(pid, [lab("Zinc", "ug/dL", [["2025-01-10T08:00:00", 70, 60, 120, "", "70"]], txt=[["2025-01-11T08:00:00", "Hemolyzed"]])])
        bring(pid, [lab("Zinc", "ug/dL", [["2025-02-10T08:00:00", 71, 60, 120, "", "71"]])], by=UID)
        s, = ready(pid)
        self.assertEqual([(p.said, p.new) for p in s.points], [("70", True), ("71", False), ("80", False)], "not what they typed in")
        self.assertTrue(s.texts[0].new)
        self.agrees({"new": pid}, WAYS[:1])
        latest_seen.leave(DB, UID, pid, 10**9)
        self.assertFalse(any(p.new for p in ready(pid)[0].points))


MADE = []


def made_up():
    pid = profile("Made up", CLINIC, OUTSIDE, WORDS)
    put(pid, ranges__overrides=OWN, labNicknames={"Hemoglobin": "Hb", "Zinc": "Potassium"}, **{k.replace(".", "__"): v for k, v in PERSON.items()})
    return pid


def own_ranges(pid):
    """A range of the person's own for each lab, by sex and age, around its results, so some fall outside it."""
    rows, data = [], json.loads(records.page(DB, pid)[0])
    for name, unit in dict.fromkeys((s["name"], s.get("unit")) for s in data.get("labs") or []):
        vs = sorted(p[1] for s in data["labs"] if s["name"] == name for p in s["pts"] if isinstance(p[1], (int, float)))
        if vs and unit and len(rows) < 190 and len(name) <= 120 and len(unit) <= 30:
            mid = vs[len(vs) // 2]
            rows += [{"lab": name, "unit": unit, "sex": "any", "ageFrom": None, "ageTo": None, "low": mid, "high": None},
                     {"lab": name, "unit": unit, "sex": "female", "ageFrom": 65, "ageTo": None, "low": vs[0], "high": mid}]
    put(pid, ranges__overrides=rows, **{k.replace(".", "__"): v for k, v in PERSON.items()})


def ten_years():
    if not MADE:
        out = os.path.join(TMP, "ten-years")
        subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), out, "--end", END, "--big"], check=True, stdout=subprocess.DEVNULL)
        MADE.append(prof.create_profile(DB, "Ten years (fictional)", owner_id=UID))
        prof.import_dataset(DB, MADE[0], out)
        own_ranges(MADE[0])
    return MADE[0]


class Days(Same):
    def test_the_day_of_a_reading_near_midnight(self):
        """Drawn at 23:30 in New York: that day with the phone there, the next in Tokyo. Written without an offset, it's
        the day written, wherever the phone is."""
        pid = profile("Late", [lab("Zinc", "ug/dL", [["2026-12-01T23:30:00", 80, 60, 120, "", "80"], ["2026-12-05T23:30:00-05:00", 81, 60, 120, "", "81"]])])
        for zone, days in (("America/New_York", ["2026-12-01", "2026-12-05"]), ("Asia/Tokyo", ["2026-12-01", "2026-12-06"])):
            seen_as(zone=zone)
            self.assertEqual([p.day for p in ready(pid)[0].points], days, zone)
        self.agrees({"late": pid})

    def test_times_as_the_page_reads_them(self):
        # (an export's data.json is kept as written, so a date typed by hand gets here)
        times = ["2026-03-08T02:30:00", "2026-11-01T01:30:00", "2026-11-01T01:30:00-05:00", "2011-12-30T10:00:00", "2026-02-30T12:00:00", "2026-02-31T23:59:00Z",
                 "2026-13-01T00:00:00", "2026-03-14 08:10", "2026-03-14T08:10Z", "2026-03-14T24:00:00", "2026-03-14T25:00:00", "2026-03-14T08:10:60",
                 "2026-03", "2026", "2026-03-14T08:10:00.123456+05:30", "2026-03-14T08:10:00+0530", "1880-05-01T12:00:00", "1883-11-18T12:01:00", "soon", "", "2026-02-30",
                 "2026-07-01", "9999-12-31T23:59:59Z", "2026-03-14T08:10:00z",
                 "2026-1-1", "2026-1-1 8:30", "2026/1/5", "2026/01/05 08:30", "2026.01.05", "2026-01-05 ", " 2026-01-05", "2026-01-05 8:30", "2026-2-30", "2026-2-32", "2026-13-1",
                 "Jan 5, 2026", "Jan 5 2026", "january 5, 2026 08:30", "5 Jan 2026", "05 September 2026 8:30:15", "Feb 30, 2026", "Mai 5 2026",
                 "01/05/2026", "1/5/2026 8:30", "1/5/26", "1/5/70", "13/05/2026", "02/30/2026", "02/32/2026", "01/05/2026 25:00", "01/05/2026 08:60", "01/05/2026 24:00",
                 "01/05/2026 8:30 PM", "Jan 5, 2026 12:15 am", "Jan 5, 2026, 12:15 PM", "01/05/2026 13:15 PM", "2026-1-1T08:30", "2026-01-05T8:30", "2026-01-05T08:30 ",
                 "2026-01-05T08:30+25:00", "2026-01-05T08:30+24:00", "2026-01-05T08:30+23:59", "2026-01-05T08:30+05:75", "2026-01-05T08:30:00-0560", "2026-01-01+05:00",
                 "2026-01+05:00", "2026+05:00", "2026-01-01Z", "2026-01Z", "2026Z", "unknown", "20260105"]
        rnd = random.Random(7)
        times += [f"{rnd.randint(1950, 2030)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}T{rnd.randint(0, 23):02d}:{rnd.randint(0, 59):02d}:00{o}"
                  for o in ("", "Z", "-08:00", "+13:45") for _ in range(100)]
        for zone in ("America/New_York", "Asia/Tokyo", "Pacific/Apia", "Asia/Kathmandu", "Europe/London", ""):
            z = series._Zone(zoneinfo.ZoneInfo(zone) if zone else None)
            mine = [(t, t and z.day(t)) for t in map(z.instant, times)]
            page = page_js(f"(useDates('{zone}', 'mdy'), {json.dumps(times)}.map(t => zParse(t)).map(t => isFinite(t) ? [t, isoDay(t)] : [null, null]))", ["dates.js"])
            for t, a, b in zip(times, mine, page, strict=True):
                if t != "9999-12-31T23:59:59Z" or a[1] == b[1][:10]:   # (a zone east of it has a day no Python date is)
                    self.assertEqual(list(a), b, (zone, t))


class Numbers(unittest.TestCase):
    def test_numbers_as_the_page_writes_and_reads_them(self):
        rnd = random.Random(3)
        xs = [0.125, 0.375, 2.5, 112.5, 100.5, 10.25, 10.35, 1e-7, 1.5e-7, 1e-6, 123456789012345680, 1e21, 1.5e22, 0.0, -0.0, -0.001, 1000, 999.95, 9.995, 1e-20, 0.045]
        xs += [rnd.choice((1, -1)) * rnd.random() * 10 ** rnd.randint(-9, 9) for _ in range(2000)] + [rnd.randint(0, 40000) / 8 for _ in range(1000)] \
            + [10.0 ** k for k in range(-15, 16)]
        texts = ["<0.50", "=<5", "> OR = 60", "≤ 0.5", "4,5", "1,250", "1,234.5", "1.234,5", "1'234", "1\u00a0234", ".50", "0.0", "1.20E-3", "-5", "Negative", "", "82 mm", "0,500", "<1,250"]
        got = page_js("[XS.map(x => [String(x), fmtNum(x), ucFmt(x, 2), ucFmt(x, 5)]), TS.map(t => { const r = valueRead(t); return r && [r.b, r.x, r.sig, r.dec, numberShaped(t)]; }), TS.map(numberShaped), XS.map(x => numberRead(x)?.dec ?? null)]",
                      ["util-app.js", "ranges.js", "units.js", self.given(xs, texts)], AROUND)
        for x, page in zip(xs, got[0], strict=True):
            self.assertEqual([series._js(x), series._short(x), series._figures(x, 2), series._figures(x, 5)], page, repr(x))
        for t, page in zip(texts, got[1], strict=True):
            mine = series._read(t)
            self.assertEqual(mine and [*mine, series._decimals(t), series._shaped(t)], page, t)
        self.assertEqual([series._shaped(t) for t in texts], got[2])
        self.assertEqual([series._decimals(series._js(x)) for x in xs], got[3])

    def given(self, xs, texts):
        path = os.path.join(TMP, "numbers.js")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"var XS = {json.dumps(xs)}, TS = {json.dumps(texts)};")
        return path


class Keys(unittest.TestCase):
    """A key is made from the lab as one import holds it, so one handed out opens the chart those results are on, however
    they're joined, converted or named meanwhile."""
    def alone(self, labs, fmt="csv-labs"):
        """{day: the key of its results}, each lab on a day of its own and in a profile of its own."""
        out = {}
        for x in labs:
            s, = ready(self.one(x, fmt))
            self.assertEqual(s.keys, (s.key,))
            out[(s.points or s.texts)[0].day] = s.key
        return out

    def one(self, x, fmt="csv-labs"):
        pid = profile("Alone")
        bring(pid, [x], fmt)
        return pid

    def holds(self, pid, own, days, said):
        """Each of days' results found by their key, and each chart by its own; a key of results that aren't there opens no other lab."""
        ss = ready(pid)
        self.assertEqual({p.day for s in ss for p in [*s.points, *s.texts]}, set(days), said)
        for s in ss:
            self.assertIn(s.key, s.keys, said)
            self.assertEqual(s.keys, tuple(sorted(set(s.keys))), said)
            self.assertIs(series.find(ss, s.key), s, said)
        for day, key in own.items():
            s = series.find(ss, key)
            if day in days:
                self.assertIn(day, [p.day for p in [*s.points, *s.texts]], (said, day))
            else:
                self.assertIsNone(s, (said, day))
        return ss

    def test_a_labs_key(self):
        """The same after the lab comes again, in other units or by another name; one each; nothing to escape in a path."""
        pid = made_up()
        seen_as()
        keys = lambda: [s.key for s in ready(pid)]   # noqa: E731
        was = keys()
        self.assertEqual(len(set(was)), len(was))
        for k in was:
            self.assertRegex(k, r"\A[0-9a-z]+\Z")
        bring(pid, CLINIC)
        self.assertEqual(keys(), was)
        seen_as("si")
        for k in was:
            self.assertIsNotNone(series.find(ready(pid), k))
        self.assertEqual(len(set(keys())), len(keys()))
        seen_as()
        put(pid, labNicknames={"Hemoglobin": "Blood iron (fictional)"})
        self.assertEqual(keys(), was)
        self.assertEqual([s.key for s in ready(profile("Again", CLINIC, OUTSIDE, WORDS))], was)
        self.assertIsNone(series.find(ready(pid), "x"))
        self.assertIsNone(series.find([], was[0]))

    def test_a_key_through_every_order(self):
        """Three units of a test, each import added and then removed, in every order and choice of units."""
        three = {"Hemoglobin": ("mmol/L", "g/dL", "g/L"), "Hemoglobin ": ("gm/dL", "g/dL", "g/L"), "Vitamin D, 25-Hydroxy": ("nmol/L", "ng/mL", "ug/L"),
                 "MCHC": ("%", "g/L", "g/dL"), "Glucose": ("mg/dL", "mmol/L", "mg/L"), "Marker Q (fictional)": ("ng/mL", "U/L", "mcg/L")}
        for name, spelled in three.items():
            labs = [lab(name.strip(), u, [[f"2026-01-1{n}T08:00:00", 12.0 + n, None, None, "", ""]]) for n, u in enumerate(spelled)]
            seen_as()
            own = self.alone(labs)
            self.assertEqual(len(set(own.values())), 3, name)
            for order in itertools.permutations(range(3)):
                pid, there = profile("Orders"), {}
                for step in [*order, *(~n for n in order)]:
                    if step >= 0:
                        there[step] = bring(pid, [labs[step]])
                    else:
                        with dbm.transaction(DB):
                            records.drop(DB, pid, [there.pop(~step)])
                    for way in ("reported", "conventional", "si"):
                        seen_as(way)
                        self.holds(pid, own, {f"2026-01-1{n}" for n in there}, (name, order, step, way))

    def test_a_unit_said_to_be_the_same(self):
        labs = [lab("Glucose", u, [[f"2026-01-1{n}T08:00:00", 95, None, None, "", ""]]) for n, u in enumerate(("mg/dL", "mg per dL"))]
        seen_as()
        own, pid = self.alone(labs), profile("Said", *([x] for x in labs))
        for charts, said in ((2, None), (1, "alias"), (2, "apart")):
            if said:
                with dbm.transaction(DB):
                    unitchoices.write(DB, pid, {"id": UID, "username": "robin"}, "Glucose", "2345-7", "mg per dL", said, "mg/dL")
                    records._bump(DB, pid)
            for way in ("reported", "si"):
                seen_as(way)
                self.assertEqual(len(self.holds(pid, own, set(own), (said, way))), charts, (said, way))

    def refile(self, pid, name, to, fmt=None):
        idents = [x for x in labmap.charted_as(DB, pid, name) if fmt is None or x[0] == fmt]
        self.assertTrue(idents)
        with dbm.transaction(DB):
            labmap.set_matches(DB, pid, idents, to, {"id": UID, "username": "robin"})

    def test_a_lab_filed_under_another(self):
        labs = [lab("Ferritin", "ng/mL", [["2026-01-10T08:00:00", 30, None, None, "", "30"]]), lab("Ferritin Lvl", "ng/mL", [["2026-01-11T08:00:00", 31, None, None, "", "31"]])]
        seen_as()
        own, pid = self.alone(labs), profile("Filed", labs[:1])
        second, days = bring(pid, labs[1:]), {"2026-01-10", "2026-01-11"}
        self.assertEqual(len(self.holds(pid, own, days, "apart")), 2)
        self.refile(pid, "Ferritin Lvl", "Ferritin")
        s, = self.holds(pid, own, days, "one")
        self.assertEqual(s.keys, tuple(sorted(own.values())))
        with dbm.transaction(DB):
            records.drop(DB, pid, [second])
        self.holds(pid, own, {"2026-01-10"}, "gone")
        # brought again, it's saved under the name it's matched to, the reported one kept beside it
        data = {"events": [], "details": {}, "labs": json.loads(json.dumps(labs[1:]))}
        data = labmap.apply_remembered(DB, pid, ["csv-labs"], data)[0]
        self.assertEqual(data["labs"][0]["name"], "Ferritin")
        bring(pid, data)
        self.assertEqual(len(self.holds(pid, own, days, "again")), 1)
        self.assertNotIn("Lvl", records.page(DB, pid)[0].decode().replace('"reported":"Ferritin Lvl"', ""), "the page is served nothing new")

    def test_one_test_kept_apart_by_source(self):
        """Two importers' same test and unit, one of them filed under another test: a key each, told by the importer;
        and with one source gone, its key opens the other's, the same test's."""
        x = lambda n: [lab("Ferritin Lvl", "ng/mL", [[f"2026-01-1{n}T08:00:00", 30 + n, None, None, "", ""]])]   # noqa: E731
        seen_as()
        own = {**self.alone(x(0)), **self.alone(x(1), "fhir")}
        self.assertEqual(len(set(own.values())), 2)
        pid = profile("Sources", x(0), [lab("Iron", "ng/mL", [["2026-01-15T08:00:00", 90, None, None, "", ""]])])
        second = bring(pid, x(1), "fhir")
        self.assertEqual(len(ready(pid)), 2)
        self.refile(pid, "Ferritin Lvl", "Iron", "fhir")
        self.assertEqual(len(self.holds(pid, own, {*own, "2026-01-15"}, "apart")), 2)
        with dbm.transaction(DB):
            records.drop(DB, pid, [second])
        ss = ready(pid)
        self.assertEqual([p.day for p in series.find(ss, own["2026-01-11"]).points], ["2026-01-10"])

    def test_one_import_of_a_source_kept_apart(self):
        """One import's lab put in another test as it was added, the next of its source's not: nothing in the records tells
        their key apart, so each chart is found by a key of its own while it has one, else the first is."""
        x = lambda name, n, **kw: [lab(name, "ng/mL", [[f"2026-01-1{n}T08:00:00", 30 + n, None, None, "", ""]], **kw)]   # noqa: E731
        seen_as()
        for n in range(8):   # (whichever of a chart's keys sorts first)
            name = f"Marker {n} (fictional)"
            pid = profile("Once", x(name, 1, reported="Marker Lvl (fictional)"), x("Marker Lvl (fictional)", 2))
            a, b = ready(pid)
            self.assertEqual((a.key, a.keys), (b.key, b.keys))
            self.assertIs(series.find([a, b], b.key), a)
            bring(pid, x(name, 0))
            a, b = ready(pid)
            self.assertEqual((len(a.keys), len(b.keys)), (2, 1))
            self.assertIs(series.find([a, b], a.key), a)
            self.assertIs(series.find([a, b], b.key), b)

    def test_a_lab_shown_in_another(self):
        """Its every result said to be the same as another's: on no chart of its own, and its key opens the one they're on."""
        labs = [lab("Hemoglobin", "g/dL", [["2026-01-10T08:00:00", 13.0, None, None, "", "13.0"]], key="loinc:718-7"),
                lab("Hemoglobin", "g/L", [["2026-01-10T08:05:00", 130, None, None, "", "130"]])]
        seen_as()
        keys = [ready(self.one(x))[0].key for x in labs]
        pid = profile("Linked", labs[:1], labs[1:])
        x, = json.loads(records.page(DB, pid)[0])["possible"]
        r = C.post(f"/api/profiles/{pid}/same", json={"ref": x["ref"], "same": True}, headers=H)
        self.assertIn(r.status_code, (200, 201), r.text)
        s, = ready(pid)
        self.assertEqual((len(s.points), s.keys), (1, tuple(sorted(keys))))
        for k in keys:
            self.assertIs(series.find([s], k), s)

    def test_the_page_is_served_no_more(self):
        pid = made_up()
        for data in (json.loads(records.page(DB, pid)[0]), json.loads(records.served(DB, pid)), records.assemble(DB, pid), records.assemble(DB, pid, raw=True)):
            self.assertNotIn(records.LAB_IDS, data)
            self.assertFalse([s for s in data["labs"] if units.IDENTS in s])

    def test_two_tests_of_one_name(self):
        """A urine and a serum creatinine a clinic names alike, by their codes: a key each, whichever came first."""
        labs = [lab("Creatinine", "mg/dL", [["2026-01-10T08:00:00", 1.0, None, None, "", "1.0"]], loinc="2160-0"),
                lab("Creatinine", "mmol/L", [["2026-01-11T08:00:00", 9.0, None, None, "", "9.0"]], loinc="14683-7"),
                lab("Creatinine", "mg/dL", [["2026-01-12T08:00:00", 90, None, None, "", "90"]], loinc="2161-8")]
        seen_as()
        own = self.alone(labs)
        self.assertEqual(len(set(own.values())), 3)
        for order in itertools.permutations(labs):
            pid = profile("Creatinine", *([x] for x in order))
            for way in ("reported", "conventional", "si"):
                seen_as(way)
                self.holds(pid, own, set(own), way)


class Crafted(unittest.TestCase):
    def test_a_crafted_file_stops_nothing(self):
        """Records as an export may bring them, with anything in any place: every other lab is still there."""
        odd = [None, True, -1, 10 ** 400, 1e308, -1e308, "", " ", "x", "<", "9" * 400, "1e999", [], {}, [1], {"a": 1}, "\ud800", "0000-01-01", "9999-12-31T23:59:59-12:00"]
        rnd, good = random.Random(5), lab("Zinc", "ug/dL", [["2026-12-05T08:00:00", 81, 60, 120, "", "81"]])
        cfg = {"units": {"lab": "si"}, "labNicknames": {}, "ranges": {"overrides": OWN}}
        for _ in range(3000):
            pt = ["2026-01-10T08:00:00", 95, 70, 99, "", "95", "", ""][:rnd.randint(1, 8)]
            for _ in range(rnd.randint(1, 3)):
                pt[rnd.randrange(len(pt))] = rnd.choice(odd)
            bad = lab("Glucose", "mg/dL", [])
            bad["txt"] = [[rnd.choice(odd), rnd.choice(odd)], rnd.choice([["2026-01-10T08:00:00", rnd.choice(odd)], 7])]
            bad["pts"] = [pt, rnd.choice([["2026-01-10T08:00:00", 5, None, None, "", "5"], None, 3, []])]
            for k in rnd.sample(["unit", "panel", "same", "apart", "txtFlags"], 2):
                bad[k] = rnd.choice(odd)
            bad["conv"] = {"si": ["mmol/L", .0555, 0.0]}
            got = series._make({"labs": [bad, good, rnd.choice(odd)]}, cfg, frozenset(), series._Zone(None),
                               [[["Glucose", "", "mg/dL", "sanguity"]], [["Zinc", "", "ug/dL", "sanguity"]], None])
            self.assertEqual([p.said for s in got if s.name == "Zinc" for p in s.points], ["81"])


class Kept(unittest.TestCase):
    def test_kept_till_the_records_or_settings_change(self):
        pid = profile("Kept", [lab("Zinc", "ug/dL", [["2026-12-05T23:30:00-05:00", 81, None, None, "", "81"]])])
        seen_as()
        a = ready(pid)
        self.assertIs(ready(pid)[0], a[0])
        ready(pid).clear()
        self.assertEqual(ready(pid), a, "a caller's list is its own")
        put(pid, ranges__overrides=[{"lab": "Zinc", "unit": "ug/dL", "sex": "any", "ageFrom": None, "ageTo": None, "low": None, "high": 80}])
        self.assertEqual(ready(pid)[0].points[0].flag, "high")
        put(pid, labNicknames={"Zinc": "Zn"})
        self.assertEqual(ready(pid)[0].name, "Zn")
        seen_as(zone="Asia/Tokyo")
        self.assertEqual(ready(pid)[0].points[0].day, "2026-12-06")
        iid = bring(pid, [lab("Zinc", "ug/dL", [["2026-12-07T08:00:00", 70, None, None, "", "70"]])])
        self.assertEqual(len(ready(pid)[0].points), 2)
        with dbm.transaction(DB):
            records.rename_import(DB, pid, iid, "Town lab (fictional)")
        self.assertIn("Town lab (fictional)", ready(pid)[0].points[1].source)
        # read inside a change that's then taken back: not kept
        with self.assertRaises(KeyError), dbm.transaction(DB):
            records.store(DB, pid, {"events": [], "details": {}, "labs": [lab("Zinc", "ug/dL", [["2026-12-08T08:00:00", 60, None, None, "", "60"]])]}, "upload", "csv-labs")
            self.assertEqual(len(ready(pid)[0].points), 3)
            raise KeyError
        self.assertEqual(len(ready(pid)[0].points), 2)

    def test_a_machine_that_changes_zone(self):
        """With no zone of theirs set, the machine's: one that moves to another zone of the same letters is seen."""
        pid = profile("Moved", [lab("Zinc", "ug/dL", [["2026-12-05T23:30:00-05:00", 81, None, None, "", "81"]])])
        put(dates__timeZone="")
        had = os.environ.get("TZ")

        def moved(zone):
            os.environ["TZ"] = zone
            time.tzset()
            return time.tzname, ready(pid)[0].points[0].day, series._machine()[1:]
        try:
            a, b, c, d = map(moved, ("America/Costa_Rica", "Asia/Shanghai", "America/Chicago", "America/Winnipeg"))
        finally:
            os.environ.pop("TZ") if had is None else os.environ.update(TZ=had)
            time.tzset()
            seen_as()
        self.assertEqual(a[0], b[0], "both say CST")
        self.assertEqual((a[1], b[1]), ("2026-12-05", "2026-12-06"))
        self.assertEqual(len({x[2] for x in (a, b, c, d)}), 4, "told apart by their clocks, not only by a variable a phone may not set")

    def test_a_time_in_the_machines_zone(self):
        """One typed with AM or PM is read by the machine's zone though they've set another, as the page reads it: read
        again once the machine's is another."""
        pid = profile("Typed", [lab("Zinc", "ug/dL", [["01/05/2026 8:30 PM", 81, None, None, "", "81"]])])
        seen_as(zone="America/New_York")
        had = os.environ.get("TZ")

        def read(zone):
            os.environ["TZ"] = zone
            time.tzset()
            return ready(pid)[0].points[0].day
        try:
            self.assertEqual([read("America/New_York"), read("Asia/Tokyo"), read("Pacific/Honolulu")], ["2026-01-05", "2026-01-05", "2026-01-06"])
        finally:
            os.environ.pop("TZ") if had is None else os.environ.update(TZ=had)
            time.tzset()

    def test_whose_it_is(self):
        self.assertEqual(ready(profile("Empty")), [])
        pid = profile("Phone", [lab("Zinc", "ug/dL", [["2026-12-05T08:00:00", 81, None, None, "", "81"]])])
        with self.assertRaises(ValueError):   # never another person's units
            series.ready(DB, pid, TODAY)
        with dbm.transaction(DB):
            dbm.meta_set(DB, phone.PERSON_META, str(UID))
        try:
            self.assertEqual(series.ready(DB, pid, TODAY), ready(pid))
        finally:
            with dbm.transaction(DB):
                DB.execute("DELETE FROM meta WHERE k=?", (phone.PERSON_META,))

    def test_ten_years_soon_enough(self):
        pid = ten_years()
        seen_as()
        ready(pid)
        t = time.perf_counter()
        ready(pid)
        again = time.perf_counter() - t
        seen_as("si")
        t = time.perf_counter()
        ready(pid)
        self.assertLess(time.perf_counter() - t, 2)   # (a tenth of a second here: a shared machine's room)
        self.assertLess(again, .3)


if __name__ == "__main__":
    unittest.main()
