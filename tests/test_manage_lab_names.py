#!/usr/bin/env python3
"""server.manage lab-names (server/lab_names.py): each lab name a profile's records hold, with its units, LOINC
codes, how many results, the test Labs charts it as and where that came from, then the names likely to be one test,
then the names Sanguity's list doesn't know with the name Labs shows each by (#1336); never a value, a date, a
source's name (not even one the tidy rules changed a word of) or a note; profiles by number unless --names;
--profile; --json; read-only (the database file as it was, and it runs while another connection is writing).

Fictional data only.

  python3 tests/test_manage_lab_names.py
"""
import atexit, contextlib, hashlib, io, json, os, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="sanguity-lab-names-test-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))

from server import accounts, atrest, config, db as dbm, labmap, manage, profiles as prof, records, settings   # noqa: E402

CLINIC, LAB = "Brightwater Fictional Clinic", "Quillfield Test Labs"   # sources' names: never in the output
# (#1336) a source's name as a spreadsheet's column gave it, its colon too: in a series' name the tidy rules drop that
# colon, so the name Labs shows no longer holds the source's name as it's masked, and must not be printed
RIDGE = "Tamsin Ridge Lab:"
# (#1336) a shorter source's name inside RIDGE: the tidied name still has it, so counting masks alone would print the
# rest of RIDGE's ("tamsin"); each source's name is counted instead
SHORT_RIDGE = "Ridge Lab"
# (#1336) a name the user gave a lab that reads as the name as charted (punctuation and letter case aside): the lab is
# still listed, but the user's own text is never printed
ZORBIC_NICK = "Zorbic-Acid Score!"
# (#1336) a name the user gave a lab that reads as Sanguity's name for it, "Protein (urine)": the lab is listed with
# Sanguity's name, as the records' labNames have it, and never with the user's own text
PROTEIN_NICK = "protein (URINE)"
NOTE = "Fixture note: fasting, left arm"
TEXT = "Fixture text result QZX"
DAYS = ["2024-03-05", "2024-07-19", "2025-01-28"]
VALUES = ["13.7", "14.1", "13.95", "12.85", "141.3", "97.25", "5.37", "2.215", "2.385", "33.3", "58.5", "131.5", "61.5", "7.15"]


def pt(day, x, lo=None, hi=None, src=CLINIC):
    return [f"{day}T08:15:00-05:00", x, lo, hi, "", str(x), src]


def series(name, unit, xs, loinc=None, src=CLINIC):
    return {"name": name, "unit": unit, **({"loinc": loinc, "key": f"loinc:{loinc}"} if loinc else {}),
            "pts": [pt(DAYS[i % 3], x, 12.05, 17.45, src) for i, x in enumerate(xs)], "txt": []}


ONE = {"events": [{"id": "e1", "t": DAYS[0] + "T08:15:00-05:00", "type": "lab", "title": "Lab results",
                   "provider": CLINIC, "note": NOTE}], "details": {}, "labs": [
    series("Hemoglobin", "g/dL", [13.7, 14.1, 13.95]),
    series("Glucose", "mg/dL", [97.25]),
    series("Thyroid Stim Hormone", "mIU/L", [2.215], loinc="3016-3"),
    series("HDL Cholesterol", "mg/dL", [58.5]),
    series("LDL Cholesterol", "mg/dL", [131.5]),
    series("Ferritin", "ng/mL", [33.3]),
    {**series("Urine Color", "", []), "txt": [[DAYS[1] + "T08:15:00-05:00", TEXT]]},
    # one code in several units: the code and the unit in its key alone (ccda)
    {**series("Fasting Blood Sugar", "mmol/L", [5.37]), "key": "loinc:2345-7|mmol/L"},
]}
TWO = {"events": [], "details": {}, "labs": [
    series("HGB", "g/dL", [12.85, 14.1], src=LAB),
    series("Hemoglobin, Blood", "g/dL", [141.3], src=LAB),   # (a value no count is: 141.3)
    series("Hgb Lvl", "g/dL", [13.7], src=LAB),
    series("Glucose, Serum", "mmol/L", [5.37], src=LAB),
    series("TSH 3rd Generation", "uIU/mL", [2.385], loinc="3016-3", src=LAB),
    series("Ferritin Lvl", "ng/mL", [61.5], src=LAB),
    series("Hemoglobin A1c", "%", [7.15], src=LAB),
    series("Glucose Fasting", "mg/dL", [97.25], loinc="2345-7", src=LAB),
    # a known test in a second unit, named after its source by the importer (common.resolve_name, carespace)
    series(f"Glucose, Blood ({CLINIC})", "mmol/L", [5.37], src=LAB),
]}

