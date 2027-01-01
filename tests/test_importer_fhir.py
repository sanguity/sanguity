"""FHIR R4 importer (server/importers/fhir.py) against fictional exports: tests/fixtures/importers/fhir/ holds
uploads the registry must hand to fhir (tests/test_importers.py checks those too), tests/fixtures/fhir/ ones that
parse() must refuse.

  python -m unittest discover -s tests -p "test_importer*.py" -v
"""
import json, os, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "importers", "fhir")   # uploads the registry must give to fhir
BAD = os.path.join(ROOT, "tests", "fixtures", "fhir")                # uploads parse() must refuse
sys.path.insert(0, ROOT)

from server.importers import fhir   # noqa: E402


def upload(folder):
    """The `files` argument the registry passes: {relative POSIX path: absolute path}."""
    out = {}
    for r, _, fs in os.walk(folder):
        for f in fs:
            p = os.path.join(r, f)
            out[os.path.relpath(p, folder).replace(os.sep, "/")] = os.path.abspath(p)
    return out


def by_kind(data, k):
    return [e for e in data["events"] if e["k"] == k]


def series(data, name):
    return next(s for s in data["labs"] if s["name"] == name)


class Shape:
    """Checks every importer result has the data.json shape build.py writes."""

    def assertDataShape(self, data):
        for key in ("events", "details", "labs", "upcoming", "problems", "clinicWeights"):
            self.assertIn(key, data)
        ids = [e["id"] for e in data["events"]]
        self.assertEqual(len(ids), len(set(ids)))
        for e in data["events"]:
            self.assertTrue({"id", "t", "k", "title", "sub"} <= set(e), e)
            self.assertRegex(e["t"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
            if "end" in e:
                self.assertGreaterEqual(e["end"][:10], e["t"][:10])
        self.assertEqual([e["t"] for e in data["events"]], sorted(e["t"] for e in data["events"]))
        for i in data["details"]:
            self.assertIn(i, ids)
        for e in by_kind(data, "lab"):
            d = data["details"][e["id"]]
            self.assertEqual(d["type"], "labday")
            for i in d["ids"]:
                item = next(x for x in data["events"] if x["id"] == i)
                self.assertEqual((item["k"], item["hidden"]), ("labitem", 1))
                self.assertEqual(data["details"][i]["type"], "result")
                for row in data["details"][i]["rows"]:
                    self.assertEqual(len(row), 5)
        for s in data["labs"]:
            self.assertTrue({"name", "unit", "panel", "n", "pts", "txt"} <= set(s), s)
            self.assertEqual(s["n"], len(s["pts"]))
            for p in s["pts"]:
                self.assertEqual(len(p), 7 + bool(p[7:]))
                self.assertIn(p[7:], ([], ["<"], [">"]))   # an edge left out of a one-sided range (#780)
                self.assertIsInstance(p[1], (int, float))
                self.assertIn(p[4], ("", "H", "L"))
            for p in s["txt"]:
                self.assertEqual(len(p), 2)
        json.dumps(data)   # serialisable as data.json


class Detect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sanguity-fhir-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, content):
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))
        return {name: p}

    def test_fhir_shapes_detected(self):
        for d in ("bundle", "ndjson", "apple-health"):
            with self.subTest(d):
                self.assertGreaterEqual(fhir.detect(upload(os.path.join(FIX, d))), 0.8)

    def test_sanguity_data_json_not_detected(self):
        # a data.json may mention FHIR words anywhere inside; only a top-level resourceType counts
        data = {"built": "2026-01-01T00:00:00+00:00", "source": "x", "events": [{"id": 1, "t": "2026-01-01T12:00:00",
                "k": "visit", "title": "Visit", "sub": "", "note": {"resourceType": "Observation"}}],
                "details": {}, "labs": [], "problems": []}
        self.assertEqual(fhir.detect(self.write("data.json", data)), 0.0)

    def test_other_json_and_files_not_detected(self):
        self.assertEqual(fhir.detect(self.write("settings.json", {"visitWorkouts": []})), 0.0)
        self.assertEqual(fhir.detect(self.write("list.json", [{"resourceType": "Observation"}])), 0.0)
        self.assertEqual(fhir.detect(self.write("notes.txt", '{"resourceType": "Bundle"}')), 0.0)
        self.assertEqual(fhir.detect({}), 0.0)

    def test_detect_reads_only_the_start(self):
        big = '{"resourceType": "Bundle", "entry": [' + ",".join(['{"resource": {"resourceType": "Observation"}}'] * 20000) + "]}"
        self.assertGreater(len(big), fhir.HEAD)
        self.assertGreaterEqual(fhir.detect(self.write("big.json", big)), 0.9)


class Bundle(Shape, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = fhir.parse(upload(os.path.join(FIX, "bundle")))
        cls.data = cls.out["data"]

    def test_shape(self):
        self.assertDataShape(self.data)

    def test_report_groups_its_labs_under_one_lab_day(self):
        days = by_kind(self.data, "lab")
        self.assertEqual(len(days), 1)
        items = [self.data["details"][i] for i in self.data["details"][days[0]["id"]]["ids"]]
        cbc = next(d for d in items if d["order"] == "CBC WITH DIFFERENTIAL")
        self.assertEqual([r[0] for r in cbc["rows"]], ["Hemoglobin", "Platelet Count"])
        self.assertEqual(cbc["lab"], "Maple Grove Clinic")
        self.assertEqual(cbc["provider"], "Dr. Casey Rivera")
        self.assertEqual(days[0]["abn"], 3)   # low hemoglobin, high platelets, high LDL
        # its title counts the values, as the drawer's Results fact does, not the reports (#458)
        self.assertEqual(days[0]["title"], f"{sum(len(d['rows']) for d in items)} lab results")
        self.assertGreater(len(items[0]["rows"]) + len(items[-1]["rows"]), len(items))

    def test_units_ranges_flags_and_loinc(self):
        hgb = series(self.data, "Hemoglobin")
        self.assertEqual((hgb["unit"], hgb["loinc"], hgb["panel"]), ("g/dL", "718-7", "CBC WITH DIFFERENTIAL"))
        self.assertEqual(hgb["pts"], [["2025-03-04T09:45:00-06:00", 12.1, 13.5, 17.5, "L", "12.1", "Maple Grove Clinic"]])
        plt = series(self.data, "Platelet Count")   # no interpretation: flag from the range
        self.assertEqual((plt["unit"], plt["pts"][0][4]), ("10*3/uL", "H"))
        ldl = series(self.data, "LDL Cholesterol")  # text-only range "<130 mg/dL": 130 left out of it (#780)
        self.assertEqual(ldl["pts"][0][2:5] + ldl["pts"][0][7:], [None, 130, "H", "<"])

    def test_text_values_kept(self):
        s = series(self.data, "Color of Urine")
        self.assertEqual((s["n"], s["txt"]), (0, [["2025-03-04T09:50:00-06:00", "Yellow"]]))

    def test_vitals(self):
        """#1102: a vital is named by its LOINC code first, as C-CDA's are (common.VITALS): "Diastolic blood pressure"
        (8462-4, in mm[Hg]) was a chart beside C-CDA's "Blood pressure, diastolic"."""
        sys_, dia = series(self.data, "Blood pressure, systolic"), series(self.data, "Blood pressure, diastolic")
        self.assertEqual((sys_["pts"][0][1], sys_["unit"], sys_["loinc"]), (128, "mmHg", "8480-6"))
        self.assertEqual((dia["panel"], dia["unit"], dia["pts"][0][5]), ("Vitals", "mmHg", "82"))
        self.assertFalse([s for s in self.data["labs"] if s["name"].lower().endswith("blood pressure")])
        self.assertEqual(self.data["clinicWeights"], [["2025-03-04T09:35:00-06:00", 176.4, "FHIR"]])   # 80 kg in lb

    def test_loose_results_name_no_panel(self):
        """#1102: Observations in no DiagnosticReport are listed as "Lab results", which names no panel: a FHIR LDL
        Cholesterol under it put LDL in a "Lab results" group on Latest and a spreadsheet's HDL Cholesterol (its "Lipid
        Panel") alone under Other. The records put such a lab in the panel another import gives it, else lab-aliases.json's."""
        from server import records
        ldl = series(self.data, "LDL Cholesterol")
        self.assertEqual(ldl["panel"], "")
        self.assertEqual(series(self.data, "Hemoglobin")["panel"], "CBC WITH DIFFERENTIAL", "a report's panel kept")
        self.assertIn("Lab results", [e["title"] for e in self.data["events"] if e["k"] == "labitem"], "the results' own title kept")
        labs = [dict(ldl), {"name": "LDL Cholesterol", "panel": "Lipid Panel"}, {"name": "HDL Cholesterol", "panel": "Lipid Panel"}]
        records._panels(labs)
        self.assertEqual([s["panel"] for s in labs], ["Lipid Panel"] * 3)
        alone = [dict(ldl)]
        records._panels(alone)
        self.assertEqual(alone[0]["panel"], "Lipids", "lab-aliases.json's")

    def test_vitals_in_another_unit(self):
        """A temperature in °C and a height in cm: converted to the unit C-CDA's are in (°F, in), as reported kept with its
        unit, and C-CDA's name, so a FHIR and a C-CDA import of the same test are one chart (#1102)."""
        obs = lambda i, code, text, v, u: {"resource": {"resourceType": "Observation", "id": f"v{i}", "status": "final",  # noqa: E731
            "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "vital-signs"}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": text},
            "effectiveDateTime": "2025-03-04T09:35:00-06:00", "valueQuantity": {"value": v, "unit": u}}}
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(tmp, "b.json"), "w") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [
                obs(1, "8310-5", "Body temperature", 37, "Cel"), obs(2, "8302-2", "Body height", 175, "cm"),
                obs(3, "8867-4", "Heart rate", 72, "/min")]}, f)
        data = fhir.parse({"b.json": os.path.join(tmp, "b.json")})["data"]
        got = {s["name"]: (s["unit"], [p[1] for p in s["pts"]], [p[5] for p in s["pts"]]) for s in data["labs"]}
        self.assertEqual(got, {"Temperature": ("°F", [98.6], ["37 Cel"]), "Height": ("in", [68.9], ["175 cm"]),
                               "Heart rate (clinic)": ("bpm", [72], ["72"])})

    def test_encounters(self):
        v = by_kind(self.data, "visit")
        self.assertEqual(len(v), 1)
        self.assertEqual((v[0]["title"], v[0]["end"]), ("Office visit", "2025-03-04T10:00:00-06:00"))
        d = self.data["details"][v[0]["id"]]
        self.assertEqual((d["who"], d["where"], d["dx"]), ("Dr. Casey Rivera", "Maple Grove Clinic, Suite 200", "Annual physical"))
        self.assertEqual([u["title"] for u in self.data["upcoming"]], ["Follow-up visit"])

    def test_inpatient_encounter_becomes_stay(self):
        (s,) = by_kind(self.data, "stay")
        self.assertEqual((s["t"], s["end"]), ("2025-06-10T21:40:00-05:00", "2025-06-13T14:10:00-05:00"))
        self.assertIn("3 nights", s["sub"])
        self.assertEqual(self.data["details"][s["id"]]["type"], "stay")

    def test_conditions_and_meds(self):
        self.assertEqual([(p["name"], p["status"], p["date"]) for p in self.data["problems"]],
                         [("Hyperlipidemia", "Active", "2024-11-20"), ("Pneumonia", "Resolved", "2025-06-10")])
        (m,) = by_kind(self.data, "med")
        self.assertEqual(m["title"], "Atorvastatin 20 mg tablet")
        self.assertEqual(self.data["details"][m["id"]]["instructions"], "Take 1 tablet by mouth daily")

    def test_a_conditions_code_is_kept(self):
        probs = {p["name"]: p for p in self.data["problems"]}
        self.assertEqual((probs["Hyperlipidemia"]["code"], probs["Hyperlipidemia"]["system"]), ("55822004", "SNOMED CT"))   # (#1831) as C-CDA's keep theirs
        self.assertNotIn("code", probs["Pneumonia"])   # text only

    def test_imaging_and_documents(self):
        (x,) = by_kind(self.data, "imaging")
        self.assertIn("pneumonia", self.data["details"][x["id"]]["report"][0][1])
        docs = {self.data["details"][e["id"]]["url"]: self.data["details"][e["id"]] for e in by_kind(self.data, "document")}
        self.assertEqual(set(docs), {"attachments/chest-xr.pdf", "attachments/discharge-summary.pdf"})
        self.assertEqual(docs["attachments/chest-xr.pdf"], {"type": "file", "url": "attachments/chest-xr.pdf", "ext": "pdf"})

    def test_warnings_name_what_was_skipped(self):
        w = " ".join(self.out["warnings"])
        self.assertIn("social history notes (such as smoking)", w)   # in plain words (#1103)
        self.assertNotIn("Observation (", w)
        self.assertNotIn("base64", w)
        self.assertNotIn("Immunization", w)   # imported since #165, its own kind since #179
        self.assertIn("stored inside the records themselves", w)
        self.assertEqual([e["title"] for e in by_kind(self.data, "immunization")], ["Influenza vaccine"])
        self.assertEqual(by_kind(self.data, "procedure"), [])


