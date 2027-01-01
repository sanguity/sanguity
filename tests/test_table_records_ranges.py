"""The table records_ranges (tools/pycompat_tables/records_ranges.py), which holds the reference ranges and flags of
crates/records to server/ranges.py's. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_ranges.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_ranges.tsv")
LINES = 4057

SPECIAL = [   # (function, arguments, what the server gives)
    ('read_flag', ['', 3.0, 3, 5, '', '<>'], 'L'),
    ('read_flag', ['', 5.0, 3, 5, '', '<>'], 'H'),
    ('judge', [201.0, 20, 200, '', '', None, ''], [20, 200, 'H', 'report']),
    ('flagged_words', [['A'], 'count'], 'outside reference range or flagged on their report'),
    ('flagged_words', [['H'], 'head'], 'Outside'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsRanges(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_ranges")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            self.assertEqual(found[name, json.dumps(args)], said, (name, args))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_ranges")
        self.assertTrue(committed() == pycompat_data.data("records_ranges"),
                        "run python3 tools/pycompat_data.py records_ranges and commit what it writes")


if __name__ == "__main__":
    unittest.main()
