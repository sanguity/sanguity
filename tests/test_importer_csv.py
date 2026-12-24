#!/usr/bin/env python3
"""Tests for the generic CSV lab importer (server/importers/csv_labs.py), on fictional spreadsheets in
tests/fixtures/csv/ and a few written on the fly.

  python3 -m pytest tests/test_importer_csv.py
"""
import json, os, re, shutil, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "csv")
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from server.importers import csv_labs   # noqa: E402
from server.importers.common import Check   # noqa: E402
from pagejs import page_js   # noqa: E402


def fixture(*names):
    return {n: os.path.join(FIX, n) for n in names}


def series(data, name):
    return next(s for s in data["labs"] if s["name"] == name)


class Written(unittest.TestCase):
    """Helpers for files written in a temporary folder."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sanguity-csv-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, rel, text, encoding="utf-8"):
        path = os.path.join(self.dir, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding=encoding, newline="") as f:
            f.write(text)
        return {rel: path}


class Contract(unittest.TestCase):
    def test_names(self):
        self.assertEqual(csv_labs.NAME, "csv")
        self.assertTrue(csv_labs.LABEL)

    def test_template_imports(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "template.csv")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(csv_labs.TEMPLATE)
        self.assertGreaterEqual(csv_labs.detect({"template.csv": p}), 0.5)
        out = csv_labs.parse({"template.csv": p})
        self.assertEqual(series(out["data"], "LDL Cholesterol")["pts"][0][4], "H")


class Detect(Written):
    def test_lab_layouts_score(self):
        for name in ("us_comma.csv", "european_semicolon.csv", "tab_iso.tsv", "excel_utf16.txt", "ambiguous_dates.csv"):
            with self.subTest(name):
                score = csv_labs.detect(fixture(name))
                self.assertGreaterEqual(score, 0.5)
                self.assertLess(score, 1.0)   # a source-specific importer should win

    def test_fuller_header_scores_higher(self):
        bare = self.write("a.csv", "Date,Test,Value\n")
        full = self.write("b.csv", "Date,Test,Value,Unit,Reference range,Flag\n")
        self.assertGreater(csv_labs.detect(full), csv_labs.detect(bare))

    def test_not_labs(self):
        self.assertEqual(csv_labs.detect(fixture("not_labs.csv")), 0.0)
        self.assertEqual(csv_labs.detect(fixture("odd_headers.csv")), 0.0)
        self.assertEqual(csv_labs.detect({}), 0.0)
        self.assertEqual(csv_labs.detect(self.write("notes.md", "Date,Test,Value\n")), 0.0)   # not a spreadsheet

    def test_reads_only_the_start(self):
        big = self.write("big.csv", "Date,Test,Value,Unit\n" + "2025-01-01,Sodium,140,mmol/L\n" * 200000)
        self.assertGreater(os.path.getsize(next(iter(big.values()))), 16384 * 10)
        self.assertGreaterEqual(csv_labs.detect(big), 0.5)

    def test_utf16_astral_cut_by_the_16_kb_detection_read(self):
        """(#1965) A UTF-16 astral character cut at byte 16,384 must not hide a valid lab file."""
        astral = "\U0001f7e2"
        header, prefix = "Date,Test,Value,Unit\n", "2025-03-14,"
        text = header + "x" * (8189 - len(header) - len(prefix)) + "\n" + f"{prefix}{astral} fictional,14.2,g/dL\n" * 50
        for bom, enc in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
            p16 = os.path.join(self.dir, f"u16-{enc}.csv")
            with open(p16, "wb") as f:
                f.write(bom + text.encode(enc))
            with open(p16, "rb") as f:
                self.assertEqual(f.read(16384)[-2:], astral.encode(enc)[:2])
            self.assertGreaterEqual(csv_labs.detect({f"u16-{enc}.csv": p16}), 0.5)
            u16_sample = csv_labs._read_text(p16, limit=16384)
            self.assertTrue(u16_sample.startswith("Date,Test,Value,Unit\n"))
            self.assertNotIn(astral, u16_sample)
            self.assertTrue(u16_sample.endswith("x"))

    def test_utf8_accented_cut_by_the_16_kb_detection_read(self):
        """(#1965) A UTF-8 accented letter straddling byte 16,384 must stay UTF-8, not fall back to cp1252."""
        head, row = "Date,Test,Value,Unit\n", "2025-03-14,H\u00e4moglobin (fiktiv),14.2,g/dL\n"

        def halved(b):
            try:
                b[:16384].decode("utf-8")
            except UnicodeDecodeError:
                return True
            return False

        body = next(b for b in ((head + "x" * p + "\n" + row * 600).encode("utf-8") for p in range(len(row))) if halved(b))
        p8 = os.path.join(self.dir, "de.csv")
        with open(p8, "wb") as f:
            f.write(body)
        self.assertGreaterEqual(csv_labs.detect({"de.csv": p8}), 0.5)
        sample = csv_labs._read_text(p8, limit=16384)
        self.assertIn("H\u00e4moglobin (fiktiv)", sample)
        self.assertNotIn("H\u00c3\u00a4moglobin", sample)
        self.assertTrue(sample.splitlines()[-1].endswith("g/dL"))

    def test_close_miss_offers_mapper(self):
        self.assertEqual(csv_labs.detect(self.write("x.csv", "When,Test,Value\n")), 0.1)


class Shape(unittest.TestCase):
    """The data.json shape build.py writes."""

    @classmethod
    def setUpClass(cls):
        cls.out = csv_labs.parse(fixture("us_comma.csv"))
        cls.data = cls.out["data"]

    def test_top_level(self):
        self.assertEqual(set(self.data), {"events", "details", "labs", "costs"})
        self.assertIsInstance(self.out["warnings"], list)

    def test_events(self):
        ids = [e["id"] for e in self.data["events"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(self.data["events"], sorted(self.data["events"], key=lambda e: e["t"]))
        for e in self.data["events"]:
            self.assertEqual(set(e) - {"abn", "hidden", "src"}, {"id", "t", "k", "title", "sub", "key"})
            self.assertIn(e["k"], ("lab", "labitem"))
            self.assertIn(e["id"], self.data["details"])

    def test_labitems_per_test_and_day(self):
        items = [e for e in self.data["events"] if e["k"] == "labitem"]
        self.assertTrue(all(e["hidden"] == 1 for e in items))
        self.assertEqual(sorted((e["t"][:10], e["title"]) for e in items),
                         [("2025-03-14", "HDL Cholesterol"), ("2025-03-14", "Hemoglobin"),
                          ("2025-03-14", "LDL Cholesterol"), ("2025-03-14", "Platelet Count"),
                          ("2025-03-14", "Urine Protein"), ("2025-04-02", "CRP"), ("2025-04-02", "Hemoglobin")])
        hb = next(e for e in items if e["title"] == "Hemoglobin" and e["t"].startswith("2025-03-14"))
        det = self.data["details"][hb["id"]]
        self.assertEqual(det["type"], "result")
        self.assertEqual(det["order"], "CBC")
        self.assertEqual(det["rows"], [["Hemoglobin", "12.9", "g/dL", "13.5 - 17.5", "L"]])
        self.assertEqual(det["report"], [])
        self.assertEqual((hb["abn"], hb["sub"]), (1, "CBC"))
        self.assertRegex(hb["key"], r"^csv:h:[0-9a-f]{16}$")

    def test_lab_day_links_its_items(self):
        days = [e for e in self.data["events"] if e["k"] == "lab"]
        self.assertEqual(len(days), 2)
        first = days[0]
        self.assertEqual(first["key"], "csv:labday:2025-03-14")
        self.assertEqual(first["sub"], "CBC, Lipid Panel, Urinalysis")
        det = self.data["details"][first["id"]]
        self.assertEqual(det["type"], "labday")
        self.assertEqual(len(det["ids"]), 5)
        for i in det["ids"]:
            self.assertEqual(self.data["details"][i]["type"], "result")
        self.assertEqual(first["title"], "5 lab results")
        self.assertEqual(first["src"], "CSV")
        self.assertEqual(first["abn"], 3)   # low hemoglobin, high platelets, high LDL

    def test_series(self):
        for s in self.data["labs"]:
            self.assertEqual(set(s), {"name", "key", "unit", "panel", "n", "pts", "txt"})
            self.assertEqual(s["n"], len(s["pts"]))
            for p in s["pts"]:
                self.assertEqual(len(p), 7 + bool(p[7:]))
                self.assertIsInstance(p[1], (int, float))
                self.assertEqual(p[6], "CSV")
                self.assertIn(p[7:], ([], ["<"], [">"]))   # an edge left out of a one-sided range (#780)
        hb = series(self.data, "Hemoglobin")
        self.assertEqual(hb["unit"], "g/dL")
        self.assertEqual(hb["panel"], "CBC")
        self.assertEqual(hb["pts"], [["2025-03-14T12:00:00", 12.9, 13.5, 17.5, "L", "12.9", "CSV"],
                                     ["2025-04-02T12:00:00", 13.8, 13.5, 17.5, "", "13.8", "CSV"]])
        self.assertEqual(self.data["labs"][0]["name"], "Hemoglobin")   # most points first

    def test_text_results(self):
        up = series(self.data, "Urine Protein")
        self.assertEqual((up["n"], up["txt"]), (0, [["2025-03-14T12:00:00", "Negative"]]))


class EveryTextResult(Written):
    def test_more_than_fifty_text_results_of_a_test_are_all_kept(self):   # #1190
        """60 weekly "Negative" results of one test: all 60 kept, oldest first (the latest 50 alone left 10 out of Labs
        with no word of it, and counted as new when uploaded again)."""
        from datetime import date, timedelta
        days = [(date(2020, 1, 1) + timedelta(weeks=n)).isoformat() for n in range(60)]
        files = self.write("dipsticks.csv", "Date,Test,Result,Units,Reference Range,Flag,Panel\n"
                           + "".join(f"{d},Urine Ketones,Negative,,,,Urinalysis\n" for d in days))
        up = series(csv_labs.parse(files)["data"], "Urine Ketones")
        self.assertEqual(len(up["txt"]), 60)
        self.assertEqual([t[0][:10] for t in up["txt"]], days)


class Values(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.us = csv_labs.parse(fixture("us_comma.csv"))
        cls.eu = csv_labs.parse(fixture("european_semicolon.csv"))
        cls.tab = csv_labs.parse(fixture("tab_iso.tsv"))

    def test_comparators(self):
        crp = series(self.us["data"], "CRP")["pts"][0]
        self.assertEqual((crp[1], crp[5], crp[3], crp[4], crp[7]), (5, "<5", 10, "", "<"))
        fer = series(self.eu["data"], "Ferritin")["pts"][0]
        self.assertEqual((fer[1], fer[5], fer[4]), (1000, ">1000", "H"))
        vit = series(self.tab["data"], "Vitamin D")["pts"][0]
        self.assertEqual((vit[1], vit[5], vit[4]), (150, ">150", "H"))

    def test_one_sided_ranges(self):
        ldl = series(self.us["data"], "LDL Cholesterol")["pts"][0]
        self.assertEqual(ldl[2:5] + ldl[7:], [None, 100, "H", "<"])   # "<100": 100 itself is outside it (#780)
        hdl = series(self.us["data"], "HDL Cholesterol")["pts"][0]
        self.assertEqual(hdl[2:5] + hdl[7:], [40, None, "", ">"])   # ">40"
        rows = [("Date", "Test", "Value", "Unit", "Reference range"), ("2025-03-14", "LDL Cholesterol", "100", "mg/dL", "<100"),
                ("2025-03-15", "LDL Cholesterol", "100", "mg/dL", "<=100"), ("2025-03-16", "LDL Cholesterol", "100", "mg/dL", "up to 100"),
                ("2025-03-17", "LDL Cholesterol", "100", "mg/dL", "less than 100"), ("2025-03-14", "eGFR", "60", "mL/min", ">60"),
                ("2025-03-15", "eGFR", "60", "mL/min", ">= 60"), ("2025-03-16", "eGFR", "<=60", "mL/min", ">60")]
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, "edges.csv"), "w", encoding="utf-8") as f:
                f.write("".join(",".join(r) + "\n" for r in rows))
            got = csv_labs.parse({"edges.csv": os.path.join(d, "edges.csv")})["data"]
        finally:
            shutil.rmtree(d, ignore_errors=True)
        self.assertEqual([[p[3], p[4]] + p[7:] for p in series(got, "LDL Cholesterol")["pts"]],
                         [[100, "H", "<"], [100, ""], [100, ""], [100, "H", "<"]], "at the edge: high where it's left out (#780)")
        self.assertEqual([[p[2], p[4]] + p[7:] for p in series(got, "eGFR")["pts"]], [[60, "L", ">"], [60, ""], [60, "L", ">"]])

    def test_thousands_separator(self):
        self.assertEqual(series(self.us["data"], "Platelet Count")["pts"][0][1], 1200)

    def test_decimal_commas_and_low_high(self):
        hb = series(self.eu["data"], "Hämoglobin")["pts"]
        self.assertEqual(hb[0], ["2025-03-14T08:15:00", 14.2, 13.5, 17.5, "", "14,2", "CSV"])
        self.assertEqual(hb[1][4], "L")
        self.assertEqual(series(self.eu["data"], "Kreatinin")["pts"][0][4], "H")   # from the limits, no flag given
        row = next(d for d in self.eu["data"]["details"].values() if d["type"] == "result")
        self.assertEqual(row["rows"][0][3], "13.5 - 17.5")   # range text built from low and high

    def test_quoted_field_and_title_line(self):
        self.assertEqual(series(self.eu["data"], "TSH; basal")["pts"][0][1], 2.1)
        self.assertEqual(self.eu["warnings"], [])

    def test_value_with_unit_in_one_cell(self):
        g = series(self.tab["data"], "Glucose, Blood")
        self.assertEqual(g["unit"], "mmol/L")
        self.assertEqual([p[1:5] for p in g["pts"]], [[5.2, 3.9, 5.5, ""], [6.1, 3.9, 5.5, "H"]])

    def test_titer_is_text(self):
        ana = series(self.tab["data"], "ANA titer")
        self.assertEqual((ana["pts"], ana["txt"][0][1]), ([], "1:160"))

    def test_skipped_rows_warned(self):
        w = " ".join(self.us["warnings"])
        self.assertIn("no test name: us_comma.csv line 10", w)
        self.assertIn("couldn't be read: us_comma.csv line 11 ('04/31/2025')", w)
        self.assertIn("no value: us_comma.csv line 12", w)
        self.assertIn("'yesterday'", " ".join(self.tab["warnings"]))

    def test_the_review_shows_what_was_skipped(self):
        """import-jobs.js opens the import's notes where one says something wasn't kept, not where they only say how it was read."""
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            page = f.read()
        rx = re.search(r"const SAYS_LEFT_OUT = (/.+/i);", page).group(1)
        self.assertRegex(page, r"open: [^,]*j\.warnings\.some\(w => SAYS_LEFT_OUT\.test\(w\)\)")
        skipped = [w for w in self.us["warnings"] if w.startswith("Skipped")]
        self.assertEqual(len(skipped), 3)
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "n.csv"), "w", encoding="utf-8") as f:
                f.write("Date,Test,Value,Einheit\n2025-01-01,Potassium,4.4,mmol/L\n")
            unread = csv_labs.parse({"n.csv": f.name})["warnings"]
        self.assertEqual(unread, ["n.csv: the column “Einheit” (column 4) wasn't read."])
        shown = skipped + ["a.xml: left out Aspirin: it has no start date.", "l.csv: 2 lines above the column names weren't read (lines 2, 3).",
                           "l.csv: 1 line above the column names wasn't read (line 1).",
                           *unread, "x.ndjson: skipped 2 lines that weren't valid JSON."]
        folded = ["1 value isn't a number, so it was kept as a text result, not charted: l.csv line 2 ('Negative')."]
        self.assertEqual(page_js(f"{json.dumps(shown + folded)}.map(w => {rx}.test(w))", []), [True] * len(shown) + [False] * len(folded), shown)


