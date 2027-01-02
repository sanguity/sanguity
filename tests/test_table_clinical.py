"""The table clinical (tools/pycompat_tables/clinical.py), which holds the values and clinical words crates/records'
importers share to the server's. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_clinical.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "clinical.tsv")
LINES = 25690

SPECIAL = [   # (function, arguments, what the server gives)
    ("value_number", ["=<5", None], "i5"),
    ("value_number", ["\u2265 60", None], "i60"),
    ("value_number", ["1,250", None], None),
    ("value_number", ["> OR = 60", None], "i60"),
    ("pounds", [81.65, "kg"], "f180.007223"),
    ("partly", ["201003"], "2010-03"),
    ("none_parts", ["NKDA"], ["NKDA"]),
    ("none_parts", ["Penicillin"], []),
    ("spelled", ["N.K.D.A."], "nkDa"),
    ("upper", ["\u00df"], "SS"),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Clinical(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("clinical")
        self.assertTrue(committed() == pycompat_data.data("clinical"),
                        "clinical.tsv isn't what `python3 tools/pycompat_data.py clinical` writes")


if __name__ == "__main__":
    unittest.main()
