#!/usr/bin/env python3
"""What records mean (#1520, explanations.json, server/explanations.py, server/lab_keys.py): the lab matcher both
explanations and "What is this test?" links use, the file's checks (its shape, its public-domain sources, each lab
once, plain text within its lengths), the no-advice wording lint (no verdict word, range or cut-off unless a reviewer
signs one verdict word in allow), the shipped file and what it covers, and the route the records page reads it from
(anyone signed in, the same answer for everyone, never with a share link). Fictional data only.

  python3 tests/test_explanations.py
"""
import copy, json, os, re, subprocess, sys, tempfile, unittest, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-explanations-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config", "profiles"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, db as dbm, explanations, lab_keys, lab_pages, main, presets, profiles as prof, units as units_mod   # noqa: E402
from server.importers import carespace, common   # noqa: E402
import netguard   # noqa: E402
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
                   "text": "Grams in each decilitre of the fluid tested.", "source": "sanguity"}],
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


def explained(name, code=None):
    """The entry the page would show, as explain.js matches: by the code alone when there is one, else by name (#1951)."""
    ix = explanations.index()
    return ix["codes"].get(code) if code else ix["names"].get(name.strip().lower())


# lab keys (a code, else a lab-aliases.json name) with no entry and none planned, each with why: filled by the text
# slices (3-6) as they meet them
# (slice 3) no MedlinePlus lab test page, NCI dictionary entry or CDC page describes these cells as a test or says why
# they are counted (#1520, owner process 2026-12-12)
_NO_SOURCE = ("No MedlinePlus lab test page, NCI dictionary entry or CDC page describes this cell as a test or says why it "
              "is counted (NCI's cancer summaries and CDC's case reports name some of these cells only within a disease or "
              "a case), so an entry would have no public-domain source.")
NO_EXPLANATION = {k: _NO_SOURCE for k in ("NRBC", "771-6", "53115-2", "71695-1", "740-1", "30433-7", "749-2", "30446-9",
                                          "Promyelocytes Relative", "26523-1")}
# (slice 4) only the A.D.A.M. encyclopedia, whose text is copyrighted, describes these tests: no MedlinePlus lab test page,
# NCI dictionary entry or CDC page does (#1520, owner process 2026-12-12)
_ADAM_ONLY = ("No MedlinePlus lab test page, NCI dictionary entry or CDC page describes this test or says why it is done "
              "(only the A.D.A.M. encyclopedia does, and its text is copyrighted), so an entry would have no public-domain source.")
NO_EXPLANATION |= {k: _ADAM_ONLY for k in ("Antithrombin Activity", "2955-3", "2828-2")}
# (slice 5) other sites only mention these tests: the A.D.A.M. encyclopedia, whose text is copyrighted, other NIH
# institutes, or CDC research papers and laboratory manuals (#1520, owner process 2026-12-12); 13 to 16 keys (owner OK 2026-12-18)
_NO_PAGE = ("No MedlinePlus lab test page, NCI dictionary entry or CDC page says what this test is and why it is done (only "
            "the A.D.A.M. encyclopedia, whose text is copyrighted, other NIH institutes, or CDC research papers and "
            "laboratory manuals mention it), so an entry would have no source this file cites.")
NO_EXPLANATION |= {k: _NO_PAGE for k in ("1884-6", "6687-8", "48495-6")}
# (slice 6) the same for oxalate, sodium and the volume in a full day's urine, and phosphatidylethanol: 16 to 20 keys
NO_EXPLANATION |= {k: _NO_PAGE for k in ("2701-1", "2956-1", "3167-4", "74661-0")}
KNOWN_MISSING_DEMO = set()
KNOWN_MISSING_PANELS = set()      # slice 8
# (#1520 slice 6) common other codes of a lab this slice explains, each the same test and specimen as its entry says,
# checked on the NLM's LOINC table: a series coded so finds the entry by that code alone (#1951)
OTHER_CODES_6 = {"14879-1": "2777-1", "14866-8": "2731-8", "14913-8": "2986-8", "14930-2": "3053-6",
                 "57416-0": "5385-0", "46128-5": "31017-7", "14933-6": "3084-1", "14959-1": "9318-7",
                 "32294-1": "9318-7", "14685-2": "2132-9", "71425-3": "33762-6", "21482-5": "2889-4",
                 "14935-1": "3087-4", "13801-6": "2890-2", "4679-7": "17849-1", "14800-7": "2500-7",
                 "19197-3": "2857-1", "83112-3": "2857-1", "14918-7": "3013-0", "56536-6": "8098-6",
                 "46267-1": "6968-2", "14874-2": "3948-7", "14877-5": "3968-5", "14946-8": "4086-5",
                 "20568-2": "2842-3", "31147-2": "20507-0"}
