"""The table import_rows (tools/pycompat_tables/import_rows.py), which holds what crates/actions writes of an import to
server/records.py, profiles.py and preview.py. It is checked against what is written down here, so a short or wrong
file fails even if its maker is wrong the same way; and its lines must be what the tool writes.

  python3 tests/test_table_import_rows.py
"""
import collections, gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "import_rows.tsv.gz")
LINES = {"news": 9, "store": 60, "index": 14, "change": 110}


def committed():
    with gzip.open(TABLE, "rb") as f:
        return f.read()


class ImportRows(unittest.TestCase):
    def test_the_committed_table(self):
        self.assertLess(os.path.getsize(TABLE), 1 << 20)
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(collections.Counter(r[0] for r in rows), LINES)
        said = collections.defaultdict(list)
        for name, _, one in rows:
            said[name].append(json.loads(one))
        # what a store sets right and a change writes is held to somewhere
        events = [e for s in said["store"] for e in s.get("events", [])]
        self.assertTrue(any(e["cost"] is not None for e in events))
        self.assertTrue(any((e["detail"] or {}).get("type") == "labday" for e in events))
        self.assertTrue(any("costs" in i["meta"] for s in said["store"] for i in s["imports"]))
        self.assertTrue(any("src_fmt" in x["body"] for s in said["store"] for x in s.get("series", [])))
        self.assertTrue(any(s["documents"] for s in said["index"]))
        previous = [c["previous"] for s in said["change"] for c in s.get("sync_changes", [])]
        self.assertTrue(any(p.get("results") for p in previous))
        self.assertTrue(any("path" in p for p in previous))
        self.assertTrue(any("server" in p for p in previous))
        self.assertTrue(any("moved" in p for p in previous))
        self.assertTrue(any(s["renames"] for s in said["change"]))
        self.assertTrue(any(d["import_id"] for s in said["change"] for d in s.get("documents", [])))
        self.assertTrue(any(e["value"].get("was", {}).get("value") not in (None, "old")
                            for s in said["change"] for e in s.get("edits", [])))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("import_rows")
        self.assertTrue(committed() == pycompat_data.data("import_rows"),
                        "import_rows.tsv.gz isn't what `python3 tools/pycompat_data.py import_rows` writes")


if __name__ == "__main__":
    unittest.main()
