"""The table pdf_docs (tools/pycompat_tables/pdf_docs.py), which holds the PDF writer of crates/records to
server/pdfdoc.py. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_pdf_docs.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "pdf_docs.tsv")
LINES = 43


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [[name, json.loads(args), json.loads(said)]
            for name, args, said in (line.split("\t") for line in committed().decode("ascii").splitlines())]


class PdfDocs(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("pdf_docs")
        table = rows()
        self.assertEqual(len(table), LINES)
        drawn = [said for name, _, said in table if name == "drawn"]
        self.assertEqual(len(drawn), 12)
        self.assertEqual(drawn[0][0][0], "%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        self.assertEqual(drawn[2][1]["pdfMore"], 9)
        refused = {said["refused"] for name, _, said in table if name == "jpegs" and "refused" in said}
        self.assertIn("no pages", refused)
        self.assertIn("a JPEG without a frame header", refused)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("pdf_docs")
        self.assertTrue(committed() == pycompat_data.data("pdf_docs"),
                        "run python3 tools/pycompat_data.py pdf_docs and commit what it writes")


if __name__ == "__main__":
    unittest.main()
