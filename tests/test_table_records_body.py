"""The table records_body (tools/pycompat_tables/records_body.py), which holds Body and activity, cycle and the measures
of crates/records to what the server's own code gives. It is checked against values written down here, so a short or wrong
file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_body.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_body.tsv")
# the made-up scenes of each kind and those at the edges of the rules
LINES = {"merge": 50 + 3, "stack": 50 + 1, "load": 120 + 30 + 13, "zones": 40 + 4, "measures": 80 + 74, "cycle": 80 + 4,
         "sections": 1}


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsBody(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_body")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(collections.Counter(name for name, _, _ in rows), LINES)
        said = {name: [json.loads(out) for n, _, out in rows if n == name] for name in LINES}
        self.assertEqual(said["sections"][0][0][:2], ["home_bp", "Blood pressure at home"])
        self.assertTrue(any(s == "unreadable" for s in said["cycle"]))
        self.assertTrue(any(s != "unreadable" and s["export"] for s in said["cycle"]))
        self.assertTrue(any(s["lacks"] for s in said["load"]))
        self.assertTrue(any(k == "bmi" and b["rows"] for s in said["measures"] for k, b in s["blocks"]))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_body")
        self.assertTrue(committed() == pycompat_data.data("records_body"),
                        "run python3 tools/pycompat_data.py records_body and commit what it writes")


if __name__ == "__main__":
    unittest.main()
