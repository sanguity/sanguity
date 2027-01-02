"""The table records_due (tools/pycompat_tables/records_due.py), which holds what the Rust finds due and says of doses
to server/'s. It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_due.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_due.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsDue(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_800_000)
        due = [said for _, said in rows("due")]
        for kind in ("doses", "refills"):
            self.assertTrue(any(x[0] == kind for _, _, new, _ in due for x in new), kind)
        self.assertTrue(any(len(still) < len(moments) for moments, still, _, _ in due))
        self.assertEqual({s for *_, stills in due for _, s in stills}, {True, False})
        lead = [line for _, (_, lead_) in rows("medlog") for line in lead_]
        for said in (" logged dose", " scheduled dose", " other dose", "No scheduled doses in this period"):
            self.assertTrue(any(said in x for x in lead), said)

    def test_a_few_written_by_hand(self):
        said = {tuple(c): s for c, s in rows("said")}
        self.assertEqual(said[(0, 0, 0, 0)], "No doses logged")
        self.assertEqual(said[(14, 12, 1, 2)], "12 of 14 logged doses taken (1 late), 2 skipped")
        self.assertEqual(said[(1, 1, 0, 0)], "1 of 1 logged dose taken")
        scheduled = {tuple(c): s for c, s in rows("scheduled")}
        self.assertEqual(scheduled[(14, 9, 1, 2, 1)],
                         "9 of 14 scheduled doses taken (1 late), 2 skipped; 1 other dose logged")
        self.assertEqual(scheduled[(0, 0, 0, 0, 3)], "No scheduled doses in this period; 3 other doses logged")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_due")
        self.assertTrue(committed() == pycompat_data.data("records_due"),
                        "run python3 tools/pycompat_data.py records_due and commit what it writes")


if __name__ == "__main__":
    unittest.main()
