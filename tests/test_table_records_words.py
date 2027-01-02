"""The table records_words (tools/pycompat_tables/records_words.py), which holds the Rust to how server/plainwords.py puts texts plainly. It is
checked against what is written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_words.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_words.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def lines():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


class RecordsWords(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        written = {(kind, given): json.loads(got) for kind, given, got in lines()}
        self.assertEqual(written[("plain", '["<p>a</p> 1 < 2", false]')], "a\n1 < 2")
        self.assertEqual(written[("time", '"00:00"')], "12:00\u00a0AM")
        self.assertEqual(written[("day", '"2026-12-23"')], "Dec 23, 2026")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_words")
        self.assertTrue(committed() == pycompat_data.data("records_words"),
                        "run python3 tools/pycompat_data.py records_words and commit what it writes")


if __name__ == "__main__":
    unittest.main()
