"""The table shape_values (tools/pycompat_tables/shape_values.py), which holds the Rust server's reading of a request to
FastAPI's and pydantic's. It is checked against values written down here, and its lines must be what the tool writes.

  python3 tests/test_table_shape_values.py
"""
import gzip, os, sys, unittest
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "shape_values.tsv.gz")
LINES = {"b": 6866, "q": 624, "p": 101}   # a change to what the tool writes changes them
JSON = '"application/json"'
BY_HAND = [   # lines every such table has
    ["b", "int", JSON, '"\\"5\\""', "5"],
    ["b", "int", JSON, '"1.0"', "1"],
    ["b", "int", JSON, '"1.5"', '!422 {"detail":[{"type":"int_from_float","loc":["body"],"msg":"Input should be a valid integer, '
                                'got a number with a fractional part"}]}'],
    ["b", "strict int", JSON, '"true"', '!422 {"detail":[{"type":"int_type","loc":["body"],"msg":"Input should be a valid integer"}]}'],
    ["b", "bool", JSON, '"\\"yes\\""', "true"],
    ["b", "one of 2", JSON, '"\\"one \\""', '!422 {"detail":[{"type":"literal_error","loc":["body"],"msg":"Input should be \'one\' or '
                                           '\\"it\'s\\""}]}'],
    ["b", "any", JSON, '"[1"', '!422 {"detail":[{"type":"json_invalid","loc":["body",2],"msg":"JSON decode error"}]}'],
    ["b", "exact", JSON, r'"{\"a\":\"\\ud800\"}"', '!400 {"detail":"The text has a character that can\'t be saved."}'],
    ["q", "bool", '"oFF"', "false"],
    ["p", '"+5"', "5"],
]


def committed():
    with gzip.open(TABLE, "rt", encoding="ascii", newline="\n") as f:
        return f.read().splitlines()


class ShapeValues(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed()]
        self.assertEqual(Counter(r[0] for r in rows), LINES)
        self.assertEqual(len({r[1] for r in rows if r[0] == "b"}), 43)
        self.assertEqual([row for row in BY_HAND if row not in rows], [])
        answers = Counter(r[-1].split(" ")[0] for r in rows if r[-1].startswith("!"))
        self.assertEqual(set(answers), {"!400", "!422"})
        self.assertGreater(len(rows) - sum(answers.values()), 800)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("shape_values")
        self.assertTrue(committed() == pycompat_data.table("shape_values").lines(),
                        "run python3 tools/pycompat_data.py shape_values and commit what it writes")


if __name__ == "__main__":
    unittest.main()
