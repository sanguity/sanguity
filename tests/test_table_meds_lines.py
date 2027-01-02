"""The table meds_lines (tools/pycompat_tables/meds_lines.py), which holds what the Rust makes of a changed schedule
line, and of an export's, to server/'s. It is checked against values written down here, and must be byte for byte what
the tool writes.

  python3 tests/test_table_meds_lines.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "meds_lines.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class MedsLines(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_800_000)
        line = collections.Counter(said if isinstance(said, str) else "kept" for _, said in rows("line"))
        self.assertGreater(line["kept"], 150)
        for said in ("At most 24 times a day.", "The unit is too long (at most 40 characters).", "The from date doesn't exist.",
                     "The amount has more decimals than are kept (6)."):
            self.assertGreater(line[said], 0, said)
        # days kept by a line of their own, a line ended sooner, one of which nothing is left, and a line in an export
        # that is here
        self.assertTrue(any(before for _, (before, _) in rows("counted")))
        sooner = [until for _, said in rows("after") if not isinstance(said, str) for _, until in said[1]]
        self.assertTrue(None in sooner and any(sooner))
        self.assertTrue(any("here" in counted and "reminders" in counted for _, (counted, _) in rows("back")))

    def test_a_few_written_by_hand(self):
        for (was, paused, new, today, logged), (before, after) in rows("counted"):
            if before is None:
                continue
            # no day is given by both, and none between them by neither
            self.assertFalse(paused and not was["asneeded"])
            self.assertLess(before["until"], after["from"])
            if not logged and new["from"] <= was["from"]:
                self.assertEqual(after["from"], today)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("meds_lines"),
                        "run python3 tools/pycompat_data.py meds_lines and commit what it writes")


if __name__ == "__main__":
    unittest.main()