class Dates(Written):
    def test_iso_forms(self):
        f = self.write("d.csv", "Date,Test,Value\n2025-03-14,A,1\n2025/03/15 07:05,A,2\n20250316,A,3\n"
                                "2025-03-17T08:00:00Z,A,4\n2025-03-18 08:00:00+0100,A,5\n")
        pts = series(csv_labs.parse(f)["data"], "A")["pts"]
        self.assertEqual([p[0] for p in pts], ["2025-03-14T12:00:00", "2025-03-15T07:05:00", "2025-03-16T12:00:00",
                                               "2025-03-17T08:00:00+00:00", "2025-03-18T08:00:00+01:00"])

    def test_month_names_and_time_column(self):
        out = csv_labs.parse(fixture("excel_utf16.txt"))
        self.assertEqual([p[0] for p in series(out["data"], "Triglycerides")["pts"]],
                         ["2025-01-15T12:00:00", "2025-01-22T12:00:00"])
        f = self.write("t.csv", "Date,Time,Test,Value\n14 March 2025,2:30 PM,A,1\n")
        self.assertEqual(series(csv_labs.parse(f)["data"], "A")["pts"][0][0], "2025-03-14T14:30:00")

    def test_file_settles_day_or_month_first(self):
        us = self.write("us.csv", "Date,Test,Value\n03/04/2025,A,1\n03/14/2025,A,2\n")
        out = csv_labs.parse(us)
        self.assertEqual([p[0][:10] for p in series(out["data"], "A")["pts"]], ["2025-03-04", "2025-03-14"])
        self.assertEqual(out["warnings"], [])
        eu = self.write("eu.csv", "Date,Test,Value\n03/04/2025,A,1\n14/03/2025,A,2\n")
        out = csv_labs.parse(eu)
        self.assertEqual([p[0][:10] for p in series(out["data"], "A")["pts"]], ["2025-03-14", "2025-04-03"])
        self.assertEqual(out["warnings"], [])

    def test_ambiguous_dates_warned(self):
        out = csv_labs.parse(fixture("ambiguous_dates.csv"))
        self.assertEqual([p[0][:10] for p in series(out["data"], "Sodium, Blood")["pts"]], ["2025-03-04", "2025-05-06"])
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("month/day", out["warnings"][0])

    def test_dotted_dates_day_first(self):
        f = self.write("d.csv", "Date;Test;Value\n03.04.2025;A;1\n")
        out = csv_labs.parse(f)
        self.assertEqual(series(out["data"], "A")["pts"][0][0][:10], "2025-04-03")
        self.assertIn("day/month", out["warnings"][0])

    def test_mixed_orders_skip_the_unclear(self):
        f = self.write("m.csv", "Date,Test,Value\n14/03/2025,A,1\n03/14/2025,A,2\n05/06/2025,A,3\n")
        out = csv_labs.parse(f)
        self.assertEqual(len(series(out["data"], "A")["pts"]), 2)
        w = " ".join(out["warnings"])
        self.assertIn("mixes day-first and month-first", w)
        self.assertIn("'05/06/2025'", w)


