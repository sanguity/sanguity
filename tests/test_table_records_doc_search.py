"""The table records_doc_search (tools/pycompat_tables/records_doc_search.py), which holds the Rust's searching, download names and saved views to server/'s.
It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_doc_search.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_doc_search.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsDocSearch(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 800_000)
        self.assertGreater(len(rows("flat")), 150)
        self.assertGreater(len(rows("snippet")), 180)
        self.assertGreater(len(rows("file")), 100)
        self.assertGreater(len(rows("state")), 100)
        self.assertGreater(len(rows("views")), 300)
    def test_a_few_written_by_hand(self):
        flat = {args[0]: said for args, said in rows("flat")}
        self.assertEqual(flat["a\n\n b"], "a b")
        self.assertEqual(flat["e\u0301"], "e")
        views = [said for args, said in rows("views")]
        self.assertIn(["no", "Saved views are a list."], views)
        self.assertIn(["ok", []], views)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_doc_search")
        self.assertTrue(committed() == pycompat_data.data("records_doc_search"),
                        "run python3 tools/pycompat_data.py records_doc_search and commit what it writes")


if __name__ == "__main__":
    unittest.main()
