"""CareSpace / OncoEMR importer (server/importers/carespace.py) against fictional exports in
tests/fixtures/importers/carespace/ (tests/test_importers.py also checks the registry picks it for each one).

The port must read an export the way build.py did (build.py now reads it through this importer, so BuildParity also
checks build.py's joining leaves one source's records alone): BuildParity runs build.py on the same fictional export (through
a sources.json in a temporary folder, beside an empty Epic export, which build.py requires) and compares. Allowed
differences: event ids, keys and document URLs.

  python -m unittest discover -s tests -p "test_importer*.py" -v
"""
import collections, json, os, re, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "importers", "carespace")
sys.path.insert(0, ROOT)

from server import importers as reg   # noqa: E402
from server.importers import carespace   # noqa: E402

ORG = "Lakeshore Oncology Associates"


def files(case):
    return reg.files_in(os.path.join(FIX, case))


def copy(case, d):
    """The fixture copied into d/export, for cases a test changes; returns its files dict."""
    dst = os.path.join(d, "export")
    shutil.copytree(os.path.join(FIX, case), dst)
    return dst


def by_kind(data, k):
    return [e for e in data["events"] if e["k"] == k]


def series(data, name):
    return next(s for s in data["labs"] if s["name"] == name)

UNDATED = ("carespace_ccd_full.xml: left out Fictional undated cream: it has no start date. "   # the fixture's medicine without one
           "Add it under Medications, with the date it was started, to keep it.")


class Detect(unittest.TestCase):
    def test_layout(self):
        self.assertEqual(carespace.detect(files("full")), 1.0)
        self.assertEqual(reg.match(files("full"))["importer"].NAME, "carespace")   # beats ccda on carespace_ccd*.xml

    def test_api_pair_without_ccd(self):
        f = {k: v for k, v in files("full").items() if not k.endswith(".xml")}
        self.assertEqual(carespace.detect(f), 0.97)

    def test_inside_a_folder(self):
        f = {"cs-export/" + k: v for k, v in files("full").items()}
        self.assertEqual(carespace.detect(f), 1.0)
        out = carespace.parse(f)
        self.assertEqual(reg.check(out, f), [])
        docs = by_kind(out["data"], "document")
        self.assertEqual(out["data"]["details"][docs[0]["id"]]["url"], "cs-export/documents/2026-03-02_Pathology_Core biopsy report.pdf")

    def test_not_carespace(self):
        self.assertEqual(carespace.detect({}), 0.0)
        f = files("full")
        self.assertEqual(carespace.detect({k: v for k, v in f.items() if k != "api/lab_panels.json"}), 0.0)
        self.assertEqual(carespace.detect({"carespace_ccd_full.xml": f["carespace_ccd_full.xml"]}), 0.0)
        demo = os.path.join(ROOT, "tests", "fixtures", "importers", "fhir", "bundle")
        self.assertEqual(carespace.detect(reg.files_in(demo)), 0.0)


