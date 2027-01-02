"""The table rows_outside (tools/pycompat_tables/rows_outside.py), which holds the contacts with other computers of
crates/store, and the lines about them, to 0.4.2's, step by step. It is checked against values written down here, so a
short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_rows_outside.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "store", "tests", "data", "rows_outside.tsv")
LINES = 559

SPECIAL = [   # (a step, its arguments, what 0.4.2 gives)
    ("contact.list", [True, [1, 2, 3]], [[None, "Notification server", "two.example.test:8443", 1799990501, 1799990501, 1],   # (sealed by the store crate)
                                         [1, "SMART Health Link", "one.example.test", 1799990000, 1799990500, 2]]),
    ("contact.count", [], 3),
    ("contact.clear", [1800000064, "u", None], [4, [[1, 1], [2, 1]]]),
    ("stopped", [], [{"username": "v", "since": None}]),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Outside(unittest.TestCase):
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
        pycompat_data.require("rows_outside")
        self.assertTrue(committed() == pycompat_data.data("rows_outside"),
                        "rows_outside.tsv isn't what `python3 tools/pycompat_data.py rows_outside` writes")


if __name__ == "__main__":
    unittest.main()