class Ndjson(Shape, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = fhir.parse(upload(os.path.join(FIX, "ndjson")))["data"]

    def test_shape(self):
        self.assertDataShape(self.data)

    def test_series_across_days(self):
        g = series(self.data, "Glucose, Blood")
        self.assertEqual([p[1] for p in g["pts"]], [104, 92])   # the entered-in-error 999 is dropped
        self.assertEqual([p[4] for p in g["pts"]], ["H", ""])
        self.assertEqual(len(by_kind(self.data, "lab")), 2)

    def test_comparator_value_is_a_bound(self):
        """A Quantity with a comparator is a value given as a bound, its number kept with it as every other importer
        keeps one (#870: it was text alone, so a bound read back from Sanguity's FHIR export had no number, range or
        flag); one FHIR's comparators don't read as a bound ("ad") stays text."""
        egfr = series(self.data, "eGFR")
        self.assertEqual(([p[:2] + p[4:6] for p in egfr["pts"]], egfr["txt"]), ([["2025-04-09T07:20:00-05:00", 60, "", ">60"]], []))
        o = {"resourceType": "Observation", "id": "b1", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
             "code": {"text": "eGFR"}, "effectiveDateTime": "2025-04-09T07:20:00-05:00", "referenceRange": [{"low": {"value": 90}}]}
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "b.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [
                {"resource": {**o, "id": f"b{i}", "effectiveDateTime": f"2025-04-1{i}T07:20:00-05:00", "valueQuantity": {"value": 60, "comparator": c}}}
                for i, c in enumerate(("<", "<=", ">", "ad"))]}, f)
        got = series(fhir.parse({"b.json": os.path.join(tmp, "b.json")})["data"], "eGFR")
        self.assertEqual(([[p[1], p[4], p[5]] for p in got["pts"]], [t[1] for t in got["txt"]]),
                         ([[60, "L", "<60"], [60, "L", "<=60"], [60, "", ">60"]], ["ad60"]))   # (each against a low of 90)

    def test_more_than_fifty_text_results_of_a_test_are_all_kept(self):   # #1190
        o = {"resourceType": "Observation", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
             "code": {"text": "Urine Ketones"}, "valueString": "Negative"}
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "b.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [
                {"resource": {**o, "id": f"k{i}", "effectiveDateTime": f"2020-{1 + i // 28:02d}-{1 + i % 28:02d}T08:00:00Z"}}
                for i in range(60)]}, f)
        got = series(fhir.parse({"b.json": os.path.join(tmp, "b.json")})["data"], "Urine Ketones")
        self.assertEqual(len(got["txt"]), 60)
        self.assertEqual(got["txt"][0][0][:10], "2020-01-01")

    def test_other_resource_files(self):
        self.assertEqual(self.data["problems"][0]["name"], "Prediabetes")
        self.assertEqual(by_kind(self.data, "med")[0]["title"], "Metformin 500 mg tablet")

    def test_bad_line_is_a_warning(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "Observation.ndjson")
        shutil.copy(os.path.join(FIX, "ndjson", "Observation.ndjson"), p)
        with open(p, "a", encoding="utf-8") as f:
            f.write('{"resourceType": "Observation", "id": \n')
        out = fhir.parse({"Observation.ndjson": p})
        self.assertEqual(series(out["data"], "Glucose, Blood")["n"], 2)
        self.assertTrue(any("1 line" in w for w in out["warnings"]))


class AppleHealthFolder(Shape, unittest.TestCase):
    """A folder of single resources, as Apple Health writes clinical-records/ (DSTU2 fields included)."""

    @classmethod
    def setUpClass(cls):
        cls.data = fhir.parse(upload(os.path.join(FIX, "apple-health")))["data"]

    def test_shape(self):
        self.assertDataShape(self.data)

    def test_contents(self):
        chol = series(self.data, "Total Cholesterol")   # lab-aliases.json's name for it (#1103)
        self.assertEqual(chol["pts"][0][1:5], [212, None, 199, "H"])
        self.assertEqual(chol["loinc"], "2093-3")
        (m,) = by_kind(self.data, "med")
        self.assertEqual((m["title"], self.data["details"][m["id"]]["src"]), ("Amoxicillin 500 mg capsule", "Dr. Jamie Patel"))
        self.assertEqual(self.data["problems"][0]["status"], "Active")
        (s,) = by_kind(self.data, "stay")   # DSTU2 class "inpatient", no discharge time
        self.assertEqual(s["end"], "2024-02-03T23:59:00")

    def test_allergies_immunizations_and_procedures(self):   # #165: every kind Apple's Health Records hold
        out = fhir.parse(upload(os.path.join(FIX, "apple-health")))
        self.assertFalse(any("doesn't import yet" in w for w in out["warnings"]), out["warnings"])
        allergy = next(p for p in self.data["problems"] if p["type"] == "Allergy")
        self.assertEqual((allergy["name"], allergy["date"], allergy["status"]), ("Allergy: Penicillin (Hives, Itching)", "2024-05-20", "Active"))
        procs = {e["title"]: e for e in by_kind(self.data, "procedure")}
        self.assertEqual(sorted(procs), ["Removal of skin lesion"])
        (flu,) = by_kind(self.data, "immunization")   # #179: a kind of its own; not the one not given
        self.assertEqual((flu["title"], flu["sub"], flu["key"]), ("Influenza, seasonal, injectable", "Avery Lin, RN", "fhir:Immunization/L3M4"))
        self.assertEqual(self.data["details"][flu["id"]], {"type": "immunization", "vaccine": "Influenza, seasonal, injectable",
                                                          "site": "Left arm", "lot": "FICT-0042", "performer": "Avery Lin, RN",
                                                          "status": "Completed", "src": "Avery Lin, RN"})
        self.assertEqual((allergy["substance"], allergy["reactions"], allergy["criticality"]), ("Penicillin", ["Hives", "Itching"], "Low"))
        cut = procs["Removal of skin lesion"]
        self.assertEqual((cut["t"], cut["sub"]), ("2024-06-14T10:30:00+00:00", "Dr. Jamie Patel · Harbor View Hospital"))
        self.assertEqual(self.data["details"][cut["id"]]["report"], [["Body site", "Left forearm", 0], ["Notes", "Healed well", 0]])
        self.assertEqual(cut["key"], "fhir:Procedure/N5P6")


class PortalEverything(Shape, unittest.TestCase):
    """#179: a portal's bundle with immunizations, allergies, a procedure, pharmacy fills, appointments and imaging
    studies, each into the kind C-CDA (tests/fixtures/importers/ccda/harbor-view-ccd, the same records), the claims'
    fills or a planned Encounter gives it."""

    @classmethod
    def setUpClass(cls):
        cls.out = fhir.parse(upload(os.path.join(FIX, "portal-everything")))
        cls.data = cls.out["data"]
        from server.importers import ccda
        cls.ccda = ccda.parse(upload(os.path.join(ROOT, "tests", "fixtures", "importers", "ccda", "harbor-view-ccd")))["data"]

    def test_contract(self):
        from server import importers
        self.assertDataShape(self.data)
        self.assertEqual(importers.check(self.out), [])
        self.assertEqual(self.out["warnings"], [])   # every kind in it is read now

    def detail(self, e):
        return self.data["details"][e["id"]]

    def test_immunizations(self):
        flu, hepb = sorted(by_kind(self.data, "immunization"), key=lambda e: e["title"], reverse=True)   # not the one not done
        self.assertEqual(len(by_kind(self.data, "immunization")), 2)
        self.assertEqual((flu["title"], flu["t"], flu["sub"], flu["key"]),
                         ("Influenza vaccine", "2025-10-02T10:15:00-05:00", "Dose 1 · Sam Ortega, RN · Harbor View Clinic", "fhir:Immunization/hv-imm-flu"))
        self.assertEqual(self.detail(flu), {"type": "immunization", "vaccine": "Influenza vaccine", "code": "150", "system": "CVX",
                                            "dose": "1", "amount": "0.5 mL", "route": "Intramuscular", "site": "Left deltoid",
                                            "lot": "FICT-FLU-11", "manufacturer": "Fictional Vaccines Inc.", "performer": "Sam Ortega, RN",
                                            "where": "Harbor View Clinic", "status": "Completed", "src": "Harbor View Clinic"})
        self.assertEqual((hepb["t"], self.detail(hepb)["dose"], self.detail(hepb).get("performer")), ("2025-04-10T12:00:00", "2 of 3", None))
        self.assertEqual(by_kind(self.data, "procedure")[0]["title"], "Colonoscopy")   # immunizations are no procedures (#165 made them so)

    def test_immunizations_take_the_shape_ccda_gives_them(self):
        def shape(data):   # C-CDA writes a person's name "Sam Ortega RN", FHIR's text "Sam Ortega, RN"
            return {e["title"]: (e["k"], e["t"], e["sub"].replace(",", ""),
                                 {k: v.replace(",", "") if k == "performer" else v for k, v in data["details"][e["id"]].items()})
                    for e in by_kind(data, "immunization")}
        fh, cd = shape(self.data), shape(self.ccda)
        self.assertEqual(fh["Influenza vaccine"], cd["Influenza vaccine"])
        # where FHIR gives the series' doses it says "2 of 3"; C-CDA has the dose number alone
        hb = cd["Hepatitis B vaccine"]
        self.assertEqual(fh["Hepatitis B vaccine"], (hb[0], hb[1], "Dose 2 of 3 · Harbor View Clinic", {**hb[3], "dose": "2 of 3"}))

    def test_allergies_as_ccda_reads_them(self):
        by = {p["substance"]: p for p in self.data["problems"] if p["type"] == "Allergy"}
        self.assertEqual(sorted(by), ["Peanuts", "Penicillin G"])   # not the refuted one
        pcn = by["Penicillin G"]
        self.assertEqual({k: v for k, v in pcn.items() if k not in ("key", "src", "date", "ver")},
                         {k: v for k, v in self.ccda["problems"][0].items() if k not in ("key", "src", "date", "ver")})
        self.assertEqual((pcn["name"], pcn["reactions"], pcn["severity"], pcn["criticality"], pcn["status"], pcn["code"], pcn["system"]),
                         ("Allergy: Penicillin G (Hives)", ["Hives"], "Moderate", "High", "Active", "7980", "RxNorm"))
        self.assertEqual(set(pcn), set(self.ccda["problems"][0]))   # (each says whose it is: its server, the C-CDA its custodian, #968)
        self.assertEqual(pcn["ver"], {"server": "https://fhir.harborview.example/r4"})   # (#955: its server, for the file uploaded again)
        self.assertEqual((by["Peanuts"]["reactions"], by["Peanuts"]["severity"]), (["Anaphylaxis", "Rash"], "Severe"))   # the worst reaction's

    def test_pharmacy_fills(self):
        (fill,) = by_kind(self.data, "rx")   # not the cancelled one
        self.assertEqual((fill["title"], fill["sub"], fill["key"]),
                         ("Atorvastatin 20 mg tablet", "Pharmacy fill · Harbor View Pharmacy · 30-day supply", "fhir:MedicationDispense/hv-md-1"))
        self.assertEqual(self.detail(fill), {"type": "med", "instructions": "Take 1 tablet by mouth daily", "status": "Completed",
                                             "src": "Harbor View Pharmacy", "pharmacy": "Harbor View Pharmacy", "daysSupply": 30,
                                             "quantity": "30 tablet", "prescriber": "Dr. Priya Lindqvist", "rxnorm": "617311"})
        from server import medications   # #50: the fill sits under its prescription's medication, with its pharmacy and supply
        (m,) = medications.history(json.loads(json.dumps(self.data)))   # as the app has them: detail ids as text
        self.assertEqual(m["fills"], [{"t": "2025-09-01", "id": fill["id"], "title": "Atorvastatin 20 mg tablet",
                                       "pharmacy": "Harbor View Pharmacy", "supply": 30, "quantity": "30 tablet", "void": None}])

    def test_appointments(self):
        self.assertEqual(self.data["upcoming"], [{"t": "2027-02-12T09:30:00-06:00", "title": "Annual physical", "who": "Dr. Priya Lindqvist",
                                                  "where": "Harbor View Clinic, Building B", "dx": "Yearly check-up", "procs": [],
                                                  "key": "fhir:Appointment/hv-ap-1", "ver": {"server": "https://fhir.harborview.example/r4"}}])   # not the fulfilled or cancelled ones
        # the fields a planned Encounter's and an appointment typed in have (manual_items._upcoming), and its version (#955)
        self.assertEqual(set(self.data["upcoming"][0]) - {"ver"}, {"t", "title", "who", "where", "dx", "procs", "key"})

    def test_imaging_studies(self):
        x = {e["title"]: e for e in by_kind(self.data, "imaging")}
        self.assertEqual(sorted(x), ["Chest X-ray, 2 views", "Knee X-ray, 3 views"])   # the chest study is its report's, once
        knee = x["Knee X-ray, 3 views"]
        self.assertEqual((knee["sub"], knee["key"]), ("Dr. Priya Lindqvist · Harbor View Clinic, Building B", "fhir:ImagingStudy/hv-is-knee"))
        self.assertEqual(self.detail(knee)["report"], [["Modality", "X-ray", 0], ["Body site", "Knee", 0], ["Series", "1", 0], ["Images", "3", 0]])

    def test_keys_stable_and_unique(self):
        again = fhir.parse(upload(os.path.join(FIX, "portal-everything")))["data"]
        self.assertEqual(keys(again), keys(self.data))
        ks = [e["key"] for e in self.data["events"]]
        self.assertEqual(len(ks), len(set(ks)))


class ConditionCodes(unittest.TestCase):
    """(#1831) A Condition keeps one code, as C-CDA's problems keep theirs, for the condition presets to read first:
    ICD-10-CM's, else WHO ICD-10's, else SNOMED CT's, by URL or OID; another system's, or none, keeps none."""

    def test_icd_10_cm_first_then_icd_10_then_snomed_ct(self):
        imo = {"system": "http://www.imohealth.com/codes", "code": "123"}
        codes = {"c1": {"coding": [imo, {"system": "http://snomed.info/sct", "code": "44054006"},
                                   {"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "E11.9"}], "text": "Type 2 diabetes (fictional)"},
                 "c2": {"coding": [{"system": "http://snomed.info/sct/", "code": "38341003"}], "text": "Hypertension (fictional)"},
                 "c3": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10", "code": "J45"}], "text": "Asthma (fictional)"},
                 "c4": {"coding": [imo], "text": "Something coded elsewhere (fictional)"},
                 "c5": {"text": "Typed in (fictional)"},
                 "c6": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "  "}, {"system": "http://snomed.info/sct", "code": "84114007"}],
                        "text": "Heart failure (fictional)"},
                 "c7": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": ["E11"]}, {"system": ["x"], "code": "1"}, "E11", None],
                        "text": "Odd codings (fictional)"},
                 # the systems' OIDs, as older servers write them
                 "c8": {"coding": [{"system": "urn:oid:2.16.840.1.113883.6.96", "code": "40930008"},
                                   {"system": "urn:oid:2.16.840.1.113883.6.90", "code": "E03.9"}], "text": "Hypothyroidism (fictional)"},
                 "c9": {"coding": [{"system": "urn:oid:2.16.840.1.113883.6.3", "code": "E66.9"}], "text": "Obesity (fictional)"},
                 "c10": {"coding": [{"system": "urn:oid:2.16.840.1.113883.6.96", "code": "396275006"}], "text": "Osteoarthritis (fictional)"}}
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "b.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [
                {"resource": {"resourceType": "Condition", "id": i, "clinicalStatus": {"coding": [{"code": "active"}]}, "code": cc}}
                for i, cc in codes.items()]}, f)
        got = {p["name"]: (p.get("code"), p.get("system")) for p in fhir.parse({"b.json": os.path.join(tmp, "b.json")})["data"]["problems"]}
        self.assertEqual(got, {"Type 2 diabetes (fictional)": ("E11.9", "ICD-10-CM"), "Hypertension (fictional)": ("38341003", "SNOMED CT"),
                               "Asthma (fictional)": ("J45", "ICD-10"), "Something coded elsewhere (fictional)": (None, None),
                               "Typed in (fictional)": (None, None), "Heart failure (fictional)": ("84114007", "SNOMED CT"),
                               "Odd codings (fictional)": (None, None), "Hypothyroidism (fictional)": ("E03.9", "ICD-10-CM"),
                               "Obesity (fictional)": ("E66.9", "ICD-10"), "Osteoarthritis (fictional)": ("396275006", "SNOMED CT")})


