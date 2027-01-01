"""The table ccda (tools/pycompat_tables/ccda.py), which holds the C-CDA reader of crates/records to the server's. It is
checked against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and it
must be byte for byte what the tool writes.

  python3 tests/test_table_ccda.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "ccda.tsv")
LINES = 356

SPECIAL = [   # (function, arguments, what the server gives)
    ("time", ["20260314"], "2026-03-14T12:00:00"),
    ("time", ["202603141530-0500"], "2026-03-14T15:30:00-05:00"),
    ("time", ["20260230"], None),
    ("score", ["<ClinicalDocument>", "utf-8"], 0.3),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Ccda(unittest.TestCase):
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
        pycompat_data.require("ccda")
        self.assertTrue(committed() == pycompat_data.data("ccda"),
                        "ccda.tsv isn't what `python3 tools/pycompat_data.py ccda` writes")


if __name__ == "__main__":
    unittest.main()
