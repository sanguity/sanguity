#!/usr/bin/env python3
"""A new spelling or LOINC code in lab-aliases.json (#1337): it changes how later imports name a series, and for the
CSV, PDF, CareSpace and MyChart importers its source key ("loinc:<code>"), so

  - a "keep as its own test" remembered for a name, that name then made a spelling of a listed lab, still keeps the
    results of the next import of it where the person chose, and
  - a file imported before one of its names was given a code, previewed again after, has no new results.

Each runs with a copy of the list (SANGUITY_LAB_ALIASES) changed between the imports, as an upgrade would change it.

Fictional data only.

  python3 tests/test_lab_aliases_change.py
"""
import copy, io, json, logging, os, sys, tempfile, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-alias-change-test-")
ALIASES = os.path.join(TMP, "lab-aliases.json")
with open(os.path.join(ROOT, "lab-aliases.json"), encoding="utf-8") as f:
    LIST = json.load(f)
with open(ALIASES, "w", encoding="utf-8") as f:
    json.dump(LIST, f)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), SANGUITY_LAB_ALIASES=ALIASES)
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, db as dbm, main, profiles as prof, uploads   # noqa: E402
from server.importers import common, pdf_labs   # noqa: E402
from tests.whole_records import whole   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow"}
FIX = os.path.join(ROOT, "tests", "fixtures", "importers")
HEAD = "Date,Test,Result,Units,Reference Range,Flag,Panel,LOINC\n"


def csv(*rows):
    return {"labs.csv": HEAD + "".join(",".join(r) + "\n" for r in rows)}


def folder(rel):
    out = {}
    for d, _, names in os.walk(os.path.join(FIX, rel)):
        for n in names:
            with open(os.path.join(d, n), "rb") as f:
                out[os.path.relpath(os.path.join(d, n), os.path.join(FIX, rel)).replace(os.sep, "/")] = f.read()
    return out


def use_list(change=None):
    """lab-aliases.json as the copy LIST, changed by change(labs) when given, read anew by every importer."""
    d = copy.deepcopy(LIST)
    if change:
        change(d["labs"])
    with open(ALIASES, "w", encoding="utf-8") as f:
        json.dump(d, f)
    for fn in (common._aliases_file, common.lab_alias, common.ext_alias, common._by_loinc, common._panels, common.learned_alias):
        fn.cache_clear()
    pdf_labs._cache.clear()


def client():
    return TestClient(main.app, base_url="http://testserver")


