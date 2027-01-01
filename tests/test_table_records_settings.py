"""The table records_settings (tools/pycompat_tables/records_settings.py), which gives the Rust every setting's scope
and default as server/settings.py defines it. It is checked against values written down here, and must be byte for byte
what the tool writes.

  python3 tests/test_table_records_settings.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_settings.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return {key: (scope, by_profile, json.loads(default), own, lost) for key, scope, by_profile, default, own, lost in
            (line.split("\t") for line in committed().decode("ascii").splitlines())}


class RecordsSettings(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertGreater(len(rows()), 80)
        self.assertEqual({row[0] for row in rows().values()}, {"install", "profile", "user"})

    def test_a_few_written_by_hand(self):
        written = rows()
        self.assertEqual(written["dates.timeZone"], ("user", "0", "", "0", "1"))
        self.assertEqual(written["meds.refillLead"], ("profile", "0", 7, "0", "0"))
        self.assertEqual(written["documents.views"], ("user", "1", [], "0", "0"))
        self.assertEqual(written["sync.staleDays"][3], "1")
        self.assertEqual({key for key, row in written.items() if row[4] == "1"},
                         {"units", "dates.timeZone", "ranges.overrides", "person.birthDate", "person.sex"})

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("records_settings"),
                        "run python3 tools/pycompat_data.py records_settings and commit what it writes")


if __name__ == "__main__":
    unittest.main()
