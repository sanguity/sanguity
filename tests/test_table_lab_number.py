"""The table lab_number (tools/pycompat_tables/lab_number.py), which holds the lab numbers, ranges and flags of
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_lab_number.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "lab_number.tsv")
LINES = 5992

SPECIAL = [   # (function, arguments, what the server gives)
    # a group of three digits has a digit in the middle, and no four stand before one
    ('numbers', ["1'2.4"], ['2.4']),
    ('numbers', ["1234'567"], ["234'567"]),
    ('number_text', ['0,500', False], None),
    ('number_text', ['0,500', True], 'f0.5'),
    ('number_text', ['1,250', None], None),
    ('number_text', ['1,250', False], 'i1250'),
    ('number_text', ['1,250', True], 'f1.25'),
    ('number_text', ['12345678901234567890', None], 'i12345678901234567168'),
    ('number_text', ['5.0', None], 'f5.0'),
    ('number_text', ['-0', None], 'i0'),
    ('number_text', ['٣', None], None),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class LabNumber(unittest.TestCase):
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
        pycompat_data.require("lab_number")
        self.assertTrue(committed() == pycompat_data.data("lab_number"),
                        "lab_number.tsv isn't what `python3 tools/pycompat_data.py lab_number` writes")


if __name__ == "__main__":
    unittest.main()
