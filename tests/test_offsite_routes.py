#!/usr/bin/env python3
"""Off-site copies' routes and page (#156, slice 4; server/routes_offsite.py, www/js/admin-offsite.js), against a fake S3
(tests/fakes3.py) on 127.0.0.1 only: how they stand, Test connection, where copies go and how long they're kept, the
recovery phrase, the runs an admin asks for, who may do each, and that no sign-in or phrase comes back after it's set.
Fictional keys and fictional data only.

  python3 tests/test_offsite_routes.py
"""
import base64, contextlib, glob, io, json, logging, os, shutil, sys, tempfile, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-offsite-routes-test-")
DATA, FOLDER = os.path.join(TMP, "data"), os.path.join(TMP, "backups")
STORE = os.path.join(TMP, "watch")
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(DATA, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(STORE, "public", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_WATCH_STORE=STORE, SANGUITY_WATCH_KEYS=os.path.join(STORE, "keys", "receiver-secrets.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), SANGUITY_BACKUPS=FOLDER)
for d in ("records", "keys", "watch/public", "watch/keys", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from fastapi.testclient import TestClient   # noqa: E402

from server import (accounts, activity, backup, config, crypto, db as dbm, main, offsite, offsite_jobs, offsite_s3,   # noqa: E402
                    profiles as prof, route_policy, routes_offsite, settings, updater)
from tests import fakes3, netguard   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"ada": "granite willow ember compass", "robin": "harbour lantern pebble crow", "eddie": "seventeen quiet orange kites",
      "vera": "maple tunnel brisk saddle", "kim": "willow kettle amber stone", "ben": "lantern harbour copper drift"}
UID, C = {}, {}
SIGN_IN = {"access_key_id": fakes3.ACCESS_KEY_ID, "secret": fakes3.SECRET}
OFFSITE_KEYS = [k for k in settings.SETTINGS if k.startswith("offsite.")]
DEFAULTS = {"kind": "off", "endpoint": "", "region": "", "bucket": "", "prefix": "sanguity", "addressing": "path",
            "send": "every", "keep_daily": 7, "keep_weekly": 4, "keep_monthly": 12, "deletes": "sanguity", "lock_days": 0,
            "check": "monthly", "limit_kbps": 0, "escrow": True}


def client():
    return TestClient(main.app, base_url="http://testserver")


def setUpModule():
    netguard.install()
    global CLIENT
    CLIENT = client().__enter__()   # lifespan: the database, the key, the threads
    offsite_jobs.stop()   # each test runs what it asks for itself (offsite_jobs.run), as the thread would
    offsite_jobs._stop.clear()
    db = dbm.connect()
    try:
        for n, pw in PW.items():
            UID[n] = accounts.create(db, n, password=pw, is_admin=n in ("ada", "ben"))[0]
        pid = prof.create_profile(db, "Robin (fictional)", owner_id=UID["robin"])
        for who, role in (("eddie", "editor"), ("vera", "viewer")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (UID[who], pid, role))
    finally:
        db.close()
    for n in PW:
        C[n] = login(n)
    db = dbm.connect()   # the admin's own second factor (admin actions need one once there are other accounts); ben has none
    db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc("JBSWY3DPEHPK3PXP"), UID["ada"]))
    db.close()


def tearDownModule():
    CLIENT.__exit__(None, None, None)
    netguard.uninstall()
    netguard.check()
    shutil.rmtree(TMP, ignore_errors=True)


def login(name):
    c = client()
    r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
    assert r.status_code == 200, r.text
    return c


def noted(db, action):
    """(actor, detail) of each activity entry of action, oldest first."""
    return [(r["actor"], json.loads(crypto.dec(r["detail"])) if r["detail"] else None)
            for r in db.execute("SELECT actor, detail FROM activity WHERE action=? ORDER BY id", (action,))]


class Base(unittest.TestCase):
    """A fresh fake S3, the install's off-site state as new, ada's sign-in fresh, an empty backups folder."""

    def setUp(self):
        self.fake = fakes3.FakeS3()
        self.fake.start()
        self.addCleanup(self.fake.stop)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        settings.clear(self.db, OFFSITE_KEYS, "install")
        for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.KEYS_META, offsite.UID_META, offsite.LOCK_META):
            dbm.meta_set(self.db, k, None)
        for t in ("offsite_copies", "offsite_runs", "outside_contacts"):
            self.db.execute(f"DELETE FROM {t}")
        self.db.execute("DELETE FROM activity WHERE action LIKE 'offsite.%' OR action='outside'")
        settings.forget_saved()
        offsite_jobs._TESTED.clear()
        offsite_jobs._params.clear()
        routes_offsite._PENDING.clear()
        for p in glob.glob(os.path.join(FOLDER, "*")) + glob.glob(os.path.join(FOLDER, ".*")):
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        self.fresh()
        self.ada = C["ada"]

    def fresh(self, user="ada"):
        self.db.execute("UPDATE sessions SET verified_at=? WHERE user_id=?", (dbm.now(), UID[user]))

    def stale(self, user="ada"):
        self.db.execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (UID[user],))

    def place(self, **over):
        return {"kind": "s3", "endpoint": self.fake.url, "region": fakes3.REGION, "bucket": fakes3.BUCKET,
                "prefix": "sanguity", "addressing": "path", **SIGN_IN, **over}

    def try_place(self, **over):
        r = self.ada.post("/api/offsite/test", json=self.place(**over), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def phrase(self, c=None):
        """A phrase made and confirmed through the routes: its words."""
        c = c or self.ada
        r = c.post("/api/offsite/phrase", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        a, b = got["positions"]
        r = c.post("/api/offsite/phrase/confirm", json={"w1": got["words"][a - 1], "w2": got["words"][b - 1], "saved": True},
                   headers=H)
        self.assertIn(r.status_code, (200, 202), r.text)
        return got["words"], r

    def set_up(self, **over):
        """Off-site copies set up through the routes, as the dialog does: tested, a phrase confirmed, then saved."""
        self.try_place()
        words, _ = self.phrase()
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": True, **over}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return words, r.json()

    def backups(self, *stamps):
        out = []
        for stamp in stamps:
            name = f"sanguity-backup-{stamp}.tar.gz"
            backup.create(FOLDER, name=name)
            out.append(name)
        return out

    def run_all(self):
        """Run what was asked for, as the thread would; then the rows."""
        offsite_jobs.run_queued()
        return [dict(r) for r in self.db.execute("SELECT * FROM offsite_runs ORDER BY id")]

    def run_row(self, rid):
        return dict(self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())


STAMP = time.strftime("%Y%m%d", time.localtime(time.time() - 86400)) + "-030000"   # a backup made yesterday
STAMP2 = time.strftime("%Y%m%d", time.localtime(time.time() - 2 * 86400)) + "-030000"


class Reading(Base):
    """GET /api/offsite: the settings by the page's names, never the sign-in or the phrase."""

    def test_off(self):
        r = self.ada.get("/api/offsite")
        self.assertEqual(r.status_code, 200, r.text)
        v = r.json()
        self.assertEqual(v["settings"], DEFAULTS)
        self.assertEqual((v["has_secret"], v["has_phrase"], v["paused"], v["late"], v["copies"]), (False, False, False, False, []))
        self.assertEqual(v["status"], {"kind": "off", "state": "off", "warnings": []})
        self.assertEqual(v["key"]["file"], config.KEY_FILE)
        self.assertIn("where", v["key"])

    def test_set_up_says_nothing_secret(self):
        self.backups(STAMP)
        words, _ = self.set_up()
        self.run_all()
        r = self.ada.get("/api/offsite")
        v = r.json()
        self.assertEqual((v["has_secret"], v["has_phrase"], v["settings"]["kind"], v["status"]["state"]), (True, True, "s3", "ok"))
        self.assertEqual([c["name"] for c in v["copies"]], [f"sanguity-backup-{STAMP}.tar.gz"])
        for secret in (fakes3.SECRET, fakes3.ACCESS_KEY_ID, " ".join(words)):
            self.assertNotIn(secret, r.text)
        for w in words:
            self.assertNotRegex(r.text, rf"\b{w}\b")
        self.assertNotIn("writer", r.text)
        self.assertNotIn("damaged", r.text.lower())


class TestConnection(Base):
    """POST /api/offsite/test: the steps, noted; a kept secret only at its own place (R5)."""

    def test_the_steps(self):
        got = self.try_place()
        self.assertEqual([(s["step"], s["ok"]) for s in got["steps"]],
                         [("write", True), ("list", True), ("read", True), ("delete", True), ("lock", True)])
        self.assertTrue(got["ok"])
        self.assertEqual(noted(self.db, "offsite.test"), [("ada", {"host": self.fake.host, "ok": True})])
        self.assertEqual(settings.stored(self.db, "install").keys() & set(OFFSITE_KEYS), set(), "nothing saved")

    def test_a_wrong_secret_fails_and_isn_t_said(self):
        r = self.ada.post("/api/offsite/test", json=self.place(secret="zq7WrongFictionalSecretTypedHere"), headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["ok"], r.json()["steps"][0]["said"]), (False, offsite_s3.S3Error.WRONG_SECRET))
        self.assertNotIn("zq7WrongFictionalSecretTypedHere", r.text)

    def test_the_kept_secret_only_for_its_place(self):
        self.set_up()
        got = self.try_place(access_key_id="", secret="")
        self.assertTrue(got["ok"], got)
        for other in ({"bucket": "another-bucket"}, {"endpoint": "http://127.0.0.1:9"}, {"region": "us-east-1"},
                      {"addressing": "virtual"}):
            r = self.ada.post("/api/offsite/test", json=self.place(access_key_id=None, secret=None, **other), headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]),
                             (400, "Type the secret key again: a kept one is only used with the address it was kept for."), other)

    def test_bad_values(self):
        for body, said in (({"endpoint": "ftp://zq7-typed-value"}, settings.OFFSITE_ADDRESS),
                           ({"kind": "sftp"}, offsite_jobs.Refused.NOT_YET),
                           ({"secret": None}, offsite_s3.S3Error.NO_SIGN_IN),
                           ({"secret": "zq7 has a space"}, offsite.BAD_SIGN_IN),
                           ({"secret": ["zq7-not-a-string"]}, offsite.BAD_SIGN_IN)):
            r = self.ada.post("/api/offsite/test", json=self.place(**body), headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (400, said), body)
            self.assertNotIn("zq7", r.text)
        r = self.ada.post("/api/offsite/test", json={**self.place(), "zq7": 1}, headers=H)
        self.assertEqual(r.status_code, 422, "nothing but the fields it takes")
        self.assertEqual(self.fake.requests, [])


