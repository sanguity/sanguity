"""The table keys_medication (tools/pycompat_tables/keys_medication.py), which holds crates/records' med_key to Python's.
It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_keys_medication.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "keys_medication.tsv")
ROWS = 6941
BY_VALUE = {
    "Vitamin B12 1000 mcg": "vitamin b12",
    "\u0130buprofen 400 mg": "i buprofen",
    "Amlodipine 5 mg-benazepril 20 mg": "amlodipine-benazepril",
    "\u017fodium chloride 0.9%": "odium chloride",
    "Omega-3 \u0663 mg": "omega-3",
    "\u03b2-blocker 5 mg": "blocker",
    "Lisinopril 10 MG Oral Tablet": "lisinopril",   # a fixture's
    "Allopurinol 300 mg tablet": "allopurinol",   # the demo's
}


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class KeysMedication(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        rows = [[json.loads(part) for part in line.split("\t")] for line in data.decode("ascii").splitlines()]
        self.assertEqual(len(rows), ROWS)
        self.assertEqual({len(row) for row in rows}, {2})
        keys = dict(rows)
        self.assertEqual(len(keys), len(rows))
        self.assertEqual({name: keys.get(name) for name in BY_VALUE}, BY_VALUE)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("keys_medication")
        self.assertTrue(committed() == pycompat_data.data("keys_medication"),
                        "run python3 tools/pycompat_data.py keys_medication and commit what it writes")


if __name__ == "__main__":
    unittest.main()
