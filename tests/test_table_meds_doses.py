"""The table meds_doses (tools/pycompat_tables/meds_doses.py), which gives the Rust what the server makes of a dose that is
logged or brought back by an export. It is checked against values written down here, and must be byte for
byte what the tool writes.

  python3 tests/test_table_meds_doses.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "meds_doses.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(f[1]), json.loads(f[2]))
            for f in (line.split("\t") for line in committed().decode("ascii").splitlines()) if f[0] == name]


class MedsDoses(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        sent = {"med": "examplol", "t": "2026-11-15T08:00", "status": "taken", "note": None, "slot": None, "amount": None,
                "unit": None, "asneeded": False}
        kept = {"med": "examplol", "name": "Examplol 10 mg", "t": "2026-11-15T08:00", "status": "taken", "note": "", "slot": None,
                "amount": None, "unit": ""}
        checked = [(args[3], said) for args, said in rows("check")]
        self.assertIn((sent, kept), checked)
        self.assertIn(({**sent, "slot": "08:60"}, "The scheduled time is HH:MM."), checked)
        self.assertIn(({**sent, "t": "2026-02-30T08:00"}, "That date or time doesn't exist."), checked)
        self.assertIn(({**sent, "asneeded": True}, {**kept, "asneeded": True}), checked)
        self.assertEqual([said for args, said in rows("export") if args[1] == "x"], ["it isn't an object"])

    def test_every_answer_is_in_it(self):
        self.assertEqual({said if isinstance(said, str) else type(said) for _, said in rows("until")},
                         {"as it is", "ahead", dict, type(None)})
        self.assertTrue({"", "Asia/Tokyo", "Europe/Paris"} <= {said for _, said in rows("zone")})

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("meds_doses"),
                        "run python3 tools/pycompat_data.py meds_doses and commit what it writes")


if __name__ == "__main__":
    unittest.main()
