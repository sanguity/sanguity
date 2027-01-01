#!/usr/bin/env python3
"""Tests for the limits the generic CSV lab importer (server/importers/csv_labs.py) takes from columns: critical ones, and
ones the wrong way round. On fictional spreadsheets written on the fly.

  python3 -m pytest tests/test_importer_csv_limits.py
"""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from server.importers import csv_labs   # noqa: E402
import test_importer_csv   # noqa: E402


class Limits(test_importer_csv.Written):
    def test_critical_limits_are_not_the_reference_range(self):
        for note in ("(critical)", "[CRIT]", "(Panic value)", "[alert]", "(mmol/L critical)"):
            with self.subTest(note):
                out = csv_labs.parse(self.write("c.csv", f"Date,Test,Value,Low {note},High {note},Reference range\n"
                                                         "2026-01-05,Potassium,5.8,2.5,6.5,3.5 - 5.1\n"))
                self.assertEqual(out["data"]["labs"][0]["pts"][0][2:5], [3.5, 5.1, "H"])
                self.assertIn(f"c.csv: the columns “Low {note}” (column 4), “High {note}” (column 5) weren't read.", out["warnings"])
        out = csv_labs.parse(self.write("r.csv", "Date,Test,Value,Reference range (critical)\n2026-01-05,Potassium,5.8,2.5 - 6.5\n"))
        self.assertEqual(out["data"]["labs"][0]["pts"][0][2:5], [None, None, ""])
        self.assertEqual(out["data"]["details"][1]["rows"][0][3], "")
        self.assertIn("r.csv: the column “Reference range (critical)” (column 4) wasn't read.", out["warnings"])

    def test_the_low_column_is_read_wherever_the_critical_one_stands(self):
        for head, row in (("Low (critical),High (critical),Low,High", "2.5,6.5,3.5,5.1"),
                          ("Low,High,Low (critical),High (critical)", "3.5,5.1,2.5,6.5")):
            with self.subTest(head):
                out = csv_labs.parse(self.write("c.csv", f"Date,Test,Value,{head}\n2026-01-05,Potassium,5.8,{row}\n"))
                self.assertEqual(out["data"]["labs"][0]["pts"][0][2:5], [3.5, 5.1, "H"])

    def test_other_notes_in_a_limits_header_are_read(self):
        out = csv_labs.parse(self.write("c.csv", "Date,Test,Value (numeric),Low (mmol/L),High [alertness scale]\n"
                                                 "2026-01-05,Potassium,5.8,3.5,5.1\n"))
        self.assertEqual(out["data"]["labs"][0]["pts"][0][2:5], [3.5, 5.1, "H"])

    def test_a_flag_column_noted_critical_is_still_the_flag(self):
        out = csv_labs.parse(self.write("c.csv", "Date,Test,Value,Flag (critical)\n2026-01-05,Potassium,5.8,HH\n"))
        self.assertEqual(out["data"]["labs"][0]["pts"][0][4], "HH")
        self.assertEqual(out["warnings"], [])

    def test_a_critical_column_matched_by_hand_stays(self):
        files = self.write("c.csv", "Date,Test,Value,Low (critical),High (critical)\n2026-01-05,Potassium,5.8,2.5,5.5\n")
        for mapping in ({"low": "Low (critical)", "high": "High (critical)"}, {"c.csv": {"date": 0, "test": 1, "value": 2, "low": 3, "high": 4}}):
            out = csv_labs.parse(files, mapping=mapping)
            self.assertEqual(out["data"]["labs"][0]["pts"][0][2:5], [2.5, 5.5, "H"])

    def test_the_mapper_never_guesses_a_critical_column(self):
        head = "When taken,Analyte,Result,Low (critical),High [crit],Reference range high (crit),Normal range (panic)"
        got = csv_labs.sniff(self.write("c.csv", f"{head}\n2026-01-05,Potassium,5.8,2.5,6.5,6.5,2.5 - 6.5\n"))["c.csv"]["guess"]
        self.assertEqual([got[k]["field"] for k in sorted(got)], ["test", "value"])

    def test_limits_the_wrong_way_round_are_not_used(self):
        for head, row, want, said in (
                ("Low,High", "5.1,3.5", [None, None, "", ""], "5.1 - 3.5"),
                ("Low,High,Reference range", "5.1,3.5,3.5 - 5.1", [3.5, 5.1, "", "3.5 - 5.1"], "5.1 - 3.5"),
                ("Low,High,Reference range", "5.1,3.5,see note 2", [None, None, "", "see note 2"], "5.1 - 3.5"),
                ("Low,Reference range", "5.1,<4.5", [None, 4.5, "", "<4.5"], "5.1"),
                ("High,Reference range", "3.0,>=3.5", [3.5, None, "", ">=3.5"], "3.0")):
            with self.subTest(head=head, row=row):
                out = csv_labs.parse(self.write("c.csv", f"Date,Test,Value,{head}\n2026-01-05,Potassium,4.0,{row}\n"))
                pt = out["data"]["labs"][0]["pts"][0]
                self.assertEqual(pt[2:5] + [out["data"]["details"][1]["rows"][0][3]], want)
                why = ("In 1 row the low and high limits contradict each other, so the printed range was used for the flag"
                       if want[:2] != [None, None] else "1 range couldn't be read, so it isn't used for the flag")
                self.assertEqual(out["warnings"], [f"{why}: c.csv line 2 ('{said}')."])

    def test_equal_limits_are_used(self):
        out = csv_labs.parse(self.write("c.csv", "Date,Test,Value,Low,High\n2026-01-05,Potassium,4.0,4.0,4.0\n"))
        self.assertEqual(out["data"]["labs"][0]["pts"][0][2:5], [4, 4, ""])
        self.assertEqual(out["warnings"], [])

    def test_a_typed_rows_limits_are_as_they_were_typed(self):
        row = {"date": "2026-01-05", "test": "Potassium", "value": "4.0", "low": "5.1", "high": "3.5"}
        r, _ = csv_labs.read_row(lambda f: row.get(f, ""))
        self.assertEqual((r["lo"], r["hi"], r["range"], r["unread"]), (5.1, 3.5, "5.1 - 3.5", []))


if __name__ == "__main__":
    unittest.main()
