"""The table repr (tools/pycompat_tables/repr.py), which holds crates/pycompat's to Python's. It is checked on
its own, against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and
it must be byte for byte what the tool writes.

  python3 tests/test_table_repr.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "repr.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


CASES = {"": "''", "it's": '"it\'s"', "'\"": "'\\'\"'", "\u200b": "'\\u200b'", "\x7f": "'\\x7f'",
         "\U000e0001": "'\\U000e0001'"}


class Repr(unittest.TestCase):
    def test_the_committed_table(self):
        found = {json.loads(s): json.loads(said) for s, said in rows()}
        self.assertGreater(len(rows()), 2000)
        for s, said in CASES.items():
            with self.subTest(s):
                self.assertEqual(found.get(s), said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("repr")
        self.assertTrue(committed() == pycompat_data.data("repr"),
                        "repr.tsv isn't what `python3 tools/pycompat_data.py repr` writes")


if __name__ == "__main__":
    unittest.main()
