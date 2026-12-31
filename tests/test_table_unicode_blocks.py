"""The table unicode_blocks (tools/pycompat_tables/unicode_blocks.py), which holds crates/pycompat's text functions to
Python's for every character, and crates/pycompat/src/unicode_tables.rs, which tools/make_unicode_tables.py writes. Both
must be byte for byte what their tools write.

  python3 tests/test_table_unicode_blocks.py
"""
import hashlib, os, re, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "unicode_blocks.tsv")
RUST = os.path.join(ROOT, "crates", "pycompat", "src", "unicode_tables.rs")


def read(path):
    with open(path, "rb") as f:
        return f.read()


class UnicodeBlocks(unittest.TestCase):
    def test_the_committed_table(self):
        data = read(TABLE)
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        lines = data.decode("ascii").splitlines()
        self.assertEqual(len(lines), 4352 - 8)   # every block of 0..10FFFF but the surrogates' 8
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{4}\t[0-9a-f]{64}", line) for line in lines))
        blocks = [int(line[:4], 16) for line in lines]
        self.assertEqual(blocks, [b for b in range(4352) if not 0xD8 <= b <= 0xDF])

    def test_what_is_hashed_written_by_hand(self):
        """A block of private use characters: nothing changes them, so what is hashed can be written here"""
        pycompat_data.require("unicode_blocks")
        data = b""
        for point in range(0xE000, 0xE100):
            c = chr(point)
            fields = (c, c, c, c, "C", "-", "0", "0", "0", "a" + c + "\u03c3", c + "\u03c3", "a\u03c2" + c)
            marked = "a\u0315" + c + "\u0300\u0323"
            # the marks before c reorder with nothing; those after it swap: class 220 goes before 230
            nfc = "a\u0315" + c + "\u0323\u0300"
            self.assertNotEqual(marked, nfc)
            data += b"".join(part.encode() + b"\xff" for part in fields + (nfc, nfc))
        line = f"00e0\t{hashlib.sha256(data).hexdigest()}"
        self.assertIn(line, read(TABLE).decode("ascii").splitlines())

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("unicode_blocks")
        self.assertTrue(read(TABLE) == pycompat_data.data("unicode_blocks"),
                        "run python3 tools/pycompat_data.py unicode_blocks and commit what it writes")

    def test_the_rust_tables_are_what_their_tool_writes(self):
        pycompat_data.require("unicode_blocks")
        tool = os.path.join(ROOT, "tools", "make_unicode_tables.py")
        self.assertTrue(os.path.isfile(tool), "no tools/make_unicode_tables.py")
        import make_unicode_tables
        self.assertTrue(read(RUST) == make_unicode_tables.text().encode("ascii"),
                        "run python3 tools/make_unicode_tables.py and commit what it writes")


if __name__ == "__main__":
    unittest.main()
