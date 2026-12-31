"""The table passwords (tools/pycompat_tables/passwords.py), which holds crates/vault's passwords, tokens and recovery
codes to server/security.py and server/twofactor.py: what it writes, a few values written down here, and that the
committed file is byte for byte what it writes.

  python3 tests/test_table_passwords.py
"""
import collections, hashlib, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

ROWS = {"pepper": 1, "mac": 3, "check": 104, "beyond": 12, "above": 7, "token": 6, "made": 6, "recovery": 182}


def committed():
    with open(pycompat_data.path("passwords"), "rb") as f:
        return f.read()


def rows(kind):
    return [line.split("\t")[1:] for line in committed().decode("ascii").splitlines() if line.split("\t")[0] == kind]


class Passwords(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("passwords")
        self.assertTrue(committed() == pycompat_data.data("passwords"),
                        "run python3 tools/pycompat_data.py passwords and commit what it writes")

    def test_each_kind_of_line(self):
        found = collections.Counter(line.split("\t")[0] for line in committed().decode("ascii").splitlines())
        self.assertEqual(dict(found), ROWS)

    def test_values_written_down(self):
        self.assertEqual(rows("pepper"), [[bytes(range(32)).hex()]])
        self.assertIn([json.dumps("abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"],
                      rows("token"))
        said = [(json.loads(stored), json.loads(typed), ok, stale) for stored, typed, ok, stale in rows("check")]
        # each hash taken with the password it was made from
        self.assertEqual(sum(ok == "1" for _, _, ok, _ in said), 11)
        nul = [(stored.startswith("pepper1:"), ok) for stored, typed, ok, _ in said if "\0" in typed]
        self.assertEqual(nul, [(True, "1"), (False, "1")])
        today = [(typed, ok, stale) for stored, typed, ok, stale in said
                 if stored.startswith("pepper1:$argon2id$v=19$m=65536,t=3,p=4$") and typed.startswith("correct")]
        self.assertEqual(today, [("correct horse battery staple", "1", "0"), ("correct horse battery stapler", "0", "0")])
        # costs above today's: Python takes each and would hash it again
        self.assertEqual({(row[2], row[3]) for row in rows("above")}, {("1", "1")})
        self.assertEqual(sum("m=262144" in row[0] for row in rows("above")), 1)
        # an accent written apart is another password
        self.assertIn(("cafe\u0301 au lait \U0001F600", "0"), [(typed, ok) for _, typed, ok, _ in said])
        self.assertEqual({(row[2], row[3]) for row in rows("beyond")}, {("1", "1")})

    def test_recovery_values_written_down(self):
        plain = json.dumps(hashlib.sha256(b"abcdefgh").hexdigest())
        said = {(row[0], json.loads(row[1])): row[2] for row in rows("recovery")}
        self.assertEqual(said[plain, "ABCD-EFGH"], "1")
        self.assertEqual(said[plain, "abcd\u200befgh"], "0")
        self.assertEqual(said[json.dumps("h1:"), "abcd-efgh"], "!")


if __name__ == "__main__":
    unittest.main()