class BodyWeights(unittest.TestCase):
    def test_a_weight_is_in_pounds_by_its_unit_and_one_not_known_is_said(self):
        """Any unit but kg and g was taken for pounds: 70 "kgs" was 70 lb, 120 ounces 120 lb."""
        tmp = tempfile.mkdtemp(prefix="sanguity-weights-")
        self.addCleanup(shutil.rmtree, tmp, True)
        given = [{"value": 80, "code": "kg"}, {"value": 70, "unit": "kgs"}, {"value": 120, "code": "[oz_av]"}, {"value": 150, "code": "[lb_av]"},
                 {"value": 151}, {"value": 9, "unit": "firkin"}]
        obs = [{"resource": {"resourceType": "Observation", "id": f"w{i}", "status": "final", "category": [{"coding": [{"code": "vital-signs"}]}],
                             "code": {"coding": [{"system": "http://loinc.org", "code": "29463-7"}]}, "effectiveDateTime": f"2026-03-0{i + 1}T08:00:00Z",
                             "valueQuantity": q}} for i, q in enumerate(given)]
        with open(os.path.join(tmp, "b.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": obs}, f)
        out = fhir.parse(upload(tmp))
        self.assertEqual([w[1] for w in out["data"]["clinicWeights"]], [176.4, 154.3, 7.5, 150, 151])
        self.assertEqual(out["warnings"], ["1 reading in a unit Sanguity doesn't know was left out: weight (firkin)."])


class HealthCard(unittest.TestCase):
    """#179: a SMART Health Card's vaccination bundle (tests/shl_server.vaccination_bundle): no ids, only CVX codes,
    a display for who gave it. Each dose is an immunization of its own, keyed by its day and code, the same on every
    import."""

    def parse(self):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import shl_server
        tmp = tempfile.mkdtemp(prefix="sanguity-shc-")
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "card.json"), "w", encoding="utf-8") as f:
            json.dump(shl_server.vaccination_bundle(), f)
        return fhir.parse(upload(tmp))

    def test_doses(self):
        out = self.parse()
        from server import importers
        self.assertEqual(importers.check(out), [])
        imms = by_kind(out["data"], "immunization")
        self.assertEqual([(e["t"], e["title"], e["sub"]) for e in imms],
                         [("2025-01-15T12:00:00", "COVID-19 vaccine", "Fictional County Health Department"),
                          ("2025-02-12T12:00:00", "COVID-19 vaccine", "Fictional County Health Department")])
        self.assertEqual(out["data"]["details"][imms[0]["id"]],
                         {"type": "immunization", "vaccine": "COVID-19 vaccine", "code": "207", "system": "CVX", "lot": "FICT-0001",
                          "performer": "Fictional County Health Department", "status": "Completed",
                          "src": "Fictional County Health Department"})
        self.assertTrue(all(e["key"].startswith("fhir:h:") for e in imms) and imms[0]["key"] != imms[1]["key"])
        self.assertEqual([e["key"] for e in by_kind(self.parse()["data"], "immunization")], [e["key"] for e in imms])


# (#1954) urine tests as labs such as Quest and LabCorp name them, bare, beside blood tests: (name, LOINC code, value, unit)
UNLISTED = [("Potassium", "2829-0", 60, "mmol/d"), ("Glucose", "2350-7", 100, "mg/dL"), ("Glucose", "2350-7", "Negative", None),
            ("Creatinine", "2161-8", 120, "mg/dL"), ("Creatinine", "2160-0", 0.9, "mg/dL"), ("Glucose", "2345-7", 92, "mg/dL"),
            ("Gluc Ser/Pl", "2345-7", 95, "mg/dL"), ("Potassium", None, 4.1, "mmol/L"), ("Microalbumin", "14957-5", 12, "mg/L")]
# what each importer makes of them: {series: ([values], [text results], its code)}
UNLISTED_SERIES = {"Potassium (LOINC 2829-0)": ([60], [], "2829-0"), "Glucose (LOINC 2350-7)": ([100], ["Negative"], "2350-7"),
                   "Creatinine (LOINC 2161-8)": ([120], [], "2161-8"), "Creatinine": ([0.9], [], "2160-0"),
                   "Glucose, Blood": ([92, 95], [], "2345-7"), "Potassium, Blood": ([4.1], [], None), "Microalbumin": ([12], [], "14957-5")}
# two spellings or letter cases of a lab the list knows, under one code it doesn't: one series, the lab's own name and
# the code. "Glucose, Blood" is shown "Glucose", so its name is "Glucose (LOINC 5792-7)"
SPELLINGS = [("Creatinine", "2161-8", 120, "mg/dL"), ("CREATININE", "2161-8", 118, "mg/dL"), ("HGB", "20509-6", 13.1, "g/dL"),
             ("Hemoglobin", "20509-6", 13.4, "g/dL"), ("Glucose", "5792-7", 100, "mg/dL"), ("GLUCOSE", "5792-7", 250, "mg/dL")]
SPELLINGS_SERIES = {"Creatinine (LOINC 2161-8)": ([118, 120], [], "2161-8"), "Hemoglobin (LOINC 20509-6)": ([13.1, 13.4], [], "20509-6"),
                    "Glucose (LOINC 5792-7)": ([100, 250], [], "5792-7")}


class UnlistedCodes(unittest.TestCase):
    """#1954: a lab whose LOINC code lab-aliases.json doesn't list is never named or charted as the list's lab of its
    name. A 24-hour urine potassium (2829-0) named "Potassium" was "Potassium, Blood", a urine glucose (2350-7) and its
    "Negative" were "Glucose, Blood", and a urine creatinine (2161-8) named "Creatinine" went into the blood
    creatinine's series: 0.9 and 120 mg/dL on one chart. A name the list knows is told apart by its code; one it doesn't
    stays as reported. A code the list knows still names its lab, whatever the name, and a lab without a code is still
    found by its name."""

    def parse(self, obs):
        tmp = tempfile.mkdtemp(prefix="sanguity-1954-")
        self.addCleanup(shutil.rmtree, tmp, True)
        entries = []
        for i, (name, code, value, unit) in enumerate(obs):
            o = {"resourceType": "Observation", "id": f"u{i}", "status": "final",
                 "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}],
                 "code": {"text": name, "coding": [{"system": "http://loinc.org", "code": c} for c in (code if isinstance(code, tuple) else [code] if code else [])]},
                 "effectiveDateTime": f"2026-03-0{1 + i % 3}T08:00:00Z"}
            o.update({"valueString": value} if isinstance(value, str) else {"valueQuantity": {"value": value, "unit": unit}})
            entries.append({"resource": o})
        with open(os.path.join(tmp, "b.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": entries}, f)
        return fhir.parse({"b.json": os.path.join(tmp, "b.json")})

    def test_a_urine_test_is_never_the_blood_test_of_its_name(self):
        out = self.parse(UNLISTED)
        from server import importers
        self.assertEqual(importers.check(out), [])
        got = {s["name"]: (sorted(p[1] for p in s["pts"]), [t[1] for t in s["txt"]], s.get("loinc")) for s in out["data"]["labs"]}
        self.assertEqual(got, UNLISTED_SERIES)

    def test_spellings_of_a_listed_lab_under_one_code_are_one_series(self):
        """Two spellings were two series of one key, and the whole upload was refused."""
        out = self.parse(SPELLINGS)
        from server import importers
        self.assertEqual(importers.check(out), [])
        got = {s["name"]: (sorted(p[1] for p in s["pts"]), [t[1] for t in s["txt"]], s.get("loinc")) for s in out["data"]["labs"]}
        self.assertEqual(got, SPELLINGS_SERIES)

    def test_of_several_loinc_codings_one_the_list_knows_names_it(self):
        """A result with two LOINC codings is named by one lab-aliases.json lists, then by the first; its code (and so
        its key) is the first, as before."""
        labs = self.parse([("Hemoglobin", ("20509-6", "718-7"), 13.1, "g/dL"), ("HGB", ("718-7", "20509-6"), 13.4, "g/dL"),
                           ("Creatinine", ("2161-8", "99999-9"), 120, "mg/dL")])["data"]["labs"]
        self.assertEqual(sorted((s["name"], s["loinc"], s["key"], sorted(p[1] for p in s["pts"])) for s in labs), [
            ("Creatinine (LOINC 2161-8)", "2161-8", "loinc:2161-8", [120]), ("Hemoglobin", "20509-6", "loinc:20509-6", [13.1, 13.4])])

    def test_a_name_read_as_reported_stays_as_it_is(self):   # (#1337)
        from server.importers import common
        with common.as_reported(["Potassium"]):
            labs = self.parse([("Potassium", "2829-0", 60, "mmol/d")])["data"]["labs"]
        self.assertEqual([s["name"] for s in labs], ["Potassium"])


def keys(data):
    return {"events": sorted((e["k"], e["key"]) for e in data["events"]),
            "labs": sorted((s["name"], s.get("key")) for s in data["labs"]),
            "problems": sorted(p["key"] for p in data["problems"]),
            "upcoming": sorted(u["key"] for u in data["upcoming"])}