# (#1520 slice 7) the units the page shows a lab or vital in, beside those the coverage test reads from the demo,
# units.TESTS, common.VITALS and units' temperature and length choices: demo/generate.py --big's other lab units
# (2026-12-19), and spellings the importers' fixtures carry
UNITS_SHOWN = {"ng/mL", "ug/dL", "pg", "fL", "M/uL", "mL/min/1.73m2", "pg/mL", "uIU/mL", "mg/L", "ng/dL", "mm/hr",
               "x10E3/uL", "10*3/uL", "Thousand/uL", "x10E6/uL", "Million/uL", "gm/dL", "IU/L", "mIU/L", "mm[Hg]", "Cel",
               "degC", "degF", "[in_i]", "mL/min/{1.73_m2}"}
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

    def test_a_unit_is_keyed_as_the_page_shows_it(self):   # (#1520 slice 7) units.said first, then common.unit_for
        k = explanations.unit_key
        self.assertEqual({k("10*3/uL"), k("x10E3/uL"), k("K/uL"), k("Thousand/uL"), k("10³/µL")}, {"k/ul"})
        self.assertEqual(k("Cel"), k("°C"))
        self.assertEqual(k("[degF]"), k("°F"))
        self.assertEqual(k("[in_i]"), k("in"))
        self.assertEqual(k("kg/m2"), k("kg/m²"))
        self.assertEqual(k("umol/L"), "umol/l")
        self.assertEqual(k("mL/min/1.73m2"), k("mL/min/{1.73_m2}"))
        self.assertNotEqual(k("mL/min/1.73m2"), k("mL/min"))   # eGFR's unit is its own
        self.assertEqual(k(None), "")

    def test_a_units_reading_may_say_its_count_and_share_words(self):   # (#1520 slice 7) UNIT_NUMBER_WORDS, units only
        self.assertEqual(bad(lambda d: U0(d).update(units=["K/uL"], says="thousands per microlitre",
                                                    text="A count in thousands in each microlitre, a millionth of a litre.")), "")
        self.assertEqual(bad(lambda d: U0(d).update(units=["%"], says="percent", text="A share of the whole, as parts in each hundred.")), "")
        self.assertIn("“2”", bad(lambda d: U0(d).update(text="Grams in each 2 decilitres.")))         # a digit: never
        self.assertIn("“twelve”", bad(lambda d: U0(d).update(text="Twelve grams in each decilitre.")))  # another number word
        self.assertIn("“thousandths”", bad(lambda d: U0(d).update(says="thousandths of a gram")))
        self.assertIn("“thousands”", bad(lambda d: L0(d).update(measures="Thousands of cells are counted.")))   # a lab: never
        self.assertIn("“percent”", bad(lambda d: P0(d).update(text="A percent of the blood.")))                # a panel: never
        self.assertIn("“millionth”", bad(lambda d: T0(d).update(text="A millionth of what was billed.")))      # a term: never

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
        for w in explanations.REFUSED + explanations.ADVICE + explanations.NUMBER_WORDS:
            for text in (f"A {w} word.", f"A {w.upper()} word.", f"A ({w}) word.", f"Ends with {w}."):
                self.assertTrue(explanations.lint(text), text)

    def test_longer_words_pass(self):
        for text in ("Doctors follow it.", "Platelets allow blood to clot.", "A highlight.", "Blood flowing.",
                     "The lungs.", "An overall count.", "A signal.", "A toolkit.", "Someone.", "Youth."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_numbers(self):
        for text in ("From 3.5-5 here.", "From 3.5 to 5 here.", "From 3,5 - 5 here.", "Under <5 here.", "Over >60 here.",
                     "About 12 g here.", "About 12g/dL here.", "About 7% here.", "About 90 mmHg here.", "Part 2 of a panel.",
                     "A level of .5 here.", "Seven of them.", "Twice a year."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("Vitamin B12 and A1c.", "Grams per decilitre.", "CD4 cells."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_allow_and_exempt(self):
        self.assertEqual(explanations.lint("Called high-density lipoprotein.", allow=["high-density"]), [])
        self.assertTrue(explanations.lint("High-density, and high.", allow=["high-density"]))   # only the phrase passes
        self.assertEqual(explanations.lint("The report marked it high.", exempt=["high"]), [])
        self.assertTrue(explanations.lint("Higher here.", allow=["high"]), "an allowed word never hides a longer one")
        self.assertTrue(explanations.lint("Ask what you should do.", allow=["you should"]), "advice is never allowed")
        self.assertTrue(explanations.lint("From 3.5 to 5 here.", allow=["3.5 to 5"]), "a number is never allowed")
        said = " ".join(explanations.lint("High risk of stroke here.", allow=["High risk"]))
        self.assertIn("“risk of”", said, "an allowed phrase passes only what lies wholly inside it")
        self.assertEqual(explanations.lint("Mean corpuscular volume.", allow=["Mean corpuscular volume"]), [])
        self.assertTrue(explanations.lint("Mean corpuscular volume.", allow=["corpuscular volume"]))

    def test_advice_and_verdict_sentences(self):   # what the code review found the first lint let through
        for text in ("A result over 200 can point to kidney trouble.", "An A1c of 6.5 or more is diabetes.",
                     "Values between 4 and 10 are typical.", "Seven percent or more is diabetes.", "Your level is good.",
                     "You may want to repeat the test.", "Ask a doctor about it.", "Signs of anemia show here.",
                     "Fewer cells mean an infection.", "An increasing value is bad.", "It should be repeated soon.",
                     "If the result is out of range, get care."):
            self.assertTrue(explanations.lint(text), text)

    def test_allow_in_the_file(self):
        self.assertIn("isn't in its measures", bad(lambda d: L0(d).update(allow={"measures": ["high-density"]})))
        self.assertIn("passes no word the lint refuses", bad(lambda d: L0(d).update(allow={"measures": ["red blood"]})))
        for phrase, field in (("you should", "Ask what you should do."), ("3.5 to 5", "From 3.5 to 5 here."),
                              ("seven high", "Seven high.")):
            self.assertIn("can't pass", bad(lambda d: L0(d).update(why=field, allow={"why": [phrase]})), phrase)
        self.assertEqual(bad(lambda d: L0(d).update(why="Also called high-density.", allow={"why": ["high-density"]})), "")
        self.assertIn("passes more than one verdict word", bad(lambda d: L0(d).update(
            why="A high count means it.", allow={"why": ["high count means"]})))
        self.assertIn("passes more than one verdict word", bad(lambda d: L0(d).update(
            why="High risk of it.", allow={"why": ["High risk"]})))
        mcv = "Mean corpuscular volume is the average size of red blood cells."
        self.assertEqual(bad(lambda d: L0(d).update(measures=mcv, allow={"measures": ["Mean corpuscular volume"]})), "")
        for allow in (["high-density"], {"notes": ["high-density"]}, {"why": []}, {"why": "high-density"}):
            self.assertIn("allow must map a field", bad(lambda d: L0(d).update(allow=allow)), allow)

    def test_round_2_bypasses(self):   # each probed by the re-review
        for term in ("H\u0456gh", "Hi\u00adgh", "\u00be range"):   # a Cyrillic i, a soft hyphen, a vulgar fraction
            self.assertIn("term must be the words the page shows", bad(lambda d: T0(d).update(term=term)), term)
        for text in ("Value B12345 here.", "Value x5 here.", "Value B12.5 here.", "It shouldn't be.", "It Shouldn\u2019t be.",
                     "It shouldnt be.", "Results lowered here.", "Doctors asked."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("Vitamin B12 here.", "HbA1c here.", "CD4 cells.", "T3 and T4.", "An X-ray.", "I think so."):
            self.assertEqual(explanations.lint(text), [], text)
        self.assertIn("passes no word besides", bad(lambda d: P0(d).update(text="Results are low here.", allow={"text": ["low"]})))
        self.assertIn("passes no word besides", bad(lambda d: P0(d).update(text="Results are low here.", allow={"text": ["low."]})))
        self.assertEqual(bad(lambda d: P0(d).update(text="Called high-density lipoprotein.", allow={"text": ["high-density"]})), "")

    def test_round_2_lists(self):
        numbers = ("Part II of it.", "Stage XIV here.", "The first test.", "The tenth test.", "Done once.", "Done thrice.",
                   "A fourfold change.", "A 2-fold change.", "Some % here.", "Ten per cent.", "Some percent.", "A third look.")
        verdicts = ("It is fine.", "It is worrisome.", "It is critical.", "Greater than that.", "It exceeded it.",
                    "It exceeds it.", "It can go up.", "It went down.", "It goes up.", "It goes down.", "It is lowish.",
                    "It is highish.", "It is out-of-range.", "Out - of - range here.", "Out of\nrange.")
        advice = ("Call a doctor.", "Consult a doctor.", "It must be done.", "It needs care.", "Someone ought to look.",
                  "Called a doctor.", "Consulted a nurse.")
        for text in numbers + verdicts + advice:
            self.assertTrue(explanations.lint(text), text)

    def test_allow_is_for_its_own_field(self):
        said = bad(lambda d: L0(d).update(measures="Called high-density lipoprotein.", why="A high one.",
                                          allow={"measures": ["high-density"]}))
        self.assertIn("why says “high”", said, "signed for measures, it passes nothing in why")
        self.assertNotIn("measures says", said)

    def test_check_lints_every_text_field(self):
        self.assertIn("“normal”", bad(lambda d: L0(d).update(measures="A normal amount of it.")))
        self.assertIn("“means”", bad(lambda d: d["panels"][0].update(text="A count means a lot.")))
        self.assertIn("“low”", bad(lambda d: d["units"][0].update(says="low grams")))
        self.assertIn("“above”", bad(lambda d: d["terms"][0].update(text="Paid above the bill.")))
        flag = {"id": "flag-high", "group": "results", "term": "▲ High", "where": ["lab-results"],
                "text": "The report marked this result high.", "source": "sanguity"}
        self.assertEqual(bad(lambda d: d["terms"].append(flag)), "")                                     # its own word
        self.assertIn("“low”", bad(lambda d: d["terms"].append({**flag, "text": "The report marked it low."})))   # not its own
        for term in ("Abnormal", "▲ High risk"):   # a word in the name passes only if it is a flag word FLAG_SAYS shows
            said = bad(lambda d: d["terms"].append({**flag, "term": term, "text": "The report marked it abnormal or risk."}))
            self.assertIn("text says “abnormal”", said, term)
            self.assertIn("text says “risk”", said, term)
        self.assertIn("term says “normal”", bad(lambda d: T0(d).update(term="Normal range")))   # the page's words too
        self.assertIn("term says “you”", bad(lambda d: T0(d).update(term="You owe")))
        self.assertIn("term says “your”", bad(lambda d: T0(d).update(term="Your deductible")))
        self.assertIn("term says “your”", bad(lambda d: d["terms"].append({**flag, "term": "Your share"})))
        self.assertIn("text says “your”", bad(lambda d: T0(d).update(term="Your share", text="What your plan paid.")))
        self.assertEqual(bad(lambda d: T0(d).update(term="Your share")), "")
        self.assertEqual(bad(lambda d: T0(d).update(term="Claim #")), "")
        self.assertIn("term says “risk”", bad(lambda d: d["terms"].append({**flag, "term": "▲ High risk"})))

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


class LintGaps(unittest.TestCase):
    """The gaps slice 1's review left in the lint (#1520): each was a text the lint passed."""

    def test_name_tokens_are_a_list(self):   # carry-over: pH7, AB99 passed as "name tokens"
        for text in ("A pH7 sample.", "Code AB99 here.", "Hb12 here.", "Value ab12 here.", "Type Q10 here."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("Vitamin B12 and A1c.", "HbA1c here.", "CD4 and CD8 cells.", "T3 and T4.", "Free T4 (FT4).",
                     "Vitamin D3.", "Complement C3 and C4.", "Carbon dioxide (CO2).", "PR3 antibodies."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_verb_forms(self):   # carry-over: Reducing, Getting care, Exceedingly passed
        for text in ("Reducing it.", "Getting care.", "Exceedingly so.", "Seeking care.", "Lowering it.", "Pointedly so.",
                     "Asking a doctor.", "Needing care.", "Decreasingly so.", "Increasingly so.", "Dropping it."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("Forget it.", "A target.", "The settings.", "A pointer here."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_more_numbers(self):   # carry-over: forties, doubled, quarter, halves, tens of, XXI, lower-case Roman passed
        for text in ("In their forties.", "A doubled count.", "A quarter of it.", "In halves.", "Tens of cells.",
                     "Stage XXI here.", "Stage XXXIX here.", "Part iii of it.", "Part xiv here.", "Dozens of them.",
                     "The twelfth test."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("I think so.", "An X-ray.", "The properties of blood.", "Its activities.", "A mix of cells.",
                     "Hepatitis C."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_allow_needs_a_real_word(self):   # carry-over: "of low" passed as a signed phrase
        for phrase, text in (("of low", "Made of low amounts."), ("the low", "It is the low one."),
                             ("and the high", "This and the high one.")):
            self.assertIn("passes no word besides",
                          bad(lambda d: P0(d).update(text=text, allow={"text": [phrase]})), phrase)
        for phrase, text in (("high-density", "Called high-density lipoprotein."),
                             ("low-density", "Called low-density lipoprotein.")):
            self.assertEqual(bad(lambda d: P0(d).update(text=text, allow={"text": [phrase]})), "", phrase)


class LintGaps2(unittest.TestCase):
    """What the review of the gap fixes found the lint still let through (#1520), each text passing before its fix."""

    def test_advice_with_words_between(self):   # an inserted word broke "get care", "call a doctor", "ought to"
        for text in ("Ought not to.", "Ought really to.", "Need urgent care.", "Seek medical care.",
                     "Get emergency care.", "Call the doctor.", "Calling a physician.", "Got care.", "Gotten care.",
                     "Sought care.",
                     "Saw a doctor.", "Spoke to a nurse.", "Spoke to."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("Doctors follow it.", "It is done at a checkup.", "Results get sent to the lab.",
                     "A care team reads it.", "The test is called a panel."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_allow_never_signs_a_result(self):   # a result word or a linking verb made a "real" word round the verdict
        for phrase, text in (("high result", "A high result here."), ("low result", "A low result here."),
                             ("were low", "They were low here."), ("seems high", "It seems high here."),
                             ("levels low", "Its levels low here."), ("the high value", "It is the high value here.")):
            self.assertIn("names a result", bad(lambda d: P0(d).update(text=text, allow={"text": [phrase]})), phrase)
        mcv = "Mean corpuscular volume is the average size of red blood cells."
        self.assertEqual(bad(lambda d: P0(d).update(text=mcv, allow={"text": ["Mean corpuscular volume"]})), "")
        self.assertEqual(bad(lambda d: P0(d).update(text="Called high-density lipoprotein.",
                                                    allow={"text": ["high-density"]})), "")

    def test_roman_numerals(self):   # suffixes, ranges, mixed case and numerals past XXXIX passed
        for text in ("Grade II-III here.", "Stage IIA here.", "Stage IVa here.", "Stage IIs here.", "Stage Iii here.",
                     "Stage Xiv here.", "Stage XLIX here.", "Stage xl here.", "Stage XC here.", "Type-II here.",
                     "Stage IA here.", "Factor Xa here.", "Stage LXXX here."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("I think so.", "An X-ray.", "Hepatitis C.", "Vitamin C.", "Is it done.", "Via a blood draw.",
                     "Calcium (Ca) here.", "Grams per L.", "Millimoles per L here.", "A CBC here.", "LDL and HDL.",
                     "Interleukin (IL) here.", "Its activities.", "A mix of cells."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_number_words_complete(self):   # ordinals, plurals, multiples, -ish and -something forms passed
        for w in ("thirteenth", "nineteenth", "sixtieth", "seventieth", "eightieth", "ninetieth", "millionth",
                  "billionth", "billions", "trillion", "trillions", "quadrupled", "quadruples", "thirds", "fifths",
                  "tenths", "hundredths", "thousandths", "fortyish", "tenish", "twentysomething", "fortysomething",
                  "percentage", "percentages", "percentile", "percentiles", "quartile", "decile", "quintuple"):
            self.assertTrue(explanations.lint(f"A {w} here."), w)
        # a time unit, and words that only begin like a number word
        for text in ("Some seconds later.", "Tenderness here.", "Fortunately so."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_derived_forms(self):   # a refused adjective's derived forms, and "toward" for "to", passed
        for text in ("Normalized here.", "Abnormalities here.", "Highly so.", "Worsening here.", "Critically so.",
                     "Pointing toward it.", "Points towards it.", "Typicality here.", "Dangerously so."):
            self.assertTrue(explanations.lint(text), text)
        for text in ("A highlight.", "The lowlands.", "Badminton.", "Toward the liver."):
            self.assertEqual(explanations.lint(text), [], text)

    def test_recommend_advise_excessive(self):   # advice and verdict words that weren't on the lists
        for w in ("recommend", "recommends", "recommended", "recommending", "recommendation", "recommendations",
                  "advise", "advises", "advised", "advising", "advice", "advisable", "inadvisable", "excessive",
                  "excessively"):
            for text in (f"It is {w} here.", f"{w.capitalize()} here."):
                self.assertTrue(explanations.lint(text), text)
        self.assertTrue(explanations.lint("Stage XXXX here."))
        for text in ("Advisory board.", "An excess of cells."):   # neither is on the lists
            self.assertEqual(explanations.lint(text), [], text)
        self.assertEqual(bad(lambda d: P0(d).update(text="Called high-density lipoprotein.",
                                                    allow={"text": ["high-density"]})), "")


class File(unittest.TestCase):
    """The shipped explanations.json: it passes its checks, and the page is given its text and nothing else."""

    def test_the_file_passes_and_loads(self):
        doc = read(os.path.join(ROOT, "explanations.json"))
        self.assertEqual(explanations.check(doc, os.path.getsize(os.path.join(ROOT, "explanations.json"))), [])
        self.assertEqual(explanations.load()["labs"], doc["labs"])
        self.assertEqual(set(doc["sources"]), set(explanations.SOURCES), "a new source is a reviewed decision (#1520 decision 5)")

    def test_index_holds_the_text_and_nothing_else(self):
        ix = explanations.index()
        self.assertEqual(set(ix), {"labs", "codes", "names", "panels", "panelNames", "units", "terms", "places"})
        self.assertTrue(all(set(x) == {"measures", "why", "credit", "reviewed"} for x in ix["labs"]))
        self.assertNotIn("checked", json.dumps(ix))
        self.assertNotIn("http", json.dumps(ix["labs"]))
        h = explained("", "718-7")
        self.assertEqual(ix["labs"][h]["credit"], "Adapted from MedlinePlus, U.S. National Library of Medicine")
        self.assertFalse(ix["labs"][h]["reviewed"])
        for s in ("Hemoglobin", "HGB", "hemoglobin"):
            self.assertEqual(explained(s), h, s)
        self.assertEqual(explained("Platelets"), explained("", "777-3"), "a display name's spelling")
        self.assertIsNone(explained("Glucose (UA)", "2350-7"))   # a valid code with no entry finds none

    def test_index_of_panels_units_and_terms(self):   # the fictional GOOD file, through a copy on disk
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, "explanations.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({**GOOD, "terms": GOOD["terms"] + [{"id": "flag-high", "group": "results", "term": "▲ High",
                                                             "where": ["lab-results", "latest"], "source": "sanguity",
                                                             "text": "The report marked this result high."}]}, f)
            was = explanations.EXPLANATIONS_FILE
            try:
                explanations.EXPLANATIONS_FILE = path
                explanations.load.cache_clear(), explanations.index.cache_clear()
                ix = explanations.index()
            finally:
                explanations.EXPLANATIONS_FILE = was
                explanations.load.cache_clear(), explanations.index.cache_clear()
        self.assertEqual(ix["panels"], [{"text": GOOD["panels"][0]["text"], "credit": GOOD["sources"]["medlineplus"]["credit"],
                                         "reviewed": False, "page": GOOD["panels"][0]["page"]}])
        self.assertEqual(ix["panelNames"], {"blood count": 0, "cbc w/ auto diff": 0})
        self.assertEqual(ix["units"], {"g/dl": {"says": "grams per decilitre", "text": GOOD["units"][0]["text"], "said": ["g/dL"]}})   # owner OK 2026-12-22
        self.assertEqual(ix["terms"]["plan-paid"], {"group": "costs", "term": "Plan paid", "text": GOOD["terms"][0]["text"],
                                                    "credit": "Written for Sanguity", "where": ["claim", "costs-claims"]})
        self.assertEqual(ix["places"], {"claim": ["plan-paid"], "costs-claims": ["plan-paid"], "lab-results": ["flag-high"],
                                        "latest": ["flag-high"]})
        self.assertNotIn("healthcare.gov", json.dumps(ix))

    def test_every_entry_resolves_through_lab_keys(self):
        for n, e in enumerate(explanations.load()["labs"]):
            for lab in e["labs"]:
                name, sp = lab_keys.spellings(lab)
                self.assertTrue(all(explanations.index()["names"][s] == n for s in sp), lab)

    def test_the_shipped_text_passes_the_lint_with_no_allow(self):   # labs, panels and units need no signed exception
        doc = explanations.load()
        self.assertTrue(all("allow" not in e for e in doc["labs"]))
        self.assertTrue(all("allow" not in e for e in doc["panels"]))
        self.assertTrue(all("allow" not in e for e in doc["units"]))
        # results terms flag-high / flag-low sign only "above the range" / "below the range"
        term_allows = {e["id"]: e["allow"] for e in doc["terms"] if "allow" in e}
        self.assertEqual(term_allows, {"flag-high": {"text": ["above the range"]},
                                       "flag-low": {"text": ["below the range"]}})

    def test_results_terms_agree_with_page_constants(self):   # (#1520 slice 9)
        def src_of(*parts):
            with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
                return f.read()
        ranges_src = src_of("www", "js", "ranges.js")
        drawer_src = src_of("www", "js", "drawer.js")
        latest_src = src_of("www", "js", "latest.js")
        ledger_src = src_of("www", "js", "lab-ledger.js")
        flags = {k: f"{m} {w}" for k, m, w in re.findall(r'\b([HLA]):\s*\{mark:\s*"([^"]+)",\s*word:\s*"([^"]+)"', ranges_src)}
        self.assertEqual(set(flags), {"H", "L", "A"})
        r_from = re.search(r'const RANGE_FROM_SETTINGS = "([^"]+)";', ranges_src).group(1)
        r_note = re.search(r'const RANGE_NOTE_SETTINGS = "([^"]+)";', ranges_src).group(1)
        by_id = {e["id"]: e for e in explanations.load()["terms"] if e["group"] == "results"}
        self.assertEqual(set(by_id), {"flag-high", "flag-low", "flag-flagged", "in-range", "range-from-settings",
                                      "settings-range", "reported", "reported-ref", "other-copy", "results-in-words"})
        self.assertEqual(by_id["flag-high"]["term"], flags["H"])
        self.assertEqual(by_id["flag-low"]["term"], flags["L"])
        self.assertEqual(by_id["flag-flagged"]["term"], flags["A"])
        self.assertIn('text: "In range"', ranges_src)
        self.assertEqual(by_id["range-from-settings"]["term"], r_from)
        self.assertIn(r_from, r_note)
        for key in ("Profile", "Labs and ranges", "colored", "no range"):   # (owner OK 2026-12-24)
            self.assertIn(key, r_note)
            self.assertIn(key, by_id["range-from-settings"]["text"])
        self.assertIn("(settings range)", drawer_src)
        self.assertEqual(by_id["settings-range"]["term"], "settings range")
        self.assertIn("(from the other copy's report)", drawer_src)
        self.assertEqual(by_id["other-copy"]["term"], "from the other copy's report")
        self.assertIn('"Reported "', ledger_src)
        self.assertIn("`Reported ", drawer_src)
        self.assertEqual(by_id["reported"]["term"], "Reported")
        self.assertIn('"Reported ref "', drawer_src)
        self.assertEqual(by_id["reported-ref"]["term"], "Reported ref")
        self.assertIn('"Results given in words"', latest_src)
        self.assertEqual(by_id["results-in-words"]["term"], "Results given in words")
        allowed_places = {"lab-results", "labs-legend", "latest", "overview-keylabs"}
        for e in by_id.values():
            self.assertEqual(e["source"], "sanguity", e["id"])
            self.assertTrue(set(e["where"]) <= allowed_places, e["id"])

    def test_flag_terms_say_where_a_mark_comes_from(self):   # (#1520 slice 9 review) a report's flag may come with no range
        by_id = {e["id"]: e["text"] for e in explanations.load()["terms"]}
        for tid, way, side in (("flag-high", "high", "above"), ("flag-low", "low", "below")):
            self.assertEqual(by_id[tid], f"The lab's report marked this result as {way}, or its value is {side} the range shown "
                             "with it: the report's own, or the range set in Profile, Labs and ranges when the report gave none.")

    def test_results_in_words_text(self):   # (#1520 slice 9 review) what Latest lists: no number in the period, the latest text
        self.assertEqual({e["id"]: e["text"] for e in explanations.load()["terms"]}["results-in-words"],
                         "Tests whose results in this period came as text, such as negative or no growth, with none as"
                         " a number. The latest is shown for each test.")

    def test_ranges_from_settings_say_in_numbers(self):   # (#1520 slice 9 review) a report may print its range in words
        by_id = {e["id"]: e["text"] for e in explanations.load()["terms"]}
        for tid, then in (("range-from-settings", "the result is colored against"), ("settings-range", "this row uses")):   # (owner OK 2026-12-24)
            self.assertEqual(by_id[tid], f"The report printed no range in numbers, so {then} a range set in Profile, Labs and ranges.")

    def test_costs_and_records_terms_agree_with_page(self):   # (#1520 slice 10)
        def src_of(*parts):
            with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
                return f.read()
        drawer_src = src_of("www", "js", "drawer.js")
        costs_src = src_of("www", "js", "costs.js")
        tl_src = src_of("www", "js", "timeline.js")
        util_app_src = src_of("www", "js", "util-app.js")
        journal_src = src_of("www", "js", "journal.js")

        terms = explanations.load()["terms"]
        costs = {e["id"]: e for e in terms if e["group"] == "costs"}
        want_costs = {
            "billed": (["claim", "costs-claims"], "Billed"),
            "plan-paid": (["claim", "costs-claims"], "Paid by insurance"),   # (owner OK 2026-12-24): the one entry, "insurance-paid" gone
            "your-share": (["claim", "costs-claims", "costs-plan"], "Your share"),
            "network": (["claim"], "Network"),
            "denied": (["claim", "costs-claims"], "Denied"),
            "provider-denied": (["claim", "costs-claims"], "Provider denied"),
            "deductible": (["costs-plan"], "Deductible"),
            "toward-deductible": (["costs-plan"], "Toward the deductible"),
            "oop-max": (["costs-plan"], "Out-of-pocket max"),
            "family-deductible": (["costs-plan"], "Family deductible"),
            "plan-year": (["costs-plan"], "Plan year"),
            "claim-number": (["claim"], "Claim #"),
            "eob": (["claim"], "EOB"),
            "services-billed": (["claim"], "Services billed"),
        }
        self.assertEqual(set(costs), set(want_costs))
        for tid, (places, label) in want_costs.items():
            e = costs[tid]
            self.assertEqual(e["source"], "sanguity", tid)
            self.assertEqual(e["where"], places, tid)
            self.assertEqual(e["term"], label, tid)
            self.assertNotIn("allow", e, tid)
            # (slice 10 review) each fact's own page: a glossary entry, or CMS's on reading an explanation of benefits, never
            # the glossary's list of links
            for u in e.get("checked", []):
                self.assertRegex(u, r"\Ahttps://www\.(healthcare\.gov/glossary/[a-z-]+/|cms\.gov/.+/read-explanation-benefits)\Z", tid)

        # (source review) agreed rates, in and out of network, and a denied claim's appeal: each on its own page
        G = "https://www.healthcare.gov/glossary/"
        self.assertEqual(costs["network"]["checked"], [G + "network/", G + "allowed-amount/", G + "in-network-coinsurance/"])
        self.assertIn(G + "appeal/", costs["denied"]["checked"])
        self.assertIn("covered, in-network services", costs["oop-max"]["text"])
        self.assertIn("It is not a bill.", costs["eob"]["text"])
        self.assertIn("provider or pharmacy", costs["plan-paid"]["text"])
        self.assertIn("all the claims shown", costs["plan-paid"]["text"])   # (owner OK 2026-12-24)
        named = [(e["group"], e["term"]) for e in terms]
        self.assertEqual([n for n in set(named) if named.count(n) > 1], [], "a word is listed once in its group")
        self.assertIn("start or renewal date", costs["plan-year"]["text"])

        # (slice 10 review) the meter adds every claim's share (costplan.years), so it isn't the plan's own total
        self.assertEqual(costs["oop-max"]["text"],
                         "The limit a health plan puts on covered, in-network cost sharing in a plan year, after which it pays "
                         "covered, in-network services in full. Sanguity adds the patient share of every claim, including "
                         "out-of-network and denied claims, so the plan's own total can differ.")
        # (slice 10 review) usually: no page says it of every such claim
        self.assertEqual(costs["provider-denied"]["text"],
                         "On a claim, this usually says that the provider has to correct or resubmit it, and that the patient "
                         "isn't billed. Denied on its own can still result in a bill. The EOB on the insurer's site has the exact reason.")
        # (slice 10 review) every importer files a pharmacy claim as a fill
        self.assertEqual(next(e for e in terms if e["id"] == "claim")["text"],
                         "An insurance claim sent to a health plan for a visit, test or procedure, with its billed, paid and "
                         "patient share amounts. Pharmacy claims are kept as pharmacy fills, with Medications.")
        # (slice 10 review) CMS: a remark code, no word of appeal steps
        self.assertEqual(costs["denied"]["text"],
                         "A claim or line the insurer declined to pay as submitted. The explanation of benefits usually gives "
                         "the reason.")
        # UI wiring and provider-denied note source + offline fallback parity
        self.assertIn('explainTermsButton("claim", "About these words")', drawer_src)
        self.assertIn('explainTerm("provider-denied")', drawer_src)
        self.assertIn('explainTermsButton("costs-claims", "About these words")', costs_src)
        self.assertIn('explainTermsButton("costs-plan", "About these words")', costs_src)
        self.assertIn('explainTermsButton("timeline-kinds", "About record kinds")', tl_src)
        pd = costs["provider-denied"]
        want_pd_note = f"{pd['term']}: {pd['text'][0].lower()}{pd['text'][1:]}"
        self.assertIn(f': "{want_pd_note}"', drawer_src)
        self.assertIn("EOB", pd["text"])
        self.assertIn("Denied", pd["text"])

        records = {e["id"]: e for e in terms if e["group"] == "records"}
        want_records = {
            "visit": "Visit",
            "hospital-stay": "Hospital stay",
            "procedure": "Procedure",
            "imaging": "Imaging",
            "report-study": "Report / study",
            "note": "Note",
            "claim": "Claim",
            "immunization": "Immunization",
            "document": "Document",
            "symptom": "Symptom",
            "side-effect": "Side effect",
        }
        self.assertEqual(set(records), set(want_records))
        for tid, label in want_records.items():
            e = records[tid]
            self.assertEqual(e["source"], "sanguity", tid)
            self.assertEqual(e["where"], ["timeline-kinds"], tid)
            self.assertEqual(e["term"], label, tid)
            self.assertNotIn("allow", e, tid)
        for label in ("Visit", "Hospital stay", "Procedure", "Imaging", "Report / study", "Insurance claim", "Immunization", "Document"):
            self.assertIn(f'"{label}"', util_app_src)
        for label in ("Note", "Symptom", "Side effect"):
            self.assertIn(f'"{label}"', journal_src)

    def test_each_lab_is_written_from_a_public_domain_source(self):   # (#1520, owner 2026-12-12) MedlinePlus, NCI or CDC
        site = {"medlineplus": "medlineplus.gov", "nci": "cancer.gov", "cdc": "cdc.gov"}
        for e in explanations.load()["labs"]:
            self.assertIn(e["source"], site, e["labs"])   # never "sanguity": a lab's text is adapted, with credit
            parts = [urllib.parse.urlsplit(u) for u in e["checked"]]
            self.assertTrue(any(p.hostname == site[e["source"]] or p.hostname.endswith("." + site[e["source"]]) for p in parts),
                            (e["labs"], "a checked page on its source's own site"))
            for p in parts:   # on allowed hosts, but not public-domain text: A.D.A.M. (English, Spanish and the old nlm.nih.gov
                # address), NCBI Bookshelf and PMC, the NCI Thesaurus (EVS Explore and the older NCIt browser)
                self.assertFalse("/ency/" in p.path or p.hostname.endswith("ncbi.nlm.nih.gov")
                                 or p.hostname.startswith(("evsexplore.", "ncit.")), p.geturl())

    def test_the_cdc_entries_give_the_cdcs_credit(self):   # (#1520 slice 4) the first lab text adapted from the CDC
        ix = explanations.index()
        for code in ("5196-1", "16128-1"):
            self.assertEqual(ix["labs"][explained("", code)]["credit"], "Adapted from the U.S. Centers for Disease Control and Prevention")

    def test_the_cmv_load_and_its_log_share_an_entry(self):   # (#1520 slice 4) the same test, its result written as a log
        self.assertIsNotNone(explained("CMV PCR"))
        self.assertEqual(explained("CMV PCR (log)"), explained("CMV PCR"))

    def test_a_tests_main_use_is_said(self):
        """Each was told by a lesser use alone; and a fast lets water through."""
        for code, field, words in (("4086-5", "measures", "anti-seizure"), ("21198-7", "why", "pregnancy"), ("30522-7", "why", "heart"), ("11253-2", "measures", "transplanted organ"),
                                   ("3520-4", "measures", "transplanted organ"), ("1558-6", "measures", "drinking only water")):
            self.assertIn(words, next(e for e in explanations.load()["labs"] if code in e["labs"])[field], code)

    def test_each_unit_is_checked_against_a_public_page(self):   # (#1520 slice 7) written for Sanguity, each reading cited
        for e in explanations.load()["units"]:
            self.assertEqual(e["source"], "sanguity", e["units"])
            self.assertTrue(1 <= len(e.get("checked", [])) <= 3, e["units"])
            for p in map(urllib.parse.urlsplit, e["checked"]):   # never A.D.A.M., NCBI Bookshelf and PMC, or the NCI Thesaurus
                self.assertFalse("/ency/" in p.path or p.hostname.endswith("ncbi.nlm.nih.gov")
                                 or p.hostname.startswith(("evsexplore.", "ncit.")), p.geturl())

    def test_percent_unit_text_and_egfr_source(self):   # (#1520 slice 7 review)
        units = {u: e for e in explanations.load()["units"] for u in e["units"]}
        self.assertEqual(units["%"]["text"], "Parts in each hundred.")
        self.assertIn("https://medlineplus.gov/lab-tests/estimated-glomerular-filtration-rate-egfr-and-gfr-tests/",
                      units["mL/min/1.73m2"]["checked"])
        self.assertNotIn("https://medlineplus.gov/lab-tests/glomerular-filtration-rate-gfr-test/",
                         units["mL/min/1.73m2"]["checked"])

    def test_each_panel_is_written_from_a_public_domain_source(self):   # (#1520 slice 8) MedlinePlus, with verified URLs
        site = {"medlineplus": "medlineplus.gov", "nci": "cancer.gov", "cdc": "cdc.gov"}
        panels = explanations.load()["panels"]
        self.assertEqual(len(panels), 10)
        for e in panels:
            self.assertIn(e["source"], site, e["id"])
            parts = [urllib.parse.urlsplit(u) for u in e["checked"]]
            self.assertTrue(any(p.hostname == site[e["source"]] or p.hostname.endswith("." + site[e["source"]]) for p in parts),
                            (e["id"], "a checked page on its source's own site"))
            for p in parts:
                self.assertFalse("/ency/" in p.path or p.hostname.endswith("ncbi.nlm.nih.gov")
                                 or p.hostname.startswith(("evsexplore.", "ncit.")), p.geturl())
            if "page" in e:
                self.assertNotIn("/ency/", urllib.parse.urlsplit(e["page"]).path, e["page"])

    def test_metabolic_panel_text(self):   # (#1520 slice 8 review)
        p = {e["id"]: e for e in explanations.load()["panels"]}["metabolic"]
        self.assertIn("waste products removed by the kidneys", p["text"])
        self.assertIn("the body's main source of energy.", p["text"])
        self.assertIn("often done at a checkup, and to check the kidneys and fluid balance.", p["text"])
        self.assertNotIn("main sugar", p["text"])
        self.assertNotIn("kidneys, liver and fluid balance", p["text"])

    def test_inflammation_panel_text(self):   # (#1520 slice 8 review)
        p = {e["id"]: e for e in explanations.load()["panels"]}["inflammation"]
        self.assertIn("C-reactive protein is made by the liver", p["text"])
        self.assertIn("Ferritin is a protein that stores iron.", p["text"])
        self.assertIn("to check the body's iron.", p["text"])
        self.assertNotIn("proteins and markers in blood linked to inflammation", p["text"])

    def test_viral_load_and_coagulation_sources(self):   # (#1520 slice 8 review)
        panels = {e["id"]: e for e in explanations.load()["panels"]}
        self.assertIn("https://medlineplus.gov/lab-tests/hiv-viral-load/", panels["viral-load"]["checked"])
        self.assertNotIn("https://medlineplus.gov/lab-tests/pcr-tests/", panels["viral-load"]["checked"])
        self.assertIn("https://medlineplus.gov/lab-tests/d-dimer-test/", panels["coagulation"]["checked"])
        self.assertNotIn("https://medlineplus.gov/lab-tests/partial-thromboplastin-time-ptt-test/", panels["coagulation"]["checked"])

    def test_hepatitis_urine_and_blood_count_panel_text(self):   # (#1520 slice 8 review)
        panels = {e["id"]: e for e in explanations.load()["panels"]}
        self.assertTrue(panels["hepatitis"]["text"].endswith("to look into a possible liver infection."))
        self.assertNotIn("or follow a liver infection", panels["hepatitis"]["text"])
        self.assertTrue(panels["urine"]["text"].endswith("urinary tract or kidneys, and to check for diabetes."))
        self.assertNotIn("metabolism", panels["urine"]["text"])
        self.assertTrue(panels["blood-count"]["text"].startswith("A complete blood count measures the cells in blood:"))
        self.assertIn("Related tests count each type of white cell or measure the size of red cells.", panels["blood-count"]["text"])


class Coverage(unittest.TestCase):
    """What has an entry: equalities, not subsets, so a slice that writes an entry must take it off its list."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), d, "--end", "2026-11-15"],
                           check=True, stdout=subprocess.DEVNULL)
            cls.demo_labs = read(os.path.join(d, "data.json"))["labs"]

    def test_coverage_of_lab_aliases_and_condition_presets(self):
        keys = {d.get("loinc") or n for n, d in common.lab_defs().items()} | {c for cond in presets.load()["conditions"] for c in cond["labs"]}
        self.assertEqual(len(keys), 163)
        missing = {k for k in keys if explained(k if not presets.loinc_ok(k) else "", k if presets.loinc_ok(k) else None) is None}
        self.assertEqual(missing, set(NO_EXPLANATION))
        self.assertTrue(all(isinstance(v, str) and v for v in NO_EXPLANATION.values()), "each with why")

    def test_coverage_of_the_demo(self):
        self.assertTrue(self.demo_labs)
        self.assertEqual({s["name"] for s in self.demo_labs if explained(s["name"], s.get("loinc")) is None}, KNOWN_MISSING_DEMO)

    def test_the_blood_count_is_complete(self):   # (#1520 slice 3) each Blood count lab has an entry, or none planned and why
        keys = [common.lab_defs()[n].get("loinc") or n for n in common._aliases_file()["panels"]["Blood count"]]
        self.assertEqual(len(keys), 33)
        none = {k for k in keys if explained(k if not presets.loinc_ok(k) else "", k if presets.loinc_ok(k) else None) is None}
        self.assertEqual(none, set(NO_EXPLANATION) & set(keys))
        self.assertEqual(len(keys) - len(none), 23)

    def test_lab_aliases_is_complete(self):   # (#1520 slice 4) each lab-aliases.json lab has an entry, or none planned and why
        keys = [d.get("loinc") or n for n, d in common.lab_defs().items()]
        self.assertEqual(len(keys), 74)
        none = {k for k in keys if explained(k if not presets.loinc_ok(k) else "", k if presets.loinc_ok(k) else None) is None}
        self.assertEqual(none, set(NO_EXPLANATION) & set(keys))
        self.assertEqual(len(keys) - len(none), 61)

    def test_condition_presets_a_to_m_is_complete(self):   # (#1520 slice 5) each condition preset's lab named A to M has an
        # entry, or none planned and why (by the name lab_keys gives it: lab-aliases.json's, else condition-presets.json's)
        keys = {c for x in presets.load()["conditions"] for c in x["labs"]}
        am = {k for k in keys if lab_keys.spellings(k)[0][:1].upper() <= "M"}
        self.assertEqual(len(am), 78)   # (owner OK 2026-12-18)
        none = {k for k in am if explained("", k) is None}
        self.assertEqual(none, set(NO_EXPLANATION) & am)
        self.assertEqual(len(am) - len(none), 75)   # (owner OK 2026-12-18)

    def test_condition_presets_n_to_z_is_complete(self):   # (#1520 slice 6) each condition preset's lab named N to Z has an
        # entry, or none planned and why (by the name lab_keys gives it: lab-aliases.json's, else condition-presets.json's)
        keys = {c for x in presets.load()["conditions"] for c in x["labs"]}
        nz = {k for k in keys if lab_keys.spellings(k)[0][:1].upper() > "M"}
        self.assertEqual(len(nz), 48)
        none = {k for k in nz if explained("", k) is None}
        self.assertEqual(none, set(NO_EXPLANATION) & nz)
        self.assertEqual(len(nz) - len(none), 44)

    def test_clinic_vitals_are_complete(self):   # (#1520 slice 6) each vital sign a visit records has an entry, found by
        # its code, and by the series name every importer gives it (common.VITALS) for a source with no code (CareSpace)
        self.assertEqual(len(common.VITALS), 12)
        found = {}
        for code, (name, _unit) in common.VITALS.items():
            with self.subTest(code=code):
                self.assertIsNotNone(explained("", code))
                self.assertEqual(explained(name), explained("", code), name)
                found.setdefault(name, set()).add(explained("", code))
        self.assertEqual(len(found), 9)
        self.assertTrue(all(len(v) == 1 for v in found.values()), "a vital's codes share its entry")
        self.assertLessEqual({v[1] for v in carespace.VITALS} - {"Weight"}, set(found))   # weight is no series
        akas = [e["aka"] for e in explanations.load()["labs"] if "aka" in e]
        self.assertEqual(sorted(a for x in akas for a in x), sorted(found), "aka is for the vitals' names alone")

    def test_slice_6s_other_codes_find_their_labs_entry(self):   # (#1520 slice 6, #1951) by the other code alone
        for other, key in OTHER_CODES_6.items():
            with self.subTest(other=other):
                self.assertIsNotNone(explained("", key))
                self.assertEqual(explained("", other), explained("", key))

    def test_coverage_of_panels_and_units(self):
        panels = set(common._aliases_file()["panels"])
        self.assertEqual({p for p in panels if p.lower() not in explanations.index()["panelNames"]}, KNOWN_MISSING_PANELS)
        units = {explanations.unit_key(u) for t in units_mod.TESTS.values() for u in t[:2]} | \
            {explanations.unit_key(s["unit"]) for s in self.demo_labs}
        self.assertEqual(units - set(explanations.index()["units"]), set())   # (#1520 slice 7, owner OK 2026-12-19)

    def test_units_are_complete(self):   # (#1520 slice 7) every unit the page shows a lab or a vital in has its words
        shown = ({u for t in units_mod.TESTS.values() for u in t[:2]} | {s["unit"] for s in self.demo_labs}
                 | {u for _, u in common.VITALS.values()} | set(units_mod.TEMP_UNITS.values())
                 | set(units_mod.LENGTH_UNITS.values()) | UNITS_SHOWN)
        self.assertEqual(len(shown), 41)
        self.assertEqual(sorted(u for u in shown if explanations.unit_key(u) not in explanations.index()["units"]), [])
        self.assertEqual(len(explanations.load()["units"]), 28)
        self.assertEqual(len(explanations.index()["units"]), 36)


class Route(unittest.TestCase):
    """GET /api/explanations: anyone signed in, the same answer for every role, nothing of anyone's; never with only a
    share link; a broken file answers 500 with nothing of it, and isn't kept."""

    @classmethod
    def setUpClass(cls):
        dbm.init()
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
        db = dbm.connect()
        pw = {"olive": "harbour lantern pebble crow", "eddie": "seventeen quiet orange kites",
              "vera": "maple tunnel brisk saddle", "ada": "copper meadow lively stone"}   # fictional
        uid = {n: accounts.create(db, n, password=p, is_admin=(n == "ada"))[0] for n, p in pw.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=uid["olive"])
        for who, role in (("eddie", "editor"), ("vera", "viewer")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (uid[who], cls.pid, role))
        db.close()
        cls.c = {}
        for n, p in pw.items():
            c = TestClient(main.app, base_url="http://testserver")
            assert c.post("/api/login", json={"username": n, "password": p}, headers=H).status_code == 200
            cls.c[n] = c

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def test_every_signed_in_role_gets_the_same_answer(self):
        got = {n: c.get("/api/explanations") for n, c in self.c.items()}
        self.assertEqual({n: r.status_code for n, r in got.items()}, {n: 200 for n in got})
        self.assertEqual(len({r.text for r in got.values()}), 1, "the same for owner, editor, viewer and admin")
        self.assertEqual(got["vera"].json(), json.loads(json.dumps(explanations.index())))
        self.assertEqual(got["vera"].headers.get("cache-control"), "no-store")
        self.assertNotIn("Robin", got["olive"].text)
        self.assertFalse({"profile", "pid", "id"} & set(got["olive"].json()))

    def test_no_session_and_a_share_link_get_401(self):
        self.assertEqual(TestClient(main.app, base_url="http://testserver").get("/api/explanations").status_code, 401)
        r = self.c["olive"].post(f"/api/profiles/{self.pid}/links", json={"sections": ["visits"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        holder = TestClient(main.app, base_url="http://testserver")
        self.assertEqual(holder.post("/api/share/view", json={"token": r.json()["path"].split("#", 1)[1]}, headers=H).status_code, 200)
        self.assertEqual(holder.get("/api/explanations").status_code, 401)

    def test_it_contacts_nothing(self):
        netguard.install()
        try:
            explanations.load.cache_clear(), explanations.index.cache_clear()
            self.assertEqual(self.c["vera"].get("/api/explanations").status_code, 200)
        finally:
            netguard.uninstall()
        self.assertEqual(netguard.take(), [])

    def test_a_broken_file_answers_500_and_recovers(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump({**GOOD, "labs": [{**GOOD["labs"][0], "why": "A high value means trouble."}]}, f)
        was = explanations.EXPLANATIONS_FILE
        try:
            explanations.EXPLANATIONS_FILE = f.name
            explanations.load.cache_clear(), explanations.index.cache_clear()
            c = TestClient(main.app, base_url="http://testserver", raise_server_exceptions=False)
            c.cookies = self.c["vera"].cookies
            r = c.get("/api/explanations")
            self.assertEqual(r.status_code, 500)
            self.assertNotIn("means trouble", r.text)
            self.assertNotIn("high", r.text)
        finally:
            explanations.EXPLANATIONS_FILE = was
            explanations.load.cache_clear(), explanations.index.cache_clear()
            os.unlink(f.name)
        self.assertEqual(self.c["vera"].get("/api/explanations").status_code, 200, "the failure wasn't kept")


class PageWords(unittest.TestCase):
    """The popover's fixed words (www/js/explain-data.js EXPLAIN_SAYS) pass the same lint as the file's text (#1520)."""
    def test_fixed_words_pass_the_lint(self):
        src = open(os.path.join(ROOT, "www", "js", "explain-data.js"), encoding="utf-8").read()
        says = json.loads(re.search(r"const EXPLAIN_SAYS = (\{.*?\});", src, re.S).group(1))
        self.assertEqual(says["general"], "This is about the test in general, not about any result in these records.")
        self.assertEqual(says["notReviewed"], "Not reviewed by a clinician yet.")
        self.assertEqual(says["resultsTitle"], "About these results")
        self.assertEqual(says["resultsFoot"], "Each range is the report's own, or the range set in Profile, Labs and ranges. A mark is the report's, or comes from comparing the value with that range. Sanguity doesn't judge results.")
        for k, v in says.items():
            self.assertEqual(explanations.lint(v), [], k)

    def test_no_page_loads_the_old_file(self):
        for f in ("www/index.html", "www/sw.js"):
            self.assertNotIn("test-pages.js", open(os.path.join(ROOT, f), encoding="utf-8").read(), f)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "www", "js", "test-pages.js")))


# (#1951) a fictional file with three entries keyed as the shipped ones are: blood glucose, blood potassium and a random
# urine potassium, each by its LOINC code, so the page's matcher meets a blood lab's text where it could pick it up wrongly
FIND = {**GOOD, "labs": [
    {"labs": [code], "measures": f"{what} is in the body. This test measures it in {where}.", "why": "It's part of a panel.",
     "source": "medlineplus", "checked": ["https://medlineplus.gov/lab-tests/"], "reviewed": False}
    for code, what, where in (("2345-7", "Glucose", "blood"), ("2823-3", "Potassium", "blood"),
                              ("2828-2", "Potassium", "urine"))]}


class PageFinds(unittest.TestCase):
    """(#1951) The page's matcher (www/js/explain.js explainFind, run in node with the series it would have): a series
    with a LOINC code is found by that code alone, and a name whose last "(…)" names a specimen (urine, UA, CSF) is
    never read as the lab without it, so a urine test never shows a blood test's text or page."""
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, "explanations.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(FIND, f)
            was = explanations.EXPLANATIONS_FILE
            try:
                explanations.EXPLANATIONS_FILE = path
                explanations.load.cache_clear(), explanations.index.cache_clear()
                cls.fix = explanations.index()
            finally:
                explanations.EXPLANATIONS_FILE = was
                explanations.load.cache_clear(), explanations.index.cache_clear()
        cls.real, cls.pages = explanations.index(), lab_pages.index()

    def found(self, series, names):
        """{name: [the fictional file's entry, the shipped file's entry, the page's address]} as the page finds them,
        with SERIES holding these series"""
        from pagejs import page_js
        pre = (f"var SERIES = {json.dumps(series)}, FIX = {json.dumps(self.fix)}, REAL = {json.dumps(self.real)},"
               f" PAGES = {json.dumps(self.pages)};")
        return page_js(f"(TEST_PAGES = PAGES, Object.fromEntries({json.dumps(names)}.map(n => [n,"
                       " [explainFind(FIX, n), explainFind(REAL, n), testPage(n)?.url ?? null]])))", ["explain-data.js", "explain.js"], pre)

    def test_a_urine_lab_finds_no_blood_labs_text_or_page(self):
        series = [{"name": "Glucose (UA)", "loinc": "2350-7"}, {"name": "GLUCOSE (UA)", "key": "loinc:2350-7|mg/dL"},
                  {"name": "Glucose", "loinc": "2350-7"}, {"name": "Potassium (urine)", "unit": "mmol/L"},
                  {"name": "Sodium (Urine, random)"}, {"name": "Creatinine (24 hr urine)"}, {"name": "Glucose (CSF)"},
                  {"name": "Potassium (stool)"}, {"name": "Glucose (pleural fluid)"}, {"name": "Creatinine (24 hr)"},
                  {"name": "Sodium (U)"}, {"name": "Potassium (Ur)"}, {"name": "Glucose ( UA )"},
                  # (review round 1) UA with its letters apart, body fluid's BF, a spot sample, and urine and CSF in the
                  # words of other languages
                  {"name": "Glucose (U/A)"}, {"name": "Potassium (U.A.)"}, {"name": "Glucose (BF)"},
                  {"name": "Sodium (spot)"}, {"name": "Glucose (Urin)"}, {"name": "Potassium (Harn)"},
                  {"name": "Glucose (Liquor)"}, {"name": "Sodium (orina)"}, {"name": "Creatinine (urina)"}]
        got = self.found(series, [s["name"] for s in series] + ["Glucose (Urine)"])   # (the last in no series: a drawer's row)
        self.assertEqual({n: v for n, v in got.items() if v != [None, None, None]}, {})

    def test_a_lab_is_found_by_its_own_code_or_its_name(self):
        fix, real, pages = self.fix["codes"], self.real["codes"], self.pages
        # (the shipped files' entries by the code alone, none where a file has none: explanations 4 adds some)
        page = lambda c: pages["pages"][pages["codes"][c]]["url"] if c in pages["codes"] else None   # noqa: E731
        series = [{"name": "Potassium (urine)", "loinc": "2828-2"},          # its own entry (urine), never the blood one
                  {"name": "Glucose, Blood (mmol/L)", "loinc": "2345-7"},    # its own entry and page, by its code
                  {"name": "A lab", "key": "loinc:2823-3|mmol/L"},           # the code alone, from the key
                  {"name": "Glucose (fasting)"},                              # no code, and fasting is no specimen: glucose
                  {"name": "ALT (U/L)"}, {"name": "Sodium (external)"},       # no code, a unit or a source in the brackets
                  {"name": "Hemoglobin", "loinc": "HGB"},                     # a code that isn't LOINC's: the name
                  {"name": "Potassium (watch)", "watch": True},               # a watch's measure: none (as before)
                  {"name": "Urine Protein (24 hr)"}, {"name": "Urine Color (UA)"},   # a specimen's name without its
                  {"name": "Glucose, Blood (urine)"}]                        # "(…)" is its own; a blood one never
        got = self.found(series, [s["name"] for s in series] + ["Creatinine"])   # (in no series: the name)
        self.assertEqual(got, {
            "Potassium (urine)": [fix["2828-2"], real.get("2828-2"), page("2828-2")],
            "Glucose, Blood (mmol/L)": [fix["2345-7"], real.get("2345-7"), page("2345-7")],
            "A lab": [fix["2823-3"], real.get("2823-3"), page("2823-3")],
            "Glucose (fasting)": [fix["2345-7"], real.get("2345-7"), page("2345-7")],
            "ALT (U/L)": [None, real["1742-6"], page("1742-6")],
            "Sodium (external)": [None, real["2951-2"], page("2951-2")],
            "Hemoglobin": [None, real["718-7"], page("718-7")],
            "Potassium (watch)": [None, None, None],
            "Urine Protein (24 hr)": [None, self.real["names"].get("urine protein"), "https://medlineplus.gov/lab-tests/protein-in-urine/"],
            "Urine Color (UA)": [None, self.real["names"].get("urine color"), "https://medlineplus.gov/ency/article/003579.htm"],
            "Glucose, Blood (urine)": [None, None, None],
            "Creatinine": [None, real["2160-0"], page("2160-0")]})

    def test_the_common_other_codes_of_a_covered_test_find_its_entry_and_page(self):
        # (#1951 follow-up) a blood test coded another common way (serum or plasma, SI units, a method), named as the
        # importer names it, finds the page of the code the files already list for the test, and its explanation where
        # the test has one. (name, other code, the listed code or, for D-Dimer, its page's name)
        cases = [("Glucose, Blood", "1558-6", "1558-6"), ("Glucose, Blood", "14749-6", "2345-7"),
                 ("Creatinine", "14682-9", "2160-0"), ("Creatinine", "38483-4", "2160-0"),
                 ("Hemoglobin", "20509-6", "718-7"), ("Hematocrit", "20570-8", "4544-3"),
                 ("Platelet Count", "26515-7", "777-3"), ("WBC", "26464-8", "6690-2"), ("RBC", "26453-1", "789-8"),
                 ("Neutrophils Absolute", "26499-4", "751-8"), ("Sodium", "2947-0", "2951-2"),
                 ("ALT", "1743-4", "1742-6"), ("Hemoglobin A1c", "17856-6", "4548-4"), ("TSH", "11580-8", "3016-3"),
                 ("INR", "34714-6", "6301-6"),
                 ("Magnesium", "2601-3", "19123-9"), ("hs-CRP", "30522-7", "1988-5"),
                 ("D-Dimer", "48065-7", "d-dimer"), ("D-Dimer", "48066-5", "d-dimer")]
        # (train 5) explanations 4's entries take their tests' other codes; fasting glucose (1558-6) has explanations 5's
        # entry of its own, and its page is Blood Glucose's
        explained_own = {"2160-0", "718-7", "4544-3", "777-3", "6690-2", "789-8", "751-8", "2951-2", "1742-6",
                         "2345-7", "4548-4", "3016-3", "6301-6", "19123-9", "1988-5", "1558-6"}
        real, pages = self.real, self.pages
        for name, code, own in cases:
            with self.subTest(code=code):
                n = pages["names"][own] if own == "d-dimer" else pages["codes"][own]
                want_page = pages["pages"][n]["url"]
                want_entry = real["codes"].get(own)
                self.assertEqual(want_entry is not None, own in explained_own)
                got = self.found([{"name": name, "loinc": code}], [name])[name]
                self.assertEqual(got[1:], [want_entry, want_page])

    def test_a_code_with_no_entry_never_belongs_to_an_entrys_lab(self):
        # the page decides by a series' code alone; within Sanguity's own files that takes no entry away: a code
        # lab_keys knows, with no entry of its own, is never another code of an entry's lab (lab-aliases.json and the
        # presets' labs give each of their labs one code), so none of its spellings finds an entry. Were one to, a
        # series the importer names by that code would lose its entry to the code rule. (A source's other codes for a
        # test, which neither file lists, do lose it, #1951)
        codes = set(common._by_loinc()) | {c for c in presets.load().get("labs") or {} if c != "_about"}
        for ix in (self.real, self.pages, self.fix):
            self.assertEqual([(c, s) for c in sorted(codes - set(ix["codes"])) for s in lab_keys.spellings(c)[1]
                              if s in ix["names"]], [])


# (#1520 slice 7) spellings the page meets beside the file's: the fixtures', and the ones a key rule is for
UNIT_EDGES = ("Tho/cmm", "Thou/cumm", "10^3/uL", "10*3/mm3", "10³/mm³", "x10E3/µL", "K/µL", "MIL/uL", " MG/DL ", "iu/L",
              "seconds", "mL/min", "mL/min/1.73 m2", "kg/m^2", "[lb_av]", "10*9/L", "count/min", "% of total Hgb",
              "constructor")


class PageUnits(unittest.TestCase):
    """(#1520 slice 7) The page's unit line (www/js/explain.js and explain-data.js, run in node): a unit as the page shows it (unitSaid,
    which tests/test_units.py holds to units.said) is keyed as server/explanations.py unit_key keys it, so a series
    finds its unit's words, and the line says its series' units and nothing of its results."""

    def test_the_page_keys_a_unit_as_the_server_does(self):
        from pagejs import page_js
        raw = sorted({u for e in explanations.load()["units"] for u in e["units"]} | set(UNIT_EDGES))
        got = page_js(f"{json.dumps([units_mod.said(u) for u in raw], ensure_ascii=False)}.map(explainUnitKey)", ["explain-data.js", "explain.js"])
        self.assertEqual({r: g for r, g in zip(raw, got) if g != explanations.unit_key(r)}, {})

    def test_the_unit_line(self):   # the series' unit in words; both where converted; none where it can't be said
        from pagejs import page_js
        ix = explanations.index()
        line = lambda series, name: page_js(f"(EXPLAIN = {json.dumps(ix, ensure_ascii=False)}, explainUnitLine({json.dumps(name)}))",
                                            ["explain-data.js", "explain.js"], f"var SERIES = {json.dumps(series, ensure_ascii=False)}, unitSaid = u => u;")
        self.assertEqual(line([{"name": "Hemoglobin", "unit": "g/dL"}], "Hemoglobin"), "Unit: g/dL, grams per decilitre.")
        self.assertEqual(line([{"name": "Platelet Count", "unit": "10³/µL"}], "Platelet Count"), "Unit: 10³/µL, thousands per microlitre.")
        self.assertEqual(line([{"name": "Albumin", "unit": "g/L"}], "Albumin"), "Unit: g/L, grams per litre.")
        self.assertEqual(line([{"name": "Creatinine", "unit": "µmol/L", "uc": {"from": "mg/dL"}}], "Creatinine"),
                         "Shown in µmol/L, micromoles per litre; reported in mg/dL, milligrams per decilitre.")
        self.assertEqual(line([{"name": "Temperature", "unit": "°C", "uc": {"from": "°F"}}], "Temperature"),
                         "Shown in °C, degrees Celsius; reported in °F, degrees Fahrenheit.")
        self.assertEqual(page_js(f"(EXPLAIN = {json.dumps(ix, ensure_ascii=False)}, [explainUnit('G/L'), explainUnit('G/l'), explainUnit(' G / L '), explainUnit('g/L')?.says ?? null])",
                                 ["explain-data.js", "explain.js"], "var unitSaid = u => u;"),
                         [None, None, None, "grams per litre"])
        for series, name in (([{"name": "A", "unit": "furlongs"}], "A"),                                    # a unit the table doesn't know
                             ([{"name": "B", "unit": "g/L", "uc": {"from": "furlongs"}}], "B"),             # nor the one reported
                             ([{"name": "C", "unit": "g/dL"}, {"name": "C", "unit": "g/L"}], "C"),         # two units (Q7)
                             ([{"name": "D", "unit": "g/dL", "watch": True}], "D"),                         # a watch's
                             ([{"name": "E", "unit": ""}], "E"), ([], "F"),                                  # no unit, no series
                             ([{"name": "G", "unit": "constructor"}], "G"),                                 # an object's own key
                             ([{"name": "H", "unit": "G/L"}], "H"),                                         # ambiguous: giga or grams
                             ([{"name": "I", "unit": "G/l"}], "I"),                                         # ambiguous: giga or grams
                             ([{"name": "J", "unit": "g/L", "uc": {"from": "G/L"}}], "J")):                 # ambiguous reported unit
            with self.subTest(name=name):
                self.assertIsNone(line(series, name))


class PagePanels(unittest.TestCase):
    """(#1520 slice 8) Panel matching on the page (www/js/explain.js explainPanel, run in node with panelName from
    util-app.js): JS panelName() matches Python common.panel_name() across every panel name, aka, fixture and demo
    spelling; covered panels resolve and Other, Vitals and unknown names return null."""

    FIXTURE_PANELS = (
        "CBC", "CBC w/ diff", "CBC WITH DIFFERENTIAL", "CBC with Differential", "CBC (INCLUDES DIFF/PLT)",
        "CBC With Differential/Platelet", "CBC panel - Blood by Automated count", "Manual Differential", "RED CELL INDICES",
        "BMP", "Basic metabolic panel", "BASIC METABOLIC PANEL", "Chem",
        "Comprehensive Metabolic Panel", "COMPREHENSIVE METABOLIC PANEL", "Comp. Metabolic Panel (14)",
        "Hepatic Function Panel", "HEPATIC PANEL", "LIPID PANEL", "Lipid Panel", "INFLAMMATION", "URINALYSIS",
    )

    @staticmethod
    def _panel_name_js():
        with open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8") as f:
            src = f.read()
        return re.search(r"const LAB_WORDS = .*?const panelName = .*?\n.*?;", src, re.S).group(0)

    def test_panel_name_parity_with_python(self):
        from pagejs import page_js
        raw = sorted({x for e in explanations.load()["panels"] for x in e["names"] + e.get("aka", [])}
                     | set(self.FIXTURE_PANELS) | {"Other", "Vitals", "Results given in words", "IRON AND TIBC"})
        got = page_js(f"{json.dumps(raw, ensure_ascii=False)}.map(panelName)", [], self._panel_name_js())
        self.assertEqual({r: (g, common.panel_name(r)) for r, g in zip(raw, got) if g != common.panel_name(r)}, {})

    def test_fixture_and_demo_report_panels_resolve(self):
        ix = explanations.index()["panelNames"]
        for name in self.FIXTURE_PANELS:
            with self.subTest(panel=name):
                self.assertIn(common.panel_name(name).lower(), ix)
        for name in ("Other", "Vitals", "Results given in words", "Outside labs", "Lab panel", "PCR", "Electrolyte panel", "Renal function panel"):
            with self.subTest(unmapped=name):
                self.assertNotIn(common.panel_name(name).lower(), ix)

    def test_explain_panel_lookup(self):
        from pagejs import page_js
        ix = explanations.index()
        mapped = ["Blood count", "CBC WITH DIFFERENTIAL", "CBC W/ AUTO DIFF", "CBC w/o diff", "CBC panel - Blood by Automated count",
                  "Metabolic", "Metabolic panel", "Comp. Metabolic Panel (14)", "Liver", "Hepatic Function Panel", "Pancreas",
                  "Coagulation", "Protime-INR", "Inflammation", "Lipids", "LIPID PANEL", "Viral load",
                  "Hepatitis", "Hepatitis panel, acute", "Urine", "URINALYSIS", "Urinalysis, Complete"]
        unmapped = ["Other", "Vitals", "Results given in words", "PCR", "Electrolyte panel", "constructor", "__proto__", ""]
        names = mapped + unmapped
        got = page_js(f"(EXPLAIN = {json.dumps(ix, ensure_ascii=False)}, {json.dumps(names)}.map(n => explainPanel(n)?.text ?? null))",
                      ["explain-data.js", "explain.js"], self._panel_name_js())
        by_name = dict(zip(names, got))
        for name in mapped:
            self.assertIsNotNone(by_name[name], name)
        for name in unmapped:
            self.assertIsNone(by_name[name], name)
        none = page_js("(EXPLAIN = null, explainPanel('Blood count'))", ["explain-data.js", "explain.js"], self._panel_name_js())
        self.assertIsNone(none)


class PageTerms(unittest.TestCase):
    """(#1520 slice 9) explainTerms(place) in www/js/explain.js: own keys only, empty when EXPLAIN is null or the place
    is unknown, and matching explanations.index()['places']."""

    def test_explain_terms_lookup_and_safety(self):
        from pagejs import page_js
        ix = explanations.index()
        places = ("lab-results", "labs-legend", "latest", "overview-keylabs", "claim", "costs-claims", "costs-plan", "timeline-kinds")
        got = page_js(
            f"(EXPLAIN = {json.dumps(ix, ensure_ascii=False)}, "
            f"Object.fromEntries({json.dumps(list(places) + ['missing', 'constructor', '__proto__', 'toString', 'hasOwnProperty'])}"
            ".map(p => [p, explainTerms(p).map(t => t.term)])))",
            ["explain-data.js", "explain.js"],
        )
        for p in places:
            self.assertEqual(got[p], [ix["terms"][tid]["term"] for tid in ix["places"][p]], p)
        for p in ("missing", "constructor", "__proto__", "toString", "hasOwnProperty"):
            self.assertEqual(got[p], [], p)
        null_got = page_js(
            f"(EXPLAIN = null, {json.dumps(list(places))}.map(p => explainTerms(p)))",
            ["explain-data.js", "explain.js"],
        )
        self.assertEqual(null_got, [[] for _ in places])
        bad_id = {"terms": {"flag-high": ix["terms"]["flag-high"]}, "places": {"latest": ["constructor", "flag-high", "nope"]}}
        filtered = page_js(
            f"(EXPLAIN = {json.dumps(bad_id, ensure_ascii=False)}, explainTerms('latest').map(t => t.term))",
            ["explain-data.js", "explain.js"],
        )
        self.assertEqual(filtered, ["▲ High"])
        term_got = page_js(
            f"(EXPLAIN = {json.dumps(ix, ensure_ascii=False)}, "
            "[explainTerm('provider-denied')?.term, explainTerm('provider-denied')?.text, "
            "explainTerm('missing'), explainTerm('constructor'), explainTerm('__proto__')])",
            ["explain-data.js", "explain.js"],
        )
        self.assertEqual(term_got, ["Provider denied", ix["terms"]["provider-denied"]["text"], None, None, None])
        self.assertIsNone(page_js("(EXPLAIN = null, explainTerm('provider-denied'))", ["explain-data.js", "explain.js"]))

    def test_explain_terms_body_foot_line(self):
        from pagejs import page_js
        ix = explanations.index()
        stub = ("var present = (...a) => a.flat().filter(Boolean), "
                "el = (tag, props, ...kids) => ({tag, cls: props?.class || '', text: props?.text ?? '', kids});")
        got = page_js(
            f"(EXPLAIN = {json.dumps(ix, ensure_ascii=False)}, "
            "Object.fromEntries(['lab-results', 'claim', 'costs-claims', 'costs-plan', 'timeline-kinds']"
            ".map(p => [p, explainTermsBody(p, {title: 'T'}).find(n => n.cls === 'ex-foot')?.text ?? null])))",
            ["explain-data.js", "explain.js"],
            stub,
        )
        self.assertEqual(got["lab-results"], "Each range is the report's own, or the range set in Profile, Labs and ranges. A mark is the report's, or comes from comparing the value with that range. Sanguity doesn't judge results.")
        for p in ("claim", "costs-claims", "costs-plan", "timeline-kinds"):
            self.assertEqual(got[p], "Written for Sanguity.", p)


class WordsPage(unittest.TestCase):
    """(#1520 slice 11; a section of Help since 2026-12-25, the owner's) What does this word mean? (help.html #words, words.js):
    its six kinds in order from EXPLAIN alone, never from the records, a search over all of them with the entry of that
    name first, and nothing listed when EXPLAIN is null."""

    def test_the_glossary_is_a_section_of_help_and_no_tab(self):
        from server import settings
        self.assertNotIn("words", settings.TABS)
        def www(*path):
            with open(os.path.join(ROOT, "www", *path), encoding="utf-8") as f:
                return f.read()
        page = www("help.html")
        self.assertIn('<section class="card" id="words"', page)
        at = [page.index(f'<script src="js/{f}.js" defer>') for f in ("util", "explain-data", "words", "help")]
        self.assertEqual(at, sorted(at))   # words.js needs explain-data.js, and help.js starts it
        self.assertNotIn('"js/explain.js"', page)   # the popovers are the records page's
        self.assertNotIn("words.js", www("index.html") + www("js", "app.js"))
        self.assertIn('"js/words.js"', www("sw.js"))

    def test_words_kinds_in_order_and_nothing_of_the_records(self):
        from pagejs import page_js
        ix = explanations.index()
        pages = lab_pages.index()
        # Synthetic series with distinctive fictional values, dates, flags, and ranges that must never appear in entries
        series = [
            {"name": "Hemoglobin", "loinc": "718-7", "unit": "g/dL", "pts": [["2026-09-14T08:00:00", 991.73, 888, 999, "H", "991.73"]]},
            {"name": "Platelet Count", "loinc": "777-3", "unit": "K/uL", "pts": [["2026-08-03T08:00:00", 442.19, 111, 555, "L", "442.19"]]},
            {"name": "Heart Rate (watch)", "watch": True, "loinc": "8867-4", "unit": "bpm", "pts": [["2026-10-01T08:00:00", 77, 60, 100, "", "77"]]},
        ]
        stub = f"var SERIES = {json.dumps(series)};"
        secs = page_js(f"(EXPLAIN = {json.dumps(ix, ensure_ascii=False)}, TEST_PAGES = {json.dumps(pages, ensure_ascii=False)}, wordsSections())",
                       ["explain-data.js", "words.js"], stub)
        self.assertEqual([s["title"] for s in secs], ["Words beside results", "Groups of tests", "Lab tests", "Units", "Insurance and bills", "Kinds of record"])
        self.assertEqual([s["id"] for s in secs], ["results", "panels", "labs", "units", "costs", "records"])
        labs = next(s["items"] for s in secs if s["id"] == "labs")
        self.assertEqual(len(labs), len(ix["labs"]))   # every lab, whoever is reading
        # Every lab item carries measures, why, credit, and boolean reviewed
        for it in labs:
            self.assertTrue(it["measures"] and it["why"] and it["credit"])
            self.assertIsInstance(it["reviewed"], bool)
        # Personal values, dates, ranges, flags must never appear anywhere in wordsSections output
        blob = json.dumps(secs)
        for secret in ("991.73", "442.19", "2026-09-14", "2026-08-03", "2026-10-01", "888", "999", "Heart Rate (watch)"):
            self.assertNotIn(secret, blob, secret)
        # Units are deduplicated (28 entries) and non-empty
        units_sec = next(s["items"] for s in secs if s["id"] == "units")
        self.assertEqual(len(units_sec), len(explanations.load()["units"]))
        # Words beside results, Insurance and bills, Kinds of record match terms in explanations.json
        for grp in ("results", "costs", "records"):
            got_ids = [it["id"] for it in next(s["items"] for s in secs if s["id"] == grp)]
            want_ids = [tid for tid, t in ix["terms"].items() if t["group"] == grp]
            self.assertEqual(got_ids, want_ids, grp)
        # Fallback when EXPLAIN is null
        self.assertEqual(page_js("(EXPLAIN = null, wordsSections())", ["explain-data.js", "words.js"], stub), [])

    def test_words_panels_read_more_and_search_filter(self):
        from pagejs import page_js
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, "explanations.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(GOOD, f)
            was = explanations.EXPLANATIONS_FILE
            try:
                explanations.EXPLANATIONS_FILE = path
                explanations.load.cache_clear(), explanations.index.cache_clear()
                ix = explanations.index()
            finally:
                explanations.EXPLANATIONS_FILE = was
                explanations.load.cache_clear(), explanations.index.cache_clear()
        stub = ""
        res = page_js(
            f"(EXPLAIN = {json.dumps(ix, ensure_ascii=False)}, TEST_PAGES = null, (() => {{ "
            "const secs = wordsSections(); "
            "const filtered = wordsFilter(secs, 'auto diff'); "
            "const multi = wordsFilter(secs, 'red blood'); "
            "const none = wordsFilter(secs, 'zzznonexistent'); "
            "const empty = wordsFilter(secs, '   '); "
            "return {secs, filtered, multi, none, empty}; })())",
            ["explain-data.js", "words.js"],
            stub,
        )
        panels = next(s["items"] for s in res["secs"] if s["id"] == "panels")
        self.assertEqual(len(panels), 1)
        self.assertEqual(panels[0]["title"], "Blood count")
        self.assertEqual(panels[0]["page"]["url"], GOOD["panels"][0]["page"])
        self.assertFalse(panels[0]["reviewed"])
        self.assertEqual([s["id"] for s in res["filtered"]], ["panels"])
        self.assertEqual([s["id"] for s in res["multi"]], ["labs"])
        self.assertEqual(res["none"], [])
        self.assertEqual([s["id"] for s in res["empty"]], ["results", "panels", "labs", "units", "costs", "records"])

    def test_words_labs_are_named_as_the_app_names_them(self):   # (slice 11 review) by the server, never guessed on the page
        titles = self.words("Object.fromEntries(wordsSections().find(s => s.id === 'labs').items.map(x => [x.id, x.title]))")
        want = {}
        for n, e in enumerate(explanations.load()["labs"]):   # lab-aliases.json's display or name, else the condition preset's, else aka's
            sp = lab_keys.spellings(e["labs"][0])
            name = sp and sp[0]
            want[f"lab-{n}"] = common.lab_defs().get(name, {}).get("display") or name or e["aka"][0]
        self.assertEqual(titles, want)
        by_code = lambda c: titles[f"lab-{explanations.index()['codes'][c]}"]   # noqa: E731
        for code, name in (("3016-3", "TSH"), ("2132-9", "Vitamin B12"), ("3084-1", "Uric Acid"), ("29247-4", "Sirolimus"),
                           ("2324-2", "GGT"), ("13457-7", "LDL cholesterol"), ("3520-4", "Cyclosporine"), ("777-3", "Platelets"),
                           ("4548-4", "Hemoglobin A1c"), ("98979-8", "eGFR (CKD-EPI)"), ("751-8", "Neutrophils (absolute)"),
                           ("11253-2", "Tacrolimus"), ("8480-6", "Blood pressure, systolic"), ("59408-5", "SpO2 (clinic)")):
            self.assertEqual(by_code(code), name, code)
        self.assertEqual(titles[f"lab-{explained('CMV PCR')}"], "CMV viral load")
        self.assertEqual(len(set(titles.values())), len(titles), "each name once")
        self.assertEqual(self.words("wordsSections().find(s => s.id === 'panels').items.map(x => x.title)"),
                         sorted((e["names"][0] for e in explanations.load()["panels"]), key=str.lower))

    def words(self, expr):
        """expr on the shipped file's index, with words.js loaded as Help has it: no records, so no SERIES and no nice()"""
        from pagejs import page_js
        return page_js(f"(EXPLAIN = {json.dumps(explanations.index(), ensure_ascii=False)}, TEST_PAGES = null, {expr})", ["explain-data.js", "words.js"])

    def test_a_search_puts_the_entry_of_that_name_first(self):
        first = lambda q: self.words(f"wordsHits(wordsSections(), {json.dumps(q)}).slice(0, 1).map(h => [h.sec, h.it.title])")   # noqa: E731
        for q, want in (("hemoglobin", ["labs", "Hemoglobin"]), ("Hemoglobin ", ["labs", "Hemoglobin"]), ("DEDUCTIBLE", ["costs", "Deductible"]),
                        ("mg/dL", ["units", "Milligrams per decilitre"]), ("a1c", ["labs", "Hemoglobin A1c"]), ("platelets", ["labs", "Platelets"]),
                        ("10³/µL", ["units", "Thousands per microlitre"]), ("white blood cells", ["labs", "WBC"]), ("red blood cells", ["labs", "RBC"]),
                        ("mL/min/1.73 m2", ["units", "Millilitres per minute for an average adult body size"]), ("hemoglobin?", ["labs", "Hemoglobin"]),
                        ("“Hemoglobin”", ["labs", "Hemoglobin"]), ("mg/dl.", ["units", "Milligrams per decilitre"])):
            self.assertEqual(first(q), [want], q)
        for q in ("", "   ", "?", "zzznomatch1520"):
            self.assertEqual(first(q), [], q)
        # every match of the filter is there, once, those named by the word before those that only mention it
        got = self.words("(s => [wordsHits(s, 'blood').map(h => [h.sec, h.it.id, h.n]), wordsFilter(s, 'blood').flatMap(x => x.items.map(i => [x.id, i.id]))])(wordsSections())")
        self.assertEqual(sorted(h[:2] for h in got[0]), sorted(got[1]))
        self.assertEqual([h[2] for h in got[0]], sorted(h[2] for h in got[0]))

    def test_words_search_reads_no_credit_or_review_line(self):   # (slice 11 review) else "medicine" is every MedlinePlus lab
        found = lambda q: self.words(  # noqa: E731
            f"wordsFilter(wordsSections(), {json.dumps(q)}).flatMap(s => s.items.map(i => [i.title, JSON.stringify([i.title, i.aliases, i.text, i.measures, i.why]).toLowerCase()]))")
        self.assertEqual(found("National Library of Medicine"), [])
        for q in ("medicine", "clinician"):
            got = found(q)
            self.assertTrue(got, q)
            self.assertEqual([t for t, own in got if q not in own], [], q)

    def test_words_search_finds_a_unit_as_the_app_shows_it(self):   # (slice 11 review)
        qs = {"10³/µL": "Thousands per microlitre", "10*3/uL": "Thousands per microlitre", "10⁶/µL": "Millions per microlitre",
              "µmol/L": "Micromoles per litre", "mIU/L": "Milli-international units per litre",
              "µIU/mL": "Micro-international units per millilitre", "\u03bcIU/mL": "Micro-international units per millilitre",
              "mL/min/1.73 m²": "Millilitres per minute for an average adult body size", "mm Hg": "Millimetres of mercury", "°F": "Degrees Fahrenheit"}
        got = self.words(f"Object.fromEntries({json.dumps(list(qs))}.map(q => [q, (wordsFilter(wordsSections(), q).find(s => s.id === 'units')?.items || []).map(i => i.title)]))")
        for q, title in qs.items():
            self.assertIn(title, got[q], q)
        self.assertEqual(got["10³/µL"], ["Thousands per microlitre"])
        # only a unit is found by a unit's spelling
        self.assertEqual(self.words("wordsFilter(wordsSections(), '10³/µL').map(s => s.id)"), ["units"])

    def test_words_units_are_spelled_as_people_write_them(self):   # (slice 11 review) never the index's lower-case key
        said = self.words("Object.fromEntries(wordsSections().find(s => s.id === 'units').items.map(i => [i.title, i.said]))")
        for title, want in (("Milli-international units per litre", ["mIU/L"]), ("Micro-international units per millilitre", ["µIU/mL"]),
                            ("Millions per microlitre", ["M/µL", "10⁶/µL", "Million/µL"]), ("Micromoles per litre", ["µmol/L"]),
                            ("Units per litre", ["U/L", "IU/L"]), ("Kilograms per square metre", ["kg/m²"]),
                            ("Degrees Fahrenheit", ["°F"]), ("Degrees Celsius", ["°C"])):
            self.assertEqual(said[title], want, title)
        self.assertEqual(sorted(said.values()), sorted([u for u in dict.fromkeys(map(units_mod.said, e["units"])) if not u.startswith("deg")]
                                                       for e in explanations.load()["units"]))

    def test_costs_say_whose_words_they_are(self):   # (slice 11 review) every reader sees them, wherever they live
        said = self.words("wordsSections().map(s => [s.id, s.note ?? null])")
        self.assertEqual({i: n for i, n in said if n}, {"costs": "These are words U.S. health insurance uses."})
        self.assertEqual(explanations.lint(dict(said)["costs"]), [])
        self.assertEqual(self.words("wordsFilter(wordsSections(), 'deductible').find(s => s.id === 'costs').note"), dict(said)["costs"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
