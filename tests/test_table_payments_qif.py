#!/usr/bin/env python3
"""The table payments_qif (tools/pycompat_tables/payments_qif.py), which holds crates/records' QIF payments importer to
what the server does. It is checked against values written down here, so a short or wrong file fails even if its maker
is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_payments_qif.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "payments_qif.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class PaymentsQif(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        uploads = [json.loads(said) for name, _, said in rows if name == "qif"]
        self.assertGreater(len(uploads), 1700)
        read = [said for _, said in uploads if isinstance(said, dict) and "data" in said]
        self.assertGreater(len(read), 1650)
        self.assertGreater(len([s for s in read if "choice" in s]), 900)
        # the recorded Quicken export, read with Medical chosen: money out paid, a refund negative, a split's one part
        chosen = json.loads(read[10]["data"])["outOfPocket"]["payments"]
        amounts = [(p["payee"], p["amount"]) for p in chosen]
        self.assertIn(("LAKESIDE CLINIC (FICTIONAL)", 40.0), amounts)
        self.assertIn(("LAKESIDE CLINIC (FICTIONAL)", -15.0), amounts)
        self.assertIn(("HARBOR MARKET (FICTIONAL)", 12.5), amounts)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("payments_qif")
        self.assertTrue(committed() == pycompat_data.data("payments_qif"),
                        "payments_qif.tsv isn't what `python3 tools/pycompat_data.py payments_qif` writes")


if __name__ == "__main__":
    unittest.main()
