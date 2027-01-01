"""The table records_own (tools/pycompat_tables/records_own.py), which holds the Rust's lists of what people write to
server/'s. It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_own.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_own.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class RecordsOwn(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 1_600_000)
        listed = [a for _, said in rows("problems") for a in said[2][0]]
        for key in ("said", "ended", "note"):
            self.assertTrue(any(key in a for a in listed), key)
        self.assertTrue(any(said[1] for _, said in rows("problems")))
        self.assertTrue(any(hidden for _, (_, hidden, _) in rows("family")))
        self.assertTrue(any("photos" in e for _, said in rows("journal") for e in said))
        self.assertTrue(any("import" in q for _, (said, _) in rows("requests") for q in said))

    def test_a_few_written_by_hand(self):
        severe, ended = (said for _, said in rows("problems")[:2])
        self.assertEqual([(a["severity"], a["src"]) for a in severe[2][0]], [("Severe", "B")])
        self.assertEqual(ended[2][0][0]["ended"], [["resolved", ["B"]]])
        words = {args[0]: said for args, said in rows("words")}
        self.assertEqual(words["CRITH"], ["High", True, True, True, False])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_own")
        self.assertTrue(committed() == pycompat_data.data("records_own"),
                        "run python3 tools/pycompat_data.py records_own and commit what it writes")


if __name__ == "__main__":
    unittest.main()
