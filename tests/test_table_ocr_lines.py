"""The table ocr_lines (tools/pycompat_tables/ocr_lines.py), which holds the Rust's rows of a scanned page to 0.4.2's
words() and lines(). It is checked on its own, against values written down here, and it must be byte for byte what the
tool writes.

  python3 tests/test_table_ocr_lines.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "ocr_lines.tsv")


def rows():
    with open(TABLE, "rb") as f:
        return [(name.decode(), json.loads(given), json.loads(said))
                for name, given, said in (line.split(b"\t") for line in f.read().splitlines())]


class OcrLines(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("ocr_lines")
        with open(TABLE, "rb") as f:
            self.assertTrue(f.read() == pycompat_data.data("ocr_lines"),
                            "run python3 tools/pycompat_data.py ocr_lines and commit what it writes")

    def test_both_functions_at_their_edges(self):
        words = [said for name, _, said in rows() if name == "words"]
        texts = [w["text"] for said in words for w in said or []]
        self.assertIn("abcde", texts)   # what a word's text is cleared of
        self.assertEqual(max(map(len, texts)), 200)
        self.assertIn([], words)
        pages = [said for name, _, said in rows() if name == "lines"]
        self.assertIn([], pages)
        self.assertGreater(len(pages), 60)
        gaps = max(len(row["text"]) for page in pages for row in page)
        self.assertGreater(gaps, 200)   # two words as far apart as a row is written


if __name__ == "__main__":
    unittest.main()
