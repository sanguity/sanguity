"""The table dates (tools/pycompat_tables/dates.py), which holds crates/pycompat's dates to Python 3.12's. It is checked
against values written down here, so that a maker that is wrong the same way every time still fails, and it must be byte
for byte what the tool writes.

  python3 tests/test_table_dates.py
"""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

DATES = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "dates.tsv")
LINES = 5713   # of dates.tsv: a change to what the tool writes changes it
BY_HAND = [   # rows every table must have, each as Python 3.12 has it; a \\ is one in the file
    'd\t"2026-03-01"\t2026-03-01',
    'd\t"2026-W10-1"\t2026-03-02',
    'd\t"20260301xx"\t2026-03-01',   # 3.12 reads no further than the day
    'd\t"2026-02-29"\t!',
    'd\t"2026-060"\t!',
    't\t"2026-03-01 08"\t2026-03-01T08:00:00\t2026-03-01T08:00:00\t!',
    't\t"2026-03-01T24"\t!\t!\t!',
    't\t"2026-03-01T12:00:60"\t!\t!\t!',
    't\t"2026-03-01T12:34:56.1234567"\t2026-03-01T12:34:56.123456\t2026-03-01T12:34:56\t!',
    't\t"2026-03-01T12,5"\t2026-03-01T12:00:00.500000\t2026-03-01T12:00:00\t!',
    't\t"2026-03-01T12:00-0500"\t2026-03-01T12:00:00-05:00\t2026-03-01T12:00:00-05:00\t2026-03-01T17:00:00+00:00',
    't\t"2026-03-01T12:00+05:30:15"\t2026-03-01T12:00:00+05:30:15\t2026-03-01T12:00:00+05:30:15'
    '\t2026-03-01T06:29:45+00:00',
    't\t"2026-03-01T12:00+00:00:00.5"\t2026-03-01T12:00:00+00:00\t2026-03-01T12:00:00+00:00\t2026-03-01T12:00:00+00:00',
    't\t"2026-03-01\\u00e908"\t2026-03-01T08:00:00\t2026-03-01T08:00:00\t!',
    't\t"0001-01-01T00:00+00:00:01"\t0001-01-01T00:00:00+00:00:01\t0001-01-01T00:00:00+00:00:01\t!',
    't\t"9999-12-31T23:59-00:01"\t9999-12-31T23:59:00-00:01\t9999-12-31T23:59:00-00:01\t!',
    'o\t1\t0001-01-01\t0',
    'o\t3652059\t9999-12-31\t4',
]


def committed():
    with open(DATES, "rb") as f:
        return f.read()


class Dates(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertTrue(data.endswith(b"\n") and b"\r" not in data)
        lines = data.decode("ascii").splitlines()
        self.assertEqual(len(lines), LINES)
        self.assertEqual({line.split("\t")[0] for line in lines}, {"d", "t", "o"})
        self.assertEqual([row for row in BY_HAND if row not in set(lines)], [])

    def test_enough_is_taken_and_enough_refused(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        for kind, at, least in (("d", 2, 500), ("t", 2, 1000), ("t", 4, 400)):
            with self.subTest(kind=kind, at=at):
                refused = sum(row[at] == "!" for row in rows if row[0] == kind)
                self.assertGreater(refused, 500)
                self.assertGreater(sum(row[0] == kind for row in rows) - refused, least)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("dates")
        # assertTrue: a diff of two files this size says nothing a reader can use
        self.assertTrue(committed() == pycompat_data.data("dates"),
                        "run python3 tools/pycompat_data.py dates and commit what it writes")


if __name__ == "__main__":
    unittest.main()
