#!/usr/bin/env python3
"""Household's server part (#1669, server/household.py, GET /api/household): one signed-in request answers, for each
profile the account is a member of and only those, today's scheduled medication doses with the dose logged for each
(the phone's too), the As needed lines, the next appointments, the follow-ups dated within a fortnight, the account's
role on each and the profiles left off. A profile of another account's never shows, not even its name, an admin's
answer included. Two per-account settings (household.left, household.start). Each profile shown is logged in its
activity as opened on Household, once a session. Fictional data only.

  python3 tests/test_household.py
"""
import atexit, json, os, re, shutil, sys, tempfile, unittest
from datetime import date, datetime, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-household-test-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "none", "corrections.json"))
for d in ("records", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import (accounts, calendar, clock, config, crypto, db as dbm, demo, household, jobs, look, main, med_reminders, profiles, records,   # noqa: E402
                    route_policy, supply, watch_store, whats_new)
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
# robin owns, kim views, pat edits, lee is a stranger to robin's profiles (and has one of his own)
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "pat": "granite willow saffron owl",
      "lee": "copper meadow violin tide", "ash": "lighthouse thistle amber fern",
      "sam": "orchard falcon pewter rain"}   # ash: an admin on none of them; sam: on no profile until Start gives him some
UID = {}
_ctx = []


def client():
    return TestClient(main.app, base_url="http://testserver")


def login(name):
    c = client()
    r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
    assert r.status_code == 200, r.text
    return c


def setUpModule():
    _ctx.append(client().__enter__())
    db = dbm.connect()
    try:
        UID.update({n: accounts.create(db, n, is_admin=n == "ash", password=pw)[0] for n, pw in PW.items()})
    finally:
        db.close()


def tearDownModule():
    _ctx.pop().__exit__(None, None, None)


class Settings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = {n: login(n) for n in ("robin", "kim")}

    def test_two_settings_of_ones_own(self):
        got = self.c["robin"].get("/api/settings/user").json()
        self.assertEqual((got["household.left"], got["household.start"]), (None, False))
        for value, code in (([3, 3, 9], 200), ([], 200), (None, 200), ("3", 400), ([True], 400), ([0], 400),
                            ([2 ** 53 + 1], 400), ([1.5], 400), (list(range(1, 502)), 400)):
            self.assertEqual(self.c["robin"].put("/api/settings/user/household.left", json={"value": value}, headers=H).status_code,
                             code, value)
        self.c["robin"].put("/api/settings/user/household.left", json={"value": [3, 3, 9]}, headers=H)
        self.assertEqual(self.c["robin"].get("/api/settings/user").json()["household.left"], [3, 9])
        self.assertEqual(self.c["kim"].get("/api/settings/user").json()["household.left"], None)    # each person's own
        self.assertEqual(self.c["robin"].put("/api/settings/user/household.start", json={"value": True}, headers=H).status_code, 200)
        self.assertEqual(self.c["robin"].put("/api/settings/user/household.start", json={"value": "yes"}, headers=H).status_code, 400)
        self.c["robin"].put("/api/settings/user/household.left", json={"value": None}, headers=H)

    def test_on_settings_display(self):   # (household 4) Settings → You → Display (ash: no test here stores a value for him)
        secs = {sec["id"]: sec for sec in login("ash").get("/api/settings/user/sections").json()["sections"]}
        self.assertEqual(secs["household"]["title"], "Household")
        self.assertEqual([(st["key"], st["label"], st["kind"], st["value"], st["from"], st["can_change"]) for st in secs["household"]["settings"]],
                         [("household.left", "Profiles on Household", "profiles", None, "default", True),
                          ("household.start", "Start on Household", "toggle", False, "default", True)])


class Start(unittest.TestCase):
    """(household 4) GET /api/me's household_start: Start on Household on, and two or more profiles that aren't the demo."""

    def test_me_says_whether_to_start_on_household(self):
        c = login("sam")
        start = lambda: c.get("/api/me").json()["household_start"]   # noqa: E731
        put = lambda v: c.put("/api/settings/user/household.start", json={"value": v}, headers=H)   # noqa: E731
        self.addCleanup(put, False)
        a = new_profile("Sam one (fictional)", "sam")
        self.addCleanup(sql, "DELETE FROM memberships WHERE profile_id=?", a)
        self.assertIs(start(), False)                          # off, one profile
        self.assertEqual(put(True).status_code, 200)
        self.assertIs(start(), False)                          # on, but one profile
        b = new_profile("Sam two (fictional)", None, sam="viewer")
        self.addCleanup(sql, "DELETE FROM memberships WHERE profile_id=?", b)
        self.assertIs(start(), True)                           # on, two (a viewer's counts)
        db = dbm.connect()
        self.addCleanup(db.close)
        dbm.meta_set(db, demo.META, str(b))
        self.addCleanup(dbm.meta_set, db, demo.META, "")
        self.assertIs(start(), False)                          # one of the two is the demo
        dbm.meta_set(db, demo.META, "")
        put(False)
        self.assertIs(start(), False)                          # two, but off
        self.assertIs(login("kim").get("/api/me").json()["household_start"], False)   # someone else's is their own


DAY = date(2026, 12, 11)
M = lambda name, **kw: {"name": name, "spans": [{"from": "2026-06-01", "to": None, "open": True}], "start": "2026-06-01",   # noqa: E731
                        "stop": None, "gaps": [], **kw}
L = lambda med, times, **kw: {"med": med, "times": times, "amounts": [{"amount": 1, "unit": "tablet"}] * len(times),   # noqa: E731
                              "days": list(med_reminders.DAYS), "from": "2026-12-01", "until": None, "tz": "America/New_York",
                              "asneeded": False, "dose": None, "paused": False, **kw}
dose = lambda i, med, t, slot=None, **kw: {"id": i, "med": med, "t": t, "status": "taken", "slot": slot, "asneeded": False, **kw}   # noqa: E731


