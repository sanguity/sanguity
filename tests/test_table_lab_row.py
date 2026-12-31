"""The table lab_row (tools/pycompat_tables/lab_row.py), which holds one row of a lab spreadsheet, the two ways of
telling what a comma is and the split-number check of crates/records to the server's. It is checked against values
written down here, so a short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte
what the tool writes.

  python3 tests/test_table_lab_row.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "lab_row.tsv")
LINES = 2532
DAY = "2025-03-14"

SPECIAL = [   # (function, arguments, what the server gives)
    ('quoted_decimal_commas', [['<4,5']], True),
    ('quoted_decimal_commas', [['1,250']], False),
    ('quoted_decimal_commas', [['1,250,000']], False),
    ('quoted_decimal_commas', [['0,500']], True),
    ('quoted_decimal_commas', [['00,500']], False),
    ('printed_numbers', [['4,5 mg/dL', '', ''], '', 'mmol/L', 'Probe'], []),
    ('printed_numbers', [['4,5 mEq/L', '', ''], '', 'mmol/L', 'Sodium'], ['4,5']),
    ('printed_numbers', [['4,5 mEq/L', '', ''], '', 'mmol/L', 'Glucose'], []),
    ('commas', [['Date', 'Test', 'Value'], [[DAY, 'A', '1', '250.5'], [DAY, 'B', '4.5']]], ['split', None]),
    ('commas', [['Date', 'Test', 'Value'], [[DAY, 'M', '4', '1'], [DAY, 'B', '4,5']]], ['split', None]),
    ('commas', [['Date', 'Test', 'Value', 'Unit', 'Low'], [[DAY, 'M', '2', '1', '9', 'x'], [DAY, 'B', '5', 'fL', '']]],
     ['maybe', None]),
    ('commas', [['Date', 'Test', 'Value', 'Low'], [[DAY, 'A', '140', '135', ''], [DAY, 'B', '140', '135']]],
     ['maybe', None]),
    ('commas', [['Date', 'Test', 'Value', 'Sample'], [[DAY, 'M', '4', '1234', 'x'], [DAY, 'B', '5.5', '12']]],
     [None, None]),
    ('commas', [['Date', 'Test', 'Value', 'Unit'], [[DAY, 'M', '2', '1', ''], ['', '', '', '']]], ['maybe', None]),
    ('commas', [['Date', 'Test', 'Value', 'High', 'Time'], [['', 'INR', '140', '135', '']]], [None]),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


class LabRow(unittest.TestCase):
    def test_the_committed_table(self):
        self.assertEqual(len(rows()), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows()}
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_table_holds_every_answer_in_every_mode(self):
        said = [(name, json.loads(args), json.loads(out)) for name, args, out in rows()]
        read = [(args, out) for name, args, out in said if name == "read_row"]
        self.assertEqual({(args[1], args[3]) for args, _ in read},
                         {(mode, bounds) for mode in (None, True, False) for bounds in (True, False)})
        self.assertEqual({out[1] for _, out in read if out[0] == "skip"}, {"NoTest", "NoDate", "DateUnread", "NoValue"})
        self.assertEqual({part for _, out in read if out[0] == "ok" for part, _ in out[11]}, {"value", "range"})
        self.assertEqual({out for name, _, out in said if name == "writes_decimal_commas"}, {None, True, False})
        self.assertEqual({x for name, _, out in said if name == "commas" for x in out}, {None, "split", "maybe"})

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("lab_row")
        self.assertTrue(committed() == pycompat_data.data("lab_row"),
                        "lab_row.tsv isn't what `python3 tools/pycompat_data.py lab_row` writes")


if __name__ == "__main__":
    unittest.main()
