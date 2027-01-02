"""The table settings_checks (tools/pycompat_tables/settings_checks.py), which holds the Rust's checks of settings to
server/settings.py's. It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_settings_checks.py
"""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "settings_checks.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class SettingsChecks(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        lines = committed().decode("ascii").splitlines()
        self.assertGreater(len(lines), 2000)
        self.assertIn('meds.refillLead\t12.0\tok\t12', lines)
        self.assertIn('theme\t"blue"\tno\t"The theme must be light, dark, or follow the system."', lines)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("settings_checks"),
                        "run python3 tools/pycompat_data.py settings_checks and commit what it writes")


if __name__ == "__main__":
    unittest.main()
