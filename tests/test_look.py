#!/usr/bin/env python3
"""Waiting for you (needs-a-look 1, server/look.py): what's listed and counted. Possibly the same result (crossmatch's
own pairs, by their own ref, gone once decided); possibly the same payment (counted once on evidence, or twice with
none, until a person says, an HSA tag not being an answer); dates that can't be right (ahead of today, before the
birth date, on or before 1900-01-01; never 1970-01-01), one item per record and per import's lab day, never per result; a birth
date changed reaching a list kept; each section bounded, its count not. Imports left at their preview, not one with
nothing in it (#534); portals that need you, only while connected sources are on; the count the list's.
Its answers (needs-a-look 2, #1671, server/lookmarks.py): "The date is right" sealed and found by a keyed hash of the
record's key or each result's point key, a day of results one batch; kept through a re-import and an import's Undo, a
result added to that day later asked about alone; read from the records kept, never put together again; refused when
gone or too many; the routes an editor's, in the activity log. Step LOOK-1: look_marks and csv_maps, and edits made
again with result_day in its CHECK, every row and id kept. A lab spreadsheet's matched columns (server/csvmap.py):
found by its header row evened out, checked in plain words, sealed, forgotten with their import's Undo unless used
since. The same visit twice (needs-a-look 3): the strict rule, a pair an item, Merge's settling it, Not the same
kept by both keys. Results in a unit Sanguity can't convert (needs-a-look 4, #1648): named for their unit on every
read, one item per test and unit, Keep apart, the same unit written another way and another test, each undone; the store
(server/unitchoices.py) and step LOOK-2. Fictional data only.

  python3 tests/test_look.py
"""
import json, os, shutil, sqlite3, sys, tempfile, time, unittest
from datetime import date
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-look-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "none", "corrections.json"))
for d in ("records", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, atrest, config, connections, crossmatch, crypto, csvmap, db as dbm, edits, export, jobs, look, lookmarks, main, oop, profiles, records, security, settings, unitchoices   # noqa: E402
from tests.whole_records import whole   # noqa: E402  records with every record's details (#217)
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "copper meadow violin tide"}


def client():
    return TestClient(main.app, base_url="http://testserver")


def labs_file(unit, value, shown):
    """One lab file: a Hemoglobin of 4 March 2025, 09:45, and its lab day."""
    return {"events": [{"id": 1, "t": "2025-03-04T09:45:00", "k": "lab", "title": "Lab draw", "key": f"hgb:{unit}:day"}],
            "labs": [{"name": "Hemoglobin", "unit": unit, "loinc": "718-7", "panel": "CBC", "key": f"hgb:{unit}", "n": 1,
                      "pts": [["2025-03-04T09:45:00", value, None, None, "", shown]]}], "costs": []}


def payments_file(*rows):
    return {"events": [], "labs": [], "costs": [],
            "outOfPocket": {"payments": [{"d": d, "payee": "Maple Grove", "group": "Medical bills", "amount": a,
                                          "account": "Checking", "memo": "", "est": False} for d, a in rows]}}


def event(n, t, title=None, k="visit"):
    return {"id": n, "t": t, "k": k, "title": title or f"Visit {t}", "key": f"ev:{n}:{t}"}


UIDS = {}   # the three accounts, made once for every class


def tearDownModule():
    shutil.rmtree(TMP, True)


class Profiles(unittest.TestCase):
    """What each class of profile tests shares: robin, kim and lee signed in, and a profile of each test's own."""
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        if not UIDS:
            db = dbm.connect()
            UIDS.update({n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()})
            db.close()
        cls.uids = UIDS
        cls.robin, cls.kim, cls.lee = (cls.login(n) for n in ("robin", "kim", "lee"))
        cls.uid = cls.uids["robin"]
        cls.who = {"id": cls.uid, "username": "robin"}

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def setUp(self):   # each test its own profile: robin owns it, kim views it, lee is a stranger to it
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                self.pid = profiles.create_profile(db, f"Look {self.id().rsplit('.', 1)[-1]}", owner_id=self.uids["robin"])
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uids["kim"], self.pid))
        finally:
            db.close()

    def store(self, data, name=None):
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                iid = records.store(db, self.pid, data, "dataset")
                if name:
                    records.rename_import(db, self.pid, iid, name)
            return iid
        finally:
            db.close()

    def data(self):
        return whole(self.robin, self.pid)

    def part(self):
        db = dbm.connect()
        try:
            return look.records_part(db, self.pid, self.uid)
        finally:
            db.close()

    def listing(self):
        db = dbm.connect()
        try:
            return look.listing(db, self.pid, self.uid), look.count(db, self.pid, self.uid)
        finally:
            db.close()

    def dated(self):
        events = [event(1, "2026-12-13"), event(2, "2026-12-14T10:00:00"), event(3, "1900-01-01"), event(4, "0001-01-01"),
                  event(5, "1970-01-01"), event(6, "1979-12-30"), event(7, "1979-12-31"), event(8, "not a date")]
        self.store({"events": events, "labs": [], "costs": []}, "Visits file")
        pts = [[f"2028-03-04T08:{n:02d}:00", 5 + n, None, None, "", str(5 + n)] for n in range(12)]
        self.store({"events": [{"id": 1, "t": "2028-03-04T08:00:00", "k": "lab", "title": "Lab draw", "key": "lab:2028"},
                               {"id": 2, "t": "2026-01-05T08:00:00", "k": "lab", "title": "Lab draw", "key": "lab:2026"}],
                    "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "Chem", "key": "glu", "n": 12, "pts": pts},
                             {"name": "Sodium", "unit": "mmol/L", "panel": "Chem", "key": "na", "n": 1,
                              "pts": [["2026-01-05T08:00:00", 140, None, None, "", "140"]]}], "costs": []}, "Lab CSV")


class Look(Profiles):
    # ---------------------------------------------------------------- possibly the same result

    def results_pair(self):
        self.store(labs_file("g/dL", 12.1, "12.1"), "Lab file A")
        self.store(labs_file("g/L", 121, "121"), "Lab file B")

    def test_a_possible_match_is_listed_by_its_own_ref(self):
        self.results_pair()
        data = self.data()
        got = look.same_results(data)
        self.assertEqual([x["ref"] for x in got], [p["ref"] for p in data["possible"]])
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["kind"], got[0]["name"]), ("result", "Hemoglobin"))
        self.assertEqual({got[0]["a"]["label"], got[0]["b"]["label"]}, {"Lab file A", "Lab file B"})
        self.assertEqual({(x["value"], x["unit"]) for x in (got[0]["a"], got[0]["b"])}, {("12.1", "g/dL"), ("121", "g/L")})
        self.assertEqual(self.part()["same"], got)

    def test_a_decided_pair_is_gone(self):
        self.results_pair()
        ref = self.part()["same"][0]["ref"]
        r = self.robin.post(f"/api/profiles/{self.pid}/same", json={"ref": ref, "same": False}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        part = self.part()
        self.assertEqual((part["same"], part["counts"]["same"]), ([], 0))

    # ---------------------------------------------------------------- possibly the same payment

    def test_payments_twin_and_dup_listed_until_a_same_mark(self):
        # twin: $40.00 two days apart, the same way (no evidence: counted twice); dup: $25.00 the same day (counted once)
        self.store(payments_file(("2026-12-02", 40.0), ("2026-12-02", 25.0)), "Payments A")
        self.store(payments_file(("2026-12-04", 40.0), ("2026-12-02", 25.0)), "Payments B")
        data = self.data()
        got = {x["amount"]: x for x in look.same_payments(data, {})}
        self.assertEqual(sorted(got), [25.0, 40.0])
        self.assertEqual((got[40.0]["counted_once"], got[25.0]["counted_once"]), (False, True))
        twin = got[40.0]
        self.assertEqual((twin["kind"], twin["payee"], twin["d"]), ("payment", "Maple Grove", "2026-12-04"))
        self.assertEqual((twin["a"]["label"], twin["b"]["label"], twin["b"]["d"]), ("Payments B", "Payments A", "2026-12-02"))
        self.assertEqual({twin["a"]["src"], twin["b"]["src"]}, {oop.SRC_LABELS["records"]})
        self.assertRegex(twin["ref"], r"^[0-9a-f]{32}$")
        # an HSA tag alone is a mark but not an answer: still listed
        self.assertEqual(len(look.same_payments(data, {twin["key"]: {"hsa": "HSA"}})), 2)
        self.assertEqual(len(look.same_payments(data, {twin["key"]: {"same": False}})), 1)
        # marked on Costs: gone from the list kept as well
        self.assertEqual(self.part()["counts"]["same"], 2)
        r = self.robin.put(f"/api/profiles/{self.pid}/costs/mark", json={"payment": twin["key"], "same": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["amount"] for x in self.part()["same"]], [25.0])

    # ---------------------------------------------------------------- dates that can't be right

    def test_dates(self):
        self.dated()
        data, today = self.data(), date(2026, 12, 12)
        got = look.dates(data, "1980-01-01", today)
        self.assertEqual([(x["t"], x["why"]) for x in got if x["kind"] != "lab"],
                         [("0001-01-01", "too_early"), ("1900-01-01", "too_early"), ("1979-12-30", "before_birth"),
                          ("2026-12-14", "ahead")])
        lab = [x for x in got if x["kind"] == "lab"]
        self.assertEqual([(x["t"], x["n"], x["why"], x["title"]) for x in lab], [("2028-03-04", 12, "ahead", "Lab results")])
        lab_day = next(e for e in data["events"] if e.get("key") == "lab:2028")
        self.assertEqual(lab[0]["event"], lab_day["id"])                               # its lab day, to open
        self.assertEqual([x for x in got if x["event"] == lab[0]["event"]], lab, "the lab day isn't listed twice")
        self.assertEqual({x["imp"]["label"] for x in got}, {"Visits file", "Lab CSV"})
        self.assertEqual(len({x["ref"] for x in got}), len(got))
        self.assertTrue(all(len(x["ref"]) == 32 for x in got))
        self.assertEqual([x["t"] for x in got], sorted(x["t"] for x in got), "oldest first")
        # with no birth date: nothing before it; 1900-01-01, a placeholder, is too early all the same
        self.assertEqual([(x["t"], x["why"]) for x in look.dates(data, "", today) if x["kind"] != "lab"],
                         [("0001-01-01", "too_early"), ("1900-01-01", "too_early"), ("2026-12-14", "ahead")])
        # a birth date the calendar can't go a day before never fails the list
        self.assertEqual([x["why"] for x in look.dates(data, "0001-01-01", today) if x["t"] == "0001-01-01"], ["too_early"])
        self.assertNotIn("1970-01-01", {x["t"] for x in look.dates(data, "1990-01-01", today)}, "never an item")

    def test_birth_date_change_reaches_a_cached_list(self):
        self.dated()
        self.assertNotIn("1979-12-30", [x["t"] for x in self.part()["dates"]])
        rev = self.part()["rev"]
        r = self.robin.put(f"/api/profiles/{self.pid}/person", json={"birthDate": "1980-01-01"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        part = self.part()
        self.assertEqual(part["rev"], rev, "the setting doesn't move the records' revision")
        self.assertIn(("1979-12-30", "before_birth"), [(x["t"], x["why"]) for x in part["dates"]])

    def test_sections_are_bounded_counts_are_not(self):
        self.store({"events": [event(n, "0001-01-01", "Placeholder") for n in range(1, 601)], "labs": [], "costs": []})
        part = self.part()
        self.assertEqual((len(part["dates"]), part["counts"]["dates"]), (look.LISTED, 600))

    def test_results_and_payments_listed_apart(self):
        # results never push payments off the list: each cut to LISTED on its own, counted whole
        self.results_pair()
        self.store(payments_file(("2026-12-02", 25.0)), "Payments A")
        self.store(payments_file(("2026-12-02", 25.0)), "Payments B")
        # weakened: only the cap is lowered (to 1, not 500, to need two pairs, not a thousand); the listing code runs as is
        with mock.patch.object(look, "LISTED", 1):
            part = self.part()
        self.assertEqual(([x["kind"] for x in part["same"]], part["counts"]["same"]), (["result", "payment"], 2))

    def test_no_records_nothing_listed(self):
        part = self.part()
        self.assertEqual((part["same"], part["dates"], part["counts"]), ([], [], {"units": 0, "same": 0, "dates": 0}))   # (needs-a-look 4, #1648: units) owner OK 2026-12-18

    # ---------------------------------------------------------------- imports and portals, the list and its count

    def test_nothing_is_sgNothing(self):   # nav.js sgNothing (#534)
        self.assertTrue(look.nothing({"new": False, "stale": False, "possible": [], "duplicates": {"watch": {"steps": 0}}}))
        self.assertTrue(look.nothing({"new": False}))
        self.assertFalse(look.nothing({"new": None}))
        self.assertFalse(look.nothing({"new": False, "stale": True}))
        self.assertFalse(look.nothing({"new": False, "possible": [{"ref": "x"}]}))
        self.assertFalse(look.nothing({"new": False, "duplicates": {"results": 2}}))
        self.assertFalse(look.nothing({"new": False, "duplicates": {"watch": {"steps": 3}}}))

    def previews(self):
        """Two imports left at their preview, as an upload's (one with nothing in it, new or already here); the other's id."""
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                up = db.execute("INSERT INTO uploads(profile_id, created, state) VALUES(?, 0, 'ready')", (self.pid,)).lastrowid
                stamp = jobs._stamp(db, self.pid)
                ids = [db.execute("INSERT INTO jobs(profile_id, upload_id, state, summary, created) VALUES(?, ?, 'preview', ?, 0)",
                                  (self.pid, up, crypto.enc(json.dumps(summary)), )).lastrowid
                       for summary in ({"new": {"events": 2}, "counts": {"events": 2}, "stamp": stamp}, {"new": False, "stamp": stamp})]
            return ids[0]
        finally:
            db.close()

    def connection(self, state, first_job=None):
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                return db.execute("""INSERT INTO connections(profile_id, source, issuer, fhir_base, state, first_job, last_sync, created)
                                     VALUES(?, 'Lakeside Portal (fictional)', 'https://portal.example', 'https://portal.example/fhir',
                                            ?, ?, ?, ?)""", (self.pid, state, first_job, dbm.now(), dbm.now())).lastrowid
        finally:
            db.close()

    def test_previews_listed_and_counted(self):
        open_job = self.previews()
        got, n = self.listing()
        self.assertEqual([j["id"] for j in got["imports"]], [open_job], "not the one with nothing in it")
        self.assertEqual((got["imports"][0]["question"], got["imports"][0]["conn"]), ("review", None))
        self.assertEqual((got["counts"]["imports"], n["by"]["imports"]), (1, 1))

    def test_portals_only_while_connected_sources_are_on(self):
        open_job = self.previews()
        ended = self.connection("needs reconnect")
        first = self.connection("active", first_job=open_job)   # its first pull, waiting at its preview
        self.connection("disconnected")
        with mock.patch.object(settings, "connected_sources", return_value=False), \
                mock.patch.object(connections, "for_profile", side_effect=AssertionError("not asked while off")):
            got, n = self.listing()
        self.assertEqual((got["portals"], got["counts"]["portals"], n["by"]["portals"]), ([], 0, 0))
        self.assertIsNone(got["imports"][0]["conn"], "no connection named while off")
        with mock.patch.object(settings, "connected_sources", return_value=True):
            got, n = self.listing()
        self.assertEqual([(p["id"], p["ended"]) for p in got["portals"]], [(ended, True)])
        self.assertIn("access ended", got["portals"][0]["warning"])
        self.assertEqual(got["portals"][0]["source"], "Lakeside Portal (fictional)")
        self.assertEqual(got["imports"][0]["conn"], {"id": first, "source": "Lakeside Portal (fictional)"})
        self.assertEqual((got["counts"]["portals"], n["by"]["portals"], n["total"]), (1, 1, 2))
        with mock.patch.object(settings, "connected_sources", return_value=True), \
                mock.patch.object(connections, "for_profile", wraps=connections.for_profile) as asked:
            self.listing()
        self.assertEqual(asked.call_count, 2, "once per listing (the list, then the count)")

    def test_count_agrees_with_the_list(self):
        self.results_pair()
        self.dated()
        self.previews()
        self.connection("needs reconnect")
        with mock.patch.object(settings, "connected_sources", return_value=True):
            got, n = self.listing()
        self.assertEqual(n["by"], {k: got["counts"][k] for k in look.SECTIONS})   # (needs-a-look 4, #1648) owner OK 2026-12-18
        self.assertEqual(n["total"], sum(n["by"].values()))
        self.assertEqual(got["counts"]["total"], n["total"])
        self.assertEqual(n["by"], {"imports": 1, "portals": 1, "units": 0, "same": 1, "dates": len(got["dates"])})   # (needs-a-look 4, #1648: units) owner OK 2026-12-18
        self.assertGreater(n["by"]["dates"], 0)
        self.assertEqual(got["rev"], self.part()["rev"])

    def test_roles(self):
        """Both routes are an owner's and an editor's, as jobs are: a viewer 403, a stranger 404, no session 401."""
        for path in ("/look", "/look/count"):
            url = f"/api/profiles/{self.pid}{path}"
            self.assertEqual(self.robin.get(url).status_code, 200)
            self.assertEqual(self.kim.get(url).status_code, 403)     # a viewer, as jobs
            self.assertEqual(self.lee.get(url).status_code, 404)     # not told it exists
            self.assertEqual(client().get(url).status_code, 401)
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uids["lee"], self.pid))
        finally:
            db.close()
        for path in ("/look", "/look/count"):
            r = self.lee.get(f"/api/profiles/{self.pid}{path}")
            self.assertEqual(r.status_code, 200, f"an editor: {path}")
            self.assertEqual(r.headers.get("cache-control"), "no-store", path)

    def test_routes_serve_the_list_and_its_count(self):
        self.results_pair()
        self.dated()
        got = self.robin.get(f"/api/profiles/{self.pid}/look").json()
        n = self.robin.get(f"/api/profiles/{self.pid}/look/count").json()
        want, want_n = self.listing()
        self.assertEqual(got, json.loads(json.dumps(want)))
        self.assertEqual(n, want_n)
        self.assertEqual(n, {"total": got["counts"]["total"], "by": {k: got["counts"][k] for k in look.SECTIONS}})
        self.assertGreater(n["total"], 0)

    def test_result_day_hides_and_restores_date_item(self):
        """Fixing a 2028 lab day's date via POST /look/dates removes it from Waiting for you; undoing the batch brings it back."""
        self.store({
            "events": [
                {"id": 1, "t": "2028-03-04T08:00:00", "k": "lab", "title": "2 lab results", "sub": "CMP", "key": "lab:2028"},
                {"id": 2, "t": "2028-03-04T08:00:00", "k": "labitem", "title": "CMP", "sub": "2 results", "key": "li:2028"},
            ],
            "details": {
                "1": {"type": "labday", "ids": [2]},
                "2": {"type": "result", "order": "CMP", "keys": ["o:1", "o:2"],
                      "rows": [["Glucose", "95", "mg/dL", "70-99", ""], ["Hemoglobin", "14.2", "g/dL", "13.5-17.5", ""]]},
            },
            "labs": [
                {"name": "Glucose", "unit": "mg/dL", "panel": "CMP", "key": "s:g", "n": 1,
                 "pts": [["2028-03-04T08:00:00", 95, 70, 99, "", "95", "lab"]]},
                {"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "key": "s:h", "n": 1,
                 "pts": [["2028-03-04T08:15:00", 14.2, 13.5, 17.5, "", "14.2", "lab"]]},
            ],
            "costs": [],
        })
        listed = self.robin.get(f"/api/profiles/{self.pid}/look").json()
        self.assertEqual(len(listed["dates"]), 1)
        ref = listed["dates"][0]["ref"]
        self.assertEqual(listed["dates"][0]["t"], "2028-03-04")
        self.assertEqual(listed["dates"][0]["n"], 2)

        self.assertEqual(self.kim.post(f"/api/profiles/{self.pid}/look/dates", json={"ref": ref, "day": "2026-03-04"}, headers=H).status_code, 403)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/look/dates", json={"ref": ref, "day": "2026-02-30"}, headers=H).status_code, 400)

        rf = self.robin.post(f"/api/profiles/{self.pid}/look/dates", json={"ref": ref, "day": "2026-03-04"}, headers=H)
        self.assertEqual(rf.status_code, 201, rf.text)
        self.assertEqual(rf.json()["n"], 2)
        eid = rf.json()["id"]

        after = self.robin.get(f"/api/profiles/{self.pid}/look").json()
        self.assertEqual(after["dates"], [])
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/look/dates", json={"ref": ref, "day": "2026-03-04"}, headers=H).status_code, 409)

        ru = self.robin.delete(f"/api/profiles/{self.pid}/edits/{eid}", headers=H)
        self.assertEqual(ru.status_code, 200, ru.text)
        self.assertEqual(ru.json()["n"], 2)
        back = self.robin.get(f"/api/profiles/{self.pid}/look").json()
        self.assertEqual(len(back["dates"]), 1)
        self.assertEqual(back["dates"][0]["t"], "2028-03-04")

        # A day that can't be right either is refused, the item kept
        for day in ("2029-01-01", "1899-12-31"):
            r = self.robin.post(f"/api/profiles/{self.pid}/look/dates", json={"ref": ref, "day": day}, headers=H)
            self.assertEqual(r.status_code, 400, (day, r.text))
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/look").json()["dates"], back["dates"])

        # One result moved to another ahead date (2029-01-01, by an export's edit: the app refuses it), then batch-fixed
        # to 2026-03-04: original was/t (2028-03-04T08:00:00) is preserved on the re-moved edit.
        db = dbm.connect()
        glu = next(s for s in records.assemble(db, self.pid)["labs"] if s["name"] == "Glucose")
        with dbm.transaction(db):
            edits.add_result_day(db, self.pid, None, crossmatch.result_key(glu, 0), "2029-01-01",
                                 {"name": "Glucose", "t": "2028-03-04T08:00:00", "value": "95", "unit": "mg/dL", "imp": glu["imp"]})
        db.close()
        listed2 = self.robin.get(f"/api/profiles/{self.pid}/look").json()
        d2029 = next(x for x in listed2["dates"] if x["t"] == "2029-01-01")
        rf2 = self.robin.post(f"/api/profiles/{self.pid}/look/dates", json={"ref": d2029["ref"], "day": "2026-03-04"}, headers=H)
        self.assertEqual(rf2.status_code, 201, rf2.text)
        data_now = self.robin.get(f"/api/profiles/{self.pid}/data").json()
        glu = next(s for s in data_now["labs"] if s["name"] == "Glucose")
        self.assertEqual(glu["pts"][0][0], "2026-03-04T08:00:00")
        self.assertEqual(glu["editedDay"]["0"]["was"], "2028-03-04")
        self.assertEqual(glu["editedDay"]["0"]["t"], "2028-03-04T08:00:00")


    def test_a_day_of_results_with_an_offset_says_when_and_moves_as_the_viewer_sees_it(self):
        """(#1671) 03:00 UTC is the evening before in New York: the item gives the first result's time, so the page names
        the day it shows there and sends how far to move it; the day's results move together, as far."""
        self.store({
            "events": [
                {"id": 1, "t": "2028-03-05T03:00:00Z", "k": "lab", "title": "2 lab results", "sub": "CMP", "key": "lab:2028"},
                {"id": 2, "t": "2028-03-05T03:00:00Z", "k": "labitem", "title": "CMP", "sub": "2 results", "key": "li:2028"}],
            "details": {"1": {"type": "labday", "ids": [2]},
                        "2": {"type": "result", "order": "CMP", "rows": [["Glucose", "95", "mg/dL", "70-99", ""], ["Culture", "Negative", "", "", ""]]}},
            "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "CMP", "key": "s:g", "n": 1, "pts": [["2028-03-05T03:00:00Z", 95, 70, 99, "", "95", "lab"]]},
                     {"name": "Culture", "unit": "", "panel": "CMP", "key": "s:c", "n": 0, "pts": [], "txt": [["2028-03-05T15:00:00Z", "Negative"]]}],
            "costs": []})
        (x,) = self.robin.get(f"/api/profiles/{self.pid}/look").json()["dates"]
        self.assertEqual((x["t"], x["n"], x["at"]), ("2028-03-05", 2, "2028-03-05T03:00:00Z"))
        # (the page's dayShift from March 4, 2028 to March 4, 2026 in New York)
        r = self.robin.post(f"/api/profiles/{self.pid}/look/dates", json={"ref": x["ref"], "day": "2026-03-04", "days": -731, "mins": 0}, headers=H)
        self.assertEqual((r.status_code, r.json()["n"]), (201, 2), r.text)
        labs = self.robin.get(f"/api/profiles/{self.pid}/data").json()["labs"]
        self.assertEqual({p[0] for s in labs for p in (s.get("pts") or []) + (s.get("txt") or [])}, {"2026-03-05T03:00:00Z", "2026-03-05T15:00:00Z"})