class Keys(unittest.TestCase):
    """Stable source keys (contract amendment to #18): same input, same keys, whatever the file layout."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sanguity-fhir-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bundle = fhir.parse(upload(os.path.join(FIX, "bundle")))["data"]

    def bundle_as_ndjson(self):
        """The bundle fixture rewritten as a bulk export: one NDJSON file per type, references as Type/id."""
        with open(os.path.join(FIX, "bundle", "patient-everything.json"), encoding="utf-8") as f:
            entries = json.load(f)["entry"]
        refs = {e["fullUrl"]: f"{e['resource']['resourceType']}/{e['resource']['id']}" for e in entries}
        by_type = {}
        for e in entries:
            text = json.dumps(e["resource"])
            for full, rel in refs.items():
                text = text.replace(f'"{full}"', f'"{rel}"')
            by_type.setdefault(e["resource"]["resourceType"], []).append(text)
        for rt, lines in by_type.items():
            with open(os.path.join(self.tmp, f"{rt}.ndjson"), "w", encoding="utf-8") as f:
                f.write("\n".join(reversed(lines)) + "\n")   # a different order must not change the keys
        shutil.copytree(os.path.join(FIX, "bundle", "attachments"), os.path.join(self.tmp, "attachments"))
        return upload(self.tmp)

    def test_every_event_has_a_unique_key(self):
        ks = [e.get("key") for e in self.bundle["events"]]
        self.assertTrue(all(ks), self.bundle["events"])
        self.assertEqual(len(ks), len(set(ks)))

    def test_key_forms(self):
        ev = {e["k"]: e["key"] for e in self.bundle["events"]}
        self.assertEqual(ev["visit"], "fhir:Encounter/enc-1")
        self.assertEqual(ev["stay"], "fhir:Encounter/enc-2")
        self.assertEqual(ev["med"], "fhir:MedicationRequest/med-1")
        self.assertEqual(ev["lab"], "fhir:labday:2025-03-04")
        self.assertEqual(ev["imaging"], "fhir:DiagnosticReport/dr-xr")
        items = {e["key"] for e in by_kind(self.bundle, "labitem")}
        self.assertEqual(items, {"fhir:DiagnosticReport/dr-cbc", "fhir:labitem:2025-03-04"})
        docs = {e["key"] for e in by_kind(self.bundle, "document")}
        self.assertEqual(docs, {"fhir:DocumentReference/doc-1", "fhir:DiagnosticReport/dr-xr#presentedForm/1"})
        self.assertEqual(series(self.bundle, "Hemoglobin")["key"], "loinc:718-7")
        self.assertEqual(self.bundle["problems"][0]["key"], "fhir:Condition/cond-1")

    def test_same_input_twice_same_keys(self):
        again = fhir.parse(upload(os.path.join(FIX, "bundle")))["data"]
        self.assertEqual(keys(again), keys(self.bundle))
        self.assertEqual(again, self.bundle)   # and the same records: nothing depends on the clock

    def test_registry_accepts_every_fixture(self):
        from server import importers as reg
        for d in ("bundle", "ndjson", "apple-health", "two-units", "blue-button"):
            with self.subTest(d):
                files = reg.files_in(os.path.join(FIX, d))
                self.assertEqual(reg.match(files)["importer"].NAME, "fhir")
                self.assertEqual(reg.check(fhir.parse(files), files), [])

    def test_document_not_in_upload_keeps_its_entry(self):
        doc = {"resourceType": "DocumentReference", "id": "d9", "status": "current", "date": "2025-02-01",
               "type": {"text": "Visit note"},
               "content": [{"attachment": {"contentType": "application/pdf", "url": "notes/visit.pdf"}},
                           {"attachment": {"contentType": "application/pdf", "url": "https://fhir.example.org/Binary/77"}}]}
        p = os.path.join(self.tmp, "DocumentReference-d9.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        out = fhir.parse({"DocumentReference-d9.json": p})
        docs = {e["key"]: out["data"]["details"][e["id"]] for e in by_kind(out["data"], "document")}
        self.assertEqual(docs, {"fhir:DocumentReference/d9": {"type": "file", "url": None, "ext": "pdf"},
                                "fhir:DocumentReference/d9#content/2": {"type": "file", "url": None, "ext": "pdf"}})
        w = " ".join(out["warnings"])
        self.assertIn("isn't in the upload", w)
        self.assertIn("web address", w)

    def test_bundle_and_ndjson_give_same_keys(self):
        nd = fhir.parse(self.bundle_as_ndjson())["data"]
        self.assertEqual(keys(nd), keys(self.bundle))

    def test_series_keys_unique_when_one_code_has_two_units(self):
        labs = fhir.parse(upload(os.path.join(FIX, "two-units")))["data"]["labs"]
        ks = [s["key"] for s in labs]
        self.assertEqual(len(ks), len(set(ks)))
        self.assertEqual(sorted(ks), ["loinc:2160-0", "loinc:2345-7|mg/dL", "loinc:2345-7|mmol/L"])
        self.assertEqual(series({"labs": labs}, "Glucose, Blood (mmol/L)")["pts"][0][1], 5.4)
        for d in ("bundle", "ndjson", "apple-health"):   # no split: plain keys, still unique
            ks = [s["key"] for s in fhir.parse(upload(os.path.join(FIX, d)))["data"]["labs"] if "key" in s]
            self.assertEqual(len(ks), len(set(ks)), d)
            self.assertFalse(any("|" in k for k in ks if k.startswith("loinc:")), d)

    def test_case_only_names_under_one_code_and_unit_fold(self):
        """(#1962) An unlisted lab name in two letter cases under one code and unit collided after key disambiguation
        and refused the whole file. It folds into one series; different units, codes or names stay separate."""
        from server import importers
        from server.importers import common
        self.assertIsNone(common.canonical_lab(name="Quixotin"))
        self.assertIsNone(common.canonical_lab(name="Zebrin"))

        def obs(i, name, system, code, value, unit, day):
            o = {"resourceType": "Observation", "id": f"c{i}", "status": "final",
                 "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}],
                 "code": {"text": name, "coding": [{"system": system, "code": code}]},
                 "effectiveDateTime": f"2026-03-0{day}T08:00:00Z"}
            o.update({"valueString": value} if isinstance(value, str) else {"valueQuantity": {"value": value, "unit": unit}})
            return {"resource": o}

        loinc = fhir.LOINC
        entries = [
            obs(1, "Quixotin", loinc, "99999-9", 12.0, "ng/mL", 1),
            obs(2, "QUIXOTIN", loinc, "99999-9", 15.0, "ng/mL", 2),
            obs(3, "QUIXOTIN", loinc, "99999-9", "Trace", None, 3),
            obs(4, "QUIXOTIN", loinc, "99999-9", 0.02, "ug/L", 4),
            obs(5, "Othertin", loinc, "88888-8", 3.0, "mg/dL", 1),
            obs(6, "OTHERTIN", loinc, "77777-7", 4.0, "mg/dL", 2),
            obs(7, "Novelin", loinc, "66666-6", 5.0, "U/L", 1),
            obs(8, "Altname", loinc, "66666-6", 6.0, "U/L", 2),
            obs(9, "Zebrin", "http://example.org/lab", "Z-1", 7.0, "mg/L", 1),
            obs(10, "ZEBRIN", "http://example.org/lab", "Z-1", 8.0, "mg/L", 2),
        ]
        p = os.path.join(self.tmp, "case.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": entries}, f)
        out = fhir.parse({"case.json": p})
        self.assertEqual(importers.check(out), [])
        by_key = {s["key"]: s for s in out["data"]["labs"]}
        self.assertEqual(sorted(by_key), [
            "fhir:http://example.org/lab|Z-1",
            "loinc:66666-6|U/L|altname",
            "loinc:66666-6|U/L|novelin",
            "loinc:77777-7",
            "loinc:88888-8",
            "loinc:99999-9|ng/mL",
            "loinc:99999-9|ug/L",
        ])
        self.assertEqual([pt[1] for pt in by_key["loinc:99999-9|ng/mL"]["pts"]], [12.0, 15.0])
        self.assertEqual([t[1] for t in by_key["loinc:99999-9|ng/mL"]["txt"]], ["Trace"])
        self.assertEqual([pt[1] for pt in by_key["loinc:99999-9|ug/L"]["pts"]], [0.02])
        self.assertEqual([pt[1] for pt in by_key["fhir:http://example.org/lab|Z-1"]["pts"]], [7.0, 8.0])

    def test_resource_without_id(self):
        obs = {"resourceType": "Observation", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
               "code": {"coding": [{"system": "http://loinc.org", "code": "2345-7"}]},
               "effectiveDateTime": "2025-01-08T07:15:00-06:00", "valueQuantity": {"value": 104, "unit": "mg/dL"}}
        k = fhir.resource_key(obs)
        self.assertRegex(k, r"^fhir:h:[0-9a-f]{16}$")
        self.assertEqual(k, fhir.resource_key(json.loads(json.dumps(obs))))
        self.assertNotEqual(k, fhir.resource_key(dict(obs, valueQuantity={"value": 105, "unit": "mg/dL"})))
        ident = dict(obs, identifier=[{"system": "urn:example:lab", "value": "A-17"}])
        self.assertEqual(fhir.resource_key(ident), "fhir:Observation?identifier=urn:example:lab|A-17")

    def test_mixed_servers_qualify_keys(self):
        bundle = {"resourceType": "Bundle", "entry": [
            {"fullUrl": f"https://{host}.example.org/fhir/Encounter/1",
             "resource": {"resourceType": "Encounter", "id": "1", "status": "finished", "class": {"code": "AMB"},
                          "period": {"start": f"2025-0{n}-01T09:00:00Z"}}}
            for n, host in ((1, "one"), (2, "two"))]}
        p = os.path.join(self.tmp, "mixed.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(bundle, f)
        ks = sorted(e["key"] for e in fhir.parse({"mixed.json": p})["data"]["events"])
        self.assertEqual(ks, ["fhir:https://one.example.org/fhir|Encounter/1", "fhir:https://two.example.org/fhir|Encounter/1"])

    def test_a_server_stamping_meta_source_per_write_is_one_server(self):   # #1022
        """HAPI FHIR stamps meta.source "<base>#<request id>" (or "#<request id>" alone) on each write: a server is named
        by the part before "#" (else its fullUrl's base), so its records aren't taken for many servers' (keys naming
        each request), nor a record it changes for another source's."""
        def parse(stamps, full="https://ehr.example.org/fhir"):
            bundle = {"resourceType": "Bundle", "entry": [
                {**({"fullUrl": f"{full}/Encounter/{n}"} if full else {}),
                 "resource": {"resourceType": "Encounter", "id": str(n), "status": "finished", "class": {"code": "AMB"},
                              "meta": {"source": src}, "period": {"start": f"2025-0{n}-01T09:00:00Z"}}}
                for n, src in enumerate(stamps, 1)]}
            p = os.path.join(self.tmp, "stamped.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(bundle, f)
            return sorted((e["key"], (e.get("ver") or {}).get("server")) for e in fhir.parse({"stamped.json": p})["data"]["events"])
        self.assertEqual(parse(["#req-1", "#req-2"]), [("fhir:Encounter/1", "https://ehr.example.org/fhir"),
                                                        ("fhir:Encounter/2", "https://ehr.example.org/fhir")])
        self.assertEqual(parse(["https://ehr.example.org/fhir#a1", "https://ehr.example.org/fhir#b2"], full=None),
                         [("fhir:Encounter/1", "https://ehr.example.org/fhir"), ("fhir:Encounter/2", "https://ehr.example.org/fhir")])
        self.assertEqual(parse(["urn:example:one#a", "urn:example:two#b"]), [("fhir:urn:example:one|Encounter/1", "urn:example:one"),
                                                                             ("fhir:urn:example:two|Encounter/2", "urn:example:two")])


class Flags(unittest.TestCase):
    def test_a_flag_that_says_no_way_is_kept(self):
        """#817: a report's own flag comes first. An interpretation that says no way (HL7's "A" or "AA", or only its
        words, "Abnormal") is placed by the range where it can be, and kept as "A" where it can't (a value inside its
        range, or with none, or a text result), on the point and the row; before, the range alone said it ("A" has no
        slot in the H/L flags, it said), so it was kept with none, and a FHIR export's "A" was lost on its way back in.
        "N" says neither: the range alone."""
        v3 = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"

        def obs(i, name, value, interp, lo=None, hi=None):
            o = {"resourceType": "Observation", "id": f"f{i}", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                 "code": {"text": name}, "effectiveDateTime": "2025-03-04T09:45:00-06:00"}
            o.update({"valueQuantity": {"value": value, "unit": "%"}} if isinstance(value, (int, float)) else {"valueString": value})
            if lo is not None:
                o["referenceRange"] = [{"low": {"value": lo}, "high": {"value": hi}}]
            if interp:
                o["interpretation"] = [interp]
            return {"resource": o}
        code = lambda c, words=None: {"coding": [{"system": v3, "code": c, **({"display": words} if words else {})}]}
        entries = [obs(0, "RDW", 13.1, code("A", "Abnormal"), 11, 15), obs(1, "MCH", 35, code("A"), 27, 33),
                   obs(2, "MCV", 70, code("AA", "Critical abnormal"), 80, 100), obs(3, "Fibrinogen", 300, code("A")),
                   obs(4, "Neutrophils", 58, {"text": "Abnormal"}, 40, 74), obs(5, "MPV", 9.9, code("N", "Normal"), 7.5, 12.5),
                   obs(6, "Eosinophils", 9, code("N"), 0, 6), obs(7, "Basophils", 1, None, 0, 2),
                   obs(8, "Urine culture", "Positive", code("A"))]
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "flags.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": entries}, f)
        d = fhir.parse({"flags.json": os.path.join(tmp, "flags.json")})["data"]
        self.assertEqual({s["name"]: s["pts"][0][4] for s in d["labs"] if s["pts"]},
                         {"RDW": "A", "MCH": "H", "MCV": "LL", "Fibrinogen": "A", "Neutrophils": "A", "MPV": "", "Eosinophils": "H",   # (owner OK 2026-12-24)
                          "Basophils": ""})
        self.assertEqual({r[0]: r[4] for e in d["details"].values() if e.get("type") == "result" for r in e.get("rows") or []},
                         {"RDW": "A", "MCH": "H", "MCV": "LL", "Fibrinogen": "A", "Neutrophils": "A", "MPV": "", "Eosinophils": "H",   # (owner OK 2026-12-24)
                          "Basophils": "", "Urine culture": "A"})


    def test_positive_and_detected_are_a_text_results_text(self):
        """#842: HL7's interpretation codes POS (positive) and DET (detected) on a result with no value of its own were
        dropped (report_flag doesn't read them), so the result had no text at all. They're kept as its text, "Positive"
        or "Detected", in the row and the series' text results, and set no flag (a positive pregnancy test isn't
        abnormal): only the report's own H, L or A flag does. A result's own text or number is kept as it is."""
        v3 = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
        code = lambda *cs: {"coding": [{"system": v3, "code": c} for c in cs]}

        def obs(i, name, interp, value=None):
            o = {"resourceType": "Observation", "id": f"p{i}", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                 "code": {"text": name}, "effectiveDateTime": "2025-03-04T09:45:00-06:00", "interpretation": interp}
            if isinstance(value, str):
                o["valueString"] = value
            elif value is not None:
                o["valueQuantity"] = {"value": value, "unit": "mg/L"}
            return {"resource": o}
        entries = [obs(0, "hCG, Urine", [code("POS")]), obs(1, "SARS-CoV-2 RNA", [code("DET")]),
                   obs(2, "Strep A Antigen", [code("POS"), code("A")]), obs(3, "RPR", [code("POS")], "Reactive"),
                   obs(4, "CRP", [code("POS")], 3.1), obs(5, "Influenza A RNA", [code("N")]),
                   obs(6, "Influenza B RNA", code("A", "DET"))]   # (one concept, DSTU2's shape)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "text.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": entries}, f)
        d = fhir.parse({"text.json": os.path.join(tmp, "text.json")})["data"]
        self.assertEqual({r[0]: [r[1], r[4]] for e in d["details"].values() if e.get("type") == "result" for r in e.get("rows") or []},
                         {"hCG, Urine": ["Positive", ""], "SARS-CoV-2 RNA": ["Detected", ""], "Strep A Antigen": ["Positive", "A"],
                          "RPR": ["Reactive", ""], "CRP": ["3.1", ""], "Influenza A RNA": ["", ""], "Influenza B RNA": ["Detected", "A"]})
        self.assertEqual({s["name"]: [t for _, t in s["txt"]] for s in d["labs"] if s["txt"]},
                         {"hCG, Urine": ["Positive"], "SARS-CoV-2 RNA": ["Detected"], "Strep A Antigen": ["Positive"], "RPR": ["Reactive"],
                          "Influenza B RNA": ["Detected"]})
        self.assertEqual([p[4] for s in d["labs"] for p in s["pts"]], [""])   # the CRP's: no flag from POS


