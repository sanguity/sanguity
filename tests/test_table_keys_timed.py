"""The table keys_timed (tools/pycompat_tables/keys_timed.py), which holds the keys made of a time of crates/records to the
server's. It is checked on its own, against values written down here, so a short or wrong file fails even if its maker
is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_keys_timed.py
"""
import hashlib, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "keys_timed.tsv")
LINES = 441



def sha(text, digits=16):
    return hashlib.sha256(text.encode()).hexdigest()[:digits]


START, THERE = "2026-01-02T09:30:00+00:00", "2026-01-02T04:30:00-05:00"
RUN = "HKWorkoutActivityTypeRunning"
SPECIAL = [   # (function, arguments, what the server gives)
    ("workout", [START, START, RUN], "apple-health:workout:" + sha(f"{START}|{START}|{RUN}")),
    ("ecg", ["ecg", THERE], "ecg:" + sha(f"ecg|{START}")),
    ("ecg", ["rhythm", "0001-01-01T00:00:00+01:00"], "!"),
    ("app_dose", ["Made Up", None, START, None], sha(f"made up|{START}|", 24)),
    ("app_dose", ["", "Nickname", "2026-01-02T04:30:00-05:00", None], sha(f"nickname|{THERE}|", 24)),
    ("app_dose", [None, " ", "2026-01-02T15:00:00+05:30", None], None),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class KeysTimed(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): said if said == "!" else json.loads(said) for name, args, said in rows}
        self.assertEqual(len(found), LINES, "a row twice")
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("keys_timed")
        self.assertTrue(committed() == pycompat_data.data("keys_timed"),
                        "keys_timed.tsv isn't what `python3 tools/pycompat_data.py keys_timed` writes")


if __name__ == "__main__":
    unittest.main()
