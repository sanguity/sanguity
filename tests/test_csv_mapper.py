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
import random
import re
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
        self.assertIsNone(csv_labs.sniff(self.write("ctrl.csv", "Drawn on,Lab test,Number,Unit\n\u202e,\x07,   ,\t\n")))
        mixed = {**self.write("a.csv", SAMPLE_CSV), **self.write("b.pdf", b"%PDF-1.4 fake")}
        self.assertIsNone(csv_labs.sniff(mixed))

    def test_sniff_lookup_headers_keep_up_to_max_header(self):
        prefix = "Very long column name " * 4   # 88 chars (> 80)
        h1, h2 = prefix + "alpha", prefix + "beta"
        f1 = self.write("a.csv", f"{h1},Lab test,Number\n2025-03-14,Hemoglobin,14.2\n")
        f2 = self.write("b.csv", f"{h2},Lab test,Number\n2025-03-14,Hemoglobin,14.2\n")
        s1, s2 = csv_labs.sniff(f1)["a.csv"], csv_labs.sniff(f2)["b.csv"]
        self.assertEqual(s1["headers"][0], s2["headers"][0])
        self.assertEqual(len(s1["headers"][0]), csv_labs.SNIFF_HEADER_CHARS)
        self.assertNotEqual(s1["lookup_headers"][0], s2["lookup_headers"][0])
        self.assertEqual(s1["lookup_headers"][0], h1)
        self.assertEqual(s2["lookup_headers"][0], h2)


