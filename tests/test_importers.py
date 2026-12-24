#!/usr/bin/env python3
"""Importer tests: the registry (best match, nothing matched, ties), every importer against its fixtures, the
shared helpers, and that build.py still writes exactly what it did, with the standard library alone.

Fixtures (fictional, never anyone's real records) live in tests/fixtures/importers/<NAME>/<case>/, one folder per
upload. The registry must pick <NAME> for each, and parse() must keep to the contract. An optional
<case>.expected.json next to the folder holds the exact {"data", "warnings"} parse() should return. A new importer
needs no change here: add its module and a fixture folder.

  python -m unittest discover -s tests -p "test_importer*.py" -v
"""
import unittest.mock
import glob, json, os, re, shutil, subprocess, sys, tempfile, types, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
sys.path.insert(0, ROOT)

from server import importers as reg   # noqa: E402
from server.importers import _people, common   # noqa: E402
from server.importers import csv_labs   # noqa: E402


def fake(name, score, data=None):
    """A stand-in importer that always scores `score`."""
    def detect(files):
        if isinstance(score, Exception):
            raise score
        return score
    return types.SimpleNamespace(NAME=name, LABEL=name.title(), detect=detect,
                                 parse=lambda files: {"data": data or {"events": [], "details": {}, "labs": [], "costs": []},
                                                      "warnings": [f"read by {name}"]})


FILES = {"a.txt": "/nowhere/a.txt"}


class NotBlood(unittest.TestCase):
    """The list's labs are blood tests: without a LOINC code, one of its names in a panel or a specimen of something else
    is another test, charted apart (common.series_name). Where nothing says, or a code does, as before."""
    def test_what_a_panel_or_specimen_says(self):
        for name, code, where, want in (
                ("GLUCOSE", None, ["Urinalysis, Complete"], "Glucose (urine)"), ("Creatinine", None, ["Microalb/Creat Ratio"], "Creatinine (urine)"),
                ("Glucose", None, ["CSF"], "Glucose (CSF)"), ("White Blood Cell Count", None, ["Cell count, CSF"], "WBC (CSF)"),
                ("Albumin", None, ["Stool, with occult blood"], "Albumin (stool)"), ("Glucose", None, ["Pleural fluid"], "Glucose (body fluid)"),
                ("HGB", None, ["Urinalysis"], "Hemoglobin (urine)"), ("Hemoglobin", None, ["Stool, immunochemical"], "Hemoglobin (stool)"),
                ("Hemoglobin", None, ["CMP + UA"], "Hemoglobin"), ("Hemoglobin", "718-7", ["Urinalysis"], "Hemoglobin"),
                ("GLUCOSE", None, ["CBC"], "Glucose, Blood"), ("GLUCOSE", None, [None, ""], "Glucose, Blood"),
                ("GLUCOSE", None, ["Blood", "Urinalysis"], "Glucose, Blood"),
                ("Creatinine", None, ["Creatinine clearance, 24 hour urine"], "Creatinine"),   # either: as before
                ("Glucose", "2345-7", ["Urinalysis"], "Glucose, Blood"),   # its code
                ("Glucose, Blood", None, ["Urinalysis"], "Glucose, Blood"), ("Sodium, Urine, Random", None, ["Urine"], "Sodium, Random Urine"),
                ("eGFR CKD-EPI", None, ["Albumin, urine"], "CKD-EPI eGFR"), ("Ketones", None, ["Urinalysis"], "Ketones")):   # (not the list's)
            with self.subTest(name=name, where=where):
                self.assertEqual(common.series_name(name, code, *where), want)
        self.assertEqual([common.specimen_base(n) for n in ("Glucose (urine)", "WBC (CSF)", "Glucose (mmol/L)", "Ketones (urine)", "Glucose, Blood", None)],
                         ["Glucose, Blood", "WBC", None, None, None, None])

    def test_a_panel_of_more_than_the_specimen_is_the_blood_tests(self):
        """A panel's words tell a result apart only where they name nothing but what was measured in the specimen: one that
        holds a urinalysis beside a blood panel says nothing of each result, and leaves them the blood tests they were."""
        for panel in ("KIDNEY PROFILE WITH URINE ALBUMIN", "CMP14+LP+CBC/D/Plt+UA/M", "CMP, CBC, Urinalysis", "CMP + UA", "CMP (no UA)", "Renal panel with microalbumin",
                      "Prenatal panel w/ urine culture", "CBC w/ stool occult blood", "Ur & Cr", "Uric Acid (UA)", "Cell count + UA", "Creatinine (no UA)", "Hepatitis B and stool culture"):
            with self.subTest(panel):
                self.assertEqual([common.series_name(n, None, panel) for n in ("CREATININE", "WBC")], ["Creatinine", "WBC"])
        for panel, want in (("UA/M w/rflx Culture, Routine", "urine"), ("Urinalysis, Complete w/Reflex to Culture", "urine"), ("URINALYSIS WITHOUT MICROSCOPIC", "urine"),
                            ("MICROALBUMIN, RANDOM URINE (W/CREATININE)", "urine"), ("Protein/Creat Ratio, 24hr Urine", "urine"), ("POCT urine dipstick", "urine"),
                            ("Creatinine, Urine", "urine"), ("Cell Count and Differential, CSF", "CSF"), ("Joint fluid cell count", "body fluid"), ("Stool culture", "stool")):
            with self.subTest(panel):
                self.assertEqual(common.series_name("CREATININE", None, panel), f"Creatinine ({want})")
        # a specimen field names the specimen in any words, and before the panel
        self.assertEqual(common.series_name("CREATININE", None, "CMP + UA", specimen="Urine, midstream, sterile container"), "Creatinine (urine)")
        self.assertEqual(common.series_name("CREATININE", None, "Urinalysis", specimen="Venous blood"), "Creatinine")

    def labs(self, name, edit):
        """The lab series of a fixture's upload, its files changed by edit(folder)."""
        with tempfile.TemporaryDirectory() as d:
            up = os.path.join(d, "up")
            shutil.copytree(os.path.join(FIXTURES, "importers", *name.split("/")), up)
            edit(up)
            return {s["name"]: s for s in reg.run(reg.files_in(up))["data"]["labs"]}

    def test_each_importer_reads_its_panel(self):
        def fhir(up):
            shutil.rmtree(up)
            os.makedirs(up)
            obs = lambda i, v, spec: {"resource": {"resourceType": "Observation", "id": i, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],   # noqa: E731
                                                   "code": {"text": "Glucose", "coding": [{"system": "urn:lab", "code": "GLU"}]}, "specimen": {"display": spec},
                                                   "effectiveDateTime": "2026-03-04T08:00:00Z", "valueQuantity": {"value": v, "unit": "mg/dL"}}}
            with open(os.path.join(up, "b.json"), "w", encoding="utf-8") as f:
                json.dump({"resourceType": "Bundle", "type": "collection", "entry": [obs("a", 95, "Venous blood"), obs("b", 250, "Urine")]}, f)

        def mychart(up):
            p = os.path.join(up, "test-results", "willowbrook_test_results_raw.json")
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            comp = lambda v: [{"componentInfo": {"name": "Glucose", "units": "mg/dL", "componentID": f"c{v}"}, "componentResultInfo": {"value": str(v), "numericValue": v}}]   # noqa: E731
            doc = {**doc, "groups": [], "details": {k: {"orderName": order, "results": [{"name": order, "orderMetadata": {
                "prioritizedInstantISO": "2026-03-04T08:00:00Z", "resultType": 1}, "resultComponents": comp(v)}]} for k, order, v in (("a", "Basic metabolic panel", 95), ("b", "Urinalysis", 250))}}
            with open(p, "w", encoding="utf-8") as f:
                json.dump(doc, f)

        def carespace(up):
            for name, rows in (("lab_panels", [{"id": "1", "testName": "CMP"}, {"id": "2", "testName": "Urinalysis"}]),
                               ("lab_results", [{"name": "Glucose", "labPanelRecordId": i, "observationDate": "2026-03-04T08:00:00", "value": {"value": v, "unit": "mg/dL"}}
                                                for i, v in (("1", "95"), ("2", "250"))])):
                with open(os.path.join(up, "api", name + ".json"), "w", encoding="utf-8") as f:
                    json.dump({"data": rows}, f)

        def ccda(up):
            p = os.path.join(up, "harbor-view-ccd.xml")
            org = lambda panel, v: (f'<entry><organizer classCode="BATTERY" moodCode="EVN"><id root="1.2.3" extension="{v}"/><code displayName="{panel}"/><statusCode code="completed"/>'   # noqa: E731
                                    '<component><observation classCode="OBS" moodCode="EVN"><code code="GLU" codeSystem="1.2.3.4" displayName="Glucose"/>'
                                    f'<effectiveTime value="20260304080000"/><value xsi:type="PQ" value="{v}" unit="mg/dL"/></observation></component></organizer></entry>')
            with open(p, "w", encoding="utf-8") as f:
                f.write('<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><typeId root="2.16.840.1.113883.1.3" extension="POCD_HD000040"/>'
                        '<templateId root="2.16.840.1.113883.10.20.22.1.2"/><component><structuredBody><component><section><templateId root="2.16.840.1.113883.10.20.22.2.3.1"/>'
                        '<code code="30954-2" codeSystem="2.16.840.1.113883.6.1"/>' + org("CMP", 95) + org("Urinalysis", 250)
                        + '</section></component></structuredBody></component></ClinicalDocument>')
        for fixture, edit, keys in (("fhir/bundle", fhir, ("fhir:urn:lab|GLU", "fhir:urn:lab|GLU|urine")),
                                    ("epic-mychart/willowbrook-export", mychart, ("loinc:2345-7", "epic-mychart:name|glucose (urine)")),
                                    ("carespace/full", carespace, ("loinc:2345-7", "carespace:name|glucose (urine)")),
                                    ("ccda/harbor-view-ccd", ccda, ("ccda:1.2.3.4|GLU", "ccda:1.2.3.4|GLU|urine"))):
            with self.subTest(fixture):
                labs = self.labs(fixture, edit)
                got = {n: ([p[1] for p in s["pts"]], s["key"]) for n, s in labs.items() if n.startswith("Glucose")}
                self.assertEqual(got, {"Glucose, Blood": ([95], keys[0]), "Glucose (urine)": ([250], keys[1])})


