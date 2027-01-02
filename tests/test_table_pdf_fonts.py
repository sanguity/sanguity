"""The table pdf_fonts (tools/pycompat_tables/pdf_fonts.py), which holds the fonts the Rust knows to pypdf's, and the
Rust that module writes them into. The table is checked against values written down here, so a short or wrong file fails
even if its maker is wrong the same way; and both files must be byte for byte what the tool writes.

  python3 tests/test_table_pdf_fonts.py
"""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data
from pycompat_tables import pdf_fonts

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "pdf_fonts.tsv")
LINES = 33

COUNTS = [   # (set, how many entries it has)
    ("encoding /WinAnsiEncoding", "256"),
    ("encoding /MacRomanEncoding", "256"),
    ("glyphs", "17404"),
    ("core Helvetica 32", "315"),
    ("core Courier 33", "315"),
    ("core ZapfDingbats 4", "201"),
]


def committed(path):
    with open(path, "rb") as f:
        return f.read()


class PdfFonts(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed(TABLE).decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {name: count for name, count, _ in rows}
        for name, count in COUNTS:
            with self.subTest(name):
                self.assertEqual(found.get(name), count)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("pdf_fonts")
        self.assertTrue(committed(TABLE) == pycompat_data.data("pdf_fonts"),
                        "pdf_fonts.tsv isn't what `python3 tools/pycompat_data.py pdf_fonts` writes")

    def test_the_committed_rust_is_what_the_tool_writes(self):
        pycompat_data.require("pdf_fonts")
        self.assertTrue(committed(pdf_fonts.SOURCE) == pdf_fonts.source().encode("ascii"),
                        "tables.rs isn't what `python3 tools/pycompat_tables/pdf_fonts.py` writes")


if __name__ == "__main__":
    unittest.main()
