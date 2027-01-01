"""The table records_doc_suggest (tools/pycompat_tables/records_doc_suggest.py), which holds the Rust's suggestions from a document's text to server/'s.
It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_doc_suggest.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_doc_suggest.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsDocSuggest(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 600_000)
        self.assertGreater(len(rows("date")), 400)
        self.assertGreater(len(rows("provider")), 250)
        self.assertGreater(len(rows("title")), 900)
        self.assertGreater(len(rows("suggest")), 180)
        self.assertGreater(len(rows("names")), 90)
    def test_a_few_written_by_hand(self):
        dates = {args[0]: said for args, said in rows("date")}
        self.assertEqual(dates["March 1, 2026"], "2026-03-01")
        self.assertEqual(dates["DOB 1/2/1990"], None)
        self.assertEqual(dates["2027-01-01"], None)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_doc_suggest")
        self.assertTrue(committed() == pycompat_data.data("records_doc_suggest"),
                        "run python3 tools/pycompat_data.py records_doc_suggest and commit what it writes")


if __name__ == "__main__":
    unittest.main()
