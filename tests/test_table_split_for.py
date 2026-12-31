"""The table split_for (tools/pycompat_tables/split_for.py), which holds the unit a second series is split by of
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_split_for.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "split_for.tsv")
LINES = 2772

SPECIAL = [   # (function, arguments, what the server gives)
    ('split_for', ['Hemoglobin', 'Tho/cmm'], 'k/ul'),
    ('split_for', ['Hemoglobin', '10^3/mm3'], 'k/mm3'),
    ('split_for', ['Sodium, Blood', 'mEq/L'], 'mmol/l'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class SplitFor(unittest.TestCase):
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
        pycompat_data.require("split_for")
        self.assertTrue(committed() == pycompat_data.data("split_for"),
                        "split_for.tsv isn't what `python3 tools/pycompat_data.py split_for` writes")


if __name__ == "__main__":
    unittest.main()
