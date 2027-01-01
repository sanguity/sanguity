"""The table records_units (tools/pycompat_tables/records_units.py), which holds the units and unit labels of
crates/records to server/units.py's. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_units.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_units.tsv")
LINES = 8522

SPECIAL = [   # (function, arguments, what the server gives)
    ("exact_factor", ["Hemoglobin", "g/L", "g/dL"], "0.1"),
    ("lab_factor", ["Creatinine", "mmol/L", "umol/L"], "1000"),
    ("lab_factor", ["Glucose, Blood", "mg/dL", "mmol/L"], "0.05550744909966917560336597171"),
    ("said", ["x10E3/uL"], "10\u00b3/\u00b5L"),
    ("said", ["kg/m2"], "kg/m\u00b2"),
    ("said", ["mm[Hg]"], "mmHg"),
    ("may_alias", ["", "mcg/g", "mg/g", True], False),
    ("sig", ["0.50"], 2),
    ("sig", [None], 3),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsUnits(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_units")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            self.assertEqual(found[name, json.dumps(args)], said, (name, args))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_units")
        self.assertTrue(committed() == pycompat_data.data("records_units"),
                        "run python3 tools/pycompat_data.py records_units and commit what it writes")


if __name__ == "__main__":
    unittest.main()