class ImpossibleDates(unittest.TestCase):
    """#1360: an Observation dated 2026-02-30 was kept as written, and the browser read it as Mar 2 ("Mar 2, 2026 HDL
    Cholesterol 55 mg/dL", no warning). A date that isn't on the calendar is refused with a warning, never moved."""
    BAD = ["2026-02-30", "2026-02-29", "2025-04-31", "2025-13-01", "2025-00-10", "2025-06-00", "2025-13",
           "2026-02-30T08:00:00Z", "2025-03-04T25:00:00-06:00", "2025-03-04T09:61:00Z"]
    GOOD = ["2024-02-29", "2025-12-31", "2025-03", "2025-03-04T23:59:60Z", "2025-03-04T09:45:00-06:00"]

    def parse(self, when, alone=False):
        """A bundle of HDL dated when, and (unless alone) an LDL on a real day."""
        obs = lambda i, name, t: {"resource": {   # noqa: E731
            "resourceType": "Observation", "id": i, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
            "code": {"text": name}, "effectiveDateTime": t, "valueQuantity": {"value": 55, "unit": "mg/dL"}}}
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "b.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection",
                       "entry": [obs("hdl", "HDL Cholesterol", when)] + ([] if alone else [obs("ldl", "LDL Cholesterol", "2025-01-10")])}, f)
        return fhir.parse({"b.json": p})

    def test_a_medication_with_no_date_is_said(self):
        """One with no date at all was dropped without a word: it's named, with what to do, unless another record of it has a
        date. Not one entered in error, nor one whose date isn't on the calendar, which has a note of its own."""
        def out(*meds):
            tmp = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, tmp, True)
            p = os.path.join(tmp, "b.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": {"resourceType": "MedicationStatement", "id": f"m{i}", "status": "active",
                           "medicationCodeableConcept": {"text": name}, **more}} for i, (name, more) in enumerate(meds)]}, f)
            r = fhir.parse({"b.json": p})
            return [e["title"] for e in by_kind(r["data"], "med")], r["warnings"]
        dated = ("Fictorin 5 mg", {"effectiveDateTime": "2025-01-10"})
        self.assertEqual(out(dated, ("Placebex 10 mg", {}), ("Examplo 1 mg", {"status": "entered-in-error"}), ("Fictorin 5 mg", {})),
                         (["Fictorin 5 mg"], ["The medication records: left out Placebex 10 mg: it has no start date. Add it under Medications, "
                                              "with the date it was started, to keep it."]))
        self.assertIn(" and 5 more: they have no start date.", out(dated, *((f"Placebex {n} mg", {}) for n in range(25)))[1][0])
        for bad in ("2025-02-30", "2025-13", "2025-02-30T08:00:00Z"):
            got, notes = out(dated, ("Placebex 10 mg", {"effectiveDateTime": bad}))
            self.assertEqual((got, len(notes), "exist on the calendar" in notes[0]), (["Fictorin 5 mg"], 1, True), bad)
        # one that has a date Sanguity can't read is said as that (it was dropped without a word)
        for bad in ("Unknown", "03/16/2025", "20250316", "2025-3-6", "Mar 16, 2025", 20250316, {"x": 1}):
            self.assertEqual(out(dated, ("Placebex 10 mg", {"effectiveDateTime": bad}), ("Fictorin 5 mg", {"effectiveDateTime": bad})),
                             (["Fictorin 5 mg"], ["The medication records: left out Placebex 10 mg: it has no start date Sanguity can read. Add it under Medications, "
                                                  "with the date it was started, to keep it."]), bad)
        self.assertEqual([" can read" in n for n in out(dated, ("Placebex 10 mg", {}), ("Examplo 1 mg", {"effectiveDateTime": "Unknown"}), ("Blankol 1 mg", {"effectiveDateTime": " "}))[1]], [False, True])

    def test_iso_refuses_what_isnt_on_the_calendar(self):
        for s in self.BAD:
            self.assertIsNone(fhir.iso(s), s)
        for s in self.GOOD:
            self.assertTrue(fhir.iso(s), s)
        self.assertEqual(fhir.iso("2024-02-29"), "2024-02-29T12:00:00")

    def test_never_raises_never_moved_a_warning_instead(self):
        """Property-style: each impossible date, parsed twice, gives the same, dates nothing and says so in a warning
        (alone in the upload, in the plain refusal, never an exception of another kind); each real one gives its result
        and no such warning."""
        for when in self.BAD:
            a, b = self.parse(when), self.parse(when)
            self.assertEqual(a, b, when)
            self.assertEqual([(s["name"], p[0][:10]) for s in a["data"]["labs"] for p in s["pts"]],
                             [("LDL Cholesterol", "2025-01-10")], when)
            self.assertEqual({e["t"][:10] for e in a["data"]["events"]}, {"2025-01-10"}, when)
            said = [w for w in a["warnings"] if "exist on the calendar" in w]
            self.assertEqual(len(said), 1, (when, a["warnings"]))
            self.assertIn("1 date in the upload doesn't exist on the calendar", said[0])
            with self.assertRaises(ValueError) as cm:   # alone: refused, and the refusal says why
                self.parse(when, alone=True)
            self.assertIn("doesn't exist on the calendar", str(cm.exception))
        for when in self.GOOD:
            out = self.parse(when)
            self.assertEqual(sorted(len(s["pts"]) for s in out["data"]["labs"]), [1, 1], when)
            self.assertFalse(any("calendar" in w for w in out["warnings"]), when)

    def parse_report(self, when, alone=False, conclusion=None, dated=True):
        """A DiagnosticReport on a real day (dated=False: none of its own) whose member HDL is dated when (None: no
        date), and (unless alone) an LDL member; with a conclusion if given."""
        obs = lambda i, name, t: {"fullUrl": f"urn:uuid:{i}", "resource": {   # noqa: E731
            "resourceType": "Observation", "id": i, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
            "code": {"text": name}, "valueQuantity": {"value": 55, "unit": "mg/dL"}, **({"effectiveDateTime": t} if t else {})}}
        members = [("hdl", "HDL Cholesterol", when)] + ([] if alone else [("ldl", "LDL Cholesterol", "2025-03-04T09:45:00-06:00")])
        rep = {"fullUrl": "urn:uuid:rep", "resource": {"resourceType": "DiagnosticReport", "id": "rep", "status": "final",
               "code": {"text": "Lipids"}, **({"effectiveDateTime": "2025-03-04T09:45:00-06:00"} if dated else {}),
               **({"conclusion": conclusion} if conclusion else {}),
               "result": [{"reference": f"urn:uuid:{m[0]}"} for m in members]}}
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "b.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [rep] + [obs(*m) for m in members]}, f)
        return fhir.parse({"b.json": p})

    def test_a_report_members_date_is_left_out_never_saved_undated(self):
        """(review of #1360) a DiagnosticReport's member Observation dated 2025-02-30 is left out with the warning, not
        saved with no date (nor reported by the import review as dated after today); one with no date takes the report's."""
        from server.importers import ahead_of_today
        for when in self.BAD:
            a, b = self.parse_report(when), self.parse_report(when)
            self.assertEqual(a, b, when)
            self.assertEqual([(s["name"], p[0][:10]) for s in a["data"]["labs"] for p in s["pts"]],
                             [("LDL Cholesterol", "2025-03-04")], when)
            self.assertEqual(len([w for w in a["warnings"] if "exist on the calendar" in w]), 1, (when, a["warnings"]))
            self.assertEqual(ahead_of_today(a["data"]), [], when)
            try:
                self.parse_report(when, alone=True)
            except ValueError:   # nothing left to show: refused, never another kind of error
                pass
        out = self.parse_report(None)
        self.assertEqual(sorted((s["name"], p[0][:10]) for s in out["data"]["labs"] for p in s["pts"]),
                         [("HDL Cholesterol", "2025-03-04"), ("LDL Cholesterol", "2025-03-04")], "no date: the report's")
        self.assertEqual(ahead_of_today({"labs": [{"pts": [[None, 1, None, None, "", "1", ""]], "txt": [[None, "x"]]}]}), [],
                         "a point with no date isn't dated after today")

    def test_a_report_whose_members_are_all_left_out_keeps_its_conclusion(self):
        """(review round 2 of #1360) a report on a real day whose only member is dated 2025-02-30 keeps its conclusion,
        dated by the report's own date, as before the impossible dates were refused; only the member is left out."""
        said = "Lipid panel reviewed: no change needed (fictional)"
        for when in ("2025-02-30T09:45:00-06:00", "2025-13-01"):
            out = self.parse_report(when, alone=True, conclusion=said)
            kept = [(e["t"][:10], e["k"]) for e in out["data"]["events"]
                    if said in str(out["data"]["details"].get(str(e["id"]), out["data"]["details"].get(e["id"])))]
            self.assertEqual(kept, [("2025-03-04", "study")], (when, out["data"]["events"]))
            self.assertEqual([s for s in out["data"]["labs"] if s["pts"]], [], "the member is left out")
            said_cal = [w for w in out["warnings"] if "exist on the calendar" in w]
            self.assertEqual(len(said_cal), 1, out["warnings"])
            self.assertIn("1 date in the upload doesn't exist on the calendar", said_cal[0])
        out = self.parse_report("2025-03-04T09:45:00-06:00", alone=True, conclusion=said)   # its member on a real day: as it was
        self.assertEqual(sorted({e["k"] for e in out["data"]["events"]}), ["lab", "labitem"])

    def test_one_impossible_date_is_counted_once(self):
        """(review round 2 of #1360) a report with no date of its own, its first member dated 2025-02-30: that date was
        counted twice ("2 dates … don't exist") as the report's date was looked for among its members."""
        out = self.parse_report("2025-02-30T09:45:00-06:00", dated=False)
        said = [w for w in out["warnings"] if "exist on the calendar" in w]
        self.assertEqual(len(said), 1, out["warnings"])
        self.assertIn("1 date in the upload doesn't exist on the calendar", said[0])
        self.assertEqual([(s["name"], p[0][:10]) for s in out["data"]["labs"] for p in s["pts"]], [("LDL Cholesterol", "2025-03-04")])
        with self.assertRaises(ValueError) as cm:   # every member impossible, no date of its own: refused, each said once
            self.parse_report("2025-02-30T09:45:00-06:00", alone=True, dated=False)
        self.assertIn("1 date in the upload doesn't exist on the calendar", str(cm.exception))

    def test_an_ecg_at_the_calendars_edge_is_left_out_not_the_import(self):
        """(#1486) an ECG at 9999-12-31T23:00:00-10:00 (or in year 1 with an offset east of UTC) is past the calendar's
        end in UTC: it failed the whole import with an OverflowError. It reads as no time, so it's left out and the
        bundle's lab still imports; the same ECG on an ordinary day is kept."""
        from server import ecg
        lab = {"resource": {"resourceType": "Observation", "id": "hdl", "status": "final",
                            "category": [{"coding": [{"code": "laboratory"}]}], "code": {"text": "HDL Cholesterol"},
                            "effectiveDateTime": "2025-01-10", "valueQuantity": {"value": 55, "unit": "mg/dL"}}}
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "b.json")
        for when, kept in (("9999-12-31T23:00:00-10:00", 0), ("0001-01-01T01:00:00+05:00", 0),
                           ({"start": "2025-01-10T08:00:00-05:00", "end": "9999-12-31T23:00:00-10:00"}, 1),
                           ("2025-01-10T08:00:00-05:00", 1)):
            with self.subTest(when=when):
                at = {"effectivePeriod": when} if isinstance(when, dict) else {"effectiveDateTime": when}
                rec = {"resource": {"resourceType": "Observation", "id": "e1", "status": "final",
                                    "code": {"coding": [{"system": fhir.MEASURE, "code": "ecg"}]}, **at}}
                with open(p, "w", encoding="utf-8") as f:
                    json.dump({"resourceType": "Bundle", "type": "collection", "entry": [rec, lab]}, f)
                out = fhir.parse({"b.json": p})
                self.assertEqual([(s["name"], pt[0][:10]) for s in out["data"]["labs"] for pt in s["pts"]],
                                 [("HDL Cholesterol", "2025-01-10")])
                got = (out["data"].get("watch") or {}).get("ecg") or []
                self.assertEqual(len(got), kept, got)
                self.assertFalse([e for e in got if "end" in e], "an end past the calendar's is no end")
        for s in ("9999-12-31T23:00:00-10:00", "9999-01-01 00:00:00 +0000", "0001-01-01 00:00:00 +0500",
                  "0001-12-31T23:00:00Z"):
            self.assertIsNone(ecg.when(s), s)
        self.assertEqual(ecg.when("2025-01-10 08:00:00 -0500").isoformat(), "2025-01-10T08:00:00-05:00")

    def test_the_other_readers(self):
        from server.importers import ccda, common
        self.assertIsNone(ccda.cda_time("20260230"))
        self.assertIsNone(ccda.cda_time("20250304250000"))
        self.assertEqual(ccda.cda_time("20240229"), "2024-02-29T12:00:00")
        self.assertIsNone(common.iso("2026-02-30"))
        self.assertIsNone(common.iso("2026-02-30T08:00:00Z"))
        self.assertIsNone(common.ymd("20260230"))
        self.assertEqual(common.ymd("2024-02-29"), "2024-02-29")
        self.assertEqual(common.iso("2025-03-04T08:00:00Z"), "2025-03-04T08:00:00+00:00")


class Malformed(unittest.TestCase):
    def test_broken_json_raises_plain_message(self):
        with self.assertRaises(ValueError) as cm:
            fhir.parse(upload(os.path.join(BAD, "malformed")))
        msg = str(cm.exception)
        self.assertIn("Observation-broken.json", msg)
        self.assertIn("isn't valid JSON", msg)

    def test_broken_file_beside_good_ones_is_a_warning(self):
        files = {**upload(os.path.join(FIX, "apple-health")), **upload(os.path.join(BAD, "malformed"))}
        out = fhir.parse(files)
        self.assertTrue(any("Observation-broken.json" in w for w in out["warnings"]))

    def test_more_json_than_a_health_record(self):
        """(#1186) a file is read whole, into objects: 16 MB of "[]," (an 82 KB zip within the zip-bomb rule) took
        437 MB, so JSON that would take more than common.JSON_MEMORY, counted across the upload's files, is refused."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded
        from server.importers import common
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        files = {**upload(os.path.join(FIX, "apple-health"))}
        for i, (name, body) in enumerate([("a.json", '{"resourceType": "Bundle", "entry": [' + "[]," * 1_500_000 + "[]]}"),
                                          ("b.ndjson", '{"resourceType": "Patient", "x": [' + "[]," * 1_500_000 + "[]]}\n")]):
            files[name] = p = os.path.join(tmp, name)
            with open(p, "w") as f:
                f.write(body)
        r = bounded.run(fhir.parse, files, seconds=60, memory_mb=400)
        self.assertFalse(r.ok, r)
        self.assertIn("TooLarge: b.ndjson would take more of the server's memory to read than a health record does (with "
                      "the JSON before it, over 512 MB), so the upload was not read.", r.why)
        self.assertLess(common.json_cost(files["a.json"]), common.JSON_MEMORY)   # each within it, the two together not
        del files["b.ndjson"]
        self.assertTrue(bounded.run(fhir.parse, files, seconds=60, memory_mb=400).ok)

    def test_a_number_no_browser_can_read_is_left_out_with_a_warning(self):
        """(#1218) a lab value of 1e999 (Infinity once read), or NaN or Infinity written bare, was saved as it was, and
        the profile's records then held bare Infinity, which the page can't parse: nobody on the profile could open
        them until the import was undone. Each such number is left out, said once in a warning; the rest is read."""
        obs = lambda i, name, value, high="100": (   # noqa: E731
            '{"resourceType": "Observation", "id": "%s", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}], '
            '"code": {"text": "%s"}, "effectiveDateTime": "2025-03-04T09:45:00-06:00", "valueQuantity": {"value": %s, "unit": "%%"}, '
            '"referenceRange": [{"low": {"value": 1}, "high": {"value": %s}}]}' % (i, name, value, high))
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "b.json"), "w", encoding="utf-8") as f:
            f.write('{"resourceType": "Bundle", "type": "collection", "entry": [' + ", ".join(
                '{"resource": %s}' % o for o in (obs("a", "RDW", "1e999"), obs("b", "MCH", "NaN"), obs("c", "MCV", "-Infinity"),
                                                 obs("d", "MPV", "9.9", high="1e999"), obs("e", "Basophils", "1.5"))) + "]}")
        with open(os.path.join(tmp, "c.ndjson"), "w", encoding="utf-8") as f:
            f.write(obs("f", "Eosinophils", "Infinity") + "\n" + obs("g", "Monocytes", "7") + "\n")
        out = fhir.parse({"b.json": os.path.join(tmp, "b.json"), "c.ndjson": os.path.join(tmp, "c.ndjson")})
        json.dumps(out, allow_nan=False)   # what the page can parse
        self.assertIn("Left out 5 numbers too large to keep or not a number at all (such as Infinity or NaN).", out["warnings"])
        pts = {s["name"]: s["pts"] for s in out["data"]["labs"]}
        self.assertEqual([p[1:4] for p in pts["Basophils"]], [[1.5, 1, 100]])
        self.assertEqual([p[1:4] for p in pts["Monocytes"]], [[7, 1, 100]])
        self.assertEqual([p[1:4] for p in pts["MPV"]], [[9.9, 1, None]])   # its value kept, the range's high left out
        self.assertFalse([p for n in ("RDW", "MCH", "MCV", "Eosinophils") for p in pts.get(n, [])])
        for x in (float("inf"), float("-inf"), float("nan")):
            self.assertIsNone(fhir.num(x))
        self.assertEqual(fhir.num(2.5), 2.5)

    def test_an_integer_too_large_for_a_number_is_left_out_with_a_warning(self):
        """(review of batch 2 task 3) a lab value written as a 400-digit integer (1e999's integer form) stopped the
        whole import with an OverflowError, and a connected source holding one failed every later pull. It is left
        out, said in the warning, as 1e999 is; the rest is read."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        obs = lambda i, name, value: (   # noqa: E731
            '{"resource": {"resourceType": "Observation", "id": "%s", "status": "final", "category": [{"coding": '
            '[{"code": "laboratory"}]}], "code": {"text": "%s"}, "effectiveDateTime": "2025-03-04T09:45:00-06:00", '
            '"valueQuantity": {"value": %s, "unit": "%%"}}}' % (i, name, value))
        with open(os.path.join(tmp, "b.json"), "w", encoding="utf-8") as f:
            f.write('{"resourceType": "Bundle", "type": "collection", "entry": [%s, %s]}'
                    % (obs("a", "RDW", "1" + "0" * 400), obs("b", "Basophils", "2")))
        out = fhir.parse({"b.json": os.path.join(tmp, "b.json")})
        self.assertIn("Left out 1 number too large to keep or not a number at all (such as Infinity or NaN).", out["warnings"])
        pts = {s["name"]: s["pts"] for s in out["data"]["labs"]}
        self.assertEqual([p[1] for p in pts["Basophils"]], [2])
        self.assertFalse(pts.get("RDW"))
        self.assertIsNone(fhir.num(10 ** 400))
        self.assertEqual(fhir.num(10 ** 20), 10 ** 20)

    def test_no_fhir_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "data.json")
        with open(p, "w") as f:
            json.dump({"events": []}, f)
        with self.assertRaises(ValueError):
            fhir.parse({"data.json": p})


