"""The table records_targets (tools/pycompat_tables/records_targets.py), which holds the targets of the person's own of
crates/records to server/targets.py's. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_targets.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_targets.tsv")
LINES = 3097

SPECIAL = [   # (function, arguments, what the server gives)
    ('mgdl_per_mmol', [], 18.0156),
    ('range_text', [80, 130, 'mg/dL'], '80–130 mg/dL'),
    ('range_text', [92, None, '%'], 'at least 92%'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsTargets(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_targets")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            self.assertEqual(found[name, json.dumps(args)], said, (name, args))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_targets")
        self.assertTrue(committed() == pycompat_data.data("records_targets"),
                        "run python3 tools/pycompat_data.py records_targets and commit what it writes")


if __name__ == "__main__":
    unittest.main()
