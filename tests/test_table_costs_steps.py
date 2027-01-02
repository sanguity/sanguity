"""The table costs_steps (tools/pycompat_tables/costs_steps.py), which holds crates/actions' marks, plan years and bills
to what the server's routes do, one step after another. It is checked against values written down here, so a short or wrong
file fails even if its maker is wrong the same way; and its lines must be what the tool writes.

  python3 tests/test_table_costs_steps.py
"""
import collections, gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "costs_steps.tsv.gz")


def committed():
    with gzip.open(TABLE, "rb") as f:
        return f.read()


class CostsSteps(unittest.TestCase):
    def test_the_committed_table(self):
        cases = [json.loads(line) for line in committed().decode("ascii").splitlines()]
        done, refused, tables, fields = collections.Counter(), set(), set(), set()
        for given, said in cases:
            self.assertEqual(len(given["steps"]), len(said))
            for step, (answer, changed, *_) in zip(given["steps"], said):
                if isinstance(answer, dict):
                    done[step["do"]] += 1
                    tables |= set(changed)
                else:
                    refused.add(answer[0])
                    fields |= set(answer[2:])
                    self.assertEqual(changed, {}, "a refusal leaves everything as it was")
        self.assertEqual(sorted(refused), [400, 403, 404, 409])
        self.assertEqual((len(cases), sum(given["phone"] for given, _ in cases)), (119, 20))
        self.assertEqual(sorted(done), ["bill.add", "bill.change", "bill.remove", "mark", "plan.add", "plan.change", "plan.remove"])
        self.assertEqual(sorted(tables), ["cost_bills", "cost_marks", "cost_plans", "doc_links"])
        self.assertEqual(fields, set())
        # a claim's share is tagged, and a payment is given a claim
        marks = [(step, answer) for given, said in cases for step, (answer, *_) in zip(given["steps"], said) if step["do"] == "mark" and isinstance(answer, dict)]
        self.assertTrue(any("event" in step for step, _ in marks))
        self.assertTrue(any(answer.get("claim") is True for _, answer in marks))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("costs_steps")
        self.assertTrue(committed() == pycompat_data.data("costs_steps"),
                        "costs_steps.tsv.gz doesn't hold what `python3 tools/pycompat_data.py costs_steps` writes")


if __name__ == "__main__":
    unittest.main()
