"""The table settings_stored (tools/pycompat_tables/settings_stored.py), which gives the Rust what server/settings.py
reads back of a saved row that isn't one its setting's check takes. It is checked against values written down here, and
must be byte for byte what the tool writes.

  python3 tests/test_table_settings_stored.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "settings_stored.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return {(f[1], json.loads(f[2])): (f[3], json.loads(f[4]))
            for f in (line.split("\t") for line in committed().decode("ascii").splitlines()) if f[0] == "row"}


class SettingsStored(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        written = rows()
        self.assertEqual(written["security.profiles", "\"nobody\""],
                         ("\"admins\"", "its strictest value is in force meanwhile"))
        self.assertEqual(written["security.passwordMin", "5"][0], "64")
        self.assertEqual(written["security.sessionHours", "99"][0], "0")
        self.assertEqual(written["outside.blocked", "[\"a b\",\"ok.example\"]"][0], "[\"ok.example\"]")
        self.assertEqual(written["outside.blocked", "{}"][0], "[] none")
        self.assertEqual(written["sync.staleDays", "0"], ("-", "its default is in force meanwhile"))

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("settings_stored"),
                        "run python3 tools/pycompat_data.py settings_stored and commit what it writes")


if __name__ == "__main__":
    unittest.main()
