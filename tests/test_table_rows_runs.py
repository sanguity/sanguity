"""The table rows_runs (tools/pycompat_tables/rows_runs.py), which holds the runs of backups and off-site copies of
crates/store to 0.4.2's, step by step. It is checked against values written down here, so a
short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_rows_runs.py
"""
import gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "store", "tests", "data", "rows_runs.tsv.gz")
LINES = 2251

SPECIAL = [   # (a step, its arguments, what 0.4.2 gives)
    ("b.ask", [1800000000, "backup", "schedule", None, 1, "scheduled backup"], 1),
    ("b.queued", [], [1]),
    ("o.ask", [1800000002, "list", "schedule", None, 1, "u"], 1),
    ("o.get", [1], {"id": 1, "kind": "list", "origin": "schedule", "state": "queued", "file": None, "size": None, "stage": None, "done": None,
                    "total": None, "ok": None, "message": None, "result": None, "created_by": 1, "created_name": "u",
                    "created": 1800000002, "started": None, "finished": None}),
    ("o.list_due", [1800190810], True),
    ("o.off", [1800284561, "Off-site copies are off."], 1),
]


def committed():
    with gzip.open(TABLE, "rb") as f:
        return f.read()


class Runs(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {}
        for name, args, gave in rows:
            found.setdefault((name, args), []).append(json.loads(gave))
        for name, args, gave in SPECIAL:
            with self.subTest(name):
                self.assertIn(gave, found.get((name, json.dumps(args)), []))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("rows_runs")
        self.assertTrue(committed() == pycompat_data.data("rows_runs"),
                        "rows_runs.tsv.gz isn't what `python3 tools/pycompat_data.py rows_runs` writes")


if __name__ == "__main__":
    unittest.main()
