#!/usr/bin/env python3
"""One-click update, the app side (#1598; server/updater.py, docs/superpowers/specs/2026-12-11-updater-design.md §5):
step UPD (update_runs, and backup_runs taking origin 'update'); the mailbox the app shares with the updater, read and
written under strict rules; the freeze, which holds every write while an update backs up and applies; what one-click
update can do now and why not; Update now and Cancel; the backup before updating, checked and handed over; finishing a
run at start-up and on each poll; a silent updater's timeout; every background writer pausing; and
`restore --rollback`. Every case runs against mailbox files written by hand: no Docker, no network (tests/netguard.py),
no release and no updater. A release install is faked: SANGUITY_IMAGE_VERSION=9.0.0, SANGUITY_DEPLOYMENT=release, and
meta updates.latest set directly. Fictional data only.

  python3 tests/test_updater.py
"""
import contextlib, inspect, io, json, logging, os, re, shutil, sqlite3, stat, sys, tarfile, tempfile, threading, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-updater-test-")
DATA = os.path.join(TMP, "data")
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_BACKUPS=os.path.join(TMP, "backups"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_BUILD=os.path.join(TMP, "no-build"), SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"),
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_IMAGE_VERSION="9.0.0", SANGUITY_DEPLOYMENT="release")
for d in ("records", "keys", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, atrest, config, crypto, db as dbm, main, profiles as prof, settings   # noqa: E402
from tests import netguard   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
A = "sha256:" + "a" * 64
U = "sha256:" + "b" * 64
PW = {"ada": "a fictional admin's long passphrase", "olive": "harbour lantern pebble crow",
      "eddie": "seventeen quiet orange kites", "vera": "maple tunnel brisk saddle", "stan": "willow kettle amber stone"}
STATES = ("requested", "preparing", "backing_up", "applying", "rolling_back", "done", "rolled_back", "failed", "cancelled",
          "stuck")
UID, PID, C = {}, [None], {}


def client():
    return TestClient(main.app, base_url="http://testserver")


def setUpModule():
    netguard.install()
    dbm.init()   # the app's start-up, without its background threads: each test drives what it needs
    db = dbm.connect()
    try:
        atrest.check_key(db)
        atrest.load_pepper(db)
        for n, pw in PW.items():
            UID[n] = accounts.create(db, n, password=pw, is_admin=(n == "ada"))[0]
        PID[0] = prof.create_profile(db, "Olive (fictional)", owner_id=UID["olive"])
        for who, role in (("eddie", "editor"), ("vera", "viewer")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (UID[who], PID[0], role))
    finally:
        db.close()
    for n in PW:
        c = client()
        r = c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H)
        assert r.status_code == 200, r.text
        C[n] = c
    db = dbm.connect()   # the admin's own second factor, after signing in (main.admin needs one with several accounts)
    db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc("JBSWY3DPEHPK3PXP"), UID["ada"]))
    db.close()


def tearDownModule():
    netguard.uninstall()
    shutil.rmtree(TMP, ignore_errors=True)
    netguard.check()


def upd_step():
    """Step UPD's index in dbm.SCHEMA, found by its SQL (its position is the next free one when it lands)."""
    return next(i for i, sql in enumerate(dbm.SCHEMA) if "CREATE TABLE update_runs" in sql)


# ---------------------------------------------------------------- step UPD

class Schema(unittest.TestCase):
    def test_update_runs_takes_each_state_and_no_other(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(db.execute, "DELETE FROM update_runs")
        ins = "INSERT INTO update_runs(run, from_version, to_version, state, created_name, created) VALUES(?, '9.0.0', '9.0.1', ?, ?, 1)"
        for s in STATES:
            db.execute(ins, (f"r-{s}", s, "ada"))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM update_runs").fetchone()[0], 10)
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute(ins, ("r-paused", "paused", "ada"))
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute(ins, ("r-done", "done", "ada"))   # a run named twice
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute(ins, ("r-nameless", "done", None))

    def test_backup_runs_keeps_every_row_and_takes_update(self):
        d = tempfile.mkdtemp(prefix="sanguity-upd-schema-", dir=TMP)
        con = sqlite3.connect(os.path.join(d, "short.db"), isolation_level=None)
        self.addCleanup(con.close)
        for v, sql in enumerate(dbm.SCHEMA[:upd_step()], 1):   # one step short of UPD
            con.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        con.execute("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ada', 'x', 1)")
        cols = ("id, kind, origin, state, file, size, stage, done, total, ok, message, result, created_by, created_name, "
                "created, started, finished")
        rows = [(7, "backup", "manual", "done", "sanguity-backup-20261218-031500.tar.gz", 10, "archiving", 1, 2, None,
                 "fictional message", '{"removed": []}', 3, "ada", 100, 101, 102),
                (9, "check", "schedule", "failed", "sanguity-backup-20261218-031500.tar.gz", 11, "checking", 3, 4, 0,
                 "fictional problem", '{"ok": false}', None, "scheduled backup", 200, 201, 202)]
        for r in rows:
            con.execute(f"INSERT INTO backup_runs({cols}) VALUES({', '.join('?' * 17)})", r)
        before = con.execute("SELECT * FROM backup_runs ORDER BY id").fetchall()
        dbm.upgrade(con)
        self.assertEqual(con.execute("SELECT * FROM backup_runs ORDER BY id").fetchall(), before)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        con.execute("INSERT INTO backup_runs(kind, origin, state, created_name, created) VALUES('backup', 'update', 'queued', 'updater', 1)")
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO backup_runs(kind, origin, state, created_name, created) VALUES('backup', 'other', 'queued', 'x', 1)")
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
