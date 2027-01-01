"""The table records_strengths (tools/pycompat_tables/records_strengths.py), which holds the Rust's reading of a title's
strengths to server/'s. It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_strengths.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_strengths.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsStrengths(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 600_000)
        self.assertGreater(len(rows("strengths")), 900)
        self.assertGreater(sum(said for _, said in rows("apart")), 100)

    def test_a_few_written_by_hand(self):
        found = {args[0]: said for args, said in rows("strengths")}
        self.assertEqual(found["Tacrolimus 1 mg capsule"], [["mg", [1.0]]])
        self.assertEqual(found["Vitamin B12 1000 mcg tablet"], [["mg", [1.0]]])
        self.assertEqual(found["Placebrin 1.000 mg"], [["mg", ["1.000 mg"]]])
        self.assertEqual(found["Amlodipine 5 mg-benazepril 20 mg"], [["mg", [5.0, 20.0]]])
        self.assertEqual(found["Benazepril 20 mg / amlodipine 5 mg"], [["mg", [5.0, 20.0]]])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_strengths")
        self.assertTrue(committed() == pycompat_data.data("records_strengths"),
                        "run python3 tools/pycompat_data.py records_strengths and commit what it writes")


if __name__ == "__main__":
    unittest.main()
