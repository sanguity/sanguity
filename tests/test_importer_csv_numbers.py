#!/usr/bin/env python3
"""Tests for how the generic CSV lab importer (server/importers/csv_labs.py) reads numbers with a comma or a point, on
fictional spreadsheets written on the fly.

  python3 -m pytest tests/test_importer_csv_numbers.py
"""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from server.importers import claims_csv, csv_labs   # noqa: E402
from server.importers.common import BOTH_UNSETTLED, POINTS_UNSETTLED, Check, number_text   # noqa: E402
import test_importer_csv   # noqa: E402
from test_importer_csv import series   # noqa: E402


class Numbers(test_importer_csv.Written):
    def test_a_point_groups_thousands_beside_decimal_commas(self):
        """"1.250" in a file that writes decimal commas was 1.25. It's 1250, as "1.250.000" is; "0.500" can't be a group,
        so it's unread and said (as "0,500" is where commas group thousands, #859). Values, ranges, Low and High alike."""
        out = csv_labs.parse(self.write("p.csv", "Date;Test;Value;Range;Low;High\n2025-01-01;Ferritin;1.250;30 - 400;;\n"
                                                 "2025-01-01;B12;1.100;200 - 1.000;;\n2025-01-01;Folate;1.100;;200;1.000\n"
                                                 "2025-01-01;Platelets;12.500;<1.000;;\n2025-01-01;Kalium;4,1;3,5 - 5,1;;\n"))
        for name, want in (("Ferritin", [1250, 30, 400, "H"]), ("B12", [1100, 200, 1000, "H"]), ("Folate", [1100, 200, 1000, "H"]),
                           ("Platelet Count", [12500, None, 1000, "H"])):
            self.assertEqual(series(out["data"], name)["pts"][0][1:5], want, name)
        self.assertEqual(out["warnings"], [])
        # "0.500" and "1234.500" can only be points: a file that has one writes them, and there "1.250" is 1.25
        out = csv_labs.parse(self.write("z.csv", 'Date,Test,Value,Range,High\n2025-01-01,Lipase,"4,1",,\n'
                                                 "2025-01-02,Lipase,5,<0.500,\n2025-01-03,Lipase,5,,1234.500\n2025-01-04,Lipase,5,<1.250,\n"))
        self.assertEqual([(p[1], p[3]) for p in series(out["data"], "Lipase")["pts"]], [(4.1, None), (5, 0.5), (5, 1234.5), (5, 1.25)])
        self.assertEqual(out["warnings"], [])
        self.assertEqual(number_text(".500", True), 0.5)   # no whole part before the point, so no group
        for dc, got in ((True, [1250, 12500, None, None, 4.5, 0.5, 1250]), (None, [1.25, 12.5, 0.5, 1234.5, 4.5, 0.5, 1250]),
                        (False, [1.25, 12.5, 0.5, 1234.5, 4.5, 0.5, 1250])):   # not known, or points: as before
            self.assertEqual([number_text(n, dc) for n in ("1.250", "12.500", "0.500", "1234.500", "4.50", ".5", "1.250E3")], got, dc)

    def test_claims_amounts_beside_decimal_commas(self):
        """Money's amounts read as they did, and keys go on holding each as it was read."""
        self.assertEqual([claims_csv._money(a, True) for a in ("1.250", "0.500", "1234.500", "12,50")], [1250, 0.5, 1234.5, 12.5])
        self.assertEqual([claims_csv._money(a, True, before=True) for a in ("1.250", "1.250,50", "1.250.000", "12,50")],
                         [1.25, 1250.5, 1250000, 12.5])

    def test_a_comma_file_with_decimal_commas_doesnt_settle_three_digits(self):
        """A quoted "250,000" or "5,125" beside "4,5" in a comma-delimited file was read as 250 and 5.125. The file can't
        settle it: kept as text and said. Only a "0,500" shows the file writes three decimals after a comma."""
        head = 'Date,Test,Value,Unit,Range,Low,High\n2025-01-01,Kalium,"4,5",,,,\n'
        rows = ('2025-01-02,Platelets,"250,000",,,,\n2025-01-03,Urate,"5,125",,,,\n2025-01-04,Probe,7,,"3,500 - 9,000",,\n'
                '2025-01-05,Probe,8,,,"1,500","9,000"\n2025-01-06,Probe,"0,05",,,,\n')
        out = csv_labs.parse(self.write("u.csv", head + rows))
        for name, text in (("Platelet Count", "250,000"), ("Urate", "5,125")):
            s = series(out["data"], name)
            self.assertEqual((s["pts"], [t[1] for t in s["txt"]]), ([], [text]), name)
        self.assertEqual([(p[1], p[2], p[3]) for p in series(out["data"], "Probe")["pts"]], [(7, None, None), (8, None, None), (0.05, None, None)])
        self.assertEqual(series(out["data"], "Kalium")["pts"][0][1], 4.5)
        ask = ('u.csv: the file\'s other numbers don\'t settle whether the comma in a number like "1,250" groups thousands or is a '
               "decimal comma, so they weren't read. A value like that is kept as text, not charted.")
        self.assertIn(ask, out["warnings"])
        self.assertIsInstance(out["warnings"][out["warnings"].index(ask)], Check)
        self.assertIn("2 values couldn't be read as a number, so they were kept as text, not charted: u.csv line 3 ('250,000'), "
                      "u.csv line 4 ('5,125').", out["warnings"])
        out = csv_labs.parse(self.write("u.csv", head + rows + '2025-01-07,Lipase,"<0,500",,,,\n'))   # three decimals shown
        self.assertEqual([series(out["data"], n)["pts"][0][1] for n in ("Platelet Count", "Urate")], [250, 5.125])
        out = csv_labs.parse(self.write("u.csv", 'Date,Test,Value\n2025-01-02,Platelets,"250,000"\n'))   # no decimal comma
        self.assertEqual(series(out["data"], "Platelet Count")["pts"][0][1], 250000)

    SPLIT = 'Skipped 1 row with a comma in the value and no quote marks around it ("4,1"): '

    def kept_of_split(self, head, row, other):
        """(the values saved of the split row's test, whether the row is said as split) of a two-row file."""
        out = csv_labs.parse(self.write("v.csv", f"{head}\n2025-03-14,Kalium,{row}\n2025-03-15,Natrium,{other}\n"))
        got = [p[5] for s in out["data"]["labs"] if s["name"] == "Kalium" for p in s["pts"]]
        return got, any(w.startswith(self.SPLIT) for w in out["warnings"])

    def test_a_split_value_in_a_file_that_writes_points_too(self):
        """"4,9" was saved as 4 where another row wrote 4.1: a row longer than the header, or moved by one, is split
        whatever the other values write."""
        for head, row, other in (("Date,Test,Value", "4,9", "4.1"), ("Date,Test,Value,Range", "4,9,3-5", "4.1,3-5"),
                                 ("Date,Test,Value,Flag", "4,9,H", "4.1,H")):   # longer; longer; moved
            self.assertEqual(self.kept_of_split(head, row, other), ([], True), (head, row))
        self.assertEqual(self.kept_of_split("Date,Test,Value,Flag,Note", "4,9,H", "4.1,H,"), ([], True))   # moved, not longer
        for head, row, other in (("Date,Test,Value", "4,12", "4.1,12"),   # a column without a name
                                 ("Date,Test,Value,Sample", "4,12,fasting", "4.1,13"),   # digits of its own
                                 ("Date,Test,Value,Sample", "4,12", "4.1,13")):
            self.assertEqual(self.kept_of_split(head, row, other)[0], ["4"], (head, row))
        out = csv_labs.parse(self.write("v.csv", "Date,Test,Value,Sample\n2025-03-14,Kalium,4,125,x\n2025-03-15,Natrium,4.1,13\n"))
        self.assertIn("1 value may go on after the comma, but was read as a whole number: check it: v.csv line 2 ('4,125').",
                      out["warnings"])   # three digits can be thousands, whatever the file's points

    def test_more_split_values_are_left_out(self):
        """A no-break space before the number, a flag in brackets after the digits, and a unit without "/" in a file of
        only the date, the test and the value: each was saved as 4."""
        for space in ("\u00a0", "\u202f", "\u2007", "\u3000"):
            for before in (space, "<" + space):
                self.assertEqual(self.kept_of_split("Date,Test,Value", before + "4,1", "140"), ([], True), repr(before))
        for after in ("1 (H)", "1 [H]", "1(L)", "1 (high)", "1 [ LL ] *", "1 mmol/L (H)"):
            self.assertEqual(self.kept_of_split("Date,Test,Value,Unit", f"4,{after},mmol/L", "140,mmol/L"), ([], True), after)
            self.assertEqual(self.kept_of_split("Date,Test,Value", f"4,{after}", "140"), ([], True), after)
        for after in ("1 g", "1g", "1 mg", "1 fL", "1 µg", "1 mm Hg", "1 g H", "1 g (H)"):
            self.assertEqual(self.kept_of_split("Date,Test,Value", f"4,{after}", "140"), ([], True), after)
        for head, row, other, value in (("Date,Test,Value", "5,2 h after a meal", "140", "5"), ("Date,Test,Value", "5,2 tablets", "140", "5"),
                                        ("Date,Test,Value,Sample", "5,1 g", "140,13", "5"),   # a column after the value
                                        ("Date,Test,Value,", "5,1 g", "140,13", "5")):
            self.assertEqual(self.kept_of_split(head, row, other)[0], [value], (head, row))
        out = csv_labs.parse(self.write("v.csv", "Date,Test,Value,Sample\n2025-03-14,Kalium,5,1 g,x\n"))
        self.assertFalse([w for w in out["warnings"] if "comma" in w], "a column after the value: its own, not a split")

    def rows(self, text, name="e.csv"):
        """({test: [value, low, high, flag] of each point}, {test: the text results}, warnings) of a file."""
        out = csv_labs.parse(self.write(name, text))
        labs = out["data"]["labs"]
        return ({s["name"]: [p[1:5] for p in s["pts"]] for s in labs},
                {s["name"]: [t[1] for t in s["txt"]] for s in labs if s["txt"]}, out["warnings"])

    def test_a_point_anywhere_in_a_comma_file_is_a_decimal_point(self):
        """Beside a quoted "4,5", limits and values written with points stay points, "1.250" among them: never 1250."""
        head = 'Date,Test,Value,Low,High\n2025-01-01,Kalium,"4,5",,\n'
        for row, want in (('"6,2",0.500,4.500', [6.2, 0.5, 4.5, "H"]), ('"6,2",1.000,4.500\n2025-01-03,TSH,1,3.5,5.1', [6.2, 1, 4.5, "H"])):
            pts, _, warnings = self.rows(head + f"2025-01-02,Kalium,{row}\n")
            self.assertEqual((pts["Kalium"][1], warnings), (want, []), row)
        pts, _, _ = self.rows('Date,Test,Value,Range\n2025-01-01,Kalium,"4,5",\n2025-01-02,Kalium,"1,9",0.7 - 1.250\n')
        self.assertEqual(pts["Kalium"][1], [1.9, 0.7, 1.25, "H"])
        pts, _, _ = self.rows('Date,Test,Value\n2025-01-01,Kalium,"4,5"\n2025-01-02,TSH,4.1 H\n2025-01-03,TSH,1.250 H\n')
        self.assertEqual([p[0] for p in pts["TSH"]], [4.1, 1.25])
        # both marks in the file: a comma before three digits is unread and said, even beside "0,500"
        pts, txt, warnings = self.rows('Date,Test,Value,Range\n2025-01-01,Kalium,"0,500",3.5 - 5.1\n2025-01-02,Urate,"5,125",\n')
        self.assertEqual((pts["Urate"], txt["Urate"], pts["Kalium"][0][0]), ([], ["5,125"], 0.5))
        self.assertTrue(any("comma in a number like" in w for w in warnings), warnings)
        pts, txt, _ = self.rows('Date,Test,Value\n2025-01-01,Kalium,"4,5"\n2025-01-02,TSH,4.1 H\n2025-01-03,Urate,"250,000"\n')
        self.assertEqual((pts["Urate"], txt["Urate"]), ([], ["250,000"]))

    def test_only_decimal_commas_group_thousands_where_those_cells_show_them(self):
        pts, txt, warnings = self.rows('Date,Test,Value,Range\n2025-01-01,Kalium,"4,5",\n2025-01-02,Ferritin,1.250,30 - 400\n'
                                       '2025-01-03,Platelets,"250,000",\n')
        self.assertEqual((pts["Ferritin"], txt["Platelet Count"]), ([[1250, 30, 400, "H"]], ["250,000"]))
        self.assertTrue(any("'250,000'" in w for w in warnings), warnings)
        # the limits show commas, the values don't: the values are unread and said
        pts, txt, warnings = self.rows("Date;Test;Value;Low;High\n2025-01-01;TSH;1.479;0,400;4,500\n2025-01-02;TSH;2.113;0,400;4,500\n")
        self.assertEqual((pts["TSH"], txt["TSH"]), ([], ["1.479", "2.113"]))
        self.assertIn("2 values couldn't be read as a number, so they were kept as text, not charted: e.csv line 2 ('1.479'), e.csv line 3 ('2.113').", warnings)
        # the values show commas, the limits don't: the limit is unread and said
        for text in ("Date;Test;Value;Range\n2025-01-01;Kalium;4,5;\n2025-01-01;Urate;7;<1.250\n",
                     'Date,Test,Value,High\n2025-01-01,Kalium,"4,5",\n2025-01-01,Urate,7,1.250\n'):
            pts, _, warnings = self.rows(text)
            self.assertEqual(pts["Urate"], [[7, None, None, ""]], text)
            self.assertTrue(any("1.250" in w and "range" in w for w in warnings), warnings)
        pts, _, _ = self.rows('Date,Test,Value,Range\n2025-01-01,Kalium,"4,5",\n2025-01-02,Urate,7,"0,5 - 1.250"\n')
        self.assertEqual(pts["Urate"], [[7, 0.5, 1250, ""]])
        # a unit or a flag after a number doesn't hide its mark
        pts, _, _ = self.rows('Date,Test,Value\n2025-01-01,Kalium,"4,5 H"\n2025-01-02,Ferritin,1.250\n')
        self.assertEqual(pts["Ferritin"][0][0], 1250)
        # values without a decimal comma: a comma file's commas group thousands, whatever its limits show
        pts, _, _ = self.rows('Date,Test,Value,Low\n2025-01-01,Platelets,"250,000","0,5"\n2025-01-02,TSH,1.250,\n')
        self.assertEqual((pts["Platelet Count"][0][0], pts["TSH"][0][0]), (250000, 1.25))

    def test_a_column_after_the_value_isnt_a_split_of_it(self):
        """Ordinary rows of a file with a column after the value were left out as split."""
        head = "Date,Test,Value,Previous,Status\n"
        for rows in (("Kalium,4.1,3.9,ok", "ALT,25,31,n/a", "AST,22,n/a,ok"), ("Kalium,4.1,3.9,ok", "ALT,25,31,-", "AST,22,-,ok"),
                     ("Kalium,4.1,3.9,done", "ALT,25,31,pending", "AST,22,pending,done")):
            pts, _, warnings = self.rows(head + "".join(f"2025-01-01,{r}\n" for r in rows))
            self.assertEqual([p[0] for s in ("Kalium", "ALT", "AST") for p in pts.get(s, [])], [4.1, 25, 22], rows)
            self.assertFalse([w for w in warnings if "comma" in w], rows)
        for nothing in ("-", "n/a", "N/A", "n.a.", "NA", "--", "---", "\u2013", "\u2014", "none", "no", "nil", "null", ".", "?", "*"):
            pts, _, _ = self.rows(head + f"2025-01-01,ALT,25,31,{nothing}\n2025-01-01,AST,22,{nothing},ok\n")
            self.assertEqual(pts["ALT"][0][0], 25, nothing)
        pts, _, warnings = self.rows(head + "2025-01-01,Kalium,4.1,3.9,ok\n2025-01-01,TSH,4,9,3.9,ok\n")   # longer: split
        self.assertNotIn("TSH", pts)
        pts, _, _ = self.rows(head + "2025-01-01,Kalium,4.1,7,ok\n2025-01-01,AST,22,-,ok\n2025-01-01,TSH,4,9,-,ok\n")   # longer
        self.assertNotIn("TSH", pts)
        # a row one column short, in a file that writes no points: a placeholder settles nothing, so it's asked about
        _, _, warnings = self.rows("Date,Test,Value,Flag,Note\n2025-01-01,TSH,4,9,-\n2025-01-02,ALT,25,-,x\n")
        self.assertTrue(any("may go on after the comma" in w for w in warnings), warnings)

    def test_which_rows_a_column_after_the_value_keeps(self):
        head = "Date,Test,Value,Previous,Status\n"
        # the column's numbers have thousands apart by a no-break space; a file that writes no points but has numbers there
        for rows in (("Kalium,4.1,1\u00a0234,done", "ALT,25,31,pending", "AST,22,pending,done"),
                     ('Kalium,"4,5",31,ok', "ALT,25,31,n/a", "AST,22,n/a,ok")):
            pts, _, warnings = self.rows(head + "".join(f"2025-01-01,{r}\n" for r in rows))
            self.assertEqual(pts["ALT"][0][0], 25, rows)
            self.assertFalse([w for w in warnings if "comma" in w], rows)
        # in a file that writes no points a word moved by one still shows a split, whatever numbers the column has
        pts, _, _ = self.rows(head + '2025-01-01,Kalium,"4,5",31,done\n2025-01-01,ALT,25,31,pending\n2025-01-01,AST,22,pending,done\n')
        self.assertNotIn("ALT", pts)
        # the low column's numbers are no reason to keep a row whose high moved
        pts, _, _ = self.rows("Date,Test,Value,Low,High\n2025-01-01,Kalium,4.1,3.5,5.1\n2025-01-01,TSH,4,9,3.5\n")
        self.assertNotIn("TSH", pts)
        # a no-break space in the column after the value reads as an ordinary one
        pts, _, _ = self.rows("Date,Test,Value,Flag,Note\n2025-01-01,ALT,25,see\u00a0note,x\n2025-01-01,TSH,4,9,see\u00a0note\n")
        self.assertNotIn("TSH", pts)
        for space in (" ", "\u00a0"):
            pts, _, warnings = self.rows(f"Date,Test,Value,Sample\n2025-01-01,TSH,4,9,x\n2025-01-01,ALT,25,13{space}mmol/L\n")
            self.assertEqual(pts["TSH"][0][0], 4, repr(space))
            self.assertTrue(any("may go on" in w for w in warnings), repr(space))

    def test_each_kind_of_cell_reads_by_its_own_mark(self):
        for decimal_comma in (POINTS_UNSETTLED, BOTH_UNSETTLED):
            self.assertEqual(number_text("1.250.000", decimal_comma), 1250000)   # two points can only group
        # "0,500" settles the commas of the limits too
        pts, _, _ = self.rows('Date,Test,Value,High\n2025-01-01,Kalium,"0,500",\n2025-01-02,Urate,7,"1,250"\n')
        self.assertEqual(pts["Urate"][0][2], 1.25)
        pts, _, warnings = self.rows('Date,Test,Value,High\n2025-01-01,Kalium,"4,5",\n2025-01-02,Urate,7,"1,500"\n')
        self.assertEqual(pts["Urate"][0][2], None)
        self.assertTrue(any("comma in a number like" in w for w in warnings), warnings)
        pts, _, _ = self.rows("Date;Test;Value;Low\n2025-01-01;Kalium;4,5;\n2025-01-01;Urate;7;1.250\n")
        self.assertEqual(pts["Urate"][0][1], None)
        out = csv_labs.parse(self.write("g.csv", "Date;Test;Value;Range\n2025-01-01;Urate;7;<1.250\n2025-01-01;TSH;1;0,5 - 4,0\n"))
        point = series(out["data"], "Urate")["pts"][0]
        self.assertEqual((point[3], point[7]), (1250, "<"))

    def test_hours_after_a_load_arent_the_rest_of_a_value(self):
        for unit in ("h", "hr", "hrs", "hours", "min", "minutes"):
            pts, _, _ = self.rows(f"Date,Test,Value\n2025-01-01,Glucose,95,0 {unit}\n2025-01-01,Glucose,180,1 {unit}\n"
                                  f"2025-01-01,Glucose,140,2 {unit}\n")
            self.assertEqual(sorted(p[0] for p in next(iter(pts.values()))), [95, 140, 180], unit)
        self.assertEqual(self.kept_of_split("Date,Test,Value", "12,5 s", "140"), ([], True))

    def test_split_numbers_with_thousands_or_a_no_break_space(self):
        for value in ("1\u00a0234,5", "1\u202f234,5", "1'234,5", "<12\u00a0345\u00a0678,5", "4,1\u00a0mmol/L", "4,1\u202fg",
                      "4,1 mm\u00a0Hg", "4,1\u00a0H", "4,1" + " " * 60 + "g"):
            self.assertEqual(self.kept_of_split("Date,Test,Value", value, "140"), ([], True), repr(value))

    def test_digits_that_stay_silent(self):
        for head, row, other in (("Date,Test,Value", "4,12", "4.1,12"),   # longer, a column without a name
                                 ("Date,Test,Value,Note,Low", "4,9,see", "4.1,x,3.5")):   # neither longer nor moved
            pts, _, warnings = self.rows(f"{head}\n2025-03-14,Kalium,{row}\n2025-03-15,Natrium,{other}\n")
            self.assertEqual(pts["Kalium"][0][0], 4, row)
            self.assertFalse([w for w in warnings if "comma" in w], row)


    def test_a_printed_range_beside_contradicting_limits_is_read_by_the_limits_own_mark(self):
        """Where low is above high the printed range is used as it was read, by what the limits show: unread where they
        don't settle it, never by the values' decimal comma ("1.000 - 4.500" was 1000 to 4500 there)."""
        for value, low, high, printed, want in (("4,1", "5", "3", "1.000 - 4.500", [4.1, None, None, ""]),
                                                ("4,1", "5", "3", "<1.250", [4.1, None, None, ""]),
                                                ("4", "5,5", "3,1", "1.000 - 4.500", [4, 1000, 4500, "L"])):
            out = csv_labs.parse(self.write("c.csv", f"Date;Test;Value;Low;High;Range\n2026-01-05;Kalium;{value};{low};{high};{printed}\n"))
            self.assertEqual(out["data"]["labs"][0]["pts"][0][1:5], want, printed)
            said = " ".join(out["warnings"])
            self.assertEqual("the printed range was used for the flag" in said, want[1] is not None, said)
            self.assertIn(f"{low} - {high}", said)


if __name__ == "__main__":
    unittest.main()
