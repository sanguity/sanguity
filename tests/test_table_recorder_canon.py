"""The table recorder_canon (tools/pycompat_tables/recorder_canon.py), which holds the Rust writer of the recorder's
canonical form to tools/recorder/canon.py. It is checked against values written down here, and must be byte for byte
what the tool writes.

  python3 tests/test_table_recorder_canon.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "recorder_canon.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [[json.loads(part) for part in line.split("\t")] for line in committed().decode("ascii").splitlines()]


class RecorderCanon(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertEqual({len(row) for row in rows()}, {3})
        self.assertEqual({row[0] for row in rows()}, {"value", "set", "check", "notread", "refused"})
        inputs = {row[1] for row in rows() if row[0] == "value"}
        for value in ("-0.0", "1e+16", "[]", "{}", '"\\u007f"', '"\\ud83d\\ude00"', '"~x"'):
            self.assertIn(value, inputs)

    def test_a_few_values_written_by_hand(self):
        written = {(row[0], row[1]): row[2] for row in rows()}
        self.assertEqual(written["value", '"\\u007f"'], '"\\u007f"\n')
        self.assertEqual(written["value", "Infinity"], '{\n "~float": "inf"\n}\n')
        self.assertEqual(written["value", '"~x"'], '"~x"\n')
        self.assertEqual(written["check", '""'], '{\n "~check": ""\n}\n')

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("recorder_canon"),
                        "run python3 tools/pycompat_data.py recorder_canon and commit what it writes")


if __name__ == "__main__":
    unittest.main()
