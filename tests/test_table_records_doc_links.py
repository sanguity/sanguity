"""The table records_doc_links (tools/pycompat_tables/records_doc_links.py), which holds the Rust's stored reference of a link and its hash to server/'s.
It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_doc_links.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_doc_links.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsDocLinks(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 600_000)
        self.assertGreater(len(rows("canon")), 1500)
    def test_a_few_written_by_hand(self):
        canon = {json.dumps(args[0], sort_keys=True): said for args, said in rows("canon")}
        self.assertEqual(canon['{"id": 7, "type": "bill"}'][0], '{"id":7,"type":"bill"}')
        self.assertEqual(len(canon['{"id": 7, "type": "bill"}'][1]), 32)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_doc_links")
        self.assertTrue(committed() == pycompat_data.data("records_doc_links"),
                        "run python3 tools/pycompat_data.py records_doc_links and commit what it writes")


if __name__ == "__main__":
    unittest.main()
