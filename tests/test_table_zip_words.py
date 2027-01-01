"""The table zip_words (tools/pycompat_tables/zip_words.py), which holds the zip reader in crates/records to what 0.4.2
makes of a zip with Python's zipfile. It is checked against values written down here, so a short or wrong file fails
even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_zip_words.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "zip_words.tsv")
LINES = 764

SPECIAL = {   # a case: why its list isn't read, or why its first entry isn't, or what its entries are named
    "not a zip": ("open", ["BadZipFile", "File is not a zip file"]),
    "two disks": ("open", ["BadZipFile", "zipfiles that span multiple disks are not supported"]),
    "encrypted": ("error", ["RuntimeError", "File 'a.txt' is encrypted, password required for extraction"]),
    "bad crc": ("error", ["BadZipFile", "Bad CRC-32 for file 'a.txt'"]),
    "header magic": ("error", ["BadZipFile", "Bad magic number for file header"]),
    "other packing": ("error", ["NotImplementedError", "That compression method is not supported"]),
    "names twice": ("names", ["a.txt", "a.txt"]),
    "unicode path": ("names", ["né.txt"]),
    "path 3": ("refused", "GoesUp"),
    "path 4": ("refused", "NotRelative"),
}


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class ZipWords(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {json.loads(name): json.loads(said) for name, _, said in rows}
        self.assertEqual(len(found), LINES)
        for name, (kind, said) in SPECIAL.items():
            with self.subTest(name):
                self.assertIn(name, found)
                got = (found[name]["open"] if kind == "open" else found[name]["entries"][0]["error"]
                       if kind == "error" else found[name]["entries"][0]["refused"] if kind == "refused"
                       else [e["name"] for e in found[name]["entries"]])
                self.assertEqual(got, said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("zip_words")
        self.assertTrue(committed() == pycompat_data.data("zip_words"),
                        "zip_words.tsv isn't what `python3 tools/pycompat_data.py zip_words` writes")


if __name__ == "__main__":
    unittest.main()