def obs(oid, name="Potassium", v=4.1, code="2823-3", unit="mmol/L", t="2026-03-04T09:00:00-05:00", **more):
    return {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
            "code": {"text": name, "coding": [{"system": "http://loinc.org", "code": code}]}, "effectiveDateTime": t,
            **({"valueQuantity": {"value": v, "unit": unit}} if v is not None else {}), **more}


def report(rid, *results, status="final", t="2026-03-04T09:00:00-05:00", **more):
    return {"resourceType": "DiagnosticReport", "id": rid, "status": status, "code": {"text": "Panel"}, "effectiveDateTime": t,
            "result": [{"reference": f"Observation/{r}"} for r in results], **more}


class OneFile(unittest.TestCase):
    """Resources of one made-up Bundle, parsed."""

    def parse(self, *resources):
        tmp = tempfile.mkdtemp(prefix="sanguity-fhir-")
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "b.json")
        with open(p, "w") as f:
            json.dump({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in resources]}, f)
        return fhir.parse({"b.json": p})

    def rows(self, out):
        return [row for e in by_kind(out["data"], "labitem") for row in out["data"]["details"][e["id"]]["rows"]]


class Withdrawn(OneFile):
    def test_withdrawn_results_are_left_out_and_counted(self):
        """A result cancelled or entered in error isn't imported, in a report or not, nor are those of a report withdrawn
        whole, nor its conclusion; the notes say how many."""
        out = self.parse(report("r1", "a", "b"), obs("a", v=7.9, status="entered-in-error"), obs("b", "Sodium", 140, "2951-2"),
                         report("r2", "c", status="entered-in-error"), obs("c", "Hemoglobin", 5.1, "718-7", "g/dL"),
                         report("r3", status="cancelled", conclusion="Not done"), obs("d", "Chloride", 99, "2075-0", status="cancelled"))
        self.assertEqual([r[:2] for r in self.rows(out)], [["Sodium", "140"]])
        self.assertEqual([s["name"] for s in out["data"]["labs"]], ["Sodium, Blood"])
        self.assertEqual({e["k"] for e in out["data"]["events"]}, {"lab", "labitem"})
        self.assertEqual(out["warnings"], ["Left out 3 results and 1 report marked as cancelled, withdrawn or entered in error by the source."])
        self.assertIsInstance(out["warnings"][0], fhir.common.Check)

    def test_a_result_another_report_holds_too_is_kept(self):
        out = self.parse(report("r1", "a", status="cancelled"), report("r2", "a"), obs("a"))
        self.assertEqual(([r[1] for r in self.rows(out)], out["warnings"]), (["4.1"], []))

    def test_a_table_of_withdrawn_results_is_not_shown_as_a_report(self):
        out = self.parse(report("r1", "a", text={"div": "<div>Potassium 7.9</div>"}), obs("a", v=7.9, status="entered-in-error"), obs("b", "Sodium", 140, "2951-2"))
        self.assertNotIn("7.9", json.dumps(out["data"]))

    def test_nothing_but_withdrawn_says_so(self):
        with self.assertRaisesRegex(ValueError, "Left out 1 result marked"):
            self.parse(obs("a", status="entered-in-error"))


PATIENT = {"resourceType": "Patient", "id": "p"}


class NotHappened(OneFile):
    """What a record says didn't happen, was ruled out, was entered by mistake or is over."""

    def events(self, k, *resources):
        return sorted(e["title"] for e in self.parse(PATIENT, *resources)["data"]["events"] if e["k"] == k)

    def listed(self, *resources):
        return {p.get("substance") or p["name"]: p["status"] for p in self.parse(PATIENT, obs("kept"), *resources)["data"].get("problems") or []}

    def test_a_vaccine_not_given_and_a_procedure_not_done_are_left_out_and_named_as_taken_back(self):
        imm = lambda i, **k: {"resourceType": "Immunization", "id": i, "date": "2024-01-02", "occurrenceDateTime": "2024-01-02",   # noqa: E731
                              "vaccineCode": {"text": f"Vaccine {i}"}, **k}
        proc = lambda i, **k: {"resourceType": "Procedure", "id": i, "performedDateTime": "2024-01-02", "code": {"text": f"Procedure {i}"}, **k}   # noqa: E731
        rows = (imm("a"), imm("b", wasNotGiven=True), imm("c", notGiven=True), imm("d", status="not-done"), imm("e", wasNotGiven=False, notGiven=False),
                proc("f"), proc("g", notPerformed=True), proc("h", notDone=True), proc("i", status="not-done"), proc("j", notDone=False))
        out = self.parse(PATIENT, *rows)
        self.assertEqual(sorted(e["title"].split()[-1] for e in out["data"]["events"]), ["a", "e", "f", "j"])
        self.assertEqual(sorted(x["key"].split("/")[-1] for x in out["withdrawn"]), ["b", "c", "d", "g", "h", "i"])

    def test_a_medicine_not_taken_or_not_to_be_taken_is_left_out_and_named_as_taken_back(self):
        med = lambda rt, i, **k: {"resourceType": rt, "id": i, "status": "active", "dateAsserted": "2024-01-02", "authoredOn": "2024-01-02",   # noqa: E731
                                  "dateWritten": "2024-01-02", "medicationCodeableConcept": {"text": f"Medicine {i}"}, **k}
        rows = (med("MedicationStatement", "a"), med("MedicationStatement", "b", wasNotTaken=True), med("MedicationStatement", "c", taken="n"),
                med("MedicationStatement", "d", taken="y", wasNotTaken=False), med("MedicationStatement", "e", taken="unk"),
                med("MedicationRequest", "f", doNotPerform=True), med("MedicationRequest", "g", doNotPerform=False),
                med("MedicationOrder", "h", doNotPerform=True))
        out = self.parse(PATIENT, *rows)
        self.assertEqual(sorted(e["title"].split()[-1] for e in out["data"]["events"]), ["a", "d", "e", "g"])
        self.assertEqual(sorted(x["key"].split("/")[-1] for x in out["withdrawn"]), ["b", "c", "f", "h"])

    def test_a_proposed_or_planned_request_isnt_a_prescribed_medicine_but_a_reported_one_is(self):
        med = lambda i, intent, **k: {"resourceType": "MedicationRequest", "id": i, "status": "active", "intent": intent,   # noqa: E731
                                      "authoredOn": "2024-01-02", "medicationCodeableConcept": {"text": i}, **k}
        self.assertEqual(self.events("med", med("proposed", "proposal"), med("planned", "plan"), med("proposed and reported", "proposal", reportedBoolean=True),
                                     med("order", "order"), med("original", "original-order"), med("none", ""), med("reported", "plan", reportedBoolean=True),
                                     med("reported by", "plan", reportedReference={"display": "The patient"}), med("not reported", "plan", reportedBoolean=False)),
                         ["none", "order", "original", "reported", "reported by"])

    def test_the_codes_of_a_verification_status_decide_before_any_words(self):
        said = lambda code, **k: {"coding": [{"code": code, **k}]}   # noqa: E731
        forms = {"display": said("refuted", display="Widerlegt"), "text": {**said("refuted"), "text": "Disproved"},
                 "an error with a display": said("entered-in-error", display="Error"), "a second coding": {"coding": [{"code": "x9", "display": "Local"}, {"code": "refuted"}]},
                 "a plain string": "refuted", "a plain error": "entered-in-error", "underscores": said("entered_in_error")}
        for name, vs in forms.items():
            for kind, rt in (("allergy", "AllergyIntolerance"), ("condition", "Condition")):
                with self.subTest(name=name, kind=kind):
                    self.assertEqual(self.listed({"resourceType": rt, "id": "a", "code": {"text": "Thing"}, "verificationStatus": vs}), {})
        for vs in (said("confirmed", display="Refuted"), {**said("unconfirmed"), "text": "Entered in error"},
                   {"coding": [{"code": "confirmed"}, {"code": "refuted"}]}):
            with self.subTest(kept=vs):
                self.assertEqual(len(self.listed({"resourceType": "AllergyIntolerance", "id": "a", "code": {"text": "Thing"}, "verificationStatus": vs})), 1)
        for vs in ({"text": "Refuted"}, {"coding": [{"code": "7", "display": "Entered in Error"}]}):   # (words, where no code says)
            with self.subTest(words=vs):
                self.assertEqual(self.listed({"resourceType": "AllergyIntolerance", "id": "a", "code": {"text": "Thing"}, "verificationStatus": vs}), {})

    def test_an_error_said_by_code_is_named_as_taken_back(self):
        vs = {"coding": [{"code": "entered-in-error", "display": "Error"}]}
        out = self.parse(PATIENT, obs("kept"), {"resourceType": "Condition", "id": "c", "code": {"text": "Asthma"}, "verificationStatus": vs})
        self.assertEqual([x["key"].split("/")[-1] for x in out.get("withdrawn") or []], ["c"])

    def test_the_codes_of_a_clinical_status_decide_before_any_words(self):
        for code in ("active", "recurrence", "relapse", "inactive", "remission", "resolved"):
            for rt in ("AllergyIntolerance", "Condition"):
                for cs in (code, {"coding": [{"code": code, "display": "Eigene Worte"}], "text": "Other words"}):
                    with self.subTest(code=code, rt=rt, cs=cs):
                        self.assertEqual(self.listed({"resourceType": rt, "id": "a", "code": {"text": "Thing"}, "clinicalStatus": cs}), {"Thing": code.capitalize()})
        row = {"resourceType": "Condition", "id": "a", "code": {"text": "Thing"}}
        self.assertEqual(self.listed({**row, "clinicalStatus": {"coding": [{"code": "7", "display": "Resolved"}]}}), {"Thing": "Resolved"})
        self.assertEqual(self.listed({**row, "clinicalStatus": {"coding": [{"code": "active"}, {"code": "resolved"}], "text": "Active"}}), {"Thing": "Active"})

    def test_a_condition_that_has_abated_is_resolved_where_no_status_is_given(self):
        row = {"resourceType": "Condition", "id": "a", "code": {"text": "Thing"}}
        over = ({"abatementDateTime": "2020-05-01"}, {"abatementDateTime": "2020"}, {"abatementAge": {"value": 12, "unit": "a"}},
                {"abatementQuantity": {"value": 12, "unit": "a"}}, {"abatementPeriod": {"start": "2019-01-01", "end": "2020-01-01"}},
                {"abatementRange": {"low": {"value": 10}}}, {"abatementBoolean": True},
                *({"abatementString": w} for w in ("Resolved", "It ended", "abated", "Healed in childhood", "Cured", "Gone", "2019", "In the summer of 2019", "2020-05-01")))
        not_over = ({}, {"abatementBoolean": False}, {"abatementDateTime": "2999-01-01"}, {"abatementPeriod": {"start": "2020-01-01", "end": "2999-01-01"}},
                    {"abatementPeriod": {"start": "2019-01-01"}}, {"abatementDateTime": "someday"},
                    *({"abatementString": w} for w in ("Not resolved", "Ongoing", "Unresolved", "Around age 10", "childhood", "Since 2019", "Resolved but recurring",
                                                       "Never healed", "Not yet gone", "Still there, 2019", "Possibly resolved", "2999")))
        for said, status in (*((s, "Resolved") for s in over), *((s, "") for s in not_over)):
            with self.subTest(said=said):
                self.assertEqual(self.listed({**row, **said}), {"Thing": status})
        self.assertEqual(self.listed({**row, "abatementBoolean": True, "clinicalStatus": "active"}), {"Thing": "Active"})

    def test_a_plan_the_patient_has_a_part_in_or_a_pharmacy_filled_is_a_medicine(self):
        med = lambda i, intent="plan", **k: {"resourceType": "MedicationRequest", "id": i, "status": "active", "intent": intent,   # noqa: E731
                                             "authoredOn": "2024-01-02", "medicationCodeableConcept": {"text": i}, **k}
        fill = lambda i, of, **k: {"resourceType": "MedicationDispense", "id": i, "status": "completed", "whenHandedOver": "2024-01-03",   # noqa: E731
                                   "medicationCodeableConcept": {"text": "Filled"}, "authorizingPrescription": [{"reference": f"MedicationRequest/{of}"}], **k}
        carer = {"resourceType": "RelatedPerson", "id": "r"}
        out = self.parse(PATIENT, carer, med("as text", reportedBoolean="true"), med("by the patient", requester={"reference": "Patient/p"}),
                         med("by a carer", requester={"reference": "RelatedPerson/r"}), med("typed", requester={"type": "Patient", "display": "Me"}),
                         med("contained", requester={"reference": "#me"}, contained=[{"resourceType": "Patient", "id": "me"}]),
                         med("as STU3 says it", requester={"agent": {"reference": "Patient/p"}}), med("filled"), fill("d", "filled"),
                         med("by a doctor", requester={"reference": "Practitioner/x"}), med("plain"), med("offered", "proposal", requester={"reference": "Patient/p"}))
        self.assertEqual(sorted(e["title"] for e in out["data"]["events"] if e["k"] == "med"),
                         ["as STU3 says it", "as text", "by a carer", "by the patient", "contained", "filled", "typed"])
        self.assertEqual([w for w in out["warnings"] if "plan" in w], ["Left out 3 medications the records only propose or plan."])
        out = self.parse(PATIENT, med("plain"), med("order", "order"))
        self.assertEqual([w for w in out["warnings"] if "plan" in w], ["Left out 1 medication the records only propose or plan."])
        self.assertEqual([w for w in self.parse(PATIENT, med("order", "order"))["warnings"] if "plan" in w], [])

    def test_codes_that_disagree_keep_the_record_in_any_order(self):
        row = {"resourceType": "AllergyIntolerance", "id": "a", "code": {"text": "Thing"}}
        both = lambda *c: {"coding": [{"code": x} for x in c]}   # noqa: E731
        for codes in (("confirmed", "refuted"), ("refuted", "confirmed"), ("entered-in-error", "unconfirmed")):
            with self.subTest(verification=codes):
                self.assertEqual(list(self.listed({**row, "verificationStatus": {**both(*codes), "text": "Refuted"}})), ["Thing"])
                self.assertEqual(list(self.listed({**row, "verificationStatus": both(*codes)})), ["Thing"])
        for codes, status in ((("resolved", "active"), "Active"), (("active", "resolved"), "Active"), (("inactive", "relapse"), "Relapse")):
            with self.subTest(clinical=codes):
                self.assertEqual(self.listed({**row, "clinicalStatus": both(*codes)}), {"Thing": status})

    def test_codings_that_arent_codings_are_skipped(self):
        for coding in ({"code": "refuted"}, ["refuted", 7, None, ["x"]], "refuted", 7):
            for field in ("verificationStatus", "clinicalStatus", "code"):
                with self.subTest(coding=coding, field=field):
                    row = {"resourceType": "Condition", "id": "a", "code": {"text": "Thing"}}
                    row[field] = {**row.get(field, {}), "coding": coding}
                    self.assertEqual(list(self.listed(row)), ["Thing"])
        self.assertEqual(self.listed({"resourceType": "Condition", "id": "a", "code": {"text": "Thing"},
                                      "verificationStatus": {"coding": [7, {"code": "refuted"}]}}), {})

    def test_a_visit_doesnt_name_a_diagnosis_that_was_ruled_out(self):
        cond = lambda i, vs: {"resourceType": "Condition", "id": i, "code": {"text": i}, "verificationStatus": {"coding": [{"code": vs}]}}   # noqa: E731
        visit = {"resourceType": "Encounter", "id": "e", "status": "finished", "period": {"start": "2024-03-01T10:00:00Z"},
                 "diagnosis": [{"condition": {"reference": f"Condition/{i}", "display": f"{i} as named"}} for i in ("ruledout", "mistake", "kept")]}
        out = self.parse(PATIENT, cond("ruledout", "refuted"), cond("mistake", "entered-in-error"), cond("kept", "confirmed"), visit)
        (e,) = by_kind(out["data"], "visit")
        self.assertEqual(out["data"]["details"][e["id"]]["dx"], "kept")


