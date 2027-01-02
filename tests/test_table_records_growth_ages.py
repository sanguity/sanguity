"""The table records_growth_ages (tools/pycompat_tables/records_growth_ages.py), which holds the growth charts' ages and
words of crates/records to server/growth.py's. It is checked against values written down here, so a short or wrong file
fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_growth_ages.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_growth_ages.tsv")
LINES = 763

SPECIAL = [   # (function, arguments, what the server gives)
    ("age", ["2024-02-29", "2004-02-29", ""], None),
    ("age", ["2024-02-28", "2004-02-29", ""], {"days": 7304, "chrono": 7304, "corrected": False}),
    ("said", [0.4999], "below the 1st"),
    ("said", [11], "11th"),
    ("said", [22], "22nd"),
    ("said", [99.5], "above the 99th"),
    ("chart", [730], "who"),
    ("chart", [731], "cdc"),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsGrowthAges(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_growth_ages")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            self.assertEqual(found[name, json.dumps(args)], said, (name, args))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_growth_ages")
        self.assertTrue(committed() == pycompat_data.data("records_growth_ages"),
                        "run python3 tools/pycompat_data.py records_growth_ages and commit what it writes")


if __name__ == "__main__":
    unittest.main()
