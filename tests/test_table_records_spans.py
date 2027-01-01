"""The table records_spans (tools/pycompat_tables/records_spans.py), which holds the Rust's medications list to server/'s.
It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_spans.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_spans.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsSpans(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_600_000)
        spans = [s for _, meds in rows("history") for m in meds for s in m["spans"]]
        for key in ("together", "still", "until", "over", "one_day", "seen", "lead", "twin"):
            self.assertTrue(any(key in s for s in spans), key)
        self.assertTrue(any("ended" in m for _, meds in rows("history") for m in meds))

    def test_a_few_written_by_hand(self):
        stops = [meds[0]["stop"] for args, meds in rows("history")[:3]]
        self.assertEqual(stops, ["2026-11-15", "2026-01-01", "2026-11-14"])
        said = {args[0]: both for args, both in rows("status")}
        self.assertEqual(said["Active - on hold"], [True, False])
        self.assertEqual(said["still taking"], [False, False])
        self.assertEqual(said["Terminated"], [True, False])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_spans")
        self.assertTrue(committed() == pycompat_data.data("records_spans"),
                        "run python3 tools/pycompat_data.py records_spans and commit what it writes")


if __name__ == "__main__":
    unittest.main()
