#!/usr/bin/env python3
"""The table apple_rewrite (tools/pycompat_tables/apple_rewrite.py), which holds what crates/records writes of an Apple
Health export without some records to the server's. It is checked against values written down here, so a short or wrong
file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_apple_rewrite.py
"""
import base64, collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "apple_rewrite.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class AppleRewrite(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        counts = collections.Counter(name for name, _, _ in rows)
        self.assertEqual(counts["recorded"], 6)
        self.assertGreaterEqual(counts["without"], 640)
        said = [(json.loads(a), json.loads(s)) for _, a, s in rows]
        left = [s for _, s in said if s.get("n")]
        self.assertGreater(len(left), 200)
        self.assertGreater(sum(1 for _, s in said if "error" in s), 100)
        # the fixed document of one record to leave out between two others: its line goes, and nothing else
        one = next(s for a, s in said if a[0] == "one" and a[2][-1].endswith("sexualactivity") and len(a[2]) == 5)
        kept = '<Record type="HKQuantityTypeIdentifierStepCount" value="7"/>'
        self.assertEqual((one["n"], base64.b64decode(one["out"]).decode()),
                         (1, '<?xml version="1.0" encoding="UTF-8"?>\n<HealthData>\n '
                             + kept + "\n " + kept + "\n</HealthData>\n"))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("apple_rewrite")
        self.assertTrue(committed() == pycompat_data.data("apple_rewrite"),
                        "apple_rewrite.tsv isn't what `python3 tools/pycompat_data.py apple_rewrite` writes")


if __name__ == "__main__":
    unittest.main()