class Registry(unittest.TestCase):
    def test_best_match(self):
        hit = reg.match(FILES, [fake("low", 0.3), fake("high", 0.9), fake("none", 0.0)])
        self.assertEqual(hit["importer"].NAME, "high")
        self.assertEqual(hit["score"], 0.9)
        self.assertEqual(hit["tied"], [])
        self.assertEqual(reg.run(FILES, modules=[fake("low", 0.3), fake("high", 0.9)])["importer"], "high")

    def test_nothing_matched(self):
        self.assertIsNone(reg.match(FILES, [fake("a", 0.0), fake("b", 0.0)])["importer"])
        self.assertIsNone(reg.match(FILES, [fake("a", reg.THRESHOLD / 2)])["importer"])   # below the threshold
        self.assertIsNone(reg.match(FILES, [])["importer"])
        with self.assertRaisesRegex(ValueError, "None of the importers recognised these files"):
            reg.run(FILES, modules=[fake("a", 0.0)])
        with self.assertRaisesRegex(ValueError, "empty"):
            reg.run({}, modules=[fake("a", 1.0)])

    def test_whose_records_an_upload_says_it_holds(self):
        """The name and birth date each kind of file gives, each person once; beside the profile's, in words."""
        fix = os.path.join(ROOT, "tests", "fixtures", "importers")

        def heard(mod, files):
            with common.whose_heard() as whom:
                self.assertEqual(set(mod.parse(files)), {"data", "warnings"}, "nothing of it in what's kept")
            return [(p["name"], p["born"]) for p in _people.distinct([{"name": n, "born": b} for n, b in whom])]
        for folder, want in (("fhir/bundle", [("Robin Example", "1980-04-02")]), ("ccda/maple-grove-ccd", [("Robin Example", "")]),
                             ("carespace/full", [("Robin Example", "")]), ("sanguity/export", [("Example Person", "")])):
            with self.subTest(folder):
                files = reg.files_in(os.path.join(fix, folder))
                self.assertEqual(heard(reg.match(files)["importer"], files), want)
        for name, want in (("quest", ("TESTPERSON, MARGOT", "1971-04-12")), ("labcorp", ("Testperson, Jordan R", "1980-09-02"))):
            files = {f"{name}.pdf": os.path.join(fix, "pdf-labs", f"{name}.pdf")} if os.path.isfile(os.path.join(fix, "pdf-labs", f"{name}.pdf")) \
                else reg.files_in(os.path.join(fix, "pdf-labs", name))
            self.assertEqual(heard(reg.get("pdf-labs"), files), [want])

        ann, bob = _people.person("Ann Roe", "19800402"), _people.person("Bob  Roe", "1950-01-01")
        self.assertEqual(ann, {"name": "Ann Roe", "born": "1980-04-02"})
        self.assertEqual([_people.person("", b)["born"] for b in ("1980", "1980-13-01", None)], ["", "", ""])
        self.assertEqual(_people.distinct([ann, _people.person("ROE, ANN Q"), _people.person("", "1980-04-02"), bob, "x", {"name": 5}]),
                         [{"name": "ROE, ANN Q", "born": "1980-04-02"}, bob, {"name": "5", "born": ""}])
        self.assertIsNone(_people.said([], "Ann", ""))
        self.assertEqual(_people.said([ann], "Ánn", "1980-04-02"), {"text": ["This upload says its records are of Ann Roe, born Apr 2, 1980."], "differs": False})
        self.assertEqual(_people.said([ann], "Bob Roe", "1950-01-01"),
                         {"text": ["This upload says its records are of Ann Roe, born Apr 2, 1980.", "This profile's birth date is another: Jan 1, 1950.",
                                   "This profile has another name: Bob Roe."], "differs": True})
        two = _people.said([ann, bob], "", "")
        self.assertEqual((two["text"], two["differs"]), (["This upload holds records of 2 people: Ann Roe, born Apr 2, 1980; Bob Roe, born Jan 1, 1950. "
                                                         "Adding it puts them all in this profile."], True))
        B = "1980-04-02"
        same = lambda *xs: _people.distinct([{"name": n, "born": b} for n, b in xs])   # noqa: E731
        for xs in ((("Robin Q Example", B), ("Robin Quentin Example", B)), (("Ann O'Brien", B), ("ANN OBRIEN", B)), (("Søren Kjær", B), ("Soren Kjaer", B)),
                   (("", B), ("Example, Robin", "")), (("Example, Robin", ""), ("", B)), (("Robin Example", ""), ("", B), ("Robin Example", B))):
            self.assertEqual([p["born"] for p in same(*xs)], [B], xs)
        self.assertFalse(_people.same_name("Ann Roe", "Amy Roe"))
        self.assertFalse(_people.same_name("Ann A Roe", "Amy B Roe"))
        self.assertEqual(_people.said(same(("Ann Smith", B), ("Ann Jones", B)), "Ann Jones", B),
                         {"text": ["This upload gives more than one name: Ann Smith; Ann Jones, born Apr 2, 1980. If they aren't one person, adding it puts "
                                   "them all in this profile."], "differs": True})
        self.assertIn("records of 2 people: Ann Smith or Ann Jones, born Apr 2, 1980; Bob Roe, born", _people.said(
            same(("Ann Smith", B), ("Ann Jones", B), ("Bob Roe", "1950-01-01")), "", "")["text"][0])
        self.assertEqual(_people.said(same(("", B)), "Ann", B)["text"], ["This upload says its records are of someone born Apr 2, 1980."])
        self.assertIn("more than 10 people", _people.said(_people.distinct([{"name": chr(97 + i) * 3, "born": f"19{50 + i}-01-01"} for i in range(20)]), "", "")["text"][0])
        for xs, want in (((("Ann Smith", ""), ("Ann Jones", "")), "Ann Smith; Ann Jones. If"),   # with one birth date or none, no one is counted
                         ((("", B), ("Smith, Ann", ""), ("Jones, Ann", "")), "Smith, Ann; Jones, Ann, and the birth date Apr 2, 1980. If")):
            got = _people.said(same(*xs), "", "")
            self.assertTrue(got["differs"])
            self.assertTrue(got["text"][0].startswith("This upload gives more than one name: " + want), got)
        self.assertIn("at least 2 people: Ann Roe, born Apr 2, 1980; Bob Roe, born Jan 1, 1950; Kim Other.", _people.said(
            same(("Ann Roe", B), ("Bob Roe", "1950-01-01"), ("Kim Other", "")), "", "")["text"][0])

    def test_spreadsheets_nothing_reads_are_refused_in_the_lab_spreadsheets_words(self):   # #1383
        d = tempfile.mkdtemp(prefix="sanguity-refusal-")
        self.addCleanup(shutil.rmtree, d, True)

        def write(rel, body):
            path = os.path.join(d, rel)
            with open(path, "wb") as f:
                f.write(body.encode() if isinstance(body, str) else body)
            return path

        files = {"lab 1383.csv": write("lab 1383.csv", "Date,Lab test\n2025-03-14,Hemoglobin (fictional)\n")}
        seen = []
        with self.assertRaises(ValueError) as cm:
            reg.read(seen.append, None, files, False)
        self.assertEqual((seen, str(cm.exception)), (["csv"], csv_labs.refusal(files)))
        self.assertIn("no column for the result value", str(cm.exception))
        near = {"near 1383.csv": write("near 1383.csv", "Date,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n")}
        seen = []
        got = reg.read(seen.append, None, near, False)
        self.assertEqual((seen, got["importer"], got["problems"]), (["csv"], "csv", []))
        self.assertIn("near 1383.csv", got["columns"])
        files["photo.jpg"] = write("photo.jpg", b"\xff\xd8not records")   # not spreadsheets alone: nothing answers
        seen = []
        self.assertIsNone(reg.read(seen.append, None, files, False))
        self.assertEqual(seen, [])
        self.assertIsNone(reg.match({"lab 1383.csv": files["lab 1383.csv"]})["importer"])   # matching itself is unchanged
        with self.assertRaises(ValueError) as cm:   # a named importer: its own parse's words, never a refusal
            reg.read(seen.append, "csv", {"lab 1383.csv": files["lab 1383.csv"]}, False)
        self.assertIn("no column for the result value", str(cm.exception))
        self.assertNotIn(csv_labs.NEEDS, str(cm.exception))
        self.assertEqual(seen, ["csv"])

    def test_ties_go_to_the_first_name_and_say_so(self):
        mods = [fake("zeta", 0.8), fake("alpha", 0.8), fake("mid", 0.5)]
        for order in (mods, mods[::-1]):
            hit = reg.match(FILES, order)
            self.assertEqual(hit["importer"].NAME, "alpha")
            self.assertEqual([m.NAME for m in hit["tied"]], ["zeta"])
        out = reg.run(FILES, modules=mods)
        self.assertEqual(out["importer"], "alpha")
        self.assertIn("Zeta", out["warnings"][0])
        self.assertEqual(out["warnings"][1:], ["read by alpha"])

    def test_detect_that_raises_or_overshoots(self):
        with self.assertLogs("sanguity.importers", "ERROR"):
            ranked = reg.scores(FILES, [fake("broken", RuntimeError("boom")), fake("loud", 7)])
        self.assertEqual([(s, m.NAME) for s, m in ranked], [(1.0, "loud"), (0.0, "broken")])

    def test_named_importer(self):
        mods = [fake("a", 0.0), fake("b", 1.0)]
        self.assertEqual(reg.run(FILES, name="a", modules=mods)["importer"], "a")
        with self.assertRaisesRegex(ValueError, "no importer called"):
            reg.run(FILES, name="nope", modules=mods)

    def test_bad_output_is_refused(self):
        bad = fake("bad", 1.0, data={"events": [{"id": 1}], "details": {"9": {}}, "labs": [], "costs": []})
        with self.assertRaisesRegex(ValueError, "can't load"):
            reg.run(FILES, modules=[bad])
        self.assertEqual(reg.check({"data": {"events": []}}), ["data has no 'details'", "data has no 'labs'", "data has no 'costs'"])
        self.assertIn("document 'x.pdf' isn't in the upload",
                      reg.check({"data": {"events": [{"id": 1, "t": "2026-01-01", "k": "document", "title": "X"}],
                                          "details": {"1": {"type": "file", "url": "x.pdf#page=1"}}, "labs": [], "costs": []}}, FILES))

    def test_keys(self):
        def out(events, labs=()):
            return {"data": {"events": [dict(id=i + 1, t="2026-01-01", k="visit", title="V", **e) for i, e in enumerate(events)],
                             "details": {}, "labs": [dict(name=f"L{i}", pts=[], **s) for i, s in enumerate(labs)], "costs": []}}
        self.assertEqual(reg.check(out([{"key": "x:1"}, {"key": "x:2"}, {}], [{"key": "loinc:718-7"}, {}])), [])
        self.assertEqual(reg.check(out([{"key": "x:1"}, {"key": "x:1"}])), ["event 2: key 'x:1' is used twice"])
        self.assertEqual(reg.check(out([{"key": 7}, {"key": " "}])), ["event 1: key must be a non-empty string",
                                                                    "event 2: key must be a non-empty string"])
        self.assertEqual(reg.check(out([], [{"key": "loinc:1"}, {"key": "loinc:1"}])), ["lab series 'L1': key 'loinc:1' is used twice"])
        self.assertEqual(reg.check(out([{"key": "x:1"}], [{"key": "x:1"}])), [])   # events and series are separate spaces
        split = out([], [{"key": "loinc:2345-7|mg/dL"}, {"key": "loinc:2345-7|mmol/L"}])   # one code split by unit
        self.assertEqual(reg.check(split), [])
        o = out([{"key": "x:1"}])
        o["data"]["problems"] = [{"name": "A", "key": "x:p1"}, {"name": "B", "key": "x:p1"}]
        o["data"]["upcoming"] = [{"t": "2026-12-01", "key": "x:1"}, {"t": "2026-12-02", "key": ""}]
        self.assertEqual(reg.check(o), ["problems 1: key 'x:p1' is used twice", "upcoming 1: key must be a non-empty string"])

    def test_a_key_is_shared_only_between_an_exports_imports(self):   # #2041
        """check(…, imports=True), a Sanguity export's: records of two imports may share a key, two of one never; every
        other importer's never, whatever import its records say."""
        v = lambda i, imp: {"id": i, "t": "2026-01-01", "k": "visit", "title": "V", "key": "x:1", "imp": imp}   # noqa: E731
        out = lambda *imps: {"data": {"events": [v(i, x) for i, x in enumerate(imps, 1)], "details": {}, "costs": [],   # noqa: E731
                                      "labs": [{"name": "L", "pts": [], "key": "loinc:1", "imp": x} for x in imps]}}
        self.assertEqual(reg.check(out(1, 2), imports=True), [])
        twice = ["event 2: key 'x:1' is used twice", "lab series 'L': key 'loinc:1' is used twice"]
        self.assertEqual(reg.check(out(1, 1), imports=True), twice)
        self.assertEqual(reg.check(out(1, 2)), twice)
        self.assertEqual([m.NAME for m in reg.importers() if getattr(m, "IMPORTS", False)], ["sanguity"])

    def test_long_titles_names_and_units(self):
        """(#1186) a title, a lab series' name or unit over MAX_NAME is refused: a visit titled 50,000 spaces and "a"
        held the server each time its profile's records were put together."""
        def out(title="V", name="L", unit="mg/dL"):
            return {"data": {"events": [{"id": 1, "t": "2026-01-01", "k": "visit", "title": title}], "details": {},
                             "labs": [{"name": name, "unit": unit, "pts": []}], "costs": []}}
        at = reg.MAX_NAME
        self.assertEqual(reg.check(out("V" * at, "L" * at, "u" * at)), [])
        self.assertEqual(reg.check(out(" " * 50_000 + "a")), [f"event 1: its title is longer than {at:,} characters"])
        for o in (out(name="L" * (at + 1)), out(unit="u" * (at + 1))):
            self.assertEqual(reg.check(o), [f"lab series 0: its name or unit is longer than {at:,} characters"])

    def test_series_field_shapes(self):
        """(0.3.0 security pass) a lab series' name, unit and reported name are text, its same, apart and unlisted
        objects: a data.json's series with "unlisted": ["0"] was kept, and its profile's Visit summary, lab-day PDF and
        every share link with Lab results answered 500; "reported": [..] made each later import's review fail; a name
        given as a list, the records page. Refused in words naming the field, never what it held."""
        def out(**s):
            return {"data": {"events": [], "details": {}, "labs": [{"name": "Glucose", "unit": "mg/dL", "pts": [], **s}], "costs": []}}
        self.assertEqual(reg.check(out()), [])
        self.assertEqual(reg.check(out(unit=None, reported=None, same={}, apart={"0": 1}, unlisted={"0": 1})), [])
        self.assertEqual(reg.check(out(reported="GLU")), [])
        for field, bad in (("name", ["SECRETNAME"]), ("name", 7), ("unit", ["SECRETUNIT"]), ("reported", ["SECRETREP"]),
                           ("reported", {"a": "SECRETREP"})):
            p = reg.check(out(**{field: bad}))
            self.assertEqual(p, [f"lab series 0: its {field} must be text"], (field, bad))
            self.assertNotIn("SECRET", " ".join(p))
        self.assertEqual(reg.check(out(txt=[["2026-01-01", "Negative"]])), [])
        for bad in ("SECRETTXT", 5, {"a": "SECRETTXT"}):
            p = reg.check(out(txt=bad))
            self.assertEqual(p, ["lab series 0: its txt must be a list"], bad)
            self.assertNotIn("SECRET", " ".join(p))
        for field in ("same", "apart", "unlisted"):
            for bad in (["SECRET0"], "SECRET0", 1):
                p = reg.check(out(**{field: bad}))
                self.assertEqual(p, [f"lab series 0: its {field} must be an object"], (field, bad))
                self.assertNotIn("SECRET", " ".join(p))

    @staticmethod
    def lab_day(detail):
        return {"events": [{"id": 1, "t": "2026-01-01", "k": "lab", "title": "Labs", "imp": 1},
                           {"id": 2, "t": "2026-01-01", "k": "labitem", "title": "Panel", "imp": 1}],
                "details": {"1": detail, "2": {"type": "lab", "rows": [["Sodium", "140", "mmol/L", ""]]}},
                "labs": [{"name": "Sodium", "unit": "mmol/L", "imp": 1, "pts": [["2026-01-01", 140, None, None, "", "140"]]}]}

    def test_a_value_of_another_kind_where_a_page_reads_text_or_a_list(self):
        """Refused at the review, in words naming the field, never what it held: one such value and a page of the
        profile couldn't load. One stored before is read as if it weren't there."""
        def out(detail=None, cost=None, problem=None, watch=None):
            return {"data": {"events": [{"id": 1, "t": "2026-01-01", "k": "visit", "title": "X"}], "labs": [],
                             "details": {"1": {"type": "visit"} if detail is None else detail}, "costs": [cost or {"id": 1}],
                             "problems": [problem or {"name": "X"}], "watch": watch or {}}}
        for fine in ({}, {"detail": {}}, {"detail": {"type": None}}, {"cost": {"kind": "pharmacy"}}, {"cost": {"kind": None}},
                     {"problem": {"reactions": ["Hives"]}}, {"problem": {"reactions": None}},
                     {"watch": {"tz": "UTC", "metrics": [{"key": "steps", "unit": ""}, {"key": "x"}]}}):
            self.assertEqual(reg.check(out(**fine), {}), [], fine)
        for bad, said in (({"detail": "SECRET"}, "details['1'] must be an object"), ({"detail": ["SECRET"]}, "details['1'] must be an object"),
                          ({"detail": {"type": ["SECRET"]}}, "details['1']: its type must be text"),
                          ({"detail": {"type": {"a": "SECRET"}}}, "details['1']: its type must be text"),
                          ({"detail": {"type": "file", "url": ["SECRET"]}}, "details['1']: its url must be text"),
                          ({"cost": {"kind": ["SECRET"]}}, "costs 0: its kind must be text"),
                          ({"problem": {"reactions": 5}}, "problems 0: its reactions must be a list"),
                          ({"problem": {"reactions": "SECRET"}}, "problems 0: its reactions must be a list"),
                          ({"watch": {"tz": ["SECRET"]}}, "the watch data's tz must be text"),
                          ({"watch": {"metrics": [{"key": "x"}, {"key": "y", "unit": 7}]}}, "the watch data's metric 1: its unit must be text")):
            self.assertEqual(reg.check(out(**bad), {}), [said], bad)
        from server import emergency, fhir_export, hrzones, insurance, problems, records, units
        for odd in ([], ["x"], {"a": 1}, 5):
            self.assertIsNone(records._listed({"type": odd}))
            self.assertEqual(problems.allergies(out(problem={"type": "Allergy", "substance": "Peanut", "reactions": 5 if odd == ["x"] else odd})["data"])[0][0]["reactions"], [])
            self.assertEqual(emergency._providers(out(detail=odd or "x")["data"]), [])
            self.assertIsNone(hrzones._zone(odd))
            self.assertEqual(units.conversions("glucose", odd), units.conversions("glucose", None))
            # a lab day's details of another kind, among results the drawer lists: the page's rows are still named
            day = self.lab_day(odd)
            records._row_series(day)
            self.assertEqual(day["details"]["2"].get("series"), ["Sodium"])
        allergy = {"type": "Allergy", "substance": "Peanut", "reactions": "Hives"}   # a text alone is one reaction, wherever it's read
        self.assertEqual(problems.allergies({"problems": [allergy]})[0][0]["reactions"], ["Hives"])
        b = types.SimpleNamespace(rid=lambda *a: "x", subject=lambda: {"display": "x"})
        self.assertEqual([[m["text"] for m in r["manifestation"]] for r in next(iter(fhir_export._problems(b, {"problems": [allergy]})))["reaction"]], [["Hives"]])
        self.assertEqual(len(insurance.from_records({"costs": [{"id": 1, "kind": [], "ins": "Fictional Plan"}]}, [], [])["plans"]), 1)

    def test_a_value_of_another_kind_in_any_field_the_app_reads(self):
        """The same of the rest of what the app reads as text, a list or an object: refused at the review, in words naming
        the field, never what it held. What an importer leaves empty, or writes today, is taken."""
        def out(event=None, detail=None, lab=None, cost=None, **parts):
            return {"data": {"events": [{"id": 1, "t": "2026-01-01", "k": "lab", "title": "X", **(event or {})}],
                             "details": {"1": {"type": "labday", **(detail or {})}}, "labs": [{"name": "L", "pts": [], **(lab or {})}],
                             "costs": [{"id": 1, **(cost or {})}], **parts}}
        pays = lambda **p: {"outOfPocket": {"payments": [p]}}   # noqa: E731
        for fine in ({}, {"event": {"t": None, "ver": None, "folded": None}}, {"event": {"ver": {"of": "2026-01-01"}, "folded": [[1, "2026-01-01"], ["2", None, []]]}},
                     {"detail": {"ids": None, "rows": None}}, {"detail": {"ids": [1, "2"], "rows": [["A", 5, None], ["B"]], "rowsFrom": [None, [1, "2026-01-01"]]}},
                     {"detail": {"coverage": {"relationship": "self"}}}, {"lab": {"pts": [["2026-01-01", 5]], "txt": [["2026-01-01", "Negative"]], "onDraw": {}}},
                     {"cost": {"id": None}}, pays(key="x:1", receipt="x:2", claim=None), {"outOfPocket": {}}, {"familyHistory": [{"key": "x:1", "conditions": []}]},
                     {"imports": {"1": {"format": "csv"}}}):
            self.assertEqual(reg.check(out(**fine), {}), [], fine)
        for odd in (["SECRET"], {"a": "SECRET"}):   # (named by its place: its id can't be)
            self.assertEqual(reg.check(out(event={"id": odd}), {}), ["details['1'] belongs to no event", "event 0: its id must be text or a number"])
        for said, *bad in (("event 1: its t must be text", {"event": {"t": ["SECRET"]}}, {"event": {"t": 7}}),
                           ("event 1: its ver must be an object", {"event": {"ver": "SECRET"}}, {"event": {"ver": ["SECRET"]}}),
                           ("event 1: its folded must be a list", {"event": {"folded": 3.7}}),
                           ("event 1: entry 0 in its folded must be a list", {"event": {"folded": ["SECRET"]}}),
                           ("event 1: the import in its folded 0 must be text or a number", {"event": {"folded": [[["SECRET"], "x"]]}}),
                           ("details['1']: its ids must be a list", {"detail": {"ids": 5}}, {"detail": {"ids": "SECRET"}}),
                           ("details['1']: entry 0 in its ids must be text or a number", {"detail": {"ids": [["SECRET"]]}}),
                           ("details['1']: its rows must be a list", {"detail": {"rows": 5}}, {"detail": {"rows": {"a": "SECRET"}}}),
                           ("details['1']: its rowsFrom must be a list", {"detail": {"rowsFrom": 5}}),
                           ("details['1']: the unit in its rows 1 must be text", {"detail": {"rows": [["A", "5", ""], ["B", "6", ["SECRET"]]]}}),
                           ("details['1']: the relationship in its coverage must be text", {"detail": {"coverage": {"relationship": ["SECRET"]}}}),
                           ("lab series 0: entry 0 in its pts must be a list", {"lab": {"pts": [{"a": "SECRET"}]}}, {"lab": {"pts": [5]}}),
                           ("lab series 0: entry 0 in its txt must be a list", {"lab": {"txt": ["SECRET"]}}),
                           ("lab series 0: its onDraw must be an object", {"lab": {"onDraw": 5}}),
                           ("lab series 0: the time in its pts 0 must be a date and time, as 2026-03-02T09:00:00", {"lab": {"pts": [["2026-13-01", 5]]}}),
                           ("lab series 0: the number in its pts 0 must be a number", {"lab": {"pts": [["2026-01-01", "SECRET"]]}}),
                           ("costs 0: its id must be text or a number", {"cost": {"id": {"a": "SECRET"}}}),
                           ("data['outOfPocket']: its payments must be a list", {"outOfPocket": {"payments": 5}}),
                           ("payment 0: its receipt must be text", pays(receipt=["SECRET"])), ("payment 0: its claim must be text", pays(claim={"a": "SECRET"})),
                           ("payment 0: its key must be text", pays(key=["SECRET"])),
                           ("problems 0: its ver must be an object", {"problems": [{"ver": "SECRET"}]}),
                           ("upcoming 0: its ver must be an object", {"upcoming": [{"ver": 5}]}),
                           ("familyHistory 0: its conditions must be a list", {"familyHistory": [{"conditions": 5}]}),
                           ("data['familyHistory'] must be a list", {"familyHistory": 5}), ("data['imports'] must be a dict", {"imports": ["SECRET"]})):
            for b in bad:
                self.assertEqual(reg.check(out(**b), {}), [said], b)
        self.assertEqual(reg.ahead_of_today(out(lab={"pts": [5, {"a": 1}], "txt": ["x"]})["data"]), [])   # (asked before check's answer is)

    def test_long_texts(self):
        """(#1186) any other text a record holds, at any depth, over MAX_TEXT is refused: a visit's sub of 100 million
        letters after an escaped emoji took the server's memory up by 1.1 GB as the child sent it back. And json_cost
        reads such an escape as wide as the character it stands for."""
        from server.importers import common
        at = reg.MAX_TEXT

        def out(sub="", body=""):
            return {"data": {"events": [{"id": 1, "t": "2026-01-01", "k": "visit", "title": "V", "sub": sub}],
                             "details": {"1": {"type": "letter", "parts": [{"body": body}]}}, "labs": [], "costs": []}}
        self.assertEqual(reg.check(out("s" * at, "b" * at)), [])
        self.assertEqual(reg.check(out(sub="s" * (at + 1))), [f"data['events'] holds a text longer than {at:,} characters"])
        self.assertEqual(reg.check(out(body="b" * (at + 1))), [f"data['details'] holds a text longer than {at:,} characters"])
        for big in (float("inf"), float("-inf"), float("nan")):   # 1e999 in a file's JSON: written back as Infinity
            o = out()
            o["data"]["details"]["1"]["n"] = [{"x": big}]
            self.assertEqual(reg.check(o), ["data['details'] holds a number too large to keep, or not a number"])
        deep = []
        for _ in range(100_000):
            deep = [deep]
        o = out()
        o["data"]["problems"] = [{"name": "P", "x": deep}]
        self.assertEqual(reg.check(o), [])
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "data.json")
        for text, width in (("a", 1), ("\\u00e9", 1), ("\\u0101", 2), ("\\u2603", 2), ("\\ud83d\\ude00", 4), ("\\uD83D\\uDE00", 4),
                            ("\\u00e9\\u2603", 2), ("\U0001f600", 4)):
            for pad in (0, (1 << 20) - 3):   # the escape cut in two by the end of json_cost's first piece
                with self.subTest(text=text, pad=pad):
                    body = ('"' + "a" * pad + text + "a" * 1000 + '"').encode()
                    with open(p, "wb") as f:
                        f.write(body)
                    self.assertEqual(common.json_cost(p), 2 * width * len(body))

    def test_discovery(self):
        names = [m.NAME for m in reg.importers()]
        self.assertIn("sanguity", names)
        self.assertNotIn("common", names)
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(names), len(set(names)))   # the file name is free, NAME must be unique
        for m in reg.importers():
            self.assertRegex(m.NAME, reg.NAME_RE)
            self.assertTrue(m.LABEL)
        self.assertEqual(reg.get("sanguity").NAME, "sanguity")

    def test_names_checked(self):
        def mod(file, name):
            m = fake(name, 0.0)
            m.__name__ = f"server.importers.{file}"
            return m
        with self.assertLogs("sanguity.importers", "WARNING") as logs:
            got = reg.accept([mod("csv_labs", "csv"), mod("apple_health", "apple-health"), mod("a", "Bad_Name"),
                              mod("b", "9lives"), mod("one", "dup"), mod("two", "dup")])
        self.assertEqual([m.NAME for m in got], ["apple-health", "csv"])
        self.assertTrue(any("'dup'" in line and "one" in line and "two" in line for line in logs.output))


