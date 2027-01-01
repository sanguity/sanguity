#!/usr/bin/env python3
"""The table payments_ofx (tools/pycompat_tables/payments_ofx.py), which holds crates/records' OFX and QFX importer to
what the server does. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_payments_ofx.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "payments_ofx.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class PaymentsOfx(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        uploads = [json.loads(said)[1] for name, _, said in rows if name == "ofx"]
        self.assertGreater(len(uploads), 500)
        paid = [json.loads(said["data"])["outOfPocket"]["payments"] for said in uploads if "data" in said]
        self.assertGreater(len([p for p in paid if p]), 200)
        # the first recorded export with words chosen: a check to a dentist, money out
        first = next(p for p in paid[1] if p["payee"].startswith("NORTHFIELD DENTAL"))
        self.assertEqual((first["amount"], first["account"], first["memo"]), (95.0, "Checking …4471", "Check 1042"))
        self.assertGreater(len([1 for name, _, _ in rows if name == "read"]), 140)
        self.assertGreater(len([1 for name, _, _ in rows if name == "kind"]), 100)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("payments_ofx")
        self.assertTrue(committed() == pycompat_data.data("payments_ofx"),
                        "payments_ofx.tsv isn't what `python3 tools/pycompat_data.py payments_ofx` writes")


if __name__ == "__main__":
    unittest.main()
