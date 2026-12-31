"""The table re_cases (tools/pycompat_tables/re_cases.py), which holds crates/pycompat's Regex to Python's re. It is
checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_re_cases.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "re_cases.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class ReCases(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        rows = [[json.loads(part) for part in line.split("\t")] for line in data.decode("ascii").splitlines()]
        self.assertEqual(len(rows), 7096)
        self.assertEqual({len(row) for row in rows}, {10})
        found = {tuple(row[:4]): row[4:] for row in rows}
        # a last line feed: $ is found before it and \Z is not; the empty text has no \b and no \B
        self.assertEqual(found["$", "", "<\\g<0>>", "a\n"][3], "1-1;2-2")
        self.assertEqual(found["a\\Z", "", "<\\g<0>>", "a\n"][0], "no")
        self.assertEqual(found["\\B", "", "<\\g<0>>", ""][0], "no")
        self.assertEqual(found["(", "", "<\\g<0>>", ""], ["!"] * 6)
        self.assertGreater(sum(row[1] == "i" for row in rows), 2000)

    def test_a_few_values_written_by_hand(self):
        pycompat_data.require("re_cases")
        import pycompat_tables.re_cases as table
        self.assertEqual(table.results("(a)(b)?", "", r"\2\1", "a ab"),
                         ("0-1,0-1,-", "0-1,0-1,-", "no", "0-1,0-1,-;2-4,2-3,3-4", "0:1:a-1: 1:a1:b0:", "a ba"))
        sets = table.case_sets()
        for expected in ("Ii\u0130\u0131", "Ss\u017f", "Kk\u212a"):
            self.assertIn(expected, sets)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("re_cases")
        self.assertTrue(committed() == pycompat_data.data("re_cases"),
                        "run python3 tools/pycompat_data.py re_cases and commit what it writes")


if __name__ == "__main__":
    unittest.main()
