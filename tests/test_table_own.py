"""The table own (tools/pycompat_tables/own.py), which holds crates/records' importer of Sanguity's own data to what the
server does. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong
the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_own.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "own.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Own(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        said = [json.loads(what) for _, _, what in rows]
        self.assertEqual(len(rows), 54)
        self.assertEqual([s["detect"] for s in said[:3]], [1.0, 0.9, 1.0])
        self.assertEqual(said[4]["refused"], "There's no data.json in this upload.")
        self.assertEqual(sum("refused" in s for s in said), 26)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("own")
        self.assertTrue(committed() == pycompat_data.data("own"),
                        "own.tsv isn't what `python3 tools/pycompat_data.py own` writes")


if __name__ == "__main__":
    unittest.main()
