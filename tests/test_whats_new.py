#!/usr/bin/env python3
"""What's new since the last import (#1670, whats-new 1; server/whats_new.py, server/routes_news.py): step NEWS, each
account's own marker per profile (viewers too), started with every membership, gone with lost access, kept by a
restore; which imports are new to an account (someone else's, that brought something, never the setup build's
rebuild); what they brought, and the results their report or a range from settings flags, by the one rule; the count
Household reads; the three routes. Fictional data only.

  python3 tests/test_whats_new.py
"""
import ast, contextlib, glob, io, json, os, re, shutil, sqlite3, sys, tempfile, time, unittest
from datetime import date
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-whats-new-test-")
DATA_DIR = os.path.join(TMP, "data")
os.environ.update(SANGUITY_DATA=DATA_DIR, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"))
for d in ("records", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

import logging   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, backup, config, cycle_tracking, db as dbm, history, manage, main, profiles as prof, records, settings, summary, uploads, watch_store, whats_new   # noqa: E402
from tests.pagejs import page_js   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
logging.getLogger("sanguity.backups").setLevel(logging.CRITICAL)
NEWS = next((i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE news_seen" in s), None)   # its position (F9)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "vera": "maple tunnel brisk saddle",
      "zed": "a stranger to every profile"}
T = date(2026, 12, 11)


def client():
    return TestClient(main.app, base_url="http://testserver")


def draw(day, labs, events=(), txt=()):
    """A lab draw on day, as an import (or typing in) brings it: labs [(name, unit, value, low, high, flag)], events
    [(id, day, kind, title)] beside its lab event, txt [(name, text)] text-only series. Fictional."""
    t = f"{day}T08:00:00"
    return {"events": [{"id": 1, "t": t, "k": "lab", "title": "Lab results"}]
            + [{"id": i, "t": f"{d}T09:00:00", "k": k, "title": title} for i, d, k, title in events],
            "details": {}, "costs": [],
            "labs": [{"name": n, "unit": u, "panel": "", "n": 1, "txt": [], "pts": [[t, v, lo, hi, f, str(v)]]} for n, u, v, lo, hi, f in labs]
            + [{"name": n, "unit": "", "panel": "", "n": 1, "txt": [[t, text]], "pts": []} for n, text in txt]}


ONE = draw("2026-12-09", [("Hemoglobin", "g/dL", 13.9, 12, 15.5, "")])   # a one-result draw


class Schema(unittest.TestCase):
    def before_news(self):
        """A database built through the step before NEWS."""
        folder = tempfile.mkdtemp(prefix="sanguity-whats-new-upgrade-")
        self.addCleanup(shutil.rmtree, folder, True)
        con = sqlite3.connect(os.path.join(folder, "upgrade.db"), isolation_level=None)
        self.addCleanup(con.close)
        self.assertIsNotNone(NEWS, "step NEWS")
        with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:NEWS]):   # weakened: a database as it was before step NEWS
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


CTX, PEOPLE = [], {}


def setUpModule():
    """The accounts and profiles every Case shares, made once."""
    CTX.append(client().__enter__())
    db = dbm.connect()
    uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
    pid = prof.create_profile(db, "Robin Example (fictional)", owner_id=uid["robin"])
    other = prof.create_profile(db, "Robin's other (fictional)", owner_id=uid["robin"])
    db.close()
    c = {}
    for n in PW:
        c[n] = client()
        assert c[n].post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
    for n, role in (("kim", "editor"), ("vera", "viewer")):
        r = c["robin"].put(f"/api/profiles/{pid}/members", json={"username": n, "role": role}, headers=H)
        assert r.status_code == 200, r.text
    PEOPLE.update(uid=uid, pid=pid, other=other, c=c)


def tearDownModule():
    for ctx in CTX:
        ctx.__exit__(None, None, None)
    shutil.rmtree(TMP, True)


class Case(unittest.TestCase):
    """robin owns pid and other; kim (editor) and vera (viewer) share pid; zed is no one's. Each test starts with no
    import, and every member's marker at 0."""
    @classmethod
    def setUpClass(cls):
        cls.uid, cls.pid, cls.other, cls.c = PEOPLE["uid"], PEOPLE["pid"], PEOPLE["other"], PEOPLE["c"]

    def setUp(self):
        db = dbm.connect()
        try:
            for pid in (self.pid, self.other):
                with dbm.transaction(db):
                    records.drop(db, pid, records.imports(db, pid))
            u = self.uid
            for who, role in (("robin", "owner"), ("kim", "editor"), ("vera", "viewer")):
                db.execute("INSERT OR IGNORE INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (u[who], self.pid, role))
                db.execute("INSERT OR REPLACE INTO news_seen(user_id, profile_id, import_id, at) VALUES(?, ?, 0, 1)", (u[who], self.pid))
            db.execute("INSERT OR REPLACE INTO news_seen(user_id, profile_id, import_id, at) VALUES(?, ?, 0, 1)", (u["robin"], self.other))
        finally:
            db.close()

    def store(self, data, origin="upload", by=None, job=None, pid=None):
        """One import of data into pid (robin's first); by: who typed it in; job: (who made the job, who saved it), names
        or None, for an import a job brought. Returns its id."""
        pid = pid or self.pid
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                iid = records.store(db, pid, data, origin, by=self.uid[by] if by else None)
                if job is not None:   # (an account's id, for one not among PW's)
                    made, saved = (self.uid[n] if isinstance(n, str) else n for n in job)
                    up = uploads.create(db, pid, made)
                    db.execute("""INSERT INTO jobs(profile_id, upload_id, created_by, confirmed_by, state, importer, import_id, created)
                                  VALUES(?, ?, ?, ?, 'done', 'csv', ?, 1)""", (pid, up, made, saved, iid))
        finally:
            db.close()
        return iid

    def db(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        return db

    def new(self, who, pid=None):
        return whats_new.new_imports(self.db(), self.uid[who], pid or self.pid)

    def mark_of(self, who, pid=None):
        return (whats_new.marker(self.db(), self.uid[who], pid or self.pid) or {}).get("import")

    def members(self, who, role, pid=None):
        r = self.c["robin"].put(f"/api/profiles/{pid or self.pid}/members", json={"username": who, "role": role}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)


class Marker(Case):
    def test_no_marker_nothing_new(self):
        db = self.db()
        db.execute("DELETE FROM news_seen WHERE user_id=? AND profile_id=?", (self.uid["robin"], self.pid))
        self.store(ONE, "sync")
        self.assertEqual(self.new("robin"), [])
        self.assertIsNone(whats_new.marker(db, self.uid["robin"], self.pid))

    def test_your_own_imports_and_the_setup_builds_are_not_new(self):   # (Owner questions 5 (a) and 6 (b))
        a = self.store(ONE, "manual", by="kim")              # typed in by kim
        b = self.store(ONE, "upload", job=("kim", "robin"))  # kim's upload robin saved
        c = self.store(ONE, "upload", job=("robin", None))   # robin's upload, saved without a Save
        d = self.store(ONE, "sync", job=(None, None))        # a scheduled pull
        e = self.store(ONE, "sync", job=("kim", None))       # a pull kim started (Sync now)
        f = self.store(ONE, "dataset")                       # the command line
        self.store(ONE, "build")                             # the setup build's rebuild: never news
        self.assertEqual(self.new("robin"), [a, d, e, f])
        self.assertEqual(self.new("kim"), [c, d, f])
        self.assertEqual(self.new("vera"), [a, b, c, d, e, f])

    def test_who_brought_it_is_new_imports_own_rule(self):   # (whats-new 4) the notification's "less whoever brought it"
        a = self.store(ONE, "manual", by="kim")              # typed in by kim
        b = self.store(ONE, "upload", job=("kim", "robin"))  # kim's upload robin saved
        c = self.store(ONE, "upload", job=("robin", None))   # robin's upload, saved without a Save
        d = self.store(ONE, "sync", job=(None, None))        # a scheduled pull
        e = self.store(ONE, "sync", job=("kim", None))       # a pull kim started (Sync now)
        f = self.store(ONE, "dataset")                       # the command line
        g = self.store(ONE, "build")                         # the setup build's rebuild
        h = self.store({"events": [], "details": {}, "costs": [], "labs": []}, "sync")   # an import of nothing
        db, u, every = self.db(), self.uid, (a, b, c, d, e, f, g, h)
        got = {i: whats_new.brought(db, self.pid, i) for i in every}
        self.assertEqual(got, {a: {u["kim"]}, b: {u["kim"], u["robin"]}, c: {u["robin"]}, d: set(), e: {u["kim"]},
                               f: set(), g: None, h: None})
        for who in ("robin", "kim", "vera"):   # the one rule: new to an account exactly when it didn't bring it
            self.assertEqual(self.new(who), [i for i in every if got[i] is not None and u[who] not in got[i]], who)
        self.assertIsNone(whats_new.brought(db, self.other, a), "another profile's import")
        self.assertIsNone(whats_new.brought(db, self.pid, 999_999), "no such import")

    def test_an_import_of_nothing_isnt_news(self):
        upcoming = {"events": [], "details": {}, "costs": [], "labs": [],
                    "upcoming": [{"t": "2027-01-14T10:00:00", "title": "Checkup (fictional)"}]}
        self.store(upcoming, "manual", by="kim")
        self.assertEqual(self.new("robin"), [])
        w = self.store({"events": [], "details": {}, "costs": [], "labs": []}, "sync")
        self.assertEqual(self.new("robin"), [])
        with mock.patch.object(watch_store, "has_import", side_effect=lambda pid, iid: iid == w):   # it brought watch data
            self.assertEqual(self.new("robin"), [w])
        doc = self.store({"events": [], "details": {}, "costs": [], "labs": []}, "sync")
        self.db().execute("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES('fictional-doc', ?, 'fictional.pdf', 'pdf', ?)",
                          (self.pid, doc))
        self.assertEqual(self.new("robin"), [doc])   # a document of its own

    def watch_import(self, summary):
        """kim's upload that brought no event, result or document, and this watch summary (watch_store.save_import)."""
        iid = self.store({"events": [], "details": {}, "costs": [], "labs": []}, "upload", job=("kim", "kim"))
        db = self.db()
        with dbm.transaction(db):
            watch_store.save_import(db, self.pid, {"updated": "2026-12-09T08:00:00+00:00", "tz": "UTC", "last_payload": None,
                                                   "source": "Apple Health", "metrics": [], "exercise": [], **summary}, import_id=iid)
        self.addCleanup(os.remove, watch_store.layer_path(self.pid, iid))
        return iid

    def test_cycle_records_alone_are_no_news_to_a_viewer(self):   # (#1670) who can't see them, nor that they're kept
        db, u = self.db(), self.uid
        with dbm.transaction(db):
            cycle_tracking.turn(db, self.pid, True, u["robin"])
        self.addCleanup(shutil.rmtree, cycle_tracking.imported_dir(self.pid), True)
        flow = {"cycle": [{"kind": "flow", "day": "2026-12-09", "value": "medium", "app": "Apple Health"}]}
        alone = self.watch_import(flow)
        self.assertTrue(os.path.isfile(cycle_tracking.imported_path(self.pid, alone)))
        self.assertEqual((self.new("robin"), self.new("vera")), ([alone], []), "an owner's news, never a viewer's")
        self.assertEqual(whats_new.brought(db, self.pid, alone), {u["kim"], u["vera"]}, "nor their notification")
        self.assertEqual(whats_new.count(db, u["vera"], self.pid, T), {"imports": 0, "results_flagged": 0})
        r = self.c["vera"].get(f"/api/profiles/{self.pid}/news")
        self.assertEqual((r.status_code, r.json()["imports"]), (200, []))
        with mock.patch.object(watch_store, "_read", side_effect=ValueError("unreadable")):   # weakened: stands in for a file that can't be read
            self.assertEqual((self.new("robin"), self.new("vera")), ([alone], []), "nor when it can't be read")
        steps = {"metrics": [{"key": "steps", "name": "Steps", "unit": "steps", "group": "Activity", "pts": [["2026-12-09", 4000]]}]}
        height = {"heights": [["2026-12-09", 170.0, None, "cm"]]}
        both = [self.watch_import({**flow, **x}) for x in (steps, height)]   # with something they can see: that is news
        self.assertEqual((self.new("robin"), self.new("vera")), ([alone, *both], both))
        self.assertEqual([whats_new.brought(db, self.pid, i) for i in both], [{u["kim"]}] * 2)

    def test_done_only_moves_on_never_past_the_newest_and_is_each_accounts(self):
        a = self.store(ONE, "manual", by="kim")
        b = self.store(ONE, "manual", by="kim")
        db, u = self.db(), self.uid
        whats_new.mark(db, u["robin"], self.pid, b)
        self.assertEqual(self.mark_of("robin"), b)
        whats_new.mark(db, u["robin"], self.pid, a)   # a page loaded earlier: never back
        self.assertEqual(self.mark_of("robin"), b)
        o = self.store(ONE, pid=self.other)
        self.assertGreater(o, b)
        whats_new.mark(db, u["robin"], self.pid, o)   # another profile's id: never past this one's newest
        self.assertEqual(self.mark_of("robin"), b)
        whats_new.mark(db, u["vera"], self.pid, a)
        self.assertEqual((self.mark_of("vera"), self.mark_of("robin")), (a, b))
        self.assertEqual(self.new("vera"), [b])
        db.execute("DELETE FROM news_seen WHERE user_id=? AND profile_id=?", (u["kim"], self.pid))
        whats_new.mark(db, u["kim"], self.pid, 10**9)   # none: made, at the newest
        self.assertEqual(self.mark_of("kim"), b)

    def test_an_undone_import_leaves_and_its_id_stays_below_the_marker(self):
        a = self.store(ONE, "manual", by="kim")
        whats_new.mark(self.db(), self.uid["robin"], self.pid, a)
        b = self.store(ONE, "manual", by="kim")
        self.assertEqual(self.new("robin"), [b])
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/imports/{b}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.new("robin"), [])
        c = self.store(ONE, "manual", by="kim")   # the same records again: they really came again
        self.assertGreater(c, b)
        self.assertEqual(self.new("robin"), [c])

    def test_every_way_in_starts_at_the_newest_import(self):
        db, zed = self.db(), self.uid["zed"]
        q = u = None
        try:
            a = self.store(ONE, "sync")
            self.members("zed", "viewer")                       # shared
            self.assertEqual(self.mark_of("zed"), a)
            db.execute("UPDATE news_seen SET import_id=0 WHERE user_id=? AND profile_id=?", (zed, self.pid))
            self.members("zed", "editor")                       # a role changed keeps it
            self.assertEqual(self.mark_of("zed"), 0)
            o = self.store(ONE, "sync", pid=self.other)
            with dbm.transaction(db):                            # server.manage share
                manage.share(db, self.other, db.execute("SELECT id, username FROM users WHERE id=?", (zed,)).fetchone(), "viewer")
            self.assertEqual(self.mark_of("zed", self.other), o)
            ola = accounts.create(db, "ola", password="fictional pass phrase ola")[0]
            q = prof.create_profile(db, "Ola Example (fictional)", owner_id=ola)   # a new profile: its owner at 0
            self.assertEqual(whats_new.marker(db, ola, q)["import"], 0)
            i = self.store(ONE, "sync", pid=q)
            accounts.remove(db, ola, hand_to=zed)                # handed over
            self.assertEqual(self.mark_of("zed", q), i)
            u = prof.create_profile(db, "Nobody's yet (fictional)")
            j = self.store(ONE, pid=u)
            with dbm.transaction(db):
                accounts.claim_unowned(db, zed)                  # first-time setup's claim
            self.assertEqual(self.mark_of("zed", u), j)
        finally:
            self.c["robin"].delete(f"/api/profiles/{self.pid}/members/{zed}", headers=H)
            db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (zed, self.other))
            db.execute("DELETE FROM news_seen WHERE user_id=?", (zed,))
            for p in (q, u):
                if p is not None:
                    prof.delete_profile(db, p)

    def test_the_marker_goes_when_access_ends(self):
        first = newest = self.store(ONE, "sync")
        db, vera = self.db(), self.uid["vera"]
        whats_new.mark(db, self.uid["robin"], self.pid, first)
        rows = lambda: db.execute("SELECT COUNT(*) FROM news_seen WHERE user_id=? AND profile_id=?", (vera, self.pid)).fetchone()[0]   # noqa: E731
        try:
            for end in ("robin", "vera"):   # the owner removes vera; vera leaves
                whats_new.mark(db, vera, self.pid, newest)
                self.assertEqual(rows(), 1)
                self.assertEqual(self.c[end].delete(f"/api/profiles/{self.pid}/members/{vera}", headers=H).status_code, 200)
                self.assertEqual(rows(), 0, end)
                newest = self.store(ONE, "sync")
                self.members("vera", "viewer")   # given access again: at the newest again, not the earlier access's
                self.assertEqual(self.mark_of("vera"), newest)
                self.assertEqual(self.mark_of("robin"), first, "someone else's access ending leaves robin's")
        finally:
            db.execute("INSERT OR IGNORE INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (vera, self.pid))

    def test_a_restore_keeps_todays_markers(self):
        u = self.uid
        a = self.store(ONE, "manual", by="kim")
        whats_new.mark(self.db(), u["robin"], self.pid, a)
        b = self.store(ONE, "manual", by="kim")   # in the backup, unseen then
        path = backup.create(os.path.join(TMP, "backups-1670"))
        whats_new.mark(self.db(), u["robin"], self.pid, b)   # seen since
        c = self.store(ONE, "manual", by="kim")   # after the backup: gone with the restore
        whats_new.mark(self.db(), u["vera"], self.pid, c)
        folder = os.path.join(TMP, "restored-1670")
        os.makedirs(folder)
        src, dst = sqlite3.connect(os.path.join(DATA_DIR, "sanguity.db")), sqlite3.connect(os.path.join(folder, "sanguity.db"))
        src.backup(dst)
        src.close()
        dst.close()
        with (mock.patch.object(backup, "_app_is_running", return_value=False),   # weakened: no app runs in a test
              contextlib.redirect_stdout(io.StringIO()),
              mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db"))):
            manage.run(["restore", path, "--yes"])
            con = dbm.connect()
            try:
                self.assertEqual(records.imports(con, self.pid), [a, b])
                self.assertEqual(whats_new.marker(con, u["robin"], self.pid)["import"], b)   # today's
                self.assertEqual(whats_new.new_imports(con, u["robin"], self.pid), [])
                self.assertEqual(whats_new.marker(con, u["vera"], self.pid)["import"], c)
                with dbm.transaction(con):   # what comes after the restore is new: numbered past today's highest
                    d = records.store(con, self.pid, ONE, "manual", by=u["kim"])
                self.assertGreater(d, c)
                self.assertEqual(whats_new.new_imports(con, u["robin"], self.pid), [d])
            finally:
                con.close()
        self.assertIn("news_seen", backup.ACCESS_TABLES)


# ---------------------------------------------------------------- flagged(): the results the new imports' reports flag
D, OLD, NEW = "2026-12-09T08:00:00", 3, 7
RCFG = {"birthDate": "", "sex": "", "overrides": [{"lab": "Vitamin D, 25-OH", "unit": "ng/mL", "sex": "any", "ageFrom": None,
                                                   "ageTo": None, "low": 30, "high": 100}]}
LABS = [
    {"name": "Hemoglobin", "unit": "g/L", "imp": NEW, "join": ["g/dL", 0.1], "pts": [[D, 109, 120, 155, "L", "109"]]},
    {"name": "Platelets", "unit": "K/uL", "imp": NEW, "pts": [["2026-11-01T08:00:00", 470, 150, 450, "H", "470"], [D, 455, 150, 450, "", "455"]]},
    {"name": "Platelets", "unit": "K/uL", "imp": OLD, "pts": [["2026-11-01T08:00:00", 470, 150, 450, "H", "470"]]},
    {"name": "CRP", "unit": "mg/L", "imp": NEW, "pts": [[D, 4, None, None, "A", "4"]]},
    {"name": "Ferritin", "unit": "ng/mL", "imp": NEW, "pts": [[D, 15, 15, None, "", "<15"]]},
    {"name": "Vitamin D, 25-OH", "unit": "ng/mL", "imp": NEW, "pts": [[D, 18, None, None, "", "18"]]},
    {"name": "Sodium", "unit": "mmol/L", "imp": NEW, "pts": [[D, 140, 135, 145, "", "140"]]},
    {"name": "Glucose", "unit": "mg/dL", "imp": NEW, "pts": [[D, 91, None, None, "", "91"]]},
    {"name": "Potassium", "unit": "mmol/L", "imp": OLD, "pts": [["2026-10-01T08:00:00", 5.9, 3.5, 5.1, "H", "5.9"]]},
    {"name": "WBC", "unit": "K/uL", "imp": NEW, "unlisted": {"0": 1}, "pts": [[D, 12.5, 4, 11, "H", "12.5"]]},
    {"name": "Steps", "unit": "", "imp": NEW, "watch": True, "pts": [[D, 20000, None, 10000, "H", "20000"]]},
    {"name": "TSH", "unit": "mIU/L", "imp": NEW, "pts": [["2028-12-09T08:00:00", 9, 0.4, 4.0, "H", "9"]],
     "txt": [["2028-12-09T08:00:00", "See note (fictional)"]]},
]
DATA = {"imports": {str(OLD): {"label": "Old (fictional)"}, str(NEW): {"label": "New (fictional)"}}, "events": [], "labs": LABS}
row = lambda e: (e["series"], e["value"], e["flag"], e["range"], e["source"])   # noqa: E731


class Flags(unittest.TestCase):
    def test_a_unit_named_chart_takes_its_tests_range(self):
        """(review I2, #1648) a test's results named for their unit ("Vitamin D, 25-OH (nmol/L)", units.name_apart) take
        the range set in Settings for the test in that unit, here and in the visit summary; nothing new is served."""
        named = {"name": "Vitamin D, 25-OH (nmol/L)", "unit": "nmol/L", "imp": NEW, "pts": [[D, 40, None, None, "", "40"]],
                 "unitAsk": {"test": "Vitamin D, 25-OH", "to": "ng/mL", "code": "1989-3", "chosen": None}}
        rcfg = {**RCFG, "overrides": RCFG["overrides"] + [{**RCFG["overrides"][0], "unit": "nmol/L", "low": 75, "high": 250}]}
        data = {**DATA, "labs": [named]}
        got, _ = whats_new.flagged(data, rcfg, {NEW}, T)
        self.assertEqual([row(e) for e in got], [("Vitamin D, 25-OH (nmol/L)", "40", "L", "75–250", "settings")])
        (p,) = summary._series(data, rcfg)["Vitamin D, 25-OH (nmol/L)"]["pts"]
        self.assertEqual((p["lo"], p["hi"], p["flag"], p["rs"]), (75, 250, "L", "settings"))
        self.assertNotIn("test", p, "nothing new served")

    def test_by_the_one_rule(self):
        got, ahead = whats_new.flagged(DATA, RCFG, {NEW}, T)
        self.assertEqual([row(e) for e in got], [
            ("CRP", "4", "A", "", "report"),                         # its report's A, no range
            ("Ferritin", "<15", "L", "≥ 15", "report"),             # a bound against its low: low
            ("Hemoglobin", "10.9", "L", "12–15.5", "report"),        # joined to g/dL (#1540)
            ("Platelets", "455", "H", "150–450", "report"),          # no flag printed: worked out against its range
            ("Vitamin D, 25-OH", "18", "L", "30–100", "settings")])  # no range: the one set in Settings, said so
        self.assertEqual(ahead, 2)   # TSH's result and its text, dated after today
        for e in got:
            self.assertEqual((e["imp"], e["day"]), (NEW, "2026-12-09"), e["series"])

    def test_what_isnt_listed(self):
        got, _ = whats_new.flagged(DATA, RCFG, {NEW}, T)
        names = [e["series"] for e in got]
        for name, why in (("Sodium", "in its range"), ("Glucose", "no range and none set"), ("Potassium", "an older import's"),
                          ("WBC", "on no lab day"), ("Steps", "the watch's"), ("TSH", "dated after today")):
            self.assertNotIn(name, names, why)
        self.assertEqual(names.count("Platelets"), 1, "its 2026-11-01 copy is the older import's")
        # a newer copy a "Same result" link left out of its own series: none to list
        linked = [{**s, "pts": [s["pts"][1]]} if s["name"] == "Platelets" and s["imp"] == NEW
                  else {**s, "same": {"0": [{"imp": NEW, "link": 1}]}} if s["name"] == "Platelets" else s for s in LABS]
        got, _ = whats_new.flagged({**DATA, "labs": linked}, RCFG, {NEW}, T)
        self.assertEqual([e["value"] for e in got if e["series"] == "Platelets"], ["455"])

    def test_a_joined_result_agrees_with_the_visit_summary(self):
        got, _ = whats_new.flagged(DATA, RCFG, {NEW}, T)
        hb = next(e for e in got if e["series"] == "Hemoglobin")
        ours = (hb["value"], hb["reported"], hb["range"])
        self.assertEqual((hb["unit"],) + ours, ("g/dL", "10.9", "109 g/L", "12–15.5"))
        p = summary._series(DATA, RCFG)["Hemoglobin"]["pts"][-1]   # the visit summary's: if they disagree, it's right
        self.assertEqual((summary.value_text(p), p["reported"], summary.range_words(p["lo"], p["hi"], p["edge"])), ours)

    def test_every_import_when_ids_is_none(self):
        got, _ = whats_new.flagged(DATA, RCFG, None, T)
        self.assertEqual([e["series"] for e in got],
                         ["CRP", "Ferritin", "Hemoglobin", "Platelets", "Vitamin D, 25-OH", "Platelets", "Potassium"])
        self.assertEqual((got[5]["value"], got[5]["day"], got[5]["imp"]), ("470", "2026-11-01", OLD))

    def test_two_copies_in_the_new_imports_are_listed_once(self):
        both = [{"name": "Platelets", "unit": "K/uL", "imp": i, "pts": [[D, 455, 150, 450, "", "455"]]} for i in (7, 8)]
        got, _ = whats_new.flagged({"imports": {}, "events": [], "labs": both}, RCFG, {7, 8}, T)
        self.assertEqual([(e["series"], e["imp"]) for e in got], [("Platelets", 7)])

    def test_on_a_lab_day_while_any_copy_is(self):   # (review M2) as summary._series: listed from the oldest import holding it
        k = lambda i, gone: {"name": "Potassium", "unit": "mmol/L", "imp": i, **({"unlisted": {"0": 1}} if gone else {}),   # noqa: E731
                             "pts": [[D, 6, 3.5, 5.1, "H", "6"]]}
        data = {"imports": {}, "events": [], "labs": [k(7, True), k(8, False)]}   # 7's lab event hidden by hand, 8's not
        self.assertFalse(summary._series(data, RCFG)["Potassium"]["pts"][0]["unlisted"])
        for ids in ({7, 8}, None):
            got, _ = whats_new.flagged(data, RCFG, ids, T)
            self.assertEqual([(e["series"], e["imp"]) for e in got], [("Potassium", 7)], ids)
        self.assertEqual(whats_new.flagged(data, RCFG, {8}, T)[0], [], "7 has it, and 7 isn't new")
        both = {**data, "labs": [k(7, True), k(8, True)]}   # every copy's hidden: on no lab day
        self.assertTrue(summary._series(both, RCFG)["Potassium"]["pts"][0]["unlisted"])
        self.assertEqual(whats_new.flagged(both, RCFG, {7, 8}, T)[0], [])

    def test_one_import_holding_a_result_twice_lists_it_once(self):   # (review I1) as the page and the visit summary show it
        pt = [D, 470, 150, 450, "H", "470"]
        for labs in ([{"name": "Platelets", "unit": "K/uL", "panel": panel, "imp": NEW, "pts": [pt]} for panel in ("CBC", "Other")],   # under two panels
                     [{"name": "Platelets", "unit": "K/uL", "imp": NEW, "pts": [pt, pt]}]):   # a row repeated
            data = {"imports": {}, "events": [], "labs": labs}
            for ids in ({NEW}, None):
                got, _ = whats_new.flagged(data, RCFG, ids, T)
                self.assertEqual([(e["series"], e["value"], e["imp"]) for e in got], [("Platelets", "470", NEW)], ids)
            self.assertEqual([p["v"] for p in summary._series(data, RCFG)["Platelets"]["pts"]], [470])


# ---------------------------------------------------------------- what the new imports brought; the count
DENY = ("abnormal", "normal", "concerning", "improv", "worse", "good", "bad")   # (design §6) no word of meaning


class Brought(Case):
    def two(self):
        """kim's upload, and kim's typing: the design's example, fictional."""
        up = self.store(draw("2026-12-09", [("Hemoglobin", "g/dL", 10.9, 12, 15.5, "L"), ("Platelets", "K/uL", 455, 150, 450, ""),
                                            ("Sodium", "mmol/L", 140, 135, 145, "")],
                             events=[(2, "2026-11-28", "visit", "Office visit (fictional)"), (3, "2026-12-02", "letter", "Letter (fictional)")],
                             txt=[("Comment", "Fictional note")]), "upload", job=("kim", "kim"))
        typed = self.store(draw("2026-12-10", [("Glucose", "mg/dL", 91, None, None, "")]), "manual", by="kim")
        return up, typed

    def ranges_set(self, rows):
        db = self.db()
        settings.put(db, "ranges.overrides", rows, "profile", self.pid)
        self.addCleanup(settings.put, db, "ranges.overrides", [], "profile", self.pid)

    def unread(self):
        """records.served, assemble and cached_body all refuse: nothing of the records may be read."""
        stack = contextlib.ExitStack()
        for name in ("served", "assemble", "cached_body"):
            stack.enter_context(mock.patch.object(records, name, side_effect=AssertionError("read")))   # weakened: proves no record is read
        return stack


class Summary(Brought):
    def test_what_others_imports_brought(self):
        up, typed = self.two()
        db = self.db()
        got = whats_new.news(db, self.uid["robin"], self.pid, T)
        self.assertEqual(got["since"]["import"], 0)
        self.assertIsInstance(got["since"]["at"], int)
        self.assertEqual([(i["id"], i["label"], i["origin"], i["by"], i["counts"], i["range"]) for i in got["imports"]], [
            (typed, "Typed in", "manual", "kim", {"results": 1, "kinds": {}}, {"from": "2026-12-10", "to": "2026-12-10"}),
            (up, "Sanguity data file", "upload", "kim", {"results": 4, "kinds": {"letter": 1, "visit": 1}},
             {"from": "2026-11-28", "to": "2026-12-09"})])
        self.assertEqual(got["counts"], {"results": 5, "kinds": {"letter": 1, "visit": 1}})
        self.assertEqual(got["range"], {"from": "2026-11-28", "to": "2026-12-10"})
        self.assertEqual([(f["series"], f["value"], f["flag"], f["range"], f["source"], f["imp"]) for f in got["flagged"]],
                         [("Hemoglobin", "10.9", "L", "12–15.5", "report", up), ("Platelets", "455", "H", "150–450", "report", up)])
        self.assertEqual((got["imports_more"], got["flagged_more"], got["dated_ahead"]), (0, 0, 0))
        self.assertEqual(whats_new.news(db, self.uid["kim"], self.pid, T)["imports"], [])   # kim's own

    def test_by_says_what_import_history_says(self):
        WORDS = {activity.SETUP_BUILD: "the setup build", activity.COMMAND_LINE: "the command line",
                 activity.SCHEDULED_SYNC: "a connected source"}
        db = self.db()
        ula = accounts.create(db, "ula", password="ula's fictional pass phrase")[0]
        ids = [self.store(ONE, "manual", by="kim"), self.store(ONE, "upload", job=("kim", "kim")),
               self.store(ONE, "sync", job=(None, None)), self.store(ONE, "sync", job=("kim", None)),
               self.store(ONE, "dataset"), self.store(ONE, "build")]
        gone = self.store(ONE, "upload", job=(ula, ula))
        accounts.remove(db, ula)
        ids.append(gone)
        hist = {e["id"]: e["by"] for e in history.entries(db, self.pid) if e.get("id") in ids}
        mine = {i["id"]: i["by"] for i in whats_new.summary(db, self.pid, self.uid["robin"], ids, T)["imports"]}
        self.assertEqual(mine, {i: WORDS.get(hist[i], hist[i]) for i in ids})
        self.assertEqual(mine[gone], "a removed account")
        self.assertEqual(sorted(set(mine.values()) - {"kim"}),
                         ["a connected source", "a removed account", "the command line", "the setup build"])

    def test_a_fetched_attachment_says_what_import_history_says(self):   # (review M1) news only for its document
        iid = self.store({"events": [], "details": {}, "costs": [], "labs": []}, "sync", job=("kim", None))
        db = self.db()
        db.execute("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES('fictional-attachment', ?, 'fictional.pdf', 'pdf', ?)",
                   (self.pid, iid))
        db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({"fetched": "Letter (fictional)", "counts": {"documents": 1},
                                                                          "label": "Attachment from Example Clinic (fictional), fetched"}), iid))
        got = whats_new.news(db, self.uid["robin"], self.pid, T)
        (one,) = got["imports"]
        hist = next(e for e in history.entries(db, self.pid) if e.get("id") == iid)
        self.assertEqual((one["id"], one["label"], one["counts"]), (iid, hist["label"], {"results": 0, "kinds": {}, "documents": 1}))
        self.assertEqual(one["label"], "Attachment from Example Clinic (fictional), fetched")
        self.assertEqual(got["counts"], {"results": 0, "kinds": {}, "documents": 1})

    def test_sixty_flagged_fifty_listed(self):
        self.store(draw("2026-12-09", [(f"Test {n:02} (fictional)", "U/L", 99, 1, 10, "") for n in range(1, 61)]), "sync")
        db = self.db()
        got = whats_new.news(db, self.uid["robin"], self.pid, T)
        self.assertEqual(len(got["flagged"]), whats_new.FLAGGED_MOST)
        self.assertEqual((got["flagged"][0]["series"], got["flagged"][-1]["series"]), ("Test 01 (fictional)", "Test 50 (fictional)"))
        self.assertEqual(got["flagged_more"], 10)
        self.assertEqual(whats_new.count(db, self.uid["robin"], self.pid, T), {"imports": 1, "results_flagged": 60})

    def test_twenty_imports_listed_the_rest_counted(self):
        ids = [self.store({"events": [{"id": 1, "t": f"2026-12-0{n % 9 + 1}T09:00:00", "k": "visit", "title": "Visit (fictional)"}],
                           "details": {}, "costs": [], "labs": []}, "sync") for n in range(22)]
        got = whats_new.news(self.db(), self.uid["robin"], self.pid, T)
        self.assertEqual([i["id"] for i in got["imports"]], ids[::-1][:whats_new.IMPORTS_MOST])   # newest first
        self.assertEqual(got["imports_more"], 2)
        self.assertEqual(got["counts"]["kinds"], {"visit": 22})   # the totals: every one

    def test_dated_ahead_is_counted_not_listed(self):
        self.store(draw("2028-12-09", [("TSH", "mIU/L", 9, 0.4, 4.0, "H")]), "sync")
        got = whats_new.news(self.db(), self.uid["robin"], self.pid, T)
        self.assertEqual((got["flagged"], got["dated_ahead"], got["range"], got["counts"]["results"]), ([], 1, None, 1))

    def test_one_import(self):
        _, typed = self.two()
        db, vera = self.db(), self.uid["vera"]
        got = whats_new.of_import(db, vera, self.pid, typed, T)
        self.assertEqual(got, whats_new.summary(db, self.pid, vera, [typed], T))
        self.assertNotIn("since", got)
        self.assertEqual([i["id"] for i in got["imports"]], [typed])
        o = self.store(ONE, pid=self.other)
        self.assertIsNone(whats_new.of_import(db, vera, self.pid, o, T), "another profile's")
        self.assertEqual(self.c["robin"].post(f"/api/profiles/{self.pid}/imports/{typed}/undo", headers=H).status_code, 200)
        self.assertIsNone(whats_new.of_import(db, vera, self.pid, typed, T), "undone")
        b = self.store(ONE, "build")   # any import of the profile, a rebuild's too
        self.assertEqual(whats_new.of_import(db, vera, self.pid, b, T)["imports"][0]["by"], "the setup build")

    def test_no_words_of_meaning(self):
        self.two()
        self.store(draw("2026-12-09", [("Vitamin D, 25-OH", "ng/mL", 18, None, None, "")]), "sync")
        self.ranges_set([{"lab": "Vitamin D, 25-OH", "unit": "ng/mL", "low": 30, "high": 100}])
        got = whats_new.news(self.db(), self.uid["robin"], self.pid, T)
        said = json.dumps(got).lower()
        for word in DENY:
            self.assertNotIn(word, said)
        self.assertEqual([f["source"] for f in got["flagged"] if f["series"] == "Vitamin D, 25-OH"], ["settings"])

    def test_nothing_new_reads_no_records(self):
        newest = self.store(ONE, "sync")
        db, robin = self.db(), self.uid["robin"]
        whats_new.mark(db, robin, self.pid, 10**9)
        with self.unread():
            got = whats_new.news(db, robin, self.pid, T)
            self.assertEqual(got["since"]["import"], newest)
            self.assertEqual({k: v for k, v in got.items() if k != "since"}, whats_new._empty())
            db.execute("DELETE FROM news_seen WHERE user_id=? AND profile_id=?", (robin, self.pid))
            self.assertEqual(whats_new.news(db, robin, self.pid, T), {"since": None, **whats_new._empty()})

    def test_import_days_on_the_pages_clock(self):   # (whats-new 2, #1751) each import's at, as since's
        iid = self.store(ONE, "upload", job=("kim", "kim"))
        at = self.db().execute("SELECT at FROM imports WHERE id=?", (iid,)).fetchone()[0]
        with mock.patch.object(whats_new.clock, "OFFSET", -7 * 86400):
            got = whats_new.news(self.db(), self.uid["vera"], self.pid, T)
        self.assertEqual([i["at"] for i in got["imports"]], [at - 7 * 86400])
        self.assertEqual(got["since"]["at"], 1 - 7 * 86400)   # (Case.setUp's marker: at 1)


class Count(Brought):
    def test_nothing_new_reads_nothing(self):
        self.store(ONE, "manual", by="robin")   # robin's own
        with self.unread():
            self.assertEqual(whats_new.count(self.db(), self.uid["robin"], self.pid, T), {"imports": 0, "results_flagged": 0})

    def test_kept_per_state_and_never_in_the_records_cache(self):
        records.forget()
        self.store(draw("2026-12-09", [("Hemoglobin", "g/dL", 10.9, 12, 15.5, "L"), ("Platelets", "K/uL", 455, 150, 450, "")]),
                   "upload", job=("kim", "kim"))
        db, u = self.db(), self.uid
        with mock.patch.object(records, "assemble", wraps=records.assemble) as asm:   # weakened: wraps the real one to count its calls
            for who in ("robin", "vera"):
                self.assertEqual(whats_new.count(db, u[who], self.pid, T), {"imports": 1, "results_flagged": 2}, who)
            self.assertEqual(asm.call_count, 1, "put together once for the state")
            self.assertNotIn(self.pid, records._cache)   # never the records' own cache (as household's digest)
            t = "2026-12-10T08:00:00"
            self.store({"events": [{"id": 1, "t": t, "k": "lab", "title": "Lab results"}], "details": {}, "costs": [],
                        "labs": [{"name": "Ferritin", "unit": "ng/mL", "panel": "", "n": 1, "txt": [], "pts": [[t, 15, 15, None, "", "<15"]]}]},
                       "manual", by="kim")
            self.assertEqual(whats_new.count(db, u["robin"], self.pid, T), {"imports": 2, "results_flagged": 3})
            self.assertEqual(asm.call_count, 2, "once again for the new state")
            self.assertEqual(whats_new.count(db, u["vera"], self.pid, T), {"imports": 2, "results_flagged": 3})
            self.assertEqual(asm.call_count, 2)

    def test_two_peoples_days_each_kept(self):   # (review M3) members whose days differ (time zones, near midnight) take turns
        from datetime import timedelta
        records.forget()
        self.store(draw("2026-12-09", [("Hemoglobin", "g/dL", 10.9, 12, 15.5, "L")]), "upload", job=("kim", "kim"))
        db, robin = self.db(), self.uid["robin"]
        days = [T + timedelta(days=n) for n in range(whats_new.KEPT_PER_PROFILE + 2)]
        with mock.patch.object(records, "assemble", wraps=records.assemble) as asm:   # weakened: wraps the real one to count its calls
            for day in (days[0], days[1], days[0], days[1]):
                self.assertEqual(whats_new.count(db, robin, self.pid, day), {"imports": 1, "results_flagged": 1})
            self.assertEqual(asm.call_count, 2, "once for each day, not once for each turn")
            for day in days:
                whats_new.count(db, robin, self.pid, day)
            self.assertEqual(len(whats_new._kept[self.pid]), whats_new.KEPT_PER_PROFILE, "a few kept, no more")
            self.store(ONE, "manual", by="kim")   # the records changed: what was kept of the earlier ones goes
            whats_new.count(db, robin, self.pid, days[0])
            self.assertEqual(len(whats_new._kept[self.pid]), 1)

    def test_a_range_set_in_settings_counts_again(self):
        self.store(draw("2026-12-09", [("Glucose", "mg/dL", 91, None, None, "")]), "sync")
        db, robin = self.db(), self.uid["robin"]
        self.assertEqual(whats_new.count(db, robin, self.pid, T)["results_flagged"], 0)
        rev = db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]
        self.ranges_set([{"lab": "Glucose", "unit": "mg/dL", "low": 100}])
        self.assertEqual(db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0], rev,
                         "a range set doesn't move the records' revision: the count's key has the ranges")
        self.assertEqual(whats_new.count(db, robin, self.pid, T)["results_flagged"], 1)

    def test_a_result_held_twice_by_one_import_counts_once(self):   # (review I1)
        t = "2026-12-09T08:00:00"
        pt = [t, 470, 150, 450, "H", "470"]
        self.store({"events": [{"id": 1, "t": t, "k": "lab", "title": "Lab results"}], "details": {}, "costs": [],
                    "labs": [{"name": "Platelets", "unit": "K/uL", "panel": panel, "n": 1, "txt": [], "pts": [pt]} for panel in ("CBC", "Other")]},
                   "upload", job=("kim", "kim"))
        db = self.db()
        self.assertEqual([f["series"] for f in whats_new.news(db, self.uid["robin"], self.pid, T)["flagged"]], ["Platelets"])
        self.assertEqual(whats_new.count(db, self.uid["robin"], self.pid, T), {"imports": 1, "results_flagged": 1})

    def test_count_agrees_with_news(self):
        self.two()
        self.store(draw("2026-12-08", [("CRP", "mg/L", 4, None, None, "A")]), "sync")
        db = self.db()
        for who in ("robin", "vera"):
            n = whats_new.news(db, self.uid[who], self.pid, T)
            self.assertEqual(whats_new.count(db, self.uid[who], self.pid, T),
                             {"imports": len(n["imports"]) + n["imports_more"], "results_flagged": len(n["flagged"]) + n["flagged_more"]}, who)

    def test_forgotten_with_the_records(self):
        self.two()
        whats_new.count(self.db(), self.uid["robin"], self.pid, T)
        self.assertIn(self.pid, whats_new._kept)
        records.forget(self.pid)
        self.assertNotIn(self.pid, whats_new._kept)
        whats_new.count(self.db(), self.uid["robin"], self.pid, T)
        records.forget()
        self.assertEqual(whats_new._kept, {})


