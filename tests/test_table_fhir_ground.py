"""The table fhir_ground (tools/pycompat_tables/fhir_ground.py), which holds how crates/records loads FHIR resources,
keys them and reads their values to the server's. It is checked against values written down here, so a short or wrong
file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_fhir_ground.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "fhir_ground.tsv")
ROWS = {"iso": 25, "value": 702, "key": 901, "detect": 200, "upload": 820, "cap": 13, "codes": 300, "status_of": 300}

SPECIAL = [   # (function, arguments, what the server gives)
    ("iso", ["2026"], ["2026-07-01T12:00:00", []]),
    ("cap", ["entered-in-error"], "Entered in error"),
    ("iso", ["2026-02-30"], [None, ["2026-02-30T12:00:00"]]),
    ("iso", ["2026-03-01T08:30:00Z"], ["2026-03-01T08:30:00+00:00", []]),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class FhirGround(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(collections.Counter(name for name, _, _ in rows), ROWS)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)
        uploads = [json.loads(said) for name, _, said in rows if name == "upload"]
        self.assertGreater(sum(1 for u in uploads if u != "shape" and "resources" in u), 350)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("fhir_ground")
        self.assertTrue(committed() == pycompat_data.data("fhir_ground"),
                        "fhir_ground.tsv isn't what `python3 tools/pycompat_data.py fhir_ground` writes")


if __name__ == "__main__":
    unittest.main()
