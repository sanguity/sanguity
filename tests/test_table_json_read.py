"""The table json_read (tools/pycompat_tables/json_read.py), which holds crates/pycompat's JSON to Python's. It is checked on
its own, against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and
it must be byte for byte what the tool writes.

  python3 tests/test_table_json_read.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "json_read.tsv")
LINES = 400


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


# text: (json.dumps of the value, mended, floats' texts), or None where it is refused
SPECIAL = {
    "-0": ("0", "0", []),
    "-0.0": ("-0.0", "0", ["-0.0"]),
    "1E5": ("100000.0", "0", ["1E5"]),
    "1e400": ("Infinity", "0", ["1e400"]),
    "NaN": ("NaN", "0", []),
    '{"a":1,"b":2,"a":3}': ('{"a": 3, "b": 2}', "0", []),
    '"\\ud800"': ('"\\ufffd"', "1", []),
    '"\\ud83d\\ude00"': ('"\\ud83d\\ude00"', "0", []),
    "01": None,
    "1.": None,
    ".5": None,
    "+1": None,
    "[1,]": None,
    "": None,
    "\ufeff1": None,
    "\x0b1": None,
    "\xa01": None,
    '"\t"': None,
    "1" * 4301: None,
}


class JsonRead(unittest.TestCase):
    def test_the_committed_table(self):
        found = {}
        for row in rows():
            cells = [json.loads(cell) if cell != "!" else None for cell in row]
            if cells[1] is None:
                found[cells[0]] = None
            else:
                found[cells[0]] = (cells[1], row[2], cells[3])
        self.assertEqual(len(rows()), LINES)
        self.assertEqual(len(found), LINES)
        for text, expected in SPECIAL.items():
            with self.subTest(text[:40]):
                self.assertIn(text, found)
                self.assertEqual(found[text], expected)
        self.assertEqual(found["9" * 4300], ("9" * 4300, "0", []))

    def test_a_key_twice(self):
        said = {json.loads(row[0]): row[4] for row in rows() if row[1] != "!"}
        for text, repeated in {'{"a":1,"a":2}': "1", '[1,[{"x":[{"k":1,"k":1}]}],{"k":2}]': "1",
                               '{"\\ud800":1,"b":2,"\\udc00":3}': "1", '{"b":1,"a":{"b":1,"b":2}}': "1",
                               '{"a":["\\udc00"],"a":[]}': "1", "{}": "0", "[]": "0"}.items():
            with self.subTest(text):
                self.assertEqual(said.get(text), repeated)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("json_read")
        self.assertTrue(committed() == pycompat_data.data("json_read"),
                        "json_read.tsv isn't what `python3 tools/pycompat_data.py json_read` writes")


if __name__ == "__main__":
    unittest.main()
