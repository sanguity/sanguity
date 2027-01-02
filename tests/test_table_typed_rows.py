"""The table typed_rows (tools/pycompat_tables/typed_rows.py), which holds crates/records' reading of records typed by
hand to what the server does. It is checked against values written down here, so a short or wrong file fails even if its
maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_typed_rows.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "typed_rows.tsv")

COUNTS = {"items": 61, "rows": 14, "save": 6, "drawn": 100, "have": 9}
REFUSED = 110


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class TypedRows(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("typed_rows")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        said = {name: json.loads(what) for name, _, what in rows}
        self.assertEqual(collections.Counter(name.rstrip("0123456789") for name in said), COUNTS)
        records = [r for name, s in said.items() if name.startswith("items") for r in s["records"]]
        self.assertEqual(len({r["kind"] for r in records if r["ok"]}), 21)
        self.assertEqual(sum(not r["ok"] for r in records), REFUSED)
        self.assertEqual(said["items0"]["records"][0]["summary"],
                         "2026-05-04 07:30 \u00b7 Check-up \u00b7 Dr. A. Sample \u00b7 Made-up Clinic")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("typed_rows")
        self.assertTrue(committed() == pycompat_data.data("typed_rows"),
                        "typed_rows.tsv isn't what `python3 tools/pycompat_data.py typed_rows` writes")


if __name__ == "__main__":
    unittest.main()
