#!/usr/bin/env python3
"""Reference ranges from settings (#44, server/ranges.py): the checks on a range (a low or a high, low not above
high, whole-year ages, no two rows for the same lab, unit and sex covering the same ages), which row fits a result
(lab name ignoring case and spaces, the same unit only, sex, the age on the result's day, a row for the sex before
one for anyone), the ranges setting and About this person's birth date and sex (#194) through the API (owners and
editors set them, viewers can't, values encrypted), and the visit summary: a result whose report gives no range is judged against the range from settings and printed
with "(settings)"; a result with its own range or flag keeps it; a result in another unit gets none. Fictional data
only.

  python3 tests/test_ranges.py
"""
import collections, datetime, io, json, os, re, shutil, sys, tempfile, time, unittest, zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-ranges-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config", "profiles"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402
from pypdf import PdfReader   # noqa: E402

from server import accounts, clock, crossmatch, db as dbm, main, profiles as prof, ranges, records, settings, summary, units   # noqa: E402
import logging   # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ranges_matrix as M   # noqa: E402  (#752's matrix, shared with tests/browser_check.py)
from pagejs import page_js   # noqa: E402  (the page's scripts in node)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}
# A fixed day: a summary writes the year beside a date of another year than today's, and its tables and charts are laid
# out by that, so what fits a page would change every January
clock.start("2026-12-17T12:00:00+00:00")
TODAY = clock.today()


def day(n):
    return (TODAY + datetime.timedelta(days=n)).isoformat() + "T09:00:00"


