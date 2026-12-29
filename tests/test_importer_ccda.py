#!/usr/bin/env python3
"""C-CDA importer tests, on the fictional documents in tests/fixtures/ccda/ (two portal styles, plus non-C-CDA XML,
a truncated file and hostile entity files).

  python3 -m pytest tests/test_importer_ccda.py
"""
import html, json, os, shutil, sys, tempfile, time, unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "ccda")
sys.path.insert(0, ROOT)

from server import problems   # noqa: E402
from server.importers import ccda   # noqa: E402


def files(*names, folder=""):
    return {folder + n: os.path.join(FIX, n) for n in names}


class Detect(unittest.TestCase):
    def test_ccda_documents(self):
        self.assertGreaterEqual(ccda.detect(files("maple-grove-ccd.xml")), 0.9)
        self.assertGreaterEqual(ccda.detect(files("riverbend-visit.xml")), 0.9)   # prefixed namespace

    def test_one_ccda_among_other_files(self):
        self.assertGreaterEqual(ccda.detect(files("not-ccda.xml", "notes.xml", "maple-grove-ccd.xml", folder="export/")), 0.9)

    def test_not_ccda(self):
        self.assertEqual(ccda.detect(files("not-ccda.xml")), 0.0)    # FHIR XML
        self.assertEqual(ccda.detect(files("notes.xml")), 0.0)       # mentions the HL7 namespace, isn't a document
        self.assertEqual(ccda.detect({}), 0.0)

    def test_reads_only_the_start(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        p = os.path.join(tmp, "big.xml")
        with open(p, "wb") as f:      # the root element only after the sniffing window: not detected
            f.write(b"<?xml version='1.0'?>\n<!--" + b" " * (ccda.HEAD_BYTES + 10) + b"-->\n<ClinicalDocument xmlns='urn:hl7-org:v3'/>")
        self.assertEqual(ccda.detect({"big.xml": p}), 0.0)

    def test_plain_cda_scores_lower(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        p = os.path.join(tmp, "c32.xml")
        with open(p, "w", encoding="utf-8") as f:
            f.write("<ClinicalDocument xmlns='urn:hl7-org:v3'><templateId root='2.16.840.1.113883.3.88.11.32.1'/></ClinicalDocument>")
        self.assertTrue(0 < ccda.detect({"c32.xml": p}) < 0.9)


class Unreadable(unittest.TestCase):
    def test_an_unknown_text_encoding_is_said(self):
        raw = b"<?xml version='1.0' encoding='fictional-8'?><ClinicalDocument xmlns='urn:hl7-org:v3'/>"
        with self.assertRaises(ValueError) as e:
            ccda.load_bytes("visit.xml", raw)
        self.assertEqual(str(e.exception), "visit.xml can't be read: it says it's written in a text encoding Sanguity doesn't know.")
        self.assertEqual(ccda.header_org(raw), "")


class Parse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = ccda.parse(files("maple-grove-ccd.xml", "riverbend-visit.xml", "not-ccda.xml"))
        cls.d = cls.r["data"]
        cls.ev = {e["id"]: e for e in cls.d["events"]}
        cls.labs = {s["name"]: s for s in cls.d["labs"]}

    def kind(self, k):
        return [e for e in self.d["events"] if e["k"] == k]

    def test_contract(self):
        self.assertEqual(ccda.NAME, "ccda")
        self.assertTrue(ccda.LABEL)
        self.assertEqual(set(self.r), {"data", "warnings"})
        self.assertTrue(all(isinstance(w, str) for w in self.r["warnings"]))
        json.dumps(self.r)   # JSON-ready

    def test_event_shape(self):
        ids = [e["id"] for e in self.d["events"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual([e["t"] for e in self.d["events"]], sorted(e["t"] for e in self.d["events"]))
        for e in self.d["events"]:
            self.assertLessEqual({"id", "t", "k", "title", "sub"}, set(e))
            self.assertLessEqual(set(e), {"id", "t", "k", "title", "sub", "end", "abn", "hidden", "src", "key", "ver"})
            if "ver" in e:   # (#968) a record named by its own id says whose it is: its document's custodian
                self.assertTrue(e["key"].startswith("ccda:") and ":h:" not in e["key"] and set(e["ver"]) == {"source"}, e)
            self.assertRegex(e["t"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
        self.assertLessEqual(set(self.d["details"]), set(ids))

    def test_lab_days(self):
        days = self.kind("lab")
        self.assertEqual(len(days), 3)
        march = next(e for e in days if e["t"].startswith("2026-03-02"))
        det = self.d["details"][march["id"]]
        self.assertEqual(det["type"], "labday")
        self.assertEqual(len(det["ids"]), 2)
        self.assertEqual(march["abn"], 3)     # low hemoglobin, high platelets, high glucose
        self.assertIn("Maple Grove Clinic", march["title"])
        for i in det["ids"]:
            self.assertEqual(self.ev[i]["k"], "labitem")
            self.assertEqual(self.ev[i]["hidden"], 1)
            self.assertEqual(self.d["details"][i]["type"], "result")
        every = {i for e in days for i in self.d["details"][e["id"]]["ids"]}
        self.assertEqual(every, {e["id"] for e in self.kind("labitem")})

    def test_result_rows(self):
        cbc = next(self.d["details"][e["id"]] for e in self.kind("labitem") if e["t"].startswith("2026-03-02") and "CBC" in e["title"])
        rows = {r[0]: r for r in cbc["rows"]}
        self.assertEqual(rows["Hemoglobin"], ["Hemoglobin", "11.2", "g/dL", "13.5 - 17.5 g/dL", "L"])   # name from the narrative
        self.assertEqual(rows["WBC"], ["WBC", "7.1", "10*3/uL", "4.0 - 11.0", ""])
        self.assertEqual(rows["Platelets"][4], "H")     # no interpretation code: flagged against the range
        self.assertTrue(all(len(r) == 5 for r in cbc["rows"]))

    def test_series_with_ranges_flags_and_loinc(self):
        hgb = self.labs["Hemoglobin"]
        self.assertEqual((hgb["unit"], hgb["loinc"], hgb["n"]), ("g/dL", "718-7", 2))
        self.assertEqual(hgb["panel"], "CBC panel - Blood by Automated count")
        self.assertEqual(hgb["pts"][0], ["2026-03-02T08:10:00-05:00", 11.2, 13.5, 17.5, "L", "11.2", "Maple Grove Clinic"])
        self.assertEqual(hgb["pts"][1][4], "")
        self.assertEqual(self.labs["Glucose, Blood"]["pts"][0][2:5], [70, 99, "H"])
        for s in self.d["labs"]:
            self.assertLessEqual({"name", "unit", "panel", "n", "txt", "pts"}, set(s))
            self.assertEqual(s["n"], len(s["pts"]))
            for p in s["pts"]:
                self.assertEqual(len(p), 7)
                self.assertIsInstance(p[1], (int, float))
                self.assertIn(p[4], ("", "H", "L", "LL", "A"))   # (owner OK 2026-12-24)

    def test_second_portal_style(self):
        na = self.labs["Sodium, Blood"]                # "SODIUM" as reported, under lab-aliases.json's name
        self.assertEqual(na["loinc"], "2951-2")
        self.assertEqual(na["unit"], "mmol/L")         # only in the range text
        self.assertEqual(na["pts"][0][1:6], [128, 135.0, 145.0, "LL", "128"])   # interpretation LL (owner OK 2026-12-24)
        self.assertEqual(self.labs["TROPONIN I"]["pts"][0][5], "<0.01")     # as reported kept
        self.assertEqual(self.labs["Color of Urine"]["txt"], [["2026-03-02T08:10:00-05:00", "Yellow"]])
        chem = next(e for e in self.kind("labitem") if e["title"] == "BASIC CHEMISTRY")   # panel name from the narrative
        self.assertIn("Riverbend Health", chem["sub"])

    def test_vitals(self):
        self.assertEqual(self.labs["Height"]["pts"][0][1], 68.9)        # 175 cm
        self.assertEqual(self.labs["Temperature"]["pts"][0][1], 98.6)   # 37 Cel
        self.assertEqual(self.labs["Blood pressure, systolic"]["pts"][0][1], 128)
        self.assertEqual(self.labs["Blood pressure, diastolic"]["unit"], "mmHg")
        self.assertEqual(self.labs["Heart rate (clinic)"]["panel"], "Vitals")
        self.assertEqual(self.labs["SpO2 (clinic)"]["pts"][0][1], 96)
        self.assertNotIn("Body weight", self.labs)
        self.assertEqual(self.d["clinicWeights"], [["2026-03-02T09:18:00-05:00", 176.4, "Maple Grove Clinic"],
                                                   ["2026-08-14T22:15:00", 176.0, "Riverbend Health"]])

    def test_medications(self):
        meds = {e["title"]: e for e in self.kind("med")}
        self.assertEqual(set(meds), {"Lisinopril 10 MG Oral Tablet", "Amoxicillin 500 MG Oral Capsule", "Ondansetron 4 mg/2 mL injection"})
        lis = meds["Lisinopril 10 MG Oral Tablet"]
        self.assertEqual(lis["t"], "2025-01-15T12:00:00")
        self.assertEqual(lis["sub"], "Take 1 tablet by mouth once daily · Active")
        self.assertEqual(self.d["details"][lis["id"]], {"type": "med", "instructions": "Take 1 tablet by mouth once daily",
                                                         "status": "Active", "src": "Maple Grove Clinic", "rxnorm": "314076"})
        amox = self.d["details"][meds["Amoxicillin 500 MG Oral Capsule"]["id"]]
        self.assertEqual((amox["status"], amox["end"]), ("Completed", "2026-04-20T12:00:00"))
        ond = self.d["details"][meds["Ondansetron 4 mg/2 mL injection"]["id"]]
        self.assertEqual(ond["instructions"], "4 mg IV once for nausea")   # from the instructions act
        # (#1432) the medication left out is named, with what to do: it was "skipped 1 medication with no start date"
        self.assertIn("maple-grove-ccd.xml: left out Acetaminophen 500 MG Oral Tablet: it has no start date. Add it under Medications, with the date it was started, to keep it.", self.r["warnings"])

    def test_problems(self):
        probs = {p["name"]: p for p in self.d["problems"]}
        htn = dict(probs["Essential hypertension"])
        self.assertEqual(htn.pop("key"), "ccda:2.16.840.1.113883.19.5.99999.40^PRB-4001")
        self.assertEqual(htn.pop("ver"), {"source": "Maple Grove Clinic"})   # (#968) its custodian
        self.assertEqual(htn, {"name": "Essential hypertension", "type": "Problem", "date": "2025-01-15", "status": "Active",
                               "src": "Maple Grove Clinic", "code": "38341003", "system": "SNOMED CT"})
        ida = probs["Iron deficiency anemia, unspecified"]
        self.assertEqual((ida["status"], ida["system"], ida["code"], ida["type"]), ("Resolved", "ICD-10-CM", "D50.9", "Diagnosis"))
        hypo = probs["Low sodium (hyponatremia)"]      # name from originalText; type "diagnosis" capitalised
        self.assertEqual((hypo["type"], hypo["status"], hypo["src"]), ("Diagnosis", "Active", "Riverbend Health"))
        self.assertNotIn("Problem", probs)             # "no known problems" (negationInd) is not a problem
        self.assertEqual(probs["Allergy: Penicillin G (Hives)"]["type"], "Allergy")

    def test_visits_and_stays(self):
        visits = {e["title"]: e for e in self.kind("visit")}
        self.assertEqual(set(visits), {"Outpatient visit", "Hospital admission", "Emergency visit"})
        ov = visits["Outpatient visit"]
        self.assertEqual(ov["sub"], "Dr. Casey Fairweather · Maple Grove Family Practice · Maple Grove Clinic")
        self.assertEqual(self.d["details"][ov["id"]]["dx"], "Essential hypertension")
        er = visits["Emergency visit"]                  # from the header's encompassingEncounter
        self.assertEqual((er["t"], er["end"]), ("2026-08-14T22:10:00", "2026-08-15T01:40:00"))
        self.assertEqual(self.d["details"][er["id"]]["who"], "Morgan Quill MD")
        stays = self.kind("stay")
        self.assertEqual(len(stays), 1)
        self.assertIn("3 nights", stays[0]["sub"])
        self.assertEqual(self.d["details"][stays[0]["id"]]["type"], "stay")

    def test_one_problem_two_statuses_in_one_upload_are_both_kept(self):   # #1373: which file came first chose the status
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            one = f.read()
        at = one.rindex('displayName="Essential hypertension"/>')   # (the Problems section's)
        i = one.rindex('<statusCode code="active"/>', 0, at)
        other = (one[:i] + '<statusCode code="completed"/>' + one[i + len('<statusCode code="active"/>'):]).replace("Maple Grove Clinic", "Lakeside Clinic")
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        for order in ((one, other), (other, one)):
            at = {}
            for name, text in zip(("a.xml", "b.xml"), order):
                at[name] = os.path.join(tmp, name)
                with open(at[name], "w", encoding="utf-8") as f:
                    f.write(text)
            data = ccda.parse(at)["data"]
            rows = [p for p in data["problems"] if p["name"] == "Essential hypertension"]
            self.assertEqual({(p["status"], p["src"]) for p in rows}, {("Active", "Maple Grove Clinic"), ("Resolved", "Lakeside Clinic")})
            self.assertEqual(len({p["key"] for p in data["problems"]}), len(data["problems"]))
            said, = [c for c in problems.conditions(data) if c["name"] == "Essential hypertension"]
            self.assertEqual((said["status"], said["active"]), ("Active (Maple Grove Clinic), Resolved (Lakeside Clinic)", True))

    def test_same_document_twice_is_not_doubled(self):
        r = ccda.parse({"a.xml": os.path.join(FIX, "maple-grove-ccd.xml"), "b/a.xml": os.path.join(FIX, "maple-grove-ccd.xml")})
        self.assertEqual(len(r["data"]["events"]), len(ccda.parse(files("maple-grove-ccd.xml"))["data"]["events"]))
        self.assertEqual({s["name"]: s["n"] for s in r["data"]["labs"]}["Hemoglobin"], 2)


class UnlistedCodes(unittest.TestCase):
    """#1954, as the FHIR importer's test says (tests/test_importer_fhir.py UNLISTED): a lab whose LOINC code
    lab-aliases.json doesn't list is never named or charted as the list's lab of its name, so a urine creatinine named
    "Creatinine" isn't in the blood creatinine's series. The results go in the fixture's basic metabolic panel, beside
    its glucose (104 mg/dL, 2345-7)."""

    def parse(self, results):
        """The fixture with its urine color replaced by results: (name, LOINC code, value, unit)."""
        obs = []
        for i, (name, code, value, unit) in enumerate(results):
            c = f'code="{code}" codeSystem="2.16.840.1.113883.6.1" ' if code else ""
            v = f'<value xsi:type="ST">{value}</value>' if isinstance(value, str) else f'<value xsi:type="PQ" value="{value}" unit="{unit}"/>'
            obs.append(f'<code {c}displayName="{name}"/><effectiveTime value="2026030{1 + i % 3}080000-0500"/>{v}')
        return {x["name"]: (sorted(p[1] for p in x["pts"]), [t[1] for t in x["txt"]], x.get("loinc")) for x in self.read(obs)}

    def test_a_number_kept_as_text_is_said(self):
        """"1,250" may be 1250 or 1.25 in a document: kept as text, and the import's notes say so. Words that are the result
        ("Negative") aren't said, nor is a number read."""
        value = lambda v: f'<code displayName="Vitamin B12"/><effectiveTime value="20260301080000-0500"/><value xsi:type="ST">{v}</value>'   # noqa: E731
        for given, want in ((("1,250", "&lt;1,000", "Negative", "4,5"), "2 values couldn't be read as a number, so they were kept as text, not "
                             "charted: Vitamin B12 ('1,250'), Vitamin B12 ('<1,000')."),
                            (("1,250",), "1 value couldn't be read as a number, so it was kept as text, not charted: Vitamin B12 ('1,250').")):
            self.read([value(v) for v in given])
            self.assertEqual([w for w in self.warnings if "number" in w], ["x.xml: " + want])

    def read(self, obs):
        """The fixture's lab series, with its urine color replaced by observations (each one's code, time and value)."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        old = ('<code code="5778-6" codeSystem="2.16.840.1.113883.6.1" displayName="Color of Urine"/>\n'
               '                  <statusCode code="completed"/>\n                  <value xsi:type="ST">Yellow</value>')
        self.assertIn(old, s)
        p = os.path.join(tmp, "x.xml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(s.replace(old, '</observation></component><component><observation classCode="OBS" moodCode="EVN">'.join(obs)))
        out = ccda.parse({"x.xml": p})
        from server import importers
        self.assertEqual(importers.check(out), [])
        self.warnings = out["warnings"]
        return out["data"]["labs"]

    def test_a_urine_test_is_never_the_blood_test_of_its_name(self):
        from tests.test_importer_fhir import UNLISTED, UNLISTED_SERIES
        got = self.parse(UNLISTED)
        want = {**UNLISTED_SERIES, "Glucose, Blood": ([92, 95, 104], [], "2345-7")}
        self.assertEqual({n: got.get(n) for n in want}, want)

    def test_spellings_of_a_listed_lab_under_one_code_are_one_series(self):
        from tests.test_importer_fhir import SPELLINGS, SPELLINGS_SERIES
        got = self.parse(SPELLINGS)
        self.assertEqual({n: got[n] for n in got if "(LOINC " in n}, SPELLINGS_SERIES)

    def test_a_loinc_code_in_a_translation_tells_a_name_apart_too(self):
        """A result coded the lab's own way, its LOINC code in a <translation>: a name the list knows, whose lab that
        code isn't, is told apart by it as by a LOINC code of its own. Any other is read as before, by its name, with
        its key from its own code (a key that changed would add the results of a document read again a second time,
        and a match remembered for a name is found by the code it was imported with)."""
        def local(name, own, loinc, v, i):
            tr = f'<translation code="{loinc}" codeSystem="2.16.840.1.113883.6.1" displayName="x"/>' if loinc else ""
            return (f'<code code="{own}" codeSystem="1.2.3.4.5" displayName="{name}">{tr}</code>'
                    f'<effectiveTime value="2026030{i}080000-0500"/><value xsi:type="PQ" value="{v}" unit="mg/dL"/>')
        obs = [("Creatinine", "UCREAT", "2161-8", 120), ("Creatinine", "BCREAT", "2160-0", 0.9), ("Urine Creat", "UCR", "2160-0", 1.1),
               ("Glucose", "UGLU", "2350-7", 100), ("Zorblatt 1954", "ZB", "2161-8", 7)]
        got = lambda labs: {x["name"]: ([p[1] for p in x["pts"]], x.get("loinc"), x.get("key")) for x in labs if "1.2.3.4.5" in x.get("key", "")  # noqa: E731
                            or "(LOINC" in x["name"]}
        coded = got(self.read([local(*o, i % 3 + 1) for i, o in enumerate(obs)]))
        self.assertEqual(coded, {
            "Creatinine (LOINC 2161-8)": ([120], "2161-8", "loinc:2161-8"), "Glucose (LOINC 2350-7)": ([100], "2350-7", "loinc:2350-7"),
            "Creatinine": ([0.9], None, "ccda:1.2.3.4.5|BCREAT"), "Urine Creat": ([1.1], None, "ccda:1.2.3.4.5|UCR"),
            "Zorblatt 1954": ([7], None, "ccda:1.2.3.4.5|ZB")})
        # those read as before are as in the document without its translations (where both creatinines were one)
        plain = got(self.read([local(n, own, None, v, i % 3 + 1) for i, (n, own, _, v) in enumerate(obs)]))
        self.assertEqual(plain["Creatinine"], ([120, 0.9], None, "ccda:1.2.3.4.5|UCREAT"))
        self.assertEqual({n: plain[n] for n in ("Urine Creat", "Zorblatt 1954")}, {n: coded[n] for n in ("Urine Creat", "Zorblatt 1954")})
        # of several translations, a code the list knows first: here Hemoglobin's own, so it's read by its name
        code = lambda *tr: ET.fromstring('<code xmlns="urn:hl7-org:v3" code="H" codeSystem="1.2.3.4.5">' + "".join(  # noqa: E731
            f'<translation code="{c}" codeSystem="2.16.840.1.113883.6.1"/>' for c in tr) + "</code>")
        self.assertEqual([ccda._told_apart("Hemoglobin", code(*tr)) for tr in (("20509-6", "718-7"), ("718-7", "20509-6"), ("20509-6",), ())],
                         [None, None, "20509-6", None])


class Withdrawn(unittest.TestCase):
    """Results a document marks aborted, cancelled or nullified, one or its whole organizer, aren't imported; said once."""

    def parse(self, old, new):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn(old, s)
        p = os.path.join(tmp, "x.xml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(s.replace(old, new, 1))
        return ccda.parse({"x.xml": p})

    def test_one_result(self):
        color = '<code code="5778-6" codeSystem="2.16.840.1.113883.6.1" displayName="Color of Urine"/>\n                  <statusCode code="%s"/>'
        for status in ("aborted", "cancelled", "nullified"):
            out = self.parse(color % "completed", color % status)
            self.assertNotIn("Yellow", str(out["data"]))
            self.assertEqual([w for w in out["warnings"] if "entered in error" in w],
                             ["Left out 1 result marked as cancelled, withdrawn or entered in error by the source."])
        self.assertIn("Yellow", str(self.parse(color % "completed", color % "completed")["data"]))

    def test_a_cancelled_result_and_a_withdrawn_medicine_in_one_document(self):
        """Both left out, the rest read; the note counts the result."""
        color = '<code code="5778-6" codeSystem="2.16.840.1.113883.6.1" displayName="Color of Urine"/>\n                  <statusCode code="%s"/>'
        med = '<substanceAdministration classCode="SBADM" moodCode="INT"'
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        self.assertTrue(color % "completed" in s and med + ">" in s)
        s = s.replace(color % "completed", color % "cancelled", 1).replace(med + ">", med + ' negationInd="true">', 1)
        p = os.path.join(tempfile.mkdtemp(), "x.xml")
        self.addCleanup(shutil.rmtree, os.path.dirname(p))
        with open(p, "w", encoding="utf-8") as f:
            f.write(s)
        out = ccda.parse({"x.xml": p})
        said = str(out["data"])
        self.assertEqual([x in said for x in ("Yellow", "Lisinopril 10 MG", "Amoxicillin 500 MG", "Hemoglobin")], [False, False, True, True])
        self.assertEqual([w for w in out["warnings"] if "entered in error" in w],
                         ["Left out 1 result marked as cancelled, withdrawn or entered in error by the source."])


class Keys(unittest.TestCase):
    """Stable source keys: the same file gives the same keys, and no two records share one."""
    BOTH = ("maple-grove-ccd.xml", "riverbend-visit.xml")

    @staticmethod
    def keys(r):
        d = r["data"]
        return ([(e["k"], e["title"], e["t"], e.get("key")) for e in d["events"]], [(p["name"], p.get("key")) for p in d["problems"]],
                [(s["name"], s.get("key")) for s in d["labs"]])

    def test_stable_across_parses_and_input_order(self):
        a = ccda.parse(files(*self.BOTH))
        b = ccda.parse(files(*self.BOTH))
        self.assertEqual(self.keys(a), self.keys(b))
        tmp = tempfile.mkdtemp()     # same documents under other names and in the other order: same keys per record
        self.addCleanup(shutil.rmtree, tmp)
        swapped = {}
        for i, n in enumerate(reversed(self.BOTH)):
            shutil.copy(os.path.join(FIX, n), os.path.join(tmp, f"{i}.xml"))
            swapped[f"{i}.xml"] = os.path.join(tmp, f"{i}.xml")
        c = ccda.parse(swapped)
        by = lambda r: {(e["k"], e["t"], e["title"]): e["key"] for e in r["data"]["events"]}
        self.assertEqual(by(a), by(c))

    def test_every_record_keyed_and_unique(self):
        d = ccda.parse(files(*self.BOTH))["data"]
        keys = [e["key"] for e in d["events"]] + [p["key"] for p in d["problems"]]
        self.assertTrue(all(isinstance(k, str) and k.startswith("ccda:") for k in keys))
        self.assertEqual(len(keys), len(set(keys)))
        series = [s["key"] for s in d["labs"] if "key" in s]
        self.assertEqual(len(series), len(set(series)))
        for s in d["labs"]:
            for p in s["pts"]:
                self.assertEqual(len(p), 7)       # points stay positional, no key

    def test_key_forms(self):
        d = ccda.parse(files("maple-grove-ccd.xml"))["data"]
        ev = {(e["k"], e["title"], e["t"][:10]): e["key"] for e in d["events"]}
        self.assertEqual(ev[("visit", "Outpatient visit", "2026-03-02")], "ccda:2.16.840.1.113883.19.5.99999.10^ENC-1001")
        self.assertEqual(ev[("labitem", "CBC panel - Blood by Automated count", "2026-03-02")], "ccda:2.16.840.1.113883.19.5.99999.20^LAB-2001")
        self.assertEqual(ev[("med", "Lisinopril 10 MG Oral Tablet", "2025-01-15")], "ccda:2.16.840.1.113883.19.5.99999.30^MED-3001")
        self.assertRegex(ev[("med", "Amoxicillin 500 MG Oral Capsule", "2026-04-10")], r"^ccda:h:[0-9a-f]{16}$")   # no id: hashed
        self.assertRegex(ev[("visit", "Hospital admission", "2026-04-10")], r"^ccda:h:[0-9a-f]{16}$")
        self.assertEqual(ev[("stay", "Hospital stay · Maple Grove Clinic", "2026-04-10")], ev[("visit", "Hospital admission", "2026-04-10")] + ":stay")
        labs = {s["name"]: s.get("key") for s in d["labs"]}
        self.assertEqual(labs["Hemoglobin"], "loinc:718-7")
        self.assertEqual(labs["Height"], "loinc:8302-2")

    def test_reused_id_and_shared_code(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        # a portal that reuses one id for every medication, and sends hemoglobin under a second name, with a local code
        s = s.replace('<templateId root="2.16.840.1.113883.10.20.22.4.16" extension="2014-06-09"/>',
                      '<templateId root="2.16.840.1.113883.10.20.22.4.16" extension="2014-06-09"/><id root="1.2.3" extension="X"/>')
        s = s.replace('displayName="Hemoglobin"/>', 'displayName="HGB"/>').replace(
            '<code code="5778-6" codeSystem="2.16.840.1.113883.6.1"', '<code code="UCOLOR" codeSystem="1.2.3.4.99"')
        p = os.path.join(tmp, "x.xml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(s)
        d = ccda.parse({"x.xml": p})["data"]
        meds = [e["key"] for e in d["events"] if e["k"] == "med"]
        self.assertEqual(len(meds), len(set(meds)))
        labs = {x["name"]: x.get("key") for x in d["labs"]}
        self.assertNotIn("HGB", labs)                   # the second name is hemoglobin by its code: one series
        self.assertEqual(labs["Hemoglobin"], "loinc:718-7")
        self.assertEqual(labs["Color of Urine"], "ccda:1.2.3.4.99|UCOLOR")

    def test_one_code_in_two_units(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        # the June hemoglobin reported in mmol/L: a series of its own, and both series' keys name their unit
        s = s.replace('<value xsi:type="PQ" value="13.9" unit="g/dL"/>', '<value xsi:type="PQ" value="8.6" unit="mmol/L"/>')
        p = os.path.join(tmp, "x.xml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(s)
        labs = {x["name"]: x.get("key") for x in ccda.parse({"x.xml": p})["data"]["labs"]}
        self.assertEqual(labs["Hemoglobin"], "loinc:718-7|g/dL")
        self.assertEqual(labs["Hemoglobin (mmol/L)"], "loinc:718-7|mmol/L")
        self.assertEqual(labs["Glucose, Blood"], "loinc:2345-7")      # no split, no suffix

    def test_one_sided_range_edges(self):
        """#780: a one-sided range whose limit leaves its edge out (inclusive="false", shown "<11.0") flags a result at
        its edge and keeps the edge with the point; one that includes it (the default) doesn't."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        old = ('<value xsi:type="PQ" value="7.1" unit="10*3/uL"/>\n                  <interpretationCode code="N" codeSystem="2.16.840.1.113883.5.83"/>\n'
               '                  <referenceRange><observationRange>\n                    <value xsi:type="IVL_PQ"><low value="4.0" unit="10*3/uL"/><high value="11.0" unit="10*3/uL"/></value>')
        self.assertIn(old, s)
        got = []
        for incl in (' inclusive="false"', ""):
            p = os.path.join(tmp, "x.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(s.replace(old, '<value xsi:type="PQ" value="11.0" unit="10*3/uL"/>\n                  <referenceRange><observationRange>\n'
                                       f'                    <value xsi:type="IVL_PQ"><high value="11.0" unit="10*3/uL"{incl}/></value>'))
            d = ccda.parse({"x.xml": p})["data"]
            wbc = next(x for x in d["labs"] if x["name"] == "WBC")["pts"][0]
            row = next(r for e in d["details"].values() if isinstance(e, dict) for r in e.get("rows") or [] if r[0] == "WBC")
            got.append([wbc[3], wbc[4]] + wbc[7:] + [row[3]])
        self.assertEqual(got, [[11.0, "H", "<", "<11.0"], [11.0, "", "<=11.0"]])

    def test_a_flag_that_says_no_way_is_kept(self):
        """#817: a report's own flag comes first. An interpretationCode "A" or "AA" (abnormal, no way) is placed by the
        range where it can be, and kept as "A" on the point where it can't (a value inside its range): the row kept it,
        but the point was given none, so Labs, the heatmap, the summary and share links said it in range."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        old = '<value xsi:type="PQ" value="7.1" unit="10*3/uL"/>\n                  <interpretationCode code="N" codeSystem="2.16.840.1.113883.5.83"/>'
        self.assertIn(old, s)
        got = []
        for value, code in (("7.1", "A"), ("7.1", "AA"), ("12.4", "A"), ("3.1", "AA"), ("7.1", "N")):
            p = os.path.join(tmp, "x.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(s.replace(old, old.replace('value="7.1"', f'value="{value}"').replace('code="N"', f'code="{code}"')))
            d = ccda.parse({"x.xml": p})["data"]
            wbc = next(x for x in d["labs"] if x["name"] == "WBC")["pts"][0]
            row = next(r for e in d["details"].values() if isinstance(e, dict) for r in e.get("rows") or [] if r[0] == "WBC")
            got.append([wbc[4], row[4]])
        self.assertEqual(got, [["A", "A"], ["AA", "AA"], ["H", "H"], ["LL", "LL"], ["", ""]])   # (owner OK 2026-12-24)

    def test_positive_and_detected_are_a_text_results_text(self):
        """#842: HL7's interpretation codes POS (positive) and DET (detected) on a result with no value of its own were
        dropped (report_flag doesn't read them), so the result had no text at all. They're kept as its text, "Positive"
        or "Detected", in the row and the series' text results, and set no flag (a positive pregnancy test isn't
        abnormal): only the report's own H, L or A flag does. A result's own text is kept as it is."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        old = '<value xsi:type="PQ" value="7.1" unit="10*3/uL"/>\n                  <interpretationCode code="N" codeSystem="2.16.840.1.113883.5.83"/>'
        self.assertIn(old, s)
        code = lambda c: f'<interpretationCode code="{c}" codeSystem="2.16.840.1.113883.5.83"/>'
        got = []
        for new in (code("POS"), code("DET"), code("POS") + code("A"), '<value xsi:type="ST">Reactive</value>' + code("POS"),
                    '<value xsi:type="PQ" value="7.1" unit="10*3/uL"/>' + code("POS"), code("N"), code("pos")):
            p = os.path.join(tmp, "x.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(s.replace(old, new))
            d = ccda.parse({"x.xml": p})["data"]
            wbc = next((x for x in d["labs"] if x["name"] == "WBC"), {"pts": [], "txt": []})
            row = next(r for e in d["details"].values() if isinstance(e, dict) for r in e.get("rows") or [] if r[0] == "WBC")
            got.append([row[1], row[4], [t for _, t in wbc["txt"]], [p[4] for p in wbc["pts"]]])
        self.assertEqual(got, [["Positive", "", ["Positive"], []], ["Detected", "", ["Detected"], []], ["Positive", "A", ["Positive"], []],
                               ["Reactive", "", ["Reactive"], []], ["7.1", "", [], [""]], ["", "", [], []], ["Positive", "", ["Positive"], []]])

    def test_a_range_given_as_text_alone(self):
        """#827: a referenceRange with no IVL, its text alone, is read through the one range parser (common.range_text),
        its edge kept: only "a - b" was read, so "<11.0" was dropped (no range and no flag on Labs, while the drawer
        showed "<11.0" beside the value). The row keeps the text as given."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        old = ('<value xsi:type="PQ" value="7.1" unit="10*3/uL"/>\n                  <interpretationCode code="N" codeSystem="2.16.840.1.113883.5.83"/>\n'
               '                  <referenceRange><observationRange>\n                    <value xsi:type="IVL_PQ"><low value="4.0" unit="10*3/uL"/><high value="11.0" unit="10*3/uL"/></value>')
        self.assertIn(old, s)
        got = []
        for value, text in (("11.0", "<11.0"), ("11.0", "< 11.0 10*3/uL"), ("11.0", "less than 11.0"), ("11.0", "≤ 11.0"),
                            ("11.2", "<=11.0"), ("4.0", ">4.0"), ("4.0", ">=4.0"), ("3.0", "4.0 - 11.0 10*3/uL"), ("7.1", "See note")):
            p = os.path.join(tmp, "x.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(s.replace(old, f'<value xsi:type="PQ" value="{value}" unit="10*3/uL"/>\n                  <referenceRange><observationRange>'
                                       f'<text>{html.escape(text)}</text>'))
            d = ccda.parse({"x.xml": p})["data"]
            wbc = next(x for x in d["labs"] if x["name"] == "WBC")["pts"][0]
            row = next(r for e in d["details"].values() if isinstance(e, dict) for r in e.get("rows") or [] if r[0] == "WBC")
            got.append([wbc[2], wbc[3], wbc[4], (wbc[7:] or [""])[0], row[3]])
        self.assertEqual(got, [[None, 11, "H", "<", "<11.0"], [None, 11, "H", "<", "< 11.0 10*3/uL"], [None, 11, "H", "<", "less than 11.0"],
                               [None, 11, "", "", "≤ 11.0"], [None, 11, "H", "", "<=11.0"], [4, None, "L", ">", ">4.0"], [4, None, "", "", ">=4.0"],
                               [4, 11, "L", "", "4.0 - 11.0 10*3/uL"], [None, None, "", "", "See note"]])

    def test_a_childs_vitals(self):
        """#196: a child's weight (under 50 lb, once left out) and head circumference (in cm, or in inches) are kept."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            s = f.read()
        s = s.replace('<value xsi:type="PQ" value="80" unit="kg"/>', '<value xsi:type="PQ" value="12.4" unit="kg"/>')
        s = s.replace('<code code="8867-4" codeSystem="2.16.840.1.113883.6.1" displayName="Heart rate"/>\n                <value xsi:type="PQ" value="72" unit="/min"/>',
                      '<code code="9843-4" codeSystem="2.16.840.1.113883.6.1" displayName="Head Occipital-frontal circumference"/>\n'
                      '                <value xsi:type="PQ" value="18.5" unit="[in_i]"/>')
        p = os.path.join(tmp, "x.xml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(s)
        d = ccda.parse({"x.xml": p})["data"]
        self.assertEqual(d["clinicWeights"][0][1], 27.3, "12.4 kg, in lb")
        head = next(x for x in d["labs"] if x["name"] == "Head circumference")
        self.assertEqual((head["unit"], head["pts"][0][1], head["key"]), ("cm", 47.0, "loinc:9843-4"))


class Refuse(unittest.TestCase):
    def test_no_ccda(self):
        with self.assertRaisesRegex(ValueError, "No C-CDA"):
            ccda.parse(files("not-ccda.xml", "notes.xml"))

    def test_malformed(self):
        with self.assertRaisesRegex(ValueError, "not well-formed XML"):
            ccda.parse(files("truncated.xml"))

    def test_an_observations_impossible_date_never_takes_its_organizers(self):
        """(#1360, Gemini on batch 1a) a lab result dated 2026-02-30 inside a panel dated 2026-03-02 is left out with the
        calendar warning, never filed under the panel's day; its panel's other results keep theirs. Same twice."""
        d = tempfile.mkdtemp()
        try:
            src = open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8").read()
            bad = '<effectiveTime value="20260302081000-0500"/>'
            self.assertIn(bad, src)
            p = os.path.join(d, "maple-grove-ccd.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src.replace(bad, '<effectiveTime value="20260230081000-0500"/>', 1))   # the panel's first: Hemoglobin
            outs = [ccda.parse({"maple-grove-ccd.xml": p}) for _ in range(2)]
            self.assertEqual(json.dumps(outs[0], sort_keys=True), json.dumps(outs[1], sort_keys=True))
            labs = outs[0]["data"]["labs"]
            hgb = [pt for x in labs if "hemoglobin" in x["name"].lower() and "a1c" not in x["name"].lower() for pt in x["pts"]]
            self.assertFalse([pt for pt in hgb if pt[1] == 11.2], "the impossible-dated result is left out, not moved")
            self.assertTrue(any("exist" in w for w in outs[0]["warnings"]), outs[0]["warnings"])
            self.assertTrue(any(pt[0][:10] == "2026-03-02" for x in labs for pt in x["pts"]), "the panel's others kept")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_a_problems_and_an_allergys_impossible_date_is_said_once(self):
        """(#1360) Two dates that aren't on the calendar are "2 dates" in the warning, whatever reads them again."""
        def entry(day, name, more):
            return (f'<entry><act classCode="ACT" moodCode="EVN"><statusCode code="active"/><entryRelationship typeCode="SUBJ">'
                    f'<observation classCode="OBS" moodCode="EVN"><effectiveTime><low value="{day}"/></effectiveTime>{name}{more}'
                    '</observation></entryRelationship></act></entry>')
        problem = entry("20230230", '<value xsi:type="CD" code="1" displayName="Made-up ache"/>', "")
        allergy = entry("20230231", VALUE, '<participant typeCode="CSM"><participantRole><playingEntity><name>Quince</name>'
                                           '</playingEntity></participantRole></participant>')
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "made-up.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(document(("11450-4", "Problems", problem), ("48765-2", "Allergies", allergy)))
            out = ccda.parse({"made-up.xml": p})
            self.assertEqual(len(out["data"]["problems"]), 2, out)
            self.assertIn("2 dates in the upload don't exist", " ".join(out["warnings"]))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_malformed_alongside_a_good_file_is_a_warning(self):
        r = ccda.parse(files("truncated.xml", "maple-grove-ccd.xml"))
        self.assertTrue(r["data"]["events"])
        self.assertTrue(any("truncated.xml" in w and "well-formed" in w for w in r["warnings"]))

    def test_entity_expansion(self):
        self.assertGreater(ccda.detect(files("billion-laughs.xml")), 0)   # detection doesn't parse
        with self.assertRaisesRegex(ValueError, "DOCTYPE or ENTITY"):
            ccda.parse(files("billion-laughs.xml"))

    def test_external_entity(self):
        with self.assertRaisesRegex(ValueError, "DOCTYPE or ENTITY"):
            ccda.parse(files("external-entity.xml"))

    def test_utf16_doctype(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        p = os.path.join(tmp, "u16.xml")
        with open(os.path.join(FIX, "billion-laughs.xml"), encoding="utf-8") as f:
            text = f.read().replace('encoding="UTF-8"', 'encoding="UTF-16"')
        with open(p, "w", encoding="utf-16") as f:
            f.write(text)
        self.assertGreater(ccda.detect({"u16.xml": p}), 0)
        with self.assertRaisesRegex(ValueError, "DOCTYPE or ENTITY"):
            ccda.parse({"u16.xml": p})

    def test_utf16_without_a_byte_order_mark_is_read_by_the_parser_for_declarations(self):
        """(#1535) the declaration check was a byte search, which UTF-16 text without a byte-order mark got past (the
        parser reads it all the same, and expanded its entities); it's the parser's own now. A UTF-16 document that
        declares nothing still reads, the same as in UTF-8. (A MyChart export's visit records are read this way, and
        CareSpace's CCD: detection here doesn't take UTF-16 without its mark.)"""
        with open(os.path.join(FIX, "billion-laughs.xml"), encoding="utf-8") as f:
            laughs = f.read().replace('encoding="UTF-8"', 'encoding="UTF-16"')
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), "rb") as f:
            plain = f.read()
        want = ET.tostring(ccda.load_bytes("m.xml", plain))
        for enc in ("utf-16-le", "utf-16-be"):
            with self.subTest(enc=enc):
                with self.assertRaisesRegex(ValueError, r"^u16\.xml contains a DOCTYPE or ENTITY declaration\. Health "
                                            r"summaries never need one, and it can be used to attack the server, so "
                                            r"the file was not read\.$"):
                    ccda.load_bytes("u16.xml", laughs.encode(enc))
                self.assertEqual(ccda.header_org(laughs.encode(enc)), "")
                raw = plain.decode().replace('encoding="UTF-8"', 'encoding="UTF-16"').encode(enc)
                self.assertEqual(ET.tostring(ccda.load_bytes("m.xml", raw)), want)
                self.assertEqual(ccda.header_org(raw), ccda.header_org(plain))
                self.assertTrue(ccda.header_org(raw))

    def test_a_declaration_is_one_only_where_the_parser_reads_one(self):
        """(#1535) only the prolog declares anything: "<!DOCTYPE" inside a comment is text, and a declaration after the
        root element is not well-formed XML."""
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), "rb") as f:
            doc = f.read()
        root = ccda.load_bytes("c.xml", doc.replace(b"</ClinicalDocument>",
                                                    b'<!-- <!DOCTYPE x [<!ENTITY a "b">]> --></ClinicalDocument>'))
        self.assertEqual(root.tag, ccda.H + "ClinicalDocument")
        with self.assertRaisesRegex(ValueError, r"^c\.xml is not well-formed XML"):
            ccda.load_bytes("c.xml", doc + b'<!DOCTYPE x [<!ENTITY a "b">]>')

    def test_a_document_over_25_mb_is_refused_with_its_size(self):
        """(#1218) a C-CDA is parsed whole in memory at about 22 times its size, and import jobs have no memory ceiling:
        a 60 MB one (from a 371 KB zip) took 1.3 GB. One over 25 MB is refused, and the refusal says the size; one just
        under it is read. Alongside a good document it is a warning."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            doc = f.read()
        pad = 25 * 1024 ** 2 - len(doc.encode("utf-8")) - 10
        for name, n in (("big.xml", pad + 1000), ("fits.xml", pad)):
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                f.write(doc.replace("</ClinicalDocument>", "<!--" + " " * n + "--></ClinicalDocument>"))
        self.assertLess(os.path.getsize(os.path.join(tmp, "fits.xml")), 25 * 1024 ** 2)
        self.assertGreater(os.path.getsize(os.path.join(tmp, "big.xml")), 25 * 1024 ** 2)
        with self.assertRaisesRegex(ValueError, r"^big\.xml is larger than 25 MB, too large for a health summary\.$"):
            ccda.parse({"big.xml": os.path.join(tmp, "big.xml")})
        self.assertTrue(ccda.parse({"fits.xml": os.path.join(tmp, "fits.xml")})["data"]["events"])
        r = ccda.parse({"big.xml": os.path.join(tmp, "big.xml"), "m.xml": os.path.join(FIX, "maple-grove-ccd.xml")})
        self.assertIn("big.xml is larger than 25 MB, too large for a health summary.", r["warnings"])

    def test_more_tags_than_a_health_summary(self):
        """(#1186) a tree takes about 25 times its XML when the XML is all tags: 40 MB of "<a/>" was 1 GB."""
        head = b'<ClinicalDocument xmlns="urn:hl7-org:v3">'
        with self.assertRaisesRegex(ValueError, "more than 3,000,000 tags"):
            ccda.load_bytes("x.xml", head + b"<a/>" * ccda.MAX_TAGS + b"</ClinicalDocument>")
        self.assertEqual(len(ccda.load_bytes("x.xml", head + b"<a/>" * 1000 + b"</ClinicalDocument>")), 1000)

    def test_a_larger_tree_than_a_health_summary(self):
        """(#1186) nor are tags with attributes, by what their tree would take as it's built: 3,000,000 with one each
        were 1.2 GB, within MAX_TAGS. A tree within MAX_TREE is read as before (the next test's four of 100 MB)."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded
        raw = b'<ClinicalDocument xmlns="urn:hl7-org:v3">' + b'<a b="x"/>' * 900_000 + b"</ClinicalDocument>"
        r = bounded.run(ccda.load_bytes, "x.xml", raw, seconds=60, memory_mb=400)
        self.assertFalse(r.ok, r)
        self.assertIn("ValueError: x.xml would take more of the server's memory to read than a health summary does (over "
                      "320 MB), so it was not read.", r.why)
        self.assertEqual(ccda.header_org(raw), "")

    def test_text_is_counted_in_the_tree(self):
        """(#1186) and the text, which the parser hands over a line at a time, each line its own string: 32 MB of lines
        with no tags (from a 164 KB zip) took 768 MB, and as many bare tags with text between them 739 MB, half of it
        reading their organisation from the header. The header is read only up to HEADER_ELEMENTS elements. (The lines
        are 24 MB now, within MAX_BYTES since #1218, so it is the tree's count that refuses them.)"""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded
        head = b'<ClinicalDocument xmlns="urn:hl7-org:v3">'
        for raw in (head + b"xy\n" * 8_000_000 + b"</ClinicalDocument>", head + b"<a/>xy" * 2_780_000 + b"</ClinicalDocument>"):
            r = bounded.run(ccda.load_bytes, "x.xml", raw, seconds=60, memory_mb=300)
            self.assertFalse(r.ok, r)
            self.assertIn("ValueError: x.xml would take more of the server's memory to read than a health summary does "
                          "(over 320 MB), so it was not read.", r.why)
            r = bounded.run(ccda.header_org, raw, seconds=60, memory_mb=100)
            self.assertTrue(r.ok, r)
            self.assertEqual(r.value, "")
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), "rb") as f:   # named before them, it's still read
            doc = f.read()
        org = ccda.header_org(doc)
        self.assertTrue(org)
        self.assertEqual(ccda.header_org(doc.replace(b"</custodian>", b"</custodian>" + b"<a/>" * 30_000, 1)), org)

    def test_documents_are_read_one_at_a_time(self):
        """(#1186) each document's tree is let go once it's been read, not kept until all have been."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded, random
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(FIX, "maple-grove-ccd.xml"), encoding="utf-8") as f:
            doc = f.read()
        rnd, up = random.Random(1186), {}
        for i in range(4):   # each about 100 MB as a tree
            body = "".join(f'<a b="{rnd.getrandbits(32):08x}"/>' for _ in range(250_000))
            up[f"d{i}.xml"] = p = os.path.join(tmp, f"d{i}.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(doc.replace("</ClinicalDocument>", f"<x>{body}</x></ClinicalDocument>"))
        for name in sorted(os.listdir(FIX)):   # MyChart's vote for its health system reads a document's header alone
            with open(os.path.join(FIX, name), "rb") as f:
                raw = f.read()
            try:
                want = ccda.Doc(name, ccda.load_bytes(name, raw)).org
            except ValueError:
                continue   # (a document cut short in its body still names its system in its header)
            self.assertEqual(ccda.header_org(raw), want, name)
        r = bounded.run(ccda.parse, up, seconds=120, memory_mb=300)
        self.assertTrue(r.ok, r)
        self.assertEqual(r.value["warnings"], [f"d{i}.xml: left out Acetaminophen 500 MG Oral Tablet: it has no start date. Add it under Medications, with the date it was started, to keep it." for i in range(4)])
        self.assertEqual(len(r.value["data"]["events"]), len(ccda.parse(files("maple-grove-ccd.xml"))["data"]["events"]))   # the same four times


class Immunizations(unittest.TestCase):
    """#179: the Immunizations section, and allergies with their severity, criticality and status observations
    (tests/fixtures/importers/ccda/harbor-view-ccd; test_importer_fhir compares it with the same records as FHIR)."""
    HV = os.path.join(ROOT, "tests", "fixtures", "importers", "ccda", "harbor-view-ccd", "harbor-view-ccd.xml")

    def setUp(self):
        self.out = ccda.parse({"harbor-view-ccd.xml": self.HV})
        self.d = self.out["data"]

    def test_given_ones_only(self):
        from server import importers as registry
        self.assertEqual(registry.check(self.out), [])
        imms = [e for e in self.d["events"] if e["k"] == "immunization"]   # not the refused or the planned one
        self.assertEqual([(e["t"], e["title"], e["sub"], e["key"]) for e in imms],
                         [("2025-04-10T12:00:00", "Hepatitis B vaccine", "Dose 2 · Harbor View Clinic", "ccda:2.16.840.1.113883.19.5.77777.3^IMM-HEPB-2"),
                          ("2025-10-02T10:15:00-05:00", "Influenza vaccine", "Dose 1 · Sam Ortega RN · Harbor View Clinic",
                           "ccda:2.16.840.1.113883.19.5.77777.3^IMM-FLU-2025")])
        self.assertEqual(self.d["details"][imms[1]["id"]],
                         {"type": "immunization", "vaccine": "Influenza vaccine", "code": "150", "system": "CVX", "dose": "1",
                          "amount": "0.5 mL", "route": "Intramuscular", "site": "Left deltoid", "lot": "FICT-FLU-11",
                          "manufacturer": "Fictional Vaccines Inc.", "performer": "Sam Ortega RN", "where": "Harbor View Clinic",
                          "status": "Completed", "src": "Harbor View Clinic"})

    def test_the_same_history_in_two_documents_is_one(self):
        two = ccda.parse({"a.xml": self.HV, "b.xml": self.HV})["data"]
        self.assertEqual(len([e for e in two["events"] if e["k"] == "immunization"]), 2)

    def test_without_ids_keyed_by_day_and_code(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(self.HV, encoding="utf-8") as f:
            text = f.read().replace('extension="IMM-FLU-2025"', 'nullFlavor="NI"').replace('<id root="2.16.840.1.113883.19.5.77777.3" extension="IMM-HEPB-2"/>', "")
        p = os.path.join(tmp, "x.xml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        ks = [e["key"] for e in ccda.parse({"x.xml": p})["data"]["events"] if e["k"] == "immunization"]
        self.assertTrue(all(k.startswith("ccda:") for k in ks) and len(set(ks)) == 2, ks)
        self.assertEqual(ks, [e["key"] for e in ccda.parse({"x.xml": p})["data"]["events"] if e["k"] == "immunization"])

    def test_allergy_parts_as_recorded(self):
        (a,) = self.d["problems"]
        self.assertEqual(a, {"name": "Allergy: Penicillin G (Hives)", "type": "Allergy", "date": "2010-01-01", "status": "Active",
                             "src": "Harbor View Clinic", "substance": "Penicillin G", "reactions": ["Hives"], "severity": "Moderate",
                             "criticality": "High", "code": "7980", "system": "RxNorm", "key": "ccda:2.16.840.1.113883.19.5.77777.5^AL-PCN",
                             "ver": {"source": "Harbor View Clinic"}})


    def test_no_known_allergies_kept(self):
        """#1126: a "no known allergies" statement (negationInd, no substance) is kept, said as its kind of allergy
        says it, as the FHIR importer keeps one; one naming a substance (not allergic to it) is neither"""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(self.HV, encoding="utf-8") as f:
            text = f.read()
        self.assertIn('<code code="7980" codeSystem="2.16.840.1.113883.6.88" displayName="Penicillin G"/>', text)
        got = {}
        for name, change in (("none", lambda t: t.replace('<code code="7980" codeSystem="2.16.840.1.113883.6.88" displayName="Penicillin G"/>', '<code nullFlavor="NA"/>')),
                             ("named", lambda t: t)):
            allergy = '<observation classCode="OBS" moodCode="EVN">\n                  <templateId root="2.16.840.1.113883.10.20.22.4.7"'
            self.assertIn(allergy, text, "the allergy observation found")
            x = change(text).replace(allergy, allergy.replace('moodCode="EVN">', 'moodCode="EVN" negationInd="true">'), 1)
            p = os.path.join(tmp, f"{name}.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(x)
            got[name] = [(a["name"], a["substance"], a["date"]) for a in ccda.parse({f"{name}.xml": p})["data"]["problems"]]
        self.assertEqual(got, {"none": [("Allergy: No known drug allergies", "No known drug allergies", "2010-01-01")], "named": []})

    SNOMED, RXNORM, LOCAL = 'codeSystem="2.16.840.1.113883.6.96"', 'codeSystem="2.16.840.1.113883.6.88"', 'codeSystem="1.2.840.114350.1.13"'

    def none_known(self, *entries, narrative=""):
        """[(the substance, its note, whether it's listed)] of a fictional allergy section's entries, each (playing entity XML, more in its observation,
        more in its concern, negated, the observation's value XML or None for the usual)."""
        from server import problems
        section = ""
        for agent, inside, beside, never, *value in entries:
            negated = ' negationInd="true"' if never else ""
            section += ('<entry><act classCode="ACT" moodCode="EVN"><id root="1.2" extension="a"/><code code="CONC"/><statusCode code="active"/><effectiveTime><low value="20240110"/></effectiveTime>'
                        f'<entryRelationship typeCode="SUBJ"><observation classCode="OBS" moodCode="EVN"{negated}><id root="1.3"/><code code="ASSERTION"/><effectiveTime><low nullFlavor="UNK"/></effectiveTime>'
                        f'{value[0] if value else VALUE}<participant typeCode="CSM"><participantRole><playingEntity>{agent}</playingEntity></participantRole></participant>'
                        f'{inside}</observation></entryRelationship>{beside}</act></entry>')
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(document(("48765-2", "Allergies", '<text><paragraph ID="c1">rash with sulfa</paragraph><paragraph ID="n1">No Known Allergies</paragraph>'
                                  + narrative + '</text>' + section)))
            data = ccda.parse({"a.xml": p})["data"]
        out = [(x["substance"], x.get("note"), not problems.marked([x])[0].get("noneKnown")) for x in data["problems"]]
        self.assertEqual(problems.has_allergy(data), any(x[2] for x in out))
        self.assertEqual({n for a in problems.allergies(data)[0] for n in a.get("note", "").split("; ") if n}, {n for x in out if x[1] for n in x[1].split("; ")})
        return out

    def test_the_plain_entries_portals_send_say_none_is_known(self):   # #2140
        ref = '<text><reference value="#n1"/></text>'
        rel = lambda x, typ="SUBJ": f'<entryRelationship typeCode="{typ}"><observation classCode="OBS" moodCode="EVN">{x}</observation></entryRelationship>'   # noqa: E731
        nka = f'<code code="716186003" {self.SNOMED} displayName="No known allergy"><originalText><reference value="#n1"/></originalText></code>'
        na = '<code nullFlavor="NA"/>'
        status = rel('<templateId root="2.16.840.1.113883.10.20.22.4.28"/><code code="33999-4"/><value xsi:type="CE" code="55561003" displayName="Active"/>')
        greenway = '<author><assignedAuthor><addr nullFlavor="UNK"/><telecom nullFlavor="UNK"/></assignedAuthor><time nullFlavor="UNK"/></author>'
        for name, agent, inside, never, value in (
                ("negated, nullFlavor", na, "", True, VALUE), ("negated, in the narrative", na, ref + status, True, VALUE),
                ("Greenway's", na, greenway, True, f'<value xsi:type="CD" code="282100009" {self.SNOMED} displayName="Adverse reaction to substance"/>'),
                ("an empty reaction", na, rel('<templateId root="2.16.840.1.113883.10.20.22.4.9"/><value xsi:type="CD" nullFlavor="UNK"/>', "MFST"), True, VALUE),
                ("a comment that says it", nka, '<entryRelationship><act><code code="48767-8"/><text><reference value="#n1"/></text></act></entryRelationship>', False, VALUE),
                ("a translated display of its code", f'<code code="716186003" {self.SNOMED} displayName="NKA"><translation code="716186003" {self.SNOMED} displayName="Keine bekannten Allergien"/>'
                 f'<translation code="9" {self.LOCAL} displayName="No known allergies"/></code>', "", False, VALUE),
                ("unknown elements", nka, "<interpretationCode code=\"A\"/><text/>", False, VALUE)):
            with self.subTest(name):
                ((_, note, listed),) = self.none_known((agent, inside, "", never, value))
                self.assertEqual((note, listed), (None, False))

    def test_each_place_it_keeps_words_makes_it_an_allergy_that_says_why(self):   # #2140
        rel = lambda x, typ="SUBJ": f'<entryRelationship typeCode="{typ}">{x}</entryRelationship>'   # noqa: E731
        comment = lambda text, by='<templateId root="2.16.840.1.113883.10.20.22.4.64"/>': rel(f'<act classCode="ACT" moodCode="EVN">{by}<text>{text}</text></act>')   # noqa: E731
        obs = lambda x, typ="MFST", root="": rel(f'<observation classCode="OBS" moodCode="EVN">{root}{x}</observation>', typ)   # noqa: E731
        template = '<templateId root="2.16.840.1.113883.10.20.22.4.9"/>'
        other = '<participant typeCode="CSM"><participantRole><playingEntity><name>Sulfa</name></playingEntity></participantRole></participant>'
        nka, words = f'<code code="716186003" {self.SNOMED} displayName="No known allergies"/>', "rash with sulfa"
        for name, agent, inside, beside, note in (
                ("a comment", nka, comment(words), "", words), ("on its concern", nka, "", comment(words), words), ("by its code", nka, comment(words, '<code code="48767-8"/>'), "", words),
                ("in the narrative", nka, comment('<reference value="#c1"/>'), "", words), ("a long one", nka, comment("x" * 5000), "", "x" * 500),
                ("a reaction's name", nka, obs('<value xsi:type="CD" code="1" displayName="Hives"/>'), "", "Hives"),
                ("a reaction's original text", nka, obs('<value xsi:type="CD" nullFlavor="OTH"><originalText>Hives</originalText></value>'), "", "Hives"),
                ("a reaction's text", nka, obs('<text>Hives in 2019</text>'), "", "Hives in 2019"), ("a further participant", nka, other, "", "Sulfa"),
                ("a translation", f'<code nullFlavor="OTH"><originalText>NKA</originalText><translation code="7980" {self.RXNORM} displayName="Penicillin G"/></code>', "", "", "Penicillin G"),
                ("one with no words", f'<code nullFlavor="OTH"><originalText>NKA</originalText><translation code="7980" {self.RXNORM}/></code>', "", "", "Coded as RxNorm 7980"),
                ("a portal's translation", f'<code nullFlavor="OTH"><originalText>NKA</originalText><translation code="9" {self.LOCAL} displayName="Penicillin"/></code>', "", "", "Penicillin"),
                ("an ICD-10 one", f'<code nullFlavor="OTH"><originalText>NKA</originalText><translation code="Z88.0" codeSystem="2.16.840.1.113883.6.90"/></code>', "", "", "Coded as ICD-10 Z88.0")):
            with self.subTest(name):
                ((_, said, listed),) = self.none_known((agent, inside, beside, False))
                self.assertEqual((said, listed), (note, True))
                if "reaction" not in name:   # a negated one reads none of its reactions, so they're its note too
                    self.assertEqual(self.none_known(('<code nullFlavor="NA"/>' if agent == nka else agent, inside, beside, True)), [("No known allergies", note, True)])
        self.assertEqual(self.none_known(('<code nullFlavor="NA"/>', obs('<value xsi:type="CD" code="1" displayName="Hives"/>', "MFST", template), "", True)),
                         [("No known allergies", "Hives", True)])

    def test_its_own_code_is_said_where_it_has_no_words(self):   # #2140
        ((_, note, listed),) = self.none_known((f'<code code="7980" {self.RXNORM}><originalText>NKA</originalText></code>', "", "", False))
        self.assertEqual((note, listed), ("Coded as RxNorm 7980", True))

    def test_a_reference_to_a_table_row_isnt_read(self):   # #2140
        """Practice Fusion points an entry's text at its whole row of the table; cells and elements are read apart."""
        comment = lambda ref: f'<entryRelationship typeCode="SUBJ"><act><code code="48767-8"/><text><reference value="#{ref}"/></text></act></entryRelationship>'   # noqa: E731
        table = ('<table><tbody><tr ID="r1"><td>No Known Drug Allergies</td><td>Onset: Not Indicated</td></tr></tbody></table>'
                 '<paragraph ID="p1"><content>rash</content><content>with sulfa</content></paragraph>')
        nka = '<code nullFlavor="NA"><originalText>No Known Drug Allergies</originalText></code>'
        for ref, note in (("r1", None), ("p1", "rash with sulfa")):
            ((_, said, _),) = self.none_known((nka, comment(ref), "", True), narrative=table)
            self.assertEqual(said, note)

    def test_the_one_that_says_more_isnt_dropped_for_a_plain_one(self):   # #2140
        words = '<code nullFlavor="NA"><originalText>NKA</originalText></code>'
        for never in (False, True):
            plain = (words, "", "", never)
            more = (words, '<entryRelationship><act><code code="48767-8"/><text>rash</text></act></entryRelationship>', "", never)
            for rows in ((plain, more), (more, plain)):
                self.assertEqual(sorted(x[2] for x in self.none_known(*rows)), [False, True])
            self.assertEqual(len(self.none_known(plain, plain)), 1)
        self.assertEqual(self.none_known((f'<code code="7980" {self.RXNORM} displayName="Penicillin G"/>', '<entryRelationship><act><code code="48767-8"/><text>As a child</text></act></entryRelationship>', "", False)),
                         [("Penicillin G", None, True)], "an allergy that's named is stored as before")

    def test_a_huge_hand_made_entry_is_read_quickly(self):   # #2140
        """Deeply nested observations, many observations and comments in one concern, many references to one long row."""
        comment = '<entryRelationship><act><code code="48767-8"/><text><reference value="#big"/></text></act></entryRelationship>'
        deep = "<entryRelationship><observation>" * 2000 + "</observation></entryRelationship>" * 2000
        many = '<entryRelationship><observation><code code="x"/></observation></entryRelationship>' * 2000
        start = time.monotonic()
        out = self.none_known(('<code nullFlavor="NA"/>', deep + comment * 2000, comment * 2000 + many, True), narrative='<paragraph ID="big">' + "<content>a </content>" * 100000 + "</paragraph>")
        self.assertEqual(out[0][2], True)
        self.assertLess(time.monotonic() - start, 10)


VALUE = '<value xsi:type="CD" code="419199007" codeSystem="2.16.840.1.113883.6.96" displayName="Allergy to substance"/>'   # an allergy observation's: of what kind


def document(*sections, org="Maple Grove Clinic", made="20260401"):
    """A fictional C-CDA of these sections, each (its LOINC code, its title, its entries' XML)."""
    body = "".join(f'<component><section><code code="{c}" codeSystem="2.16.840.1.113883.6.1"/><title>{t}</title>{x}</section></component>' for c, t, x in sections)
    return ('<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<templateId root="2.16.840.1.113883.10.20.22.1.2"/><effectiveTime value="{made}"/><custodian><assignedCustodian>'
            f'<representedCustodianOrganization><name>{org}</name></representedCustodianOrganization></assignedCustodian></custodian>'
            f'<component><structuredBody>{body}</structuredBody></component></ClinicalDocument>')


def med(name, day, text, status="active", ext=None):
    return ('<entry><substanceAdministration classCode="SBADM" moodCode="EVN">' + (f'<id root="2.16.840.1.113883.19.5.9" extension="{ext}"/>' if ext else "")
            + f'<text>{text}</text><statusCode code="{status}"/><effectiveTime xsi:type="IVL_TS"><low value="{day}"/></effectiveTime><consumable>'
            f'<manufacturedProduct><manufacturedMaterial><code code="1" codeSystem="2.16.840.1.113883.6.88" displayName="{name}"/>'
            '</manufacturedMaterial></manufacturedProduct></consumable></substanceAdministration></entry>')


class Given(unittest.TestCase):
    """Documents written here, read whole."""

    def read(self, **docs):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        paths = {f"{n}.xml": os.path.join(tmp, f"{n}.xml") for n in docs}
        for n, text in docs.items():
            with open(paths[f"{n}.xml"], "w", encoding="utf-8") as f:
                f.write(text)
        from server import importers
        out = ccda.parse(paths)
        self.assertEqual(importers.check(out), [])
        return out

    def test_a_medicines_second_schedule_is_kept(self):
        """Insulin in the morning and at bedtime, from one day, was one entry: the second schedule was dropped unsaid."""
        name, two = "insulin glargine 100 unit/mL", ("10 units every morning", "22 units at bedtime")
        for ids in ((None, None), ("m1", "m2"), ("m1", "m1")):
            with self.subTest(ids=ids):
                d = document(("10160-0", "Medications", "".join(med(name, "20260304", t, ext=i) for t, i in zip(two, ids))))
                for docs in ({"a": d}, {"a": d, "b": d}):   # the same list in two documents is still one
                    out = self.read(**docs)["data"]
                    self.assertEqual([out["details"][e["id"]]["instructions"] for e in out["events"]], list(two))
                    self.assertEqual(len({e["key"] for e in out["events"]}), 2)
        full, bare = (document(("10160-0", "Medications", med(name, "20260304", t))) for t in (two[0], ""))
        self.assertEqual(len(self.read(a=full, b=bare)["data"]["events"]), 1, "one without instructions says nothing more")

    def test_two_tests_of_one_name_value_and_time_are_both_kept(self):
        """Glucose in blood and in urine, both 100 at one time: told apart by their codes, the second was dropped."""
        def result(code, name="Glucose", unit="mg/dL"):
            c = f'code="{code}" codeSystem="2.16.840.1.113883.6.1" ' if code else ""
            return (f'<entry><organizer classCode="BATTERY" moodCode="EVN"><code displayName="Panel"/><statusCode code="completed"/><component><observation classCode="OBS" moodCode="EVN">'
                    f'<code {c}displayName="{name}"/><effectiveTime value="202603040800"/><value xsi:type="PQ" value="100" unit="{unit}"/></observation></component></organizer></entry>')
        both = document(("30954-2", "Results", result("2345-7") + result("5792-7")))
        for docs in ({"a": both}, {"a": both, "b": both}):
            self.assertEqual([[p[1] for p in s["pts"]] for s in self.read(**docs)["data"]["labs"]], [[100], [100]])
        # the same result in two documents, one without its code: once
        same = self.read(a=document(("30954-2", "Results", result("2345-7"))), b=document(("30954-2", "Results", result(""))))
        self.assertEqual([s["n"] for s in same["data"]["labs"]], [1])

    def test_sections_not_read_are_named(self):
        entries = lambda n: "<entry><act/></entry>" * n   # noqa: E731
        d = document(("47519-4", "Procedures", entries(2)), ("18776-5", "Plan of Treatment", entries(1)), ("34109-9", "Notes", "<text>Seen today.</text>"),
                     ("29762-2", "Social History", ""), ("10160-0", "Medications", med("Warfarin 5 mg tablet", "20260304", "1 daily")))
        said = "Skipped sections Sanguity doesn't import yet: Notes, Plan of Treatment (1 entry), Procedures (2 entries)."
        self.assertEqual(self.read(a=d)["warnings"], [said])
        two = self.read(a=d, b=d)["warnings"]   # said once, however many documents
        self.assertEqual(two, [said.replace("1 entry", "2 entries").replace("(2 entries).", "(4 entries).")])

    def test_weights_and_temperatures_by_their_unit(self):
        def vital(code, value, unit, hour):
            return (f'<entry><observation classCode="OBS" moodCode="EVN"><code code="{code}" codeSystem="2.16.840.1.113883.6.1"/>'
                    f'<effectiveTime value="20260304{hour}00"/><value xsi:type="PQ" value="{value}" unit="{unit}"/></observation></entry>')
        d = document(("8716-3", "Vital Signs", vital("29463-7", 70, "kgs", "08") + vital("29463-7", 9, "firkin", "09")
                      + vital("8310-5", 37, "degC", "08") + vital("8310-5", 98.6, "[degF]", "09") + vital("8310-5", 310, "K", "10")))
        out = self.read(a=d)
        self.assertEqual([w[1] for w in out["data"]["clinicWeights"]], [154.3])
        self.assertEqual({s["name"]: (s["unit"], [p[1] for p in s["pts"]]) for s in out["data"]["labs"]},
                         {"Temperature": ("°F", [98.6, 98.6]), "Temperature (K)": ("K", [310])}, "one in another unit is never on that chart")
        self.assertEqual(out["warnings"], ["1 reading in a unit Sanguity doesn't know was left out: weight (firkin)."])


class Contract(unittest.TestCase):
    def test_output_passes_the_registry_check(self):   # the shape the app stores (server/importers/__init__.py)
        from server import importers as registry
        for name in ['maple-grove-ccd.xml', 'riverbend-visit.xml']:
            with self.subTest(name):
                files = {name: os.path.join(FIX, name)}
                self.assertEqual(registry.check(ccda.parse(files), files), [])


class NonAsciiDigits(unittest.TestCase):
    def test_cda_time_refuses_a_time_in_other_digits(self):   # #1866
        self.assertIsNone(ccda.cda_time("\u0662\u0660\u0662\u0666\u0660\u0663\u0660\u0662"))
        self.assertEqual(ccda.cda_time("20260302"), "2026-03-02T12:00:00")


if __name__ == "__main__":
    unittest.main()
