#!/usr/bin/env python3
"""Epic MyChart importer tests (#28): the plug-in gives what build.py gives for the same export, and its own edge cases.

The comparison reads the fictional exports in tests/fixtures/build/ (mychart-20261101/, otherclinic-20261020/) as one
upload and checks the result against tests/fixtures/build/expected.json, which tests/test_importers.py checks is
build.py's output. The differences allowed are listed in BuildComparison; everything else must match.

  python -m unittest tests.test_importer_epic_mychart -v
"""
import collections, copy, errno, io, json, os, shutil, sys, tempfile, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "tests", "fixtures", "build")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "importers", "epic-mychart", "willowbrook-export")
sys.path.insert(0, ROOT)

from server import importers as reg   # noqa: E402
from server.importers import common, epic_mychart as epic   # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tests"))
import visit_records as V   # noqa: E402


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def copy_tree(src, dst):
    shutil.copytree(src, dst)
    return dst


class Tmp(unittest.TestCase):
    def tmp(self):
        d = tempfile.mkdtemp(prefix="sanguity-epic-")
        self.addCleanup(shutil.rmtree, d, True)
        return d


# ------------------------------------------------------------------ the same results as build.py

def _series_group(name, unit):
    """Which chart a series is: its canonical test and its unit. Lets build.py's "Sodium" (primary export, named as
    reported) and "Sodium, Blood" (other export) meet the plug-in's single canonical "Sodium, Blood" series, and
    "Hemoglobin (Other Clinic)" meet "Hemoglobin (g/L)"."""
    base = name[:-len(name.rsplit(" (", 1)[-1]) - 2] if name.endswith(")") and " (" in name and not name.endswith("(External)") else name
    canon = common.canonical_lab(base) or base
    return canon, common.unit_for(canon, unit)


class BuildComparison(unittest.TestCase):
    """The plug-in reads the build fixture as build.py does. Differences allowed, each applied to build.py's side below:

    1. Event ids and the new "key" fields: ids are numbered per import; keys are new.
    2. Document URLs point into the upload ("mychart-20261101/documents/...") instead of build.py's served
       "records/<folder>/..." prefix.
    3. Series names: the plug-in names every export's series canonically (build.py does it only for the extra
       exports), so the primary's "Sodium" joins the other export's "Sodium, Blood" (mEq/L and mmol/L are one unit
       for sodium), and a test in other units is "<test> (<unit>)" ("Hemoglobin (g/L)") when the export doesn't name
       its organisation. Series are compared chart by chart: the same points, in the same canonical series and unit.
    4. Organisation names and tags that build.py takes from sources.json: "Other Clinic" and its tag "OC" (the
       other export has no visit records, so nothing in it names its organisation), and "Example Health System" on
       the clinic weight (the primary's visit record has no custodian).
    5. Visit details: build.py's {"type": "visit", **visit} let the encounter type overwrite "type" (so the app's
       drawer showed nothing); the plug-in uses the C-CDA importer's visit details. Who and where must match.
    """

    @classmethod
    def setUpClass(cls):
        cls.conf = load(os.path.join(BUILD, "sources.json"))
        cls.build = load(os.path.join(BUILD, "expected.json"))
        files = reg.files_in(BUILD)
        cls.files = files
        cls.hit = reg.match(files)
        cls.out = epic.parse(files)

    # ---- one view of both outputs, with the allowed differences taken out of build.py's side
    def _unconfigured(self):
        """(org, tag) pairs that build.py has only from sources.json (difference 4)."""
        return [(s.get("org", ""), s.get("tag", "")) for s in self.conf.get("epic", [])]

    def _build_side(self):
        b = copy.deepcopy(self.build)
        for org, tag in self._unconfigured():
            for e in b["events"]:
                for f in ("title", "sub"):
                    e[f] = e[f].replace(f" · {org}", "")
                if e.get("src") == tag:
                    del e["src"]
            for s in b["labs"]:
                s["pts"] = [p[:6] if len(p) > 6 and p[6] == tag else p for p in s["pts"]]
        for d in b["details"].values():
            if d.get("type") == "file":                                   # difference 2
                d["url"] = d["url"].split("/", 1)[1] if d["url"].startswith("records/") else d["url"]
        for e in b["events"]:                                             # difference 5
            if e["k"] == "visit":
                d = b["details"][str(e["id"])]
                b["details"][str(e["id"])] = {"type": "visit", "who": d["who"], "where": d["where"]}
        b["clinicWeights"] = [w[:2] for w in b["clinicWeights"]]         # difference 4: the weight's organisation
        return b

    def _plugin_side(self):
        p = copy.deepcopy(json.loads(json.dumps(self.out["data"])))
        for e in p["events"]:
            if e["k"] == "visit":
                d = p["details"][str(e["id"])]
                p["details"][str(e["id"])] = {"type": "visit", "who": d["who"], "where": d["where"]}
        p["clinicWeights"] = [w[:2] for w in p["clinicWeights"]]
        return p

    @staticmethod
    def _events(data):
        """Events without ids and keys (difference 1), each with its details; a lab day with the events it lists."""
        by_id = {e["id"]: e for e in data["events"]}

        def view(e):
            v = {k: x for k, x in e.items() if k not in ("id", "key")}
            d = data["details"].get(str(e["id"]))
            if d and d.get("type") == "labday":
                d = {"type": "labday", "items": sorted(json.dumps(view(by_id[i]), sort_keys=True) for i in d["ids"])}
            v["detail"] = d
            return v
        return sorted(json.dumps(view(e), sort_keys=True, ensure_ascii=False) for e in data["events"])

    @staticmethod
    def _charts(data):
        charts = collections.defaultdict(list)
        for s in data["labs"]:
            charts[_series_group(s["name"], s["unit"])].append(s)
        return charts

    # ---- the checks
    def test_the_registry_picks_this_importer(self):
        self.assertEqual(self.hit["importer"].NAME, "epic-mychart")
        self.assertEqual(self.hit["tied"], [])
        self.assertEqual(reg.check(self.out, self.files), [])
        self.assertEqual(self.out["warnings"], [])

    def test_events_and_details(self):
        self.assertEqual(self._events(self._plugin_side()), self._events(self._build_side()))

    def test_every_details_entry_belongs_to_an_event(self):
        self.assertEqual(len(self.out["data"]["details"]), len(self.build["details"]))

    def test_lab_series(self):
        built, plugin = self._charts(self._build_side()), self._charts(self._plugin_side())
        self.assertEqual(sorted(plugin), sorted(built))
        for chart in built:
            b, p = built[chart], plugin[chart]
            with self.subTest(chart=chart):
                self.assertEqual(len(p), 1)
                self.assertEqual(sorted(p[0]["pts"]), sorted(pt for s in b for pt in s["pts"]))
                self.assertEqual(sorted(p[0]["txt"]), sorted(t for s in b for t in s["txt"]))
                if len(b) == 1:          # nothing merged: the whole series is the same, bar its name and key
                    self.assertEqual({k: v for k, v in p[0].items() if k not in ("name", "key")},
                                     {k: v for k, v in b[0].items() if k != "name"})

    def test_series_names(self):
        """Difference 3, spelled out: build.py's names where they were canonical already, canonical ones otherwise."""
        self.assertEqual(sorted(s["name"] for s in self.out["data"]["labs"]),
                         sorted(["Hemoglobin", "Sodium, Blood", "Potassium, Blood", "WBC", "Hemoglobin (g/L)",
                                 "Platelets (External)", "Blood culture"]))
        same = {s["name"] for s in self.build["labs"]} & {s["name"] for s in self.out["data"]["labs"]}
        self.assertEqual(same, {"Hemoglobin", "Sodium, Blood", "Potassium, Blood", "WBC", "Platelets (External)", "Blood culture"})

    def test_clinic_weights(self):
        self.assertEqual(self._plugin_side()["clinicWeights"], self._build_side()["clinicWeights"])
        self.assertEqual([w[2] for w in self.out["data"]["clinicWeights"]], [""])   # no custodian, so no organisation

    def test_no_name_comes_from_sources_json(self):
        text = json.dumps(self.out, ensure_ascii=False)
        for s in [self.conf["primary"]] + self.conf.get("epic", []):
            self.assertNotIn(s["org"], text)
            if s.get("tag"):
                self.assertNotIn(f'"{s["tag"]}"', text)

    def test_document_urls_are_in_the_upload(self):
        urls = sorted(d["url"] for d in self.out["data"]["details"].values() if d["type"] == "file")
        self.assertEqual(urls, ["mychart-20261101/documents/visit1/2026-01-10_Visit_Summary_1.pdf",
                                "otherclinic-20261020/documents/2026-04-01_Discharge_Note.pdf"])
        self.assertTrue(all(u in self.files for u in urls))


