"""The table epic (tools/pycompat_tables/epic.py), which holds the MyChart importer of crates/records to the server's.
It is checked against values written down here, so a short or wrong file fails even if its maker is wrong the same way;
and it must be byte for byte what the tool writes.

  python3 tests/test_table_epic.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "epic.tsv")
LINES = 281


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Epic(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        said = [json.loads(said) for name, _, said in rows if name == "hand"]
        sodium = said[0]["data"]["labs"]
        self.assertEqual([s["name"] for s in sodium], ["Sodium (External)", "Sodium, Blood"])   # (their units differ)
        self.assertEqual(sodium[1]["key"], "loinc:2951-2|mEq/L")
        words = [w for answer in said for _, w in answer.get("warnings", [])]
        self.assertTrue(any(w.startswith("The zips in ") or w.startswith("Left out of the current medicines")
                            for w in words))
        refused = [answer["refused"] for answer in said if "refused" in answer]
        self.assertTrue(any(r.startswith("This doesn't look like an Epic MyChart export") for r in refused))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("epic")
        self.assertTrue(committed() == pycompat_data.data("epic"),
                        "epic.tsv isn't what `python3 tools/pycompat_data.py epic` writes")


if __name__ == "__main__":
    unittest.main()
