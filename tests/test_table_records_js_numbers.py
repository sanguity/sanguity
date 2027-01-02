"""The table records_js_numbers (tools/pycompat_tables/records_js_numbers.py), which holds the Rust that draws the
charts to how server/series.py writes numbers and reads times. It is checked against answers written down here, and must
be byte for byte what the tool writes.

  python3 tests/test_table_records_js_numbers.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_js_numbers.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def cases():
    return {(kind, given): json.loads(got) for kind, given, got in
            (line.split("\t") for line in committed().decode("ascii").splitlines())}


class RecordsJsNumbers(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        written = cases()
        self.assertEqual(written[("js", '"5.0"')], "5")
        self.assertEqual(written[("js", '"1e-07"')], "1e-7")
        self.assertEqual(written[("fixed", '["112.5", 0]')], "113")
        self.assertEqual(written[("short", '"112.5"')], "113")
        self.assertEqual(written[("instant", '["UTC", "2026"]')], [1767225600000, "2026-01-01"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_js_numbers")
        self.assertTrue(committed() == pycompat_data.data("records_js_numbers"),
                        "run python3 tools/pycompat_data.py records_js_numbers and commit what it writes")


if __name__ == "__main__":
    unittest.main()