# ------------------------------------------------------------------ detect

class Detect(Tmp):
    def test_epic_exports(self):
        self.assertEqual(epic.detect(reg.files_in(FIXTURE)), 1.0)
        self.assertEqual(epic.detect(reg.files_in(BUILD)), 1.0)
        self.assertEqual(reg.match(reg.files_in(FIXTURE))["importer"].NAME, "epic-mychart")

    def test_a_plain_ccda_upload_is_left_to_ccda(self):
        for case in ("maple-grove-ccd", "riverbend-visit"):
            files = reg.files_in(os.path.join(ROOT, "tests", "fixtures", "importers", "ccda", case))
            self.assertEqual(epic.detect(files), 0.0)
            self.assertEqual(reg.match(files)["importer"].NAME, "ccda")
        d = self.tmp()   # even in a folder called visit-records/
        os.makedirs(os.path.join(d, "visit-records"))
        shutil.copy(os.path.join(ROOT, "tests", "fixtures", "importers", "ccda", "maple-grove-ccd", "maple-grove-ccd.xml"),
                    os.path.join(d, "visit-records", "summary.xml"))
        self.assertEqual(epic.detect(reg.files_in(d)), 0.0)
        self.assertEqual(reg.match(reg.files_in(d))["importer"].NAME, "ccda")

    def test_without_test_results_it_still_beats_ccda_on_the_visit_records(self):
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        shutil.rmtree(os.path.join(d, "test-results"))
        z = os.path.join(d, "visit-records", "willowbrook_visit_records.zip")
        with zipfile.ZipFile(z) as zf:
            loose = zf.read("IHE_XDM/SUBSET01/DOC0001.XML")
        with open(os.path.join(d, "visit-records", "DOC0001.XML"), "wb") as f:
            f.write(loose)
        files = reg.files_in(d)
        self.assertEqual(epic.detect(files), 0.97)
        self.assertEqual(reg.match(files)["importer"].NAME, "epic-mychart")

    def test_other_formats(self):
        for case in ("export", "folder"):
            self.assertEqual(epic.detect(reg.files_in(os.path.join(ROOT, "tests", "fixtures", "importers", "sanguity", case))), 0.0)
        self.assertEqual(epic.detect(reg.files_in(os.path.join(ROOT, "tests", "fixtures", "importers", "fhir", "bundle"))), 0.0)
        self.assertEqual(epic.detect({}), 0.0)

    def test_a_results_file_that_is_not_json_scores_low(self):
        d = self.tmp()
        os.makedirs(os.path.join(d, "test-results"))
        with open(os.path.join(d, "test-results", "x_test_results_raw.json"), "w") as f:
            f.write("not json")
        self.assertLess(epic.detect(reg.files_in(d)), 0.5)


# ------------------------------------------------------------------ parse

