#!/usr/bin/env python3
"""Appeals of claims (#1673): step APL, the rules and dates, kept with the records, the routes, documents, export, the
insurance card's Appeal rules, counts. Fictional data only.

  python3 tests/test_appeals.py
"""
import contextlib, io, json, os, re, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-appeals-test-")
BUILD = os.path.join(TMP, "build")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

import logging   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, atrest, db as dbm, main, profiles as prof   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle",
      "zed": "a stranger to every profile"}

DB = PID = PID2 = None
UID, WHO = {}, {}


def setUpModule():
    global DB, PID, PID2
    with contextlib.redirect_stdout(io.StringIO()):   # the first start's setup notice
        setUpModule.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
    DB = dbm.connect()
    for n, pw in PW.items():
        UID[n] = accounts.create(DB, n, password=pw)[0]
        WHO[n] = {"id": UID[n], "username": n}
    PID = prof.create_profile(DB, "Ana Example (fictional)", owner_id=UID["robin"])
    DB.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor'), (?, ?, 'viewer')",
               (UID["kim"], PID, UID["lee"], PID))
    PID2 = prof.create_profile(DB, "Ben Example (fictional)", owner_id=UID["zed"])


def tearDownModule():
    DB.close()
    setUpModule.ctx.__exit__(None, None, None)
    shutil.rmtree(TMP, True)


# ---------------------------------------------------------------- schema step APL

STEP = next(i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE claim_appeals" in s)   # (found by its SQL: the lead numbers it)


def built(upto):
    """An in-memory database built step by step through SCHEMA[:upto], as tests/test_visitprep.py does."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    for v, sql in enumerate(dbm.SCHEMA[:upto], start=1):
        db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
    return db


class Step(unittest.TestCase):
    def test_step_apl_makes_the_table(self):
        db = built(len(dbm.SCHEMA))
        self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(claim_appeals)")],
                         ["id", "profile_id", "body", "created_by", "created_name", "created", "changed_by", "changed_name", "changed"])
        self.assertEqual(sorted((r[3], r[2], r[6]) for r in db.execute("PRAGMA foreign_key_list(claim_appeals)")),
                         [("changed_by", "users", "SET NULL"), ("created_by", "users", "SET NULL"), ("profile_id", "profiles", "CASCADE")])
        self.assertEqual(db.execute("SELECT tbl_name FROM sqlite_master WHERE name='claim_appeals_profile'").fetchone()[0], "claim_appeals")
        self.assertIn("AUTOINCREMENT", db.execute("SELECT sql FROM sqlite_master WHERE name='claim_appeals'").fetchone()[0],
                      "ids never given again (#588): a document link names an appeal by its id")
        self.assertIn(("claim_appeals", "id", "body"), atrest.FIELDS)

    def test_an_upgrade_from_the_step_before_keeps_every_row(self):
        db = built(STEP)
        x = db.execute
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        x("INSERT INTO followups(id, profile_id, body, created_by, created_name, created) VALUES(5, 2, 'f', 3, 'ines', 1)")
        dbm.upgrade(db)
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(x("SELECT profile_id, body FROM followups WHERE id=5").fetchone(), (2, "f"))
        x("INSERT INTO claim_appeals(profile_id, body, created_by, created_name, created) VALUES(2, 'b', 3, 'ines', 1)")
        x("DELETE FROM users WHERE id=3")
        self.assertEqual(x("SELECT created_by, created_name FROM claim_appeals").fetchone(), (None, "ines"))
        x("DELETE FROM profiles WHERE id=2")
        self.assertEqual(x("SELECT COUNT(*) FROM claim_appeals").fetchone()[0], 0, "a profile takes its appeals")


if __name__ == "__main__":
    unittest.main()
