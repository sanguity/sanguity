"""The table text_cases (tools/pycompat_tables/text_cases.py), which holds crates/pycompat's text functions to Python's
on strings of awkward characters. It is checked against values written down here, and must be byte for byte what the
tool writes.

  python3 tests/test_table_text_cases.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "text_cases.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class TextCases(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        rows = [[json.loads(part) for part in line.split("\t")] for line in data.decode("ascii").splitlines()]
        self.assertEqual(len(rows), 3000)
        self.assertEqual({len(row) for row in rows}, {9})
        # the awkward ones are there: a space only Python knows, a final sigma, a later character, a reordering
        inputs = "".join(row[0] for row in rows)
        for c in "\x1c\x1f\xa0\u03a3\u0295\U0001171e\u0378\U0010ffff\u0323\u1100":
            self.assertIn(c, inputs)
        self.assertTrue(any("\u03c2" in row[4] for row in rows))
        self.assertTrue(any(row[6] != row[0] for row in rows))

    def test_a_few_values_written_by_hand(self):
        pycompat_data.require("text_cases")
        import pycompat_tables.text_cases as table
        hand = {
            "\x1c A\xa0b \x1f": ("A\xa0b", "A\nb", "A b", "\x1c a\xa0b \x1f", "\x1c a\xa0b \x1f"),
            "A\u03a3": ("A\u03a3", "A\u03a3", "A\u03a3", "a\u03c2", "a\u03c3"),
        }
        for s, expected in hand.items():
            self.assertEqual(table.results(s)[1:6], expected)
        self.assertEqual(table.results("e\u0301\u00bdxyz")[6:], ("\u00e9\u00bdxyz", "\u00e91\u20442xyz",
                                                                   "e\u0301\u00bdxy"))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("text_cases")
        self.assertTrue(committed() == pycompat_data.data("text_cases"),
                        "run python3 tools/pycompat_data.py text_cases and commit what it writes")


if __name__ == "__main__":
    unittest.main()
