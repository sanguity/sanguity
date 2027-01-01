"""The table ccda_sections (tools/pycompat_tables/ccda_sections.py), which holds the C-CDA reader of crates/records to
the server's. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong
the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_ccda_sections.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "ccda_sections.tsv")
LINES = 246


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class CcdaSections(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        fixtures = {json.loads(args)[0][0]: json.loads(said) for name, args, said in rows if name == "fixture"}
        family = fixtures["family/family-ccda.xml"]["data"]["familyHistory"]
        self.assertIn("Maternal grandmother", [r["relation"] for r in family])
        lists = [json.loads(said) for name, _, said in rows if name == "lists"]
        self.assertIn(["med", None, "metformin", "2026-01-01"], lists[0]["withdrawn"])
        self.assertEqual(lists[0]["undated"], ["Metformin"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("ccda_sections")
        self.assertTrue(committed() == pycompat_data.data("ccda_sections"),
                        "ccda_sections.tsv isn't what `python3 tools/pycompat_data.py ccda_sections` writes")


if __name__ == "__main__":
    unittest.main()
