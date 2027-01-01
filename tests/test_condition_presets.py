#!/usr/bin/env python3
"""Dashboard presets by condition (#186, condition-presets.json, server/presets.py): the definitions file (every lab a
LOINC code with a correct check digit that lab-aliases.json or the file itself names, no lab twice, no spelling for
two tests, a published source for every condition, home readings that exist), what the Settings page is offered for
a fictional profile (labs matched to its own series by code, name or spelling; the problem list's conditions (#1831:
by their codes first, the most specific, status words read; never from an allergy, a resolved problem or a family
history); adult-only labs left out for a child), who may ask (owners and editors), and "Measures ticked at first" in
the visit summary. Fictional data only.

  python3 tests/test_condition_presets.py
"""
import copy, datetime, json, os, re, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-presets-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config", "profiles"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, db as dbm, main, measures, presets, profiles as prof, records, settings  # noqa: E402
from server.importers import common   # noqa: E402
from tests.pagejs import page_js   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
NEEDS_NODE = unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}
TODAY = datetime.date.today()
with open(os.path.join(ROOT, "condition-presets.json"), encoding="utf-8") as f:
    DOC = json.load(f)


def day(n):
    return (TODAY + datetime.timedelta(days=n)).isoformat() + "T09:00:00"


def series(name, unit="", **kw):
    return {"name": name, "unit": unit, "panel": "", "n": 2, "txt": [], **kw,
            "pts": [[day(-90), 1.0, None, None, "", "1"], [day(-30), 1.1, None, None, "", "1.1"]]}


# a fictional record: creatinine by its canonical name, an A1c by its LOINC code under the lab's own spelling, a
# "UACR" by a spelling only, potassium in a second unit's series too (the one with more results wins), a watch's
# series that is never a lab tile; type 2 diabetes in the problem list, an allergy that mentions CKD and a resolved
# anemia
DATA = {"built": day(0), "source": "fictional", "events": [], "details": {}, "costs": [], "upcoming": [],
        "labs": [series("Creatinine", "mg/dL"), series("GLYCOHEMOGLOBIN (A1C), HPLC", "%", loinc="4548-4"),
                 series("UACR", "mg/g"), {**series("Potassium, Blood", "mmol/L"), "pts": series("x")["pts"] * 2},
                 series("Potassium, Blood (mEq/L)", "mEq/L", loinc="2823-3"), series("Glucose, Blood", "mg/dL", watch=True)],
        "problems": [{"name": "Type 2 diabetes mellitus without complications", "type": "Diagnosis", "status": "Active"},
                     {"name": "Allergy: CKD contrast (rash)", "type": "Allergy", "status": "Active"},
                     {"name": "Anemia", "type": "Diagnosis", "status": "Resolved"},
                     {"name": "Pulmonary hypertension", "type": "Diagnosis", "status": "Active"}]}


