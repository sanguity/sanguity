"""The table lab_unit (tools/pycompat_tables/lab_unit.py), which holds what stands after a value's number of
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_lab_unit.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "lab_unit.tsv")
LINES = 4237

SPECIAL = [   # (function, arguments, what the server gives)
    ('after_number', ['L', 'g/dL', False, ''], ['', 'L']),
    ('after_number', ['x10^3', 'uL', False, ''], None),
    ('is_unit', ['mg/dL', False], True),
    ('is_unit', ['l g/dL', False], False),
    ('same_unit', ['\u03bcIU/mL', 'mIU/L', ''], True),
    ('after_number', ['A H', '', False, ''], ['', 'A H']),
    ('after_number', ['% of of of of of of of of', '', False, ''], None),
    ('same_unit', ['u' * 60, 'u' * 60, ''], True),
    ('same_unit', ['u' * 61, 'u' * 61, ''], False),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class LabUnit(unittest.TestCase):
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
        pycompat_data.require("lab_unit")
        self.assertTrue(committed() == pycompat_data.data("lab_unit"),
                        "lab_unit.tsv isn't what `python3 tools/pycompat_data.py lab_unit` writes")


if __name__ == "__main__":
    unittest.main()
