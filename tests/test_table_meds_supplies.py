"""The table meds_supplies (tools/pycompat_tables/meds_supplies.py), which holds what the Rust keeps of a medication's
supply settings to server/med_supply.py's. It is checked against values written down here, and must be byte for byte
what the tool writes.

  python3 tests/test_table_meds_supplies.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "meds_supplies.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class MedsSupplies(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_800_000)
        parts = {part for _, said in rows("changes") for part in said}
        self.assertEqual(parts, {"usual", "lead", "remind.on", "remind.off", "uncounted", "counted"})
        kept = [(args[0].get("counts") or [], said["counts"]) for args, said in rows("clean") if isinstance(said, dict)]
        self.assertTrue(any(len(given) > 20 == len(now) for given, now in kept), "the latest 20")
        self.assertTrue(any("here" in counted and "supply" in counted for _, (counted, _) in rows("back")))

    def test_a_few_written_by_hand(self):
        said = {json.dumps(args[0]): said for args, said in rows("clean")}

        def of(**given):
            return said[json.dumps({"med": "fictionol", **given})]
        for name, taken, refused in (("usual_days", (1, 400), (0, 401)), ("lead", (1, 60), (0, 61))):
            for n in taken:
                self.assertEqual(of(**{name: n})[name], n)
            for n in refused:
                self.assertIsInstance(of(**{name: n}), str)
        self.assertEqual(of(usual_qty={"amount": 0.00006, "unit": "ml"})["usual_qty"], {"amount": 0.0001, "unit": "ml"})
        self.assertEqual(of(usual_qty={"amount": 0.00004, "unit": "ml"}),
                         "Give the usual quantity as a number above 0, at most 100,000.")

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("meds_supplies"),
                        "run python3 tools/pycompat_data.py meds_supplies and commit what it writes")


if __name__ == "__main__":
    unittest.main()