class Definitions(unittest.TestCase):
    """The file as reviewed: tests/test_condition_presets.py is what a contributor's new condition must pass."""

    def test_the_file_passes_its_checks(self):
        self.assertEqual(presets.check(DOC), [])
        self.assertEqual(presets.load()["conditions"], DOC["conditions"])

    def test_starter_set(self):
        ids = [c["id"] for c in DOC["conditions"]]
        for want in ("type-2-diabetes", "chronic-kidney-disease", "hypertension", "heart-failure", "thyroid-disease",
                     "high-cholesterol", "liver-disease", "anemia", "cancer-treatment"):
            self.assertIn(want, ids)
        self.assertTrue(8 <= len(ids) <= 200)
        for c in DOC["conditions"]:
            self.assertTrue(c["sources"], c["id"])
            self.assertFalse(c["reviewed"], f"{c['id']}: no clinician has reviewed it yet; say so until one has")
        self.assertIn("clinician", DOC["_review"])

    def test_every_lab_is_a_known_loinc_code(self):
        for code in [c for c in common._by_loinc()]:
            self.assertTrue(presets.loinc_ok(code), f"lab-aliases.json's {code}")
        self.assertTrue(presets.loinc_ok("718-7") and presets.loinc_ok("98979-8"))
        self.assertFalse(presets.loinc_ok("718-6") or presets.loinc_ok("7187") or presets.loinc_ok("abc-1"), "a wrong check digit, no dash")
        for c in DOC["conditions"]:
            for code in c["labs"]:
                self.assertTrue(presets.loinc_ok(code), f"{c['id']}: {code}")
                self.assertTrue(code in common._by_loinc() or code in DOC["labs"], f"{c['id']}: {code} is named somewhere")
            self.assertEqual(len(set(c["labs"])), len(c["labs"]), f"{c['id']}: no lab twice")

    def test_the_fuller_list(self):
        """#187: the issue's groups each have conditions; every code in the file's own labs table is used, and every
        code in every definition is known (form, check digit, named by lab-aliases.json or the table)."""
        ids = {c["id"] for c in DOC["conditions"]}
        for want in ("type-1-diabetes", "prediabetes", "gestational-diabetes", "hypothyroidism", "hyperthyroidism", "gout",
                     "atrial-fibrillation", "coronary-artery-disease", "familial-hypercholesterolemia", "dialysis", "kidney-transplant",
                     "hepatitis-b", "hepatitis-c", "cirrhosis", "celiac-disease", "crohns-disease", "ulcerative-colitis",
                     "sickle-cell-disease", "hemochromatosis", "multiple-myeloma", "prostate-cancer", "colorectal-cancer",
                     "rheumatoid-arthritis", "lupus", "hiv", "pulmonary-hypertension", "epilepsy-drug-levels", "pregnancy",
                     "testosterone-therapy", "eating-disorders", "alcohol-use-disorder", "warfarin", "lithium", "clozapine",
                     "dmard-monitoring", "isotretinoin", "amiodarone", "statin"):
            self.assertIn(want, ids)
        used = {code for c in DOC["conditions"] for code in c["labs"]}
        for sys_ in DOC["systems"]:
            self.assertTrue(any(c["system"] == sys_["id"] for c in DOC["conditions"]), f"{sys_['id']} has a condition")
        for code in DOC["labs"]:
            if code != "_about":
                self.assertTrue(presets.loinc_ok(code), code)
                self.assertIn(code, used, f"labs: {code} is listed but no condition uses it")
        for code in used:
            self.assertTrue(presets.loinc_ok(code) and presets.lab(DOC, code), f"{code} is a known LOINC code")
        self.assertTrue(presets.lab(DOC, "2857-1")["adult"], "PSA: an adult's measure")

    def test_wording_names_no_dose_or_advice(self):
        """Medicine entries name what's commonly monitored, never a dose; nothing tells anyone what to do."""
        dose = re.compile(r"\b\d+(\.\d+)?\s*(mg|mcg|µg|g|ml|units?|iu|mmol)\b", re.I)
        advice = re.compile(r"\b(should|must|recommend|you need|get tested)\b", re.I)
        for c in DOC["conditions"]:
            text = " ".join([c["name"], *c["synonyms"]])
            self.assertFalse(dose.search(text), f"{c['id']}: no dose")
            self.assertFalse(advice.search(text), f"{c['id']}: no advice")
        self.assertIn("never a dose", DOC["_about"])

    def test_a_condition_ruled_out_however_its_status_is_joined_suggests_nothing(self):
        for status in ("Refuted by test", "EnteredInError", "entered_in_error"):
            with self.subTest(status):
                self.assertEqual(presets.suggestions(DOC, [{"name": "Gout", "type": "Diagnosis", "status": status}]), [])
        self.assertEqual([x["id"] for x in presets.suggestions(DOC, [{"name": "Gout", "type": "Diagnosis", "status": "Not refuted"}])], ["gout"])

    def test_suggestions_for_the_fuller_list(self):
        """Look-alike problems don't suggest the wrong preset (the "except" words, #187)."""
        def ids(name, **kw):
            return [x["id"] for x in presets.suggestions(DOC, [{"name": name, "type": "Diagnosis", **kw}])]
        self.assertEqual(ids("Hashimoto's thyroiditis"), ["hypothyroidism"])
        self.assertEqual(ids("Toxic multinodular goiter"), ["hyperthyroidism"])
        self.assertEqual(ids("Sickle cell trait"), [])
        self.assertEqual(ids("Sickle beta thalassemia"), ["sickle-cell-disease"])
        self.assertEqual(ids("Lupus anticoagulant positive"), [])
        self.assertEqual(ids("Hearing aids"), [])
        self.assertEqual(ids("Hepatitis B vaccination"), [])
        self.assertEqual(ids("Gestational hypertension"), ["preeclampsia"])
        self.assertEqual(ids("Medullary thyroid cancer"), ["cancer-treatment"])
        self.assertEqual(ids("Smoldering multiple myeloma"), ["mgus"])
        self.assertEqual(ids("Primary biliary cirrhosis"), ["primary-biliary-cholangitis"])
        self.assertEqual(ids("Statin intolerance"), [])
        self.assertEqual(ids("Latent tuberculosis"), [])
        self.assertEqual(ids("HIV pre-exposure prophylaxis (PrEP)"), ["hiv-prep"])
        self.assertEqual(ids("Familial hypercholesterolemia"), ["familial-hypercholesterolemia"])
        self.assertEqual(ids("End stage renal disease (ESRD)"), ["dialysis"])
        self.assertEqual(ids("Alcohol-induced pseudo-Cushing's syndrome"), [])
        self.assertEqual(ids("Pseudo Cushing syndrome"), [])

    def test_home_readings_and_summary_ticks_exist(self):
        for h, (label, tile, sec) in presets.HOME.items():
            self.assertTrue(tile is None or tile in settings.HOME_TILES, h)
            self.assertIn(sec, measures.IDS, h)
        self.assertEqual(settings.SUMMARY_TICKS, measures.LABELS, "Settings → Visit summary offers measures.py's sections")

    def test_what_the_checks_catch(self):
        def bad(change):
            d = copy.deepcopy(DOC)
            change(d)
            return " ".join(presets.check(d))
        c0 = lambda d: d["conditions"][0]
        self.assertIn("check digit", bad(lambda d: c0(d)["labs"].append("4548-5")))
        self.assertIn("doesn't know 1234-4", bad(lambda d: c0(d)["labs"].append("1234-4")))
        self.assertIn("twice", bad(lambda d: c0(d)["labs"].append(c0(d)["labs"][0])))
        self.assertIn("a source", bad(lambda d: c0(d).update(sources=[])))
        self.assertIn("https", bad(lambda d: c0(d)["sources"][0].update(url="http://example.test")))
        self.assertIn("year", bad(lambda d: c0(d)["sources"][0].pop("year")))
        self.assertIn("used twice", bad(lambda d: d["conditions"].append(copy.deepcopy(c0(d)))))
        self.assertIn("synonym", bad(lambda d: d["conditions"][1]["synonyms"].append("T2D")))
        self.assertIn("system", bad(lambda d: c0(d).update(system="lungs")))
        self.assertIn("home", bad(lambda d: c0(d).update(home=["steps"])))
        self.assertIn("reviewed", bad(lambda d: c0(d).pop("reviewed")))
        self.assertIn("unknown keys", bad(lambda d: c0(d).update(note="x")))
        self.assertIn("not Hgb", bad(lambda d: d["labs"].update({"718-7": {"name": "Hgb"}})), "a code lab-aliases.json knows keeps its name")
        self.assertIn("another test", bad(lambda d: d["labs"]["4548-4"]["aka"].append("HGB")), "a spelling of another test")
        self.assertIn("both", bad(lambda d: d["labs"]["2093-3"]["aka"].append("HbA1c")), "one spelling, two codes")
        self.assertIn("both Total Cholesterol", bad(lambda d: (d["labs"].update({"14647-2": {"name": "Total Cholesterol"}}),
                                                                c0(d)["labs"].append("14647-2"))), "two codes, one name, in one condition")
        self.assertIn("icd10", bad(lambda d: c0(d).update(icd10=["E1"])), "an ICD-10 code's form")
        self.assertIn("icd10", bad(lambda d: c0(d).update(icd10="E11")))
        self.assertIn("SNOMED CT", bad(lambda d: c0(d).update(snomed=["44054007"])), "a SNOMED CT id's check digit")
        self.assertIn("listed twice", bad(lambda d: c0(d)["icd10"].append("E11")))
        self.assertIn("is also type-2-diabetes's", bad(lambda d: d["conditions"][1].update(icd10=["E11"])), "a code names one condition")
        self.assertIn("after must name", bad(lambda d: c0(d).update(after="no-such-condition")))
        self.assertIn("after must name", bad(lambda d: c0(d).update(after=True)))
        self.assertTrue(presets.sctid_ok("44054006") and presets.sctid_ok("709044004"))
        self.assertFalse(presets.sctid_ok("44054007") or presets.sctid_ok("12345") or presets.sctid_ok(44054006) or presets.sctid_ok("44054016"), "check digit, length, a string, a concept's partition")

    def test_codes_and_after(self):
        """(#1831) a condition's ICD-10-CM and SNOMED CT codes, listed only where a code means exactly that condition, and
        the preset a problem in remission, a history of one, resolved or status post gets (its "after")."""
        by = {c["id"]: c for c in DOC["conditions"]}
        self.assertEqual((by["type-2-diabetes"]["icd10"], by["type-2-diabetes"]["snomed"]), (["E11"], ["44054006"]))
        self.assertEqual((by["high-cholesterol"]["icd10"][0], by["familial-hypercholesterolemia"]["icd10"]), ("E78.0", ["E78.01"]), "the longer code is FH's")
        self.assertEqual((by["immune-thrombocytopenia"]["icd10"], by["immune-thrombocytopenia"]["snomed"]), (["D69.3"], ["32273002", "2897005"]),
                         "the inactive concept and its active replacement")
        self.assertEqual(by["immune-thrombocytopenia"]["synonyms"], ["ITP", "immune thrombocytopenia", "immune thrombocytopenic purpura",
                                                                     "idiopathic thrombocytopenic purpura", "autoimmune thrombocytopenia"], "no generic words (#1831)")
        codes = [k for c in DOC["conditions"] for k in c.get("icd10", [])]
        for wide in ("C73", "C90.0", "D57", "D56", "I48", "E66", "C18", "Z79.01", "C83.0", "E04", "E27.4", "E24", "K51", "I73.9", "G40",
                     "G40.8", "G40.9", "G40.4", "G40.5", "K51.5", "I70.2"):
            self.assertNotIn(wide, codes, f"{wide} covers more than one preset's condition, or another condition: its words decide")
        self.assertFalse([c["id"] for c in DOC["conditions"] if (c.get("icd10") or c.get("snomed")) and (c["system"] == "medicines" or c["id"] == "cancer-treatment")])
        self.assertEqual({c["id"]: c["after"] for c in DOC["conditions"] if "after" in c},
                         {i: i for i in ("kidney-transplant", "multiple-myeloma", "prostate-cancer", "colorectal-cancer", "ovarian-cancer",
                                         "liver-cancer", "testicular-cancer", "thyroid-cancer")})   # (Owner question 3a)


