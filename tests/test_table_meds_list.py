"""The table meds_list (tools/pycompat_tables/meds_list.py), which holds crates/actions' medication list to what the
server's routes do, one step after another. It is checked against values written down here, so a short or wrong file
fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_meds_list.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "meds_list.tsv")
MOVED = ("reminders", "doses", "journal", "entries", "supply")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class MedsList(unittest.TestCase):
    def test_the_committed_table(self):
        cases = [json.loads(line) for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(cases), 166)
        done, moved, phones = collections.Counter(), set(), 0
        for given, said in cases:
            self.assertEqual(len(given["steps"]), len(said))
            phones += given["phone"]
            for step, (answer, changed, *_) in zip(given["steps"], said):
                if isinstance(answer, dict):
                    done[step["do"]] += 1
                else:
                    self.assertIn(answer[0], (400, 404, 409))
                    self.assertEqual(changed, {}, "a refusal leaves everything as it was")
                moved |= {field for *_, value in changed.get("edits", ()) for field in value.get("moved", ())}
        self.assertEqual(phones, 22)
        self.assertEqual(sorted(done), ["add", "back", "change", "hide", "listed", "merge", "remove", "rename", "separate", "start", "stop", "undo"])
        self.assertEqual(sorted(moved), sorted(MOVED), "each of the five is moved by a rename")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("meds_list")
        self.assertTrue(committed() == pycompat_data.data("meds_list"),
                        "meds_list.tsv isn't what `python3 tools/pycompat_data.py meds_list` writes")


if __name__ == "__main__":
    unittest.main()