def row(**kw):
    return {"lab": "Ferritin", "unit": "ng/mL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 20, "high": 200, **kw}


def page_once(pts, apart=None):
    """A series' results as the records page shows them (same.js joinSeries): in time order, a flagged one after an
    unflagged one at its time (#833), a result's copies (each given the one result's range and flag by
    crossmatch.copies, #825) once, the first; two the person said aren't the same apart (apart: each point's mark, the
    series' "apart", #833)."""
    seen, out = set(), []
    flag = lambda p: ranges.judge(p[1], *p[2:6], None, (list(p) + [None] * 8)[7] or "")[2]   # as judged, the page's ties
    for p, a in sorted(zip(pts, apart or [None] * len(pts)), key=lambda x: (x[0][0], bool(flag(x[0])))):
        q = list(p) + [None] * (8 - len(p))   # (its flag as the page compares it, read as stored: ranges.read_flag, #839)
        k = (q[0], q[1], str(q[5] or "").strip(), q[2], q[3], flag(p), q[7] or "", a)
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


class Rules(unittest.TestCase):
    def test_checks(self):
        self.assertEqual(ranges.check_overrides([{"lab": "  Vitamin  D ", "unit": "ng/mL", "high": 100.0}]),
                         [{"lab": "Vitamin D", "unit": "ng/mL", "sex": "any", "ageFrom": None, "ageTo": None, "low": None, "high": 100}])
        for bad, says in [([{"lab": "Ferritin", "unit": "ng/mL"}], "needs a low, a high"),
                          ([row(low=300)], "low is above the high"),
                          ([row(ageFrom=40, ageTo=20)], "age from is above"),
                          ([row(ageFrom=1.5)], "whole number"),
                          ([row(ageTo=200)], "whole number"),
                          ([row(sex="other")], "sex must be"),
                          ([row(unit="")], "unit"),
                          ([row(low="12")], "must be a number"),
                          ([row(low=True)], "must be a number"),
                          ([row(), row(lab="ferritin", unit="ng / mL", ageFrom=18)], "cover the same ages"),
                          ([row(ageTo=17), row(ageFrom=17)], "cover the same ages"),
                          ("x", "list"), ([row()] * 201, "At most")]:
            with self.assertRaises(ranges.RangeError, msg=bad if isinstance(bad, str) else bad[:2]) as e:
                ranges.check_overrides(bad)
            self.assertIn(says, str(e.exception))
        for sex, who in (("any", "anyone"), ("female", "female")):   # a server's words, whole: the phone app's are shorter
            with self.assertRaises(ranges.RangeError) as e:
                ranges.check_overrides([row(sex=sex), row(sex=sex)])
            self.assertEqual(str(e.exception), f"Two ranges for “{row()['lab']}” in {row()['unit']} for {who} cover the same ages; "
                                               "make their age bands separate (one row per band).")
        # separate bands, or the same band for different sexes, or another unit, are fine
        self.assertEqual(len(ranges.check_overrides([row(ageTo=17), row(ageFrom=18), row(sex="female"), row(sex="male"),
                                                     row(unit="ug/L")])), 5)
        # the birth date and sex are About this person's since #194 (their checks: tests/test_person.py)

    def test_row_series(self):
        """#782: each drawer row named with the series its result is in (records._row_series), by the same results' match:
        the same import and day and value, the row's name or its canonical one ("Glucose" is "Glucose, Blood"), else the
        one row in the series' unit; none for a text row, a row of another import, or one two series both claim."""
        t = day(-3)
        data = {"events": [{"id": 1, "t": t, "k": "labitem", "imp": 1}, {"id": 2, "t": t, "k": "labitem", "imp": 2}],
                "details": {"1": {"type": "result", "rows": [["Glucose", "95", "mg/dL", "70 - 99", ""], ["Chol LDL", "120", "mg/dL", "<100", ""],
                                                             ["Comment", "see note", "", "", ""], ["Trig", "88", "mg/dL", "", ""], ["TG", "88", "mg/dL", "", ""],
                                                             ["Chol", "200", "mg/dL", "", ""]]},
                            "2": {"type": "result", "rows": [["Glucose", "95", "mg/dL", "70 - 99", ""]]}},
                "labs": [{"name": "Glucose, Blood", "unit": "mg/dL", "imp": 1, "pts": [[t, 95, 70, 99, "", "95"]]},
                         {"name": "LDL Cholesterol", "unit": "mg/dL", "imp": 1, "pts": [[t, 120, None, 100, "H", "120"]]},
                         {"name": "Triglycerides", "unit": "mg/dL", "imp": 1, "pts": [[t, 88, None, None, "", "88"]]},
                         {"name": "Cholesterol, Total", "unit": "mg/dL", "imp": 1, "pts": [[t, 200, None, None, "", "200"]]},
                         {"name": "Non-HDL Cholesterol", "unit": "mg/dL", "imp": 1, "pts": [[t, 200, None, None, "", "200"]]}]}
        records._row_series(data)
        self.assertEqual(data["details"]["1"]["series"], ["Glucose, Blood", "LDL Cholesterol", None, None, None, None],
                         "a canonical name, the one row in its unit with its value, a text row, two rows alike (\"Trig\", \"TG\") and a row "
                         "two series claim (\"Chol\")")
        self.assertNotIn("series", data["details"]["2"], "another import's row is none of these series'")

    def test_age_on(self):
        self.assertEqual(ranges.age_on("1980-04-30", "2026-04-29"), 45)
        self.assertEqual(ranges.age_on("1980-04-30", "2026-04-30T08:00:00"), 46)
        self.assertIsNone(ranges.age_on("", "2026-04-30"))
        self.assertIsNone(ranges.age_on("2000-01-01", "1999-12-31"))

    def test_which_row_fits(self):
        rows = [row(low=10, high=100), row(sex="female", low=15, high=150, ageFrom=18, ageTo=49),
                row(sex="female", low=20, high=200, ageFrom=50), row(sex="male", low=30, high=300)]
        cfg = {"birthDate": "1980-06-15", "sex": "female", "overrides": rows}
        find = lambda c, lab="Ferritin", unit="ng/mL", on="2020-01-01": ranges.find(c, lab, unit, on)
        self.assertEqual(find(cfg)["high"], 150, "female, 39: the female 18-49 row, before the one for anyone")
        self.assertEqual(find(cfg, on="2030-06-15")["high"], 200, "50 on her birthday: the next band")
        self.assertEqual(find(cfg, on="1990-01-01")["high"], 100, "9: no female band fits, so the one for anyone")
        self.assertEqual(find(cfg, lab="  FERRITIN ", unit="ng / mL")["high"], 150, "case and spaces don't matter")
        self.assertIsNone(find(cfg, unit="ug/L"), "another unit: nothing, and nothing converted")
        self.assertIsNone(find(cfg, lab="Ferritin, serum"))
        self.assertEqual(find({**cfg, "sex": "male"})["high"], 300)
        self.assertEqual(find({**cfg, "sex": ""})["high"], 100, "no sex set: only the rows for anyone")
        self.assertEqual(find({**cfg, "birthDate": ""})["high"], 100, "no birth date: no row with an age band")
        self.assertIsNone(find({**cfg, "birthDate": "", "overrides": rows[1:3]}))
        self.assertIsNone(find({}))
        self.assertEqual(ranges.flag(201, 20, 200), "H")
        self.assertEqual(ranges.flag(19.9, 20, 200), "L")
        self.assertEqual(ranges.flag(20, 20, 200), "")
        self.assertEqual(ranges.flag(5, None, 4), "H")

    def test_copies(self):
        """#781: one result twice, kept as one: the kept copy's range and flag, what it lacks from the other's, as
        edits.py's merge fills an event; a flag only where it was given against the range kept; the range's edge with it
        (#780)."""
        for a, b, want in [((None, None, ""), (3.5, 5.1, "L"), (3.5, 5.1, "L")),   # the issue's: none, then the report's
                           ((8.5, 10.5, ""), (None, None, ""), (8.5, 10.5, "")),   # the kept's own, the flag worked out later
                           ((None, None, "L"), (135, 145, ""), (135, 145, "L")),   # a flag in one, the range in the other
                           ((135, 145, ""), (None, None, " L "), (135, 145, "L")),
                           ((3.5, 5.1, "H"), (3.4, 5.0, "L"), (3.5, 5.1, "H")),   # the kept's own wins
                           ((3.5, 5.1, ""), (3.4, 5.0, "L"), (3.5, 5.1, "")),   # a Low against another range isn't taken
                           ((None, 5, ""), (1, 5, "H"), (None, 5, "")),   # a range is its low and high together
                           ((None, None, None), (None, None, None), (None, None, "")),
                           # #780: the edge goes with its range ("<5": 5 left out of it), given where either copy has one
                           ((None, None, "", ""), (None, 5, "", "<"), (None, 5, "", "<")),   # none, then the report's "<5"
                           ((None, None, ""), (None, 5, "", "<"), (None, 5, "", "<")),
                           ((None, 5, "", "<"), (None, None, "", ""), (None, 5, "", "<")),   # the kept's own
                           ((None, 5, "", ""), (None, 5, "", "<"), (None, 5, "", "")),   # "≤ 5" kept: the kept's own range
                           ((None, 5, "", ""), (None, 5, "H", "<"), (None, 5, "", "")),   # a High against "<5" isn't "≤ 5"'s
                           ((None, 5, "", "<"), (None, 5, "H", "<"), (None, 5, "H", "<"))]:
            self.assertEqual(ranges.copies(a, b), want, (a, b))
        # #847: two copies are one result only where their own ranges agree (the low, the high and the edge) or one has none
        for a, b, want in [((None, None, ""), (3.5, 5.1, "L"), True), ((3.5, 5.1, "H"), (None, None, "A"), True),
                           ((3.5, 5.1, "H"), (3.5, 5.1, ""), True), ((None, 5, "H", "<"), (None, 5, "", "<"), True),
                           ((None, 5, "H", "<"), (None, 5, "", ""), False), ((60, None, "", ""), (60, None, "L", ">"), False),
                           ((13.5, 17.5, "L"), (12, 16, ""), False), ((3.5, 5.1, ""), (3.5, 5.3, ""), False), ((None, 5, ""), (1, 5, ""), False)]:
            self.assertEqual((ranges.agree(a, b), ranges.agree(b, a)), (want, want), (a, b))

    def test_copies_not_linked(self):
        """#825: a result twice and not linked (two imports, or twice from one: the same lab, unit, time, value and value
        as given) is given the one result's range and flag in each copy (crossmatch.copies, by ranges.copies: the first
        copy's own, what it lacks from the others'), the range's edge with it, in either import order; a result at
        another time, with another value as given, of another unit, or a watch's, is left as it is, and the records' own
        lists aren't changed."""
        t, u = day(-2), day(-1)
        data = {"labs": [
            {"name": "Potassium", "unit": "mmol/L", "imp": 1, "pts": [[t, 5.2, 3.5, 5.1, "", "5.2"], [u, 4.0, None, None, "", "4.0"]]},
            {"name": "Sodium", "unit": "mmol/L", "imp": 1, "pts": [[t, 150, None, None, "", "150"]]},
            {"name": "Potassium", "unit": "mmol/L", "imp": 2, "pts": [[t, 5.2, None, None, "", "5.2"], [u, 4.1, 3.5, 5.1, "", "4.1"]]},
            {"name": "Sodium", "unit": "mmol/L", "imp": 2, "pts": [[t, 150, 135, 145, "H", "150", "Portal"]]},
            {"name": "Potassium", "unit": "mg/dL", "imp": 2, "pts": [[t, 5.2, None, None, "", "5.2"]]},
            {"name": "C-Reactive Protein", "unit": "mg/L", "imp": 1, "pts": [[t, 5, None, None, "", "5"], [t, 5, None, 5, "", "5", None, "<"]]},
            {"name": "C-Reactive Protein", "unit": "mg/L", "imp": 2, "pts": [[t, 5, None, None, "", "5.0"]]},
            {"name": "Potassium", "unit": "mmol/L", "imp": 3, "watch": True, "pts": [[t, 5.2, None, None, ""]]}]}
        was = json.loads(json.dumps(data["labs"]))
        own = [s["pts"] for s in data["labs"]]
        labs = crossmatch.copies(data)["labs"]
        got = [s["pts"] for s in labs]
        self.assertEqual([s.get("rangeFrom") for s in labs], [None, {"0": 2}, {"0": 1}, None, None, {"0": 1}, None, None],
                         "#834: a copy whose report gave no range says whose copy's gave it")
        # (a copy given the one result's range has its flag as read, #839: the first's 5.2 against its 3.5–5.1 is "H"; a
        # copy left as it was keeps its own, read the same)
        self.assertEqual(got, [[[t, 5.2, 3.5, 5.1, "", "5.2"], [u, 4.0, None, None, "", "4.0"]],   # the first copy's own
                               [[t, 150, 135, 145, "H", "150"]],   # the second's range and its report's H
                               [[t, 5.2, 3.5, 5.1, "H", "5.2"], [u, 4.1, 3.5, 5.1, "", "4.1"]],   # the first's range
                               [[t, 150, 135, 145, "H", "150", "Portal"]],
                               [[t, 5.2, None, None, "", "5.2"]],   # another unit
                               [[t, 5, None, 5, "H", "5", None, "<"], [t, 5, None, 5, "", "5", None, "<"]],   # twice from one, "<5" with it
                               [[t, 5, None, None, "", "5.0"]],   # "5.0" given otherwise
                               [[t, 5.2, None, None, ""]]])   # a watch's
        self.assertEqual([ranges.judge(p[1], *p[2:6], None, (p + [None] * 8)[7] or "")[2] for p in (got[1][0], got[2][0], got[5][0])], ["H", "H", "H"],
                         "each copy judged High: 150 against 135–145, 5.2 against 3.5–5.1, 5 against “<5”")
        self.assertEqual(own, [s["pts"] for s in was], "the records' own lists as they were")
        self.assertEqual([s.get("apart") for s in labs], [None] * 8, "one result each")

    def test_copies_with_two_ranges(self):
        """#847: copies of one result (the same lab, unit, time and value as given) are one result only where their own
        ranges agree or one has none. Two whose reports print different ranges, in the edge ("<5" and "<=5", ">=60" and
        ">60") or in the limits (13.5–17.5 and 12–16), are two results, each with its own range and flag, in either import
        order (crossmatch.copies' "apart"; the summary's points the same): the first's range and High were given to the
        second, beside its own "<=5". A third copy with no range joins the first result (in import order) and takes its
        range; with a range of its own like the second's, it's the second's."""
        t = day(-2)
        crp = lambda imp, rng, edge, flag: {"name": "CRP", "unit": "mg/L", "imp": imp, "pts": [[t, 5, None, rng, flag, "5", None, edge]]}
        egfr = lambda imp, edge, flag: {"name": "eGFR", "unit": "mL/min/1.73m2", "imp": imp, "pts": [[t, 60, 60, None, flag, "60", None, edge]]}
        hgb = lambda imp, lo, hi, flag: {"name": "Hemoglobin", "unit": "g/dL", "imp": imp, "pts": [[t, 13.0, lo, hi, flag, "13.0"]]}
        flag = lambda p: ranges.judge(p[1], *p[2:6], None, (p + [None] * 8)[7] or "")[2]
        for first, second in ((1, 2), (2, 1)):
            labs = sorted([crp(first, 5, "<", "H"), crp(second, 5, "", ""), egfr(first, "", ""), egfr(second, ">", "L"),
                           hgb(first, 13.5, 17.5, "L"), hgb(second, 12, 16, "")], key=lambda s: s["imp"])
            got = crossmatch.copies({"labs": json.loads(json.dumps(labs))})["labs"]
            said = {(s["name"], s["imp"]): [[flag(p), p[2], p[3], (p + [None] * 8)[7] or ""] for p in s["pts"]] for s in got}
            self.assertEqual(said, {(s["name"], s["imp"]): [[flag(p), p[2], p[3], (p + [None] * 8)[7] or ""] for p in s["pts"]] for s in labs},
                             f"{first} first: each copy its own range and flag")
            self.assertEqual(sorted((s["name"], s["imp"], s["apart"]) for s in got),
                             sorted((s["name"], s["imp"], {"0": 0 if s["imp"] == 1 else 1}) for s in labs), f"{first} first: two results each")
            self.assertEqual([s.get("rangeFrom") for s in got], [None] * 6, "no range from the other")
            series = summary._series({"labs": got})
            self.assertEqual({n: [[p["flag"], p["lo"], p["hi"], p["edge"]] for p in series[n]["pts"]] for n in ("CRP", "eGFR", "Hemoglobin")},
                             {"CRP": [["", None, 5, ""], ["H", None, 5, "<"]], "eGFR": [["", 60, None, ""], ["L", 60, None, ">"]],
                              "Hemoglobin": [["", 12, 16, ""], ["L", 13.5, 17.5, ""]]}, f"{first} first: the summary's, two each, the flagged last")
        three = [crp(1, None, "", ""), crp(2, 5, "<", "H"), crp(3, 5, "", ""), crp(4, None, "", ""), crp(5, 5, "", "")]
        got = crossmatch.copies({"labs": three})["labs"]
        self.assertEqual([[s["apart"]["0"], flag(s["pts"][0]), s["pts"][0][3], (s["pts"][0] + [None] * 8)[7] or ""] for s in got],
                         [[0, "H", 5, "<"], [0, "H", 5, "<"], [1, "", 5, ""], [0, "H", 5, "<"], [1, "", 5, ""]],
                         "copies with no range join the first result; one with the second's range, the second")

    def test_a_stored_flag(self):
        """#839: a result's flag as stored is read as its report's, by the importers' one rule for a printed flag
        (ranges.read_flag: common.report_flag), so an older import's flag stored as printed reads as a new import of it
        would: ">" and "HH" High, "<" and "LL" Low, whatever the range; "AA" placed by the range where it can be, else
        "A"; "N" and "Normal" no flag, so the range says it, and a range from Settings applies where its report printed
        none; what an import stores now reads as it is. The summary says it so (judge, out_of_range), and a result's
        copies are put together with each copy's flag as read (crossmatch.copies, Same result's _carry and the summary's):
        a copy's "N" keeps no other copy's flag from it. The page reads it the same way (ranges.js readFlag:
        tests/browser_check.py)."""
        from server.importers import common
        f = ranges.read_flag
        self.assertEqual([f(p, 13, 11, 15) for p in (">", "HH", "High", "H", "<", "LL", "low", "L", "AA", "A", "Abnormal", "N", "Normal", "", None, "Final")],
                         ["H"] * 4 + ["L"] * 4 + ["A"] * 3 + [""] * 5)
        self.assertEqual([f(p, 16, 11, 15) for p in ("N", "Normal", "AA", "<", "")] + [f(p, 10, 11, 15) for p in ("N", "AA", ">")],
                         ["H", "H", "H", "L", "H", "L", "L", "H"])
        self.assertEqual([f(p, None, None, None) for p in ("N", ">", "<", "AA", "Normal", "")], ["", "H", "L", "A", "", ""], "a text result")
        self.assertEqual([f("A>", 13, 11, 15), f("A<", 13, 11, 15)], ["H", "L"], "as the summary read them, its words now the rule's")
        self.assertEqual([f("N", 15, 15, 60, "<15"), f("Normal", 5, None, 5, "5", "<"), f("N", 5, None, 5, "5")], ["L", "H", ""],
                         "a bound, a limit that leaves its edge out (#780)")
        for p in ("H", "L", "A", "AA", ""):   # what an import stores reads as it is
            for v, lo, hi in ((13, 11, 15), (16, 11, 15), (10, 11, 15), (13, None, None), (None, None, None)):
                stored = common.report_flag(p, v, lo, hi)
                self.assertEqual(f(stored, v, lo, hi), stored, (p, v, lo, hi))
        row = {"low": 8.6, "high": 10.3}   # (a range from Settings)
        self.assertEqual([ranges.judge(10.4, None, None, p, "10.4", row) for p in ("Normal", "N", "", ">")],
                         [(8.6, 10.3, "H", ranges.SOURCE)] * 3 + [(None, None, "H", ranges.REPORT)])
        self.assertEqual([summary.out_of_range({"flag": ranges.judge(v, lo, hi, p, str(v))[2]})
                          for p, v, lo, hi in (("N", 13, 11, 15), ("N", 16, 11, 15), (">", 13, 11, 15), ("<", 13, None, None), ("AA", 13, 11, 15),
                                               ("AA", 16, 11, 15), ("Normal", 13, None, None))],
                         [None, "High", "High", "Low", "Flagged", "High", None])
        # a result's copies: the first's "N" (no range) keeps no flag from the second's "H"; "AA" with no range takes the
        # other's range, then placed by it
        t = day(-2)
        data = lambda: {"labs": [{"name": "Potassium", "unit": "mmol/L", "imp": 1, "pts": [[t, 4.0, None, None, "N", "4.0"]]},
                                 {"name": "ALT", "unit": "U/L", "imp": 1, "pts": [[t, 60, None, None, "AA", "60"]]},
                                 {"name": "Potassium", "unit": "mmol/L", "imp": 2, "pts": [[t, 4.0, None, None, "H", "4.0"]]},
                                 {"name": "ALT", "unit": "U/L", "imp": 2, "pts": [[t, 60, 7, 56, "", "60"]]}]}
        got = [ranges.judge(p[1], *p[2:6])[2] for s in crossmatch.copies(data())["labs"] for p in s["pts"]]
        self.assertEqual(got, ["H"] * 4, "each copy as the one result: Potassium the second's H, ALT's AA placed High by 7–56")
        series = summary._series(crossmatch.copies(data()))
        self.assertEqual([summary.out_of_range(p) for n in ("Potassium", "ALT") for p in series[n]["pts"]], ["High", "High"],
                         "the summary's, once each, the same (the records' copies as crossmatch.copies gives them)")
        ks = {"name": "Potassium", "unit": "mmol/L"}
        self.assertEqual(crossmatch._carry([t, 4.0, None, None, "N", "4.0"], ks, [t, 4.0, None, None, "H", "4.0"], ks)[4], "H",
                         "Same result: the kept copy's “N” keeps no flag from the other's “H”")

    # a flag read by its letter or word, in a script (comments left out): a regex on its first letter (/^h/i,
    # /^\s*[hl]/i), a comparison with a flag's letter ("H", "L", "A", "HH", "LL", "AA", "N"), a case of one, a map or
    # list keyed by them or by the summary's words ({H: ...}, {High: ...}, ["H", "L"])
    FLAG_READS = re.compile(r"""/\^(?:\\s\*)?(?:\[[hlHL]{1,4}\]|[hlHL])/|[=!]==?\s*["'](?:[HLA]|HH|LL|AA|N)["']|["'](?:[HLA]|HH|LL|AA|N)["']\s*[=!]==?"""
                            r"""|\bcase\s*["'][HLA]["']|[{,]\s*["']?(?:H|HH|High)["']?\s*:|\[\s*["'](?:H|High)["']\s*,\s*["'](?:L|Low)["']""")

    def test_flags_read_in_one_place(self):
        """#845: no view reads a flag's letter itself. Every script in www/js reads a result's flag through ranges.js
        (readFlag for one as stored, FLAG_OF for its mark, word and way, flagWord, flagOut, flagSaysNeither, statusOf,
        flaggedWords): Labs' list marked a ◆ with ▼ ("H" or else ▼), Settings' tile preview read H and L only, and the
        lab panel counted a ◆ inside its range as outside it. ranges.js is the one file that may (FLAG_WAY, FLAG_OF)."""
        js_dir, found = os.path.join(ROOT, "www", "js"), []
        for n in sorted(os.listdir(js_dir)):
            if not n.endswith(".js") or n == "ranges.js":
                continue
            with open(os.path.join(js_dir, n), encoding="utf-8") as f:
                text = re.sub(r"/\*.*?\*/|(?<![:\"'`\\])//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group()), f.read(), flags=re.S)
            for m in self.FLAG_READS.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                found.append(f"www/js/{n}:{line}: {text.splitlines()[line - 1].strip()[:120]}")
        self.assertEqual(found, [], "a flag read by its letter outside ranges.js: read it with FLAG_OF, flagWord, flagOut or statusOf")
        for t, want in (('f === "H"', 1), ("/^h/i.test(f)", 1), ('/^\\s*[hl]/i.test(f)', 1), ('{H: "▲", L: "▼"}[f]', 1), ('{High: "▲ High"}', 1),
                        ('["H", "L"].includes(f)', 1), ('case "A":', 1), ('"L" !== f', 1), ('/^https?:/', 0), ('{value: "H", text: "High"}', 0),
                        ('d: "M0,0L1,1"', 0), ('abnMark(x, y, "H")', 0), ('/^\\d+$/', 0), ('{Hospital: 1}', 0), ('{L: LW, R}', 0), ('/^hi/', 0)):
            self.assertEqual(len(self.FLAG_READS.findall(t)), want, t)   # (the search itself)

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
    def test_a_draws_finding_says_a_diamond_as_flagged_on_its_report(self):
        """#1955 (#819): the Overview's headline and Labs' (lab-ledger.js drawFinding without flags: each lab's latest
        result in SERIES) counted every flagged result as outside its range, a ◆ too (a report's "A", inside its range or
        with none): "4 of 5 results from the Nov 18 draw are outside their reference range" for ▲ ▼ ▲ ◆ and one not
        flagged. Its ▲ and ▼ are outside, its ◆ flagged on its report, in the drawer's words (drawFinding with flags)."""
        cases = [["H", "L", "H", "A", ""], ["H", "A", "A", ""], ["A", ""], ["H", "L", ""], ["", ""]]
        js = """(() => { useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-18T12:00:00Z");
          const draw = Date.parse("2026-11-18T09:00:00Z"), pt = (ts, f) => Object.assign([ts, 1, 0, 2, f, "1"], {ts});
          return %s.map(flags => { SERIES.splice(0, SERIES.length, ...flags.map((f, i) => ({name: "Fictional lab " + i, pts: [pt(draw - 40 * DAY, "H"), pt(draw, f)]})),
              {name: "Heart rate", watch: true, pts: [pt(draw, "H")]});   // (a watch's day isn't a lab's result: not counted)
            return [drawFinding(draw, {upTo: Date.now()}), drawFinding(draw, {upTo: Date.now(), year: true}), drawFinding(draw, {flags})]; }); })()"""
        got = page_js(js % json.dumps(cases), ["dates.js", "ranges.js", "lab-ledger.js"], "var DAY = 864e5, SERIES = [];")
        want = ["3 of 5 results from the Nov 18 draw are outside their reference range; 1 is flagged on its report",
                "1 of 4 results from the Nov 18 draw is outside its reference range; 2 are flagged on their report",
                "Nothing from the Nov 18 draw is outside its reference range; 1 is flagged on its report",
                "2 of 3 results from the Nov 18 draw are outside their reference range",
                "Nothing from the Nov 18 draw is outside its reference range"]
        self.assertEqual([g[0] for g in got], want, "the Overview's headline (overview.js ovHeadline)")
        self.assertEqual([g[1] for g in got], [w.replace("Nov 18 draw", "Nov 18, 2026 draw") for w in want], "Labs' headline, its draw's year said (charts.js labsHead)")
        self.assertEqual([g[2] for g in got], want, "the drawer's finding for the same flags (drawer.js resultFinding)")

    # #874: the page reads a value as printed, its number and its bound, by ranges.js valueRead (and rangeCmp) only.
    # Every other pattern in www/js of a number's digits with a decimal mark (#870's, test_importers NUMBER_SHAPE), of a
    # decimal mark before digits (#888: lab-panel.js labDec's "\.(\d+)" read a result's decimals, so "4,5" had none), or
    # of a bound ("[<>", "≤|≥", "<=|"), by (file, the piece found): how many, and why it reads no value
    NUMBER_SHAPE = re.compile(r"\\d[+*]?\)?\(?(?:\?:)?(?:\\\.|\[[^\]]*[.,][^\]]*\])|\\d[+*]?,\\d|\[(?:\\d|0-9)[^\]]*[.,]|\\d\{1,3\}\(\?:[,.]"
                              r"|\[<>|≤\|≥|<=\||=<\||(?:\\\.|\[[^\]]*[.,][^\]]*\])\(?(?:\?:)?\\d")
    PAGE_NUMBERS = {
        ("drawer.js", r"\d+(?:[.,]"): (1, "factSays: a fact's one number as written, matched to a key fact's value as written"),
        ("nav.js", r"[\d."): (5, "Copy details: the browser's name and version from its user agent, for a bug report (#1405)"),
        ("supply.js", r"\.\d"): (1, "supplyCheck's SUPPLY_NUM: a count typed in a form, checked for the shape the server takes "
                                   "(med_supply), not a value as printed: valueRead's \"4,5\", bounds and exponents are refused "
                                   "there (refill 5, #1667)"),
        ("trends.js", "[<>"): (1, "rangeNote: a range as rangeWords writes it, kept on one line"),
        ("trends.js", r"[\d."): (2, "rangeNote: a range as rangeWords writes it, kept on one line"),
        ("util.js", r"[\d."): (1, "ipHost: an address"),
        ("util-app.js", r"[\d."): (2, "keepDates: a date kept on one line"),
        ("util.js", r"\d+)\."): (2, "ip4: an IP address"),
        ("util.js", r"\d+\."): (1, "ip4: an IP address"),
        ("util.js", r"\d[\d,]"): (1, "a heading's count, \"(1,234)\", left off the name an ⓘ says"),
    }

    def test_numbers_read_in_one_place_on_the_page(self):
        """#874: the page reads a value as printed by one reader, ranges.js valueRead (beside rangeCmp), as the server
        reads one by common.value_number (#870). units.js (ucNum, ucText, ucRange, ucSig and its own test of a bound) and
        drawer.js (rowSaid) had patterns of their own that read "=<5", "> OR = 60" and "4,5" as no number, so a converted
        unit said "=<5" as "0.500" (its bound gone) and a drawer row "> OR = 60" as text. Every pattern of a number's
        digits with a decimal mark, or of a bound, in www/js outside ranges.js is one PAGE_NUMBERS lists."""
        js_dir, found = os.path.join(ROOT, "www", "js"), collections.Counter()
        for n in sorted(os.listdir(js_dir)):
            if not n.endswith(".js") or n == "ranges.js":
                continue
            with open(os.path.join(js_dir, n), encoding="utf-8") as f:
                text = re.sub(r"/\*.*?\*/|(?<![:\"'`\\])//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group()), f.read(), flags=re.S)
            found.update((n, m.group()) for m in self.NUMBER_SHAPE.finditer(text))
        self.assertEqual(dict(found), {k: c for k, (c, _) in self.PAGE_NUMBERS.items()},
                         "a value read outside ranges.js: read it with valueRead (its number, bound and figures) or rangeCmp")
        for t, want in ((r"/^\s*([<>]=?|≤|≥)?\s*(-?\d+(?:\.\d+)?)\s*$/", 3), (r"/^\s*-?\d+(\.\d+)?\s*$/", 1), (r"/[\d.-]+/", 1),
                        (r"/^\s*[<>≤≥]/", 1), (r"/(<=|>=|=<|=>)/", 2), (r"/^\d{4}-\d{2}-\d{2}$/", 0), (r"/\d+/", 0), (r"/^(\d+)px$/", 0),
                        (r"/\.(\d+)/", 1), (r"/[.,](\d+)$/", 1), (r"/\.\d/", 1)):
            self.assertEqual(len(self.NUMBER_SHAPE.findall(t)), want, t)   # (the search itself)


# a portal export: ferritin with no range (twice), one with its own range, one flagged by the lab with no range,
# one in another unit; vitamin D with no range at all
DATA = {"built": day(0), "source": "fictional",
        "events": [{"id": 1, "t": day(-60), "k": "visit", "title": "Office visit"}],
        "details": {}, "costs": [], "upcoming": [],
        "labs": [{"name": "Ferritin", "unit": "ng/mL", "panel": "Iron", "n": 4, "txt": [],
                  "pts": [[day(-40), 230, None, None, "", "230"], [day(-30), 180, None, None, "", "180"],
                          [day(-20), 260, 30, 400, "", "260"], [day(-10), 15, None, None, "", "15"]]},
                 {"name": "Ferritin", "unit": "ug/L", "panel": "Iron", "n": 1, "txt": [], "pts": [[day(-50), 900, None, None, "", "900"]]},
                 {"name": "Vitamin D, 25-OH", "unit": "ng/mL", "panel": "", "n": 2, "txt": [],
                  "pts": [[day(-25), 12, None, None, "", "12"], [day(-5), 18, None, None, "L", "18"]]},
                 # #649: typed in with no range, the first before the visit
                 {"name": "Vitamin D", "unit": "ng/mL", "panel": "", "n": 4, "txt": [],
                  "pts": [[day(-70), 22, None, None, "", "22"], [day(-40), 26, None, None, "", "26"],
                          [day(-20), 34, None, None, "", "34"], [day(-5), 41, None, None, "", "41"]]},
                 # #717: the first typed in with no range, before the visit; the two since with their report's 3-17
                 {"name": "Folate", "unit": "ng/mL", "panel": "", "n": 3, "txt": [],
                  "pts": [[day(-70), 4, None, None, "", "4"], [day(-30), 6, 3, 17, "", "6"], [day(-10), 7, 3, 17, "", "7"]]}]}


class _Drawn:
    """A PDF page that keeps what's drawn on it: each text as (x0, x1, baseline, text), each polyline's points, each
    rectangle's (x0, x1), and each result's mark's x (a dot's, or a triangle's or diamond's middle)."""
    def __init__(self):
        self.texts, self.lines, self.rects, self.marks = [], [], [], []

    def text(self, x, y, s, size=10, bold=False, color=0):
        self.texts.append((x, x + summary.pdfdoc.width(s, size, bold), y, s))

    def text_right(self, x, y, s, size=10, bold=False, color=0):
        self.text(x - summary.pdfdoc.width(s, size, bold), y, s, size, bold, color)

    def polyline(self, pts, *a):
        self.lines.append(pts)

    def rect(self, x, y, w, h, *a):
        self.rects.append((x, x + w))

    def dot(self, x, y, *a):
        self.marks.append(x)

    def shape(self, pts, *a):
        self.marks.append(pts[0][0])

    def __getattr__(self, name):
        return lambda *a, **k: None


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbm.init()
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
        db = dbm.connect()
        uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uid["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (uid["lee"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "upload", fmt="fhir")
        db.close()
        cls.c = {}
        for n in PW:
            c = TestClient(main.app, base_url="http://testserver")
            assert c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
            cls.c[n] = c

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    def put(self, key, value, who="robin"):
        return self.c[who].put(f"/api/profiles/{self.pid}/settings/{key}", json={"value": value}, headers=H)

    def preview(self):
        r = self.c["kim"].post(f"/api/profiles/{self.pid}/summary/preview", headers=H, json={
            "appointment": None, "since": day(-45)[:10], "sections": ["out_of_range", "trends"], "labs": ["Ferritin", "Vitamin D, 25-OH"]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_1_settings(self):
        secs = self.c["robin"].get(f"/api/profiles/{self.pid}/settings/sections").json()["sections"]
        sec = next(s for s in secs if s["id"] == "ranges")
        # the birth date and sex are About this person's since #194 (Sharing; tests/test_person.py), not this section's
        self.assertEqual([s["key"] for s in sec["settings"]], ["ranges.overrides"])
        self.assertIn("range from settings", sec["help"])
        self.assertIn("About this person", sec["settings"][0]["help"])
        self.assertEqual(self.put("ranges.overrides", [row(low=300)]).status_code, 400)
        self.assertIn("low is above the high", self.put("ranges.overrides", [row(low=300)]).json()["detail"])
        self.assertEqual(self.put("ranges.birthDate", "1980-06-15").status_code, 404, "the old name is gone")
        person = f"/api/profiles/{self.pid}/person"
        self.assertEqual(self.c["robin"].put(person, json={"birthDate": "1980-02-30"}, headers=H).status_code, 400)
        self.assertEqual(self.c["kim"].put(person, json={"sex": "female"}, headers=H).status_code, 403, "a viewer can't change them")
        for body, who in [({"birthDate": "1980-06-15"}, "robin"), ({"sex": "female"}, "lee")]:
            r = self.c[who].put(person, json=body, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        r = self.put("ranges.overrides", [row(), row(lab="Vitamin D, 25-OH", low=30, high=100)], "lee")
        self.assertEqual(r.status_code, 200, r.text)
        merged = self.c["kim"].get(f"/api/profiles/{self.pid}/settings").json()
        self.assertEqual(ranges.config(merged)["birthDate"], "1980-06-15")
        self.assertEqual((merged["person"]["birthDate"], merged["person"]["sex"], len(merged["ranges"]["overrides"])), ("1980-06-15", "female", 2))
        db = dbm.connect()
        try:
            rows = db.execute("SELECT key, value, sealed FROM settings WHERE key LIKE 'ranges.%' OR key LIKE 'person.%'").fetchall()
        finally:
            db.close()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["value"] is None and r["sealed"] for r in rows), "encrypted, like other health settings")

    def test_2_summary(self):
        s = self.preview()
        oor = {r["name"]: r for r in s["out_of_range"]}
        fe = oor["Ferritin"]   # 230 high and 15 low by the range from settings; 180 in it; 260 in its own 30-400
        self.assertEqual((fe["value"], fe["flag"], fe["range"], fe["out"], fe["of"]), ("15", "Low", "20–200 (settings)", 2, 4))
        vd = oor["Vitamin D, 25-OH"]   # 12 low by the range from settings; 18 flagged L by its own lab, with no range
        self.assertEqual((vd["value"], vd["flag"], vd["range"], vd["out"]), ("18", "Low", "", 2))
        # the ferritin in ug/L, the same unit as ng/mL (#1540: in the first series' unit), in its row, not left out
        # (#781): its Then, before the visit, with no range (the one set is for ng/mL, as on the page: below)
        self.assertEqual([(t["name"], t["unit"]) for t in s["trends"]][:2], [("Ferritin", "ng/mL"), ("Vitamin D, 25-OH", "ng/mL")])
        self.assertEqual((s["trends"][0]["then"]["value"], s["trends"][0]["then"]["flag"]), ("900", None))
        tr = {t["name"]: t for t in s["trends"][::-1]}   # (a name's first row: Ferritin's in ng/mL)
        self.assertEqual([x[2:6] for x in tr["Ferritin"]["spark"]], [[None, None, None, None], ["High", 20, 200, "settings"],
                                                                    [None, 20, 200, "settings"], [None, 30, 400, None],
                                                                    ["Low", 20, 200, "settings"]],
                         "each with its flag and its own range, from settings where its report gives none, and said so (#299, #649)")
        self.assertEqual(tr["Ferritin"]["now"]["range"], "20–200 (settings)")
        self.assertIn("range from settings", s["settings_note"])
        self.assertIn("a range set under Labs and ranges", s["notice"])   # (owner OK 2026-12-24)
        r = self.c["kim"].post(f"/api/profiles/{self.pid}/summary/pdf", headers=H, json={
            "appointment": None, "since": day(-45)[:10], "sections": ["out_of_range", "trends"], "labs": ["Ferritin"]})
        self.assertEqual(r.status_code, 200, r.text[:200])
        text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
        self.assertIn("20–200 (settings)", text)
        self.assertIn("a range from settings, set by you", text)
        # a ferritin in ug/L (900) gets no range: it isn't the unit the range was set in, and nothing is converted
        pts = summary._series({"labs": [DATA["labs"][1]]}, {"overrides": [row()]})["Ferritin"]["pts"]
        self.assertEqual((pts[0]["lo"], pts[0]["hi"], pts[0]["rs"]), (None, None, "report"))

    def test_2_summary_charts(self):
        """#649: Vitamin D 22, 26, 34 and 41 typed with no range, a range from settings of 30–100: the trends' chart, its
        sparkline, the table and the PDF agree. The band is said to be from settings (the chart's end, its note), and
        the same results are flagged in all: 22 and 26 Low (22 the table's Then), 34 and 41 not (41 its Now)."""
        rows = [row(), row(lab="Vitamin D, 25-OH", low=30, high=100), row(lab="Vitamin D", low=30, high=100)]
        self.assertEqual(self.put("ranges.overrides", rows).status_code, 200)
        body = {"appointment": None, "since": day(-45)[:10], "sections": ["trends"], "labs": ["Vitamin D"]}
        r = self.c["kim"].post(f"/api/profiles/{self.pid}/summary/preview", headers=H, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        s = r.json()
        vd = next(t for t in s["trends"] if t["name"] == "Vitamin D")
        self.assertEqual([p[1:6] for p in vd["spark"]],
                         [[22, "Low", 30, 100, "settings"], [26, "Low", 30, 100, "settings"], [34, None, 30, 100, "settings"],
                          [41, None, 30, 100, "settings"]], "the chart's and sparkline's points: each flag, and its range from settings")
        self.assertEqual((vd["then"], vd["now"]["flag"], vd["now"]["range"]),
                         ({"value": "22", "date": day(-70)[:10], "flag": "Low"}, None, "30–100 (settings)"),
                         "the table's Then flagged as its chart is, against the row's range from settings (so its cell needn't "
                         "say it, #752), Now in range, its range from settings")
        self.assertNotIn("own", vd["now"], "Now: its range is the row's")
        self.assertIn("range from settings", s["settings_note"])
        self.assertTrue(summary.uses_settings({**vd, "now": {**vd["now"], "range": "30–100"}}), "its chart's band alone is enough for the note")
        r = self.c["kim"].post(f"/api/profiles/{self.pid}/summary/pdf", headers=H, json=body)
        self.assertEqual(r.status_code, 200, r.text[:200])
        text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
        self.assertIn(f"22 Low  {summary._short(day(-70)[:10])}", text, "Then, flagged in words")
        self.assertIn(f"41  {summary._short(day(-5)[:10])}", text, "Now, in range")
        self.assertIn("30–100 from settings", text, "the chart's band, said to be from settings at its end")
        self.assertIn("or, for a result whose report gives none, the range from settings", " ".join(text.split()), "the charts' note")
        self.assertIn("a range from settings, set by you", text)
        ops = b"".join(zlib.decompress(re.search(rb"stream\n(.*?)\nendstream", o, re.S)[1]) for o in r.content.split(b" obj")
                       if b"/FlateDecode" in o)
        self.assertEqual(ops.count(b" h f"), 2, "two triangles on the chart: 22 and 26, below their range; the sparkline's 41 a dot")

    def test_2_summary_mixed(self):
        """#717: #649's case mixed: Folate 4 typed with no range before the visit, 5–20 from settings, then 6 and 7 with
        their report's 3–17. The Then flagged against the range from settings says so in its cell, beside a row whose only
        range is the report's 3–17 (4 is inside it); the chart's earlier step, from settings, is marked so, not only its
        end; and the PDF's two notes say what each flag is judged against, a range from settings among them."""
        rows = [row(), row(lab="Vitamin D", low=30, high=100), row(lab="Folate", low=5, high=20)]
        self.assertEqual(self.put("ranges.overrides", rows).status_code, 200)
        body = {"appointment": None, "since": day(-45)[:10], "sections": ["out_of_range", "trends"], "labs": ["Folate", "Vitamin D"]}
        r = self.c["kim"].post(f"/api/profiles/{self.pid}/summary/preview", headers=H, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        s = r.json()
        fo = next(t for t in s["trends"] if t["name"] == "Folate")
        self.assertEqual(fo["then"], {"value": "4", "date": day(-70)[:10], "flag": "Low", "own": ["settings range", "5–20"]},
                         "Then flagged against the range from settings, which it carries")
        self.assertEqual((fo["now"], [p[1:6] for p in fo["spark"]]),
                         ({"value": "7", "date": day(-10)[:10], "flag": None, "range": "3–17"},
                          [[4, "Low", 5, 20, "settings"], [6, None, 3, 17, None], [7, None, 3, 17, None]]),
                         "Now in range by its report's 3–17; the chart's points each with its range and its source")
        r = self.c["kim"].post(f"/api/profiles/{self.pid}/summary/pdf", headers=H, json=body)
        self.assertEqual(r.status_code, 200, r.text[:200])
        text = " ".join("\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages).split())
        self.assertIn(f"Folate (ng/mL) 4 Low {summary._short(day(-70)[:10])} (settings range 5–20) 7", text, "the Then cell says what it's flagged against")
        self.assertIn("Each is judged against the range printed on its own report, or, where its report gives none, the range from "
                      "settings, its Range marked “(settings)”.", text, "the out-of-range note: Vitamin D's 26 is judged against one")
        self.assertIn("High or Low (in red): outside the range on that result's own report, or, where its report gives none, outside "
                      "the range from settings. A Then judged against a range other than its row's (its Now's) gives it in its cell "
                      "(“report range” or “settings range” and its numbers).", text, "the trends' note")
        # the chart: "from settings" over its first step (4's, from settings), the end the report's
        page, vpage, vd = _Drawn(), _Drawn(), next(t for t in s["trends"] if t["name"] == "Vitamin D")
        token = summary._DATES.set(("", TODAY.year))
        try:
            summary._chart(page, fo, ["Folate (ng/mL)"], 0, 200, 120)
            summary._chart(vpage, vd, ["Vitamin D (ng/mL)"], 0, 200, 120)
        finally:
            summary._DATES.reset(token)
        (a, b), = [(x0, x1) for x0, x1, _, t in page.texts if t.endswith("from settings")]
        (p4, p6, _), = page.lines
        self.assertLess((a + b) / 2, (p4[0] + p6[0]) / 2, "said over the first step, which ends halfway from 4 to 6")
        self.assertEqual([t for *_, t in vpage.texts if "settings" in t], ["30–100 from settings"], "one step, its end said as before (#649)")

    def copies_views(self, pid, token, body, when, seen, once, trends, out, days, both="Potassium"):
        """What the server gives of a profile's copies (tests/ranges_matrix.py's COPIES and UPLOADED): the records page's
        results (seen); the summary's points (once), its trends, out-of-range rows (both: one whose source names each
        import) and PDF (body: what's asked for); a share link's results (token); and each import's lab days (days:
        each row's test as printed and its result's flag, #782). -> the records"""
        c, word = self.c["robin"], M.SAID   # (a ◆ "Flagged", #819: ALT's and AST's "A", #817)
        db = dbm.connect()
        try:
            data = records.assemble(db, pid)
        finally:
            db.close()
        page = {}   # the records page's series (same.js joinSeries: by name and unit), each result by the one rule; one
        # that joins its test's first series (#1540, units.js applyUnits) in that one's unit, its value and range converted
        conv = lambda x, a: x if x is None else float(units.fmt(x * a, units.sig(repr(x))))
        for s in data["labs"]:
            to, a = s["join"] if s.get("join") else (s["unit"], None)
            page.setdefault((s["name"], to), []).extend([p[0], p[1] * a, conv(p[2], a), conv(p[3], a), *p[4:]] if a else p for p in s["pts"])
        edge = lambda p: p[7] if len(p) > 7 and p[7] else ""   # (#780: a one-sided range's edge, pts[7])
        page = {k: [[ranges.judge(p[1], p[2], p[3], p[4], p[5], None, edge(p))[2], p[2], p[3], *filter(None, [edge(p)])]
                    for p in page_once(pts)] for k, pts in page.items()}
        self.assertEqual(page, seen, f"{when}: the records page's results")
        series = list(summary.each(summary._series(data)))
        self.assertEqual({(s["name"], s["unit"]): [[p["flag"], p["lo"], p["hi"], *filter(None, [p["edge"]])] for p in s["pts"]] for s in series}, once,
                         f"{when}: the summary's results: a result twice once, with any range and flag either copy has")
        labels = [data["imports"][k]["label"] for k in sorted(data["imports"], key=int)]
        s = c.post(f"/api/profiles/{pid}/summary/preview", headers=H, json=body).json()
        cell = lambda x: x and [x["value"], x["flag"]]
        got = {(t["name"], t["unit"]): [cell(t["then"]), cell(t["now"]), (t["now"] or {}).get("range", "")] for t in s["trends"]}
        self.assertEqual(list(got.items()), list(trends.items()), f"{when}: the trends, each unit its row, the latest result's first")
        pts = collections.defaultdict(list)   # each day's results, in order (#847: two at one time)
        for x in series:
            for p in x["pts"]:
                pts[(x["name"], x["unit"], p["d"])].append([summary.out_of_range(p), p["lo"], p["hi"]])
        for t in s["trends"]:
            self.assertEqual([q[2:5] for q in t["spark"]], [r for d in dict.fromkeys(q[0] for q in t["spark"]) for r in pts[(t["name"], t["unit"], d)]],
                             f"{when}: {t['name']}'s chart")
        self.assertEqual({(o["name"], o["unit"]): [o["value"], o["flag"], o["range"], o["out"], o["of"]] for o in s["out_of_range"]},
                         out, f"{when}: out of range since then")
        k = next(o for o in s["out_of_range"] if o["name"] == both)
        self.assertEqual(k["source"], "; ".join(dict.fromkeys(labels)), f"{when}: the sources of both copies (each once: #868's typed twice)")
        r = c.post(f"/api/profiles/{pid}/summary/pdf", headers=H, json=body)
        self.assertEqual(r.status_code, 200, r.text[:200])
        text = " ".join("\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages).split())
        said = M.reported(when == "before")   # (#1540: a result shown in its series' unit, what was reported beside it)
        for (n, u), (v, f, rg, *_) in out.items():
            told = f" (reported {said[(n, u, v)]})" if (n, u, v) in said else ""
            self.assertIn(f"{v} {units.said(u)}{told} {f} {rg}", text, f"{when}: the PDF's out-of-range {n}")   # its unit as people write it (#1103)
        for n, u in trends:
            self.assertIn(f"{M.SHOWN.get(n, n)} ({units.said(u)})", text, f"{when}: the PDF's trend of {n} in {u}")
        view = TestClient(main.app, base_url="http://testserver").post("/api/share/view", json={"token": token}, headers=H).json()
        self.assertEqual({(x["name"], x["unit"]): [[q["flag"], q["lo"], q["hi"], q["range"], *filter(None, [q.get("edge")])] for q in x["results"][::-1]]
                          for x in view["results"]},
                         {k: [[word.get(f), lo, hi, summary.range_words(lo, hi, *e), *e] for f, lo, hi, *e in v] for k, v in once.items()},
                         f"{when}: a share link's results")
        # each import's lab days (#782): its rows named with their series (records._row_series), each flagged as its
        # result is judged (the drawer's flag, the Timeline's count): the kept copy's with the other's range, flag and
        # edge after Same result (crossmatch._carry), the other's rows folded into it and its lab day left out
        imps = sorted(data["imports"], key=int)
        got = {}
        for e in data["events"]:
            if e["k"] != "lab":
                continue
            rows = []
            for i in data["details"][str(e["id"])]["ids"]:
                d = data["details"][str(i)]
                for r, n in zip(d["rows"], d.get("series") or [None] * len(d["rows"])):
                    p = next((p for s in data["labs"] if s["name"] == n and s.get("imp") == e.get("imp") for p in s["pts"]
                              if p[0][:10] == e["t"][:10] and p[5] == r[1]), None)
                    rows.append((r[0], p and ranges.judge(p[1], p[2], p[3], p[4], p[5], None, edge(p))[2]))
            got[(imps.index(str(e["imp"])) + 1, (TODAY - datetime.date.fromisoformat(e["t"][:10])).days)] = rows
        self.assertEqual(got, days, f"{when}: each import's lab days, their rows' tests and flags")
        return data

    def test_2_summary_copies(self):
        """#781: one result twice (from two imports) and a lab in two units, through the server (tests/ranges_matrix.py's
        COPIES), before and after "Same result". The records page's results, each judged by the one rule (both copies, a
        series for each unit); the summary's points, trends, out-of-range rows and the sources they name, its PDF, and a
        share link: every result, a result twice once with any range and flag either copy has (ranges.copies), a lab in
        two units a row in each (none dropped: the latest's unit alone was kept, and a copy's Low lost). Then each pair
        linked as the same result: everywhere once, the older import's copy kept with the other's range and flag (a
        range in g/L given in g/dL, the kept copy's unit). A one-sided range's edge goes with its range (#780: "<5" kept
        with 5 left out, the copy High), and each import's lab days (#782) name their rows' series, each row's result
        flagged as COPIES_DAYS has it (the drawer's flags, the Timeline's counts), the other's rows folded into the kept
        one's after Same result. A copy's "A" with no range beside its other copy's range (#825 with #817, ALT's first
        and AST's second): placed by it whichever came first, High past it, "Flagged" inside it (#819)."""
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            pid = prof.create_profile(db, "Copies (fictional)", owner_id=owner)
            for imp, fmt in ((1, "csv"), (2, "fhir")):
                with dbm.transaction(db):
                    records.store(db, pid, M.copies(imp, TODAY), "upload", fmt=fmt)
        finally:
            db.close()
        c = self.c["robin"]
        self.assertEqual(c.put(f"/api/profiles/{pid}/settings/overview.keyLabs", json={"value": M.COPIES_LABS}, headers=H).status_code, 200)
        r = c.post(f"/api/profiles/{pid}/links", json={"sections": ["results"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        token = r.json()["path"].split("#", 1)[1]
        body = {"appointment": None, "since": M.day(M.COPIES_SINCE, TODAY)[:10], "sections": ["out_of_range", "trends"], "labs": []}

        data = self.copies_views(pid, token, body, "before", M.COPIES_SEEN, M.COPIES_ONCE, M.COPIES_TRENDS, M.COPIES_OUT, M.COPIES_DAYS)
        self.assertEqual(sorted(x["a"]["name"] for x in data["possible"]), M.COPIES_LINKED)
        for x in data["possible"]:
            self.assertEqual(c.post(f"/api/profiles/{pid}/same", json={"ref": x["ref"]}, headers=H).status_code, 201)
        self.copies_views(pid, token, body, "after Same result", M.COPIES_SAME, M.COPIES_SAME, M.COPIES_TRENDS_SAME, M.COPIES_OUT_SAME,
                          M.COPIES_DAYS_SAME)
        db = dbm.connect()
        try:
            prof.delete_profile(db, pid)
        finally:
            db.close()

    def upload(self, pid, name, text):
        """name and text uploaded to profile pid and imported as a person does (#846): through the import's preview, then
        saved. -> (the job at its preview, the job done)"""
        c = self.c["robin"]
        up = c.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
        self.assertEqual(c.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": name}, content=text.encode(), headers=H).status_code, 200)
        self.assertEqual(c.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H).status_code, 200)
        r = c.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        jid, seen = r.json()["id"], None

        def until(states):
            for _ in range(600):
                j = c.get(f"/api/profiles/{pid}/jobs/{jid}").json()
                if j["state"] in states:
                    return j
                time.sleep(0.05)
            self.fail(f"{name}: never {states}: {j}")
        seen = until(("preview", "failed"))
        self.assertEqual(seen["state"], "preview", seen)
        self.assertEqual(c.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={}, headers=H).status_code, 202)
        done = until(("done", "failed", "discarded"))
        self.assertEqual(done["state"], "done", done)
        return seen, done

    def test_2_uploaded_copies(self):
        """#846: one result twice through real uploads, in each order (tests/ranges_matrix.py's UPLOADED): a spreadsheet and
        a C-CDA document of the same results at one time, a range or a flag in one file only, each put through the
        import's preview and saved. The second's preview counted each result already here a duplicate by its test, time
        and value, and left its copy out with its range and flag: the spreadsheet first, every view said each unflagged
        and the C-CDA's lab day "Out of range"; the C-CDA first, the spreadsheet's lab day "None". Now its review says how
        many it adds again with its report's range and flag and skips none, and every view gives each as one result
        with them, each file's lab day flagging its rows. #847: two copies whose reports print different ranges (in the
        edge, in the limits) are two results in every view, each with its own range and flag."""
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
        finally:
            db.close()
        c = self.c["robin"]
        for order in M.UPLOAD_ORDERS:
            when = " then ".join(order)
            db = dbm.connect()
            try:
                pid = prof.create_profile(db, f"Uploaded copies, {when} (fictional)", owner_id=owner)
            finally:
                db.close()
            first, _ = self.upload(pid, *M.uploaded(order[0], TODAY))
            second, _ = self.upload(pid, *M.uploaded(order[1], TODAY))
            self.assertEqual({k: first["duplicates"].get(k, 0) for k in M.UPLOADED_HERE}, {"copies": 0, "results": 0}, f"{when}: the first's review")
            self.assertEqual({k: second["duplicates"].get(k, 0) for k in M.UPLOADED_HERE}, M.UPLOADED_HERE,
                             f"{when}: the second's review: its results already here added again with its report's range and flag, none skipped")
            self.assertEqual(second["duplicates"].get("brings"), M.UPLOADED_BRINGS[order[1]], f"{when}: what each copy brings (#868)")
            self.assertEqual([len(first["possible"]), len(second["possible"])], [0, M.UPLOADED_POSSIBLE], f"{when}: possible matches (#847's eGFR)")
            self.assertEqual(c.put(f"/api/profiles/{pid}/settings/overview.keyLabs", json={"value": M.UPLOADED_LABS}, headers=H).status_code, 200)
            r = c.post(f"/api/profiles/{pid}/links", json={"sections": ["results"]}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            body = {"appointment": None, "since": M.day(M.UPLOADED_SINCE, TODAY)[:10], "sections": ["out_of_range", "trends"], "labs": []}
            self.copies_views(pid, r.json()["path"].split("#", 1)[1], body, when, M.UPLOADED_SEEN, M.UPLOADED_SEEN, M.UPLOADED_TRENDS,
                              M.UPLOADED_OUT, M.uploaded_days(order), both="Sodium, Blood")
            db = dbm.connect()
            try:
                prof.delete_profile(db, pid)
            finally:
                db.close()

    def test_2_resent(self):
        """#869: the same record sent again by its source (tests/ranges_matrix.py's RESENT), a FHIR file's results
        uploaded, then uploaded again amended: a range corrected (and a Low taken back), a range given, a flag changed.
        The second added a copy of each, its lab day's rows reading the first's flags beside the new ranges. Now its
        review says it updates them, and every view gives one result each as the second file says, the lab day's rows
        with the ranges it prints now (RESENT_RANGES) beside their results' flags (RESENT_DAYS)."""
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            pid = prof.create_profile(db, "Sent again (fictional)", owner_id=owner)
        finally:
            db.close()
        c = self.c["robin"]
        self.upload(pid, *M.resent(0, TODAY))
        second, done = self.upload(pid, *M.resent(1, TODAY))
        self.assertEqual({k: second["duplicates"].get(k, 0) for k in M.RESENT_HERE}, M.RESENT_HERE, "the second's review: each updated in place")
        self.assertEqual((second["new"], done["counts"].get("updated")), (True, M.RESENT_HERE["updates"]), "and its save")
        self.assertEqual(c.put(f"/api/profiles/{pid}/settings/overview.keyLabs", json={"value": M.RESENT_LABS}, headers=H).status_code, 200)
        link = c.post(f"/api/profiles/{pid}/links", json={"sections": ["results"]}, headers=H)
        self.assertEqual(link.status_code, 200, link.text)
        body = {"appointment": None, "since": M.day(M.RESENT_SINCE, TODAY)[:10], "sections": ["out_of_range", "trends"], "labs": []}
        data = self.copies_views(pid, link.json()["path"].split("#", 1)[1], body, "sent again", M.RESENT_SEEN, M.RESENT_SEEN, M.RESENT_TRENDS,
                                 M.RESENT_OUT, M.RESENT_DAYS, both="Potassium, Blood")
        rows = [r for e in data["events"] if e["k"] == "lab" for i in data["details"][str(e["id"])]["ids"] for r in data["details"][str(i)]["rows"]]
        self.assertEqual([r[3] for r in rows], M.RESENT_RANGES, "each row's range as its source prints it now")
        db = dbm.connect()
        try:
            prof.delete_profile(db, pid)
        finally:
            db.close()

    def test_2_typed_copies(self):
        """#868: a result already here typed in again (tests/ranges_matrix.py's TYPED), Type them in's rule an upload's:
        kept as a copy only with its own row, and said by what it brings. The second save's rows are duplicates by key
        (each keyed by its test, time and value), so their labitems were left out while Potassium's and CRP's results,
        bringing a range, were kept: "won't be saved again", "Saved nothing new", and copies with no row of their own.
        Now each row says what it brings (TYPED_SAID), the save counts the two it adds and the one it leaves out, and
        every view gives each result as TYPED_SEEN, each typed import's lab day its own rows (TYPED_DAYS)."""
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            pid = prof.create_profile(db, "Typed again (fictional)", owner_id=owner)
        finally:
            db.close()
        c = self.c["robin"]
        first = c.post(f"/api/profiles/{pid}/manual", json={"rows": M.typed(0, TODAY)[0], "save": True}, headers=H)
        self.assertEqual(first.status_code, 200, first.text)
        rows = M.typed(1, TODAY)[0]
        j = c.post(f"/api/profiles/{pid}/manual", json={"rows": rows}, headers=H).json()
        self.assertEqual([x["copy"] for x in j["rows"]], M.TYPED_SAID, "what each row brings")
        self.assertEqual([x["duplicate"] for x in j["rows"]], [x is None for x in M.TYPED_SAID], "and which are duplicates")
        r = c.post(f"/api/profiles/{pid}/manual", json={"rows": rows, "save": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        saved = r.json()
        n = sum(1 for x in M.TYPED_SAID if x)
        self.assertEqual((saved["counts"]["typed"], saved["skipped"], saved["counts"]["results"]), ({"labs": n}, 1, n), "the save counts its copies")
        self.assertIsNotNone(saved["import_id"])
        self.assertEqual(c.put(f"/api/profiles/{pid}/settings/overview.keyLabs", json={"value": M.TYPED_LABS}, headers=H).status_code, 200)
        link = c.post(f"/api/profiles/{pid}/links", json={"sections": ["results"]}, headers=H)
        self.assertEqual(link.status_code, 200, link.text)
        body = {"appointment": None, "since": M.day(M.TYPED_SINCE, TODAY)[:10], "sections": ["out_of_range", "trends"], "labs": []}
        self.copies_views(pid, link.json()["path"].split("#", 1)[1], body, "typed again", M.TYPED_SEEN, M.TYPED_SEEN, M.TYPED_TRENDS,
                          M.TYPED_OUT, M.TYPED_DAYS, both="Potassium, Blood")
        db = dbm.connect()
        try:
            prof.delete_profile(db, pid)
        finally:
            db.close()

    def test_2_summary_latest_copies(self):
        """#825: one result twice at one time, its latest, a range on one copy only, in each import order (tests/
        ranges_matrix.py's LATEST), through the server: each copy is given the one result's range and flag
        (crossmatch.copies), so the records page shows it once and flagged (Labs and the Overview read it from there),
        each import's lab day flags its row (the drawer, the Timeline's badge), and the summary says it High."""
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            pid = prof.create_profile(db, "Latest copies (fictional)", owner_id=owner)
            for imp, fmt in ((1, "csv"), (2, "fhir")):
                with dbm.transaction(db):
                    records.store(db, pid, M.copies(imp, TODAY, M.LATEST), "upload", fmt=fmt)
            data = records.assemble(db, pid)
        finally:
            db.close()
        flag = lambda p: ranges.judge(p[1], *p[2:6], None, (p + [None] * 8)[7] or "")[2]
        page = {}
        for s in data["labs"]:
            page.setdefault(s["name"], []).extend(s["pts"])
        self.assertEqual({n: [[flag(p), p[2], p[3]] for p in page_once(pts)] for n, pts in page.items()}, M.LATEST_JUDGED,
                         "the records page's results: the latest once, flagged")
        latest = M.day(2, TODAY)
        self.assertEqual(sorted((s["name"], s["imp"], flag(p)) for s in data["labs"] for p in s["pts"] if p[0] == latest),
                         sorted((n, i, "H") for n in M.LATEST_LABS for i in {s["imp"] for s in data["labs"]}), "each copy flagged")
        imps = sorted(data["imports"], key=int)
        self.assertEqual(sorted((s["name"], imps.index(str(s["imp"])) + 1, s["pts"][int(n)][0] == latest, imps.index(str(f)) + 1)
                                for s in data["labs"] for n, f in (s.get("rangeFrom") or {}).items()),
                         [("Potassium", 2, True, 1), ("Sodium", 1, True, 2)],
                         "#834: the copy whose report gave no range says whose copy's did (Potassium's the first import's, Sodium's the second's)")
        got = {}
        for e in data["events"]:
            if e["k"] == "lab" and e["t"] == latest:
                rows = []
                for i in data["details"][str(e["id"])]["ids"]:
                    d = data["details"][str(i)]
                    for r, n in zip(d["rows"], d.get("series") or [None] * len(d["rows"])):
                        p = next((p for s in data["labs"] if s["name"] == n and s.get("imp") == e.get("imp") for p in s["pts"]
                                  if p[0][:10] == e["t"][:10] and p[5] == r[1]), None)
                        rows.append((n, p and flag(p)))
                got[(imps.index(str(e["imp"])) + 1, 2)] = rows
        self.assertEqual(got, M.LATEST_DAYS, "each import's lab day of the latest: its rows' series, each flagged")
        c = self.c["robin"]
        self.assertEqual(c.put(f"/api/profiles/{pid}/settings/overview.keyLabs", json={"value": M.LATEST_LABS}, headers=H).status_code, 200)
        s = c.post(f"/api/profiles/{pid}/summary/preview", headers=H, json={"appointment": None, "since": M.day(15, TODAY)[:10],
                                                                         "sections": ["out_of_range", "trends"], "labs": []}).json()
        self.assertEqual({o["name"]: [o["value"], o["flag"], o["range"]] for o in s["out_of_range"]},
                         {n: [v.split(" ")[0], "High", r.removeprefix("ref ")] for n, (v, r) in M.LATEST_OUT.items()}, "the summary's out of range")
        self.assertEqual({t["name"]: [t["then"]["value"], t["now"]["value"], t["now"]["flag"]] for t in s["trends"]},
                         {"Potassium": ["4.4", "5.2", "High"], "Sodium": ["141", "150", "High"]}, "the summary's trends: Then the result before")
        db = dbm.connect()
        try:
            prof.delete_profile(db, pid)
        finally:
            db.close()

    def test_2_summary_not_same(self):
        """#833: LATEST's latest pairs marked "Not the same" (tests/ranges_matrix.py's NOT_SAME_*): two results, each with
        its own range and flag, everywhere. The records page shows both (crossmatch.copies keeps them apart and says so,
        the series' "apart"), each import's lab day flags its own row, and the summary and a share link give both, the
        out-of-range row "1 of 2" and a trend's Now the flagged one. Undone, they're one result again."""
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            pid = prof.create_profile(db, "Not the same (fictional)", owner_id=owner)
            for imp, fmt in ((1, "csv"), (2, "fhir")):
                with dbm.transaction(db):
                    records.store(db, pid, M.copies(imp, TODAY, M.LATEST), "upload", fmt=fmt)
        finally:
            db.close()
        c = self.c["robin"]

        def data():
            db = dbm.connect()
            try:
                return records.assemble(db, pid)
            finally:
                db.close()

        possible = data()["possible"]
        self.assertEqual(sorted(x["a"]["name"] for x in possible), M.LATEST_LABS)
        ids = [c.post(f"/api/profiles/{pid}/same", json={"ref": x["ref"], "same": False}, headers=H).json()["id"] for x in possible]
        d = data()
        flag = lambda p: ranges.judge(p[1], *p[2:6], None, (p + [None] * 8)[7] or "")[2]
        page, apart = {}, {}
        for s in d["labs"]:
            page.setdefault(s["name"], []).extend(s["pts"])
            apart.setdefault(s["name"], []).extend((s.get("apart") or {}).get(str(n)) for n in range(len(s["pts"])))
        self.assertEqual([s["rangeFrom"] for s in d["labs"] if s.get("rangeFrom")], [], "#834: no range from the other, so none said")
        self.assertEqual({n: [[flag(p), p[2], p[3]] for p in page_once(pts, apart[n])] for n, pts in page.items()}, M.NOT_SAME_JUDGED,
                         "the records page's results: both, each its own range and flag")
        imps, latest, got = sorted(d["imports"], key=int), M.day(2, TODAY), {}
        for e in d["events"]:
            if e["k"] == "lab" and e["t"] == latest:
                rows = []
                for i in d["details"][str(e["id"])]["ids"]:
                    det = d["details"][str(i)]
                    for r, n in zip(det["rows"], det.get("series") or [None] * len(det["rows"])):
                        p = next((p for s in d["labs"] if s["name"] == n and s.get("imp") == e.get("imp") for p in s["pts"]
                                  if p[0][:10] == e["t"][:10] and p[5] == r[1]), None)
                        rows.append((n, p and flag(p)))
                got[(imps.index(str(e["imp"])) + 1, 2)] = rows
        self.assertEqual(got, M.NOT_SAME_DAYS, "each import's lab day of the latest: its own row's flag")
        self.assertEqual(c.put(f"/api/profiles/{pid}/settings/overview.keyLabs", json={"value": M.LATEST_LABS}, headers=H).status_code, 200)
        body = {"appointment": None, "since": M.day(M.NOT_SAME_SINCE, TODAY)[:10], "sections": ["out_of_range", "trends"], "labs": []}
        s = c.post(f"/api/profiles/{pid}/summary/preview", headers=H, json=body).json()
        self.assertEqual({o["name"]: [o["value"], o["flag"], o["range"], o["out"], o["of"]] for o in s["out_of_range"]}, M.NOT_SAME_OUT,
                         "the summary's out of range: one of the two")
        self.assertEqual({t["name"]: [t["then"]["value"], t["now"]["value"], t["now"]["flag"]] for t in s["trends"]}, M.NOT_SAME_TRENDS,
                         "the summary's trends: Now the flagged one")
        r = c.post(f"/api/profiles/{pid}/links", json={"sections": ["results"]}, headers=H)
        view = TestClient(main.app, base_url="http://testserver").post("/api/share/view", json={"token": r.json()["path"].split("#", 1)[1]},
                                                                       headers=H).json()
        self.assertEqual({x["name"]: [len(x["results"]), sorted(str(q["flag"]) for q in x["results"] if q["t"] == latest)] for x in view["results"]},
                         {n: [21, ["High", "None"]] for n in M.LATEST_LABS}, "a share link: both")
        for i in ids:   # undone: one result again, flagged
            self.assertEqual(c.delete(f"/api/profiles/{pid}/same/{i}", headers=H).status_code, 200)
        d = data()
        self.assertEqual({n: [[flag(p), p[2], p[3]] for p in page_once([p for s in d["labs"] if s["name"] == n for p in s["pts"]])]
                          for n in M.LATEST_LABS}, M.LATEST_JUDGED, "undone: one result again")
        db = dbm.connect()
        try:
            prof.delete_profile(db, pid)
        finally:
            db.close()

    def test_2_one_sided_ranges(self):
        """#780: a one-sided range keeps whether its limit includes its edge, from each importer that reads one through
        storage and the FHIR export, and the one rule honours it. The edge as printed and the rule on their own (5
        against "<5" is high, against "<=5" neither; 60 against ">60" low; ">=5" against "<5" high); then the matrix's
        one-sided cases (ranges_matrix PRINTED: "<5" then "<=5", ">60" then ">=60", at and past the edge, each spelled as
        reports print it, "less than 5", "=>60", "< OR = 5", #850) as a CSV, as Quest-like PDF reports ("< OR = 5"), as a
        FHIR bundle (a source's own high beside its printed "<5", a printed range alone) and as a C-CDA document (each
        range its text alone, no IVL, #827: it was dropped): each importer's
        points have the matrix's range and edge, each judged as JUDGED; and the FHIR
        export says a limit that leaves its edge out in its text alone (FHIR's low and high include theirs), which the
        FHIR importer reads back as it was, with each report's own flag (#817: a report's "A" inside its range came back
        with none). A value given as a bound (">=5", "<=60") is one in a FHIR bundle too, its Quantity's comparator, and
        read back (#870: the FHIR importer kept it as text, so neither had its number, range or flag)."""
        import types, zipfile
        from server import fhir_export
        from server.importers import ccda, common, csv_labs, fhir, pdf_labs
        self.assertEqual([common.range_edge(t, lo, hi) for t, lo, hi in [
            ("<5", None, 5), ("< 5 mg/L", None, 5), ("less than 5", None, 5), ("under 5", None, 5), ("<=5", None, 5),
            ("≤5", None, 5), ("=<5", None, 5), ("< OR = 5", None, 5), ("less than or equal to 5", None, 5), ("up to 5", None, 5),
            (">60", 60, None), ("> 60", 60, None), ("greater than 60", 60, None), (">=60", 60, None), ("≥ 60", 60, None),
            ("> OR = 60", 60, None), ("<5", None, 6), ("<5", 1, 5), ("3.5-5.1", 3.5, 5.1), ("<5,5", None, 5.5), ("", None, 5)]],
            ["<", "<", "<", "<", "", "", "", "", "", "", ">", ">", ">", "", "", "", "", "", "", "<", ""])
        self.assertEqual([ranges.flag(v, None, 5, ranges.comparator(t), e) for v, t, e in [
            (5, "5", "<"), (5, "5", ""), (4.9, "4.9", "<"), (5, ">=5", "<"), (5, ">=5", ""), (5, ">5", ""), (5, "<5", "<"), (5, "<=5", "<")]],
            ["H", "", "", "H", "", "H", "", ""])
        self.assertEqual([ranges.flag(v, 60, None, ranges.comparator(t), e) for v, t, e in [
            (60, "60", ">"), (60, "60", ""), (60.1, "60.1", ">"), (60, "<=60", ">"), (60, "<=60", ""), (60, "<60", ""), (60, ">60", ">")]],
            ["L", "", "", "L", "", "L", ""])

        rows, tmp = M.printed(TODAY), tempfile.mkdtemp(dir=TMP)
        edge = lambda p: p[7] if len(p) > 7 else ""

        def same(data, how):
            """each one-sided lab's points as the matrix has them: value, range, value as given and edge, the flag
            stored and as judged"""
            by = {s["name"]: s["pts"] for s in data["labs"]}
            for n in M.PRINTED:
                want = [[v, lo, hi, t, e, f, f] for (_, v, lo, hi, _, t), e, (f, *_) in zip(M.CASES[n], M.EDGES[n], M.JUDGED[n])]
                got = [[p[1], p[2], p[3], p[5], edge(p), ranges.judge(p[1], p[2], p[3], p[4], p[5], None, edge(p))[2], p[4]] for p in by.get(n, [])]
                self.assertEqual(got, want, f"{how}: {n}")

        with open(os.path.join(tmp, "one-sided.csv"), "w", encoding="utf-8") as f:
            f.write("Date,Time,Test,Value,Unit,Reference range\n" + "".join(f"{t[:10]},{t[11:16]},{n},{v},{u},{r}\n" for n, u, t, v, r, _ in rows))
        same(csv_labs.parse({"one-sided.csv": os.path.join(tmp, "one-sided.csv")})["data"], "a CSV")

        gen = types.ModuleType("pdf_fixture_generator")
        gen.__file__ = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "generate.py")
        with open(gen.__file__, encoding="utf-8") as f:
            exec(compile(f.read(), gen.__file__, "exec"), gen.__dict__)
        pdfs = {}   # (a range in words as Quest prints it, its column too narrow for "greater than or equal to 60 mL/min/1.73m2")
        quest = lambda r, n, j: (r if not re.search("[a-z]", r) else M.printed_range(*M.CASES[n][j][2:4], M.EDGES[n][j]))   # noqa: E731
        for t in sorted({r[2] for r in rows}):   # a report a day, Quest's way of printing "<=5": "< OR = 5"
            pdfs[f"quest-{t[:10]}.pdf"] = path = os.path.join(tmp, f"quest-{t[:10]}.pdf")
            gen.write(path, gen.quest([("MATRIX PANEL (FICTIONAL)", None)] + [(n, v, "", quest(r, n, j).replace("<=", "< OR = ").replace(">=", "> OR = "), u)
                                                                             for n, u, at, v, r, j in rows if at == t],
                                      collected=f"{t[5:7]}/{t[8:10]}/{t[:4]} / 08:00 EST"))
        same(pdf_labs.parse(pdfs)["data"], "PDF reports")   # (none printed: the range's, by the one rule, #817)

        def obs(i, n, u, t, v, r, j):
            c, (lo, hi) = ranges.comparator(v), M.CASES[n][j][2:4]
            q = {"value": float(v[len(c):]) if "." in v else int(v[len(c):]), "unit": u, **({"comparator": c} if c else {})}
            rr = {"text": r} if not M.EDGES[n][j] else {("high" if hi is not None else "low"): {"value": lo if hi is None else hi}, "text": r}   # a source's own limit beside "<5"
            return {"resource": {"resourceType": "Observation", "id": f"m{i}", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                                 "code": {"text": n}, "effectiveDateTime": t, "valueQuantity": q, "referenceRange": [rr]}}
        with open(os.path.join(tmp, "one-sided.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [obs(i, *r) for i, r in enumerate(rows)]}, f)
        same(fhir.parse({"one-sided.json": os.path.join(tmp, "one-sided.json")})["data"], "a FHIR bundle")
        with open(os.path.join(tmp, "one-sided.xml"), "w", encoding="utf-8") as f:
            f.write(M.ccda([r[:5] for r in rows]))
        same(ccda.parse({"one-sided.xml": os.path.join(tmp, "one-sided.xml")})["data"], "a C-CDA document, its ranges as text (#827)")

        db = dbm.connect()
        try:   # the FHIR export of the matrix's records, and read back
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            pid = prof.create_profile(db, "One-sided (fictional)", owner_id=owner)
            with dbm.transaction(db):
                records.store(db, pid, M.records(TODAY), "upload", fmt="csv")
            blob = b"".join(fhir_export.stream(fhir_export.plan(db, pid, {"labs"}), "robin", zone="America/New_York"))
            prof.delete_profile(db, pid)
        finally:
            db.close()
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            z.extract("bundle.json", tmp)
            bundle = json.loads(z.read("bundle.json"))
        said = {}
        for e in bundle["entry"]:
            r = e["resource"]
            if r["resourceType"] == "Observation" and r["code"].get("text") in M.PRINTED:
                rr = (r.get("referenceRange") or [{}])[0]
                said.setdefault(r["code"]["text"], []).append((r["effectiveDateTime"][:10], rr.get("low", {}).get("value"), rr.get("high", {}).get("value"), rr.get("text")))
        for n in M.PRINTED:   # "<5" as its text alone, "<=5" as a high of 5, with its lab day's row's text as printed (#782)
            want = [(None, None, r) if e else (lo, hi, r) for (_, _, lo, hi, *_), e, r in zip(M.CASES[n], M.EDGES[n], M.PRINTED[n])]
            self.assertEqual([x[1:] for x in sorted(said.get(n, []))], want, f"the FHIR export's {n}")
        back = fhir.parse({"bundle.json": os.path.join(tmp, "bundle.json")})["data"]
        same(back, "the FHIR export, read back")
        flags = {s["name"]: [p[4] for p in s["pts"]] for s in back["labs"]}
        for n in ("Chloride, Blood", "ALT"):   # a report's own flag with them, "A" too (#817: it came back with none)
            self.assertEqual(flags.get(n), [f * 2 if c else f for (f, *_), c in zip(M.JUDGED[n], M.critical(TODAY)[n])], f"the FHIR export's {n}, read back")   # (owner OK 2026-12-24)
        # #839: flags stored as printed ("N", ">", "HH", "Normal") go out as printed and come back as every view reads them
        # (a range from Settings stays out of the export, as out of a share link)
        self.assertEqual(flags.get("Calcium"), [f * 2 if c else f for (f, *_), c in zip(M.share_judged("Calcium"), M.critical(TODAY)["Calcium"])], "the FHIR export's Calcium, read back")   # (owner OK 2026-12-24)

    def test_2_one_sided_ranges_imported_before_780(self):   # #812
        """A result imported before #780 keeps its one-sided range's edge once upgraded: its point carries no edge (an
        importer since keeps it, pts[7]), so 5 against "<5" read in range. Start-up, once, gives each such point the edge
        its lab event's row printed (common.range_edge, as the importers read it now), so 5 is High, and 60 against
        ">60" Low; "<=5" keeps its edge, and a point with an edge already, or whose row prints no range, is left as it
        is. It says how many in one line."""
        from contextlib import redirect_stdout
        t, db = day(-3), dbm.connect()
        rows = [["Serum Amyloid A", "5", "mg/L", "<5", ""], ["C-Reactive Protein", "5", "mg/L", "<=5", ""],
                ["Ferritin", "4", "ng/mL", "", ""], ["Lipase", "60", "U/L", ">60", ""], ["Amylase", "110", "U/L", "<=110", ""],
                ["Platelet Count", "1250", "10*3/uL", "<1,250", ""], ["Glucose", "1,5", "mmol/L", ">1,5", ""]]
        data = {"events": [{"id": 1, "t": t, "k": "lab", "title": "7 lab results", "key": "x:labday:812"},
                           {"id": 2, "t": t, "k": "labitem", "title": "Lab results", "hidden": True, "key": "x:report:812"}],
                "details": {"1": {"type": "labday", "ids": [2]}, "2": {"type": "result", "order": "Lab results", "rows": rows}},
                "labs": [{"name": "Serum Amyloid A", "unit": "mg/L", "pts": [[t, 5, None, 5, "", "5"]]},
                         {"name": "C-Reactive Protein", "unit": "mg/L", "pts": [[t, 5, None, 5, "", "5"]]},
                         {"name": "Ferritin", "unit": "ng/mL", "pts": [[t, 4, None, 5, "", "4"]]},
                         {"name": "Lipase", "unit": "U/L", "pts": [[t, 60, 60, None, "", "60", None, ""]]},
                         {"name": "Amylase", "unit": "U/L", "pts": [[t, 110, None, 110, "", "110", None, "<"]]},
                         # read by its file's decimal commas, not kept (a comma-delimited spreadsheet's "1,250" is 1250, a
                         # semicolon-delimited one's "1,5" 1.5): as the point's own limit says it
                         {"name": "Platelet Count", "unit": "10*3/uL", "pts": [[t, 1250, None, 1250, "", "1250"]]},
                         {"name": "Glucose", "unit": "mmol/L", "pts": [[t, 1.5, 1.5, None, "", "1,5"]]}], "costs": []}
        try:
            pid = prof.create_profile(db, "Imported before 780 (fictional)")
            dbm.meta_set(db, records.EDGES, None)
            with redirect_stdout(io.StringIO()):
                records.backfill_edges(db)   # (every other profile's here first: this one's counted alone below)
            with dbm.transaction(db):
                records.store(db, pid, data, "upload", fmt="csv")
            said = lambda: {n: [summary.out_of_range(p) for p in s["pts"]] for n, s in summary._series(records.assemble(db, pid)).items()}   # noqa: E731
            edges = lambda: {s["name"]: [p[7] if len(p) > 7 else None for p in s["pts"]] for s in records.assemble(db, pid)["labs"]}   # noqa: E731
            self.assertEqual(said()["Serum Amyloid A"], [None], "as it read before")
            dbm.meta_set(db, records.EDGES, None)   # (an install upgraded to this version: not run yet)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(records.backfill_edges(db), 4)
            self.assertEqual(edges(), {"Serum Amyloid A": ["<"], "C-Reactive Protein": [None], "Ferritin": [None], "Lipase": [">"], "Amylase": ["<"],
                                       "Platelet Count": ["<"], "Glucose": [">"]})
            self.assertEqual(said(), {"Serum Amyloid A": ["High"], "C-Reactive Protein": [None], "Ferritin": [None], "Lipase": ["Low"], "Amylase": ["High"],
                                      "Platelet Count": ["High"], "Glucose": ["Low"]})
            self.assertRegex(out.getvalue(), r"^Kept the edge of 4 lab result\(s\)")
            self.assertEqual(len(out.getvalue().splitlines()), 1, "one line")
            self.assertIsNone(records.backfill_edges(db), "once")
        finally:
            db.close()
        with open(main.__file__, encoding="utf-8") as f:
            self.assertIn("records.backfill_edges(db)", f.read(), "at start-up")

    def test_2_text_ranges(self):
        """#827, #836: a range given as text alone, no low and high of a source's own (ranges_matrix RANGE_TEXT: AST's
        "10 - 40", "<40", "<=40", "≤ 40", "<40 U/L", "less than 40"), through each importer that reads one: a C-CDA
        document (as records() reads AST), a CareSpace export and a MyChart export. Each point has the matrix's range and
        edge, its flag stored and judged as JUDGED (CareSpace and MyChart dropped such a range: no range, no flag)."""
        from server.importers import carespace, ccda, epic_mychart
        tmp, n = tempfile.mkdtemp(dir=TMP), "AST"
        rows = M.text_ranged(n, TODAY)
        with open(os.path.join(tmp, "ranges.xml"), "w", encoding="utf-8") as f:
            f.write(M.ccda(rows))
        want = [[v, lo, hi, t, e, f, f] for (_, v, lo, hi, _, t), e, (f, *_) in zip(M.CASES[n], M.EDGES[n], M.JUDGED[n])]
        for how, data in (("a C-CDA document (#827)", ccda.parse({"ranges.xml": os.path.join(tmp, "ranges.xml")})["data"]),
                          ("a CareSpace export", carespace.parse(M.carespace(rows, os.path.join(tmp, "carespace")))["data"]),
                          ("a MyChart export", epic_mychart.parse(M.epic(rows, os.path.join(tmp, "mychart")))["data"])):
            pts = next((s["pts"] for s in data["labs"] if s["name"] == n), [])
            got = [[p[1], p[2], p[3], p[5], p[7] if len(p) > 7 else "", p[4], ranges.judge(p[1], p[2], p[3], p[4], p[5], None, p[7] if len(p) > 7 else "")[2]]
                   for p in pts]
            self.assertEqual(got, want, f"{how}: {n}")

    def _read_back(self, data, name="Read back"):
        """data stored in a profile of its own, as an import stores it, and its FHIR export read back by the FHIR
        importer: (the data read back, the bundle)."""
        import zipfile
        from server import fhir_export
        from server.importers import fhir
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            pid = prof.create_profile(db, f"{name} (fictional)", owner_id=owner)
            with dbm.transaction(db):
                records.store(db, pid, data, "upload", fmt="csv")
            blob = b"".join(fhir_export.stream(fhir_export.plan(db, pid, {"labs"}), "robin", zone="America/New_York"))
            prof.delete_profile(db, pid)
        finally:
            db.close()
        path = os.path.join(tempfile.mkdtemp(dir=TMP), "bundle.json")
        with zipfile.ZipFile(io.BytesIO(blob)) as z, open(path, "wb") as f:
            f.write(z.read("bundle.json"))
        with open(path, encoding="utf-8") as f:
            bundle = json.load(f)
        return fhir.parse({"bundle.json": path})["data"], bundle

    def _every_importer(self, rows, tmp):
        """rows [(test, unit, time, value as given, range as printed)] through every importer that reads lab results, as
        an upload is, and the FHIR export: [(how, its data, the rows' indexes it was given or None for all, the bundle
        or None)]. A spreadsheet (comma-delimited, and with semicolons, its values' decimal points commas), Quest-like
        PDF reports (the ASCII rows with a number in their range, each range its whole cell: Quest's font has no "≤" or
        "–"), a C-CDA document, a FHIR bundle (a bound as its Quantity's comparator), a CareSpace export and a MyChart
        export, each range its text alone; and the FHIR export read back, of the spreadsheet's import (each result's
        range as read) and of lab days whose rows have no result of their own (the export reading each row)."""
        import csv, types
        from server.importers import carespace, ccda, csv_labs, epic_mychart, fhir, pdf_labs
        out = []

        def sheet(name, delim):
            path = os.path.join(tmp, name)
            with open(path, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, delimiter=delim)
                w.writerow(["Date", "Time", "Test", "Value", "Unit", "Reference range"])
                w.writerows([t[:10], t[11:16], n, v.replace(".", ",") if delim == ";" else v, u, r] for n, u, t, v, r in rows)
            return csv_labs.parse({name: path})["data"]
        by_csv = sheet("rows.csv", ",")
        out += [("a spreadsheet", by_csv, None, None),
                ("a spreadsheet with semicolons and decimal commas", sheet("rows-eu.csv", ";"), None, None)]

        gen = types.ModuleType("pdf_fixture_generator")
        gen.__file__ = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "generate.py")
        with open(gen.__file__, encoding="utf-8") as f:
            exec(compile(f.read(), gen.__file__, "exec"), gen.__dict__)
        printable, pdfs = [i for i, (_, _, _, v, rng) in enumerate(rows) if v.isascii() and rng.isascii() and re.search(r"\d", rng)], {}
        for i in printable:   # a report a day, its range and unit one cell, the range read as a whole cell
            n, u, t, v, rng = rows[i]
            pdfs[f"quest-{t[:10]}.pdf"] = path = os.path.join(tmp, f"quest-{t[:10]}.pdf")
            gen.write(path, gen.quest([("MATRIX (FICTIONAL)", None), (n, v, "", rng, "" if rng.endswith(u) else u)],
                                      collected=f"{t[5:7]}/{t[8:10]}/{t[:4]} / 08:00 EST"))
        out.append(("PDF reports", pdf_labs.parse(pdfs)["data"], printable, None))

        with open(os.path.join(tmp, "rows.xml"), "w", encoding="utf-8") as f:
            f.write(M.ccda(rows))
        out.append(("a C-CDA document", ccda.parse({"rows.xml": os.path.join(tmp, "rows.xml")})["data"], None, None))
        with open(os.path.join(tmp, "rows.json"), "w", encoding="utf-8") as f:
            f.write(M.fhir(rows))
        out.append(("a FHIR bundle", fhir.parse({"rows.json": os.path.join(tmp, "rows.json")})["data"], None, None))
        out.append(("a CareSpace export", carespace.parse(M.carespace(rows, os.path.join(tmp, "carespace")))["data"], None, None))
        out.append(("a MyChart export", epic_mychart.parse(M.epic(rows, os.path.join(tmp, "mychart")))["data"], None, None))

        rowed = {"built": M.day(0, TODAY)[:10], "source": "fictional", "costs": [], "upcoming": [], "labs": [],
                 "events": [{"id": i + 1, "t": t, "k": "labitem", "title": "Matrix (fictional)"} for i, (_, _, t, _, _) in enumerate(rows)],
                 "details": {str(i + 1): {"type": "result", "order": "Matrix (fictional)", "rows": [[n, v, u, rng, ""]]}
                             for i, (n, u, _, v, rng) in enumerate(rows)}}
        for how, data in (("a spreadsheet's import", by_csv), ("rows alone", rowed)):
            back, bundle = self._read_back(data)
            out.append((f"the FHIR export of {how}, read back", back, None, bundle))
        return out

    def test_2_range_spellings(self):
        """#850: one parser of a range as text (common.range_text) for every importer, Type them in and the FHIR export.
        The ways a report prints a range (ranges_matrix SPELLINGS: "=>60", "< OR = 5", "less than or equal to 5",
        "greater than or equal to 60", "5,0 - 10,0" with decimal commas, "3.5-5.1", "<5", "under 5", #870's "5.0E3-1.0E4"
        and "<1.0E4" ...), each beside a value at or past its limit, give the same value, low, high, edge and flag
        through every importer (_every_importer: spreadsheets, Quest-like PDF reports, C-CDA, FHIR, CareSpace, MyChart and
        the FHIR export read back) and Type them in's check. The CSV importer and Type them in read "=>60" as a high of 60
        and "< OR = 5", "> OR = 60" and the words not at all; the C-CDA, FHIR, CareSpace and MyChart importers no decimal
        comma; a PDF report no words; the export "≤ 5", "< OR = 5" and "=>60" as text alone; and every one "<1.0E4" as a
        high of 1, "5.0E3-1.0E4" as none (#870)."""
        rows, tmp, (lab, unit) = M.spelled(TODAY), tempfile.mkdtemp(dir=TMP), M.SPELLED_AS
        want = [[float(v), lo, hi, e, f] for _, v, lo, hi, e, f in M.SPELLINGS]
        for how, data, only, bundle in self._every_importer(rows, tmp):
            pts = next((s["pts"] for s in data["labs"] if s["name"] == lab), [])   # [value, low, high, edge, flag]
            self.assertEqual([[p[1], p[2], p[3], p[7] if len(p) > 7 else "", p[4]] for p in pts],
                             [w for i, w in enumerate(want) if only is None or i in only], how)
            if how.endswith("rows alone, read back"):   # "≤ 5", "< OR = 5", "=>60" with their numbers (they went out as text alone)
                out = [((e["resource"].get("referenceRange") or [{}])[0]) for e in bundle["entry"] if e["resource"]["resourceType"] == "Observation"]
                self.assertEqual([[x.get("low", {}).get("value"), x.get("high", {}).get("value"), x.get("text")] for x in out],
                                 [[None if e else lo, None if e else hi, rng] for (rng, _, lo, hi, e, _) in M.SPELLINGS], "the export's ranges")

        r = self.c["robin"].post(f"/api/profiles/{self.pid}/manual", headers=H, json={"rows": [
            {"date": t[:10], "time": t[11:16], "test": n, "value": v, "unit": u, "range": rng} for n, u, t, v, rng in rows]})
        self.assertEqual(r.status_code, 200, r.text)
        typed = r.json()["rows"]
        self.assertEqual([[x["value"], x["low"], x["high"], x["edge"], x["flag"]] for x in typed], want, "Type them in's check")
        self.assertEqual([i for i, x in enumerate(typed) if "the range couldn't be read, so it isn't used for the flag" in x["notes"]],
                         [i for i, (_, _, lo, hi, *_) in enumerate(M.SPELLINGS) if lo is None and hi is None], "its notes")

    def test_2_bound_values(self):
        """#870: a value given as a bound, as reports print one (ranges_matrix BOUND_VALUES: "=<5", "≤ 5", "< 5", "≥60",
        "=>60", "> 10", ">= 60", "<0.5", Quest's "> OR = 60"), beside a range, gives the same number, comparator and flag through every
        importer (_every_importer: spreadsheets, Quest-like PDF reports, C-CDA, FHIR, CareSpace, MyChart) and Type them
        in's check, and through the FHIR export read back, of a spreadsheet's import and of rows alone. The export sent
        "=<5", "≤ 5" and "≥60" as text alone (its own reader read "<", "<=", ">" and ">=" only), and the FHIR importer
        kept every bound as text, so read back they had no number, range or flag."""
        rows, tmp, (lab, unit) = M.bounded(TODAY), tempfile.mkdtemp(dir=TMP), M.SPELLED_AS
        want = [[x, c, f] for _, _, x, c, f in M.BOUND_VALUES]
        for how, data, only, bundle in self._every_importer(rows, tmp):
            pts = next((s["pts"] for s in data["labs"] if s["name"] == lab), [])   # [value, its comparator, flag]
            self.assertEqual([[p[1], ranges.comparator(p[5]), p[4]] for p in pts], [w for i, w in enumerate(want) if only is None or i in only], how)
            if bundle:   # each a Quantity with its comparator (FHIR's "<", "<=", ">=", ">")
                q = [e["resource"].get("valueQuantity") or {} for e in bundle["entry"] if e["resource"]["resourceType"] == "Observation"]
                self.assertEqual([[x.get("value"), x.get("comparator")] for x in q], [[x, c] for _, _, x, c, _ in M.BOUND_VALUES], how)
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/manual", headers=H, json={"rows": [
            {"date": t[:10], "time": t[11:16], "test": n, "value": v, "unit": u, "range": rng} for n, u, t, v, rng in rows]})
        self.assertEqual(r.status_code, 200, r.text)
        # (#875: with its comparator as read, for its check line to say "≤ 5 U/L", not "5 U/L")
        self.assertEqual([[x["value"], x["cmp"], x["flag"]] for x in r.json()["rows"]], [[x, c, f] for _, _, x, c, f in M.BOUND_VALUES],
                         "Type them in's check")

    def test_2_commas_in_each_mode(self):
        """#859: no thousands follow a leading 0 (common.number_text). ranges_matrix COMMAS' numbers ("0,500", "0,05",
        "1,250", "12,500", and #870's "1.2E-3" and "5,0E3"), each as a value and in a range ("<0,500"), read as each mode
        reads them: where a file's commas group thousands (a comma-delimited spreadsheet that writes decimal points, Type
        them in, and Quest's PDF reports, a US lab's whose layout says so) "0,500" is unread, kept as printed and said so
        (the upload's warning, Type them in's notes), "1,250" 1250; where they're decimal (a spreadsheet with semicolons, or
        with "0,500" among its values) "0,500" is 0.5 and "1,250" 1.25; where that isn't known (C-CDA, FHIR, CareSpace,
        MyChart, a PDF report from a lab whose layout doesn't say) "0,500" is 0.5 and "1,250" unread, as a value (#870: the
        PDF read "0,500" as 500 whatever its lab, "0,05" not at all) and in a range. And the FHIR
        export of each import, read back, has the same values, ranges and flags (#870: it sent "0,500" and "1,250" as
        text alone, so they came back with no number, range or flag; a limit printed "<1,250" in a file whose commas
        group thousands came back with none, and one its import couldn't read, "<0,500" there, as 0.5)."""
        import csv, types
        from unittest import mock
        from server.importers import carespace, ccda, csv_labs, epic_mychart, fhir, pdf_labs, pdf_layouts
        tmp, (lab, unit) = tempfile.mkdtemp(dir=TMP), M.SPELLED_AS
        nums = list(M.COMMAS)
        values = [(lab, unit, M.day(100 - i, TODAY), n, "") for i, n in enumerate(nums)]   # each a value, no range
        ranged = [(lab, unit, M.day(50 - i, TODAY), "5", "<" + n) for i, n in enumerate(nums)]   # 5 beside "<0,500"...
        flags = lambda highs: [ranges.flag(5, None, h, "", "<") for h in highs]   # noqa: E731  (5 against each, its edge left out)
        want = lambda mode, kept=True: ([M.COMMAS[n][mode] if kept else None for n in nums], [M.COMMAS[n][mode] for n in nums],   # noqa: E731
                                        flags(M.COMMAS[n][mode] for n in nums))

        def read(data):
            """[each value as read (None: kept as text)], [each range's high as read], [each ranged one's flag]"""
            s = next((s for s in data["labs"] if s["name"] == lab), {"pts": [], "txt": []})
            at = {p[0][:16]: p for p in s["pts"]}
            return ([(at.get(t[:16]) or [None, None])[1] for _, _, t, _, _ in values],
                    [(at.get(t[:16]) or [None] * 4)[3] for _, _, t, _, _ in ranged],
                    [(at.get(t[:16]) or [None] * 5)[4] for _, _, t, _, _ in ranged])

        def back(data, how):   # the FHIR export of an import, read back: the same values, ranges and flags (#870)
            self.assertEqual(read(self._read_back(data, "Commas")[0]), read(data), f"the FHIR export of {how}, read back")

        def sheet(name, delim, extra):
            path = os.path.join(tmp, name)
            with open(path, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, delimiter=delim)
                w.writerow(["Date", "Time", "Test", "Value", "Unit", "Reference range"])
                w.writerows([t[:10], t[11:16], n, v, u, r] for n, u, t, v, r in values + ranged + extra)
            return csv_labs.parse({name: path})
        points = [("Potassium", "mmol/L", M.day(10, TODAY), "4.2", "3.5 - 5.1")]   # (writes decimal points)
        commas = [("Potassium", "mmol/L", M.day(10, TODAY), "4,2", "3,5 - 5,1")]   # (writes decimal commas)
        thousands = sheet("in-thousands.csv", ",", points)
        self.assertEqual(read(thousands["data"]), want(M.IN_THOUSANDS), "a comma-delimited spreadsheet that writes decimal points")
        self.assertIn("1 value couldn't be read as a number, so it was kept as text, not charted: in-thousands.csv line 2 ('0,500').",
                      thousands["warnings"])
        self.assertIn(f"1 range couldn't be read, so it isn't used for the flag: in-thousands.csv line {2 + len(nums)} ('<0,500').",
                      thousands["warnings"])
        back(thousands["data"], "a comma-delimited spreadsheet")
        for name, delim, extra, how in (("decimal.csv", ";", commas, "a spreadsheet with semicolons"),
                                        ("decimal-quoted.csv", ",", [], "a comma-delimited one with \"0,500\" among its values")):
            data = sheet(name, delim, extra)["data"]
            self.assertEqual(read(data), want(M.DECIMAL), how)
            back(data, how)

        r = self.c["robin"].post(f"/api/profiles/{self.pid}/manual", headers=H, json={"rows": [
            {"date": t[:10], "time": t[11:16], "test": n, "value": v, "unit": u, "range": rng} for n, u, t, v, rng in values + ranged]})
        self.assertEqual(r.status_code, 200, r.text)
        typed = r.json()["rows"]
        self.assertEqual(([x["value"] for x in typed[:len(nums)]], [x["high"] for x in typed[len(nums):]], [x["flag"] for x in typed[len(nums):]]),
                         want(M.IN_THOUSANDS), "Type them in")
        self.assertEqual([[n for n in x["notes"] if "read" in n or "not a number" in n] for x in typed],
                         [["not a number: kept as a text result, not charted"] if M.COMMAS[n][M.IN_THOUSANDS] is None else [] for n in nums]
                         + [["the range couldn't be read, so it isn't used for the flag"] if M.COMMAS[n][M.IN_THOUSANDS] is None else []
                            for n in nums], "Type them in's notes")

        # where decimal commas aren't known: a value as printed (C-CDA's text, CareSpace's, a PDF report's), a range as
        # text alone (a FHIR bundle's and a MyChart export's values are numbers of their own) and a PDF report's range cell
        docs = {}   # (a document a result: the export finds a report's rows at its time)
        for i, row in enumerate(values + ranged):
            docs[f"commas-{i}.xml"] = path = os.path.join(tmp, f"commas-{i}.xml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(M.ccda([row]))
        with open(os.path.join(tmp, "commas.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": {
                "resourceType": "Observation", "id": f"c{i}", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                "code": {"text": n}, "effectiveDateTime": t, "valueQuantity": {"value": 5, "unit": u}, "referenceRange": [{"text": rng}]}}
                for i, (n, u, t, v, rng) in enumerate(ranged)]}, f)
        gen = types.ModuleType("pdf_fixture_generator")
        gen.__file__ = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "generate.py")
        with open(gen.__file__, encoding="utf-8") as f:
            exec(compile(f.read(), gen.__file__, "exec"), gen.__dict__)
        pdfs = {}
        for n, u, t, v, rng in values + ranged:
            pdfs[f"quest-{t[:10]}.pdf"] = path = os.path.join(tmp, f"quest-{t[:10]}.pdf")
            gen.write(path, gen.quest([("COMMAS (FICTIONAL)", None), (n, v, "", rng, u)], collected=f"{t[5:7]}/{t[8:10]}/{t[:4]} / 08:00 EST"))
        by_pdf = pdf_labs.parse(pdfs)   # (Quest's: a US lab's, so its commas group thousands)
        pdf_labs._cache.clear()
        with mock.patch.object(pdf_layouts, "layouts", lambda: [M.pdf_layout_unsaid()]):
            unsaid_pdf = pdf_labs.parse(pdfs)
        for how, data, kept in (("C-CDA documents", ccda.parse(docs)["data"], True),
                                ("a FHIR bundle", fhir.parse({"commas.json": os.path.join(tmp, "commas.json")})["data"], False),
                                ("a CareSpace export", carespace.parse(M.carespace(values + ranged, os.path.join(tmp, "carespace")))["data"], True),
                                ("a MyChart export", epic_mychart.parse(M.epic(ranged, os.path.join(tmp, "mychart")))["data"], False),
                                ("PDF reports from a lab whose layout doesn't say its decimal mark", unsaid_pdf["data"], True)):
            self.assertEqual(read(data), want(M.UNKNOWN, kept), how)
            back(data, how)
        self.assertEqual(read(by_pdf["data"]), want(M.IN_THOUSANDS), "Quest's PDF reports")
        back(by_pdf["data"], "Quest's PDF reports")
        for out, mode in ((by_pdf, M.IN_THOUSANDS), (unsaid_pdf, M.UNKNOWN)):   # a PDF report's says each, as a spreadsheet's does
            self.assertEqual(sorted(w for w in out["warnings"] if "couldn't be read" in w), sorted(
                [f"quest-{t[:10]}.pdf: 1 value couldn't be read as a number, so it was kept as text, not charted: {lab} ('{v}')."
                 for _, _, t, v, _ in values if M.COMMAS[v][mode] is None]
                + [f"quest-{t[:10]}.pdf: 1 range couldn't be read, so it isn't used for the flag: {lab} ('{r}')."
                   for _, _, t, _, r in ranged if M.COMMAS[r[1:]][mode] is None]), mode)

    def test_2_read_again_adds_nothing(self):
        """#874: a file read again after #870 changed its reading between text and a number adds nothing. #870's
        spellings (ranges_matrix BOUND_VALUES' "=<5", "≤ 5", "≥60", "> 10"...; COMMAS' "0,500", "1,250", "1.2E-3",
        "5,0E3"...; commas_back()'s two spreadsheets) through every importer (_every_importer) and the FHIR export of the
        spreadsheets' import read back, each stored as an older reading kept it (ranges_matrix read_before(): each result
        as text, as given or as printed, as the FHIR importer kept a bound, C-CDA "4,5" and the export sent "=<5" and
        "1,250"; and each text result now a point, as a PDF report's "1,250" was), then read again as it reads now; and
        the other way round. preview.find matched points only with points and text only with text, so each was added again beside
        its older copy."""
        import copy
        from server import preview
        from server.importers import csv_labs
        tmp, (lab, unit) = tempfile.mkdtemp(dir=TMP), M.SPELLED_AS
        rows = M.bounded(TODAY) + [(lab, unit, M.day(60 - i, TODAY), n, "") for i, n in enumerate(M.COMMAS)]
        printed = {t[:10]: v for _, _, t, v, _ in rows}   # (a day each)
        reads = [(how, data, lambda s, p: printed.get(str(p[0])[:10])) for how, data, *_ in self._every_importer(rows, tmp)]
        for name, text in M.commas_back(TODAY):   # #870's two spreadsheets, and the FHIR export of each's import read back
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                f.write(text)
            data = csv_labs.parse({name: os.path.join(tmp, name)})["data"]
            sent = {(s["name"], str(p[0])[:10]): p[5] for s in data["labs"] for p in s["pts"]}   # what the export sent as text
            reads += [(name, data, None), (f"{name}'s FHIR export, read back", self._read_back(data, "Commas")[0],
                                           lambda s, p, sent=sent: sent.get((s["name"], str(p[0])[:10])))]

        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            for how, data, text in reads:
                older = M.read_before(data, text)
                self.assertTrue(any(s.get("txt") for s in older["labs"]), how)
                for first, then, which in ((older, data, "read again as it reads now"), (data, older, "an older reading of it again")):
                    pid = prof.create_profile(db, "Read again (fictional)", owner_id=owner)
                    with dbm.transaction(db):
                        records.store(db, pid, copy.deepcopy(first), "upload", fmt="csv")
                    dups = preview.find(db, pid, "csv", then)
                    new = preview.trim(then, dups)
                    self.assertEqual(([(s["name"], [p[5] for p in s["pts"]], s.get("txt")) for s in new["labs"] if isinstance(s, dict)],
                                      preview.adds_anything(new), preview.updates(dups)), ([], False, 0), f"{how}: {which}")
                    prof.delete_profile(db, pid)
        finally:
            db.close()

    def test_2_summary_matrix(self):
        """#752: one rule for a result's range, flag and source, through the server. The matrix (tests/ranges_matrix.py): a
        report's range then none; none then a report's; Settings then a report's; a report's then Settings; a range that
        changes; "<" and ">" values at and past each edge of a report's range and of one from Settings. The same flags,
        ranges and sources in the summary's points, its cells (each Then judged against a range other than its row's
        names it), its out-of-range rows, its notes, the PDF's cells and charts (a band step for each result with a
        range, none beside one without, each said with its source) and a share link (its report's ranges only); the
        importers' flag the same rule."""
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()["id"]
            pid = prof.create_profile(db, "Matrix (fictional)", owner_id=owner)
            with dbm.transaction(db):
                records.store(db, pid, M.records(TODAY), "upload", fmt="csv")
        finally:
            db.close()
        c, labs = self.c["robin"], list(M.CASES)
        for key, value in (("ranges.overrides", M.OVERRIDES), ("overview.keyLabs", labs)):
            self.assertEqual(c.put(f"/api/profiles/{pid}/settings/{key}", json={"value": value}, headers=H).status_code, 200)
        db = dbm.connect()
        try:
            data = records.assemble(db, pid)
            cfg = ranges.config(settings.merged(db, pid, owner))
        finally:
            db.close()
        # #782: each lab day's rows named with their series, as the page reads their flags: "CHLORIDE" is Chloride,
        # Blood's, "CREAT" Creatinine's
        rows = {e["t"]: data["details"][str(e["id"])] for e in data["events"] if e["k"] == "labitem"}
        self.assertEqual({t: r.get("series") for t, r in rows.items()}, {M.day(d, TODAY): [n for n, _ in M.day_results(d)] for d in M.draw_days()})
        self.assertEqual({r[0] for d in rows.values() for r in d["rows"]} - set(labs), {"CHLORIDE", "CREAT"})
        series = summary._series(data, cfg)
        judged = {n: [[p["flag"], p["lo"], p["hi"], p["rs"]] for p in series[n]["pts"]] for n in labs}
        self.assertEqual(judged, M.JUDGED, "each result judged by the one rule: its report's, worked out against its report's "
                                           "range, or a range from settings (\"<15\" against a low of 15 is low)")
        self.assertEqual({n: [p["edge"] for p in series[n]["pts"]] for n in labs}, {n: M.edges(n) for n in labs},
                         "each one-sided range keeps whether its limit includes its edge (#780)")
        # the band's steps: each covers the results with its range, none beside a result without one, each said with its source
        for n in labs:
            ts = [datetime.date.fromisoformat(p["d"]).toordinal() for p in series[n]["pts"]]
            got = [[[i for i, t in enumerate(ts) if a < t < b], f"{summary.range_words(lo, hi, e)} {summary.band_source(rs)}"]
                   for a, b, lo, hi, rs, e in ranges.steps([(t, p["lo"], p["hi"], p["rs"], p["edge"]) for t, p in zip(ts, series[n]["pts"])],
                                                           -float("inf"), float("inf"))]
            self.assertEqual(got, M.STEPS[n], n)
        # the importers' flag is the rule's (common.report_flag, #817): a CSV's "<30" against its own 30–110 is low, as
        # Labs and the summary say
        from server.importers import common
        for d, v, lo, hi, f, t in M.CASES["Amylase"]:
            self.assertEqual(common.report_flag("", v, lo, hi, ranges.comparator(t)), ranges.flag(v, lo, hi, ranges.comparator(t)), t)
        self.assertEqual([ranges.flag(30, 30, 110, ranges.comparator(t)) for t in ("<30", "<=30", "≤30", "30", ">=30")], ["L", "", "", "", ""])
        self.assertEqual([ranges.flag(110, 30, 110, ranges.comparator(t)) for t in (">110", ">=110", "≥110", "110", "<=110")], ["H", "", "", "", ""])

        body = {"appointment": None, "since": M.day(M.SINCE, TODAY)[:10], "sections": ["out_of_range", "trends"], "labs": labs}
        r = c.post(f"/api/profiles/{pid}/summary/preview", headers=H, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        s = r.json()
        tr = {t["name"]: t for t in s["trends"]}
        for n, (then, now, rng) in M.TRENDS.items():
            cell = lambda x: (x["value"], x["flag"], x.get("own"))
            self.assertEqual((cell(tr[n]["then"]), cell(tr[n]["now"]), tr[n]["now"]["range"]), (then, now, rng), n)
            line = [p for p in series[n]["pts"] if p["d"] <= body["since"]][-1:] + [p for p in series[n]["pts"] if p["d"] > body["since"]]
            want = [[M.SAID.get(j[0]), j[1], j[2], ranges.SOURCE if j[3] == ranges.SOURCE else None]
                    for p, j in zip(series[n]["pts"], M.JUDGED[n]) if p in line]
            self.assertEqual([q[2:6] for q in tr[n]["spark"]], want, f"{n}: the chart's and sparkline's points")
            self.assertEqual([q[7] for q in tr[n]["spark"]], [e for p, e in zip(series[n]["pts"], M.edges(n)) if p in line],
                             f"{n}: the chart's points' edges (#780)")
        oor = {o["name"]: [o["value"], o["flag"], o["range"], o["out"], o["of"]] for o in s["out_of_range"]}
        self.assertEqual(oor, M.OUT_OF_RANGE, "out of range since then: \"<30\", \"<25\", \">110\" and \">120\" among them")
        notes = s["notes"]
        self.assertIn("A Then judged against a range other than its row's (its Now's) gives it in its cell", notes["trends"])
        self.assertIn(summary.BOUND_NOTE.strip(), notes["trends"])
        self.assertIn(summary.BOUND_NOTE.strip(), notes["out_of_range"])
        self.assertIn("or, where its report gives none, the range from settings", notes["out_of_range"])
        self.assertIn("each step marked “on report” or “from settings”, none beside a result with neither", notes["charts"])
        # #819: Chloride, Blood's "A" (◆, inside its range) is "Flagged", and the notes and the heading say what that is
        self.assertIn(f"how many of the results since then were {M.flagged(['A'], 'short')}.", notes["out_of_range"])
        for k in ("out_of_range", "trends"):
            self.assertIn(M.FLAGGED_NOTE, notes[k], f"#819: the {k} note says what Flagged is")
        self.assertIn("; a red diamond, one flagged on its report.", notes["charts"])
        for form, (plain, a) in M.FLAGGED_WORDS.items():
            self.assertEqual([ranges.flagged_words(f, form) for f in ([], ["H", "Low"], ["High", "A"], ["Flagged"])], [plain, plain, a, a], form)

        r = c.post(f"/api/profiles/{pid}/summary/pdf", headers=H, json=body)
        self.assertEqual(r.status_code, 200, r.text[:200])
        text = " ".join("\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages).split())
        self.assertIn(f"{M.flagged(['A'], 'short').capitalize()} since", text, "#819: the PDF's heading says a ◆ is in it")
        for n, (then, _, _) in M.TRENDS.items():
            words = f"{then[0]}{' ' + then[1] if then[1] else ''} {summary._short(tr[n]['then']['date'])}"
            self.assertIn(words + (f" ({' '.join(w for w in then[2] if w)})" if then[2] else ""), text, f"{n}: the PDF's Then cell")
        for note in (notes["trends"], notes["out_of_range"], notes["charts"]):
            self.assertIn(note, text)
        token = summary._DATES.set(("", TODAY.year))
        try:
            for n in labs:
                page, row = _Drawn(), tr[n]
                summary._chart(page, row, [n], 0, 200, 120)
                covered = [any(a <= x <= b for a, b in page.rects) for x in page.marks]
                spark = [p for p in series[n]["pts"] if p["d"] <= body["since"]][-1:] + [p for p in series[n]["pts"] if p["d"] > body["since"]]
                self.assertEqual(covered, [p["lo"] is not None or p["hi"] is not None for p in spark], f"{n}: a band under each result with a range only")
                said = [t for *_, t in page.texts if t.endswith(("on report", "from settings"))]
                steps = {w for idx, w in M.STEPS[n] if any(series[n]["pts"][i] in spark for i in idx)}
                self.assertTrue(said and all(t in steps or t in ("on report", "from settings") for t in said),
                                f"{n}: each band label a step's words, or its source alone: {said}")
                self.assertEqual({t.endswith("from settings") for t in said}, {w.endswith("from settings") for w in steps},
                                 f"{n}: each source the band has said on it: {said}")
        finally:
            summary._DATES.reset(token)

        # a share link: its report's ranges and flags only, the same as the summary's for those
        r = c.post(f"/api/profiles/{pid}/links", json={"sections": ["results"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        view = TestClient(main.app, base_url="http://testserver").post("/api/share/view", json={"token": r.json()["path"].split("#", 1)[1]}, headers=H)
        self.assertEqual(view.status_code, 200, view.text)
        got = {x["name"]: [[q["flag"], q["lo"], q["hi"], q["range"], q.get("edge", "")] for q in x["results"][::-1]] for x in view.json()["results"]}
        want = {n: [[M.SAID.get(f), lo, hi, M.words(lo, hi, e), e] for (f, lo, hi, _), e in zip(M.share_judged(n), M.edges(n))]
                for n in labs}
        self.assertEqual(got, want, "a share link's flags and ranges: its reports' (none from Settings), each worked out by the one rule")
        db = dbm.connect()
        try:
            prof.delete_profile(db, pid)
        finally:
            db.close()

    def test_3_without_settings(self):
        self.assertEqual(self.c["robin"].post(f"/api/profiles/{self.pid}/settings/reset", json={"section": "ranges"}, headers=H).status_code, 200)
        s = self.preview()
        names = {r["name"] for r in s["out_of_range"]}
        self.assertNotIn("Ferritin", names, "with no range from settings, results without a range aren't judged")
        self.assertNotIn("settings_note", s)


# the page around the functions under test: el() as text, the rest of the page's globals they reach
SAY_PAGE = """var DAY = 864e5, SERIES = [], EV = [], MILESTONES = [], DATA = {labNames: {}},
  CFG = {overview: {keyLabs: ["Vitamin D, 25-OH", "C. difficile toxin"]}, labNicknames: {}, units: {}}, DEFAULT_SETTINGS = {overview: {keyLabs: []}},
  el = (tag, attrs, ...kids) => { const x = {tag, a: attrs || {}, k: kids.flat(Infinity).filter(c => c != null), dataset: {}};
    x.append = (...c) => x.k.push(...c.flat(Infinity).filter(y => y != null)); return x; },
  said = x => x == null ? "" : typeof x !== "object" ? String(x) : (x.a.text ?? "") + x.k.map(said).join(""),
  icon = () => null, nice = n => n, ckLast = pts => pts.filter(p => p.ts === pts.at(-1).ts), primaryMs = () => null, explainTermsButton = () => null, explainButton = () => null,
  aboutWords = () => null, shownTabs = () => ["labs"];
  document.querySelector = document.getElementById = () => null; document.querySelectorAll = () => [];
  document.documentElement = {dataset: {}, classList: {add() {}, toggle() {}}}; var location = {hash: "", search: ""}, window = globalThis,
  matchMedia = () => ({matches: false, addEventListener() {}}), addEventListener = () => {};"""
SAY_FILES = ["dates.js", "ranges.js", "units.js", "util-app.js", "lab-ledger.js", "same.js", "overview.js"]


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
class OverviewSaysTrue(unittest.TestCase):
    """The Overview's Key labs over a test in two units (#1648: a series named for its unit) and a result given in words."""
    NAME = "Vitamin D, 25-OH"
    NMOL = {"name": NAME + " (nmol/L)", "unit": "nmol/L", "imp": 2, "unitAsk": {"test": NAME, "to": "ng/mL"}}
    NG = {"name": NAME, "unit": "ng/mL", "imp": 1}

    def says(self, *labs, keys=None):
        """[Key labs' sentences, its tiles' series, the headline], on Dec 17 with the latest draw on Dec 14."""
        labs = [{"txt": [], "pts": [], **s} for s in labs]
        js = """(() => { useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-17T12:00:00Z"); if (%s) CFG.overview.keyLabs = %s;
          labTile = s => el("i", {tile: s.name}); labGroups = xs => [{panel: "", labs: xs}];
          const L = %s; for (const s of L) for (const p of s.pts) p.ts = zParse(p[0]);
          SERIES.splice(0, SERIES.length, ...joinSeries(L)); const at = zParse("2026-12-14T08:00:00"), c = ovKeyLabs(at)[0], tiles = [];
          (function walk(x) { if (!x || typeof x !== "object") return; if (x.a.tile) tiles.push(x.a.tile); x.k.forEach(walk); })(c);
          const flags = []; (function walk(x) { if (!x || typeof x !== "object") return; if (/ov-out-say|ov-row|ov-bare/.test(x.a.class || "")) flags.push(said(x)); else x.k.forEach(walk); })(c);
          return [flags, tiles, drawFinding(at, {upTo: ovTodayEnd()})]; })()"""
        k = json.dumps(keys)
        return page_js(js % (k, k, json.dumps(labs)), SAY_FILES, SAY_PAGE)

    def test_a_low_in_the_other_unit_is_the_tests_latest(self):
        flags, tiles, _ = self.says({**self.NG, "pts": [["2025-11-17T08:00:00", 41, 30, 100, "", "41"]]},
                                    {**self.NMOL, "pts": [["2026-10-18T08:00:00", 31, 75, 250, "L", "31"]]},
                                    {"name": "Sodium", "unit": "mmol/L", "imp": 3, "pts": [["2026-12-14T08:00:00", 140, 135, 145, "", "140"]]})
        self.assertEqual(flags[0], "Outside its reference range at its latest result (1):")
        self.assertIn("31 nmol/L", flags[1])
        self.assertIn("Low on Oct 18, 2026, not repeated since", flags[1])
        self.assertEqual((len(flags), tiles), (2, [self.NMOL["name"]]))

    def test_a_low_repeated_in_the_other_unit_isnt_said_to_be_the_latest(self):
        flags, tiles, _ = self.says({**self.NG, "pts": [["2025-11-17T08:00:00", 12, 30, 100, "L", "12"]]},
                                    {**self.NMOL, "pts": [["2026-12-14T08:00:00", 110, 75, 250, "", "110"]]})
        self.assertEqual((flags, tiles), (["Nothing outside its reference range at its latest result."], [self.NMOL["name"]]))

    def test_both_units_at_one_draw_say_the_flagged_one(self):
        flags, tiles, _ = self.says({**self.NG, "pts": [["2026-12-14T08:00:00", 32, 30, 100, "", "32"]]},
                                    {**self.NMOL, "pts": [["2026-12-14T08:00:00", 31, 75, 250, "L", "31"]]})
        self.assertEqual(len(flags), 2, flags)
        self.assertIn("31 nmol/L", flags[1])

    def test_a_run_of_flags_is_broken_by_the_other_units_result(self):
        flags, _, _ = self.says({**self.NG, "pts": [["2026-11-17T08:00:00", 41, 30, 100, "", "41"]]},
                                {**self.NMOL, "pts": [["2026-10-18T08:00:00", 30, 75, 250, "L", "30"], ["2026-12-14T08:00:00", 31, 75, 250, "L", "31"]]})
        self.assertIn("Low on Dec 14, 2026", flags[1])

    def test_both_picked_each_has_its_tile(self):
        got = self.says({**self.NG, "pts": [["2025-11-17T08:00:00", 41, 30, 100, "", "41"]]},
                        {**self.NMOL, "pts": [["2026-12-14T08:00:00", 110, 75, 250, "", "110"]]}, keys=[self.NAME, self.NMOL["name"]])
        self.assertEqual(got[1], [self.NAME, self.NMOL["name"]])

    def test_a_result_in_words_its_report_flags_is_said(self):
        words = lambda f: {"name": "C. difficile toxin", "unit": "", "imp": 3, "txt": [["2026-12-14T08:00:00", "Detected"]],   # noqa: E731
                           **({"txtFlags": {"0": {"flag": f, "range": ""}}} if f else {})}
        sodium = {"name": "Sodium", "unit": "mmol/L", "imp": 3, "pts": [["2026-12-14T08:00:00", 140, 135, 145, "", "140"]]}
        for f, word in (("A", "Flagged"), ("H", "High")):
            flags, _, head = self.says(words(f), sodium)
            self.assertEqual(flags[0], "Outside its reference range or flagged on its report at its latest result (1):")
            self.assertIn("Detected", flags[1])
            self.assertIn(f"{word} on Dec 14, 2026", flags[1])
            self.assertEqual(head, "Nothing from the Dec 14 draw is outside its reference range; 1 is flagged on its report")
        flags, _, head = self.says(words(None), sodium)
        self.assertEqual((flags, head), (["Nothing outside its reference range at its latest result."], "Nothing from the Dec 14 draw is outside its reference range"), "never judged")

    TOXIN = {"name": "C. difficile toxin", "unit": "", "imp": 3}
    NA = {"name": "Sodium", "unit": "mmol/L", "imp": 3, "pts": [["2026-12-14T08:00:00", 140, 135, 145, "", "140"]]}

    def test_an_older_flagged_word_result_is_counted_as_a_number_is(self):
        old = {**self.TOXIN, "txt": [["2026-11-14T08:00:00", "Detected"]], "txtFlags": {"0": {"flag": "A", "range": ""}}}
        flags, _, _ = self.says(old, self.NA, keys=["Sodium"])
        self.assertEqual(flags, ["Nothing outside its reference range at its latest result.", "1 other lab is outside its reference range or flagged by its report at its latest result."])
        flags, _, _ = self.says(old, self.NA, keys=["Sodium", "C. difficile toxin"])   # a key lab with results in words alone
        self.assertEqual((flags[0], len(flags)), ("Outside its reference range or flagged on its report at its latest result (1):", 2))
        self.assertIn("Flagged on Nov 14, 2026", flags[1])

    def test_a_word_result_whose_flag_cant_be_told_is_said_so(self):
        lab = {**self.TOXIN, "txt": [["2026-12-14T08:00:00", "Detected"]], "txtFlags": {"0": {"unknown": 1}}}
        flags, _, head = self.says(lab, self.NA)
        self.assertEqual(flags, ["No result given in numbers is outside its reference range at its latest result; C. difficile toxin: given in words, not judged here."])
        self.assertEqual(head, "No result given in numbers from the Dec 14 draw is outside its reference range; C. difficile toxin: given in words, not judged here")

    def test_the_overview_names_unjudged_words_only_where_its_headline_covers_them(self):
        """Years old and no key lab: the headline is of the key labs and the latest draws, so its words are too."""
        old = lambda n, t: {"name": n, "unit": "", "imp": 3, "txt": [[t, "Hemolyzed"]], "txtFlags": {"0": {"unknown": 1}}}   # noqa: E731
        flags, _, head = self.says(old("Hemolyzed Index", "2019-03-01T08:00:00"), self.NA)
        self.assertEqual((flags, head), (["Nothing outside its reference range at its latest result."], "Nothing from the Dec 14 draw is outside its reference range"))
        flags, _, _ = self.says(old("Hemolyzed Index", "2026-12-14T08:00:00"), self.NA)
        self.assertEqual(flags, ["No result given in numbers is outside its reference range at its latest result; Hemolyzed Index: given in words, not judged here."])

    def test_a_shared_link_with_words_not_judged_says_so(self):
        d = {"sections": [{"id": "results"}], "results": [{"label": "Sodium", "results": [{"t": "2026-12-14T08:00:00", "value": "140", "flag": None}]},
             {"label": "C. difficile toxin", "results": [], "texts": [{"t": "2026-12-14T08:00:00", "value": "Detected"}]}], "notJudged": ["C. difficile toxin"]}
        self.assertEqual(self.share_find(d)[0], "1 test, the latest drawn Dec 14, 2026; no result given in numbers is outside its reference range or flagged on its report at its latest result; "
                                                "C. difficile toxin: given in words, not judged here. " + self.ONLY)

    HCV = {"name": "Hepatitis C RNA", "unit": "IU/mL", "imp": 3, "pts": [["2025-01-10T08:00:00", 1200000, None, 15, "H", "1200000"]]}

    def test_a_newer_result_in_words_is_the_tests_latest(self):
        """An old High isn't "at its latest result" once a later result says "Not detected", in the list, its tile or the featured trend."""
        later = {**self.HCV, "txt": [["2026-12-14T08:00:00", "Not detected"]]}
        flags, _, _ = self.says(later, self.NA, keys=["Hepatitis C RNA", "Sodium"])
        lead, was = "Nothing outside its reference range at its latest result; flagged before a latest result in words:", "Hepatitis C RNA: latest given in words, before it 1200000 IU/mL \u25b2 High on Jan 10, 2025."
        self.assertEqual(flags, [lead, was])
        self.assertEqual(self.says(later, self.NA, keys=["Sodium"])[0], [lead, was])   # nor counted among those the list leaves out
        long_ago = {**self.HCV, "pts": [["2019-01-10T08:00:00", *self.HCV["pts"][0][1:]]], "txt": [["2020-12-14T08:00:00", "TNP"]]}
        self.assertEqual(self.says(long_ago, self.NA, keys=["Sodium"])[0], ["Nothing outside its reference range at its latest result.", "1 other lab was flagged before a latest result in words."])
        old = {**self.HCV, "txt": [["2024-12-14T08:00:00", "Not detected"]]}   # words before the number change nothing
        self.assertIn("1200000 IU/mL ▲ High", self.says(old, self.NA, keys=["Hepatitis C RNA"])[0][1])
        flagged = {**later, "txtFlags": {"0": {"flag": "A", "range": ""}}}
        flags, _, _ = self.says(flagged, self.NA, keys=["Hepatitis C RNA"])
        self.assertEqual((len(flags), "Not detected ◆ Flagged" in flags[1], flags[-1]), (3, True, was), flags)
        got = page_js("""(() => { useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-17T12:00:00Z"); labLedgerCells = (s, p) => ({val: el("b", {text: p[5]}), spark: null, trendWords: "", pos: el("i", {text: "strip"})});
          const L = %s; for (const s of L) for (const p of s.pts) p.ts = zParse(p[0]); SERIES.splice(0, SERIES.length, ...joinSeries(L));
          return [said(labTile(SERIES[0], null, zParse("2026-12-14T08:00:00"), ovWordsAfter(SERIES[0]))), labFinding(SERIES[0], SERIES[0].pts, ovTodayEnd())]; })()""" % json.dumps([later]), SAY_FILES, SAY_PAGE)
        self.assertIn("Not detected", got[0])
        self.assertIn("before it 1200000 IU/mL ▲ High on Jan 10, 2025", got[0].replace("\u00a0", " "))
        self.assertNotIn("strip", got[0])
        self.assertEqual(got[1], "Hepatitis C RNA was High at 1200000 IU/mL on Jan 10, 2025; its latest result, on Dec 14, 2026, is given in words: “Not detected”")

    def test_a_newer_result_in_words_is_the_latest_on_a_share_link(self):
        d = {"sections": [{"id": "results"}], "results": [{"label": "Hepatitis C RNA", "results": [{"t": "2025-01-10T08:00:00", "value": "1200000", "flag": "High"}],
             "texts": [{"t": "2026-12-14T08:00:00", "value": "Not detected"}]}]}
        self.assertEqual(self.share_find(d), ["1 test, the latest drawn Dec 14, 2026; none is outside its reference range or flagged on its report at its latest result; "
                                              "Hepatitis C RNA: latest given in words, before it 1200000 ▲ High on Jan 10, 2025. " + self.ONLY])
        row = self.share_row({"label": "Potassium", "unit": "mmol/L", "results": [{"t": "2026-12-13T08:00:00", "value": "6.9", "v": 6.9, "lo": 3.5, "hi": 5.1, "flag": "High", "critical": True, "range": "3.5-5.1"}],
                              "texts": [{"t": "2026-12-14T08:00:00", "value": "Hemolyzed, not reported"}]})
        self.assertIn("Hemolyzed, not reportedDec 14, 2026before it 6.9 mmol/L ▲ High, critical on its report, on Dec 13, 2026", row)
        d["results"][0]["texts"][0]["t"] = "2024-12-14T08:00:00"
        self.assertIn("1 is outside its reference range at its latest result", self.share_find(d)[0])

    def share_row(self, s):
        with open(os.path.join(ROOT, "www", "js", "share.js"), encoding="utf-8") as f:
            share = f.read()
        fns = [re.search(p, share, re.S | re.M).group() for p in (r"^const shDay = [^\n]*", r"^const shWhen = [^\n]*", r"^const shAhead = [^\n]*", r"^const shFlag = [^\n]*", r"^function shLatest\(.*?^}")]
        return page_js("""(() => { %s; var SH_HIST = 0; useDates("UTC", "mdy"); shTable = shChart = () => null; shPts = () => [{}]; labGroups = xs => [{panel: "", labs: xs}];
          labLedgerCells = () => ({val: el("b"), spark: el("i"), pos: null, posBare: "", trendWords: ""});
          el = (o => (...a) => Object.assign(o(...a), {classList: {add() {}}, querySelector: () => null}))(el); scrollBox = (a, ...k) => el("div", a, ...k);
          return said(shLatest([%s])).replaceAll("\u00a0", " "); })()""" % (";\n".join(fns), json.dumps(s)), SAY_FILES, "var shTable, shChart, shPts;" + SAY_PAGE)

    def test_a_flagged_number_isnt_lost_behind_words_that_came_after_it(self):
        """Platelets 38, critical, then "TNP": the Overview's and Labs' headline, the list and Latest all say the 38."""
        low = {"name": "Platelets", "unit": "K/uL", "imp": 3, "pts": [["2026-11-20T08:00:00", 38, 150, 400, "L", "38"]], "txt": [["2026-12-14T08:00:00", "TNP"]]}
        was = "Platelets: latest given in words, before it 38 K/uL ▼ Low on Nov 20, 2026"
        flags, _, head = self.says(low, self.NA, keys=["Sodium"])
        self.assertEqual((flags[1:], head), ([was + "."], "Nothing from the Dec 14 draw is outside its reference range; " + was))
        find, _, words = self.latest(low, self.NA)
        self.assertEqual(find, "None of the 2 labs is outside its reference range at its latest result; " + was + ".")
        low["pts"][0][4] = ""   # not flagged: nothing more is said
        low["pts"][0][1:4] = [200, 150, 400]
        self.assertEqual(self.says(low, self.NA, keys=["Sodium"])[0], ["Nothing outside its reference range at its latest result."])
        self.assertNotIn("before", self.latest(low, self.NA)[0])

    def test_a_lab_days_drawer_says_the_flagged_number_before_its_words(self):
        with open(os.path.join(ROOT, "www", "js", "drawer.js"), encoding="utf-8") as f:
            fn = re.search(r"^function resultFinding\(.*?^}", f.read(), re.S | re.M).group()
        say = lambda words, of: page_js("""(() => { %s; useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-17T12:00:00Z"); rowPoint = () => null; rowFlag = () => "";
          const L = [{name: "Platelet Count", unit: "K/uL", pts: [["2026-11-20T08:00:00", 38, 150, 400, "L", "38"]], txt: [["2026-12-14T08:00:00", "TNP"]]}]; for (const p of L[0].pts) p.ts = zParse(p[0]); SERIES.push(...L);
          return said(resultFinding([[{rows: [["Sodium", "140", "", "135-145"], ["Platelets", %s, "", "150-400"]]}, {}]], zParse("2026-12-14T08:00:00"), %s)); })()"""
                                        % (fn, json.dumps(words), json.dumps(of)), SAY_FILES, "var rowPoint, rowFlag;" + SAY_PAGE)
        was = "; Platelet Count: given in words, before it 38 K/uL ▼ Low on Nov 20, 2026."
        self.assertEqual(say("TNP", None), "Nothing from the Dec 14 draw is outside its reference range" + was)
        self.assertEqual(say("TNP", "this panel"), "Nothing from this panel is outside its reference range" + was)
        self.assertEqual(say("4", "this panel"), "Nothing from this panel is outside its reference range.", "another panel's words")

    def test_latest_says_a_flagged_number_of_before_the_period(self):
        find, _, words = self.latest({**self.HCV, "txt": [["2026-12-14T08:00:00", "Pending"]]}, self.NA, since="2026-06-01")
        self.assertIn("; Hepatitis C RNA: latest given in words, before it 1200000 IU/mL ▲ High on Jan 10, 2025.", find)
        self.assertEqual(words, "Hepatitis C RNA: Pending, Dec 14, 2026 (before it: 1200000 IU/mL ▲ High, Jan 10, 2025)")

    def latest(self, *labs, since="1970-01-02", crit=False):
        """Labs' Latest: [its finding, its rows' labs, its results given in words], on Dec 17, everything on file shown."""
        page = SAY_PAGE + """var BOX = {}, $ = q => BOX[q] ||= Object.assign(el("i"), {q, querySelectorAll: () => [], querySelector: () => null, addEventListener() {}, replaceChildren(...c) { this.k = c.flat(Infinity).filter(x => x != null); },
            classList: {contains: () => false}, textContent: ""}), PROFILE = {id: 1}, ltSeen = null, state = {tab: "labs", labsView: "latest", from: 0, to: 0, preset: "all", sel: new Set()},
            MutationObserver = class { observe() {} }, localStorage = {getItem: () => null, setItem() {}}, filterLine = () => {}, labGroups = xs => xs.length ? [{panel: "", labs: xs}] : [], byFrequency = xs => xs, periodLabel = () => "", explainPanelButton = () => null;"""
        js = """(() => { useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-17T12:00:00Z"); state.to = Date.now(); state.from = Date.parse(%s);
          const L = %s; for (const s of L) for (const p of s.pts) { p.ts = zParse(p[0]); p.crit = %s; } SERIES.splice(0, SERIES.length, ...joinSeries(L));
          ltRow = r => el("i", {text: r.s.name}); renderLatest();
          return [$("#ltFind").textContent, $("#ltRows").k.slice(1).map(said).join(), $("#ltWordsBox").k.slice(1).map(said).join()]; })()"""
        return page_js(js % (json.dumps(since), json.dumps([{"txt": [], "pts": [], **s} for s in labs]), json.dumps(crit)), [*SAY_FILES, "latest.js"], page)

    def test_labs_latest_gives_the_newer_words(self):
        find, rows, words = self.latest({**self.HCV, "txt": [["2026-12-14T08:00:00", "Not detected"]]}, self.NA)
        self.assertEqual((find, rows), ("None of the 2 labs is outside its reference range at its latest result; Hepatitis C RNA: latest given in words, before it 1200000 IU/mL ▲ High on Jan 10, 2025.", "Sodium"))
        self.assertIn("▲ High, critical on its report, Jan 10, 2025)", self.latest({**self.HCV, "txt": [["2026-12-14T08:00:00", "Not detected"]]}, crit=True)[2])
        self.assertEqual(words, "Hepatitis C RNA: Not detected, Dec 14, 2026 (before it: 1200000 IU/mL ▲ High, Jan 10, 2025)")
        find, rows, words = self.latest({**self.HCV, "txt": [["2024-12-14T08:00:00", "Not detected"]]}, self.NA)
        self.assertEqual((find, rows, words), ("1 of 2 labs is outside its reference range at its latest result.", "Hepatitis C RNA,Sodium".replace(",", ""), ""))

    BARE = [{"name": n, "unit": u, "imp": 3, "pts": [["2026-12-14T08:00:00", v, None, None, "", str(v)]]} for n, u, v in (("Hemoglobin", "g/dL", 6.1), ("Potassium", "mmol/L", 7.4))]

    def test_results_with_no_range_are_said_not_passed_as_within_one(self):
        """Hemoglobin 6.1 with no range on its report isn't "Nothing is outside its reference range": how many came with none is said."""
        flags, _, head = self.says(*self.BARE, keys=["Hemoglobin", "Potassium"])
        self.assertEqual((flags, head), (["No latest result here has a reference range to be outside of."], "2 results from the Dec 14 draw, none with a reference range"))
        self.assertEqual(self.latest(*self.BARE)[0], "None of the 2 labs has a reference range at its latest result.")
        self.assertEqual(self.latest(self.BARE[0])[0], "The one lab has no reference range at its latest result.")
        flags, _, head = self.says(*self.BARE, self.NA, keys=["Hemoglobin", "Potassium", "Sodium"])
        self.assertEqual(flags, ["Nothing outside its reference range at its latest result; 2 of 3 came with no reference range."])
        self.assertEqual(head, "Nothing from the Dec 14 draw is outside its reference range; 2 of 3 results came with no reference range")
        self.assertEqual(self.latest(*self.BARE, self.NA)[0], "None of the 3 labs is outside its reference range at its latest result; 2 of 3 came with no reference range.")
        high = {"name": "Calcium", "unit": "mg/dL", "imp": 3, "pts": [["2026-12-14T08:00:00", 11.8, 8.5, 10.5, "H", "11.8"]]}
        flags, _, head = self.says(*self.BARE, high, keys=["Hemoglobin", "Potassium", "Calcium"])
        self.assertEqual((flags[0], flags[-1]), ("Outside its reference range at its latest result (1):", "2 of 3 came with no reference range."))
        self.assertEqual(head, "1 of 3 results from the Dec 14 draw is outside its reference range; 2 of 3 results came with no reference range")

    def test_a_bound_its_range_cant_place_isnt_said_to_be_within_it(self):
        """"<50" against a high of 14 may be 12 or 30: neither outside its range nor within it, and said so; "<5" against 0 to 14 is within."""
        cases = [("<50", 50, None, 14, ""), ("60", 60, 90, None, "L"), (">60", 60, 90, None, ""), ("<0.5", .5, .4, 4, ""), ("<5", 5, 0, 14, ""), ("<5", 5, None, 5, ""),
                 (">60", 60, 60, None, ""), (">60", 60, 60, 120, ""), ("<=5", 5, None, 5, "<"), ("10", 10, None, 14, "")]
        got = page_js("%s.map(([t, v, lo, hi, e]) => { const p = ['', v, lo, hi, '', t, null, e]; return [rangeUnplaced(p), labRangeWords(p), labRangeWords(p, 'bare'), statusOf(p)?.text ?? null]; })"
                      % json.dumps([[t, v, lo, hi, e if e == "<" else ""] for t, v, lo, hi, e in cases]), ["dates.js", "ranges.js", "lab-ledger.js"], "var DAY = 864e5, SERIES = [];")
        self.assertEqual([g[0] for g in got], [True, False, True, True, False, False, False, True, True, False])
        self.assertEqual(got[0], [True, "may be in or out of its range, up to 14", "may be in or out of its range", None])
        self.assertEqual(got[4], [False, "within its range, 0 to 14", "within its range", "In range"])
        trop = {"name": "Troponin T", "unit": "ng/L", "imp": 3, "pts": [["2026-12-14T08:00:00", 50, None, 14, "", "<50"]]}
        tail = "; 1 given only as above or below a number may be in or out of its range"
        flags, _, head = self.says(trop, self.NA, keys=["Troponin T", "Sodium"])
        self.assertEqual((flags, head), (["Nothing outside its reference range at its latest result" + tail + "."], "Nothing from the Dec 14 draw is outside its reference range" + tail))
        self.assertEqual(self.latest(trop, self.NA)[0], "None of the 2 labs is outside its reference range at its latest result" + tail + ".")
        find = self.share_find({"sections": [{"id": "results"}], "results": [{"label": "Troponin T", "results": [{"t": "2026-12-14T08:00:00", "value": "<50", "v": 50, "lo": None, "hi": 14, "flag": ""}]}]})
        self.assertEqual(find[0], "1 test, the latest drawn Dec 14, 2026; none is outside its reference range or flagged on its report at its latest result" + tail + ". " + self.ONLY)
        self.assertEqual(page_js("(() => { const s = {name: 'Troponin T', unit: 'ng/L', pts: [1, 2].map(i => Object.assign([null, i * 25, null, 14, '', '<' + i * 25], {ts: i}))}; return labFinding(s, s.pts); })()", SAY_FILES, SAY_PAGE),
                         "Troponin T: 2 of the 2 results in this period may be in or out of their range, given only as above or below a number", "the trend's")
        self.assertEqual(page_js("drawFinding(Date.parse('2026-12-14T08:00:00Z'), {flags: ['', ''], ranged: [true, true], unplaced: [true, false]})", ["dates.js", "ranges.js", "lab-ledger.js"],
                                 "var DAY = 864e5, SERIES = [];").split("; ")[1], tail[2:], "the drawer's")

    def test_the_headline_counts_each_result_of_the_days_it_names(self):
        """Two days running: every result of both is counted, an earlier one of a day too, and both days are named."""
        lab = lambda n, *pts: {"name": n, "unit": "mmol/L", "imp": 3, "pts": [[f"2026-12-{t}:00:00", v, lo, hi, f, str(v)] for t, v, lo, hi, f in pts]}   # noqa: E731
        k = lab("Potassium", ("13T06", 6.9, 3.5, 5.1, "H"), ("13T18", 4.6, 3.5, 5.1, ""))
        one = lab("Potassium", ("14T06", 6.9, 3.5, 5.1, "H"))
        self.assertEqual(self.says(one)[2], "The one result from the Dec 14 draw is outside its reference range")
        self.assertEqual(page_js("drawFinding(Date.parse('2026-12-14T06:00:00Z'), {flags: ['H'], of: 'this panel', ranged: [true]})", SAY_FILES, SAY_PAGE),
                         "The one result from this panel is outside its reference range")
        self.assertEqual(self.says(k, self.NA)[2], "1 of 3 results from the Dec 13 and Dec 14 draws is outside its reference range")
        self.assertEqual(self.says(lab("Potassium", ("14T06", 6.9, 3.5, 5.1, "H"), ("14T07", 4.6, 3.5, 5.1, "")), self.NA)[2], "1 of 3 results from the Dec 14 draw is outside its reference range")
        self.assertEqual(self.says(lab("Potassium", ("12T09", 6.9, 3.5, 5.1, "H")), lab("Chloride", ("13T09", 104, 98, 107, "")), self.NA)[2],
                         "1 of 3 results from the Dec 12, Dec 13 and Dec 14 draws is outside its reference range")
        self.assertEqual(self.says(lab("Potassium", ("10T09", 6.9, 3.5, 5.1, "H")), self.NA)[2], "Nothing from the Dec 14 draw is outside its reference range")

    def test_of_two_results_at_one_time_the_flagged_one_is_the_latest(self):
        """A spreadsheet with dates alone: magnesium 1.0 (Low) and 2.0 at the same minute, in either order, as the visit summary and share links read them."""
        low, fine = ["2026-12-14T12:00:00", 1.0, 1.7, 2.4, "L", "1.0"], ["2026-12-14T12:00:00", 2.0, 1.7, 2.4, "", "2.0"]
        for pts in ([low, fine], [fine, low]):
            flags, _, _ = self.says({"name": "Magnesium", "unit": "mg/dL", "imp": 3, "pts": pts}, keys=["Magnesium"])
            self.assertIn("1.0 mg/dL ▼ Low", flags[1:] and flags[1])

    def test_a_result_its_lab_calls_critical_says_so(self):
        """A flag kept as "HH" is High everywhere, and the lab's own word is beside it."""
        lab = {"name": "Potassium", "unit": "mmol/L", "imp": 3, "pts": [["2026-12-14T06:00:00", 6.9, 3.5, 5.1, "HH", "6.9"]]}
        got = page_js("""(() => { useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-17T12:00:00Z"); CFG.overview.keyLabs = ["Potassium"]; labGroups = xs => [{panel: "", labs: xs}];
          labLedgerCells = (s, p) => ({val: el("b", {text: p[5]}), spark: null, trendWords: "", pos: null}); labTile = (t => (...a) => TILE = t(...a))(labTile); var TILE;
          const L = [%s, %s]; for (const s of L) for (const p of s.pts) p.ts = zParse(p[0]);
          applyRangeOverrides(L, {}); applyRangeOverrides(L, {}); SERIES.splice(0, SERIES.length, ...joinSeries(L));
          return [SERIES.length, SERIES[0].pts.map(p => [p[4], p.crit]), said(ovKeyLabs(zParse("2026-12-14T06:00:00"))[0]), said(TILE)]; })()"""
                      % (json.dumps({**lab, "pts": [[*lab["pts"][0][:4], "H", "6.9"]], "imp": 2}), json.dumps(lab)), SAY_FILES, SAY_PAGE)
        self.assertEqual(got[:2], [1, [["H", True]]], "a copy imported before the word was kept is the same result")
        self.assertIn("High on Dec 14, 2026, critical on its report", got[2])
        self.assertIn("critical on its report", got[3])
        find = self.share_find({"sections": [{"id": "results"}], "results": [{"label": "Potassium", "results": [{"t": "2026-12-14T08:00:00", "value": "6.9", "flag": "High", "critical": True}]}]})
        self.assertEqual(find[1], "Potassium ▲ High, critical on its report.")

    def test_a_share_link_says_how_many_tests_came_with_no_range(self):
        one = lambda n, lo, hi, f="": {"label": n, "results": [{"t": "2026-12-14T08:00:00", "value": "7", "lo": lo, "hi": hi, "flag": f}]}   # noqa: E731
        find = lambda *r: self.share_find({"sections": [{"id": "results"}], "results": list(r)})[0]   # noqa: E731
        self.assertEqual(find(one("A", None, None), one("B", None, None)), "2 tests, the latest drawn Dec 14, 2026; none has a reference range at its latest result. " + self.ONLY)
        self.assertEqual(find(one("A", None, None), one("B", 1, 9)), "2 tests, the latest drawn Dec 14, 2026; none is outside its reference range or flagged on its report at its latest result; "
                                                                     "1 of 2 came with no reference range. " + self.ONLY)

    def home_line(self, watch, draw="2026-11-23T08:00:00", tabs=("health",)):
        return page_js("""(() => { useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-23T18:00:00Z"); WATCH = %s; G = undefined; shownTabs = () => %s;
          const p = ovHomeLine(%s && zParse(%s)); return p && [said(p).replaceAll("\\u00a0", " "), p.k.map(x => x.a?.href).filter(Boolean)]; })()""" % (json.dumps(watch), json.dumps(tabs), json.dumps(draw), json.dumps(draw)),
                       [*SAY_FILES, "health-data.js"], "var WATCH, tgtMark = x => x, tgtIn = () => null, localStorage = {getItem: () => null};" + SAY_PAGE)

    def test_a_home_reading_newer_than_the_draw_is_said_by_the_headline(self):
        bp = lambda *t: {"bp_readings": [[d, a, b, None, "", "Typed in"] for d, a, b in t]}   # noqa: E731
        # its date and value, and no word of high or low
        self.assertEqual(self.home_line(bp(("2026-12-20T09:00:00", 120, 80), ("2026-12-23T09:00:00", 185, 121))),
                         ["Newest home reading: blood pressure 185/121 mmHg on Dec 23, 2026. See Body and activity", ["#health"]])
        both = {**bp(("2026-12-23T09:00:00", 185, 121)), "temp_readings": [["2026-12-22T09:00:00", 38.2, "", "Typed in"]], "glucose_readings": [["2026-12-21T09:00:00", 99, "", "Typed in", ""]],
                "spo2_readings": [["2026-12-20T09:00:00", 97, "", "Typed in"]]}
        self.assertEqual(self.home_line(both)[0], "Newest home readings: blood pressure 185/121 mmHg on Dec 23, 2026; body temperature 38.2 \u00b0C on Dec 22, 2026; "
                                                  "blood oxygen 97% on Dec 20, 2026; blood glucose by meter 99 mg/dL on Dec 21, 2026. See Body and activity")
        # both arms at one minute: each, once
        self.assertIn("blood pressure 185/121 and 128/80 mmHg on Dec 23, 2026", self.home_line(bp(*(("2026-12-23T09:00:00", *v) for v in ((185, 121), (128, 80), (185, 121)))))[0])
        # typed on Dec 16, and the phone's (or a glucose monitor's) own average of a later day, or of the same one: both, the average said as what it is
        o2 = lambda d, t="2026-12-16": {"spo2_readings": [[t + "T09:00:00", 97, "", "Typed in"]], "metrics": [{"key": "spo2_avg", "pts": [["2026-12-01", 95], [d, 89]]}]}   # noqa: E731
        line = lambda w: (self.home_line(w) or [None])[0]   # noqa: E731
        self.assertEqual(line(o2("2026-12-22")), "Newest home readings: blood oxygen 97% on Dec 16, 2026; blood oxygen 89%, the day's average, on Dec 22, 2026. See Body and activity")
        self.assertEqual(line(o2("2026-12-16")), "Newest home readings: blood oxygen 97% on Dec 16, 2026; blood oxygen 89%, the day's average, on Dec 16, 2026. See Body and activity")
        self.assertEqual(line(o2("2026-12-15")), "Newest home reading: blood oxygen 97% on Dec 16, 2026. See Body and activity")
        self.assertIsNone(line(o2("2026-12-22", "2026-11-20")), "no reading taken since the draw: a phone's daily averages alone aren't one")
        sugar = {"glucose_readings": [["2026-12-16T09:00:00", 99, "", "Typed in", ""]], "metrics": [{"key": "glucose_avg", "unit": "mg/dL", "pts": [["2026-12-22", 250]]}]}
        self.assertEqual(line(sugar), "Newest home readings: blood glucose by meter 99 mg/dL on Dec 16, 2026; blood glucose 250 mg/dL, the day's average, on Dec 22, 2026. See Body and activity")
        # older than the draw, dated ahead of today, or no draw to be newer than: nothing
        self.assertIsNone(self.home_line(bp(("2026-11-20T09:00:00", 185, 121))))
        self.assertIsNone(self.home_line(bp(("2027-12-23T09:00:00", 185, 121))))
        self.assertIsNone(self.home_line(bp(("2026-12-23T09:00:00", 185, 121)), draw=None))
        self.assertIsNone(self.home_line(None))
        self.assertEqual(self.home_line(bp(("2026-12-23T09:00:00", 185, 121)), tabs=())[1], [], "no way to a tab that isn't shown")

    def test_a_flag_its_own_range_doesnt_explain_is_said_as_the_labs(self):
        # calcium 9.0 in 8.5 to 10.5, High on its report; past its range; with no range; a bound its range can't place
        got = page_js("""[[9, 8.5, 10.5, "H", "9.0"], [11, 8.5, 10.5, "H", "11"], [8, 8.5, 10.5, "L", "8"], [9, null, null, "L", "9"], [50, null, 14, "H", "<50"]]
          .map(([v, lo, hi, f, t]) => ["", v, lo, hi, f, t]).map(p => [labRangeWords(p, "bare"), labRangeWords(p)])""", SAY_FILES, SAY_PAGE)
        self.assertEqual(got, [["flagged on its report as high", "flagged on its report as high, range 8.5 to 10.5"], ["above its range", "above its range, 8.5 to 10.5"], ["below its range", "below its range, 8.5 to 10.5"],
                               ["flagged on its report as low"] * 2, ["flagged on its report as high", "flagged on its report as high, range up to 14"]])

    def test_one_result_isnt_said_to_have_stayed(self):
        say = lambda *v: page_js("(() => { useDates('UTC', 'mdy'); const s = {name: 'Hemoglobin', unit: 'g/dL', pts: %s.map((v, i) => Object.assign([null, v, 12, 16, '', String(v)], {ts: Date.UTC(2026, i, 5, 12)}))}; return labFinding(s, s.pts); })()"   # noqa: E731
                                 % json.dumps(v), SAY_FILES, SAY_PAGE)
        self.assertEqual(say(14), "Hemoglobin was within its reference range at its one result in this period, on Jan 5, 2026")
        self.assertEqual(say(14, 13), "Hemoglobin stayed within its reference range over this period")

    def test_the_headline_says_its_count_is_of_numbers_where_a_draw_has_words_too(self):
        words = {**self.TOXIN, "txt": [["2026-12-14T08:00:00", "Not detected"]]}
        self.assertEqual(self.says(self.BARE[0], words)[2], "1 result given in numbers from the Dec 14 draw, none with a reference range")
        self.assertEqual(self.says(*self.BARE, words)[2], "2 results given in numbers from the Dec 14 draw, none with a reference range")
        self.assertEqual(self.says(self.BARE[0], self.NA, words)[2], "Nothing from the Dec 14 draw is outside its reference range; 1 of 2 results given in numbers came with no reference range")

    def test_a_headline_with_a_result_outside_says_its_count_is_of_numbers_too(self):
        k = {"name": "Potassium", "unit": "mmol/L", "imp": 3, "pts": [["2026-12-14T08:00:00", 6.9, 3.5, 5.1, "H", "6.9"]]}
        words = {**self.TOXIN, "txt": [["2026-12-14T08:00:00", "Not detected"]]}
        self.assertEqual(self.says(k, self.NA, words)[2], "1 of 2 results given in numbers from the Dec 14 draw is outside its reference range")
        self.assertEqual(self.says(k, self.NA)[2], "1 of 2 results from the Dec 14 draw is outside its reference range", "no words in the draw")

    def test_a_lab_days_row_in_words_keeps_its_words_and_flag(self):
        """A number and words of one test on one day: the words aren't shown as the number, nor with its flag."""
        with open(os.path.join(ROOT, "www", "js", "drawer.js"), encoding="utf-8") as f:
            drawer = f.read()
        fns = [re.search(p, drawer, re.S | re.M).group() for p in (r"^const rowSaid = [^\n]*", r"^function rowPoint\(.*?^}", r"^const rowFlag = [^\n]*", r"^function resultFinding\(.*?^}")]
        day = lambda number, words, stored=None: page_js("""(() => { %s; useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-17T12:00:00Z"); const [n, w] = %s, t = "2026-12-14T07:00:00";   // (each: value, range, flag)
          const p = [t, +n[0], n[3], n[4], n[2], n[0]], ev = {ts: zParse(t)}; p.ts = ev.ts; DATA.labs = [{name: "Lab", unit: "", pts: [p], txt: [["2026-12-14T15:00:00", %s ?? w[0]]]}]; SERIES.push(...DATA.labs);
          const d = {rows: [n, w].map(([v, r, f]) => ["Lab", v, "", r, f])};
          return [[0, 1].map(i => [rowPoint(d, i, ev)?.p[5] ?? null, rowFlag(d, i, ev)]), said(resultFinding([[d, ev]], ev.ts))]; })()"""   # noqa: E731
                                            % ("\n".join(fns), json.dumps([number, words]), json.dumps(stored)), SAY_FILES, SAY_PAGE)
        self.assertEqual(day(["0.3", "0-1", "", 0, 1], ["Reactive", "Non-Reactive", "A"]),
                         [[["0.3", ""], [None, "A"]], "Nothing from the Dec 14 draw is outside its reference range; 1 is flagged on its report."])
        self.assertEqual(day(["5.9", "12-16", "L", 12, 16], ["Pending", "", ""]),
                         [[["5.9", "L"], [None, ""]], "1 of 2 results from the Dec 14 draw is outside its reference range; 1 of 2 results came with no reference range."])
        # a row that's no result in words of that day (its number written otherwise) is still the day's one number
        self.assertEqual(day(["5.9", "12-16", "L", 12, 16], ["5.9 corrected", "12-16", ""], "Pending")[0][1], ["5.9", "L"])

    def test_a_lab_days_row_keeps_its_reports_critical(self):
        """A report's row printed "HH" whose result was stored as High before the word was kept."""
        with open(os.path.join(ROOT, "www", "js", "drawer.js"), encoding="utf-8") as f:
            fn = re.search(r"^function resultTable\(.*?^}", f.read(), re.S | re.M).group()
        row = lambda printed, flag, stored: page_js("""(() => { %s; const p = [null, 6.9, 3.5, 5.1, %s, "6.9"], s = {name: "Potassium", unit: "mmol/L", pts: [p]};
          scrollBox = (a, ...k) => el("div", a, ...k); labRowShown = n => n; labLedgerCells = () => ({val: Object.assign(el("b"), {querySelector: () => null}), pos: null, spark: null}); canEdit = () => false;
          rowPoint = () => %s ? {s, p} : null; rowFlag = () => %s; rowResult = () => null; rowOrig = () => []; rangeDash = x => x; flagNodes = f => [flagWord(f)]; renameButton = () => null;
          return said(resultTable({rows: [["Potassium", "6.9", "mmol/L", "3.5-5.1", %s]]}, {})); })()"""   # noqa: E731
                                                    % (fn, json.dumps(flag), json.dumps(stored), json.dumps(flag), json.dumps(printed)), SAY_FILES, "var canEdit, rowPoint, rowFlag, rowResult, rowOrig, rangeDash, flagNodes, renameButton;" + SAY_PAGE)
        self.assertIn("High" + "critical on its report", row("HH", "H", True))
        self.assertIn("critical on its report", row("HH", "H", False))
        self.assertNotIn("critical", row("H", "H", True))
        self.assertNotIn("critical", row("HH", "", True), "never beside a result shown with no flag")

    def test_a_lab_day_offers_a_new_date_once(self):
        with open(os.path.join(ROOT, "www", "js", "drawer.js"), encoding="utf-8") as f:
            drawer = f.read()
        fn = re.search(r"^function resDaysOnce\(.*?^}", drawer, re.S | re.M)
        self.assertIsNotNone(fn)
        run = lambda *panels: page_js("""(() => { %s; const btn = n => ({n, hidden: false, focus() { FOCUS = n; }}); var FOCUS = null;   // (each panel: how many results it lists)
          const box = ns => { const bs = ns.map(btn), x = {tag: "details", open: false, bs, querySelectorAll: () => bs}; for (const b of bs) b.closest = () => x; return x; };
          const facts = {querySelectorAll: () => []}, panels = %s.map((k, i) => box(Array.from({length: k}, (_, j) => i + "." + j))), main = [facts, null, ...panels];
          resDaysOnce(main);
          const c = main.find(x => x?.k)?.k[0], all = panels.flatMap(p => p.bs), state = () => [all.filter(b => !b.hidden).length, panels.map(p => p.open), c?.a["aria-expanded"], FOCUS];
          if (!c) return state(); c.setAttribute = (k, v) => { c.a[k] = v; };
          const out = [c.a.text, main.indexOf(main.find(x => x?.k)), state()]; c.a.onclick(); out.push(state()); FOCUS = null; c.a.onclick(); out.push(state()); return out; })()"""   # noqa: E731
                                      % (fn.group(), json.dumps(panels)), SAY_FILES, SAY_PAGE)
        self.assertEqual(run(1), [1, [False], None, None], "one result: its own button, as it was")
        self.assertEqual(run(0, 2, 1), ["Fix a result\u2019s date\u2026".replace("\u2019", "'"), 3, [0, [False] * 3, "false", None], [3, [False, True, True], "true", "1.0"], [0, [False, True, True], "false", None]])
        self.assertEqual(drawer.count("resDaysOnce(main)"), 3, "on a lab day and on one panel")

    def test_todays_doses_come_first_wherever_the_page_is_stacked(self):
        # the order in the page at each width, as records.css stacks it: the labs across the page under 1300 px, docked under 1900 px
        got = page_js("""(() => { const out = {};
          for (const [w, docked] of [[390], [768], [1024], [1299], [1300], [1400], [1400, true], [1899, true], [1900, true]]) {
            for (const [q, m] of QUERIES) m.matches = w <= +q.match(/max-width:(\\d+)px/)[1];
            document.documentElement.classList.contains = () => !!docked;
            const g = {kids: [], contains: () => false, get firstElementChild() { return g.kids[0]; }, querySelector: s => g.kids.find(k => s.endsWith(k.n)),
              put(t, i) { g.kids = g.kids.filter(k => k !== t); g.kids.splice(i, 0, t); }, prepend: t => g.put(t, 0)};
            const kid = n => ({n, get nextElementSibling() { return g.kids[g.kids.indexOf(this) + 1]; }, after(t) { g.kids = g.kids.filter(k => k !== t); g.kids.splice(g.kids.indexOf(this) + 1, 0, t); }});
            g.kids = ["top", "main", "next", "rec"].map(kid); document.getElementById = () => g; ovOrder();
            out[w + (docked ? " docked" : "")] = g.kids.map(k => k.n).join(" ");
          } return out; })()""", SAY_FILES, SAY_PAGE + " var QUERIES = []; matchMedia = q => { const m = {matches: false, addEventListener() {}}; QUERIES.push([q, m]); return m; };")
        first, after = "top main next rec", "main next top rec"
        self.assertEqual(got, {"390": first, "768": first, "1024": first, "1299": first, "1300": after, "1400": after, "1400 docked": first, "1899 docked": first, "1900 docked": after})
        with open(os.path.join(ROOT, "www", "css", "records.css"), encoding="utf-8") as f:
            css = f.read()
        for width, sel in ((1299, ""), (1899, "html.sg-docked ")):
            rules = re.search(r"@media \(max-width:%dpx\)\{[^\n]*\n  %s\.ov-grid\{.*?\n\}" % (width, re.escape(sel)), css, re.S).group()
            self.assertIn(sel + ".ov-side-top{grid-column:1 / -1;grid-row:1}", rules, "drawn where it's read")

    def weight(self, milestone):
        """[the weight tile's change line, its sparkline's first and last days, Body and activity's words]: 200 lb in May 2025, 170 in Jan 2026, 180 on Dec 10."""
        pts = [["2025-05-02T08:00:00", 200], ["2025-12-01T08:00:00", 172], ["2026-01-05T08:00:00", 170], ["2026-12-10T08:00:00", 180]]
        return page_js("""(() => { useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-17T12:00:00Z"); var drawn, words;
          primaryMs = () => (%s); rolling = pts => pts; ckSpark = (pts, o) => { drawn = [...[pts[0], pts.at(-1)].map(p => isoDay(p.ts)), isoDay(o.trend[0][0])]; return null; };
          aboutWords = t => { words = t; return null; }; WATCH = null; homeTiles = ovSteps = () => []; el = (o => (...a) => Object.assign(o(...a), {querySelector: () => null}))(el);
          SERIES.splice(0, 9, {key: "weight", name: "Weight", unit: "lb", watch: true, pts: %s.map(([t, v]) => Object.assign([t, v], {ts: zParse(t)}))});
          const c = ovReadings()[0]; return [said(c), drawn, words]; })()""" % (json.dumps(milestone), json.dumps(pts)), SAY_FILES, "var WATCH, rolling, lcLabel = s => s.toLowerCase();" + SAY_PAGE)

    def test_the_weight_tiles_line_starts_where_its_number_does(self):
        text, drawn, words = self.weight({"date": "2025-05-10", "label": "Diagnosis"})
        self.assertIn("\u2193 20.0 lb since diagnosis", text.replace("\u00a0", " "))
        self.assertEqual(drawn, ["2025-05-02", "2026-12-10", "2025-05-02"], "200 to 180: a line that falls, as its number says")
        self.assertIn("since diagnosis for weight", words)
        _, drawn, words = self.weight(None)
        self.assertEqual(drawn, ["2026-01-05", "2026-12-10", "2026-01-05"])
        self.assertIn("the last year for weight", words)

    ONLY = "This counts only the results on this page, each in the unit shown."

    def test_a_shared_pages_times_say_their_offset(self):
        with open(os.path.join(ROOT, "www", "js", "share.js"), encoding="utf-8") as f:
            share = f.read()
        fns = [re.search(p, share, re.S | re.M).group() for p in (r"^const shDay = [^\n]*", r"^const shWhen = [^\n]*", r"^function shDated\(.*?^}")]
        got = page_js("(() => { %s; useDates('America/New_York', 'mdy'); return [shWhen('2026-12-23T16:30:00', 'UTC\u22128'), shWhen('2026-12-23T16:30:00'), shWhen('2026-12-23'), "
                      "said(shDated('2026-12-23T16:30:00', null, 'UTC\u22128'))]; })()" % ";\n".join(fns), ["dates.js", "util-app.js"], SAY_PAGE)
        self.assertEqual(got[:3], ["Dec 23, 2026, 4:30\u00a0PM UTC\u22128", "Dec 23, 2026, 4:30\u00a0PM", "Dec 23, 2026"])
        self.assertEqual(got[3].count("4:30\u00a0PM UTC\u22128"), 2, "its badge on a phone, and its words")

    def test_a_shared_pages_one_day_visit_says_its_day_once(self):
        with open(os.path.join(ROOT, "www", "js", "share.js"), encoding="utf-8") as f:
            share = f.read()
        fns = [re.search(p, share, re.S | re.M).group() for p in (r"^const shDay = [^\n]*", r"^const shWhen = [^\n]*", r"^function shDated\(.*?^}")]
        got = page_js("(() => { %s; useDates('America/New_York', 'mdy'); return [['2026-02-14T00:00:00', '2026-02-14T23:59:00'], ['2026-02-14', '2026-02-14'], "
                      "['2026-02-14T00:00:00', '2026-02-16T23:59:00']].map(([t, end]) => said(shDated(t, end))); })()" % ";\n".join(fns), ["dates.js", "util-app.js"], SAY_PAGE)
        self.assertEqual([x.count("Feb 14, 2026") for x in got], [1, 1, 1], got)
        self.assertEqual([("to " in x, "\u2013" in x, "AM" in x) for x in got], [(False, False, False), (False, False, False), (True, True, False)], got)

    def test_an_allergys_reactions_are_a_list_or_one_text(self):
        got = page_js("[['Hives', 'Rash'], ' Hives ', '', null, undefined, 5, {a: 1}].map(r => reactionsOf({reactions: r}))", SAY_FILES, SAY_PAGE)
        self.assertEqual(got, [["Hives", "Rash"], ["Hives"], [], [], [], [], []])

    def test_a_shared_pages_medications_say_the_links_last_day(self):
        with open(os.path.join(ROOT, "www", "js", "share.js"), encoding="utf-8") as f:
            share = f.read()
        fns = [re.search(p, share, re.S | re.M).group() for p in (r"^const shDay = [^\n]*", r"^const shAsOn = [^\n]*")]
        got = page_js("(() => { %s; useDates('America/New_York', 'mdy'); return [['medications', '2026-02-14'], ['medications', null], ['visits', '2026-02-14']]"
                      ".map(([id, to]) => { const p = shAsOn(id, to); return p && said(p); }); })()" % ";\n".join(fns), ["dates.js", "util-app.js"], SAY_PAGE)
        self.assertEqual(got, ["As on Feb 14, 2026, with any change typed in since", None, None])
        self.assertIn("shAsOn(s.id, d.to)", share, "drawn over each section's records")

    def test_the_settings_preview_shows_the_tests_newest_result(self):
        with open(os.path.join(ROOT, "www", "js", "settings.js"), encoding="utf-8") as f:
            line = re.search(r"^const labLatest = .*?;$", f.read(), re.S | re.M).group()
        labs = [{**self.NG, "pts": [["2025-11-17T08:00:00", 41, 30, 100, "", "41"]]}, {**self.NMOL, "pts": [["2026-12-14T08:00:00", 31, 75, 250, "L", "31"]]}]
        got = page_js("(() => { const L = %s; for (const s of L) for (const p of s.pts) p.ts = zParse(p[0]); const labsRead = () => L; %s; const a = %s, b = %s; "
                      "return [labLatest(a, [a]).unit, labLatest(a, [a, b]).unit, labLatest(b, [b]).unit]; })()"
                      % (json.dumps(labs), line, json.dumps(self.NAME), json.dumps(self.NMOL["name"])), ["dates.js", "ranges.js", "units.js"], "var DAY = 864e5;")
        self.assertEqual(got, ["nmol/L", "ng/mL", "nmol/L"])

    def share_find(self, d):
        with open(os.path.join(ROOT, "www", "js", "share.js"), encoding="utf-8") as f:
            share = f.read()   # (the page itself asks for its link as it loads: its headline's functions alone)
        fns = [re.search(p, share, re.S | re.M).group() for p in (r"^const shDay = [^\n]*", r"^function shFind\(.*?^}")]
        return page_js("(() => { %s; useDates('UTC', 'mdy'); Date.now = () => Date.parse('2026-12-17T12:00:00Z'); return shFind(%s).map(said); })()"
                       % (";\n".join(fns), json.dumps(d)), ["dates.js", "ranges.js", "units.js", "util-app.js"], SAY_PAGE)

    def test_a_shared_links_headline_counts_a_flagged_word_result(self):
        d = {"sections": [{"id": "results"}], "results": [{"label": "Sodium", "results": [{"t": "2026-12-14T08:00:00", "value": "140", "flag": None}]},
             {"label": "C. difficile toxin", "results": [], "texts": [{"t": "2026-12-14T08:00:00", "value": "Detected", "flag": "High"}]}]}
        with open(os.path.join(ROOT, "www", "js", "share.js"), encoding="utf-8") as f:
            share = f.read()   # (the page itself asks for its link as it loads: its headline's functions alone)
        fns = [re.search(p, share, re.S | re.M).group() for p in (r"^const shDay = [^\n]*", r"^function shFind\(.*?^}")]
        got = page_js("(() => { %s; useDates('UTC', 'mdy'); Date.now = () => Date.parse('2026-12-17T12:00:00Z'); return shFind(%s).map(said); })()"
                      % (";\n".join(fns), json.dumps(d)), ["dates.js", "ranges.js", "units.js", "util-app.js"], SAY_PAGE)
        self.assertEqual(got[0], "2 tests, the latest drawn Dec 14, 2026; 1 is outside its reference range or flagged on its report at its latest result. " + self.ONLY)
        self.assertIn("C. difficile toxin ▲ High", got[1])

    def drawn(self, file, *fns):
        """Functions of a page script, for one that can't be loaded whole here."""
        with open(os.path.join(ROOT, "www", "js", file), encoding="utf-8") as f:
            src = f.read()
        return "\n".join(re.search(rf"^function {n}\(.*?^}}", src, re.S | re.M).group() for n in fns)

    def test_a_problem_entered_in_error_is_left_out_however_its_spelled(self):
        got = page_js("""(() => { useDates("UTC", "mdy"); DATA.problems = [["Asthma", "Active"], ["Gout", "entered-in-error"], ["Anemia", "Entered in error"]].map(([name, status]) => ({name, status}))
            .concat([["Latex", "Active"], ["Peanut", "entered-in-error"]].map(([substance, status]) => ({type: "Allergy", name: "Allergy: " + substance, substance, status})));
          return ovRecord().map(said).join("\\n"); })()""", SAY_FILES, "var ovFamily = () => null, famGroups = () => [];" + SAY_PAGE)
        for name, there in (("Asthma", True), ("Latex", True), ("Gout", False), ("Anemia", False), ("Peanut", False)):
            (self.assertIn if there else self.assertNotIn)(name, got)
        with open(os.path.join(ROOT, "www", "js", "palette.js"), encoding="utf-8") as f:
            self.assertIn("/^entered[ -]in[ -]error$/i", f.read(), "and in Search records")

    def test_two_results_draw_no_lone_dot_as_a_trend(self):
        got = page_js("""[2, 3].map(n => { const pts = Array.from({length: n}, (_, i) => Object.assign([null, 2 + i / 10, 1.6, 2.6, "", String(2 + i / 10)], {ts: Date.parse("2026-11-0" + (i + 1))}));
          let drawn; ckSpark = p => { drawn = p.length; return {querySelector: () => null}; }; labPosStrip = () => null; labLedgerCells({unit: "mg/dL", pts}, pts.at(-1), pts.at(-2)); return drawn; })""", SAY_FILES, "var ckSpark;" + SAY_PAGE)
        self.assertEqual(got, [0, 3])

    def test_the_overviews_periods_run_as_the_other_pages_do(self):
        order = page_js("OV_SPANS.map(s => s[0])", SAY_FILES, SAY_PAGE)
        with open(os.path.join(ROOT, "www", "js", "core.js"), encoding="utf-8") as f:
            bar = json.loads(re.search(r"^const PRESETS = (\[.*\]);$", f.read(), re.M).group(1))
        self.assertEqual(order, [k for k, _ in bar if k in order])

    def test_the_steps_key_says_each_colours_steps_beside_it(self):
        got = page_js("""(() => { useDates("UTC", "mdy"); ckCalendar = () => null; const end = Date.parse("2026-12-16T12:00:00Z");
          SERIES.splice(0, 9, {key: "steps", watch: true, pts: Array.from({length: 20}, (_, i) => Object.assign([null, 5000], {ts: end - (19 - i) * DAY}))});
          const key = ovSteps().find(x => x?.a.class === "ov-cal-key"), out = []; (function walk(x) { if (typeof x !== "object") return out.push(x); if (x.tag === "i") out.push(x.a.class); if (x.a.text) out.push(x.a.text); x.k.forEach(walk); })(key);
          return out.map(s => s.trim()); })()""", SAY_FILES, "var ckCalendar;" + SAY_PAGE)
        self.assertEqual(got, ["l0", "No data", "l1", "under 4,000", "l2", "4,000–8,000", "l3", "8,000 or more"])

    def test_a_range_off_a_charts_scale_is_still_said(self):
        """Cholesterol 231 to 260, range up to 200, on an axis from 228: the range's words stand at the plot's foot; at its top where it's above."""
        got = page_js("""(() => { var ckK = () => 1, said = []; %s
          const at = (st, lo, hi) => { const g = [], y = v => 100 - (v - lo) / (hi - lo) * 100; ckRefAt(g, "words", st, y, 100, 200, 0, 100, []); return g.map(t => t.a.y); };
          return [at({hi: 200}, 228, 262), at({lo: 60}, 30, 50), at({hi: 200}, 150, 262)]; })()""" % self.drawn("chartkit.js", "ckRefAt"), SAY_FILES, SAY_PAGE)
        self.assertEqual(got[:2], [[96], [12]])
        self.assertEqual(len(got[2]), 1, "on its scale, as before")

    CMP = ("var ckEach = (at, say) => at.length > 1 ? `${at.length} results: ${at.map(say).join('; ')}` : at.length ? say(at[0]) : '', ckPos = p => p[2] != null && p[3] != null ? (p[1] - p[2]) / (p[3] - p[2]) * 100 : null,"
           " $ = () => null, panZoom = () => {}, mainWindow = {}, svgSpan;")

    def test_compare_says_where_in_its_range_a_result_is(self):
        """Words beside the percent, of place alone: hemoglobin "20%" read as a poor score."""
        got = page_js("""[[12.8], [14], [15.5], [17], [11], [12], [16], [13, "<13"], [14, "14", 13]].map(([v, as, v0]) => { const at = v => Object.assign([null, v, 12, 16, "", as || String(v)], {ts: 5});
          return cmpFind([{s: {name: "Hemoglobin"}, pts: v0 ? [at(v0), at(v)] : [at(v)]}]); })""", [*SAY_FILES, "compare.js"], SAY_PAGE + self.CMP)
        self.assertEqual(got, [f"Latest place in its range: Hemoglobin {w}." for w in (
            "in the lower third (20%)", "in the middle third (50%)", "in the upper third (88%)", "above it (125%)", "below it (\u221225%)", "at its low limit (0%)", "at its high limit (100%)",
            "<25%", "2 results: in the lower third (25%); in the middle third (50%)")])
        # beside a limit: which side of it the result itself is, never what its rounded percent says
        got = page_js("""[[401], [149], [400], [150], [151], [399], [149, "<149"], [150, "<150"], [400, ">400"], [400, ">=400"]].map(([v, as]) =>
          cmpWhere([null, v, 150, 400, "", as || String(v)]))""", [*SAY_FILES, "compare.js"], SAY_PAGE + self.CMP)
        self.assertEqual(got, ["above it (over 100%)", "below it (under 0%)", "at its high limit (100%)", "at its low limit (0%)", "in the lower third (over 0%)", "in the upper third (under 100%)",
                               "below it (<0%)", "below it (<0%)", "above it (>100%)", "\u2265100%"])

        # and by the percent alone (the table, the readouts, the chart's name and tooltip), said the same way
        got = page_js("""[[401], [149], [400], [150], [151], [399], [275], [100], [400, ">400"]].map(([v, as]) => cmpPlace([null, v, 150, 400, "", as || String(v)]))""",
                      [*SAY_FILES, "compare.js"], SAY_PAGE + self.CMP)
        self.assertEqual(got, ["over 100%", "under 0%", "100%", "0%", "over 0%", "under 100%", "50%", "\u221220%", ">100%"])

    def test_compares_band_is_named_whole_in_larger_text(self):
        got = page_js("""(() => { var ckK = () => 1, labelW = t => t.length * 10; %s
          return [600, 200].map(R => { const g = []; ckBandLabel(g, "0–100%%: each result's own range", {lo: 0, hi: 100}, v => 100 - v, R, -20, 120, [], 0, [], "0–100%%: own range"); return g[0].a.text; }); })()"""
                      % self.drawn("chartkit.js", "ckBandLabel", "ckRefAt"), SAY_FILES, SAY_PAGE)
        self.assertEqual(got, ["0–100%: each result's own range", "0–100%: own range"])
        with open(os.path.join(ROOT, "www", "js", "compare.js"), encoding="utf-8") as f:
            self.assertIn('"0–100%: own range"', f.read())

    def test_a_panel_says_when_the_latest_inside_its_range_cant_be_told(self):
        """"None in this period" was said of results such as "<60" against 15 to 60, which may be inside it."""
        low, sure, out, bare = ([60, 15, 60, "", "<60"], [30, 15, 60, "", "30"], [9, 15, 60, "L", "9"], [70, None, None, "", "70"])
        got = page_js("""%s.map(l => labLastIn(labStats(l.map(r => Object.assign([null, ...r], {ts: 5}))), p => "at " + p[5]))"""
                      % json.dumps([[low], [low, low, out], [low, sure], [out], [bare]]),
                      [*SAY_FILES, "lab-panel.js"], SAY_PAGE + "const drawer = {dataset: {}}, ckAt = (pts, ts) => pts.filter(p => p.ts === ts);")
        self.assertEqual(got, ["None for certain; 1 may be in or out of its range", "None for certain; 2 may be in or out of their range",
                               "at 30", "None in this period", ""])
        with open(os.path.join(ROOT, "www", "js", "lab-panel.js"), encoding="utf-8") as f:
            self.assertIn('row("Latest inside its range", labLastIn(st, at), "lastin")', f.read())

    def test_a_charts_heading_is_its_labs_name_alone(self):
        got = page_js("""(() => { %s
          const s = {name: "Hemoglobin", unit: "g/dL", pts: []}, heads = []; state.from = state.to = 0;
          (function walk(x) { if (!x || typeof x !== "object") return; if (x.tag === "h4") heads.push(said(x)); (x.k || []).forEach(walk); })(chartCard(s, "h4"));
          return heads; })()""" % self.drawn("trends.js", "chartCard"), SAY_FILES, SAY_PAGE + """var state = {}, tableShown = () => false, viewSeg = () => null, rangeNote = () => null, vitalLink = () => null, chartSvg = () => el("svg"), labSays = () => "",
          renamedOf = () => null, labOpener = (s, c) => el("button", {class: c, text: s.name}), renameButton = (k, n) => el("button", {text: "Rename " + n}), requestAnimationFrame = () => {}, renderCharts, drawChart;""")
        self.assertEqual(got, ["Hemoglobin"])

    def test_a_labs_panel_counts_only_what_its_range_can_place_as_inside(self):
        """"<60" and ">15" against 15 to 60 were counted inside it: either may be in or out."""
        lipase = [[60, 15, 60, "", "<60"], [15, 15, 60, "", ">15"], [15, 15, 60, "L", "<15"], [60, 15, 60, "H", ">60"], [30, 15, 60, "", "30"], [70, None, None, "", "70"]]
        got = page_js("""(() => { const at = r => Object.assign([null, ...r], {ts: 5}), L = %s.map(at);
          return [L, L.slice(0, 1), L.slice(4), L.slice(5)].map(p => labStats(p)).map(st => [labInWords(st), st.lastIn && st.lastIn[5]]); })()""" % json.dumps(lipase),
                      [*SAY_FILES, "lab-panel.js"], SAY_PAGE + "const drawer = {dataset: {}}, ckAt = (pts, ts) => pts.filter(p => p.ts === ts);")
        self.assertEqual(got, [["1 of 3 (33%); 2 may be in or out of their range", "30"], ["None can be placed; 1 may be in or out of its range", None],
                               ["1 of 1 (100%)", "30"], ["None has a range", None]])

    def test_a_key_labs_change_is_said_as_everywhere_else(self):
        """Key labs said "+0.4", "\u00b10" where Labs, the other tiles and Compare say "\u2191 0.4", "no change"."""
        got = page_js("""(() => { useDates("UTC", "mdy"); const t = n => Date.parse("2026-12-10T08:00:00Z") + n * 864e5, out = [];
          labPosStrip = () => null; ckSpark = () => ({querySelector: () => null});
          for (const v of [5.2, 4, 4.4]) { const s = {name: "Potassium", unit: "mmol/L", pts: [4.4, v].map((x, i) => Object.assign([null, x, 3.5, 5.1, "", x.toFixed(1)], {ts: t(i)}))};
            SERIES = [s]; const find = x => !x || typeof x !== "object" ? [] : [...(x.a?.class === "delta" ? [said(x)] : []), ...(x.k || []).flatMap(find)];
            out.push(...find(labTile(s, t(0), t(1)))); }
          return out; })()""", SAY_FILES, SAY_PAGE)
        self.assertEqual(got, [w + "\u00a0since Dec 10" for w in ("\u2191 0.8", "\u2193 0.4", "no change")])
        with open(os.path.join(ROOT, "www", "css", "records.css"), encoding="utf-8") as f:
            self.assertRegex(f.read(), r"\.lab-row>\.delta>\.sgn\{[^}]*white-space:nowrap", "the figure's size, on one line")
        with open(os.path.join(ROOT, "www", "js", "overview.js"), encoding="utf-8") as f:
            self.assertIn('{class: "sgn", text: c.chg}', f.read(), "...which the change is drawn in")

    def test_a_lab_days_pdf_offers_its_spans_in_the_pages_order(self):
        order = []
        for n, name in (("core.js", "PRESETS"), ("drawer.js", "LABDAY_SPANS")):
            with open(os.path.join(ROOT, "www", "js", n), encoding="utf-8") as f:
                order.append(re.findall(r'\["(\w+)",', re.search(rf"^const {name} = .*$", f.read(), re.M).group()))
        self.assertEqual(order[1], [k for k in order[0] if k in order[1]])
        self.assertEqual(len(order[1]), 5)

    def test_the_range_column_is_named_one_way(self):
        """A share link's column was "Within its range", which reads as a finding, over results outside theirs."""
        for n in ("overview.js", "latest.js", "compare.js", "share.js"):
            with open(os.path.join(ROOT, "www", "js", n), encoding="utf-8") as f:
                src = f.read()
            self.assertEqual((src.count('"Place in its range"'), src.count('"Within its range"')), (1, 0), n)

    def test_latests_column_names_stand_over_their_columns(self):
        """The names' row and each lab's are grids of their own: a column sized by its own words or by its row's type put a name beside its column."""
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            cols = re.search(r"\.lt-row,\.lab-cols\.lt-cols\{grid-template-columns:([^;]+);", f.read()).group(1)
        self.assertNotRegex(cols, r"auto|content|[\d.]em\b")


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
class DatedAhead(unittest.TestCase):
    """#2033: on Dec 17, 2026, a result dated after today never stands as its test's latest, a later one of today does, and
    results that are all dated ahead are shown and said as that, never as none."""
    REAL, SOON = ["2026-11-17T08:00:00", 130, 0, 100, "H", "130"], ["2026-12-17T20:00:00", 90, 0, 100, "", "90"]
    AHEAD, MIDNIGHT = ["2031-01-01T08:00:00", 99, 0, 100, "", "99"], ["2026-12-18T00:00:00", 105, 0, 100, "H", "105"]
    PRE = SAY_PAGE + OverviewSaysTrue.CMP + """var state = {tab: "labs", labsView: "latest", from: 0, to: Date.parse("2031-06-01T00:00:00Z"), preset: "all", sel: new Set()}, BOX = {},
        ckAt = (pts, t) => pts.filter(p => p.ts === t), ckOne = (p, v) => v, drawer = {dataset: {}}, periodLabel = () => "", msSay = () => "", HEAD = [], tabHead = x => HEAD.push(x),
        PROFILE = {id: 1}, ltSeen = null, MutationObserver = class { observe() {} }, localStorage = {getItem: () => null, setItem() {}}, filterLine = () => {}, importName = () => "", explainPanelButton = () => null,
        labGroups = xs => xs.length ? [{panel: "", labs: xs}] : [], byFrequency = xs => xs, zoomed = 0;
      $ = q => BOX[q] ||= Object.assign(el("i"), {querySelectorAll: () => [], querySelector: () => null, addEventListener() {}, classList: {contains: () => false}, textContent: "",
        replaceChildren(...c) { this.k = c.flat(Infinity).filter(x => x != null); }});"""

    def js(self, expr, pts, txt=(), files=("latest.js", "compare.js", "lab-panel.js"), pre="", now="2026-12-17T12:00:00Z"):
        """expr over s, one lab's series, and EV, its draws."""
        lab = {"name": "LDL", "unit": "mg/dL", "imp": 1, "pts": [list(p) for p in pts], "txt": [list(t) for t in txt]}
        return page_js("""(() => { %s
          ; useDates("UTC", "mdy"); Date.now = () => Date.parse(%s); const L = [%s];
          for (const p of L[0].pts) p.ts = zParse(p[0]);
          EV.push(...[...L[0].pts, ...L[0].txt].map(p => ({k: "lab", ts: zParse(p[0])}))); SERIES.splice(0, SERIES.length, ...joinSeries(L)); const s = SERIES[0];
          return %s; })()""" % (pre, json.dumps(now), json.dumps(lab), expr), [*SAY_FILES, *files], self.PRE)

    def test_labs_headline(self):
        fn = OverviewSaysTrue.drawn(self, "charts.js", "labsHead")
        head = lambda *pts, **k: self.js("(labsHead(), HEAD[0] && HEAD[0].replaceAll('\\u00a0', ' '))", pts, pre=fn, **k)   # noqa: E731
        self.assertEqual(head(self.REAL, self.AHEAD), "The one result from the Nov 17 draw is outside its reference range.")
        self.assertEqual(head(self.SOON, self.MIDNIGHT), "Nothing from the Dec 17 draw is outside its reference range.", "today's later one counts, tomorrow's at midnight doesn't")
        self.assertEqual(head(self.SOON, self.MIDNIGHT, now="2026-12-18T00:00:00Z"), "1 of 2 results from the Dec 17 and Dec 18 draws is outside its reference range.")
        self.assertIsNone(head(self.AHEAD))

    def test_the_overviews_headline_leaves_out_tomorrow_at_midnight(self):
        got = self.js("(upFrom = () => [], ovHeadline(ovLastDraw()), HEAD[0].replaceAll('\\u00a0', ' '))", [self.SOON, self.MIDNIGHT], pre="var upFrom")
        self.assertEqual(got, "Nothing from the Dec 17 draw is outside its reference range")

    def test_the_overview_with_every_result_ahead(self):
        self.assertEqual(self.js("(CFG.overview.keyLabs = ['LDL'], said(ovKeyLabs(ovLastDraw())[0]))", [self.AHEAD]).count("Every lab result is dated ahead of today."), 1)
        self.assertNotIn("Nothing is outside", self.js("said(ovKeyLabs(ovLastDraw())[0])", [], [["2031-01-01", "Detected"]]))
        self.assertNotIn("dated ahead", self.js("said(ovKeyLabs(ovLastDraw())[0])", [self.REAL, self.AHEAD]))

    def test_the_overview_names_a_key_lab_with_only_results_ahead(self):
        """It has no tile, and "Nothing outside its reference range" said nothing of it."""
        more = "SERIES.push(...[['Sodium', '2026-12-01'], ['Zinc', '2031-01-01']].map(([name, d]) => ({name, unit: 'U', n: 1, txt: [], pts: [Object.assign([d, 1, 0, 9, '', '1'], {ts: zParse(d)})]})))"
        got = lambda keys, *pts: self.js(f"(labTile = () => el('i'), {more}, CFG.overview.keyLabs = {json.dumps(keys)}, said(ovKeyLabs(ovLastDraw())[0]))", pts)   # noqa: E731
        self.assertIn("LDL has only results dated ahead of today.", got(["LDL", "Sodium"], self.AHEAD))
        self.assertIn("LDL and Zinc have only results dated ahead of today.", got(["LDL", "Sodium", "Zinc"], self.AHEAD))
        self.assertNotIn("dated ahead", got(["LDL", "Sodium"], self.REAL, self.AHEAD), "Zinc isn't a key lab")

    def latest(self, pts, txt=()):
        """Latest under All: [its finding, its rows' (value, day), its results in words]."""
        return self.js("""(renderLatest(), [$("#ltFind").textContent, $("#ltRows").k.slice(1).map(function rows(x) { return x.a && x.a.class === "lt-list" ? x.k.map(li => [li.k[0].V, li.k[0].D]) : []; }).flat(),
          $("#ltWordsBox").k.slice(1).map(said).join()])""", pts, txt, pre="""const row0 = ltRow; ltRow = (...a) => { const x = row0(...a), at = c => { let f = null;
            (function walk(y) { if (!y || typeof y !== "object") return; if (y.a.class === c) f ||= said(y); y.k.forEach(walk); })(x); return f; }; x.V = a[0].last.map(p => p[5]).join(); x.D = at("lt-day"); return x; };
          labLedgerCells = () => { const v = el("span"); v.insertBefore = () => {}; return {val: v, posBare: "", trendWords: "", chg: ""}; }; document.createTextNode = t => t; readText = () => [""]""")

    def test_latest_lists_the_one_up_to_today_and_marks_the_one_ahead(self):
        find, rows, _ = self.latest([self.REAL, self.AHEAD])
        self.assertEqual((find, rows), ("The one lab is outside its reference range at its latest result.", [["130", "Nov 17, 2026 · 4 weeks ago · 1 dated ahead of today"]]))
        self.assertEqual(self.latest([self.REAL, self.SOON])[1], [["90", "Dec 17, 2026 · today"]])
        self.assertEqual(self.latest([self.AHEAD])[1], [["99", "Jan 1, 2031 · dated ahead of today"]], "the only one: listed, marked")

    def test_latest_with_results_in_words(self):
        self.assertEqual(self.latest([self.REAL], [["2031-01-01", "Pending"]])[1:], [[["130", "Nov 17, 2026 · 4 weeks ago · 1 dated ahead of today"]], ""])
        self.assertEqual(self.latest([self.AHEAD], [["2026-11-17", "Pending"]])[1:], [[], "LDL: Pending, Nov 17, 2026 · 1 dated ahead of today"])
        self.assertEqual(self.latest([], [["2026-11-17", "Pending"], ["2031-01-01", "Detected"]])[1:], [[], "LDL: Pending, Nov 17, 2026 · 1 dated ahead of today"])
        self.assertEqual(self.latest([], [["2031-01-01", "Detected"]])[1:], [[], "LDL: Detected, Jan 1, 2031 · dated ahead of today"])

    def test_the_latest_draw_day(self):
        day = lambda *pts: self.js("(CFG.latest = {show: 'day'}, ltRow = r => el('i', {text: r.last[0][5]}), renderLatest(), [$('#ltSays').k[0], $('#ltRows').k.slice(1).map(said).join()])", pts)   # noqa: E731
        self.assertEqual(day(self.REAL, self.AHEAD), ["Results drawn on Nov 17, 2026, the latest day with results on file. ", "130"])
        self.assertEqual(day(self.AHEAD), ["Results drawn on Jan 1, 2031, the latest day with results on file. ", "99"])
        said = self.js("(CFG.latest = {show: 'day'}, renderLatest(), [$('#ltSays').k[0], $('#ltWordsBox').k.slice(1).map(said).join()])", [self.AHEAD], [["2026-11-17", "Pending"]])
        self.assertEqual(said, ["Results drawn on Nov 17, 2026, the latest day with results on file. ", "LDL: Pending, Nov 17, 2026"])

    def test_a_charts_finding_and_words(self):
        fns = OverviewSaysTrue.drawn(self, "trends.js", "labSays", "labFound")
        got = lambda *pts, txt=(), flag="": self.js(f"((s.txt[0] || {{}}).flag = '{flag}', " + "readText = (s, p) => [p[5]], rangesDiffer = () => '', [labFound(s, s.pts), labSays(s, s.pts).split('. ')[0]])", pts, txt, pre=fns)   # noqa: E731
        self.assertEqual(got(self.REAL, self.AHEAD), ["LDL is High at 130 mg/dL, as of Nov 17, 2026. 1 result is dated ahead of today.",
                                                     "LDL: 2 results from Nov 17, 2026 to Jan 1, 2031, latest 130, 1 outside reference range"])
        self.assertEqual(got(self.AHEAD)[0], "LDL: 1 result in this period, dated ahead of today.")
        said = "LDL: 1 result given in numbers in this period, dated ahead of today; its latest result, on Dec 16, 2026, is given in words: “Detected”"
        words = ["2026-12-16T08:00:00", "Detected"]
        self.assertEqual(got(self.AHEAD, txt=[words])[0], said + ".")
        self.assertEqual(got(self.AHEAD, txt=[words, ["2031-02-01", "Pending"]], flag="A")[0], said + ", ◆ Flagged.")
        self.assertEqual(got(self.AHEAD, txt=[["2031-02-01", "Detected"]])[0], "LDL: 1 result in this period, dated ahead of today.")
        self.assertIn("LDL is High at 130 mg/dL", got(self.REAL, txt=[["2031-01-01", "Pending"]])[0])

    def test_compare(self):
        got = lambda *pts: self.js("[cmpFind([{s, pts: s.pts}]), cmpLatest({s, pts: s.pts})]", pts)   # noqa: E731
        self.assertEqual(got(self.REAL, self.AHEAD), ["Latest place in its range: LDL above it (130%).", "130% of its range"])
        self.assertEqual(got(self.AHEAD), ["Latest place in its range: LDL in the upper third (99%), dated ahead of today.", "99% of its range, dated ahead of today"])

    def test_a_labs_panel(self):
        got = lambda *pts: self.js("(st => [st.last[5], st.lastIn && st.lastIn[5], labChange(st, 'mg/dL', p => p[5])])(labStats(s.pts))", pts)   # noqa: E731
        self.assertEqual(got(self.REAL, self.SOON, self.AHEAD), ["90", "90", "−40 mg/dL (−31%)"])
        self.assertEqual(got(self.REAL, self.AHEAD), ["130", "99", "One result up to today"])
        self.assertEqual(got(self.AHEAD), ["99", "99", "One result"])

    def test_the_labs_list_and_the_settings_previews(self):
        with open(os.path.join(ROOT, "www", "js", "core.js"), encoding="utf-8") as f:
            fn = re.search(r"^function latest\(.*$", f.read(), re.M).group()
        with open(os.path.join(ROOT, "www", "js", "settings.js"), encoding="utf-8") as f:
            line = re.search(r"^const labLatest = .*?;$", f.read(), re.S | re.M).group()
        self.assertEqual([self.js("latest(s)[5]", p, pre=fn) for p in ([self.REAL, self.AHEAD], [self.AHEAD])], ["130", "99"])
        for pts, want in (([self.REAL, self.AHEAD], "130"), ([self.AHEAD], "99")):
            self.assertEqual(self.js("labLatest('LDL').pts.at(-1)[5]", pts, pre="const labsRead = () => SERIES; " + line), want)
        fn = OverviewSaysTrue.drawn(self, "settings.js", "labTileValue")
        self.assertEqual([self.js("said(labTileValue(s.pts.at(-1), 'mg/dL'))", [p], pre=fn) for p in (self.REAL, self.AHEAD)], ["130mg/dL", "99mg/dL, dated ahead of today"])
        for name in ("settings.js", "presets.js"):   # both previews' tiles
            with open(os.path.join(ROOT, "www", "js", name), encoding="utf-8") as f:
                self.assertRegex(f.read(), r'"data-lab": n\}(?s:.{1,900}?)labTileValue\(last, ')


class Words(unittest.TestCase):
    def test_labs_call_the_days_shown_a_period(self):
        """Labs' charts, heatmap and Compare say "in this period" of the days shown, "range" being a reference range there."""
        for f in ("trends.js", "heatmap.js", "compare.js"):
            with open(os.path.join(ROOT, "www", "js", f), encoding="utf-8") as fh:
                self.assertNotIn("in this date range", fh.read(), f)


if __name__ == "__main__":
    unittest.main(verbosity=2)
