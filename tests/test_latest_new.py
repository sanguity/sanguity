#!/usr/bin/env python3
"""What's new on Labs → Latest (#1259; server/latest_seen.py, server/routes_latest.py): each account's own seen marker
per profile, viewers too; another profile's can't be read or moved, nor one not shared; the API says which imports
brought lab results new to the asking account (by arrival, not by date; not what it typed in itself); the marker
only moves on, and not past the profile's newest; an import undone, or a restore, makes no old result new again, and
results that really come again are; Show (latest.show) is each account's own setting; and the schema step's upgrade
path. Fictional data only.

  python3 tests/test_latest_new.py
"""
import contextlib, io, os, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-latest-new-test-")
DATA = os.path.join(TMP, "data")
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="15", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"))
for d in ("records", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

import logging   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, backup, config, db as dbm, latest_seen, main, manage, profiles as prof, records   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
logging.getLogger("sanguity.backups").setLevel(logging.CRITICAL)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "vera": "maple tunnel brisk saddle",
      "zed": "a stranger to every profile"}


def client():
    return TestClient(main.app, base_url="http://testserver")


def draw(day, labs, typed=False):
    """A lab draw on day: labs [(name, unit, value)], as an import (or typed in) brings it. Fictional."""
    t = f"{day}T08:00:00"
    return {"events": [{"id": 1, "t": t, "k": "lab", "title": "Lab results"}], "details": {}, "costs": [],
            "labs": [{"name": n, "unit": u, "panel": "", "n": 1, "txt": [], "pts": [[t, v, None, None, "", str(v)]]} for n, u, v in labs]}


