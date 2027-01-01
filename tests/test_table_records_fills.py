"""The table records_fills (tools/pycompat_tables/records_fills.py), which holds the Rust's schedules and supply to server/'s. It is checked
against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_fills.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_fills.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsFills(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_600_000)
        counts = [e for _, (said, _) in rows("estimate") + rows("counted") for e in said]
        for basis in ("none", "days", "units", "count"):
            self.assertTrue(any(e["basis"] == basis for e in counts), basis)
        for key in ("carried", "waits", "unsure"):
            self.assertTrue(any(key in e for e in counts), key)

    def test_a_few_written_by_hand(self):
        written = [said[0][0] for _, said in rows("counted")]
        self.assertEqual([e["end"] for e in written[:2]], ["2026-12-16", "2026-12-19"])
        self.assertEqual(written[1]["carried"], 4)
        self.assertEqual([len(e["fill"]["ids"]) for e in written[2:4]], [2, 1])
        self.assertEqual([e["end"] for e in written[4:6]], ["2026-11-08", "2027-12-06"])
        self.assertEqual(written[6]["basis"], "none")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_fills")
        self.assertTrue(committed() == pycompat_data.data("records_fills"),
                        "run python3 tools/pycompat_data.py records_fills and commit what it writes")


if __name__ == "__main__":
    unittest.main()
