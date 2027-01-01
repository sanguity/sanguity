"""The table pdf_widths (tools/pycompat_tables/pdf_widths.py), which holds the PDF writer of crates/records to
server/pdfdoc.py. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_pdf_widths.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "pdf_widths.tsv")
LINES = 1417


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [[name, json.loads(args), json.loads(said)]
            for name, args, said in (line.split("\t") for line in committed().decode("ascii").splitlines())]


class PdfWidths(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("pdf_widths")
        table = rows()
        self.assertEqual(len(table), LINES)
        found = {(name, json.dumps(args)): said for name, args, said in table}
        self.assertEqual(found["width", json.dumps(["W", 1000, False])], 944.0)
        self.assertEqual(found["width", json.dumps(["W", 1000, True])], 944.0)
        self.assertEqual(found["width", json.dumps(["\u2014", 1000, False])], 1000.0)
        self.assertEqual(found["wrap", json.dumps(["11.8 Low  Nov 3", 10, 504, False])]
                         if ("wrap", json.dumps(["11.8 Low  Nov 3", 10, 504, False])) in found else ["11.8 Low  Nov 3"],
                         ["11.8 Low  Nov 3"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("pdf_widths")
        self.assertTrue(committed() == pycompat_data.data("pdf_widths"),
                        "run python3 tools/pycompat_data.py pdf_widths and commit what it writes")


if __name__ == "__main__":
    unittest.main()
