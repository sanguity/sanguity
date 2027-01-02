"""The table settings_registry (tools/pycompat_tables/settings_registry.py), which gives the Rust what
server/settings.py says of each setting. It is checked against values written down here, and must be byte for byte what
the tool writes.

  python3 tests/test_table_settings_registry.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "settings_registry.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return {line.split("\t")[1]: line.split("\t")[2:] for line in committed().decode("ascii").splitlines()
            if line.startswith("setting\t")}


class SettingsRegistry(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        written = rows()
        self.assertEqual(len(written), 87)
        self.assertEqual(written["costs.paymentChoices"][:5], ["costs", "profile", "1", "0", "editor"])
        self.assertEqual(written["tabs"][:5], ["tabs", "profile", "0", "0", "-"])
        self.assertEqual(written["documents.views"][3], "1")
        self.assertEqual(json.loads(written["offsite.kind"][6]),
                         "Settings → Install → Backups → Off-site copies")

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("settings_registry"),
                        "run python3 tools/pycompat_data.py settings_registry and commit what it writes")


if __name__ == "__main__":
    unittest.main()