def typed(x):
    """x as nested tuples of each value's type and value, in order (a FHIR number's text too), to compare two reads by."""
    if isinstance(x, dict):
        return ("dict", tuple((typed(k), typed(v)) for k, v in x.items()))
    if isinstance(x, (list, tuple, set, frozenset)):
        return (type(x).__name__, tuple(typed(v) for v in (sorted(x, key=repr) if isinstance(x, (set, frozenset)) else x)))
    return (type(x).__qualname__, x, getattr(x, "text", None))


class Fixtures(unittest.TestCase):
    """Each importer reads each of its fixture uploads, is the one the registry picks, and keeps to the contract."""

    def test_every_fixture(self):
        base = os.path.join(FIXTURES, "importers")
        cases = [(n, c) for n in sorted(os.listdir(base)) if os.path.isdir(os.path.join(base, n))
                 for c in sorted(os.listdir(os.path.join(base, n))) if os.path.isdir(os.path.join(base, n, c))
                 and not c.startswith(("_", "."))]   # __pycache__ beside a fixture script isn't a case
        self.assertIn(("sanguity", "export"), cases)
        known = {m.NAME for m in reg.importers()}
        for name, case in cases:
            with self.subTest(importer=name, fixture=case):
                if name not in known:
                    self.fail(f"tests/fixtures/importers/{name}/ has no importer server/importers/{name}.py")
                files = reg.files_in(os.path.join(base, name, case))
                hit = reg.match(files)
                self.assertEqual(hit["importer"] and hit["importer"].NAME, name, f"scores: {[(s, m.NAME) for s, m in reg.scores(files)]}")
                out = reg.get(name).parse(files)
                self.assertEqual(reg.check(out, files), [])
                self.assertTrue(all(isinstance(w, str) for w in out["warnings"]))
                expected = os.path.join(base, name, case + ".expected.json")
                if os.path.exists(expected):
                    with open(expected, encoding="utf-8") as f:
                        self.assertEqual(json.loads(json.dumps(out)), json.load(f))
                # (#1186) read in a child process as a job reads it (server.sandbox): the same records, value for value
                # and type for type (a FHIR number keeps how it was written), as read here, ECG samples too
                there = reg.in_child("server.importers:read", None, files, False)
                for r in (out, there):   # a watch summary's "updated" is when it was read, to the second
                    (r["data"].get("watch") or {}).pop("updated", None)
                waves = (there["data"].get("watch") or {}).get("ecg_waves")
                if waves:   # kept packed from the child: each the same waveform once unpacked
                    from server import ecg
                    self.assertTrue(all(isinstance(w, str) for w in waves.values()))
                    there["data"]["watch"]["ecg_waves"] = {k: ecg.waveform(w) for k, w in waves.items()}
                self.assertEqual((there["importer"], there["problems"]), (name, []))
                self.assertEqual(typed(there["data"]), typed(out["data"]))
                self.assertEqual(there["warnings"], out["warnings"])


    def test_ecg_samples_come_back_apart_and_bounded(self):
        """(#1186) each ECG recording's samples come back from the child on their own (in_child), so an export of
        many isn't past what one message may be; at most MAX_WAVE_SAMPLES of them in all, past which it's refused."""
        from unittest import mock
        from server import ecg, sandbox
        files = reg.files_in(os.path.join(FIXTURES, "importers", "apple-health", "ecg"))
        waves = reg.in_child("server.importers:read", None, files, False)["data"]["watch"]["ecg_waves"]
        self.assertEqual(len(waves), 3)
        with mock.patch.object(reg, "MAX_WAVE_SAMPLES", 2 * 15360), self.assertRaises(sandbox.Refused):
            reg.in_child("server.importers:read", None, files, False)
        packed = sum(len(ecg.packed(w)) for w in waves.values())
        with mock.patch.object(reg, "MAX_WAVE_BYTES", packed - 1), self.assertRaises(sandbox.Refused):
            reg.in_child("server.importers:read", None, files, False)
        with mock.patch.object(reg, "MAX_WAVE_BYTES", packed):
            self.assertEqual(len(reg.in_child("server.importers:read", None, files, False)["data"]["watch"]["ecg_waves"]), 3)

    def test_ecg_samples_stay_packed_in_the_server(self):
        """(#1186) the recordings the child sends are kept packed here, not unpacked all at once: 400 recordings
        (6 million samples, about 290 MB as numbers) raise this process by well under 100 MB."""
        src = os.path.join(FIXTURES, "importers", "apple-health", "ecg")
        script = r"""
import os, resource, shutil, sys, tempfile
from datetime import datetime, timedelta
sys.path.insert(0, sys.argv[1])
from server import ecg, importers as reg
src, n = sys.argv[2], int(sys.argv[3])
d = tempfile.mkdtemp()
shutil.copytree(src, d, dirs_exist_ok=True)
ecgs = os.path.join(d, "apple_health_export", "electrocardiograms")
with open(os.path.join(ecgs, "ecg_2026-09-12.csv"), encoding="utf-8") as f:
    csv = f.read()
for name in os.listdir(ecgs):
    os.remove(os.path.join(ecgs, name))
for i in range(n):   # the same recording at n times of its own
    t = datetime(2023, 1, 1, 8, 15, 4) + timedelta(hours=18 * i)
    with open(os.path.join(ecgs, f"ecg_{t:%Y-%m-%d}_{i}.csv"), "w", encoding="utf-8") as f:
        f.write(csv.replace("Recorded Date,2026-09-12 08:15:04", f"Recorded Date,{t:%Y-%m-%d %H:%M:%S}"))
files = reg.files_in(d)
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
waves = reg.in_child("server.importers:read", None, files, False)["data"]["watch"]["ecg_waves"]
grew = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
shutil.rmtree(d)
assert len(waves) == n, len(waves)
assert len(ecg.waveform(next(iter(waves.values())))["samples"]) == 15360
print(grew // 1024)
"""
        r = subprocess.run([sys.executable, "-I", "-c", script, ROOT, src, "400"], capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertLess(int(r.stdout.split()[-1]), 100, "MB this process grew by")

    def test_ecg_huge_samples_stay_small(self):
        """(#1186) a sample written "69294e296" stays a float, not a 301-digit whole number: four recordings of
        200,000 such samples (a zip of under 2 MB) pack to a few MB and raise this process by well under 100 MB; one
        that turns infinite in µV ("1e306" mV) is left out, not sent as Infinity."""
        script = r"""
import json, os, resource, shutil, sys, tempfile
sys.path.insert(0, sys.argv[1])
from server import ecg, importers as reg
d = tempfile.mkdtemp()
shutil.copytree(sys.argv[2], d, dirs_exist_ok=True)
ecgs = os.path.join(d, "apple_health_export", "electrocardiograms")
for name in os.listdir(ecgs):
    os.remove(os.path.join(ecgs, name))
head = "Name,X\nRecorded Date,2023-01-0{} 08:15:04 -0400\nSample Rate,512 hertz\nLead,Lead I\nUnit,µV\n\n"
for i in range(1, 5):
    with open(os.path.join(ecgs, f"ecg_2023-01-0{i}.csv"), "w", encoding="utf-8") as f:
        f.write(head.format(i) + "".join(f"{10000 * i + j}e296\n" for j in range(200_000)))
files = reg.files_in(d)
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
waves = reg.in_child("server.importers:read", None, files, False)["data"]["watch"]["ecg_waves"]
grew = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
shutil.rmtree(d)
assert len(waves) == 4, len(waves)
packed = sum(len(json.dumps(w)) for w in waves.values())
assert packed < 20_000_000, packed
assert all(type(v) is float for v in ecg.waveform(next(iter(waves.values())))["samples"][:10])
_, w = ecg.from_csv(head.replace("µV", "mV").format(5) + "1e306\n2\n")
assert w["samples"] == [2000], w["samples"]
print(grew // 1024)
"""
        src = os.path.join(FIXTURES, "importers", "apple-health", "ecg")
        r = subprocess.run([sys.executable, "-I", "-c", script, ROOT, src], capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertLess(int(r.stdout.split()[-1]), 100, "MB this process grew by")


class SanguityImporter(unittest.TestCase):
    def test_demo_data(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), d, "--end", "2026-11-15",
                            "--watch", os.path.join(d, "watch")], check=True, stdout=subprocess.DEVNULL)
            out = reg.run(reg.files_in(d))
        self.assertEqual(out["importer"], "sanguity")
        self.assertEqual(out["warnings"], [])
        docs = [d for d in out["data"]["details"].values() if d.get("type") == "file"]
        self.assertTrue(docs and all(d["url"] for d in docs))

    def test_events_after_the_first_64_kb(self):   # a big record's export lists its payments first (#201)
        with tempfile.TemporaryDirectory() as d:
            payments = [{"d": "2026-01-03", "payee": "Example Health Plan", "amount": 186.0}] * 2000
            with open(os.path.join(d, "data.json"), "w", encoding="utf-8") as f:
                json.dump({"built": "2026-11-15T06:00:00", "outOfPocket": {"payments": payments}, "events": [], "details": {}}, f)
            self.assertGreater(os.path.getsize(os.path.join(d, "data.json")), 64 * 1024)
            self.assertEqual(reg.run(reg.files_in(d))["importer"], "sanguity")

    def test_keys_pass_through(self):
        out = reg.run(reg.files_in(os.path.join(FIXTURES, "importers", "sanguity", "export")))
        self.assertEqual({e["id"]: e["key"] for e in out["data"]["events"] if "key" in e},
                         {3: "fhir:DocumentReference/doc-0003", 5: "csv:h:5f1c0a9e2b7d4c61"})
        self.assertEqual(out["data"]["labs"][0]["key"], "loinc:718-7")

    def test_other_formats_score_zero(self):
        from server.importers import sanguity
        self.assertEqual(sanguity.detect(reg.files_in(os.path.join(FIXTURES, "build"))), 0.0)   # an Epic export
        self.assertEqual(sanguity.detect({}), 0.0)

    def test_unreadable(self):
        from server.importers import sanguity
        with tempfile.TemporaryDirectory() as d:
            for body, msg in ((b"{not json", "isn't readable JSON"), (b'{"labs": []}', "no list of events")):
                with open(os.path.join(d, "data.json"), "wb") as f:
                    f.write(body)
                with self.assertRaisesRegex(ValueError, msg):
                    sanguity.parse(reg.files_in(d))

    def test_a_number_no_browser_can_read_is_refused(self):
        """(#1217, #1218) a hand-edited data.json whose payment amount is NaN, Infinity or 1e999 was saved, and the
        profile's records then held bare NaN or Infinity, which the page can't parse: nobody could open them until the
        import was undone, and the tax-year preview answered 500. Such a file is refused with words."""
        from server.importers import sanguity
        with tempfile.TemporaryDirectory() as d:
            for amount in ("NaN", "Infinity", "-Infinity", "1e999", "-1e999"):
                with self.subTest(amount=amount):
                    with open(os.path.join(d, "data.json"), "w") as f:
                        f.write('{"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {"payments": '
                                '[{"d": "2026-02-01", "payee": "Lakeside Clinic", "amount": %s}]}}' % amount)
                    with self.assertRaisesRegex(ValueError, r"^data\.json holds a number too large to keep or not a number "
                                                            r"at all \(such as Infinity or NaN\), so it wasn't read\.$"):
                        sanguity.parse(reg.files_in(d))
            with open(os.path.join(d, "data.json"), "w") as f:
                f.write('{"events": [], "outOfPocket": {"payments": [{"d": "2026-02-01", "payee": "Lakeside Clinic", "amount": 1e300}]}}')
            self.assertEqual(sanguity.parse(reg.files_in(d))["data"]["outOfPocket"]["payments"][0]["amount"], 1e300)


    def test_an_integer_too_large_for_a_number_is_refused(self):
        """(#1217, review of batch 2 task 3) 1e999 written as a 400-digit integer: Python reads it as an int, which no
        float can hold, so it was kept, and the Costs sums and the tax-year preview then stopped with an error. A
        data.json holding one is refused as 1e999 is, and check() refuses one in any importer's records."""
        from server.importers import sanguity
        big = "1" + "0" * 400
        with tempfile.TemporaryDirectory() as d:
            for amount in (big, "-" + big, "9" * 5000):
                with self.subTest(digits=len(amount)):
                    with open(os.path.join(d, "data.json"), "w") as f:
                        f.write('{"events": [], "outOfPocket": {"payments": [{"d": "2026-02-01", "payee": "Lakeside Clinic", '
                                '"amount": %s}]}}' % amount)
                    with self.assertRaisesRegex(ValueError, r"^data\.json holds a number too large to keep"):
                        sanguity.parse(reg.files_in(d))
            with open(os.path.join(d, "data.json"), "w") as f:
                f.write('{"events": [], "outOfPocket": {"payments": [{"d": "2026-02-01", "payee": "Lakeside Clinic", "amount": 12345678901234567890}]}}')
            self.assertEqual(sanguity.parse(reg.files_in(d))["data"]["outOfPocket"]["payments"][0]["amount"], 12345678901234567890)
        out = {"data": {"events": [], "details": {}, "labs": [], "costs": [{"id": 1, "amount": 10 ** 400}]}, "warnings": []}
        self.assertTrue(any("too large to keep" in p for p in reg.check(out)), reg.check(out))


