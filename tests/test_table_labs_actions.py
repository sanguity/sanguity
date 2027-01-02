"""The table labs_actions (tools/pycompat_tables/labs_actions.py), which holds what crates/actions does to lab names, same
results, units and columns to 0.4.2's own routes. A few of its steps are checked against values written down here, so that
a maker that is wrong isn't held to itself alone, and it must be byte for byte what the tool writes.

  python3 tests/test_table_labs_actions.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "labs_actions.tsv")
DONE = ("add", "change", "keep", "remove", "undo", "every", "every_remove", "every_undo", "review", "used", "forget", "unit", "choose",
        "unchoose", "same", "unsame", "columns", "load", "refile")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def refused(answer):
    return isinstance(answer, list) and len(answer) == 2 and isinstance(answer[1], str)


class LabsActions(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        cases = [json.loads(line) for line in committed().decode("ascii").splitlines()]
        given, said = cases[0]
        # a match a review made, kept apart again: its import's series goes back to its name, the other stays
        self.assertEqual(given["steps"][0], {"do": "change", "id": 1, "target": None, "move": True})
        answer, changed = said[0]
        self.assertEqual(answer, {"change": 1, "matches": [1], "series": 1, "results": 1})
        by = {(table, n): row for table, n, row in changed}
        self.assertIsNone(by["labmaps", 1]["target"])
        self.assertEqual(by["activity", 1]["detail"], {"change": "change", "matches": 1, "moved": 1})
        self.assertEqual(by["labmap_changes", 1]["value"]["series"], {"1": "Made sugar"})
        words = {answer[1] for _, said in cases for answer, _ in said if refused(answer)}
        for one in ("Nothing to undo: it was undone already.", "Not undone: this match was changed since. Look at it again.",
                    "No such lab name match.", "No such choice.", "No such link.", "Pick one of the tests offered.",
                    "That choice isn't offered for these results. Reload the page.", "it has more than 500 columns"):
            self.assertIn(one, words)

    def test_each_thing_a_person_does_is_done_somewhere(self):
        done = set()
        for line in committed().decode("ascii").splitlines():
            given, said = json.loads(line)
            done |= {x["do"] for x, (answer, _) in zip(given["steps"], said) if not refused(answer)}
        self.assertEqual(done, {*DONE, "gone", "wait"})

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("labs_actions"),
                        "run python3 tools/pycompat_data.py labs_actions and commit what it writes")


if __name__ == "__main__":
    unittest.main()
