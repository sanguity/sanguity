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

from server import accounts, backup, config, db as dbm, manage, main, profiles as prof, records, summary, uploads, watch_store, whats_new   # noqa: E402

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


class Case(unittest.TestCase):
    """robin owns pid and other; kim (editor) and vera (viewer) share pid; zed is no one's. Each test starts with no
    import, and every member's marker at 0."""
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin Example (fictional)", owner_id=cls.uid["robin"])
        cls.other = prof.create_profile(db, "Robin's other (fictional)", owner_id=cls.uid["robin"])
        db.close()
        cls.c = {}
        for n in PW:
            c = client()
            assert c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
            cls.c[n] = c
        for n, role in (("kim", "editor"), ("vera", "viewer")):
            r = cls.c["robin"].put(f"/api/profiles/{cls.pid}/members", json={"username": n, "role": role}, headers=H)
            assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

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
                if job is not None:
                    made, saved = (self.uid[n] if n else None for n in job)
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

    def test_an_import_of_nothing_isnt_news(self):
        upcoming = {"events": [], "details": {}, "costs": [], "labs": [],
                    "upcoming": [{"t": "2027-01-14T10:00:00", "title": "Checkup (fictional)"}]}
        self.store(upcoming, "manual", by="kim")
        self.assertEqual(self.new("robin"), [])
        w = self.store({"events": [], "details": {}, "costs": [], "labs": []}, "sync")
        self.assertEqual(self.new("robin"), [])
        with mock.patch.object(watch_store, "has_import", side_effect=lambda pid, iid: iid == w):   # it brought watch data
            self.assertEqual(self.new("robin"), [w])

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
        with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
