#!/usr/bin/env python3
"""Household's server part (#1669, server/household.py, GET /api/household): one signed-in request answers, for each
profile the account is a member of and only those, today's scheduled medication doses with the dose logged for each
(the phone's too), the As needed lines, the next appointments, the follow-ups dated within a fortnight, the account's
role on each and the profiles left off. A profile of another account's never shows, not even its name, an admin's
answer included. Two per-account settings (household.left, household.start). Each profile shown is logged in its
activity as opened on Household, once a session. Fictional data only.

  python3 tests/test_household.py
"""
import atexit, json, os, shutil, sys, tempfile, unittest
from datetime import date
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

from server import accounts, calendar, clock, crypto, db as dbm, household, main, med_reminders, profiles, records, watch_store   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
# robin owns, kim views, pat edits, lee is a stranger to robin's profiles (and has one of his own)
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "pat": "granite willow saffron owl",
      "lee": "copper meadow violin tide"}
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
        UID.update({n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()})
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

    def test_not_on_the_settings_screen_yet(self):
        keys = {st["key"] for sec in self.c["robin"].get("/api/settings/user/sections").json()["sections"] for st in sec["settings"]}
        self.assertFalse({"household.left", "household.start"} & keys)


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

    def test_as_needed(self):
        _, need = household.today_doses({"o": M("Ondamplex 4 mg tablet")}, [L("o", [], asneeded=True, dose={"amount": 4, "unit": "mg"})], [], DAY)
        self.assertEqual(need, [{"med": "o", "name": "Ondamplex 4 mg tablet", "amount": 4, "unit": "mg"}])
        _, need = household.today_doses({"o": M("O"), "b": M("b")}, [L("o", [], asneeded=True), L("b", [], asneeded=True),
                                                                      L("o", [], asneeded=True, until="2026-12-10")], [], DAY)
        self.assertEqual(need, [{"med": "b", "name": "b", "amount": None, "unit": ""}, {"med": "o", "name": "O", "amount": None, "unit": ""}])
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
EVERY = list(med_reminders.DAYS)


def new_profile(name, owner, **others):
    """A profile of owner's, the others members by their role (name=role); its id."""
    db = dbm.connect()
    try:
        with dbm.transaction(db):
            pid = profiles.create_profile(db, name, owner_id=UID[owner])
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

    def test_forget(self):
        household.digest(self.db, self.pid)
        records.forget(self.pid)
        self.assertNotIn(self.pid, household._digests)

    def test_appointments_unchanged(self):
        rows = calendar.upcoming_rows(self.db, self.pid)
        self.assertEqual(calendar.pick(rows, date(2026, 12, 11)), calendar.appointments(self.db, self.pid, date(2026, 12, 11)))
        self.assertEqual([a["day"].isoformat() for a in calendar.pick(rows, date(2026, 12, 11))], ["2026-12-12", "2026-12-15", "2027-01-20"])


if __name__ == "__main__":
    unittest.main()
