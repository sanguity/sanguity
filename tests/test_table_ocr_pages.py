"""The table ocr_pages (tools/pycompat_tables/ocr_pages.py), which holds the Rust server's measuring of a picture, its
pages and its reading of Tesseract's answer to 0.4.2's. It is checked on its own, against values written down here, and it
must be byte for byte what the tool writes.

  python3 tests/test_table_ocr_pages.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "ocr_pages.tsv")


def rows(kind):
    with open(TABLE, encoding="ascii") as f:
        cells = [line.rstrip("\n").split("\t") for line in f]
    return [(bytes.fromhex(json.loads(given)), json.loads(said)) for name, given, said in cells if name == kind]


class OcrPages(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("ocr_pages")
        with open(TABLE, "rb") as f:
            self.assertTrue(f.read() == pycompat_data.data("ocr_pages"),
                            "run python3 tools/pycompat_data.py ocr_pages and commit what it writes")

    def test_each_kind_of_picture_and_each_refusal(self):
        found = rows("picture")
        self.assertEqual({s["one"] for _, s in found}, {"read", "unreadable", "too_big"})
        measured = {data[:2] for data, s in found if s["sizes"]}
        self.assertTrue({b"\xff\xd8", b"\x89P", b"GI", b"BM", b"RI", b"P4", b"P5", b"II", b"MM"} <= measured, measured)
        pages = [s["document"] for _, s in found if isinstance(s["document"], list)]
        self.assertIn([20, None, list(range(20))], pages)
        self.assertIn([None, "pages", list(range(20))], pages)   # 21 pages or more
        self.assertIn([None, None, [None]], pages)               # one page: none is asked for by number
        self.assertIn([[10000, 6000]], [s["sizes"] for _, s in found if s["one"] == "read"])
        self.assertIn([[10000, 6001]], [s["sizes"] for _, s in found if s["one"] == "too_big"])

    def test_words_kept_and_dropped(self):
        found = [said for _, said in rows("words")]
        self.assertIn([], found)
        words = [word for said in found for word in said]
        self.assertEqual(max(len(w[0]) for w in words), 200)
        self.assertTrue(any("\ufffd" in w[0] for w in words), "bytes that aren't UTF-8")
        self.assertTrue({0, 50, 100} <= {w[5] for w in words})


if __name__ == "__main__":
    unittest.main()
