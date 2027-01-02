"""The table edits_undone (tools/pycompat_tables/edits_undone.py), which holds what crates/actions does to merge entries and to undo
to 0.4.2's own routes. A few of its steps are checked against values written down here, so that a maker that is wrong isn't
held to itself alone, and its lines must be what the tool writes.

  python3 tests/test_table_edits_undone.py
"""
import gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "edits_undone.tsv.gz")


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


class EditsUndone(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        given, said = json.loads(committed().decode("ascii").splitlines()[0])
        # the undo of one takes the other two and leaves the hide
        self.assertEqual(given["steps"][2], {"do": "undo", "id": 1})
        answer, changed = said[2]
        self.assertEqual(answer, {"ok": True, "n": 3})
        self.assertEqual([[table, n] for table, n, row in changed if row is None], [["edits", 1], ["edits", 2], ["edits", 3]])
        line = next(row for table, _, row in changed if table == "activity")
        self.assertEqual(line["detail"], {"action": "kind", "title": "Made visit", "undone": True, "with": 2})

    def test_each_thing_a_person_does_is_done_and_refused(self):
        words = {answer[1] for _, answer, _ in steps() if refused(answer)}
        done = {x["do"] + (" " + x["body"]["action"] if x["do"] == "edit" else "") for x, answer, _ in steps() if not refused(answer)}
        self.assertEqual(done, {"edit hide", "edit rename", "edit date", "edit not_stay", "edit kind", "edit merge", "undo", "list", "arrive"})
        for one in ("No such edit.", "Choose another event", "A lab draw can be merged only", "a record can hold only one", "this one can't show it", "can't be told apart", "unreadable"):
            self.assertTrue(any(one in word for word in words), one)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("edits_undone"), "run python3 tools/pycompat_data.py edits_undone and commit what it writes")


if __name__ == "__main__":
    unittest.main()
