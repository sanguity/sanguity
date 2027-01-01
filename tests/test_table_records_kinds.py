"""The table records_kinds (tools/pycompat_tables/records_kinds.py), which holds the Rust's reading of stored values, its
tidied visits and its putting together of imports' lists to server/'s. It is checked against values written down here,
and must be byte for byte what the tool writes.

  python3 tests/test_table_records_kinds.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_kinds.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsKinds(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 3_000_000)
        self.assertGreater(len(rows("read")), 400)
        self.assertGreater(sum(said[0] for _, said in rows("tidy")), 100)

    def test_a_few_written_by_hand(self):
        shown = {(event["k"], json.dumps(detail)): said for (event, detail), said in rows("shown")}
        self.assertEqual(shown["note", "null"], [{"k": "study"}, None])
        self.assertEqual(shown["lab", "{}"], [{"k": "lab"}, {"ids": []}])
        metas = [said for _, said in rows("meta")]
        self.assertEqual(metas[0][0]["source"], "5")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_kinds")
        self.assertTrue(committed() == pycompat_data.data("records_kinds"),
                        "run python3 tools/pycompat_data.py records_kinds and commit what it writes")


if __name__ == "__main__":
    unittest.main()
