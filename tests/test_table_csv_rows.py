"""The table csv_rows (tools/pycompat_tables/csv_rows.py), which holds records' CSV rows to Python's csv.writer and to
server.taxreport._cell. It is checked against rows written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_csv_rows.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "csv_rows.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [[json.loads(part) for part in line.split("\t")] for line in committed().decode("ascii").splitlines()]


class CsvRows(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertGreater(len(rows()), 1500)
        self.assertEqual({len(row) for row in rows()}, {2})

    def test_rows_written_by_hand(self):
        written = {json.dumps(cells): line for cells, line in rows()}
        for cells, line in (([], "\r\n"), ([[0, ""]], '""\r\n'), ([[0, ""], [0, ""]], ",\r\n"),
                            ([[0, "=1+2"]], "=1+2\r\n"), ([[1, "=1+2"]], "'=1+2\r\n"), ([[1, "=a,b"]], '"\'=a,b"\r\n'),
                            ([[0, 'a"b']], '"a""b"\r\n')):
            self.assertEqual(written[json.dumps(cells)], line, cells)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("csv_rows"),
                        "run python3 tools/pycompat_data.py csv_rows and commit what it writes")


if __name__ == "__main__":
    unittest.main()