class RowsAddUp(unittest.TestCase):
    """(#1383) Whatever a spreadsheet's header row and the columns matched, each of its rows becomes a result or is said:
    the header row is never one of its results, and what's read is what was matched."""

    DATE_TEST_VALUE = {"date": 0, "test": 1, "value": 2}

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sanguity-rows-")
        self.addCleanup(shutil.rmtree, self.d, True)

    def write(self, body):
        p = os.path.join(self.d, "l.csv")
        with open(p, "wb") as f:
            f.write(body.encode("utf-8"))
        return {"l.csv": p}

    def matched(self, body, columns=None):
        """(sniffed, parse's answer) of a file read with the columns matched in the row sniff() found."""
        files = self.write(body)
        info = csv_labs.sniff(files)["l.csv"]
        return info, csv_labs.parse(files, {"l.csv": columns or self.DATE_TEST_VALUE},
                                    csv_labs.header_rows({"l.csv": info}))

    @staticmethod
    def results(out):
        return sum(e["k"] == "labitem" for e in out["data"]["events"])

    def said(self, out):
        """How many rows the warnings say weren't saved."""
        w = " ".join(out["warnings"])
        return sum(int(n) for n in re.findall(r"Skipped (\d+) row|Left out (\d+) result|: (\d+) lines? above", w) for n in n if n)

    def test_a_result_is_never_the_header_row(self):
        for head, rows in (
                ("Datum;Analyse;Ergebnis;Bewertung", ["14.03.2025;Kalium;4,1;", "14.03.2025;Ferritin;12;low", "15.03.2025;Kalium;5,9;high", "16.03.2025;Kalium;4,4;"]),
                ("Datum,Analyse,Ergebnis,Urteil", ["2025-03-14,Kalium,4.1,ok", "2025-03-15,Kalium,4.4,Normal", "2025-03-16,Kalium,4.2,Normal"]),
                ("Drawn on,Investigation,Outcome,Unit,Notes", ["2025-03-14,Kalium,4.1,mmol/L,", "2025-03-15,Kalium,5.9,High,Abnormal", "2025-03-16,Kalium,4.4,mmol/L,"]),
                ("Datum,Analyse,Ergebnis,Low,Hinweis", ["2025-03-14,Kalium,negativ,,low", "2025-03-15,Kalium,4.4,3.5,normal"]),   # a header naming "Low"
                ("Datum;Analyse;Ergebnis;Urteil", ["2025-03-14;Kalium;4,1;", ";Ferritin;negativ;low", "2025-03-15;Kalium;4,2;"]),   # no date, no number
                (";Analyse;Ergebnis;", ["2025-03-14;Kalium;4,1;", ";Ferritin;negativ;low"])):   # columns without a name
            info, out = self.matched(head + "\n" + "\n".join(rows) + "\n")
            self.assertEqual(info["headers"], head.split(";" if ";" in head else ","))
            self.assertEqual(self.results(out) + self.said(out), len(rows), (head, out["warnings"]))
            self.assertEqual(self.said(out), sum(r.startswith(";") for r in rows), out["warnings"])

    def test_titles_blank_lines_and_sep(self):
        rows = "14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n"
        for above, lines in (("Lab export for Robin (fictional)\n", "1 line above the column names wasn't read (line 1)."),
                             ("Lab export for Robin (fictional);;\n\n;;\n", "1 line above the column names wasn't read (line 1)."),
                             ("Robin Example (fictional), 12 Main St, Springfield\n", "1 line above the column names wasn't read (line 1)."),
                             ("Patient;Robin (fictional);DOB;01.01.1990\n\nPrinted;16.03.2025\n", "2 lines above the column names weren't read (lines 1, 3)."),
                             ("sep=;\n", None), ('"sep=;"\n\n', None), ("\n" * 30, None)):
            info, out = self.matched(above + "Datum;Analyse;Ergebnis\n" + rows)
            self.assertEqual(info["headers"], ["Datum", "Analyse", "Ergebnis"], above)
            self.assertEqual(self.results(out), 2, above)
            self.assertEqual(out["warnings"], [f"l.csv: {lines}"] if lines else [], above)
        info, out = self.matched("sep=|\nDatum|Analyse, Probe|Ergebnis\n2025-03-14|Kalium, Serum|4,1\n")   # the delimiter it names
        self.assertEqual((info["headers"], self.results(out)), (["Datum", "Analyse, Probe", "Ergebnis"], 1))

    def test_line_breaks_in_quotes(self):
        info, out = self.matched('"Datum\nder Probe",Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,"nüchtern,\nmorgens"\n2025-03-15,Kalium,4.2,\n')
        self.assertEqual(info["headers"][0], "Datum der Probe")
        self.assertEqual((self.results(out), out["warnings"]), (2, []))

    def test_a_quote_mark_left_open_is_said(self):
        for close, kept in (("", 1), ('\n2025-03-17,Kalium,4.4,zu"\n2025-03-18,Kalium,4.5,', 2)):   # to the file's end, or a later quote mark
            body = 'Datum,Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,"offen\n2025-03-15,Kalium,4.2,\n2025-03-16,Kalium,4.3,' + close
            _, out = self.matched(body)
            self.assertEqual(self.results(out), kept)
            n = body.strip().count("\n") - kept
            self.assertTrue(out["warnings"][0].startswith(f'Skipped {n} rows inside a quote mark (") left open on an earlier line: l.csv line 3, '), out["warnings"])

    def test_the_header_again_a_footer_and_rows_without_a_date_or_value(self):
        _, out = self.matched("Datum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\nDatum;Analyse;Ergebnis\n15.03.2025;Kalium;4,2\n"
                              ";Kalium;4,3\n16.03.2025;Kalium;\nEnde des Berichts\n")
        self.assertEqual(self.results(out), 2)
        self.assertEqual(out["warnings"], ["Skipped 1 row repeating the column names: l.csv line 3.",
                                           "Skipped 1 row with no date: l.csv line 5.", "Skipped 1 row with no value: l.csv line 6.",
                                           "Skipped 1 row with no test name: l.csv line 7."])

    def values(self, body, columns=None):
        """[(test, value as reported, unit)] read of a file, in its order by day, and the warnings."""
        out = self.matched(body, columns)[1] if columns else csv_labs.parse(self.write(body))
        rows = [out["data"]["details"][e["id"]]["rows"][0] for e in out["data"]["events"] if e["k"] == "labitem"]
        return [tuple(r[:3]) for r in rows], out["warnings"]

    SPLIT = 'Skipped {} with a comma in the value and no quote marks around it ("4,1"): '

    def test_a_value_split_by_its_comma_isnt_saved_as_half(self):
        """"4,1" without quote marks in a comma-delimited file was saved as 4, its unit as 1."""
        good = "2025-03-20,Natrium,140"
        for head, bad, whole in (
                ("Date,Test,Value", ["Kalium,4,1", "Quick,13,5 H", "CRP,<0,5", "Kalium,4,1 mmol/L", "Thrombozyten,1,250", "TSH,0,0125", "Kalium,4,1,"], ""),
                ("Date,Test,Value,Unit", ["Kalium,4,1,mmol/L", "Kalium,4,1,", "Kalium,4,1 mmol/L", "INR,2,5"], ",mmol/L"),
                ("Date,Test,Value,Unit,Flag", ["Kalium,4,1,mmol/L,", "Kalium,4,1,mmol/L"], ",mmol/L,"),   # (the last cell left out)
                ("Date,Test,Value,Unit,Reference range", ["Kalium,4,1,mmol/L,3,5-5,1"], ",mmol/L,135-145"),
                ("Date,Test,Value,Range", ["Kalium,4,1,3-5"], ",135-145"),
                ("Date,Test,Value,Einheit,Notiz", ["Kalium,4,1,mmol/L"], ",mmol/L,"),   # a unit column nothing reads
                ("Date,Test,Value,Low,High", ["Kalium,4,1,3,5,5,1", "Kalium,4,1,3,5"], ",135,145"),
                ("Date,Test,Value,Note", ["Kalium,4,1,fasting"], ",fasting")):
            for row in bad:
                got, said = self.values(f"{head}\n2025-03-14,{row}\n{good}{whole}\n")
                self.assertEqual([r[:2] for r in got], [("Natrium", "140")], (head, row))
                left = {"Date,Test,Value,Einheit,Notiz": ["l.csv: the column “Einheit” (column 4) wasn't read."],   # (owner OK 2026-12-24)
                        "Date,Test,Value,Note": ["l.csv: the column “Note” (column 4) wasn't read."]}.get(head, [])
                self.assertEqual((said[:-1], len(said)), (left, len(left) + 1), said)   # (owner OK 2026-12-24)
                self.assertTrue(said[-1].startswith(self.SPLIT.format("1 row") + "l.csv line 2 ('"), said)
        got, said = self.values("Datum,Analyse,Ergebnis\n2025-03-14,Kalium,4,1\n2025-03-15,Kalium,5\n", self.DATE_TEST_VALUE)   # matched by hand
        self.assertEqual((got, said), ([("Kalium", "5", "")], [self.SPLIT.format("1 row") + "l.csv line 2 ('4,1')."]))
        # digits of three in a file that writes decimal points: thousands
        got, said = self.values("Date,Test,Value\n2025-03-14,Thrombozyten,1,250\n2025-03-15,Kalium,4.1\n")
        self.assertEqual((got, said), ([("Kalium", "4.1", "")], [self.SPLIT.format("1 row") + "l.csv line 2 ('1,250')."]))

    def test_whole_numbers_are_kept_whatever_follows_them(self):
        """Every row a good one: none skipped for a comma, and nothing said but a column that wasn't read."""
        for head, rows in (
                ("Date,Test,Value,Unit", ["4,mmol/L", "140,", "12,%", "250,10^3/uL", "60,1/min", "12,10/uL"]),
                ("Date,Test,Value,Note", ["140,12", "5,1", "7,"]),                       # a note column of digits
                ("Date,Test,Value,", ["140,12", "5,1"]),                                 # without a name
                ("Date,Test,Value", ["4,fasting", "5,2 h after a meal", "6"]),           # not even a comma for it
                ("Date,Test,Value", ["4.1,12", "140,12", "5,1"]),                        # a file that writes decimal points
                ("Date,Test,Value", ['"4,1",12', '"5,2",']),                             # quote marks around it
                ("Date,Test,Value,Low,High", ["4,3,5", "5,3,5,fasting", "140,135,145"]),
                ("Date,Test,Value,Low,High", ["4,3,5,", "140,135,145,", "7,,,"]),        # a comma ends every row
                ("Date,Test,Value,Unit,Flag", ["2.4,1,", "3,1,H"])):                     # a ratio's unit, "1"
            body = head + "\n" + "".join(f"2025-03-{i + 1:02d},Probe,{r}\n" for i, r in enumerate(rows))
            got, said = self.values(body)
            left = ["l.csv: the column “Note” (column 4) wasn't read."] if head.endswith(",Note") else \
                ["l.csv: the column with no name (column 4) wasn't read."] if head.endswith(",") else []   # (owner OK 2026-12-24)
            self.assertEqual((len(got), said), (len(rows), left), (head, rows))   # (owner OK 2026-12-24)

    def test_where_it_cant_be_told_the_row_is_kept_and_said(self):
        for body, where in (
                ("Date,Test,Value\n2025-03-14,Natrium,140,12\n2025-03-15,Kalium,5,fasting\n", "line 2 ('140,12')"),   # a column without a name
                ("Date,Test,Value,Sample\n2025-03-14,Natrium,140,12,fasting\n2025-03-15,Kalium,5,13\n", "line 2 ('140,12')"),   # digits of its own
                ("Date,Test,Value,Flag\n2025-03-14,Kalium,4,1,\n2025-03-15,Kalium,5,2,\n", None),   # no flag, or a comma ending each row
                ("Date,Test,Value,Low,Unit,Note\n2025-03-14,Kalium,4,1,3,mmol/L\n2025-03-15,Kalium,5,3,mmol/L\n", "line 2 ('4,1')"),   # its last cells left out
                ("Date,Test,Value,Unit\n2025-03-14,INR,2,1\n2025-03-15,Kalium,5,mmol/L\n", "line 2 ('2,1')"),
                ("Date,Test,Value,Low,High\n2025-03-14,Kalium,4,3,5,\n2025-03-15,Kalium,5,3,5\n", "line 2 ('4,3')")):
            got, said = self.values(body)
            self.assertEqual(len(got), 2, body)
            left = [f"l.csv: the column {c} wasn't read." for h, c in (("Sample\n", "“Sample” (column 4)"), ("Note\n", "“Note” (column 6)")) if h in body]   # (owner OK 2026-12-24)
            self.assertEqual(said, left + [f"1 value may go on after the comma, but was read as a whole number: check it: l.csv {where}." if where else
                                    "2 values may go on after the comma, but were read as whole numbers: check them: "
                                    "l.csv line 2 ('4,1'), l.csv line 3 ('5,2')."])

    def test_a_second_table_in_another_order_isnt_read(self):
        """Its results were read from the wrong columns ("mmol/L" as the value)."""
        words = "l.csv: line {} names the columns again in another order, so it and the {} after it weren't read. Upload them as a file of their own."
        for head, moved, row in (("Date,Test,Value,Unit", "Date,Test,Unit,Value", "2025-03-16,Natrium,mmol/L,140"),
                                 ("Date,Test,Value,Unit", "Test,Date,Value,Unit", "Natrium,2025-03-16,140,mmol/L"),
                                 ("Datum,Analyse,Ergebnis,Einheit", "Analyse,Datum,Ergebnis,Einheit", "Natrium,2025-03-16,140,mmol/L"),
                                 ("Datum,Analyse,Ergebnis,Einheit", "Datum,Analyse,Einheit,Ergebnis", "2025-03-16,Natrium,mmol/L,140"),
                                 ("Datum,Analyse,Ergebnis,Einheit", "Test,Date,Unit,Value", "Natrium,2025-03-16,mmol/L,140")):   # names it knows
            first = "".join(f"2025-03-{i:02d},Kalium,4.{i},mmol/L\n" for i in range(1, 11))   # (past the rows looked through for names)
            body = f"{head}\n{first}\n{moved}\n{row}\n\n{head}\n"
            got, said = self.values(body, {**self.DATE_TEST_VALUE, "unit": 3} if head.startswith("Datum") else None)
            self.assertEqual([r[1] for r in got], [f"4.{i}" for i in range(1, 11)], (head, moved))
            self.assertEqual(said, [words.format(13, "2 rows")])
        for again in ("Date,Test,Value,Unit", "DATE,Test,Result,Units", "Date,Test,Value"):   # the same order: read on
            got, said = self.values(f"Date,Test,Value,Unit\n2025-03-14,Kalium,4.1,mmol/L\n2025-03-15,Kalium,4.2,mmol/L\n{again}\n2025-03-16,Natrium,140,mmol/L\n")
            self.assertEqual((len(got), said), (3, ["Skipped 1 row repeating the column names: l.csv line 4."]), again)

    def test_known_column_names_too(self):   # read without matching: rows above and the header again are said, a title isn't
        out = csv_labs.parse(self.write("My labs\nDatum,Analyse,Ergebnis\n2025-03-13,Kalium,4.0\nDate,Test,Value\n2025-03-14,Kalium,4.1\nDATE,Test,Value\n"))
        self.assertEqual(self.results(out), 1)
        self.assertEqual(out["warnings"], ["l.csv: 2 lines above the column names weren't read (lines 2, 3).",
                                           "Skipped 1 row repeating the column names: l.csv line 6."])

    def test_results_without_column_names_arent_matched(self):   # its first result would be taken for them
        files = self.write("2025-03-14;Ferritin;12;low\n;Ferritin;negativ;low\n2025-03-15;Kalium;4,1;\n")
        self.assertIsNone(csv_labs.sniff(files))
        why = csv_labs.refusal(files)
        self.assertEqual(why, "l.csv has no row of column names above its results, so it can't be read as a lab spreadsheet. " + csv_labs.NEEDS)

    def test_read_with_the_row_matched_or_not_at_all(self):
        files = self.write("Datum,Analyse,Ergebnis\n2025-03-14,Kalium,4.1\n")
        for line, headers in ((1, ["Datum", "Analyse", "Ergebnis"]), (0, ["Datum", "Analyse", "Wert"]), (99, ["Datum", "Analyse", "Ergebnis"])):
            with self.assertRaisesRegex(ValueError, "aren't the ones its columns were matched to"):
                csv_labs.parse(files, {"l.csv": self.DATE_TEST_VALUE}, {"l.csv": {"line": line, "headers": headers}})

    def test_a_remembered_layout_needs_the_same_header_row(self):
        from server import importers
        was = ["Datum", "Analyse", "Ergebnis #", "Ergebnis %"]
        kept = [{"id": 7, "headers": was, "columns": {0: "date", 1: "test", 2: "value"}, "created": 1}]

        def match(headers):
            return importers._match_csv_maps({"l.csv": {"lookup_headers": headers}}, kept)
        self.assertEqual(match(was)["l.csv"]["id"], 7)
        self.assertEqual(match(["Datum", "Analyse", "Ergebnis %", "Ergebnis #"]), {})   # (even_header leaves the signs out)
        self.assertEqual(match(was[:3]), {})
        long = ["Datum", "Analyse", "E" * csv_labs.MAX_HEADER]   # cut: what follows isn't known
        self.assertEqual(importers._match_csv_maps({"l.csv": {"lookup_headers": long}}, [{**kept[0], "headers": long}]), {})

    def test_rows_add_up_in_made_up_files(self):
        """A thousand files (one seed): titles, blank lines, sep=, any delimiter, words like "low" in the results, rows
        without a date, a test or a value, the header again, footers, notes over two lines, more than 16 KB."""
        rnd = random.Random(1383)
        words = ["", "", "low", "high", "normal", "abnormal", "min", "ok", "H"]
        for case in range(1000):
            d = rnd.choice(",;\t")
            head = rnd.choice([["Datum", "Analyse", "Ergebnis", "Urteil", "Notiz"], ["Drawn on", "Investigation", "Outcome", "Unit", "Notes"],
                               ["When", "What", "How much", "Low", "High"], ["Dato", "Prøve", "Svar", "", "Merknad"]])
            above = rnd.choice([[], [], ["Lab export"], ["Lab export" + d * 4, ""], ["", ""], [f"sep={d}"], [f"sep={d}", "Lab export"],
                                [d.join(["Name", "Robin (fictional)", "DOB", "1990-01-01", ""])]])
            rows, saved = [], 0
            for i in range(rnd.randint(1, 30)):
                kind = rnd.choice(["good"] * 6 + ["none", "date", "test", "value", "head", "foot"] if i else ["good"])
                day, note = f"{2000 + i}-03-14", rnd.choice(["", "", "x" * rnd.choice([5, 2900]), '"two\nlines"', "normal"])
                cells = {"good": [day, "Kalium", rnd.choice(["4", "negativ", "<5", "12 H"])], "none": ["", "", ""], "date": ["", "Ferritin", "7"],
                         "test": [day, "", "7"], "value": [day, "Ferritin", ""], "head": head[:3], "foot": ["Ende", "", ""]}[kind]
                extra = head[3:] if kind == "head" else ["", ""] if kind in ("none", "foot") else [rnd.choice(words), note]
                rows.append(d.join(cells + extra))
                saved += kind == "good"
            said = sum(bool(r.strip(d)) for r in rows) - saved + sum(bool(a.strip(d)) and not a.startswith("sep=") for a in above)
            body = "\n".join(above + [d.join(head)] + rows) + rnd.choice(["", "\n", "\n\n"])
            info, out = self.matched(body)
            self.assertEqual(info["headers"], head, (case, body[:300]))
            self.assertEqual((self.results(out), self.said(out)), (saved, said), (case, body[:300], out["warnings"]))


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
            {"columns": {"drawn.csv": "not a dict"}},                                   # non-dict columns
            {"columns": {"wrong.csv": {"0": "date", "1": "test", "2": "value"}}},       # wrong file
        ):
            rr = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread", json=bad, headers=H)
            self.assertEqual(rr.status_code, 400, f"{bad}: {rr.status_code} {rr.text}")
        nd = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread", json={"columns": {"drawn.csv": "not a dict"}}, headers=H)
        self.assertIn("must be an object", nd.text)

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

    def test_counts_only_clears_csv_map_used_and_csv_columns(self):
        sealed = crypto.enc(json.dumps({
            "counts": {"results": 1},
            "columns": {"a.csv": {"headers": ["A", "B", "C"], "sample": [], "guess": {}}},
            "csv_map_used": {"a.csv": {"id": 1, "headers": ["A", "B", "C"], "columns": {"0": "date"}, "created": 1}},
            "csv_columns": {"a.csv": {"headers": ["A", "B", "C"], "columns": {"0": "date"}}},
        }))
        out = json.loads(crypto.dec(jobs.counts_only(sealed)))
        self.assertEqual(out, {"counts": {"results": 1}})

    def test_leaving_guessed_column_not_used_is_respected(self):
        pid = self.fresh_profile("Skip Guess (fictional)")
        csv_text = "Drawn on,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n"
        jid = self.start(self.upload({"skip.csv": csv_text}, pid=pid), pid=pid)
        j = self.wait(jid, pid=pid)
        self.assertEqual(j["columns"]["skip.csv"]["guess"]["3"], {"field": "unit", "guessed": False})
        # Omit column 3 ("Unit") — user left it as "Not used"
        rr = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread",
                             json={"columns": {"skip.csv": {"0": "date", "1": "test", "2": "value"}}}, headers=H)
        self.assertEqual(rr.status_code, 202, rr.text)
        j = self.wait(jid, pid=pid)
        self.assertEqual(j["state"], "preview")
        self.assertEqual(j["samples"]["results"][0]["unit"], "")

    def test_partial_match_keeps_existing_map_owner_on_undo(self):
        pid = self.fresh_profile("Partial Match (fictional)")
        # Import 1 creates map M1 for Drawn on, Lab test, Number, Unit
        jid1 = self.start(self.upload({"a.csv": SAMPLE_CSV}, pid=pid), pid=pid)
        self.wait(jid1, pid=pid)
        self.robin.post(f"/api/profiles/{pid}/jobs/{jid1}/reread",
                        json={"columns": {"a.csv": {"0": "date", "1": "test", "2": "value", "3": "unit"}}}, headers=H)
        self.wait(jid1, pid=pid)
        self.robin.post(f"/api/profiles/{pid}/jobs/{jid1}/confirm", json={}, headers=H)
        saved1 = self.wait(jid1, pid=pid)
        iid1 = saved1["import_id"]
        db = dbm.connect()
        try:
            m1_id = csvmap.find(db, pid, ["Drawn on", "Lab test", "Number", "Unit"])["id"]
        finally:
            db.close()

        # Import 2 has a.csv (matches M1) + b.csv (new headers)
        b_csv = "Day taken,Marker name,Reading\n2025-04-03,Glucose (fictional),95\n"
        jid2 = self.start(self.upload({"a.csv": SAMPLE_CSV_2, "b.csv": b_csv}, pid=pid), pid=pid)
        j2 = self.wait(jid2, pid=pid)
        self.assertEqual(j2["state"], "preview")
        self.assertIn("a.csv", j2["columns"])
        self.assertIn("b.csv", j2["columns"])
        # Keep M1's columns unchanged for a.csv, map b.csv
        rr = self.robin.post(f"/api/profiles/{pid}/jobs/{jid2}/reread", json={"columns": {
            "a.csv": {"0": "date", "1": "test", "2": "value", "3": "unit"},
            "b.csv": {"0": "date", "1": "test", "2": "value"},
        }}, headers=H)
        self.assertEqual(rr.status_code, 202, rr.text)
        self.assertEqual(self.wait(jid2, pid=pid)["state"], "preview")
        self.robin.post(f"/api/profiles/{pid}/jobs/{jid2}/confirm", json={}, headers=H)
        saved2 = self.wait(jid2, pid=pid)
        iid2 = saved2["import_id"]

        db = dbm.connect()
        try:
            row = db.execute("SELECT id, import_id, used FROM csv_maps WHERE id=?", (m1_id,)).fetchone()
            self.assertEqual((row["id"], row["import_id"]), (m1_id, iid1), "M1 ownership stays with import 1")
            self.assertGreater(row["used"], 0, "M1 marked used by import 2")
        finally:
            db.close()

        # Undo import 2: forgets b.csv's map, keeps M1
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{iid2}/undo", headers=H).status_code, 200)
        db = dbm.connect()
        try:
            self.assertIsNotNone(csvmap.find(db, pid, ["Drawn on", "Lab test", "Number", "Unit"]))
            self.assertIsNone(csvmap.find(db, pid, ["Day taken", "Marker name", "Reading"]))
        finally:
            db.close()
        # Undo import 1: still keeps M1 because import 2 used it
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{iid1}/undo", headers=H).status_code, 200)
        db = dbm.connect()
        try:
            self.assertIsNotNone(csvmap.find(db, pid, ["Drawn on", "Lab test", "Number", "Unit"]))
        finally:
            db.close()

    COLS = {"0": "date", "1": "test", "2": "value"}

    def read_with(self, pid, files, columns):
        """Upload files, match their columns ({file: {index: field}}) and read them: the job, in review."""
        jid = self.start(self.upload(files, pid=pid), pid=pid)
        self.assertEqual(set(self.wait(jid, pid=pid)["columns"] or ()), set(columns))
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread", json={"columns": columns}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        return self.wait(jid, pid=pid)

    def save(self, pid, j):
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", json={}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        j = self.wait(j["id"], pid=pid)
        self.assertEqual(j["state"], "done", j)
        return j

    def test_every_result_is_saved_whatever_its_flag_says(self):   # #1383: "low" in a result made it the header row
        pid = self.fresh_profile("Flags (fictional)")
        body = ("Datum;Analyse;Ergebnis;Bewertung\n14.03.2025;Kalium;4,1;\n14.03.2025;Ferritin;12;low\n"
                "15.03.2025;Kalium;5,9;high\n16.03.2025;Kalium;4,4;\n")
        j = self.save(pid, self.read_with(pid, {"l.csv": body}, {"l.csv": self.COLS}))
        self.assertEqual((j["counts"]["results"], j["warnings"]), (4, []))

    def test_every_result_of_a_long_file_is_saved(self):   # #1383: the card's column names and the read's are one row
        pid = self.fresh_profile("Long rows (fictional)")
        rows = [f"2025-03-{i:02d},Kalium,4.{i},ok,{'n' * 2900}" for i in range(1, 8)] + ["2025-03-08,Kalium,6.1,high,x", "2025-03-09,Kalium,4.0,ok,x"]
        body = "Datum,Analyse,Ergebnis,Urteil,Notiz\n" + "\n".join(rows) + "\n"
        self.assertGreater(len(body), 16384)
        j = self.save(pid, self.read_with(pid, {"l.csv": body}, {"l.csv": self.COLS}))
        self.assertEqual((j["counts"]["results"], j["warnings"]), (9, []))

    def test_a_remembered_layout_reads_a_file_with_a_flag_and_only_its_own_header_row(self):
        pid = self.fresh_profile("Remembered (fictional)")
        self.save(pid, self.read_with(pid, {"a.csv": "Datum,Analyse,Ergebnis,Urteil\n2025-03-14,Kalium,4.1,ok\n"}, {"a.csv": self.COLS}))
        jid = self.start(self.upload({"b.csv": "Datum,Analyse,Ergebnis,Urteil\n2025-04-14,Kalium,4.1,ok\n2025-05-14,Kalium,6.1,high\n"
                                               "2025-06-14,Kalium,4.3,ok\n"}, pid=pid), pid=pid)
        j = self.wait(jid, pid=pid)
        self.assertIn("b.csv", j["csv_map_used"] or {})
        self.assertEqual(self.save(pid, j)["counts"]["results"], 3)
        # names that read alike but aren't the same ones: matched by hand, never read with the layout
        jid = self.start(self.upload({"c.csv": "Datum,Analyse,Ergebnis %,Urteil\n2025-07-14,Kalium,41,ok\n"}, pid=pid), pid=pid)
        j = self.wait(jid, pid=pid)
        self.assertIsNone(j["csv_map_used"])
        self.assertEqual(j["columns"]["c.csv"]["headers"][2], "Ergebnis %")

    def test_files_with_one_header_row_are_matched_once(self):   # #1383
        pid = self.fresh_profile("Many (fictional)")
        files = {f"{i:03}.csv": ("Lab export\n" if i % 2 else "") + f"Datum,Analyse,Ergebnis\n2025-03-14,Kalium {i},4.1\n" for i in range(30)}
        files["z.csv"] = "Tag,Test,Wert,Einheit\n2025-03-14,Natrium,140,mmol/L\n"
        jid = self.start(self.upload(files, pid=pid), pid=pid)
        cols = self.wait(jid, pid=pid)["columns"]
        self.assertEqual({rel: x["files"] for rel, x in cols.items()}, {"000.csv": 30, "z.csv": 1})
        self.assertEqual([row[1] for row in cols["000.csv"]["sample"]], [f"Kalium {i}" for i in range(5)])
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread", json={"columns": {
            "000.csv": self.COLS, "z.csv": {**self.COLS, "3": "unit"}}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        j = self.save(pid, self.wait(jid, pid=pid))
        self.assertEqual(j["counts"]["results"], 31)
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM csv_maps WHERE profile_id=?", (pid,)).fetchone()[0], 2)
        finally:
            db.close()
        # the next ones, one of each and all read with what was matched
        again = {rel: body.replace("2025-03-14", "2025-04-14") for rel, body in files.items()}
        j = self.wait(self.start(self.upload(again, pid=pid), pid=pid), pid=pid)
        self.assertEqual((set(j["csv_map_used"]), j["counts"]["results"]), ({"000.csv", "z.csv"}, 31))
        self.assertEqual(set(j["csv_map_used"]["z.csv"]), {"columns", "created"})

    def test_too_many_header_rows_at_once(self):   # #1383
        pid = self.fresh_profile("Layouts (fictional)")

        def files(n):
            return {f"{i:02}.csv": f"Datum,Analyse,Ergebnis {i}a\n2025-03-14,Kalium,4.1\n" for i in range(n)}
        j = self.wait(self.start(self.upload(files(csv_labs.MAX_LAYOUTS + 1), pid=pid), pid=pid), pid=pid)
        self.assertEqual((j["state"], j["importer"], j["message"]), ("failed", "csv", csv_labs.too_many(11) + " Nothing was saved."))
        j = self.wait(self.start(self.upload(files(csv_labs.MAX_LAYOUTS), pid=pid), pid=pid), pid=pid)
        self.assertEqual((j["state"], len(j["columns"])), ("preview", 10))

    def test_a_known_and_an_unknown_spreadsheet_together(self):   # #1383: the words say what can be done
        pid = self.fresh_profile("Mixed (fictional)")
        unknown = "Drawn on,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n"
        j = self.wait(self.start(self.upload({"a.csv": "Date,Test,Value\n2025-01-01,Glucose,92\n", "b.csv": unknown, "c.csv": "Name,Email\n"},
                                             pid=pid), pid=pid), pid=pid)
        self.assertEqual(j["counts"]["results"], 1)
        self.assertIn("or upload it on its own to choose its columns by hand. Columns found: Drawn on, Lab test, Number, Unit.", j["warnings"][0])
        self.assertTrue(j["warnings"][1].startswith("Not read: c.csv has no column for"))
        self.assertNotIn("on its own", j["warnings"][1])   # (too few columns to match)
        self.assertIn("b.csv", self.wait(self.start(self.upload({"b.csv": unknown}, pid=pid), pid=pid), pid=pid)["columns"])

    def test_matched_again_with_the_same_columns_the_layout_stays_its_imports(self):   # #1671
        head = ["Drawn on", "Lab test", "Number", "Unit"]
        cols = {**self.COLS, "3": "unit"}

        def again(pid, name, body, columns):
            """Upload read with the layout remembered, then matched again with these columns and saved: the import's id."""
            jid = self.start(self.upload({name: body}, pid=pid), pid=pid)
            self.assertIn(name, self.wait(jid, pid=pid)["csv_map_used"] or {})
            for sent in ({"match_again": True}, {"columns": {name: columns}}, {"match_again": True}, {"columns": {name: columns}}):   # twice over
                self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread", json=sent, headers=H).status_code, 202)
                j = self.wait(jid, pid=pid)
            return self.save(pid, j)["import_id"]

        def kept(pid):
            db = dbm.connect()
            try:
                return (csvmap.find(db, pid, head) or {}).get("columns")
            finally:
                db.close()

        pid = self.fresh_profile("Again (fictional)")
        self.save(pid, self.read_with(pid, {"a.csv": SAMPLE_CSV}, {"a.csv": cols}))
        iid = again(pid, "b.csv", SAMPLE_CSV_2, cols)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H).status_code, 200)
        self.assertEqual(kept(pid), {0: "date", 1: "test", 2: "value", 3: "unit"}, "import 1's, though import 2 is undone")
        iid = again(pid, "c.csv", SAMPLE_CSV_2, self.COLS)   # other columns: the layout is this import's now
        self.assertEqual(kept(pid), {0: "date", 1: "test", 2: "value"})
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H).status_code, 200)
        self.assertIsNone(kept(pid))
        restored = self.fresh_profile("Restored (fictional)")   # one an export brought (no import's) goes the same way
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                csvmap.remember(db, restored, None, head, cols, None)
        finally:
            db.close()
        iid = again(restored, "d.csv", SAMPLE_CSV_2, cols)
        self.assertEqual(self.robin.post(f"/api/profiles/{restored}/imports/{iid}/undo", headers=H).status_code, 200)
        self.assertIsNotNone(kept(restored))

    def test_what_isnt_read_is_on_the_review(self):
        pid = self.fresh_profile("Said (fictional)")
        j = self.read_with(pid, {"l.csv": "Lab export\nDatum,Analyse,Ergebnis\n2025-03-14,Kalium,4.1\nDatum,Analyse,Ergebnis\n,Kalium,4.2\nEnde\n"},
                           {"l.csv": self.COLS})
        self.assertEqual(j["counts"]["results"], 1)
        self.assertEqual(j["warnings"], ["l.csv: 1 line above the column names wasn't read (line 1).",
                                         "Skipped 1 row repeating the column names: l.csv line 4.",
                                         "Skipped 1 row with no date: l.csv line 5.", "Skipped 1 row with no test name: l.csv line 6."])

    def test_long_headers_81_to_200_chars_round_trip(self):
        pid = self.fresh_profile("Long Headers (fictional)")
        prefix = "Very long column name " * 4   # 88 chars (> 80)
        h_a, h_b = prefix + "alpha", prefix + "beta"
        csv_a = f"{h_a},Lab test,Number\n2025-03-14,Hemoglobin (fictional),14.2\n"
        csv_b = f"{h_b},Lab test,Number\n2025-03-15,Glucose (fictional),92\n"
        jid_a = self.start(self.upload({"a.csv": csv_a}, pid=pid), pid=pid)
        ja = self.wait(jid_a, pid=pid)
        self.assertNotIn("lookup_headers", ja["columns"]["a.csv"])
        self.assertEqual(len(ja["columns"]["a.csv"]["headers"][0]), 80)
        self.robin.post(f"/api/profiles/{pid}/jobs/{jid_a}/reread",
                        json={"columns": {"a.csv": {"0": "date", "1": "test", "2": "value"}}}, headers=H)
        self.wait(jid_a, pid=pid)
        self.robin.post(f"/api/profiles/{pid}/jobs/{jid_a}/confirm", json={}, headers=H)
        self.assertEqual(self.wait(jid_a, pid=pid)["state"], "done")

        # Same full >80-char header matches automatically
        jid_a2 = self.start(self.upload({"a2.csv": csv_a.replace("2025-03-14", "2025-04-01")}, pid=pid), pid=pid)
        self.assertIn("a2.csv", self.wait(jid_a2, pid=pid)["csv_map_used"])
        # Different suffix after char 80 does NOT collide
        jid_b = self.start(self.upload({"b.csv": csv_b}, pid=pid), pid=pid)
        jb = self.wait(jid_b, pid=pid)
        self.assertIn("b.csv", jb["columns"])
        self.assertIsNone(jb["csv_map_used"])

    def test_untrusted_child_validation(self):
        from unittest import mock
        files = {"a.csv": "/tmp/fake/a.csv"}
        # Non-ASCII digit in guess is dropped
        got = jobs._check_sniffed({"a.csv": {"headers": ["A", "B", "C"], "lookup_headers": ["A", "B", "C"], "files": {"a.csv": 0},
                                             "sample": [["1", "2", "3"]], "guess": {"٠": {"field": "date", "guessed": False},
                                                       "0": {"field": "date", "guessed": False}}}}, files)
        self.assertEqual(got["a.csv"]["guess"], {"0": {"field": "date", "guessed": False}})
        # (#1383) a header row's line it couldn't have, or none, is refused; so are files not in the upload, or twice
        row = {"headers": ["A", "B", "C"], "lookup_headers": ["A", "B", "C"], "files": {"a.csv": 3}, "sample": [["1", "2", "3"]], "guess": {}}
        self.assertEqual(jobs._check_sniffed({"a.csv": row}, files)["a.csv"]["files"], {"a.csv": 3})
        for line in (None, True, -1, "0", 1.0, csv_labs.HEAD_BYTES):
            self.assertIsNone(jobs._check_sniffed({"a.csv": {**row, "files": {"a.csv": line}}}, files), line)
        two = {**files, "b.csv": "/tmp/fake/b.csv", ".c.csv": "/tmp/fake/c", "d.pdf": "/tmp/fake/d"}
        for rows in (None, {}, [], {"b.csv": 0}, {"a.csv": 0, "x.csv": 0}, {"a.csv": 0, ".c.csv": 0}, {"a.csv": 0, "d.pdf": 0}):
            self.assertIsNone(jobs._check_sniffed({"a.csv": {**row, "files": rows}}, two), rows)
        both = {**row, "files": {"a.csv": 0, "b.csv": 0}}
        self.assertEqual(set(jobs._check_sniffed({"a.csv": both}, two)), {"a.csv"})
        self.assertIsNone(jobs._check_sniffed({"a.csv": both, "b.csv": both}, two))
        # Reject lone surrogate, bidi control, C0 control, non-kept dotfile, non-CSV extension
        for bad in ("A\ud800", "A\u202e"):
            self.assertIsNone(jobs._check_sniffed({"a.csv": {**row, "headers": [bad, "B", "C"]}}, files))
            self.assertIsNone(jobs._check_sniffed({"a.csv": {**row, "lookup_headers": [bad, "B", "C"]}}, files))
        self.assertIsNone(jobs._check_sniffed({"a.csv": {**row, "sample": [["x\x07", "2", "3"]]}}, files))
        for rel in (".hidden.csv", "a.pdf"):
            self.assertIsNone(jobs._check_sniffed({rel: {**row, "files": {rel: 0}}}, {rel: "/tmp/h"}))

        # Wrong mod returning columns is refused
        db = dbm.connect()
        try:
            with mock.patch("server.jobs.registry.in_child", return_value={
                "importer": "fhir", "problems": [], "columns": {"a.csv": {"headers": ["A", "B", "C"], "sample": [["1", "2", "3"]], "guess": {}}},
            }):
                with self.assertRaises(jobs.Failed):
                    jobs._read(db, 1, None, files, self.pid)
            # csv_map_used with bool/list id is rejected instead of matching id=1 or raising TypeError
            pid = self.fresh_profile("Bad Child ID (fictional)")
            with dbm.transaction(db):
                csvmap.remember(db, pid, {"id": self.uids["robin"], "username": "robin"}, ["A", "B", "C"], {"0": "date", "1": "test", "2": "value"}, None)
            for bad_id in (True, [], "1", 999999):
                with mock.patch("server.jobs.registry.in_child", return_value={
                    "importer": "csv", "tied": [], "problems": [], "cycle": False,
                    "data": {"events": [], "details": {}, "labs": [], "costs": []}, "warnings": [],
                    "csv_map_used": {"a.csv": {"id": bad_id}},
                }):
                    _, _, _, _, extra = jobs._read(db, 1, None, files, pid)
                    self.assertNotIn("csv_map_used", extra, repr(bad_id))
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
