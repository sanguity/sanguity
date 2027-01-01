"""The table records_lab_names (tools/pycompat_tables/records_lab_names.py), which holds the Rust's filing, grouping,
suggesting and naming of lab series to server/'s. It is checked against values written down here, and must be byte for
byte what the tool writes.

  python3 tests/test_table_records_lab_names.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_lab_names.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsLabNames(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 2_000_000)
        self.assertEqual(len(rows("pair")), 3002)
        self.assertGreater(sum(bool(said) for _, said in rows("suggest")), 200)
        self.assertGreater(sum(bool(said[1]) for _, said in rows("filed")), 50)

    def test_a_few_written_by_hand(self):
        (_, watch), = rows("watch")
        self.assertIn("Heart rate", watch)
        self.assertIn("Body weight", watch)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_lab_names")
        self.assertTrue(committed() == pycompat_data.data("records_lab_names"),
                        "run python3 tools/pycompat_data.py records_lab_names and commit what it writes")


if __name__ == "__main__":
    unittest.main()
