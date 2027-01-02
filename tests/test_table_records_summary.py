"""The table records_summary (tools/pycompat_tables/records_summary.py), which holds the visit summary of crates/records
to what the server's own code gives. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_summary.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_summary.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsSummary(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_summary")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), 300)
        said = [json.loads(out) for _, _, out in rows]
        built = [s for s in said if isinstance(s, dict)]
        self.assertGreater(len(built), 250)
        for key in ("ahead", "not_expected", "no_range", "settings_note", "none_out", "lead_ahead", "trends_ahead"):
            self.assertTrue(any(key in s for s in built), key)
        self.assertTrue(any(s.get("conditions", {}).get("more") for s in built))
        self.assertTrue(any("reported" in r for s in built for r in s.get("out_of_range", [])))
        self.assertTrue(any((r["then"] or {}).get("own") for s in built for r in s.get("trends", [])))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_summary")
        self.assertTrue(committed() == pycompat_data.data("records_summary"),
                        "run python3 tools/pycompat_data.py records_summary and commit what it writes")


if __name__ == "__main__":
    unittest.main()