class Layouts(Written):
    def test_tab_and_bom(self):
        f = self.write("t.tsv", "﻿Date\tAnalyte\tResult\tUOM\tRef Range\n2025-02-01\tWBC\t11,4\tK/uL\t4,0 - 11,0\n")
        p = series(csv_labs.parse(f)["data"], "WBC")["pts"][0]
        self.assertEqual(p[1:5], [11.4, 4.0, 11.0, "H"])

    def test_quoted_decimal_commas_in_comma_file(self):
        f = self.write("q.csv", 'Date,Test,Value,Unit,Range\n2025-02-01,Potassium,"3,2",mmol/L,"3,5 - 5,1"\n')
        p = series(csv_labs.parse(f)["data"], "Potassium, Blood")["pts"][0]
        self.assertEqual(p[1:5], [3.2, 3.5, 5.1, "L"])

    def test_a_comma_is_read_as_the_file_shows(self):
        """"1,250" was 1.25 in every file with tabs or semicolons. Its other numbers now say whether a comma is decimal;
        where they don't, or say both, it's kept as text and said."""
        head = "Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t{}\n"
        ask = ('n.tsv: the file\'s other numbers don\'t settle whether the comma in a number like "1,250" groups thousands or is a decimal '
               "comma, so they weren't read. A value like that is kept as text, not charted.")
        for rng, other, x, hi in (("200 - 1,100", "Hemoglobin\t14.2\tg/dL\t", 1250, 1100),   # a value with a decimal point
                                  ("200 - 1,100", "Potassium\t4\tmmol/L\t3.5 - 5.1", 1250, 1100),   # a range
                                  ("200 - 1,100", "Ferritin\t1,234.5\tng/mL\t", 1250, 1100),
                                  ("0,2 - 1,1", "Potassium\t4\tmmol/L\t", 1.25, 1.1),
                                  ("", "Ferritin\t1.234,5\tng/mL\t", 1.25, None), ("", "CRP\t<0,500\tmg/L\t", 1.25, None),
                                  ("", "Sodium\t140\tmmol/L\t", None, None),   # nothing says
                                  ("", "TSH\t2.345\tmU/L\t", None, None),   # (as unsure as the comma)
                                  ("", "Hemoglobin\t14.2\tg/dL\t13,5 - 17,5", None, None)):   # both
            f = self.write("n.tsv", head.format(rng) + f"2025-01-01\t{other}\n")
            out = csv_labs.parse(f)
            b12 = next(s for s in out["data"]["labs"] if "B12" in s["name"])
            if x is None:
                self.assertEqual((b12["pts"], [t[1] for t in b12["txt"]]), ([], ["1,250"]), other)
                self.assertEqual(out["warnings"], [ask, "1 value couldn't be read as a number, so it was kept as text, not charted: "
                                                        "n.tsv line 2 ('1,250')."], other)
                self.assertIsInstance(out["warnings"][0], Check)   # open on the review
            else:
                self.assertEqual((b12["pts"][0][1], b12["pts"][0][3], out["warnings"]), (x, hi, []), (rng, other))
        f = self.write("s.csv", "Date;Test;Value;Low;High\n2025-01-01;Platelets;1,250;150;400\n2025-01-01;Potassium;4;3.5;5.1\n")
        self.assertEqual(csv_labs.parse(f)["data"]["labs"][0]["pts"][0][1:5], [1250, 150, 400, "H"])   # its limits' own columns

    def test_a_comment_doesnt_say_what_a_comma_is(self):
        """A value's cell that starts with a number but is a comment ("12.03. nicht auswertbar") isn't one of the numbers that show
        the file's decimal mark."""
        head = "Date;Test;Value;Unit;Range\n2025-02-01;TSH;2,345;mU/l;\n"
        for more in ("2025-02-01;Kalium;4,1;mmol/l;\n2025-02-01;Befund;12.03. nicht auswertbar;;\n", "2025-02-01;Kalium;4,1 mmol/l;;\n2025-02-01;Befund;1.5 of 3;;\n",
                     "2025-02-01;Kalium;4,1 H;mmol/l;\n2025-02-01;Befund;2.5 siehe Text;mg/l;\n"):
            out = csv_labs.parse(self.write("n.csv", head + more))
            tsh = next(s for s in out["data"]["labs"] if "TSH" in s["name"])
            self.assertEqual([p[1] for p in tsh["pts"]], [2.345], more)
            self.assertFalse([w for w in out["warnings"] if "comma" in w], more)
        out = csv_labs.parse(self.write("n.csv", head + "2025-02-01;Befund;4,1 siehe Text;;\n"))   # a comment's alone settles nothing
        self.assertEqual([s["pts"] for s in out["data"]["labs"] if "TSH" in s["name"]], [[]])

    def test_no_thousands_after_a_leading_zero(self):
        """#859: "0,500" was 500 in a comma-delimited file that writes decimal points (a leading 0 read as a thousands
        group). Now, in each mode, values, ranges and Low and High columns alike: where the file's commas group thousands
        "0,500" is unread, kept as printed (a text value, no range) and the upload says so, "0,05" 0.05, "1,250" 1250,
        "12,500" 12500; where they're decimal (semicolons, or "0,500" or "4,5" among the values) 0.5, 0.05, 1.25, 12.5."""
        nums = {"0,500": (None, 0.5), "0,05": (0.05, 0.05), "1,250": (1250, 1.25), "12,500": (12500, 12.5)}
        rows = [(f"2025-02-{i + 1:02d}", "Lipase", n, "", "", "") for i, n in enumerate(nums)]   # each a value
        rows += [(f"2025-03-{i + 1:02d}", "Lipase", "5", "<" + n, "", "") for i, n in enumerate(nums)]   # each a range's high
        rows += [(f"2025-04-{i + 1:02d}", "Lipase", "5", "", "", n) for i, n in enumerate(nums)]   # each in a High column

        def read(name, delim, extra):
            q = (lambda c: f'"{c}"') if delim == "," else (lambda c: c)
            lines = [delim.join(["Date", "Test", "Value", "Unit", "Range", "Low", "High"])] + [
                delim.join([d, t, q(v), "U/L", q(r), q(lo), q(hi)]) for d, t, v, r, lo, hi in rows + extra]
            out = csv_labs.parse(self.write(name, "\n".join(lines) + "\n"))
            s = series(out["data"], "Lipase")
            at = {p[0][:10]: p for p in s["pts"]}
            got = [(at.get(d) or [None, None])[1] for d, *_ in rows[:4]], [(at.get(d) or [None] * 4)[3] for d, *_ in rows[4:]]
            return got, [x[1] for x in s["txt"]], out["warnings"]

        points = [("2025-05-01", "Potassium", "4.2", "3.5 - 5.1", "", "")]
        got, txt, warnings = read("points.csv", ",", points)   # a file that writes decimal points: its commas group thousands
        self.assertEqual(got, ([None, 0.05, 1250, 12500], [None, 0.05, 1250, 12500] * 2))
        self.assertEqual(txt, ["0,500"], "kept as printed, a text value")
        self.assertIn("1 value couldn't be read as a number, so it was kept as text, not charted: points.csv line 2 ('0,500').", warnings)
        self.assertIn("2 ranges couldn't be read, so they aren't used for the flag: points.csv line 6 ('<0,500'), points.csv line 10 "
                      "('0,500').", warnings)
        for name, delim in (("semicolons.csv", ";"), ("quoted.csv", ",")):
            got, txt, warnings = read(name, delim, [])   # its commas decimal: semicolons, or "0,500" among its values
            self.assertEqual((got, txt), (([0.5, 0.05, 1.25, 12.5], [0.5, 0.05, 1.25, 12.5] * 2), []), name)
            self.assertFalse([w for w in warnings if "couldn't be read" in w], name)
        self.assertEqual([csv_labs.number(n) for n in nums], [None, 0.05, 1250, 12500], "Type them in's other records' numbers")

    def test_a_value_not_fully_understood_is_kept_as_text(self):
        """A number with more after it than its unit or a flag ("1l.9", "9 or 90") was cut to its first number, charted
        and flagged by the range. Typed rows are read with read_row too."""
        def read(value, unit=""):
            row = {"test": "Probe", "date": "2025-01-01", "value": value, "unit": unit, "range": "3 - 500"}
            r = csv_labs.read_row(lambda f: row.get(f, ""))[0]
            return r["x"], r["unit"], r["flag"]
        for value, unit in (("1l.9", "g/dL"), ("1O.2", "mmol/L"), ("9 or 90", "mg/dL"), ("0.9 to 1.1", "mg/dL"), ("4 repeat 14", "mmol/L"),
                            ("13.8 see note 2", "g/dL"), ("1O", "g/dL"), ("1l", "L"), ("5.2 mmol/L", "mg/dL"), ("1.5 x10^3", "uL"),
                            ("4.5x", "mmol/L"), ("1l.9", ""), ("1O.2 mmol/L", ""), ("1Og/dL", ""), ("1l g/dL", ""), ("1l/min", ""),
                            ("9 or 90", ""), ("9 repeat/14", ""), ("4,5x", ""), ("1.5 x10^3", ""), ("2 fasting", "")):
            self.assertEqual(read(value, unit), (None, unit, ""), (value, unit))
        for value, unit, got in (("5.2 mg/dL", "", (5.2, "mg/dL", "")), ("5.2 mg/dl", "mg/dL", (5.2, "mg/dL", "")), ("180mg/dL", "", (180, "mg/dL", "")),
                                 ("250 10^3/uL", "K/uL", (250, "K/uL", "")), ("250 x10E3/uL", "", (250, "x10E3/uL", "")),
                                 ("6 10^9/L", "", (6, "10^9/L", "")), ("90 mL/min/1.73 m2", "", (90, "mL/min/1.73 m2", "")),
                                 ("5.4 % of total Hgb", "", (5.4, "% of total Hgb", "")), ("12 mg/g creat", "", (12, "mg/g creat", "")),
                                 ("4 /hpf", "", (4, "/hpf", "")), ("90 fL", "", (90, "fL", "")), ("15 mm/hr", "", (15, "mm/hr", "")),
                                 ("30 mg/24 h", "", (30, "mg/24 h", "")), ("6 mIU/mL", "", (6, "mIU/mL", "")), ("2 L", "g/dL", (2, "g/dL", "L")),
                                 ("600 mg/dL H", "mg/dL", (600, "mg/dL", "H")), ("5%", "", (5, "%", ""))):
            self.assertEqual(read(value, unit), got, (value, unit))
        f = self.write("n.csv", "Date,Test,Value,Unit,Range\n2025-01-01,Hemoglobin,1l.9,g/dL,13.5-17.5\n2025-01-02,Hemoglobin,14.2,g/dL,13.5-17.5\n")
        out = csv_labs.parse(f)
        s = out["data"]["labs"][0]
        self.assertEqual(([p[1] for p in s["pts"]], [t[1] for t in s["txt"]]), ([14.2], ["1l.9"]))
        self.assertEqual(out["warnings"], ["1 value isn't a number, so it was kept as a text result, not charted: n.csv line 2 ('1l.9')."])

    def test_a_flag_word_after_the_number_is_its_flag(self):
        def read(value, unit="mmol/L", rng="3.5 - 5.1", flag=""):
            row = {"test": "Probe", "date": "2025-01-01", "value": value, "unit": unit, "range": rng, "flag": flag}
            r = csv_labs.read_row(lambda f: row.get(f, ""))[0]
            return r["x"], r["unit"], r["flag"]
        for word, flag in (("A", "A"), ("AA", "A"), ("Abnormal", "A"), ("Critical", "A"), ("N", ""), ("Normal", ""), ("HI", "H"), ("LO", "L"), ("h", "H"),
                           ("H*", "H"), ("(H)", "H"), ("Critical High", "H"), ("Panic low", "L"), ("H", "H"), ("low", "L")):
            for value, unit in ((f"4.1 {word}", "mmol/L"), (f"4.1 mmol/L {word}", "mmol/L"), (f"4.1 mmol/L {word}", ""), (f"4.1 {word} mmol/L", "")):
                self.assertEqual(read(value, unit), (4.1, "mmol/L", flag), (value, unit))
        self.assertEqual(read("5.9 A"), (5.9, "mmol/L", "H"), "placed by the range")
        self.assertEqual(read("4.1 A", flag="L")[2], "L", "the flag column first")
        self.assertEqual(read("4.1 N", unit=""), (4.1, "", ""))
        for value, unit, got in (("30 mg/24 h", "", (30, "mg/24 h", "H")), ("2 l", "", (2, "l", "L")), ("2 L", "L", (2, "L", "L")), ("5 h", "", (5, "h", ""))):
            self.assertEqual(read(value, unit), got, "a unit, not a flag")
        # a unit in letters the flag words drop, or spelled as one of them, is never a printed flag
        for value, unit, got in (("25.3 万/μL", "", (None, "", "")), ("250 千/µL", "K/uL", (None, "K/uL", "")), ("120 г/L", "", (None, "", "")),
                                 ("250 #/L", "", (None, "", "")), ("5 µL", "g/dL", (None, "g/dL", "")), ("40 HU", "", (40, "HU", "")),
                                 ("5 LU", "", (5, "LU", "")), ("40 HU", "g/L", (None, "g/L", "")), ("40 HU H", "", (40, "HU", "H"))):
            self.assertEqual(read(value, unit, "0 - 500"), got, value)
        for word, flag in (("H", "H"), ("(L)", "L"), ("[H]", "H"), ("H*", "H"), ("*L", "L"), ("Critical high", "H"), ("Critical-High", "H"), ("mg/dL H", "H")):
            self.assertEqual(read("40 " + word, "mg/dL", "0 - 500"), (40, "mg/dL", flag), word)
        for value in ("9 or 90 A", "4.1 final", "13.8 see note 2", "4.1 yes", "4.1 no", "4.1 y", "1l.9 A", "4.1 A 5.2"):
            self.assertIsNone(read(value)[0], value)

    def test_the_rows_unit_spelled_two_ways_is_one(self):
        def read(value, unit, test="Probe"):
            row = {"test": test, "date": "2025-01-01", "value": value, "unit": unit}
            r = csv_labs.read_row(lambda f: row.get(f, ""))[0]
            return r["x"], r["unit"]
        for a, b in (("K/uL", "K/mcL"), ("K/mcL", "10^9/L"), ("mcg/dL", "ug/dL"), ("sec", "seconds"), ("Million/uL", "M/uL"), ("Mill/mcL", "10*6/uL"),
                     ("units/L", "U/L"), ("IU/L", "U/L"), ("mg/g creat", "mg/g"), ("Thousands/uL", "Tsd/µl"), ("%", "% of total Hgb"), ("Bil/L", "K/uL"),
                     ("mg/24 hours", "mg/24h"), ("ng/mL", "ug/L"), ("mL/min/1.73 m2", "mL/min/1.73m2"), ("mU/L", "uIU/mL"), ("T/L", "10^12/L")):
            self.assertEqual((read("5 " + a, b), read("5 " + b, a)), ((5, b), (5, a)), (a, b))
        for a, b in (("mg/dL", "mg/L"), ("mg/dL", "mmol/L"), ("K/uL", "M/uL"), ("ug/dL", "mg/dL"), ("ng/mL FEU", "ng/mL DDU"), ("U/L", "U/mL"),
                     ("mEq/L", "mmol/L"), ("%", "g/dL"), ("T/L", "K/uL"), ("g/L", "10^9/L"), ("ug/mg creat", "mg/mmol creat")):
            self.assertEqual((read("5 " + a, b)[0], read("5 " + b, a)[0]), (None, None), (a, b))
        self.assertEqual(read("4 mEq/L", "mmol/L", "Potassium"), (4, "mmol/L"))   # one unit for this test
        for u in ("5 EU", "5 AU", "5 percent", "5 s/co ratio"):   # and with no unit of its own
            self.assertEqual(read(u, "")[0], 5)

    # units as a US, a UK and a German sheet write them in the value's own cell, and others labs print
    UNITS = ("g/dL|mg/dL|K/uL|K/mcL|M/mcL|x10^3/mcL|x10E3/uL|x 10(3)/uL|10*3/uL|10*6/uL|x10*3/uL|Thousand/uL|Thousands/uL|Thousand/mcL|"
             "Million/uL|Millions/uL|Mill/uL|cells/mcL|cells/uL|/mcL|/uL|10^3 cells/uL|%|fL|pg|mEq/L|U/L|IU/L|units/L|mcg/dL|ug/dL|ng/mL|pg/mL|"
             "uIU/mL|mIU/L|mL/min/1.73m2|mL/min/1.73 m2|mL/min/1.73m^2|mL/min/1.73|mm/hr|mg/g creat|ug/mg creat|mcg/mg creat|% of total Hgb|"
             "% A1c|ng/mL FEU|ug/mL FEU|/HPF|/100 WBC|WBC/hpf|mg/24 h|mg/24 hours|log10 IU/mL|log10 copies/mL|copies/mL|mOsm/kg|sec|seconds|ratio|"
             "mg/dL calc|S/CO|10^9/L|x 10^9/L|10*9/L|10 9/L|10^12/L|g/L|mmol/L|umol/L|µmol/L|nmol/L|pmol/L|fmol/L|miu/L|mU/L|kU/L|ml/min/1.73m2|"
             "mg/mmol|mg/mmol Cr|mmol/mol|mmol/mol Hb|ug/L|% HbA1c|% Hb|mm/h|mm/1h|Bil/L|Billion/L|Trillion/L|"
             "Tsd/µl|Tsd./µl|Mio/µl|Mio./µl|Mrd/l|Gpt/l|Tpt/l|G/l|T/l|Giga/L|Tera/L|mg/dl|µg/l|ng/ml|µU/ml|mU/l|µkat/l|mval/l|mg/g Krea|l/l|"
             "UI/L|mUI/L|µUI/mL|kIU/L|kUA/L|gm|mg|nmol/min/mL|U/g Hb|lakhs/cumm").split("|")
    NOT_UNITS = ("or 90|- 5|to 7|(repeat)|, 4.2|x10^3|x 10(3)|10*6|casts|repeat|nicht auswertbar|see note 2|of 3|fasting|O.2 mmol/L|l g/dL|O/L|"
                 "14 mg/dL|/80 mmHg|/10|n/a|H/L|repeat/14|or 90 mg/dL|- 5/hpf|mg/dL 10 mg/dL|mg/dL see note|mg/dL (repeat)|g/dL or 14|h after a meal/drink").split("|")

    def test_a_unit_in_the_values_cell_is_known_by_its_shape(self):
        """Where the row has no unit, what follows the number is one by its shape, not only by a list; never a letter used as a
        digit, a second value, the number's own power of ten or a comment."""
        def read(value):
            row = {"test": "Probe", "date": "2025-01-01", "value": value, "range": "3 - 500"}
            r = csv_labs.read_row(lambda f: row.get(f, ""))[0]
            return r["x"], r["unit"], r["flag"]
        for u in self.UNITS:
            self.assertEqual(read("5.2 " + u), (5.2, u, ""), u)
        self.assertEqual(csv_labs.read_row(lambda f: {"test": "Urobilinogen", "date": "2025-01-01", "value": "0.2 E.U./dL", "range": "0.2 - 1.0"}
                                           .get(f, ""))[0]["x"], 0.2)
        self.assertEqual(csv_labs.read_row(lambda f: {"test": "Urobilinogen", "date": "2025-01-01", "value": "0.2 E.U./dL", "unit": "EU/dL"}
                                           .get(f, ""))[0]["x"], 0.2)
        for u in self.NOT_UNITS:
            self.assertEqual(read("9 " + u), (None, "", ""), u)
        for v in ("1l.9", "1O.2", "1O.2 mmol/L", "1Og/dL", "1Omg/dL", "1lg/dL", "1l g/dL", "1l/min", "1Smg/dL", "4.5x", "1O", "1l"):
            self.assertEqual(read(v), (None, "", ""), v)
        for v, u in (("6.1K/mcL", "K/mcL"), ("5IU/L", "IU/L"), ("6,1Tsd/µl", "Tsd/µl"), ("12sec", "sec"), ("280mOsm/kg", "mOsm/kg")):
            self.assertEqual(read(v)[1], u, v)

    def test_a_range_in_brackets_is_read_and_one_unread_said(self):
        def read(rng, **more):
            row = {"test": "Probe", "date": "2025-01-01", "value": "12", "range": rng, **more}
            r = csv_labs.read_row(lambda f: row.get(f, ""))[0]
            return r["lo"], r["hi"], r["edge"], r["flag"], r["range"], r["unread"]
        for rng, got in (("(0-4)", (0, 4, "", "H")), ("[0 - 4]", (0, 4, "", "H")), ("( <12 )", (None, 12, "<", "H")), ("(>=60)", (60, None, "", "L"))):
            self.assertEqual(read(rng), (*got, rng, []), rng)
        for rng in ("(0-4) (5-9)", "Adult 0-4", "see note 2"):
            self.assertEqual(read(rng), (None, None, "", "", rng, [("range", rng)]), rng)
        self.assertEqual(read("see note 2", low="0", high="4")[3:], ("H", "see note 2", []), "the limits' own columns say it")
        self.assertEqual(read("Negative")[5], [])
        out = csv_labs.parse(self.write("n.csv", "Date,Test,Value,Range\n2025-01-01,Potassium,4.4,adult 3.5-5.1\n"))
        self.assertEqual(out["warnings"], ["1 range couldn't be read, so it isn't used for the flag: n.csv line 2 ('adult 3.5-5.1')."])
        out = csv_labs.parse(self.write("n.tsv", "Date\tTest\tValue\tRange\n2025-01-01\tPlatelets\t1,250\t(150.0-400.0)\n"))
        self.assertEqual(out["data"]["labs"][0]["pts"][0][1:5], [1250, 150.0, 400.0, "H"])   # its numbers show the file's decimal mark

    def test_two_columns_for_one_part_are_said(self):
        """The first of two columns that could be one part of a result is read, and the review says which, before Add."""
        said = "n.csv: more than one column could be {}: “{}” (column {}) was read, and {} left out. If that's the wrong one, take it out of the file and upload it again."
        for head, row, want in (
                ("Name,Date,Test,Result", "Ann Roe,2025-01-01,Potassium,4.4", ("the test name", "Name", 1, "“Test” (column 3) was")),
                ("Date,Test,Result,Value", "2025-01-01,Potassium,Normal,4.4", ("the result value", "Result", 3, "“Value” (column 4) was")),
                ("Date Reported,Date Collected,Test,Value", "2025-01-09,2025-01-04,Potassium,4.4", ("the date", "Date Reported", 1, "“Date Collected” (column 2) was")),
                ("Date,Test,Value,Unit,Normal,Ref Range", "2025-01-01,Potassium,4.4,mmol/L,Yes,3.5-5.1", ("the reference range", "Normal", 5, "“Ref Range” (column 6) was")),
                ("Date,Test,Value,Value,Level", "2025-01-01,Potassium,4.4,4.5,4.6", ("the result value", "Value", 3, "“Value” (column 4), “Level” (column 5) were"))):
            out = csv_labs.parse(self.write("n.csv", f"{head}\n{row}\n"))
            first = out["warnings"][0]
            self.assertEqual((first, type(first)), (said.format(*want), Check))
        out = csv_labs.parse(self.write("n.csv", "Date,Test,Value,Result,Note\n2025-01-01,Potassium,4.4,,fasting\n"))
        self.assertEqual(out["warnings"], ["n.csv: the column “Note” (column 5) wasn't read."], "an empty column leaves nothing out")   # (owner OK 2026-12-24)
        two = self.write("n.csv", "Date,Test,Result,Value\n2025-01-01,Potassium,Normal,4.4\n")
        self.assertEqual(csv_labs.parse(two, {"value": "Value"})["warnings"], [], "chosen by hand")
        wide = csv_labs.parse(self.write("w.csv", "Date,Test," + ",".join(["Value"] * 400) + "\n2025-01-01,Potassium" + ",4.4" * 400 + "\n"))["warnings"]
        self.assertIn("“Value” (column 15), and 387 more were left out", wide[0])
        self.assertLess(len(wide[0]), 700)

    def test_a_status_or_a_patients_column_not_read_is_said(self):
        def said(text, mapping=None):
            w = csv_labs.parse(self.write("n.csv", text), mapping)["warnings"]
            self.assertTrue(all(isinstance(x, Check) for x in w), w)   # open on the review
            return w
        row = "Date,Test,Value,{}\n2025-01-01,Potassium,4.4,{}\n2025-01-02,Potassium,9.9,{}\n2025-01-03,Potassium,4.5,{}\n"
        self.assertEqual(said(row.format("Result Status", "Final", "Corrected", "Not cancelled")), ["n.csv: the column “Result Status” (column 4) wasn't read."])
        self.assertEqual(said(row.format("Status", "Final", "Cancelled - hemolyzed", "entered-in-error")),
                         ["n.csv: the column “Status” (column 4) wasn't read. 2 rows are marked cancelled, withdrawn or entered in error there, "
                          "and were read as results all the same (lines 3, 4)."])
        self.assertIn("1 row is marked cancelled, withdrawn or entered in error there, and was read as a result all the same (line 3).",
                      said(row.format("Order Status", "Final", "WITHDRAWN", ""))[0])
        self.assertEqual(said(row.format("Patient Name,DOB", "Ann Roe,1970-01-01", "ann  roe,1970-01-01", '"Roe, Ann",1970-01-01')),
                         ["n.csv: the columns “Patient Name” (column 4), “DOB” (column 5) weren't read."])
        two = said(row.format("Patient,MRN", "Ann Roe,", "Bob Poe,", "Ann Roe,"))
        self.assertEqual(two, ["n.csv: the column “Patient” (column 4) wasn't read. It has more than one value, so check that all of "
                               "these results are one person's."])
        self.assertEqual(said(row.format("Status,MRN", "Cancelled,17", "Final,18", "Final,17")),
                         ["n.csv: the columns “Status” (column 4), “MRN” (column 5) weren't read. 1 row is marked cancelled, withdrawn or entered in error "
                          "there, and was read as a result all the same (line 2). “MRN” (column 5) has more than one value, so check that "
                          "all of these results are one person's."])
        other = csv_labs.parse(self.write("n.csv", row.format("Urteil,Notiz,Comment", "ok,a,", "ok,b,cancelled", "ok,c,")))["warnings"]
        self.assertEqual([(str(x), isinstance(x, Check)) for x in other],
                         [("n.csv: the columns “Urteil” (column 4), “Notiz” (column 5), “Comment” (column 6) weren't read.", False)], "any other column")   # (owner OK 2026-12-24)
        both = csv_labs.parse(self.write("n.csv", row.format("Status,Note,Empty", "Final,a,", "Final,b,", "Final,c,")))["warnings"]
        self.assertEqual(both, ["n.csv: the column “Status” (column 4) wasn't read.", "n.csv: the column “Note” (column 5) wasn't read."], "each column named once")
        wide = csv_labs.parse(self.write("w.csv", "Date,Test,Value," + ",".join(["Extra"] * 400) + "\n2025-01-01,Potassium,4.4" + ",x" * 400 + "\n"))["warnings"]
        self.assertTrue(len(wide) == 1 and wide[0].endswith(", and 388 more, weren't read.") and len(wide[0]) < 500, wide)
        bare = lambda cols: csv_labs.parse(self.write("n.csv", row.format(cols, "a,1", "b,2", "c,3")))["warnings"]   # noqa: E731
        self.assertEqual(bare(","), ["n.csv: the columns one with no name (column 4), one with no name (column 5) weren't read."])
        self.assertEqual(bare("Notiz,"), ["n.csv: the columns “Notiz” (column 4), one with no name (column 5) weren't read."])
        self.assertEqual(csv_labs.parse(self.write("n.csv", row.format("", "a", "b", "c")))["warnings"], ["n.csv: the column with no name (column 4) wasn't read."])
        by_hand = csv_labs.parse(self.write("n.csv", row.format("Notiz", "a", "b", "c")), {"n.csv": {"date": "Date", "test": "Test", "value": "Value"}})
        self.assertEqual(by_hand["warnings"], [], "left out by hand")
        named = said(row.format("Name", "Ann Roe", "Bob Poe", "Ann Roe"))   # may be the test's: said as that
        self.assertEqual((len(named), "could be the test name" in named[0]), (1, True))
        named = said(row.format("Name", "Ann Roe", "Bob Poe", "Ann Roe"), {"test": "Test"})   # not where the test's was chosen
        self.assertIn("the column “Name” (column 4) wasn't read. It has more than one value", named[0])

    def test_flag_column_wins_and_words(self):
        f = self.write("f.csv", "Date,Test,Value,Range,Flag\n2025-01-01,A,5,1-10,High\n2025-01-01,B,0.5,1-10,A\n"
                                "2025-01-01,C,5,1-10,N\n2025-01-01,D,18.1 H,,\n")
        d = csv_labs.parse(f)["data"]
        self.assertEqual([series(d, n)["pts"][0][4] for n in "ABCD"], ["H", "L", "", "H"])

    def test_a_flag_that_says_no_way_is_kept(self):
        """#817: a report's own flag comes first. A Flag column's "A", "AA", "Abnormal", "Critical" or "Alert", which
        say no way, is placed by the range where it can be, and kept as "A" where it can't (a value inside its range, or
        with none given), on the point, the row and the lab day's count; before, the range alone said it, so it was kept
        with no flag. "N" and "Normal" say neither: the range alone. Hand entry reads rows the same way."""
        f = self.write("a.csv", "Date,Test,Value,Unit,Range,Flag\n2025-01-01,RDW,13.1,%,11.0-15.0,A\n2025-01-01,MCH,35.0,pg,27.0-33.0,A\n"
                                "2025-01-01,MCV,70,fL,80-100,Abnormal\n2025-01-01,Fibrinogen,300,mg/dL,,AA\n"
                                "2025-01-01,Neutrophils,58,%,40-74,Critical\n2025-01-01,Basophils,1,%,0-2,Alert\n"
                                "2025-01-01,MPV,9.9,fL,7.5-12.5,N\n2025-01-01,Eosinophils,9,%,0-6,Normal\n"
                                "2025-01-01,Urine culture,Positive,,,A\n")
        d = csv_labs.parse(f)["data"]
        got = {s["name"]: s["pts"][0][4] for s in d["labs"] if s["pts"]}
        self.assertEqual(got, {"RDW": "A", "MCH": "H", "MCV": "L", "Fibrinogen": "AA", "Neutrophils": "AA", "Basophils": "A",   # (owner OK 2026-12-24)
                               "MPV": "", "Eosinophils": "H"})
        rows = {r[0]: r[4] for e in d["details"].values() if e.get("type") == "result" for r in e["rows"]}
        self.assertEqual(rows, {"RDW": "A", "MCH": "H", "MCV": "L", "Fibrinogen": "AA", "Neutrophils": "AA", "Basophils": "A",   # (owner OK 2026-12-24)
                                "MPV": "", "Eosinophils": "H", "Urine culture": "A"})
        self.assertEqual([e.get("abn") for e in d["events"] if e["k"] == "lab"], [8])
        typed = {"test": "RDW", "date": "2025-01-01", "value": "13.1", "range": "11.0-15.0", "flag": "A"}
        r, _ = csv_labs.read_row(lambda k: typed.get(k, ""))
        self.assertEqual(r["flag"], "A", "a typed result's too")

    def test_a_critical_flag_is_kept_on_the_result_and_its_row(self):
        f = self.write("c.csv", "Date,Test,Value,Unit,Range,Flag\n2025-01-01,RDW,19.0,%,11.0-15.0,Critical High\n2025-01-01,MCH,12.0,pg,27.0-33.0,LL\n")
        d = csv_labs.parse(f)["data"]
        self.assertEqual({s["name"]: s["pts"][0][4] for s in d["labs"]}, {"RDW": "HH", "MCH": "LL"})
        self.assertEqual({r[0]: r[4] for e in d["details"].values() if e.get("type") == "result" for r in e["rows"]}, {"RDW": "HH", "MCH": "LL"})

    def test_a_yes_in_an_abnormal_column_is_a_flag(self):
        """#835: an "Abnormal" or "Out of range" column that answers yes or no ("Y", "Yes", "True"; "N", "No") is read
        by the one rule: a yes is a flag that says no way, placed by the range where it can be, else kept "A"; a no says
        neither, so the range alone. Before, the range alone said each, so a yes inside the range was dropped."""
        for header in ("Abnormal", "Out of range"):
            with self.subTest(header=header):
                f = self.write("y.csv", f"Date,Test,Value,Range,{header}\n2025-01-01,A,5,1-10,Y\n2025-01-01,B,5,1-10,Yes\n"
                                        "2025-01-01,C,12,1-10,yes\n2025-01-01,D,5,,TRUE\n2025-01-01,E,5,1-10,No\n2025-01-01,F,12,1-10,N\n"
                                        "2025-01-01,G,0.5,1-10,no\n")
                d = csv_labs.parse(f)["data"]
                self.assertEqual([series(d, n)["pts"][0][4] for n in "ABCDEFG"], ["A", "A", "H", "A", "", "H", "L"])

    def test_one_test_in_two_units(self):
        f = self.write("u.csv", "Date,Test,Value,Unit\n2025-01-01,Glucose,95,mg/dL\n2025-02-01,Glucose,100,mg/dL\n"
                                "2025-03-01,Glucose,5.4,mmol/L\n")
        d = csv_labs.parse(f)["data"]
        self.assertEqual(series(d, "Glucose, Blood")["n"], 2)
        self.assertEqual(series(d, "Glucose, Blood (mmol/l)")["unit"], "mmol/L")

    def test_several_files_and_duplicates(self):
        files = {**self.write("a/one.csv", "Date,Test,Value\n2025-01-01,A,1\n2025-01-02,A,2\n"),
                 **self.write("b/two.csv", "Date,Test,Value\n2025-01-02,A,2\n2025-01-03,A,3\n"),
                 **self.write("b/readme.csv", "Name,Email\n")}
        out = csv_labs.parse(files)
        self.assertEqual([p[1] for p in series(out["data"], "A")["pts"]], [1, 2, 3])
        w = " ".join(out["warnings"])
        self.assertIn("appeared twice", w)
        self.assertIn("Not read: b/readme.csv", w)

    def test_lab_column_in_detail(self):
        f = self.write("l.csv", "Date,Test,Value,Performing Lab\n2025-01-01,A,1,Fictional Labs\n")
        d = csv_labs.parse(f)["data"]
        item = next(e for e in d["events"] if e["k"] == "labitem")
        self.assertEqual(d["details"][item["id"]]["lab"], "Fictional Labs")
        self.assertIn("Fictional Labs", item["sub"])

    def test_many_bad_rows_fold_into_one_warning(self):
        f = self.write("b.csv", "Date,Test,Value\n" + "2025-01-01,A,\n" * 12 + "2025-01-01,A,1\n")
        w = csv_labs.parse(f)["warnings"]
        self.assertEqual(len(w), 1)
        self.assertIn("Skipped 12 rows with no value", w[0])
        self.assertIn("and 7 more", w[0])


