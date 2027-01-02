"""The table records_prep (tools/pycompat_tables/records_prep.py), which holds visit prep's appointment identifier in
crates/records to what the server's own code gives. It is checked against values written down here, so a short or wrong
file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_prep.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_prep.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsPrep(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_prep")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), 817)
        said = {given: json.loads(out) for _, given, out in rows}
        self.assertEqual(said["{}"], "upcoming|None|None|None")
        self.assertEqual(said['{"key": ""}'], "upcoming|None|None|None")
        self.assertEqual(said['{"key": "readers:appt-1"}'], "upcoming|readers:appt-1")
        self.assertEqual(said['{"title": ""}'], "upcoming|None||None")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_prep")
        self.assertTrue(committed() == pycompat_data.data("records_prep"),
                        "run python3 tools/pycompat_data.py records_prep and commit what it writes")


if __name__ == "__main__":
    unittest.main()
