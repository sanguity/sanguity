"""The table codec (tools/pycompat_tables/codec.py), which holds crates/pycompat's decoding to Python's. It is checked on
its own, against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and
it must be byte for byte what the tool writes.

  python3 tests/test_table_codec.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "codec.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


CASES = {
    ("utf-8-sig", "efbbbfefbbbf61"): ("text", "\ufeffa"),
    ("utf-8-sig", "ef"): ("text", ""),
    ("utf-8-sig", "efbb"): ("text", ""),
    ("utf-8-sig cut", "61eda0"): ("text", "a"),
    ("utf-8-sig cut", "eda080"): ("error", "'utf-8' codec can't decode byte 0xed in position 0: "
                                  "invalid continuation byte"),
    ("utf-16 cut", "fffe610000d841"): ("text", "a"),
    ("utf-16 cut", "fffe00d800d8"): ("error", "'utf-16-le' codec can't decode bytes in position 2-3: "
                                     "illegal UTF-16 surrogate"),
    ("cp1252", "818d8f909d"): ("text", "\ufffd" * 5),
    ("cp1252", "80"): None,
    ("utf-16", "fffe00d84100"): ("error", "'utf-16-le' codec can't decode bytes in position 2-3: "
                                 "illegal UTF-16 surrogate"),
    ("utf-16", "fffe610062"): ("error", "'utf-16-le' codec can't decode byte 0x62 in position 4: truncated data"),
    ("utf-16", "feffd800"): ("error", "'utf-16-be' codec can't decode bytes in position 2-3: unexpected end of data"),
}


class Codec(unittest.TestCase):
    def test_the_committed_table(self):
        found = {(codec, raw): (kind, json.loads(said)) for codec, raw, kind, said in rows()}
        self.assertGreater(len(rows()), 2000)
        for key, outcome in CASES.items():
            if outcome:
                with self.subTest(key):
                    self.assertEqual(found.get(key), outcome)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("codec")
        self.assertTrue(committed() == pycompat_data.data("codec"),
                        "codec.tsv isn't what `python3 tools/pycompat_data.py codec` writes")


if __name__ == "__main__":
    unittest.main()
