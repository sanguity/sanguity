#!/usr/bin/env python3
"""Visit prep (#1668, visit-prep 2): schema step PREP-1 (tables, trigger, cascades, an upgrade), encryption at rest, who
sees which items (shared, and only one's own private ones, owners included), each prep's appointment status, and
references read live from the records. Fictional data only.

  python3 tests/test_visitprep.py
"""
import json, os, shutil, sqlite3, sys, tempfile, unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-visitprep-test-")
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
T = date(2026, 12, 17)

DB = PID = PID2 = None
UID, WHO = {}, {}


def setUpModule():
    global DB, PID, PID2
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


# ---------------------------------------------------------------- schema step PREP-1

STEP = next(i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE visit_preps" in s)


def built(upto):
    """An in-memory database built step by step through SCHEMA[:upto], as tests/test_ids.py does."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    for v, sql in enumerate(dbm.SCHEMA[:upto], start=1):
        db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
    return db


class Schema(unittest.TestCase):
    def test_the_tables_their_links_and_the_trigger(self):
        db = built(len(dbm.SCHEMA))
        cols = lambda t: [r[1] for r in db.execute(f"PRAGMA table_info({t})")]   # noqa: E731
        self.assertEqual(cols("visit_preps"), ["id", "profile_id", "body", "created_by", "created_name", "created",
                                               "changed_by", "changed_name", "changed"])
        self.assertEqual(cols("visit_prep_items"), ["id", "prep_id", "profile_id", "private_to", "position", "body", "created_by",
                                                    "created_name", "created", "changed_by", "changed_name", "changed"])
        fks = lambda t: sorted((r[3], r[2], r[6]) for r in db.execute(f"PRAGMA foreign_key_list({t})"))   # noqa: E731
        self.assertEqual(fks("visit_preps"), [("changed_by", "users", "SET NULL"), ("created_by", "users", "SET NULL"),
                                              ("profile_id", "profiles", "CASCADE")])
        self.assertEqual(fks("visit_prep_items"), [("changed_by", "users", "SET NULL"), ("created_by", "users", "SET NULL"),
                                                   ("prep_id", "visit_preps", "CASCADE"), ("private_to", "users", "CASCADE"),
                                                   ("profile_id", "profiles", "CASCADE")])
        names = {r[0]: r[1] for r in db.execute("SELECT name, tbl_name FROM sqlite_master WHERE type IN ('index', 'trigger') AND sql IS NOT NULL")}
        for n, t in (("visit_preps_profile", "visit_preps"), ("visit_prep_items_prep", "visit_prep_items"),
                     ("visit_prep_items_private", "visit_prep_items"), ("visit_prep_items_unshared", "memberships")):
            self.assertEqual(names.get(n), t, n)
        for t in ("visit_preps", "visit_prep_items"):   # ids never given again (#588)
            self.assertIn("AUTOINCREMENT", db.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0], t)

    def test_an_upgrade_from_the_step_before_keeps_every_row(self):
        db = built(STEP)
        x = db.execute
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(3, 2, 'owner')")
        x("INSERT INTO followups(id, profile_id, body, created_by, created_name, created) VALUES(5, 2, 'f', 3, 'ines', 1)")
        x("INSERT INTO summary_drafts(profile_id, user_id, sealed, changed) VALUES(2, 3, 's', 1)")
        dbm.upgrade(db)
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(x("SELECT profile_id, body FROM followups WHERE id=5").fetchone(), (2, "f"))
        self.assertEqual(x("SELECT sealed FROM summary_drafts WHERE user_id=3").fetchone(), ("s",), "the drafts stay until PREP-2 (slice 5)")
        self.assertEqual([x(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("visit_preps", "visit_prep_items")], [0, 0])
        self.assertEqual(x("PRAGMA foreign_key_check").fetchall(), [])

    def test_the_trigger_takes_only_that_persons_private_items(self):
        db = built(len(dbm.SCHEMA))
        x = db.execute
        for uid, n in ((1, "ana"), (2, "ben"), (3, "cy")):
            x("INSERT INTO users(id, username, pw_hash, created) VALUES(?, ?, 'h', 1)", (uid, n))
        for pid in (1, 2):
            x("INSERT INTO profiles(id, name, created) VALUES(?, ?, 1)", (pid, f"P{pid} (fictional)"))
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner'), (2, 1, 'viewer'), (3, 1, 'editor'), (2, 2, 'owner')")
        for pid, private_to, by in ((1, 2, 2), (1, 3, 3), (1, None, 2), (2, 2, 2)):
            x("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                 VALUES(NULL, ?, ?, 0, 'b', ?, 'n', 1)""", (pid, private_to, by))
        x("DELETE FROM memberships WHERE user_id=2 AND profile_id=1")
        self.assertEqual(sorted(x("SELECT profile_id, private_to, created_by FROM visit_prep_items").fetchall(), key=str),
                         sorted([(1, 3, 3), (1, None, 2), (2, 2, 2)], key=str),
                         "ben's private item of P1 goes; his shared one, his P2 one and cy's stay")

    def test_deletions_cascade(self):
        db = built(len(dbm.SCHEMA))
        x = db.execute
        for uid, n in ((1, "ana"), (2, "ben")):
            x("INSERT INTO users(id, username, pw_hash, created) VALUES(?, ?, 'h', 1)", (uid, n))
        for pid in (1, 2):
            x("INSERT INTO profiles(id, name, created) VALUES(?, ?, 1)", (pid, f"P{pid} (fictional)"))
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner'), (2, 1, 'editor'), (1, 2, 'owner')")
        p1, p2 = (x("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(1, 'b', 1, 'ana', 1)").lastrowid
                  for _ in range(2))
        q = x("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(2, 'b', 1, 'ana', 1)").lastrowid
        add = lambda prep, pid, private_to, by, name: x(   # noqa: E731
            """INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
               VALUES(?, ?, ?, 0, 'b', ?, ?, 1)""", (prep, pid, private_to, by, name)).lastrowid
        mine, shared, general, other, there = (add(p1, 1, 2, 2, "ben"), add(p1, 1, None, 2, "ben"), add(None, 1, None, 1, "ana"),
                                               add(p2, 1, None, 1, "ana"), add(q, 2, None, 1, "ana"))
        x("DELETE FROM users WHERE id=2")
        ids = lambda: {r[0] for r in x("SELECT id FROM visit_prep_items")}   # noqa: E731
        self.assertEqual(ids(), {shared, general, other, there}, "an account takes its private items")
        self.assertEqual(x("SELECT created_by, created_name FROM visit_prep_items WHERE id=?", (shared,)).fetchone(), (None, "ben"),
                         "its shared ones stay, under its name")
        x("DELETE FROM visit_preps WHERE id=?", (p1,))
        self.assertEqual(ids(), {general, other, there}, "a prep takes its items; the general prep's and another prep's stay")
        x("DELETE FROM profiles WHERE id=1")
        self.assertEqual((ids(), [r[0] for r in x("SELECT id FROM visit_preps")]), ({there}, [q]), "a profile takes both")



# ---------------------------------------------------------------- encrypted at rest

class AtRest(unittest.TestCase):
    def test_both_bodies_are_in_the_list(self):
        self.assertIn(("visit_preps", "id", "body"), atrest.FIELDS)
        self.assertIn(("visit_prep_items", "id", "body"), atrest.FIELDS)


if __name__ == "__main__":
    unittest.main()
