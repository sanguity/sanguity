"""The table unpack (tools/pycompat_tables/unpack.py), which holds the unpacking of a zip in crates/records to 0.4.2's.
It is checked against values written down here, so a short or wrong file fails even if its maker is wrong the same way;
and it must be byte for byte what the tool writes.

  python3 tests/test_table_unpack.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "unpack.tsv")
LINES = 509

SPECIAL = {
    "a file too many": {"refused": "export.zip holds 3 files: more than an upload can hold (7 files).", "status": 413},
    "a password": {"refused": "export.zip is password-protected. Upload it unprotected.", "status": 400},
    "goes up": {"refused": "export.zip: A path can't go up a folder with .. ('../a').", "status": 400},
    "zeros past the ratio": {"refused": "export.zip unpacks to far more than its size (at z): it looks like a zip "
                                        "bomb, so it was refused.", "status": 413},
    "files into 'a/b/'": {"files": [["a/b/a.txt", 42, 2457373605], ["a/b/d/b.txt", 42, 2457373605],
                                    ["a/b/z.zip", 4, 43181039]]},
}


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Unpack(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {json.loads(name): json.loads(said) for name, _, _, said in rows}
        self.assertEqual(len(found), LINES)
        for name, said in SPECIAL.items():
            with self.subTest(name):
                self.assertEqual(found[name], said)
        self.assertIn("hkcategorytypeidentifiersexualactivity", found["left out, tracking True"])
        self.assertNotIn("menstrual_flow", found["left out, tracking True"])
        self.assertIn("menstrual_flow", found["left out, tracking False"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("unpack")
        self.assertTrue(committed() == pycompat_data.data("unpack"),
                        "unpack.tsv isn't what `python3 tools/pycompat_data.py unpack` writes")


if __name__ == "__main__":
    unittest.main()
