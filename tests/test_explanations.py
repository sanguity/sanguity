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

from server import explanations, lab_keys, lab_pages   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
# a fictional, minimal good file, so the checker is proved apart from the real one
GOOD = {"_about": "What a lab is, in plain words.", "_review": "A second contributor checks each entry.",
        "_style": "Plain English, never what a result means.",
        "sources": {"medlineplus": {"credit": "Adapted from MedlinePlus, U.S. National Library of Medicine",
                                    "licence": "public domain (U.S. government work)"},
                    "sanguity": {"credit": "Written for Sanguity", "licence": "AGPL-3.0, with the app"}},
        "labs": [{"labs": ["718-7"], "measures": "Hemoglobin is a protein in red blood cells that carries oxygen.",
                  "why": "It's part of a complete blood count.", "source": "medlineplus",
                  "checked": ["https://medlineplus.gov/lab-tests/hemoglobin-test/"], "reviewed": False}],
        "panels": [{"id": "cbc", "names": ["Blood count"], "aka": ["CBC W/ AUTO DIFF"],
                    "text": "A complete blood count is a group of tests on the cells in blood.", "source": "medlineplus",
                    "checked": ["https://medlineplus.gov/lab-tests/complete-blood-count-cbc/"],
                    "page": "https://medlineplus.gov/lab-tests/complete-blood-count-cbc/", "reviewed": False}],
        "units": [{"units": ["g/dL"], "says": "grams per decilitre",
                   "text": "Grams in each decilitre, a tenth of a litre, of the fluid tested.", "source": "sanguity"}],
        "terms": [{"id": "plan-paid", "group": "costs", "term": "Plan paid", "where": ["claim", "costs-claims"],
                   "text": "What the insurance plan paid the provider for this claim, as the claims file says.",
                   "source": "sanguity", "checked": ["https://www.healthcare.gov/glossary/"]}]}


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def bad(change, size=None):
    d = copy.deepcopy(GOOD)
    change(d)
    return " ".join(explanations.check(d, size))


L0 = lambda d: d["labs"][0]   # noqa: E731
P0, U0, T0 = (lambda d: d["panels"][0]), (lambda d: d["units"][0]), (lambda d: d["terms"][0])   # noqa: E731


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
        self.assertEqual(lab_pages.check(read(os.path.join(ROOT, "lab-test-pages.json"))), [])


