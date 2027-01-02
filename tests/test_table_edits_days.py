"""The table edits_days (tools/pycompat_tables/edits_days.py), which holds where crates/actions puts a lab result of another day
to 0.4.2's own routes. A few of its steps are checked against values written down here, so that a maker that is wrong isn't
held to itself alone, and its lines must be what the tool writes.

  python3 tests/test_table_edits_days.py
"""
import gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "edits_days.tsv.gz")


def committed():
    with gzip.open(TABLE) as f:
        return f.read()


def steps():
    """Every step with what it was answered and changed"""
    for line in committed().decode("ascii").splitlines():
        given, said = json.loads(line)
        assert len(given["steps"]) == len(said)
        for x, (answer, changed) in zip(given["steps"], said):
            yield x, answer, changed


def refused(answer):
    return isinstance(answer, list) and len(answer) == 2 and isinstance(answer[1], str)


class EditsDays(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        lines = [json.loads(line) for line in committed().decode("ascii").splitlines()]
        given, said = next((g, s) for g, s in lines if g["steps"][1].get("body") == {"day": "2026-03-09", "edit": 1})
        # moved again it remembers the first, and back on its own day nothing is left
        value = next(row for table, n, row in said[2][1] if (table, n) == ("edits", 3))["value"]
        self.assertEqual(value, {"day": "2026-03-10", "days": 3, "was": {"name": "ALT", "t": "2026-03-07T23:40:00", "value": "5.0", "unit": "U/L", "imp": 1}, "first": 1})
        answer, changed = said[4]
        self.assertEqual(answer, {"id": None})
        self.assertIn(["edits", 3, None], changed)

    def test_each_thing_a_person_does_is_done_and_refused(self):
        words = {answer[1] for _, answer, _ in steps() if refused(answer)}
        done = {x["do"] + (" " + x["body"]["action"] if x["do"] == "edit" else "") for x, answer, _ in steps() if not refused(answer)}
        self.assertEqual(done, {"edit hide", "edit date", "edit merge", "day", "undo", "list"})
        for one in ("Say which result's date", "already on that date", "can't be changed to that", "isn't in these records any more", "No such edit.", "isn't a number of days", "That date doesn't exist."):
            self.assertTrue(any(one in word for word in words), one)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("edits_days"), "run python3 tools/pycompat_data.py edits_days and commit what it writes")


if __name__ == "__main__":
    unittest.main()
