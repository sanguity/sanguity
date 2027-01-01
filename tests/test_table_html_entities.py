"""The table html_entities (tools/pycompat_tables/html_entities.py), which holds the HTML reading in crates/records to
the server's, and the names that module writes into the Rust. The table is checked against values written down here, so
a short or wrong file fails even if its maker is wrong the same way; and both files must be byte for byte what the tool
writes.

  python3 tests/test_table_html_entities.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data
from pycompat_tables import html_entities

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "html_entities.tsv")
LINES = 3616

SPECIAL = [   # (function, argument, what the server gives)
    ("unescape", "&#x80;", "\u20ac"),
    ("unescape", "&notit;", "\u00acit;"),
    ("unescape", "&#0;", "\ufffd"),
    ("unescape", "&amp", "&"),
    ("strip", "<b>a</b>", " a "),
    ("strip", "\xa0a\xa0", " a "),
]


def committed(path):
    with open(path, "rb") as f:
        return f.read()


class HtmlEntities(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed(TABLE).decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, text): json.loads(said) for name, text, said in rows}
        for name, text, said in SPECIAL:
            row = (name, json.dumps(text))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("html_entities")
        self.assertTrue(committed(TABLE) == pycompat_data.data("html_entities"),
                        "html_entities.tsv isn't what `python3 tools/pycompat_data.py html_entities` writes")

    def test_the_committed_names_are_what_the_tool_writes(self):
        self.assertTrue(committed(html_entities.SOURCE) == html_entities.source().encode("ascii"),
                        "entities.rs isn't what `python3 tools/pycompat_tables/html_entities.py` writes")


if __name__ == "__main__":
    unittest.main()