class Common(unittest.TestCase):
    def test_refuse_xml_decls(self):   # #1164: ccda's prolog check (#1535), shared with OFX 2
        said = "refused (fictional)"
        for raw in (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>',
                    b'<?xml version="1.0"?><!DOCTYPE x SYSTEM "file:///etc/passwd"><x/>',
                    '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY a "b">]><x/>'.encode("utf-16"),
                    '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x><x/>'.encode("utf-16-le")):   # no byte-order mark
            with self.assertRaises(ValueError) as e:
                common.refuse_xml_decls(raw, said)
            self.assertEqual(str(e.exception), said)
        for raw in (b"<x/>", b'<?xml version="1.0"?><?OFX OFXHEADER="200" VERSION="211"?><OFX/>', b"<x><y>cut short",
                    b"\x00\x01 not XML", b"<x/><!DOCTYPE after>"):
            self.assertIsNone(common.refuse_xml_decls(raw, said), raw)

    def test_refuse_xml_decls_leaves_an_encoding_it_cant_read_to_the_reader(self):   # #1164 review M2
        """An encoding expat can't read (unknown, not a text encoding, multi-byte, a codec that fails) stops it at the
        XML declaration, before anything is declared, and the reader's own parser just the same: that parser says so,
        and nothing escapes this check but its own refusal."""
        import xml.etree.ElementTree as ET
        for enc in ("x-nonexistent", "rot13", "UTF-7", "shift_jis", "idna", "punycode"):
            raw = f'<?xml version="1.0" encoding="{enc}"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;\x80</x>'.encode("latin-1")
            with self.subTest(enc=enc):
                self.assertIsNone(common.refuse_xml_decls(raw, "refused (fictional)"))
                with self.assertRaises((LookupError, UnicodeError, ValueError)):
                    ET.XMLParser().feed(raw)

    def test_units(self):
        self.assertEqual(common.unit_norm("x10E3/uL"), common.unit_norm("10*3/µL"))
        self.assertEqual(common.unit_for("Sodium, Blood", "mEq/L"), common.unit_for("Sodium, Blood", "mmol/L"))
        self.assertNotEqual(common.unit_for("Hemoglobin", "g/L"), common.unit_for("Hemoglobin", "g/dL"))
        self.assertEqual(common.unit_key("thou/uL"), "k/ul")

    def test_lab_names(self):
        self.assertEqual(common.canonical_lab("hgb"), "Hemoglobin")
        self.assertEqual(common.canonical_lab("Something else", loinc="1751-7"), "Albumin")
        self.assertIsNone(common.canonical_lab("Not a lab anyone knows"))
        labs = {"Hemoglobin": {"unit": "g/dL"}}
        self.assertEqual(common.resolve_name("HGB", "g/dL", "Other Clinic", labs), "Hemoglobin")
        self.assertEqual(common.resolve_name("HGB", "g/L", "Other Clinic", labs), "Hemoglobin (Other Clinic)")

    def test_a_code_the_list_doesnt_list_never_finds_a_lab_by_a_name_it_codes_otherwise(self):
        """#1954: a lab whose LOINC code lab-aliases.json doesn't list is never found by a name the list gives another
        code, as that code may be another test of the name (a 24-hour urine potassium, 2829-0, named "Potassium"):
        canonical_lab has no answer for it, and series_name names it the list's lab (its display, else its name) told
        apart by the code: one name for every spelling and letter case. A code the list knows names its lab whatever the
        name; a lab with no code, or a blank one, is found by its name, and so is one the list gives no code (its name is
        all the list has); a name read as reported (#1337) stays as it is."""
        c, n = common.canonical_lab, common.series_name
        self.assertEqual([c("Potassium", "2829-0"), c("Glucose", "2350-7"), c("Creatinine", "2161-8"), c("creatinine", " 2161-8 ")], [None] * 4)
        self.assertEqual([n("Potassium", "2829-0"), n("Glucose", "2350-7"), n("Creatinine", " 2161-8 "), n("CREATININE", "2161-8")],
                         ["Potassium (LOINC 2829-0)", "Glucose (LOINC 2350-7)", "Creatinine (LOINC 2161-8)", "Creatinine (LOINC 2161-8)"])
        self.assertEqual([n("HGB", "20509-6"), n(" hemoglobin ", "20509-6"), n("GLUCOSE", "5792-7"), n("Glucose, Blood", "5792-7")],
                         ["Hemoglobin (LOINC 20509-6)"] * 2 + ["Glucose (LOINC 5792-7)"] * 2)
        self.assertEqual([n("Urine Creatinine", "2161-8"), n("Microalbumin", "14957-5")], ["Urine Creatinine", "Microalbumin"])
        self.assertEqual([c("Glucose", "2345-7"), n("Glucose", "2345-7"), n("Gluc Ser/Pl", " 2345-7")], ["Glucose, Blood"] * 3)
        self.assertEqual([c("Potassium"), c("Potassium", ""), n("Potassium"), n("Potassium", "  ")], ["Potassium, Blood"] * 4)
        self.assertEqual([c("D-DIMER", "48065-7"), n("d-dimer quantitative", "48065-7")], ["D-Dimer"] * 2)
        self.assertEqual([c("Not a lab anyone knows", "2829-0"), n("Not a lab anyone knows", "2829-0")], [None, "Not a lab anyone knows"])
        with common.as_reported(["Glucose"]):
            self.assertEqual([n("Glucose", "2350-7"), n("Glucose", "2345-7"), n("Glucose")], ["Glucose"] * 3)
        # a code as the source wrote it, however long, is cut short: the name stays one importers.check takes
        long = n("Glucose", "2350-7" + "9" * 5000)
        self.assertTrue(long.startswith("Glucose (LOINC 2350-7") and len(long) <= 80, long)

    def test_a_report_flag(self):
        """#817: one rule for a result's flag from its report, every importer's (CSV and typed in, PDF, FHIR, C-CDA,
        CareSpace, MyChart): H or L as printed, whatever the range; a flag that says no way ("A", "AA", "Abnormal",
        "Critical", "Alert") placed by the range where it can be, else kept "A" (inside its range, none printed, a text
        result); none, or one that says neither ("N", "Normal", anything else), by the range alone."""
        f = common.report_flag
        self.assertEqual([f(p, 13, 11, 15) for p in ("H", "HH", "HU", "High", "Critical-High", "H*", ">", "L", "LL", "low", "Panic low", "<")],
                         ["H"] * 7 + ["L"] * 5)
        no_way = ("A", "AA", "Abnormal", "ABN", "Critical", "Alert", "Critical abnormal", "A*", ["N", "A"])
        self.assertEqual([f(p, 13, 11, 15) for p in no_way], ["A"] * len(no_way))
        self.assertEqual([f(p, 16, 11, 15) for p in no_way] + [f(p, 10, 11, 15) for p in no_way], ["H"] * len(no_way) + ["L"] * len(no_way))
        self.assertEqual([f("A", 13, None, None), f("Abnormal", None, None, None), f("AA", None, 11, 15)], ["A"] * 3)
        self.assertEqual([f(p, 13, 11, 15) for p in ("", None, [], "N", "Normal", "Final", "*", "POS")], [""] * 8)
        self.assertEqual([f(p, 16, 11, 15) for p in ("", None, "N", "Normal")], ["H"] * 4)
        self.assertEqual([f(["N", "H"], 13, 11, 15), f(["A", "L"], 16, 11, 15)], ["H", "L"])
        # by the one rule (range_flag): a bound ("<15" against a low of 15 is low), a limit that leaves its edge out (#780)
        self.assertEqual([f("A", 15, 15, 60, "<"), f("A", 5, None, 5, "", "<"), f("A", 5, None, 5), f("A", 5, None, 5, "", "")],
                         ["L", "H", "A", "A"])

    def test_a_critical_high_or_low_is_kept_as_one(self):
        """A result its spreadsheet or PDF report flags critically high or low ("HH", "Critical High", "Panic low") is kept as
        "HH" or "LL", and one it calls critical alone ("Critical", "AA", "Panic") the same way, by its range, or as "AA", so a page can say the lab's own word and the FHIR export write it; every other flag as report_flag reads it."""
        f = lambda p, v=16: common.kept_flag(p, v, 11, 15)   # noqa: E731
        self.assertEqual([f(p) for p in ("HH", "Critical High", "Panic-high", "LL", "Critical low", ["N", "HH"])], ["HH", "HH", "HH", "LL", "LL", "HH"])
        self.assertEqual([f(p) for p in ("H", "High", "Critical", "AA", "A", "", "N", "L")], ["H", "H", "HH", "HH", "H", "H", "H", "L"])   # (owner OK 2026-12-24)
        self.assertEqual([f(p, 13) for p in ("Critical", "AA", "Panic", "A", "Alert", ["N", "critical"], "HH")] + [f("AA", 10), f(["H", "LL"], 13)],
                         ["AA", "AA", "AA", "A", "A", "AA", "HH", "LL", "H"])
        self.assertEqual([common.report_flag(k, 16, 11, 15) for k in ("HH", "LL", "AA")], ["H", "L", "H"], "read as High or Low everywhere")

    def test_a_flag_said_yes_and_as_hl7(self):
        """#835: the one rule reads a yes in a flag column ("Y", "Yes", "True") as a flag that says no way, and a no
        ("N", "No", "False") as one that says neither; and flag_code gives a printed flag's HL7 interpretation code, as
        the FHIR export writes it and the FHIR importer reads it back to the same flag."""
        f = common.report_flag
        self.assertEqual([f(p, 13, 11, 15) for p in ("Y", "yes", "TRUE", "N", "No", "false")], ["A"] * 3 + [""] * 3)
        self.assertEqual([f(p, 16, 11, 15) for p in ("Yes", "No")], ["H", "H"])
        printed = ["H", "HH", "High", "Critical High", "Panic high", "HU", ">", "L", "LL", "low", "Critical low", "<", "A", "AA",
                   "Abnormal", "Critical", "Critical abnormal", "Panic", "Alert", "ABN", "Yes", "", "N", "Normal", "No", "Final"]
        codes = ["H", "HH", "H", "HH", "HH", "H", "H", "L", "LL", "L", "LL", "L", "A", "AA",
                 "A", "AA", "AA", "AA", "A", "A", "A", "", "", "", "", ""]
        self.assertEqual([common.flag_code(p) for p in printed], codes)
        for p, c in zip(printed, codes):   # the code read back by the one rule gives the printed flag's own
            for v, lo, hi in ((13, 11, 15), (16, 11, 15), (10, 11, 15), (13, None, None)):
                self.assertEqual(f(c, v, lo, hi), f(p, v, lo, hi), (p, c, v, lo, hi))
        self.assertEqual([common.flag_known(p) for p in ("H", "Abnormal", "Yes", "N", "Normal", "No", "", "Final", "see note")],
                         [True] * 7 + [False] * 2)

    def test_a_range_as_text(self):
        """#827, #850: one parser for a reference range given as text: (low, high, edge), a one-sided limit's edge with
        it ("<5" leaves 5 out, "<=5" and "=>60" keep it, #780), a unit or words after it allowed; nothing it can't read.
        tests/test_ranges.py test_2_range_spellings has its spellings through every importer that reads one."""
        r = common.range_text
        self.assertEqual([r(t) for t in ("3.5-5.1", "3.5 - 5.1 mmol/L", "70–99", "10 to 40", "-2 - 2", "0.5-1.5mg/dL", "5..10")],
                         [(3.5, 5.1, ""), (3.5, 5.1, ""), (70, 99, ""), (10, 40, ""), (-2, 2, ""), (0.5, 1.5, ""), (5, 10, "")])
        self.assertEqual([r(t) for t in ("<5", "< 5 mg/L", "less than 5", "under 5", "below 5")], [(None, 5, "<")] * 5)
        self.assertEqual([r(t) for t in ("<=5", "≤ 5", "=<5", "< OR = 5", "<= 5.0", "up to 5", "less than or equal to 5", "< = 5")],
                         [(None, 5, "")] * 4 + [(None, 5.0, "")] + [(None, 5, "")] * 3)
        self.assertEqual([r(t) for t in (">60", "> 60 mL/min/1.73m2", "greater than 60", "more than 60", "over 60", "above 60")],
                         [(60, None, ">")] * 6)
        self.assertEqual([r(t) for t in (">=60", "≥ 60", "=>60", "> OR = 60", "greater than or equal to 60", "=> 60 mL/min")],
                         [(60, None, "")] * 6)
        self.assertEqual([r(t) for t in ("", None, "Negative", "See note", "5-3", "1,000-2,000", "Not Estab.", "5", "<1,000")],
                         [(None, None, "")] * 9)
        # #850: one parser for every importer, Type them in and the FHIR export, so it takes a file's decimal commas: a
        # comma that can't be a thousands separator is a decimal one anywhere ("3,5"); one that can ("1,000") only where
        # the file says which (decimal_comma: a spreadsheet's, csv_labs), never guessed. A whole cell (a PDF report's)
        # is the range and nothing else
        self.assertEqual([r(t) for t in ("3,5-5,1", "5,0 - 10,0", "<0,5", "=>1,5")],
                         [(3.5, 5.1, ""), (5.0, 10.0, ""), (None, 0.5, "<"), (1.5, None, "")])
        self.assertEqual([r(t, False) for t in ("1,000-2,000", "150,000 - 450,000", "<1,000", "1,234.5-2,000")],
                         [(1000, 2000, ""), (150000, 450000, ""), (None, 1000, "<"), (1234.5, 2000, "")])
        self.assertEqual([r(t, True) for t in ("1,000-2,000", "1.234,5-2.000,5", "3,5-5,1", "<1,250")],
                         [(1.0, 2.0, ""), (1234.5, 2000.5, ""), (3.5, 5.1, ""), (None, 1.25, "<")])
        self.assertEqual([r(t, whole=True) for t in ("<5", " 3.5 - 5.1 ", "<5 mg/L", "3.5-5.1 see note")],
                         [(None, 5, "<"), (3.5, 5.1, ""), (None, None, ""), (None, None, "")])
        self.assertEqual([common.range_part(t) for t in ("65-99 mg/dL", "> OR = 60 mL/min/1.73m2", "NEGATIVE", "9-3 mg")],
                         [("65-99", "mg/dL"), ("> OR = 60", "mL/min/1.73m2"), ("", "NEGATIVE"), ("9-3", "mg")])
        self.assertEqual([common.number_text(t, dc) for t in ("1,250", "3,5", "1.234,5", "1'250") for dc in (None, False, True)],
                         [None, 1250, 1.25, 3.5, 3.5, 3.5, 1234.5, 1234.5, 1234.5, 1250, 1250, 1250])
        # #859: no thousands follow a leading 0: "0,500" is 0.5 where commas can be decimal, unread where a comma before
        # three digits groups thousands (False), as is a grouping that can't be one; in a range too
        modes = (None, False, True)
        self.assertEqual({t: [common.number_text(t, dc) for dc in modes] for t in ("0,500", "0,05", "1,250", "12,500", "1234,500",
                                                                                     "12,34.5", "0,500.5", "0.500.000", "1.234.567")},
                         {"0,500": [0.5, None, 0.5], "0,05": [0.05] * 3, "1,250": [None, 1250, 1.25], "12,500": [None, 12500, 12.5],
                          "1234,500": [1234.5, None, 1234.5], "12,34.5": [None] * 3, "0,500.5": [None] * 3, "0.500.000": [None] * 3,
                          "1.234.567": [None, None, 1234567]})
        self.assertEqual([r("<0,500 - 1", dc)[:2] for dc in modes] + [r("0,500 - 1,250", dc)[:2] for dc in modes],
                         [(None, 0.5), (None, None), (None, 0.5), (None, None), (None, None), (0.5, 1.25)])
        # #870: scientific notation, a value's and a range's, in every mode ("<1.0E4" was a high of 1, "5.0E3-1.0E4" none)
        self.assertEqual({t: [common.number_text(t, dc) for dc in modes] for t in ("1.2E-3", "5.0E3", "5,0E3", "1e4", "1E999")},
                         {"1.2E-3": [0.0012] * 3, "5.0E3": [5000.0] * 3, "5,0E3": [5000.0] * 3, "1e4": [10000.0] * 3, "1E999": [None] * 3})
        self.assertEqual([r(t, dc) for t in ("5.0E3-1.0E4", "<1.0E4", "1.0E-3 - 5.0E-3", ">=1.2E-3 mg/L", "5,0E3 - 1,0E4") for dc in (None, True)],
                         [(5000.0, 10000.0, "")] * 2 + [(None, 10000.0, "<")] * 2 + [(0.001, 0.005, "")] * 2 + [(0.0012, None, "")] * 2
                         + [(5000.0, 10000.0, "")] * 2)
        self.assertEqual([common.range_part(t) for t in ("5.0E3-1.0E4 U/L", "3.4-10.8 x10E3/uL")],
                         [("5.0E3-1.0E4", "U/L"), ("3.4-10.8", "x10E3/uL")])
        # a result's value: a bound's number with its comparator aside, a number given as one as it is (#870)
        v = common.value_number
        self.assertEqual([v(t) for t in ("4.2", "=<5", "≤ 5", "< 5", "≥60", "=>60", ">= 60", "4,5", "0,500", "1.2E-3", "<1.0E4", " 7 ",
                                         "> OR = 60", "< or = 5")],
                         [4.2, 5, 5, 5, 60, 60, 60, 4.5, 0.5, 0.0012, 10000.0, 7, 60, 5])
        self.assertEqual([v(t) for t in ("1,250", "> OR 60", "Negative", "5 mg", "", None, True, float("nan"))], [None] * 8)
        self.assertEqual([v("1,250", False), v("0,500", False), v(12.5), v(7)], [1250, None, 12.5, 7])
        self.assertEqual([common.comparator(t) for t in ("=<5", "≤ 5", "< 5", "≥60", "=>60", ">= 60", "> 10", "5", "> OR = 60", "<or=5", "> ORANGE")],
                         ["<=", "<=", "<", ">=", ">=", ">=", ">", "", ">=", "<=", ">"])
        # the edge of a limit read from the text by the same parser, with a source's own low or high beside it (#780)
        self.assertEqual([common.range_edge(t, lo, hi, dc) for t, lo, hi, dc in (
            ("<5", None, 5, None), ("=>60", 60, None, None), (">60", 60, None, None), ("<1,000", None, 1000, None),
            ("<1,000", None, 1000, False), ("<5,5", None, 5.5, None), ("<5", 1, 5, None), ("<5", None, 6, None))],
            ["<", "", ">", "", "<", "<", "", ""])

    # #870: every float() or Decimal() call in server/importers/ and server/fhir_export.py, and in the server's readers
    # of a result's value as stored (NUMBER_FILES, #874: crossmatch.py's and preview.py's read "4,5" and "=<5" as no
    # number, so a copy printed so wasn't matched), and every pattern of a number's digits with a decimal mark, by (file,
    # the function or name it's in, the call as written or the pattern's piece), with why it isn't a reader of a number
    # as printed. Any other is one: read it by common.number_text (value_number for a result's value, range_text for a
    # range, NUMBER for a number inside other text). Numbers a source writes as data (a JSON number, FHIR's decimals)
    # aren't printed, so they're taken as they are
    NUMBER_FILES = ["fhir_export.py", "crossmatch.py", "preview.py", "records.py", "summary.py", "measures.py"]
    NUMBER_READS = {
        ("importers/common.py", "number_text", "float(s)"): "the one reader of a number as printed",
        ("importers/common.py", "number_text", "[\\d.,"): "the one reader: the shape of a number it reads",
        ("importers/common.py", "number_text", "\\d+,\\d"): "the one reader: a comma before three digits",
        ("importers/scan_read.py", "GLUED", "\\d[\\d.,]"): "the shape of a value cell a flag is glued to, to split it at the flag: no number read, the characters stay",
        ("importers/common.py", "NUMBER", "\\d+(?:[.,]"): "a number inside other text, whose match number_text reads",
        ("importers/csv_labs.py", "parse", "\\d+,\\d"): "whether a spreadsheet writes decimal commas (\"4,5\" among its values): no number read",
        ("importers/csv_labs.py", "parse", "\\d+\\."): "whether a spreadsheet writes decimal points (\"4.5\" among its values): no number read",
        ("importers/claims_csv.py", "parse", "\\d,\\d"): "whether a claims file writes decimal commas (\"12,50\"): no number read",
        ("importers/claims_csv.py", "parse", "\\d\\."): "whether a claims file writes decimal points (\"12.50\"): no number read",
        ("importers/claims_csv.py", "_money", "float(x)"): "an amount number_text read, as a float",
        ("importers/payments_csv.py", "parse", "\\d,\\d"): "whether a payments file writes decimal commas (\"12,50\"): no number read",
        ("importers/payments_csv.py", "parse", "\\d\\."): "whether a payments file writes decimal points (\"12.50\"): no number read",
        ("importers/_payments.py", "_FILE_DATE", "\\d([-_.]"): "a date in a payments file's name, kept while long numbers beside it are masked (#1956): no number read",
        ("importers/_claims.py", "money", "float(n)"): "an amount number_text read (or a JSON number), as a float",
        ("importers/__init__.py", "scores", "float(m.detect(files) or 0.0)"): "an importer's detect() score, a number",
        ("importers/apple_health.py", "record", 'float(el.get("value"))'): "HealthKit's own numbers in export.xml",
        ("importers/apple_health.py", "workout", 'float(el.get("duration"))'): "HealthKit's own numbers in export.xml",
        ("importers/apple_health.py", "_workout_hr", "float(st.get(a))"): "HealthKit's own numbers in export.xml",
        ("importers/apple_health.py", "_number", "float(v)"): "HealthKit's own numbers in export.xml",
        ("importers/apple_health.py", "_number", 'float("inf")'): "infinity, to leave it out",
        ("fhir_export.py", "adj", "float(amount or 0)"): "a claim's amount as stored, a number (_claims.money)",
        ("fhir_export.py", "_claims", "float(paid or 0)"): "a claim's amount as stored, a number (_claims.money)",
        ("fhir_export.py", "_apart", 'float("inf")'): "infinity, for a time that can't be read: never the nearest",
        ("importers/payments_firefly.py", "_read", "Decimal(cell)"): "an exact money amount, after _AMOUNT's strict pattern (finance 2, owner OK 2026-12-14)",
        ("importers/payments_firefly.py", "_payment", 'float(r["amount"] if out else -r["amount"])'): "an exact amount, rounded to cents, as a float at the end (finance 2, owner OK 2026-12-14)",
        ("importers/payments_ofx.py", "_amount", 'Decimal(f"{m[1]}{m[2] or 0}.{m[3] or 0}")'): "an exact money amount, after _AMOUNT's strict pattern (finance 4)",
        ("importers/payments_ofx.py", "_payment", 'float(-r["amount"])'): "an exact amount, rounded to cents, as a float at the end (finance 4)",
        ("importers/payments_qif.py", "_amount", 'Decimal(f"{m[1]}{whole or 0}.{m[3] or 0}")'): "an exact money amount, after _POINT's or _COMMA's strict pattern (finance 5, owner OK 2026-12-18)",
        ("importers/payments_qif.py", "_payment", "float(-amount)"): "an exact amount, rounded to cents, as a float at the end (finance 5, owner OK 2026-12-18)",
        ("crossmatch.py", "_value", "Decimal(str(x))"): "a value value_number read (or its number as imported), as a decimal",
        ("crossmatch.py", "_carry", "Decimal(str(x))"): "a range's limit as stored, a number, changed by an exact factor",
        ("crossmatch.py", "_carry", "float(Decimal(str(x)) * f)"): "a range's limit as stored, a number, changed by an exact factor",
        ("summary.py", "convert", "float(units.fmt(y, units.sig(repr(p[k]))))"): "a converted number rounded to the figures it was reported with (units.fmt), back to a float: no text read (#1540)",
    }
    # a pattern of a number's digits with a decimal mark: \d+(?:\.\d+)?, \d+\.\d+, \d*[.,]\d+, \d+(?:[.,]\d+)*; \d+,\d{2};
    # [\d.]+, [\d.,]*, [0-9.]+; \d{1,3}(?:,\d{3})+ (not a time's fraction of a second, "\d{2}(?:\.\d+)?")
    NUMBER_SHAPE = re.compile(r"\\d[+*]?\)?\(?(?:\?:)?(?:\\\.|\[[^\]]*[.,][^\]]*\])|\\d[+*]?,\\d|\[(?:\\d|0-9)[^\]]*[.,]|\\d\{1,3\}\(\?:[,.]")

    def test_numbers_read_in_one_place(self):
        """#870: one reader of a number as printed, common.number_text, for every importer and the FHIR export. The PDF
        reports had their own (pdf_labs._number: "0,500" was 500, Troponin I ▲ High; "0,05" and "4,5" weren't values, so
        their rows were left out), and so did the C-CDA, CareSpace and FHIR importers and the export (_num, _value,
        num: "4,5", "=<5" and "≥60" went out as text beside a range and a flag, read back with none). And the server's
        readers of a result's value as stored (#874: crossmatch's _NUM and preview's PLAIN, so a copy printed "4,5" or
        "=<5" was never possibly the same). Every float() and Decimal() call and every pattern of a number's digits with
        a decimal mark there is one NUMBER_READS lists."""
        import ast
        found = set()
        for path in sorted(glob.glob(os.path.join(ROOT, "server", "importers", "**", "*.py"), recursive=True)) + [
                os.path.join(ROOT, "server", f) for f in self.NUMBER_FILES]:
            rel = os.path.relpath(path, os.path.join(ROOT, "server")).replace(os.sep, "/")
            with open(path, encoding="utf-8") as f:
                src = f.read()
            tree = ast.parse(src)
            docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}

            def visit(node, scope):
                for child in ast.iter_child_nodes(node):
                    s = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else \
                        child.targets[0].id if isinstance(child, ast.Assign) and scope == "<module>" and isinstance(child.targets[0], ast.Name) else scope
                    if isinstance(child, ast.Call) and (isinstance(child.func, ast.Name) and child.func.id in ("float", "Decimal")
                                                        or isinstance(child.func, ast.Attribute) and child.func.attr == "Decimal"):
                        found.add((rel, s, ast.get_source_segment(src, child)))
                    if isinstance(child, ast.Constant) and isinstance(child.value, str) and id(child) not in docs:
                        found.update((rel, s, m.group()) for m in self.NUMBER_SHAPE.finditer(child.value))
                    visit(child, s)
            visit(tree, "<module>")
        self.assertEqual(sorted(found - set(self.NUMBER_READS)), [],
                         "a number read outside common.number_text: read it with number_text, value_number, range_text or NUMBER")
        self.assertEqual(sorted(set(self.NUMBER_READS) - found), [], "listed in NUMBER_READS but gone: take it off")
        for t, want in ((r"-?\d+(?:\.\d+)?", 1), (r"\d+(\.\d+)?", 1), (r"[\d.]+", 1), (r"[0-9.,]+", 1), (r"\d{1,3}(?:,\d{3})+", 1),
                        (r"\d+\.\d+", 1), (r"\d*[.,]\d+", 1), (r"\d+,\d{1,2}", 1), (r"\d+(?:[.,]\d+)*", 1), (r"(\d+)-day supply", 0),
                        (r"(\d{4})-(\d{2})-(\d{2})", 0), (r"(:\d{2}(?:\.\d+)?)?", 0), (r"[x×]?10\^?[Ee]?\d+/[A-Za-z]+", 0), (r"\s*(\S+)", 0)):
            self.assertEqual(len(self.NUMBER_SHAPE.findall(t)), want, t)   # (the search itself)

    def test_stays(self):
        st = common.inferred_stays({"Mar 02, 2026": ["2026-03-02T06:00:00", "2026-03-04T06:00:00"]},
                                   ["2026-05-01T05:00:00", "2026-05-03T05:00:00", "2026-06-20T05:00:00"], "Other Clinic")
        self.assertEqual([(s["t"], s["end"]) for s in st], [("2026-03-02T00:00:00", "2026-03-04T23:59:00"),
                                                            ("2026-05-01T00:00:00", "2026-05-03T23:59:00"),
                                                            ("2026-06-20T00:00:00", "2026-06-20T23:59:00")])
        self.assertEqual(st[0]["title"], "Hospital stay · Other Clinic")
        s = common.stay("2026-03-01", "2026-03-05", "Northfield General Hospital", "", "Visit list")
        self.assertEqual((s["t"], s["end"], s["sub"]), ("2026-03-01T00:00:00", "2026-03-05T23:59:00", "Northfield General Hospital · 4 nights"))

    def test_lab_days(self):
        """A lab day's title counts its values; its sub is cut at a whole order name, with "…" (#458)."""
        self.assertEqual((common.lab_day_title(1), common.lab_day_title(12, "Northfield Lab")), ("1 lab result", "12 lab results · Northfield Lab"))
        orders = ["COMPREHENSIVE METABOLIC PANEL", "CBC WITH DIFFERENTIAL", "VITAMIN D, 25-HYDROXY", "HEPATIC FUNCTION PANEL",
                  "LIPID PANEL", "THYROID STIMULATING HORMONE", "HEMOGLOBIN A1C", "IRON AND TIBC", "MAGNESIUM"]
        self.assertEqual(common.lab_day_sub(orders[:3]), ", ".join(orders[:3]))
        cut = common.lab_day_sub(orders)
        self.assertLessEqual(len(cut), 160)
        self.assertTrue(cut.endswith(", …"), cut)
        self.assertTrue(all(o in orders for o in cut[:-3].split(", ") if o not in ("VITAMIN D", "25-HYDROXY")), cut)
        self.assertTrue(cut[:-3].startswith(", ".join(orders[:5])), cut)
        self.assertEqual(common.lab_day_sub(["WORD " * 40]), "WORD " * 31 + "WORD…")
        self.assertEqual(common.lab_day_sub(["", "CBC"]), "CBC")
        # a first name of every length around the limit, alone or with others, in words or one long word (#464: one of
        # 158 or 159 characters followed by others raised IndexError, failing the import)
        for n in range(150, 171):
            for name in (("WORD " * 40)[:n - 1] + "X", "X" * n):
                for rest in ([], ["CBC"]):
                    with self.subTest(n=n, words=" " in name, rest=rest):
                        got = common.lab_day_sub([name] + rest)
                        self.assertLessEqual(len(got), 160, got)
                        if n + len(", ".join([""] + rest)) <= 160:
                            self.assertEqual(got, ", ".join([name] + rest))
                        else:
                            self.assertTrue(got.endswith("…") and name.startswith(got[:-1].rstrip(", ")), got)