class UnlistedCodes(Written):
    """#1954, as the FHIR importer's test says (tests/test_importer_fhir.py UNLISTED): a lab whose LOINC code
    lab-aliases.json doesn't list is never named or charted as the list's lab of its name. A spreadsheet's rows of one
    test name with two codes, or with a code and without one, are two series where their names are."""

    def parse(self, results):
        """A spreadsheet of results: (name, LOINC code, value, unit); {series: ([values], [text results], its code)}."""
        rows = "".join(f"2026-03-0{1 + i % 3},{name},{value},{unit or ''},{code or ''}\n" for i, (name, code, value, unit) in enumerate(results))
        out = csv_labs.parse(self.write("labs.csv", "Date,Test,Result,Units,LOINC\n" + rows))
        from server import importers
        self.assertEqual(importers.check(out), [])
        return {s["name"]: (sorted(p[1] for p in s["pts"]), [t[1] for t in s["txt"]], s["key"].partition("loinc:")[2] or None)
                for s in out["data"]["labs"]}

    def test_a_urine_test_is_never_the_blood_test_of_its_name(self):
        from tests.test_importer_fhir import UNLISTED, UNLISTED_SERIES
        # (a series with no code in the file takes the one lab-aliases.json gives its name)
        self.assertEqual(self.parse(UNLISTED), {**UNLISTED_SERIES, "Potassium, Blood": ([4.1], [], "2823-3")})

    def test_spellings_of_a_listed_lab_under_one_code_are_one_series(self):
        from tests.test_importer_fhir import SPELLINGS, SPELLINGS_SERIES
        self.assertEqual(self.parse(SPELLINGS), SPELLINGS_SERIES)


