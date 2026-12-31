"""The table json_write (tools/pycompat_tables/json_write.py), which holds crates/pycompat's JSON to Python's. It is checked on
its own, against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and
it must be byte for byte what the tool writes.

  python3 tests/test_table_json_write.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "json_write.tsv")
LINES = 200


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


class JsonWrite(unittest.TestCase):
    def test_the_committed_table(self):
        found = {}
        for row in rows():
            cells = [json.loads(cell) for cell in row]
            self.assertEqual(len(cells), 9)
            found[cells[0]] = cells[1:]
        self.assertEqual(len(rows()), LINES)
        # the eight mixes of one value, in the columns' order
        self.assertEqual(found['{"b": 1, "a": 2, "B": 3, "aa": 4, "": 5, "10": 6, "9": 7}'][:4], [
            '{"b": 1, "a": 2, "B": 3, "aa": 4, "": 5, "10": 6, "9": 7}',
            '{"": 5, "10": 6, "9": 7, "B": 3, "a": 2, "aa": 4, "b": 1}',
            '{"b":1,"a":2,"B":3,"aa":4,"":5,"10":6,"9":7}',
            '{"":5,"10":6,"9":7,"B":3,"a":2,"aa":4,"b":1}'])
        self.assertEqual(found['{"x": {"b": [{"d": 1, "c": 2}], "a": 1.0}, "a": "\\u007f\\u2028"}'][0],
                         '{"x": {"b": [{"d": 1, "c": 2}], "a": 1.0}, "a": "\\u007f\\u2028"}')
        self.assertEqual(found['{"x": {"b": [{"d": 1, "c": 2}], "a": 1.0}, "a": "\\u007f\\u2028"}'][7],
                         '{"a":"\x7f\u2028","x":{"a":1.0,"b":[{"c":2,"d":1}]}}')
        self.assertEqual(found["NaN"], ["NaN"] * 8)
        self.assertEqual(found["-0.0"], ["-0.0"] * 8)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("json_write")
        self.assertTrue(committed() == pycompat_data.data("json_write"),
                        "json_write.tsv isn't what `python3 tools/pycompat_data.py json_write` writes")


if __name__ == "__main__":
    unittest.main()
