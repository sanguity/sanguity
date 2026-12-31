"""The table difflib (tools/pycompat_tables/difflib.py), which holds crates/pycompat's to Python's. It is checked on
its own, against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and
it must be byte for byte what the tool writes.

  python3 tests/test_table_difflib.py
"""
import difflib, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "difflib.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


class Difflib(unittest.TestCase):
    def test_the_committed_table(self):
        found = {(json.loads(r[1]), json.loads(r[2])): float(json.loads(r[3])) for r in rows() if r[0] == "ratio"}
        self.assertEqual(sum(r[0] == "ratio" for r in rows()), 1500)
        self.assertEqual(sum(r[0] == "close" for r in rows()), 500)
        self.assertEqual(found[("abcd", "bcde")], 0.75)
        self.assertEqual(found[("", "")], 1.0)

    def test_a_row_on_each_side_of_autojunk(self):
        found = {(json.loads(r[1]), json.loads(r[2])): float(json.loads(r[3])) for r in rows() if r[0] == "ratio"}
        for length, changes in ((199, False), (200, True)):
            text = ("ab" * 100)[:length - 1] + ("c" if length == 199 else "b")
            without = difflib.SequenceMatcher(None, "x" + text[1:], text, autojunk=False).ratio()
            plain = difflib.SequenceMatcher(None, "x" + text[1:], text).ratio()
            with self.subTest(length):
                self.assertEqual(without != plain, changes)
                self.assertEqual(found[("x" + text[1:], text)], plain)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("difflib")
        self.assertTrue(committed() == pycompat_data.data("difflib"),
                        "difflib.tsv isn't what `python3 tools/pycompat_data.py difflib` writes")


if __name__ == "__main__":
    unittest.main()
