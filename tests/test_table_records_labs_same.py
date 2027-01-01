"""The table records_labs_same (tools/pycompat_tables/records_labs_same.py), which holds the Rust's rule for one result
from two sources, and what is made of it, to server/'s. It is checked against values written down here, and must be byte
for byte what the tool writes.

  python3 tests/test_table_records_labs_same.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_labs_same.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsLabsSame(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 2_500_000)
        self.assertEqual(len(rows("match")), 1200)
        self.assertGreater(sum(said for _, said in rows("match")), 100)
        self.assertGreater(sum(said for _, said in rows("words")), 100)
        self.assertGreater(sum(any(a["found"] and a["same"] for a in said.get("same", [])) for _, said in rows("apply")), 60)
        self.assertGreater(sum(bool(said.get("possible")) for _, said in rows("apply")), 60)
        marks = [m for _, said in rows("marks") for s in said["labs"] for m in s.get("txtFlags", {}).values()]
        for key in ("flag", "unknown", "other", "rangeUnknown"):
            self.assertGreater(sum(key in m for m in marks), 20, key)

    def test_a_few_written_by_hand(self):
        said = {tuple(args[0]): out for args, out in rows("words")}
        self.assertFalse(said[("Color", "Yellow", "", "Yellow, Straw")])
        self.assertTrue(said[("HIV", "Detected", "", "Not Detected")])
        self.assertTrue(said[("ANA", "1:160", "", "Negative at 1:40")])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_labs_same")
        self.assertTrue(committed() == pycompat_data.data("records_labs_same"),
                        "run python3 tools/pycompat_data.py records_labs_same and commit what it writes")


if __name__ == "__main__":
    unittest.main()
