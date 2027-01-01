#!/usr/bin/env python3
"""The table claims_csv (tools/pycompat_tables/claims_csv.py), which holds crates/records' claims spreadsheet importer
to what the server does. It is checked against values written down here, so a short or wrong file fails even if its maker
is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_claims_csv.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "claims_csv.tsv")

SPECIAL = [   # (a header, the column the server reads it as)
    ("Billed Amt", "billed"),
    ("$ You Owe", "owe"),
    ("Total Plan Paid", "paid"),
    ("Date(s) of Service", "date"),
    ("totals billed", None),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class ClaimsCsv(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        found = {(name, args): json.loads(said) for name, args, said in rows}
        uploads = [json.loads(said) for name, _, said in rows if name == "csv"]
        self.assertGreater(len(uploads), 600)
        read = [said for _, _, said in uploads if isinstance(said, dict) and "data" in said]
        self.assertGreater(len(read), 400)
        self.assertGreater(len([s for s in read if "dates" in s]), 100)
        self.assertEqual(json.loads(read[0]["data"])["costs"][0]["owe"], 35.0)
        for header, column in SPECIAL:
            self.assertEqual(found[("field", json.dumps([header]))], column, header)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("claims_csv")
        self.assertTrue(committed() == pycompat_data.data("claims_csv"),
                        "claims_csv.tsv isn't what `python3 tools/pycompat_data.py claims_csv` writes")


if __name__ == "__main__":
    unittest.main()
