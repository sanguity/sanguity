"""The table sealed_small (tools/pycompat_tables/sealed_small.py), which holds crates/vault's sealed values and keyrings
to server/crypto.py's. It is checked against values written down here, so a short or wrong file fails even if its maker
is wrong the same way, and it must be byte for byte what the tool writes.

  python3 tests/test_table_sealed_small.py
"""
import base64, collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "vault", "tests", "data", "sealed_small.tsv")
LINES = {"key": 2, "sge": 8, "field": 8, "dec": 134, "stale": 134, "keyfile": 407}   # a change to the tool changes them
CURRENT = bytes(range(32))


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(kind):
    return [line.split("\t")[1:] for line in committed().decode("ascii").splitlines() if line.split("\t")[0] == kind]


class SealedSmall(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(b"\r", data)
        lines = data.decode("ascii").splitlines()
        self.assertEqual(collections.Counter(line.split("\t")[0] for line in lines), LINES)
        self.assertEqual(rows("key")[0], ["current", CURRENT.hex()])
        self.assertEqual({(r[0], len(bytes.fromhex(r[1]))) for r in rows("sge")},
                         {(k, n) for k in ("current", "older") for n in (0, 1, 16, 5000)})
        for name, plain, sealed in rows("sge"):
            sealed = bytes.fromhex(sealed)
            self.assertEqual((sealed[:4], len(sealed)), (b"SGE1", len(bytes.fromhex(plain)) + 36))
        self.assertEqual({len(json.loads(r[1])) for r in rows("field")}, {0, 1, 16, 5000})
        files = {json.loads(data): read for data, read in rows("keyfile")}
        key = base64.b64encode(CURRENT).decode()
        self.assertEqual(files[key], CURRENT.hex())
        self.assertEqual(files[key + "=\n"], CURRENT.hex())
        self.assertEqual(files[key + "text\n"], CURRENT.hex())
        self.assertEqual(files[key + "\n# \xe9\n"], "!")
        self.assertEqual(files[""], "!")
        said = {json.loads(text): answer for text, answer in rows("dec")}
        self.assertEqual(said["enc:2:x"], '"enc:2:x"')
        self.assertEqual(said["enc:1:"], "!")

    def test_it_opens_with_the_app(self):
        from server import crypto
        keys = {bytes.fromhex(key)[:32] for _, key in rows("key")}
        ring = {crypto.key_id(k): k for k in keys}
        for _, plain, sealed in rows("sge"):
            self.assertEqual(crypto.unseal(bytes.fromhex(sealed), keys=ring), bytes.fromhex(plain))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("sealed_small")
        # assertTrue: a diff of two files this size says nothing a reader can use
        self.assertTrue(committed() == pycompat_data.data("sealed_small"),
                        "run python3 tools/pycompat_data.py sealed_small and commit what it writes")


if __name__ == "__main__":
    unittest.main()
