"""The table records_presets (tools/pycompat_tables/records_presets.py), which holds the Rust to the conditions server/presets.py suggests. It is
checked against what is written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_presets.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_presets.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def lines():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


class RecordsPresets(unittest.TestCase):
    def test_the_lists_reach_the_rules(self):
        written = [[json.loads(x) for x in line] for line in lines()]
        suggested = {s["id"] for _, got in written for s in got}
        self.assertGreater(len(suggested), 20)
        self.assertTrue(any(not got for _, got in written))
        self.assertTrue(any(len(got) > 1 for _, got in written))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_presets")
        self.assertTrue(committed() == pycompat_data.data("records_presets"),
                        "run python3 tools/pycompat_data.py records_presets and commit what it writes")


if __name__ == "__main__":
    unittest.main()