class Configure(Base):
    """PUT /api/offsite: a new place only after a passing test; a phrase or the key file's tick; the fresh check after
    the cheap ones; saved through settings.put with the sign-in sealed; noted without the bucket; the newest sent."""

    def test_untested_is_refused(self):
        self.phrase()
        r = self.ada.put("/api/offsite", json=self.place(), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NOT_TESTED))
        self.try_place()
        r = self.ada.put("/api/offsite", json=self.place(bucket="another-bucket"), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NOT_TESTED), "another place")
        r = self.ada.put("/api/offsite", json=self.place(secret="zq7AnotherFictionalSecret"), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NOT_TESTED), "another secret")
        self.assertEqual(settings.stored(self.db, "install").keys() & set(OFFSITE_KEYS), set())

    def test_escrow_needs_a_phrase_or_the_tick(self):
        self.try_place()
        r = self.ada.put("/api/offsite", json=self.place(), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NEED_PHRASE))
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": False}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, routes_offsite.KEY_FILE_TICK))
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["settings"]["escrow"], False)

    def test_stale_is_asked_to_confirm_and_nothing_is_saved(self):
        self.try_place()
        self.phrase()
        self.stale()
        r = self.ada.put("/api/offsite", json=self.place(), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.assertEqual(settings.stored(self.db, "install").keys() & set(OFFSITE_KEYS), set())
        self.assertIsNone(dbm.meta_get(self.db, offsite.SECRET_META))
        self.assertEqual(noted(self.db, "offsite.configure"), [])

    def test_saved(self):
        a, = self.backups(STAMP)
        self.try_place()
        self.phrase()
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": True, "keep_daily": 3, "check": "weekly"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        v = r.json()
        self.assertEqual(v["settings"], {**DEFAULTS, "kind": "s3", "endpoint": self.fake.url, "region": fakes3.REGION,
                                         "bucket": fakes3.BUCKET, "keep_daily": 3, "check": "weekly"})
        self.assertEqual(self.db.execute("SELECT DISTINCT changed_by FROM settings WHERE key LIKE 'offsite.%'").fetchall()[0][0],
                         UID["ada"], "through settings.put, by the admin")
        self.assertEqual(offsite.storage_secret(self.db), SIGN_IN)
        (actor, detail), = noted(self.db, "offsite.configure")
        self.assertEqual((actor, detail["kind"], detail["host"], detail["first"]), ("ada", "s3", self.fake.host, True))
        self.assertIn("bucket", detail["changed"])
        self.assertIn("sign_in", detail["changed"])
        self.assertNotIn(fakes3.BUCKET, json.dumps(detail))
        self.assertIsNotNone(v["id"])
        self.assertEqual((self.run_row(v["id"])["kind"], self.run_row(v["id"])["state"]), ("upload", "queued"))
        self.run_all()
        self.assertIn(f"sanguity/{a}.sge", self.fake.keys())
        r = self.ada.put("/api/offsite", json={**self.place(access_key_id="", secret=""), "escrow": True}, headers=H)
        self.assertEqual(r.status_code, 200, "the same place, the kept sign-in: no test needed")
        self.assertIsNone(r.json()["id"], "nothing new to send")
        self.assertEqual(noted(self.db, "offsite.configure")[-1][1]["first"], False)

    def test_refusals(self):
        self.try_place()
        self.phrase()
        r = self.ada.put("/api/offsite", json=self.place(kind="sftp"), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, offsite_jobs.Refused.NOT_YET))
        r = self.ada.put("/api/offsite", json=self.place(endpoint="https://zq7-typed-value.example/with/a/folder?x=1"), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, settings.OFFSITE_ADDRESS))
        self.assertNotIn("zq7", r.text)
        r = self.ada.put("/api/offsite", json={**self.place(), "keep_daily": 9999}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("9999", r.text)
        r = self.ada.put("/api/offsite", json={**self.place(), "zq7": True}, headers=H)
        self.assertEqual(r.status_code, 422)
        r = self.ada.put("/api/offsite", json=self.place(endpoint="https://" + "a" * 300), headers=H)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(settings.stored(self.db, "install").keys() & set(OFFSITE_KEYS), set())


class Policy(Base):
    """PUT /api/offsite/policy: a no-op is the view; keeping fewer (counts or the lock lowered, checks off, Sanguity
    deleting instead of the storage) needs the fresh check; noted with the names changed."""

    def test_policy(self):
        self.set_up()
        n = len(noted(self.db, "offsite.policy"))
        self.stale()
        r = self.ada.put("/api/offsite/policy", json={"keep_daily": 7, "check": "monthly"}, headers=H)
        self.assertEqual(r.status_code, 200, "nothing changed")
        self.assertEqual(len(noted(self.db, "offsite.policy")), n)
        r = self.ada.put("/api/offsite/policy", json={"keep_daily": 10, "send": "daily", "limit_kbps": 500}, headers=H)
        self.assertEqual(r.status_code, 200, "more kept: no fresh check")
        self.assertEqual(noted(self.db, "offsite.policy")[-1], ("ada", {"changed": ["keep_daily", "limit_kbps", "send"]}))
        self.ada.put("/api/offsite/policy", json={"deletes": "storage", "lock_days": 5}, headers=H)
        for fewer in ({"keep_daily": 9}, {"keep_weekly": 1}, {"keep_monthly": 0}, {"check": "off"},
                      {"deletes": "sanguity"}, {"lock_days": 4}):
            r = self.ada.put("/api/offsite/policy", json=fewer, headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"), fewer)
        self.fresh()
        r = self.ada.put("/api/offsite/policy", json={"check": "off"}, headers=H)
        self.assertEqual((r.status_code, r.json()["settings"]["check"]), (200, "off"))
        r = self.ada.put("/api/offsite/policy", json={"send": "hourly"}, headers=H)
        self.assertEqual(r.status_code, 400)

    def test_off_is_refused(self):
        r = self.ada.put("/api/offsite/policy", json={"keep_daily": 10}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, offsite_jobs.Refused.OFF))


if __name__ == "__main__":
    unittest.main()
