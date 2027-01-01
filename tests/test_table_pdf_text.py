"""The table pdf_text (tools/pycompat_tables/pdf_text.py), which holds the PDF writer of crates/records to
server/pdfdoc.py. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_pdf_text.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "pdf_text.tsv")
LINES = 591


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [[name, json.loads(args), json.loads(said)]
            for name, args, said in (line.split("\t") for line in committed().decode("ascii").splitlines())]


class PdfText(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("pdf_text")
        table = rows()
        self.assertEqual(len(table), LINES)
        found = {args[0]: said for name, args, said in table if name == "text"}
        self.assertEqual(found["5\u2153"], ["5 1/3", []])
        self.assertEqual(found["10\u2079"], ["10^9", []])
        self.assertEqual(found["\u0101\u0141\u0142"], ["a??", [["\u0101", "a"], ["\u0141", "?"], ["\u0142", "?"]]])
        self.assertEqual([name for name, _, _ in table].count("every"), 1)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("pdf_text")
        self.assertTrue(committed() == pycompat_data.data("pdf_text"),
                        "run python3 tools/pycompat_data.py pdf_text and commit what it writes")


if __name__ == "__main__":
    unittest.main()