class Keys(Written):
    """Stable source keys, so a re-import matches instead of duplicating."""

    ROWS = [("2025-03-14", "Hemoglobin", "12.9", "g/dL", "CBC"), ("2025-03-14", "Platelet Count", "250", "K/uL", "CBC"),
            ("2025-04-02", "CRP", "<5", "mg/L", ""), ("2025-04-02", "Urine Protein", "Negative", "", "")]

    @staticmethod
    def keys(data):
        return ({e["key"]: (e["k"], e["title"]) for e in data["events"]}, {s["key"]: s["name"] for s in data["labs"]})

    def test_reordered_file_with_other_delimiter_same_keys(self):
        a = self.write("a.csv", "Date,Test,Value,Unit,Panel\n" + "".join(",".join(r) + "\n" for r in self.ROWS))
        # other columns order, semicolons, US dates, other test-name case and spacing, rows reversed, an extra column
        b = self.write("export/b.csv", "Panel;Units;Result;Analyte;Collected;Notes\n" + "".join(
            f"{p};{u};{v};  {t.upper()} ;{d[5:7]}/{d[8:]}/{d[:4]};x\n" for d, t, v, u, p in reversed(self.ROWS)))
        ka, kb = self.keys(csv_labs.parse(a)["data"]), self.keys(csv_labs.parse(b)["data"])
        self.assertEqual(set(ka[0]), set(kb[0]))
        self.assertEqual(len(ka[0]), 6)   # four labitems, two days
        self.assertEqual(set(ka[1]), set(kb[1]))
        self.assertIn("csv:labday:2025-04-02", ka[0])
        self.assertIn("loinc:718-7", ka[1])   # hemoglobin: lab-aliases.json gives the code

    def test_extended_file_keeps_old_keys(self):
        a = self.write("a.csv", "Date,Test,Value,Unit\n2025-01-01,A,1,mg\n")
        b = self.write("b.csv", "Date,Test,Value,Unit\n2025-01-01,A,1,mg\n2025-01-01,B,2,mg\n2025-02-01,A,3,mg\n")
        ka, kb = self.keys(csv_labs.parse(a)["data"]), self.keys(csv_labs.parse(b)["data"])
        self.assertLessEqual(set(ka[0]), set(kb[0]))
        self.assertEqual(len(kb[0]), 5)

    def test_changed_value_new_key(self):
        a = self.write("a.csv", "Date,Test,Value\n2025-01-01,A,1\n")
        b = self.write("b.csv", "Date,Test,Value\n2025-01-01,A,1.5\n")
        item = lambda f: next(k for k, v in self.keys(csv_labs.parse(f)["data"])[0].items() if v[0] == "labitem")  # noqa: E731
        self.assertNotEqual(item(a), item(b))

    def test_duplicate_rows_kept_once(self):
        f = self.write("d.csv", "Date,Test,Value\n2025-01-01,A,1\n2025-01-01, a ,1\n")
        out = csv_labs.parse(f)
        self.assertEqual(sum(e["k"] == "labitem" for e in out["data"]["events"]), 1)
        self.assertIn("appeared twice", " ".join(out["warnings"]))

    def test_loinc_series_key(self):
        f = self.write("l.csv", "Date,Test,Value,Unit,LOINC Code\n2025-01-01,Hemoglobin,14,g/dL,718-7\n")
        self.assertEqual(csv_labs.parse(f)["data"]["labs"][0]["key"], "loinc:718-7")

    def test_series_of_one_code_have_keys_of_their_own(self):
        """(#1954) Series keys are unique within a file, as the FHIR and C-CDA importers make them: one test code in two
        units adds "|<unit>" to each series of it, and still shared (two names, one code and unit) "|<name>". A series
        alone with its code keeps its key. Two series of one key had the whole file refused (importers.check)."""
        f = self.write("k.csv", "Date,Test,Value,Unit,LOINC\n2025-01-01,Hemoglobin,13,g/dL,718-7\n2025-01-02,Hemoglobin,8,mmol/L,718-7\n"
                                "2025-01-03,Hemoglobin,13.5,g/dL,\n2025-01-01,Urine Creat,120,mg/dL,2161-8\n"
                                "2025-01-02,Creat Urine,118,mg/dL,2161-8\n2025-01-01,Zorb,1,U,\n2025-01-02,ZORB,2,U,\n"
                                "2025-01-01,Sodium,140,mmol/L,\n")
        out = csv_labs.parse(f)
        from server import importers
        self.assertEqual(importers.check(out), [])
        self.assertEqual(self.keys(out["data"])[1], {
            "loinc:718-7|g/dL": "Hemoglobin", "loinc:718-7|mmol/L": "Hemoglobin (mmol/l)",
            "loinc:2161-8|Urine Creat": "Urine Creat", "loinc:2161-8|Creat Urine": "Creat Urine",
            "csv:zorb|U|Zorb": "Zorb", "csv:zorb|U|ZORB": "ZORB", "loinc:2951-2": "Sodium, Blood"})