class Doses(unittest.TestCase):
    """household.today_doses: Today's list (medlog.js todayDoses, doseMatchDays; meds.js mrStarted, mrDoses, mrAsNeeded)
    worked out on the server. No database."""

    def test_two_a_day(self):
        got, need = household.today_doses({"a": M("Fictionamide 10 mg tablet")}, [L("a", ["20:00", "08:00"])], [], DAY)
        self.assertEqual(got[0], {"med": "a", "name": "Fictionamide 10 mg tablet", "at": "08:00", "amount": 1, "unit": "tablet", "logged": None})
        self.assertEqual(([d["at"] for d in got], need), (["08:00", "20:00"], []))

    def test_none_paused_stopped_not_started_or_between_times_taken(self):
        meds = {"a": M("A"), "b": M("B", spans=[{"from": "2026-06-01", "to": "2026-12-10", "open": False}], stop="2026-12-10"),
                "c": M("C", spans=[{"from": "2026-12-12", "to": None, "open": True}], start="2026-12-12"),
                "d": M("D", gaps=[("2026-12-09", "2026-12-12")])}
        lines = [L("a", ["08:00"], paused=True), L("b", ["08:00"]), L("c", ["08:00"]), L("d", ["08:00"]), L("d", [], asneeded=True)]
        self.assertEqual(household.today_doses(meds, lines, [], DAY), ([], []))

    def test_a_line_for_no_medication_listed_gives_none(self):   # hidden, or its import undone: not in meds
        self.assertEqual(household.today_doses({}, [L("a", ["08:00"]), L("a", [], asneeded=True)], [], DAY), ([], []))

    def test_logged_ones_matched_as_today_matches_them(self):
        doses = [dose(7, "a", "2026-12-11T08:12"), dose(8, "a", "2026-12-10T23:50"),            # #1581: the evening before, for 00:30
                 dose(9, "b", "2026-12-11T08:00", "08:00"), dose(10, "b", "2026-12-11T08:01", "08:00"),   # two at one time, one each
                 dose(None, "c", "2026-12-11T08:05", app="Apple Health")]
        lines = [L("a", ["00:30", "08:00"]), L("b", ["08:00", "08:00"]), L("c", ["08:00"])]
        got, _ = household.today_doses({k: M(k.upper()) for k in "abc"}, lines, doses, DAY)
        self.assertEqual([(d["med"], d["at"], d["logged"] and d["logged"]["id"]) for d in got],
                         [("a", "00:30", 8), ("a", "08:00", 7), ("b", "08:00", 9), ("b", "08:00", 10), ("c", "08:00", None)])
        self.assertEqual(got[-1]["logged"], {"id": None, "status": "taken", "t": "2026-12-11T08:05", "app": "Apple Health"})
        self.assertEqual(got[1]["logged"], {"id": 7, "status": "taken", "t": "2026-12-11T08:12"})

    def test_a_dose_of_two_days_off_isnt_matched(self):
        got, _ = household.today_doses({"a": M("A")}, [L("a", ["08:00"])], [dose(7, "a", "2026-12-09T08:00", "08:00")], DAY)
        self.assertIsNone(got[0]["logged"])

    def test_a_line_in_another_zone_keeps_its_own_clock(self):
        got, _ = household.today_doses({"a": M("A")}, [L("a", ["21:00"], tz="Europe/Paris")], [], DAY)
        self.assertEqual([d["at"] for d in got], ["21:00"])

    def test_a_time_in_another_zone_says_which(self):
        meds, lines = {"a": M("A")}, [L("a", ["08:00"], tz="Europe/London"), L("a", ["20:00"], tz="America/New_York")]
        doses = [dose(7, "a", "2026-12-11T08:00", "08:00", tz="Europe/London"), dose(8, "a", "2026-12-11T20:00", "20:00", tz="America/New_York")]
        got, _ = household.today_doses(meds, lines, doses, DAY, "America/New_York")
        self.assertEqual([(d["at"], d.get("tz"), d["logged"].get("tz")) for d in got], [("08:00", "Europe/London", "Europe/London"), ("20:00", None, None)])
        got, _ = household.today_doses(meds, lines, doses, DAY, "")   # not set: each is said, the page knows its own
        self.assertEqual([d.get("tz") for d in got], ["Europe/London", "America/New_York"])

    def test_what_was_logged_says_its_amount(self):   # (household 3) the row reads as Today's: "Taken · 8:12 AM · 1 tablet"
        doses = [dose(7, "a", "2026-12-11T08:12", "08:00", amount=1, unit="tablet"),
                 dose(None, "a", "2026-12-11T20:05", app="Apple Health", dose="5 mg"), dose(None, "b", "2026-12-11T08:01", app="Apple Health", dose="")]
        got, _ = household.today_doses({"a": M("A"), "b": M("B")}, [L("a", ["08:00", "20:00"]), L("b", ["08:00"])], doses, DAY)
        self.assertEqual([d["logged"] for d in got], [
            {"id": 7, "status": "taken", "t": "2026-12-11T08:12", "amount": 1, "unit": "tablet"},
            {"id": None, "status": "taken", "t": "2026-12-11T08:01", "app": "Apple Health"},
            {"id": None, "status": "taken", "t": "2026-12-11T20:05", "app": "Apple Health", "dose": "5 mg"}])

    def test_as_needed_lists_what_was_logged_that_day(self):
        doses = [dose(5, "o", "2026-12-10T22:00", asneeded=True), dose(6, "o", "2026-12-11T13:10", asneeded=True, status="skipped"),
                 dose(7, "o", "2026-12-11T06:40", asneeded=True, amount=4, unit="mg"),
                 dose(8, "o", "2026-12-11T08:02", "08:00")]   # the scheduled 08:00's: not an As needed one
        lines = [L("o", ["08:00"]), L("o", [], asneeded=True, dose={"amount": 4, "unit": "mg"})]
        got, need = household.today_doses({"o": M("Ondamplex 4 mg tablet")}, lines, doses, DAY)
        self.assertEqual(got[0]["logged"]["id"], 8)
        self.assertEqual(need[0]["logged"], [{"id": 7, "status": "taken", "t": "2026-12-11T06:40", "amount": 4, "unit": "mg"},
                                             {"id": 6, "status": "skipped", "t": "2026-12-11T13:10"}])
        _, need = household.today_doses({"o": M("O")}, [L("o", [], asneeded=True)], doses[:1], DAY)   # only yesterday's
        self.assertEqual(need[0]["logged"], [])

    def test_as_needed(self):
        _, need = household.today_doses({"o": M("Ondamplex 4 mg tablet")}, [L("o", [], asneeded=True, dose={"amount": 4, "unit": "mg"})], [], DAY)
        self.assertEqual(need, [{"med": "o", "name": "Ondamplex 4 mg tablet", "amount": 4, "unit": "mg", "logged": []}])
        _, need = household.today_doses({"o": M("O"), "b": M("b")}, [L("o", [], asneeded=True), L("b", [], asneeded=True),
                                                                      L("o", [], asneeded=True, until="2026-12-10")], [], DAY)
        self.assertEqual(need, [{"med": "b", "name": "b", "amount": None, "unit": "", "logged": []},
                                {"med": "o", "name": "O", "amount": None, "unit": "", "logged": []}])
        _, need = household.today_doses({"o": M("O")}, [L("o", [], asneeded=True, **{"from": "2026-12-12"})], [], DAY)
        self.assertEqual(need, [])


NOON = "2026-12-11T17:00:00+00:00"   # noon in New York, robin's zone
MEDS = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional meds",
        "events": [{"id": 1, "t": "2026-06-01", "k": "med", "title": "Fictionamide 10 mg tablet", "sub": ""},
                   {"id": 2, "t": "2026-06-01", "k": "med", "title": "Examplol 5 mg tablet", "sub": ""},
                   {"id": 3, "t": "2026-06-01", "k": "med", "title": "Ondamplex 4 mg tablet", "sub": ""}],
        "details": {}, "labs": [], "costs": [],
        "upcoming": [{"t": "2026-12-15T09:30:00", "title": "Oncology follow-up (fictional)", "where": "Maple Grove Clinic (fictional)",
                      "who": "Dr. Example (fictional)"},
                     {"t": "2026-12-12", "title": "Bloodwork (fictional)", "where": "Maple Grove Lab (fictional)"},
                     {"t": "2027-01-20", "title": "Scan (fictional)"},
                     {"t": "2026-12-10", "title": "Yesterday's visit (fictional)"}]}
UPCOMING = {"events": [], "details": {}, "labs": [], "costs": [], "upcoming": MEDS["upcoming"]}
NEWS_LABS = {"events": [{"id": 1, "t": "2026-12-09T08:00:00", "k": "lab", "title": "Lab results"}], "details": {}, "costs": [],   # (whats-new 4) fictional
             "labs": [{"name": n, "unit": u, "panel": "", "n": 1, "txt": [], "pts": [["2026-12-09T08:00:00", v, lo, hi, f, str(v)]]}
                      for n, u, v, lo, hi, f in (("Hemoglobin", "g/dL", 10.9, 12, 15.5, "L"), ("Platelets", "K/uL", 455, 150, 450, ""),
                                                 ("Sodium", "mmol/L", 140, 135, 145, ""))]}