class LatestNew(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin Example (fictional)", owner_id=cls.uid["robin"])
        cls.other = prof.create_profile(db, "Robin's other (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["vera"], cls.pid))
        db.close()
        cls.c = {}
        for n in PW:
            c = client()
            assert c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
            cls.c[n] = c

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    def setUp(self):
        db = dbm.connect()
        db.execute("DELETE FROM latest_seen")
        for pid, iid in db.execute("SELECT profile_id, id FROM imports").fetchall():
            with dbm.transaction(db):
                records.drop(db, pid, [iid])
        db.close()

    def store(self, data, pid=None, by=None):
        db = dbm.connect()
        with dbm.transaction(db):
            iid = records.store(db, pid or self.pid, data, "manual" if by else "upload", by=self.uid[by] if by else None)
        db.close()
        return iid

    def url(self, pid=None):
        return f"/api/profiles/{pid or self.pid}/latest/seen"

    def seen(self, who, pid=None):
        r = self.c[who].get(self.url(pid))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def leave(self, who, upto, pid=None, status=200):
        r = self.c[who].put(self.url(pid), json={"import": upto}, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def test_nothing_is_new_before_the_first_look(self):
        self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        self.assertEqual(self.seen("robin"), {"seen": None, "new": []})

    def test_new_by_arrival_per_account_and_profile(self):
        a = self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        got = self.leave("robin", a)
        self.assertEqual(got["seen"]["import"], a)
        self.assertEqual(got["new"], [])
        self.assertIsInstance(got["seen"]["at"], int)
        # an old result loaded today is new: by when it came, not its date
        old = self.store(draw("2019-03-04", [("Ferritin", "ng/mL", 40)]))
        b = self.store(draw("2026-11-20", [("Hemoglobin", "g/dL", 14.6)]))
        self.assertEqual(self.seen("robin")["new"], [old, b])
        # kim and vera haven't looked: nothing is new to them, and robin's marker isn't theirs
        self.assertEqual(self.seen("kim"), {"seen": None, "new": []})
        self.assertEqual(self.seen("vera"), {"seen": None, "new": []})
        # robin's other profile: its own marker, none yet
        self.assertEqual(self.seen("robin", self.other), {"seen": None, "new": []})
        # an import without lab results (a visit) isn't listed
        self.store({"events": [{"id": 1, "t": "2026-11-21T09:00:00", "k": "visit", "title": "Visit"}], "details": {}, "labs": [], "costs": []})
        self.assertEqual(self.seen("robin")["new"], [old, b])

    def test_viewers_have_their_own(self):
        a = self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        self.leave("vera", a)
        self.leave("robin", a)
        b = self.store(draw("2026-11-20", [("WBC", "K/uL", 6.1)]))
        self.leave("vera", b)
        self.assertEqual(self.seen("vera")["new"], [])
        self.assertEqual(self.seen("robin")["new"], [b])
        db = dbm.connect()
        rows = db.execute("SELECT user_id, profile_id, import_id FROM latest_seen ORDER BY user_id").fetchall()
        db.close()
        self.assertEqual(sorted(map(tuple, rows)), sorted([(self.uid["robin"], self.pid, a), (self.uid["vera"], self.pid, b)]))

    def test_own_typed_in_entries_are_not_new_to_you(self):
        a = self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        self.leave("robin", a)
        self.leave("kim", a)
        typed = self.store(draw("2026-11-22", [("Glucose", "mg/dL", 91)]), by="kim")
        self.assertEqual(self.seen("kim")["new"], [])
        self.assertEqual(self.seen("robin")["new"], [typed])   # someone else's typing is new to you

    def test_another_profiles_marker_cant_be_read_or_moved(self):
        a = self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        o = self.store(draw("2026-10-02", [("Hemoglobin", "g/dL", 13.2)]), pid=self.other)
        self.leave("robin", a)
        for who in ("kim", "vera", "zed"):   # not shared with them: as if it didn't exist
            self.assertEqual(self.c[who].get(self.url(self.other)).status_code, 404, who)
            self.assertEqual(self.c[who].put(self.url(self.other), json={"import": o}, headers=H).status_code, 404, who)
        self.assertEqual(self.c["zed"].get(self.url()).status_code, 404)
        self.assertEqual(self.c["zed"].put(self.url(), json={"import": a}, headers=H).status_code, 404)
        db = dbm.connect()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM latest_seen WHERE profile_id=? OR user_id=?", (self.other, self.uid["zed"])).fetchone()[0], 0)
        db.close()
        # moving one profile's moves no other's; and another profile's newer import id moves it only to its own newest
        b = self.store(draw("2026-11-20", [("WBC", "K/uL", 6.1)]))
        o2 = self.store(draw("2026-11-21", [("WBC", "K/uL", 5.9)]), pid=self.other)
        self.assertGreater(o2, b)
        self.assertEqual(self.leave("robin", o2)["seen"]["import"], b)
        self.assertEqual(self.seen("robin", self.other), {"seen": None, "new": []})
        # without the app's header, a cross-site page can't move it
        self.assertEqual(self.c["robin"].put(self.url(), json={"import": b}).status_code, 403)
        self.assertEqual(self.c["robin"].put(self.url(), json={"import": -1}, headers=H).status_code, 422)
        self.assertEqual(client().get(self.url()).status_code, 401)

    def test_the_marker_only_moves_on(self):
        a = self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        b = self.store(draw("2026-11-20", [("WBC", "K/uL", 6.1)]))
        self.leave("robin", b)
        self.assertEqual(self.leave("robin", a)["seen"]["import"], b)   # a page loaded earlier, closed late
        self.assertEqual(self.seen("robin")["new"], [])

    def test_an_undone_import_makes_nothing_new_and_what_really_comes_again_is(self):
        a = self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        self.leave("robin", a)
        b = self.store(draw("2026-11-20", [("WBC", "K/uL", 6.1)]))
        self.assertEqual(self.seen("robin")["new"], [b])
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/imports/{b}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.seen("robin")["new"], [])
        # undone after it was seen: what's left is as seen as it was
        self.leave("robin", a)
        c = self.store(draw("2026-11-20", [("WBC", "K/uL", 6.1)]))   # the same results imported again: they came back
        self.assertGreater(c, b)
        self.assertEqual(self.seen("robin")["new"], [c])
        self.leave("robin", c)
        self.assertEqual(self.c["robin"].post(f"/api/profiles/{self.pid}/imports/{c}/undo", headers=H).status_code, 200)
        self.assertEqual(self.seen("robin")["new"], [])

    def test_a_restore_makes_no_old_result_new(self):
        a = self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        self.leave("robin", a)
        b = self.store(draw("2026-11-20", [("WBC", "K/uL", 6.1)]))   # in the backup, unseen then
        path = backup.create(os.path.join(TMP, "backups-1259"))
        self.leave("robin", b)   # seen since
        c = self.store(draw("2026-11-25", [("Glucose", "mg/dL", 93)]))   # after the backup: gone with the restore
        self.leave("vera", c)
        folder = os.path.join(TMP, "restored-1259")
        os.makedirs(folder)
        src, dst = sqlite3.connect(os.path.join(DATA, "sanguity.db")), sqlite3.connect(os.path.join(folder, "sanguity.db"))
        src.backup(dst)
        src.close()
        dst.close()
        with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            manage.run(["restore", path, "--yes"])
            con = dbm.connect()
            try:
                self.assertEqual([r[0] for r in con.execute("SELECT id FROM imports WHERE profile_id=? ORDER BY id", (self.pid,))], [a, b])
                # today's markers kept: b was seen after the backup, so it isn't new again; vera's (past what's there) too
                robin = latest_seen.state(con, self.uid["robin"], self.pid)
                self.assertEqual((robin["seen"]["import"], robin["new"]), (b, []))
                self.assertEqual(latest_seen.state(con, self.uid["vera"], self.pid)["new"], [])
                # what really comes again after the restore is new: a new import, numbered past today's highest
                with dbm.transaction(con):
                    d = records.store(con, self.pid, draw("2026-11-25", [("Glucose", "mg/dL", 93)]), "upload")
                self.assertGreater(d, c)
                self.assertEqual(latest_seen.state(con, self.uid["robin"], self.pid)["new"], [d])
                self.assertEqual(latest_seen.state(con, self.uid["vera"], self.pid)["new"], [d])
            finally:
                con.close()

    def test_the_marker_goes_when_access_ends(self):
        a = self.store(draw("2026-10-01", [("Hemoglobin", "g/dL", 14.1)]))
        members = f"/api/profiles/{self.pid}/members"

        def rows():
            db = dbm.connect()
            n = db.execute("SELECT COUNT(*) FROM latest_seen WHERE user_id=? AND profile_id=?", (self.uid["vera"], self.pid)).fetchone()[0]
            db.close()
            return n
        try:
            for end in ("robin", "vera"):   # the owner removes vera; vera leaves
                self.leave("vera", a)
                self.assertEqual(rows(), 1)
                self.assertEqual(self.c[end].delete(f"{members}/{self.uid['vera']}", headers=H).status_code, 200)
                self.assertEqual(rows(), 0, end)
                r = self.c["robin"].put(members, json={"username": "vera", "role": "viewer"}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                self.store(draw("2026-11-20", [("WBC", "K/uL", 6.1)]))
                # given access again: as at a first look, not from the earlier access's marker
                self.assertEqual(self.seen("vera"), {"seen": None, "new": []})
            self.leave("robin", a)   # someone else's access ending leaves robin's
            self.assertEqual(self.c["robin"].delete(f"{members}/{self.uid['vera']}", headers=H).status_code, 200)
            self.assertEqual(self.seen("robin")["seen"]["import"], a)
        finally:
            db = dbm.connect()
            db.execute("INSERT OR REPLACE INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uid["vera"], self.pid))
            db.close()

    def test_show_is_each_accounts_own_setting(self):
        self.assertEqual(self.c["robin"].get("/api/settings/user").json()["latest.show"], "all")
        r = self.c["robin"].put("/api/settings/user/latest.show", json={"value": "new"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c["robin"].get("/api/settings/user").json()["latest.show"], "new")
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{self.other}/settings").json()["latest"]["show"], "new")   # every profile
        self.assertEqual(self.c["vera"].get("/api/settings/user").json()["latest.show"], "all")   # someone else's is their own
        self.assertEqual(self.c["vera"].put("/api/settings/user/latest.show", json={"value": "day"}, headers=H).status_code, 200)
        self.assertEqual(self.c["vera"].get(f"/api/profiles/{self.pid}/settings").json()["latest"]["show"], "day")
        self.assertEqual(self.c["robin"].put("/api/settings/user/latest.show", json={"value": "everything"}, headers=H).status_code, 400)
        self.c["robin"].put("/api/settings/user/latest.show", json={"value": "all"}, headers=H)


class Upgrade(unittest.TestCase):
    def test_a_database_before_the_step_gets_the_table(self):
        path = os.path.join(tempfile.mkdtemp(prefix="sanguity-latest-new-upgrade-"), "upgrade.db")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        con = sqlite3.connect(path, isolation_level=None)
        with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:59]):
            dbm.upgrade(con)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 59)
        self.assertIsNone(con.execute("SELECT 1 FROM sqlite_master WHERE name='latest_seen'").fetchone())
        dbm.upgrade(con)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        cols = [r[1] for r in con.execute("PRAGMA table_info(latest_seen)")]
        self.assertEqual(cols, ["user_id", "profile_id", "import_id", "at"])
        self.assertIn("latest_seen", backup.ACCESS_TABLES)
        con.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
