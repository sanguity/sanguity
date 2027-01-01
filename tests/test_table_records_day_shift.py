"""The table records_day_shift (tools/pycompat_tables/records_day_shift.py), which holds how the Rust moves a time by
whole days to server/edits.py. It is checked against values written down here, and must be byte for byte what the tool
writes.

  python3 tests/test_table_records_day_shift.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_day_shift.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsDayShift(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 500_000)
        self.assertEqual(len(rows("shift")), 1500)
        self.assertGreater(sum(isinstance(said, list) for _, said in rows("shift")), 300)
        self.assertGreater(sum(said is None for _, said in rows("shifted")), 50)

    def test_a_few_written_by_hand(self):
        said = {tuple(args): out for args, out in rows("shifted")}
        self.assertEqual(said[("2026-03-08T03:00:00Z", -1, 0)], "2026-03-07T03:00:00Z")
        self.assertIsNone(said[("9999-12-31", 1, 0)])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_day_shift")
        self.assertTrue(committed() == pycompat_data.data("records_day_shift"),
                        "run python3 tools/pycompat_data.py records_day_shift and commit what it writes")


if __name__ == "__main__":
    unittest.main()
