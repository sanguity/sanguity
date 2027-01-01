"""The table records_entries (tools/pycompat_tables/records_entries.py), which holds the Rust's medications with the
person's entries and changes, and its list of doses, to server/'s. It is checked against values written down here, and
must be byte for byte what the tool writes.

  python3 tests/test_table_records_entries.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_entries.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsEntries(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 2_000_000)
        meds = [m for _, said in rows("list") if said != "refused" for m in said[0]]
        for key in ("own", "change", "held", "listed", "ended"):
            self.assertTrue(any(key in m for m in meds), key)
        self.assertTrue(any(s.get("again") for m in meds for s in m["spans"]))
        read = [m for _, said in rows("reads") for m in said]
        self.assertEqual({m["stopped_since"] for m in read}, {True, False, None})
        self.assertTrue(any(m["gaps"] for m in read))

    def test_a_few_written_by_hand(self):
        self.assertEqual([said for _, said in rows("list")].count("refused"), 8)
        bare = {args[0]: said for args, said in rows("bare")}
        self.assertEqual(bare["(only) 5 mg"], "Medication")
        self.assertEqual(bare["VITAMIN B-12 100 MCG"], "VITAMIN B-12")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_entries")
        self.assertTrue(committed() == pycompat_data.data("records_entries"),
                        "run python3 tools/pycompat_data.py records_entries and commit what it writes")


if __name__ == "__main__":
    unittest.main()
