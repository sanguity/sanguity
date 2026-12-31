"""The table lab_date (tools/pycompat_tables/lab_date.py), which holds the Rust reading of a spreadsheet's dates to
server/importers/csv_labs.py. It is checked against readings written down here, and must be byte for byte what the tool
writes.

  python3 tests/test_table_lab_date.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "lab_date.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [[json.loads(part) for part in line.split("\t")] for line in committed().decode("ascii").splitlines()]


class LabDate(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertEqual({row[0] for row in rows()}, {"p", "t", "o", "r", "g", "e"})
        for kind, least in (("p", 2500), ("t", 2500), ("o", 250), ("r", 250), ("g", 40), ("e", 18)):
            self.assertGreater(sum(row[0] == kind for row in rows()), least - 1, kind)

    def test_readings_written_by_hand(self):
        stamps = {(row[1], row[2]): row[4] for row in rows() if row[0] == "t" and row[3] == {}}
        self.assertEqual(stamps["20250314 0830", ""], "2025-03-14T08:30:00")
        self.assertIsNone(stamps["2025-03-14 0830", ""])
        self.assertEqual(stamps["14 March 2025", "2:30 PM"], "2025-03-14T14:30:00")
        parts = {row[1]: row[2] for row in rows() if row[0] == "p"}
        self.assertEqual(parts["3/4/69"], ["either", 3, 4, 2069, "/", ""])
        self.assertEqual(parts["3/4/70"], ["either", 3, 4, 1970, "/", ""])
        self.assertEqual(parts["3/4/0069"], ["either", 3, 4, 2069, "/", ""])
        self.assertEqual(parts["Mar 14 0069"], ["ymd", 69, 3, 14, ""])
        dots = [row for row in rows() if row[0] == "r" and row[1] == [["3.4.2025"]] and row[2] is None]
        self.assertEqual({row[3] for row in dots}, {None, "month first", "day first"})
        self.assertEqual([row[4] for row in dots], [{".": True}] * 3)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("lab_date"),
                        "run python3 tools/pycompat_data.py lab_date and commit what it writes")


if __name__ == "__main__":
    unittest.main()