class Mapping(unittest.TestCase):
    def test_by_header(self):
        out = csv_labs.parse(fixture("odd_headers.csv"),
                             mapping={"date": "When", "test": "What", "value": "How much", "unit": "Measured in"})
        self.assertEqual(series(out["data"], "Magnesium")["pts"][0][:2], ["2025-06-01T12:00:00", 1.9])
        self.assertEqual(series(out["data"], "Magnesium")["unit"], "mg/dL")

    def test_by_index(self):
        out = csv_labs.parse(fixture("odd_headers.csv"), mapping={"date": 0, "test": 1, "value": 2})
        self.assertEqual(series(out["data"], "Magnesium")["n"], 1)

    def test_unknown_column(self):
        with self.assertRaisesRegex(ValueError, "no column called 'Wann'"):
            csv_labs.parse(fixture("odd_headers.csv"), mapping={"date": "Wann", "test": "What", "value": "How much"})


class Errors(Written):
    def test_missing_column_named(self):
        with self.assertRaises(ValueError) as cm:
            csv_labs.parse(fixture("odd_headers.csv"))
        msg = str(cm.exception)
        self.assertIn("no column for the date and the test name and the result value", msg)
        self.assertIn("Columns found: When, What, How much, Measured in", msg)
        f = self.write("x.csv", "Date,Test,Units\n2025-01-01,A,mg\n")
        with self.assertRaisesRegex(ValueError, "no column for the result value"):
            csv_labs.parse(f)

    def test_nothing_to_read(self):
        with self.assertRaisesRegex(ValueError, "no spreadsheet"):
            csv_labs.parse(self.write("notes.pdf", "%PDF"))
        with self.assertRaisesRegex(ValueError, "is empty"):
            csv_labs.parse(self.write("e.csv", ""))

    def test_no_readable_rows(self):
        with self.assertRaisesRegex(ValueError, "No lab results could be read.*no value"):
            csv_labs.parse(self.write("e.csv", "Date,Test,Value\n2025-01-01,A,\n"))


