"""The table rows_login (tools/pycompat_tables/rows_login.py), which holds the accounts, sessions, known browsers,
recovery codes, passkeys and provider identities of crates/store to 0.4.2's, step by step. It is checked against values
written down here, so a short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte
what the tool writes.

  python3 tests/test_table_rows_login.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "store", "tests", "data", "rows_login.tsv")
LINES = 562

SPECIAL = [   # (a step, its arguments, what 0.4.2 gives)
    ("session.end_own", [1, 2], False),   # (another's session)
    ("code.spend", [1831536126, 2, "h1:00000000000000000000000000000051:2397dec11cb2359236714275ec38101aaafd6551217c6e1"
                                   "0ac5632f7eb9b7c89"], True),
    ("passkey.read", ["made-up-credential-one", "localhost"], None),
    ("identity.link", [1831536128, 1, "https://id.example.com", "subject-three", None, None], "another"),
    ("identity.unlink", [1, 1], "Robin \u00c9xample"),   # (a name the store crate sealed)
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Login(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {}
        for name, args, gave in rows:
            found.setdefault((name, args), []).append(json.loads(gave))
        for name, args, gave in SPECIAL:
            with self.subTest(name):
                self.assertIn(gave, found.get((name, json.dumps(args)), []))
        # a session of the account whose authenticator's secret the store crate sealed, read by 0.4.2
        self.assertEqual([gave["totp"] for gave in found[("session.read", json.dumps(
            [1831536188, "07-made-up-token-of-a-session", False]))]], ["JBSWY3DPEHPK3PXP"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("rows_login")
        self.assertTrue(committed() == pycompat_data.data("rows_login"),
                        "rows_login.tsv isn't what `python3 tools/pycompat_data.py rows_login` writes")


if __name__ == "__main__":
    unittest.main()
