"""The table records_series (tools/pycompat_tables/records_series.py), which holds the Rust that draws the charts to the
charts server/series.py draws of made-up pages. It is checked for the rules its pages reach, and must be byte for byte
what the tool writes.

  python3 tests/test_table_records_series.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_series.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def pages():
    return [[json.loads(x) for x in line.split("\t")] for line in committed().decode("ascii").splitlines()]


class RecordsSeries(unittest.TestCase):
    def test_the_pages_reach_the_rules(self):
        written = pages()
        drawn = [s for _, series in written for s in series]
        points = [p for s in drawn for p in s["points"]]
        self.assertGreater(len(points), 200)
        for field in ("new", "hidden", "moved", "critical", "reported", "range_said", "flag", "place"):
            self.assertTrue(any(p[field] for p in points), field)
        self.assertTrue(any(len(p["copies"]) > 1 for p in points))
        self.assertTrue(any(len(s["labs"]) > 1 for s in drawn))
        self.assertTrue(any("(same result)" in p["source"] for p in points))
        self.assertTrue(any(t["unknown"] for s in drawn for t in s["texts"]))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_series")
        self.assertTrue(committed() == pycompat_data.data("records_series"),
                        "run python3 tools/pycompat_data.py records_series and commit what it writes")


if __name__ == "__main__":
    unittest.main()