class ProblemList(unittest.TestCase):
    """(#1831) The problem list's conditions (presets.suggestions): a problem's ICD-10 or SNOMED CT code first, else its
    words, the most specific condition only; one in remission, a history of one, resolved or status post gets only its
    condition's "after" preset; a family history is never read. Fictional problems."""

    def ids(self, *problems):
        return [x["id"] for x in presets.suggestions(DOC, [p if isinstance(p, dict) else {"name": p, "type": "Diagnosis"} for p in problems])]

    def test_the_issues_four_problems(self):
        got = presets.suggestions(DOC, [{"name": n, "type": "Diagnosis", "status": "Active"} for n in ("Vitamin D deficiency, unspecified",
                                  "Anemia, unspecified", "Thrombocytopenia, unspecified", "Acute lymphoblastic leukemia, in remission")])
        self.assertEqual(got, [{"id": "vitamin-d-deficiency", "problem": "Vitamin D deficiency, unspecified"}, {"id": "anemia", "problem": "Anemia, unspecified"}])

    def test_generic_words_name_no_cause(self):
        for n in ("Thrombocytopenia", "Low platelets", "Low platelet count", "Thrombocytopenia, unspecified", "Heparin-induced thrombocytopenia"):
            self.assertEqual(self.ids(n), [], n)
        for n in ("Immune thrombocytopenia", "Chronic ITP"):
            self.assertEqual(self.ids(n), ["immune-thrombocytopenia"], n)

    def test_the_most_specific_condition_named(self):
        self.assertEqual(self.ids("Chronic lymphocytic leukemia"), ["chronic-lymphocytic-leukemia"], "not also cancer's leukemia")
        for n in ("Prostate cancer", "Malignant neoplasm of prostate"):
            self.assertEqual(self.ids(n), ["prostate-cancer"], n)
        for n in ("Acute lymphoblastic leukemia", "Hodgkin lymphoma"):
            self.assertEqual(self.ids(n), ["cancer-treatment"], n)
        self.assertEqual(self.ids("Lymphomatoid papulosis"), [], "whole words only: lymphomatoid isn't lymphoma")
        self.assertEqual(self.ids("Type 2 diabetes mellitus with diabetic chronic kidney disease"), ["type-2-diabetes", "chronic-kidney-disease"],
                         "two conditions in separate places: both")

    def test_status_words_are_read(self):
        for n in ("Acute lymphoblastic leukemia, in remission", "Hodgkin lymphoma, in remission", "History of breast cancer",
                  "Iron deficiency anemia, resolved", "History of type 2 diabetes", "H/O tuberculosis", "Hx breast cancer", "Hx: breast cancer",
                  "Hx of breast cancer",
                  {"name": "Hodgkin lymphoma", "status": "Remission"}, {"name": "Hodgkin lymphoma", "status": "In remission"}):
            self.assertEqual(self.ids(n), [], n)
        self.assertEqual(self.ids("Personal history of malignant neoplasm of prostate"), ["prostate-cancer"], "its after")
        for n in ("Status post kidney transplant", "S/P renal transplant"):
            self.assertEqual(self.ids(n), ["kidney-transplant"], n)
        self.assertEqual(self.ids("Multiple myeloma in remission"), ["multiple-myeloma"])
        for n in ("Type 2 diabetes mellitus without complications in remission", "T2DM without complications in remission",
                  "Hodgkin lymphoma not otherwise specified in remission", "Lymphoma without recurrence in remission"):
            self.assertEqual(self.ids(n), [], f"{n}: a negation reaches remission only through remission's own words")
        for n in ("not having achieved remission", "not in remission", "failed to achieve remission", "with failed remission",
                  "no remission", "not yet in complete remission", "never in remission", "not in full or partial remission"):
            self.assertEqual(self.ids("Acute myeloid leukemia " + n), ["cancer-treatment"], f"{n}: a negated remission isn't past")
        for n in ("remission not achieved", "remission not yet achieved", "remission was not achieved", "no remission",
                  "remission has not been achieved", "remission never attained"):
            self.assertEqual(self.ids("Acute myeloid leukemia, " + n), ["cancer-treatment"], f"{n}: negated after the word, still not past")
        for n, want in (("Acute lymphoblastic leukemia not having achieved remission", ["cancer-treatment"]),   # CDC's titles (C91.00, C92.00,
                        ("Acute myeloblastic leukemia, not having achieved remission", ["cancer-treatment"]),   # C95.00, C91.10, C92.10)
                        ("Acute leukemia of unspecified cell type not having achieved remission", ["cancer-treatment"]),
                        ("Chronic lymphocytic leukemia of B-cell type not having achieved remission", ["chronic-lymphocytic-leukemia"]),
                        ("Chronic myeloid leukemia, BCR/ABL-positive, not having achieved remission", ["chronic-myeloid-leukemia"]),
                        ("Acute myeloid leukemia in remission", []), ("Acute myeloid leukemia in partial remission", []),
                        ("Chronic myeloid leukemia, BCR/ABL-positive, in remission", []),
                        ("Acute myeloid leukemia in remission not requiring treatment", [])):
            self.assertEqual(self.ids(n), want, n)
        for n in ("no longer in remission", "not currently in remission", "out of remission", "didn't achieve remission",
                  "didn\u2019t achieve remission", "did not achieve remission", "hasn't achieved remission", "isn't in remission",
                  "never had a remission", "failure to achieve remission", "unable to achieve remission", "not in clinical remission",
                  "not in hematologic remission", "not in molecular remission", "came out of remission", "failed to attain remission",
                  "failed to reach remission", "unable to reach remission", "not attaining remission"):
            self.assertEqual(self.ids("Acute myeloid leukemia, " + n), ["cancer-treatment"], f"{n}: not in remission, so not past")
        for n in ("in complete hematologic remission", "in molecular remission", "in remission, no longer on treatment",
                  "in remission, not achieved MRD negativity", "never been out of remission", "has not been out of remission since 2019",
                  "never went out of remission", "never came out of remission", "never fell out of remission", "never slipped out of remission",
                  "did not go out of remission", "didn't fall out of remission", "no longer out of remission", "remission: not achieved"):
            self.assertEqual(self.ids("Acute myeloid leukemia " + n), [], f"{n}: past (the last is fewer offers, never a wrong one)")
        self.assertEqual(self.ids("Hodgkin lymphoma never came out of remission"), [], "a negator up to 3 words before out of remission")
        for n in ("out of remission", "went out of remission", "Acute myeloid leukemia, not responding, out of remission",
                  "never treated; went out of remission", "no relapse, then out of remission"):   # a negation never crosses punctuation
            self.assertEqual(self.ids(n if n.startswith("Acute") else "Acute myeloid leukemia " + n), ["cancer-treatment"], n)
        self.assertEqual(self.ids("Multiple myeloma in relapse"), ["multiple-myeloma"], "in relapse is current")

    def test_a_family_history_is_never_offered(self):
        for n in ("Family history of type 2 diabetes", "Family history of prostate cancer", "FHx: type 2 diabetes",
                  {"name": "Type 2 diabetes (mother)", "code": "Z83.3", "system": "ICD-10-CM"},
                  "Family hx of colon cancer", "FAMILY HX: colon cancer", "FHx colon cancer", "fhx of colon cancer", "Fam hx colon cancer",
                  "Fam. hx of colon cancer", "Family h/o colon cancer", "Fam history of colon cancer", "Family  hx of colon cancer", "Family-history of colon cancer",
                  "Family hist of colon cancer", "Family hist. colon cancer", "Fam hist colon cancer", "FAM HIST: colon cancer",
                  "Family histories of colon cancer",
                  {"name": "Family hx of colon cancer", "code": "312824007", "system": "SNOMED CT"}):
            self.assertEqual(self.ids(n), [], n)
        for n in ("hx of colon cancer", "Hx colon cancer", "h/o colon cancer", "History of colon cancer"):
            self.assertEqual(self.ids(n), ["colorectal-cancer"], f"{n}: the person's own, past: its after")
        self.assertEqual(self.ids("Familial hypercholesterolemia"), ["familial-hypercholesterolemia"], "familial isn't family")

    def test_codes_first(self):
        I = lambda n, c, s="ICD-10-CM": {"name": n, "type": "Diagnosis", "code": c, "system": s}   # noqa: E731, E741
        for p in (I("Sugar problem (fictional words)", "E11.9"), I("Sugar problem (fictional words)", "E119", "2.16.840.1.113883.6.90"),
                  I("Sugar problem (fictional words)", "E11.9", "http://hl7.org/fhir/sid/icd-10/"), I("Sugar problem (fictional words)", "e11.9", "icd-10-cm"),
                  I("Sugar problem (fictional words)", "E11.9", "urn:oid:2.16.840.1.113883.6.3")):
            self.assertEqual(self.ids(p), ["type-2-diabetes"], p)
        self.assertEqual(self.ids(I("Thyroid disease", "E03.9")), ["hypothyroidism"], "its code, where its words alone say thyroid-disease")
        self.assertEqual(self.ids(I("Hypercholesterolemia (fictional words)", "E78.01")), ["familial-hypercholesterolemia"], "the longer code")
        self.assertEqual(self.ids(I("Low platelets", "D69.3")), ["immune-thrombocytopenia"])
        self.assertEqual(self.ids(I("Platelet disorder (fictional words)", "2897005", "SNOMED CT")), ["immune-thrombocytopenia"])
        self.assertEqual(self.ids(I("Thrombocytopenia, unspecified", "D69.6")), [])
        for p, want in ((I("Splenic marginal zone lymphoma", "C83.07"), ["cancer-treatment"]), (I("Thyroid nodule", "E04.1"), []),
                        (I("Hypoaldosteronism", "E27.40"), []), (I("Hyporeninemic hypoaldosteronism", "E27.40"), []),
                        (I("Adrenal hemorrhage", "E27.49"), []), (I("Nelson's syndrome", "E24.1"), []),
                        (I("Alcohol-induced pseudo-Cushing's syndrome", "E24.4"), []), (I("Inflammatory polyp of colon", "K51.40"), []),
                        (I("Gland problem (fictional words)", "E04.2"), ["thyroid-disease"]), (I("Gland problem (fictional words)", "E27.1"), ["adrenal-insufficiency"]),
                        (I("Gland problem (fictional words)", "E24.0"), ["cushings-syndrome"]), (I("Bowel problem (fictional words)", "K51.90"), ["ulcerative-colitis"]),
                        (I("Blood problem (fictional words)", "C91.10"), ["chronic-lymphocytic-leukemia"]),
                        (I("Spasm of artery", "I73.9"), []), (I("Vasospasm", "I73.9"), []),
                        (I("Peripheral vascular disease, unspecified", "I73.9"), ["peripheral-artery-disease"]),
                        (I("Leg artery problem (fictional words)", "I70.213"), ["peripheral-artery-disease"]), (I("Other seizures", "G40.89"), []),
                        (I("Brain problem (fictional words)", "G40.909"), ["epilepsy-drug-levels"]), (I("Brain problem (fictional words)", "G40.A09"), ["epilepsy-drug-levels"]),
                        (I("Brain problem (fictional words)", "G40.822"), ["epilepsy-drug-levels"]), (I("Brain problem (fictional words)", "G40.C0"), ["epilepsy-drug-levels"]),
                        # (#1831 re-review) G40.901 also takes a febrile seizure or any status epilepticus; G40.4 a grand mal
                        # seizure NOS; G40.5 seizures from alcohol or drugs, epilepsy or not; K51.5 a left-sided colitis of
                        # any cause; I70.2 Mönckeberg's medial sclerosis. Their children kept only where all they cover is the
                        # preset's: G40.909, G40.91, G40.42 (CDKL5), I70.21-I70.26 (claudication, rest pain, ulcers, gangrene)
                        (I("Febrile seizure with status epilepticus", "G40.901"), []), (I("Status epilepticus", "G40.901"), []),
                        (I("Epilepsy, unspecified, not intractable, with status epilepticus", "G40.901"), ["epilepsy-drug-levels"]),
                        (I("Grand mal seizure", "G40.409"), []), (I("Seizure related to sleep deprivation", "G40.509"), []),
                        (I("Acute left-sided colitis", "K51.50"), []), (I("Mönckeberg's sclerosis", "I70.209"), []),
                        (I("Brain problem (fictional words)", "G40.919"), ["epilepsy-drug-levels"]), (I("Brain problem (fictional words)", "G40.42"), ["epilepsy-drug-levels"]),
                        (I("Leg artery problem (fictional words)", "I70.262"), ["peripheral-artery-disease"]),
                        (I("Leg artery problem (fictional words)", "I70.25"), ["peripheral-artery-disease"])):
            self.assertEqual(self.ids(p), want, f"{p}: a code is listed only where every condition it covers (its inclusion terms, the index) is the preset's")
        self.assertEqual(self.ids(I("Thrombocytopenic disorder", "302215000", "SNOMED CT")), [])
        self.assertEqual(self.ids(I("Acute lymphoblastic leukemia", "C91.01")), [], "in remission by its code")
        self.assertEqual(self.ids(I("Acute lymphoblastic leukemia", "C91.00")), ["cancer-treatment"])
        self.assertEqual(self.ids(I("Alcohol dependence (fictional words)", "F10.21")), [])
        self.assertEqual(self.ids(I("Hypertensive disorder (fictional words)", "38341003", "SNOMED CT")), ["hypertension"])
        self.assertEqual(self.ids(I("Smoldering multiple myeloma", "109989006", "http://snomed.info/sct")), ["mgus"],
                         "except rules out the code's condition; the words decide")
        self.assertEqual(self.ids(I("Kidney transplant status", "Z94.0")), ["kidney-transplant"])
        self.assertEqual(self.ids(I("Personal history of malignant neoplasm of prostate", "Z85.46")), ["prostate-cancer"])
        self.assertEqual(self.ids(I("Type II diabetes", "250.00", "ICD-9-CM")), ["type-2-diabetes"], "ICD-9 isn't read: its words")

    def test_every_code_that_says_in_remission(self):
        """The ICD-10-CM codes whose title says in remission (FY2026 and FY2027): the lymphomas' fifth character A (C84.7's
        B: its A is a site), C86 and C88 as C90-C95 (fifth character 1), type 2 diabetes' E11.A, the eating disorders';
        never a code that only starts like one (F17.210 is cigarettes, uncomplicated)."""
        I = lambda n, c: {"name": n, "type": "Diagnosis", "code": c, "system": "ICD-10-CM"}   # noqa: E731, E741
        for p in (I("Hodgkin lymphoma", "C81.9A"), I("Small cell B-cell lymphoma", "C83.0A"), I("Waldenstrom macroglobulinemia", "C88.01"),
                  I("Type 2 diabetes mellitus", "E11.A"), I("Anorexia nervosa", "F50.014"), I("Chronic lymphocytic leukemia", "C91.11")):
            self.assertEqual(self.ids(p), [], p)
        self.assertEqual(self.ids(I("Anaplastic large cell lymphoma, ALK-negative, breast", "C84.7A")), ["cancer-treatment"], "a site, not remission")
        self.assertEqual(self.ids(I("Type 2 diabetes mellitus", "E11.9"), I("Chronic lymphocytic leukemia", "C91.10")),
                         ["type-2-diabetes", "chronic-lymphocytic-leukemia"])
        self.assertIsNone(presets._ICD_REMISSION.match("F17210"), "nicotine dependence, cigarettes, uncomplicated")
        self.assertTrue(presets._ICD_REMISSION.match("F17211") and presets._ICD_REMISSION.match("F1021"))

    def test_odd_values_never_raise(self):
        self.assertEqual(presets.suggestions(DOC, [None, "Gout", {"name": 5}, {"name": "Gout", "code": ["x"], "system": {"a": 1}},
                                                   {"name": "Gout", "code": True, "status": None}, {"name": "Gout", "code": 90560007, "system": "SNOMED CT"}]),
                         [{"id": "gout", "problem": "Gout"}])

    def test_a_name_over_500_characters_is_never_offered(self):
        """A problem list's names are short: one longer than 500 characters (an imported file's free text, say) is never
        offered, code or not, rather than read in part, where its status words could be missed; and it costs nothing."""
        self.assertEqual(self.ids("x" * 495 + " Gout"), ["gout"], "500 characters")
        for n in ("x" * 496 + " Gout", "Gout " + "x" * 496, "Acute lymphoblastic leukemia " + "x" * 480 + " in remission", "not cancer " * 20000,
                  {"name": "Type 2 diabetes mellitus " + "x" * 480 + " in remission", "code": "E11.9", "system": "ICD-10-CM"}):
            self.assertEqual(self.ids(n), [], n if len(str(n)) < 600 else str(n)[:60])


