"""The table watch_ecg (tools/pycompat_tables/watch_ecg.py), which holds the ECG recordings of crates/records to
server/ecg.py. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong
the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_watch_ecg.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "watch_ecg.tsv")
LINES = 159

SPECIAL = [   # (function, arguments, what the server gives)
    ('when', ['2026-10-03 08:15:00 PM -0400'], '"2026-10-03T20:15:00-04:00"'),
    ('when', ['yesterday'], None),
    ('from_csv', [''], None),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class WatchEcg(unittest.TestCase):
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
        pycompat_data.require("watch_ecg")
        self.assertTrue(committed() == pycompat_data.data("watch_ecg"),
                        "watch_ecg.tsv isn't what `python3 tools/pycompat_data.py watch_ecg` writes")


if __name__ == "__main__":
    unittest.main()
