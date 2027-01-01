"""The table records_doc_rules (tools/pycompat_tables/records_doc_rules.py), which holds the Rust's filing rules and catalogue changes to server/'s.
It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_doc_rules.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_doc_rules.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsDocRules(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 600_000)
        self.assertGreater(len(rows("match")), 200)
        self.assertGreater(len(rows("run")), 90)
        self.assertGreater(len(rows("check")), 140)
        self.assertGreater(len(rows("clean")), 200)
        self.assertGreater(len(rows("entry")), 90)
        self.assertGreater(len(rows("link")), 90)
    def test_a_few_written_by_hand(self):
        matches = [said for args, said in rows("match")]
        self.assertGreater(matches.count(True), 20)
        self.assertGreater(matches.count(False), 20)
        checked = [said[0] for args, said in rows("check")]
        self.assertGreater(checked.count("ok"), 10)
        self.assertGreater(checked.count("no"), 10)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_doc_rules")
        self.assertTrue(committed() == pycompat_data.data("records_doc_rules"),
                        "run python3 tools/pycompat_data.py records_doc_rules and commit what it writes")


if __name__ == "__main__":
    unittest.main()
