"""The table scan_labs (tools/pycompat_tables/scan_labs.py), which holds the Rust's reading of a scanned lab report to
0.4.2's. It is checked on its own, against values written down here, and it must be byte for byte what the tool writes.

  python3 tests/test_table_scan_labs.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "scan_labs.tsv")


def rows():
    with open(TABLE, "rb") as f:
        return [(name.decode(), json.loads(given), json.loads(said))
                for name, given, said in (line.split(b"\t") for line in f.read().splitlines())]


class ScanLabs(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("scan_labs")
        with open(TABLE, "rb") as f:
            self.assertTrue(f.read() == pycompat_data.data("scan_labs"),
                            "run python3 tools/pycompat_data.py scan_labs and commit what it writes")

    def test_each_mark_and_each_reason_is_there(self):
        read = [said["scan"] for name, _, said in rows() if name == "parse" and "scan" in said]
        marks = {c["code"] for scan in read for row in scan["rows"] for c in row["checks"]}
        self.assertEqual(marks, {"unsure", "tenfold", "decimals", "flag", "norange", "glued", "stray"})
        why = {u["why"]["code"] for scan in read for u in scan["unread"]}
        self.assertEqual(why, {"not_result", "not_number", "no_table", "panel_digits", "panel_empty", "undated",
                               "outside_table"})

    def test_records_are_built_and_refused_and_shapes_are_both(self):
        built = [said for name, _, said in rows() if name == "rebuild"]
        self.assertTrue(any(isinstance(s, list) for s in built) and any(isinstance(s, dict) for s in built))
        noted = [d for s in built if isinstance(s, list) for d in s[0]["details"].values() if "fixed" in d]
        self.assertTrue(noted)
        self.assertEqual({said for name, _, said in rows() if name == "ok"}, {True, False})


if __name__ == "__main__":
    unittest.main()
