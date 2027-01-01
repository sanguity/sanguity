#!/usr/bin/env python3
"""The table apple (tools/pycompat_tables/apple.py), which holds what crates/records reads of Apple Health exports to the
server's. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong the
same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_apple.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "apple.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Apple(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        counts = collections.Counter(name for name, _, _ in rows)
        self.assertEqual(counts["recorded"], 6)
        self.assertGreaterEqual(counts["parse"], 250)
        self.assertGreaterEqual(counts["find"], 28)
        said = [json.loads(s) for name, _, s in rows if name == "parse"]
        read = [s for s in said if "data" in s]
        self.assertGreater(len(read), 200)
        for part, least in (("metrics", 150), ("exercise", 50), ("ecg", 2), ("bp_readings", 50),
                            ("temp_readings", 40), ("heights", 40), ("cycle", 2)):
            self.assertGreater(sum(1 for s in read if s["data"]["watch"].get(part)), least, part)
        self.assertGreater(sum(1 for s in read if s["data"]["events"] or s["data"]["labs"]), 8)
        # the fixed upload of two devices: the fuller one's steps, never the sum
        steps = read[3]["data"]["watch"]["metrics"][0]
        self.assertEqual((steps["key"], steps["pts"]), ("steps", [["2026-03-02", 150]]))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("apple")
        self.assertTrue(committed() == pycompat_data.data("apple"),
                        "apple.tsv isn't what `python3 tools/pycompat_data.py apple` writes")


if __name__ == "__main__":
    unittest.main()