class JsonBounded(unittest.TestCase):
    """(#1186) every importer that reads a JSON file whole reads it through common.load_json, so what it would take of
    the server's memory is estimated first, its text counted: 16 MB of "[]," as MyChart's test results, a Sanguity
    data.json or an insurer's claims.json took 440 to 490 MB with no bound, and a FHIR bundle of one long string
    holding an emoji eight times its size, which counting its punctuation alone read as nearly nothing."""

    def test_each_refused_before_it_is_read(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded
        from server.importers import claims_bcbs, claims_uhc, epic_mychart, fhir, sanguity
        lists = ', "pad": [' + "[]," * 5_600_000 + "[]]}"   # in the file it pads, after what it's recognised by
        cases = [(epic_mychart, os.path.join("importers", "epic-mychart", "willowbrook-export"),
                  "test-results/willowbrook_test_results_raw.json", lists),
                 (sanguity, os.path.join("importers", "sanguity", "export"), "data.json", lists),
                 (claims_bcbs, os.path.join("importers", "bcbs", "member-export"), "claims.json", lists),
                 (claims_uhc, os.path.join("importers", "uhc", "member-export"), "claims.json", lists),
                 (fhir, None, "bundle.json", '{"resourceType": "Bundle", "x": "\U0001f600' + "a" * 70_000_000 + '"}')]
        for mod, fixture, rel, body in cases:
            with self.subTest(importer=mod.NAME), tempfile.TemporaryDirectory() as d:
                if fixture:
                    shutil.copytree(os.path.join(FIXTURES, fixture), d, dirs_exist_ok=True)
                path = os.path.join(d, *rel.split("/"))
                if body is lists:
                    with open(path, encoding="utf-8-sig") as f:
                        body = f.read().rstrip()[:-1] + lists
                with open(path, "w", encoding="utf-8") as f:
                    f.write(body)
                files = reg.files_in(d)
                r = bounded.run(mod.parse, files, seconds=60, memory_mb=300)
                self.assertFalse(r.ok, r)
                self.assertIn(f"TooLarge: {rel} would take more of the server's memory to read than a health record does",
                              r.why)


class BuildUnchanged(unittest.TestCase):
    """build.py on small fictional exports writes exactly the expected file (bar the time): tests/fixtures/build/
    sources.json (two Epic exports) gives expected.json, and all-sources.json (those, plus the CareSpace, UHC and BCBS
    importer fixtures) gives expected-all.json, so joining sources, shared lab series and claims inside another
    source's hospital stays are covered too."""

    def build(self, config, wrapper=None):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "data.json")
            env = {k: v for k, v in os.environ.items() if k != "RECORDS_ROOT"}
            args = ["--config", os.path.join(FIXTURES, "build", config), "--out", out]
            cmd = [sys.executable, "-I"] + (["-c", wrapper, os.path.join(ROOT, "build.py")] if wrapper else [os.path.join(ROOT, "build.py")])
            subprocess.run(cmd + args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
            with open(out, "rb") as f:
                return re.sub(rb'^\{"built":"[^"]*",', b"{", f.read())

    def test_output(self):
        with open(os.path.join(FIXTURES, "build", "expected.json"), "rb") as f:
            self.assertEqual(self.build("sources.json"), f.read())

    def test_all_sources(self):
        with open(os.path.join(FIXTURES, "build", "expected-all.json"), "rb") as f:
            self.assertEqual(self.build("all-sources.json"), f.read())

    def test_standard_library_only(self):
        """build.py loads nothing but the standard library and the importers it names (never the registry's scan, so
        an importer with a dependency, such as the PDF one, stays out of the setup container's way)."""
        allowed = {"server", "server.importers", "server.importers.common", "server.importers.epic_mychart",
                   "server.importers.ccda", "server.importers.carespace", "server.importers._claims",
                   "server.importers.claims_uhc", "server.importers.claims_bcbs"}
        wrapper = f"""
import runpy, sys
allowed = {allowed!r}
class Guard:
    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top == "server" and name not in allowed or top != "server" and top not in sys.stdlib_module_names:
            raise ImportError("build.py imported " + name)
        return None
sys.meta_path.insert(0, Guard())
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        with open(os.path.join(FIXTURES, "build", "expected-all.json"), "rb") as f:
            self.assertEqual(self.build("all-sources.json", wrapper), f.read())

    def test_a_file_that_cant_be_opened_stops_the_build(self):
        """An export's file the disk can't read stops the build with a message, and the last build stays: one without that
        file's records would have taken its place."""
        wrapper = """
import builtins, errno, runpy, sys
real = builtins.open
def failing(path, *a, **k):
    if "otherclinic" in str(path) and str(path).endswith("_raw.json"):
        raise OSError(errno.EIO, "Input/output error", str(path))
    return real(path, *a, **k)
builtins.open = failing
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "data.json")
            with open(out, "w") as f:
                f.write("the last build")
            r = subprocess.run([sys.executable, "-I", "-c", wrapper, os.path.join(ROOT, "build.py"), "--config",
                                os.path.join(FIXTURES, "build", "sources.json"), "--out", out], capture_output=True, text=True,
                               env={k: v for k, v in os.environ.items() if k != "RECORDS_ROOT"})
            self.assertEqual(r.returncode, 1)
            self.assertRegex(r.stderr, r"otherclinic-20261020: a file couldn't be opened or read, so nothing was built: .*Input/output")
            self.assertNotIn("Traceback", r.stderr)
            with open(out) as f:
                self.assertEqual(f.read(), "the last build")


class BuildVitals(unittest.TestCase):
    """Clinic vitals from Epic visit records through build.py: a reading repeated in two exports counts once, but two
    readings of the same value on one day are two (lab results keep the same value on the same day once)."""

    @staticmethod
    def record(*readings):
        """A fictional C-CDA visit record whose Vital Signs section holds (time, systolic) readings."""
        entries = "".join(
            f'<entry><organizer classCode="CLUSTER" moodCode="EVN"><effectiveTime value="{t}"/><component>'
            f'<observation classCode="OBS" moodCode="EVN"><code code="8480-6" codeSystem="2.16.840.1.113883.6.1"/>'
            f'<value xsi:type="PQ" value="{v}" unit="mm[Hg]"/></observation></component></organizer></entry>'
            for t, v in readings)
        return ('<?xml version="1.0"?>\n<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                '<templateId root="2.16.840.1.113883.10.20.22.1.1"/><component><structuredBody><component><section>'
                f'<code code="8716-3"/>{entries}</section></component></structuredBody></component></ClinicalDocument>')

    def test_vitals_keep_each_reading(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("mychart-20261101", "otherclinic-20261020"):
                shutil.copytree(os.path.join(FIXTURES, "build", name), os.path.join(d, name))
            shutil.copy(os.path.join(FIXTURES, "build", "sources.json"), d)
            vr = os.path.join(d, "mychart-20261101", "visit-records")
            with open(os.path.join(vr, "vitals.xml"), "w", encoding="utf-8") as f:
                f.write(self.record(("202604010915", 128), ("202604011840", 128)))
            os.makedirs(os.path.join(d, "otherclinic-20261020", "visit-records"))
            with open(os.path.join(d, "otherclinic-20261020", "visit-records", "vitals.xml"), "w", encoding="utf-8") as f:
                f.write(self.record(("202604010915", 128)))          # the same reading, in the other export too
            out = os.path.join(d, "data.json")
            env = {k: v for k, v in os.environ.items() if k != "RECORDS_ROOT"}
            subprocess.run([sys.executable, "-I", os.path.join(ROOT, "build.py"), "--config", os.path.join(d, "sources.json"),
                            "--out", out], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
            with open(out, encoding="utf-8") as f:
                data = json.load(f)
        bp = next(s for s in data["labs"] if s["name"] == "Blood pressure, systolic")
        self.assertEqual(bp["panel"], "Vitals")
        self.assertEqual([p[:2] for p in bp["pts"]], [["2026-04-01T09:15:00", 128], ["2026-04-01T18:40:00", 128]])


class ChildEnvironment(unittest.TestCase):
    def test_the_child_gets_the_paths_it_needs_and_none_of_the_servers_secrets(self):
        from server import sandbox
        secrets = {"SANGUITY_TEST_TOKEN": "t", "SMTP_PASSWORD": "p", "HTTPS_PROXY": "http://proxy.invalid:3128", "OIDC_CLIENT_SECRET": "s"}
        keep = {"SANGUITY_KEY_FILE": "/run/secrets/sanguity/data_key", "SANGUITY_DATA": "/data", "TZ": "UTC"}
        with unittest.mock.patch.dict(os.environ, {**secrets, **keep}):
            got = sandbox.run("tests.sandbox_probe:environment")
        self.assertEqual({k: v for k, v in got.items() if k in secrets}, {}, "no secret reaches the child")
        self.assertEqual({k: v for k, v in got.items() if k in keep}, keep, "the paths it opens its files by do")


if __name__ == "__main__":
    unittest.main()
