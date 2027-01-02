"""The table records_amounts (tools/pycompat_tables/records_amounts.py), which holds the Rust's schedules and supply to server/'s. It is checked
against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_amounts.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_amounts.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsAmounts(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_600_000)
        meds = [m for _, said in rows("lines") for m in said]
        for key in ("taken", "late", "skipped", "other"):
            self.assertTrue(any(m["counts"][key] for m in meds), key)
        self.assertTrue(any("stopped" in e for m in meds for e in m["ends"]))

    def test_a_few_written_by_hand(self):
        numbers = {args[0]: said for args, said in rows("number")}
        self.assertEqual([numbers[n] for n in (2.5, 0.00004, 1234.567, 1e-07)], ["2.5", "0.00004", "1234.567", "0.0000001"])
        qty = {args[0]: said for args, said in rows("qty")}
        self.assertEqual(qty["60 TAB"], [[60.0, "tablet"], "60 tab"])
        self.assertIsNone(qty["60"][0])
        # New York's 01:30 there twice, and the hour there never
        there = [d["t"] for args, said in rows("phone") if args[1] == "America/New_York" for d in said]
        self.assertEqual(there[:4], ["2026-11-01T01:30", "2026-11-01T01:30", "2026-03-08T01:59", "2026-03-08T03:00"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_amounts")
        self.assertTrue(committed() == pycompat_data.data("records_amounts"),
                        "run python3 tools/pycompat_data.py records_amounts and commit what it writes")


if __name__ == "__main__":
    unittest.main()
