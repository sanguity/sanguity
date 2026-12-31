"""The table lab_flag (tools/pycompat_tables/lab_flag.py), which holds the lab numbers, ranges and flags of
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_lab_flag.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "lab_flag.tsv")
LINES = 3168

SPECIAL = [   # (function, arguments, what the server gives)
    ('report_flag', ['', 'i5', None, 'i5', '', '<'], 'H'),
    ('report_flag', ['A/H', None, None, None, '', ''], 'H'),
    ('kept_flag', ['critical', 'i11', 'i5', 'i10', '', ''], 'HH'),
    ('flag_word', ['Critical-High'], 'critical high'),
    ('flag_words', [['yes']], None),
    ('flag_words', [['(A)']], '(A)'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class LabFlag(unittest.TestCase):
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
        pycompat_data.require("lab_flag")
        self.assertTrue(committed() == pycompat_data.data("lab_flag"),
                        "lab_flag.tsv isn't what `python3 tools/pycompat_data.py lab_flag` writes")


if __name__ == "__main__":
    unittest.main()