class Offer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbm.init()
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["lee"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "upload", fmt="fhir")
        db.close()
        cls.c = {}
        for n in PW:
            c = TestClient(main.app, base_url="http://testserver")
            assert c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
            cls.c[n] = c

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def offer(self, who="lee"):
        r = self.c[who].get(f"/api/profiles/{self.pid}/condition-presets")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_1_who_may_ask(self):
        self.assertEqual(self.c["kim"].get(f"/api/profiles/{self.pid}/condition-presets").status_code, 403, "a viewer changes no settings")
        self.offer("robin")
        self.assertEqual(self.c["lee"].get("/api/profiles/999/condition-presets").status_code, 404)

    def test_2_labs_matched_to_this_profiles_series(self):
        o = self.offer()
        self.assertFalse(o["child"])
        self.assertEqual([s["id"] for s in o["systems"]], [s["id"] for s in DOC["systems"]])
        t2 = next(c for c in o["conditions"] if c["id"] == "type-2-diabetes")
        got = {x["name"]: x["series"] for x in t2["labs"]}
        self.assertEqual(got["Hemoglobin A1c"], "GLYCOHEMOGLOBIN (A1C), HPLC", "by its LOINC code, under the lab's own name")
        self.assertEqual(got["Urine Albumin/Creatinine Ratio"], "UACR", "by a spelling the file gives")
        self.assertEqual(got["Creatinine"], "Creatinine", "by lab-aliases.json's name")
        self.assertEqual(got["Potassium, Blood"], "Potassium, Blood", "two series fit: the one with more results")
        self.assertIsNone(got["Glucose, Blood"], "a watch's series is never a lab tile: no results here")
        self.assertIsNone(got["CKD-EPI eGFR"])
        # (#1332) a lab with no results here goes by Sanguity's name for it, as one with results does by the records'
        # labNames: "eGFR (CKD-EPI)" beside "Potassium" (presets.js presetNick), never one of the profile's series'
        self.assertEqual(o["labNames"].get("CKD-EPI eGFR"), "eGFR (CKD-EPI)")
        self.assertEqual(o["labNames"].get("Glucose, Blood"), "Glucose")
        named = {x["name"] for c in o["conditions"] for x in c["labs"] if x["series"] is None}
        self.assertLessEqual(set(o["labNames"]), named | {n for c in o["conditions"] for n in c["adultOnly"]}, "only those with no results")
        self.assertNotIn("Potassium, Blood", o["labNames"], "one with results: the records' labNames")
        self.assertTrue(all(isinstance(v, str) and v.isascii() for v in o["labNames"].values()))
        self.assertEqual([x["name"] for x in t2["labs"]][:3], ["Hemoglobin A1c", "Glucose, Blood", "Urine Albumin/Creatinine Ratio"], "in the file's order")
        self.assertEqual(t2["adultOnly"], [])
        self.assertEqual([(h["id"], h["tile"], h["section"]) for h in t2["home"]],
                         [("glucose", "glucose", "glucose"), ("bp", "bp", "home_bp"), ("weight", None, "bmi")])
        self.assertTrue(t2["sources"][0]["url"].startswith("https://"))

    def test_3_suggested_from_problems_only(self):
        o = self.offer()
        self.assertEqual(o["suggest"], [{"id": "type-2-diabetes", "problem": "Type 2 diabetes mellitus without complications"},
                                        {"id": "pulmonary-hypertension", "problem": "Pulmonary hypertension"}],
                         "not from the allergy (CKD) or the resolved anemia; pulmonary hypertension its own preset (#187), not high blood pressure's")
        s = presets.suggestions(DOC, [{"name": "Essential hypertension (HTN)", "status": "active"},
                                      {"name": "Hodgkin lymphoma, in remission", "type": "Diagnosis"},
                                      {"name": "Lymphomatoid papulosis", "type": "Diagnosis"}])
        self.assertEqual([x["id"] for x in s], ["hypertension"],   # owner OK 2026-12-18
                         "whole words only: lymphomatoid isn't lymphoma; and a lymphoma in remission isn't during treatment (#1831)")

    def test_4_a_childs_profile_leaves_adult_measures_out(self):
        r = self.c["robin"].put(f"/api/profiles/{self.pid}/person", json={"birthDate": (TODAY.replace(year=TODAY.year - 9) - datetime.timedelta(days=3)).isoformat()}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        try:
            o = self.offer()
            self.assertTrue(o["child"])
            ckd = next(c for c in o["conditions"] if c["id"] == "chronic-kidney-disease")
            self.assertEqual(ckd["adultOnly"], ["CKD-EPI eGFR"])
            self.assertEqual(o["labNames"].get("CKD-EPI eGFR"), "eGFR (CKD-EPI)", "named as Sanguity names it there too (#1332)")
            self.assertNotIn("CKD-EPI eGFR", [x["name"] for x in ckd["labs"]])
        finally:
            self.c["robin"].put(f"/api/profiles/{self.pid}/person", json={"birthDate": "1980-04-30"}, headers=H)
        self.assertFalse(self.offer()["child"])

    def test_5_measures_ticked_at_first_in_the_visit_summary(self):
        url = f"/api/profiles/{self.pid}/summary"
        off = lambda: {s["id"]: s.get("off", False) for s in self.c["kim"].get(url).json()["sections"]}
        self.assertEqual(self.c["kim"].put(f"/api/profiles/{self.pid}/settings/summary.ticked", json={"value": ["bmi"]}, headers=H).status_code,
                         403, "a viewer can't")
        r = self.c["lee"].put(f"/api/profiles/{self.pid}/settings/summary.ticked", json={"value": ["bmi", "home_bp", "glucose"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["summary"]["ticked"], ["home_bp", "glucose", "bmi"], "in the summary's order")
        self.assertEqual(self.c["lee"].put(f"/api/profiles/{self.pid}/settings/summary.ticked", json={"value": ["steps"]}, headers=H).status_code, 400)
        self.assertNotIn("home_bp", off(), "only offered when the profile has some, ticked or not")
        was = measures.offered
        measures.offered = lambda c: list(measures.IDS)   # as if the phone had sent every measure
        try:
            got = off()
        finally:
            measures.offered = was
        self.assertEqual({k for k in measures.IDS if not got[k]}, {"home_bp", "glucose", "bmi"}, "the three ticked at first, the rest not")
        self.assertTrue(all(v is False for k, v in got.items() if k not in measures.IDS), "the record sections as before")
        r = self.c["lee"].post(f"/api/profiles/{self.pid}/settings/reset", json={"section": "summary"}, headers=H)
        self.assertEqual(r.json()["reset"], ["summary.ticked"])


@NEEDS_NODE
class PageWords(unittest.TestCase):   # (#1831) www/js/presets.js's words for the problem list, in node
    def test_the_line_and_where_each_came_from(self):
        self.assertEqual(page_js("[presetOfferLine(1), presetOfferLine(4), presetWhy('Anemia, unspecified')]", ["presets.js"]),
                         ["1 condition from the problem list in these records is ticked to start with.",
                          "4 conditions from the problem list in these records are ticked to start with.",
                          "Listed as “Anemia, unspecified”"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