class Refusal(Written):
    """(#1383) An upload of spreadsheets alone that no importer recognises: what each lacks and has, what one needs."""

    NEAR = "Date,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n"

    def test_the_columns_it_lacks_and_has(self):
        NEEDS = csv_labs.NEEDS
        for head, lacks in (("Date,Lab test,Number,Unit", "the result value"),                         # two of the three: a near miss
                            ("Drawn on,Lab test,Number,Unit", "the date or the result value"),           # the issue's own
                            ("When,What,How much", "the date, the test name or the result value")):      # the app test's (2026-12-11)
            f = self.write("lab 1383.csv", head + "\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n")
            self.assertEqual(csv_labs.refusal(f), f"lab 1383.csv has no column for {lacks}, so it can't be read as a lab "
                             f"spreadsheet. Columns found: {', '.join(head.split(','))}. {NEEDS}", head)
        self.assertEqual(csv_labs.detect(self.write("x.csv", "Date,Lab test,Number,Unit\n2025-03-14,A,1,g/dL\n")), 0.1)   # still below THRESHOLD

    def test_the_columns_found_are_cut(self):
        head = "A" * 60 + "," + ",".join(f"Col {i}" for i in range(2, 15)) + ","   # 14 names and an empty cell
        f = self.write("wide.csv", head + "\n" + ",".join(["1"] * 15) + "\n")
        self.assertEqual(csv_labs.refusal(f),
                         "wide.csv has no column for the date, the test name or the result value, so it can't be read as a "
                         "lab spreadsheet. Columns found: " + ", ".join(["A" * 39 + "…"] + [f"Col {i}" for i in range(2, 13)])
                         + ", and 2 more. " + csv_labs.NEEDS)

    def test_a_spreadsheet_with_no_column_names(self):
        self.assertEqual(csv_labs.refusal(self.write("blank.csv", "\n\n,,,\n")),
                         "blank.csv has nothing Sanguity could read as column names. " + csv_labs.NEEDS)

    def test_a_spreadsheet_that_cant_be_decoded(self):   # a UTF-16 mark, then half a character: as if it had no column names
        path = os.path.join(self.dir, "odd.csv")
        with open(path, "wb") as f:
            f.write(b"\xff\xfe\x00\xd8A\x00,\x00")
        self.assertEqual(csv_labs.refusal({"odd.csv": path}),
                         "odd.csv has nothing Sanguity could read as column names. " + csv_labs.NEEDS)

    def test_what_isnt_seen_is_left_out(self):   # #1383, #1747: direction and control characters, file's and column's
        f = self.write("a\u202egpj.csv", "When,\u202eWhat\x1b\u2066\n1,2\n")
        self.assertEqual(csv_labs.refusal(f), "agpj.csv has no column for the date, the test name or the result value, so "
                         "it can't be read as a lab spreadsheet. Columns found: When, What. " + csv_labs.NEEDS)
        self.assertEqual(csv_labs.refusal(self.write("b.csv", "\u202e,\x1b\x85,\u2028\n")),
                         "b.csv has nothing Sanguity could read as column names. " + csv_labs.NEEDS)
        from server import bidi   # the same direction controls as the rest of the app (#1747)
        self.assertEqual(set(csv_labs._DIRECTION), {chr(c) for c in range(0x3000) if bidi.CONTROLS.match(chr(c))})

    def test_a_character_the_16_kb_read_cuts(self):   # #1383: the names still said as written
        head, row = "Datum,Pr\u00fcfung,Wert\n", "2025-03-14,H\u00e4moglobin (fiktiv),14.2\n"

        def halved(b):
            try:
                b[:16384].decode("utf-8")
            except UnicodeDecodeError:
                return True
            return False
        body = next(b for b in ((head + "x" * p + "\n" + row * 600).encode() for p in range(len(row))) if halved(b))
        path = os.path.join(self.dir, "de.csv")
        with open(path, "wb") as f:
            f.write(body)
        self.assertIn("Columns found: Datum, Pr\u00fcfung, Wert.", csv_labs.refusal({"de.csv": path}))
        # UTF-16: an astral character (a surrogate pair) whose first half is the read's last two bytes, 16,382 and 16,383
        text = "Date,Lab test,Number\n" + "x" * (8190 - 22) + "\n" + "\U0001d5d4 (fictional),1,2\n" * 50
        path = os.path.join(self.dir, "u16.csv")
        with open(path, "wb") as f:
            f.write(b"\xff\xfe" + text.encode("utf-16-le"))
        with open(path, "rb") as f:
            self.assertEqual(f.read(16384)[-2:], "\U0001d5d4".encode("utf-16-le")[:2])   # (the cut is where it's meant to be)
        self.assertIn("Columns found: Date, Lab test, Number.", csv_labs.refusal({"u16.csv": path}))

    def test_the_rest_counted_not_read(self):   # #1383: a big upload reads only the spreadsheets it names
        files = {}
        for i in range(50):
            files.update(self.write(f"s{i:02}.csv", "When,What\n1,2\n"))
        with mock.patch.object(csv_labs, "_head", wraps=csv_labs._head) as head:   # weakened: counts the reads only, the real reader runs
            out = csv_labs.refusal(files)
        self.assertEqual(head.call_count, 3)
        self.assertTrue(out.endswith(" 47 more spreadsheets can't be read either. " + csv_labs.NEEDS), out)

    def test_never_what_one_needs_alone(self):   # #1383: nothing said of any file, no refusal (today's words instead)
        self.assertIsNone(csv_labs.refusal(self.write("labs.csv", "Date,Test,Value\n2025-03-14,A,1\n")))

    def test_a_long_file_name_is_cut(self):   # #1383: its last 80 characters
        rel = "folder/" + "n" * 120 + " end.csv"
        self.assertEqual(csv_labs.refusal(self.write(rel, "When,What\n1,2\n")),
                         "\u2026" + rel[-80:] + " has no column for the date, the test name or the result value, so it can't be "
                         "read as a lab spreadsheet. Columns found: When, What. " + csv_labs.NEEDS)

    def test_several_spreadsheets_said_once(self):
        def said(rel):
            return (f"{rel} has no column for the date, the test name or the result value, so it can't be read as a lab "
                    "spreadsheet. Columns found: When, What.")
        files = {}
        for c in "edcba":   # written out of order: said by path
            files.update(self.write(f"{c}.csv", "When,What\n1,2\n"))
        out = csv_labs.refusal(files)
        self.assertEqual(out, " ".join([said("a.csv"), said("b.csv"), said("c.csv"),
                                        "2 more spreadsheets can't be read either.", csv_labs.NEEDS]))
        self.assertEqual(out.count(csv_labs.NEEDS), 1)
        del files["e.csv"]
        self.assertEqual(csv_labs.refusal(files), " ".join([said("a.csv"), said("b.csv"), said("c.csv"),
                                                            "1 more spreadsheet can't be read either.", csv_labs.NEEDS]))

    def test_only_spreadsheets(self):
        only = csv_labs.only_spreadsheets
        self.assertTrue(only({"A.CSV": "x", "b.Tsv": "x", "sub/c.txt": "x"}))
        self.assertTrue(only({"a.csv": "x", ".DS_Store": "x", "Thumbs.db": "x", "sub/desktop.ini": "x", "._a.csv": "x"}))
        self.assertFalse(only({"a.csv": "x", "b.pdf": "x"}))
        self.assertFalse(only({}))
        self.assertFalse(only({".DS_Store": "x"}))
        near = self.write("a.csv", self.NEAR)
        self.assertIsNone(csv_labs.refusal({**near, **self.write("b.pdf", "%PDF-1.4 not records")}))
        junk = os.path.join(self.dir, "._a.csv")
        with open(junk, "wb") as f:
            f.write(b"\x00\x05\x16\x07Mac OS X        \x00\x02\x00\x00")   # what a Mac leaves beside a file
        self.assertEqual(csv_labs.refusal({**near, "._a.csv": junk}),
                         "a.csv has no column for the result value, so it can't be read as a lab spreadsheet. "
                         "Columns found: Date, Lab test, Number, Unit. " + csv_labs.NEEDS)


