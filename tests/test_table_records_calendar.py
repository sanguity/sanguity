"""The table records_calendar (tools/pycompat_tables/records_calendar.py), which holds the Rust's calendar feed to
server/'s. It is checked for what it covers, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_calendar.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_calendar.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsCalendar(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_800_000)
        texts = [json.loads(line.split("\t")[2]).replace("\r\n ", "") for line in data.decode("ascii").splitlines()]
        for said in ("SUMMARY:Appointment", "SUMMARY:Labs expected", "SUMMARY:Medication", "SUMMARY:Sanguity follow-up",
                     "SUMMARY:Sanguity records request", "SUMMARY:Sanguity appeal", "SUMMARY:Sanguity refill",
                     "SUMMARY:Supply: ", "Records request to ", "Appeal file-by date", "Bill dispute ",
                     "X-WR-TIMEZONE:", "BEGIN:VTIMEZONE", ";UNTIL=", "BYDAY=", "a dose without an amount"):
            self.assertTrue(any(said in t for t in texts), said)

    def test_every_line_fits(self):
        for line in committed().decode("ascii").splitlines():
            text = json.loads(line.split("\t")[2])
            self.assertTrue(all(len(part.encode()) <= 75 for part in text.split("\r\n")))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_calendar")
        self.assertTrue(committed() == pycompat_data.data("records_calendar"),
                        "run python3 tools/pycompat_data.py records_calendar and commit what it writes")


if __name__ == "__main__":
    unittest.main()
