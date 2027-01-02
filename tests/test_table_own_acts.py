"""The table own_acts (tools/pycompat_tables/own_acts.py), which holds crates/actions' journal, family history,
follow-ups and records requests to what the server's routes do, and an export's of them loaded back. It is checked
against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and its lines
must be what the tool writes.

  python3 tests/test_table_own_acts.py
"""
import collections, gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "own_acts.tsv.gz")


def committed():
    with gzip.open(TABLE) as f:
        return f.read()


class OwnActs(unittest.TestCase):
    def test_the_committed_table(self):
        cases = [json.loads(line) for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(cases), 180)
        done, refused = collections.Counter(), collections.defaultdict(set)
        for given, said in cases:
            self.assertEqual(len(given["steps"]), len(said))
            for step, (answer, changed, *_) in zip(given["steps"], said):
                if isinstance(answer, dict):
                    done[step["do"]] += 1
                else:
                    self.assertIn(answer[0], (400, 404, 409))
                    self.assertEqual(changed, {}, "a refusal leaves everything as it was")
                    refused[step["do"].split(".")[0]].add(answer[1])
        self.assertEqual(sorted(done), sorted(("disabled", "entry", "entry.change", "entry.remove", "followup", "followup.change", "followup.mark", "followup.remove", "group", "hide",
                                               "leaves", "photo", "relative", "relative.change", "relative.remove", "request", "request.change", "request.link", "request.remove",
                                               "restore", "spot.merge", "spot.rename", "spot.untag")))
        self.assertIn("There's a mood entry for that day already: change that one instead.", refused["entry"])
        self.assertIn("The date must be from 1900 to 2200.", refused["followup"])
        self.assertGreater(sum(map(len, refused.values())), 80, "most of the refusals there are")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("own_acts")
        self.assertTrue(committed() == pycompat_data.data("own_acts"),
                        "own_acts.tsv.gz isn't what `python3 tools/pycompat_data.py own_acts` writes")


if __name__ == "__main__":
    unittest.main()
