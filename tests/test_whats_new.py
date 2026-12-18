#!/usr/bin/env python3
"""What's new since the last import (#1670, whats-new 1; server/whats_new.py, server/routes_news.py): step NEWS, each
account's own marker per profile (viewers too), started with every membership, gone with lost access, kept by a
restore; which imports are new to an account (someone else's, that brought something, never the setup build's
rebuild); what they brought, and the results their report or a range from settings flags, by the one rule; the count
Household reads; the three routes. Fictional data only.

  python3 tests/test_whats_new.py
"""
import ast, contextlib, glob, io, json, os, shutil, sqlite3, sys, tempfile, time, unittest   # noqa: F401
from datetime import date   # noqa: F401
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-whats-new-test-")
DATA = os.path.join(TMP, "data")
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"))
for d in ("records", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from server import backup, db as dbm   # noqa: E402,F401

NEWS = next((i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE news_seen" in s), None)   # its position (F9)


class Schema(unittest.TestCase):
    def before_news(self):
        """A database built through the step before NEWS."""
        folder = tempfile.mkdtemp(prefix="sanguity-whats-new-upgrade-")
        self.addCleanup(shutil.rmtree, folder, True)
        con = sqlite3.connect(os.path.join(folder, "upgrade.db"), isolation_level=None)
        self.addCleanup(con.close)
        self.assertIsNotNone(NEWS, "step NEWS")
        with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:NEWS]):
            dbm.upgrade(con)
        return con

    def test_every_membership_starts_at_its_profiles_newest_import(self):
        con = self.before_news()
        x = con.execute
        for uid, name in ((1, "ann"), (2, "ben")):
            x("INSERT INTO users(id, username, pw_hash, created) VALUES(?, ?, 'h', 1)", (uid, name))
        for pid, name in ((1, "One (fictional)"), (2, "Two (fictional)")):
            x("INSERT INTO profiles(id, name, created) VALUES(?, ?, 1)", (pid, name))
        for iid in (4, 9):
            x("INSERT INTO imports(id, profile_id, at, origin, format) VALUES(?, 1, 1, 'upload', 'sanguity-data')", (iid,))
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner'), (2, 1, 'viewer'), (1, 2, 'owner')")
        t0 = int(time.time())
        dbm.upgrade(con)
        t1 = int(time.time())
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(x("SELECT user_id, profile_id, import_id FROM news_seen ORDER BY 1, 2").fetchall(),
                         [(1, 1, 9), (1, 2, 0), (2, 1, 9)])   # a profile with no import: 0
        for (at,) in x("SELECT at FROM news_seen"):
            self.assertIsInstance(at, int)
            self.assertTrue(t0 <= at <= t1, (t0, at, t1))
        self.assertEqual([r[1] for r in x("PRAGMA table_info(news_seen)")], ["user_id", "profile_id", "import_id", "at"])
        self.assertIsNotNone(x("SELECT 1 FROM sqlite_master WHERE type='index' AND name='news_seen_profile'").fetchone())

    def test_a_membership_whose_account_or_profile_is_gone_gets_none(self):
        con = self.before_news()
        x = con.execute
        for uid, name in ((1, "ann"), (3, "gone")):
            x("INSERT INTO users(id, username, pw_hash, created) VALUES(?, ?, 'h', 1)", (uid, name))
        for pid, name in ((1, "One (fictional)"), (5, "Gone (fictional)")):
            x("INSERT INTO profiles(id, name, created) VALUES(?, ?, 1)", (pid, name))
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner'), (3, 1, 'editor'), (1, 5, 'owner')")
        # (only where foreign keys were once off) memberships left pointing at nothing: never a marker pointing at nothing
        x("PRAGMA foreign_keys=OFF"); x("DELETE FROM users WHERE id=3"); x("DELETE FROM profiles WHERE id=5"); x("PRAGMA foreign_keys=ON")   # noqa: E702
        dbm.upgrade(con)
        self.assertEqual(x("SELECT user_id, profile_id FROM news_seen").fetchall(), [(1, 1)])
        self.assertEqual(x("PRAGMA foreign_key_check(news_seen)").fetchall(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
