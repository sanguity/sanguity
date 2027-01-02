"""The table pdf_labs (tools/pycompat_tables/pdf_labs.py), which holds the lab report importer of crates/records to the
server's. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong the
same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_pdf_labs.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "pdf_labs.tsv")
LINES = 1044

SPECIAL = [   # (function, arguments, what the server gives)
    ("read", [[["a.pdf", "0000000000000001", "TooSlow"]], "server"],
     {"refused": "a.pdf took more than 30 seconds to read, so it was left out."}),
    ("read", [[["a.pdf", "0000000000000001", "Pages 41"]], "server"],
     {"refused": "a.pdf has 41 pages; lab reports of more than 40 pages aren't read."}),
    ("read", [[["a.pdf", "00000000000000aa", []]], "phone"],
     {"refused": "a.pdf has no text in it: it looks like a scan or a photo of a report, and Sanguity reads results "
                 "only from a PDF with text."}),
    ("status", ["CORRECTED FINAL"], "Corrected"),
    ("known", [[]], []),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class PdfLabs(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("pdf_labs")
        self.assertTrue(committed() == pycompat_data.data("pdf_labs"),
                        "pdf_labs.tsv isn't what `python3 tools/pycompat_data.py pdf_labs` writes")


if __name__ == "__main__":
    unittest.main()
