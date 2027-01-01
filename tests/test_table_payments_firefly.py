#!/usr/bin/env python3
"""The table payments_firefly (tools/pycompat_tables/payments_firefly.py), which holds crates/records' Firefly III
payments importer to what the server does. It is checked against values written down here, so a short or wrong file
fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_payments_firefly.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "payments_firefly.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class PaymentsFirefly(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        uploads = [json.loads(said) for name, _, said in rows if name == "ff"]
        self.assertGreater(len(uploads), 700)
        read = [said for _, said in uploads if isinstance(said, dict) and "data" in said]
        self.assertGreater(len(read), 650)
        # the recorded 6.2 export with the three care categories chosen
        paid = [[(p["payee"], p["amount"]) for p in json.loads(said["data"])["outOfPocket"]["payments"]] for said in read]
        self.assertIn([("Lakeside Clinic (fictional)", 40.0), ("Corner Pharmacy (fictional)", 12.5),
                       ("Lakeside Clinic (fictional)", -15.0), ("Northfield Dental (fictional)", 95.0),
                       ("Corner Pharmacy (fictional)", 9.99)], paid)
        kinds = [json.loads(said) for name, _, said in rows if name == "kinds"]
        self.assertEqual([k["label"] for k in kinds], ["Firefly III"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("payments_firefly")
        self.assertTrue(committed() == pycompat_data.data("payments_firefly"),
                        "payments_firefly.tsv isn't what `python3 tools/pycompat_data.py payments_firefly` writes")


if __name__ == "__main__":
    unittest.main()
