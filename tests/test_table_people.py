"""The table people (tools/pycompat_tables/people.py), which holds whose records an upload says it holds in crates/records
to the server's. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_people.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "people.tsv")
LINES = 2023

SPECIAL = [   # (function, arguments, what the server gives)
    ("person", ["Robin", "19800229"], {"name": "Robin", "born": "1980-02-29"}),
    ("same_name", ["Robin", "Robin"], True),
    ("same_name", ["Robin Example", "Sam Example"], False),
    ("same_name", ["R Example", "Robin Example"], True),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class People(unittest.TestCase):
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
        pycompat_data.require("people")
        self.assertTrue(committed() == pycompat_data.data("people"),
                        "people.tsv isn't what `python3 tools/pycompat_data.py people` writes")


if __name__ == "__main__":
    unittest.main()
