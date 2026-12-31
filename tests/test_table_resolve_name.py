"""The table resolve_name (tools/pycompat_tables/resolve_name.py), which holds the series a lab's name is put in of
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_resolve_name.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "resolve_name.tsv")
LINES = 2402

SPECIAL = [   # (function, arguments, what the server gives)
    ('resolve', ['Hemoglobin', 'mmol/L', 'Northfield Lab', [['Hemoglobin', 'g/dL']], []], 'Hemoglobin (Northfield Lab)'),
    ('resolve', ['zorb', 'mg', 'x', [['Zorb', 'g'], ['ZORB', 'mg']], []], 'ZORB'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class ResolveName(unittest.TestCase):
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
        pycompat_data.require("resolve_name")
        self.assertTrue(committed() == pycompat_data.data("resolve_name"),
                        "resolve_name.tsv isn't what `python3 tools/pycompat_data.py resolve_name` writes")


if __name__ == "__main__":
    unittest.main()
