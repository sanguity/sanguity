"""The table records_review_labs (tools/pycompat_tables/records_review_labs.py), which holds the Rust's review of an upload's lab
names and units to server/'s. It is checked against what is written down here, and must be byte for byte what the tool
writes.

  python3 tests/test_table_records_review_labs.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_review_labs.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [(json.loads(args), json.loads(said)) for _, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines())]


class RecordsReviewLabs(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_000_000)
        self.assertGreater(sum(bool(said["unit"]["asked"]) for _, said in rows()), 15)
        self.assertGreater(sum(bool(said["lab"]["listed"]) for _, said in rows()), 20)

    def test_a_long_bracket_of_the_series_own_unit_is_asked_as_a_split(self):
        for case, said in rows()[:2]:
            self.assertGreater(len(case["data"]["labs"][0]["name"]), 40)
            self.assertEqual([e["kind"] for e in said["unit"]["asked"]], ["split"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_review_labs")
        self.assertTrue(committed() == pycompat_data.data("records_review_labs"),
                        "run python3 tools/pycompat_data.py records_review_labs and commit what it writes")


if __name__ == "__main__":
    unittest.main()
