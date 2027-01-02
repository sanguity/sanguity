"""The table signin (tools/pycompat_tables/signin.py), which holds the Rust server's sign-in to the Python server's. It
is checked against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and
it must be byte for byte what the tool writes.

  python3 tests/test_table_signin.py
"""
import gzip, json, os, sys, unittest
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "signin.tsv.gz")

SPECIAL = [   # (a kind, the cells before the last, the last)
    ("p", ["sanguityannsanguity", "ann", 12], "Don't build the password from the username or the word Sanguity."),
    ("p", ["abcd", "ann", 12], "Use at least 12 characters. A few unrelated words make a strong, memorable password."),
    ("s", ["abcd-efgh-jklm"], "ABCD-EFGH-JKLM"),
    ("c", [["sg_session=one; sg_session=two"], "sg_session"], "two"),
    ("c", [["sg_session=" + "x" * 201], "sg_session"], None),
    ("k", [False, "", "start one"], ["sg_session=TOKEN; HttpOnly; Max-Age=43200; Path=/; SameSite=strict"]),
    ("k", [True, "", "known"], ["sg_device=TOKEN; HttpOnly; Max-Age=31536000; Path=/api/login; SameSite=strict; Secure"]),
    ("d", [0], "Thu, 01 Jan 1970 00:00:00 GMT"),
]


def rows():
    with gzip.open(TABLE, "rb") as f:
        text = f.read().decode("ascii")
    return [(line.split("\t")[0], [json.loads(c) for c in line.split("\t")[1:]]) for line in text.splitlines()]


class SignIn(unittest.TestCase):
    def test_the_committed_table(self):
        found = rows()
        counts = Counter(kind for kind, _ in found)
        self.assertEqual(counts, {"g": 360, "u": 583, "p": 6509, "s": 303, "c": 1516, "k": 30, "d": 103, "h": 33,
                                  "o": 3000, "t": 194, "e": 12, "i": 100})
        self.assertGreater(sum(1 for k, cells in found if k == "p" and "breached" in (cells[-1] or "")), 3000)
        # waits longer than any but an account's hour gives
        self.assertTrue(any((w or 0) > 900 for k, cells in found if k == "t" for w in cells[1]))
        for kind, before, last in SPECIAL:
            with self.subTest(kind=kind, before=before):
                given = [cells[-1] for k, cells in found if k == kind and cells[:-1] == before]
                self.assertIn(last, given)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("signin")
        with gzip.open(TABLE, "rb") as f:
            committed = f.read()
        self.assertTrue(committed == "".join(line + "\n" for line in pycompat_data.table("signin").lines()).encode(),
                        "signin.tsv.gz isn't what `python3 tools/pycompat_data.py signin` writes")


if __name__ == "__main__":
    unittest.main()
