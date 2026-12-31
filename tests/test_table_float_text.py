"""The table float_text (tools/pycompat_tables/float_text.py), which holds crates/pycompat's parse_float to Python's
float() of a string. It is checked on its own, against this Python and against values written down here, and it must be
byte for byte what the tool writes.

  python3 tests/test_table_float_text.py
"""
import json, os, struct, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TEXTS = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "float_text.tsv")
LINES = 300
SPECIAL = {   # text: what float() makes of it
    "-0": "8000000000000000", "1E2": "4059000000000000", "1_000": "408f400000000000", "1__0": "!",
    "-inf": "fff0000000000000", "nan": "7ff8000000000000", "-nan": "fff8000000000000", "": "!", "0x10": "!",
    "\xa0" "1.5": "3ff8000000000000",
    # spaces to strip(), not to float()
    "\x1c" "1.5": "!", "\x1d" "1.5": "!", "\x1e" "1.5": "!", "\x1f" "1.5": "!",
    "\u0661.\u0665e\u0661": "402e000000000000",
}


class FloatText(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("float_text")
        with open(TEXTS, "rb") as f:
            data = f.read()
        self.assertNotIn(b"\r", data)
        rows = [line.split("\t") for line in data.decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        table = {json.loads(text): result for text, result in rows}
        self.assertEqual(len(table), LINES, "a string twice")
        for text, result in table.items():
            try:
                right = struct.pack(">d", float(text)).hex()
            except ValueError:
                right = "!"
            self.assertEqual(result, right, ascii(text))
        self.assertEqual({text: table.get(text) for text in SPECIAL}, SPECIAL)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("float_text")
        with open(TEXTS, "rb") as f:
            self.assertTrue(f.read() == pycompat_data.data("float_text"),
                            "run python3 tools/pycompat_data.py float_text and commit what it writes")


if __name__ == "__main__":
    unittest.main()
