#!/usr/bin/env python3
"""A lab, claims or payments spreadsheet whose numeric dates nothing settles: what the review asks, how each answer
reads them, and what reads them with nobody to ask (#2032). Fictional data only.

  python3 tests/test_importer_dates.py
"""
import os, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from server.importers import claims_csv, csv_labs, payments_csv   # noqa: E402

MF, DF = "month first", "day first"
# each kind: its header, a row of a date, and the days a parse saved
KINDS = {
    "labs": (csv_labs.parse, "Date,Test,Result,Units\n", "{d},Ferritin,{n},ng/mL\n",
             lambda out: sorted(p[0][:10] for s in out["data"]["labs"] for p in s["pts"])),
    "claims": (claims_csv.parse, "Date of service,Provider,Billed,Plan paid,You owe\n", "{d},Harbor Lab (fictional),{n},1.00,1.00\n",
               lambda out: sorted(e["t"][:10] for e in out["data"]["events"])),
    "payments": (payments_csv.parse, "Date,Paid to,Amount\n", "{d},Lakeside Clinic (fictional),{n}\n",
                 lambda out: sorted(p["d"] for p in out["data"]["outOfPocket"]["payments"])),
}


class Dates(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def files(self, kind, **named):
        """{rel: path} of spreadsheets of a kind, each name's dates one row apiece."""
        _, head, row, _ = KINDS[kind]
        out = {}
        for name, dates in named.items():
            out[f"{name}.csv"] = path = os.path.join(self.dir, f"{name}.csv")
            with open(path, "w", encoding="utf-8") as f:
                f.write(head + "".join(row.format(d=d, n=40 + i) for i, d in enumerate(dates)))
        return out

    def read(self, kind, written, sep="/", **kw):
        out = KINDS[kind][0](self.files(kind, a=written), **kw)
        notes = [w for w in out["warnings"] if "could be read either way" in str(w)]
        return KINDS[kind][3](out), notes, (out.get("dates") or {}).get("a.csv", {}).get(sep)

    def test_slashes_are_asked_and_read_as_today_with_nobody_to_ask(self):
        for kind in KINDS:
            with self.subTest(kind):
                days, notes, q = self.read(kind, ["3/11/2026", "04/05/2026"])
                self.assertEqual((days, len(notes)), (["2026-03-11", "2026-04-05"], 1))
                self.assertIn("month/day", notes[0])
                self.assertEqual(q, {"sample": "3/11/2026", "items": ["11 March 2026, month first", "3 November 2026, day first"],
                                     "n": 2, "as": MF, "chosen": False})

    def test_dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots(self):
        for kind in KINDS:
            with self.subTest(kind):
                for sep, prefer, way in (("-", None, DF), ("-", MF, MF), ("-", DF, DF), ("/", DF, DF), ("/", MF, MF),
                                         (".", None, DF), (".", MF, DF), (".", DF, DF)):
                    days, notes, q = self.read(kind, [f"03{sep}11{sep}2026"], sep, prefer=prefer)
                    self.assertEqual((days, q["as"], q["sample"], q["chosen"], len(notes)),
                                     (["2026-03-11" if way == MF else "2026-11-03"], way, f"03{sep}11{sep}2026", False, 1),
                                     (sep, prefer))
                    self.assertIn("month/day" if way == MF else "day/month", notes[0])

    def test_a_choice_reads_them_that_way_and_the_note_goes(self):
        for kind in KINDS:
            with self.subTest(kind):
                for sep in "/-.":
                    for answer, day in ((MF, "2026-03-11"), (DF, "2026-11-03")):
                        days, notes, q = self.read(kind, [f"3{sep}11{sep}2026"], sep, dates={"a.csv": {sep: answer}}, prefer=MF)
                        self.assertEqual((days, notes, q["as"], q["chosen"]), ([day], [], answer, True), (sep, answer))
                days, notes, q = self.read(kind, ["3/11/2026"], dates={"a.csv": {"/": "sideways", "-": DF}, "b.csv": {"/": DF}})
                self.assertEqual((days, len(notes), q["chosen"]), (["2026-03-11"], 1, False))

    def test_each_unsettled_separator_is_asked_and_answered_on_its_own(self):
        mixed = ["3/11/2026", "04-05-2026", "06.07.2026", "7-8-2026", "2026-01-02"]
        for kind in KINDS:
            with self.subTest(kind):
                out = KINDS[kind][0](self.files(kind, a=mixed))   # nobody to ask: "/" month first, the others day first
                self.assertEqual(KINDS[kind][3](out), ["2026-01-02", "2026-03-11", "2026-05-04", "2026-07-06", "2026-08-07"])
                self.assertEqual({s: (q["sample"], q["n"], q["as"], q["chosen"]) for s, q in out["dates"]["a.csv"].items()},
                                 {"/": ("3/11/2026", 1, MF, False), "-": ("04-05-2026", 2, DF, False),
                                  ".": ("06.07.2026", 1, DF, False)})
                self.assertEqual(len([w for w in out["warnings"] if "either way" in str(w)]), 3)
                out = KINDS[kind][0](self.files(kind, a=mixed), dates={"a.csv": {"-": MF}})
                self.assertEqual(KINDS[kind][3](out), ["2026-01-02", "2026-03-11", "2026-04-05", "2026-07-06", "2026-07-08"])
                self.assertEqual({s: (q["as"], q["chosen"]) for s, q in out["dates"]["a.csv"].items()},
                                 {"/": (MF, False), "-": (MF, True), ".": (DF, False)})
                notes = [str(w) for w in out["warnings"] if "either way" in str(w)]
                self.assertEqual(len(notes), 2)
                self.assertNotIn("03-04-2025", " ".join(notes))

    def test_nothing_is_asked_where_the_file_settles_it(self):
        for kind in KINDS:
            with self.subTest(kind):
                for dates in (["3/11/2026", "3/14/2026"], ["3/11/2026", "14/3/2026"], ["2026-03-11"], ["3/3/2026"]):
                    out = KINDS[kind][0](self.files(kind, a=dates), dates={"a.csv": {"/": DF}}, prefer=DF)
                    self.assertNotIn("dates", out, dates)

    def test_each_file_of_an_upload_is_asked_and_answered_on_its_own(self):
        for kind in KINDS:
            with self.subTest(kind):
                files = self.files(kind, a=["3/11/2026"], b=["5/6/2026"])
                out = KINDS[kind][0](files, dates={"b.csv": {"/": DF}})
                self.assertEqual(KINDS[kind][3](out), ["2026-03-11", "2026-06-05"])
                self.assertEqual({k: (v["/"]["as"], v["/"]["chosen"]) for k, v in out["dates"].items()},
                                 {"a.csv": (MF, False), "b.csv": (DF, True)})

    def test_a_date_with_a_zero_in_it_is_no_example(self):
        for kind in KINDS:
            with self.subTest(kind):
                self.assertEqual(self.read(kind, ["0/5/2026", "3/11/2026"])[2]["sample"], "3/11/2026")
                out = KINDS[kind][0](self.files(kind, a=["0/5/2026", "2026-03-11"]))
                self.assertNotIn("dates", out)

    def test_a_claim_s_end_date_counts_and_its_row_once(self):
        path = os.path.join(self.dir, "c.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("Date of service,End date,Provider,Billed,Plan paid,You owe\n"
                    "2026-01-02,3/4/2026,Harbor Lab (fictional),10.00,1.00,1.00\n"
                    "5/6/2026,7/8/2026,Harbor Lab (fictional),11.00,1.00,1.00\n")
        q = claims_csv.parse({"c.csv": path})["dates"]["c.csv"]["/"]
        self.assertEqual((q["sample"], q["n"]), ("3/4/2026", 2))


if __name__ == "__main__":
    unittest.main()
