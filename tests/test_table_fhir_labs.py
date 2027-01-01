"""The table fhir_labs (tools/pycompat_tables/fhir_labs.py), which holds the lab results, reports, documents and home
readings that crates/records makes of FHIR resources to the server's. It is checked against values written down here, so
a short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_fhir_labs.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "fhir_labs.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class FhirLabs(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        counts = collections.Counter(name for name, _, _ in rows)
        self.assertEqual(counts["recorded"], 6)
        self.assertGreaterEqual(counts["parse"], 490)
        said = [json.loads(s) for name, _, s in rows if name == "parse"]
        read = [s for s in said if s != "shape" and "data" in s]
        self.assertGreater(len(read), 350)
        for part, least in (("events", 300), ("labs", 300), ("watch", 60)):
            self.assertGreater(sum(1 for s in read if s["data"].get(part)), least, part)
        for part in ("waves", "withdrawn", "unsure"):
            self.assertTrue(any(s[part] for s in read), part)
        # the fixed uploads: sixty text results stay, and a corrected result takes the place of the one before it
        self.assertEqual(len(read[0]["data"]["labs"][0]["txt"]), 60)
        self.assertEqual([p[1] for p in read[1]["data"]["labs"][0]["pts"]], [6])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("fhir_labs")
        self.assertTrue(committed() == pycompat_data.data("fhir_labs"),
                        "fhir_labs.tsv isn't what `python3 tools/pycompat_data.py fhir_labs` writes")


if __name__ == "__main__":
    unittest.main()
