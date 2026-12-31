"""The table py_str (tools/pycompat_tables/py_str.py), which holds crates/pycompat's JSON to Python's. It is checked on
its own, against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and
it must be byte for byte what the tool writes.

  python3 tests/test_table_py_str.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "py_str.tsv")
LINES = 600


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


# the JSON a value is read from: its str()
SPECIAL = {
    "null": "None",
    "true": "True",
    "1e-05": "1e-05",
    "1e+16": "1e+16",
    '"it\'s"': "it's",
    '["x", "it\'s"]': """['x', "it's"]""",
    '["both \'\\""]': """['both \\'"']""",
    '{"a": 1.5}': "{'a': 1.5}",
    '["\\u007f"]': "['\\x7f']",
    '["\\u200b"]': "['\\u200b']",
    '["\\u0378"]': "['\\u0378']",
    '"\\u200b"': "\u200b",
}


class PyStr(unittest.TestCase):
    def test_the_committed_table(self):
        found = {json.loads(value): json.loads(said) for value, said in rows()}
        self.assertEqual(len(rows()), LINES)
        for value, said in SPECIAL.items():
            with self.subTest(value):
                self.assertEqual(found.get(value), said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("py_str")
        self.assertTrue(committed() == pycompat_data.data("py_str"),
                        "py_str.tsv isn't what `python3 tools/pycompat_data.py py_str` writes")


if __name__ == "__main__":
    unittest.main()