class Said(OneFile):
    def comments(self, out):
        return [c for e in by_kind(out["data"], "labitem") for c in out["data"]["details"][e["id"]]["comments"]]

    def test_a_labs_note_on_a_result_is_its_comment(self):
        """What the lab notes on a result is among its comments, named where the report has other results."""
        said = [{"text": "Specimen hemolyzed; result unreliable."}]
        self.assertEqual(self.comments(self.parse(obs("a", note=said))), ["Specimen hemolyzed; result unreliable."])
        out = self.parse(report("r", "a", "b"), obs("a", note=said), obs("b", "Sodium", 140, "2951-2"))
        self.assertEqual(self.comments(out), ["Potassium: Specimen hemolyzed; result unreliable."])
        self.assertEqual(self.comments(self.parse(obs("a", comment="Repeated and confirmed"))), ["Repeated and confirmed"])

    def test_headings_and_results_without_a_value_arent_results(self):
        """A panel's heading isn't a result, and one the lab gave no value for is listed on its day but has no trend."""
        out = self.parse(report("r", "p", "a", "b"), obs("p", "Basic panel", None, "51990-0", hasMember=[{"reference": "Observation/a"}]),
                         obs("a"), obs("b", "Sodium", None, "2951-2", dataAbsentReason={"text": "Not performed"}))
        self.assertEqual([r[:2] for r in self.rows(out)], [["Potassium", "4.1"], ["Sodium", ""]])
        self.assertEqual([s["name"] for s in out["data"]["labs"]], ["Potassium, Blood"])
        self.assertEqual([e["title"] for e in by_kind(out["data"], "lab")], ["2 lab results"])
        out = self.parse(obs("a", v=None, note=[{"text": "Quantity not sufficient"}]))
        self.assertEqual((self.comments(out), out["warnings"]), (["Quantity not sufficient"], []))

    def med(self, *doses):
        out = self.parse({"resourceType": "MedicationRequest", "id": "m", "status": "active", "authoredOn": "2026-03-04",
                          "medicationCodeableConcept": {"text": "Exampril"}, "dosageInstruction": list(doses)})
        e, = by_kind(out["data"], "med")
        return out["data"]["details"][e["id"]]["instructions"], len(out["warnings"])

    def test_a_dose_given_only_in_parts_is_said_in_words(self):
        """A dose with no text of its own is said from its parts; with a part not read, it isn't said in part, and a note
        says so."""
        mg = {"doseAndRate": [{"doseQuantity": {"value": 2.5, "unit": "mg"}}]}
        every = lambda n, per, unit, **more: {"timing": {"repeat": {"frequency": n, "period": per, "periodUnit": unit, **more}}}   # noqa: E731
        self.assertEqual(self.med({**mg, "route": {"text": "by mouth"}, **every(1, 1, "d")}), ("2.5 mg, by mouth, once a day", 0))
        self.assertEqual(self.med({**mg, **every(2, 1, "d", boundsDuration={"value": 10, "code": "d"})}), ("2.5 mg, 2 times a day, for 10 days", 0))
        self.assertEqual(self.med({**mg, **every(1, 8, "h"), "asNeededCodeableConcept": {"text": "pain"}}), ("2.5 mg, every 8 hours, as needed for pain", 0))
        self.assertEqual(self.med({"text": "Take one daily", **mg}), ("Take one daily", 0))
        self.assertEqual(self.med({**mg, "timing": {"code": {"coding": [{"code": "BID"}]}}}), ("2.5 mg, 2 times a day", 0))
        for part in (every(1, 1, "wk", dayOfWeek=["mon"]), every(1, 1, "d", frequencyMax=3), {"maxDosePerPeriod": {}},
                     {"doseAndRate": [{"rateQuantity": {"value": 5, "unit": "mL/h"}}]}, {"timing": {"event": ["2026-03-04"]}}, {"route": 7},
                     {"timing": {"code": {"coding": [{"code": ["BID"]}]}}}):
            with self.subTest(part):
                self.assertEqual(self.med({**mg, **part}), ("", 1))
        self.assertEqual(self.med(), ("", 0))

    def test_steps_of_a_dose_are_said_in_order_and_together(self):
        """Steps are said by their sequence; with one not read, none made from parts is said, as it'd read as the whole."""
        step = lambda n, v, **more: {"sequence": n, "doseAndRate": [{"doseQuantity": {"value": v, "unit": "mg"}}],   # noqa: E731
                                     "timing": {"repeat": {"frequency": 1, "period": 1, "periodUnit": "d", **more}}}
        self.assertEqual(self.med(step(2, 20), step(1, 40)), ("40 mg, once a day; 20 mg, once a day", 0))
        self.assertEqual(self.med(step(1, 40), step(2, 20, dayOfWeek=["mon"])), ("", 1))
        self.assertEqual(self.med({"sequence": 1, "text": "Take as told"}, step(2, 20), step(3, 20, dayOfWeek=["mon"])), ("Take as told", 1))


