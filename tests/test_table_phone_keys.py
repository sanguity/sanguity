"""The table phone_keys (tools/pycompat_tables/phone_keys.py), which holds crates/vault's phone backup keys to
server/phone_backup.py. It is checked against values written down here, so a short or wrong file fails even if its maker
is wrong the same way, and it must be byte for byte what the tool writes.

  python3 tests/test_table_phone_keys.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "vault", "tests", "data", "phone_keys.tsv")
ROWS = {"seal": 6, "open": 117, "padded": 3, "tail": 281}
MAGIC = b"SGPHONE2".hex()
# a part without a password, written by hand: the kind, then the body
PART = "00" + (b'{"format":1,"file":"QEFCQ0RFRkdISUpLTE1OT1BRUlNUVVZXWFlaW1xdXl8=",'
               b'"keys":["AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="],"updated":1765497600}').hex()


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class PhoneKeys(unittest.TestCase):
    def rows(self):
        return [line.split("\t") for line in committed().decode("ascii").splitlines()]

    def test_the_committed_table(self):
        rows = self.rows()
        self.assertEqual(dict(collections.Counter(r[0] for r in rows)), ROWS)
        self.assertEqual([r[5] for r in rows if r[0] == "seal"][0], PART)
        self.assertEqual({r[3].split(" ")[0] for r in rows if r[0] == "open"}, {"ok", "!needs", "!wrong", "!damaged"})
        self.assertEqual([r[1:] for r in rows if r[0] == "padded"], [["8191", "ok"], ["8192", "ok"], ["8193", "!damaged"]])
        tails = {r[1]: r[2] for r in rows if r[0] == "tail"}
        self.assertEqual(tails["00000064" + MAGIC], "v2 100")
        self.assertEqual(tails["00000005" + b"SGPHONE1".hex()], "test")
        self.assertEqual(tails["00000005" + b"SGPHONE3".hex()], "newer")
        self.assertEqual(tails["00000005" + b"SGPHONE0".hex()], "notours")
        # the password with spaces around it opens in its one form
        typed = [r for r in rows if r[0] == "open" and json.loads(r[2]) == "  zq7 made-up pa\u00df words\n"]
        self.assertEqual([json.loads(r[3].split(" ")[-1]) for r in typed], ["zq7 made-up pa\u00df words"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("phone_keys")
        self.assertTrue(committed() == pycompat_data.data("phone_keys"),
                        "run python3 tools/pycompat_data.py phone_keys and commit what it writes")


if __name__ == "__main__":
    unittest.main()
