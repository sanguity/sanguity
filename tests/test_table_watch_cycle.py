"""The table watch_cycle (tools/pycompat_tables/watch_cycle.py), which holds the cycle records of crates/records to
server/cycle.py. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong
the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_watch_cycle.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "watch_cycle.tsv")
LINES = 394

SPECIAL = [   # (function, arguments, what the server gives)
    ('strip', [{}, False], '[0,{}]'),
    ('strip', [{'data': 5, 'ovulation_test': []}, False], '[1,{"data":5}]'),
    ('strip', [{'data': 5, 'ovulation_test': []}, True], '[0,{"data":5,"ovulation_test":[]}]'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class WatchCycle(unittest.TestCase):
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
        pycompat_data.require("watch_cycle")
        self.assertTrue(committed() == pycompat_data.data("watch_cycle"),
                        "watch_cycle.tsv isn't what `python3 tools/pycompat_data.py watch_cycle` writes")


if __name__ == "__main__":
    unittest.main()
