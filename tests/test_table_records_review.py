"""The table records_review (tools/pycompat_tables/records_review.py), which holds the review of an upload in
crates/records to server/preview.py. It is checked against what is written down here, so a short or wrong file fails
even if its maker is wrong the same way; and its lines must be what the tool writes.

  python3 tests/test_table_records_review.py
"""
import gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_review.tsv.gz")
LINES = 442


def committed():
    with gzip.open(TABLE, "rb") as f:
        return f.read()


class RecordsReview(unittest.TestCase):
    def test_the_committed_table(self):
        self.assertLess(os.path.getsize(TABLE), 1 << 20)
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        said = [json.loads(said) for name, asked, said in rows if name == "review"]
        self.assertEqual(len(said), LINES)
        # every kind of answer is held to somewhere
        for found in ("points", "copies", "updates", "older", "placed", "known", "rows", "series"):
            with self.subTest(found):
                self.assertTrue(any(s["find"][found] or s["keep"][found] for s in said))
        for answer in ("possible", "held", "withdrawn", "dated", "updates", "changes"):
            with self.subTest(answer):
                self.assertTrue(any(s[answer] for s in said))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_review")
        self.assertTrue(committed() == pycompat_data.data("records_review"),
                        "records_review.tsv.gz isn't what `python3 tools/pycompat_data.py records_review` writes")


if __name__ == "__main__":
    unittest.main()