AHEAD_LABS = {"events": [{"id": 1, "t": "2099-03-04T08:00:00", "k": "lab", "title": "Lab results"}], "details": {}, "costs": [],   # (#1671) fictional
              "labs": [{"name": "Ferritin", "unit": "ng/mL", "panel": "", "n": 1, "txt": [], "pts": [["2099-03-04T08:00:00", 41, 15, 150, "", "41"]]}]}
EVERY = list(med_reminders.DAYS)


def new_profile(name, owner, **others):
    """A profile of owner's, the others members by their role (name=role); its id."""
    db = dbm.connect()
    try:
        with dbm.transaction(db):
            pid = profiles.create_profile(db, name, owner_id=UID[owner] if owner else None)
            for who, role in others.items():
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (UID[who], pid, role))
        return pid
    finally:
        db.close()


def store(pid, data, origin="dataset"):
    db = dbm.connect()
    try:
        with dbm.transaction(db):
            return records.store(db, pid, data, origin)
    finally:
        db.close()


def add_line(c, pid, med, times, **kw):
    r = c.post(f"/api/profiles/{pid}/medications/reminders", headers=H,
               json={"med": med, "times": times, "days": EVERY, "start": "2026-12-01", "tz": "America/New_York", **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def log_dose(c, pid, t, med="fictionamide", **kw):
    r = c.post(f"/api/profiles/{pid}/medications/doses", headers=H, json={"med": med, "t": t, "status": "taken", **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def watch_summary(pid, rows):
    """A sealed watch summary with these med_doses rows, as the profile's watch file."""
    path = watch_store.own_path(pid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    crypto.write_file(path, json.dumps({"tz": "America/New_York", "med_doses": rows}).encode())
    db = dbm.connect()
    try:
        with dbm.transaction(db):
            db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (path, pid))
    finally:
        db.close()


class Digest(unittest.TestCase):
    """household.digest: each profile's inputs kept until its records, phone file or the day change."""

    @classmethod
    def setUpClass(cls):
        clock.start(NOON)
        cls.c = {"robin": login("robin")}
        cls.c["robin"].put("/api/settings/user/dates.timeZone", json={"value": "America/New_York"}, headers=H)
        cls.pid = new_profile("Digest (fictional)", "robin")
        store(cls.pid, MEDS)
        add_line(cls.c["robin"], cls.pid, "fictionamide", ["08:00", "20:00"])
        cls.bare_pid = new_profile("Digest bare (fictional)", "robin")
        store(cls.bare_pid, UPCOMING)
        cls.db = dbm.connect()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        clock.start(None)

    def test_kept_until_something_changes(self):
        db = self.db
        # weakened: assemble wrapped (still run) only to count the times the records are put together
        with mock.patch.object(records, "assemble", wraps=records.assemble) as built:
            a = household.digest(db, self.pid)
            b = household.digest(db, self.pid)
            self.assertIs(a, b)
            self.assertLessEqual(built.call_count, 1)
            log_dose(self.c["robin"], self.pid, "2026-12-11T08:05")   # the revision moves
            c = household.digest(db, self.pid)
            self.assertIsNot(c, a)
            self.assertIn("2026-12-11T08:05", [d["t"] for d in c["doses"]])

    def test_what_it_holds(self):
        got = household.digest(self.db, self.pid)
        self.assertEqual(set(got["meds"]), {"fictionamide", "examplol", "ondamplex"})
        self.assertEqual(got["meds"]["fictionamide"]["name"], "Fictionamide 10 mg tablet")
        self.assertEqual([r["times"] for r in got["lines"]], [["08:00", "20:00"]])
        self.assertIsNone(household.digest(self.db, 999_999))

    def test_never_enters_the_records_cache(self):
        records.forget()
        household.digest(self.db, self.pid)
        self.assertNotIn(self.pid, records._cache)

    def test_a_profile_without_a_schedule_isnt_put_together(self):
        # weakened: assemble replaced by a failure, to show a profile with no schedule line never puts its records together
        with mock.patch.object(records, "assemble", side_effect=AssertionError("assembled")):
            got = household.digest(self.db, self.bare_pid)
        self.assertEqual((got["meds"], len(got["upcoming"])), ({}, 4))

    def test_a_new_day_rebuilds(self):
        a = household.digest(self.db, self.pid)
        clock.start("2026-12-12T17:00:00+00:00")
        try:
            self.assertIsNot(household.digest(self.db, self.pid), a)
        finally:
            clock.start(NOON)

    def test_a_new_watch_file_rebuilds(self):
        pid = new_profile("Digest phone (fictional)", "robin")
        store(pid, MEDS)
        add_line(self.c["robin"], pid, "fictionamide", ["08:00"])
        a = household.digest(self.db, pid)
        self.assertEqual(a["phone"], [])
        watch_summary(pid, [["2026-12-11T13:05:00Z", "Fictionamide 10 mg tablet", "taken", 1, "tablet", "Apple Health"],
                            ["2026-11-01T13:05:00Z", "Fictionamide 10 mg tablet", "taken", 1, "tablet", "Apple Health"]])
        b = household.digest(self.db, pid)
        self.assertIsNot(b, a)
        self.assertEqual([r[0] for r in b["phone"]], ["2026-12-11T13:05:00Z"])   # weeks before: not kept

    def test_whatever_the_phone_sent(self):
        """The phone's file is written from what the phone (or whoever holds its secret) sent: rows of any shape are
        left out, never failing the profile's part."""
        pid = new_profile("Digest odd phone (fictional)", "robin")
        store(pid, MEDS)
        add_line(self.c["robin"], pid, "fictionamide", ["08:00"])
        for rows in (5, "x", {"a": 1}, None):
            watch_summary(pid, rows)
            self.assertEqual(household.digest(self.db, pid)["phone"], [], rows)
        watch_summary(pid, [None, [], 7, [{"t": 1}, "Fictionamide", "taken"], ["2026-12-11T99:99", "Fictionamide", "taken"],
                            ["2026-12-11T13:05:00Z", {"x": 1}, "eaten"], ["2026-12-11T13:05:00Z", "Fictionamide 10 mg tablet", "taken", True, 5, 9]])
        got = household.part(self.db, {"id": pid, "name": "Odd", "role": "owner", "demo": False}, date(2026, 12, 11),
                             med_reminders._zone("America/New_York"))
        self.assertEqual(got["doses"][0]["logged"], {"id": None, "status": "taken", "t": "2026-12-11T08:05", "app": "9"})

    def test_forget(self):
        household.digest(self.db, self.pid)
        records.forget(self.pid)
        self.assertNotIn(self.pid, household._digests)

    def test_appointments_unchanged(self):
        rows = calendar.upcoming_rows(self.db, self.pid)
        self.assertEqual(calendar.pick(rows, date(2026, 12, 11)), calendar.appointments(self.db, self.pid, date(2026, 12, 11)))
        self.assertEqual([a["day"].isoformat() for a in calendar.pick(rows, date(2026, 12, 11))], ["2026-12-12", "2026-12-15", "2027-01-20"])


def sql(q, *args):
    db = dbm.connect()
    try:
        with dbm.transaction(db):
            db.execute(q, args)
    finally:
        db.close()


class Answer(unittest.TestCase):
    """household.build: every profile one is on and only those, by role; the doses, appointments and follow-ups."""

    @classmethod
    def setUpClass(cls):
        clock.start(NOON)
        cls.c = {n: login(n) for n in PW}
        cls.c["robin"].put("/api/settings/user/dates.timeZone", json={"value": "America/New_York"}, headers=H)
        cls.c["lee"].put("/api/settings/user/dates.timeZone", json={"value": "UTC"}, headers=H)
        cls.ben = new_profile("Ben (fictional)", "robin", kim="viewer", pat="editor")
        store(cls.ben, MEDS)
        add_line(cls.c["robin"], cls.ben, "fictionamide", ["08:00", "20:00"])
        cls.mum = new_profile("Mum (fictional)", None, robin="viewer")
        cls.ada = new_profile("Ada (fictional)", "lee")
        store(cls.ada, MEDS)
        add_line(cls.c["lee"], cls.ada, "fictionamide", ["08:00"])
        cls.db = dbm.connect()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        clock.start(None)

    def get(self, who):
        uid = UID[who]
        return household.build(self.db, {"id": uid, "username": who, "sid": 10_000 + uid}, main._profiles_for(self.db, uid), "127.0.0.1")

    def put_left(self, who, value):
        r = self.c[who].put("/api/settings/user/household.left", json={"value": value}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.addCleanup(lambda: self.c[who].put("/api/settings/user/household.left", json={"value": None}, headers=H))

    def own(self, name="Cal (fictional)", times=("08:00", "20:00"), data=MEDS):
        """A profile of robin's for one test (pat its editor), with the medications and one schedule line; gone after it."""
        pid = new_profile(name, "robin", pat="editor")
        self.addCleanup(sql, "DELETE FROM memberships WHERE profile_id=?", pid)
        if data:
            store(pid, data)
        if times:
            add_line(self.c["robin"], pid, "fictionamide", list(times))
        return pid

    def part(self, who, pid):
        return next(p for p in self.get(who)["profiles"] if p["id"] == pid)

    def test_each_profile_one_is_on_with_its_role(self):
        got = self.get("robin")
        self.assertEqual([(p["name"], p["role"]) for p in got["profiles"]], [("Ben (fictional)", "owner"), ("Mum (fictional)", "viewer")])
        self.assertNotIn("Ada (fictional)", json.dumps(got))                    # lee's alone: never, not even its name
        self.assertNotIn(self.ada, [p["id"] for p in got["profiles"]] + [p["id"] for p in got["left"]])
        self.assertEqual((got["day"], got["zone"], got["more"], got["left"]), ("2026-12-11", "America/New_York", 0, []))
        self.assertEqual({p["role"] for p in self.get("pat")["profiles"]}, {"editor"})
        self.assertEqual([p["name"] for p in self.get("lee")["profiles"]], ["Ada (fictional)"])
        self.assertIsNone(got["profiles"][1]["look"])                           # a viewer's; everyone's until slice 5
        self.assertEqual(got["profiles"][0]["news"], {"imports": 1, "results_flagged": 0})   # (#1670) MEDS, stored by store() as the command line after robin's marker started (create_profile)  # owner OK 2026-12-19

    def test_whats_new_says_what_someone_else_brought(self):   # (#1670, whats-new 4) whats_new.count, null when nothing is new
        pid = self.own("News (fictional)", times=None, data=None)   # robin's, pat its editor (shared by hand: no marker yet)
        self.assertIsNone(self.part("robin", pid)["news"], "nothing new: null")
        store(pid, NEWS_LABS)                                       # the command line's: someone else's, a Low and a High
        db = dbm.connect()
        self.addCleanup(db.close)
        whats_new.start(db, UID["pat"], pid)                        # pat starts after it
        self.assertEqual(self.part("robin", pid)["news"], {"imports": 1, "results_flagged": 2})
        self.assertIsNone(self.part("pat", pid)["news"])
        glucose = {"events": [{"id": 1, "t": "2026-12-10T08:00:00", "k": "lab", "title": "Lab results"}], "details": {}, "costs": [],
                   "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "", "n": 1, "txt": [], "pts": [["2026-12-10T08:00:00", 91, None, None, "", "91"]]}]}
        with dbm.transaction(db):
            records.store(db, pid, glucose, "manual", by=UID["robin"])   # robin's own typing: news to pat alone
        self.assertEqual(self.part("robin", pid)["news"], {"imports": 1, "results_flagged": 2})
        self.assertEqual(self.part("pat", pid)["news"], {"imports": 1, "results_flagged": 0})
        whats_new.mark(db, UID["robin"], pid, 10 ** 9)               # robin's Done: up to the newest
        self.assertIsNone(self.part("robin", pid)["news"])

    def test_doses_and_news_put_the_records_together_once(self):   # (#1670) the digest's records are the news count's too
        pid = self.own("Once (fictional)")   # a schedule line, and the medications brought as the command line: news to robin
        store(pid, NEWS_LABS)
        records.forget()
        # weakened: assemble wrapped (still run) only to count the times these records are put together
        with mock.patch.object(records, "assemble", wraps=records.assemble) as built:
            times = lambda: sum(1 for c in built.call_args_list if c.args[1] == pid)   # noqa: E731
            p = self.part("robin", pid)
            self.assertEqual((len(p["doses"]), p["news"]["results_flagged"], times()), (2, 2, 1))
            self.part("robin", pid)
            self.assertEqual(times(), 1, "nothing changed: kept")
            whats_new.forget(pid)   # (another person's day or ranges, say) the digest kept, the count not
            self.assertEqual((self.part("robin", pid)["news"]["results_flagged"], times()), (2, 2))
            store(pid, {**NEWS_LABS, "events": [], "labs": NEWS_LABS["labs"][:1]})   # a newer state is never counted from the earlier one's
            self.assertEqual((self.part("robin", pid)["news"]["results_flagged"], times()), (self.news_of(pid), 3))

    def test_what_waits_is_counted_for_owners_and_editors(self):   # (#1671) look.count's total; a viewer's null
        pid = self.own("Waits (fictional)", times=None, data=None)      # robin's, pat its editor
        sql("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", UID["kim"], pid)
        self.assertEqual(self.part("robin", pid)["look"], 0)
        store(pid, AHEAD_LABS)                                          # a day of results dated where none can be
        for who in ("robin", "pat"):
            listed = self.c[who].get(f"/api/profiles/{pid}/look").json()
            self.assertEqual((self.part(who, pid)["look"], listed["counts"]["total"]), (1, 1), who)
        self.assertIsNone(self.part("kim", pid)["look"], "a viewer's: null, as the list is refused them")
        r = self.c["robin"].post(f"/api/profiles/{pid}/look/marks", json={"ref": listed["dates"][0]["ref"], "kind": "date_ok"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.part("pat", pid)["look"], 0, "answered: an answer doesn't move the records' revision")

    def test_news_and_what_waits_put_the_records_together_once(self):   # (#1671) no schedule line: the digest puts nothing together
        pid = self.own("Once more (fictional)", times=None, data=None)
        store(pid, {**NEWS_LABS, "labs": NEWS_LABS["labs"] + AHEAD_LABS["labs"]})
        records.forget()
        # weakened: assemble wrapped (still run) only to count the times these records are put together
        with mock.patch.object(records, "assemble", wraps=records.assemble) as built:
            times = lambda: sum(1 for c in built.call_args_list if c.args[1] == pid)   # noqa: E731
            p = self.part("robin", pid)
            self.assertEqual((p["news"]["results_flagged"], p["look"], times()), (2, 1, 1))
            self.part("robin", pid)
            self.assertEqual(times(), 1, "nothing changed: kept")
        self.assertNotIn(pid, records._cache)                           # never the 4 profiles' cache

    def stale_previews(self, pid):
        """Two imports left at their preview, each read before the records changed since: one with nothing left
        in it by now (look.nothing), then a newer one with a result of its own. Their job ids."""
        db, ids = dbm.connect(), []
        try:
            for data in ({"events": [], "details": {}, "costs": [], "labs": []}, AHEAD_LABS):
                with dbm.transaction(db):
                    up = db.execute("INSERT INTO uploads(profile_id, created, state) VALUES(?, 0, 'ready')", (pid,)).lastrowid
                    jid = db.execute("INSERT INTO jobs(profile_id, upload_id, state, importer, summary, created) VALUES(?, ?, 'preview', 'sanguity', ?, 0)",
                                     (pid, up, crypto.enc(json.dumps({"new": True, "stamp": "before"})))).lastrowid
                path = jobs.preview_path(pid, jid)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                labs, unit = jobs._plans(db, pid, "sanguity", data)
                crypto.write_file(path, jobs._sealed("sanguity", data, None, [], labs, unit, {}).encode())
                ids.append(jid)
        finally:
            db.close()
        return ids

    def unread(self, ids):
        """Those of the previews still as they were read before the records changed."""
        return [i for i in ids if json.loads(crypto.dec(self.db.execute("SELECT summary FROM jobs WHERE id=?", (i,)).fetchone()[0]))["stamp"] == "before"]

    def test_waiting_imports_are_read_again_for_a_while_only(self):   # (#1671) household.LOOK_SECONDS
        pid = self.own("Left waiting (fictional)", times=None, data=None)
        store(pid, NEWS_LABS)
        ids = self.stale_previews(pid)
        # weakened: the time set to 0, so that nothing may be read again is exact
        with mock.patch.object(household, "LOOK_SECONDS", 0):
            self.assertEqual(self.part("robin", pid)["look"], 2, "neither read again: both count")
        self.assertEqual(self.unread(ids), ids)
        self.assertEqual(self.part("robin", pid)["look"], 1, "a usual load reads both: one has nothing in it by now")
        self.assertEqual(self.unread(ids), [])
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/look/count").json()["total"], 1)

    def test_the_next_load_reads_the_waiting_imports_left(self):   # (#1671) what's been read stays read
        pid = self.own("Left waiting too (fictional)", times=None, data=None)
        store(pid, NEWS_LABS)
        ids, at, real = self.stale_previews(pid), [0.0], jobs.freshen

        def slow(db, p, jid):
            if p == pid and jid in self.unread(ids):
                at[0] += household.LOOK_SECONDS
            return real(db, p, jid)
        # weakened: the clock is a stand-in each read again moves on by the whole of the time (it still runs)
        with mock.patch.object(jobs, "freshen", slow), mock.patch.object(household, "time", mock.Mock(monotonic=lambda: at[0])), \
                mock.patch.object(jobs, "time", mock.Mock(monotonic=lambda: at[0])):
            self.assertEqual((self.part("robin", pid)["look"], self.unread(ids)), (2, ids[:1]), "the newest first")
            self.assertEqual((self.part("robin", pid)["look"], self.unread(ids)), (1, []))

    def test_a_waiting_count_that_fails_leaves_the_rest(self):   # (#1671)
        pid = self.own("Uncounted too (fictional)")
        # weakened: the count made to fail, to show the profile's doses still answer and the log keeps no health word
        with mock.patch.object(look, "total", side_effect=ValueError("Hemoglobin unreadable")), \
                self.assertLogs("sanguity.household", "ERROR") as said:
            p = self.part("robin", pid)
        self.assertNotIn("error", p)
        self.assertEqual(([d["at"] for d in p["doses"]], p["look"], p["news"]), (["08:00", "20:00"], None, {"imports": 1, "results_flagged": 0}))
        self.assertNotIn("Hemoglobin", " ".join(r.getMessage() for r in said.records))
        self.assertEqual(self.part("robin", pid)["look"], 0, "counted the next time")

    def news_of(self, pid):
        """the flagged count worked out with nothing kept or handed on"""
        whats_new.forget(pid)
        db = dbm.connect()
        try:
            return whats_new.count(db, UID["robin"], pid, date(2026, 12, 11))["results_flagged"]
        finally:
            db.close()

    def test_a_news_count_that_fails_leaves_the_rest(self):   # (#1670)
        pid = self.own("Uncounted (fictional)")
        # weakened: the count made to fail, to show the profile's doses still answer and the log keeps no health word
        with mock.patch.object(whats_new, "count", side_effect=ValueError("Hemoglobin unreadable")), \
                self.assertLogs("sanguity.household", "ERROR") as said:
            p = self.part("robin", pid)
        self.assertNotIn("error", p)
        self.assertEqual(([d["at"] for d in p["doses"]], p["news"]), (["08:00", "20:00"], None))
        self.assertNotIn("Hemoglobin", " ".join(r.getMessage() for r in said.records))
        self.assertEqual(self.part("robin", pid)["news"], {"imports": 1, "results_flagged": 0}, "counted the next time")

    def test_left_off_and_stale_ids(self):
        self.put_left("robin", [self.mum, 999_999, self.ada])                   # 999_999: no profile; ada: lee's, not robin's
        got = self.get("robin")
        self.assertEqual(([p["id"] for p in got["profiles"]], got["left"]), ([self.ben], [{"id": self.mum, "name": "Mum (fictional)"}]))
        self.assertNotIn("999999", json.dumps(got))
        self.assertNotIn("Ada (fictional)", json.dumps(got))

    def test_access_ends_between_two_requests(self):
        self.assertIn(self.ben, [p["id"] for p in self.get("kim")["profiles"]])
        self.assertIn(self.ben, household._digests)                             # warm
        sql("DELETE FROM memberships WHERE user_id=? AND profile_id=?", UID["kim"], self.ben)
        self.addCleanup(sql, "INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", UID["kim"], self.ben)
        self.assertEqual(self.get("kim")["profiles"], [])
        self.assertIn(self.ben, household._digests)                             # still warm, and not read for kim
        self.assertEqual(self.part("pat", self.ben)["role"], "editor")
        sql("UPDATE memberships SET role='viewer' WHERE user_id=? AND profile_id=?", UID["pat"], self.ben)
        self.addCleanup(sql, "UPDATE memberships SET role='editor' WHERE user_id=? AND profile_id=?", UID["pat"], self.ben)
        self.assertEqual(self.part("pat", self.ben)["role"], "viewer")

    def test_the_day_is_the_callers(self):
        clock.start("2026-12-12T04:30:00+00:00")
        try:
            self.assertEqual(self.get("robin")["day"], "2026-12-11")            # 23:30 in New York
            self.assertEqual(self.get("lee")["day"], "2026-12-12")              # lee's zone UTC
            self.assertEqual(self.get("lee")["zone"], "UTC")
        finally:
            clock.start(NOON)

    def test_doses_appointments_and_follow_ups(self):
        pid = self.own()
        log_dose(self.c["robin"], pid, "2026-12-11T08:12")
        for due, text in (("2026-12-08", "Repeat bloodwork (fictional)"), ("2026-12-11", "Call the clinic (fictional)"),
                          ("2026-12-25", "Book the scan (fictional)"), ("2026-12-26", "Later (fictional)"), (None, "Undated (fictional)")):
            r = self.c["robin"].post(f"/api/profiles/{pid}/followups", headers=H,
                                     json={"text": text, "due": due, "about": {"id": 1, "title": "Fictionamide 10 mg tablet"} if due == "2026-12-08" else None})
            self.assertEqual(r.status_code, 201, r.text)
        r = self.c["robin"].post(f"/api/profiles/{pid}/followups", headers=H, json={"text": "Done already (fictional)", "due": "2026-12-09", "done": True})
        self.assertEqual(r.status_code, 201, r.text)
        got = self.part("robin", pid)
        self.assertEqual([(d["at"], d["logged"] and d["logged"]["t"]) for d in got["doses"]], [("08:00", "2026-12-11T08:12"), ("20:00", None)])
        self.assertEqual(got["doses"][0]["name"], "Fictionamide 10 mg tablet")
        self.assertEqual((got["doses_more"], got["asneeded"]), (0, []))
        self.assertEqual(got["appointments"], [
            {"day": "2026-12-12", "at": None, "title": "Bloodwork (fictional)", "where": "Maple Grove Lab (fictional)", "who": "", "source": got["appointments"][0]["source"]},
            {"day": "2026-12-15", "at": "09:30", "title": "Oncology follow-up (fictional)", "where": "Maple Grove Clinic (fictional)",
             "who": "Dr. Example (fictional)", "source": got["appointments"][1]["source"]},
            {"day": "2027-01-20", "at": None, "title": "Scan (fictional)", "where": "", "who": "", "source": got["appointments"][2]["source"]}])
        self.assertTrue(got["appointments"][0]["source"])
        fus = got["followups"]
        self.assertEqual([(f["text"], f["due"], f["passed"]) for f in fus],
                         [("Repeat bloodwork (fictional)", "2026-12-08", True), ("Call the clinic (fictional)", "2026-12-11", False),
                          ("Book the scan (fictional)", "2026-12-25", False)])
        self.assertEqual(fus[0]["about"], {"id": 1, "title": "Fictionamide 10 mg tablet"})
        self.assertIsNone(fus[1]["about"])
        self.assertEqual(set(fus[0]), {"id", "text", "due", "about", "passed"})   # no rev: marked done by PATCH, which takes none

    def test_a_phone_dose_is_logged(self):
        pid = self.own()
        watch_summary(pid, [["2026-12-11T13:05:00Z", "Fictionamide 10 mg tablet", "taken", 1, "tablet", "Apple Health"]])
        got = self.part("robin", pid)
        self.assertEqual(got["doses"][0]["logged"], {"id": None, "status": "taken", "t": "2026-12-11T08:05", "app": "Apple Health", "dose": "1 tablet"})
        self.assertIsNone(got["doses"][1]["logged"])

    def test_a_phone_dose_of_a_medication_typed_in_is_logged(self):
        """One typed in has a key of its own: the phone's dose is found by its name, on Household and in its supply"""
        pid = self.own(times=None, data=None)
        base = f"/api/profiles/{pid}/medications"
        r = self.c["robin"].post(base + "/own", headers=H, json={"name": "Calmora", "strength": "5 mg", "start": "2026-12-01"})
        self.assertEqual(r.status_code, 201, r.text)
        key = r.json()["key"]
        add_line(self.c["robin"], pid, key, ["08:00"], amounts=[{"amount": 1, "unit": "tablet"}])
        r = self.c["robin"].post(base + "/supply/counts", headers=H, json={"med": key, "day": "2026-12-11", "amount": 20, "unit": "tablets"})
        self.assertEqual(r.status_code, 201, r.text)
        watch_summary(pid, [["2026-12-11T13:05:00Z", "Calmora 5 mg tablet", "taken", 3, "tablet", "Apple Health"]])
        got = self.part("robin", pid)
        self.assertEqual([(d["med"], (d["logged"] or {}).get("t")) for d in got["doses"]], [(key, "2026-12-11T08:05")])
        (e,) = self.c["robin"].get(base + "/supply").json()["estimates"]
        self.assertEqual(e["end"], "2026-12-29", "20 less today's 3 by the phone, then one a day")

    def test_a_typed_dose_keeps_its_amount(self):
        pid = self.own()
        log_dose(self.c["robin"], pid, "2026-12-11T08:12", slot="08:00", amount=1, unit="tablet")
        lg = self.part("robin", pid)["doses"][0]["logged"]
        self.assertIsInstance(lg.pop("id"), int)
        self.assertEqual(lg, {"status": "taken", "t": "2026-12-11T08:12", "amount": 1, "unit": "tablet"})

    def test_what_is_running_low_as_supply_counts_it(self):
        """Each medication running low by its supply's count, its end and days the same as Medications' Supply says, for a
        viewer too; one turned off or with enough isn't listed; counted again when a dose, the days before or the day moves it"""
        pid = self.own()
        base = f"/api/profiles/{pid}/medications"
        sql("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", UID["kim"], pid)
        self.assertEqual(self.part("robin", pid)["supply"], [])
        def counted(amount):
            r = self.c["robin"].post(base + "/supply/counts", headers=H, json={"med": "fictionamide", "day": "2026-12-11", "amount": amount, "unit": "tablets"})
            self.assertEqual(r.status_code, 201, r.text)
        line = self.c["robin"].get(base + "/reminders").json()["reminders"][0]
        r = self.c["robin"].put(f"{base}/reminders/{line['id']}", headers=H, json={"med": "fictionamide", "times": line["times"], "days": line["days"],
                                "amounts": [{"amount": 1, "unit": "tablets"}] * 2, "start": line["from"], "tz": line["tz"], "was": line["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        counted(60)
        self.assertEqual(self.part("robin", pid)["supply"], [])
        counted(8)
        (e,) = [e for e in self.c["robin"].get(base + "/supply").json()["estimates"] if e["low"]]
        want = [{"med": "fictionamide", "name": "Fictionamide 10 mg tablet", "days_left": e["days_left"], "end": e["end"]}]
        self.assertEqual((want[0]["days_left"], want[0]["end"]), (4, "2026-12-15"))
        for who in ("robin", "kim"):
            self.assertEqual(self.part(who, pid)["supply"], want, who)
        log_dose(self.c["robin"], pid, "2026-12-11T03:00", amount=6, unit="tablets")
        self.assertEqual(self.part("robin", pid)["supply"][0]["end"], "2026-12-13")
        row = next(x for x in self.c["robin"].get(f"/api/profiles/{pid}/data").json()["supply"])
        r = self.c["robin"].put(base + "/supply", headers=H, json={"med": "fictionamide", "off": True, "was": row["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.part("robin", pid)["supply"], [])
        # weakened: the count made to fail, to show the rest still answers and the log keeps no health word
        household.forget(pid)
        with self.assertLogs("sanguity.household", "ERROR") as said, \
                mock.patch.object(supply, "estimate", side_effect=ValueError("Fictionamide")):   # weakened: a count that fails, which no record here can bring about
            got = self.part("robin", pid)
        self.assertEqual((len(got["doses"]), got["supply"]), (2, []))
        self.assertNotIn("Fictionamide", " ".join(r.getMessage() for r in said.records))

    def test_a_dose_logged_elsewhere_shows_next_time(self):
        pid = self.own()
        self.assertIsNone(self.part("robin", pid)["doses"][1]["logged"])
        log_dose(self.c["pat"], pid, "2026-12-11T11:50", status="skipped", slot="20:00")
        self.assertEqual(self.part("robin", pid)["doses"][1]["logged"]["status"], "skipped")

    def test_a_dose_on_no_row_is_listed_with_its_medication(self):
        """also: the day's doses of the medications listed that no row of the answer has, typed and the phone's, with who
        logged them, so a log says it knew only of doses the page drew"""
        pid = self.own()
        watch_summary(pid, [["2026-12-11T19:00:00Z", "Fictionamide 10 mg tablet", "taken", 1, "tablet", "Apple Health"]])
        log_dose(self.c["pat"], pid, "2026-12-10T03:00")                        # yesterday's
        a = log_dose(self.c["pat"], pid, "2026-12-11T08:12", slot="08:00")
        b = log_dose(self.c["pat"], pid, "2026-12-11T03:00", amount=2, unit="tablets")
        log_dose(self.c["pat"], pid, "2026-12-11T09:00", med="examplol")        # its medication isn't listed here
        got = self.part("robin", pid)
        self.assertEqual(got["doses"][0]["logged"]["id"], a)
        self.assertEqual(got["also"], {"fictionamide": [{"id": b, "status": "taken", "t": "2026-12-11T03:00", "amount": 2, "unit": "tablets", "by": "pat"},
                                                        {"id": None, "status": "taken", "t": "2026-12-11T14:00", "app": "Apple Health", "dose": "1 tablet"}]})
        self.assertNotIn("seen", got)

    def test_a_dose_on_a_row_past_the_most_listed_is_listed_with_its_medication(self):
        pid = self.own(times=None)
        add_line(self.c["robin"], pid, "fictionamide", [f"{h:02d}:00" for h in range(24)])
        a = log_dose(self.c["pat"], pid, "2026-12-11T23:00", slot="23:00")
        got = self.part("robin", pid)
        self.assertEqual((got["doses_more"], [d["id"] for d in got["also"]["fictionamide"]]), (4, [a]))

    def test_as_needed_lists_its_own(self):
        pid = self.own(times=None)
        add_line(self.c["robin"], pid, "ondamplex", [], asneeded=True)
        a = log_dose(self.c["pat"], pid, "2026-12-11T06:40", med="ondamplex", asneeded=True)
        got = self.part("robin", pid)
        self.assertEqual(([d["id"] for d in got["asneeded"][0]["logged"]], got["also"]), ([a], {}))

    def test_a_phones_dose_is_matched_with_its_own_medications(self):   # #1669
        """Two medications' alike doses from the phone, which have no id: the one on no row is named, not the other's"""
        d = {"status": "taken", "t": "2026-12-11T08:00", "app": "Apple Health", "dose": "1 tablet"}
        rows = [{"med": "b", "logged": household._logged(d)}, {"med": "a", "logged": None}]
        self.assertEqual(list(household._also(rows, [], [{**d, "med": "a"}, {**d, "med": "b"}], "2026-12-11")), ["a"])

    def test_two_carers_with_the_same_page_log_a_dose_once(self):
        """Robin and Pat both have Household open; Robin logs the 8:00 dose, then Pat, whose page doesn't show it"""
        pid = self.own()
        self.assertEqual([self.part(w, pid)["doses"][0]["logged"] for w in ("robin", "pat")], [None, None])
        post = lambda who, seen: self.c[who].post(f"/api/profiles/{pid}/medications/doses", headers=H, json={   # noqa: E731
            "med": "fictionamide", "t": "2026-12-11T08:00", "day": "2026-12-11", "status": "taken", "slot": "08:00", "seen": seen})
        a = post("robin", [])
        self.assertEqual(a.status_code, 201)
        r = post("pat", [])
        self.assertEqual((r.status_code, r.json()["unseen"]), (409, [a.json()["id"]]))
        self.assertEqual(r.json()["said"], "Not logged. robin logged a dose of this (8:00 AM, taken), which this page didn't show.")
        self.assertEqual(len(self.c["pat"].get(f"/api/profiles/{pid}/medications/doses").json()["doses"]), 1)

    def test_a_dose_the_phone_sent_since_the_page_was_drawn_is_said(self):
        """Robin's page shows the 8:00 dose open; the phone sends it; Robin's Mark taken is refused, naming it. A page that
        showed it, or was told of it, logs another"""
        pid = self.own()
        path = f"/api/profiles/{pid}/medications/doses"
        def post(**kw):
            return self.c["robin"].post(path, headers=H, json={"med": "fictionamide", "t": "2026-12-11T08:00", "status": "taken", "slot": "08:00", "seen": [], **kw})
        watch_summary(pid, [["2026-12-11T13:05:30Z", "Fictionamide 10 mg tablet", "taken", 1, "tablet", "Apple Health"],
                            ["2026-12-11T13:05:00Z", "Examplol 5 mg", "taken", 1, "tablet", "Apple Health"], ["2026-12-12T13:05:00Z", "Fictionamide 10 mg tablet", "taken"]])
        at = int(datetime(2026, 12, 11, 13, 5, tzinfo=timezone.utc).timestamp() // 60)
        r = post()
        self.assertEqual((r.status_code, r.json().get("unseen")), (409, [-at]))
        self.assertEqual(r.json()["said"], "Not logged. A dose of this came from Apple Health (8:05 AM, taken), which this page didn't show.")
        self.assertEqual(self.c["robin"].get(path).json()["doses"], [])
        a = post(seen=[-at])                                    # told of it, logged again
        self.assertEqual(a.status_code, 201, a.text)
        r = post(seen_phone=[at])                               # showed the phone's, not the one just typed
        self.assertEqual((r.status_code, r.json()["unseen"]), (409, [a.json()["id"]]))
        self.assertEqual(post(seen=[a.json()["id"]], seen_phone=[at]).status_code, 201)
        self.assertEqual(post(seen=None).status_code, 201, "not asked")
        self.assertEqual(post(seen_phone=["x"]).status_code, 422)
        self.assertEqual(self.c["kim"].post(path, headers=H, json={"med": "fictionamide", "t": "2026-12-11T08:00", "status": "taken", "seen": []}).status_code, 404)
        # a phone file with rows of any shape, or hundreds of one day's doses, doesn't keep a dose from being logged
        known = [d["id"] for d in self.c["robin"].get(path).json()["doses"]]
        watch_summary(pid, [7, [], [None, 3], ["2026-12-11Tx", "Fictionamide 10 mg tablet", "taken"],
                            *([f"2026-12-11T{6 + i // 60:02d}:{i % 60:02d}:00Z", "Fictionamide 10 mg tablet", "taken"] for i in range(300))])
        self.assertEqual(post(seen=known).status_code, 201)

    def test_hidden_or_gone_medication_gives_none(self):
        pid = self.own()
        r = self.c["robin"].put(f"/api/profiles/{pid}/medications/hidden", headers=H, json={"key": "fictionamide", "hidden": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.part("robin", pid)["doses"], [])
        other = self.own("Dee (fictional)", times=None, data=None)
        iid = store(other, {"events": [{"id": 9, "t": "2026-06-01", "k": "med", "title": "Examplol 5 mg tablet", "sub": ""}],
                            "details": {}, "labs": [], "costs": []})
        add_line(self.c["robin"], other, "examplol", ["09:00"])
        self.assertEqual([d["med"] for d in self.part("robin", other)["doses"]], ["examplol"])
        r = self.c["robin"].post(f"/api/profiles/{other}/imports/{iid}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([d["med"] for d in self.part("robin", other)["doses"]], [])

    def test_at_most_twenty_doses_and_thirty_profiles(self):
        pid = self.own(times=None)
        add_line(self.c["robin"], pid, "fictionamide", [f"{h:02d}:00" for h in range(13)])
        add_line(self.c["robin"], pid, "fictionamide", [f"{h:02d}:30" for h in range(13)])
        got = self.part("robin", pid)
        self.assertEqual((len(got["doses"]), got["doses_more"]), (20, 6))
        # weakened: the limit lowered so three profiles pass it
        with mock.patch.object(household, "HOUSEHOLD_MOST", 1):
            got = self.get("robin")
        self.assertEqual(([p["name"] for p in got["profiles"]], got["more"]), (["Ben (fictional)"], 2))

    def test_one_unreadable_profile_doesnt_fail_the_rest(self):
        real = household.digest

        def digest(db, pid, *held):
            if pid == self.mum:
                raise ValueError("Fictionamide unreadable")
            return real(db, pid, *held)
        # weakened: one profile's reading made to fail, to show the others still answer and the log keeps no health word
        with mock.patch.object(household, "digest", side_effect=digest), self.assertLogs("sanguity.household", "ERROR") as said:
            got = self.get("robin")
        self.assertEqual(got["profiles"][1], {"id": self.mum, "name": "Mum (fictional)", "role": "viewer", "demo": False, "error": True})
        self.assertIn("doses", got["profiles"][0])
        self.assertNotIn("Fictionamide", " ".join(r.getMessage() for r in said.records))

    def test_the_demo_profile_is_left_off_until_added(self):
        dbm.meta_set(self.db, demo.META, str(self.mum))
        self.addCleanup(dbm.meta_set, self.db, demo.META, "")
        got = self.get("robin")
        self.assertEqual(([p["id"] for p in got["profiles"]], got["left"]), ([self.ben], [{"id": self.mum, "name": "Mum (fictional)"}]))
        self.put_left("robin", [])
        got = self.get("robin")
        self.assertEqual([(p["id"], p["demo"]) for p in got["profiles"]], [(self.ben, False), (self.mum, True)])
        self.assertEqual(got["left"], [])
        self.c["robin"].put("/api/settings/user/household.left", json={"value": None}, headers=H)
        # weakened: demo mode switched on in this process only, as test_demo_mode does
        with mock.patch.object(config, "DEMO", True):
            self.assertEqual([p["id"] for p in self.get("robin")["profiles"]], [self.ben, self.mum])

    def test_no_date_from_the_real_clock(self):
        src = open(os.path.join(ROOT, "server", "household.py"), encoding="utf-8").read()
        self.assertFalse(re.search(r"date\.today\(|datetime\.now\(|time\.time\(", src))


class Route(unittest.TestCase):
    """GET /api/household: anyone signed in past the gates, their own profiles only, each look in the activity."""

    @classmethod
    def setUpClass(cls):
        clock.start(NOON)
        cls.c = {n: login(n) for n in PW}
        cls.ben = new_profile("Ben route (fictional)", "robin", kim="viewer")
        store(cls.ben, MEDS)
        add_line(cls.c["robin"], cls.ben, "fictionamide", ["08:00"])
        r = cls.c["robin"].post(f"/api/profiles/{cls.ben}/followups", headers=H, json={"text": "Repeat bloodwork (fictional)", "due": "2026-12-12"})
        assert r.status_code == 201, r.text
        cls.fid = r.json()["id"]
        cls.ada = new_profile("Ada route (fictional)", "lee")

    @classmethod
    def tearDownClass(cls):
        clock.start(None)

    def test_roles_and_gates(self):
        lee = self.c["lee"].get("/api/household").json()
        self.assertIn("Ada route (fictional)", [p["name"] for p in lee["profiles"]])
        self.assertNotIn("Ben route (fictional)", json.dumps(lee))
        self.assertEqual(client().get("/api/household").status_code, 401)
        self.assertEqual(client().get("/api/household?pid=%d" % self.ben).status_code, 401)
        ash = self.c["ash"].get("/api/household")                               # an admin on none of them: none of them
        self.assertEqual((ash.status_code, ash.json()["profiles"], ash.json()["left"]), (200, [], []))
        self.assertNotIn("(fictional)", ash.text)
        r = self.c["robin"].get("/api/household")
        self.assertEqual((r.status_code, r.headers["cache-control"]), (200, "no-store"))
        self.assertIn(self.ben, [p["id"] for p in r.json()["profiles"]])
        self.assertNotIn("Ada route (fictional)", r.text)
        sql("UPDATE users SET must_change_pw=1 WHERE id=?", UID["pat"])         # held at a password change
        self.addCleanup(sql, "UPDATE users SET must_change_pw=0 WHERE id=?", UID["pat"])
        r = self.c["pat"].get("/api/household")
        self.assertEqual(r.status_code, 403)
        self.assertIn("password_change_required", r.text)

    def test_a_profile_id_given_changes_nothing(self):
        a = self.c["kim"].get("/api/household").json()["profiles"]
        b = self.c["kim"].get(f"/api/household?pid={self.ada}&profile={self.ada}").json()["profiles"]
        self.assertEqual([p["id"] for p in a], [p["id"] for p in b])
        self.assertNotIn(self.ada, [p["id"] for p in b])

    def test_allowed_in_the_demo_never_on_the_sharing_port(self):
        self.assertIs(route_policy.DEMO[("GET", "/api/household")], route_policy.ALLOW)
        self.assertNotIn(("GET", "/api/household"), route_policy.SHARING)

    def test_a_viewer_cant_write_through_it(self):
        pid = self.ben
        self.assertEqual(self.c["kim"].post(f"/api/profiles/{pid}/medications/doses", json={"med": "fictionamide", "t": "2026-12-11T08:01",
                         "status": "taken", "slot": "08:00", "day": "2026-12-11"}, headers=H).status_code, 403)
        self.assertEqual(self.c["kim"].patch(f"/api/profiles/{pid}/followups/{self.fid}", json={"done": True}, headers=H).status_code, 403)
        self.assertEqual([p["role"] for p in self.c["kim"].get("/api/household").json()["profiles"] if p["id"] == pid], ["viewer"])

    def test_each_look_is_logged_once_a_session(self):
        db = dbm.connect()
        try:
            n = lambda: db.execute("SELECT COUNT(*) FROM activity WHERE action='view' AND item='household' AND profile_id=?",   # noqa: E731
                                   (self.ben,)).fetchone()[0]
            before, kim = n(), login("kim")                                    # a session of its own
            kim.get("/api/household")
            kim.get("/api/household")
            self.assertEqual(n(), before + 1)
            login("kim").get("/api/household")                                  # another session: once more
            self.assertEqual(n(), before + 2)
        finally:
            db.close()
        entries = self.c["robin"].get(f"/api/profiles/{self.ben}/activity?action=view").json()   # owner's log: a list
        self.assertTrue(any(e["detail"] == {"on": "household"} and e["actor"] == "kim" for e in entries), entries)


if __name__ == "__main__":
    unittest.main()
