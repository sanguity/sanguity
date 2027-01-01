"""The table claims (tools/pycompat_tables/claims.py), which holds crates/records' insurer claims importers to what the
server does. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong
the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_claims.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "claims.tsv")

SPECIAL = [   # (what, arguments, what the server gives)
    ("stage", ["PENDING_REVIEW"], 0),
    ("stage", ["-- void"], 2),
    ("stage", ["voidable"], 1),
    ("drug", ["OXYCODONE HCL TAB 5MG"], "Oxycodone Hcl 5mg tablet"),
    ("currency", [["USD", "GBP", "EUR"]],
     "Some amounts are in EUR and GBP. Costs converts no currency: it keeps each number as written and shows it in "
     "dollars."),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Claims(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        found = {(name, args): json.loads(said) for name, args, said in rows}
        kinds = [name for name, _, _ in rows]
        self.assertEqual({k: kinds.count(k) for k in ("uhc", "bcbs", "care", "facility", "category", "voided", "settled")},
                         {"uhc": 131, "bcbs": 131, "care": 200, "facility": 200, "category": 300, "voided": 300, "settled": 402})
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(name, args=row[1][:40]):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("claims")
        self.assertTrue(committed() == pycompat_data.data("claims"),
                        "claims.tsv isn't what `python3 tools/pycompat_data.py claims` writes")


if __name__ == "__main__":
    unittest.main()