class Check(unittest.TestCase):
    """What explanations.check() refuses: a contributor's draft must pass it, and every fault has its own sentence."""

    def test_the_good_doc_passes(self):
        self.assertEqual(explanations.check(GOOD), [])

    def test_shape_and_sources(self):
        self.assertIn("needs its _style text", bad(lambda d: d.pop("_style")))
        self.assertIn("needs a list of labs", bad(lambda d: d.update(labs=[])))
        self.assertIn("panels, units and terms", bad(lambda d: d.pop("terms")))
        self.assertIn("unknown keys", bad(lambda d: d.update(notes="x")))
        self.assertIn("sources must be among", bad(lambda d: d["sources"].update(wikipedia={"credit": "W", "licence": "CC BY-SA"})))
        self.assertIn("sources must be among", bad(lambda d: d["sources"]["sanguity"].pop("licence")))
        self.assertIn("source must name one of sources", bad(lambda d: L0(d).update(source="nci")))   # not in this doc's sources

    def test_lab_keys(self):   # the matcher's own sentences, through Keys
        self.assertIn("isn't a LOINC code", bad(lambda d: L0(d).update(labs=["718-8"])))
        self.assertIn("by its code, 718-7", bad(lambda d: L0(d).update(labs=["Hemoglobin"])))
        self.assertIn("is also on", bad(lambda d: d["labs"].append({**copy.deepcopy(L0(d)), "labs": ["718-7"]})))
        self.assertIn("another test", bad(lambda d: L0(d).update(aka=["HCT"])))
        self.assertIn("unknown keys", bad(lambda d: L0(d).update(value="12.1")))
        self.assertIn("reviewed must be true or false", bad(lambda d: L0(d).update(reviewed="no")))

    def test_checked(self):
        for urls in ([], ["https://a.medlineplus.gov/x/"] * 4, ["http://medlineplus.gov/x/"], ["https://example.com/x/"],
                     ["https://medlineplus.gov.example.com/x/"], ["https://medlineplus.gov/x/?q=1"], ["https://medlineplus.gov/x/#a"],
                     ["https://medlineplus.gov:8443/x/"], ["https://someone@medlineplus.gov/x/"]):
            self.assertIn("checked must be 1 to 3 https addresses", bad(lambda d: L0(d).update(checked=urls)), urls)
        self.assertEqual(bad(lambda d: L0(d).update(checked=["https://www.cancer.gov/about-cancer/", "https://www.nhlbi.nih.gov/health/"])), "")

    def test_text_rules(self):
        m = lambda v: bad(lambda d: L0(d).update(measures=v))   # noqa: E731
        self.assertIn("over 350 characters", m("A " + "word " * 80 + "end."))
        self.assertIn("more than 3 sentences", m("One. Two. Three. Four."))
        self.assertIn("more than 2 sentences", bad(lambda d: L0(d).update(why="One. Two. Three.")))
        for v in ("It is <b>bold</b>.", "See https://medlineplus.gov/ for more.", "See www.example.com today.", "Salt & water."):
            self.assertIn("no markup or web address", m(v), v)
        for v in (" Leading space.", "Doubled  space.", "Trailing space. "):
            self.assertIn("no doubled or outer spaces", m(v), v)
        for v in ("It’s curly.", "A no\u00a0break space.", "Fullwidth ５ digit.", "An – en dash."):
            self.assertIn("plain letters and punctuation", m(v), v)
        for v in ("lower case start.", "No full stop"):
            self.assertIn("start with a capital and end with a full stop", m(v), v)

    def test_panels(self):
        self.assertIn("names must be lab-aliases.json panels", bad(lambda d: P0(d).update(names=["Thyroid"])))
        self.assertIn("names must be lab-aliases.json panels", bad(lambda d: P0(d).update(names=[])))
        self.assertIn("is also on panel cbc", bad(lambda d: d["panels"].append({**copy.deepcopy(P0(d)), "id": "cbc2", "names": ["Metabolic"], "aka": ["cbc w/ auto diff"]})))
        self.assertIn("is also on panel cbc", bad(lambda d: d["panels"].append({**copy.deepcopy(P0(d)), "id": "cbc2", "aka": []})), "a name twice")
        self.assertIn("page must be https on medlineplus.gov", bad(lambda d: P0(d).update(page="https://www.cdc.gov/x/")))
        self.assertIn("page must be https on medlineplus.gov", bad(lambda d: P0(d).update(page="https://medlineplus.gov/x/?a=1")))
        self.assertEqual(bad(lambda d: P0(d).pop("page")), "", "page is optional")
        self.assertIn("id must be lower-case words joined by hyphens", bad(lambda d: P0(d).update(id="CBC")))
        self.assertIn("more than 3 sentences", bad(lambda d: P0(d).update(text="One. Two. Three. Four.")))
        self.assertIn("checked must be 1 to 3", bad(lambda d: P0(d).pop("checked")))
        self.assertIn("reviewed must be true or false", bad(lambda d: P0(d).pop("reviewed")))

    def test_units(self):
        self.assertIn("unknown keys", bad(lambda d: U0(d).update(range="12-16")))
        self.assertIn("the same unit as on unit g/dL", bad(lambda d: d["units"].append({**copy.deepcopy(U0(d)), "units": ["G/DL"]})))
        self.assertIn("more than 1 sentence", bad(lambda d: U0(d).update(text="Grams. Per decilitre.")))
        self.assertIn("says is how the unit is read aloud", bad(lambda d: U0(d).update(says="Grams per decilitre.")))
        self.assertIn("says is how the unit is read aloud", bad(lambda d: U0(d).update(says="grams " * 11)))
        self.assertIn("isn't a unit", bad(lambda d: U0(d).update(units=[" "])))
        self.assertEqual(bad(lambda d: d["units"].append({"units": ["mEq/L"], "says": "milliequivalents per litre",
                                                          "text": "Milliequivalents in each litre.", "source": "sanguity"})), "")

    def test_terms(self):
        self.assertIn("group must be one of results, costs, records", bad(lambda d: T0(d).update(group="money")))
        self.assertIn("where must name places from", bad(lambda d: T0(d).update(where=["claims-page"])))
        self.assertIn("where must name places from", bad(lambda d: T0(d).update(where=[])))
        self.assertIn("where must name places from", bad(lambda d: T0(d).update(where=["claim", "claim"])))
        self.assertIn("id plan-paid is listed twice", bad(lambda d: d["terms"].append(copy.deepcopy(T0(d)))))
        self.assertIn("term must be the words the page shows", bad(lambda d: T0(d).update(term="<b>Plan</b>")))
        self.assertIn("term must be the words the page shows", bad(lambda d: T0(d).update(term="Plan  paid")))
        self.assertIn("unknown keys", bad(lambda d: T0(d).update(reviewed=False)))
        self.assertEqual(bad(lambda d: T0(d).update(term="◆ Flagged")), "")
        self.assertEqual(bad(lambda d: T0(d).pop("checked")), "", "checked is optional for a term")

    def test_size(self):
        self.assertIn("must stay under 250000", bad(lambda d: None, size=explanations.MAX_BYTES))
        self.assertEqual(bad(lambda d: None, size=explanations.MAX_BYTES - 1), "")
        self.assertIn("must stay under 250000", bad(lambda d: d["labs"].extend(
            {**copy.deepcopy(L0(d)), "labs": [], "aka": [f"Fictional test {i}"]} for i in range(900))))


