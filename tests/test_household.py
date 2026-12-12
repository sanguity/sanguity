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

from server import accounts, db as dbm, main   # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
