"""The table meds_doses_near (tools/pycompat_tables/meds_doses_near.py), which gives the Rust which doses near one that
is logged the server asks about, and in what words. It is checked against values written down here, and must be byte for
byte what the tool writes.

  python3 tests/test_table_meds_doses_near.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "meds_doses_near.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(f[1]), json.loads(f[2]))
            for f in (line.split("\t") for line in committed().decode("ascii").splitlines()) if f[0] == name]


class MedsDosesNear(unittest.TestCase):
    def test_a_few_written_by_hand(self):
        # the first found takes the time the dose is for, and the next time it is for has another
        self.assertEqual([said for _, said in rows("unseen")][:4], [[2, 3], [3], [], [1]])
        self.assertTrue({0, 1, 2, 3} <= {len(said) for _, said in rows("unseen")})
        said = [said[0] for _, said in rows("said")]
        self.assertTrue(any("; and 37 more." in words for words in said))
        self.assertTrue(any(words.startswith("Not logged. A dose of this came from Example Health (") for words in said))
        self.assertTrue(any(app == "a" * 60 for _, doses in rows("phone") for _, _, _, app in doses))

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("meds_doses_near"),
                        "run python3 tools/pycompat_data.py meds_doses_near and commit what it writes")


if __name__ == "__main__":
    unittest.main()