class RegistryCheck(unittest.TestCase):
    def test_output_passes_the_registry_check(self):   # the shape the app stores (server/importers/__init__.py)
        from server import importers as registry
        for name in ['ambiguous_dates.csv', 'european_semicolon.csv', 'excel_utf16.txt', 'tab_iso.tsv', 'us_comma.csv']:
            with self.subTest(name):
                files = {name: os.path.join(FIX, name)}
                self.assertEqual(registry.check(csv_labs.parse(files), files), [])


class NonAsciiDigits(Written):
    def test_a_urine_panels_results_keep_their_own_charts(self):
        out = csv_labs.parse(self.write("u.csv", "Date,Panel,Test,Value,Unit,LOINC\n2026-03-01,CMP,Glucose,95,mg/dL,\n2026-03-08,Urinalysis,Glucose,250,mg/dL,\n"
                                                 "2026-03-08,Urinalysis,Glucose,Negative,,\n2026-03-08,Urine,Creatinine,0.9,mg/dL,2160-0\n"))["data"]
        self.assertEqual({s["name"]: ([p[1] for p in s["pts"]], [t[1] for t in s["txt"]], s["key"]) for s in out["labs"]},
                         {"Glucose, Blood": ([95], [], "loinc:2345-7"), "Glucose (urine)": ([250], ["Negative"], "csv:glucose (urine)|mg/dL"),
                          "Creatinine": ([0.9], [], "loinc:2160-0")})

    def test_a_value_in_other_digits_is_not_charted_as_a_number(self):   # #1866
        out = csv_labs.parse(self.write("v.csv", "Date,Test,Value\n2025-03-14,A,\u0661\u0662\n2025-03-15,A,7\n"))
        self.assertEqual([p[1] for p in series(out["data"], "A")["pts"]], [7])
        self.assertTrue(any("isn't a number" in w for w in out["warnings"]), out["warnings"])


if __name__ == "__main__":
    unittest.main()
