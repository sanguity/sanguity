#!/usr/bin/env python3
"""Lab names matched during import (#23): a lab spelled in a way lab-aliases.json doesn't know is suggested an
existing series, by LOINC code first and then by a similar name with a compatible unit (filled in only for the same
code or the same name written another way, #546; a similar name is only offered); confirming saves its points
under that series (the results' own rows keep the name as reported); the choice is remembered for that profile (#927:
only a series the review offered), so its next import of that spelling is matched by itself; "keep as a new series" is
remembered too, as a choice to keep it separate; only admins change or remove what's remembered, and it's logged; the
names are encrypted at rest; and results typed in use the remembered matches.

It runs with a copy of lab-aliases.json without Hemoglobin's LOINC code (718-7): Hemoglobin stands for a lab the list
gives no code, found by its name whatever the code a result has, so an import's "HGB-X" with 718-7 is asked about
rather than named Hemoglobin by its code. A lab the list gives a code, reported under one it doesn't list (#1954: a
urine creatinine, 2161-8, named "Creatinine"; the list's Creatinine is 2160-0), is named apart by that code and asked
about too (test_a_test_filed_with_the_lists_lab_of_its_name_is_never_a_sure_match).

The unit question (needs-a-look 5, #1648): a test's results in a unit with no exact conversion to the profile's chart
of that test, and a test in two units within one import, are asked in the import's review before anything is saved; each
answer is kept with the import and forgotten by its Undo unless a later import used it.

Fictional data only.

  python3 tests/test_lab_mapping.py
"""
import io, json, os, re, shutil, sys, tempfile, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-labmap-test-")
with open(os.path.join(ROOT, "lab-aliases.json"), encoding="utf-8") as f:
    ALIASES = json.load(f)
ALIASES["labs"]["Hemoglobin"].pop("loinc", None)
with open(os.path.join(TMP, "lab-aliases.json"), "w", encoding="utf-8") as f:
    json.dump(ALIASES, f)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_LAB_ALIASES=os.path.join(TMP, "lab-aliases.json"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

import logging   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, crypto, db as dbm, jobs, labmap, main, profiles as prof, twofactor, units, uploads   # noqa: E402
from tests.whole_records import whole   # noqa: E402  records with every record's details (#217)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "ash": "copper meadow lantern drift", "ada": "granite willow ember compass",
      "vera": "saffron harbour thistle owl", "olga": "quartz meadow willow fern"}
HEAD = "Date,Test,Result,Units,Reference Range,Flag,Panel,LOINC\n"


def csv(*rows):
    return {"labs.csv": HEAD + "".join(",".join(r) + "\n" for r in rows)}


def client():
    return TestClient(main.app, base_url="http://testserver")


class LabMapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uids = {n: accounts.create(db, n, password=pw, is_admin=n == "ada")[0] for n, pw in PW.items()}
        db.close()
        cls.robin, cls.ash, cls.ada, cls.vera, cls.olga = (cls.login(n) for n in ("robin", "ash", "ada", "vera", "olga"))
        db = dbm.connect()   # the admin's own second factor (admin actions need one once there are other accounts)
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), cls.uids["ada"]))
        db.close()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def profile(self, name):
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, f"{name} (fictional)", owner_id=self.uids["robin"])
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uids["ash"], pid))
            return pid
        finally:
            db.close()

    def previewed(self, pid, files, c=None):
        db = dbm.connect()
        try:
            up = uploads.create(db, pid, None)
            for rel, data in files.items():
                uploads.add_file(db, pid, up, rel, io.BytesIO(data.encode()))
            uploads.finish(db, pid, up)
        finally:
            db.close()
        r = (c or self.robin).post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        j = self.until(pid, r.json()["id"], ("preview", "failed"))
        self.assertEqual(j["state"], "preview", j)
        return j

    def until(self, pid, jid, states, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] in states:
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} never reached {states}: {j}")

    def save(self, pid, j, labs=None, c=None, units=None):
        r = (c or self.robin).post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm",
                                  json={"keep": [], "labs": labs or {}, "units": units or {}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        done = self.until(pid, j["id"], ("done", "failed"))
        self.assertEqual(done["state"], "done", done)
        return done

    def data(self, pid):
        return whole(self.robin, pid)

    def points(self, pid, name):
        # (its test's: results in a unit its chart's can't be converted from are named for it, needs-a-look 4, #1648)  # owner OK 2026-12-18 (Q5's pattern)
        return sorted((p[0][:10], p[1]) for s in self.data(pid)["labs"] if units.test_of(s) == name for p in s["pts"])

    def own(self, pid, c=None):
        r = (c or self.robin).get(f"/api/profiles/{pid}/labmaps")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["matches"]

    def entry(self, j, name):
        return next(e for e in j["labs"] if e["name"] == name)

    def with_hemoglobin(self, name):
        pid = self.profile(name)
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Hemoglobin", "13.1", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"])))
        return pid

    # ---------------------------------------------------------------- suggestions

    def test_suggested_by_loinc_code(self):
        pid = self.with_hemoglobin("Loinc")
        j = self.previewed(pid, csv(["2026-02-05", "HGB-X", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        e = self.entry(j, "HGB-X")
        self.assertEqual(e["ref"][:2], "s:")
        self.assertEqual(e["suggestions"][0], {"name": "Hemoglobin", "unit": "g/dL", "reason": "same LOINC code", "sure": True})
        self.assertIsNone(e["before"])
        self.assertIn({"name": "Hemoglobin", "unit": "g/dL"}, j["lab_targets"])
        # a name the profile has already, and a name lab-aliases.json knows, aren't asked about
        j2 = self.previewed(pid, csv(["2026-02-06", "Hemoglobin", "12.2", "g/dL", "", "", "CBC", ""],
                                     ["2026-02-06", "Ferritin", "80", "ng/mL", "", "", "", ""]))
        self.assertEqual(j2["labs"], [])
        self.assertEqual(j2["lab_targets"], [])

    def test_a_newcomers_names(self):   # #1103
        """A visit's vital signs (the "Vitals" panel: blood pressure, heart rate, height, temperature) aren't lab names to
        match; the newer spellings of lipids, HbA1c, TSH and eGFR are known; and a first import into a profile with no
        lab series yet says so ("labs_first"), for the page to show the names closed, which one with series doesn't."""
        pid = self.profile("Newcomer 1103")
        j = self.previewed(pid, csv(["2026-02-05", "Zorblatt Index 1103", "4", "ng/dL", "1-5", "", "", ""],
                                    ["2026-02-05", "Systolic Pressure Zz 1103", "120", "mm[Hg]", "", "", "Vitals", ""],
                                    ["2026-02-05", "HbA1c", "5.4", "%", "4.0-5.6", "", "", ""],
                                    ["2026-02-05", "LDL-C", "96", "mg/dL", "<100", "", "", ""],
                                    ["2026-02-05", "Thyroid Stimulating Hormone", "1.9", "uIU/mL", "0.4-4.5", "", "", ""],
                                    ["2026-02-05", "eGFR CKD-EPI", "96", "mL/min/1.73m2", ">60", "", "", ""]))
        self.assertEqual([e["name"] for e in j["labs"]], ["Zorblatt Index 1103"])
        self.assertIs(j["labs_first"], True)
        self.save(pid, j)
        names = {s["name"] for s in self.robin.get(f"/api/profiles/{pid}/data").json()["labs"]}
        self.assertTrue({"Hemoglobin A1c", "LDL Cholesterol", "TSH", "CKD-EPI eGFR"} <= names, names)
        j = self.previewed(pid, csv(["2026-03-05", "Zorblatt Other 1103", "4", "ng/dL", "1-5", "", "", ""]))
        self.assertIs(j["labs_first"], False)

    def test_suggested_by_similar_name_only_with_a_compatible_unit(self):
        pid = self.profile("Similar")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Vitamin D 25-Hydroxy", "31", "ng/mL", "30-100", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-05", "VIT D 25-OH", "28", "ng/ml", "30-100", "L", "", ""]))
        e = self.entry(j, "VIT D 25-OH")
        self.assertEqual(e["suggestions"][0], {"name": "Vitamin D 25-Hydroxy", "unit": "ng/mL", "reason": "same name written another way, same unit", "sure": True})
        j = self.previewed(pid, csv(["2026-02-05", "VIT D 25-OH", "70", "nmol/L", "75-250", "L", "", ""]))
        e = self.entry(j, "VIT D 25-OH")
        self.assertNotIn("Vitamin D 25-Hydroxy", [s["name"] for s in e["suggestions"]])

    def test_a_similar_name_is_offered_never_filled_in(self):   # #546
        """A similar name with the same unit is only a "Maybe", never sure: names a number or a letter tells apart
        (B6 and B1, Factor 3 and Factor 1, IgG and IgA) aren't put in the box, and with nothing chosen the results keep
        their own name and nothing is remembered. The same name, an alias and a LOINC code still fill it."""
        pid = self.profile("Look-alikes")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Vitamin B1", "120", "nmol/L", "70-180", "", "", ""],
                                               ["2026-01-05", "Factor 1", "250", "mg/dL", "200-400", "", "", ""],
                                               ["2026-01-05", "IgA", "180", "mg/dL", "70-400", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-05", "Vitamin B6", "40", "nmol/L", "20-125", "", "", ""],
                                    ["2026-02-05", "Zorblatt Factor 3", "90", "mg/dL", "50-150", "", "", ""],
                                    ["2026-02-05", "IgG", "900", "mg/dL", "700-1600", "", "", ""],
                                    ["2026-02-05", "Vitamin B 1", "130", "nmol/L", "70-180", "", "", ""]))
        b6, f3, igg, b1 = (self.entry(j, n) for n in ("Vitamin B6", "Zorblatt Factor 3", "IgG", "Vitamin B 1"))
        self.assertEqual(b6["suggestions"][0], {"name": "Vitamin B1", "unit": "nmol/L", "reason": "similar name, same unit", "sure": False})
        for e in (b6, f3, igg):
            self.assertFalse([s for s in e["suggestions"] if s["sure"]], e)
        self.assertNotIn("Factor 1", [s["name"] for s in f3["suggestions"] if s["sure"]])
        self.assertEqual(b1["suggestions"][0]["name"], "Vitamin B1")   # ("b" alone left out as a filler word: offered only)
        self.assertFalse(b1["suggestions"][0]["sure"])
        have = {"Vitamin B1": {"unit": "nmol/L", "loinc": set()}, "Factor 1": {"unit": "mg/dL", "loinc": set()},
                "Vitamin": {"unit": "nmol/L", "loinc": set()}}
        for name, unit in (("Vitamin B6", "nmol/L"), ("Factor 3", "mg/dL"), ("Vitamin B", "nmol/L")):
            self.assertFalse([s for s in labmap.suggest({"name": name, "unit": unit}, have) if s["sure"]], name)
        # the same name written another way, and the same LOINC code, still fill the box
        self.assertTrue(labmap.suggest({"name": "VIT. B1", "unit": "nmol/l"}, have)[0]["sure"])   # (not "... SERUM": #569)
        self.assertTrue(labmap.suggest({"name": "Thiamine X", "unit": "nmol/L", "loinc": "10-1"},
                                       {"Vitamin B1": {"unit": "nmol/L", "loinc": {"10-1"}}})[0]["sure"])
        # saved with nothing chosen: each keeps its own series, and nothing is remembered for later imports
        done = self.save(pid, j)
        self.assertEqual(done["lab_names"], {"matched": 0, "remembered": 0})
        self.assertEqual(self.points(pid, "Vitamin B6"), [("2026-02-05", 40.0)])
        self.assertEqual(self.points(pid, "Vitamin B1"), [("2026-01-05", 120.0)])
        self.assertEqual(self.points(pid, "Zorblatt Factor 3"), [("2026-02-05", 90.0)])
        # the exact name, and a name lab-aliases.json knows, aren't asked about: they go to their series
        j = self.previewed(pid, csv(["2026-03-05", "Vitamin B1", "125", "nmol/L", "70-180", "", "", ""],
                                    ["2026-03-05", "HGB", "13.0", "g/dL", "13.5 - 17.5", "L", "", ""]))
        self.assertEqual(j["labs"], [])
        self.save(pid, j)
        self.assertEqual(self.points(pid, "Vitamin B1"), [("2026-01-05", 120.0), ("2026-03-05", 125.0)])
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-03-05", 13.0)])

    def test_never_offered_across_a_qualifier_or_another_loinc_code(self):   # #1102
        """HDL Cholesterol was offered as "Maybe: LDL Cholesterol, similar name, same unit", opposite tests. Names a
        qualifier tells apart (HDL and LDL, free and total, direct and calculated, ionized) are never offered for each
        other, nor a test whose LOINC code isn't the series' own; "Total" alone doesn't make another test."""
        pid = self.profile("Qualifiers")
        self.save(pid, self.previewed(pid, csv(["2025-01-05", "LDL Cholesterol", "131", "mg/dL", "<100", "", "", "13457-7"])))
        # (a spelling lab-aliases.json doesn't know: "HDL Cholesterol" itself is a test it knows since #1103)
        j = self.previewed(pid, csv(["2025-03-14", "Cholesterol in HDL", "72", "mg/dL", ">40", "", "", ""]))
        self.assertNotIn("LDL Cholesterol", [s["name"] for s in self.entry(j, "Cholesterol in HDL")["suggestions"]])
        have = {"LDL Cholesterol": {"unit": "mg/dL", "loinc": {"13457-7"}}, "Testosterone, Free": {"unit": "ng/dL", "loinc": set()},
                "Bilirubin, Direct": {"unit": "mg/dL", "loinc": set()}, "Calcium, Ionized": {"unit": "mg/dL", "loinc": set()},
                "Zorblatt": {"unit": "mg/dL", "loinc": {"99-1"}}, "Quorbin": {"unit": "mg/dL", "loinc": set()}}
        names = lambda name, unit, loinc=None: [s["name"] for s in labmap.suggest({"name": name, "unit": unit, "loinc": loinc}, have)]  # noqa: E731
        for name, unit, other in (("HDL Cholesterol", "mg/dL", "LDL Cholesterol"), ("Non-LDL Cholesterol", "mg/dL", "LDL Cholesterol"),
                                  ("LDL Cholesterol Direct", "mg/dL", "LDL Cholesterol"), ("Testosterone, Total", "ng/dL", "Testosterone, Free"),
                                  ("Testosterone", "ng/dL", "Testosterone, Free"), ("Bilirubin, Total", "mg/dL", "Bilirubin, Direct"),
                                  ("Bilirubin, Indirect", "mg/dL", "Bilirubin, Direct"), ("Calcium", "mg/dL", "Calcium, Ionized"),
                                  ("Zorblat", "mg/dL", "Zorblatt")):
            self.assertNotIn(other, names(name, unit, "98-2" if other == "Zorblatt" else None), name)
        self.assertIn("LDL Cholesterol", names("LDL Cholestrol", "mg/dL"), "a similar name still offered")
        self.assertIn("Zorblatt", names("Zorblat", "mg/dL"), "with no LOINC code of its own")
        self.assertFalse(labmap.told_apart("Bilirubin, Total", "BILI"), "Total alone")
        self.assertTrue(labmap.told_apart("Bilirubin, Total", "Bilirubin, Direct") and labmap.told_apart("T4", "Free T4"))
        self.assertNotIn("LDL Cholesterol", names("LDL Cholesterol", "mg/dL", "18262-6"), "another LOINC code: direct LDL")

    def test_a_specimen_is_part_of_the_name(self):   # #569
        """A name with a specimen (blood, serum, urine...) isn't the same name written another way as one without it,
        or with another: "Ketones, Blood" is only a "Maybe" for a profile's "Ketones", which may be a urine series.
        "Blood" in "Red blood cells" names the cells."""
        pid = self.profile("Specimens")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Ketones", "5", "mg/dL", "0-5", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-05", "\"Ketones, Blood\"", "4", "mg/dL", "0-5", "", "", ""]))
        e = self.entry(j, "Ketones, Blood")
        self.assertEqual(e["suggestions"][0], {"name": "Ketones", "unit": "mg/dL", "reason": "similar name, same unit", "sure": False})
        done = self.save(pid, j)
        self.assertEqual(done["lab_names"], {"matched": 0, "remembered": 0})
        self.assertEqual(self.points(pid, "Ketones"), [("2026-01-05", 5.0)])
        self.assertEqual(self.points(pid, "Ketones, Blood"), [("2026-02-05", 4.0)])
        for a, b in (("Ketones, Blood", "Ketones"), ("Ketones, Urine", "Ketones, Blood"), ("Glucose, Serum", "Glucose, Plasma"),
                     ("Protein, Ur", "Protein"), ("Glucose CSF", "Glucose")):
            self.assertFalse(labmap.same_name(a, b), (a, b))
            self.assertFalse(labmap.same_name(b, a), (b, a))
        for a, b in (("Ketones, Blood", "KETONES BLD"), ("Lead, Whole Blood", "Lead, Blood"), ("Red blood cells", "RBC"),
                     ("Vitamin D 25-Hydroxy", "VIT D 25-OH")):
            self.assertTrue(labmap.same_name(a, b), (a, b))

    # ---------------------------------------------------------------- confirming, and the choice sticking

    def test_confirmed_match_saves_under_the_series_and_sticks(self):
        pid = self.with_hemoglobin("Sticks")
        j = self.previewed(pid, csv(["2026-02-05", "HGB-XX", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]), c=self.ash)
        ref = self.entry(j, "HGB-XX")["ref"]
        done = self.save(pid, j, {ref: "Hemoglobin"}, c=self.ash)   # an editor confirms
        self.assertEqual(done["lab_names"], {"matched": 1, "remembered": 1})
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1), ("2026-02-05", 12.0)])
        d = self.data(pid)
        self.assertNotIn("HGB-XX", [s["name"] for s in d["labs"]])
        item = next(e for e in d["events"] if e["k"] == "labitem" and e["t"].startswith("2026-02-05"))
        self.assertEqual(item["title"], "HGB-XX")                               # the result's own row: as reported
        self.assertEqual(d["details"][str(item["id"])]["rows"][0][0], "HGB-XX")
        db = dbm.connect()
        try:
            a = [x for x in activity.for_profile(db, pid, action="import") if x["detail"].get("job") == j["id"]]
            self.assertEqual(a[0]["detail"]["labs"], {"matched": 1, "remembered": 1})
        finally:
            db.close()

        # the next import of the same spelling: matched as before, without being asked
        j = self.previewed(pid, csv(["2026-03-05", "HGB-XX", "12.6", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        e = self.entry(j, "HGB-XX")
        self.assertEqual(e["before"], {"target": "Hemoglobin"})
        done = self.save(pid, j)   # nothing sent: the remembered match applies
        self.assertEqual(done["lab_names"], {"matched": 1, "remembered": 0})
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1), ("2026-02-05", 12.0), ("2026-03-05", 12.6)])
        # ...but not in another profile, which never had the name: asked there (#927: the match is this profile's)
        other = self.profile("Elsewhere")
        j = self.previewed(other, csv(["2026-03-05", "HGB-XX", "12.6", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        self.assertIsNone(self.entry(j, "HGB-XX")["before"])
        self.save(other, j)
        self.assertEqual((self.points(other, "HGB-XX"), self.points(other, "Hemoglobin")), ([("2026-03-05", 12.6)], []))
        # a duplicate is still a duplicate: the series keeps its key, so the same file again adds nothing
        j = self.previewed(pid, csv(["2026-03-05", "HGB-XX", "12.6", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        self.assertFalse(j["new"])
        self.assertEqual(j["duplicates"]["results"], 1)

    def test_a_reviews_choice_is_its_profiles_and_one_it_offered(self):   # #927
        """A choice made at one profile's review is remembered for that profile only: another profile, which its
        chooser has no role on, is asked about the same name, and results typed in there aren't matched by it; an
        admin's match for every profile still is. A series the review didn't offer, and no test Sanguity's list knows,
        is refused with nothing saved; one it offered is taken in its own spelling."""
        theirs = self.profile("Ash edits 927")   # robin's, ash an editor
        db = dbm.connect()
        try:
            mine = prof.create_profile(db, "Robin alone 927 (fictional)", owner_id=self.uids["robin"])   # ash has no role here
        finally:
            db.close()
        name = "Zorblatt Thyro Index 927"
        row = lambda day, v: csv([day, name, v, "ng/dL", "0.8-1.8", "", "", ""])
        j = self.previewed(theirs, row("2026-03-01", "1.9"), c=self.ash)
        ref = self.entry(j, name)["ref"]
        r = self.ash.post(f"/api/profiles/{theirs}/jobs/{j['id']}/confirm", json={"labs": {ref: "Prolactin"}}, headers=H)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("isn't a series this review offered", r.json()["detail"])
        self.assertEqual(self.robin.get(f"/api/profiles/{theirs}/jobs/{j['id']}").json()["state"], "preview")
        done = self.save(theirs, j, {ref: "hemoglobin"}, c=self.ash)   # a test Sanguity's list knows, in its spelling
        self.assertEqual(done["lab_names"], {"matched": 1, "remembered": 1})
        self.assertEqual(self.points(theirs, "Hemoglobin"), [("2026-03-01", 1.9)])
        m = next(x for x in self.own(theirs) if x["name"] == name)
        self.assertEqual(m["target"], "Hemoglobin")
        self.assertNotIn("for", m)   # (which profile isn't said)
        self.assertFalse([x for x in self.ada.get("/api/labmaps").json() if x["name"] == name])   # (#1097: not Install's)
        # the other profile: asked, nothing applied; typed in, the name stays
        j = self.previewed(mine, row("2026-03-02", "1.4"))
        self.assertIsNone(self.entry(j, name)["before"])
        self.save(mine, j)
        self.assertEqual((self.points(mine, name), self.points(mine, "Hemoglobin")), ([("2026-03-02", 1.4)], []))
        typed = {"date": "2026-03-03", "test": name, "value": "1.2", "unit": "ng/dL", "range": "0.8-1.8"}
        self.assertEqual(self.robin.post(f"/api/profiles/{mine}/manual", json={"rows": [typed], "save": False}, headers=H).json()["rows"][0]["name"], name)
        # its own profile: matched as before, typed in too
        j = self.previewed(theirs, row("2026-03-04", "1.3"))
        self.assertEqual(self.entry(j, name)["before"], {"target": "Hemoglobin"})
        self.robin.post(f"/api/profiles/{theirs}/jobs/{j['id']}/discard", headers=H)
        self.assertEqual(self.robin.post(f"/api/profiles/{theirs}/manual", json={"rows": [typed], "save": False}, headers=H).json()["rows"][0]["name"],
                         "Hemoglobin")
        # an admin's match, for every profile, applies to both
        mid = self.remembered_as("Zorblatt Other 927", "Hemoglobin", checked=1, changed=1, unit="ng/dL")
        for pid in (theirs, mine):
            j = self.previewed(pid, csv(["2026-03-05", "Zorblatt Other 927", "1.1", "ng/dL", "0.8-1.8", "", "", ""]))
            self.assertEqual(self.entry(j, "Zorblatt Other 927")["before"], {"target": "Hemoglobin"})
            self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H)
        self.assertFalse(next(x for x in self.ada.get("/api/labmaps").json() if x["id"] == mid)["one_profile"])
        self.ada.delete(f"/api/labmaps/{mid}", headers=H)
        self.robin.delete(f"/api/profiles/{theirs}/labmaps/{m['id']}", headers=H)

    def test_version_41_gives_a_reviews_match_its_profile(self):   # #927
        """The upgrade to schema version 41: a match a review made is its import's profile's, keyed with it at start-up
        (labmap.scope_old), so it's applied there only; an admin's stays for every profile; one whose import is gone
        is for every profile but to check, unless #546's rule would make it."""
        import sqlite3
        d = tempfile.mkdtemp(prefix="sanguity-schema41-")
        self.addCleanup(shutil.rmtree, d, True)
        old = sqlite3.connect(os.path.join(d, "schema-40.db"), isolation_level=None)
        old.row_factory = sqlite3.Row
        for v, sql in enumerate(dbm.SCHEMA[:40], start=1):
            old.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        old.execute("INSERT INTO profiles(id, name, created) VALUES(7, 'p', 1)")
        old.execute("INSERT INTO imports(id, profile_id, at, origin, format) VALUES(70, 7, 1, 'upload', 'csv')")
        for lookup, imp, changed in (("review", 70, None), ("admin", 70, 50), ("gone", None, None)):
            old.execute("INSERT INTO labmaps(lookup, importer, source, target, created_name, created, import_id, changed, checked)"
                        " VALUES(?, 'csv', 's', 't', 'ines', 1, ?, ?, 1)", (lookup, imp, changed))
        dbm.upgrade(old)
        self.assertEqual([tuple(r) for r in old.execute("SELECT lookup, profile_id, checked FROM labmaps ORDER BY lookup")],
                         [("admin", None, 1), ("gone", None, None), ("review", 7, 1)])
        self.assertEqual(old.execute("SELECT v FROM meta WHERE k='labmaps_scope'").fetchone()[0], "1")
        old.close()
        # at start-up: a review's match made before, now its profile's, keyed with it
        theirs, mine = self.profile("Scoped 927"), self.profile("Unscoped 927")
        done = self.save(theirs, self.previewed(theirs, csv(["2026-01-05", "Hemoglobin", "13.1", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"])))
        db = dbm.connect()
        try:
            from server import atrest
            atrest.load_pepper(db)
            mid = db.execute("INSERT INTO labmaps(lookup, importer, source, target, created_name, created, checked, import_id, profile_id)"
                             " VALUES(?, 'csv', ?, ?, 'robin', 1, 1, ?, ?)",
                             (labmap.lookup("csv", "HGB-927", "g/dL", ""), crypto.enc(json.dumps({"name": "HGB-927", "unit": "g/dL", "loinc": ""})),
                              crypto.enc("Hemoglobin"), done["import_id"], theirs)).lastrowid
            dbm.meta_set(db, "labmaps_scope", "1")
            self.assertEqual(labmap.scope_old(db), 1)   # (the matches since are keyed with their profile already)
            self.assertIsNone(dbm.meta_get(db, "labmaps_scope"))
            self.assertEqual(labmap.scope_old(db), 0)   # once
        finally:
            db.close()
        for pid, before in ((theirs, {"target": "Hemoglobin"}), (mine, None)):
            j = self.previewed(pid, csv(["2026-02-05", "HGB-927", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
            self.assertEqual(self.entry(j, "HGB-927")["before"], before, pid)
            self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H)
        self.robin.delete(f"/api/profiles/{theirs}/labmaps/{mid}", headers=H)

    def test_keep_as_new_is_remembered_as_kept_separate(self):
        pid = self.with_hemoglobin("Separate")
        j = self.previewed(pid, csv(["2026-02-05", "HGB-Y", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        e = self.entry(j, "HGB-Y")
        self.assertEqual(e["suggestions"][0]["name"], "Hemoglobin")
        done = self.save(pid, j, {e["ref"]: None})
        self.assertEqual(done["lab_names"], {"matched": 0, "remembered": 1})
        self.assertEqual(self.points(pid, "HGB-Y"), [("2026-02-05", 12.0)])
        db = dbm.connect()
        try:
            rows = db.execute("SELECT target FROM labmaps WHERE importer='csv'").fetchall()
            mine = [m for m in labmap.listing(db, pid) if m["name"] == "HGB-Y"]
        finally:
            db.close()
        self.assertEqual(len(mine), 1)
        self.assertIsNone(mine[0]["target"])
        self.assertTrue(any(r["target"] is None for r in rows))
        # next time: kept separate as before; changing it at the preview changes that import only
        j = self.previewed(pid, csv(["2026-03-05", "HGB-Y", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        e = self.entry(j, "HGB-Y")
        self.assertEqual(e["before"], {"target": None})
        self.save(pid, j, {e["ref"]: "Hemoglobin"})
        self.assertIn(("2026-03-05", 12.4), self.points(pid, "Hemoglobin"))
        db = dbm.connect()
        try:
            self.assertIsNone(next(m for m in labmap.listing(db, pid) if m["name"] == "HGB-Y")["target"])   # still kept separate
        finally:
            db.close()
        j = self.previewed(pid, csv(["2026-04-05", "HGB-Y", "12.8", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        self.save(pid, j)
        self.assertEqual(self.points(pid, "HGB-Y"), [("2026-02-05", 12.0), ("2026-04-05", 12.8)])

    def test_nothing_sent_nothing_remembered(self):
        pid = self.with_hemoglobin("Unsent")
        j = self.previewed(pid, csv(["2026-02-05", "HGB-Z", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        self.save(pid, j)   # an API client that doesn't know about lab names: names stay as reported
        self.assertEqual(self.points(pid, "HGB-Z"), [("2026-02-05", 12.0)])
        db = dbm.connect()
        try:
            self.assertFalse([m for m in labmap.listing(db, pid) if m["name"] == "HGB-Z"])
        finally:
            db.close()

    def test_undo_forgets_the_matches_its_import_made(self):
        """#500: undoing the import whose review made a match forgets it, so the next import asks again; the history
        entry counts it for the question asked first. A match another import has been saved with since stays."""
        pid = self.with_hemoglobin("Undone")
        hist = lambda: self.robin.get(f"/api/profiles/{pid}/imports").json()["imports"][0]
        j = self.previewed(pid, csv(["2026-02-05", "HGB-U", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        done = self.save(pid, j, {self.entry(j, "HGB-U")["ref"]: "Hemoglobin"})
        self.assertEqual(hist()["lab_matches"], 1)
        r = self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        j = self.previewed(pid, csv(["2026-02-05", "HGB-U", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        self.assertIsNone(self.entry(j, "HGB-U")["before"])   # asked again
        # matched again, then used by another of its imports before the first is undone: it stays
        done = self.save(pid, j, {self.entry(j, "HGB-U")["ref"]: "Hemoglobin"})
        k = self.previewed(pid, csv(["2026-03-05", "HGB-U", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        self.save(pid, k)
        self.assertEqual(next(i for i in self.robin.get(f"/api/profiles/{pid}/imports").json()["imports"]
                              if i["id"] == done["import_id"])["lab_matches"], 0)
        self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
        j = self.previewed(pid, csv(["2026-04-05", "HGB-U", "12.8", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        self.assertEqual(self.entry(j, "HGB-U")["before"], {"target": "Hemoglobin"})
        self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H)

    def test_deleting_a_profile_forgets_the_matches_its_imports_made(self):   # #591, #927
        """A profile deleted takes the lab-name matches its own reviews made with it (the name as reported, who
        confirmed it), so they're no longer listed: each is that profile's own (#927), applied nowhere else, one an
        admin has kept too. Another profile's own, and an admin's for every profile, stay."""
        gone = self.with_hemoglobin("Deleted")
        other = self.with_hemoglobin("Staying")
        j = self.previewed(gone, csv(["2026-02-05", "HGB-D1", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"],
                                     ["2026-02-05", "HGB-D2", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-8"],
                                     ["2026-02-05", "HGB-D3", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-9"]))
        self.save(gone, j, {self.entry(j, n)["ref"]: "Hemoglobin" for n in ("HGB-D1", "HGB-D2", "HGB-D3")})
        # HGB-D2: the other profile has it too, and is asked; HGB-D3: kept by an admin; HGB-D5: the other profile's own;
        # HGB-D6: an admin's, for every profile
        k = self.previewed(other, csv(["2026-03-05", "HGB-D2", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", "718-8"],
                                      ["2026-03-05", "HGB-D5", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", "718-5"]))
        self.assertIsNone(self.entry(k, "HGB-D2")["before"])
        self.save(other, k, {self.entry(k, "HGB-D5")["ref"]: "Hemoglobin"})
        everyone = self.remembered_as("HGB-D6", "Hemoglobin", checked=1, changed=1, unit="g/dL")
        def mine():
            db = dbm.connect()
            try:
                return {m["name"]: m for m in labmap.listing(db) + labmap.listing(db, gone) + labmap.listing(db, other) if m["name"].startswith("HGB-D")}
            finally:
                db.close()
        self.assertEqual(sorted(mine()), ["HGB-D1", "HGB-D2", "HGB-D3", "HGB-D5", "HGB-D6"])
        self.assertEqual(self.robin.patch(f"/api/profiles/{gone}/labmaps/{mine()['HGB-D3']['id']}", json={"target": "Hemoglobin", "keep": True},
                                          headers=H).status_code, 200)
        r = self.robin.request("DELETE", f"/api/profiles/{gone}", json={"confirm_name": "Deleted (fictional)"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["lab_matches"], 3)
        self.assertEqual(sorted(mine()), ["HGB-D5", "HGB-D6"])
        db = dbm.connect()
        try:   # and the activity log says how many went
            d = json.loads(crypto.dec(db.execute("SELECT detail FROM activity WHERE action='profile.delete' ORDER BY id DESC").fetchone()[0]))
        finally:
            db.close()
        self.assertEqual(d["lab_matches"], 3)
        # the admin's still applies to the other profile
        k = self.previewed(other, csv(["2026-04-05", "HGB-D6", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.assertEqual(self.entry(k, "HGB-D6")["before"], {"target": "Hemoglobin"})
        self.robin.post(f"/api/profiles/{other}/jobs/{k['id']}/discard", headers=H)
        self.ada.delete(f"/api/labmaps/{everyone}", headers=H)

    def test_a_match_remembered_before_546_is_checked_first(self):   # #569
        """A match remembered before #546 (checked NULL) that #546's rule wouldn't make, Vitamin B6 filled in as
        Vitamin B1, is to check: not applied to an import (its review offers it as a "Maybe") nor to results typed
        in, and listed first for admins; one the rule would make still applies. Once an admin keeps it, it applies."""
        pid = self.profile("To check")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Vitamin B1", "120", "nmol/L", "70-180", "", "", ""])))
        db = dbm.connect()
        try:
            from server import atrest
            atrest.load_pepper(db)
            old = {}
            for importer, name, target in (("csv", "Vitamin B6", "Vitamin B1"), ("csv", "VIT. B1", "Vitamin B1"),
                                           ("manual", "Vitamin B6", "Vitamin B1"), ("csv", "Ketones, Blood", "Ketones")):
                old[(importer, name)] = db.execute(
                    "INSERT INTO labmaps(lookup, importer, source, target, created_name, created) VALUES(?, ?, ?, ?, 'robin', 1)",
                    (labmap.lookup(importer, name, "nmol/L", ""), importer,
                     crypto.enc(json.dumps({"name": name, "unit": "nmol/L", "loinc": ""})), crypto.enc(target))).lastrowid
        finally:
            db.close()
        j = self.previewed(pid, csv(["2026-02-05", "Vitamin B6", "40", "nmol/L", "20-125", "", "", ""],
                                    ["2026-02-05", "VIT. B1", "130", "nmol/L", "70-180", "", "", ""]))
        b6, b1 = self.entry(j, "Vitamin B6"), self.entry(j, "VIT. B1")
        self.assertIsNone(b6["before"])
        self.assertEqual(b6["check"], {"target": "Vitamin B1"})
        self.assertEqual(b1["before"], {"target": "Vitamin B1"})   # the same name written another way: applied
        self.assertNotIn("check", b1)
        done = self.save(pid, j)
        self.assertEqual(done["lab_names"], {"matched": 1, "remembered": 0})
        self.assertEqual(self.points(pid, "Vitamin B6"), [("2026-02-05", 40.0)])
        self.assertEqual(self.points(pid, "Vitamin B1"), [("2026-01-05", 120.0), ("2026-02-05", 130.0)])
        row = {"date": "2026-02-06", "test": "Vitamin B6", "value": "41", "unit": "nmol/L", "range": "20-125"}
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/manual", json={"rows": [row], "save": False}, headers=H).json()["rows"][0]["name"],
                         "Vitamin B6")
        # the list: those to check first, flagged; the others not
        listed = self.ada.get("/api/labmaps").json()
        flagged = [m["id"] for m in listed if m["check"]]
        self.assertEqual(listed[:len(flagged)], [m for m in listed if m["check"]])
        self.assertEqual(set(flagged), {old[("csv", "Vitamin B6")], old[("manual", "Vitamin B6")], old[("csv", "Ketones, Blood")]})
        self.assertFalse(next(m for m in listed if m["id"] == old[("csv", "VIT. B1")])["check"])
        # an admin keeps it: no longer to check, and applied from then on
        r = self.ada.patch(f"/api/labmaps/{old[('csv', 'Vitamin B6')]}", json={"target": "Vitamin B1"}, headers=H)
        self.assertEqual((r.status_code, r.json()["check"], r.json()["target"]), (200, False, "Vitamin B1"), r.text)
        j = self.previewed(pid, csv(["2026-03-05", "Vitamin B6", "42", "nmol/L", "20-125", "", "", ""]))
        e = self.entry(j, "Vitamin B6")
        self.assertEqual(e["before"], {"target": "Vitamin B1"})
        self.assertNotIn("check", e)
        self.save(pid, j)
        self.assertIn(("2026-03-05", 42.0), self.points(pid, "Vitamin B1"))
        for k in old.values():
            self.ada.delete(f"/api/labmaps/{k}", headers=H)

    def remembered_as(self, name, target, checked=None, changed=None, unit="nmol/L", pid=None):
        """A remembered choice made up here: checked None and not one #546's rule makes, it's to check (#569). pid:
        that profile's own (#927), else for every profile."""
        db = dbm.connect()
        try:
            from server import atrest
            atrest.load_pepper(db)
            return db.execute("INSERT INTO labmaps(lookup, importer, source, target, created_name, created, checked, changed, changed_name,"
                              " profile_id) VALUES(?, 'csv', ?, ?, 'robin', 1, ?, ?, ?, ?)",
                              (labmap.lookup("csv", name, unit, "", pid), crypto.enc(json.dumps({"name": name, "unit": unit, "loinc": ""})),
                               crypto.enc(target), checked, changed, changed and "ada", pid)).lastrowid
        finally:
            db.close()

    def labmap_row(self, mid):
        db = dbm.connect()
        try:
            r = db.execute("SELECT * FROM labmaps WHERE id=?", (mid,)).fetchone()
            return r and {**dict(r), "target": crypto.dec(r["target"]) if r["target"] else None}
        finally:
            db.close()

    def test_a_preview_planned_before_a_match_was_to_check_doesnt_apply_it(self):   # #575
        """A review waiting while a match it applied becomes one to check (as at the upgrade to schema version 38):
        saved, the match isn't applied; read again, it's a "Maybe"."""
        pid = self.profile("Flagged meanwhile")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Vitamin B1", "120", "nmol/L", "70-180", "", "", ""])))
        mid = self.remembered_as("Vitamin B6 575", "Vitamin B1", checked=1)
        b6 = lambda day, v: csv([day, "Vitamin B6 575", v, "nmol/L", "20-125", "", "", ""])
        a, b = self.previewed(pid, b6("2026-02-05", "40")), self.previewed(pid, b6("2026-02-06", "41"))
        for j in (a, b):
            self.assertEqual(self.entry(j, "Vitamin B6 575")["before"], {"target": "Vitamin B1"})
        db = dbm.connect()
        try:
            db.execute("UPDATE labmaps SET checked=NULL WHERE id=?", (mid,))   # to check now
        finally:
            db.close()
        done = self.save(pid, a)   # confirmed as it was shown: the box filled, nothing changed, nothing sent
        self.assertEqual(done["lab_names"], {"matched": 0, "remembered": 0})
        self.assertEqual(self.points(pid, "Vitamin B6 575"), [("2026-02-05", 40.0)])
        self.assertEqual(self.points(pid, "Vitamin B1"), [("2026-01-05", 120.0)])
        e = self.entry(self.robin.get(f"/api/profiles/{pid}/jobs/{b['id']}").json(), "Vitamin B6 575")   # the other, read again
        self.assertEqual((e["before"], e["check"]), (None, {"target": "Vitamin B1"}))
        self.save(pid, b)
        self.assertEqual(self.points(pid, "Vitamin B6 575"), [("2026-02-05", 40.0), ("2026-02-06", 41.0)])
        self.ada.delete(f"/api/labmaps/{mid}", headers=H)

    def test_a_stored_plan_doesnt_apply_a_match_forgotten_or_changed_since(self):   # #583
        """A review waiting while an admin forgets one match it applied and changes another (both checked): saved as
        it was shown, each result keeps its own name and the changed match isn't marked used; another waiting review,
        read again, is planned again: the forgotten name asked, the changed one matched to the admin's new series."""
        pid = self.profile("Changed meanwhile")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Magnesium", "2.0", "mg/dL", "1.7-2.2", "", "", ""],
                                               ["2026-01-05", "Potassium", "4.1", "mg/dL", "3.5-5.1", "", "", ""],
                                               ["2026-01-05", "Calcium", "9.4", "mg/dL", "8.6-10.3", "", "", ""])))
        mg = self.remembered_as("Magnesium RBC 583", "Magnesium", checked=1, unit="mg/dL")
        k = self.remembered_as("Potassium RBC 583", "Potassium, Blood", checked=1, unit="mg/dL")
        rbc = lambda day: csv([day, "Magnesium RBC 583", "5.0", "mg/dL", "4.2-6.8", "", "", ""],
                              [day, "Potassium RBC 583", "90", "mg/dL", "80-100", "", "", ""])
        a, b = self.previewed(pid, rbc("2026-02-05")), self.previewed(pid, rbc("2026-02-06"))
        for j in (a, b):
            self.assertEqual([self.entry(j, n)["before"] for n in ("Magnesium RBC 583", "Potassium RBC 583")],
                             [{"target": "Magnesium"}, {"target": "Potassium, Blood"}])
        self.assertEqual(self.ada.delete(f"/api/labmaps/{mg}", headers=H).status_code, 200)   # Forget
        self.assertEqual(self.ada.patch(f"/api/labmaps/{k}", json={"target": "Calcium"}, headers=H).status_code, 200)   # Change
        done = self.save(pid, a)   # confirmed as it was shown, nothing sent
        self.assertEqual(done["lab_names"], {"matched": 0, "remembered": 0})
        self.assertEqual(self.points(pid, "Magnesium RBC 583"), [("2026-02-05", 5.0)])
        self.assertEqual(self.points(pid, "Potassium RBC 583"), [("2026-02-05", 90.0)])
        for n, v in (("Magnesium", 2.0), ("Potassium, Blood", 4.1), ("Calcium", 9.4)):
            self.assertEqual(self.points(pid, n), [("2026-01-05", v)])
        self.assertIsNone(self.labmap_row(k)["used"])   # the stale match isn't marked used
        j = self.robin.get(f"/api/profiles/{pid}/jobs/{b['id']}").json()   # the other, read again: planned again
        self.assertEqual([self.entry(j, n)["before"] for n in ("Magnesium RBC 583", "Potassium RBC 583")], [None, {"target": "Calcium"}])
        self.save(pid, b)
        self.assertEqual(self.points(pid, "Calcium"), [("2026-01-05", 9.4), ("2026-02-06", 90.0)])
        self.assertEqual(self.points(pid, "Magnesium RBC 583"), [("2026-02-05", 5.0), ("2026-02-06", 5.0)])
        self.assertIsNotNone(self.labmap_row(k)["used"])
        self.ada.delete(f"/api/labmaps/{k}", headers=H)

    def test_any_change_to_the_matches_plans_a_waiting_review_again(self):   # #583
        """The stamp a preview is read against changes with every change to labmaps, not only how many are to check:
        an admin's Change or Keep of a checked match, a Forget, and a choice remembered by another review."""
        pid = self.profile("Stamped")
        db = dbm.connect()
        try:
            stamp = lambda: jobs._stamp(db, pid)
            before = stamp()
            mid = self.remembered_as("Vitamin B6 stamp", "Vitamin B1", checked=1)
            labmap.change(db, mid, "Vitamin B12", {"id": self.uids["ada"], "username": "ada"})
            self.assertNotEqual(stamp(), before)
            before = stamp()
            labmap.change(db, mid, "Vitamin B12", {"id": self.uids["ada"], "username": "ada"})   # Keep
            self.assertNotEqual(stamp(), before)
            before = stamp()
            labmap.used(db, [mid])   # an import saved with it: nothing to plan again
            self.assertEqual(stamp(), before)
            labmap.remove(db, mid)
            self.assertNotEqual(stamp(), before)
        finally:
            db.close()

    def test_keep_only_the_match_shown(self):   # #575
        """Keep sends the target it showed: once another admin has changed the match, it's refused, not the old
        look-alike put back as checked."""
        mid = self.remembered_as("Vitamin B6 keep", "Vitamin B1")
        self.assertTrue(next(m for m in self.ada.get("/api/labmaps").json() if m["id"] == mid)["check"])
        r = self.ada.patch(f"/api/labmaps/{mid}", json={"target": None}, headers=H)   # another admin: kept separate
        self.assertEqual(r.status_code, 200, r.text)
        r = self.ada.patch(f"/api/labmaps/{mid}", json={"target": "Vitamin B1", "keep": True}, headers=H)   # Keep, as drawn before
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("changed meanwhile", r.json()["detail"])
        self.assertIsNone(self.labmap_row(mid)["target"])
        r = self.ada.patch(f"/api/labmaps/{mid}", json={"target": None, "keep": True}, headers=H)   # what it is now: kept
        self.assertEqual((r.status_code, r.json()["target"]), (200, None), r.text)
        db = dbm.connect()
        try:   # logged as kept, the change before it as a change; the refused Keep not at all
            log = [json.loads(crypto.dec(r["detail"])) for r in db.execute(
                "SELECT detail FROM activity WHERE action='labmap.change' AND profile_id IS NULL ORDER BY id")]
        finally:
            db.close()
        mine = [(x["from"], x["to"], x.get("kept")) for x in log if x["name"] == "Vitamin B6 keep"]
        self.assertEqual(mine, [("Vitamin B1", None, None), (None, None, True)])
        self.ada.delete(f"/api/labmaps/{mid}", headers=H)

    def test_version_38_checks_what_an_admin_changed(self):   # #575
        """The upgrade to schema version 38 marks a match an admin had changed as checked (theirs, not one to check);
        one never changed is left to check."""
        import sqlite3
        d = tempfile.mkdtemp(prefix="sanguity-schema38-")
        self.addCleanup(shutil.rmtree, d, True)
        db = sqlite3.connect(os.path.join(d, "schema-37.db"), isolation_level=None)
        db.row_factory = sqlite3.Row
        for v, sql in enumerate(dbm.SCHEMA[:37], start=1):
            db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        db.execute("INSERT INTO labmaps(lookup, importer, source, target, created_name, created) VALUES('a', 'csv', 's', 't', 'ines', 1)")
        db.execute("INSERT INTO labmaps(lookup, importer, source, target, created_name, created, changed, changed_name)"
                   " VALUES('b', 'csv', 's', 't', 'ines', 1, 50, 'ada')")
        dbm.upgrade(db)
        self.assertEqual([tuple(r) for r in db.execute("SELECT lookup, checked FROM labmaps ORDER BY lookup")], [("a", None), ("b", 50)])
        db.close()

    def test_a_reviews_choice_for_a_name_to_check_is_remembered(self):   # #575, #927
        """The review says a choice is used for later imports: one for a name whose match of the profile's own is to
        check (remembered before #546, given its profile by the upgrade to schema version 41) replaces it, checked, and
        undone with its import; one for a name whose match for every profile is to check is remembered as the
        profile's own (#927), that match left for admins to check; one an admin has kept meanwhile stays the admin's."""
        pid = self.profile("Chosen over")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Vitamin B1", "120", "nmol/L", "70-180", "", "", ""])))
        mid = self.remembered_as("Vitamin B6 pick", "Vitamin B1", pid=pid)
        j = self.previewed(pid, csv(["2026-02-05", "Vitamin B6 pick", "40", "nmol/L", "20-125", "", "", ""]))
        e = self.entry(j, "Vitamin B6 pick")
        self.assertEqual(e["check"], {"target": "Vitamin B1"})
        done = self.save(pid, j, {e["ref"]: None})   # kept as a series of its own, by hand
        self.assertEqual(done["lab_names"], {"matched": 0, "remembered": 1})
        row = self.labmap_row(mid)
        self.assertEqual((row["target"], row["checked"] is not None, row["import_id"]), (None, True, done["import_id"]))
        j = self.previewed(pid, csv(["2026-03-05", "Vitamin B6 pick", "42", "nmol/L", "20-125", "", "", ""]))
        e = self.entry(j, "Vitamin B6 pick")
        self.assertEqual(e["before"], {"target": None})
        self.assertNotIn("check", e)
        self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H)
        self.robin.delete(f"/api/profiles/{pid}/labmaps/{mid}", headers=H)
        # one for every profile, to check: the review's choice is the profile's own, the admins' to check stays
        everyone = self.remembered_as("Vitamin B6 pick", "Vitamin B1")
        j = self.previewed(pid, csv(["2026-03-06", "Vitamin B6 pick", "43", "nmol/L", "20-125", "", "", ""]))
        e = self.entry(j, "Vitamin B6 pick")
        self.assertEqual(e["check"], {"target": "Vitamin B1"})
        done = self.save(pid, j, {e["ref"]: None})
        self.assertEqual(done["lab_names"], {"matched": 0, "remembered": 1})
        row = self.labmap_row(everyone)
        self.assertEqual((row["target"], row["checked"], row["profile_id"]), ("Vitamin B1", None, None))
        db = dbm.connect()
        try:
            own = db.execute("SELECT id, target, profile_id FROM labmaps WHERE import_id=?", (done["import_id"],)).fetchone()
        finally:
            db.close()
        self.assertEqual((own["target"], own["profile_id"]), (None, pid))
        self.assertTrue(next(m for m in self.ada.get("/api/labmaps").json() if m["id"] == everyone)["check"])
        self.robin.delete(f"/api/profiles/{pid}/labmaps/{own['id']}", headers=H)
        self.ada.delete(f"/api/labmaps/{everyone}", headers=H)
        # an admin keeps it while a review is waiting: the admin's stays
        mid = self.remembered_as("Vitamin B6 pick", "Vitamin B1", pid=pid)
        j = self.previewed(pid, csv(["2026-04-05", "Vitamin B6 pick", "44", "nmol/L", "20-125", "", "", ""]))
        self.assertEqual(self.robin.patch(f"/api/profiles/{pid}/labmaps/{mid}", json={"target": "Vitamin B1", "keep": True}, headers=H).status_code, 200)
        done = self.save(pid, j, {self.entry(j, "Vitamin B6 pick")["ref"]: None})
        self.assertEqual(done["lab_names"]["remembered"], 0)
        self.assertEqual(self.labmap_row(mid)["target"], "Vitamin B1")
        self.robin.delete(f"/api/profiles/{pid}/labmaps/{mid}", headers=H)

    # ---------------------------------------------------------------- Install's: admins only, logged

    def test_only_admins_edit_installs_list(self):
        """Install's list is the matches for every profile, made by admins before #927 (#1097): an admin changes or
        removes one there; a profile's own isn't listed or changed there."""
        pid = self.with_hemoglobin("Admins")
        own = self.previewed(pid, csv(["2026-02-04", "HGB-A own", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.save(pid, own, {self.entry(own, "HGB-A own")["ref"]: "Hemoglobin"})
        mid = self.remembered_as("HGB-A", "Hemoglobin", checked=1, unit="g/dL")
        for c in (self.robin, self.ash):   # the profile's owner and editor
            self.assertEqual(c.get("/api/labmaps").status_code, 403)
        listed = self.ada.get("/api/labmaps").json()
        self.assertFalse([x for x in listed if x["name"] == "HGB-A own"])   # (#1097: the profile's own, not Install's)
        mine = next(x for x in self.own(pid) if x["name"] == "HGB-A own")
        self.assertEqual(self.ada.patch(f"/api/labmaps/{mine['id']}", json={"target": None}, headers=H).status_code, 404)
        self.assertEqual(self.ada.delete(f"/api/labmaps/{mine['id']}", headers=H).status_code, 404)
        m = next(x for x in listed if x["name"] == "HGB-A")
        self.assertEqual((m["id"], m["target"], m["unit"], m["importer"], m["one_profile"]), (mid, "Hemoglobin", "g/dL", "csv", False))
        self.assertNotIn("results", m)   # (whose would they be)
        self.assertIn("CSV", m["label"])
        for c in (self.robin, self.ash):
            self.assertEqual(c.patch(f"/api/labmaps/{m['id']}", json={"target": "WBC"}, headers=H).status_code, 403)
            self.assertEqual(c.delete(f"/api/labmaps/{m['id']}", headers=H).status_code, 403)
            self.assertEqual(c.delete(f"/api/profiles/{pid}/labmaps/{m['id']}", headers=H).status_code, 404)   # (not the profile's)
        self.assertEqual(self.ada.patch(f"/api/labmaps/{m['id']}", json={"target": "WBC"}).status_code, 403)   # CSRF header
        r = self.ada.patch(f"/api/labmaps/{m['id']}", json={"target": "Hemoglobin "}, headers=H)
        self.assertEqual((r.status_code, r.json()["target"], r.json()["changed_by"]), (200, "Hemoglobin", "ada"), r.text)
        r = self.ada.patch(f"/api/labmaps/{m['id']}", json={"target": None}, headers=H)
        self.assertIsNone(r.json()["target"])
        self.assertEqual(self.ada.patch("/api/labmaps/999999", json={"target": None}, headers=H).status_code, 404)
        # the change applies to the next import
        j = self.previewed(pid, csv(["2026-03-05", "HGB-A", "12.1", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.assertEqual(self.entry(j, "HGB-A")["before"], {"target": None})
        self.assertEqual(self.ada.delete(f"/api/labmaps/{m['id']}", headers=H).status_code, 200)
        self.assertFalse([x for x in self.ada.get("/api/labmaps").json() if x["id"] == m["id"]])
        j2 = self.previewed(pid, csv(["2026-03-06", "HGB-A", "12.2", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.assertIsNone(self.entry(j2, "HGB-A")["before"])   # forgotten: asked again
        db = dbm.connect()
        try:
            log = [(r["action"], json.loads(crypto.dec(r["detail"]))) for r in db.execute(
                "SELECT action, detail FROM activity WHERE action LIKE 'labmap.%' AND profile_id IS NULL ORDER BY id")]
        finally:
            db.close()
        mine = [x for x in log if x[1]["name"] == "HGB-A"]
        self.assertEqual([a for a, _ in mine], ["labmap.change", "labmap.change", "labmap.remove"])
        self.assertEqual((mine[1][1]["from"], mine[1][1]["to"]), ("Hemoglobin", None))
        for x in (j, j2):
            self.robin.post(f"/api/profiles/{pid}/jobs/{x['id']}/discard", headers=H)

    def test_installs_on_each_profiles_card(self):
        """(#1114) Install's matches, for every profile, are listed on each profile's card ("every"), who made them said
        to admins alone, changed there by an admin (can_change_every) with an Undo kept with that profile's changes:
        Change and Remove undone put them back as they were; neither Undo takes the other's change. A member who isn't
        an admin is shown only those that file the profile's own saved results: no test name from another profile's."""
        pid, other = self.with_hemoglobin("Every 1114"), self.with_hemoglobin("Every B 1114")
        for p, name in ((pid, "HGB-E"), (other, "HGB-F")):   # each saved under its own name, as reported
            self.save(p, self.previewed(p, csv(["2026-02-03", name, "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""])))
        db = dbm.connect()
        try:
            for who in ("robin", "ash"):   # (their memberships of the other profile, gone: vera is its only member besides)
                db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (self.uids[who], other))
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (self.uids["vera"], other))
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uids["ada"], pid))
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uids["ada"], other))
        finally:
            db.close()
        mid = self.remembered_as("HGB-E", "Hemoglobin", checked=1, unit="g/dL")      # files the first profile's results alone
        fid = self.remembered_as("HGB-F", "Hemoglobin", checked=1, unit="g/dL")      # the other's alone
        nid = self.remembered_as("HGB-N", "Hemoglobin", checked=1, unit="g/dL")      # neither's
        seen = lambda c, p: [x["id"] for x in c.get(f"/api/profiles/{p}/labmaps").json()["every"] if x["id"] in (mid, fid, nid)]  # noqa: E731
        self.assertEqual((seen(self.robin, pid), seen(self.ash, pid), seen(self.vera, other)), ([mid], [mid], [fid]))
        self.assertEqual(sorted(seen(self.ada, pid)), sorted(seen(self.ada, other)))
        self.assertEqual(set(seen(self.ada, pid)), {mid, fid, nid})   # (an admin: all of them)
        listed = lambda c: next(x for x in c.get(f"/api/profiles/{pid}/labmaps").json()["every"] if x["id"] == mid)  # noqa: E731
        for c, admin in ((self.robin, False), (self.ash, False), (self.ada, True)):
            got = c.get(f"/api/profiles/{pid}/labmaps").json()
            m = next(x for x in got["every"] if x["id"] == mid)
            self.assertEqual((m["name"], m["target"], "results" in m, "created_by" in m, got["can_change_every"]),
                             ("HGB-E", "Hemoglobin", False, admin, admin), c)
            self.assertNotIn(mid, [x["id"] for x in got["matches"]])
        for x in (fid, nid):
            self.assertEqual(self.ada.delete(f"/api/labmaps/{x}", headers=H).status_code, 200)
        self.assertEqual(self.robin.patch(f"/api/labmaps/{mid}?profile={pid}", json={"target": None}, headers=H).status_code, 403)
        r = self.ada.patch(f"/api/labmaps/{mid}?profile={pid}", json={"target": None}, headers=H)
        self.assertEqual((r.status_code, r.json()["target"]), (200, None), r.text)
        cid = r.json()["change"]
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{cid}", headers=H).status_code, 404)   # (not the profile's own)
        self.assertEqual(self.robin.post(f"/api/labmaps/undo/{cid}?profile={pid}", headers=H).status_code, 403)
        self.assertEqual(self.ada.post(f"/api/labmaps/undo/{cid}?profile={pid}", headers=H).status_code, 200)
        self.assertEqual(listed(self.ada)["target"], "Hemoglobin")
        self.assertEqual(self.ada.post(f"/api/labmaps/undo/{cid}?profile={pid}", headers=H).status_code, 404)   # once
        r = self.ada.delete(f"/api/labmaps/{mid}?profile={pid}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse([x for x in self.ada.get("/api/labmaps").json() if x["id"] == mid])
        self.assertEqual(self.ada.post(f"/api/labmaps/undo/{r.json()['change']}?profile={pid}", headers=H).status_code, 200)
        self.assertEqual((listed(self.ada)["target"], listed(self.ada)["created_by"]), ("Hemoglobin", "robin"))   # as it was
        own = self.previewed(pid, csv(["2026-02-04", "HGB-E own", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.save(pid, own, {self.entry(own, "HGB-E own")["ref"]: "Hemoglobin"})
        m = next(x for x in self.own(pid) if x["name"] == "HGB-E own")
        r = self.robin.delete(f"/api/profiles/{pid}/labmaps/{m['id']}", headers=H)
        self.assertEqual(self.ada.post(f"/api/labmaps/undo/{r.json()['change']}?profile={pid}", headers=H).status_code, 404)   # (the profile's)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{r.json()['change']}", headers=H).status_code, 200)
        r = self.ada.delete(f"/api/labmaps/{mid}?profile={pid}", headers=H)
        db = dbm.connect()
        try:
            log = [r["action"] for r in db.execute("SELECT action FROM activity WHERE action LIKE 'labmap.%' AND profile_id IS NULL ORDER BY id")]
        finally:
            db.close()
        self.assertEqual(log[-5:], ["labmap.change", "labmap.undo", "labmap.remove", "labmap.undo", "labmap.remove"])

    # ---------------------------------------------------------------- a profile's own, on Settings (#1097)

    def test_a_profiles_own_for_its_owners_and_editors(self):
        """Each profile's matches are its owners' and editors' to see and change (its viewers only see them); a member
        of another profile, and an admin with no role on it, are refused (not found); each match counts the results
        it covers and from how many imports."""
        pid = self.with_hemoglobin("Own 1097")
        a = self.previewed(pid, csv(["2026-02-05", "HGB-O", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""],
                                    ["2026-02-06", "HGB-O", "12.2", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.save(pid, a, {self.entry(a, "HGB-O")["ref"]: "Hemoglobin"})
        self.save(pid, self.previewed(pid, csv(["2026-03-05", "HGB-O", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", ""])))   # matched as before
        db = dbm.connect()
        try:
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uids["vera"], pid))
            elsewhere = prof.create_profile(db, "Olga's 1097 (fictional)", owner_id=self.uids["olga"])
        finally:
            db.close()
        for c in (self.robin, self.ash, self.vera):
            got = c.get(f"/api/profiles/{pid}/labmaps").json()
            m = next(x for x in got["matches"] if x["name"] == "HGB-O")
            self.assertEqual((m["target"], m["results"], m["imports"], m["created_by"]), ("Hemoglobin", 3, 2, "robin"))
            self.assertEqual(got["can_change"], c is not self.vera)
            self.assertIn({"name": "Hemoglobin", "unit": "g/dL"}, got["tests"])
            self.assertNotIn("HGB-O", [t["name"] for t in got["tests"]])   # (charted as Hemoglobin)
        self.assertEqual(self.vera.patch(f"/api/profiles/{pid}/labmaps/{m['id']}", json={"target": None}, headers=H).status_code, 403)
        self.assertEqual(self.vera.delete(f"/api/profiles/{pid}/labmaps/{m['id']}", headers=H).status_code, 403)
        self.assertEqual(self.vera.post(f"/api/profiles/{pid}/labmaps", json={"name": "Hemoglobin", "target": None}, headers=H).status_code, 403)
        for c in (self.olga, self.ada):   # another profile's member; an admin with no role here
            self.assertEqual(c.get(f"/api/profiles/{pid}/labmaps").status_code, 404)
            self.assertEqual(c.patch(f"/api/profiles/{pid}/labmaps/{m['id']}", json={"target": None}, headers=H).status_code, 404)
            self.assertEqual(c.delete(f"/api/profiles/{pid}/labmaps/{m['id']}", headers=H).status_code, 404)
        self.assertEqual(self.olga.get(f"/api/profiles/{elsewhere}/labmaps").json()["matches"], [])   # (another's not there)
        self.assertEqual(self.olga.patch(f"/api/profiles/{elsewhere}/labmaps/{m['id']}", json={"target": None}, headers=H).status_code, 404)
        self.assertFalse([x for x in self.ada.get("/api/labmaps").json() if x["name"] == "HGB-O"])   # admins: Install's only

    def lab_names(self, pid):
        return sorted({s["name"] for s in self.data(pid)["labs"]})

    def test_a_refile_on_a_build_profile_survives_a_rebuild(self):   # #1190
        """A profile kept in step with the setup build: a lab of the build's re-filed under another test (Same test
        as…) is still charted there after the build is loaded again (new series ids), and its change's Undo still
        splits it out."""
        pid = self.profile("Rebuilt 1190")
        build = os.path.join(TMP, "build-1190")
        os.makedirs(build, exist_ok=True)
        data = {"events": [{"id": 1, "t": "2026-01-05T08:00:00", "k": "lab", "title": "Lab draw", "sub": "2 results"}],
                "details": {}, "costs": [],
                "labs": [{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "pts": [["2026-01-05T08:00:00", 13.1, 13.5, 17.5, "L", "13.1"]]},
                         {"name": "Hgb (Lab A)", "unit": "g/dL", "panel": "CBC", "pts": [["2026-02-05T08:00:00", 13.4, 13.5, 17.5, "L", "13.4"]]}]}

        def rebuild():
            with open(os.path.join(build, "data.json"), "w", encoding="utf-8") as f:
                json.dump(data, f)
            db = dbm.connect()
            try:
                prof.import_dataset(db, pid, build, origin="build")
            finally:
                db.close()
        rebuild()
        self.assertEqual(self.lab_names(pid), ["Hemoglobin", "Hgb (Lab A)"])
        r = self.ash.post(f"/api/profiles/{pid}/labmaps", json={"name": "Hgb (Lab A)", "target": "Hemoglobin", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        change = r.json()["change"]
        self.assertEqual(self.lab_names(pid), ["Hemoglobin"])
        rebuild()
        rebuild()
        self.assertEqual(self.lab_names(pid), ["Hemoglobin"], "still charted where it was put")
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1), ("2026-02-05", 13.4)])
        m = next(x for x in self.own(pid) if x["name"] == "Hgb (Lab A)")
        self.assertEqual((m["target"], m["results"]), ("Hemoglobin", 1))
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{change}", headers=H).status_code, 200)
        self.assertEqual(self.lab_names(pid), ["Hemoglobin", "Hgb (Lab A)"])
        shutil.rmtree(build, True)

    def test_a_change_refiles_saved_results_and_undo_puts_them_back(self):
        """Change a match and re-file: the results saved under it are charted under the new test (Labs, the summary
        and the calendar read the records as put together), the records themselves untouched; Undo puts the match
        and the results back exactly. Not re-filed: they stay. Later imports follow the match, and an import's Undo
        still takes away only its own results."""
        pid = self.with_hemoglobin("Refile 1097")
        self.save(pid, self.previewed(pid, csv(["2026-01-06", "Hematocrit", "41", "%", "40-50", "", "CBC", ""])))
        a = self.previewed(pid, csv(["2026-02-05", "HGB-R", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        first = self.save(pid, a, {self.entry(a, "HGB-R")["ref"]: "Hemoglobin"})
        second = self.save(pid, self.previewed(pid, csv(["2026-03-05", "HGB-R", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", ""])))
        m = next(x for x in self.own(pid) if x["name"] == "HGB-R")
        db = dbm.connect()
        try:
            stored = [tuple(r) for r in db.execute("SELECT id, body FROM series WHERE profile_id=? ORDER BY id", (pid,))]
        finally:
            db.close()
        # changed without re-filing: saved results stay; only later imports follow
        r = self.ash.patch(f"/api/profiles/{pid}/labmaps/{m['id']}", json={"target": "Hematocrit", "move": False}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 0), r.text)
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1), ("2026-02-05", 12.0), ("2026-03-05", 12.4)])
        self.assertEqual(self.ash.post(f"/api/profiles/{pid}/labmaps/undo/{r.json()['change']}", headers=H).status_code, 200)
        # re-filed: under Hematocrit now, everywhere the records are read
        r = self.ash.patch(f"/api/profiles/{pid}/labmaps/{m['id']}", json={"target": "Hematocrit", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"], r.json()["series"]), (200, 2, 2), r.text)
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1)])
        self.assertEqual(self.points(pid, "Hematocrit"), [("2026-01-06", 41.0), ("2026-02-05", 12.0), ("2026-03-05", 12.4)])
        db = dbm.connect()
        try:
            from server import calendar, records
            self.assertEqual(stored, [tuple(r) for r in db.execute("SELECT id, body FROM series WHERE profile_id=? ORDER BY id", (pid,))])   # untouched
            self.assertEqual(sorted(len(s["pts"]) for s in calendar._series(db, pid) if s["name"] == "Hematocrit"), [1, 1, 1])
            labs = records.assemble(db, pid)["labs"]   # what the summary, share links and exports as shown read
            self.assertEqual(sorted(p[0][:10] for s in labs if units.test_of(s) == "Hematocrit" for p in s["pts"]), ["2026-01-06", "2026-02-05", "2026-03-05"])   # (its test's, #1648)  # owner OK 2026-12-18 (Q5's pattern)
        finally:
            db.close()
        self.assertEqual(next(x for x in self.own(pid) if x["id"] == m["id"])["target"], "Hematocrit")
        # a later import follows the match; the same file again is still a duplicate
        k = self.previewed(pid, csv(["2026-04-05", "HGB-R", "12.6", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.assertEqual(self.entry(k, "HGB-R")["before"], {"target": "Hematocrit"})
        self.save(pid, k)
        dup = self.previewed(pid, csv(["2026-03-05", "HGB-R", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.assertFalse(dup["new"])
        self.robin.post(f"/api/profiles/{pid}/jobs/{dup['id']}/discard", headers=H)
        # an import's Undo after a re-file takes its own results only
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{second['import_id']}/undo", headers=H).status_code, 200)
        self.assertEqual(self.points(pid, "Hematocrit"), [("2026-01-06", 41.0), ("2026-02-05", 12.0), ("2026-04-05", 12.6)])
        # Keep as its own test splits it back out; the re-file's Undo is refused while a later change stands
        r2 = self.robin.patch(f"/api/profiles/{pid}/labmaps/{m['id']}", json={"target": None, "move": True}, headers=H)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(self.points(pid, "HGB-R"), [("2026-02-05", 12.0), ("2026-04-05", 12.6)])
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{r.json()['change']}", headers=H).status_code, 409)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{r2.json()['change']}", headers=H).status_code, 200)
        self.assertEqual(self.points(pid, "Hematocrit"), [("2026-01-06", 41.0), ("2026-02-05", 12.0), ("2026-04-05", 12.6)])
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{r.json()['change']}", headers=H).status_code, 200)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{r.json()['change']}", headers=H).status_code, 404)   # once
        # back as before the re-file: the match, and its results (the later import's came in under Hematocrit)
        self.assertEqual(next(x for x in self.own(pid) if x["id"] == m["id"])["target"], "Hemoglobin")
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1), ("2026-02-05", 12.0)])
        self.assertEqual(self.points(pid, "Hematocrit"), [("2026-01-06", 41.0), ("2026-04-05", 12.6)])
        self.assertEqual(self.labmap_row(m["id"])["import_id"], first["import_id"])
        db = dbm.connect()
        try:
            log = [json.loads(crypto.dec(r["detail"]))["change"] for r in db.execute(
                "SELECT detail FROM activity WHERE action='labmap' AND profile_id=? ORDER BY id", (pid,))]
        finally:
            db.close()
        self.assertEqual(log, ["change", "undo", "change", "change", "undo", "undo"])

    def test_add_a_match_for_any_test_and_from_labs(self):
        """Add (the page) and Same test as… (Labs) match a test as charted, any of the profile's, one Sanguity's list
        knows too, to another: every name, unit and source charted under it, its results re-filed, later imports
        following it. Remove leaves the results where they are, with an Undo; Keep as its own test splits it out."""
        pid = self.with_hemoglobin("Add 1097")
        self.save(pid, self.previewed(pid, csv(["2026-01-07", "Glucose", "91", "mg/dL", "70-99", "", "BMP", ""])))
        self.save(pid, self.previewed(pid, csv(["2026-01-08", "Hematocrit", "41", "%", "40-50", "", "CBC", ""])))
        self.assertEqual(self.ash.post(f"/api/profiles/{pid}/labmaps", json={"name": "Nothing here", "target": "Hemoglobin"}, headers=H).status_code, 404)
        r = self.ash.post(f"/api/profiles/{pid}/labmaps", json={"name": "Hematocrit", "target": "Not a test"}, headers=H)
        self.assertEqual(r.status_code, 400, r.text)   # nothing that isn't one of its tests
        r = self.ash.post(f"/api/profiles/{pid}/labmaps", json={"name": "Hematocrit", "target": "Glucose, Blood", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        self.assertEqual(self.lab_names(pid), ["Glucose, Blood", "Hemoglobin"])
        self.assertEqual(self.points(pid, "Glucose, Blood"), [("2026-01-07", 91.0), ("2026-01-08", 41.0)])
        m = next(x for x in self.own(pid) if x["name"] == "Hematocrit")
        self.assertEqual((m["target"], m["results"], m["imports"], m["check"]), ("Glucose, Blood", 1, 1, False))
        # a later import of the known name follows it
        k = self.previewed(pid, csv(["2026-02-08", "Hematocrit", "42", "%", "40-50", "", "CBC", ""]))
        self.assertEqual(self.entry(k, "Hematocrit")["before"], {"target": "Glucose, Blood"})
        self.save(pid, k)
        self.assertIn(("2026-02-08", 42.0), self.points(pid, "Glucose, Blood"))
        # Remove: the results stay where they're charted; the next import doesn't follow it; Undo brings it back
        r = self.robin.delete(f"/api/profiles/{pid}/labmaps/{m['id']}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.lab_names(pid), ["Glucose, Blood", "Hemoglobin"])
        self.assertFalse([x for x in self.own(pid) if x["name"] == "Hematocrit"])
        k = self.previewed(pid, csv(["2026-04-08", "Hematocrit", "44", "%", "40-50", "", "CBC", ""]))
        self.assertNotIn("Hematocrit", [e["name"] for e in k["labs"]])   # a name Sanguity knows: not asked, its own again
        self.robin.post(f"/api/profiles/{pid}/jobs/{k['id']}/discard", headers=H)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{r.json()['change']}", headers=H).status_code, 200)
        again = next(x for x in self.own(pid) if x["name"] == "Hematocrit")
        self.assertEqual((again["id"], again["target"], again["created_by"]), (m["id"], "Glucose, Blood", "ash"))
        # Same test as… from Labs, the chart's name (Glucose, Blood: its own and Hematocrit's re-filed), kept as its own
        # test: the matched lab split back out, with an Undo
        r = self.robin.post(f"/api/profiles/{pid}/labmaps", json={"name": "Glucose, Blood", "target": None, "move": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.lab_names(pid), ["Glucose, Blood", "Hematocrit", "Hemoglobin"])
        self.assertEqual(self.points(pid, "Glucose, Blood"), [("2026-01-07", 91.0)])
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/labmaps/undo/{r.json()['change']}", headers=H).status_code, 200)
        self.assertEqual(self.lab_names(pid), ["Glucose, Blood", "Hemoglobin"])

    def test_a_name_written_another_way_is_matched_not_kept(self):   # #1097
        """A test whose name differs from another only in case or punctuation ("HEMOGLOBIN." and Hemoglobin) is matched
        to it, its results moved: only the very same name is a name matched to itself."""
        pid = self.with_hemoglobin("Case 1097")
        j = self.previewed(pid, csv(["2026-02-05", "HEMOGLOBIN.", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.save(pid, j, {self.entry(j, "HEMOGLOBIN.")["ref"]: None})   # kept separate at the review
        r = self.robin.post(f"/api/profiles/{pid}/labmaps", json={"name": "HEMOGLOBIN.", "target": "Hemoglobin", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        self.assertEqual(next(x for x in self.own(pid) if x["name"] == "HEMOGLOBIN.")["target"], "Hemoglobin")
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1), ("2026-02-05", 12.0)])

    def test_one_series_name_per_loinc_code_across_importers(self):   # #893
        """A FHIR Observation coded 1988-5 landed in "CRP" (lab-aliases.json's name for that code) while a spreadsheet's
        "C-Reactive Protein", with no code, kept its own name: two Labs series for one test. Each spelling the list
        knows for a code is that code's series, whichever importer reads it, and the review asks about neither."""
        pid = self.profile("One CRP 893")
        obs = {"resourceType": "Observation", "id": "crp-893", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
               "code": {"coding": [{"system": "http://loinc.org", "code": "1988-5", "display": "C reactive protein"}], "text": "C-Reactive Protein"},
               "effectiveDateTime": "2026-01-05", "valueQuantity": {"value": 3.1, "unit": "mg/L"}}
        j = self.previewed(pid, {"bundle.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": obs}]})})
        self.assertEqual(j["labs"], [])
        self.save(pid, j)
        for i, name in enumerate(("C-Reactive Protein", "C Reactive Protein", "c-reactive protein"), 1):
            j = self.previewed(pid, csv([f"2026-02-0{i}", name, "4.2", "mg/L", "<10", "", "", ""]))
            self.assertEqual(j["labs"], [], name)
            self.save(pid, j)
        self.assertEqual(sorted({s["name"] for s in self.data(pid)["labs"]}), ["CRP"])
        self.assertEqual(self.points(pid, "CRP"), [("2026-01-05", 3.1), ("2026-02-01", 4.2), ("2026-02-02", 4.2), ("2026-02-03", 4.2)])

    def test_keep_separate_at_a_review_is_listed_and_honoured(self):
        """Keep separate, chosen at a review, is saved like a match: listed as kept as its own test, the next import
        not asking; changed on the page, the next import follows that."""
        pid = self.with_hemoglobin("Kept 1097")
        j = self.previewed(pid, csv(["2026-02-05", "HGB-K", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.save(pid, j, {self.entry(j, "HGB-K")["ref"]: None})
        m = next(x for x in self.own(pid) if x["name"] == "HGB-K")
        self.assertEqual((m["target"], m["results"]), (None, 1))
        k = self.previewed(pid, csv(["2026-03-05", "HGB-K", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.assertEqual(self.entry(k, "HGB-K")["before"], {"target": None})   # not asked: kept as before
        self.robin.post(f"/api/profiles/{pid}/jobs/{k['id']}/discard", headers=H)
        r = self.robin.patch(f"/api/profiles/{pid}/labmaps/{m['id']}", json={"target": "Hemoglobin", "move": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (200, 1), r.text)
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1), ("2026-02-05", 12.0)])
        k = self.previewed(pid, csv(["2026-03-05", "HGB-K", "12.4", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        self.assertEqual(self.entry(k, "HGB-K")["before"], {"target": "Hemoglobin"})
        self.robin.post(f"/api/profiles/{pid}/jobs/{k['id']}/discard", headers=H)

    def test_a_match_made_before_names_were_kept_is_refiled_too(self):
        """A series saved under a match before the name as reported was kept beside it is re-filed by that match too:
        the one its own import saved."""
        pid = self.with_hemoglobin("Legacy 1097")
        j = self.previewed(pid, csv(["2026-02-05", "HGB-L", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", ""]))
        done = self.save(pid, j, {self.entry(j, "HGB-L")["ref"]: "Hemoglobin"})
        db = dbm.connect()
        try:   # as saved before #1097: the series named for the match, nothing beside it
            for r in db.execute("SELECT id, body FROM series WHERE import_id=?", (done["import_id"],)).fetchall():
                b = json.loads(crypto.dec(r["body"]))
                b.pop("reported")
                db.execute("UPDATE series SET body=? WHERE id=?", (crypto.enc(json.dumps(b)), r["id"]))
        finally:
            db.close()
        m = next(x for x in self.own(pid) if x["name"] == "HGB-L")
        self.assertEqual(m["results"], 1)
        r = self.robin.patch(f"/api/profiles/{pid}/labmaps/{m['id']}", json={"target": None, "move": True}, headers=H)
        self.assertEqual(r.json()["results"], 1, r.text)
        self.assertEqual(self.points(pid, "HGB-L"), [("2026-02-05", 12.0)])
        self.assertEqual(self.points(pid, "Hemoglobin"), [("2026-01-05", 13.1)])

    # ---------------------------------------------------------------- at rest

    def test_names_are_encrypted(self):
        pid = self.with_hemoglobin("Sealed")
        j = self.previewed(pid, csv(["2026-02-05", "HGB-SECRETSPELLING", "12.0", "g/dL", "13.5 - 17.5", "L", "CBC", "718-7"]))
        ref = self.entry(j, "HGB-SECRETSPELLING")["ref"]
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", json={"labs": {ref: "Hemoglobin"}}, headers=H)
        self.assertEqual(r.status_code, 202)
        db = dbm.connect()
        try:
            held = db.execute("SELECT labs FROM jobs WHERE id=?", (j["id"],)).fetchone()["labs"]
            self.assertTrue(held is None or held.startswith(crypto.FIELD))   # the choice, while it waits to be saved
        finally:
            db.close()
        self.until(pid, j["id"], ("done",))
        db = dbm.connect()
        try:
            rows = db.execute("SELECT * FROM labmaps").fetchall()
            self.assertTrue(rows)
            for row in rows:
                self.assertTrue(row["source"].startswith(crypto.FIELD))
                self.assertTrue(row["target"] is None or row["target"].startswith(crypto.FIELD))
                self.assertRegex(row["lookup"], r"^[0-9a-f]{32}$")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            db.close()
        for suffix in ("", "-wal"):
            path = os.path.join(TMP, "sanguity.db") + suffix
            if os.path.exists(path):
                with open(path, "rb") as f:
                    raw = f.read()
                self.assertNotIn(b"SECRETSPELLING", raw.upper())

    # ---------------------------------------------------------------- hand entry

    def test_hand_entry_uses_the_matches(self):
        pid = self.profile("Typed")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Vitamin D 25-Hydroxy", "31", "ng/mL", "30-100", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-05", "VIT D 25-OH", "28", "ng/mL", "30-100", "L", "", ""]))
        self.save(pid, j, {self.entry(j, "VIT D 25-OH")["ref"]: "Vitamin D 25-Hydroxy"})
        row = {"date": "2026-03-05", "test": "VIT D 25-OH", "value": "33", "unit": "ng/mL", "range": "30-100"}
        r = self.ash.post(f"/api/profiles/{pid}/manual", json={"rows": [row], "save": False}, headers=H).json()
        self.assertEqual(r["rows"][0]["name"], "Vitamin D 25-Hydroxy")
        r = self.ash.post(f"/api/profiles/{pid}/manual", json={"rows": [row], "save": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["series"], ["Vitamin D 25-Hydroxy"])
        self.assertEqual(self.points(pid, "Vitamin D 25-Hydroxy"), [("2026-01-05", 31), ("2026-02-05", 28), ("2026-03-05", 33)])
        self.assertNotIn("VIT D 25-OH", [s["name"] for s in self.data(pid)["labs"]])

    def test_a_test_charted_under_an_older_name_keeps_its_chart(self):   # #1102, the closing check's
        """An install upgraded from a version that named FHIR's blood pressure "Diastolic blood pressure" (8462-4, in
        mm[Hg]) and a FHIR "HDL" (2085-9) as reported: its next imports, naming them anew (a vital by its code's name,
        "Blood pressure, diastolic"; lab-aliases.json's "HDL Cholesterol"), a FHIR file, a CSV's "HDL-C" with no code and
        records typed in, go to the series the profile charts them under, unasked: no test in two charts."""
        from server import records
        pid = self.profile("Older names")
        old = lambda name, unit, code, v: {"name": name, "unit": unit, "loinc": code, "key": f"loinc:{code}", "panel": "Vitals",  # noqa: E731
                                           "pts": [["2025-01-04T09:35:00-06:00", v, None, None, "", str(v), "FHIR"]], "txt": []}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, pid, {"events": [], "details": {}, "labs": [
                    old("Diastolic blood pressure", "mm[Hg]", "8462-4", 80), old("Systolic blood pressure", "mm[Hg]", "8480-6", 125),
                    {**old("HDL", "mg/dL", "2085-9", 55), "panel": "Lab results"}]}, "fhir", "fhir")
        finally:
            db.close()
        with open(os.path.join(ROOT, "tests", "fixtures", "importers", "fhir", "bundle", "patient-everything.json"), encoding="utf-8") as f:
            j = self.previewed(pid, {"patient-everything.json": f.read()})
        self.assertFalse([e["name"] for e in j["labs"] if "pressure" in e["name"]], "not asked about")
        self.save(pid, j)
        j = self.previewed(pid, csv(["2025-03-14", "HDL-C", "72", "mg/dL", ">40", "", "Lipid Panel", ""]))
        self.assertNotIn("HDL-C", [e["name"] for e in j["labs"]])
        self.save(pid, j)
        items = [{"kind": "vitals", "date": "2025-05-04", "time": "09:35", "bp": "118/76"}]
        r = self.ash.post(f"/api/profiles/{pid}/manual", json={"rows": [], "items": items, "save": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        names = {s["name"] for s in self.data(pid)["labs"]}
        self.assertFalse(names & {"Blood pressure, diastolic", "Blood pressure, systolic", "HDL Cholesterol"}, names)
        self.assertEqual(self.points(pid, "Diastolic blood pressure"), [("2025-01-04", 80), ("2025-03-04", 82), ("2025-05-04", 76)])
        self.assertEqual(self.points(pid, "Systolic blood pressure"), [("2025-01-04", 125), ("2025-03-04", 128), ("2025-05-04", 118)])
        self.assertEqual(self.points(pid, "HDL"), [("2025-01-04", 55), ("2025-03-14", 72)])
        have = {"HDL": {"unit": "mg/dL", "loinc": {"2085-9"}}, "Glucose": {"unit": "mg/dL", "loinc": set()}}
        for s, want in (({"name": "HDL Cholesterol", "unit": "mmol/L", "loinc": "2085-9"}, None),   # another unit: its own
                        ({"name": "HDL", "unit": "mg/dL"}, None), ({"name": "Zorblatt", "unit": "mg/dL", "loinc": "2085-9"}, "HDL"),
                        ({"name": "LDL Cholesterol", "unit": "mg/dL", "loinc": "13457-7"}, None)):
            self.assertEqual(labmap.charted_under(s, have), want, s)

    def test_a_vital_kept_as_its_own_test_stays_its_own(self):   # #1102, the recheck's
        """A vital kept as its own test (Keep, or Same test as… on Labs) is never filed in the chart the profile has the
        same test in: an import's (its kept series' import undone and imported again) and records typed in."""
        from server import records, routes_manual
        pid = self.profile("Kept vitals")
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, pid, {"events": [], "details": {}, "labs": [
                    {"name": "Diastolic blood pressure", "unit": "mm[Hg]", "loinc": "8462-4", "key": "loinc:8462-4", "panel": "Vitals",
                     "pts": [["2025-01-04T09:35:00-06:00", 80, None, None, "", "80", "FHIR"]], "txt": []}]}, "fhir", "fhir")
                who = {"id": self.uids["robin"], "username": "robin"}
                labmap.set_matches(db, pid, [("fhir", "Blood pressure, diastolic", "mmHg", "8462-4"),
                                             (routes_manual.NAME, "Blood pressure, diastolic", "mmHg", "8462-4")], None, who, move=False)
        finally:
            db.close()
        with open(os.path.join(ROOT, "tests", "fixtures", "importers", "fhir", "bundle", "patient-everything.json"), encoding="utf-8") as f:
            self.save(pid, self.previewed(pid, {"patient-everything.json": f.read()}))
        r = self.ash.post(f"/api/profiles/{pid}/manual", json={"rows": [], "items": [{"kind": "vitals", "date": "2025-05-04", "time": "09:35",
                                                                                      "bp": "118/76"}], "save": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.points(pid, "Diastolic blood pressure"), [("2025-01-04", 80)])
        self.assertEqual(self.points(pid, "Blood pressure, diastolic"), [("2025-03-04", 82), ("2025-05-04", 76)])
        # and by name, never a test of another LOINC code: a "direct LDL" chart doesn't take a calculated LDL
        ldl = {"name": "LDL Cholesterol", "unit": "mg/dL", "loinc": "13457-7"}
        self.assertIsNone(labmap.charted_under(ldl, {"LDL-C": {"unit": "mg/dL", "loinc": {"18262-6"}}}))
        self.assertEqual(labmap.charted_under(ldl, {"LDL-C": {"unit": "mg/dL", "loinc": set()}}), "LDL-C")

    def test_identities_kept_before_1102_are_found(self):   # #1102, the recheck's
        """A remembered match and a same-result decision are found by a hash of the unit's form as it was kept: units
        #1102 compares as one (10^3/uL and K/uL, mm[Hg] and mmHg) keep the form they were hashed with (unit_ident)."""
        from server import crossmatch, security as sec
        from server.importers import common

        def main_form(u):   # main's unit_norm, as identities were hashed before #1102
            u = (u or "").strip().lower().replace(" ", "").replace("µ", "u")
            for a, c in (("gm/dl", "g/dl"), ("x10e3/ul", "k/ul"), ("10*3/ul", "k/ul"), ("x10e6/ul", "m/ul"), ("10*6/ul", "m/ul"),
                         ("iu/l", "u/l"), ("ml/min/1.73m2", "ml/min"), ("/100wbc", "")):
                u = u.replace(a, c)
            return u
        units = ["10^3/uL", "10^3/µL", "10³/µL", "Thou/uL", "Mil/uL", "10^6/uL", "x103/uL", "10*3/μL", "mm[Hg]", "K/uL", "mg/dL"]
        self.assertEqual([common.unit_ident(u) for u in units], [main_form(u) for u in units])
        pid = self.profile("Kept identities")
        db = dbm.connect()
        try:
            for i, u in enumerate(units):
                key = sec.pepper_mac(b"sanguity lab map\x00" + json.dumps(["csv", f"zorblatt {i}", main_form(u), "", pid],
                                                                         ensure_ascii=False).encode("utf-8")).hex()[:32]
                db.execute("INSERT INTO labmaps(lookup, importer, source, target, created_name, created, checked, profile_id) VALUES(?, 'csv', ?, NULL, 'robin', 0, 0, ?)",
                           (key, crypto.enc(json.dumps({"name": f"Zorblatt {i}", "unit": u, "loinc": ""})), pid))
            found = labmap.remembered(db, pid, ["csv"], {f"s:{i}": (f"Zorblatt {i}", u, "") for i, u in enumerate(units)})
            self.assertEqual(sorted(found, key=lambda r: int(r[2:])), [f"s:{i}" for i in range(len(units))])
        finally:
            db.close()
        s, p = {"name": "Platelet Count", "unit": "10^3/uL"}, ["2026-01-05T08:00:00", 210, 150, 400, "", "210"]
        self.assertEqual(crossmatch.point_key(s, p), "\x1f".join(("pt", "n:platelet count", main_form("10^3/uL"), p[0], "210")))

    # ---------------------------------------------------------------- the pieces

    def test_names_evened_out(self):
        self.assertEqual(labmap.norm("  Vit. D,  25-OH "), "vit d 25 oh")
        self.assertEqual(labmap.even("VIT D 25-OH"), "vitamin d 25 hydroxy")
        self.assertEqual(labmap.even("Glucose, Serum"), "glucose")
        self.assertEqual(labmap.series_loinc({"key": "loinc:718-7"}), "718-7")
        self.assertEqual(labmap.series_loinc({"loinc": "2345-7", "key": "loinc:1"}), "2345-7")
        db = dbm.connect()
        try:
            from server import atrest
            atrest.load_pepper(db)
        finally:
            db.close()
        self.assertEqual(labmap.lookup("csv", "HGB-X", "g/dL", "718-7"), labmap.lookup("csv", "hgb x", "G/DL", " 718-7"))
        self.assertNotEqual(labmap.lookup("csv", "HGB-X", "g/dL", "718-7"), labmap.lookup("ccda", "HGB-X", "g/dL", "718-7"))

    # ---------------------------------------------------------------- the panels (#994)

    def test_the_panel_table_puts_each_lab_in_one_panel(self):
        """lab-aliases.json's "panels": each a name and the labs in it, each lab by the name the file gives it (its
        canonical name, so a spelling finds its panel through it), in one panel at most; a lab in none is under Other"""
        with open(os.path.join(ROOT, "lab-aliases.json"), encoding="utf-8") as f:
            table = json.load(f)
        panels, labs = table["panels"], table["labs"]
        named = [n for names in panels.values() for n in names]
        self.assertTrue(panels and all(isinstance(p, str) and p.strip() and names for p, names in panels.items()), panels)
        self.assertEqual(sorted(n for n in set(named) if named.count(n) > 1), [], "a lab in two panels")
        self.assertEqual([n for n in named if n not in labs], [], "a name lab-aliases.json's labs doesn't give")
        from server.importers import common
        self.assertEqual([common.lab_panel(n) for n in ("Hemoglobin", "hemoglobin", "Platelets", "POTASSIUM", "Potassium, Blood", "LD", "Not a lab", "", None)],
                         ["Blood count", "Blood count", "Blood count", "Metabolic", "Metabolic", "", "", "", ""])

    def test_the_list_spells_each_lab_once(self):   # #1338
        """lab-aliases.json's labs: each name and spelling one lab's (case aside), each LOINC code one lab's and with
        its check digit, no bare "Neutrophils", "Basophils" or "Eosinophils" (a count or a percent?), and no panel
        named "Vitals" or "Other" (the page's own)"""
        from server import presets
        with open(os.path.join(ROOT, "lab-aliases.json"), encoding="utf-8") as f:
            table = json.load(f)
        owner, codes = {}, {}
        for name, d in table["labs"].items():
            for spelling in {s.lower() for s in [name] + d.get("aliases", [])}:
                self.assertEqual(owner.setdefault(spelling, name), name, f"“{spelling}” spells two labs")
            if d.get("loinc"):
                self.assertTrue(presets.loinc_ok(d["loinc"]), f"{name}: {d['loinc']} isn't a LOINC code")
                self.assertEqual(codes.setdefault(d["loinc"], name), name, f"{d['loinc']} is two labs' code")
        self.assertFalse({"neutrophils", "basophils", "eosinophils"} & set(owner))
        self.assertFalse({"vitals", "other"} & {p.lower() for p in table["panels"]})
        for name, d in table["labs"].items():   # (#1695) each spelling "learned" one of the lab's own aliases
            self.assertEqual(set(d.get("learned", [])) - set(d.get("aliases", [])), set(), name)

    def test_a_series_with_no_panel_of_its_own_is_put_in_one(self):
        """the records the page reads: a series whose import gave no panel has the one another import gave a series of the
        same name, else the table's (a spelling's through its canonical name); one an import gave keeps it; none for a
        lab in no panel; what's stored keeps what each import gave"""
        pid = self.profile("Panels")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "WBC", "6.1", "K/uL", "4.0 - 11.0", "", "My clinic's own panel", ""])))
        self.save(pid, self.previewed(pid, csv(["2026-02-05", "WBC", "6.4", "K/uL", "4.0 - 11.0", "", "", ""],
                                               ["2026-02-05", "Hemoglobin", "14.1", "g/dL", "13.5 - 17.5", "", "", ""],
                                               ["2026-02-05", "POTASSIUM", "4.1", "mmol/L", "3.5 - 5.1", "", "", ""],
                                               ["2026-02-05", "Made-up assay (fictional)", "3", "U", "", "", "", ""])))
        got = sorted((s["name"], s["panel"]) for s in self.data(pid)["labs"])
        self.assertEqual(got, [("Hemoglobin", "Blood count"), ("Made-up assay (fictional)", ""), ("Potassium, Blood", "Metabolic"),
                               ("WBC", "My clinic's own panel"), ("WBC", "My clinic's own panel")])
        db = dbm.connect()
        try:
            from server import records
            stored = sorted((s["name"], s["panel"]) for s in records.assemble(db, pid, raw=True)["labs"])
        finally:
            db.close()
        self.assertEqual(stored, [("Hemoglobin", ""), ("Made-up assay (fictional)", ""), ("Potassium, Blood", ""), ("WBC", ""), ("WBC", "My clinic's own panel")])

    # ---------------------------------------------------------------- ALT and AST by their other names (#1695)

    CMP1695 = "Comprehensive metabolic panel"

    def liver_enzymes(self, name):
        """A profile with ALT and AST from one source (each ordered on its own, three results each) and then a
        comprehensive metabolic panel from another naming them "ALT (SGPT)" and "AST (SGOT)" (one result each)."""
        pid = self.profile(name)
        self.save(pid, self.previewed(pid, csv(*[[d, t, v, "U/L", r, "", t, ""] for d in ("2026-01-10", "2026-02-10", "2026-04-10")
                                                 for t, v, r in (("ALT", "29", "7 - 56"), ("AST", "25", "10 - 40"))])))
        self.save(pid, self.previewed(pid, csv(["2026-03-02", "Sodium", "140", "mmol/L", "136 - 145", "", self.CMP1695, ""],
                                               ["2026-03-02", "Potassium", "4.2", "mmol/L", "3.5 - 5.1", "", self.CMP1695, ""],
                                               ["2026-03-02", "ALT (SGPT)", "31", "U/L", "7 - 56", "", self.CMP1695, ""],
                                               ["2026-03-02", "AST (SGOT)", "27", "U/L", "10 - 40", "", self.CMP1695, ""])))
        return pid

    def test_alt_and_ast_by_their_other_names_are_the_lists(self):
        """lab-aliases.json knows ALT's and AST's other names (letter case aside), and their LOINC codes"""
        from server.importers import common
        for n in ("ALT (SGPT)", "SGPT", "Alanine aminotransferase", "ALANINE AMINOTRANSFERASE", "alt (sgpt)"):
            self.assertEqual(common.canonical_lab(n), "ALT", n)
        for n in ("AST (SGOT)", "SGOT", "Aspartate aminotransferase", "ASPARTATE AMINOTRANSFERASE"):
            self.assertEqual(common.canonical_lab(n), "AST", n)
        self.assertEqual([common.canonical_lab("Liver enzyme (fictional)", c) for c in ("1742-6", "1920-8")], ["ALT", "AST"])

    def test_alt_and_ast_from_a_panel_and_another_source_are_one_series_each(self):
        """ALT and AST from one source and "ALT (SGPT)" and "AST (SGOT)" from a metabolic panel from another: one ALT
        and one AST in the records as served, every result in it; the panel's result rows keep the names as reported"""
        pid = self.liver_enzymes("One ALT")
        data = self.data(pid)
        names = {s["name"] for s in data["labs"]}
        self.assertFalse({"ALT (SGPT)", "AST (SGOT)"} & names, names)
        self.assertEqual(self.points(pid, "ALT"), [("2026-01-10", 29), ("2026-02-10", 29), ("2026-03-02", 31), ("2026-04-10", 29)])
        self.assertEqual(self.points(pid, "AST"), [("2026-01-10", 25), ("2026-02-10", 25), ("2026-03-02", 27), ("2026-04-10", 25)])
        rows = {r[0] for d in data["details"].values() if isinstance(d, dict) for r in d.get("rows") or [] if isinstance(r, list) and r}
        self.assertTrue({"ALT (SGPT)", "AST (SGOT)"} <= rows, rows)

    def test_a_test_is_under_the_panel_most_of_its_results_came_in(self):
        """the records as served: every series of a test under one panel, the one most of its results came in of those
        that hold another test too: ALT ordered on its own three times (its panel "ALT", only its own) and once in a
        metabolic panel is under the metabolic panel, not Other, whichever import came first; AST too; what's stored
        keeps what each import gave"""
        pid = self.liver_enzymes("ALT's panel")
        got = {(s["name"], s["panel"]) for s in self.data(pid)["labs"] if s["name"] in ("ALT", "AST")}
        self.assertEqual(got, {("ALT", self.CMP1695), ("AST", self.CMP1695)})
        db = dbm.connect()
        try:
            from server import records
            stored = {(s["name"], s["panel"]) for s in records.assemble(db, pid, raw=True)["labs"] if s["name"] in ("ALT", "AST")}
        finally:
            db.close()
        self.assertEqual(stored, {("ALT", "ALT"), ("AST", "AST"), ("ALT", self.CMP1695), ("AST", self.CMP1695)})

    def test_a_panel_spelled_two_ways_is_one_under_its_usual_spelling(self):
        """a panel two reports spell two ways (letter case, spacing) is one panel in the records as served, under the
        spelling most of its results came with"""
        pid = self.profile("Panel spellings")
        self.save(pid, self.previewed(pid, csv(*[[d, t, v, "mmol/L", "", "", "Basic metabolic panel", ""] for d in ("2026-01-05", "2026-02-05")
                                                 for t, v in (("Sodium", "140"), ("Potassium", "4.1"), ("Chloride", "101"))])))
        self.save(pid, self.previewed(pid, csv(["2026-03-05", "Sodium", "139", "mmol/L", "", "", "BASIC  METABOLIC PANEL", ""],
                                               ["2026-03-05", "Potassium", "4.3", "mmol/L", "", "", "BASIC  METABOLIC PANEL", ""])))
        self.assertEqual({s["panel"] for s in self.data(pid)["labs"]}, {"Basic metabolic panel"})

    # ---------------------------------------------------------------- Sanguity's names (#1332)

    def test_each_display_is_one_labs_plain_name(self):
        """lab-aliases.json's "display", Sanguity's name for a lab: text, trimmed, unique (letter case aside), plain
        ASCII (the PDFs are Windows-1252, server/pdfdoc.py), and never another lab's canonical name or spelling (its
        own lab's may be one: "Platelets"); the file's spellings and codes each one lab's, the codes well formed"""
        from server import presets
        with open(os.path.join(ROOT, "lab-aliases.json"), encoding="utf-8") as f:
            text = f.read()
        labs = json.loads(text)["labs"]
        self.assertEqual(json.dumps(json.loads(text), indent=1, ensure_ascii=False) + "\n", text, "the file's own layout")
        self.assertEqual(list(labs), sorted(labs, key=str.lower), "labs sorted, letter case aside")
        spelled = {}
        for c, d in labs.items():
            for a in {x.lower() for x in [c, *d.get("aliases", [])]}:
                self.assertNotIn(a, spelled, f"“{a}” is {spelled.get(a)}'s and {c}'s")
                spelled[a] = c
        codes = [d["loinc"] for d in labs.values() if d.get("loinc")]
        self.assertEqual(sorted(x for x in set(codes) if codes.count(x) > 1), [], "a code two labs have")
        self.assertEqual([x for x in codes if not presets.loinc_ok(x)], [], "a code that isn't one")
        shown = {c: d["display"] for c, d in labs.items() if "display" in d}
        self.assertGreaterEqual(len(shown), 30, "the labs with a name of Sanguity's")
        seen = {}
        for c, s in shown.items():
            self.assertTrue(isinstance(s, str) and s.strip() == s and s and "  " not in s, f"{c}: “{s}”")
            self.assertTrue(s.isascii() and s.isprintable(), f"{c}: “{s}” in plain ASCII")
            s.encode("cp1252")
            self.assertNotEqual(s, c, f"{c}: a display the same as its name")
            self.assertIn(spelled.get(s.lower(), c), (c,), f"{c}: “{s}” is {spelled.get(s.lower())}'s name")
            self.assertNotIn(s.lower(), seen, f"{c} and {seen.get(s.lower())} both “{s}”")
            seen[s.lower()] = c
        self.assertLessEqual({"NRBC", "Hemoglobin", "WBC", "ALT"}, set(labs) - set(shown), "names that read well kept as they are")

    def test_sanguitys_name_for_a_lab(self):
        """common.lab_display: the display of the lab named exactly so, or of "<that name> (<org or unit>)" as an
        importer names a lab in a second unit, its brackets kept; never through a spelling (an alias), one that reads as
        "<lab> (...)" too"""
        from server.importers import common
        cases = {"Platelet Count": "Platelets", "Automated Abs Neutrophil Cnt": "Neutrophils (absolute)",
                 "Total Bilirubin": "Bilirubin (total)", "CKD-EPI eGFR": "eGFR (CKD-EPI)",
                 "Glucose, Blood (Fictional Clinic)": "Glucose (Fictional Clinic)",
                 "Automated Abs Neutrophil Cnt (K/uL)": "Neutrophils (absolute) (K/uL)",   # (a unit's brackets stack)
                 "CMV PCR (log)": "CMV viral load (log)",   # (a lab of its own, never read by its base)
                 "CMV PCR (log) (Fictional Clinic)": "CMV viral load (log) (Fictional Clinic)",
                 "Sodium, Blood (Northfield Clinic (East))": "Sodium (Northfield Clinic (East))",   # (#1334: an org's brackets)
                 "platelet count": None, "Platelets": None, "HGB": None, "Hemoglobin": None, "NRBC": None,
                 "Cholesterol (HDL)": None, "Glucose (CSF)": None, "eGFR (CKD-EPI)": None, "Glucose (External)": None,   # (no lab's base)
                 "LDL Cholesterol (Calculated)": None,   # (a spelling of LDL Cholesterol's, though it reads as "<lab> (...)")
                 "Fictional Marker Q": None, "constructor": None, "": None, None: None, 5: None}
        self.assertEqual({n: common.lab_display(n) for n in cases}, cases)

    def test_a_test_filed_with_the_lists_lab_of_its_name_is_never_a_sure_match(self):   # #1954
        """A profile imported before #1954 has a urine creatinine (2161-8) named "Creatinine" in the blood creatinine's
        chart (2160-0): the series "Creatinine" holds both codes. An import of it now, "Creatinine (LOINC 2161-8)", is
        never offered "Creatinine" as a sure match by that code (the page would fill the box, and the choice would be
        remembered), only as a Maybe; nor by its name, from a series of the lab that holds no code."""
        from server import records
        pid = self.profile("Filed before 1954")
        old = lambda name, code, v: {"name": name, "unit": "mg/dL", "loinc": code, "key": f"loinc:{code}", "panel": "",  # noqa: E731
                                     "pts": [["2025-01-04T09:35:00-06:00", v, None, None, "", str(v), "Spreadsheet"]], "txt": []}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, pid, {"events": [], "details": {}, "labs": [old("Creatinine", "2160-0", 0.9), old("Creatinine", "2161-8", 120)]},
                              "fhir", "fhir")
        finally:
            db.close()
        j = self.previewed(pid, csv(["2026-02-05", "Creatinine", "118", "mg/dL", "", "", "", "2161-8"]))
        e = self.entry(j, "Creatinine (LOINC 2161-8)")
        self.assertEqual([s["name"] for s in e["suggestions"] if s["sure"]], [])
        self.assertIn("Creatinine", [s["name"] for s in e["suggestions"]])
        urine = {"name": "Creatinine (LOINC 2161-8)", "unit": "mg/dL", "loinc": "2161-8"}
        for s, have in ((urine, {"Creatinine": {"unit": "mg/dL", "loinc": {"2160-0", "2161-8"}}}),
                        (urine, {"CREATININE": {"unit": "mg/dL", "loinc": {"2161-8"}}}),
                        # by its name, a name the list doesn't know ("Creat") or one read as reported (#1337)
                        ({**urine, "name": "Creat"}, {"Creatinine": {"unit": "mg/dL", "loinc": set()}}),
                        ({**urine, "name": "CREATININE"}, {"Creatinine": {"unit": "mg/dL", "loinc": {"2161-8"}}})):
            got = labmap.suggest(s, have)
            self.assertEqual([(x["name"], x["sure"]) for x in got], [(next(iter(have)), False)], (s, have))
        # a series of the list's lab of this very code is still a sure match, and so is one of a name the list doesn't know
        self.assertTrue(labmap.suggest({**urine, "loinc": "2160-0"}, {"Creatinine": {"unit": "mg/dL", "loinc": {"2160-0"}}})[0]["sure"])
        self.assertTrue(labmap.suggest(urine, {"Urine Creatinine": {"unit": "mg/dL", "loinc": {"2161-8"}}})[0]["sure"])

    def test_a_name_told_apart_by_its_code_is_never_the_lists_lab(self):   # #1954
        """common.series_name's "<name> (LOINC <code>)", a test the list doesn't list by that code: it's never shown by
        Sanguity's name for the list's lab of its name, nor known as that lab, with a unit's brackets after it too."""
        from server.importers import common
        names = ["Total Bilirubin (LOINC 14631-6)", "Total Bilirubin (LOINC 14631-6) (umol/L)", "Creatinine (LOINC 2161-8)",
                 "Sodium, Blood (LOINC 2955-3)"]
        self.assertEqual([common.lab_display(n) for n in names], [None] * 4)
        self.assertEqual([common._known(n) for n in names], [False] * 4)
        self.assertEqual(common.lab_names(names + ["Total Bilirubin"]), {"Total Bilirubin": "Bilirubin (total)"})

    def test_sanguitys_names_for_a_profiles_labs(self):
        """common.lab_names: {name: Sanguity's name} for a profile's series and its rows' own names, a name dropped
        where it would read as another series' name or Sanguity name (letter case, spacing and punctuation aside), a
        name differing only in letter case sent too, and a row's name taking none away"""
        from server.importers import common
        self.assertEqual(common.lab_names(["Platelet Count", "Hemoglobin", "Fictional Marker Q"]), {"Platelet Count": "Platelets"})
        self.assertEqual(common.lab_names(["Platelet Count", "Platelets"]), {}, "two series kept apart don't read as one")
        self.assertEqual(common.lab_names(["Platelet Count", " PLATELETS "]), {})
        self.assertEqual(common.lab_names(["Hemoglobin", "HGB"]), {}, "a spelling kept as its own series isn't the list's lab")
        self.assertEqual(common.lab_names(["LDL Cholesterol (Calculated)"]), {}, "nor one that reads as \"<lab> (<org>)\"")
        self.assertEqual(common.lab_names(["Glucose, Blood (Fictional Clinic)", "Glucose (Fictional Clinic)", "Sodium, Blood"]),
                         {"Sodium, Blood": "Sodium"})
        self.assertEqual(common.lab_names(["Sodium, Blood"], ["SODIUM", "Sodium", "Chloride, Blood", "Sodium, Blood"]),
                         {"Sodium, Blood": "Sodium", "Chloride, Blood": "Chloride"}, "a report's row is no test of its own")
        self.assertEqual(common.lab_names(["Glucose"], ["Glucose, Blood"]), {}, "a row's name read as a series': as in the records")
        self.assertEqual(common.lab_names([None, 3, "", "  ", "constructor", "Platelet Count", "Platelet Count"]), {"Platelet Count": "Platelets"})
        cased = {"Alkaline Phosphatase": "Alkaline phosphatase", "Antithrombin Activity": "Antithrombin activity", "D-Dimer": "D-dimer",
                 "HDL Cholesterol": "HDL cholesterol", "LDL Cholesterol": "LDL cholesterol", "Non-HDL Cholesterol": "Non-HDL cholesterol",
                 "LDL Cholesterol (Fictional Lab)": "LDL cholesterol (Fictional Lab)"}
        self.assertEqual(common.lab_names(cased), cased, "a name Sanguity's differs from in letter case only")
        self.assertEqual(common.lab_names(["D-Dimer"]), {"D-Dimer": "D-dimer"})
        self.assertEqual(common.lab_names(["LDL Cholesterol", "LDL cholesterol"]), {}, "two series named alike: each as in the records")
        self.assertEqual(common.lab_names(["Neutrophils %"]), {"Neutrophils %": "Neutrophils (%)"})
        self.assertEqual(common.lab_names(["Neutrophils %", "Neutrophils%"]), {}, "punctuation aside, they read as one")
        self.assertEqual(common.lab_names(["Glucose, Blood", "Glucose."]), {})
        self.assertEqual(common.lab_names(["Sodium, Blood (Fictional Clinic)"], ["Sodium, Blood (FICTIONAL CLINIC)"]),
                         {"Sodium, Blood (Fictional Clinic)": "Sodium (Fictional Clinic)"}, "a row's name never takes a series' away")

    def test_the_name_a_lab_is_shown_by(self):
        """common.display_name, the order of choice the page's util-app.js labNameShown has: the user's name (blank or not
        text: none; the same as the name: the name in the records), then Sanguity's unless it reads as a name the user
        gave another lab, then the name"""
        from server.importers import common
        built = {"Platelet Count": "Platelets", "Glucose, Blood": "Glucose"}
        cases = [("Platelet Count", None, built, "Platelets"), ("Platelet Count", {}, None, "Platelet Count"),
                 ("Platelet Count", {"Platelet Count": "Thrombocytes"}, built, "Thrombocytes"),
                 ("Platelet Count", {"Platelet Count": "  "}, built, "Platelets"),
                 ("Platelet Count", {"Platelet Count": 5}, built, "Platelets"),
                 ("Platelet Count", {"Platelet Count": "Platelet Count"}, built, "Platelet Count"),
                 ("Glucose, Blood", {"Fictional Sugar": "GLUCOSE."}, built, "Glucose, Blood"),
                 ("Glucose, Blood", {"Fictional Sugar": "Glucose meter"}, built, "Glucose"),
                 ("Glucose, Blood", ["not", "a", "map"], built, "Glucose"),
                 ("constructor", {}, {}, "constructor"), ("Fictional Marker Q", {"Fictional Marker Q": "Marker Q"}, built, "Marker Q")]
        self.assertEqual([common.display_name(n, k, b) for n, k, b, _ in cases], [w for *_, w in cases])
        self.assertEqual([common.renamed("Platelet Count", k) for k in ({"Platelet Count": "Thrombocytes"}, {"Platelet Count": "Platelet Count"},
                                                                         {"Platelet Count": ""}, None, {"Platelet Count": "platelet count"},
                                                                         {"Platelet Count": "PLATELET-COUNT"})],
                         [True, False, False, False, False, False], "a name that reads as the records' (looseSame) is no rename")
        # (#1335) blank as the page has it (util-app.js ownText, String.trim), not as str.strip does: "﻿" alone is no
        # name, "\x1f" is one (settings refuses both)
        self.assertEqual([common.display_name("Platelet Count", {"Platelet Count": v}, built) for v in ("﻿", " 　﻿", "\x1f")],
                         ["Platelets", "Platelets", "\x1f"])
        self.assertEqual([common.renamed("Platelet Count", {"Platelet Count": v}) for v in ("﻿", " ", "\x1f")], [False, False, True])
        self.assertEqual(common.display_name("Glucose, Blood", {"Fictional Sugar": "﻿"}, {"Glucose, Blood": "﻿"}), "Glucose, Blood",
                         "Sanguity's name blank as the page has it is none either")
        # (#1335) nor is one that reads as Sanguity's name for the lab: the six default names ("Platelet Count":
        # "Platelets") are no rename. Sanguity's name is the records' labNames' (shown), which lab_names' guard may have
        # left out (then the default name is a rename: two series both read "Platelets"); with no records at hand
        # (shown None), sanguity_name's
        self.assertEqual([common.renamed(n, k, built) for n, k in (
            ("Platelet Count", {"Platelet Count": "Platelets"}), ("Platelet Count", {"Platelet Count": "PLATELETS."}),
            ("Platelet Count", {"Platelet Count": "Thrombocytes"}), ("Glucose, Blood", {"Glucose, Blood": "glucose"}),
            ("Fictional Marker Q", {"Fictional Marker Q": "Platelets"}), ("constructor", {"constructor": "Platelets"}))],
            [False, False, True, False, True, True], "the records' labNames given")
        self.assertEqual([common.renamed("Platelet Count", {"Platelet Count": "Platelets"}, x) for x in ({}, {"Platelet Count": "﻿"}, None, [])],
                         [True, True, False, True], "Sanguity's name left out of the records' labNames, or none given")
        self.assertEqual([common.renamed(n, {n: v}) for n, v in (("SPECIMEN TYPE:", "Specimen type"), ("SPECIMEN TYPE:", "Sample"),
                                                                 ("Automated Abs Neutrophil Cnt", "Neutrophils (absolute)"))],
                         [False, True, False], "no records at hand: lab-aliases.json's display, or the tidied name")

    def test_the_records_carry_sanguitys_names(self):
        """the records the page reads have "labNames" (records._assemble), worked out from their labs (a watch's metrics
        and a visit's Vitals aside) and their result rows' names, a study's as well as a lab result's (the drawer lists
        both), never stored from an import; an export's records as imported have none"""
        from server import records
        t = "2026-01-05T09:00:00-05:00"
        pt = lambda v: [[t, v, None, None, "", str(v)]]
        pid = self.profile("Sanguity's names")
        data = {"events": [{"id": 1, "t": t, "k": "labitem", "title": "Fictional panel"}, {"id": 2, "t": t, "k": "study", "title": "Fictional study"}],
                "details": {"1": {"type": "result", "rows": [["PLATELETS", "250", "K/uL"], ["Chloride, Blood", "101", "mmol/L"]]},
                            "2": {"type": "result", "rows": [["Total Bilirubin", "0.8", "mg/dL"]]}},
                "labs": [{"name": "Platelet Count", "unit": "K/uL", "pts": pt(250)}, {"name": "HGB", "unit": "g/dL", "pts": pt(13.1)},
                         {"name": "Hemoglobin", "unit": "g/dL", "pts": pt(13.4)},
                         {"name": "Sodium, Blood (Fictional Clinic)", "unit": "mEq/L", "pts": pt(140)},
                         {"name": "Total Protein", "unit": "g/dL", "panel": "Vitals", "pts": pt(7)},
                         {"name": "Total Cholesterol", "unit": "mg/dL", "watch": True, "pts": pt(180)}],
                "costs": [], "labNames": {"Platelet Count": "FORGED name"}}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, pid, data, "dataset")
            raw = records.assemble(db, pid, raw=True)
        finally:
            db.close()
        self.assertIn("labNames", records.SERVED)
        self.assertNotIn("labNames", raw, "never stored, never exported")
        got = self.data(pid)["labNames"]
        self.assertEqual(got, {"Platelet Count": "Platelets", "Sodium, Blood (Fictional Clinic)": "Sodium (Fictional Clinic)",
                               "Chloride, Blood": "Chloride", "Total Bilirubin": "Bilirubin (total)"})
        # a result's details "series" holding something other than a name (an uploaded data.json's: a list, a map) is
        # read as no series, never hashed: the records are still put together
        for odd in ([{"x": 1}], [["x"]], [None, {"x": 1}], "Platelet Count"):
            with self.subTest(series=odd):
                body = {"labs": [{"name": "Fictional Marker Q", "unit": "U", "pts": pt(7)}],
                        "events": [{"id": 1, "t": t, "k": "labitem"}],
                        "details": {"1": {"type": "result", "rows": [["FICTIONAL ASSAY", "5", "U"], ["Total Protein", "7", "g/dL"]], "series": odd}}}
                self.assertEqual(records._lab_names(body), {"FICTIONAL ASSAY": "Fictional assay", "Total Protein": "Protein (total)"})

    # ---------------------------------------------------------------- names the list doesn't know, tidied (#1334)

    TIDY = os.path.join(ROOT, "tests", "fixtures", "lab-name-tidy.json")

    def test_panel_names_read_as_the_page_reads_them(self):
        """common.panel_name, the port of util-app.js panelName the tidy rules recase by: the #451 and #458 vectors the
        page's panelName is held to too (browser_check), so the two never drift"""
        from server.importers import common
        with open(self.TIDY, encoding="utf-8") as f:
            vectors = json.load(f)["panel_name"]
        self.assertEqual((len(vectors["451"]), len(vectors["458"])), (12, 62))
        for k, names in vectors.items():
            got = {n: common.panel_name(n) for n in names}
            self.assertEqual({n: g for n, g in got.items() if g != names[n]}, {}, f"#{k}'s names")
        with open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8") as f:
            js = f.read()
        words = re.search(r'const LAB_WORDS = new Set\(\(((?:"[^"]*"\s*\+?\s*)+)\)\.split', js).group(1)
        self.assertEqual(set("".join(re.findall(r'"([^"]*)"', words)).split(" ")), set(common.LAB_WORDS), "util-app.js LAB_WORDS, ported")
        wordy = re.search(r"const labWordy = w => /\^(.*?)/\.test\(w\)\s*&& !/(.*?)\$/\.test\(w\)", js)
        self.assertEqual((wordy.group(1), wordy.group(2) + r"\Z"), (common._WORDY.pattern, common._HARD_END.pattern), "util-app.js labWordy, ported")

    def test_a_name_the_list_doesnt_know_is_tidied(self):
        """common.tidy_lab_name over the shared vectors: what each becomes (a trailing ":" or " -", ", Auto" after % or
        Absolute, one qualifier bracketed, capitals as panel names are; never a trailing "(...)", "Abs", a name outside
        ASCII), tidied again the same, no control character, plain ASCII from plain ASCII; and, where the vector says,
        the name lab_names shows beside the others"""
        from server.importers import common
        with open(self.TIDY, encoding="utf-8") as f:
            vectors = json.load(f)["tidy"]
        self.assertGreaterEqual(len(vectors), 60)
        for v in vectors:
            with self.subTest(name=v["name"]):
                t = common.tidy_lab_name(v["name"])
                self.assertEqual(t, v["tidy"], v["why"])
                self.assertEqual(common.tidy_lab_name(t), t, "tidied again, the same")
                self.assertTrue(t.isprintable(), "no control character")
                if v["name"].isascii():
                    self.assertTrue(t.isascii())
                    t.encode("cp1252")
                if "shown" in v:
                    got = common.lab_names([v["name"], *v.get("beside", [])])
                    self.assertEqual(got.get(v["name"], v["name"]), v["shown"], v["why"])
        names = {v["name"] for v in vectors}
        for must in ("TPO Abs", "DAT Auto Control", "Uric Acid UA", "WBC (NORTHFIELD GENERAL HOSPITAL)", "Glucose, Blood (a source)"):
            self.assertIn(must, names, "a name that must stay as it is")
            self.assertEqual(common.tidy_lab_name(must), must)
        self.assertEqual([common.tidy_lab_name(x) for x in ("", "   ", "\t:\n")], ["", "", ":"])

    def test_a_tidied_name_never_reads_as_another(self):
        """lab_names' guard over the tidy rules' names: one is dropped when it reads as any name, spelling or display in
        lab-aliases.json, another series' name, another series' Sanguity name or another tidied name (every one of a
        clash), letter case, spacing and punctuation aside; a spacing-only change is never sent; a row's tidied name
        takes no series' away; the list's own names have its displays only. sanguity_name (what settings.rename keeps
        {name: name} for) has the tidied name whatever the profile charts"""
        from server.importers import common
        ln = common.lab_names
        self.assertEqual(ln(["SPECIMEN TYPE:", "Fictional Marker Q"]), {"SPECIMEN TYPE:": "Specimen type"})
        self.assertEqual(ln(["Lymphocytes Absolute, Auto"]), {}, "a display of the list's")
        self.assertEqual(ln(["Neutrophils Absolute, Auto"]), {}, "a spelling of the list's")
        self.assertEqual(ln(["GLUCOSE:"]), {}, "a spelling of the list's, punctuation aside")
        self.assertEqual(ln(["Fictional Marker Q:", "Fictional Marker Q"]), {}, "another series' name")
        self.assertEqual(ln(["Alpha Blasts, Absolute", "Alpha Blasts Absolute"]), {}, "two tidied alike: both as recorded")
        self.assertEqual(ln(["Alpha Blasts Absolute", "Alpha Blasts, Absolute"]), {}, "whichever came first")
        self.assertEqual(ln(["Fictional Platelets:", "Platelet Count", "Platelets"]), {"Fictional Platelets:": "Fictional Platelets"})
        self.assertEqual(ln(["PLATELETS:", "Platelet Count"]), {}, "a spelling, and Platelet Count's Sanguity name")
        self.assertEqual(ln(["Fictional  Marker Q"]), {}, "spacing only")
        self.assertEqual(ln(["Fictional Marker Q"], ["FICTIONAL MARKER Q:", "Fictional Assay R:"]),
                         {"Fictional Assay R:": "Fictional Assay R"}, "a row's name read as a series': as in the records")
        self.assertEqual(ln(["Fictional Assay R:"], ["Fictional Assay R"]), {"Fictional Assay R:": "Fictional Assay R"},
                         "a row's name never takes a series' away")
        self.assertEqual(ln(["Eosinophils %", "Bands Relative"]), {"Eosinophils %": "Eosinophils (%)", "Bands Relative": "Band neutrophils (%)"})
        self.assertEqual(ln(["Basophils %", "Basophils %, Auto"]), {"Basophils %": "Basophils (%)"},
                         "a tidied name never shown takes no name away")
        self.assertEqual(ln(["TSH", "TSH (NORTHFIELD CLINIC (EAST CAMPUS))"]), {}, "the list's lab, its org's brackets and all")
        self.assertTrue(common._known("TSH (NORTHFIELD CLINIC (EAST CAMPUS))"))
        # a name reserved for a series that isn't a lab (a visit's Vitals, a watch's metric) takes a Sanguity name away as
        # a series' name does, and has none of its own
        self.assertEqual(ln(["TEMPERATURE", "HEIGHT", "Platelet Count", "FICTIONAL ASSAY R:"], reserved=["Temperature", "Height", "Fictional Marker Q"]),
                         {"Platelet Count": "Platelets", "FICTIONAL ASSAY R:": "Fictional assay R"})
        self.assertEqual(ln(["TEMPERATURE", "HEIGHT"]), {"TEMPERATURE": "Temperature", "HEIGHT": "Height"}, "nothing reserved")
        self.assertEqual(ln(["Platelet Count"], reserved=["platelets", None, 5, " "]), {}, "letter case aside")
        self.assertEqual(ln(["Temperature"], reserved={"Temperature"}), {}, "a lab's own name reserved too: no name either way")
        self.assertEqual({n: common.sanguity_name(n) for n in ("SPECIMEN TYPE:", "Zymophils %, Auto", "Specimen  Type", "HGB",
                                                              "ALBUMIN", "Platelet Count", "TPO Abs", None)},
                         {"SPECIMEN TYPE:": "Specimen type", "Zymophils %, Auto": "Zymophils (%)", "Specimen  Type": None,
                          "HGB": None, "ALBUMIN": None, "Platelet Count": "Platelets", "TPO Abs": None, None: None})

    def test_the_records_carry_tidied_names(self):
        """the records' "labNames" have the tidied names of the labs and rows the list doesn't know, under the guard;
        a watch's metrics and a visit's Vitals are never tidied"""
        t = "2026-01-05T09:00:00-05:00"
        pt = lambda v: [[t, v, None, None, "", str(v)]]
        pid = self.profile("Tidied names")
        data = {"events": [{"id": 1, "t": t, "k": "labitem", "title": "Fictional panel"}, {"id": 2, "t": t, "k": "vital", "title": "Vitals"}],
                "details": {"1": {"type": "result", "rows": [["FICTIONAL ASSAY R:", "4", "U/L"], ["SPECIMEN TYPE:", "Serum", ""]]},
                            # a Vitals row reported under another name than its series' (the series' a name the tidy
                            # rules would change too): neither tidied
                            "2": {"type": "result", "rows": [["PULSE RATE:", "70", "bpm"]], "series": ["FICTIONAL PULSE:"]}},
                "labs": [{"name": "FICTIONAL ASSAY R:", "unit": "U/L", "pts": pt(4)},
                         {"name": "Alpha Blasts, Absolute", "unit": "K/uL", "pts": pt(0)}, {"name": "Alpha Blasts Absolute", "unit": "K/uL", "pts": pt(0)},
                         {"name": "FICTIONAL PULSE:", "unit": "bpm", "panel": "Vitals", "pts": pt(70)},
                         {"name": "RESTING HEART RATE:", "unit": "bpm", "watch": True, "pts": pt(60)}],
                "costs": []}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                from server import records
                records.store(db, pid, data, "dataset")
        finally:
            db.close()
        self.assertEqual(self.data(pid)["labNames"], {"FICTIONAL ASSAY R:": "Fictional assay R", "SPECIMEN TYPE:": "Specimen type"})


    def test_no_lab_is_shown_by_a_vitals_or_watch_series_name(self):
        """(#1334) a lab tidied to a visit's Vitals series' name ("HEIGHT" from a creatinine clearance report beside a
        visit's "Height"), or to a name the page charts a watch's metric by ("HEART RATE" beside "Heart rate"), keeps its
        own: two series never read as one. records.watch_charts has every name a watch summary can give (the
        receiver's, watch/receiver.py, and the Apple Health importer's) and the page's own (store.js), and no lab's
        display is one"""
        from server import records
        from server.importers import common
        t = "2026-01-05T09:00:00-05:00"
        pt = lambda v: [[t, v, None, None, "", str(v)]]
        body = {"labs": [{"name": "Height", "unit": "in", "panel": "Vitals", "pts": pt(66)}, {"name": "HEIGHT", "unit": "in", "pts": pt(66)},
                         {"name": "Temperature", "unit": "F", "panel": "Vitals", "pts": pt(98.6)},
                         {"name": "TEMPERATURE", "unit": "F", "panel": "Fictional blood gas", "pts": pt(98.6)},
                         {"name": "Fictional Weight", "unit": "lb", "watch": True, "pts": pt(150)}, {"name": "FICTIONAL WEIGHT", "unit": "lb", "pts": pt(150)},
                         {"name": "HEART RATE", "unit": "bpm", "pts": pt(60)}, {"name": "SPECIMEN TYPE:", "unit": "", "pts": pt(1)}],
                "events": [], "details": {}}
        self.assertEqual(records._lab_names(body), {"SPECIMEN TYPE:": "Specimen type"})
        with open(os.path.join(ROOT, "watch", "receiver.py"), encoding="utf-8") as f:
            receiver = re.search(r"\n        META = \{(.*?)\n        \}", f.read(), re.S).group(1)
        said = set(re.findall(r'\("([^"]+)"(?: if \w+ else "([^"]+)")?, "[^"]*", "[^"]*"\)', receiver))
        self.assertGreater(len(said), 15)
        self.assertLessEqual({n for pair in said for n in pair if n}, records.watch_charts(), "watch/receiver.py's names")
        with open(os.path.join(ROOT, "www", "js", "store.js"), encoding="utf-8") as f:
            own = set(re.findall(r'\{name: "([^"]+)", key: "\w+"', f.read()))
        self.assertEqual(own, set(records.WATCH_PAGE), "the page's own names for a watch's charts")
        self.assertEqual([d for d in common._displays().values() if common._loose(d) in {common._loose(w) for w in records.watch_charts()}], [])

    def test_unit_keep_review(self):
        pid = self.profile("Keep review")
        db = dbm.connect()
        try:
            rev = labmap.rev(db)
            data = {"labs": [{"name": "Hemoglobin (g/L)", "unit": "g/L", "pts": []}, {"name": "X", "unit": "", "pts": []}]}
            who = {"id": self.uids["robin"], "username": "robin"}
            with dbm.transaction(db):
                from server import records
                iid = records.store(db, pid, {"events": [], "details": {}, "labs": [], "costs": []}, "upload")
                n = labmap.keep_review(db, pid, "csv-labs", data, {"s:0": "Hemoglobin", "s:1": None, "s:9": "Y", "q": "Z"}, who, import_id=iid)
            self.assertEqual(n, 2)
            self.assertEqual(labmap.rev(db), rev + 1)
            rows = self.own(pid)
            self.assertEqual({(r["name"], r["unit"], r["target"]) for r in rows},
                             {("Hemoglobin (g/L)", "g/L", "Hemoglobin"), ("X", "", None)})
            self.assertFalse(any(r.get("check") for r in rows))
            self.assertEqual([r[0] for r in db.execute("SELECT import_id FROM labmaps WHERE profile_id=?", (pid,))], [iid, iid])
            with dbm.transaction(db):
                again = labmap.keep_review(db, pid, "csv-labs", data, {"s:0": "Other"}, who, import_id=iid)
            self.assertEqual(again, 0)
            self.assertEqual(labmap.rev(db), rev + 1)
            self.assertEqual(next(r["target"] for r in self.own(pid) if r["name"] == "Hemoglobin (g/L)"), "Hemoglobin")
        finally:
            db.close()

    def test_unit_rules(self):
        from server import unitreview
        for name, unit, want in (("Hemoglobin (g/L)", "g/L", "Hemoglobin"), ("Hemoglobin (g/l)", "g/L", "Hemoglobin"),
                                 ("Lipase (units/L) ", "units/L", "Lipase"), ("WBC (10*3/uL)", "10*3/uL", "WBC"),
                                 ("Iron (µg/dL)", "μg/dL", "Iron"), ("X (mg / dL)", "mg/dL", "X"),
                                 ("X (mg/dL (calc))", "mg/dL (calc)", "X"), ("X (mg/dl(calc))", "mg/dL (calc)", "X"),
                                 ("X (mL/min/(1.73_m2))", "mL/min/(1.73_m2)", "X"), ("X (m[IU]/L)", "m[IU]/L", "X"),
                                 ("A (b) (c)", "c", "A (b)"), ("A (Free) (pg/mL)", "pg/mL", "A (Free)"),
                                 # (review of 2026-12-21, C1) a bracket that isn't the series' own unit names another test
                                 ("Glucose, Blood (Other Clinic)", "mmol/L", None), ("Testosterone (Free)", "pg/mL", None),
                                 ("Hemoglobin (g/L)", "g/dL", None), ("X (pg/mL, free)", "pg/mL", None), ("X (free pg/mL)", "pg/mL", None),
                                 ("X (no unit)", "", None), ("X (ratio)", "", None), ("X ()", "", None),
                                 ("Hemoglobin", "g/L", None), ("(x)", "x", None), (" (x)", "x", None)):
            with self.subTest(name=name, unit=unit):
                self.assertEqual(unitreview._split_base(name, unit), want)
        self.assertEqual(unitreview.offers({"exact": True}), ("together", "apart"))
        self.assertEqual(unitreview.offers({"exact": False, "may_alias": True, "targets": [{"name": "T"}]}), ("apart", "alias", "other"))
        self.assertEqual(unitreview.offers({}), ("apart",))
        asked = [{"ref": "u:1", "exact": False, "may_alias": False, "targets": [{"name": "Vitamin B1", "unit": "nmol/L"}]}]
        self.assertEqual(unitreview.check_sent(asked, {"u:1": {"choice": "other", "target": " Vitamin  B1 "}, "u:9": {"choice": "apart"}}),
                         {"u:1": {"choice": "other", "target": "Vitamin B1"}})
        from server import unitchoices
        for sent, msg in (({"u:1": {"choice": "alias"}}, unitchoices.NOT_OFFERED),
                          ({"u:1": {"choice": "together"}}, unitchoices.NOT_OFFERED),
                          ({"u:1": {"choice": "other", "target": "Nothing (fictional)"}}, unitchoices.NO_TARGET),
                          ({"u:1": {"choice": "other"}}, unitchoices.NO_TARGET)):
            with self.subTest(sent=sent), self.assertRaises(unitreview.NotOffered) as ctx:
                unitreview.check_sent(asked, sent)
            self.assertEqual(str(ctx.exception), msg)
        # Ruling 5's table
        q = lambda ref, kind, exact=False, may_alias=False, targets=(): {
            "ref": ref, "of": [2], "kind": kind, "test": "B", "name": "B (u)", "unit": "u", "to_unit": "t",
            "loinc": None, "n": 1, "exact": exact, "may_alias": may_alias, "targets": list(targets), "apart": "B (u)"}
        tgt = [{"name": "T", "unit": "u"}]
        cases = (
            (q("u:0", "chart"), {"u:0": {"choice": "apart"}}, ({}, {}, [("B", None, "u", "apart", "t")], 1)),
            (q("u:0", "chart", may_alias=True), {"u:0": {"choice": "alias"}}, ({}, {}, [("B", None, "u", "alias", "t")], 1)),
            (q("u:0", "chart", targets=tgt), {"u:0": {"choice": "other", "target": "T"}}, ({"s:2": "T"}, {"s:2": "T"}, [], 1)),
            (q("u:0", "split", exact=True), {"u:0": {"choice": "together"}}, ({"s:2": "B"}, {"s:2": "B"}, [], 1)),
            (q("u:0", "split", exact=True), {"u:0": {"choice": "apart"}}, ({}, {"s:2": None}, [], 1)),
            (q("u:0", "split", may_alias=True), {"u:0": {"choice": "alias"}}, ({"s:2": "B"}, {"s:2": "B"}, [("B", None, "u", "alias", "t")], 1)),
            (q("u:0", "split", targets=tgt), {"u:0": {"choice": "other", "target": "T"}}, ({"s:2": "T"}, {"s:2": "T"}, [], 1)),
            (q("u:0", "chart"), {"u:0": {"choice": "alias"}}, ({}, {}, [], 0)),
        )
        for item, sent, want in cases:
            with self.subTest(kind=item["kind"], sent=sent):
                got = unitreview.choices({"asked": [item]}, sent)
                self.assertEqual((got["rename"], got["keep"], got["unit"], got["n"]), want)

    VITD = "Vitamin D, 25-OH"

    def vitd_csv(self, *rows, extra=""):
        body = "".join(f'{d},"{self.VITD}",{v},{u},,,,1989-3\n' for d, v, u in rows) + extra
        return {"labs.csv": HEAD + body}

    def with_vitd(self, name):
        pid = self.profile(name)
        j = self.previewed(pid, {"labs.csv": HEAD + f'2025-03-04,"{self.VITD}",30,ng/mL,,,,1989-3\n'
                                 '2025-03-04,Vitamin B1,120,nmol/L,,,,\n'})
        self.save(pid, j)
        return pid

    def test_unit_question_at_the_review(self):
        pid = self.with_vitd("Unit review ask")
        j = self.previewed(pid, self.vitd_csv(("2025-06-02", "75", "nmol/L"), ("2025-09-01", "80", "nmol/L"),
                                              extra="2025-06-02,Folate (fictional),9,nmol/L,,,,\n"))
        self.assertEqual(j["units"], [{"ref": "u:0", "kind": "chart", "test": self.VITD, "name": self.VITD,
                                       "unit": "nmol/L", "to_unit": "ng/mL", "loinc": "1989-3", "n": 2,
                                       "exact": False, "sure": False, "may_alias": False,
                                       "targets": [{"name": "Folate (fictional)", "unit": "nmol/L"}, {"name": "Vitamin B1", "unit": "nmol/L"}],
                                       "apart": "Vitamin D, 25-OH (nmol/L)"}])
        self.assertEqual([e["name"] for e in j["labs"]], ["Folate (fictional)"])
        self.assertEqual(self.previewed(pid, self.vitd_csv(("2025-06-02", "30", "ug/L")))["units"], [])
        self.assertEqual(self.previewed(pid, self.vitd_csv(("2025-06-02", "30", "ng/mL")))["units"], [])

    def test_unit_left_unchosen_waits(self):
        pid = self.with_vitd("Unit left")
        j = self.previewed(pid, self.vitd_csv(("2025-06-02", "75", "nmol/L")))
        done = self.save(pid, j)
        self.assertEqual(sorted(s["name"] for s in self.data(pid)["labs"]), ["Vitamin B1", self.VITD, "Vitamin D, 25-OH (nmol/L)"])
        items = self.robin.get(f"/api/profiles/{pid}/look").json()["units"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["test"], self.VITD)
        self.assertEqual(items[0]["imports"][0]["id"], done["import_id"])
        self.assertIsNone(done.get("unit_choices"))
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        finally:
            db.close()

    def test_unit_kept_apart_at_the_review(self):
        pid = self.with_vitd("Unit apart")
        j = self.previewed(pid, self.vitd_csv(("2025-06-02", "75", "nmol/L")))
        done = self.save(pid, j, units={"u:0": {"choice": "apart"}})
        db = dbm.connect()
        try:
            rows = db.execute("SELECT id, import_id, used FROM unit_choices WHERE profile_id=?", (pid,)).fetchall()
            self.assertEqual(len(rows), 1)
            cid, imp_id, used_at = rows[0]
            self.assertEqual((imp_id, used_at), (done["import_id"], 0))
            raw_units = db.execute("SELECT units FROM jobs WHERE id=?", (j["id"],)).fetchone()[0]
            self.assertTrue(raw_units.startswith(crypto.FIELD), raw_units)
            self.assertNotIn("apart", raw_units)
            self.assertEqual(json.loads(crypto.dec(raw_units)), {"u:0": {"choice": "apart"}})
            self.assertEqual(self.robin.get(f"/api/profiles/{pid}/look").json()["units"], [])
            s = next(x for x in self.data(pid)["labs"] if x["name"] == "Vitamin D, 25-OH (nmol/L)")
            self.assertEqual(s["unitAsk"]["chosen"], "apart")
            self.assertEqual(done["unit_choices"], 1)
            det = db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='import' ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
            self.assertEqual(json.loads(crypto.dec(det))["units"], 1)
            j2 = self.previewed(pid, self.vitd_csv(("2025-12-01", "70", "nmol/L")))
            self.assertEqual(j2["units"], [])
            self.save(pid, j2)
            self.assertGreater(db.execute("SELECT used FROM unit_choices WHERE id=?", (cid,)).fetchone()[0], 0)
            r = self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE id=?", (cid,)).fetchone()[0], 1)
        finally:
            db.close()

    def test_unit_undo_forgets_a_review_choice(self):
        pid = self.with_vitd("Unit undo")
        files = self.vitd_csv(("2025-06-02", "75", "nmol/L"))
        j = self.previewed(pid, files)
        done = self.save(pid, j, units={"u:0": {"choice": "apart"}})
        r = self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        finally:
            db.close()
        self.assertEqual(len(self.previewed(pid, files)["units"]), 1)

    def test_unit_same_unit_at_the_review(self):
        pid = self.profile("Unit alias")
        self.save(pid, self.previewed(pid, {"labs.csv": HEAD + "2025-03-04,Lipase,40,U/L,,,,\n"}))
        j = self.previewed(pid, {"labs.csv": HEAD + "2025-06-02,Lipase,42,units/L,,,,\n"})
        self.assertTrue(j["units"][0]["may_alias"])
        self.save(pid, j, units={"u:0": {"choice": "alias"}})
        s = next(x for x in self.data(pid)["labs"] if x["unit"] == "units/L")
        self.assertEqual((s["name"], s["unitAlias"], s["join"]), ("Lipase", "U/L", ["U/L", 1.0]))
        db = dbm.connect()
        try:
            (val,) = db.execute("SELECT value FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()
            v = json.loads(crypto.dec(val))
            self.assertEqual((v["choice"], v["to_unit"]), ("alias", "U/L"))
        finally:
            db.close()

    def test_unit_another_test_at_the_review(self):
        pid = self.with_vitd("Unit other")
        files = self.vitd_csv(("2025-06-02", "75", "nmol/L"), ("2025-09-01", "80", "nmol/L"))
        j = self.previewed(pid, files)
        done = self.save(pid, j, units={"u:0": {"choice": "other", "target": "Vitamin B1"}})
        self.assertEqual(self.points(pid, "Vitamin B1"), [("2025-03-04", 120.0), ("2025-06-02", 75.0), ("2025-09-01", 80.0)])
        self.assertFalse(any("(nmol/L)" in s["name"] for s in self.data(pid)["labs"]))
        rows = self.own(pid)
        self.assertEqual({(r["name"], r["unit"], r["target"]) for r in rows}, {(self.VITD, "nmol/L", "Vitamin B1")})
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT import_id FROM labmaps WHERE profile_id=?", (pid,)).fetchone()[0], done["import_id"])
        finally:
            db.close()
        j2 = self.previewed(pid, self.vitd_csv(("2025-10-02", "85", "nmol/L")))
        self.assertEqual(j2["units"], [])
        self.assertEqual(self.entry(j2, self.VITD)["before"], {"target": "Vitamin B1"})
        r = self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.own(pid), [])

    def test_unit_refusals(self):
        from server import unitchoices
        pid = self.with_vitd("Unit refuse")
        j = self.previewed(pid, self.vitd_csv(("2025-06-02", "75", "nmol/L")))
        url = f"/api/profiles/{pid}/jobs/{j['id']}/confirm"
        for body, status, msg in (
            ({"u:0": {"choice": "alias"}}, 400, unitchoices.NOT_OFFERED),
            ({"u:0": {"choice": "together"}}, 400, unitchoices.NOT_OFFERED),
            ({"u:0": {"choice": "other", "target": "Nothing (fictional)"}}, 400, unitchoices.NO_TARGET),
            ({"u:0": {"choice": "other"}}, 400, unitchoices.NO_TARGET),
            ({"u:0": {"choice": "maybe"}}, 422, None),
        ):
            with self.subTest(body=body):
                r = self.robin.post(url, json={"keep": [], "labs": {}, "units": body}, headers=H)
                self.assertEqual(r.status_code, status, r.text)
                if msg:
                    self.assertEqual(r.json()["detail"], msg)
                self.assertEqual(self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()["state"], "preview")
        self.save(pid, j, units={"u:7": {"choice": "apart"}})
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        finally:
            db.close()

    def test_unit_split_charted_together(self):
        pid = self.profile("Unit split together")
        hb = HEAD + "2025-06-02,Hemoglobin,13.1,g/dL,,,,\n2025-09-01,Hemoglobin,13.4,g/dL,,,,\n2025-09-02,Hemoglobin,131,g/L,,,,\n"
        j = self.previewed(pid, {"labs.csv": hb})
        self.assertEqual(j["units"], [{"ref": "u:1", "kind": "split", "test": "Hemoglobin", "name": "Hemoglobin (g/l)",
                                       "unit": "g/L", "to_unit": "g/dL", "loinc": None, "n": 1, "exact": True, "sure": True,
                                       "may_alias": False, "targets": [], "apart": "Hemoglobin (g/l)"}])
        # (before needs-a-look 5, "Hemoglobin (g/l)" was listed in j["labs"] to match)
        self.assertNotIn("Hemoglobin (g/l)", [e["name"] for e in j["labs"]])
        self.save(pid, j, units={"u:1": {"choice": "together"}})
        self.assertEqual(len(self.points(pid, "Hemoglobin")), 3)
        gl = next(s for s in self.data(pid)["labs"] if s["unit"] == "g/L")
        self.assertEqual((gl["key"], gl["reported"], gl["join"]), ("csv:hemoglobin (g/l)|g/L", "Hemoglobin (g/l)", ["g/dL", 0.1]))
        self.assertEqual({(r["name"], r["unit"], r["target"]) for r in self.own(pid)}, {("Hemoglobin (g/l)", "g/L", "Hemoglobin")})
        j2 = self.previewed(pid, {"labs.csv": hb + "2025-10-02,Hemoglobin,135,g/L,,,,\n"})
        self.assertEqual(j2["units"], [])
        self.assertEqual(self.entry(j2, "Hemoglobin (g/l)")["before"], {"target": "Hemoglobin"})

    def test_unit_split_kept_apart_or_left(self):
        hb = HEAD + "2025-06-02,Hemoglobin,13.1,g/dL,,,,\n2025-09-01,Hemoglobin,13.4,g/dL,,,,\n2025-09-02,Hemoglobin,131,g/L,,,,\n"
        pid = self.profile("Unit split apart")
        j = self.previewed(pid, {"labs.csv": hb})
        self.save(pid, j, units={"u:1": {"choice": "apart"}})
        self.assertEqual(sorted(s["name"] for s in self.data(pid)["labs"]), ["Hemoglobin", "Hemoglobin (g/l)"])
        self.assertFalse(any("join" in s for s in self.data(pid)["labs"]))
        self.assertEqual({(r["name"], r["unit"], r["target"]) for r in self.own(pid)}, {("Hemoglobin (g/l)", "g/L", None)})
        self.assertEqual(self.previewed(pid, {"labs.csv": hb})["units"], [])
        pid2 = self.profile("Unit split left")
        self.save(pid2, self.previewed(pid2, {"labs.csv": hb}))
        self.assertEqual(self.own(pid2), [])
        self.assertEqual(self.robin.get(f"/api/profiles/{pid2}/look").json()["units"], [])

    def test_unit_split_not_exact(self):
        pid = self.profile("Unit split alias")
        lip = HEAD + "2025-06-02,Lipase,40,U/L,,,,\n2025-09-01,Lipase,41,U/L,,,,\n2025-09-02,Lipase,42,units/L,,,,\n"
        j = self.previewed(pid, {"labs.csv": lip})
        self.assertEqual((j["units"][0]["kind"], j["units"][0]["exact"], j["units"][0]["may_alias"]), ("split", False, True))
        done = self.save(pid, j, units={j["units"][0]["ref"]: {"choice": "alias"}})
        self.assertEqual({s["name"] for s in self.data(pid)["labs"]}, {"Lipase"})
        s = next(x for x in self.data(pid)["labs"] if x["unit"] == "units/L")
        self.assertEqual(s["join"], ["U/L", 1.0])
        self.assertEqual({(r["name"], r["unit"], r["target"]) for r in self.own(pid)}, {("Lipase (units/l)", "units/L", "Lipase")})
        db = dbm.connect()
        try:
            imp_id, val = db.execute("SELECT import_id, value FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()
            self.assertEqual((imp_id, json.loads(crypto.dec(val))["choice"]), (done["import_id"], "alias"))
        finally:
            db.close()

    # ---- (review of 2026-12-21, C1) another test's results are never offered as the same test in another unit

    @staticmethod
    def as_csv(*rows):
        return csv(*[(d, n, str(v), u, "", "", "", "") for n, v, u, d in rows])

    @staticmethod
    def as_fhir(*rows):   # no codes
        lab = [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}]
        return {"b.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [
            {"resource": {"resourceType": "Observation", "id": f"c{i}", "status": "final", "category": lab, "code": {"text": n},
                          "effectiveDateTime": f"{d}T08:00:00Z", "valueQuantity": {"value": v, "unit": u}}}
            for i, (n, v, u, d) in enumerate(rows)]})}

    @staticmethod
    def as_mychart(*rows):   # its importer gives "Creatinine (Urine)" the key of the name without its bracket, 2160-0
        return {"MyChart/test-results/example_test_results_raw.json": json.dumps({"groups": [], "details": {
            f"r{i}": {"orderName": "PANEL", "results": [{"name": "PANEL", "orderMetadata": {
                "prioritizedInstantISO": f"{d}T08:00:00Z", "resultType": "LAB"}, "resultComponents": [{
                    "componentInfo": {"name": n, "units": u, "componentID": f"c{i}"},
                    "componentResultInfo": {"value": str(v), "numericValue": v}}]}]} for i, (n, v, u, d) in enumerate(rows)}})}

    def add_untouched(self, pid, j):
        """Save a review as the page sends it when Add is pressed with nothing touched (www/js/import-jobs.js: a sure
        suggestion filled in, Chart them together picked where the units convert exactly)."""
        return self.save(pid, j, labs={e["ref"]: e["suggestions"][0]["name"] for e in j["labs"]
                                       if not e["before"] and e["suggestions"] and e["suggestions"][0]["sure"]},
                         units={q["ref"]: {"choice": "together"} for q in j["units"] if q["exact"]})

    def values(self, pid):
        out = {}
        for s in self.data(pid)["labs"]:
            self.assertNotIn("join", s, s["name"])
            out.setdefault(s["name"], []).extend(p[1] for p in s["pts"])
        return {n: sorted(v) for n, v in out.items()}

    OTHERS = (("Testosterone", "ng/dL", 450, "Free", "pg/mL", 90), ("Calcium", "mg/dL", 9.5, "Ionized", "mmol/L", 1.2),
              ("Creatinine", "mg/dL", 0.9, "Urine", "g/L", 1.2), ("Protein", "g/dL", 7.1, "CSF", "mg/dL", 35),
              ("Albumin", "g/dL", 4.1, "Urine", "mg/L", 12))

    def test_unit_another_test_is_never_the_same_test_in_another_unit(self):
        for made in ("as_csv", "as_fhir", "as_mychart"):
            for test, unit, v, other, other_unit, ov in self.OTHERS:
                named = f"{test} ({other})"
                with self.subTest(made=made, name=named):
                    pid = self.profile(f"Not one {made} {named}")
                    rows = [(test, v, unit, "2025-09-01"), (test, v, unit, "2025-09-02"), (named, ov, other_unit, "2025-09-02")]
                    j = self.previewed(pid, getattr(self, made)(*rows))
                    self.assertEqual(j["units"], [])
                    self.add_untouched(pid, j)
                    self.assertEqual(self.values(pid), {test: [v, v], named: [ov]})
                    self.assertEqual(self.own(pid), [], "nothing remembered")
                    # the next file, of the other test alone
                    j = self.previewed(pid, getattr(self, made)((named, ov, other_unit, "2025-12-01")))
                    self.assertEqual((j["units"], [e["before"] for e in j["labs"] if e["before"]]), ([], []))
                    self.add_untouched(pid, j)
                    self.assertEqual(self.values(pid), {test: [v, v], named: [ov, ov]})

    def test_a_code_worked_out_from_a_name_never_fills_in_another_test(self):
        # in the chart's own unit: the lab names table filled in "Creatinine" for MyChart's "Creatinine (Urine)", same LOINC code
        for test, unit, v, other in (("Creatinine", "mg/dL", 0.9, "Urine"), ("Calcium", "mg/dL", 9.5, "Ionized"), ("Albumin", "g/dL", 4.1, "CSF")):
            named, blood = f"{test} ({other})", self.as_csv((test, v, unit, "2025-01-05"))
            theirs = self.as_mychart((named, v * 2, unit, "2025-06-01"))
            for first, then in ((blood, theirs), (theirs, blood)):
                with self.subTest(name=named, blood_first=first is blood):
                    pid = self.profile(f"Worked out {named} {first is blood}")
                    for files in (first, then):
                        j = self.previewed(pid, files)
                        self.assertFalse(any(x["sure"] for e in j["labs"] for x in e["suggestions"]), j["labs"])
                        self.add_untouched(pid, j)
                    self.assertEqual(self.values(pid), {test: [v], named: [v * 2]})
                    self.assertEqual(self.own(pid), [])
        self.assertFalse(labmap.fits("Creatinine (Urine)", "2160-0", "Creatinine", "mg/dL"))
        self.assertTrue(labmap.fits("Creatinine (umol/l)", "2160-0", "Creatinine", "umol/L"))
        # in two units in one export the code has "|<unit>" after it, as a spreadsheet's blood creatinine in two units has:
        # a name the list knows, so it was filed there without a question
        pid = self.profile("Worked out in two units")
        self.add_untouched(pid, self.previewed(pid, self.as_mychart(("Creatinine (Urine)", 1.2, "g/L", "2025-06-01"),
                                                                    ("Creatinine (24h)", 90, "mg/dL", "2025-06-01"))))
        self.add_untouched(pid, self.previewed(pid, csv(*[(d, "Creatinine", v, u, "", "", "", "2160-0") for d, v, u in (
            ("2025-01-05", "0.01", "g/L"), ("2025-01-06", "0.012", "g/L"), ("2025-01-07", "0.9", "mg/dL"))])))
        self.assertEqual(self.points(pid, "Creatinine (Urine)"), [("2025-06-01", 1.2)])
        self.assertEqual(len(self.points(pid, "Creatinine")), 3)
        # its own name for the test in its own unit, and one written another way, are filled in still
        have = {"Creatinine": {"unit": "mg/dL", "loinc": {"2160-0"}}}
        for named in ("Creatinine (mg/dL)", "Creatinine (External)"):
            self.assertEqual([(x["name"], x["sure"]) for x in labmap.suggest({"name": named, "unit": "mg/dL", "key": "loinc:2160-0"}, have)],
                             [("Creatinine", True)], named)

    def test_unit_second_units_are_asked_still(self):
        for made in ("as_csv", "as_fhir"):
            for test, main, second, exact in (("Hemoglobin", "g/dL", "g/L", True), ("Fictase", "U/L", "units/L", False),
                                              ("Fictocytes", "10*9/L", "10*3/uL", True), ("Fictose", "mg/dL", "mg/dL (calc)", False),
                                              ("Fictin", "U/L", "[IU]/L", False), ("Fictin", "mL/min", "mL/min/(1.73_m2)", False),
                                              ("Fictorin (Free)", "ng/dL", "pg/mL", True)):
                with self.subTest(made=made, test=test, second=second):
                    pid = self.profile(f"Second unit {made} {second}")
                    j = self.previewed(pid, getattr(self, made)((test, 5, main, "2025-09-01"), (test, 6, main, "2025-09-02"),
                                                                (test, 7, second, "2025-09-03")))
                    self.assertEqual([(q["kind"], q["test"], q["name"].lower().replace(" ", ""), q["exact"], q["may_alias"]) for q in j["units"]],
                                     [("split", test, f"{test} ({second})".lower().replace(" ", ""), exact, not exact)])

    def test_unit_question_asked_before_the_rule_is_not_saved(self):
        """A review waiting since before the rule (its stored plan offers Free as Testosterone): its answer charts nothing
        together, and reading the review plans it again."""
        rows = [("Testosterone", 450, "ng/dL", "2025-09-01"), ("Testosterone", 460, "ng/dL", "2025-09-02"),
                ("Testosterone (pg/mL)", 4500, "pg/mL", "2025-09-02"), ("Testosterone (Free)", 90, "pg/mL", "2025-09-02")]
        for read in (False, True):
            with self.subTest(read=read):
                pid = self.profile(f"Asked before {read}")
                j = self.previewed(pid, self.as_csv(*rows))
                self.assertEqual([q["name"] for q in j["units"]], ["Testosterone (pg/mL)"])
                db = dbm.connect()
                try:
                    path = jobs.preview_path(pid, j["id"])
                    held = json.loads(crypto.read_file(path))
                    labs = [s["name"] for s in held["data"]["labs"]]
                    q = held["units"]["asked"][0]
                    q["of"] = [labs.index("Testosterone (pg/mL)"), labs.index("Testosterone (Free)")]   # as they were grouped
                    q["n"] = 2
                    crypto.write_file(path, json.dumps(held).encode())
                    summary = json.loads(crypto.dec(db.execute("SELECT summary FROM jobs WHERE id=?", (j["id"],)).fetchone()[0]))
                    summary["units"][0]["n"] = 2
                    if read:
                        summary["stamp"] = summary["stamp"].rsplit(";", 1)[0]   # (a stamp had no rule in it)
                    db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps(summary)), j["id"]))
                finally:
                    db.close()
                if read:
                    self.assertEqual([q["n"] for q in self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()["units"]], [1])
                self.save(pid, j, units={q["ref"]: {"choice": "together"}})
                self.assertEqual(self.points(pid, "Testosterone (Free)"), [("2025-09-02", 90.0)])
                self.assertEqual(len(self.points(pid, "Testosterone")), 3)
                self.assertEqual({(m["name"], m["target"]) for m in self.own(pid)}, {("Testosterone (pg/mL)", "Testosterone")})

    def test_unit_the_same_unit_holds_whichever_series_comes_first(self):
        """(review of 2026-12-21, I3) The import brings the test's first chart, and its series are saved with the most
        results first: the unit asked about can be the chart's. The answer holds both ways, so nothing is asked again."""
        rows = [("Fictase", 40, "U/L", "2025-06-01")] + [("Fictase", 41 + i, "units/L", f"2025-06-0{2 + i}") for i in range(3)]
        for made in ("as_csv", "as_fhir"):
            with self.subTest(made=made):
                pid = self.profile(f"First chart {made}")
                files = getattr(self, made)(*rows)
                j = self.previewed(pid, files)
                self.assertEqual([(q["kind"], q["may_alias"]) for q in j["units"]], [("split", True)])
                self.assertNotIn("new_chart", j["units"][0])
                done = self.save(pid, j, units={j["units"][0]["ref"]: {"choice": "alias"}})
                labs = self.data(pid)["labs"]
                self.assertEqual([(s["name"], s["unit"], s.get("join")) for s in labs],
                                 [("Fictase", "units/L", None), ("Fictase", "U/L", ["units/L", 1.0])])
                self.assertEqual(self.robin.get(f"/api/profiles/{pid}/look").json()["units"], [])
                for unit in ("U/L", "units/L"):   # nor by a later file, in either
                    self.assertEqual(self.previewed(pid, getattr(self, made)(("Fictase", 50, unit, "2025-08-01")))["units"], [], unit)
                self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H).status_code, 200)
                self.assertEqual(self.unit_choices(pid), [], "its Undo forgets both")
        # a chart the profile has comes first whatever the import holds: one answer, kept once
        pid = self.profile("First chart had")
        self.save(pid, self.previewed(pid, self.as_fhir(("Fictase", 39, "U/L", "2025-01-01"))))
        j = self.previewed(pid, self.as_fhir(*rows))
        self.save(pid, j, units={q["ref"]: {"choice": "alias"} for q in j["units"]})
        self.assertEqual(self.unit_choices(pid), [("units/L", "alias", "U/L")])
        self.assertEqual({s["name"] for s in self.data(pid)["labs"]}, {"Fictase"})

    def unit_choices(self, pid):
        db = dbm.connect()
        try:
            return sorted((v["unit"], v["choice"], v["to_unit"]) for v in (json.loads(crypto.dec(r[0])) for r in
                          db.execute("SELECT value FROM unit_choices WHERE profile_id=?", (pid,))))
        finally:
            db.close()

    def test_unit_letter_case_doesnt_make_two_tests(self):   # (review of 2026-12-21, M1)
        want = {"Quixotin": [("ng/mL", None), ("mg/L", ["ng/mL", 1000.0])]}
        charted = lambda pid: {n: [(s["unit"], s.get("join")) for s in self.data(pid)["labs"] if s["name"] == n]  # noqa: E731
                               for n in {s["name"] for s in self.data(pid)["labs"]}}
        for made in ("as_csv", "as_fhir"):
            mk = getattr(self, made)
            with self.subTest(made=made, where="one import"):
                pid = self.profile(f"Case one {made}")
                j = self.previewed(pid, mk(("Quixotin", 12, "ng/mL", "2025-06-01"), ("Quixotin", 13, "ng/mL", "2025-06-02"),
                                           ("QUIXOTIN", 9, "mg/L", "2025-06-03")))
                self.assertEqual([(q["kind"], q["test"], q["name"], q["apart"], q["to_unit"], q["exact"]) for q in j["units"]],
                                 [("split", "Quixotin", "QUIXOTIN", "QUIXOTIN", "ng/mL", True)])
                self.assertEqual([e["name"] for e in j["labs"]], ["Quixotin"])
                self.assertNotIn("renames", j["units"][0])
                self.save(pid, j, units={j["units"][0]["ref"]: {"choice": "together"}})
                self.assertEqual(charted(pid), want)
                j = self.previewed(pid, mk(("QUIXOTIN", 8, "mg/L", "2025-09-01")))   # remembered
                self.assertEqual(j["units"], [])
                self.save(pid, j)
                self.assertEqual({s["name"] for s in self.data(pid)["labs"]}, {"Quixotin"})
            with self.subTest(made=made, where="a file's own bracket"):
                j = self.previewed(self.profile(f"Case bracket {made}"), mk(
                    ("Quixotin", 12, "ng/mL", "2025-06-01"), ("QUIXOTIN (mg/L)", 9, "mg/L", "2025-06-03"), ("QUIXOTIN (Free)", 9, "mg/L", "2025-06-03")))
                self.assertEqual([(q["test"], q["name"]) for q in j["units"]], [("Quixotin", "QUIXOTIN (mg/L)")])
            with self.subTest(made=made, where="the profile's chart"):
                pid = self.profile(f"Case chart {made}")
                self.save(pid, self.previewed(pid, mk(("Quixotin", 12, "ng/mL", "2025-01-01"))))
                j = self.previewed(pid, mk(("QUIXOTIN", 9, "mg/L", "2025-06-03")))
                self.assertEqual([(q["kind"], q["test"], q["name"], q["apart"], q["exact"]) for q in j["units"]],
                                 [("chart", "Quixotin", "QUIXOTIN", "QUIXOTIN", True)])
                self.save(pid, j, units={"u:0": {"choice": "together"}})
                self.assertEqual(charted(pid), want)
            with self.subTest(made=made, where="kept apart"):
                pid = self.profile(f"Case apart {made}")
                self.save(pid, self.previewed(pid, mk(("Quixotin", 12, "ng/mL", "2025-01-01"))))
                self.save(pid, self.previewed(pid, mk(("QUIXOTIN", 9, "mg/L", "2025-06-03"))), units={"u:0": {"choice": "apart"}})
                self.assertEqual(charted(pid), {"Quixotin": [("ng/mL", None)], "QUIXOTIN": [("mg/L", None)]})
                self.assertEqual(self.previewed(pid, mk(("QUIXOTIN", 8, "mg/L", "2025-09-01")))["units"], [])
            with self.subTest(made=made, where="the same unit written another way"):
                pid = self.profile(f"Case alias {made}")
                self.save(pid, self.previewed(pid, mk(("Fictase", 40, "U/L", "2025-01-01"))))
                j = self.previewed(pid, mk(("FICTASE", 41, "units/L", "2025-06-03")))
                self.assertEqual([(q["kind"], q["test"], q["may_alias"]) for q in j["units"]], [("chart", "Fictase", True)])
                self.save(pid, j, units={"u:0": {"choice": "alias"}})
                self.assertEqual(charted(pid), {"Fictase": [("U/L", None), ("units/L", ["U/L", 1.0])]})
                self.assertEqual(self.robin.get(f"/api/profiles/{pid}/look").json()["units"], [])
            with self.subTest(made=made, where="left unchosen"):   # never picked for the person, and asked for (owner, 2026-12-21)
                pid = self.profile(f"Case left {made}")
                self.save(pid, self.previewed(pid, mk(("Quixotin", 12, "ng/mL", "2025-01-01"))))
                j = self.previewed(pid, mk(("QUIXOTIN", 9, "mg/L", "2025-06-03")))
                self.assertEqual([(q["sure"], q["cased"]) for q in j["units"]], [(False, True)])
                self.refused(pid, j, {}, "Choose what the results of Quixotin in mg/L are first.")
        # a bracket's own test in its own letter case comes first: "FICTIN" here has another code
        j = self.previewed(self.profile("Case codes first"), csv(
            *[[f"2025-06-0{i}", "FICTIN", "12", "ng/mL", "", "", "", "11111-1"] for i in (1, 2, 3)],
            ["2025-06-04", "Fictin", "12", "ng/mL", "", "", "", "22222-2"], ["2025-06-05", "Fictin", "13", "ng/mL", "", "", "", "22222-2"],
            ["2025-06-06", "Fictin", "9", "mg/L", "", "", "", "22222-2"]))
        self.assertEqual([(q["test"], q["name"]) for q in j["units"]], [("Fictin", "Fictin (mg/l)")])
        # two codes are two tests, whatever their letter case
        j = self.previewed(self.profile("Case codes"), csv(["2025-06-01", "Quixotin", "12", "ng/mL", "", "", "", "11111-1"],
                                                           ["2025-06-03", "QUIXOTIN", "9", "mg/L", "", "", "", "22222-2"]))
        self.assertEqual(j["units"], [])

    # ---- (owner, 2026-12-21) Chart them together is picked only where nothing tells the two apart

    def refused(self, pid, j, picks, words, status=400):
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", json={"units": picks}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (status, words))
        self.assertEqual(self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()["state"], "preview")

    @staticmethod
    def paneled(*rows):   # (name, value, unit, day, panel)
        return csv(*[(d, n, str(v), u, "", "", p, "") for n, v, u, d, p in rows])

    @staticmethod
    def coded(*rows):   # (name, value, unit, day, code): FHIR with a lab's own codes, not LOINC
        b = json.loads(LabMapping.as_fhir(*[r[:4] for r in rows])["b.json"])
        for e, r in zip(b["entry"], rows):
            if r[4]:
                e["resource"]["code"]["coding"] = [{"system": "http://lab.example.org", "code": r[4]}]
        return {"b.json": json.dumps(b)}

    def test_unit_nothing_picked_where_the_two_may_be_two_tests(self):
        A, B = "2025-06-01", "2025-06-02"
        serum = [("Protein", 7.1, "g/dL", A, "Chemistry"), ("Protein", 7.2, "g/dL", B, "Chemistry")]
        for title, files, before, want in (
                ("one panel", self.paneled(*serum, ("Protein", 72, "g/L", B, "CHEMISTRY ")), None, (True, None, None)),
                ("no panel", self.as_csv(*[r[:4] for r in serum], ("Protein", 72, "g/L", B)), None, (True, None, None)),
                ("two panels", self.paneled(*serum, ("Protein", 30, "mg/dL", A, "Urinalysis")), None, (False, ["Urinalysis", "Chemistry"], None)),
                ("one names none", self.paneled(*serum, ("Protein", 30, "mg/dL", A, "")), None, (False, ["", "Chemistry"], None)),
                ("the others name none", self.paneled(*[(*r[:4], "") for r in serum], ("Protein", 30, "mg/dL", A, "Urinalysis")), None,
                 (False, ["Urinalysis", ""], None)),
                ("two codes", self.coded(("Protein", 7.1, "g/dL", A, "SER1"), ("Protein", 30, "mg/dL", A, "UR2")), None, (False, None, True)),
                ("one code", self.coded(("Protein", 7.1, "g/dL", A, "SER1"), ("Protein", 71, "g/L", A, "SER1")), None, (True, None, None)),
                ("one has no code", self.coded(("Protein", 7.1, "g/dL", A, "SER1"), ("Protein", 71, "g/L", A, None)), None, (True, None, None)),
                ("MyChart's component ids", self.as_mychart(("Fictase", 7.1, "g/dL", A), ("Fictase", 71, "g/L", A)), None, (False, None, True)),
                ("the profile's chart of another panel", self.paneled(("Protein", 710, "g/L", A, "Urinalysis"), ("Protein", 30, "mg/dL", A, "Urinalysis"),
                                                                      ("Protein", 31, "mg/dL", B, "Urinalysis")),
                 self.paneled(*serum), (False, ["Urinalysis", "Chemistry"], None))):
            with self.subTest(title):
                pid = self.profile(f"Picked {title}")
                if before:
                    self.save(pid, self.previewed(pid, before))
                j = self.previewed(pid, files)
                self.assertEqual([(q["test"], q["exact"], q["sure"], q.get("panels"), q.get("codes")) for q in j["units"]],
                                 [(j["units"][0]["test"], True, *want)] * (2 if before else 1))   # (each unit beside the profile's chart)
                q = j["units"][0]
                if not want[0]:
                    self.refused(pid, j, {}, f"Choose what the results of {q['test']} in {q['unit']} are first.")
                    self.refused(pid, j, {"u:77": {"choice": "together"}}, f"Choose what the results of {q['test']} in {q['unit']} are first.")
                    self.save(pid, j, units={x["ref"]: {"choice": "apart"} for x in j["units"]})
                    self.assertIn(q["apart"], {s["name"] for s in self.data(pid)["labs"]})
                else:   # sure: left out by a caller, kept apart as before
                    self.save(pid, j)
                self.assertFalse([s for s in self.data(pid)["labs"] if s.get("join") and q["unit"] == s["unit"]])

    def test_unit_two_letter_cases_with_two_codes_are_two_tests(self):
        A = "2025-06-01"
        pid = self.profile("Cased codes")
        j = self.previewed(pid, self.coded(("Protein", 7.1, "g/dL", A, "SER1"), ("PROTEIN", 30, "mg/dL", A, "UR2")))
        self.assertEqual(j["units"], [])
        self.save(pid, j)
        self.assertEqual(self.values(pid), {"Protein": [7.1], "PROTEIN": [30]})
        # beside the profile's chart too, by its series as imported
        pid = self.profile("Cased codes chart")
        self.save(pid, self.previewed(pid, self.coded(("Protein", 7.1, "g/dL", A, "SER1"))))
        self.assertEqual(self.previewed(pid, self.coded(("PROTEIN", 30, "mg/dL", A, "UR2")))["units"], [])
        for code in ("SER1", None):   # the same code, or none to tell: asked, nothing picked
            j = self.previewed(pid, self.coded(("PROTEIN", 30, "mg/dL", "2025-07-01", code)))
            self.assertEqual([(q["kind"], q["test"], q["name"], q["sure"], q["cased"]) for q in j["units"]],
                             [("chart", "Protein", "PROTEIN", False, True)], code)

    def test_unit_results_in_the_charts_own_unit_join_it(self):   # (finding I4)
        """A file mostly in another unit than the profile's chart: its results in the chart's own unit went on a second
        chart without a question."""
        chart = [("Hemoglobin", 13.0, "g/dL", "2025-01-01", "CBC")]
        rows = [("Hemoglobin", 131, "g/L", "2025-06-01", "CBC"), ("Hemoglobin", 132, "g/L", "2025-06-02", "CBC"), ("Hemoglobin", 13.3, "g/dL", "2025-06-03", "CBC")]
        pid = self.profile("Own unit")
        self.save(pid, self.previewed(pid, self.paneled(*chart)))
        j = self.previewed(pid, self.paneled(*rows))
        self.assertEqual([(q["kind"], q["name"], q["unit"], q["to_unit"], q["exact"], q["sure"], q["same"]) for q in j["units"]],
                         [("split", "Hemoglobin (g/dl)", "g/dL", "g/dL", True, True, "profile")])
        self.add_untouched(pid, j)
        self.assertEqual({s["name"] for s in self.data(pid)["labs"]}, {"Hemoglobin"})
        self.assertEqual(len(self.points(pid, "Hemoglobin")), 4)
        # by the same rule as any exact pair: from another panel, nothing is picked
        j = self.previewed(pid, self.paneled(*[(*r[:3], r[3].replace("-06-", "-07-"), "Hematology") for r in rows[:2]],   # (owner OK 2026-12-24)
                                             ("Hemoglobin", 13.4, "G/DL", "2025-07-03", "Hematology")))   # (owner OK 2026-12-24)
        self.assertEqual([(q["before"] or {}).get("target") for q in j["labs"]], ["Hemoglobin"], "answered before, used for later imports")
        pid = self.profile("Own unit panels")
        self.save(pid, self.previewed(pid, self.paneled(*chart)))
        j = self.previewed(pid, self.paneled(*[(*r[:4], "Hematology") for r in rows]))   # (owner OK 2026-12-24)
        self.assertEqual([(q["kind"], q["sure"], q["panels"]) for q in j["units"]],
                         [("split", False, ["Hematology", "CBC"]), ("chart", False, ["Hematology", "CBC"])])   # (owner OK 2026-12-24)
        # a urinalysis's is another test: a chart of its own, nothing asked of the blood one's
        j = self.previewed(pid, self.paneled(*[(*r[:4], "Urinalysis") for r in rows]))
        self.assertEqual([q for q in j["units"] if q["test"] == "Hemoglobin"], [])
        self.add_untouched(pid, j)
        self.assertEqual(len(self.points(pid, "Hemoglobin")), 1)
        self.assertEqual({s["name"].split(" (g")[0] for s in self.data(pid)["labs"]}, {"Hemoglobin", "Hemoglobin (urine)"})
        # one unit written two ways in one file, no chart yet
        j = self.previewed(self.profile("Own unit two ways"), self.as_csv(("Fictocytes", 5, "K/uL", "2025-06-01"), ("Fictocytes", 6, "K/uL", "2025-06-02"),
                                                                       ("Fictocytes", 7, "10*3/uL", "2025-06-03")))
        self.assertEqual([(q["sure"], q["same"]) for q in j["units"]], [(True, "import")])

    def test_unit_results_in_the_charts_own_unit_are_told_apart_by_the_chart(self):   # (re-review, F1)
        """The profile charts serum protein; a file mostly of urine protein has a serum result too, in the chart's unit and
        panel. It was compared with the file's urine results: nothing was picked, and Keep apart took the serum off its chart."""
        pid = self.profile("Own unit, a mixed file")
        self.save(pid, self.previewed(pid, self.paneled(("Protein", 7.1, "g/dL", "2025-01-01", "Chemistry"))))
        j = self.previewed(pid, self.paneled(("Protein", 30, "mg/dL", "2025-06-01", "Urinalysis"), ("Protein", 31, "mg/dL", "2025-06-02", "Urinalysis"),
                                             ("Protein", 7.3, "g/dL", "2025-06-01", "Chemistry")))
        self.assertEqual([(q["name"], q["sure"], q["same"], q.get("panels")) for q in j["units"] if q.get("same")],
                         [("Protein (g/dl)", True, "profile", None)])

    def test_unit_the_charts_own_name_from_another_panel_is_asked_about(self):   # (re-review, step 2)
        """The profile charts serum protein in g/dL; a later file has urine protein, "Protein" too, in mg/dL: joined to the
        serum chart without a question, as the units convert (#1540)."""
        serum, urine = ("Protein", 7.1, "g/dL", "2025-01-01", "Chemistry"), ("Protein", 30, "mg/dL", "2025-06-01", "Urinalysis")
        later = lambda *r: [(*x[:3], x[3].replace("2025-", "2026-"), x[4]) for x in r]   # noqa: E731
        def start(name, files=None):
            pid = self.profile(name)
            self.save(pid, self.previewed(pid, files or self.paneled(serum)))
            return pid
        pid = start("Another panel, apart")
        j = self.previewed(pid, self.paneled(urine))
        self.assertEqual([(q["kind"], q["test"], q["name"], q["apart"], q["exact"], q["sure"], q["panels"]) for q in j["units"]],
                         [("chart", "Protein", "Protein", "Protein (mg/dL)", True, False, ["Urinalysis", "Chemistry"])])
        self.assertNotIn("moves", j["units"][0])
        self.refused(pid, j, {}, "Choose what the results of Protein in mg/dL are first.")
        done = self.save(pid, j, units={"u:0": {"choice": "apart"}})
        self.assertEqual(self.values(pid), {"Protein": [7.1], "Protein (mg/dL)": [30]})
        self.assertEqual([(m["name"], m["unit"], m["target"]) for m in self.own(pid)], [("Protein", "mg/dL", "Protein (mg/dL)")])
        j = self.previewed(pid, self.paneled(*later(urine)))   # used for later imports
        self.assertEqual(j["units"], [])
        self.save(pid, j)
        self.assertEqual(self.values(pid), {"Protein": [7.1], "Protein (mg/dL)": [30, 30]})
        j = self.previewed(pid, self.paneled(*[(*serum[:3], f"2026-02-0{i}", "Chemistry") for i in (1, 2)], ("Protein", 33, "mg/dL", "2026-02-01", "Urinalysis")))
        self.assertEqual([q["apart"] for q in j["units"]], ["Protein (mg/dL)"], "in a file with serum too: the chart kept apart before")
        self.save(pid, j, units={q["ref"]: {"choice": "apart"} for q in j["units"]})
        self.assertEqual(self.values(pid), {"Protein": [7.1, 7.1, 7.1], "Protein (mg/dL)": [30, 30, 33]})
        self.assertGreater(done["import_id"], 0)
        # one test after all: joined, and not asked again
        pid = start("Another panel, together")
        self.save(pid, self.previewed(pid, self.paneled(urine)), units={"u:0": {"choice": "together"}})
        self.assertEqual([(s["name"], s.get("join")) for s in self.data(pid)["labs"]], [("Protein", None), ("Protein", ["g/dL", 0.001])])
        self.assertEqual(self.previewed(pid, self.paneled(*later(urine)))["units"], [])
        # another code of its source; the same panel, or none on either side, joined as before
        A = "2025-06-01"
        pid = start("Another code", self.coded(("Protein", 7.1, "g/dL", "2025-01-01", "SER1")))
        self.assertEqual([(q["sure"], q["codes"]) for q in self.previewed(pid, self.coded(("Protein", 30, "mg/dL", A, "UR2")))["units"]], [(False, True)])
        self.assertEqual(self.previewed(pid, self.coded(("Protein", 71, "g/L", A, "SER1")))["units"], [])
        self.assertEqual(self.previewed(start("Same panel"), self.paneled(("Protein", 71, "g/L", A, "Chemistry")))["units"], [])
        for title, chart, file in (("chart's", serum, ("Protein", 71, "g/L", A, "")), ("file's", (*serum[:4], ""), ("Protein", 71, "g/L", A, "Chemistry"))):
            pid = start(f"One names no panel, the {title}", self.paneled(chart))   # not enough to ask: joined as before (#1540, #96)
            self.assertEqual(self.previewed(pid, self.paneled(file))["units"], [])
        for panel, asked in (("CHEMISTRY WITH REFLEX", 0), ("Chemistry urine", 1), ("Urine chemistry", 1)):   # one panel's name written longer (#96's CBC)
            j = self.previewed(start(f"Panel {panel}"), self.paneled(("Protein", 71, "g/L", A, panel)))
            self.assertEqual(len(j["units"]), asked, panel)
        pid = start("No panels", self.as_csv(serum[:4]))
        self.assertEqual(self.previewed(pid, self.as_csv(("Protein", 71, "g/L", A)))["units"], [])
        # a file with both: each asked about by itself, the serum in the chart's unit and panel sure
        pid = start("Both")
        j = self.previewed(pid, self.paneled(urine, (*urine[:3], "2025-06-02", "Urinalysis"), ("Protein", 7.3, "g/dL", A, "Chemistry")))
        self.assertEqual({q["name"]: (q["kind"], q["sure"]) for q in j["units"]}, {"Protein": ("chart", False), "Protein (g/dl)": ("split", True)})
        self.save(pid, j, units={q["ref"]: {"choice": "together" if q["sure"] else "apart"} for q in j["units"]})
        self.assertEqual(self.values(pid), {"Protein": [7.1, 7.3], "Protein (mg/dL)": [30, 30]})

    def test_unit_a_ratio_panel_isnt_the_blood_panel_of_its_name(self):   # (re-review, F3)
        """MyChart orders: "ALBUMIN/CREATININE RATIO" was read as "ALBUMIN" written longer, so its urine albumin joined the
        serum chart without a question."""
        from server import unitreview
        def ordered(name, value, unit, day, order):
            files = self.as_mychart((name, value, unit, day))
            return {k: v.replace('"orderName": "PANEL"', f'"orderName": "{order}"') for k, v in files.items()}
        for name, blood, bu, urine, uu in (("Albumin", 42, "g/L", 12, "mg/L"), ("Creatinine", 80, "umol/L", 9.5, "mmol/L")):
            with self.subTest(name):
                pid = self.profile(f"Ratio panel {name}")
                self.save(pid, self.previewed(pid, ordered(name, blood, bu, "2025-01-01", name.upper())))
                j = self.previewed(pid, ordered(name, urine, uu, "2025-06-01", "ALBUMIN/CREATININE RATIO"))
                self.assertEqual([(q["test"], q["unit"], q["sure"], q["panels"]) for q in j["units"]],
                                 [(name, uu, False, ["ALBUMIN/CREATININE RATIO", name.upper()])])
                self.save(pid, j, units={"u:0": {"choice": "apart"}})
                self.assertEqual(self.values(pid), {name: [blood], f"{name} ({uu})": [urine]})
        for a, b, one in (("CBC", "CBC WITH DIFFERENTIAL/PLATELET", True), ("Metabolic panel", "Comprehensive Metabolic Panel", True),
                          ("Order", "Order", True), ("Chemistry", "Chemistry, U", False), ("Protein", "Protein electrophoresis", False),
                          ("Basic panel", "Comprehensive panel", True), ("Panel", "Profile", False)):
            for x, y in ((a, b), (b, a)):
                self.assertEqual(unitreview._one_panel(x.lower(), y.lower()), one, (x, y))

    def test_unit_an_answer_replaces_a_match_to_check(self):   # (re-review, F2)
        """A match for the name remembered before #546's rule, still to check, isn't used, so the unit question is asked: its
        answer takes the match's place, as a lab name's does (#575), or it would be asked again at every import."""
        pid = self.profile("Answer to check")
        rows = lambda m: self.paneled(*[("Fictin", v, u, f"2025-0{m}-0{i}", "Chemistry") for i, (v, u) in   # noqa: E731
                                        enumerate(((13, "g/dL"), (14, "g/dL"), (131, "g/L")), 1)])
        self.save(pid, self.previewed(pid, rows(1)), units={"u:1": {"choice": "together"}})
        db = dbm.connect()
        try:   # as one was before the upgrade: never checked, to a test the rule wouldn't give
            db.execute("UPDATE labmaps SET checked=NULL, target=? WHERE profile_id=?", (crypto.enc("Fictase"), pid))
        finally:
            db.close()
        j = self.previewed(pid, rows(2))
        self.assertEqual(len(j["units"]), 1, "not used while it's to check")
        self.save(pid, j, units={"u:1": {"choice": "together"}})
        self.assertEqual([(m["name"], m["target"], m["check"]) for m in self.own(pid)], [("Fictin (g/l)", "Fictin", False)])
        j = self.previewed(pid, rows(3))
        self.assertEqual((j["units"], self.entry(j, "Fictin (g/l)")["before"]), ([], {"target": "Fictin"}))

    def test_unit_a_review_open_since_before_the_rule_is_looked_at_again(self):
        """A page that has shown "Chart them together" picked for two panels' Protein, by a plan without "sure": its answer
        is refused, the review read again asks with nothing picked; and one already on its way to be saved charts nothing together."""
        from server import unitreview
        pid = self.profile("Open since")
        j = self.previewed(pid, self.paneled(("Protein", 7.1, "g/dL", "2025-06-01", "Chemistry"), ("Protein", 7.2, "g/dL", "2025-06-02", "Chemistry"),
                                             ("Protein", 30, "mg/dL", "2025-06-01", "Urinalysis")))
        ref, path = j["units"][0]["ref"], jobs.preview_path(pid, j["id"])
        held = json.loads(crypto.read_file(path))
        for e in held["units"]["asked"]:
            del e["sure"]
        crypto.write_file(path, json.dumps(held).encode())
        self.assertEqual(unitreview.recheck(held["units"], held["data"], held["labs"])["asked"], [])
        db = dbm.connect()
        try:
            summary = json.loads(crypto.dec(db.execute("SELECT summary FROM jobs WHERE id=?", (j["id"],)).fetchone()[0]))
            del summary["units"][0]["sure"]
            summary["stamp"] = summary["stamp"].rsplit(";", 1)[0] + ";rule.3"
            db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps(summary)), j["id"]))
        finally:
            db.close()
        self.refused(pid, j, {ref: {"choice": "together"}}, "What this import asks has changed since the page was opened. Reload the page and look again.", 409)
        self.assertIs(self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()["units"][0]["sure"], False)
        self.refused(pid, j, {}, "Choose what the results of Protein in mg/dL are first.")

    def test_unit_one_choice_split_not_asked(self):
        pid = self.profile("Unit split one choice")
        csv_text = HEAD + f'2025-06-02,"{self.VITD}",30,ng/mL,,,,\n2025-09-01,"{self.VITD}",32,ng/mL,,,,\n2025-09-02,"{self.VITD}",75,nmol/L,,,,\n'
        self.assertEqual(self.previewed(pid, {"labs.csv": csv_text})["units"], [])

    def test_unit_choice_made_meanwhile(self):
        from server import records, unitchoices
        pid = self.with_vitd("Unit meanwhile")
        j = self.previewed(pid, self.vitd_csv(("2025-06-02", "75", "nmol/L")))
        self.assertEqual(len(j["units"]), 1)
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                unitchoices.write(db, pid, None, self.VITD, "1989-3", "nmol/L", "apart", "ng/mL")
                records._bump(db, pid)
        finally:
            db.close()
        self.assertEqual(self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()["units"], [])

    def test_unit_cancelled_keeps_counts_only(self):
        pid = self.with_vitd("Unit cancelled")
        j = self.previewed(pid, self.vitd_csv(("2025-06-02", "75", "nmol/L")))
        self.assertEqual(len(j["units"]), 1)
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        got = self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()
        self.assertIsNone(got["units"])
        self.assertNotIn("Vitamin", json.dumps(got))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
