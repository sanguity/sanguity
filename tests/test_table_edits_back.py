"""The table edits_back (tools/pycompat_tables/edits_back.py), which holds what crates/actions loads of an export's corrections
to 0.4.2's own routes. A few of its steps are checked against values written down here, so that a maker that is wrong isn't
held to itself alone, and its lines must be what the tool writes.

  python3 tests/test_table_edits_back.py
"""
import gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "edits_back.tsv.gz")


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


class EditsBack(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        lines = [json.loads(line) for line in committed().decode("ascii").splitlines()]
        given, said = next((g, s) for g, s in lines if g["steps"][0]["data"]["corrections"]["edits"][0].get("moved") == ["made:1", "made:2", "made:2", "gone"])
        # the two entries the rule had moved are counted with it, and the one said twice is here by then
        answer, changed = said[0]
        self.assertEqual(answer, [1, 1])
        rows = [row for table, _, row in changed if table == "edits"]
        self.assertEqual([row["action"] for row in rows], ["kind_rule", "kind", "kind"])
        self.assertEqual(len({row["value"]["batch"] for row in rows}), 1)
        self.assertEqual({(row["created_by"], row["at"], row["value"]["by"]) for row in rows}, {(None, 1700000000, "someone")})

    def test_each_thing_a_person_does_is_done_and_refused(self):
        words = {answer[1] for _, answer, _ in steps() if refused(answer)}
        done = {x["do"] + (" " + x["body"]["action"] if x["do"] == "edit" else "") for x, answer, _ in steps() if not refused(answer)}
        self.assertEqual(done, {"edit hide", "edit rename", "edit kind", "edit merge", "load", "undo", "list"})
        for one in ("isn't a list", "it isn't an object", "it isn't a kind of correction", "its key isn't text of at most 4000 characters", "it says nothing", "merges a record into itself",
                    "its title isn't text of at most 300", "its date isn't one", "doesn't say when the result was", "to a category", "from a category", "its entry's key", "what it changed can't be read"):
            self.assertTrue(any(one in word for word in words), one)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("edits_back"), "run python3 tools/pycompat_data.py edits_back and commit what it writes")


if __name__ == "__main__":
    unittest.main()