# ---------------------------------------------------------------- Waiting for you's answers (needs-a-look 2, #1671)

SHOWN = {"title": "Fictional visit", "t": "0001-01-01", "why": "too_early", "label": "Visits file"}


class Marks(Profiles):
    """The answers kept (lookmarks.py): sealed, found by a keyed hash of what each answers, a day of results one batch."""

    def db(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        return db

    def rows(self, db, pid=None):
        return db.execute("SELECT id, kind, target, value FROM look_marks WHERE profile_id=? ORDER BY id", (pid or self.pid,)).fetchall()

    def test_an_answer_is_sealed_and_found_by_its_keyed_hash(self):
        db, key = self.db(), "ev:4:0001-01-01"
        revs = [lookmarks.rev(db, self.pid)]
        with dbm.transaction(db):
            mid, n = lookmarks.write(db, self.pid, self.who, "date_ok", [("event", key, None)], SHOWN)
        revs.append(lookmarks.rev(db, self.pid))
        self.assertEqual(n, 1)
        (row,) = self.rows(db)
        self.assertEqual((row["id"], row["kind"]), (mid, "date_ok"))
        self.assertEqual(row["target"], lookmarks.target("event", key))
        self.assertEqual(row["target"], look.ref("date", key), "the listed item's own ref")
        self.assertRegex(row["target"], r"^[0-9a-f]{32}$")
        for words in ("Fictional visit", key, "Visits file", "robin"):
            self.assertNotIn(words, row["value"])
        value = json.loads(crypto.dec(row["value"]))
        self.assertEqual({k: value[k] for k in ("of", "key", "by", "title", "t", "why", "label", "n")},
                         {"of": "event", "key": key, "by": "robin", **SHOWN, "n": 1})
        self.assertRegex(value["batch"], r"^[0-9a-f]{16}$")
        self.assertEqual(lookmarks.said(db, self.pid), {"date_ok": frozenset({row["target"]})})
        with dbm.transaction(db):
            mid2, _ = lookmarks.write(db, self.pid, self.who, "date_ok", [("event", "ev:3:1900-01-01", None)], SHOWN)
        revs.append(lookmarks.rev(db, self.pid))
        with dbm.transaction(db):
            self.assertEqual(lookmarks.remove(db, self.pid, mid), {"kind": "date_ok", "title": "Fictional visit", "n": 1})
        revs.append(lookmarks.rev(db, self.pid))
        self.assertEqual(len(set(revs)), len(revs), f"each write and remove moves the revision: {revs}")
        self.assertEqual([r["id"] for r in self.rows(db)], [mid2])

    def test_an_answer_for_a_day_of_results_is_one_batch(self):
        db = self.db()
        keys = [("result", f"pt\x1fglu\x1fmg/dl\x1f2028-03-04T08:0{n}:00\x1f{5 + n}", None) for n in range(3)]
        shown = {**SHOWN, "title": "Lab results", "t": "2028-03-04", "why": "ahead", "label": "Lab CSV"}
        with dbm.transaction(db):
            first, n = lookmarks.write(db, self.pid, self.who, "date_ok", keys, shown)
        rows = self.rows(db)
        self.assertEqual((n, len(rows), rows[0]["id"]), (3, 3, first))
        self.assertEqual({r["target"] for r in rows}, {lookmarks.target("result", k) for _, k, _ in keys})
        self.assertEqual(len({json.loads(crypto.dec(r["value"]))["batch"] for r in rows}), 1, "one batch")
        got = lookmarks.listing(db, self.pid)
        self.assertEqual(len(got), 1)
        self.assertEqual({k: got[0][k] for k in ("id", "kind", "of", "title", "t", "why", "label", "n", "by")},
                         {"id": first, "kind": "date_ok", "of": "result", "title": "Lab results", "t": "2028-03-04", "why": "ahead",
                          "label": "Lab CSV", "n": 3, "by": "robin"})
        self.assertIsInstance(got[0]["at"], int)
        # answered again with one more: only the new one is written, a batch of its own
        more = ("result", "pt\x1fglu\x1fmg/dl\x1f2028-03-04T09:00:00\x1f9", None)
        with dbm.transaction(db):
            again, n = lookmarks.write(db, self.pid, self.who, "date_ok", keys + [more], shown)
        self.assertEqual(n, 1)
        self.assertEqual([x["n"] for x in lookmarks.listing(db, self.pid)], [1, 3], "newest first")
        # another profile's answer, and an id that isn't one, are no answer of this profile's
        with dbm.transaction(db):
            other = profiles.create_profile(db, "Look other (fictional)", owner_id=self.uid)
        with dbm.transaction(db):
            theirs, _ = lookmarks.write(db, other, self.who, "date_ok", keys, shown)
            self.assertIsNone(lookmarks.remove(db, self.pid, theirs))
            self.assertIsNone(lookmarks.remove(db, self.pid, 10 ** 9))
            self.assertEqual(lookmarks.remove(db, self.pid, rows[1]["id"]), {"kind": "date_ok", "title": "Lab results", "n": 3})
        self.assertEqual([r["id"] for r in self.rows(db)], [again], "the whole batch, by any of its ids")
        self.assertEqual(len(self.rows(db, other)), 3, "the other profile's untouched")

    def test_seal_everything_covers_them(self):
        db, key = self.db(), "ev:9:0001-01-01"
        with dbm.transaction(db):
            lookmarks.write(db, self.pid, self.who, "date_ok", [("event", key, None)], SHOWN)
        before, listed = self.rows(db)[0], lookmarks.listing(db, self.pid)
        crypto.add_key(config.KEY_FILE); crypto.keyring.reset(); crypto.keyring.load()
        atrest.seal_everything(db)
        after = self.rows(db)[0]
        self.assertNotEqual(after["value"], before["value"], "sealed again under the new key")
        self.assertEqual(after["target"], before["target"], "a keyed hash: the pepper, not the key")
        self.assertEqual(lookmarks.listing(db, self.pid), listed)

    def test_check_export_is_pure(self):
        good = {"kind": "date_ok", "of": "result", "key": "pt\x1fglu", "at": 5, "by": "robin",
                "value": {"batch": "0123456789abcdef", "title": "Lab results", "t": "2028-03-04", "why": "ahead", "label": "Lab CSV", "n": 2}}
        with mock.patch.object(security, "_pepper", None):
            got = lookmarks.check_export({"corrections": {"look": [good]}})
        self.assertEqual([c for _, c in got], [("date_ok", "result", "pt\x1fglu", None, good["value"])])
        self.assertEqual(lookmarks.check_export({}), [])
        for bad, why in (({"kind": "nonsense"}, "it isn't one Waiting for you keeps"), ({"of": "x"}, "it isn't one Waiting for you keeps"),
                         ({"key": None}, "its key isn't text of at most 4000 characters"),
                         ({"key": "k" * 4001}, "its key isn't text of at most 4000 characters"),
                         ({"value": "nope"}, "it isn't one Waiting for you keeps"),
                         # (review M3) a day as Waiting for you lists it, or none: never words Your answers would show as one
                         ({"value": {**good["value"], "t": "yesterday"}}, "it isn't one Waiting for you keeps"),
                         ({"value": {**good["value"], "t": "2028-3-4"}}, "it isn't one Waiting for you keeps"),
                         ({"value": {**good["value"], "t": "2028-03-04T08:00:00"}}, "it isn't one Waiting for you keeps"),
                         ({"value": {**good["value"], "t": 20280304}}, "it isn't one Waiting for you keeps")):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                lookmarks.check_export({"corrections": {"look": [{**good, **bad}]}})
            self.assertEqual(str(e.exception), f"The export's Waiting for you answer 1 can't be loaded: {why}.")
        for t in (None, "0001-01-01", "2028-13-45"):   # (look._day's: what a record can be dated, listed as it is)
            with self.subTest(t=t):
                (got,) = lookmarks.check_export({"corrections": {"look": [{**good, "value": {**good["value"], "t": t}}]}})
                self.assertEqual(got[1][4]["t"], t)
        with self.assertRaisesRegex(ValueError, "answer 1 can't be loaded"):
            lookmarks.check_export({"corrections": {"look": ["not an object"]}})
        self.assertEqual(lookmarks.KEY_MAX, export.KEY_MAX)

    def test_an_answer_whose_key_an_export_cant_carry_stays_here(self):
        """A text result's point key holds its text, and an imported file's record key can be any length: an answer by a
        key longer than an export carries stays in this profile, left out of Export everything, which still loads."""
        db, long_key = self.db(), "pt\x1ftxt\x1f\x1f2028-03-04T08:00:00\x1f" + "A narrative report (fictional). " * 130
        self.assertGreater(len(long_key), lookmarks.KEY_MAX)
        with dbm.transaction(db):
            lookmarks.write(db, self.pid, self.who, "date_ok", [("result", long_key, None), ("result", "pt\x1fglu", None)], SHOWN)
        got = lookmarks.for_export(db, self.pid)
        self.assertEqual([x["key"] for x in got], ["pt\x1fglu"])
        self.assertEqual(len(lookmarks.check_export({"corrections": {"look": got}})), 1)
        self.assertEqual(lookmarks.said(db, self.pid)["date_ok"], {lookmarks.target("result", k) for k in (long_key, "pt\x1fglu")})

    def test_a_pair_is_one_answer_in_either_order(self):
        """(review M2) Slice 3's interface, called now: an answer of two things (not_same_visit) is found by both keys in
        either order, kept with the other key sealed beside the first, and goes through Export everything with it."""
        db, a, b = self.db(), "ev:1:2026-01-05", "ev:2:2026-01-05"
        self.assertEqual(lookmarks.target("event", a, b), lookmarks.target("event", b, a))
        self.assertEqual(lookmarks.target("event", a, b), lookmarks.ref("date", *sorted((a, b))))
        self.assertNotIn(lookmarks.target("event", a, b), {lookmarks.target("event", a), lookmarks.target("event", b),
                                                           lookmarks.target("event", a, "ev:3:2026-01-05")})
        with dbm.transaction(db):
            mid, n = lookmarks.write(db, self.pid, self.who, "not_same_visit", [("event", a, b)], SHOWN)
            self.assertEqual(lookmarks.write(db, self.pid, self.who, "not_same_visit", [("event", b, a)], SHOWN)[1], 0, "answered already")
        (row,) = self.rows(db)
        self.assertEqual((n, row["kind"], row["target"]), (1, "not_same_visit", lookmarks.target("event", b, a)))
        self.assertNotIn(b, row["value"])
        self.assertEqual({k: json.loads(crypto.dec(row["value"]))[k] for k in ("key", "other")}, {"key": a, "other": b})
        self.assertEqual(lookmarks.said(db, self.pid), {"not_same_visit": frozenset({row["target"]})})
        got = lookmarks.for_export(db, self.pid)
        self.assertEqual([(x["kind"], x["of"], x["key"], x["other"]) for x in got], [("not_same_visit", "event", a, b)])
        checked = lookmarks.check_export({"corrections": {"look": got}})
        self.assertEqual([c[:4] for _, c in checked], [("not_same_visit", "event", a, b)])
        for bad in (7, "", "k" * (lookmarks.KEY_MAX + 1)):
            with self.subTest(other=bad), self.assertRaises(ValueError) as e:
                lookmarks.check_export({"corrections": {"look": [{**got[0], "other": bad}]}})
            self.assertEqual(str(e.exception), "The export's Waiting for you answer 1 can't be loaded: its other key isn't text of at most 4000 characters.")
        # loaded into another profile: found by the pair there, and a second load finds it here already
        with dbm.transaction(db):
            other = profiles.create_profile(db, "Look pair (fictional)", owner_id=self.uid)
            self.assertEqual(lookmarks.restore(db, other, checked), (1, 0))
            self.assertEqual(lookmarks.restore(db, other, checked), (0, 1))
        self.assertEqual(lookmarks.said(db, other), {"not_same_visit": frozenset({lookmarks.target("event", b, a)})})
        self.assertEqual({k: v for k, v in lookmarks.for_export(db, other)[0].items() if k != "at"}, {k: v for k, v in got[0].items() if k != "at"})
        with dbm.transaction(db):
            self.assertEqual(lookmarks.remove(db, self.pid, mid), {"kind": "not_same_visit", "title": "Fictional visit", "n": 1})

    def test_an_answer_follows_its_record_when_its_key_moves(self):
        """(review M5) A rebuild of the setup build that re-titles a record without a key of its own moves its edits and
        catalogue row to its new content key (edits.follow_rebuild); its answers move with them, as does a pair's side.
        One already under the new key wins. Results, found by point keys, are left as they are."""
        db = self.db()
        old = {"id": 1, "t": "0001-01-01", "k": "visit", "title": "Placeholder visit (fictional)"}
        new = {**old, "title": "Placeholder visit, rebuilt (fictional)"}
        was, now = edits.key_of(old), edits.key_of(new)
        self.assertNotEqual(was, now)
        with dbm.transaction(db):
            lookmarks.write(db, self.pid, self.who, "date_ok", [("event", was, None)], SHOWN)
            lookmarks.write(db, self.pid, self.who, "not_same_visit", [("event", "ev:other", was)], SHOWN)
            lookmarks.write(db, self.pid, self.who, "date_ok", [("result", was, None)], SHOWN)   # (a point key never is one)
            edits.follow_rebuild(db, self.pid, [old], [new])
        self.assertEqual(lookmarks.said(db, self.pid), {"date_ok": {lookmarks.target("event", now), lookmarks.target("result", was)},
                                                        "not_same_visit": {lookmarks.target("event", now, "ev:other")}})
        got = {(x["kind"], x["of"]): (x["key"], x.get("other")) for x in lookmarks.for_export(db, self.pid)}
        self.assertEqual(got, {("date_ok", "event"): (now, None), ("not_same_visit", "event"): ("ev:other", now), ("date_ok", "result"): (was, None)})
        self.assertNotIn(now, "".join(r["value"] for r in self.rows(db)), "the moved key sealed")
        # moved onto an answer already there: that one wins, the moved one is gone
        with dbm.transaction(db):
            lookmarks.write(db, self.pid, self.who, "date_ok", [("event", "ev:later", None)], {**SHOWN, "title": "Kept"})
            self.assertEqual(lookmarks.move_keys(db, self.pid, {now: "ev:later"}), 1, "the pair's side")
        self.assertEqual([x["title"] for x in lookmarks.listing(db, self.pid) if x["of"] == "event" and x["kind"] == "date_ok"], ["Kept"])
        self.assertEqual(lookmarks.said(db, self.pid)["not_same_visit"], {lookmarks.target("event", "ev:later", "ev:other")})
        self.assertEqual(lookmarks.move_keys(db, self.pid, {}), 0)
        # a row that can't be read: raised, or with `left` (rekey_stamped's) named there while the rest move
        with dbm.transaction(db):
            bad = db.execute("INSERT INTO look_marks(profile_id, kind, target, value, created) VALUES(?, 'date_ok', ?, 'not sealed (fictional)', 0)",
                             (self.pid, "f" * 32)).lastrowid
        with self.assertRaises(ValueError):
            lookmarks.move_keys(db, self.pid, {"ev:none": "ev:x"})
        left = []
        with dbm.transaction(db):
            self.assertEqual(lookmarks.move_keys(db, self.pid, {"ev:later": "ev:last"}, left), 2)
        self.assertEqual(left, [f"Waiting for you answer {bad}"])

    def test_an_answer_follows_a_stamped_record_rekeyed(self):
        """(review M5) records.rekey_stamped keys a record saved before #1022 by its stable source, moving its
        corrections and catalogue row: its answers move with them."""
        stamped = "fhir:http://a.example/fhir#req-7|Encounter/enc-7"
        self.store({"events": [{"id": 1, "t": "0001-01-01", "k": "visit", "title": "Placeholder visit (fictional)", "key": stamped}],
                    "labs": [], "costs": []}, "Visits file")
        db = self.db()
        with dbm.transaction(db):
            lookmarks.write(db, self.pid, self.who, "date_ok", [("event", stamped, None)], SHOWN)
        dbm.meta_set(db, records.STAMPED_KEYS, "1")
        self.assertGreater(records.rekey_stamped(db), 0)
        self.assertEqual(lookmarks.said(db, self.pid), {"date_ok": {lookmarks.target("event", "fhir:Encounter/enc-7")}})
        self.assertEqual([x["key"] for x in lookmarks.for_export(db, self.pid)], ["fhir:Encounter/enc-7"])

    # ---------------------------------------------------------------- an answered date stays gone (look.py)

    AHEAD = f"{date.today().year + 2}-03-04"   # (a fixed year would stop being after today)

    def glucose(self, n, name="Lab CSV", start=0):
        """An import of n Glucose results on AHEAD's day (from the start-th), with its lab day."""
        pts = [[f"{self.AHEAD}T08:{k:02d}:00", 90 + k, None, None, "", str(90 + k)] for k in range(start, start + n)]
        return self.store({"events": [{"id": 1, "t": f"{self.AHEAD}T08:00:00", "k": "lab", "title": "Lab draw", "key": f"lab:{self.AHEAD}"}],
                           "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "Chem", "key": "glu", "n": n, "pts": pts}], "costs": []}, name)

    def say(self, ref, kind="date_ok"):
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                return look.say(db, self.pid, self.who, kind, ref)
        finally:
            db.close()

    def dates_now(self):
        return self.listing()[0]["dates"]

    def test_dates_leaves_out_what_was_answered(self):
        self.dated()
        data, today = self.data(), date(2026, 12, 12)
        e = next(e for e in data["events"] if str(e.get("t")).startswith("0001-01-01"))
        glu = next(s for s in data["labs"] if s["name"] == "Glucose")
        said = frozenset({look.ref("date", edits.key_of(e)), *(look.ref("date-pt", crossmatch.point_key(glu, p)) for p in glu["pts"][:2])})
        before, got = look.dates(data, "1980-01-01", today), look.dates(data, "1980-01-01", today, said)
        self.assertNotIn("0001-01-01", [x["t"] for x in got])
        lab = lambda xs: [(x["ref"], x["n"]) for x in xs if x["kind"] == "lab"]   # noqa: E731
        self.assertEqual(lab(got), [(lab(before)[0][0], 10)], "the day's own ref, two of its twelve left out")
        self.assertEqual(len(got), len(before) - 1)
        self.assertEqual(look.dates(data, "1980-01-01", today, frozenset()), before)
        # what points gives: the day's point keys, not those answered, once each
        imp = next(x for x in before if x["kind"] == "lab")["imp"]["id"]
        keys = look.points(data, imp, "2028-03-04")
        self.assertEqual(keys, [crossmatch.point_key(glu, p) for p in glu["pts"]])
        self.assertEqual(look.points(data, imp, "2028-03-04", said), keys[2:])
        self.assertEqual(look.points(data, imp, "2028-03-05"), [])

    def test_the_date_is_right_keeps_an_event_gone(self):
        visits = {"events": [event(4, "0001-01-01", "Fictional visit")], "labs": [], "costs": []}
        iid = self.store(visits, "Visits file")
        (x,) = self.dates_now()
        mid, n, title = self.say(x["ref"])
        self.assertEqual((n, title), (1, "Fictional visit"))
        got = self.listing()[0]
        self.assertEqual((got["dates"], got["counts"]["dates"]), ([], 0))
        self.assertEqual(got["said"]["n"], 1)
        self.assertEqual({k: got["said"]["items"][0][k] for k in ("id", "kind", "of", "title", "t", "why", "label", "n", "by")},
                         {"id": mid, "kind": "date_ok", "of": "event", "title": "Fictional visit", "t": "0001-01-01", "why": "too_early",
                          "label": "Visits file", "n": 1, "by": "robin"})
        self.store(visits, "Visits file again")   # imported again: still answered
        self.assertEqual(self.dates_now(), [])
        r = self.robin.post(f"/api/profiles/{self.pid}/imports/{iid}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.store(visits, "Visits file, a third time")   # undone, then imported again: still answered
        self.assertEqual(self.dates_now(), [])
        self.assertEqual(self.listing()[0]["said"]["n"], 1, "an import's Undo leaves the answer")

    def test_a_day_of_results_answered_comes_back_only_for_a_new_result(self):
        first = self.glucose(3)
        (x,) = self.dates_now()
        self.assertEqual((x["n"], x["imp"]["id"]), (3, first))
        mid, n, title = self.say(x["ref"])
        self.assertEqual((n, title), (3, "Lab results"))
        self.assertEqual(self.dates_now(), [])
        self.glucose(3, "Lab CSV again")   # imported again: its three answered too
        self.assertEqual(self.dates_now(), [])
        more = self.glucose(4, "Lab CSV with one more")   # the three and a fourth: the fourth alone is asked about
        self.assertEqual([(x["imp"]["id"], x["n"]) for x in self.dates_now()], [(more, 1)])
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                self.assertEqual(lookmarks.remove(db, self.pid, mid)["n"], 3)
        finally:
            db.close()
        self.assertEqual({x["imp"]["id"]: x["n"] for x in self.dates_now()}.get(more), 4, "asked again: the whole day")

    def test_an_answer_reads_the_kept_records(self):
        # (review I2) dates that stay wrong: a lab day AHEAD (year + 2) and a visit 0001-01-01, not dated()'s 2028 day
        self.store({"events": [event(4, "0001-01-01", "Fictional visit")], "labs": [], "costs": []}, "Visits file")
        self.glucose(3)
        db = dbm.connect()
        self.addCleanup(db.close)
        records.page(db, self.pid)   # the records page read once: kept
        rev = db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]
        before = self.part()
        never = AssertionError("the records put together again")
        # weakened: spies, an answer, its listing and its Undo work from the records kept, never putting them together
        with mock.patch.object(records, "assemble", side_effect=never), mock.patch.object(records, "_assemble", side_effect=never):
            mid, n, _ = self.say(next(x["ref"] for x in before["dates"] if x["kind"] == "lab"))
            got = self.part()
            self.listing()
            with dbm.transaction(db):
                self.assertEqual(lookmarks.remove(db, self.pid, mid)["n"], n)
            after = self.part()
        self.assertEqual(db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0], rev, "an answer isn't a change to the records")
        self.assertEqual((got["rev"], after["rev"]), (before["rev"], before["rev"]))
        self.assertEqual((len(before["said"]), len(got["said"]), len(after["said"])), (0, 1, 0))
        self.assertEqual(len(got["dates"]), len(before["dates"]) - 1)
        self.assertEqual(after["dates"], before["dates"])

    def test_say_refuses(self):
        self.store({"events": [event(4, "0001-01-01", "Fictional visit")], "labs": [], "costs": []}, "Visits file")
        self.glucose(3)
        refs = {x["kind"]: x["ref"] for x in self.dates_now()}
        with self.assertRaises(look.Gone):
            self.say("0" * 32)
        with self.assertRaises(look.Gone):
            self.say(refs["visit"], kind="not_same_visit")   # (needs-a-look 3 lists those)
        # weakened: only the cap is lowered (to 2, not 2,000, to need three results, not two thousand); the answer runs as is
        with mock.patch.object(lookmarks, "MOST", 2), self.assertRaises(look.TooMany):
            self.say(refs["lab"])
        self.assertEqual(self.part()["said"], [], "nothing written")
        self.say(refs["visit"])
        with self.assertRaises(look.Gone):
            self.say(refs["visit"])   # answered already
        self.assertEqual((look.GONE, look.TOO_MANY), ("That isn't waiting for you any more. Reload the page.",
                                                       "That day has more than 2,000 results, too many to answer at once."))

    # ---------------------------------------------------------------- the routes (routes_look.py)

    def marks(self):
        return f"/api/profiles/{self.pid}/look/marks"

    def logged(self):
        db = dbm.connect()
        try:
            return [json.loads(crypto.dec(d)) for (d,) in db.execute(
                "SELECT detail FROM activity WHERE profile_id=? AND action='edit' ORDER BY id", (self.pid,))]
        finally:
            db.close()

    def test_the_marks_routes(self):
        self.store({"events": [event(4, "0001-01-01", "Fictional visit")], "labs": [], "costs": []}, "Visits file")
        (x,) = self.robin.get(f"/api/profiles/{self.pid}/look").json()["dates"]
        r = self.robin.post(self.marks(), json={"ref": x["ref"], "kind": "date_ok"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        mid = r.json()["id"]
        self.assertEqual(r.json(), {"id": mid, "n": 1})
        got = self.robin.get(f"/api/profiles/{self.pid}/look").json()
        self.assertEqual((got["dates"], got["said"]["n"], got["said"]["items"][0]["id"]), ([], 1, mid))
        r = self.robin.delete(f"{self.marks()}/{mid}", headers=H)
        self.assertEqual((r.status_code, r.json()), (200, {"ok": True, "n": 1}), r.text)
        got = self.robin.get(f"/api/profiles/{self.pid}/look").json()
        self.assertEqual(([d["ref"] for d in got["dates"]], got["said"]), ([x["ref"]], {"items": [], "n": 0}))
        self.assertEqual(self.logged(), [{"action": "date_ok", "title": "Fictional visit"},
                                         {"action": "date_ok", "title": "Fictional visit", "undone": True}])
        # a day of results: how many, in the log too
        self.glucose(3)
        x = next(x for x in self.robin.get(f"/api/profiles/{self.pid}/look").json()["dates"] if x["kind"] == "lab")
        r = self.robin.post(self.marks(), json={"ref": x["ref"], "kind": "date_ok"}, headers=H)
        self.assertEqual((r.status_code, r.json()["n"]), (201, 3), r.text)
        self.assertEqual(self.robin.delete(f"{self.marks()}/{r.json()['id']}", headers=H).json(), {"ok": True, "n": 3})
        self.assertEqual(self.logged()[2:], [{"action": "date_ok", "title": "Lab results", "n": 3},
                                             {"action": "date_ok", "title": "Lab results", "undone": True, "n": 3}])

    def test_the_marks_routes_refuse(self):
        self.store({"events": [event(4, "0001-01-01", "Fictional visit")], "labs": [], "costs": []}, "Visits file")
        self.glucose(3)
        refs = {x["kind"]: x["ref"] for x in self.robin.get(f"/api/profiles/{self.pid}/look").json()["dates"]}
        post = lambda ref, kind="date_ok", headers=H: self.robin.post(self.marks(), json={"ref": ref, "kind": kind}, headers=headers)  # noqa: E731
        for ref, kind in (("0" * 32, "date_ok"), (refs["visit"], "not_same_visit")):
            r = post(ref, kind)
            self.assertEqual((r.status_code, r.json()["detail"]), (409, look.GONE), (ref, kind))
        for ref, kind in ((refs["visit"], "other"), ("a" * 65, "date_ok"), ("", "date_ok")):
            self.assertEqual(post(ref, kind).status_code, 422, (ref, kind))
        # weakened: only the cap is lowered (to 2, not 2,000); the route runs as is
        with mock.patch.object(lookmarks, "MOST", 2):
            r = post(refs["lab"])
        self.assertEqual((r.status_code, r.json()["detail"]), (400, look.TOO_MANY))
        r = post(refs["visit"], headers={})
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Request refused (cross-site check)."), "main.guard, as every change")
        mid = post(refs["visit"]).json()["id"]
        r = post(refs["visit"])
        self.assertEqual((r.status_code, r.json()["detail"]), (409, look.GONE), "answered already")
        self.assertEqual(self.robin.delete(f"{self.marks()}/{mid}").status_code, 403, "main.guard, as every change")
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                other = profiles.create_profile(db, "Look other routes (fictional)", owner_id=self.uid)
                theirs, _ = lookmarks.write(db, other, self.who, "date_ok", [("event", "ev:9", None)], SHOWN)
        finally:
            db.close()
        for gone in (theirs, 10 ** 9):
            r = self.robin.delete(f"{self.marks()}/{gone}", headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "No such answer."), gone)
        r = self.robin.delete(f"{self.marks()}/{'9' * 30}", headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "Not found."), "#1478")
        self.assertEqual(self.robin.delete(f"{self.marks()}/{mid}", headers=H).status_code, 200)
        self.assertEqual(len(self.logged()), 2, "a refusal logs nothing")

    def test_the_marks_routes_are_an_editors(self):
        """Both are an owner's and an editor's, as Waiting for you is: a viewer 403, a stranger 404, no session 401."""
        self.store({"events": [event(4, "0001-01-01", "Fictional visit")], "labs": [], "costs": []}, "Visits file")
        (x,) = self.robin.get(f"/api/profiles/{self.pid}/look").json()["dates"]
        body = {"ref": x["ref"], "kind": "date_ok"}
        mid = self.robin.post(self.marks(), json=body, headers=H).json()["id"]
        for who, code in ((self.kim, 403), (self.lee, 404), (client(), 401)):
            self.assertEqual(who.post(self.marks(), json=body, headers=H).status_code, code)
            self.assertEqual(who.delete(f"{self.marks()}/{mid}", headers=H).status_code, code)
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uids["lee"], self.pid))
        finally:
            db.close()
        self.assertEqual(self.lee.delete(f"{self.marks()}/{mid}", headers=H).status_code, 200)
        self.assertEqual(self.lee.post(self.marks(), json=body, headers=H).status_code, 201)


