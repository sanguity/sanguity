"""The table xml_expat (tools/pycompat_tables/xml_expat.py), which holds the XML reader in crates/records to what
expat gives. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong
the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_xml_expat.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "xml_expat.tsv")
LINES = 3179

DOCUMENTS = [   # (mode, document, what expat gives)
    ("refuse", "<a><b></a>",
     {"events": [["S", "a", [], 0], ["S", "b", [], 3]], "end": "mismatched tag: line 1, column 8"}),
    ("refuse", "", {"events": [], "end": "no element found: line 1, column 0"}),
    ("refuse", "<a/><b/>",
     {"events": [["S", "a", [], 0], ["E", "a", 4]], "end": "junk after document element: line 1, column 4"}),
    ("refuse", "<a>&nbsp;</a>", {"events": [["S", "a", [], 0]], "end": "undefined entity: line 1, column 3"}),
    ("refuse", "<!DOCTYPE a><a/>", {"events": [], "end": "declared"}),
    ("subset", "<!DOCTYPE a><a/>", {"events": [["S", "a", [], 12], ["E", "a", 16]], "end": "ok"}),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class XmlExpat(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(mode, doc): said for kind, mode, both in (r for r in rows if r[0] == "doc")
                 for doc, said in [json.loads(both)]}
        for mode, doc, said in DOCUMENTS:
            with self.subTest(doc=doc, mode=mode):
                self.assertEqual(found.get((json.dumps(mode), doc)), said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("xml_expat")
        self.assertTrue(committed() == pycompat_data.data("xml_expat"),
                        "xml_expat.tsv isn't what `python3 tools/pycompat_data.py xml_expat` writes")


if __name__ == "__main__":
    unittest.main()