class Parse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = carespace.parse(files("full"))
        cls.data = cls.out["data"]

    def test_contract(self):
        self.assertEqual(reg.check(self.out, files("full")), [])
        self.assertEqual(self.out["warnings"], [UNDATED])   # (owner OK 2026-12-24)
        again = carespace.parse(files("full"))
        self.assertEqual(json.dumps(again, sort_keys=True), json.dumps(self.out, sort_keys=True))   # deterministic
        self.assertTrue(all(e["key"].startswith("carespace:") for e in self.data["events"]))

    def test_organisation_from_the_ccd(self):
        self.assertTrue(all(e["sub"].endswith(ORG) for e in self.data["events"] if e["k"] in ("labitem", "visit", "document")))
        self.assertTrue(all(p[6] == ORG for s in self.data["labs"] for p in s["pts"]))
        self.assertEqual({p["src"] for p in self.data["problems"]}, {ORG})

    def test_labs(self):
        days = by_kind(self.data, "lab")
        self.assertEqual([(e["t"], e["title"], e.get("abn")) for e in days],
                         [("2026-03-02T08:30:00-06:00", f"9 lab results · {ORG}", 3),
                          ("2026-04-01T07:45:00-05:00", f"4 lab results · {ORG}", 1),
                          ("2026-04-12T12:00:00", f"1 lab result · {ORG}", 1)])
        cbc = self.data["details"][self.data["details"][days[0]["id"]]["ids"][0]]
        self.assertEqual(cbc["rows"][0], ["HGB", "11.2", "g/dL", "12.0-16.0", "L"])
        self.assertEqual(cbc["rows"][3][4], "L")                                  # below the range, no code given
        hb = series(self.data, "Hemoglobin")
        self.assertEqual((hb["n"], hb["loinc"], hb["key"]), (2, "718-7", "loinc:718-7"))   # same-day repeat counted once
        self.assertEqual(series(self.data, "CRP")["pts"][0][1], 0.5)              # "<0.5"
        uc = series(self.data, "Urine color")   # a text result: its series' text, as the other importers keep one (#851)
        self.assertEqual((uc["key"], uc["n"], uc["pts"], uc["txt"]), ("carespace:name|urine color", 0, [], [["2026-03-02T08:40:00-06:00", "Yellow"]]))
        glu = [s for s in self.data["labs"] if s["name"].startswith("Glucose, Blood")]
        self.assertEqual(sorted((s["name"], s["key"]) for s in glu),
                         [("Glucose, Blood", "loinc:2345-7|mg/dL"), (f"Glucose, Blood ({ORG})", "loinc:2345-7|mmol/L")])

    def test_ccd_tables(self):
        visits = {e["title"]: e for e in by_kind(self.data, "visit")}
        self.assertEqual(sorted(visits), ["Chart review", "Doctor visit", "Hospital visit", "Infusion, chemo 1st hr"])
        doc = self.data["details"][visits["Doctor visit"]["id"]]
        self.assertEqual(doc["dx"], "C50.911 Malignant neoplasm of breast")       # repeated diagnosis once
        self.assertIn("No visit took place", self.data["details"][visits["Chart review"]["id"]]["note"])
        self.assertEqual([(u["t"], u["title"]) for u in self.data["upcoming"]], [("2036-12-05", "Nurse visit")])
        self.assertEqual([e["title"] for e in by_kind(self.data, "med")], ["Ondansetron 8 mg tablet", "Dexamethasone 4 mg tablet"])
        self.assertEqual([p["name"] for p in self.data["problems"]], ["Malignant neoplasm of breast", "Iron deficiency anemia"])
        self.assertEqual(series(self.data, "Height")["pts"][0][1], 65.0)          # 165 cm
        self.assertEqual(self.data["clinicWeights"], [["2026-03-02T08:45:00", 150.1, ORG], ["2026-03-02T12:00:00", 150.0, ORG],
                                                      ["2026-04-01T12:00:00", 148.8, ORG]])

    def test_vitals_named_by_their_loinc_long_names(self):
        with tempfile.TemporaryDirectory() as d:
            dst = copy("full", d)
            p = os.path.join(dst, "carespace_ccd_full.xml")
            with open(p, encoding="utf-8") as f:
                xml = f.read()
            xml = xml.replace("<td>Systolic blood pressure</td>", "<td>Intravascular systolic Arterial system Pres Pt Qn</td>") \
                     .replace("<td>Diastolic blood pressure</td>", "<td>Intravascular diastolic Arterial system Pres Pt Qn</td>")
            self.assertIn("Intravascular diastolic", xml)
            with open(p, "w", encoding="utf-8") as f:
                f.write(xml)
            data = carespace.parse(reg.files_in(dst))["data"]
        self.assertEqual([p[1] for p in series(data, "Blood pressure, systolic")["pts"]], [118.0])
        self.assertEqual([p[1] for p in series(data, "Blood pressure, diastolic")["pts"]], [76.0])

    def test_documents(self):
        docs = by_kind(self.data, "document")
        self.assertEqual([(e["title"], e["sub"]) for e in docs],
                         [("Core biopsy report", f"Pathology · {ORG}"), ("Hospital summary", f"Discharge · {ORG}")])
        self.assertEqual(self.data["details"][docs[1]["id"]], {"type": "file", "url": "documents/2026-04-10_Discharge_Hospital summary_2.pdf", "ext": "pdf"})


