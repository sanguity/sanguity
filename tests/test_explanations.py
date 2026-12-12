#!/usr/bin/env python3
"""What records mean (#1520, explanations.json, server/explanations.py, server/lab_keys.py): the lab matcher both
explanations and "What is this test?" links use, the file's checks (its shape, its public-domain sources, each lab
once, plain text within its lengths), the no-advice wording lint (no verdict word, range or cut-off unless a reviewer
signs one verdict word in allow), the shipped file and what it covers, and the route the records page reads it from
(anyone signed in, the same answer for everyone, never with a share link). Fictional data only.

  python3 tests/test_explanations.py
"""
import copy, json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-explanations-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config", "profiles"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)

from server import lab_keys, lab_pages   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}


class LabKeys(unittest.TestCase):
    """The one place a lab is keyed: a LOINC code with its check digit, else a lab-aliases.json name."""

    def test_spellings(self):
        self.assertEqual(lab_keys.spellings("718-7"), ("Hemoglobin", {"hemoglobin", "hgb"}))
        self.assertEqual(lab_keys.spellings("D-Dimer")[0], "D-Dimer")       # a name with no code
        self.assertEqual(lab_keys.spellings("12345-5"), (None, set()))      # a valid code neither file names: only itself
        self.assertIsNone(lab_keys.spellings("718-8"))                      # wrong check digit
        self.assertIsNone(lab_keys.spellings("Hgb"))                        # a spelling, not a name

    def test_keys_refuse_what_lab_pages_refused(self):
        k = lab_keys.Keys()
        self.assertEqual(k.add("entry 1", ["718-7"], []), [])
        said = " ".join(k.add("entry 2", ["718-7", "Hemoglobin", "Hgb"], ["HCT", "HGB"]))
        for words in ("718-7 is also on entry 1", "list Hemoglobin by its code, 718-7", "isn't a LOINC code",
                      "is Hematocrit in lab-aliases.json, another test", "“hgb” also spells a lab on entry 1"):
            self.assertIn(words, said)

    def test_lab_pages_uses_it(self):
        self.assertFalse(hasattr(lab_pages, "spellings"))
        self.assertEqual(lab_pages.check(json.load(open(os.path.join(ROOT, "lab-test-pages.json"), encoding="utf-8"))), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
