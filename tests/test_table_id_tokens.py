#!/usr/bin/env python3
"""The table id_tokens (tools/pycompat_tables/id_tokens.py), which holds the Rust server's check of a sign-in
provider's ID token to server/oidc.py's. It is checked against values written down here, and must be byte for byte
what the tool writes.

  python3 tests/test_table_id_tokens.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

ROWS = {"want": 1, "set": 38, "token": 330}


def committed():
    with open(pycompat_data.path("id_tokens"), "rb") as f:
        return f.read()


def rows(kind):
    return [line.split("\t")[1:] for line in committed().decode("ascii").splitlines() if line.split("\t")[0] == kind]


class IdTokens(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("id_tokens")
        self.assertTrue(committed() == pycompat_data.data("id_tokens"),
                        "run python3 tools/pycompat_data.py id_tokens and commit what it writes")

    def test_each_kind_of_line(self):
        found = collections.Counter(line.split("\t")[0] for line in committed().decode("ascii").splitlines())
        self.assertEqual(dict(found), ROWS)

    def test_answers_written_down(self):
        said = {json.loads(name): json.loads(answer) for name, _, _, answer in rows("token")}
        self.assertEqual(said["good rs256"], ["ok", "kim-subject-1", False, 1800000000, "kim (fictional)", 1])
        self.assertEqual(said["good es256"][0], "ok")
        self.assertEqual(said["exp -119"][0], "ok")
        self.assertEqual(said["exp -120"], ["no", "The sign-in provider's ID token was refused: it has expired.", 1])
        self.assertIn("signed with none", said["unsigned none"][1])
        self.assertIn("signed with HS256", said["mac with the public key"][1])
        self.assertTrue(said['amr ["pwd", "hwk"]'][2])
        self.assertFalse(said['amr ["pwd", "pin"]'][2])


if __name__ == "__main__":
    unittest.main()
