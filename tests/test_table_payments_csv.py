#!/usr/bin/env python3
"""The table payments_csv (tools/pycompat_tables/payments_csv.py), which holds crates/records' payments spreadsheet
importer and the rules the payments importers share to what the server does. It is checked against values written down
here, so a short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte what the tool
writes.

  python3 tests/test_table_payments_csv.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "payments_csv.tsv")

MASKED = [   # (a text, as a payee or memo keeps it, as an account's name keeps it)
    ("ref 000099990921", "ref \u20260921", "ref \u20260921"),
    ("ACH 1 2 3 4 5 X", "ACH 1 2 3 4 5 X", "ACH \u20262345 X"),
    ("4111 - 1111 - 1111 - 1111", "\u20261111", "\u20261111"),
    ("no digits here", "no digits here", "no digits here"),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class PaymentsCsv(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        found = {(name, args): json.loads(said) for name, args, said in rows}
        uploads = [json.loads(said) for name, _, said in rows if name == "csv"]
        self.assertGreater(len(uploads), 1300)
        read = [said for _, _, said in uploads if isinstance(said, dict) and "data" in said]
        self.assertGreater(len(read), 1000)
        self.assertGreater(len([s for s in read if "signs" in s]), 300)
        first = json.loads(read[0]["data"])["outOfPocket"]["payments"][0]
        self.assertEqual((first["payee"], first["amount"]), ("Lakeside Clinic (fictional)", 40.0))
        for text, payee, account in MASKED:
            args = json.dumps([text])
            self.assertEqual(found[("masked", args)], [payee, account], text)
        self.assertGreater(len([1 for name, _ in found if name == "masked"]), 1300)
        self.assertEqual(found[("field", json.dumps(["$ Amount"]))], "amount")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("payments_csv")
        self.assertTrue(committed() == pycompat_data.data("payments_csv"),
                        "payments_csv.tsv isn't what `python3 tools/pycompat_data.py payments_csv` writes")


if __name__ == "__main__":
    unittest.main()