# different tests a similar name doesn't make one (a short or numbered word tells them apart), all in one unit
APART = [("Hepatitis B Surface Ab", "Hepatitis B Surface Ag"), ("MCH", "MCHC"), ("Vitamin B12", "Vitamin B6"),
         ("Vitamin B1", "Vitamin B12"), ("Free T3", "Free T4"), ("ApoA1", "ApoB"), ("Troponin I", "Troponin T"),
         ("Complement C3", "Complement C4"), ("Factor V", "Factor VII"), ("Factor VII", "Factor VIII"),
         ("Factor V", "Factor VIII"), ("CA 125", "CA 15-3"), ("Cortisol AM", "Cortisol PM"),
         ("Vitamin D 25-OH", "Vitamin D 1,25-OH")]
THREE = {"events": [], "details": {}, "labs": [series(n, "U/mL", [1.5], src=LAB)
                                               for n in sorted({n for pair in APART for n in pair} | {"Estradiol", "Estriol"})]}
# (#1336) names Sanguity's list doesn't know, some the tidy rules give another name: Not in Sanguity's list
FOUR = {"events": [], "details": {}, "labs": [
    series("HEPATITIS Q ANTIBODY", "S/CO", [0.12, 0.15, 0.11]),   # most results: first
    series("Alpha Blasts Absolute", "10*3/uL", [0.0, 0.1]),
    series(f"FERROXIN INDEX ({CLINIC})", "U/L", [21.5, 22.5]),   # a source's name in brackets: kept, as "(a source)"
    series("Specimen Type:", "", [1.0]),
    series("Urine Clarity", "", [1.0], src=SHORT_RIDGE),   # unchanged: "-"
    series(CLINIC.upper(), "", [1.0]),   # named as its source: tidied only inside the source's name, so "-"
    series("ZORBIC ACID SCORE", "U/L", [2.5]),   # the user's name for it reads as it: listed, "-"
    series(f"ZYMOGEN QV {RIDGE.upper()}", "U/L", [3.5], src=RIDGE),   # tidied, a source's name no longer masked: "-"
    series("QUARTZ PANEL SCORE", "", [4.0]),   # kept as the records name it (Settings → Names, the same name): "-"
    series("Fictional Marker Q", "ng/mL", [8.5, 9.5, 7.5, 8.0]),   # renamed by the user: not listed
    series("HDL Cholesterol", "mg/dL", [58.5]),   # Sanguity's list knows it: not listed
    {**series("PULSE SPOT CHECK", "/min", [61.0, 64.0]), "panel": "Vitals"},   # a visit's Vitals: no lab, not listed
    series("PULSE SPOT CHECK:", "/min", [62.0]),   # a lab tidied to the Vitals series' name: as charted, "-"
    series("PROTEIN, UA", "mg/dL", [6.5]),   # the user's name for it reads as Sanguity's: Sanguity's is printed
]}
NICKS = {"Fictional Marker Q": "My fictional marker", "QUARTZ PANEL SCORE": "QUARTZ PANEL SCORE",
         "ZORBIC ACID SCORE": ZORBIC_NICK, "PROTEIN, UA": PROTEIN_NICK}


