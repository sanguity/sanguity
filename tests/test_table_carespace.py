"""The table carespace (tools/pycompat_tables/carespace.py), which holds the CareSpace importer of crates/records to the
server's. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong the
same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_carespace.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "carespace.tsv")
LINES = 298

SPECIAL = [   # (function, arguments, what the server gives)
    ("find", [[["api/lab_results.json", '{"data": []}'], ["api/lab_panels.json", '{"data": []}']]],
     {"detect": 0.97, "reads": ["api/lab_panels.json", "api/lab_results.json"],
      "exports": {"": ["api/lab_panels.json", "api/lab_results.json"]}}),
    ("find", [[["api/lab_results.json", "["], ["api/lab_panels.json", '{"data": []}']]],
     {"detect": 0.0, "reads": ["api/lab_panels.json", "api/lab_results.json"],
      "exports": {"": ["api/lab_panels.json", "api/lab_results.json"]}}),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Carespace(unittest.TestCase):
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
        pycompat_data.require("carespace")
        self.assertTrue(committed() == pycompat_data.data("carespace"),
                        "carespace.tsv isn't what `python3 tools/pycompat_data.py carespace` writes")


if __name__ == "__main__":
    unittest.main()