class Parse(Tmp):
    def test_names_come_from_the_exports_own_metadata(self):
        data = epic.parse(reg.files_in(FIXTURE))["data"]
        org = "Willowbrook Health System"    # the C-CDA visit records' custodian
        visible = [e for e in data["events"] if e["k"] not in ("letter",)]
        self.assertTrue(all(org in e["sub"] or org in e["title"] for e in visible), [e["sub"] for e in visible])
        self.assertEqual({e.get("src") for e in data["events"] if e["k"] == "lab"}, {org})
        self.assertTrue(all(p[6] in (org, "EXT") for s in data["labs"] for p in s["pts"]))
        self.assertEqual({w[2] for w in data["clinicWeights"]}, {org})
        letter = next(e for e in data["events"] if e["k"] == "letter")
        self.assertEqual(letter["sub"], "Willowbrook Hematology")          # its department, from the letters file
        self.assertEqual(letter["title"], "Insurance authorization: Bone marrow biopsy (AUTH-55120)")

    def test_visit_records_in_a_zip(self):
        data = epic.parse(reg.files_in(FIXTURE))["data"]
        visits = [e for e in data["events"] if e["k"] == "visit"]
        self.assertEqual([(v["t"], v["title"]) for v in visits],
                         [("2026-02-14T07:30:00-06:00", "Outpatient visit"), ("2026-03-08T20:15:00-05:00", "Hospital admission")])
        self.assertEqual([v["key"] for v in visits], ["epic-mychart:1.2.840.114350.1.13.999.2.7.3.698084.8^4400123",
                                                       "epic-mychart:1.2.840.114350.1.13.999.2.7.3.698084.8^4400188"])
        stays = [e for e in data["events"] if e["k"] == "stay"]
        # admissions.json has the stay, so none is guessed from inpatient results, and the C-CDA admission adds none
        self.assertEqual([(s["t"], data["details"][s["id"]]["how"]) for s in stays], [("2026-03-08T00:00:00", "Visit list")])

    @staticmethod
    def _vitals_record(*sets):
        """A fictional visit record whose Vital Signs section holds one organizer per (time, {LOINC: (value, unit)})."""
        orgs = "".join(
            f'<entry><organizer classCode="CLUSTER" moodCode="EVN"><effectiveTime value="{t}"/>'
            + "".join(f'<component><observation classCode="OBS" moodCode="EVN"><code code="{c}" codeSystem="2.16.840.1.113883.6.1"/>'
                      f'<value xsi:type="PQ" value="{v}" unit="{u}"/></observation></component>' for c, (v, u) in obs.items())
            + "</organizer></entry>" for t, obs in sets)
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<ClinicalDocument xmlns="urn:hl7-org:v3" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><templateId root="2.16.840.1.113883.10.20.22.1.1"/>'
                '<custodian><assignedCustodian><representedCustodianOrganization><name>Willowbrook Health System</name>'
                '</representedCustodianOrganization></assignedCustodian></custodian><component><structuredBody><component>'
                '<section><templateId root="2.16.840.1.113883.10.20.22.2.4.1"/><code code="8716-3"/><title>Vital Signs</title>'
                f'{orgs}</section></component></structuredBody></component></ClinicalDocument>')

    def test_vital_signs_from_the_visit_records(self):
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        morning = ("20260214074500-0600", {"8480-6": (128, "mm[Hg]"), "8462-4": (82, "mm[Hg]"), "8867-4": (74, "/min"),
                                           "8310-5": (37.0, "Cel"), "59408-5": (98, "%"), "9279-1": (16, "/min")})
        afternoon = ("20260214151000-0600", {"8480-6": (128, "mm[Hg]"), "8462-4": (80, "mm[Hg]")})
        for name, sets in (("DOCV1.XML", [morning]), ("DOCV2.XML", [morning, afternoon])):   # each repeats the morning's
            with open(os.path.join(d, "visit-records", name), "w", encoding="utf-8") as f:
                f.write(self._vitals_record(*sets))
        out = epic.parse(reg.files_in(d))
        self.assertEqual(reg.check(out, reg.files_in(d)), [])
        labs = {s["name"]: s for s in out["data"]["labs"]}
        org = "Willowbrook Health System"
        sys_bp = labs["Blood pressure, systolic"]
        # the morning's reading once though both records carry it; the afternoon's, the same value, is a reading of its own
        self.assertEqual([p[:2] for p in sys_bp["pts"]], [["2026-02-14T07:45:00-06:00", 128], ["2026-02-14T15:10:00-06:00", 128]])
        self.assertEqual([p[1] for p in labs["Blood pressure, diastolic"]["pts"]], [82, 80])
        self.assertEqual((sys_bp["unit"], sys_bp["panel"], sys_bp["key"]), ("mmHg", "Vitals", "loinc:8480-6"))
        self.assertEqual({p[6] for s in labs.values() if s["panel"] == "Vitals" for p in s["pts"]}, {org})
        self.assertEqual(sys_bp["pts"][0][5], "128 mm[Hg]")                       # as reported
        self.assertEqual([p[1] for p in labs["Temperature"]["pts"]], [98.6])      # 37.0 °C
        for name in ("Heart rate (clinic)", "SpO2 (clinic)", "Respiratory rate (clinic)"):
            self.assertEqual(len(labs[name]["pts"]), 1, name)
        self.assertEqual(len(out["data"]["clinicWeights"]), 2)                  # weights as before, not as a series
        again = epic.parse(reg.files_in(d))
        self.assertEqual([s["key"] for s in out["data"]["labs"]], [s["key"] for s in again["data"]["labs"]])

    ORG = "Willowbrook Health System"

    def clinical_record(self, day, warfarin, afib, extra="", med_id="m1", made=None):
        """A fictional visit record of that day: its lists of medicines, problems, allergies and vaccines, each visit's
        the same but for what changed."""
        entry = lambda x: f"<entry>{x}</entry>"   # noqa: E731
        section = lambda code, title, body: f'<component><section><code code="{code}" codeSystem="2.16.840.1.113883.6.1"/><title>{title}</title>{body}</section></component>'   # noqa: E731
        med = lambda name, i, sig, st, low: entry(   # noqa: E731
            f'<substanceAdministration classCode="SBADM" moodCode="EVN"><id root="1.2.3" extension="{i}"/><text>{sig}</text><statusCode code="{st}"/>'
            f'<effectiveTime xsi:type="IVL_TS">{low}</effectiveTime><consumable><manufacturedProduct><manufacturedMaterial><code displayName="{name}"/>'
            '</manufacturedMaterial></manufacturedProduct></consumable></substanceAdministration>')
        act = lambda i, st, obs: entry(f'<act classCode="ACT" moodCode="EVN"><id root="1.2.4" extension="{i}"/><statusCode code="{st}"/><entryRelationship typeCode="SUBJ">{obs}</entryRelationship></act>')   # noqa: E731
        low = '<low value="20250110"/>'
        body = (section("10160-0", "Medications", med("Warfarin 5 mg tablet", med_id, warfarin[1], warfarin[0], low) + med("Vitamin D", "m2", "", "active", '<low nullFlavor="UNK"/>'))
                + section("11450-4", "Problems", act("p1", afib, f'<observation><effectiveTime>{low}</effectiveTime><value xsi:type="CD" code="49436004" displayName="Atrial fibrillation"/></observation>'))
                + section("48765-2", "Allergies", act("a1", "active", f'<observation><effectiveTime>{low}</effectiveTime><participant typeCode="CSM"><participantRole><playingEntity>'
                                                      '<code code="7980" displayName="Penicillin G"/></playingEntity></participantRole></participant></observation>'))
                + section("11369-6", "Immunizations", entry('<substanceAdministration classCode="SBADM" moodCode="EVN"><id root="1.2.5" extension="i1"/><effectiveTime value="20251002"/>'
                                                            '<consumable><manufacturedProduct><manufacturedMaterial><code displayName="Influenza vaccine"/></manufacturedMaterial></manufacturedProduct></consumable></substanceAdministration>'))
                + extra)
        return ('<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><templateId root="2.16.840.1.113883.10.20.22.1.1"/>'
                f'<effectiveTime value="{made or day}"/><custodian><assignedCustodian><representedCustodianOrganization><name>{self.ORG}</name></representedCustodianOrganization></assignedCustodian></custodian>'
                f'<componentOf><encompassingEncounter><effectiveTime><low value="{day}"/></effectiveTime></encompassingEncounter></componentOf>'
                f'<component><structuredBody>{body}</structuredBody></component></ClinicalDocument>')

    def with_records(self, *records):
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        for i, x in enumerate(records):
            with open(os.path.join(d, "visit-records", f"DOCV{i}.XML"), "w", encoding="utf-8") as f:
                f.write(x)
        out = epic.parse(reg.files_in(d))
        self.assertEqual(reg.check(out, reg.files_in(d)), [])
        return out

    def test_the_visit_records_medicines_problems_allergies_and_vaccines_are_read(self):
        """They were dropped without a word. Each visit record repeats the lists: each is kept once, as the latest visit
        has it, whatever order the files come in; what isn't read is named."""
        plan = ('<component><section><code code="18776-5"/><title>Plan of Treatment</title><entry><act/></entry></section></component>')
        march, june = (self.clinical_record("20260314", ("active", "1 daily"), "active"),
                       self.clinical_record("20260614", ("completed", "1 daily"), "completed", plan))
        late = self.clinical_record("20260314", ("active", "1 daily"), "active", made="202612201001")   # its file made after June's
        for order in ((march, june), (june, march), (june, late), (late, june)):
            out = self.with_records(*order)
            d = out["data"]
            got = [(e["k"], e["title"], d["details"][e["id"]].get("status") or "") for e in d["events"] if e["k"] in ("med", "immunization")]
            self.assertEqual(sorted(got), [("immunization", "Influenza vaccine", ""), ("med", "Warfarin 5 mg tablet", "Completed")])
            self.assertEqual(sorted((p["name"], p["status"], p["src"]) for p in d["problems"]),
                             [("Allergy: Penicillin G", "Active", self.ORG), ("Atrial fibrillation", "Resolved", self.ORG)])
            keyed = [e for e in d["events"] if e["k"] in ("med", "immunization")] + d["problems"]
            self.assertTrue(all(x["key"].startswith("ccda:1.2.") and x["ver"] == {"source": self.ORG} for x in keyed), keyed)
            self.assertEqual(out["warnings"][:2], [   # (then the fixture's own)
                "The visit records: left out Vitamin D: it has no start date. Add it under Medications, with the date it was started, to keep it.",
                "The visit records' sections Sanguity doesn't read were left out: Plan of Treatment (1 entry)."])

    def test_a_medicine_whose_directions_changed_is_the_latest_visits(self):
        old = self.clinical_record("20260314", ("active", "1 daily"), "active")
        d = self.with_records(old, self.clinical_record("20260614", ("active", "half daily"), "active"))["data"]
        meds = [d["details"][e["id"]]["instructions"] for e in d["events"] if e["k"] == "med"]
        self.assertEqual(meds, ["half daily"], "one record by its id: as the latest visit has it")
        d = self.with_records(old, self.clinical_record("20260614", ("active", "half daily"), "active", med_id="m9"))["data"]
        self.assertEqual(sorted((d["details"][e["id"]]["instructions"], d["details"][e["id"]]["status"]) for e in d["events"] if e["k"] == "med"),
                         [("1 daily", "Last on a visit's list 2026-03-14"), ("half daily", "Active")], "two records")

    def lists(self, *visits):
        """What the MyChart export gives of these visits' lists: ({(name, directions): status} of its medicines, {(name,
        status)} of its problems and allergies, its vaccines, its relatives with their conditions, its first warnings)."""
        out = self.with_records(*visits)
        d = out["data"]
        meds = [((e["title"], d["details"][e["id"]].get("instructions") or ""), d["details"][e["id"]].get("status")) for e in d["events"] if e["k"] == "med"]
        self.assertEqual(len(dict(meds)), len(meds), meds)
        return (dict(meds), sorted((p["name"], p["status"]) for p in d["problems"]), sorted(e["title"] for e in d["events"] if e["k"] == "immunization"),
                [(f["relation"], [c["name"] for c in f["conditions"]]) for f in d.get("familyHistory", [])], out["warnings"])

    def test_a_visit_time_no_clock_has_doesnt_stop_the_import(self):
        """An offset no clock has, or a time an offset takes out of the calendar, is taken as written; and what the notes
        say of a medicine stays short, however long its name and directions."""
        aspirin = V.med("Aspirin 81 mg", "20250110", i="m2")
        for day in ("202603141000+9999", "00010101000000+1400", "99991231235900-1200"):
            with self.subTest(day):
                meds = self.lists(V.visit(day, V.meds(aspirin)), V.visit("20260614", V.meds(aspirin)))[0]
                self.assertEqual(meds, {("Aspirin 81 mg", ""): "Active"})
        long = V.visit("20260314", V.meds(*[V.med(f"{k} " + "N" * 500, "20250110", "s" * 500, i=f"n{k}") for k in range(30)]))
        said = self.lists(long, V.visit("20260614", V.meds(aspirin)))[4][0]
        self.assertIn("; and 10 more. ", said)
        self.assertLess(len(said), 4000)

    def test_a_medicine_the_newest_list_lacks_isnt_current(self):
        """A portal drops a stopped medicine from its list rather than say it stopped: it stayed Active, and on the
        emergency card. Only a list that has medicines, all of them readable, says one isn't on it."""
        warfarin, aspirin = V.med("Warfarin 5 mg tablet", "20250110", "1 daily", i="m1"), V.med("Aspirin 81 mg", "20250110", i="m2")
        march = V.visit("20260314", V.meds(warfarin, aspirin))
        meds, _, _, _, said = self.lists(march, V.visit("20260614", V.meds(aspirin)))
        self.assertEqual(meds, {("Warfarin 5 mg tablet", "1 daily"): "Last on a visit's list 2026-03-14", ("Aspirin 81 mg", ""): "Active"})
        self.assertEqual(said[0], "Left out of the current medicines, as the newest visit's list (2026-06-14) doesn't have it: "
                                  "Warfarin 5 mg tablet, 1 daily (last on 2026-03-14). The records don't say whether it was stopped. If it's still taken, add it under Medications.")
        nameless, table = V.med("", "20250110"), "<text><table><tbody><tr><td>Aspirin</td></tr></tbody></table></text>"
        for why, june in (("no list", ()), ("an empty one", (V.meds(),)), ("none known", (V.meds(V.med("", "20260614", never=True)),)),
                          ("an entry with no name", (V.meds(aspirin, nameless),)), ("a table alone", (V.meds(table),)),
                          ("what was given that day", (V.meds(aspirin, title="Medications Given"),)),
                          ("still on it, undated", (V.meds(aspirin, V.med("Warfarin 5 mg tablet", None)),))):
            with self.subTest(why):
                meds, _, _, _, said = self.lists(march, V.visit("20260614", *june))
                self.assertEqual(meds[("Warfarin 5 mg tablet", "1 daily")], "Active")
                self.assertFalse([w for w in said if w.startswith("Left out of the current")])
        # a visit without a date, or another clinic's, says nothing of when; one with its own end or status keeps it
        for june in (V.visit(None, V.meds(aspirin)), V.visit("", V.meds(aspirin)),
                     V.visit("20260614", V.meds(V.med("Aspirin 81 mg EC", "20250110", i="m2")), org="Harbor Clinic (fictional)")):
            self.assertEqual(self.lists(march, june)[0][("Warfarin 5 mg tablet", "1 daily")], "Active")
        done = V.visit("20260314", V.meds(V.med("Warfarin 5 mg tablet", "20250110", "1 daily", "completed", i="m1")))
        self.assertEqual(self.lists(done, V.visit("20260614", V.meds(aspirin)))[0][("Warfarin 5 mg tablet", "1 daily")], "Completed")
        # an empty list since doesn't undo what June's says; a new strength replaces the old one
        meds = self.lists(march, V.visit("20260614", V.meds(aspirin, V.med("Warfarin 2 mg tablet", "20260601", i="m9"))), V.visit("20260914", V.meds()))[0]
        self.assertEqual(meds, {("Warfarin 5 mg tablet", "1 daily"): "Last on a visit's list 2026-03-14", ("Aspirin 81 mg", ""): "Active", ("Warfarin 2 mg tablet", ""): "Active"})

    def test_a_medicine_whose_end_is_in_the_year_1_is_still_on_the_newest_list(self):   # #2138
        """Some portals write "no end date" as 0001-01-01: a list of such medicines is one of what's taken, not of what's over."""
        warfarin, aspirin = V.med("Warfarin 5 mg tablet", "20250110", "1 daily", i="m1"), V.med("Aspirin 81 mg", "20250110", i="m2", end="00010101")
        for st, was in (("active", "Last on a visit's list 2026-03-14"), ("completed", "Active")):
            june = V.visit("20260614", V.meds(aspirin.replace('code="active"', f'code="{st}"')))
            meds = self.lists(V.visit("20260314", V.meds(warfarin, aspirin)), june)[0]
            self.assertEqual(meds, {("Warfarin 5 mg tablet", "1 daily"): was, ("Aspirin 81 mg", ""): st.capitalize()})

    def test_a_visit_counts_by_its_end_and_only_a_later_list_says_what_isnt_on_it(self):
        """A medicine begun at discharge was left off the card by the list of an operation during the stay, and one on a
        summary made since by a visit's list before it. Where it isn't known that the list lacking it is the later one,
        a medicine stays current."""
        aspirin, apixaban = V.med("Aspirin 81 mg", "20250110", i="m2"), V.med("Apixaban 5 mg", "20260308", i="m7")
        both, one = V.meds(aspirin, apixaban), V.meds(aspirin)
        stay, late = V.visit("20260301", both, end="20260308"), V.visit("20260401", one)
        for why, visits in (("an operation within the stay", (stay, V.visit("20260302", one))),
                            ("the same, the stay's end not given", (V.visit("20260301", both), V.visit("20260302", one))),
                            ("a record of the day it ended, with a time", (stay, V.visit("202603081400", one))),
                            ("one of the day it began, the stay's end given with a time", (V.visit("20260308", both), V.visit("202603080900", one, end="202603081500"))),
                            ("a visit said to end long after its record was made", (V.visit("20260601", both), V.visit("20260401", one, end="29991231"))),
                            ("a summary made since", (stay, late, V.visit(None, both))),
                            ("a summary made since, alone in having it", (late, V.visit(None, both))),
                            ("a summary made since has it undated", (stay, late, V.visit(None, V.meds(aspirin, V.med("Apixaban 5 mg", None))))),
                            ("a summary made since can't be read", (stay, late, V.visit(None, V.meds(aspirin, V.med("", "20260308"))))),
                            ("a visit of no known day has it too", (stay, late, V.visit("", both))),
                            ("a series of visits that began before it", (V.visit("20260314", both), V.visit("20260110", one, end="20260630"))),
                            ("one that began the day of the visit", (V.visit("202603140900", both), V.visit("20260314", one, end="20260630"))),
                            ("one that began during the visit", (V.visit("202603140900", both, end="202603141100"), V.visit("202603141000", one, end="20260630"))),
                            ("one that began late that day", (V.visit("20260314", both), V.visit("202603142300-0600", one, end="20260630"))),
                            ("only a summary lacks it", (stay, V.visit(None, one)))):
            for order in (visits, visits[::-1]):
                with self.subTest(why):
                    meds, _, _, _, said = self.lists(*order)
                    self.assertEqual(meds, {("Aspirin 81 mg", ""): "Active", ("Apixaban 5 mg", ""): "Active"})
                    self.assertFalse([w for w in said if w.startswith("Left out of the current")])
        last = "Last on a visit's list "
        for why, visits, day in (("a visit since the stay", (stay, late), "2026-03-08"),
                                 ("a summary made before the newest visit", (stay, V.visit(None, both, made="202603201000"), late), "2026-03-20"),
                                 ("two visits of one day, both with a time", (V.visit("202604010900", both), V.visit("202604011400", one)), "2026-04-01"),
                                 ("a series that began after it", (V.visit("20260314", both), V.visit("20260315", one, end="20260630")), "2026-03-14"),
                                 ("a visit whose end is given in another offset", (V.visit("20260310", both), V.visit("202604012300-0600", one, end="202604020100+0000")), "2026-03-10"),
                                 ("a visit said to end before it began", (V.visit("20260310", both), V.visit("20260401", one, end="20260301")), "2026-03-10")):
            for order in (visits, visits[::-1]):
                with self.subTest(why):
                    self.assertEqual(self.lists(*order)[0], {("Aspirin 81 mg", ""): "Active", ("Apixaban 5 mg", ""): last + day})
        # what a summary made since says is newer than the visits: it ended
        done = V.visit(None, V.meds(aspirin, V.med("Apixaban 5 mg", "20260308", st="completed", i="m7")))
        self.assertEqual(self.lists(stay, done)[0][("Apixaban 5 mg", "")], "Completed")

    def test_a_medicine_renewed_or_with_new_directions_isnt_said_to_be_left_out(self):
        """A renewal is a new entry, with an id and a day of its own: the note said the newest list hasn't got the
        medicine, and to add it, which put it on the card twice."""
        aspirin = V.med("Aspirin 81 mg", "20250110", i="m2")
        old = lambda sig="1 daily": V.med("Warfarin 5 mg tablet", "20250110", sig, i="m1")   # noqa: E731
        new = lambda sig="1 daily", **k: V.med("Warfarin 5 mg tablet", "20260601", sig, i="m9", **k)   # noqa: E731
        march, day = V.visit("20260314", V.meds(aspirin, old())), "20260614"
        left = lambda said: [w for w in said if w.startswith(("Left out of the current", "Listed with other"))]   # noqa: E731
        for why, visits in (("renewed", (march, V.visit(day, V.meds(aspirin, new())))),
                            ("renewed until a day to come", (march, V.visit(day, V.meds(aspirin, new(end="20261231"))))),
                            ("renewed, and ended since", (march, V.visit(day, V.meds(aspirin, new(st="completed"))))),
                            ("renewed on a summary made since", (march, V.visit(day, V.meds(aspirin)), V.visit(None, V.meds(aspirin, new())))),
                            ("renewed, its directions spaced otherwise", (march, V.visit(day, V.meds(aspirin, new("1  Daily")))))):
            with self.subTest(why):
                self.assertEqual(left(self.with_records(*visits)["warnings"]), [])
        other = "Listed with other directions on the newest visit's list (2026-06-14): Warfarin 5 mg tablet, 1 daily (last on 2026-03-14)."
        for sig, k in (("half daily", {}), ("", {}), ("half daily", {"end": "20261231"})):
            with self.subTest(sig=sig, **k):
                meds, _, _, _, said = self.lists(march, V.visit(day, V.meds(aspirin, new(sig, **k))))
                self.assertEqual((left(said), meds[("Warfarin 5 mg tablet", sig)]), ([other], "Active"))
        # one of two schedules dropped is said, and one really gone still in a sentence of its own
        both = V.visit("20260314", V.meds(aspirin, old(), V.med("Warfarin 5 mg tablet", "20250110", "2 on Sundays", i="m3")))
        self.assertEqual(left(self.lists(both, V.visit(day, V.meds(old("2 on Sundays").replace("m1", "m3"))))[4]),
                         ["Left out of the current medicines, as the newest visit's list (2026-06-14) doesn't have it: Aspirin 81 mg (last on 2026-03-14). "
                          "The records don't say whether it was stopped. If it's still taken, add it under Medications.", other])
        # other directions that ended aren't what is taken now: it isn't on the card, so the note says what to do
        said = left(self.lists(march, V.visit(day, V.meds(aspirin, new("half daily", st="completed"))))[4])
        self.assertEqual([w[:7] for w in said], ["Left ou"])

    def test_a_list_of_ended_courses_alone_ends_nothing(self):
        """June's list was one completed course: everything else was left off the card."""
        march = V.visit("20260314", V.meds(V.med("Warfarin 5 mg", "20250110", i="m1"), V.med("Aspirin 81 mg", "20250110", i="m2")))
        course = lambda st="active", end=None: V.med("Amoxicillin", "20260601", "3 daily", st, i="m8", end=end)   # noqa: E731
        ended = (course("completed"), course("aborted"), course("suspended"), course(end="20260610"), course(end="20260614"))
        for n, x in enumerate(ended):
            with self.subTest(n):
                meds = self.lists(march, V.visit("20260614", V.meds(x)))[0]
                self.assertEqual((meds[("Warfarin 5 mg", "")], meds[("Aspirin 81 mg", "")]), ("Active", "Active"))
        for n, x in enumerate((course(), course(end="20260620"))):   # one still taken says it's a list of what is
            with self.subTest(n):
                self.assertEqual(self.lists(march, V.visit("20260614", V.meds(ended[0].replace("Amoxicillin", "Cefalexin"), x)))[0][("Warfarin 5 mg", "")],
                                 "Last on a visit's list 2026-03-14")

    def test_a_medicine_on_the_newest_list_undated_and_renamed_is_still_on_it(self):
        march = V.visit("20260314", V.meds(V.med("Warfarin 5 mg", "20250110", i="m1"), V.med("Aspirin 81 mg", "20250110", i="m2")))
        meds, _, _, _, said = self.lists(march, V.visit("20260614", V.meds(V.med("Aspirin 81 mg", "20250110", i="m2"), V.med("COUMADIN 5 mg", None, i="m1"))))
        self.assertEqual(meds, {("Warfarin 5 mg", ""): "Active", ("Aspirin 81 mg", ""): "Active"})
        self.assertFalse([w for w in said if w.startswith("Left out of the current")])

    def test_two_health_systems_entries_with_one_id_are_both_kept(self):
        """Ids are compared with whose they are: of an allergy at each of two systems, one was dropped, unsaid."""
        def record(day, org, problem, allergy, med, flu, relative, st="active"):
            return V.visit(day, V.problems(V.problem(problem, "20200101", st, i="1")), V.allergies(V.allergy(allergy, "20200101", st, i="2")), V.meds(V.med(med, "20250110", st=st, i="3")),
                           V.vaccines(V.vaccine(flu, "20251002", st, i="4")), V.family(V.relative("MTH", [relative], i="5")), org=org)
        a = record("20260314", "A Health", "Asthma", "Penicillin", "Warfarin", "Flu", "Stroke")
        b = record("20260614", "B Health", "Gout", "Latex", "Metformin", "Tetanus", "Gout")
        for order in ((a, b), (b, a)):
            meds, problems, vaccines, family, _ = self.lists(*order)
            self.assertEqual(meds, {("Warfarin", ""): "Active", ("Metformin", ""): "Active"})
            self.assertEqual([n for n, _ in problems], ["Allergy: Latex", "Allergy: Penicillin", "Asthma", "Gout"])
            self.assertEqual((vaccines, sorted(c for _, c in family)), (["Flu", "Tetanus"], [["Gout"], ["Stroke"]]))
        # what one system withdraws, or no longer lists, stays the other's
        withdrawn = record("20260914", "B Health", "Gout", "Latex", "Metformin", "Tetanus", "Gout", "nullified")
        meds, problems, vaccines, _, _ = self.lists(a, b, withdrawn)
        self.assertEqual((meds, problems, vaccines), ({("Warfarin", ""): "Active"}, [("Allergy: Penicillin", "Active"), ("Asthma", "Active")], ["Flu"]))
        # two exports whose records name no health system: each export's are its own
        d = self.tmp()
        for name, r in (("one", a.replace("A Health", "")), ("two", b.replace("B Health", ""))):
            copy_tree(FIXTURE, os.path.join(d, name))
            shutil.rmtree(os.path.join(d, name, "visit-records"), True)
            os.makedirs(os.path.join(d, name, "visit-records"))
            with open(os.path.join(d, name, "visit-records", "v.xml"), "w", encoding="utf-8") as f:
                f.write(r)
        out = epic.parse(reg.files_in(d))
        self.assertEqual(sorted(p["name"] for p in out["data"]["problems"]), ["Allergy: Latex", "Allergy: Penicillin", "Asthma", "Gout"])
        self.assertEqual({x["status"] for x in out["data"]["details"].values() if x.get("type") == "med"}, {"Active"})

    def test_what_a_visit_withdraws_is_gone(self):
        """An entry nullified, negated or entered in error at a later visit was skipped there and kept from the visit
        before, as Active."""
        def record(day, withdrawn=False, ids=True, **neg):
            st, i = ("nullified" if withdrawn else "active"), (lambda x: x if ids else None)
            return V.visit(day, V.meds(V.med("Warfarin 5 mg", "20250110", "1 daily", st, i=i("m1")), V.med("Aspirin 81 mg", "20250110")),
                           V.problems(V.problem("Asthma", "20200101", st, i=i("p1"), **neg)), V.allergies(V.allergy("Penicillin", "20200101", st, i=i("a1"), **neg)),
                           V.vaccines(V.vaccine("Flu", "20251002", st, i=i("i1"))))
        for ids in (True, False):
            with self.subTest(ids=ids):
                there = self.lists(record("20260314", ids=ids))
                self.assertEqual((len(there[0]), len(there[1]), there[2]), (2, 2, ["Flu"]))
                for visits in ((record("20260314", ids=ids), record("20260614", True, ids)), (record("20260614", True, ids), record("20260314", ids=ids)),
                               (record("20260314", ids=ids), record("20260614", True, ids), V.visit("20260914", V.meds(V.med("Aspirin 81 mg", "20250110"))))):
                    self.assertEqual(self.lists(*visits)[:3], ({("Aspirin 81 mg", ""): "Active"}, [], []))
                # listed again since: it's back
                self.assertEqual(self.lists(record("20260314", True, ids), record("20260614", ids=ids))[:3], there[:3])
                self.assertEqual(self.lists(record("20260314", ids=ids), record("20260614", ids=ids, never=True))[1], [], "said not to have it")
        said = V.visit("20260614", V.problems(V.problem("Asthma", "20200101", i="p1", status="Entered in error")))
        self.assertNotIn(("Asthma", "Active"), self.lists(record("20260314"), said)[1])

    def test_each_once_when_its_name_changed_or_it_has_no_id(self):
        def visit(day, i, warfarin, asthma, flu, *family):
            return V.visit(day, V.meds(V.med(warfarin, "20250110", "1 daily", i=i and "m1")), V.problems(V.problem(asthma, "20200101", i=i and "p1")),
                           V.vaccines(V.vaccine(flu, "20251002", i=i and "i1")), V.family(V.relative("MTH", family, i=i and "f1")))
        got = self.lists(visit("20260314", 1, "Warfarin 5 mg", "HTN", "Flu", "Stroke"), visit("20260614", 1, "Warfarin sodium 5 mg tablet", "Hypertension", "Influenza, seasonal", "Stroke", "Gout"))
        now = ({("Warfarin sodium 5 mg tablet", "1 daily"): "Active"}, [("Hypertension", "Active")], ["Influenza, seasonal"], [("Mother", ["Stroke", "Gout"])])
        self.assertEqual(got[:4], now)
        got = self.lists(visit("20260314", 0, "Warfarin", "Asthma", "Flu", "Stroke"), visit("20260614", 0, "Warfarin", "Asthma", "Flu", "Stroke", "Gout"))
        self.assertEqual(got[:4], ({("Warfarin", "1 daily"): "Active"}, [("Asthma", "Active")], ["Flu"], [("Mother", ["Stroke", "Gout"])]))
        # without ids: directions changed, then completed; no allergies known, dated anew each visit
        med = lambda sig, st="active": V.meds(V.med("Warfarin 5 mg", "20250110", sig, st))   # noqa: E731
        self.assertEqual(self.lists(V.visit("20260314", med("1 daily")), V.visit("20260614", med("half daily")))[0], {("Warfarin 5 mg", "half daily"): "Active"})
        self.assertEqual(self.lists(V.visit("20260314", med("1 daily")), V.visit("20260614", med("half daily", "completed")))[0], {("Warfarin 5 mg", "half daily"): "Completed"})
        none = lambda day: V.visit(day, V.allergies(V.allergy(None, day, never=True)))   # noqa: E731
        self.assertEqual(self.lists(none("20260314"), none("20260614"))[1], [("Allergy: No known allergies", "Active")])
        more = none("20260314").replace("</observation>", '<entryRelationship typeCode="SUBJ"><act><code code="48767-8"/><text>rash with sulfa</text></act></entryRelationship></observation>')   # #2140
        for first, then in ((more, none("20260614")), (none("20260314"), more.replace("20260314", "20260614"))):
            self.assertEqual(self.lists(first, then)[1], [("Allergy: No known allergies", "Active")] * 2, "one whose comment says more isn't the plain one")
        self.assertEqual(self.lists(more, more.replace("20260314", "20260614"))[1], [("Allergy: No known allergies", "Active")], "the same said twice")
        # two schedules under one id stay two; the one no longer listed is said so
        two = [V.med("Insulin glargine", "20250110", sig, i="m1") for sig in ("10 units every morning", "22 units at bedtime")]
        self.assertEqual(len(self.lists(V.visit("20260314", V.meds(*two)), V.visit("20260614", V.meds(*two)))[0]), 2)
        apart = [V.med("Insulin glargine", "20250110", sig, i=i) for i, sig in (("m1", "10 units every morning"), ("m2", "22 units at bedtime"))]
        self.assertEqual(self.lists(V.visit("20260314", V.meds(*apart)), V.visit("20260614", V.meds(apart[0])))[0],
                         {("Insulin glargine", "10 units every morning"): "Active", ("Insulin glargine", "22 units at bedtime"): "Last on a visit's list 2026-03-14"})

    def test_of_two_visits_whose_order_isnt_known_the_ended_one_is_kept(self):
        on, off = (V.visit(None, V.meds(V.med("Warfarin 5 mg", "20250110", "1 daily", st, i="m1")), V.problems(V.problem("Asthma", "20200101", st, i="p1")))
                   for st in ("active", "completed"))
        for order in ((on, off), (off, on)):
            self.assertEqual(self.lists(*order)[:2], ({("Warfarin 5 mg", "1 daily"): "Completed"}, [("Asthma", "Resolved")]))

    def test_a_weight_in_a_unit_not_known_is_said(self):
        weigh = lambda day, x, unit: self._vitals_record((f"{day}074500-0600", {"29463-7": (x, unit)})).replace(   # noqa: E731
            '<value ', f'<effectiveTime value="{day}074500-0600"/><value ')
        firkin = weigh("20260215", 9, "firkin")
        out = self.with_records(weigh("20260214", 70, "kgs"), firkin, firkin)   # each visit record repeats it: said once
        self.assertIn(154.3, [w[1] for w in out["data"]["clinicWeights"]])
        self.assertFalse([w for w in out["data"]["clinicWeights"] if w[0].startswith("2026-02-15")])
        self.assertIn("1 reading in a unit Sanguity doesn't know was left out: weight (firkin).", out["warnings"])

    def test_the_same_result_twice_in_a_day_is_two_points(self):
        """The export's own results at two times of a day are two, whatever their values; another system's copy of one
        ("(External)") is still that one."""
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        p = os.path.join(d, "test-results", "willowbrook_test_results_raw.json")
        doc = load(p)

        def result(name, at):
            return {"results": [{"orderMetadata": {"prioritizedInstantISO": at, "resultType": "LAB"}, "resultComponents": [
                {"componentInfo": {"name": name, "units": "mmol/L"}, "componentResultInfo": {"value": "3.3", "numericValue": 3.3}}]}]}
        for i, (name, at) in enumerate((("Potassium", "2025-05-01T08:00:00-05:00"), ("Potassium", "2025-05-01T19:00:00-05:00"),
                                        ("Potassium", "2025-05-01T19:00:00-05:00"), ("Potassium (External)", "2025-05-01T12:00:00-05:00"))):
            doc["details"][f"x{i}"] = result(name, at)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        labs = {s["name"]: s for s in epic.parse(reg.files_in(d))["data"]["labs"]}
        got = [x[0] for s in labs.values() if s["name"].startswith("Potassium") for x in s["pts"] if x[0].startswith("2025-05-01")]
        self.assertEqual(sorted(got), ["2025-05-01T08:00:00-05:00", "2025-05-01T19:00:00-05:00"])

    def test_provider_comments_are_their_text(self):
        """(#1227) a provider comment is shown as its words, not as the JSON object the export holds it in: the lab
        drawer showed {"text": " White count a little high; recheck in a month. "}. A plain string comment is kept as
        it is, and an empty one left out."""
        data = epic.parse(reg.files_in(FIXTURE))["data"]
        got = [c for d in data["details"].values() if isinstance(d, dict) for c in d.get("comments") or []]
        self.assertEqual(got, ["White count a little high; recheck in a month."])
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        p = os.path.join(d, "test-results", "willowbrook_test_results_raw.json")
        doc = load(p)
        r = next(r for x in doc["details"].values() for r in x.get("results") or [] if r.get("providerComments"))
        r["providerComments"] = [{"text": "<p>Fasting &amp; rested</p>"}, "Seen by Dr. Ellis", {"text": ""}, {}]
        with open(p, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        data = epic.parse(reg.files_in(d))["data"]
        got = [c for x in data["details"].values() if isinstance(x, dict) for c in x.get("comments") or []]
        self.assertEqual(got, ["Fasting & rested", "Seen by Dr. Ellis"])

    def test_long_conversations_are_read_whole(self):
        data = epic.parse(reg.files_in(FIXTURE))["data"]
        conv = next(e for e in data["events"] if e["title"] == "Question about my white count")
        self.assertEqual(conv["sub"], "2 messages · Dr. Rowan Ellis · Willowbrook Health System")
        self.assertEqual([m["from"] for m in data["details"][conv["id"]]["messages"]], ["You", "Dr. Rowan Ellis"])
        kinds = {e["title"]: e["k"] for e in data["events"] if e["k"].endswith("msg") or e["k"] == "message"}
        self.assertEqual(kinds, {"Question about my white count": "message", "Appointment reminder": "appt_msg", "(no subject)": "auto_msg"})

    def test_a_conversation_whose_first_message_date_is_impossible_keeps_the_others(self):   # review of #1360
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "x"))
        p = os.path.join(d, "messages", "willowbrook_messages_long_conversations_full.json")
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        doc["c1"]["messages"][1]["deliveryInstantISO"] = "2026-02-30T08:00:00-06:00"   # the first, in time
        with open(p, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        out = epic.parse(reg.files_in(d))
        conv = next(e for e in out["data"]["events"] if e["title"] == "Question about my white count")
        self.assertEqual(conv["t"][:10], "2026-02-15")
        self.assertEqual([m["t"][:10] for m in out["data"]["details"][conv["id"]]["messages"]], ["2026-02-15"], "the dated one kept")
        self.assertEqual(len([w for w in out["warnings"] if "exist on the calendar" in w]), 1, out["warnings"])

    def test_keys_are_stable(self):
        a = epic.parse(reg.files_in(FIXTURE))
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "somewhere", "else"))
        b = epic.parse(reg.files_in(os.path.dirname(os.path.dirname(d))))
        self.assertEqual([e["key"] for e in a["data"]["events"]], [e["key"] for e in b["data"]["events"]])
        self.assertEqual([s["key"] for s in a["data"]["labs"]], [s["key"] for s in b["data"]["labs"]])
        self.assertTrue(all(e["key"].startswith("epic-mychart:") for e in a["data"]["events"]))
        self.assertEqual(reg.check(a, reg.files_in(FIXTURE)), [])

    def test_a_second_export_in_other_units_gets_its_own_series(self):
        up = self.tmp()
        copy_tree(FIXTURE, os.path.join(up, "a-willowbrook"))
        copy_tree(os.path.join(BUILD, "otherclinic-20261020"), os.path.join(up, "b-otherclinic"))
        out = epic.parse(reg.files_in(up))
        self.assertEqual(reg.check(out, reg.files_in(up)), [])
        names = {s["name"]: s for s in out["data"]["labs"]}
        self.assertEqual(names["Hemoglobin (g/L)"]["unit"], "g/L")       # the other export names no organisation
        self.assertEqual(names["Hemoglobin (g/L)"]["key"], "loinc:718-7|g/L")
        self.assertEqual(names["Hemoglobin"]["key"], "loinc:718-7|g/dL")
        self.assertEqual(len(names["Sodium, Blood"]["pts"]), 3)          # mEq/L and mmol/L: one chart
        labdays = [e["key"] for e in out["data"]["events"] if e["k"] == "lab"]
        self.assertEqual(len(labdays), len(set(labdays)))

    def test_a_range_given_as_text_alone(self):
        """#836: a component whose range is only formatted ("<16.0", no low or high) is read through the one range
        parser (common.range_text), its edge kept: it was dropped, no range and no flag on Labs while the drawer showed
        the text beside the value. The row keeps the text as formatted."""
        got = []
        for value, text in (("16.0", "<16.0"), ("16.0", "less than 16.0"), ("16.0", "<=16.0"), ("12.0", ">12.0"), ("12.0", "≥ 12.0"),
                            ("11.2", "12.0-16.0 g/dL"), ("13", "See note")):
            up = self.tmp()
            copy_tree(FIXTURE, os.path.join(up, "export"))
            p = os.path.join(up, "export", "test-results", "willowbrook_test_results_raw.json")
            doc = load(p)
            hgb = doc["details"]["a1"]["results"][0]["resultComponents"][0]   # HGB, 13.1 against 12.0 - 16.0
            self.assertEqual(hgb["componentInfo"]["name"], "HGB")
            hgb["componentResultInfo"] = {"value": value, "numericValue": float(value), "referenceRange": {"formattedReferenceRange": text}}
            with open(p, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            out = epic.parse(reg.files_in(up))
            pt = next(q for s in out["data"]["labs"] if s["name"] == "Hemoglobin" for q in s["pts"] if q[0].startswith("2026-02-14"))
            row = next(r for e in out["data"]["details"].values() if isinstance(e, dict) for r in e.get("rows") or [] if r[0] == "HGB" and r[1] == value)
            got.append([pt[2], pt[3], pt[4], (pt[7:] or [""])[0], row[3]])
        self.assertEqual(got, [[None, 16, "H", "<", "<16.0"], [None, 16, "H", "<", "less than 16.0"], [None, 16, "", "", "<=16.0"],
                               [12, None, "L", ">", ">12.0"], [12, None, "", "", "≥ 12.0"], [12, 16, "L", "", "12.0-16.0 g/dL"],
                               [None, None, "", "", "See note"]])

    def test_a_number_no_browser_can_read_is_left_out_with_a_warning(self):
        """(#1218) a result's number of 1e999 (Infinity once read), or NaN or Infinity written bare, was saved as it was,
        and the profile's records then held bare Infinity or NaN, which the page can't parse. Each is left out, said
        once in a warning; the rest of the result is read."""
        up = self.tmp()
        copy_tree(FIXTURE, os.path.join(up, "export"))
        p = os.path.join(up, "export", "test-results", "willowbrook_test_results_raw.json")
        doc = load(p)
        hgb, wbc, na = (c["componentResultInfo"] for c in doc["details"]["a1"]["results"][0]["resultComponents"])
        hgb["numericValue"], wbc["referenceRange"]["low"], na["referenceRange"]["high"] = float("nan"), float("-inf"), 123456.789
        with open(p, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc).replace("123456.789", "1e999"))   # NaN and -Infinity bare, and 1e999
        out = epic.parse(reg.files_in(up))
        json.dumps(out, allow_nan=False)   # what the page can parse
        self.assertIn("Left out 3 numbers too large to keep or not a number at all (such as Infinity or NaN).", out["warnings"])
        on = lambda name: [q[1:5] for s in out["data"]["labs"] if s["name"] == name for q in s["pts"] if q[0].startswith("2026-02-14")]   # noqa: E731
        self.assertEqual(on("Hemoglobin"), [])
        self.assertEqual(on("WBC"), [[11.8, None, 11, "H"]])
        self.assertEqual(on("Sodium, Blood"), [[141, 135, None, ""]])

    def test_an_integer_too_large_for_a_number_is_left_out_with_a_warning(self):
        """(review of batch 2 task 3) a result's number written as a 400-digit integer (1e999's integer form) is left
        out with the warning, as 1e999 is."""
        up = self.tmp()
        copy_tree(FIXTURE, os.path.join(up, "export"))
        p = os.path.join(up, "export", "test-results", "willowbrook_test_results_raw.json")
        doc = load(p)
        doc["details"]["a1"]["results"][0]["resultComponents"][0]["componentResultInfo"]["numericValue"] = 123456.789
        with open(p, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc).replace("123456.789", "1" + "0" * 400))
        out = epic.parse(reg.files_in(up))
        self.assertIn("Left out 1 number too large to keep or not a number at all (such as Infinity or NaN).", out["warnings"])
        self.assertFalse([q for s in out["data"]["labs"] if s["name"] == "Hemoglobin" for q in s["pts"] if q[0].startswith("2026-02-14")])

    def test_damaged_visit_records_are_skipped_with_a_warning(self):
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        with open(os.path.join(d, "visit-records", "broken.zip"), "wb") as f:
            f.write(b"PK\x03\x04 not really a zip")
        with zipfile.ZipFile(os.path.join(d, "visit-records", "hostile.zip"), "w") as z:
            z.writestr("DOC.XML", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
                                  '<ClinicalDocument xmlns="urn:hl7-org:v3">&a;</ClinicalDocument>')
        with open(os.path.join(d, "visit-records", "cut.xml"), "w") as f:
            f.write('<ClinicalDocument xmlns="urn:hl7-org:v3"><component>')
        out = epic.parse(reg.files_in(d))
        w = " ".join(out["warnings"])
        self.assertIn("broken.zip couldn't be unpacked", w)
        self.assertIn("DOCTYPE or ENTITY", w)
        self.assertIn("cut.xml is not well-formed XML", w)
        self.assertEqual(len([e for e in out["data"]["events"] if e["k"] == "visit"]), 2)   # the good ones still read

    def test_a_file_that_cant_be_opened_stops_the_import(self):
        """A file of the export that's there but can't be opened or read (a disk error, too many files open, gone since) is
        no damaged file to leave out: a short import would pass for the whole export. It stops, and nothing is saved."""
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        with open(os.path.join(d, "visit-records", "loose.xml"), "w") as f:
            f.write("<other/>")
        files = reg.files_in(d)
        self.assertTrue(epic.parse(files)["data"]["events"])
        read = [r for r in files if r.endswith((".json", ".xml", ".zip"))]
        self.assertEqual(len(read), 7, read)
        for rel in read:
            with self.subTest(rel), self.assertRaises(FileNotFoundError):
                epic.parse({**files, rel: files[rel] + ".gone"})
        with mock.patch.object(zipfile, "_EndRecData", side_effect=OSError(errno.EIO, "Input/output error")):   # a zip's last bytes
            with self.assertRaisesRegex(OSError, "Input/output"):
                epic.parse(files)
        # nor does the C-CDA importer take the visit records alone when the results are what can't be opened
        files = reg.files_in(os.path.join(BUILD, "mychart-20261101"))
        rel = next(r for r in files if r.endswith("test_results_raw.json"))
        with mock.patch.object(reg.log, "exception"), self.assertRaises(FileNotFoundError):
            reg.run({**files, rel: files[rel] + ".gone"})

    def test_a_zip_damaged_inside_is_skipped_with_a_warning(self):
        """Damaged bzip2 data fails to unpack with an OSError, as a disk does, but one with no errno: left out, and said."""
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        p = os.path.join(d, "visit-records", "damaged.zip")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_BZIP2) as z:
            z.writestr("DOC.XML", os.urandom(5000))
        with open(p, "r+b") as f:
            f.seek(60)
            f.write(b"x" * 30)
        with zipfile.ZipFile(p) as z, self.assertRaises(OSError):
            z.read("DOC.XML")
        out = epic.parse(reg.files_in(d))
        self.assertIn("damaged.zip couldn't be unpacked", " ".join(out["warnings"]))
        self.assertEqual(len([e for e in out["data"]["events"] if e["k"] == "visit"]), 2)

    def test_a_zip_inside_is_held_to_the_zip_bomb_rule(self):
        """(#1186) visit-records/*.zip is a zip inside the upload, kept as a file and unpacked here: a 40 KB export whose
        one XML was 40 MB of "<a/>" deflated 1000:1 took 1 GB of the server's memory, three of them more than 3 GB."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        bomb = b'<ClinicalDocument xmlns="urn:hl7-org:v3">' + b"<a/>" * (10 * 2 ** 20) + b"</ClinicalDocument>"
        with zipfile.ZipFile(os.path.join(d, "visit-records", "records.zip"), "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for i in range(3):
                z.writestr(f"visit{i}.xml", bomb)
        del bomb
        self.assertLess(os.path.getsize(os.path.join(d, "visit-records", "records.zip")), 200_000)
        r = bounded.run(epic.parse, reg.files_in(d), seconds=60, memory_mb=300)
        self.assertTrue(r.ok, r)
        w = [x for x in r.value["warnings"] if "zip bomb" in x]
        self.assertEqual(w, [f"visit-records/records.zip: visit{i}.xml unpacks to far more than its size: it looks like a zip "
                             "bomb, so it was left out." for i in range(3)])
        self.assertEqual(len([e for e in r.value["data"]["events"] if e["k"] == "visit"]), 2)   # the export's own still read

    def test_a_padded_zip_inside_is_bounded_by_what_it_holds(self):
        """(#1186) a member's deflate padded with empty blocks to 1/190 of its XML passes the zip-bomb rule, and the
        padding packs away again in the zip that is sent: a 1 KB upload's visit record of 3,000,000 tags with an
        attribute each ran the server out of 1.1 GB. A visit record over MAX_VISIT_BYTES is left out, and one whose
        tree would be larger than ccda.MAX_TREE is refused as it's built."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded, struct, zlib

        def padded(data, ratio=190):   # raw deflate of data, its first bytes each followed by an empty stored block
            c, out, size, i = zlib.compressobj(9, zlib.DEFLATED, -15), [], 0, 0
            while size < len(data) // ratio:
                out.append(c.compress(data[i:i + 1]) + c.flush(zlib.Z_SYNC_FLUSH))
                size, i = size + len(out[-1]), i + 1
            return b"".join(out) + c.compress(data[i:]) + c.flush()

        local, central = b"", b""
        for name, data in [("big.xml", b"<ClinicalDocument xmlns=\"urn:hl7-org:v3\">" + b'<a b="xy"/>' * 1_600_000 + b"</ClinicalDocument>"),
                           ("many.xml", b"<ClinicalDocument xmlns=\"urn:hl7-org:v3\">" + b'<a b="x"/>' * 1_500_000 + b"</ClinicalDocument>"),
                           # bare tags with text between: their text counted too (its organisation read from a few
                           # thousand elements), where they took 739 MB
                           ("bare.xml", b"<ClinicalDocument xmlns=\"urn:hl7-org:v3\">" + b"<a/>xy" * 2_780_000 + b"</ClinicalDocument>")]:
            stream, fn, crc = padded(data), name.encode(), zlib.crc32(data)
            central += struct.pack("<4sHHHHHHIIIHHHHHII", b"PK\x01\x02", 20, 20, 0, 8, 0, 0x21, crc, len(stream), len(data),
                                   len(fn), 0, 0, 0, 0, 0, len(local)) + fn
            local += struct.pack("<4sHHHHHIIIHH", b"PK\x03\x04", 20, 0, 8, 0, 0x21, crc, len(stream), len(data), len(fn), 0) + fn + stream
        inner = local + central + struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, 3, 3, len(central), len(local), 0)
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        with open(os.path.join(d, "visit-records", "records.zip"), "wb") as f:
            f.write(inner)
        with zipfile.ZipFile(os.path.join(d, "visit-records", "records.zip")) as z:
            self.assertIsNone(z.testzip())
            for info in z.infolist():   # within the zip-bomb rule, each
                self.assertLess(info.file_size, common.ZIP_RATIO * info.compress_size)
        sent = io.BytesIO()
        with zipfile.ZipFile(sent, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            z.writestr("visit-records/records.zip", inner)
        self.assertLess(len(sent.getvalue()), 4096)   # what was sent
        r = bounded.run(epic.parse, reg.files_in(d), seconds=60, memory_mb=400)
        self.assertTrue(r.ok, r)
        w = [x for x in r.value["warnings"] if "records.zip" in x]
        self.assertEqual(w, ["visit-records/records.zip!bare.xml would take more of the server's memory to read than a health "
                             "summary does (over 320 MB), so it was not read.",
                             "visit-records/records.zip!big.xml is larger than 16 MB, far larger than a visit record, and was "
                             "left out.",
                             "visit-records/records.zip!many.xml would take more of the server's memory to read than a health "
                             "summary does (over 320 MB), so it was not read."])
        self.assertEqual(len([e for e in r.value["data"]["events"] if e["k"] == "visit"]), 2)   # the export's own still read

    def test_visit_records_are_read_one_at_a_time(self):
        """(#1186) each visit record's tree is let go once it's been read: four of 4 MB, each within the zip-bomb rule,
        took about 400 MB kept together."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded, random
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        rnd = random.Random(1186)
        with zipfile.ZipFile(os.path.join(d, "visit-records", "big.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            for i in range(4):
                body = "".join(f'<a b="{rnd.getrandbits(32):08x}"/>' for _ in range(250_000))
                z.writestr(f"visit{i}.xml", '<ClinicalDocument xmlns="urn:hl7-org:v3"><custodian><assignedCustodian>'
                                            '<representedCustodianOrganization><name>Big Clinic</name>'
                                            f'</representedCustodianOrganization></assignedCustodian></custodian>{body}'
                                            '</ClinicalDocument>')
        r = bounded.run(epic.parse, reg.files_in(d), seconds=120, memory_mb=300)
        self.assertTrue(r.ok, r)
        self.assertFalse([x for x in r.value["warnings"] if "big.zip" in x], r.value["warnings"])

    def test_a_json_file_nested_too_deeply_is_left_out_in_words(self):
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        with open(os.path.join(d, "letters", "willowbrook_letters.json"), "w") as f:
            f.write('{"letters":%s}' % ("[" * 200 + "]" * 200))
        out = epic.parse(reg.files_in(d))
        self.assertIn("letters/willowbrook_letters.json is nested more than 100 levels deep, so it wasn't read.", out["warnings"])
        self.assertTrue(any(e["k"] == "lab" for e in out["data"]["events"]))

    def test_a_damaged_json_file_is_left_out(self):
        d = copy_tree(FIXTURE, os.path.join(self.tmp(), "export"))
        with open(os.path.join(d, "letters", "willowbrook_letters.json"), "w") as f:
            f.write("{ cut short")
        out = epic.parse(reg.files_in(d))
        self.assertTrue(any(w.startswith("letters/willowbrook_letters.json couldn't be read") for w in out["warnings"]))
        self.assertFalse(any(e["k"] == "letter" for e in out["data"]["events"]))
        self.assertTrue(any(e["k"] == "lab" for e in out["data"]["events"]))

    def test_nothing_readable(self):
        with self.assertRaisesRegex(ValueError, "doesn't look like an Epic MyChart export"):
            epic.parse({"notes.txt": os.path.join(FIXTURE, "documents", "README.txt")})
        d = self.tmp()
        os.makedirs(os.path.join(d, "test-results"))
        with open(os.path.join(d, "test-results", "x_test_results_raw.json"), "w") as f:
            f.write("[1, 2")
        with self.assertRaisesRegex(ValueError, "Nothing in the Epic MyChart export could be read"):
            epic.parse(reg.files_in(d))

    def test_upload_through_the_registry(self):
        out = reg.run(reg.files_in(FIXTURE))
        self.assertEqual((out["importer"], out["label"]), ("epic-mychart", "Epic MyChart export"))


class NonAsciiDigits(unittest.TestCase):
    def test_dates_in_other_digits_are_refused_like_impossible_ones(self):   # #1866
        self.assertIsNone(common.iso("\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662"))
        self.assertIsNone(common.iso("\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662" + "T10:00:00Z"))
        self.assertIsNone(common.ymd("\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662"))
        self.assertFalse(common.says_a_date("\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662"))
        self.assertIsNone(epic.DOC_NAME.match("\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662" + "_Visit_Summary_1.pdf"))
        self.assertEqual(common.iso("2026-03-02"), "2026-03-02T12:00:00")


class DateAnywhereInOtherDigits(unittest.TestCase):
    def test_an_offset_in_other_digits_after_fractional_seconds_is_refused(self):   # #1866
        self.assertIsNone(common.real("2026-03-02T10:00:00.123+0\u0665:00"))
        self.assertEqual(common.real("2026-03-02T10:00:00.123+05:00"), "2026-03-02T10:00:00.123+05:00")


if __name__ == "__main__":
    unittest.main()