# ---------------------------------------------------------------- the same visit twice (needs-a-look 3, #1671)

T3 = "2026-12-03T09:30:00-05:00"   # (needs-a-look 3) a visit's start, with its offset, as FHIR and C-CDA write one


def visit(key, t=T3, title="Oncology follow-up (fictional)", k="visit"):
    """One record of an appointment, as an import of a single record brings it."""
    return {"events": [{"id": 1, "t": t, "k": k, "title": title, "key": key}], "labs": [], "costs": []}


class Visits(Profiles):
    """The same visit twice (needs-a-look 3, #1671; owner decision 17, the strict rule): look.same_visits, Merge…'s
    pair settled by a merge, and Not the same kept (lookmarks.py) through a re-import, an import's Undo and Export
    everything."""
    db, say, marks, logged = Marks.db, Marks.say, Marks.marks, Marks.logged   # (Marks' own helpers)

    def two(self):
        """Visits A, then Visits B, each with one record of one appointment, titled alike once evened: (their imports)."""
        return (self.store(visit("a:enc-1"), "Visits A"),
                self.store(visit("b:enc-1", title="oncology follow up (fictional)"), "Visits B"))

    def visits(self):
        return [x for x in self.listing()[0]["same"] if x["kind"] == "visit"]

    def edit(self, **body):
        """A correction made through POST …/edits (hide, merge): its id."""
        r = self.robin.post(f"/api/profiles/{self.pid}/edits", json=body, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def unedit(self, eid):
        r = self.robin.delete(f"/api/profiles/{self.pid}/edits/{eid}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)

    def test_the_strict_rule(self):
        def ev(n, imp, t=T3, title="Oncology follow-up (fictional)", k="visit", key=None):
            return {"id": n, "imp": imp, "t": t, "k": k, "title": title, "key": key or f"src{imp}:enc-{n}"}
        data = lambda *es: {"events": list(es), "imports": {"1": {"name": "A"}, "2": {"name": "B"}, "3": {"name": "C"}}}   # noqa: E731
        cases = [   # (what, the two records, how many listed)
            ("the same minute, titles alike once evened", (ev(1, 1), ev(2, 2, title="oncology follow up (fictional)")), 1),
            ("a minute apart", (ev(1, 1), ev(2, 2, t="2026-12-03T09:31:00-05:00")), 0),
            ("seconds apart, in one minute", (ev(1, 1, t="2026-12-03T09:30:00"), ev(2, 2, t="2026-12-03T09:30:45")), 1),
            ("one import", (ev(1, 1), ev(2, 1)), 0),
            ("a date alone", (ev(1, 1, t="2026-12-03"), ev(2, 2, t="2026-12-03")), 0),
            ("noon with no offset: a date alone (common.iso)", (ev(1, 1, t="2026-12-03T12:00:00"), ev(2, 2, t="2026-12-03T12:00:00")), 0),
            ("midnight with no offset", (ev(1, 1, t="2026-12-03T00:00:00"), ev(2, 2, t="2026-12-03T00:00:00")), 0),
            ("noon with an offset: a time", (ev(1, 1, t="2026-12-03T12:00:00-05:00"), ev(2, 2, t="2026-12-03T12:00:00-05:00")), 1),
            ("one instant in two offsets", (ev(1, 1), ev(2, 2, t="2026-12-03T14:30:00+00:00")), 1),
            ("one instant, written with Z", (ev(1, 1), ev(2, 2, t="2026-12-03T14:30:00Z")), 1),
            ("one wall clock in two offsets", (ev(1, 1), ev(2, 2, t="2026-12-03T09:30:00-06:00")), 0),
            ("no offset beside one: as written", (ev(1, 1, t="2026-12-03T09:30:00"), ev(2, 2)), 1),
            ("no offset beside one, at the other's UTC clock: as written, so not", (ev(1, 1, t="2026-12-03T14:30:00"), ev(2, 2)), 0),
            ("a space for the T: the same minute as written", (ev(1, 1, t="2026-12-03 09:30:00"), ev(2, 2, t="2026-12-03T09:30:00")), 1),
            ("not a time", (ev(1, 1, t="soon (fictional)"), ev(2, 2, t="soon (fictional)")), 0),
            ("no start", (ev(1, 1, t=None), ev(2, 2, t=None)), 0),
            ("another kind", (ev(1, 1), ev(2, 2, k="procedure")), 0),
            ("another title", (ev(1, 1), ev(2, 2, title="Cardiology follow-up (fictional)")), 0),
            # (review I1) what labmap.even leaves out as a lab name's filler is told apart, as labmap.same_name does:
            # a specimen (#569) and a single letter (#546)
            ("another specimen: blood and plasma", (ev(1, 1, title="Blood transfusion"), ev(2, 2, title="Plasma transfusion")), 0),
            ("another specimen: whole blood and plasma", (ev(1, 1, title="Whole blood donation"), ev(2, 2, title="Plasma donation")), 0),
            ("a letter left out", (ev(1, 1, title="Hepatitis B screening"), ev(2, 2, title="Hepatitis screening")), 0),
            ("no title", (ev(1, 1, title=""), ev(2, 2, title="")), 0),
            ("two lab draws", (ev(1, 1, k="lab"), ev(2, 2, k="lab")), 0),
            ("two documents", (ev(1, 1, k="document"), ev(2, 2, k="document")), 0),
            ("two messages", (ev(1, 1, k="message"), ev(2, 2, k="message")), 0),
            ("one record twice (one key)", (ev(1, 1, key="k:1"), ev(2, 2, key="k:1")), 0),
            ("one with no import", ({**ev(1, 1), "imp": None}, ev(2, 2)), 0),
            # (an imported file's author) a key holding the hash's separator: ("a", "b\x1ec") and ("a\x1eb", "c") would be one
            # target, an answer to one silencing the other
            ("a key holding the hash's separator", (ev(1, 1, key="a"), ev(2, 2, key="b\x1ec")), 0),
            *[(f"two of kind {k}", (ev(1, 1, k=k), ev(2, 2, k=k)), 1) for k in ("stay", "procedure", "imaging")],
        ]
        for what, es, n in cases:
            with self.subTest(what):
                self.assertEqual(len(look.same_visits(data(*es))), n)
        # the older import's record first, whichever the records list first; its ref the pair's target, either order
        (x,) = look.same_visits(data(ev(2, 2, key="b"), ev(1, 1, key="a")))
        self.assertEqual((x["a"], x["b"], x["ref"]), ({"event": 1, "label": "A"}, {"event": 2, "label": "B"}, lookmarks.target("event", "b", "a")))
        self.assertEqual((x["kind"], x["k"], x["title"], x["t"]), ("visit", "visit", "Oncology follow-up (fictional)", T3))
        (y,) = look.same_visits(data(ev(1, 3, key="a"), ev(9, 2, key="b")))
        self.assertEqual((y["a"]["event"], y["b"]["event"]), (9, 1), "the lower import id, not the lower record id")
        # three copies: one item a pair; one record twice beside another copy: one item (Ruling 4)
        self.assertEqual(len(look.same_visits(data(ev(1, 1), ev(2, 2), ev(3, 3)))), 3)
        self.assertEqual([(y["a"]["event"], y["b"]["event"]) for y in look.same_visits(data(ev(1, 1, key="k1"), ev(2, 2, key="k1"), ev(3, 3, key="k2")))], [(1, 3)])
        # answered "not the same": left out
        self.assertEqual(look.same_visits(data(ev(1, 1, key="a"), ev(2, 2, key="b")), frozenset({x["ref"]})), [])
        # (an imported file's author) a file of hundreds of copies of one appointment: never paired with each other; with
        # another import's copies, each pair found, up to PAIRS_MOST
        flood = [ev(n, 1, key=f"a:{n}") for n in range(1, 301)]
        self.assertEqual(look.same_visits(data(*flood)), [])
        self.assertEqual(len(look.same_visits(data(*flood, ev(301, 2)))), 300)
        # (review M3) and a second appointment after it, of another title: the ceiling stops there too
        other = [ev(401, 1, title="Cardiology follow-up (fictional)"), ev(402, 2, title="Cardiology follow-up (fictional)")]
        self.assertEqual(len(look.same_visits(data(*flood, ev(301, 2), ev(302, 2), *other))), 601)
        with mock.patch.object(look, "PAIRS_MOST", 50):   # weakened: the ceiling lowered to 50 (not 5,000) to need 600 pairs, not 5,001
            self.assertEqual(len(look.same_visits(data(*flood, ev(301, 2), ev(302, 2)))), 50)
            self.assertEqual(len(look.same_visits(data(*flood, ev(301, 2), ev(302, 2), *other))), 50)
        # what isn't a record is passed over, never raised on
        self.assertEqual(look.same_visits({"events": [None, "x (fictional)", 3, {"k": "visit"}], "imports": None}), [])
        self.assertEqual(look.same_visits({}), [])

    def test_one_claim_from_two_kinds_of_file(self):
        def row(n, imp, key, d="2026-05-01", billed=142.0, owe=40.0, prov="Dr. Rowan Pike", **e):
            return {"id": n, "imp": imp, "t": d + "T12:00:00", "k": "claim", "title": "Office visit", "key": key, **e}, {"id": n, "d": d, "billed": billed, "owe": owe, "prov": prov}
        data = lambda *rs: {"events": [e for e, _ in rs], "costs": [c for _, c in rs], "imports": {"1": {"name": "A"}, "2": {"name": "B"}}}   # noqa: E731
        a = row(1, 1, "claims-uhc:X1")
        (x,) = look.same_claims(data(row(2, 2, "claims-csv:EX-1", prov="ROWAN PIKE MD"), a))
        self.assertEqual((x["kind"], x["k"], x["a"], x["b"]), ("visit", "claim", {"event": 1, "label": "A"}, {"event": 2, "label": "B"}))
        for what, b in (("one format", row(2, 2, "claims-uhc:X2")), ("one import", row(2, 1, "claims-csv:1")), ("another day", row(2, 2, "claims-csv:1", d="2026-05-02")),
                        ("another share", row(2, 2, "claims-csv:1", owe=41.0)), ("another provider", row(2, 2, "claims-csv:1", prov="Dr. Ana Moss")),
                        ("hidden", row(2, 2, "claims-csv:1", hidden=1)), ("nothing billed", row(2, 2, "claims-csv:1", billed=0))):
            with self.subTest(what):
                self.assertEqual(look.same_claims(data(a, b)), [])
        self.assertEqual(look.same_claims(data(a, row(2, 2, "claims-csv:EX-1")), frozenset({lookmarks.target("event", "claims-uhc:X1", "claims-csv:EX-1")})), [])
        self.assertEqual(look.same_claims({"events": [None], "costs": [None, 3]}), [])
        with mock.patch.object(lookmarks, "target", side_effect=AssertionError):   # weakened: it's never to be called; one import's rows aren't gone through pair by pair
            self.assertEqual(look.same_claims(data(*[row(n, 1, f"{'ab'[n % 2]}:{n}") for n in range(1, 41)])), [])
        with mock.patch.object(look, "PAIRS_MOST", 7):   # weakened: a low ceiling, so few rows reach it; many copies are found up to it
            self.assertEqual(len(look.same_claims(data(*[row(n, 1 + n % 2, f"{'ab'[n % 2]}:{n}") for n in range(1, 41)]))), 7)

    def test_a_claim_from_two_files_is_listed_until_answered(self):
        """In Waiting for you, answered Not the same (kept) or gone once merged; Costs counts it once then."""
        def store(key, name):
            e = {"id": 1, "t": "2026-05-01T12:00:00", "k": "claim", "title": "Office visit", "key": key}
            c = {"id": 1, "d": "2026-05-01", "billed": 142.0, "paid": 102.0, "owe": 40.0, "prov": "Dr. Rowan Pike", "title": "Office visit"}
            self.store({"events": [e], "details": {}, "labs": [], "costs": [c]}, name)
        store("claims-uhc:X1", "Claims A")
        store("claims-csv:EX-1", "Claims B")
        (x,) = self.visits()
        self.assertEqual((x["k"], self.listing()[0]["counts"]["same"]), ("claim", 1))
        self.edit(event=x["a"]["event"], action="merge", other=x["b"]["event"])
        self.assertEqual(self.visits(), [])
        self.assertEqual(sum(c["owe"] for c in self.data()["costs"]), 40.0)

    def part_pay(self, *pays, claims=((1, "2026-03-10", 250.0),)):
        """A profile with claims (id, day, share) of one provider and payments (day, amount) to it; its ids by key."""
        self.store({"events": [{"id": i, "t": d + "T12:00:00", "k": "claim", "title": f"MRI {i}", "key": f"c:{i}"} for i, d, _ in claims], "details": {}, "labs": [],
                    "costs": [{"id": i, "d": d, "billed": 900.0, "paid": 500.0, "owe": owe, "prov": "Harbor Imaging", "title": f"MRI {i}"} for i, d, owe in claims]}, "Claims")
        self.store({"events": [], "labs": [], "costs": [], "outOfPocket": {"payments": [
            {"d": d, "payee": "Harbor Imaging", "amount": a, "group": "Medical bills", "key": f"pay:{n}"} for n, (d, a) in enumerate(pays)]}}, "Payments")
        return {e["key"]: e["id"] for e in self.data()["events"]}

    def parts(self):
        return [x for x in self.part()["same"] if x["kind"] == "part"]

    def owed(self):
        return self.data()["oop"]["years"][0]["notPaid"]

    def put_mark(self, **body):
        r = self.robin.put(f"/api/profiles/{self.pid}/costs/mark", json=body, headers=H)
        self.assertEqual(r.status_code, 200, r.text)

    def no(self, ref, status=201, c=None):
        r = (c or self.robin).post(f"/api/profiles/{self.pid}/look/marks", json={"ref": ref, "kind": "not_same_visit"}, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def test_a_payment_that_may_be_part_of_a_share_is_asked_about(self):
        """Costs counts both until it's answered; Yes links it and leaves the rest, and can be undone."""
        ids = self.part_pay(("2026-04-01", 100.0))
        (x,) = self.parts()
        self.assertEqual({k: x[k] for k in ("key", "amount", "payee", "d", "claim")},
                         {"key": "pay:0", "amount": 100.0, "payee": "Harbor Imaging", "d": "2026-04-01",
                          "claim": {"event": ids["c:1"], "title": "MRI 1", "d": "2026-03-10", "owe": 250.0, "left": 250.0}})
        got = self.listing()[0]
        self.assertEqual((self.owed(), got["counts"]["same"], got["parts"], got["counts"]["total"]), (250.0, 1, 1, 1))
        self.put_mark(payment=x["key"], claim=x["claim"]["event"])
        self.assertEqual((self.parts(), self.owed()), ([], 150.0))
        self.put_mark(payment=x["key"], claim=-1)
        self.assertEqual(([y["ref"] for y in self.parts()], self.owed()), ([x["ref"]], 250.0))

    def test_it_paid_no_claim_settles_a_payment_at_once(self):
        """However many claims it may be of, one answer; taken back, it's asked about again."""
        self.part_pay(("2026-04-01", 100.0), claims=((1, "2026-03-10", 250.0), (2, "2026-03-20", 180.0), (3, "2026-03-28", 300.0)))
        (x,) = self.parts()
        self.put_mark(payment=x["key"], claim=0)
        self.assertEqual((self.parts(), self.owed()), ([], 730.0))
        self.put_mark(payment=x["key"], claim=-1)
        self.assertEqual(self.parts(), [x])

    def test_a_link_stays_once_two_are_the_same_payment(self):
        """Yes on the later copy, then Same payment: the claim is still paid in part, and nothing is asked; matched again, the
        copy's link is forgotten too."""
        ids = self.part_pay(("2026-04-01", 100.0))
        self.store({"events": [], "labs": [], "costs": [], "outOfPocket": {"payments": [
            {"d": "2026-04-03", "payee": "Harbor Imaging", "amount": 100.0, "group": "Medical bills", "key": "pay:again"}]}}, "Payments again")
        self.assertEqual({x["key"] for x in self.parts()}, {"pay:0", "pay:again"})
        self.put_mark(payment="pay:again", claim=ids["c:1"])
        self.put_mark(payment="pay:again", same=True)
        self.assertEqual((self.parts(), self.owed()), ([], 150.0))
        self.put_mark(payment="pay:0", claim=-1)
        self.assertEqual(([x["key"] for x in self.parts()], self.owed()), (["pay:0"], 250.0))

    def test_no_isnt_asked_again_and_is_heeded(self):
        """No is kept, sealed, by both keys: figures stay, the payment is never matched to that claim after it, though it's then
        exactly what's left, nor by an export loaded elsewhere; Ask again takes it back."""
        ids = self.part_pay(("2026-04-01", 100.0), ("2026-04-02", 150.0))
        self.put_mark(payment="pay:1", claim=0)   # (else the two add up to the share, and are matched)
        (x,) = self.parts()
        for c, status in ((self.kim, 403), (self.lee, 404)):
            self.no(x["ref"], status, c)
        got = self.no(x["ref"])
        self.no(x["ref"], 409)
        self.assertEqual((self.parts(), self.owed()), ([], 250.0))
        self.put_mark(payment="pay:1", claim=-1)
        self.assertEqual(([y["key"] for y in self.parts()], self.owed()), (["pay:1"], 250.0), "not put together with it as parts")
        self.put_mark(payment="pay:1", claim=ids["c:1"])
        self.assertEqual((self.parts(), self.owed()), ([], 100.0), "nor taken as what's left")
        db = self.db()
        (row,) = db.execute("SELECT target, value FROM look_marks WHERE profile_id=?", (self.pid,)).fetchall()
        self.assertTrue(row["value"].startswith(crypto.FIELD))
        self.assertEqual(row["target"], x["ref"])
        kept = lookmarks.for_export(db, self.pid)
        self.assertEqual([(k["of"], k["key"], k["other"]) for k in kept], [("payment", "pay:0", "c:1")])
        self.assertEqual([c[:4] for _, c in lookmarks.check_export({"corrections": {"look": kept}})], [("not_same_visit", "payment", "pay:0", "c:1")])
        with dbm.transaction(db):   # the claim's key moved: the answer with it
            self.assertEqual(lookmarks.move_keys(db, self.pid, {"c:1": "c:9"}), 1)
        self.assertEqual(lookmarks.said(db, self.pid)["not_same_visit"], {lookmarks.target("payment", "pay:0", "c:9")})
        with dbm.transaction(db):
            lookmarks.move_keys(db, self.pid, {"c:9": "c:1"})
        (said,) = self.listing()[0]["said"]["items"]
        self.assertEqual((said["id"], said["of"], said["title"], said["t"], said["label"]), (got["id"], "payment", "MRI 1", "2026-03-10", "2026-04-01 Harbor Imaging"))
        r = self.robin.delete(f"/api/profiles/{self.pid}/look/marks/{got['id']}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.owed(), 0.0, "asked again: it's exactly what's left, so it settles the share")
        log = self.robin.get(f"/api/profiles/{self.pid}/activity?action=edit").json()
        said = [e["detail"] for e in (log["entries"] if isinstance(log, dict) else log) if e["detail"]["action"] == "not_same_visit"]
        self.assertEqual(said, [{"action": "not_same_visit", "title": "MRI 1", "of": "payment", "undone": True}, {"action": "not_same_visit", "title": "MRI 1", "of": "payment"}])

    def test_which_payments_are_asked_about(self):
        """The nearest claim first, the next once that is answered No; not one of another day, provider or a larger amount, nor a
        premium, a refund or one said to pay no claim; and many of a day in a bounded time."""
        from server import oop
        def ask(pays, claims=(("2026-03-10", 250.0),), no=frozenset()):   # pays: (day, amount, payee, what oop says of it)
            data = {"costs": [{"id": n, "d": d, "prov": "Harbor Imaging"} for n, (d, _) in enumerate(claims)],
                    "outOfPocket": {"payments": [{"d": d, "amount": a, "payee": w} for d, a, w, _ in pays]},
                    "oop": {"claims": [{"id": n, "key": f"c{n}", "owe": owe, "counted": owe} for n, (_, owe) in enumerate(claims)],
                            "payments": [{"i": n, "key": f"p{n}", **k} for n, (*_, k) in enumerate(pays)]}}
            return [(x["key"], x["claim"]["event"]) for x in look.part_payments(data, no)]
        two, pay = (("2026-03-10", 250.0), ("2026-03-28", 180.0)), ("2026-04-01", 100.0, "Harbor", {})
        self.assertEqual(ask([pay], two), [("p0", 1)])
        self.assertEqual(ask([pay], two, {lookmarks.target("payment", "p0", "c1")}), [("p0", 0)])
        self.assertEqual(ask([pay], two, {lookmarks.target("payment", "p0", f"c{n}") for n in (0, 1)}), [])
        self.assertEqual(ask([("2026-03-08", 100.0, "Harbor", {})], two), [("p0", 0)], "up to 3 days before the claim")
        for what, p in (("before it", ("2026-03-01", 100.0, "Harbor", {})), ("long after", ("2026-12-01", 100.0, "Harbor", {})), ("another payee", ("2026-04-01", 100.0, "Oak Dental", {})),
                        ("as much", ("2026-04-01", 250.0, "Harbor", {})), ("a refund", ("2026-04-01", -100.0, "Harbor", {})), ("a premium", (*pay[:3], {"premium": True})),
                        ("no claim", (*pay[:3], {"noClaim": True})), ("a claim's", (*pay[:3], {"claim": 3})), ("a bill's", (*pay[:3], {"bill": 3})), ("counted once", (*pay[:3], {"dup": 0}))):
            with self.subTest(what):
                self.assertEqual(ask([p]), [])
        start = time.process_time()
        self.assertEqual(len(ask([pay] * 5000, (("2026-03-10", 250.0),) * 5000)), 5000)
        self.assertLessEqual(len(ask([pay] * 5000, (("2026-03-10", 50.0),) * 5000)), 0)   # none has room: each looked at up to the ceiling
        self.assertLess(time.process_time() - start, 5)

    def test_listed_and_counted(self):
        ia, ib = self.two()
        data = self.data()
        ea, eb = (next(e for e in data["events"] if e["imp"] == i) for i in (ia, ib))
        (x,) = self.visits()
        self.assertEqual(x, {"ref": lookmarks.target("event", "a:enc-1", "b:enc-1"), "kind": "visit", "k": "visit",
                             "title": "Oncology follow-up (fictional)", "t": T3, "a": {"event": ea["id"], "label": "Visits A"},
                             "b": {"event": eb["id"], "label": "Visits B"}})
        self.assertEqual(self.listing()[0]["counts"]["same"], 1)
        r = self.robin.get(f"/api/profiles/{self.pid}/look/count")
        self.assertEqual((r.status_code, r.json()["by"]["same"], r.json()["total"]), (200, 1, 1), r.text)
        # the cap: a section's first LISTED, its count of them all
        self.store(visit("c:enc-2", title="Cardiology follow-up (fictional)"), "Visits C")
        self.store(visit("d:enc-2", title="Cardiology follow-up (fictional)"), "Visits D")
        self.addCleanup(look._cache.clear)   # (a list kept under the lowered cap isn't another test's)
        with mock.patch.object(look, "LISTED", 1):   # weakened: the cap lowered to 1 (not 500) to need two pairs, not 501
            got = self.listing()[0]
        self.assertEqual((len([y for y in got["same"] if y["kind"] == "visit"]), got["counts"]["same"]), (1, 2))

    def test_hidden_or_merged_isnt_asked_about(self):
        self.two()
        (x,) = self.visits()
        a, b = x["a"]["event"], x["b"]["event"]
        hid = self.edit(event=b, action="hide")
        self.assertEqual(self.visits(), [])
        self.unedit(hid)
        self.assertEqual([y["ref"] for y in self.visits()], [x["ref"]], "listed again, the same ref")
        merged = self.edit(event=a, action="merge", other=b)
        self.assertEqual(self.visits(), [])
        # (owner question 2, a) a third copy of it: asked about beside the record that holds the second
        self.store(visit("c:enc-1"), "Visits C")
        (y,) = self.visits()
        self.assertEqual((y["a"]["event"], y["b"]["label"], y["ref"]), (a, "Visits C", lookmarks.target("event", "a:enc-1", "c:enc-1")))
        self.unedit(merged)
        self.assertEqual(len({y["ref"] for y in self.visits()}), 3, "the merge undone: three items, one per pair")

    # ---------------------------------------------------------------- Not the same (look.say, lookmarks.py)

    def test_not_the_same_stays_gone(self):
        ia, ib = self.two()
        (x,) = self.visits()
        mid, n, title = self.say(x["ref"], "not_same_visit")
        self.assertEqual((n, title), (1, "Oncology follow-up (fictional)"))
        got = self.listing()[0]
        self.assertEqual(([y for y in got["same"] if y["kind"] == "visit"], got["counts"]["same"]), ([], 0))
        self.assertEqual({k: got["said"]["items"][0][k] for k in ("id", "kind", "of", "title", "t", "why", "label", "n", "by")},
                         {"id": mid, "kind": "not_same_visit", "of": "event", "title": "Oncology follow-up (fictional)", "t": "2026-12-03",
                          "why": None, "label": "Visits A", "n": 1, "by": "robin"})
        db = self.db()
        (row,) = db.execute("SELECT target, value FROM look_marks WHERE profile_id=?", (self.pid,)).fetchall()
        self.assertEqual(row["target"], lookmarks.target("event", "b:enc-1", "a:enc-1"))
        self.assertNotIn("enc-1", row["value"], "the keys sealed")
        self.store(visit("b:enc-1", title="oncology follow up (fictional)"), "Visits B again")   # one record twice: still answered
        self.assertEqual(self.visits(), [])
        r = self.robin.post(f"/api/profiles/{self.pid}/imports/{ib}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.store(visit("b:enc-1", title="oncology follow up (fictional)"), "Visits B, a third time")   # undone, then again
        self.assertEqual(self.visits(), [])
        # Export everything, loaded into another profile: answered there too
        checked = lookmarks.check_export({"corrections": {"look": lookmarks.for_export(db, self.pid)}})
        with dbm.transaction(db):
            other = profiles.create_profile(db, "Visits copy (fictional)", owner_id=self.uid)
            self.assertEqual(lookmarks.restore(db, other, checked), (1, 0))
        for data, name in ((visit("a:enc-1"), "Visits A"), (visit("b:enc-1", title="oncology follow up (fictional)"), "Visits B")):
            with dbm.transaction(db):
                records.store(db, other, data, "dataset")
        self.assertEqual([y for y in look.listing(db, other, self.uid)["same"] if y["kind"] == "visit"], [])
        with dbm.transaction(db):   # Ask again: listed again, by the same ref
            self.assertEqual(lookmarks.remove(db, self.pid, mid), {"kind": "not_same_visit", "title": "Oncology follow-up (fictional)", "n": 1})
        self.assertEqual([y["ref"] for y in self.visits()], [x["ref"]])

    def test_the_marks_routes_take_a_pair(self):
        self.two()
        (x,) = self.robin.get(f"/api/profiles/{self.pid}/look").json()["same"]
        body = {"ref": x["ref"], "kind": "not_same_visit"}
        r = self.robin.post(self.marks(), json=body, headers=H)
        self.assertEqual((r.status_code, r.json()["n"]), (201, 1), r.text)
        mid = r.json()["id"]
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/look").json()["same"], [])
        for again in (body, {**body, "kind": "date_ok"}):   # answered already; and a pair isn't a date
            r = self.robin.post(self.marks(), json=again, headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (409, look.GONE), again)
        r = self.robin.delete(f"{self.marks()}/{mid}", headers=H)
        self.assertEqual((r.status_code, r.json()), (200, {"ok": True, "n": 1}), r.text)
        self.assertEqual(self.logged(), [{"action": "not_same_visit", "title": "Oncology follow-up (fictional)"},
                                         {"action": "not_same_visit", "title": "Oncology follow-up (fictional)", "undone": True}])
        r = self.robin.post(self.marks(), json={**body, "kind": "date_ok"}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, look.GONE), "listed again, and still not a date")
        for who, code in ((self.kim, 403), (self.lee, 404), (client(), 401)):
            self.assertEqual(who.post(self.marks(), json=body, headers=H).status_code, code)
        self.assertEqual(self.robin.post(self.marks(), json=body).status_code, 403, "main.guard, as every change")
        self.assertEqual(self.part()["said"], [], "nothing written by a refusal")

    def test_say_refuses_a_pair(self):
        self.two()
        (x,) = self.visits()
        with self.assertRaises(look.Gone):
            self.say("0" * 32, "not_same_visit")
        with self.assertRaises(look.Gone):
            self.say(x["ref"])   # (date_ok) a pair isn't a date
        self.edit(event=x["a"]["event"], action="merge", other=x["b"]["event"])
        with self.assertRaises(look.Gone):
            self.say(x["ref"], "not_same_visit")   # the other left the records meanwhile
        self.assertEqual(self.part()["said"], [])
        # a list kept whose records were since read otherwise (its pair's ids now other records): refused, by the keys
        stale = {**self.part(), "same": [{**x, "b": {**x["b"], "event": x["a"]["event"]}}]}
        with mock.patch.object(look, "records_part", return_value=stale):   # weakened: a kept list made stale on purpose; say's own check of the keys runs as is
            with self.assertRaises(look.Gone):
                self.say(x["ref"], "not_same_visit")
        self.assertEqual(self.part()["said"], [])

    def test_a_pair_answered_from_the_kept_records(self):
        self.two()
        db = self.db()
        records.page(db, self.pid)   # the records page read once: kept
        rev = db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]
        before = self.part()
        never = AssertionError("the records put together again")
        with mock.patch.object(records, "assemble", side_effect=never), mock.patch.object(records, "_assemble", side_effect=never):   # weakened: spies; the answer, its listing and its Undo work from the records kept, never putting them together
            mid, n, _ = self.say(next(y["ref"] for y in before["same"] if y["kind"] == "visit"), "not_same_visit")
            self.assertEqual(self.visits(), [])
            with dbm.transaction(db):
                self.assertEqual(lookmarks.remove(db, self.pid, mid)["n"], n)
            self.assertEqual(len(self.visits()), 1)
        self.assertEqual(db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0], rev, "an answer isn't a change to the records")


# ---------------------------------------------------------------- a lab spreadsheet's matched columns (needs-a-look 2, #1671)

HEADERS = ["Drawn on (fictional)", "Analyte (fictional)", "Reading (fictional)", "Units"]
COLUMNS = {"0": "date", "1": "test", "2": "value", "3": "unit"}


class ColumnMaps(Profiles):
    """The columns of a lab spreadsheet matched by hand, kept per profile (csvmap.py) for needs-a-look 7 (#1383) to read
    the next one with: found by a keyed hash of its header row evened out, sealed, forgotten with its import's Undo
    unless another import used them since."""

    def db(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        return db

    def test_the_lookup_is_the_header_row_evened_out(self):
        same = csvmap.lookup(["Date ", "TEST", "Result (mg)"])
        self.assertEqual(csvmap.lookup(["date", "test", "result mg"]), same)
        self.assertNotEqual(csvmap.lookup(["test", "date", "result mg"]), same, "the columns' order is the file's")
        self.assertNotEqual(csvmap.lookup(["date", "test"]), same)
        self.assertRegex(same, r"^[0-9a-f]{32}$")
        self.assertEqual(csvmap.lookup(["d" * 200 + "x"]), csvmap.lookup(["d" * 200]), "a header as far as it's kept")
        self.assertEqual(csvmap.lookup(["Date_of_test", "ＴＥＳＴ"]), csvmap.lookup(["date of test", "test"]), "width and underscores evened out")
        # (review I1) a header in any script is kept as its letters, not left out: a row in another order, or another
        # row, is another lookup
        cyrillic = csvmap.lookup(["Дата", "Тест", "Значение"])
        self.assertEqual(csvmap.lookup(["дата ", "ТЕСТ", "значение."]), cyrillic)
        for other in (["Тест", "Дата", "Значение"], ["日付", "検査", "結果"], ["検査", "日付", "結果"], ["", "", ""]):
            with self.subTest(other=other):
                self.assertNotEqual(csvmap.lookup(other), cyrillic)
        self.assertNotEqual(csvmap.lookup(["日付", "検査", "結果"]), csvmap.lookup(["検査", "日付", "結果"]))
        self.assertNotEqual(csvmap.lookup(["Résultat"]), csvmap.lookup(["R sultat"]))
        self.assertEqual(len({csvmap.lookup([w]) for w in ("कि", "का", "क")}), 3, "a script's marks are part of its words")
        self.assertEqual(csvmap.lookup(["Re\u0301sultat"]), csvmap.lookup(["Résultat"]))
        # the same for every profile: the unique index carries the profile
        db = self.db()
        with dbm.transaction(db):
            other = profiles.create_profile(db, "Columns other (fictional)", owner_id=self.uid)
            ids = [csvmap.remember(db, pid, self.who, HEADERS, COLUMNS, None) for pid in (self.pid, other)]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual({r[0] for r in db.execute("SELECT lookup FROM csv_maps WHERE id IN (?, ?)", ids)}, {csvmap.lookup(HEADERS)})

    def test_columns_are_checked_in_plain_words(self):
        three = ["Date", "Test", "Value"]
        for headers, columns, why in (
                ([], {}, "it has no columns"),
                ("Date,Test,Value", {}, "it has no columns"),
                (["c"] * 501, {"0": "date", "1": "test", "2": "value"}, "it has more than 500 columns"),
                (three[:2] + ["v" * 201], {"0": "date"}, "a column's name isn't text of at most 200 characters"),
                (three[:2] + [7], {"0": "date"}, "a column's name isn't text of at most 200 characters"),
                (three, {"0": "date", "1": "test", "3": "value"}, "it matches a column the file doesn't have"),
                (three, {"0": "date", "1": "test", "-1": "value"}, "it matches a column the file doesn't have"),
                (three, {"0": "date", "1": "test", "two": "value"}, "it matches a column the file doesn't have"),
                (three, {"0": "date", "1": "test", True: "value"}, "it matches a column the file doesn't have"),
                (three, {"0": "date", "1": "test", "2": "mood"}, "it matches a column to something Sanguity doesn't read"),
                (three, {"0": "date", "1": "test", "2": None}, "it matches a column to something Sanguity doesn't read"),
                (three, {"0": "date", "1": "date", "2": "value"}, "it matches two columns to one field"),
                (three, {}, "it doesn't match a column to the date, the test name and the result value"),
                (three, "not columns", "it doesn't match a column to the date, the test name and the result value"),
                (three, {"0": "date"}, "it doesn't match a column to the test name and the result value"),
                (three, {"0": "date", "1": "test"}, "it doesn't match a column to the result value")):
            with self.subTest(why=why, columns=columns), self.assertRaises(ValueError) as e:
                csvmap.check_columns(headers, columns)
            self.assertEqual(str(e.exception), why)
        good = csvmap.check_columns(three, {"0": "date", 1: "test", "2": "value"})
        self.assertEqual(good, {0: "date", 1: "test", 2: "value"})
        self.assertEqual(csvmap.as_mapping(good), {"date": 0, "test": 1, "value": 2})
        self.assertEqual(csvmap.as_mapping(COLUMNS), {"date": 0, "test": 1, "value": 2, "unit": 3})

    def test_remembered_found_and_sealed(self):
        db = self.db()
        self.assertIsNone(csvmap.find(db, self.pid, HEADERS))
        with dbm.transaction(db):
            mid = csvmap.remember(db, self.pid, self.who, HEADERS, COLUMNS, None)
        got = csvmap.find(db, self.pid, HEADERS)
        self.assertEqual({k: got[k] for k in ("id", "headers", "columns")}, {"id": mid, "headers": HEADERS, "columns": {0: "date", 1: "test", 2: "value", 3: "unit"}})
        self.assertIsInstance(got["created"], int)
        self.assertEqual(csvmap.find(db, self.pid, [h.upper() + " " for h in HEADERS])["id"], mid, "the header row evened out")
        row = db.execute("SELECT lookup, mapping, used, import_id FROM csv_maps WHERE id=?", (mid,)).fetchone()
        for words in ("fictional", "Analyte", "Units", "date", "robin"):
            self.assertNotIn(words, row["mapping"])
        self.assertEqual(json.loads(crypto.dec(row["mapping"]))["by"], "robin")
        self.assertEqual((row["used"], row["import_id"]), (0, None))
        csvmap.used(db, [mid])
        self.assertGreater(db.execute("SELECT used FROM csv_maps WHERE id=?", (mid,)).fetchone()[0], 0)
        # matched again: the same row, changed in place, its import the new one's and not used since
        with dbm.transaction(db):
            again = csvmap.remember(db, self.pid, self.who, HEADERS, {"1": "date", "0": "test", "2": "value"}, 77)
        self.assertEqual(again, mid)
        self.assertEqual(tuple(db.execute("SELECT used, import_id FROM csv_maps WHERE id=?", (mid,)).fetchone()), (0, 77))
        self.assertEqual(csvmap.find(db, self.pid, HEADERS)["columns"], {0: "test", 1: "date", 2: "value"})
        with self.assertRaisesRegex(ValueError, "two columns to one field"), dbm.transaction(db):
            csvmap.remember(db, self.pid, self.who, HEADERS, {"0": "date", "1": "date", "2": "value"}, None)
        before = db.execute("SELECT mapping FROM csv_maps WHERE id=?", (mid,)).fetchone()[0]
        crypto.add_key(config.KEY_FILE); crypto.keyring.reset(); crypto.keyring.load()
        atrest.seal_everything(db)
        self.assertNotEqual(db.execute("SELECT mapping FROM csv_maps WHERE id=?", (mid,)).fetchone()[0], before, "sealed again under the new key")
        self.assertEqual(csvmap.find(db, self.pid, HEADERS)["columns"], {0: "test", 1: "date", 2: "value"})

    def test_an_imports_undo_forgets_its_map_unless_used_since(self):
        db = self.db()
        for use in (False, True):
            iid = self.store({"events": [event(1, "2026-12-01", "Fictional visit")], "labs": [], "costs": []}, "Columns file")
            with dbm.transaction(db):
                mid = csvmap.remember(db, self.pid, self.who, HEADERS, COLUMNS, iid)
            if use:   # another import read with it since
                csvmap.used(db, [mid])
            r = self.robin.post(f"/api/profiles/{self.pid}/imports/{iid}/undo", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(csvmap.find(db, self.pid, HEADERS) is not None, use, "kept only once used since")
        self.assertEqual(look.forget(db, 10 ** 9), 0)


# ---------------------------------------------------------------- unit choices (needs-a-look 4, #1648)

class UnitChoices(Profiles):
    """A person's choice for a test's results in a unit Sanguity can't convert (unitchoices.py): found by a keyed hash
    of the test (its code, else its name) and the unit's comparable form, sealed, changed in place, forgotten with its
    import's Undo unless used since, and carried by Export everything."""
    db = ColumnMaps.db

    def test_the_lookup_is_the_test_and_the_units_form(self):
        same = unitchoices.lookup("Vitamin D, 25-OH", "1989-3", "nmol/L")
        self.assertEqual(unitchoices.lookup("Another name (fictional)", "1989-3", "NMOL/l"), same, "the code wins; the unit's form")
        self.assertNotEqual(unitchoices.lookup("Vitamin D, 25-OH", "1989-3", "ng/mL"), same)
        named = unitchoices.lookup("Vitamin D, 25-OH", None, "nmol/L")
        self.assertNotEqual(named, same)
        self.assertEqual(unitchoices.lookup("vitamin d 25 oh", "  ", "nmol/L"), named, "no code: the name as labmap.norm has it")
        self.assertNotEqual(unitchoices.lookup("Vitamin D", None, "nmol/L"), named)
        self.assertEqual(unitchoices.ident("X", ""), "name:x")
        self.assertEqual(unitchoices.ident("X", " 1989-3 "), "loinc:1989-3")
        self.assertRegex(same, r"^[0-9a-f]{32}$")
        db = self.db()
        with dbm.transaction(db):
            other = profiles.create_profile(db, "Units other (fictional)", owner_id=self.uid)
            ids = [unitchoices.write(db, pid, self.who, "Vitamin D, 25-OH", "1989-3", "nmol/L", "apart", "ng/mL") for pid in (self.pid, other)]
        self.assertEqual(len(set(ids)), 2, "the unique index carries the profile")
        self.assertEqual({r[0] for r in db.execute("SELECT lookup FROM unit_choices WHERE id IN (?, ?)", ids)}, {same})

    def test_kept_sealed_and_changed_in_place(self):
        db = self.db()
        with dbm.transaction(db):
            cid = unitchoices.write(db, self.pid, self.who, "Vitamin D, 25-OH", "1989-3", "nmol/L", "apart", "ng/mL")
        look_up = unitchoices.lookup("Vitamin D, 25-OH", "1989-3", "nmol/L")
        self.assertEqual(unitchoices.chosen(db, self.pid), {look_up: {"id": cid, "choice": "apart", "to_unit": "ng/mL"}})
        row = db.execute("SELECT * FROM unit_choices WHERE id=?", (cid,)).fetchone()
        for words in ("Vitamin", "nmol", "robin", "1989-3"):   # (owner OK 2026-12-24)
            self.assertNotIn(words, row["value"])
            self.assertNotIn(words, row["lookup"])
        self.assertEqual((row["created_by"], row["changed"], row["changed_by"], row["used"], row["import_id"]), (self.uid, None, None, 0, None))
        kim = {"id": self.uids["kim"], "username": "kim"}
        with dbm.transaction(db):
            again = unitchoices.write(db, self.pid, kim, "Vitamin D, 25-OH", "1989-3", "nmol/l", "alias", "ng/mL")
        self.assertEqual(again, cid, "changed in place")
        row = db.execute("SELECT * FROM unit_choices WHERE id=?", (cid,)).fetchone()
        self.assertEqual((row["created_by"], row["changed_by"]), (self.uid, self.uids["kim"]))
        self.assertIsInstance(row["changed"], int)
        self.assertEqual(unitchoices.listing(db, self.pid),
                         [{"id": cid, "kind": "unit", "test": "Vitamin D, 25-OH", "unit": "nmol/l", "choice": "alias",
                           "to_unit": "ng/mL", "by": "kim", "at": row["changed"]}])
        with self.assertRaises(ValueError), dbm.transaction(db):
            unitchoices.write(db, self.pid, self.who, "Vitamin D, 25-OH", "1989-3", "nmol/L", "other", "ng/mL")
        with dbm.transaction(db):
            theirs = profiles.create_profile(db, "Units theirs (fictional)", owner_id=self.uid)
            self.assertIsNone(unitchoices.remove(db, theirs, cid), "another profile's id")
        before = db.execute("SELECT value FROM unit_choices WHERE id=?", (cid,)).fetchone()[0]
        crypto.add_key(config.KEY_FILE); crypto.keyring.reset(); crypto.keyring.load()
        atrest.seal_everything(db)
        self.assertNotEqual(db.execute("SELECT value FROM unit_choices WHERE id=?", (cid,)).fetchone()[0], before, "sealed again under the new key")
        self.assertEqual(unitchoices.chosen(db, self.pid)[look_up]["choice"], "alias")
        with dbm.transaction(db):
            self.assertEqual(unitchoices.remove(db, self.pid, cid), {"test": "Vitamin D, 25-OH", "unit": "nmol/l", "choice": "alias", "to_unit": "ng/mL"})
            self.assertIsNone(unitchoices.remove(db, self.pid, cid))
        self.assertEqual((unitchoices.chosen(db, self.pid), unitchoices.listing(db, self.pid)), ({}, []))

    def test_an_imports_undo_forgets_a_choice_unless_used_since(self):
        db = self.db()
        for use in (False, True):
            iid = self.store({"events": [event(1, "2026-12-01", "Fictional visit")], "labs": [], "costs": []}, "Units file")
            with dbm.transaction(db):
                cid = unitchoices.write(db, self.pid, self.who, "Vitamin D, 25-OH", "1989-3", "nmol/L", "apart", "ng/mL", import_id=iid)
            self.assertEqual(db.execute("SELECT import_id FROM unit_choices WHERE id=?", (cid,)).fetchone()[0], iid)
            if use:   # (needs-a-look 5 marks it so: another import read with it since)
                db.execute("UPDATE unit_choices SET used=1 WHERE id=?", (cid,))
            r = self.robin.post(f"/api/profiles/{self.pid}/imports/{iid}/undo", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(bool(unitchoices.chosen(db, self.pid)), use, "kept only once used since")
        self.assertEqual(look.forget(db, 10 ** 9), 0)

    def test_used_by_a_later_import(self):
        db = self.db()
        iid = self.store({"events": [event(1, "2026-12-01", "Fictional visit")], "labs": [], "costs": []}, "Units file")
        with dbm.transaction(db):
            cid = unitchoices.write(db, self.pid, self.who, "Vitamin D, 25-OH", "1989-3", "nmol/L", "apart", "ng/mL", import_id=iid)
            unitchoices.used(db, [cid, 10 ** 9])
            unitchoices.used(db, [])
        self.assertGreater(db.execute("SELECT used FROM unit_choices WHERE id=?", (cid,)).fetchone()[0], 0)
        self.assertEqual(look.forget(db, iid), 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE id=?", (cid,)).fetchone()[0], 1)
        self.assertIs(look.NOT_OFFERED, unitchoices.NOT_OFFERED)

    def test_check_export_is_pure_and_says_why(self):
        good = {"test": "Vitamin D, 25-OH", "unit": "nmol/L", "loinc": "1989-3", "choice": "apart", "to_unit": "ng/mL", "at": 5, "by": "robin"}
        # weakened: no pepper, as in the importer's sandboxed child (export.check_parts): proves it reads none
        with mock.patch.object(security, "_pepper", None):
            got = unitchoices.check_export({"corrections": {"units": [good]}})
        self.assertEqual([c for _, c in got], [("Vitamin D, 25-OH", "nmol/L", "1989-3", "apart", "ng/mL")])
        self.assertEqual(unitchoices.check_export({}), [])
        self.assertEqual(unitchoices.check_export({"corrections": {}}), [])
        (no_code,) = unitchoices.check_export({"corrections": {"units": [{**good, "loinc": None}]}})
        self.assertIsNone(no_code[1][2])
        for bad, why in (({"test": None}, "it has no test name"), ({"test": "  "}, "it has no test name"),
                         ({"test": "t" * 4097}, "it has no test name"),
                         ({"unit": 7}, "it has no unit"), ({"unit": ""}, "it has no unit"), ({"unit": "ratio"}, "it has no unit"),
                         ({"loinc": "1" * 41}, "its code isn't text of at most 40 characters"),
                         ({"loinc": 1989}, "its code isn't text of at most 40 characters"),
                         ({"choice": "other"}, "its choice isn't one Sanguity keeps"), ({"choice": None}, "its choice isn't one Sanguity keeps"),
                         ({"to_unit": None}, "it has no unit it was made against"), ({"to_unit": ""}, "it has no unit it was made against")):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                unitchoices.check_export({"corrections": {"units": [good, {**good, **bad}]}})
            self.assertEqual(str(e.exception), f"The export's unit choice 2 can't be loaded: {why}.")
        with self.assertRaisesRegex(ValueError, "^The export's unit choice 1 can't be loaded: it has no test name.$"):
            unitchoices.check_export({"corrections": {"units": ["not an object"]}})
        with self.assertRaisesRegex(ValueError, "^The export's corrections.units isn't a list, so it can't be loaded.$"):
            unitchoices.check_export({"corrections": {"units": {"test": "x"}}})
        db = self.db()
        for want in ((1, 0), (0, 1)):
            with dbm.transaction(db):
                self.assertEqual(unitchoices.restore(db, self.pid, got), want)
        (x,) = unitchoices.listing(db, self.pid)
        self.assertEqual({k: x[k] for k in ("test", "unit", "choice", "to_unit", "by", "at")},
                         {"test": "Vitamin D, 25-OH", "unit": "nmol/L", "choice": "apart", "to_unit": "ng/mL", "by": "robin", "at": 5})
        self.assertEqual([tuple(r) for r in db.execute("SELECT import_id, used, created_by FROM unit_choices WHERE profile_id=?", (self.pid,))],
                         [(None, 0, None)], "no import's: no Undo takes it")
        self.assertIn(unitchoices.lookup("Vitamin D, 25-OH", "1989-3", "nmol/L"), unitchoices.chosen(db, self.pid))
        self.assertEqual(unitchoices.for_export(db, self.pid), [{k: good[k] for k in ("test", "unit", "loinc", "choice", "to_unit", "at", "by")}])
        self.assertEqual(unitchoices.BY_MAX, export.BY_MAX)


# ---------------------------------------------------------------- results in a unit Sanguity can't convert (needs-a-look 4)

def vitd(unit, key, *pts, code="1989-3", name="Vitamin D, 25-OH"):
    """A lab series of fictional results [(time, value)]: Vitamin D, 25-OH by its LOINC code, unless told otherwise."""
    return {"name": name, "unit": unit, "loinc": code, "panel": "", "key": key, "n": len(pts), "txt": [],
            "pts": [[t, v, None, None, "", str(v)] for t, v in pts]}


def labs_only(*labs):
    return {"events": [], "labs": list(labs), "costs": []}


NAMED = "Vitamin D, 25-OH (nmol/L)"


class Units(Profiles):
    """(#1648) A test's results in a unit with no exact conversion to its chart's: named for their unit on every read
    (units.name_apart from records._assemble), their keys and drawer rows still the test's; Waiting for you's item for
    them, and its answers (Keep apart, the same unit written another way, another test), each undone."""
    db = ColumnMaps.db

    def two(self):
        """Lab file A's Vitamin D in ng/mL (the chart's), Lab file B's in nmol/L; B's import id."""
        self.store(labs_only(vitd("ng/mL", "a:vitd", ("2025-03-04T09:00:00", 30))), "Lab file A")
        return self.store(labs_only(vitd("nmol/L", "b:vitd", ("2025-06-02T09:00:00", 75), ("2025-09-01T09:00:00", 80))), "Lab file B")

    def served(self):
        db = self.db()
        return json.loads(records.served(db, self.pid)), json.loads(records.page(db, self.pid)[0])

    def test_a_unit_with_no_conversion_is_named_on_every_read(self):
        self.two()
        data = self.data()
        self.assertEqual(sorted(s["name"] for s in data["labs"]), ["Vitamin D, 25-OH", NAMED])
        b = next(s for s in data["labs"] if s["unit"] == "nmol/L")
        self.assertEqual(b["unitAsk"], {"test": "Vitamin D, 25-OH", "to": "ng/mL", "code": "1989-3", "chosen": None})
        self.assertNotIn("join", b)
        for got in self.served():
            self.assertEqual(sorted(s["name"] for s in got["labs"]), ["Vitamin D, 25-OH", NAMED])

    def test_keys_and_rows_follow_the_test(self):
        self.store(labs_only(vitd("ng/mL", "a:vitd", ("2025-03-04T09:00:00", 30))), "Lab file A")
        keyless = vitd("nmol/L", None, ("2025-06-02T09:00:00", 75))
        del keyless["key"]
        self.store({"events": [{"id": 1, "t": "2025-06-02T09:00:00", "k": "labitem", "title": "Vitamin D", "key": "b:day"}],
                    "details": {"1": {"type": "result", "rows": [["Vitamin D, 25-OH", "75", "nmol/L", "", ""]]}},
                    "labs": [keyless], "costs": []}, "Lab file B")
        data = self.data()
        s = next(x for x in data["labs"] if x["name"] == NAMED)
        p = s["pts"][0]
        before = {k: v for k, v in s.items() if k != "unitAsk"}
        self.assertEqual(crossmatch.point_key(s, p), crossmatch.point_key({**before, "name": "Vitamin D, 25-OH"}, p),
                         "a keyless series' point key: by its test's name, as before it was named")
        day = next(e for e in data["events"] if e["k"] == "labitem")
        self.assertEqual(data["details"][str(day["id"])]["series"], [NAMED], "the drawer's row: the chart it's in")

    def test_same_result_on_a_unit_named_pair(self):
        self.two()
        self.store(labs_only(vitd("nmol/L", "c:vitd", ("2025-06-02T09:00:00", 75))), "Lab file C")
        data = self.data()
        (pair,) = data["possible"]
        self.assertEqual((pair["a"]["name"], pair["b"]["name"]), ("Vitamin D, 25-OH", "Vitamin D, 25-OH"))
        r = self.robin.post(f"/api/profiles/{self.pid}/same", json={"ref": pair["ref"], "same": True}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertNotIn("possible", self.data())

    def test_an_exact_join_is_left_as_it_was(self):   # (#1540)
        self.store(labs_file("g/dL", 12.1, "12.1"), "Lab file A")
        self.store(labs_file("g/L", 131, "131"), "Lab file B")
        data = self.data()
        self.assertEqual([s["name"] for s in data["labs"]], ["Hemoglobin", "Hemoglobin"])
        gl = next(s for s in data["labs"] if s["unit"] == "g/L")
        self.assertEqual(gl["join"], ["g/dL", 0.1])
        self.assertFalse(any("unitAsk" in s or "unitAlias" in s for s in data["labs"]))

    # ---------------------------------------------------------------- the item (look.unit_items)

    def glucose_alias(self):
        """Glucose in mg/dL, then in "mg per dL" (a spelling Sanguity can't place): the "mg per dL" import's id."""
        self.store(labs_only(vitd("mg/dL", "a:glu", ("2025-03-04T09:00:00", 95), code=None, name="Glucose")), "Lab file G1")
        return self.store(labs_only(vitd("mg per dL", "b:glu", ("2025-06-02T09:00:00", 92), code=None, name="Glucose")), "Lab file G2")

    def test_listed_once_per_test_and_unit(self):
        b = self.two()
        part = self.part()
        self.assertEqual(part["units"], [{"ref": lookmarks.ref("unit", "loinc:1989-3", "nmol/l", "Vitamin D, 25-OH"), "test": "Vitamin D, 25-OH", "unit": "nmol/L",
                                          "loinc": "1989-3", "name": NAMED, "to_unit": "ng/mL", "n": 2,
                                          "imports": [{"id": b, "label": "Lab file B"}], "first": "2025-06-02", "last": "2025-09-01",
                                          "may_alias": False, "targets": []}])
        self.assertEqual(part["counts"]["units"], 1)
        c = self.store(labs_only(vitd("nmol/l", "c:vitd", ("2025-10-01T09:00:00", 70))), "Lab file C")
        (x,) = self.part()["units"]
        self.assertEqual((x["n"], x["imports"], x["unit"], x["name"], x["last"]),
                         (3, [{"id": b, "label": "Lab file B"}, {"id": c, "label": "Lab file C"}], "nmol/L", NAMED, "2025-10-01"))

    def test_not_listed(self):
        pt = ("2025-03-04T09:00:00", 1)
        self.store(labs_only(vitd("g/dL", "a:hb", pt, code=None, name="Hemoglobin"), vitd("mg/dL", "a:cr", pt, code="2160-0", name="Creatinine"),
                             vitd("mIU/L", "a:tsh", pt, code=None, name="TSH"), vitd("lb", "a:wt", pt, code=None, name="Weight"),
                             vitd("ng/mL", "a:vitd", pt)), "Lab file A")
        self.store(labs_only(vitd("g/L", "b:hb", pt, code=None, name="Hemoglobin"), vitd("mmol/L", "b:cr", pt, code="14683-7", name="Creatinine"),
                             vitd("", "b:tsh", pt, code=None, name="TSH"), vitd("kg", "b:wt", pt, code=None, name="Weight"),
                             {**vitd("nmol/L", "b:vitd", pt), "watch": True}), "Lab file B")
        part = self.part()
        self.assertEqual((part["units"], part["counts"]["units"]), ([], 0))
        self.assertFalse(any("unitAsk" in s for s in self.data()["labs"]))

    def test_may_alias_and_targets(self):
        self.glucose_alias()
        (g,) = self.part()["units"]
        self.assertEqual((g["test"], g["unit"], g["to_unit"], g["may_alias"], g["name"]), ("Glucose", "mg per dL", "mg/dL", True, "Glucose (mg per dL)"))
        self.assertEqual(g["targets"], [], "mg per dL converts exactly to no test charted")
        pt = ("2025-03-04T09:00:00", 1)
        self.two()
        self.store(labs_only(vitd("nmol/L", "a:b1", pt, code=None, name="Vitamin B1"),
                             vitd("pmol/L", "a:fo", pt, code=None, name="Folate (fictional)"),   # owner OK 2026-12-19 (Q5)
                             vitd("ng/mL", "a:fe", pt, code=None, name="Ferritin"),
                             {**vitd("nmol/L", "a:vt", pt, code=None, name="Vital marker (fictional)"), "panel": "Vitals"}), "Lab file T")
        got = {x["test"]: x for x in self.part()["units"]}
        # owner OK 2026-12-19 (Q5, review M2): never a molar mass (Glucose)
        self.assertEqual(got["Vitamin D, 25-OH"]["targets"], [{"name": "Folate (fictional)", "unit": "pmol/L"}, {"name": "Vitamin B1", "unit": "nmol/L"}],
                         "the same unit or a power of ten from it; never a molar mass (Glucose), a visit's Vitals, the test itself or a chart named for its unit")
        with mock.patch.object(look, "TARGETS_MOST", 1):   # weakened: only the cap is lowered
            look._cache.clear()
            self.assertEqual({x["test"]: x["targets"] for x in self.part()["units"]}["Vitamin D, 25-OH"], [{"name": "Folate (fictional)", "unit": "pmol/L"}], "by name")   # owner OK 2026-12-19 (Q5)
        with mock.patch.object(look, "TARGETS_MOST", 0):   # weakened: only the cap is lowered
            look._cache.clear()
            self.assertEqual({x["test"]: x["targets"] for x in self.part()["units"]}["Vitamin D, 25-OH"], [])
        look._cache.clear()

    def test_bounded_counted_and_kept(self):
        self.two()
        self.glucose_alias()
        with mock.patch.object(look, "LISTED", 1):   # weakened: only the cap is lowered (to 1, not 500); the listing code runs as is
            part = self.part()
        self.assertEqual(([x["test"] for x in part["units"]], part["counts"]["units"]), (["Glucose"], 2), "by test")
        look._cache.clear()
        part = self.part()
        # weakened: proves the kept list is read, not worked out again (neither the item nor the records' naming)
        with mock.patch.object(look, "unit_items", side_effect=AssertionError("worked out again")), \
                mock.patch.object(look.units, "name_apart", side_effect=AssertionError("named again")):
            self.assertEqual(self.part(), part)

    def test_your_answers_hold_unit_choices(self):
        self.two()
        db = self.db()
        with dbm.transaction(db):
            cid = unitchoices.write(db, self.pid, self.who, "Vitamin D, 25-OH", "1989-3", "nmol/L", "apart", "ng/mL")
            records._bump(db, self.pid)
        part = self.part()
        self.assertEqual((part["units"], part["counts"]["units"]), ([], 0), "chosen: not asked")
        self.assertEqual({k: part["said"][0][k] for k in ("id", "kind", "test", "unit", "choice", "to_unit", "by")},
                         {"id": cid, "kind": "unit", "test": "Vitamin D, 25-OH", "unit": "nmol/L", "choice": "apart", "to_unit": "ng/mL", "by": "robin"})
        db.execute("UPDATE unit_choices SET created=created-10 WHERE id=?", (cid,))   # (an older answer than the mark below)
        self.store({"events": [event(4, "0001-01-01", "Fictional visit")], "labs": [], "costs": []}, "Visits file")
        (x,) = self.part()["dates"]
        with dbm.transaction(db):
            mid, _, _ = look.say(db, self.pid, self.who, "date_ok", x["ref"])
        self.assertEqual([(y["kind"], y["id"]) for y in self.part()["said"]], [("date_ok", mid), ("unit", cid)], "newest first")
        for (iid,) in db.execute("SELECT id FROM imports WHERE profile_id=? ORDER BY id DESC", (self.pid,)).fetchall():
            r = self.robin.post(f"/api/profiles/{self.pid}/imports/{iid}/undo", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(records.page(db, self.pid), "every import undone")
        self.assertEqual([y["kind"] for y in self.part()["said"]], ["date_ok", "unit"], "Your answers still lists them")

    # ---------------------------------------------------------------- answering (look.choose_unit, routes_look.py)

    logged = Marks.logged

    def units_url(self):
        return f"/api/profiles/{self.pid}/look/units"

    def units_now(self):
        r = self.robin.get(f"/api/profiles/{self.pid}/look")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["units"]

    def plain_activity(self):
        """Every plain column of the profile's activity rows, as text (the detail is sealed)."""
        db = self.db()
        return " ".join(str(v) for r in db.execute("SELECT * FROM activity WHERE profile_id=?", (self.pid,)) for k, v in dict(r).items() if k != "detail")

    def test_keep_apart(self):
        self.two()
        (x,) = self.units_now()
        rev = records.page(self.db(), self.pid)[1]
        r = self.robin.post(self.units_url(), json={"ref": x["ref"], "choice": "apart"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        cid = r.json()["id"]
        self.assertEqual(r.json(), {"id": cid, "choice": "apart"})
        self.assertEqual(self.units_now(), [])
        b = next(s for s in self.data()["labs"] if s["unit"] == "nmol/L")
        self.assertEqual((b["name"], b["unitAsk"]["chosen"]), (NAMED, "apart"), "still named: kept apart")
        said = self.robin.get(f"/api/profiles/{self.pid}/look").json()["said"]
        self.assertEqual((said["n"], {k: said["items"][0][k] for k in ("id", "kind", "test", "unit", "choice", "to_unit", "by")}),
                         (1, {"id": cid, "kind": "unit", "test": "Vitamin D, 25-OH", "unit": "nmol/L", "choice": "apart", "to_unit": "ng/mL", "by": "robin"}))
        self.assertEqual(self.logged(), [{"action": "unit", "choice": "apart", "title": "Vitamin D, 25-OH", "unit": "nmol/L"}])
        for words in ("Vitamin", "nmol", "ng/mL"):
            self.assertNotIn(words, self.plain_activity())
        self.assertNotEqual(records.page(self.db(), self.pid)[1], rev, "the records' revision moved: they're named by it")
        # remembered: a later import of the same test and unit is named, and not asked about
        self.store(labs_only(vitd("NMOL/l", "d:vitd", ("2025-11-01T09:00:00", 60))), "Lab file D")
        self.assertEqual(self.units_now(), [])
        self.assertEqual(sorted(s["name"] for s in self.data()["labs"]), ["Vitamin D, 25-OH", NAMED, NAMED])
        # Ask again: listed again, all three results
        r = self.robin.delete(f"{self.units_url()}/{cid}", headers=H)
        self.assertEqual((r.status_code, r.json()), (200, {"ok": True}), r.text)
        (y,) = self.units_now()
        self.assertEqual((y["ref"], y["n"]), (x["ref"], 3))
        self.assertEqual(self.logged()[-1], {"action": "unit", "choice": "apart", "title": "Vitamin D, 25-OH", "unit": "nmol/L", "undone": True})
        r = self.robin.delete(f"{self.units_url()}/{cid}", headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "No such choice."))

    def test_same_unit_written_another_way(self):
        self.glucose_alias()
        (x,) = self.units_now()
        r = self.robin.post(self.units_url(), json={"ref": x["ref"], "choice": "alias"}, headers=H)
        self.assertEqual((r.status_code, r.json()["choice"]), (201, "alias"), r.text)
        data = self.data()
        g, first = (next(s for s in data["labs"] if s["unit"] == u) for u in ("mg per dL", "mg/dL"))
        self.assertEqual((g["name"], g["unitAlias"], g["join"], "unitAsk" in g), ("Glucose", "mg/dL", ["mg/dL", 1.0], False))
        self.assertEqual(g["conv"], first["conv"])
        self.assertEqual(self.units_now(), [])
        self.assertEqual(self.logged(), [{"action": "unit", "choice": "alias", "title": "Glucose", "unit": "mg per dL", "to": "mg/dL"}])
        # its Undo: named again, and asked again
        self.assertEqual(self.robin.delete(f"{self.units_url()}/{r.json()['id']}", headers=H).status_code, 200)
        self.assertEqual([y["ref"] for y in self.units_now()], [x["ref"]])
        self.assertIn("Glucose (mg per dL)", [s["name"] for s in self.data()["labs"]])

    def test_refusals(self):
        self.two()
        (x,) = self.units_now()
        post = lambda body, c=None, headers=H: (c or self.robin).post(self.units_url(), json=body, headers=headers)  # noqa: E731
        for body, code, said in (({"ref": x["ref"], "choice": "alias"}, 400, look.NOT_OFFERED),
                                 ({"ref": x["ref"], "choice": "other", "target": "Nothing (fictional)"}, 400, look.NO_TARGET),
                                 ({"ref": x["ref"], "choice": "other"}, 400, look.NO_TARGET),
                                 ({"ref": "0" * 32, "choice": "apart"}, 409, look.GONE)):
            r = post(body)
            self.assertEqual((r.status_code, r.json()["detail"]), (code, said), body)
        for body in ({"ref": x["ref"], "choice": "maybe"}, {"ref": "", "choice": "apart"}, {"ref": "a" * 65, "choice": "apart"},
                     {"ref": x["ref"], "choice": "other", "target": "t" * 121}):
            self.assertEqual(post(body).status_code, 422, body)
        r = post({"ref": x["ref"], "choice": "apart"}, headers={})
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Request refused (cross-site check)."), "main.guard, as every change")
        self.assertEqual((look.NOT_OFFERED, look.NO_TARGET), ("That choice isn't offered for these results. Reload the page.", "Pick one of the tests offered."))
        self.assertEqual(self.logged(), [], "a refusal logs nothing")
        db = self.db()
        with dbm.transaction(db):
            other = profiles.create_profile(db, "Units other routes (fictional)", owner_id=self.uid)
            theirs = unitchoices.write(db, other, self.who, "Vitamin D, 25-OH", "1989-3", "nmol/L", "apart", "ng/mL")
            mine = unitchoices.write(db, self.pid, self.who, "Lipase", None, "units/L", "alias", "U/L")
        for gone in (theirs, 10 ** 9):
            r = self.robin.delete(f"{self.units_url()}/{gone}", headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "No such choice."), gone)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE id=?", (theirs,)).fetchone()[0], 1, "another profile's kept")
        self.assertEqual(self.robin.delete(f"{self.units_url()}/{'9' * 30}", headers=H).status_code, 404, "#1478")
        self.assertEqual(self.robin.delete(f"{self.units_url()}/{mine}").status_code, 403, "main.guard, as every change")
        # an editor's, as Waiting for you is: a viewer 403, a stranger 404, no session 401
        for who, code in ((self.kim, 403), (self.lee, 404), (client(), 401)):
            self.assertEqual(post({"ref": x["ref"], "choice": "apart"}, who).status_code, code)
            self.assertEqual(who.delete(f"{self.units_url()}/{mine}", headers=H).status_code, code)
        self.assertEqual((self.units_now()[0]["ref"], db.execute("SELECT COUNT(*) FROM unit_choices WHERE id=?", (mine,)).fetchone()[0]), (x["ref"], 1))
        with dbm.transaction(db):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uids["lee"], self.pid))
        self.assertEqual(self.lee.delete(f"{self.units_url()}/{mine}", headers=H).status_code, 200)
        self.assertEqual(post({"ref": x["ref"], "choice": "apart"}, self.lee).status_code, 201)

    def test_another_test(self):
        self.two()
        self.store(labs_only(vitd("nmol/L", "t:b1", ("2025-03-04T09:00:00", 120), code=None, name="Vitamin B1")), "Lab file T")
        (x,) = self.units_now()
        self.assertEqual(x["targets"], [{"name": "Vitamin B1", "unit": "nmol/L"}])
        before = next(s for s in self.data()["labs"] if s["unit"] == "ng/mL")
        r = self.robin.post(self.units_url(), json={"ref": x["ref"], "choice": "other", "target": "Vitamin B1"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        change = r.json()["change"]
        self.assertEqual(r.json(), {"change": change, "results": 2, "choice": "other"})
        data = self.data()
        self.assertEqual(sorted((s["name"], len(s["pts"])) for s in data["labs"]), [("Vitamin B1", 1), ("Vitamin B1", 2), ("Vitamin D, 25-OH", 1)])
        self.assertEqual(next(s for s in data["labs"] if s["unit"] == "ng/mL"), before, "the chart's own results untouched")
        self.assertEqual(self.units_now(), [])
        self.assertEqual(self.logged(), [{"action": "unit", "choice": "other", "title": "Vitamin D, 25-OH", "unit": "nmol/L", "to": "Vitamin B1"}])
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/look").json()["said"]["n"], 0, "a lab name match: not one of Your answers")
        r = self.robin.post(f"/api/profiles/{self.pid}/labmaps/undo/{change}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([y["ref"] for y in self.units_now()], [x["ref"]])

    def test_two_tests_on_one_code(self):
        """(review M1) two charts by one LOINC code, each with results in a unit neither converts from: two items, two
        refs, and Another test moves the results of the one whose ref was sent, never the other's."""
        X = "Vitamin D 25 Hydroxy (fictional)"
        pt = ("2025-03-04T09:00:00", 30)
        self.store(labs_only(vitd("ng/mL", "a:vitd", pt), vitd("ng/mL", "a:vx", pt, name=X)), "Lab file A")
        self.store(labs_only(vitd("nmol/L", "b:vitd", ("2025-06-02T09:00:00", 75)), vitd("nmol/L", "b:vx", ("2025-06-02T09:00:00", 76), name=X),
                             vitd("nmol/L", "t:b1", ("2025-03-04T09:00:00", 120), code=None, name="Vitamin B1")), "Lab file B")
        items = {x["test"]: x for x in self.units_now()}
        self.assertEqual(sorted(items), sorted(["Vitamin D, 25-OH", X]))
        self.assertNotEqual(items[X]["ref"], items["Vitamin D, 25-OH"]["ref"])
        r = self.robin.post(self.units_url(), json={"ref": items[X]["ref"], "choice": "other", "target": "Vitamin B1"}, headers=H)
        self.assertEqual((r.status_code, r.json()["results"]), (201, 1), r.text)
        self.assertEqual(self.logged()[-1]["title"], X)
        self.assertEqual([x["ref"] for x in self.units_now()], [items["Vitamin D, 25-OH"]["ref"]], "the other's still asked about")
        self.assertEqual(sorted(p[1] for s in self.data()["labs"] if s["name"] == "Vitamin B1" for p in s["pts"]), [76, 120])

    def test_answering_puts_nothing_together(self):
        self.two()
        (x,) = self.units_now()   # (the list read, as the page reads it first)
        # weakened: proves answering reads the kept list, never assembles
        with mock.patch.object(records, "assemble", side_effect=AssertionError("put together")):
            r = self.robin.post(self.units_url(), json={"ref": x["ref"], "choice": "apart"}, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
            self.assertEqual(self.robin.delete(f"{self.units_url()}/{r.json()['id']}", headers=H).status_code, 200)


# ---------------------------------------------------------------- step LOOK-1 (needs-a-look 2, #1671)

def look1():
    """The index of step LOOK-1 in db.SCHEMA, found by its SQL, never by its number."""
    return next(i for i, sql in enumerate(dbm.SCHEMA) if "CREATE TABLE look_marks" in sql)


def look2():
    """The index of step LOOK-2 in db.SCHEMA, found by its SQL, never by its number."""
    return next(i for i, sql in enumerate(dbm.SCHEMA) if "CREATE TABLE unit_choices" in sql)


def look3():
    """The index of step LOOK-3 in db.SCHEMA, found by its SQL, never by its number."""
    return next(i for i, sql in enumerate(dbm.SCHEMA) if "ALTER TABLE jobs ADD COLUMN units" in sql)


class Schema(unittest.TestCase):
    """Step LOOK-1: look_marks and csv_maps, and edits made again with result_day in its action CHECK, every row and
    id kept, its sqlite_sequence row carried over so no id is given again (#588). Step LOOK-2: unit_choices. Step LOOK-3: jobs.units."""

    def built(self, upto):
        """A database file with the first upto schema steps, as test_ids' version-39 test builds one."""
        d = tempfile.mkdtemp(prefix="sanguity-look1-")
        self.addCleanup(shutil.rmtree, d, True)
        db = sqlite3.connect(os.path.join(d, "before.db"), isolation_level=None)
        self.addCleanup(db.close)
        db.execute("PRAGMA foreign_keys=ON")   # as the app's connections have it
        for v, sql in enumerate(dbm.SCHEMA[:upto], start=1):
            db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        return db

    def test_look1_copies_every_edit_and_widens_the_check(self):
        db = self.built(look1())
        x = db.execute
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        x("""INSERT INTO edits(id, profile_id, target, target_key, action, other, other_key, value, created_by, at)
             VALUES(5, 2, 't5', 'k5', 'merge', 'o5', 'ok5', 'v5', 3, 11)""")
        x("INSERT INTO edits(id, profile_id, target, target_key, action, value, created_by, at) VALUES(6, 2, 't6', 'k6', 'kind_rule', 'v6', NULL, 12)")
        x("INSERT INTO edits(id, profile_id, target, target_key, action, at) VALUES(9, 2, 't9', 'k9', 'hide', 13)")
        x("DELETE FROM edits WHERE id=9")   # the highest id, gone: never given again
        with self.assertRaises(sqlite3.IntegrityError):
            x("INSERT INTO edits(profile_id, target, target_key, action, at) VALUES(2, 't', 'k', 'result_day', 1)")
        before = x("SELECT * FROM edits ORDER BY id").fetchall()
        index = x("SELECT sql FROM sqlite_master WHERE name='edits_target'").fetchone()
        self.assertEqual(len(before), 2)

        dbm.upgrade(db)
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(x("SELECT * FROM edits ORDER BY id").fetchall(), before, "every row, every column, as it was")
        self.assertEqual(x("SELECT sql FROM sqlite_master WHERE name='edits_target'").fetchone(), index)
        self.assertEqual(x("SELECT seq FROM sqlite_sequence WHERE name='edits'").fetchall(), [(9,)], "the deleted id's seq kept")
        self.assertEqual(x("INSERT INTO edits(profile_id, target, target_key, action, at) VALUES(2, 't', 'k', 'hide', 1)").lastrowid, 10)
        x("INSERT INTO edits(profile_id, target, target_key, action, at) VALUES(2, 't', 'k', 'result_day', 1)")   # (needs-a-look 8)
        with self.assertRaises(sqlite3.IntegrityError):
            x("INSERT INTO edits(profile_id, target, target_key, action, at) VALUES(2, 't', 'k', 'nonsense', 1)")
        self.assertIn("AUTOINCREMENT", x("SELECT sql FROM sqlite_master WHERE type='table' AND name='edits'").fetchone()[0])
        self.assertEqual([n for (n,) in x("SELECT name FROM sqlite_master") if n.startswith("edits_look1")], [])
        names = [n for (n,) in x("SELECT name FROM sqlite_sequence")]
        self.assertEqual(sorted(names), sorted(set(names)), "one sqlite_sequence row a table")
        self.assertEqual(x("PRAGMA foreign_key_check").fetchall(), [])
        x("DELETE FROM users WHERE id=3")   # its references still set null
        self.assertEqual(x("SELECT created_by FROM edits WHERE id=5").fetchone(), (None,))

    def test_look1_with_no_edit_ever(self):
        db = self.built(look1())
        dbm.upgrade(db)
        x = db.execute
        self.assertEqual(x("SELECT COUNT(*) FROM sqlite_sequence WHERE name='edits_look1'").fetchone()[0], 0)
        self.assertLessEqual(x("SELECT COUNT(*) FROM sqlite_sequence WHERE name='edits'").fetchone()[0], 1)
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        self.assertEqual(x("INSERT INTO edits(profile_id, target, target_key, action, at) VALUES(2, 't', 'k', 'hide', 1)").lastrowid, 1)

    def test_the_new_tables(self):
        db = self.built(look1())
        dbm.upgrade(db)
        x = db.execute
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        mark = "INSERT INTO look_marks(profile_id, kind, target, value, created, created_by) VALUES(2, ?, ?, 'v', 1, 3)"
        x(mark, ("date_ok", "t1"))
        x(mark, ("not_same_visit", "t1"))   # (another kind, the same target)
        with self.assertRaises(sqlite3.IntegrityError):
            x(mark, ("other", "t2"))
        with self.assertRaises(sqlite3.IntegrityError):
            x(mark, ("date_ok", "t1"))
        cmap = "INSERT INTO csv_maps(profile_id, lookup, mapping, import_id, created, created_by) VALUES(2, ?, 'm', 7, 1, 3)"
        x(cmap, ("l1",))
        with self.assertRaises(sqlite3.IntegrityError):
            x(cmap, ("l1",))
        self.assertEqual(x("SELECT used FROM csv_maps").fetchall(), [(0,)], "never used yet")
        for t in ("look_marks", "csv_maps"):
            self.assertIn("AUTOINCREMENT", x("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0], t)
        x("DELETE FROM users WHERE id=3")
        self.assertEqual([x(f"SELECT DISTINCT created_by FROM {t}").fetchall() for t in ("look_marks", "csv_maps")], [[(None,)], [(None,)]])
        x("DELETE FROM profiles WHERE id=2")
        self.assertEqual([x(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("look_marks", "csv_maps")], [0, 0])

    def test_look2_the_unit_choices_table(self):
        db = self.built(look2())
        x = db.execute
        self.assertIsNone(x("SELECT 1 FROM sqlite_master WHERE name='unit_choices'").fetchone())
        dbm.upgrade(db)
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(4, 'omar', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        add = "INSERT INTO unit_choices(profile_id, lookup, value, import_id, created, created_by) VALUES(2, ?, 'v', 7, 1, 3)"
        x(add, ("l1",))
        with self.assertRaises(sqlite3.IntegrityError):
            x(add, ("l1",))
        x("UPDATE unit_choices SET changed=2, changed_by=4")
        self.assertEqual(x("SELECT used, import_id, changed, changed_by FROM unit_choices").fetchall(), [(0, 7, 2, 4)])
        self.assertIn("AUTOINCREMENT", x("SELECT sql FROM sqlite_master WHERE type='table' AND name='unit_choices'").fetchone()[0])
        x("DELETE FROM users WHERE id IN (3, 4)")
        self.assertEqual(x("SELECT created_by, changed_by FROM unit_choices").fetchall(), [(None, None)])
        x("DELETE FROM profiles WHERE id=2")
        self.assertEqual(x("SELECT COUNT(*) FROM unit_choices").fetchone()[0], 0)

    def test_look3_the_jobs_units_column(self):
        db = self.built(look3())
        x = db.execute
        self.assertNotIn("units", [r[1] for r in x("PRAGMA table_info(jobs)")])
        dbm.upgrade(db)
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertIn("units", [r[1] for r in x("PRAGMA table_info(jobs)")])
        self.assertIn(("jobs", "id", "units"), atrest.FIELDS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