def files():
    """The database and the files SQLite keeps beside it: {path: (mtime, sha256)}."""
    out = {}
    for p in (config.DB_PATH, config.DB_PATH + "-wal", config.DB_PATH + "-shm", config.DB_PATH + "-journal"):
        if os.path.exists(p):
            with open(p, "rb") as f:
                out[p] = (os.stat(p).st_mtime_ns, hashlib.sha256(f.read()).hexdigest())
    return out


class LabNames(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbm.init()
        db = dbm.connect()
        atrest.check_key(db)
        atrest.load_pepper(db)
        uid, _ = accounts.create(db, "labnames-wren", password="copper lantern harbor quietly")
        cls.pid = prof.create_profile(db, "Juniper Fictional", owner_id=uid)
        cls.empty = prof.create_profile(db, "Rowan Fictional", owner_id=uid)
        cls.apart = prof.create_profile(db, "Hazel Fictional", owner_id=uid)
        cls.unknown = prof.create_profile(db, "Linden Fictional", owner_id=uid)
        with dbm.transaction(db):
            records.store(db, cls.pid, ONE, "upload", "fhir")
            records.store(db, cls.pid, TWO, "upload", "csv-labs")
            records.store(db, cls.apart, THREE, "upload", "csv-labs")
            records.store(db, cls.unknown, FOUR, "upload", "csv-labs")
            settings.put(db, "labNicknames", NICKS, scope="profile", pid=cls.unknown)
            # Ferritin Lvl matched to Ferritin by hand (Same test as…): charted there, from a match
            labmap.set_matches(db, cls.pid, labmap.charted_as(db, cls.pid, "Ferritin Lvl"), "Ferritin",
                               {"id": uid, "username": "labnames-wren"})
        db.close()

    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            manage.run(["lab-names", *args])
        return out.getvalue()

    def report(self, *args):
        return json.loads(self.run_it("--json", *args))

    def mine(self, rep):
        return next(p for p in rep["profiles"] if p["profile"] == self.pid)

    def test_names_units_counts_and_where_they_are_charted(self):
        p = self.mine(self.report())
        by = {e["name"]: e for e in p["labs"]}
        self.assertEqual(set(by), {"Hemoglobin", "HGB", "Hemoglobin, Blood", "Hgb Lvl", "Glucose", "Glucose, Serum",
                                   "Thyroid Stim Hormone", "TSH 3rd Generation", "HDL Cholesterol", "LDL Cholesterol",
                                   "Ferritin", "Ferritin Lvl", "Urine Color", "Hemoglobin A1c",
                                   "Glucose, Blood (a source)", "Fasting Blood Sugar", "Glucose Fasting"})
        self.assertEqual(by["Hemoglobin"], {"name": "Hemoglobin", "units": ["g/dL"], "loinc": [], "results": 3,
                                            "charted_as": ["Hemoglobin"], "from": ["list"]})
        self.assertEqual(by["HGB"]["charted_as"], ["HGB"])   # a data file's name kept as given: the list knows it, Labs doesn't
        self.assertEqual(by["Hgb Lvl"]["from"], ["name"])
        self.assertEqual(by["Glucose, Serum"]["units"], ["mmol/L"])
        self.assertEqual(by["TSH 3rd Generation"]["loinc"], ["3016-3"])
        self.assertEqual(by["Fasting Blood Sugar"]["loinc"], ["2345-7"])   # not "2345-7|mmol/L"
        self.assertEqual(by["Urine Color"]["results"], 1)   # a text result counts
        self.assertEqual((by["Ferritin Lvl"]["charted_as"], by["Ferritin Lvl"]["from"]), (["Ferritin"], ["match"]))

    def test_likely_the_same_test(self):
        groups = {frozenset(s["name"] for s in g["series"]): g for g in self.mine(self.report())["likely_same"]}
        hgb = groups[frozenset({"Hemoglobin", "HGB", "Hemoglobin, Blood", "Hgb Lvl"})]
        self.assertEqual(hgb["why"], ["same name written another way"])
        self.assertFalse(hgb["units_differ"])
        self.assertEqual(hgb["series"][0]["name"], "Hemoglobin")   # most results first
        glu = groups[frozenset({"Glucose", "Glucose, Serum", "Glucose, Blood (a source)"})]
        self.assertTrue(glu["units_differ"])
        self.assertEqual(groups[frozenset({"Thyroid Stim Hormone", "TSH 3rd Generation"})]["why"], ["same LOINC code (3016-3)"])
        sugar = [g for k, g in groups.items() if {"Fasting Blood Sugar", "Glucose Fasting"} <= k]
        self.assertEqual(len(sugar), 1, groups.keys())   # one code in two units: one test
        self.assertIn("same LOINC code (2345-7)", sugar[0]["why"])
        self.assertEqual(len(groups), 4, groups.keys())   # not HDL with LDL, nor A1c with Hemoglobin, nor Ferritin (one series now)
        text = self.run_it("--profile", str(self.pid))
        self.assertIn("Likely the same test", text)
        self.assertIn("Same test as…", text)
        self.assertIn("Lab name matches", text)

    def test_a_short_or_numbered_word_tells_tests_apart(self):
        rep = self.report("--profile", str(self.apart))["profiles"][0]
        groups = [{s["name"] for s in g["series"]} for g in rep["likely_same"]]
        for a, b in APART:
            self.assertFalse([g for g in groups if {a, b} <= g], (a, b, groups))
        # what's left is a pair at most (a similar name never chains three), said to be only a similar name
        self.assertTrue(all(len(g) == 2 for g in groups), groups)
        self.assertTrue(all(g["why"] == ["similar name, same unit"] for g in rep["likely_same"]), rep["likely_same"])

    def test_no_value_date_source_or_note(self):
        for out in (self.run_it(), self.run_it("--json")):
            low = out.lower()   # (#1336) in any letter case: the tidy rules recase a name in capitals
            for bad in [CLINIC, LAB, RIDGE, "Tamsin", SHORT_RIDGE, NOTE, TEXT, "08:15", "12.05", "17.45", *DAYS,
                        *(d[:7] for d in DAYS), *VALUES, "My fictional marker", ZORBIC_NICK, "Zorbic-Acid"]:
                # (a name the user gave a lab isn't printed either, not even one that reads as the name as charted)
                self.assertNotIn(bad.lower(), low)
            for name in ("Juniper", "Linden"):   # a profile's name only with --names
                self.assertNotIn(name, out)
        self.assertIn(f"Profile {self.pid}\n", self.run_it())
        self.assertIn(f"Profile {self.pid}: Juniper Fictional", self.run_it("--names"))
        self.assertEqual(self.mine(self.report("--names"))["name"], "Juniper Fictional")

    def test_one_profile_and_none_with_no_labs(self):
        rep = self.report("--profile", str(self.empty))
        self.assertEqual(rep["profiles"], [{"profile": self.empty, "labs": [], "likely_same": [], "not_in_list": []}])
        self.assertIn("Lab name matches", rep["how_to_match"])
        self.assertIn("No lab results.", self.run_it("--profile", str(self.empty)))
        self.assertEqual([p["profile"] for p in self.report()["profiles"]],
                         sorted([self.pid, self.empty, self.apart, self.unknown]))
        with self.assertRaises(SystemExit) as e:
            self.run_it("--profile", "999")
        self.assertIn("No profile 999", str(e.exception.code))
        with self.assertRaises(SystemExit):
            self.run_it("--bogus")

    def test_json_shape(self):
        rep = self.report()
        self.assertEqual(set(rep), {"profiles", "how_to_match"})
        p = self.mine(rep)
        self.assertEqual(set(p), {"profile", "labs", "likely_same", "not_in_list"})
        for e in p["labs"]:
            self.assertEqual(set(e), {"name", "units", "loinc", "results", "charted_as", "from"})
            self.assertTrue(set(e["from"]) <= {"list", "match", "name"})
        for g in p["likely_same"]:
            self.assertEqual(set(g), {"series", "why", "units_differ"})
            for s in g["series"]:
                self.assertEqual(set(s), {"name", "units", "loinc", "results", "reported"})
        for q in rep["profiles"]:
            for e in q["not_in_list"]:   # (#1336)
                self.assertEqual(set(e), {"name", "shown", "units", "results"})
                self.assertTrue(e["shown"] is None or (isinstance(e["shown"], str) and e["shown"] != e["name"]), e)

    def test_not_in_sanguitys_list(self):
        """(#1336) Each name charted that the list doesn't know and the user hasn't renamed, with the name Labs shows
        it by ("-": as charted), its units and results, most results first, then by name."""
        p = self.report("--profile", str(self.unknown))["profiles"][0]
        self.assertEqual([(e["name"], e["shown"], e["units"], e["results"]) for e in p["not_in_list"]], [
            ("HEPATITIS Q ANTIBODY", "Hepatitis Q antibody", ["S/CO"], 3),
            ("Alpha Blasts Absolute", "Alpha Blasts (absolute)", ["10*3/uL"], 2),
            ("FERROXIN INDEX (a source)", "Ferroxin index (a source)", ["U/L"], 2),
            ("(a source)", None, [], 1),   # tidied only inside the source's name: as charted once masked
            ("PROTEIN, UA", "Protein (urine)", ["mg/dL"], 1),   # the user's name reads as Sanguity's: Sanguity's
            ("PULSE SPOT CHECK:", None, ["/min"], 1),   # its tidied name is a visit's Vitals series': as charted
            ("QUARTZ PANEL SCORE", None, [], 1),   # kept as the records name it: shown so
            ("Specimen Type:", "Specimen Type", [], 1),
            ("Urine Clarity", None, [], 1),
            ("ZORBIC ACID SCORE", None, ["U/L"], 1),   # the user's name for it reads as it: listed, never printed
            ("ZYMOGEN QV (a source)", None, ["U/L"], 1)])   # its tidied name would say part of a source's: not printed
        text = self.run_it("--profile", str(self.unknown))
        self.assertIn("  Not in Sanguity's list (shown tidied or as recorded; most results first)", text)
        self.assertLess(text.index("Likely the same test"), text.index("Not in Sanguity's list"))
        self.assertLess(text.index("Not in Sanguity's list"), text.index("Same test as…"))
        rows = text[text.index("Not in Sanguity's list"):].splitlines()
        self.assertEqual(rows[1].split(), ["Name", "as", "charted", "Shown", "as", "Unit", "Results"])
        self.assertEqual(rows[2].split(), ["HEPATITIS", "Q", "ANTIBODY", "Hepatitis", "Q", "antibody", "S/CO", "3"])
        self.assertEqual(rows[8].split(), ["QUARTZ", "PANEL", "SCORE", "-", "-", "1"])
        self.assertEqual(rows[11].split(), ["ZORBIC", "ACID", "SCORE", "-", "U/L", "1"])
        self.assertNotIn("URINE", text)   # the user's own text
        # the main profile: none renamed; names the list knows (Hemoglobin, HGB, Glucose, ...) aren't listed, nor one
        # charted under one by a match (Ferritin Lvl, as Ferritin); unknown ones shown as charted
        mine = {e["name"]: e for e in self.mine(self.report())["not_in_list"]}
        self.assertEqual(set(mine), {"Hgb Lvl", "Thyroid Stim Hormone", "TSH 3rd Generation", "Urine Color",
                                     "Fasting Blood Sugar", "Glucose Fasting", "Hemoglobin, Blood", "Glucose, Serum"})
        self.assertTrue(all(e["shown"] is None for e in mine.values()), mine)
        self.assertEqual(mine["Hgb Lvl"]["results"], 1)
        self.assertEqual(mine["Hemoglobin, Blood"]["units"], ["g/dL"])

    def test_not_in_list_shows_what_the_records_labnames_do(self):
        """(#1336) The name it says Labs shows is the records' labNames for that name (common.lab_names over the same
        charted names), for every name the user hasn't renamed or kept, sources masked alike."""
        db = dbm.connect()
        try:
            for pid in (self.pid, self.unknown, self.apart):
                names = records.assemble(db, pid)["labNames"]
                kept = NICKS if pid == self.unknown else {}
                for e in self.report("--profile", str(pid))["profiles"][0]["not_in_list"]:
                    if e["name"] in kept or e["name"] in ("ZYMOGEN QV (a source)", "(a source)"):
                        continue   # (the user's own names, and the two whose Labs name isn't printed: below)
                    raw = e["name"].replace("(a source)", f"({CLINIC})")
                    want = names.get(raw)
                    self.assertEqual(e["shown"], want and want.replace(f"({CLINIC})", "(a source)"), (pid, e))
            p = self.report("--profile", str(self.unknown))["profiles"][0]
            self.assertEqual(next(e["shown"] for e in p["not_in_list"] if e["name"] == "PROTEIN, UA"),
                             records.assemble(db, self.unknown)["labNames"]["PROTEIN, UA"])   # a name the user gave reads as it
            self.assertEqual(records.assemble(db, self.unknown)["labNames"].get(f"ZYMOGEN QV {RIDGE.upper()}"),
                             "Zymogen QV tamsin ridge LAB")   # Labs has it: the command doesn't print it
            self.assertEqual(records.assemble(db, self.unknown)["labNames"].get(CLINIC.upper()),
                             "Brightwater fictional clinic")
        finally:
            db.close()

    def test_unreadable_names_are_passed_over(self):
        """(#1336) Settings that can't be read (sealed with another key) leave the user's names unknown, not a crash."""
        from server import crypto, lab_names
        real = settings.stored

        def sealed_elsewhere(*a, **k):
            raise crypto.KeyError_("fixture: sealed with another key")
        try:
            lab_names.settings.stored = sealed_elsewhere
            p = self.report("--profile", str(self.unknown))["profiles"][0]
        finally:
            lab_names.settings.stored = real
        by = {e["name"]: e for e in p["not_in_list"]}
        self.assertEqual(by["Fictional Marker Q"]["shown"], None)   # no rename known: listed, as charted
        self.assertEqual(by["QUARTZ PANEL SCORE"]["shown"], "Quartz panel score")

    def test_read_only(self):
        before = files()
        self.assertEqual(list(before), [config.DB_PATH])   # the app stopped: no -wal, and none made (immutable)
        self.run_it()
        self.run_it("--json", "--profile", str(self.pid))
        self.assertEqual(files(), before)
        # with the app running: another connection mid-write doesn't stop it, and it takes no lock that one waits for
        w = dbm.connect()
        try:
            w.execute("PRAGMA busy_timeout=0")
            w.execute("BEGIN IMMEDIATE")
            w.execute("INSERT INTO meta(k, v) VALUES('lab-names-test', 'x')")
            self.assertIn("Hemoglobin", self.run_it())
            w.execute("COMMIT")
        finally:
            w.close()


    def test_a_write_during_an_immutable_read_reads_again(self):
        """No -wal (nothing has it open for writing: an idle running app too) is read immutable, with no lock; the app
        writing meanwhile means the read is done again, and a second write means it stops and says so."""
        from server import lab_names
        real, calls = lab_names.gather, []

        def writing(times):
            def gather(*a, **k):
                calls.append(1)
                if len(calls) <= times:   # the app writes (and closes: its -wal checkpointed and gone) during the read
                    w = dbm.connect()
                    with dbm.transaction(w):
                        w.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('lab-names-rerun', ?)", (str(len(calls)),))
                    w.close()
                return real(*a, **k)
            return gather

        self.assertFalse(os.path.exists(config.DB_PATH + "-wal"))
        try:
            lab_names.gather = writing(1)
            self.assertIn("Hemoglobin", self.run_it())
            self.assertEqual(len(calls), 2)
            calls.clear()
            lab_names.gather = writing(2)
            with self.assertRaises(SystemExit) as e:
                self.run_it()
            self.assertIn("run lab-names again", str(e.exception.code))
            self.assertEqual(len(calls), 2)
        finally:
            lab_names.gather = real


if __name__ == "__main__":
    unittest.main()
