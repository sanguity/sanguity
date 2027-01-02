"""The table costs_appeals (tools/pycompat_tables/costs_appeals.py), which holds crates/actions' appeals of claims and disputes of bills
to what the server's routes do, one step after another. It is checked against values written down here, so a short or wrong
file fails even if its maker is wrong the same way; and its lines must be what the tool writes.

  python3 tests/test_table_costs_appeals.py
"""
import collections, gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "costs_appeals.tsv.gz")


def committed():
    with gzip.open(TABLE, "rb") as f:
        return f.read()


class CostsAppeals(unittest.TestCase):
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
        self.assertEqual((len(cases), sum(given["phone"] for given, _ in cases)), (111, 14))
        self.assertEqual(sorted(done), ["appeal.add", "appeal.change", "appeal.remove", "appeal.show", "bill.add", "bill.remove"])
        self.assertEqual(sorted(tables), ["claim_appeals", "cost_bills", "doc_catalog", "doc_links"])
        self.assertEqual(sorted(fields), ["amount", "care", "days_file", "decided", "denied", "filed", "level", "note", "outcome", "ref", "rule", "status"],
                         "a field of the form is named where it is refused")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("costs_appeals")
        self.assertTrue(committed() == pycompat_data.data("costs_appeals"),
                        "costs_appeals.tsv.gz doesn't hold what `python3 tools/pycompat_data.py costs_appeals` writes")


if __name__ == "__main__":
    unittest.main()
