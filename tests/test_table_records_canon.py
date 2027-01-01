"""The table records_canon (tools/pycompat_tables/records_canon.py), which holds the Rust tests' hashes of a large layer
to tools/recorder/record.py's. It is checked against values written down here, and must be byte for byte what the tool
writes.

  python3 tests/test_table_records_canon.py
"""
import hashlib, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_canon.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [[json.loads(part) for part in line.split("\t")] for line in committed().decode("ascii").splitlines()]


class RecordsCanon(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertEqual({len(row) for row in rows()}, {3})
        self.assertTrue(any(random for random, _, _ in rows()))

    def test_a_value_written_by_hand(self):
        written = json.loads(next(w for r, value, w in rows() if value == "[1, 2]"))
        self.assertEqual(list(written["summarised"]), ["value"])
        self.assertEqual(written["summarised"]["value"]["count"], 2)
        self.assertEqual(written["sha256"], hashlib.sha256(b"[\n 1,\n 2\n]\n").hexdigest())
        self.assertEqual(written["random"], [])

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("records_canon"),
                        "run python3 tools/pycompat_data.py records_canon and commit what it writes")


if __name__ == "__main__":
    unittest.main()
