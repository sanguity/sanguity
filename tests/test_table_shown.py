"""The table shown (tools/pycompat_tables/shown.py), which holds the names lab series are shown by, and how many results
a lab day is said to hold, in crates/records to the server's. It is checked against values written down here, so a short
or wrong file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_shown.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "shown.tsv")
LINES = 7643

SPECIAL = [   # (function, arguments, what the server gives)
    ('one', ['IRON AND TIBC'], [None, 'Iron and TIBC', 'Iron and TIBC', 'Iron and TIBC']),
    ('one', ['PROTEIN, UA'], [None, 'Protein (urine)', 'Protein, UA', 'Protein (urine)']),
    ('one', ['DAT Auto Control'], [None, 'DAT Auto Control', 'DAT Auto Control', None]),
    ('names', [['Platelet Count', 'Platelets'], [], []], []),
    ('names', [['TEMPERATURE'], [], ['Temperature']], []),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Shown(unittest.TestCase):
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
        pycompat_data.require("shown")
        self.assertTrue(committed() == pycompat_data.data("shown"),
                        "shown.tsv isn't what `python3 tools/pycompat_data.py shown` writes")


if __name__ == "__main__":
    unittest.main()
