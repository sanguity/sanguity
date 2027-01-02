"""The table watch_saved (tools/pycompat_tables/watch_saved.py): a database watch/receiver.py saved, which crates/store has to
open, and one crates/store saved, which the receiver has to open. It is checked against values written down here, and its
lines must be what the tool writes, which opens both with the receiver.

  python3 tests/test_table_watch_saved.py
"""
import base64, gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "store", "tests", "data", "watch_saved.tsv.gz")


def committed():
    with gzip.open(TABLE) as f:
        return f.read()


class WatchSaved(unittest.TestCase):
    def test_the_committed_table(self):
        said = {by: (base64.b64decode(sealed, validate=True), json.loads(rest)) for by, sealed, rest in
                (line.split("\t") for line in committed().decode("ascii").splitlines())}
        self.assertEqual(sorted(said), ["python", "rust"])
        for by, (sealed, got) in said.items():
            with self.subTest(by):
                self.assertEqual(sealed[:4], b"SGE1")
                self.assertEqual(len(sealed) % 4096, 36, "whole pages and a seal")
                self.assertNotIn(b"SQLite format", sealed)
                self.assertEqual(got["saved"], "20261231235958999990")
                self.assertEqual(got["known"], [True] * 4)
                self.assertEqual(len([row for row in got["schema"] if row[0] == "table"]), 14)
                self.assertTrue(got["rows"]["processed"] and got["rows"]["samples"])
        self.assertEqual(said["python"][1]["schema"], said["rust"][1]["schema"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("watch_saved")
        self.assertTrue(committed() == pycompat_data.data("watch_saved"),
                        "watch_saved.tsv.gz isn't what `python3 tools/pycompat_data.py watch_saved` writes")


if __name__ == "__main__":
    unittest.main()
