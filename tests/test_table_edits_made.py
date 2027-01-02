"""The table edits_made (tools/pycompat_tables/edits_made.py), which holds what crates/actions does to one entry and those like it
to 0.4.2's own routes. A few of its steps are checked against values written down here, so that a maker that is wrong isn't
held to itself alone, and its lines must be what the tool writes.

  python3 tests/test_table_edits_made.py
"""
import gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "edits_made.tsv.gz")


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


class EditsMade(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        first = json.loads(committed().decode("ascii").splitlines()[0])
        given, said = first
        # a second correction of a kind takes the first's place
        self.assertEqual(given["steps"][2], {"do": "edit", "body": {"event": 1, "action": "rename", "title": "Two"}})
        answer, changed = said[2]
        self.assertEqual(answer, {"id": 3})
        by = {(table, n): row for table, n, row in changed}
        self.assertIsNone(by["edits", 1])
        self.assertEqual(by["edits", 3]["value"], {"was": {"k": "visit", "t": "2026-03-01T10:00:00", "title": "Made visit"}, "title": "Two"})
        self.assertEqual(by["activity", 3]["detail"], {"action": "rename", "title": "Made visit", "to": "Two"})
        self.assertEqual(by["rev", 1], 4)

    def test_each_thing_a_person_does_is_done_and_refused(self):
        words = {answer[1] for _, answer, _ in steps() if refused(answer)}
        done = {x["do"] + (" " + x["body"]["action"] if x["do"] == "edit" else "") for x, answer, _ in steps() if not refused(answer)}
        self.assertEqual(done, {"edit hide", "edit rename", "edit date", "edit not_stay", "edit kind", "similar", "list", "arrive"})
        for one in ("There's no such event", "Choose one of the categories", "can't move to another category", "aren't like this one any more", "1 to 300 characters", "Type a title.",
                    "before 1900", "before the birth date", "after today", "Only a hospital stay", "kept for new imports", "Not found."):
            self.assertTrue(any(one in word for word in words), one)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("edits_made"), "run python3 tools/pycompat_data.py edits_made and commit what it writes")


if __name__ == "__main__":
    unittest.main()