# ---------------------------------------------------------------- the routes
KEYS = {"imports", "imports_more", "counts", "range", "flagged", "flagged_more", "dated_ahead"}


class Routes(Case):
    def url(self, pid=None, rest=""):
        return f"/api/profiles/{pid or self.pid}/news{rest}"

    def test_a_viewer_reads_and_marks_their_own(self):
        a = self.store(draw("2026-12-09", [("Hemoglobin", "g/dL", 10.9, 12, 15.5, "L")]), "manual", by="kim")
        r = self.c["vera"].get(self.url())
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(set(j), KEYS | {"since"})
        self.assertEqual((j["since"]["import"], [i["id"] for i in j["imports"]]), (0, [a]))
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        r = self.c["vera"].put(self.url(rest="/seen"), json={"import": a}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["since"]["import"], r.json()["imports"]), (a, []))   # replies as the GET
        self.assertEqual([i["id"] for i in self.c["robin"].get(self.url()).json()["imports"]], [a], "robin's is robin's")
        r = self.c["vera"].get(self.url(rest=f"/import/{a}"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((set(r.json()), r.json()["imports"][0]["id"]), (KEYS, a))

    def test_no_one_else_reaches_it(self):
        a = self.store(ONE, "manual", by="kim")
        o = self.store(ONE, pid=self.other)
        u = self.store(ONE, "manual", by="kim")
        self.assertEqual(self.c["robin"].post(f"/api/profiles/{self.pid}/imports/{u}/undo", headers=H).status_code, 200)
        for path, method, kw in ((self.url(), "GET", {}), (self.url(rest=f"/import/{a}"), "GET", {}),
                                 (self.url(rest="/seen"), "PUT", {"json": {"import": a}})):
            r = self.c["zed"].request(method, path, headers=H, **kw)
            self.assertEqual((r.status_code, r.json()), (404, {"detail": "No such profile."}), f"{method} {path}")
        for iid, why in ((o, "another profile's"), (u, "undone")):
            r = self.c["robin"].get(self.url(rest=f"/import/{iid}"))
            self.assertEqual((r.status_code, r.json()), (404, {"detail": whats_new.NO_IMPORT}), why)
        self.assertEqual(self.c["robin"].put(self.url(rest="/seen"), json={"import": a}).status_code, 403, "no app header")
        self.assertEqual(self.c["robin"].put(self.url(rest="/seen"), json={"import": -1}, headers=H).status_code, 422)
        self.assertEqual(client().get(self.url()).status_code, 401)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM news_seen WHERE user_id=?", (self.uid["zed"],)).fetchone()[0], 0)
        # vera's marker on robin's other profile: there's no way to it
        r = self.c["vera"].put(self.url(self.other, "/seen"), json={"import": o}, headers=H)
        self.assertEqual(r.status_code, 404)
        self.assertIsNone(whats_new.marker(self.db(), self.uid["vera"], self.other))

    def test_done_is_not_logged(self):
        a = self.store(ONE, "manual", by="kim")
        db = self.db()
        before = db.execute("SELECT COUNT(*) FROM activity WHERE profile_id=?", (self.pid,)).fetchone()[0]
        self.assertEqual(self.c["robin"].put(self.url(rest="/seen"), json={"import": a}, headers=H).status_code, 200)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM activity WHERE profile_id=?", (self.pid,)).fetchone()[0], before)

    def test_reading_with_nothing_new_reads_no_records(self):
        self.store(ONE, "manual", by="kim")
        self.assertEqual(self.c["robin"].put(self.url(rest="/seen"), json={"import": 10**9}, headers=H).status_code, 200)
        with (mock.patch.object(records, "served", side_effect=AssertionError("read")),   # weakened: proves no record is read
              mock.patch.object(records, "assemble", side_effect=AssertionError("read"))):   # weakened: proves no record is read
            r = self.c["robin"].get(self.url())
        self.assertEqual((r.status_code, r.json()["imports"]), (200, []), r.text)


class Guard(unittest.TestCase):
    EXEMPT = {("demo.py", "start")}   # the demo's visitor: no marker (Ruling 3)

    def test_every_membership_made_starts_a_marker(self):
        found, missing = set(), []
        server = os.path.join(ROOT, "server")
        for path in sorted(glob.glob(os.path.join(server, "**", "*.py"), recursive=True)):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    src = ast.get_source_segment(text, node) or ""
                    if "INTO memberships" in src:
                        where = (os.path.relpath(path, server), node.name)
                        found.add(where)
                        if where not in self.EXEMPT and "whats_new.start(" not in src:
                            missing.append(where)
        self.assertEqual(missing, [], "a membership made without whats_new.start: someone newly given access would see every import as new")
        self.assertLessEqual(self.EXEMPT, found)
        self.assertGreaterEqual(len(found), 7, sorted(found))


class Pages(unittest.TestCase):
    """(whats-new 3) where What's new's words load: every page with an import card (import-jobs.js, or drop.js, which
    loads it into the page) has ranges.js before it, for its flagged line (flaggedCount); news.js on the records page
    and Sources (Import history's What it brought) and nowhere else: never a share link's page (design §5)."""
    def scripts(self):
        out = {}
        for path in sorted(glob.glob(os.path.join(ROOT, "www", "*.html"))):
            with open(path, encoding="utf-8") as f:
                out[os.path.basename(path)] = re.findall(r'<script src="js/([^"]+)"', f.read())
        return out

    def test_every_page_with_an_import_card_reads_flags_by_the_one_rule(self):
        bad = {p: s for p, s in self.scripts().items() if ("import-jobs.js" in s or "drop.js" in s)
               and not ("ranges.js" in s and ("import-jobs.js" not in s or s.index("ranges.js") < s.index("import-jobs.js")))}
        self.assertEqual(bad, {})

    def test_news_js_on_the_records_page_and_sources_only(self):
        self.assertEqual(sorted(p for p, s in self.scripts().items() if "news.js" in s), ["index.html", "sources.html"])


NEEDS_NODE = unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
NEWS_FILES = ["dates.js", "ranges.js", "news.js"]   # news.js's words, with what they read (flaggedWords, FLAG_OF)


@NEEDS_NODE
class PageWords(unittest.TestCase):
    """(whats-new 2) the Overview card's words, news.js's pure parts, as the page says them: the imports, what they
    brought, the flagged heading, Show all; and no word of meaning in any string it has."""
    def test_the_imports_line(self):
        got = page_js("""[newsImportsLine({since: {at: 100}, imports: [{label: "Typed in", origin: "manual", by: "Sam", at: 1000},
              {label: "MyChart export", origin: "upload", by: "Sam", at: 900}], imports_more: 0}, t => "D" + t),
            newsImportsLine({since: {at: 1}, imports: [{label: "Typed in", origin: "manual", by: null, at: 5}], imports_more: 0}, t => "D" + t),
            newsImportsLine({since: {at: 1}, imports: [{label: "Epic (fictional)", origin: "sync", by: "a connected source", at: 7},
              {label: "Sanguity data file", origin: "dataset", by: "the command line", at: 6}, {label: "Lab CSV", origin: "upload", by: "a removed account", at: 4},
              {label: "Typed in", origin: "manual", by: "Sam", at: 3}], imports_more: 2}, t => "D" + t)]""", NEWS_FILES)
        self.assertEqual(got, ["2 imports since D100: Typed in (by Sam, D1000), MyChart export (uploaded by Sam, D900)",
                               "1 import since D1: Typed in (D5)",
                               "6 imports since D1: Epic (fictional) (by a connected source, D7), Sanguity data file (by the command line, D6), "
                               "Lab CSV (uploaded by a removed account, D4), and 3 more"])

    def test_the_counts_line(self):
        got = page_js("""[newsCountsLine({counts: {results: 14, kinds: {letter: 1, visit: 2}}, range: {from: "2026-11-28", to: "2026-12-09"}, dated_ahead: 0}, d => d),
            newsCountsLine({counts: {results: 1, kinds: {exercise: 1, contact: 2, ecg: 1, study: 1}, workouts: 2, documents: 1, watch_days: 3, readings: 1},
                            range: {from: "2026-12-09", to: "2026-12-09"}, dated_ahead: 1}, d => d),
            newsCountsLine({counts: {results: 0, kinds: {}, documents: 2}, range: null, dated_ahead: 0}, d => d),
            newsCountsLine({counts: {results: 0, kinds: {}}, range: null, dated_ahead: 0}, d => d)]""", NEWS_FILES)
        self.assertEqual(got, ["14 lab results, 2 visits, 1 letter · records from 2026-11-28 to 2026-12-09",
                               "1 lab result, 1 report, 3 other records, 1 attached file, 3 days of activity data, 3 workouts, "
                               "1 reading taken at home · records of 2026-12-09 · 1 result dated ahead of today",
                               "2 attached files", ""])

    def test_an_imports_card_links_readings_to_body_and_activity(self):
        """The card (and its toast) once an import is saved, as What's new: the timeline's link only for what it lists"""
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("importLinks(c)", src[src.index('{text: "Imported."}'):])
        code = src[src.index("  const ON_BODY = "):src.index("  const cap = s =>")].replace("const ON_BODY", "var ON_BODY").replace("const importLinks", "var importLinks")
        got = page_js("""[{bp_readings: 3}, {watch_days: 2, temp_readings: 1}, {glucose_readings: 4, results: 2}, {watch_days: 2, workouts: 1}, {results: 5}, {}].map(c => importLinks(c).map(l => l.join(": ")))""",
                      [], "var counted = c => Object.keys(c).map(k => ({k, n: c[k]}));" + code)
        body, line = "health: See the readings on Body and activity", "timeline: See them on the timeline"
        self.assertEqual(got, [[body], [body], [line, body], [line, body], [line], [line]])

    def test_each_link_opens_where_the_records_are(self):   # home readings aren't in the timeline: they're on Body and activity
        got = page_js("""(tabs => [[{readings: 8}, 0], [{watch_days: 3, kinds: {}}, 0], [{results: 5, kinds: {visit: 1}, readings: 2}, 1], [{results: 5}, 1], [{kinds: {letter: 1}}, 0]]
            .map(([c, flagged]) => newsLinks(c, flagged, tabs).map(l => l[1])).concat([newsLinks({readings: 8}, 0, ["timeline"])]))(["labs", "timeline", "health"])""", NEWS_FILES)
        self.assertEqual(got, [["#health"], ["#health"], ["#labs-latest", "#timeline", "#health"], ["#labs-latest", "#timeline"], ["#timeline"], []])

    def test_the_flagged_heading_says_them_as_every_view_does(self):   # ranges.js flaggedWords (#819)
        got = page_js('[newsFlagHead(["L"]), newsFlagHead(["H", "L"]), newsFlagHead(["H", "A", "L", "L"]), newsFlagHead(["A"]), '
                      'newsFlagHead(["H"], 60), newsMoreLine(1), newsMoreLine(12), newsAllWords(4, false), newsAllWords(4, true)]', NEWS_FILES)
        self.assertEqual(got, ["1 result outside its reference range", "2 results outside their reference range",
                               "4 results outside their reference range or flagged on their report",
                               "1 result outside its reference range or flagged on its report",
                               "61 results outside their reference range or flagged on their report",   # (those past the list said as a ◆ too, #819)
                               "1 more isn't listed here.", "12 more aren't listed here.", "Show all 4", "Show the first 3"])

    def test_a_count_of_flagged_results_in_a_sentence(self):   # (whats-new 3) ranges.js flaggedCount: the import card's line and a typed-in save's
        got = page_js('[flaggedCount(["L"], 0, true), flaggedCount(["H", "L"], 0, true), flaggedCount(["H", "A", "L"], 0, true), '
                      'flaggedCount(["A"], 0, true), flaggedCount(["H"], 60, true), flaggedCount(["H", "L"]), newsFlagHead(["H", "L"])]', NEWS_FILES)
        self.assertEqual(got, ["1 result is outside its reference range", "2 results are outside their reference range",
                               "3 results are outside their reference range or flagged on their report",
                               "1 result is outside its reference range or flagged on its report",
                               "61 results are outside their reference range or flagged on their report",   # (past the list: said as a ◆ too, #819)
                               "2 results outside their reference range", "2 results outside their reference range"])

    def test_a_count_of_a_thousand_or_more_is_grouped(self):   # (whats-new 3 review M1) as the card's other counts say them ("12,345")
        got = page_js('[flaggedCount(["H"], 1499, true), newsFlagHead(["L"], 1499), newsMoreLine(1500)]', NEWS_FILES)
        self.assertEqual(got, ["1,500 results are outside their reference range or flagged on their report",
                               "1,500 results outside their reference range or flagged on their report", "1,500 more aren't listed here."])

    def test_no_word_of_meaning_in_the_card(self):   # (design §6) every string news.js has, its About words among them
        with open(os.path.join(ROOT, "www", "js", "news.js"), encoding="utf-8") as f:
            said = " ".join(a or b for a, b in re.findall(r'"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\]|\\.)*)`', f.read())).lower()
        self.assertTrue(said)
        self.assertEqual([w for w in DENY if w in said], [])
        self.assertIn("These are the flags each report printed or its range gives. Sanguity doesn't say what they mean.",
                      page_js("NEWS_ABOUT", NEWS_FILES))


class WordFlags(unittest.TestCase):
    """A result given in words that its own report flags is news too, in its words with its flag; one it doesn't flag never is."""
    def test_flagged_words_are_listed_once(self):
        lab = lambda imp, **kw: {"name": "C. difficile toxin", "unit": "", "imp": imp, "pts": [], "txt": [[D, "Detected"]],   # noqa: E731
                                 "txtFlags": {"0": {"flag": "A", "range": "Not detected"}}, **kw}
        plain = {"name": "Culture", "unit": "", "imp": NEW, "pts": [], "txt": [[D, "Detected"]]}
        got = lambda *labs: whats_new.flagged({**DATA, "labs": list(labs)}, RCFG, {NEW}, T)[0]   # noqa: E731
        (e,) = got(lab(NEW), lab(NEW), plain)
        self.assertEqual((*row(e), e["unit"], e["v"], e["day"], e["words"]), ("C. difficile toxin", "Detected", "A", "Not detected", "report", "", None, "2026-12-09", True))
        self.assertEqual(got(lab(OLD), lab(NEW)), [], "an older import has it")
        self.assertEqual(got(lab(NEW, unlisted={"t0": 1})), [], "on no lab day")
        self.assertEqual(got(lab(NEW, txt=[["2028-12-09T08:00:00", "Detected"]])), [], "dated ahead")


if __name__ == "__main__":
    unittest.main(verbosity=2)
