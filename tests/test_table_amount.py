"""The table amount (tools/pycompat_tables/amount.py), which holds the amounts of money and currencies of
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_amount.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "amount.tsv")
LINES = 4611

SPECIAL = [   # (function, arguments, what the server gives)
    ('typed', ['12,50'], 'f12.5'),
    ('typed', ['12,5'], 'f12.5'),
    ('typed', ['1 250'], 'f1250.0'),
    ('typed', ['1,250.00'], 'f1250.0'),
    ('typed', ['1,2,3'], '!'),
    ('typed', ['12,5000'], '!'),
    ('cell', ['(12.00)', False, False], 'f-12.0'),
    ('cell', ['1.250', True, False], 'f1250.0'),
    ('cell', ['1.250', True, True], 'f1.25'),
    ('of', [{'value': '12,50'}], 'f12.5'),
    ('of', [1000000000001], None),
    ('currency_of', ['12.50 gbp'], 'GBP'),
    ('currency_cell', ['Euro'], None),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Amount(unittest.TestCase):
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
        pycompat_data.require("amount")
        self.assertTrue(committed() == pycompat_data.data("amount"),
                        "amount.tsv isn't what `python3 tools/pycompat_data.py amount` writes")


if __name__ == "__main__":
    unittest.main()
