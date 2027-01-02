"""The table costs_back (tools/pycompat_tables/costs_back.py), which holds crates/actions' loading of an export's marks,
plan years, bills, insurance cards and appeals to what the server's own loading does. It is checked against values written
down here, so a short or wrong file fails even if its maker is wrong the same way; and its lines must be what the tool
writes.

  python3 tests/test_table_costs_back.py
"""
import collections, gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "costs_back.tsv.gz")


def committed():
    with gzip.open(TABLE, "rb") as f:
        return f.read()


class CostsBack(unittest.TestCase):
    def test_the_committed_table(self):
        cases = [json.loads(line) for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(cases), 207)
        counted, refused = collections.Counter(), set()
        for _, said in cases:
            if isinstance(said, str):
                refused.add(" ".join(said.split()[:3]))
            else:
                counted.update(said[0])
                self.assertEqual(sum(side is not None for card in said[1]["insurance_plans"] for side in card[8:]), said[2], "each file is a side's")
        self.assertEqual(sorted(k for k, n in counted.items() if n), sorted(["corrections", "photos", "costPlans", "costBills", "insurance", "appeals", "costPlansLeft",
                                                                             "here", "photos_missing"]))
        self.assertEqual(sorted(refused), ["A photo of", "A profile keeps", "The export has", "The export's Costs", "The export's appeal", "The export's bill",
                                           "The export's insurance", "The export's plan"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("costs_back")
        self.assertTrue(committed() == pycompat_data.data("costs_back"),
                        "costs_back.tsv.gz doesn't hold what `python3 tools/pycompat_data.py costs_back` writes")


if __name__ == "__main__":
    unittest.main()
