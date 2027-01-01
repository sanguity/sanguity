"""The table days (tools/pycompat_tables/days.py), which holds how crates/records reads the days and times a file writes
to the server's. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_days.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "days.tsv")
LINES = 17330

SPECIAL = [   # (function, arguments, what the server gives)
    ("real", ["2026-02-30"], [None, ["2026-02-30"]]),
    ("iso", ["2026-03-01"], ["2026-03-01T12:00:00", []]),
    ("ymd", ["20260301"], ["2026-03-01", []]),
    ("real", ["2026-03-01T23:59:60"], ["2026-03-01T23:59:60", []]),
    ("says_a_date", ["2026-02-30"], True),
    ("instant", ["2026-03-01T08:30:00-05:00"], "2026-03-01T13:30:00+00:00"),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Days(unittest.TestCase):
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
        pycompat_data.require("days")
        self.assertTrue(committed() == pycompat_data.data("days"),
                        "days.tsv isn't what `python3 tools/pycompat_data.py days` writes")


if __name__ == "__main__":
    unittest.main()
