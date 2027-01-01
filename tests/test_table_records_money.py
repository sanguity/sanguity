"""The table records_money (tools/pycompat_tables/records_money.py), which holds amounts, payment keys and what was paid of
crates/records to server/oop.py and server/costplan.py. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_money.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_money.tsv")
LINES = 1401

SPECIAL = [   # (function, arguments, what the server gives)
    ('money', [True], 0.0),
    ('money', [2.675], 2.67),
    ('money', [0.125], 0.12),
    ('money', [1000000000001.0], 0.0),
    ('cents', [2.675], 267),
    ('cents', ['5'], None),
    ('cents', [-5], -500),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsMoney(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_money")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            self.assertEqual(found[name, json.dumps(args)], said, (name, args))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_money")
        self.assertTrue(committed() == pycompat_data.data("records_money"),
                        "run python3 tools/pycompat_data.py records_money and commit what it writes")


if __name__ == "__main__":
    unittest.main()
