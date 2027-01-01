"""The table offsite_copy (tools/pycompat_tables/offsite_copy.py): a copy 0.4.2 sealed, which crates/store has to open, and
one crates/store sealed, which 0.4.2 has to open. It is checked against values written down here, and must be byte for
byte what the tool writes.

  python3 tests/test_table_offsite_copy.py
"""
import hashlib, os, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "store", "tests", "data", "offsite_copy.tsv")
PLAIN = b"Zq7 fictional backup bytes!"
# V8 of tests/test_offsite.py, computed apart from the code
PYTHON = ("53475331ac8a5c8500000000000000001000001b9e15f8efb78052b6aeaafd2f9541b3fb8da9d1512283ae9707be3790e5dd12fcfbfa99981a77"
          "69bcec78")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class OffsiteCopy(unittest.TestCase):
    def rows(self):
        return {r[0]: r[1:] for r in (line.split("\t") for line in committed().decode("ascii").splitlines())}

    def test_the_committed_table(self):
        rows = self.rows()
        self.assertEqual(sorted(rows), ["python", "rust"])
        self.assertEqual(rows["python"][1], PYTHON)
        for by, (plain, sealed, sha256) in rows.items():
            self.assertEqual(bytes.fromhex(plain), PLAIN, by)
            self.assertEqual(hashlib.sha256(bytes.fromhex(sealed)).hexdigest(), sha256, by)
        self.assertNotEqual(rows["rust"][1], PYTHON)

    def test_the_server_opens_both(self):
        from server import offsite
        for by, (plain, sealed, _) in self.rows().items():
            with self.subTest(by), tempfile.TemporaryDirectory() as folder:
                copy, dest = os.path.join(folder, "copy.sge"), os.path.join(folder, "backup")
                with open(copy, "wb") as f:
                    f.write(bytes.fromhex(sealed))
                self.assertEqual(offsite.unseal_file(copy, dest, [bytes(range(32))]), "ac8a5c85")
                with open(dest, "rb") as f:
                    self.assertEqual(f.read(), bytes.fromhex(plain))

    def test_the_tool_writes_the_same_table(self):
        pycompat_data.require("offsite_copy")
        self.assertEqual(pycompat_data.data("offsite_copy"), committed())


if __name__ == "__main__":
    unittest.main()
