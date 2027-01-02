"""The table rows_sharing (tools/pycompat_tables/rows_sharing.py), which holds the share links and calendar feeds of
crates/store to 0.4.2's, step by step. It is checked against values written down here, so a
short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_rows_sharing.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "store", "tests", "data", "rows_sharing.tsv")
LINES = 985

SPECIAL = [   # (a step, its arguments, what 0.4.2 gives)
    ("link.get", [1800000001, 1, 2], {"id": 2, "label": "", "sections": ["visits"], "labs": [], "from": None, "to": "2027-02-01",
                                      "seenAs": "Robin \u00c9xample", "created": 1799999000, "created_by": "v", "expires": 1800863000,
                                      "revoked": None, "revoked_by": None, "views": 0, "last_viewed": None, "state": "active", "internet": False}),
    ("link.revoke", [1800000128, 1, 2, "who"], ""),
    ("link.find", [1800000066, "02-made-up-token-of-a-link"], None),   # (it was revoked before)
    ("link.viewed", [1800003879, 1, 1, True], True),
    ("feed.mine", [3, 1], None),
    ("feed.remove", [1, 6], {"user_id": 4, "username": "x"}),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Sharing(unittest.TestCase):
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
        pycompat_data.require("rows_sharing")
        self.assertTrue(committed() == pycompat_data.data("rows_sharing"),
                        "rows_sharing.tsv isn't what `python3 tools/pycompat_data.py rows_sharing` writes")


if __name__ == "__main__":
    unittest.main()
