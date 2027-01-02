"""The table costs_cards (tools/pycompat_tables/costs_cards.py), which holds crates/actions' insurance cards and their photos
to what the server's routes do, one step after another. It is checked against values written down here, so a short or wrong
file fails even if its maker is wrong the same way; and its lines must be what the tool writes.

  python3 tests/test_table_costs_cards.py
"""
import collections, gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "costs_cards.tsv.gz")


def committed():
    with gzip.open(TABLE, "rb") as f:
        return f.read()


class CostsCards(unittest.TestCase):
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
        self.assertEqual((len(cases), sum(given["phone"] for given, _ in cases)), (78, 14))
        self.assertEqual(sorted(done), ["card.add", "card.change", "card.photo", "card.photo.off", "card.remove"])
        self.assertEqual(sorted(tables), ["insurance_plans"])
        self.assertEqual(fields, set())
        most = max(files for _, said in cases for *_, files in said)
        self.assertGreaterEqual(most, 3, "several photos' files at once")

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("costs_cards")
        self.assertTrue(committed() == pycompat_data.data("costs_cards"),
                        "costs_cards.tsv.gz doesn't hold what `python3 tools/pycompat_data.py costs_cards` writes")


if __name__ == "__main__":
    unittest.main()
