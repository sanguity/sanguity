"""The table text_decode (tools/pycompat_tables/text_decode.py), which holds how crates/records makes bytes into text to
what the server's OFX reader does. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_text_decode.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "text_decode.tsv")
LINES = 1400

SPECIAL = [   # (bytes in hex, the declared encoding, the text)
    ("efbbbf61", "cp1252", "a"),
    ("fffe6100", "", "a"),
    ("80", "cp1252", "\u20ac"),
    ("81", "cp1252", "\ufffd"),
    ("80", "latin-1", "\x80"),
    ("e282", "utf-8", "\ufffd"),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class TextDecode(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(raw, declared): json.loads(said) for raw, declared, said in rows}
        for raw, declared, said in SPECIAL:
            with self.subTest((raw, declared)):
                self.assertIn((raw, declared), found)
                self.assertEqual(found[raw, declared], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("text_decode")
        self.assertTrue(committed() == pycompat_data.data("text_decode"),
                        "text_decode.tsv isn't what `python3 tools/pycompat_data.py text_decode` writes")


if __name__ == "__main__":
    unittest.main()
