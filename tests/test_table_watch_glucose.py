"""The table watch_glucose (tools/pycompat_tables/watch_glucose.py), which holds the blood glucose of crates/records to
server/glucose.py. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong
the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_watch_glucose.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "watch_glucose.tsv")
LINES = 317

SPECIAL = [   # (function, arguments, what the server gives)
    ('mmol', [], '18.0156'),
    ('to_mgdl', [5.5, 'mmol/L'], '99.08579999999999'),
    ('to_mgdl', [100.0, 'mg/dL'], '100.0'),
    ('to_mgdl', [100.0, 'g/L'], None),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class WatchGlucose(unittest.TestCase):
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
        pycompat_data.require("watch_glucose")
        self.assertTrue(committed() == pycompat_data.data("watch_glucose"),
                        "watch_glucose.tsv isn't what `python3 tools/pycompat_data.py watch_glucose` writes")


if __name__ == "__main__":
    unittest.main()
