"""The table fhir_clinical (tools/pycompat_tables/fhir_clinical.py), which holds the conditions, allergies, medicines,
visits, vaccines, family history and messages that crates/records makes of FHIR resources to the server's. It is checked
against values written down here, so a short or wrong file fails even if its maker is wrong the same way; and it must be
byte for byte what the tool writes.

  python3 tests/test_table_fhir_clinical.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "fhir_clinical.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class FhirClinical(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        counts = collections.Counter(name for name, _, _ in rows)
        self.assertEqual(counts["recorded"], 6)
        self.assertGreaterEqual(counts["parse"], 740)
        said = [json.loads(s) for name, _, s in rows if name == "parse"]
        read = [s for s in said if s != "shape" and "data" in s]
        self.assertGreater(len(read), 600)
        for part, least in (("problems", 250), ("upcoming", 40), ("familyHistory", 40), ("events", 400)):
            self.assertGreater(sum(1 for s in read if s["data"].get(part)), least if part != "problems" else 200, part)
        events = collections.Counter(e["k"] for s in read for e in s["data"]["events"])
        for kind in ("med", "rx", "visit", "stay", "procedure", "imaging", "immunization", "message", "appt_msg"):
            self.assertGreater(events[kind], 10, kind)
        # the first fixed upload is a refuted allergy alone: nothing is listed, and the upload has nothing to show
        self.assertIn("no records Sanguity can show yet", said[0]["error"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("fhir_clinical")
        self.assertTrue(committed() == pycompat_data.data("fhir_clinical"),
                        "fhir_clinical.tsv isn't what `python3 tools/pycompat_data.py fhir_clinical` writes")


if __name__ == "__main__":
    unittest.main()
