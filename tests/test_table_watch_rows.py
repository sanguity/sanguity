"""The table watch_rows (tools/pycompat_tables/watch_rows.py), which holds the phone receiver's database of crates/store to
watch/receiver.py's. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and its lines must be what the tool writes.

  python3 tests/test_table_watch_rows.py
"""
import collections, gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "store", "tests", "data", "watch_rows.tsv.gz")
LINES = {"schema": 1, "taken": 284, "run": 160, "old": 2}   # a change to the maker changes them
TABLES = ["processed", "samples", "buckets", "sleep", "exercise", "totals", "meta", "hae_points", "hae_sleep", "glucose",
          "hae_vitals", "cycle", "ecg", "hae_doses"]


def committed():
    with gzip.open(TABLE) as f:
        return f.read()


def rows(kind):
    lines = (line.split("\t") for line in committed().decode("ascii").splitlines())
    return [json.loads(said) for name, said in lines if name == kind]


class WatchRows(unittest.TestCase):
    def test_the_committed_table(self):
        self.assertEqual(collections.Counter(line.split("\t")[0] for line in committed().decode("ascii").splitlines()), LINES)
        self.assertEqual([name for kind, name, *_ in rows("schema")[0] if kind == "table"], TABLES)
        runs = rows("run")
        filled = collections.Counter(name for _, _, _, db, _ in runs for name, held in db.items() if held)
        self.assertEqual(sorted(filled), sorted(TABLES), "every table has rows in some run")
        answers = collections.Counter(answer for _, _, steps, *_ in runs for _, _, answer in steps)
        self.assertGreaterEqual(answers["duplicate"], 200)
        taken = {t[2]["tracking"] for t in rows("taken")}
        self.assertEqual(taken, {"nothing", "kept", "unwanted"})
        self.assertGreaterEqual(answers["skipped"], 40, "test and Screen Time uploads are drawn")
        self.assertTrue(any(kind == "sexual_activity" for t in rows("taken") for kind, _ in t[2]["deletions"]),
                        "sexual activity is drawn")
        for _, tracked, _, db, _ in runs:
            self.assertTrue(tracked or not db["cycle"], "cycle records kept of a profile that doesn't track them")

    def test_an_older_receivers_totals_are_the_android_apps(self):
        script, _, schema, db, _ = rows("old")[0]
        self.assertIn("CREATE TABLE totals(day TEXT PRIMARY KEY, seq", script)
        self.assertIn("CREATE TABLE totals(day TEXT, sender TEXT NOT NULL, seq", " ".join(sql or "" for *_, sql in schema))
        self.assertIn(["2026-03-08", "health_connect"], [row[:2] for row in db["totals"]])
        self.assertIn(["2026-03-07", "a word"], [[row[3], row[4]] for row in db["samples"]])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("watch_rows")
        self.assertTrue(committed() == pycompat_data.data("watch_rows"),
                        "watch_rows.tsv.gz isn't what `python3 tools/pycompat_data.py watch_rows` writes")


if __name__ == "__main__":
    unittest.main()
