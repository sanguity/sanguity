"""The table kinds_wrong (tools/pycompat_tables/kinds_wrong.py), which holds the kinds of value that crates/records
asks of a record to the server's. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_kinds_wrong.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "kinds_wrong.tsv")
LINES = 3386

SPECIAL = [   # (data, what the server says of it, and the phone where it says otherwise)
    ({'built': 5}, ["data['built'] must be text"], None),
    ({'outOfPocket': {'payments': 5}}, ["data['outOfPocket']: its payments must be a list"], None),
    ({'clinicWeights': 'x'}, ["data['clinicWeights'] must be a list"], None),
    ({'watch': {'metrics': 5, 'tz': 5}}, ["the watch data's metrics must be a list", "the watch data's tz must be text"], None),
]

FIELDS = ["event: Fields", "event.t: When", "event.end: End", "event.k: Code", "event.title: Name", "detail.url: Code",
          "detail.ids: Once", "detail.keys[]: Key", "meta.problems[].dated: Phones"]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class KindsWrong(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {args: json.loads(said) for name, args, said in rows if name == "data"}
        for data, server, phone in SPECIAL:
            args = json.dumps([data])
            with self.subTest(args):
                self.assertIn(args, found)
                self.assertEqual(found[args], [server, phone])

    def test_the_committed_table_has_the_kinds(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        found = [json.loads(said) for name, _, said in rows if name == "field"]
        self.assertEqual([f for f in FIELDS if f not in found], [])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("kinds_wrong")
        self.assertTrue(committed() == pycompat_data.data("kinds_wrong"),
                        "kinds_wrong.tsv isn't what `python3 tools/pycompat_data.py kinds_wrong` writes")


if __name__ == "__main__":
    unittest.main()