class AliasChange(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uid = accounts.create(db, "robin", password=PW["robin"])[0]
        db.close()
        cls.robin = client()
        r = cls.robin.post("/api/login", json={"username": "robin", "password": PW["robin"]}, headers=H)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        use_list()
        cls.ctx.__exit__(None, None, None)

    def tearDown(self):
        use_list()

    def profile(self, name):
        db = dbm.connect()
        try:
            return prof.create_profile(db, f"{name} (fictional)", owner_id=self.uid)
        finally:
            db.close()

    def previewed(self, pid, files):
        db = dbm.connect()
        try:
            up = uploads.create(db, pid, None)
            for rel, data in files.items():
                uploads.add_file(db, pid, up, rel, io.BytesIO(data if isinstance(data, bytes) else data.encode()))
            uploads.finish(db, pid, up)
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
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

    def save(self, pid, j, labs=None):
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", json={"keep": [], "labs": labs or {}}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        done = self.until(pid, j["id"], ("done", "failed", "discarded"))
        self.assertIn(done["state"], ("done", "discarded"), done)
        return done

    def points(self, pid, name):
        return sorted((p[0][:10], p[1]) for s in whole(self.robin, pid)["labs"] if s["name"] == name for p in s["pts"])

    # ---------------------------------------------------------------- a remembered choice

    def test_kept_as_its_own_test_then_made_a_spelling(self):
        """Keep as its own test, remembered for "Zorblatt Ferritin 1337"; the list then makes that name a spelling of
        Ferritin (2276-4): the next import of it still goes to its own series, unasked, and not to Ferritin's."""
        pid = self.profile("Kept then listed")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Ferritin", "80", "ng/mL", "30-400", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-05", "Zorblatt Ferritin 1337", "75", "ng/mL", "30-400", "", "", ""]))
        e = next(e for e in j["labs"] if e["name"] == "Zorblatt Ferritin 1337")
        self.save(pid, j, {e["ref"]: None})
        self.assertEqual(self.points(pid, "Zorblatt Ferritin 1337"), [("2026-02-05", 75)])

        use_list(lambda labs: labs["Ferritin"]["aliases"].append("Zorblatt Ferritin 1337"))
        j = self.previewed(pid, csv(["2026-03-05", "Zorblatt Ferritin 1337", "70", "ng/mL", "30-400", "", "", ""]))
        self.save(pid, j)
        self.assertEqual(self.points(pid, "Zorblatt Ferritin 1337"), [("2026-02-05", 75), ("2026-03-05", 70)])
        self.assertEqual(self.points(pid, "Ferritin"), [("2026-01-05", 80)])

    def test_matched_then_made_a_spelling_of_another_test(self):
        """A match remembered for "Zorblatt Iron 1337" (to Iron), the list then making it a spelling of Ferritin: the
        next import of it still goes to Iron, as chosen, shown at the review as matched before; results typed in under
        it too."""
        pid = self.profile("Matched then listed")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Iron", "90", "ug/dL", "60-170", "", "", ""],
                                              ["2026-01-05", "Ferritin", "80", "ug/dL", "30-400", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-05", "Zorblatt Iron 1337", "85", "ug/dL", "60-170", "", "", ""]))
        e = next(e for e in j["labs"] if e["name"] == "Zorblatt Iron 1337")
        self.save(pid, j, {e["ref"]: "Iron"})

        use_list(lambda labs: labs["Ferritin"]["aliases"].append("Zorblatt Iron 1337"))
        j = self.previewed(pid, csv(["2026-03-05", "Zorblatt Iron 1337", "88", "ug/dL", "60-170", "", "", ""]))
        self.assertEqual(next(e for e in j["labs"] if e["name"] == "Zorblatt Iron 1337")["before"], {"target": "Iron"})
        self.save(pid, j)
        rows = [{"date": "2026-04-05", "test": "Zorblatt Iron 1337", "value": "87", "unit": "ug/dL"}]
        r = self.robin.post(f"/api/profiles/{pid}/manual", json={"rows": rows, "items": [], "save": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.points(pid, "Iron"), [("2026-01-05", 90), ("2026-02-05", 85), ("2026-03-05", 88), ("2026-04-05", 87)])
        self.assertEqual(self.points(pid, "Ferritin"), [("2026-01-05", 80)])

    def test_matched_then_its_name_listed_with_a_code(self):
        """A match remembered for "Zorblatt Index 1337" (to Iron), the list then giving that very name a LOINC code: its
        next import still goes to Iron. (The code would key the series by it, and the choice remembered without
        one wouldn't be found.)"""
        pid = self.profile("Matched then coded")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Iron", "90", "ug/dL", "60-170", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-05", "Zorblatt Index 1337", "85", "ug/dL", "60-170", "", "", ""]))
        e = next(e for e in j["labs"] if e["name"] == "Zorblatt Index 1337")
        self.save(pid, j, {e["ref"]: "Iron"})
        use_list(lambda labs: labs.update({"Zorblatt Index 1337": {"loinc": "2498-4", "aliases": []}}))
        j = self.previewed(pid, csv(["2026-03-05", "Zorblatt Index 1337", "88", "ug/dL", "60-170", "", "", ""]))
        self.save(pid, j)
        self.assertEqual(self.points(pid, "Iron"), [("2026-01-05", 90), ("2026-02-05", 85), ("2026-03-05", 88)])
        self.assertEqual(self.points(pid, "Zorblatt Index 1337"), [])

    def test_a_coded_name_matched_then_made_a_spelling_of_a_test_of_another_code(self):
        """(#1954) A match remembered for "Zorblatt Iron 1954" with a code the list doesn't list (2498-4, to Iron), the
        list then making that name a spelling of Ferritin (2276-4): its next import still goes to Iron, as chosen. A
        name the list gives a lab of another code is told apart by its code ("Zorblatt Iron 1954 (LOINC 2498-4)"), so
        it's read as reported, as #1337 reads a name the list has made a spelling since, or the choice wouldn't be
        found."""
        pid = self.profile("Coded, matched, then listed")
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Iron", "90", "ug/dL", "60-170", "", "", ""],
                                              ["2026-01-05", "Ferritin", "80", "ug/dL", "30-400", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-05", "Zorblatt Iron 1954", "85", "ug/dL", "60-170", "", "", "2498-4"]))
        e = next(e for e in j["labs"] if e["name"] == "Zorblatt Iron 1954")
        self.save(pid, j, {e["ref"]: "Iron"})

        use_list(lambda labs: labs["Ferritin"]["aliases"].append("Zorblatt Iron 1954"))
        j = self.previewed(pid, csv(["2026-03-05", "Zorblatt Iron 1954", "88", "ug/dL", "60-170", "", "", "2498-4"]))
        self.assertEqual(next(e for e in j["labs"] if e["name"] == "Zorblatt Iron 1954")["before"], {"target": "Iron"})
        self.save(pid, j)
        self.assertEqual(self.points(pid, "Iron"), [("2026-01-05", 90), ("2026-02-05", 85), ("2026-03-05", 88)])
        self.assertEqual(self.points(pid, "Ferritin"), [("2026-01-05", 80)])

    # ---------------------------------------------------------------- a re-upload

    def again_nothing_new(self, name, files, change):
        pid = self.profile(name)
        first = self.previewed(pid, files)
        self.assertGreater(first["counts"]["results"], 0)
        self.save(pid, first)
        use_list(change)
        again = self.previewed(pid, files)
        self.assertEqual(again["counts"]["results"], 0, again["counts"])
        self.assertEqual(again["duplicates"]["results"], first["counts"]["results"])
        self.assertFalse(again["new"], again)

    def test_a_csv_again_after_a_name_was_given_a_code(self):
        rows = csv(["2026-02-05", "Zorblatt Index 1337", "4", "ng/dL", "1-5", "", "", ""],
                   ["2026-02-05", "Urine Clarity 1337", "Clear", "", "Clear", "", "Urinalysis", ""])
        files = {**folder("csv/us_comma"), **{"more.csv": rows["labs.csv"]}}

        def coded(labs):
            labs["Zorblatt Index 1337"] = {"loinc": "1742-6", "aliases": []}
            labs["Urine Clarity 1337"] = {"loinc": "5767-9", "aliases": []}
            labs["Urine Protein"] = {"loinc": "2888-6", "aliases": []}
            labs.pop("ALT", None)
        self.again_nothing_new("CSV", files, coded)

    def test_a_pdf_again_after_a_name_was_given_a_code(self):
        def coded(labs):
            labs["Vitamin D, 25-Hydroxy"] = {"loinc": "62292-8", "aliases": []}
            labs["eGFR"] = {"loinc": "98979-8", "aliases": []}
        self.again_nothing_new("PDF", folder("pdf-labs/labcorp"), coded)

    def test_a_carespace_export_again_after_a_name_was_given_a_code(self):
        self.again_nothing_new("CareSpace", folder("carespace/full"),
                               lambda labs: labs.update({"Urine color": {"loinc": "5778-6", "aliases": []}}))

    def test_a_mychart_export_again_after_a_name_was_given_a_code(self):
        self.again_nothing_new("MyChart", folder("epic-mychart/willowbrook-export"),
                               lambda labs: labs.update({"Cellularity": {"loinc": "11150-0", "aliases": []}}))

    # ---------------------------------------------------------------- saved before the list knew a spelling (#1695)

    @staticmethod
    def without_liver_spellings(labs):
        """the list as it was before it knew ALT's and AST's other names"""
        for n in ("ALT", "AST"):
            labs[n]["aliases"] = []

    PANEL = "Comprehensive metabolic panel"

    def test_saved_under_a_spelling_the_list_learned_since(self):
        """"ALT (SGPT)" and "AST (SGOT)" saved from a metabolic panel before the list knew them as ALT's and AST's, beside
        the ALT and AST another source gave: once the list knows them, the records as served chart them as ALT and AST,
        without importing anything again, and so do the tests a lab name match is made to and found by; what's stored
        keeps the names each import gave"""
        from server import labmap, records
        use_list(self.without_liver_spellings)
        pid = self.profile("Saved before the spelling")
        self.save(pid, self.previewed(pid, csv(*[[d, t, v, "U/L", r, "", t, ""] for d in ("2026-01-10", "2026-04-10")
                                                 for t, v, r in (("ALT", "29", "7 - 56"), ("AST", "25", "10 - 40"))])))
        self.save(pid, self.previewed(pid, csv(["2026-03-02", "Sodium", "140", "mmol/L", "136 - 145", "", self.PANEL, ""],
                                               ["2026-03-02", "ALT (SGPT)", "31", "U/L", "7 - 56", "", self.PANEL, ""],
                                               ["2026-03-02", "AST (SGOT)", "27", "U/L", "10 - 40", "", self.PANEL, ""])))
        self.assertEqual(self.points(pid, "ALT (SGPT)"), [("2026-03-02", 31)], "charted apart before")

        use_list()
        records.forget()   # (as a restart into the new list does)
        self.assertEqual(self.points(pid, "ALT (SGPT)"), [])
        self.assertEqual(self.points(pid, "AST (SGOT)"), [])
        self.assertEqual(self.points(pid, "ALT"), [("2026-01-10", 29), ("2026-03-02", 31), ("2026-04-10", 29)])
        self.assertEqual(self.points(pid, "AST"), [("2026-01-10", 25), ("2026-03-02", 27), ("2026-04-10", 25)])
        db = dbm.connect()
        try:
            stored = {s["name"] for s in records.assemble(db, pid, raw=True)["labs"]}
            tests = {t["name"] for t in labmap.tests(db, pid)}
            found = {ident[1] for ident in labmap.charted_as(db, pid, "ALT")}
        finally:
            db.close()
        self.assertTrue({"ALT (SGPT)", "AST (SGOT)", "ALT", "AST"} <= stored, stored)
        self.assertFalse({"ALT (SGPT)", "AST (SGOT)"} & tests, tests)
        self.assertEqual(found, {"ALT", "ALT (SGPT)"})

    def test_kept_as_its_own_test_stays_apart_once_the_list_learns_its_name(self):
        """"SGPT" kept as its own test by a choice remembered for it, then the list making it a spelling of ALT: still
        charted apart, as chosen"""
        from server import records
        use_list(self.without_liver_spellings)
        pid = self.profile("Kept before the spelling")
        self.save(pid, self.previewed(pid, csv(["2026-01-10", "ALT", "29", "U/L", "7 - 56", "", "", ""])))
        j = self.previewed(pid, csv(["2026-02-10", "SGPT", "33", "U/L", "7 - 56", "", "", ""]))
        self.save(pid, j, {next(e for e in j["labs"] if e["name"] == "SGPT")["ref"]: None})
        use_list()
        records.forget()
        self.assertEqual(self.points(pid, "SGPT"), [("2026-02-10", 33)])
        self.assertEqual(self.points(pid, "ALT"), [("2026-01-10", 29)])

    def test_alone_under_a_spelling_the_list_learned_it_keeps_its_chart(self):
        """"ALT (SGPT)" saved before the list knew it, with no ALT beside it: charted as it was (a name the person may
        have given ranges or a name of their own), and ALT imported after joins it, one chart (#1102's rule)"""
        from server import records
        use_list(self.without_liver_spellings)
        pid = self.profile("Alone under the spelling")
        self.save(pid, self.previewed(pid, csv(["2026-03-02", "ALT (SGPT)", "31", "U/L", "7 - 56", "", self.PANEL, ""])))
        use_list()
        records.forget()
        self.assertEqual(self.points(pid, "ALT (SGPT)"), [("2026-03-02", 31)])
        self.save(pid, self.previewed(pid, csv(["2026-04-10", "ALT", "29", "U/L", "7 - 56", "", "", ""])))
        self.assertEqual(self.points(pid, "ALT (SGPT)"), [("2026-03-02", 31), ("2026-04-10", 29)])
        self.assertEqual(self.points(pid, "ALT"), [])

    def test_a_csv_again_once_the_list_knows_its_spelling(self):
        """A CSV with "ALT (SGPT)" saved before the list knew it, uploaded again after: nothing new"""
        files = csv(["2026-03-02", "ALT (SGPT)", "31", "U/L", "7 - 56", "", self.PANEL, ""],
                    ["2026-03-02", "AST (SGOT)", "27", "U/L", "10 - 40", "", self.PANEL, ""])
        use_list(self.without_liver_spellings)
        self.again_nothing_new("CSV spelled", files, None)

    def test_settings_saved_under_a_learned_spelling_apply_to_its_test(self):
        """A name, a range for results without one, key labs, Labs' first labs, a saved view and a share link's pick saved
        under "ALT (SGPT)" and "AST (SGOT)" before the list knew them: once they're charted as ALT and AST, each applies to
        the test where the test has none of its own (AST's own name, range and key-lab place win), so nothing set
        disappears; what's saved stays as it was. A share link made before keeps showing only what it showed (those
        results saved under the name it picked), now by the test's name; one made since that picks ALT shows all of it"""
        from server import records, settings as st
        use_list(self.without_liver_spellings)
        pid = self.profile("Settings before the spelling")
        self.save(pid, self.previewed(pid, csv(["2026-01-10", "ALT", "29", "U/L", "", "", "", ""], ["2026-01-10", "AST", "25", "U/L", "", "", "", ""])))
        self.save(pid, self.previewed(pid, csv(["2026-03-02", "Sodium", "140", "mmol/L", "136 - 145", "", self.PANEL, ""],
                                               ["2026-03-02", "ALT (SGPT)", "31", "U/L", "", "", self.PANEL, ""],
                                               ["2026-03-02", "AST (SGOT)", "27", "U/L", "", "", self.PANEL, ""])))
        put = {"labNicknames": {"ALT (SGPT)": "Fictional liver enzyme A", "AST (SGOT)": "Fictional liver enzyme B", "AST": "AST of its own"},
               "overview.keyLabs": ["ALT (SGPT)", "Sodium, Blood", "AST (SGOT)", "AST"],
               "trends.defaultLabs": ["ALT (SGPT)"],
               "trends.views": [{"name": "Liver (fictional)", "labs": ["AST (SGOT)", "ALT (SGPT)"], "default": False}],
               "ranges.overrides": [{"lab": "ALT (SGPT)", "unit": "U/L", "sex": "any", "low": 7, "high": 40},
                                    {"lab": "AST (SGOT)", "unit": "U/L", "sex": "any", "low": 1, "high": 2},
                                    {"lab": "AST", "unit": "U/L", "sex": "any", "low": 10, "high": 35}]}
        for k, v in put.items():
            r = self.robin.put(f"/api/profiles/{pid}/settings/{k}", json={"value": v}, headers=H)
            self.assertEqual(r.status_code, 200, (k, r.text))
        old = {n: self.link(pid, [n], before=True) for n in ("ALT (SGPT)", "ALT")}

        use_list()
        records.forget()
        cfg = self.robin.get(f"/api/profiles/{pid}/settings").json()
        nick = cfg["labNicknames"]
        self.assertEqual((nick.get("ALT"), nick.get("AST")), ("Fictional liver enzyme A", "AST of its own"))
        self.assertEqual(cfg["overview"]["keyLabs"], ["ALT", "Sodium, Blood", "AST"])
        self.assertEqual(cfg["trends"]["defaultLabs"], ["ALT"])
        self.assertEqual(cfg["trends"]["views"][0]["labs"], ["AST", "ALT"])
        rows = {(x["lab"], x["low"], x["high"]) for x in cfg["ranges"]["overrides"]}
        self.assertIn(("ALT", 7, 40), rows)
        self.assertEqual({x for x in rows if x[0] == "AST"}, {("AST", 10, 35)})
        db = dbm.connect()
        try:
            stored = st.stored(db, "profile", pid)
        finally:
            db.close()
        self.assertEqual(stored["overview.keyLabs"], put["overview.keyLabs"], "what's saved stays as it was")
        self.assertNotIn("ALT", stored["labNicknames"])
        seen = lambda token: [(x["name"], x["label"], [p["t"][:10] for p in x["results"]])   # noqa: E731
                              for x in client().post("/api/share/view", json={"token": token}, headers=H).json()["results"]]
        self.assertEqual(seen(old["ALT (SGPT)"]), [("ALT", "Fictional liver enzyme A", ["2026-03-02"])], "only what it showed, by the test's name")
        self.assertEqual(seen(old["ALT"]), [("ALT", "Fictional liver enzyme A", ["2026-01-10"])], "only what it showed")
        self.assertEqual(seen(self.link(pid, ["ALT"])), [("ALT", "Fictional liver enzyme A", ["2026-03-02", "2026-01-10"])], "a new link: all of ALT")

    # ---------------------------------------------------------------- settings carried over, changed (#1695, round 3)

    def joined_with_settings(self, name, put):
        """A profile with ALT from one source and "ALT (SGPT)" from a metabolic panel saved before the list knew it,
        put saved under the old names; then the list as it is now. Its id."""
        from server import records
        use_list(self.without_liver_spellings)
        pid = self.profile(name)
        self.save(pid, self.previewed(pid, csv(["2026-01-10", "ALT", "29", "U/L", "", "", "", ""])))
        self.save(pid, self.previewed(pid, csv(["2026-03-02", "Sodium", "140", "mmol/L", "136 - 145", "", self.PANEL, ""],
                                               ["2026-03-02", "ALT (SGPT)", "31", "U/L", "", "", self.PANEL, ""])))
        for k, v in put.items():
            r = self.robin.put(f"/api/profiles/{pid}/settings/{k}", json={"value": v}, headers=H)
            self.assertEqual(r.status_code, 200, (k, r.text))
        use_list()
        records.forget()
        return pid

    def cfg(self, pid):
        return self.robin.get(f"/api/profiles/{pid}/settings").json()

    def stored(self, pid):
        from server import settings as st
        db = dbm.connect()
        try:
            return st.stored(db, "profile", pid)
        finally:
            db.close()

    SAVED = {"labNicknames": {"ALT (SGPT)": "Fictional liver enzyme A"}, "overview.keyLabs": ["ALT (SGPT)", "Sodium, Blood"],
             "trends.defaultLabs": ["ALT (SGPT)"], "trends.views": [{"name": "Liver (fictional)", "labs": ["ALT (SGPT)"], "default": False}],
             "ranges.overrides": [{"lab": "ALT (SGPT)", "unit": "U/L", "sex": "any", "low": 7, "high": 40}]}

    @staticmethod
    def dig(cfg, key):
        for k in key.split("."):
            cfg = cfg[k]
        return cfg

    def test_a_carried_setting_changed_as_read_is_saved(self):
        """A page that changes a setting carried over (Labs' saved views, a name, key labs, Labs' first labs, a range)
        sends it with the value it read, the carried one: it's saved, not refused as changed since (409) every time; the
        Settings screen's, sent with the value as stored, is saved too"""
        pid = self.joined_with_settings("Saved as read", self.SAVED)
        changed = {"labNicknames": lambda v: {**v, "Sodium, Blood": "Fictional sodium"},
                   "overview.keyLabs": lambda v: v + ["Hemoglobin"],
                   "trends.defaultLabs": lambda v: v + ["Hemoglobin"],
                   "trends.views": lambda v: v + [{"name": "Another (fictional)", "labs": ["Sodium, Blood"], "default": False}],
                   "ranges.overrides": lambda v: v + [{"lab": "Sodium, Blood", "unit": "mmol/L", "sex": "any", "low": 135, "high": 145}]}
        for key, change in changed.items():
            was = self.dig(self.cfg(pid), key)
            r = self.robin.put(f"/api/profiles/{pid}/settings/{key}", json={"value": change(was), "was": was}, headers=H)
            self.assertEqual(r.status_code, 200, (key, r.text))
        pid = self.joined_with_settings("Saved as stored", self.SAVED)
        for key, change in changed.items():
            was = self.stored(pid)[key]
            r = self.robin.put(f"/api/profiles/{pid}/settings/{key}", json={"value": change(was), "was": was}, headers=H)
            self.assertEqual(r.status_code, 200, (key, r.text))
            self.assertIn("ALT", json.dumps(self.dig(self.cfg(pid), key)), (key, "what it carried kept"))

    def test_a_carried_setting_sent_with_was_before_as_read(self):   # #1730
        """A carried setting's change sent as the page is left while one is on its way (was_before, #1730): was_before
        the carried value as the page read it, "was" another: saved as_read, as the same sent with that "was" is"""
        drop = {"labNicknames": lambda v: {k: x for k, x in v.items() if k != "ALT"},
                "overview.keyLabs": lambda v: [x for x in v if x != "ALT"],
                "trends.defaultLabs": lambda v: [x for x in v if x != "ALT"],
                "trends.views": lambda v: [{**x, "labs": ["Sodium, Blood"]} for x in v],
                "ranges.overrides": lambda v: [x for x in v if x["lab"] != "ALT"]}
        got = {}
        for how in ("was", "was_before"):
            pid = self.joined_with_settings(f"Sent with {how}", self.SAVED)
            for key, change in drop.items():
                read = self.dig(self.cfg(pid), key)
                body = {"value": change(read), "was": read} if how == "was" else {"value": change(read), "was": "stale (fictional)", "was_before": read}
                r = self.robin.put(f"/api/profiles/{pid}/settings/{key}", json=body, headers=H)
                self.assertEqual(r.status_code, 200, (how, key, r.text))
            got[how] = {k: self.stored(pid)[k] for k in drop}
        self.assertNotIn("ALT", json.dumps(got["was"]), "cleared as read: stays cleared")
        self.assertEqual(got["was_before"], got["was"])

    def test_a_carried_setting_cleared_or_renamed_stays_so(self):
        """A name, key lab, first lab, view's lab or range carried over to ALT, cleared or changed from a page: the change
        is ALT's own, and the entry under "ALT (SGPT)" it came from goes, so it doesn't come back"""
        pid = self.joined_with_settings("Cleared", self.SAVED)
        r = self.robin.put(f"/api/profiles/{pid}/settings/labNicknames/name", json={"name": "ALT", "to": ""}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("ALT", self.cfg(pid)["labNicknames"], "cleared from Labs: stays cleared")
        self.assertNotIn("ALT (SGPT)", self.stored(pid)["labNicknames"])
        r = self.robin.put(f"/api/profiles/{pid}/settings/labNicknames/name", json={"name": "ALT", "to": "Fictional enzyme"}, headers=H)
        self.assertEqual(self.cfg(pid)["labNicknames"].get("ALT"), "Fictional enzyme", "renamed: stays so")
        for key, drop in (("overview.keyLabs", lambda v: [x for x in v if x != "ALT"]), ("trends.defaultLabs", lambda v: [x for x in v if x != "ALT"]),
                          ("trends.views", lambda v: [{**x, "labs": ["Sodium, Blood"]} for x in v]),
                          ("ranges.overrides", lambda v: [x for x in v if x["lab"] != "ALT"])):
            was = self.dig(self.cfg(pid), key)
            r = self.robin.put(f"/api/profiles/{pid}/settings/{key}", json={"value": drop(was), "was": was}, headers=H)
            self.assertEqual(r.status_code, 200, (key, r.text))
            self.assertNotIn("ALT", json.dumps(self.dig(self.cfg(pid), key)), (key, "cleared: stays cleared"))
            self.assertNotIn("ALT (SGPT)", json.dumps(self.stored(pid)[key]), key)
        pid = self.joined_with_settings("Cleared on Settings", self.SAVED)
        was = self.stored(pid)["labNicknames"]
        r = self.robin.put(f"/api/profiles/{pid}/settings/labNicknames", json={"value": {}, "was": was}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("ALT", self.cfg(pid)["labNicknames"], "its entry taken away on the Settings screen: gone")

    def test_two_spellings_carried_onto_one_test_once(self):
        """"SGPT" and "ALT (SGPT)" both charted as ALT, each with a name, a range and a key-lab place: ALT has the one of
        the spelling with the more results, once (no two ranges, no lab twice)"""
        from server import records
        use_list(self.without_liver_spellings)
        pid = self.profile("Two spellings")
        self.save(pid, self.previewed(pid, csv(["2026-01-10", "ALT", "29", "U/L", "", "", "", ""])))
        self.save(pid, self.previewed(pid, csv(["2026-02-02", "SGPT", "30", "U/L", "", "", "", ""])))
        self.save(pid, self.previewed(pid, csv(["2026-03-02", "ALT (SGPT)", "31", "U/L", "", "", self.PANEL, ""],
                                               ["2026-04-02", "ALT (SGPT)", "32", "U/L", "", "", self.PANEL, ""])))
        put = {"labNicknames": {"SGPT": "From SGPT", "ALT (SGPT)": "From the panel"}, "overview.keyLabs": ["SGPT", "ALT (SGPT)"],
               "ranges.overrides": [{"lab": "SGPT", "unit": "U/L", "sex": "any", "low": 1, "high": 2},
                                    {"lab": "ALT (SGPT)", "unit": "U/L", "sex": "any", "low": 7, "high": 40}]}
        for k, v in put.items():
            self.assertEqual(self.robin.put(f"/api/profiles/{pid}/settings/{k}", json={"value": v}, headers=H).status_code, 200, k)
        use_list()
        records.forget()
        cfg = self.cfg(pid)
        self.assertEqual(cfg["labNicknames"].get("ALT"), "From the panel")
        self.assertEqual(cfg["overview"]["keyLabs"], ["ALT"])
        self.assertEqual([(x["low"], x["high"]) for x in cfg["ranges"]["overrides"] if x["lab"] == "ALT"], [(7, 40)])

    def test_a_link_made_since_picking_a_spelling_shows_its_test(self):
        """A share link made since, picking "ALT (SGPT)" while it was the only ALT the profile charted: once it's charted
        as ALT, the link shows ALT (all of it), not nothing"""
        from server import records
        use_list(self.without_liver_spellings)
        pid = self.profile("Link made since")
        self.save(pid, self.previewed(pid, csv(["2026-03-02", "ALT (SGPT)", "31", "U/L", "", "", self.PANEL, ""])))
        token = self.link(pid, ["ALT (SGPT)"])
        self.save(pid, self.previewed(pid, csv(["2026-01-10", "ALT", "29", "U/L", "", "", "", ""])))
        use_list()
        records.forget()
        got = client().post("/api/share/view", json={"token": token}, headers=H).json()["results"]
        self.assertEqual([(x["name"], [p["t"][:10] for p in x["results"]]) for x in got], [("ALT", ["2026-03-02", "2026-01-10"])])

    def test_a_urinalysis_saved_before_it_was_told_apart_is_found_as_here(self):
        """A file whose urine results were charted with the blood test's, uploaded again: nothing is new, and what's
        charted stays where it was. A new urinalysis is charted apart, each drawer row with its own chart; then the first again:
        still nothing new."""
        from unittest import mock
        from server import preview, records
        from server.importers import csv_labs
        use_list()

        def parsed(*rows):
            path = os.path.join(TMP, "urine.csv")
            with open(path, "w", encoding="utf-8") as f:
                f.write(HEAD + "".join(",".join(r) + "\n" for r in rows))
            return csv_labs.parse({"urine.csv": path})["data"]
        old = (["2026-03-02", "Glucose", "95", "mg/dL", "", "", "CMP", ""], ["2026-03-02", "Glucose", "250", "mg/dL", "", "", "Urinalysis", ""],
               ["2026-03-02", "WBC", "12", "/HPF", "", "", "Urinalysis", ""], ["2026-03-02", "WBC", "6.1", "K/uL", "", "", "CBC", ""],
               ["2026-03-02", "Bilirubin, Total", "Negative", "", "", "", "Urinalysis", ""],
               ["2026-03-02", "Hemoglobin", "13.9", "g/dL", "", "", "CBC", ""], ["2026-03-02", "Hemoglobin", "0.03", "mg/dL", "", "", "Urinalysis", ""])
        new = (["2026-04-02", "Glucose", "Negative", "", "Negative", "", "Urinalysis", ""], ["2026-04-02", "WBC", "5", "/HPF", "0-5", "", "Urinalysis", ""],
               ["2026-04-02", "RBC", "5", "/HPF", "0-2", "H", "Urinalysis", ""], ["2026-04-02", "Hemoglobin", "Negative", "", "Negative", "", "Urinalysis", ""])
        pid = self.profile("Urine before")
        db = dbm.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            with mock.patch.object(common, "specimen_said", lambda *a, **k: ""):   # weakened: records as a version before this one saved them
                with mock.patch.object(csv_labs, "specimen_said", lambda *a: ""):   # weakened: the same
                    records.store(db, pid, parsed(*old), "upload", "csv")
            before = {s["name"]: len(s["pts"]) for s in records.assemble(db, pid)["labs"]}
            self.assertEqual(before["Glucose, Blood"], 2)

            def fresh(data):
                kept = preview.trim(data, preview.find(db, pid, "csv", data))
                return kept, sum(len(s.get("pts") or []) + len(s.get("txt") or []) for s in kept["labs"])
            self.assertEqual(fresh(parsed(*old))[1], 0)
            kept, n = fresh(parsed(*new))
            self.assertEqual(n, 4)   # (owner OK 2026-12-24)
            records.store(db, pid, kept, "upload", "csv")
            self.assertEqual(fresh(parsed(*old))[1], 0, "after the new chart's key is known too")
            self.assertEqual(fresh(parsed(*new))[1], 0)
            data = records.assemble(db, pid)
        finally:
            db.execute("ROLLBACK")
            db.close()
        labs = {(s["name"], s["unit"]): s for s in data["labs"]}
        self.assertEqual(len(labs[("Glucose, Blood", "mg/dL")]["pts"]), 2, "what was saved stays where it was")
        self.assertEqual([t[1] for t in labs[("Glucose (urine)", "")]["txt"]], ["Negative"])
        self.assertEqual([[t[1] for t in s["txt"]] for (n, _), s in labs.items() if n == "Hemoglobin (urine)"], [["Negative"]])
        self.assertEqual([p[1] for (n, _), s in labs.items() if n.startswith("Hemoglobin") for p in s["pts"]], [13.9, 0.03])
        rows = {r[0]: n for e in data["events"] if e["k"] == "labitem" and e["t"].startswith("2026-04-02")
                for r, n in zip(data["details"][str(e["id"])]["rows"], data["details"][str(e["id"])].get("series") or [None])}
        self.assertEqual(rows, {"Glucose": None, "WBC": "WBC (urine)", "RBC": "RBC (urine)", "Hemoglobin": None})   # (owner OK 2026-12-24)

    def test_a_pdf_or_a_fhir_file_saved_before_is_found_as_here(self):
        """The same of a PDF holding a blood panel and a urinalysis whose glucose is words alone, and of FHIR records that
        name the specimen only on each result: beside a blood glucose, uploaded again, neither has anything new."""
        import types
        from unittest import mock
        from server import importers, preview, records
        use_list()
        gen = types.ModuleType("pdf_fixture_generator")   # (run from source: no __pycache__ among the fixtures)
        gen.__file__ = os.path.join(FIX, "pdf-labs", "generate.py")
        with open(gen.__file__, encoding="utf-8") as f:
            exec(compile(f.read(), gen.__file__, "exec"), gen.__dict__)
        pdf, bundles = os.path.join(TMP, "both.pdf"), []
        gen.write(pdf, gen.quest([("COMPREHENSIVE METABOLIC PANEL", None), ("GLUCOSE", "88", "", "65-99", "mg/dL"), ("CREATININE", "0.90", "", "0.50-1.05", "mg/dL"),
                                  ("URINALYSIS, COMPLETE", None), ("GLUCOSE", "3+", "A", "NEGATIVE", ""), ("MICROALBUMIN, RANDOM URINE", None), ("CREATININE", "110", "", "20-275", "mg/dL")]))
        obs = lambda i, value, specimen: {"resource": {"resourceType": "Observation", "id": i, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],   # noqa: E731
                                                       "code": {"text": "Glucose", "coding": [{"system": "urn:lab", "code": "GLU"}]}, "specimen": specimen,
                                                       "effectiveDateTime": "2026-03-04T08:00:00Z", **value}}
        number = lambda v: {"valueQuantity": {"value": v, "unit": "mg/dL"}}   # noqa: E731
        kind = lambda i, text: {"resource": {"resourceType": "Specimen", "id": i, "type": {"text": text}}}   # noqa: E731
        report = {"resource": {"resourceType": "DiagnosticReport", "id": "r", "status": "final", "code": {"text": "Lab results"}, "effectiveDateTime": "2026-03-04T08:00:00Z",
                               "result": [{"reference": "Observation/a"}, {"reference": "Observation/b"}]}}
        for n, entries in enumerate(([obs("a", number(95), {"display": "Venous blood"}), obs("b", number(250), {"display": "Urine"})],
                                     [kind("s", "Blood"), kind("u", "Urine"), obs("a", number(95), {"reference": "Specimen/s"}), obs("b", number(250), {"reference": "Specimen/u"}), report],
                                     [obs("a", number(95), {"display": "Venous blood"}), obs("b", {"valueString": "3+"}, {"display": "Urine"})])):
            bundles.append(os.path.join(TMP, f"b{n}.json"))
            with open(bundles[-1], "w", encoding="utf-8") as f:
                json.dump({"resourceType": "Bundle", "type": "collection", "entry": entries}, f)
        for fmt, path in (("pdf-labs", pdf), *(("fhir", b) for b in bundles)):
            with self.subTest(os.path.basename(path)):
                def read():
                    pdf_labs._cache.clear()
                    return importers.run({os.path.basename(path): path})["data"]   # noqa: B023 (called now)
                pid = self.profile("Before " + os.path.basename(path))
                db = dbm.connect()
                try:
                    db.execute("BEGIN IMMEDIATE")
                    with mock.patch.object(common, "specimen_said", lambda *a, **k: ""):   # weakened: records as a version before this one saved them
                        records.store(db, pid, read(), "upload", fmt)
                    before = records.assemble(db, pid)
                    self.assertFalse([s["name"] for s in before["labs"] if "(urine)" in s["name"]])
                    data = read()
                    self.assertTrue([s["name"] for s in data["labs"] if "(urine)" in s["name"]])
                    kept = preview.trim(data, preview.find(db, pid, fmt, data))
                    self.assertEqual([(s["name"], s.get("pts"), s.get("txt")) for s in kept["labs"] if s.get("pts") or s.get("txt")], [])
                    self.assertEqual([e["title"] for e in kept["events"]], [])
                finally:
                    db.execute("ROLLBACK")
                    db.close()

    # what the next tests' files say: a blood and a urine result of one test, saved before they were told apart
    URINE_CSV = {"labs.csv": HEAD + "".join(f"{r}\n" for r in ("2026-03-02,Hemoglobin,13.9,g/dL,,,CBC,", "2026-03-02,Hemoglobin,3,mg/dL,,,Urinalysis,",
                                                              "2026-03-04,Hemoglobin,2,mg/dL,,,Urinalysis,"))}
    TWO_UNITS = {"labs.csv": URINE_CSV["labs.csv"] + "2026-03-05,Hemoglobin,0.1,g/dL,,,UA,\n"}

    @staticmethod
    def named_only(*rows, code=False, first=0, day="2026-03-04", report=False):
        """A FHIR file of results with a name and a specimen, and no code or a lab's own: [(test, value, unit, specimen)],
        their ids numbered from first (None: with none); report: in a report of theirs."""
        obs = [{"resourceType": "Observation", **({} if first is None else {"id": f"n{i}"}), "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                "code": {"text": name, **({"coding": [{"system": "urn:lab", "code": name[:3]}]} if code else {})},
                "specimen": {"display": of}, "effectiveDateTime": f"{day}T08:00:00Z", **({"valueString": v} if isinstance(v, str) else {"valueQuantity": {"value": v, "unit": u}})}
               for i, (name, v, u, of) in enumerate(rows, first or 0)]
        held = [{"resourceType": "DiagnosticReport", "id": "r", "status": "final", "code": {"text": "Lab panel"}, "effectiveDateTime": f"{day}T08:00:00Z",
                 "result": [{"reference": f"Observation/{o['id']}"} for o in obs]}] if report else []
        return {"b.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in obs + held]})}

    def saved_before(self, name, fmt, files, matched=None):
        """A profile with these files' records as a version before urine results were told apart saved them, those in
        mg/dL put with the test matched in its review, a match remembered."""
        from unittest import mock
        from server import importers, labmap, records
        from server.importers import csv_labs
        use_list()
        pid, src = self.profile(name), tempfile.mkdtemp(dir=TMP)
        for n, body in files.items():
            with open(os.path.join(src, n), "w", encoding="utf-8") as f:
                f.write(body)
        with mock.patch.object(common, "specimen_said", lambda *a, **k: ""), mock.patch.object(csv_labs, "specimen_said", lambda *a: ""):   # weakened: records as a version before this one saved them
            data = importers.get(fmt).parse(importers.files_in(src))["data"]
        self.assertFalse([s["name"] for s in data["labs"] if "(urine)" in s["name"]])
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                if matched:
                    picked = {f"s:{i}": matched for i, s in enumerate(data["labs"]) if s["unit"] == "mg/dL"}
                    self.assertEqual(labmap.keep_review(db, pid, fmt, data, picked, None), 1)
                    data = labmap.apply(data, picked)
                records.store(db, pid, data, "upload", fmt=fmt)
        finally:
            db.close()
        return pid

    def rows_here(self, pid):
        """The records of the rows of a profile's lab events."""
        return {k for d in whole(self.robin, pid)["details"].values() if d.get("type") == "result" for k in d.get("keys") or []}

    def nothing_new(self, pid, files):
        before = [(s["name"], s["unit"], s["pts"], s.get("txt")) for s in whole(self.robin, pid)["labs"]]
        j = self.previewed(pid, files)
        self.assertEqual((j["counts"]["results"], j["units"], j["labs"], j["new"]), (0, [], [], False), j["duplicates"])
        self.save(pid, j)
        self.assertEqual([(s["name"], s["unit"], s["pts"], s.get("txt")) for s in whole(self.robin, pid)["labs"]], before)

    def test_urine_results_with_only_a_name_saved_before_are_found_as_here(self):
        """FHIR results with no code of any kind, so whose series have no key: uploaded again, nothing is new."""
        for test, blood, unit in (("Hemoglobin", 13.9, "g/dL"), ("Glucose", 95, "mg/dL")):
            for what, rows in (("alone", [(test, 3, "mg/dL", "Urine")]), ("beside blood", [(test, blood, unit, "Blood"), (test, 3, "mg/dL", "Urine")]),
                               ("in words", [(test, blood, unit, "Blood"), (test, "Negative", "", "Urine")])):
                with self.subTest(test=test, what=what):
                    files = self.named_only(*rows)
                    self.nothing_new(self.saved_before(f"{test} {what}", "fhir", files), files)

    def test_urine_results_in_two_units_saved_before_are_found_as_here(self):
        """A second unit's series is named for it too, "Hemoglobin (urine) (g/dl)": nothing new, and no unit question."""
        self.nothing_new(self.saved_before("Two urine units", "csv", self.TWO_UNITS), self.TWO_UNITS)

    def test_a_new_urine_result_with_only_a_name_is_still_added(self):
        """Beside those saved before, one that isn't here yet is new."""
        pid = self.saved_before("New beside old", "fhir", self.named_only(("Hemoglobin", 3, "mg/dL", "Urine")))
        j = self.previewed(pid, self.named_only(("Hemoglobin", 3, "mg/dL", "Urine"), ("Hemoglobin", 7, "mg/dL", "Urine")))
        self.assertEqual((j["counts"]["results"], j["duplicates"]["results"]), (1, 1))

    def test_a_urine_result_whose_date_was_fixed_before_is_found_as_here(self):
        """A saved urine result given another date by hand: the file again adds nothing, and the date stays as fixed."""
        pid = self.saved_before("Urine date fixed", "csv", self.URINE_CSV)
        e = next(e for e in whole(self.robin, pid)["events"] if e["k"] == "labitem" and e["t"].startswith("2026-03-04"))
        r = self.robin.post(f"/api/profiles/{pid}/edits", json={"event": e["id"], "action": "date", "t": "2026-03-06"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIn("2026-03-06", str([s["pts"] for s in whole(self.robin, pid)["labs"]]))
        self.nothing_new(pid, self.URINE_CSV)

    def test_a_urine_result_matched_to_a_test_before_is_found_as_here(self):
        """Saved urine results put with another test by hand (Same test as...): the file again adds nothing."""
        pid = self.saved_before("Urine matched", "csv", self.URINE_CSV)
        self.save(pid, self.previewed(pid, csv(["2026-01-05", "Zorblatt Urine Blood", "4", "mg/dL", "", "", "", ""])))
        r = self.robin.post(f"/api/profiles/{pid}/labmaps", json={"name": "Hemoglobin", "target": "Zorblatt Urine Blood", "move": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self.points(pid, "Zorblatt Urine Blood")), 3)
        self.nothing_new(pid, self.URINE_CSV)

    def test_a_urine_result_matched_in_its_review_before_is_found_as_here(self):
        """The same, matched as it was imported, so saved under that test's name: with a code, and with only a name."""
        for fmt, files in (("csv", self.URINE_CSV), ("fhir", self.named_only(("Hemoglobin", 13.9, "g/dL", "Blood"), ("Hemoglobin", 3, "mg/dL", "Urine"))),
                           ("fhir", self.named_only(("Hemoglobin", 3, "mg/dL", "Urine")))):
            with self.subTest(fmt=fmt, files=files):
                pid = self.saved_before("Urine matched in review", fmt, files, matched="Zorblatt Urine Blood")
                self.assertTrue(self.points(pid, "Zorblatt Urine Blood"))
                self.nothing_new(pid, files)

    def test_a_file_from_before_again_after_a_urine_result_was_matched_since(self):
        """Saved before urine results were told apart; a new urinalysis's is then matched to another test in its review, a
        match remembered: the older file again adds nothing, neither its urine results nor its blood one."""
        blood, urine = ("Hemoglobin", 13.9, "g/dL", "Blood"), ("Hemoglobin", 3, "mg/dL", "Urine")
        new = ("Hemoglobin", 5, "mg/dL", "Urine")
        for what, fmt, older, newer in (
                ("a spreadsheet", "csv", self.URINE_CSV, csv(["2026-04-10", "Hemoglobin", "5", "mg/dL", "", "", "Urinalysis", ""])),
                ("no code", "fhir", self.named_only(blood, urine), self.named_only(new, first=5, day="2026-04-10")),
                ("a lab's code", "fhir", self.named_only(blood, urine, code=True), self.named_only(new, code=True, first=5, day="2026-04-10"))):
            with self.subTest(what):
                pid = self.saved_before(f"Matched since, {what}", fmt, older)
                self.save(pid, self.previewed(pid, {"labs.csv": HEAD + "2026-01-05,Zorblatt Urine Blood,4,mg/dL,,,,\n"} if fmt == "csv" else
                                              self.named_only(("Zorblatt Urine Blood", 4, "mg/dL", "Urine"), first=9, day="2026-01-05")))
                j = self.previewed(pid, newer)
                self.assertEqual(j["counts"]["results"], 1)
                self.save(pid, j, {e["ref"]: "Zorblatt Urine Blood" for e in j["labs"] if e["name"] == "Hemoglobin (urine)"})
                self.assertEqual([p[1] for p in self.points(pid, "Zorblatt Urine Blood")], [4, 5])
                self.nothing_new(pid, older)
                self.nothing_new(pid, newer)

    def test_a_new_result_of_another_specimen_alike_one_here_is_added(self):
        """At the time of one saved and of its value, but of another specimen: another result, added to its own chart, in a
        file with the one here or without it, with a lab's code or none, saved before results were told apart or since.
        Either file again adds nothing."""
        for what, here, new, chart in (("glucose 100", ("Glucose", 100, "mg/dL", "Blood"), ("Glucose", 100, "mg/dL", "Urine"), "Glucose (urine)"),
                                       ("Negative in spinal fluid", ("Glucose", "Negative", "", "Urine"), ("Glucose", "Negative", "", "CSF"), "Glucose (CSF)"),
                                       ("Negative in stool", ("Hemoglobin", "Negative", "", "Urine"), ("Hemoglobin", "Negative", "", "Stool"), "Hemoglobin (stool)")):
            for code in (False, True):
                older = self.named_only(here, code=code)
                for how, newer in (("with it", self.named_only(here, new, code=code)), ("alone", self.named_only(new, code=code, first=1))):
                    for before in (True, False):
                        with self.subTest(what=what, code=code, how=how, before=before):
                            if before:
                                pid = self.saved_before(f"{what} {code} {how}", "fhir", older)
                            else:
                                use_list()
                                pid = self.profile(f"{what} {code} {how} since")
                                self.save(pid, self.previewed(pid, older))
                            j = self.previewed(pid, newer)
                            self.assertEqual(j["counts"]["results"], 1, j["duplicates"])
                            self.save(pid, j)
                            got = [s for s in whole(self.robin, pid)["labs"] if s["name"] == chart]
                            self.assertEqual([p[1] for s in got for p in s["pts"] + (s.get("txt") or [])], [new[1]])
                            if before:
                                self.assertEqual(self.rows_here(pid), {"fhir:Observation/n0", "fhir:Observation/n1"}, "each has its row in a lab day")
                            self.nothing_new(pid, newer)
                            self.nothing_new(pid, older)

    def test_a_urine_result_saved_before_is_found_in_a_report_of_it(self):
        """Its record sent in a report where it came by itself, or by itself where it came in one: the same result."""
        rows = ("Hemoglobin", 13.9, "g/dL", "Blood"), ("Hemoglobin", 3, "mg/dL", "Urine")
        for report in (False, True):
            with self.subTest(report=report):
                pid = self.saved_before(f"In a report {report}", "fhir", self.named_only(*rows, code=True, report=report))
                self.nothing_new(pid, self.named_only(*rows, code=True, report=not report))

    def test_a_urine_result_saved_before_is_found_beside_another_servers_records(self):
        """A file of one server's records saved before, then one that has another server's too: its importer names the
        server in every record's key then, and only the other server's result is new."""
        def of_server(files, server):
            entries = json.loads(files["b.json"])["entry"]
            for e in entries:
                e["resource"]["meta"] = {"source": server}
            return entries
        here = of_server(self.named_only(("Hemoglobin", 3, "mg/dL", "Urine"), code=True), "https://a.example/fhir")
        other = of_server(self.named_only(("Hemoglobin", 7, "mg/dL", "Urine"), code=True, day="2026-05-04"), "https://b.example/fhir")

        def bundle(entries):
            return {"b.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": entries})}
        pid = self.saved_before("Two servers", "fhir", bundle(here))
        self.nothing_new(pid, bundle(here))
        self.assertEqual(self.previewed(pid, bundle(here + other))["counts"]["results"], 1)

    def test_an_uploaded_data_json_of_odd_details_is_read(self):
        """An export's data.json, changed by hand, whose urine result is alike one here and whose details are anything:
        the review opens, and says one new result."""
        from server import preview
        pid = self.saved_before("Odd details", "fhir", self.named_only(("Glucose", 100, "mg/dL", "Blood"), code=True))
        t = whole(self.robin, pid)["labs"][0]["pts"][0][0]
        for odd in ({"rows": 5}, {"rows": [5, [], [None, {"a": 1}], ["Glucose", "100"]], "keys": 7}, {"rows": [["Glucose", "100"]], "keys": [[1]], "order": 3, "specimen": []}):
            for ids in (None, 5, [5, None]):
                with self.subTest(odd=odd, ids=ids):
                    data = {"events": [{"id": 1, "t": t, "k": "labitem", "title": "x", "sub": "", "key": "x:1"}], "details": {"1": {"type": "result", **odd}}, "costs": [],
                            "labs": [{"name": "Glucose (urine)", "unit": "mg/dL", "key": "x:2", "n": 1, "pts": [[t, 100, None, None, "", "100", ""]], "txt": [], common.RECORDS: ids}]}
                    db = dbm.connect()
                    try:
                        kept = preview.trim(data, preview.find(db, pid, "sanguity", data))
                    finally:
                        db.close()
                    self.assertEqual([(s["name"], len(s["pts"]), common.RECORDS in s) for s in kept["labs"]], [("Glucose (urine)", 1, False)])

    def test_a_new_result_alike_one_here_is_added_from_a_file_without_ids(self):
        """Results with no id of their own: as many are here as there are rows of them, so the one more is added."""
        blood, urine, csf = (("Glucose", "Negative", "", of) for of in ("Blood", "Urine", "CSF"))
        for what, older, newer in (("blood, then urine", (blood,), (blood, urine)), ("urine, then blood", (urine,), (urine, blood)),
                                   ("both, then spinal fluid", (blood, urine), (blood, urine, csf))):
            with self.subTest(what):
                pid = self.saved_before(f"No ids: {what}", "fhir", self.named_only(*older, first=None))
                self.nothing_new(pid, self.named_only(*older, first=None))
                self.assertGreaterEqual(self.previewed(pid, self.named_only(*newer, first=None))["counts"]["results"], 1)

    def test_a_new_blood_result_alike_a_urine_one_saved_before_is_added(self):
        """The urine result saved is in the blood test's series: a blood result of its time and value, in a file with both,
        is another. Both again: neither is new."""
        for value, unit in ((100, "mg/dL"), ("Negative", "")):
            for code in (False, True):
                with self.subTest(value=value, code=code):
                    urine, blood = ("Glucose", value, unit, "Urine"), ("Glucose", value, unit, "Blood")
                    pid = self.saved_before(f"New blood {value} {code}", "fhir", self.named_only(urine, code=code))
                    both = self.named_only(urine, blood, code=code)
                    j = self.previewed(pid, both)
                    self.assertEqual(j["counts"]["results"], 1, j["duplicates"])
                    self.save(pid, j)
                    self.assertFalse([s["name"] for s in whole(self.robin, pid)["labs"] if "(urine)" in s["name"]])
                    self.assertEqual(self.rows_here(pid), {"fhir:Observation/n0", "fhir:Observation/n1"})
                    self.nothing_new(pid, both)

    def test_blood_and_urine_alike_saved_before_are_found_as_here(self):
        """One file with both at one time, of one value: again, neither is new; a third specimen's is."""
        for value, unit in ((100, "mg/dL"), ("Negative", "")):
            for code in (False, True):
                with self.subTest(value=value, code=code):
                    rows = ("Glucose", value, unit, "Blood"), ("Glucose", value, unit, "Urine")
                    files = self.named_only(*rows, code=code)
                    pid = self.saved_before(f"Alike {value} {code}", "fhir", files)
                    self.nothing_new(pid, files)
                    self.assertEqual(self.previewed(pid, self.named_only(*rows, ("Glucose", value, unit, "CSF"), code=code))["counts"]["results"], 1)

    @staticmethod
    def ccda_named_only(*panels):
        """A C-CDA of results with a name and no code, in panels: [(panel, day, [(test, value, unit)])]."""
        def result(name, v, u, day):
            value = f'<value xsi:type="ST">{v}</value>' if isinstance(v, str) else f'<value xsi:type="PQ" value="{v}" unit="{u}"/>'
            return (f'<component><observation classCode="OBS" moodCode="EVN"><code displayName="{name}"/><statusCode code="completed"/>'
                    f'<effectiveTime value="{day}0800"/>{value}</observation></component>')
        held = "".join(f'<entry><organizer classCode="BATTERY" moodCode="EVN"><code displayName="{panel}"/><statusCode code="completed"/>'
                       + "".join(result(*r, day) for r in rows) + "</organizer></entry>" for panel, day, rows in panels)
        return {"ccd.xml": '<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                '<templateId root="2.16.840.1.113883.10.20.22.1.2"/><effectiveTime value="20260501"/><component><structuredBody><component><section>'
                f'<code code="30954-2" codeSystem="2.16.840.1.113883.6.1"/><title>Results</title>{held}</section></component></structuredBody>'
                "</component></ClinicalDocument>"}

    def test_blood_results_saved_in_a_urine_series_without_a_unit_are_found_as_here(self):
        """A C-CDA with no codes, its urinalysis first and in words: a version before saved the blood results after it in
        that series, which has no unit. Uploaded again, none is new."""
        for test, unit, values in (("Hemoglobin", "g/dL", (13.9, 13.1, 12.8)), ("Glucose", "mg/dL", (95, 101, 99))):
            with self.subTest(test=test):
                files = self.ccda_named_only(("Urinalysis", "20260301", [(test, "Negative", "")]),
                                             *(("Blood panel", f"202603{d:02}", [(test, v, unit)]) for d, v in enumerate(values, 2)))
                self.nothing_new(self.saved_before(f"C-CDA {test}", "ccda", files), files)

    def link(self, pid, labs, before=False):
        """A share link to Lab results picking labs; before: as one made before #1695 saved it (its scope's sections,
        labs and dates only). Its token."""
        from server import crypto
        r = self.robin.post(f"/api/profiles/{pid}/links", json={"sections": ["results"], "labs": labs, "from": "2026-01-01"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        if before:
            db = dbm.connect()
            try:
                lid = r.json()["link"]["id"]
                scope = json.loads(crypto.dec(db.execute("SELECT scope FROM share_links WHERE id=?", (lid,)).fetchone()[0]))
                scope = {k: scope[k] for k in ("sections", "labs", "from", "to")}
                db.execute("UPDATE share_links SET scope=? WHERE id=?", (crypto.enc(json.dumps(scope)), lid))
            finally:
                db.close()
        return r.json()["path"].split("#", 1)[1]


if __name__ == "__main__":
    unittest.main(verbosity=2)
