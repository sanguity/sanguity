#!/usr/bin/env python3
"""Household's server part (#1669, server/household.py, GET /api/household): one signed-in request answers, for each
profile the account is a member of and only those, today's scheduled medication doses with the dose logged for each
(the phone's too), the As needed lines, the next appointments, the follow-ups dated within a fortnight, the account's
role on each and the profiles left off. A profile of another account's never shows, not even its name, an admin's
answer included. Two per-account settings (household.left, household.start). Each profile shown is logged in its
activity as opened on Household, once a session. Fictional data only.

  python3 tests/test_household.py
"""
import atexit, os, shutil, sys, tempfile, unittest
from datetime import date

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

from server import accounts, db as dbm, household, main, med_reminders   # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
