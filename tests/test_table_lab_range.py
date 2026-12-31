"""The table lab_range (tools/pycompat_tables/lab_range.py), which holds the lab numbers, ranges and flags of
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_lab_range.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "lab_range.tsv")
LINES = 5271

SPECIAL = [   # (function, arguments, what the server gives)
    ('range_text', ['<100', None], [None, 'i100', '<']),
    ('range_text', ['<=100', None], [None, 'i100', '']),
    ('range_text', ['up to 100', None], [None, 'i100', '']),
    ('range_text', ['>60', None], ['i60', None, '>']),
    ('range_text', ['1,000-2,000', None], [None, None, '']),
    ('range_part', ['> OR = 60 mL/min/1.73m2'], ['> OR = 60', 'mL/min/1.73m2']),
    ('bare_range', ['(0-4)'], '0-4'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class LabRange(unittest.TestCase):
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
        pycompat_data.require("lab_range")
        self.assertTrue(committed() == pycompat_data.data("lab_range"),
                        "lab_range.tsv isn't what `python3 tools/pycompat_data.py lab_range` writes")


if __name__ == "__main__":
    unittest.main()
