"""The table csv (tools/pycompat_tables/csv.py), which holds crates/pycompat's reader to Python's. It is checked on
its own, against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and
it must be byte for byte what the tool writes.

  python3 tests/test_table_csv.py
"""
import csv, io, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "csv.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


# table A of what decides a spreadsheet's reading: the text, what the reads gave
CASES = {
    'a,"b"c,d': [[1, 0, ["a", "bc", "d"]]],
    'a, "b",c': [[1, 0, ["a", ' "b"', "c"]]],
    "a\n\nb": [[1, 0, ["a"]], [2, 0, []], [3, 0, ["b"]]],
    '"a\nb': [[2, 1, ["a\nb"]]],
    "a\x00b\x0bc\x85d\u2028e": [[1, 0, ["a\x00b\x0bc\x85d\u2028e"]]],
}


class Csv(unittest.TestCase):
    def test_the_committed_table(self):
        found = {(json.loads(text), json.loads(delimiter)): json.loads(reads) for text, delimiter, reads in rows()}
        self.assertGreater(len(rows()), 2000)
        for text, reads in CASES.items():
            with self.subTest(text):
                self.assertEqual(found.get((text, ",")), reads)

    def test_pythons_field_limit_is_in_characters(self):
        self.assertEqual(next(csv.reader(io.StringIO("\u00fc" * 131072))), ["\u00fc" * 131072])
        with self.assertRaisesRegex(csv.Error, r"^field larger than field limit \(131072\)$"):
            next(csv.reader(io.StringIO("\u00fc" * 131073)))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("csv")
        self.assertTrue(committed() == pycompat_data.data("csv"),
                        "csv.tsv isn't what `python3 tools/pycompat_data.py csv` writes")


if __name__ == "__main__":
    unittest.main()