class NoneKnownAllergies(OneFile):
    """(#2140) An AllergyIntolerance saying none is known is listed only for words beside its own that are read and kept."""
    SCT, RX, LOCAL = "http://snomed.info/sct", "http://www.nlm.nih.gov/research/umls/rxnorm", "urn:oid:1.2.840.114350.1.13.0.1.7.2.696580"

    def read(self, resource):
        """(the row, whether it's listed), by every reading: the list, the card's line, the summary's row and the Overview's words."""
        from server import emergency, problems
        data = self.parse(resource)["data"]
        (p,) = data["problems"]
        rows, (m,) = problems.allergies(data)[0], problems.marked([p])
        listed = bool(rows)
        self.assertEqual((problems.has_allergy(data), m.get("noneKnown")), (listed, not listed))
        if note := p.get("note"):
            short = lambda most: note if len(note) <= most else note[:most - 1].rstrip() + "…"   # noqa: E731
            (row,) = rows
            self.assertEqual((row["note"], m["noted"]), (note, short(160)))
            self.assertTrue(emergency.allergy_line(row).startswith(f"{row['name']} (noted: {short(120)})"), emergency.allergy_line(row))
        else:
            self.assertEqual([x for x in rows if "note" in x] + ([m] if "noted" in m else []), [])
        return p, listed

    def nka(self, **more):
        return {"resourceType": "AllergyIntolerance", "id": "n1", "code": {"text": "No Known Allergies"}, **more}

    def test_the_plain_records_portals_send_say_none_is_known(self):
        ext = lambda **v: [{"url": "urn:x", **v}]   # noqa: E731
        nka = {"system": self.SCT, "code": "716186003", "display": "No known allergy (situation)"}
        ways = {
            "a generated narrative": {"text": {"status": "generated", "div": "<div>Substance: No Known Allergies Recorded by: Dr. Ada</div>"}},
            "an additional narrative": {"text": {"status": "additional", "div": "<div>Reviewed</div>"}},
            "an extension saying Reviewed": {"extension": ext(valueString="Reviewed")}, "a modifier extension": {"modifierExtension": ext(valueBoolean=False)},
            "an empty reaction": {"reaction": [{}]}, "a reaction not known": {"reaction": [{"manifestation": [{"text": "Unknown"}], "description": "None"}]},
            "empty notes": {"note": [{"text": ""}, {"text": "No known allergies."}, {"authorString": "Ada"}], "comment": "none", "onsetString": "unknown"},
            "unknown fields": {"contained": [{"resourceType": "Practitioner", "id": "p"}], "lastOccurrence": "2020", "somethingNew": "x"},
            "a translated display of its code": {"code": {"text": "No Known Allergies", "coding": [nka, {**nka, "display": "Keine bekannten Allergien"}]}},
            "portal codes that say it": {"code": {"text": "NKA", "coding": [{"system": self.LOCAL, "code": "1", "display": "NKA"}, nka]}},
            "words that say nothing of an allergy": {"note": ["Not specified", "No known reactions", "No reactions", "Patient reports no known allergies.",
                                                              "NKMA", "NKA-NO KNOWN ALLERGIES", "No active allergies", "Drug", "Drug Allergy", "Food allergy", "Allergy", "Other"],
                                                     "reaction": [{"manifestation": [{"text": "No known reactions"}]}]},
            "a portal's code as a second one": {"code": {"text": "NKA", "coding": [nka, {"system": "https://fhir.cerner.com/x/codeSet/72", "code": "3"}]}},
            "DSTU2": {"code": None, "substance": {"text": "No Known Allergies", "coding": [{**nka, "display": "No known allergy"}]}, "status": "confirmed",
                      "criticality": "CRITU", "recorder": {"display": "Ada Example"}},
        }
        for name, more in ways.items():
            with self.subTest(name):
                p, listed = self.read({k: v for k, v in self.nka(**more).items() if v is not None})
                self.assertEqual((p.get("note"), listed), (None, False))

    def test_each_place_it_keeps_words_makes_it_an_allergy_that_says_why(self):
        rx, said = {"system": self.RX, "code": "7980"}, "Hives with penicillin"
        nka = {"system": self.SCT, "code": "716186003", "display": "No known allergy"}
        ways = (
            ({"note": [{"text": said}]}, said), ({"note": {"text": said}}, said), ({"note": said}, said), ({"note": [said, said.upper(), "NKA"]}, said),
            ({"comment": said}, said), ({"onsetString": said}, said), ({"reaction": [{"description": said}]}, said), ({"reaction": {"note": [{"text": said}]}}, said),
            ({"reaction": [{"substance": {"text": "Sulfa"}}]}, "Sulfa"), ({"reaction": [{"manifestation": [{"concept": {"text": "Hives"}}]}]}, "Hives"),
            ({"substance": {"text": "Penicillin"}}, "Penicillin"),
            ({"code": {"text": "NKA", "coding": [nka, {**rx, "display": "Penicillin G"}]}}, "Penicillin G"), ({"code": {"text": "NKA", "coding": [nka, rx]}}, "Coded as RxNorm 7980"),
            ({"note": [{"text": "x" * 5000}]}, "x" * 500), ({"note": "Patient reports no known allergies except egg"}, "Patient reports no known allergies except egg"),
            ({"code": {"text": "NKA", "coding": [nka, {"system": self.LOCAL, "code": "1", "display": "Penicillin"}]}}, "Penicillin"),
            ({"code": {"text": "NKA", "coding": [nka, {"display": "Penicillin"}]}}, "Penicillin"),
            ({"code": {"text": "NKA", "coding": [nka, {"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "Z88.0"}]}}, "Coded as ICD-10 Z88.0"),
            ({"code": {"text": "NKA", "coding": [rx]}}, "Coded as RxNorm 7980"),
        )
        for more, note in ways:
            with self.subTest(str(more)[:120]):
                p, listed = self.read(self.nka(**more))
                self.assertEqual((p.get("note"), listed), (note, True))

    def test_a_reading_already_among_its_reactions_isnt_said_again(self):
        for manifestation in ([{"text": "Hives"}], [{"coding": [{"display": "Hives"}]}]):
            p, listed = self.read(self.nka(reaction=[{"manifestation": manifestation}]))
            self.assertEqual((p["reactions"], p.get("note"), listed), (["Hives"], None, True))

    def test_words_silent_beside_one_are_read_as_before_as_its_own(self):
        from server import problems
        for words in ("NKMA", "NKA-NO KNOWN ALLERGIES", "No active allergies", "Drug", "Drug Allergy", "Food allergy", "Other"):
            data = self.parse(self.nka(code={"text": words}))["data"]
            self.assertTrue(problems.has_allergy(data), words)

    def test_an_allergy_thats_named_is_stored_as_before(self):
        (p,) = self.parse({"resourceType": "AllergyIntolerance", "id": "a", "code": {"text": "Penicillin"}, "note": [{"text": "As a child"}]})["data"]["problems"]
        self.assertEqual(sorted(p), ["date", "key", "name", "src", "status", "substance", "type"])

    def test_the_one_that_says_more_isnt_dropped_for_a_plain_one(self):
        rows = [self.nka(id="a"), self.nka(id="a", note=[{"text": "rash"}])]
        for pair in (rows, rows[::-1]):
            self.assertEqual(sorted(p.get("note", "") for p in self.parse(*pair)["data"]["problems"]), ["", "rash"])


class Versions(OneFile):
    def test_of_two_versions_of_a_result_the_newer_is_read(self):
        """The same Observation twice in one upload, as sent first and as corrected, is one result, whichever comes first."""
        at = lambda day: {"meta": {"lastUpdated": f"2026-03-{day}T12:00:00Z"}}   # noqa: E731
        ways = {"lastUpdated": (at("05"), at("09")), "versionId": ({"meta": {"versionId": "9"}}, {"meta": {"versionId": "10"}}), "status": ({}, {"status": "corrected"})}
        for how, (first, then) in ways.items():
            a, b = obs("k", v=4.1, **first), obs("k", v=4.9, **then)
            for pair in ((a, b), (b, a)):
                with self.subTest(how):
                    self.assertEqual([p[1] for s in self.parse(report("r", "k"), *pair)["data"]["labs"] for p in s["pts"]], [4.9])
                    self.assertEqual([p[1] for s in self.parse(*pair)["data"]["labs"] for p in s["pts"]], [4.9])
        self.assertEqual(len(self.rows(self.parse(obs("k"), obs("k")))), 1, "the same twice")
        self.assertEqual([r[1] for r in self.rows(self.parse(obs("k", v=4.1), obs("k", v=4.9)))], ["4.1", "4.9"], "nothing tells: both kept")

    def test_two_records_of_one_id_are_both_kept(self):
        """Two hospitals number their records alike: where the thing, the person or, with no server named, the day isn't
        the same, neither is the other's older version."""
        at = lambda day: {"meta": {"lastUpdated": f"2026-03-{day}T12:00:00Z"}}   # noqa: E731
        names = lambda out: sorted(s["name"] for s in out["data"]["labs"])   # noqa: E731
        k = obs("1", **at("05"))
        self.assertEqual(names(self.parse(k, obs("1", "Sodium", 140, "2951-2", **at("09")))), ["Potassium, Blood", "Sodium, Blood"])
        self.assertEqual(names(self.parse(k, obs("1", "Sodium", 140, "2951-2", status="entered-in-error", **at("09")))), ["Potassium, Blood"])
        for more in ({"t": "2026-01-04T09:00:00-05:00"}, {"subject": {"reference": "Patient/b"}}):
            self.assertEqual(len(self.rows(self.parse({**k, "subject": {"reference": "Patient/a"}}, obs("1", v=4.9, **at("09"), **more)))), 2)
        cond = lambda what, day: {"resourceType": "Condition", "id": "1", "code": {"text": what}, **at(day)}   # noqa: E731
        self.assertEqual({p["name"] for p in self.parse(cond("Atrial fibrillation", "05"), cond("Asthma", "09"))["data"]["problems"]},
                         {"Atrial fibrillation", "Asthma"})
        allergy = lambda what, day: {"resourceType": "AllergyIntolerance", "id": "1", "type": "allergy", "code": {"text": what}, **at(day)}   # noqa: E731
        self.assertEqual(len(self.parse(allergy("Latex", "05"), allergy("Penicillin", "09"))["data"]["problems"]), 2)

    def test_status_says_which_is_newer(self):
        """With no version, a final result is newer than its preliminary one, and a cancelled one than either."""
        for a, b, want in (("preliminary", "final", ["4.9"]), ("final", "cancelled", []), ("corrected", "entered-in-error", [])):
            for pair in ((obs("k", v=4.1, status=a), obs("k", v=4.9, status=b)), (obs("k", v=4.9, status=b), obs("k", v=4.1, status=a))):
                out = self.parse(*pair, obs("n", "Sodium", 140, "2951-2"))
                self.assertEqual([r[1] for r in self.rows(out) if r[0] == "Potassium"], want, (a, b))

    def test_a_problem_sent_twice(self):
        c = {"resourceType": "Condition", "id": "c", "code": {"text": "Asthma"}, "meta": {"lastUpdated": "2026-03-05T12:00:00Z"},
             "clinicalStatus": {"coding": [{"code": "active"}]}}
        now = {**c, "meta": {"lastUpdated": "2026-04-05T12:00:00Z"}, "clinicalStatus": {"coding": [{"code": "resolved"}]}}
        self.assertEqual([p["status"] for p in self.parse(now, c)["data"]["problems"]], ["Resolved"])


class SeveralRanges(OneFile):
    """Of a result's several reference ranges, the one for this person is taken; where that can't be told, none is, no
    flag is worked out, and the row says each as given."""
    MEN, WOMEN = ({"low": {"value": a}, "high": {"value": b}, "appliesTo": [{"text": x}]} for a, b, x in ((13.5, 17.5, "Male"), (12, 16, "Female")))

    def read(self, value, *ranges, patient=None, **more):
        """(low, high, flag) and the row's range as printed."""
        out = self.parse(*([{"resourceType": "Patient", "id": "p", **patient}] if patient else []),
                         obs("a", "Hemoglobin", value, "718-7", "g/dL", subject={"reference": "Patient/p"}, referenceRange=list(ranges), **more))
        p, = out["data"]["labs"][0]["pts"]
        return tuple(p[2:5]), self.rows(out)[0][3]

    def test_the_persons_own(self):
        girl = {"gender": "female", "birthDate": "2016-05-01"}
        self.assertEqual(self.read(12.6, self.MEN, self.WOMEN, patient=girl), ((12, 16, ""), "12 - 16"))
        self.assertEqual(self.read(12.6, self.MEN, self.WOMEN, patient={"gender": "male"}), ((13.5, 17.5, "L"), "13.5 - 17.5"))
        adult = {"low": {"value": 38}, "high": {"value": 380}, "age": {"low": {"value": 18, "unit": "years"}}}
        child = {"low": {"value": 8}, "high": {"value": 80}, "age": {"high": {"value": 17, "unit": "years"}}}
        self.assertEqual(self.read(30, adult, child, patient=girl)[0], (8, 80, ""))
        self.assertEqual(self.read(30, adult, child, patient={"birthDate": "2008-03-05"})[0], (8, 80, ""), "17 until tomorrow")
        self.assertEqual(self.read(30, adult, child, patient={"birthDate": "2008-03-04"})[0], (38, 380, "L"), "18 today")

    def test_the_normal_one_not_the_goal_of_treatment(self):
        goal, normal = ({"low": {"value": a}, "high": {"value": b}, "type": {"coding": [{"code": c}]}} for a, b, c in ((2, 3, "therapeutic"), (0.9, 1.1, "normal")))
        self.assertEqual(self.read(1.0, goal, normal), ((0.9, 1.1, ""), "0.9 - 1.1"))

    def test_none_where_it_cant_be_told(self):
        both = "Male: 13.5 - 17.5; Female: 12 - 16"
        for who in (None, {"gender": "unknown"}, {"birthDate": "1980-01-01"}):
            self.assertEqual(self.read(11, self.MEN, self.WOMEN, patient=who), ((None, None, ""), both))
        low = [{"coding": [{"code": "L"}]}]
        self.assertEqual(self.read(11, self.MEN, self.WOMEN, interpretation=low)[0], (None, None, "L"), "the lab's own flag stays")
        phase = {"low": {"value": 1}, "high": {"value": 2}, "type": {"coding": [{"code": "luteal"}]}}
        self.assertEqual(self.read(3, self.WOMEN, phase, patient={"gender": "female"}), ((None, None, ""), "Female: 12 - 16; luteal: 1 - 2"))
        self.assertEqual(self.read(3, {**phase, "type": {}}, {"low": {"value": 5}})[1], "range: 1 - 2; range: >= 5")

    def test_what_isnt_a_competing_range_is_set_aside(self):
        """A note among the ranges, an empty entry, the critical limits or the same limits again leave the normal range
        and its flag as they are."""
        r = {"low": {"value": 3.5}, "high": {"value": 5.1}}
        grave = {"low": {"value": 2.5}, "high": {"value": 6.5}}
        for others in ([{"text": "Fasting specimen"}], [{}], [{**grave, "type": {"text": "critical"}}], [{**grave, "type": {"text": "Critical range"}}],
                       [{**r, "text": "3.5-5.1 mmol/L"}], [{"text": "3.5-5.1 mmol/L"}],
                       [{"text": "Fasting 8 to 12 hours"}], [{"text": "For adults 18-64"}]):
            for rs in ([r, *others], [*others, r]):
                with self.subTest(rs):
                    self.assertEqual(self.read(6.2, *rs)[0], (3.5, 5.1, "H"))
        normal = {**r, "type": {"coding": [{"code": "normal"}]}}
        self.assertEqual(self.read(6.2, normal, {**grave, "type": {"text": "somebody's"}})[0], (3.5, 5.1, "H"))
        self.assertEqual(self.read(6.2, r, grave)[0], (None, None, ""), "two that could be")
        self.assertEqual(self.read(250, {"text": "Desirable <200"}, {"text": "High >=240"})[0], (None, None, ""), "steps, not a range")

    def test_only_one_is_taken_as_before(self):
        self.assertEqual(self.read(12.6, self.MEN, patient={"gender": "female"})[0], (13.5, 17.5, "L"))


class OddShapes(OneFile):
    """What isn't shaped as expected, legal or not, never stops an import."""
    def whom(self, *resources):
        from server.importers import common
        with common.whose_heard() as whom:
            self.assertEqual(len(self.rows(self.parse(*resources))), 1)
        return whom

    def test_names(self):
        pat = lambda name, **m: {"resourceType": "Patient", "id": "p", "name": name, "birthDate": "1980-04-02", **m}   # noqa: E731
        for name, want in (([{"family": "Example", "given": ["Robin", None], "_given": [None, {"extension": []}]}], "Robin Example"),
                           ([None], ""), ([5], ""), (7, ""), ([{"family": 5, "given": "Robin"}], "Robin"),
                           ([{"use": "maiden", "text": "Robin Old"}, {"use": "official", "text": "Robin Example"}], "Robin Example"),
                           ([{"use": "old", "text": "Robin Old"}, {"text": "Robin Example"}], "Robin Example"), ([{"use": "old", "text": "Robin Old"}], "Robin Old")):
            self.assertEqual(self.whom(pat(name), obs("a")), [(want, "1980-04-02")], name)
        for more in ({"birthDate": 5}, {"gender": ["x"]}):
            self.whom(pat("Robin Example", **more), obs("a"))

    def test_only_a_patient_is_whose_records_they_are(self):
        for subject, want in (({"reference": "Device/1", "display": "Freezer 4"}, []), ({"type": "Group", "display": "Ward"}, []),
                              ({"display": "Robin Example"}, ["Robin Example"]), ({"reference": "https://x.example/f/Patient/9", "display": "Robin Example"}, ["Robin Example"]),
                              ({"reference": 5, "display": ["x"]}, []), ([5], [])):
            self.assertEqual([n for n, _ in self.whom(obs("a", subject=subject))], want, subject)
        order = {"resourceType": "MedicationOrder", "id": "m", "status": "active", "dateWritten": "2026-01-01",
                 "medicationCodeableConcept": {"text": "Exampril"}, "patient": {"display": "Robin Example"}}
        self.assertEqual(self.whom(order, obs("a")), [("Robin Example", "")])

    def test_ranges_and_statuses(self):
        r = {"low": {"value": 3.5}, "high": {"value": 5.1}}
        for odd in ({"type": 5}, {"type": {"coding": [5]}}, {"appliesTo": 5}, {"appliesTo": [None, 5]}, {"age": {"low": {"value": 1, "code": ["a"]}}}, {"text": 7}, {"age": 5}):
            self.whom(obs("a", referenceRange=[{**r, **odd}, {"low": {"value": 1}}]))
        self.whom(obs("a", referenceRange=5))
        for status in (["final"], [5], {"text": "final"}, 5):
            self.whom(obs("a", status=status))
        self.assertEqual(self.rows(self.parse(obs("a", status=["entered-in-error"]), obs("b", "Sodium", 140, "2951-2")))[0][0], "Sodium")
        for status in (["x"], [5], 5, {"coding": [{"code": "active"}]}):
            out = self.parse({"resourceType": "Condition", "id": "c", "code": {"text": "Asthma"}, "verificationStatus": status, "clinicalStatus": status})
            self.assertEqual(len(out["data"]["problems"]), 1, status)


class NonAsciiDigits(unittest.TestCase):
    """A date in another script's digits is refused like an impossible one (#1866)."""
    def test_iso_refuses_every_form(self):
        a = "\u0662\u0660\u0662\u0666"
        for s in (a, a + "-\u0660\u0663", "\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662", "\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662" + "T10:00:00Z", "2026-03-02T\u0661\u0660:00:00Z"):
            self.assertIsNone(fhir.iso(s), s)
        self.assertEqual(fhir.iso("2026-03-02"), "2026-03-02T12:00:00")


if __name__ == "__main__":
    unittest.main()
