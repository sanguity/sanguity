"""The table fhir_claims (tools/pycompat_tables/fhir_claims.py), which holds the events, details and Costs rows that
crates/records makes of insurance claims in FHIR uploads to the server's. It is checked against values written down
here, so a short or wrong file fails even if its maker is wrong the same way; and it must be byte for byte what the tool
writes.

  python3 tests/test_table_fhir_claims.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "fhir_claims.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class FhirClaims(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        counts = collections.Counter(name for name, _, _ in rows)
        self.assertEqual(counts["recorded"], 9)
        self.assertGreaterEqual(counts["parse"], 647)
        said = [json.loads(s) for name, _, s in rows]
        read = [s for s in said if s != "shape" and "data" in s]
        self.assertGreater(len(read), 550)
        costs = [c for s in read for c in s["data"]["costs"]]
        statuses = collections.Counter(c["status"] for c in costs)
        for status in ("Paid", "Processed", "Pending", "Denied", "Replaced"):
            self.assertGreater(statuses[status], 50, status)
        for c in costs:
            if c["status"] == "Replaced":
                self.assertEqual((c["billed"], c["paid"], c["owe"]), (0.0, 0.0, 0.0))
        self.assertGreater(sum(1 for c in costs if c["cat"] == "Hospital stay (facility)"), 10)
        blue = next(json.loads(s) for name, a, s in rows if name == "recorded" and json.loads(a)[0] == "blue-button")
        self.assertEqual([(c["billed"], c["paid"], c["owe"]) for c in blue["data"]["costs"]],
                         [(255.0, 126.5, 28.0), (1250.0, 0.0, 0.0), (0.0, 0.0, 0.0), (160.0, 104.0, 16.0),
                          (540.0, 175.0, 65.0), (32.4, 27.4, 5.0)])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("fhir_claims")
        self.assertTrue(committed() == pycompat_data.data("fhir_claims"),
                        "fhir_claims.tsv isn't what `python3 tools/pycompat_data.py fhir_claims` writes")


if __name__ == "__main__":
    unittest.main()
