"""The table combining_classes (tools/pycompat_tables/combining_classes.py), which holds the order crates/pycompat's
NFC puts marks in to Python's, for every combining class. It is checked against values written down here, and must be
byte for byte what the tool writes.

  python3 tests/test_table_combining_classes.py
"""
import os, re, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "combining_classes.tsv")
HAND = {0x93C: 7, 0x94D: 9, 0x301: 230, 0x323: 220, 0x345: 240}   # nukta, virama, above, below, iota below


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class CombiningClasses(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        rows = [re.fullmatch(r"([0-9a-f]{6})\t([1-9][0-9]*)\t[0-9a-f]{64}", line)
                for line in data.decode("ascii").splitlines()]
        self.assertEqual(len(rows), 922)
        self.assertTrue(all(rows))
        classes = {int(row[1], 16): int(row[2]) for row in rows}
        self.assertEqual(list(classes), sorted(classes))
        self.assertEqual(len(classes), 922)
        self.assertEqual(len(set(classes.values())), 55)
        for point, expected in HAND.items():
            self.assertEqual(classes[point], expected)

    def test_a_few_values_written_by_hand(self):
        pycompat_data.require("combining_classes")
        import pycompat_tables.combining_classes as table
        # the lower class goes first, whichever way round they come
        self.assertEqual(table.said("\u093c", ["\u094d"]), ["\u093c\u094d", "\u093c\u094d"])
        self.assertEqual(table.said("\u094d", ["\u093c"]), ["\u093c\u094d", "\u093c\u094d"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("combining_classes")
        self.assertTrue(committed() == pycompat_data.data("combining_classes"),
                        "run python3 tools/pycompat_data.py combining_classes and commit what it writes")


if __name__ == "__main__":
    unittest.main()
