"""The table zones (tools/pycompat_tables/zones.py), which the Rust's pycompat is held to. It is checked against values
written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_zones.py
"""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "zones.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


class Zones(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))

    def test_a_few_written_by_hand(self):
        written = rows()
        self.assertEqual(len([r for r in written if r[0] == "z"]), 14)
        # the names of zones that never change their clocks
        names, zone = {}, None
        for r in written:
            zone = r[1] if r[0] == "z" else zone
            if r[:2] == ["u", "2026-07-01T12:00:00+00:00"]:
                names[zone] = r[3]
        self.assertEqual([names[z] for z in ("Asia/Kolkata", "America/Phoenix", "Etc/GMT+5")], ["IST", "MST", "-05"])
        # New York, 2026-11-01 06:00 UTC: back from -4 to -5 hours
        back = [r for r in written if r[:2] == ["c", "1793512800"] and r[2:4] == ["-14400", "-18000"]]
        self.assertEqual(back[0][4:6], ["EST", "0"])
        # no year whose clocks may still change: 2027-01-01T00:00Z is past every change written
        self.assertLess(max(int(r[1]) for r in written if r[0] == "c"), 1798761600)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("zones"),
                        "run python3 tools/pycompat_data.py zones and commit what it writes")


if __name__ == "__main__":
    unittest.main()