class Edges(unittest.TestCase):
    def test_no_name_gets_a_default_and_a_warning(self):
        out = carespace.parse(files("unnamed"))
        self.assertEqual(reg.check(out, files("unnamed")), [])
        self.assertEqual(len(out["warnings"]), 2)   # (owner OK 2026-12-24)
        self.assertIn(carespace.DEFAULT_ORG, out["warnings"][0])
        self.assertIn("Rename the source", out["warnings"][0])
        self.assertTrue(all(e["sub"].endswith(carespace.DEFAULT_ORG) for e in by_kind(out["data"], "labitem")))

    def test_author_organisation_when_no_custodian(self):
        with tempfile.TemporaryDirectory() as d:
            dst = copy("unnamed", d)
            p = os.path.join(dst, "carespace_ccd.xml")
            with open(p, encoding="utf-8") as f:
                x = f.read()
            x = x.replace("<component><structuredBody>", "<author><assignedAuthor><representedOrganization><name>Pinecrest "
                          "Cancer Care</name></representedOrganization></assignedAuthor></author><component><structuredBody>", 1)
            with open(p, "w", encoding="utf-8") as f:
                f.write(x)
            out = carespace.parse(reg.files_in(dst))
        self.assertEqual(out["warnings"], [UNDATED.replace("_full", "")])   # (owner OK 2026-12-24)
        self.assertEqual(out["data"]["problems"][0]["src"], "Pinecrest Cancer Care")

    def test_without_ccd(self):
        f = {k: v for k, v in files("full").items() if not k.endswith(".xml")}
        out = carespace.parse(f)
        self.assertEqual(reg.check(out, f), [])
        self.assertTrue(any("no carespace_ccd.xml" in w for w in out["warnings"]))
        self.assertEqual({e["k"] for e in out["data"]["events"]}, {"lab", "labitem", "document"})

    def test_results_without_date_or_name(self):
        with tempfile.TemporaryDirectory() as d:
            dst = copy("unnamed", d)
            p = os.path.join(dst, "api", "lab_results.json")
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            doc["data"] += [{"name": "HGB", "value": {"value": "13"}}, {"value": {"value": "13"}, "observationDate": "2026-05-01"}]
            with open(p, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            out = carespace.parse(reg.files_in(dst))
        self.assertIn("1 lab result had no date and was left out.", out["warnings"])
        self.assertIn("1 lab result had no test name and was left out.", out["warnings"])

    def test_a_time_that_isnt_on_the_clock_is_left_out_with_a_warning(self):   # review of #1360
        """Property-style: an observationDateTz with an impossible time or day never raises (it was a TypeError at the
        sort), the same twice, leaves out that result only and says so once, not also as "had no date"."""
        for bad in ("2026-04-01T25:45:00-05:00", "2026-04-01T09:61:00-05:00", "2026-02-30T08:30:00-06:00", "2026-13-01"):
            outs = []
            for _ in range(2):
                with tempfile.TemporaryDirectory() as d:
                    dst = copy("unnamed", d)
                    p = os.path.join(dst, "api", "lab_results.json")
                    with open(p, encoding="utf-8") as f:
                        doc = json.load(f)
                    doc["data"].append({"name": "HGB", "value": {"value": "13"}, "observationDateTz": bad})
                    with open(p, "w", encoding="utf-8") as f:
                        json.dump(doc, f)
                    outs.append(carespace.parse(reg.files_in(dst)))
            self.assertEqual(outs[0], outs[1], bad)
            out = outs[0]
            self.assertEqual(len([w for w in out["warnings"] if "exist on the calendar" in w]), 1, (bad, out["warnings"]))
            self.assertFalse([w for w in out["warnings"] if "had no date" in w], (bad, out["warnings"]))
            self.assertTrue(all(isinstance(p[0], str) for s in out["data"]["labs"] for p in s["pts"] + s["txt"]), bad)

    def test_a_flag_that_says_no_way_is_kept(self):
        """#817: a report's own flag comes first. An interpretationCode "A" or "AA" (abnormal, no way) is placed by the
        range where it can be, and kept as "A" where it can't (a value inside its range, or a text result), on the point
        and the row; before, only H, HH, L and LL were read, so it was kept with none."""
        codes = {(0, "WBC"): "A", (0, "POTASSIUM"): "AA", (0, "HCT"): "A", (0, "Urine color"): "A", (0, "CREAT"): "N"}
        with tempfile.TemporaryDirectory() as d:
            dst = copy("full", d)
            p = os.path.join(dst, "api", "lab_results.json")
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            seen = collections.Counter()
            for r in doc["data"]:
                k = (seen[r["name"]], r["name"])
                seen[r["name"]] += 1
                if k in codes:
                    r["interpretationCode"] = codes[k]
            with open(p, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            out = carespace.parse(reg.files_in(dst))
        days = sorted((e for e in by_kind(out["data"], "lab")), key=lambda e: e["t"])
        rows = {r[0]: r[4] for i in out["data"]["details"][days[0]["id"]]["ids"] for r in out["data"]["details"][i]["rows"]}
        self.assertEqual({n: rows[n] for _, n in codes}, {"WBC": "A", "POTASSIUM": "AA", "HCT": "L", "Urine color": "A", "CREAT": ""})   # (owner OK 2026-12-24)
        pts = {n: series(out["data"], n)["pts"][0][4] for n in ("WBC", "Potassium, Blood", "Hematocrit", "Creatinine")}
        self.assertEqual(pts, {"WBC": "A", "Potassium, Blood": "AA", "Hematocrit": "L", "Creatinine": ""})   # (owner OK 2026-12-24)
        self.assertEqual(days[0].get("abn"), 3 + 3, "the lab day counts them: HGB, GLUCOSE and HCT were flagged before")

    def test_a_test_it_doesnt_know_is_charted_by_its_own_name(self):
        """#851: a result whose name lab-aliases.json doesn't know ("Serum Amyloid A", "eGFR") was kept in its
        report's rows alone: no series, so Labs had nothing of it and the upload said nothing. It's a series of its own
        name now, as the FHIR, C-CDA and spreadsheet importers name one (its range, flag and source as any other's), so
        it charts and the review offers to match its name; a value that isn't a number is its text result."""
        new = [{"id": "lr-901", "name": "Serum Amyloid A", "value": {"value": "12.4", "unit": "mg/L"},
                "referenceRange": {"upperLimit": 10, "unit": "mg/L"}, "referenceRangeDisplay": "<10.0", "interpretationCode": "H",
                "observationDateTz": "2026-04-01T07:45:00-05:00", "labPanelRecordId": "pn-103"},
               {"id": "lr-902", "name": "Serum Amyloid A", "value": {"value": "3,1", "unit": "mg/L"},
                "referenceRange": {"upperLimit": 10, "unit": "mg/L"}, "referenceRangeDisplay": "<10.0",
                "observationDateTz": "2026-03-02T08:30:00-06:00", "labPanelRecordId": "pn-101"},
               {"id": "lr-903", "name": "eGFR", "value": {"value": ">60", "unit": "mL/min/1.73m2"}, "referenceRangeDisplay": ">=60",
                "observationDateTz": "2026-04-01T07:45:00-05:00", "labPanelRecordId": "pn-103"},
               {"id": "lr-904", "name": "eGFR", "value": {"value": "See comment", "unit": "mL/min/1.73m2"},
                "observationDateTz": "2026-03-02T08:30:00-06:00", "labPanelRecordId": "pn-101"}]
        with tempfile.TemporaryDirectory() as d:
            dst = copy("full", d)
            p = os.path.join(dst, "api", "lab_results.json")
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            doc["data"] += new
            with open(p, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            out = carespace.parse(reg.files_in(dst))
            self.assertEqual(reg.check(out, reg.files_in(dst)), [])
        crp, egfr = series(out["data"], "Serum Amyloid A"), series(out["data"], "eGFR")
        self.assertEqual((crp["key"], crp["unit"], crp["n"]), ("carespace:name|serum amyloid a", "mg/L", 2))
        self.assertEqual([p[:7] for p in crp["pts"]], [["2026-03-02T08:30:00-06:00", 3.1, None, 10, "", "3,1", ORG],
                                                      ["2026-04-01T07:45:00-05:00", 12.4, None, 10, "H", "12.4", ORG]])
        self.assertEqual((egfr["key"], egfr["n"], [p[1:5] for p in egfr["pts"]], egfr["txt"]),
                         ("carespace:name|egfr", 1, [[60, 60, None, ""]], [["2026-03-02T08:30:00-06:00", "See comment"]]))
        self.assertEqual(series(out["data"], "CRP")["n"], 1, "a test it knows keeps its own series")
        self.assertEqual(out["warnings"], [UNDATED])   # (owner OK 2026-12-24)

    def test_a_range_given_as_text_alone(self):
        """#836: a result whose range is only displayed ("<16.0", no lowerLimit or upperLimit) is read through the one
        range parser (common.range_text), its edge kept: it was dropped, no range and no flag on Labs while the drawer
        showed the text beside the value. The row keeps the text as displayed."""
        got = []
        for value, text in (("16.0", "<16.0"), ("16.0", "less than 16.0"), ("16.0", "<=16.0"), ("12.0", ">12.0"), ("12.0", "≥ 12.0"),
                            ("11.2", "12.0-16.0 g/dL"), ("13", "See note")):
            with tempfile.TemporaryDirectory() as d:
                dst = copy("full", d)
                p = os.path.join(dst, "api", "lab_results.json")
                with open(p, encoding="utf-8") as f:
                    doc = json.load(f)
                hgb = doc["data"][0]   # the first HGB, 11.2 against 12.0-16.0
                hgb.update(value={"value": value, "unit": "g/dL"}, referenceRange={"unit": "g/dL"}, referenceRangeDisplay=text, interpretationCode=None)
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(doc, f)
                out = carespace.parse(reg.files_in(dst))
            pt = series(out["data"], "Hemoglobin")["pts"][0]
            row = next(r for e in out["data"]["details"].values() if isinstance(e, dict) for r in e.get("rows") or [] if r[0] == "HGB" and r[1] == value)
            got.append([pt[2], pt[3], pt[4], (pt[7:] or [""])[0], row[3]])
        self.assertEqual(got, [[None, 16, "H", "<", "<16.0"], [None, 16, "H", "<", "less than 16.0"], [None, 16, "", "", "<=16.0"],
                               [12, None, "L", ">", ">12.0"], [12, None, "", "", "≥ 12.0"], [12, 16, "L", "", "12.0-16.0 g/dL"],
                               [None, None, "", "", "See note"]])

    def edited(self, case="full", ccd=lambda x: x, rows=()):
        """What parse() gives for a copy of the export with its C-CDA edited and lab results added."""
        with tempfile.TemporaryDirectory() as d:
            dst = copy(case, d)
            p, q = os.path.join(dst, "carespace_ccd_full.xml"), os.path.join(dst, "api", "lab_results.json")
            with open(p, encoding="utf-8") as f:
                x = f.read()
            with open(p, "w", encoding="utf-8") as f:
                f.write(ccd(x))
            with open(q, encoding="utf-8") as f:
                doc = json.load(f)
            doc["data"] += [{**doc["data"][0], **r} for r in rows]
            with open(q, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            out = carespace.parse(reg.files_in(dst))
        self.assertEqual(reg.check(out), [])
        return out

    def test_weights_and_temperatures_by_their_unit(self):
        """A temperature in Celsius was charted as Fahrenheit, and a weight in any unit but kg as pounds; one in a unit
        not known is left out, and said."""
        def change(weight, temp):
            return lambda x: x.replace("<td>150 lb</td>", f"<td>{weight}</td>").replace("<td>98.6 F</td>", f"<td>{temp}</td>")
        for weight, temp, lb, f in (("150 lb", "98.6 F", 150.0, 98.6), ("68 kgs", "37.2 C", 149.9, 99.0), ("2400 oz", "37.2 °C", 150.0, 99.0),
                                    ("150 [lb_av]", "98.6 deg F", 150.0, 98.6), ("150", "98.6", 150.0, 98.6), ("150 lb.", "98.6 °F (oral)", 150.0, 98.6)):
            with self.subTest(weight=weight, temp=temp):
                out = self.edited(ccd=change(weight, temp))
                self.assertIn(["2026-03-02T12:00:00", lb, ORG], out["data"]["clinicWeights"])
                self.assertEqual([p[1] for p in series(out["data"], "Temperature")["pts"]], [f])
                self.assertEqual(out["warnings"], [UNDATED])   # (owner OK 2026-12-24)
        out = self.edited(ccd=change("9 firkins", "310 K"))
        self.assertNotIn("2026-03-02T12:00:00", [w[0] for w in out["data"]["clinicWeights"]])
        self.assertNotIn("Temperature", [s["name"] for s in out["data"]["labs"]])
        self.assertEqual(out["warnings"], [UNDATED, "2 readings in a unit Sanguity doesn't know were left out: temperature (K), weight (firkins)."])   # (owner OK 2026-12-24)

    def test_the_same_value_twice_in_a_day_is_two_points(self):
        rows = [{"observationDateTz": "2026-03-02T19:00:00-06:00"}, {"observationDateTz": "2026-03-02T19:00:00-06:00"}]
        hb = series(self.edited(rows=rows)["data"], "Hemoglobin")   # 08:30's 11.2 again at 19:00, there twice
        self.assertEqual([p[:2] for p in hb["pts"]], [["2026-03-02T08:30:00-06:00", 11.2], ["2026-03-02T19:00:00-06:00", 11.2], ["2026-04-01T07:45:00-05:00", 12.4]])

    def test_a_medicine_without_a_date_is_said(self):
        """One listed with no date, or with one Sanguity can't read, was dropped without a word. It's named, with what to do; one marked as
        entered in error isn't, nor one whose date isn't on the calendar, which has a note of its own."""
        cream = "<td>Fictional undated cream</td><td>Apply twice daily</td><td></td><td>Active</td>"
        row = lambda name, date, status="Active": f"<td>{name}</td><td>Apply twice daily</td><td>{date}</td><td>{status}</td>"   # noqa: E731
        out = self.edited(ccd=lambda x: x.replace(cream, "</tr><tr>".join((row("Placebex", ""), row("Fictorin", "Unknown"), row("Examplo", "", "Entered in error"), row("", "")))))
        self.assertEqual(out["warnings"], [UNDATED.replace("Fictional undated cream: it has", "Placebex, Apply twice daily: they have")
                                           .replace("Add it", "Add them").replace("it was started, to keep it", "each was started, to keep them"),
                                           UNDATED.replace("Fictional undated cream", "Fictorin").replace("no start date", "no start date Sanguity can read")])
        self.assertEqual([e["title"] for e in by_kind(out["data"], "med")], ["Ondansetron 8 mg tablet", "Dexamethasone 4 mg tablet"])
        note, = self.edited(ccd=lambda x: x.replace(cream, "</tr><tr>".join(row(f"Placebex {n}" + "x" * 200 * (n == 1), "") for n in range(500))))["warnings"]
        self.assertIn(f"left out Placebex 0, Placebex 1{'x' * 139}…, Placebex 2, ", note)
        self.assertIn("Placebex 19 and 480 more: they have no start date.", note)
        out = self.edited(ccd=lambda x: x.replace(cream, row("Placebex", "2026-02-30")))
        self.assertEqual((len(out["warnings"]), "exist on the calendar" in out["warnings"][0]), (1, True), out["warnings"])

    def test_allergies_and_vaccines_are_read_or_named(self):
        """They were dropped without a word: read where the section has entries, as a C-CDA's are; one that is only a
        table to read, and any other section, is named with how many rows it has."""
        add = lambda body: lambda x: x.replace("</structuredBody>", f"<component>{body}</component></structuredBody>")   # noqa: E731
        table = "<text><table><thead><tr><th>Allergen</th></tr></thead><tbody><tr><td>Penicillin</td></tr><tr><td>Latex</td></tr></tbody></table></text>"
        entry = ('<entry><act classCode="ACT" moodCode="EVN"><id root="1.2.4" extension="a1"/><statusCode code="active"/><entryRelationship typeCode="SUBJ"><observation>'
                 '<effectiveTime><low value="20200101"/></effectiveTime><participant typeCode="CSM"><participantRole><playingEntity><code code="7980" displayName="Penicillin G"/>'
                 '</playingEntity></participantRole></participant></observation></entryRelationship></act></entry>')
        read = self.edited(ccd=add(f'<section><code code="48765-2"/><title>ALLERGIES</title>{table}{entry}</section>'))
        allergy, = [p for p in read["data"]["problems"] if p["type"] == "Allergy"]
        self.assertEqual((allergy["name"], allergy["src"], allergy["key"], allergy["ver"]), ("Allergy: Penicillin G", ORG, "ccda:1.2.4^a1", {"source": ORG}))
        self.assertEqual(read["warnings"], [UNDATED])   # (owner OK 2026-12-24)
        gone = self.edited(ccd=lambda x: add(f'<section><code code="48765-2"/><title>ALLERGIES</title>{table}{entry}</section>'.replace('"active"', '"nullified"'))(x)
                           .replace("<td>Dexamethasone 4 mg tablet</td><td>Take 2 tablets by mouth the day after infusion</td><td>2026-03-16</td><td>Completed",
                                    "<td>Dexamethasone 4 mg tablet</td><td>Take 2 tablets by mouth the day after infusion</td><td>2026-03-16</td><td>Entered in error")
                           .replace("<td>2026-03-02</td><td>Active</td></tr></tbody></table></text></section></component><component><section><title>VITAL",
                                    "<td>2026-03-02</td><td>Entered in Error</td></tr></tbody></table></text></section></component><component><section><title>VITAL"))["data"]
        self.assertEqual(([p["name"] for p in gone["problems"]], [e["title"] for e in by_kind(gone, "med")]),
                         (["Malignant neoplasm of breast"], ["Ondansetron 8 mg tablet"]), "what's withdrawn or entered in error isn't there")
        named = self.edited(ccd=add(f"<section><title>ALLERGIES</title>{table}</section>"))
        self.assertEqual(len(named["data"]["problems"]), 2)
        self.assertEqual(named["warnings"], [UNDATED, "The export's sections Sanguity doesn't read were left out: ALLERGIES (2 entries). "   # (owner OK 2026-12-24)
                                             "Add what you need from them by hand."])

    def test_repeated_rows_are_left_out_not_keyed_twice(self):
        with tempfile.TemporaryDirectory() as d:
            dst = copy("full", d)
            p = os.path.join(dst, "carespace_ccd_full.xml")
            with open(p, encoding="utf-8") as f:
                x = f.read()
            row = "<tr><td>Iron deficiency anemia</td><td>Diagnosis</td><td>2026-03-02</td><td>Active</td></tr>"
            with open(p, "w", encoding="utf-8") as f:
                f.write(x.replace(row, row * 2))
            out = carespace.parse(reg.files_in(dst))
        self.assertEqual(reg.check(out), [])
        self.assertEqual(len(out["data"]["problems"]), 2)
        self.assertIn("1 entry repeated another exactly and was left out.", out["warnings"])

    def test_unreadable_input(self):
        for name, body, msg in [("api/lab_results.json", "{not json", "isn't readable JSON"),
                                ("api/lab_panels.json", '{"rows": []}', 'no "data" list'),
                                ("carespace_ccd_full.xml", "<ClinicalDocument", "not well-formed XML"),
                                ("carespace_ccd_full.xml", '<!DOCTYPE x [<!ENTITY a "b">]><x/>', "DOCTYPE"),
                                ("carespace_ccd_full.xml", "<x/>", "not an HL7 C-CDA")]:
            with self.subTest(file=name, body=body), tempfile.TemporaryDirectory() as d:
                dst = copy("full", d)
                with open(os.path.join(dst, *name.split("/")), "w", encoding="utf-8") as f:
                    f.write(body)
                with self.assertRaisesRegex(ValueError, msg):
                    carespace.parse(reg.files_in(dst))
        # (#1186) a CCD, or a JSON file, that would take far more memory than an export's: 9 MB of tags with an
        # attribute each was a tree of 350 MB, 8 MB of "[]," 200 MB of lists (each from a zip within the zip-bomb rule)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded
        for name, body, msg in [("carespace_ccd_full.xml", '<ClinicalDocument xmlns="urn:hl7-org:v3">' + '<a b="x"/>' * 900_000
                                 + "</ClinicalDocument>", "health summary does (over 320 MB)"),
                                ("api/lab_results.json", '{"data": [' + "[]," * 2_800_000 + "[]]}", "health record does")]:
            with self.subTest(file=name), tempfile.TemporaryDirectory() as d:
                dst = copy("full", d)
                with open(os.path.join(dst, *name.split("/")), "w", encoding="utf-8") as f:
                    f.write(body)
                r = bounded.run(carespace.parse, reg.files_in(dst), seconds=60, memory_mb=400)
                self.assertFalse(r.ok, r)
                self.assertRegex(r.why, f"^(?:ValueError|TooLarge): {re.escape(name)} would take more of the server's memory to read "
                                        f"than a {re.escape(msg)}")
        with self.assertRaisesRegex(ValueError, "isn't a CareSpace export"):
            carespace.parse({})

    def test_a_utf16_ccd_declaring_an_entity_is_refused(self):
        """(#1535) the CCD's declaration check was a byte search, which UTF-16 text without a byte-order mark got past;
        it's the parser's own now (through ccda's loader). The same CCD in UTF-16, declaring nothing, still reads."""
        for enc in ("utf-16-be", "utf-16-le", "utf-16"):
            with self.subTest(enc=enc), tempfile.TemporaryDirectory() as d:
                dst = copy("full", d)
                p = os.path.join(dst, "carespace_ccd_full.xml")
                with open(p, encoding="utf-8") as f:
                    body = f.read().replace('encoding="UTF-8"', 'encoding="UTF-16"')
                want = carespace.parse(files("full"))
                with open(p, "wb") as f:
                    f.write(body.encode(enc))
                self.assertEqual(json.dumps(carespace.parse(reg.files_in(dst)), sort_keys=True),
                                 json.dumps(want, sort_keys=True))
                with open(p, "wb") as f:
                    f.write(body.replace("<ClinicalDocument", '<!DOCTYPE ClinicalDocument [<!ENTITY a "b">]>\n'
                                         "<ClinicalDocument", 1).encode(enc))
                with self.assertRaisesRegex(ValueError, r"^carespace_ccd_full\.xml contains a DOCTYPE or ENTITY "
                                            r"declaration\. Health summaries never need one, and it can be used to "
                                            r"attack the server, so the file was not read\.$"):
                    carespace.parse(reg.files_in(dst))

    def test_files_over_25_mb_are_refused_with_their_size(self):
        """(#1218) the CCD is parsed whole in memory at about 22 times its size (a 60 MB one took 1.3 GB) and import
        jobs have no memory ceiling: a CCD, or a results file, over 25 MB is refused, and the refusal says the size."""
        for name, what in [("carespace_ccd_full.xml", "a health summary"), ("api/lab_results.json", "a portal export")]:
            with self.subTest(file=name), tempfile.TemporaryDirectory() as d:
                dst = copy("full", d)
                p = os.path.join(dst, *name.split("/"))
                with open(p, encoding="utf-8") as f:
                    body = f.read()
                body = (body.replace("</ClinicalDocument>", "<!--" + " " * (25 * 1024 ** 2) + "--></ClinicalDocument>")
                        if name.endswith(".xml") else body + " " * (25 * 1024 ** 2))
                with open(p, "w", encoding="utf-8") as f:
                    f.write(body)
                with self.assertRaisesRegex(ValueError, f"^{re.escape(name)} is larger than 25 MB, too large for {what}\\.$"):
                    carespace.parse(reg.files_in(dst))


def normalise(data, url=lambda u: u):
    """What build.py and the importer must agree on: events (without ids and keys) with their details, the lab
    series, upcoming visits, problems and clinic weights. Lab days list their items by content instead of id."""
    ev = {e["id"]: e for e in data["events"]}
    strip = lambda e: {k: v for k, v in e.items() if k not in ("id", "key")}   # noqa: E731
    out = []
    for e in data["events"]:
        d = dict(data["details"].get(e["id"]) or data["details"].get(str(e["id"])) or {})
        if d.get("type") == "labday":
            d["ids"] = [strip(ev[i]) for i in d["ids"]]
        if d.get("type") == "file":
            d["url"] = url(d["url"])
        out.append({**strip(e), "detail": d})
    return {"events": sorted(out, key=lambda x: json.dumps(x, sort_keys=True)),
            "labs": [{k: v for k, v in s.items() if k != "key"} for s in data["labs"]],
            "upcoming": [{k: v for k, v in u.items() if k != "key"} for u in data["upcoming"]],
            "problems": [{k: v for k, v in p.items() if k != "key"} for p in data["problems"]],
            "clinicWeights": data["clinicWeights"]}


class BuildParity(unittest.TestCase):
    """The plug-in reads a fictional export as build.py does (the fixture's one upcoming visit is in 2036, since
    build.py compares with today and the importer with the export's date)."""

    def run_build(self, case, org):
        if os.path.exists(os.path.join(ROOT, "corrections.json")):
            self.skipTest("a corrections.json next to build.py changes its output")
        with tempfile.TemporaryDirectory() as d:
            for sub, name, body in [("test-results", "x_test_results_raw.json", {"groups": [], "details": {}}),
                                    ("messages", "x_messages.json", {"details": {}, "list": {}}),
                                    ("letters", "x_letters.json", {"letters": []})]:
                os.makedirs(os.path.join(d, "mychart", sub))
                with open(os.path.join(d, "mychart", sub, name), "w", encoding="utf-8") as f:
                    json.dump(body, f)
            shutil.copytree(os.path.join(FIX, case), os.path.join(d, "carespace-export"))
            with open(os.path.join(d, "sources.json"), "w", encoding="utf-8") as f:
                json.dump({"primary": {"dir": "mychart"}, "carespace": {"dir": "carespace-export", "org": org, "tag": org}}, f)
            env = {k: v for k, v in os.environ.items() if k != "RECORDS_ROOT"}
            subprocess.run([sys.executable, "-I", os.path.join(ROOT, "build.py"), "--config", os.path.join(d, "sources.json"),
                            "--out", os.path.join(d, "data.json")], check=True, stdout=subprocess.DEVNULL, env=env)
            with open(os.path.join(d, "data.json"), encoding="utf-8") as f:
                return json.load(f)

    def compare(self, case, org):
        built = self.run_build(case, org)
        mine = json.loads(json.dumps(carespace.parse(files(case))["data"]))
        self.assertTrue(built["events"])
        a = normalise(built, url=lambda u: re.sub(r"^records/carespace-export/", "", u))
        self.assertEqual(normalise(mine), a)

    def test_full(self):
        self.compare("full", ORG)

    def test_unnamed(self):
        self.compare("unnamed", carespace.DEFAULT_ORG)


class NonAsciiDigits(unittest.TestCase):
    def test_a_time_or_document_name_in_other_digits_is_refused(self):   # #1866
        self.assertIsNone(carespace._cda_time("\u0662\u0660\u0662\u0666\u0660\u0663\u0660\u0662"))
        self.assertIsNone(carespace.DOC_RE.search("\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662_Dr_Visit.pdf"))
        self.assertEqual(carespace._cda_time("20260302"), "2026-03-02T12:00:00")


class MixedDigits(unittest.TestCase):
    def test_a_value_in_mixed_digits_is_refused_whole(self):   # #1866
        from server.importers import common
        self.assertIsNone(common.number_text("1\u0662"))
        self.assertIsNone(re.match(rf"\s*({common.NUMBER})\s*([a-zA-Z%/]*)", "1\u0662\u0660 bpm"))
        self.assertEqual(re.match(rf"\s*({common.NUMBER})", "120 bpm")[1], "120")


if __name__ == "__main__":
    unittest.main()