class Lint(unittest.TestCase):
    """The no-advice wording lint: no verdict word, range, cut-off, number with a unit or advice, whatever its case or
    the punctuation round it; a reviewer may sign one verdict word in allow, never advice or a number."""

    def test_each_refused_word_whole_and_in_any_case(self):
        for w in explanations.REFUSED + explanations.ADVICE:
            for text in (f"A {w} word.", f"A {w.upper()} word.", f"A ({w}) word.", f"Ends with {w}."):
                self.assertTrue(explanations.lint(text), text)

    def test_longer_words_pass(self):
        for text in ("Doctors follow it over time.", "Platelets allow blood to clot.", "A highlight.", "Blood flowing.",
                     "Mean corpuscular volume.", "The lungs."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_numbers(self):
        for text in ("From 3.5-5 here.", "From 3.5 to 5 here.", "From 3,5 - 5 here.", "Under <5 here.", "Over >60 here.",
                     "About 12 g here.", "About 12g/dL here.", "About 7% here.", "About 90 mmHg here."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("Vitamin B12 and A1c.", "Over the past few months.", "Grams per decilitre.", "Part 2 of a panel."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_allow_and_exempt(self):
        self.assertEqual(explanations.lint("Called high-density lipoprotein.", allow=["high-density"]), [])
        self.assertTrue(explanations.lint("High-density, and high.", allow=["high-density"]))   # only the phrase passes
        self.assertEqual(explanations.lint("The report marked it high.", exempt=["high"]), [])
        self.assertTrue(explanations.lint("Higher here.", allow=["high"]), "an allowed word never hides a longer one")
        self.assertTrue(explanations.lint("Ask what you should do.", allow=["you should"]), "advice is never allowed")
        self.assertTrue(explanations.lint("From 3.5 to 5 here.", allow=["3.5 to 5"]), "a number is never allowed")

    def test_allow_in_the_file(self):
        self.assertIn("isn't in its text", bad(lambda d: L0(d).update(allow=["high-density"])))
        self.assertIn("passes no word the lint refuses", bad(lambda d: L0(d).update(allow=["red blood"])))
        for phrase, field in (("you should", "Ask what you should do."), ("3.5 to 5", "From 3.5 to 5 here.")):
            self.assertIn("can't pass", bad(lambda d: L0(d).update(why=field, allow=[phrase])), phrase)
        self.assertEqual(bad(lambda d: L0(d).update(why="Also called high-density.", allow=["high-density"])), "")

    def test_check_lints_every_text_field(self):
        self.assertIn("“normal”", bad(lambda d: L0(d).update(measures="A normal amount of it.")))
        self.assertIn("“means”", bad(lambda d: d["panels"][0].update(text="A count means a lot.")))
        self.assertIn("“low”", bad(lambda d: d["units"][0].update(says="low grams")))
        self.assertIn("“above”", bad(lambda d: d["terms"][0].update(text="Paid above the bill.")))
        flag = {"id": "flag-high", "group": "results", "term": "▲ High", "where": ["lab-results"],
                "text": "The report marked this result high.", "source": "sanguity"}
        self.assertEqual(bad(lambda d: d["terms"].append(flag)), "")                                     # its own word
        self.assertIn("“low”", bad(lambda d: d["terms"].append({**flag, "text": "The report marked it low."})))   # not its own

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as t:
            good, worse = os.path.join(t, "good.json"), os.path.join(t, "bad.json")
            for path, doc in ((good, GOOD), (worse, {**GOOD, "labs": [{**GOOD["labs"][0], "why": "A high value means trouble."}]})):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(doc, f)
            run = lambda f: subprocess.run([sys.executable, "-m", "server.explanations", f], cwd=ROOT, capture_output=True, text=True)   # noqa: E731
            r = run(good)
            self.assertEqual((r.returncode, "no problems" in r.stdout), (0, True), r.stdout + r.stderr)
            r = run(worse)
            self.assertEqual(r.returncode, 1)
            self.assertIn("“high”", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
