"""The table rows_notices (tools/pycompat_tables/rows_notices.py), which holds the notifications of crates/store to
0.4.2's, step by step. It is checked against values written down here, so a
short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_rows_notices.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "store", "tests", "data", "rows_notices.tsv")
LINES = 1130

SPECIAL = [   # (a step, its arguments, what 0.4.2 gives)
    ("topic.get", [1], "sanguity-written-by-the-store-1"),   # (sealed by the store crate)
    ("topic.get", [3], "sanguity-written-by-the-store-3"),
    ("want.on", [1800001021, 3, 1, "results", "sanguity-made-up-0000000000000001"], True),
    ("want.people", [1, "refills"], [[1, 1800014294], [3, 1800008832]]),
    ("want.choices", [2], [{"id": 1, "name": "a", "results": False, "doses": False, "refills": False, "refills_named": False}]),
    ("sent.make", [1800000660, "refills:1:0000000000000001:2027-01-17:1", 1, 1, "refills"], True),
    ("sent.look", [1806276911, False, []], [0, []]),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Notices(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {}
        for name, args, gave in rows:
            found.setdefault((name, args), []).append(json.loads(gave))
        for name, args, gave in SPECIAL:
            with self.subTest(name):
                self.assertIn(gave, found.get((name, json.dumps(args)), []))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("rows_notices")
        self.assertTrue(committed() == pycompat_data.data("rows_notices"),
                        "rows_notices.tsv isn't what `python3 tools/pycompat_data.py rows_notices` writes")


if __name__ == "__main__":
    unittest.main()
