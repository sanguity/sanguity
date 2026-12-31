"""The table lab_build (tools/pycompat_tables/lab_build.py), which holds the finished shape of a lab spreadsheet in
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_lab_build.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "lab_build.tsv")
LINES = 568

SPECIAL = [   # (function, arguments, what the server gives)
    ('day_title', [1], '1 lab result'),
    ('day_title', [0], '0 lab results'),
    ('day_sub', [['x' * 158, 'y']], 'x' * 158 + '\u2026'),
    ('day_sub', [['x' * 157, 'y']], 'x' * 157 + ', y'),
    ('day_sub', [['x' * 161]], 'x' * 159 + '\u2026'),
    ('labitem_key', ['2024-03-01T12:00:00', 'Sodium', 'negative', '10*3/uL'], 'csv:h:cc5b34099722be77'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class LabBuild(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_series_unit_is_the_plain_one(self):
        built = [json.loads(said) for name, _, said in
                 (line.split("\t") for line in committed().decode("ascii").splitlines()) if name == "build"]
        names = [[s["name"] for s in b["labs"]] for b in built]
        self.assertIn(["Zorb"], names)
        self.assertIn(["Zorb", "Zorb (k/ul)"], names)   # "10*3/uL" and "K/uL"

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("lab_build")
        self.assertTrue(committed() == pycompat_data.data("lab_build"),
                        "lab_build.tsv isn't what `python3 tools/pycompat_data.py lab_build` writes")


if __name__ == "__main__":
    unittest.main()
