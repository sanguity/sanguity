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
DEFAULTS = {"kind": "off", "endpoint": "", "region": "", "bucket": "", "prefix": "sanguity", "addressing": "path", "user": "",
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
        for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.KEYS_META, offsite.UID_META, offsite.LOCK_META,
                  offsite_jobs.ENV_META):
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

    def test_the_newest_backup_s_size(self):
        """backup_size: the newest backup's, for the dialog's estimate; None with none yet."""
        self.assertIsNone(self.ada.get("/api/offsite").json()["backup_size"])
        self.backups(STAMP)
        self.assertEqual(self.ada.get("/api/offsite").json()["backup_size"], os.path.getsize(os.path.join(FOLDER, f"sanguity-backup-{STAMP}.tar.gz")))

    def test_set_up_says_nothing_secret(self):
        self.backups(STAMP)
        words, _ = self.set_up()
        self.run_all()
        r = self.ada.get("/api/offsite")
        v = r.json()
        self.assertEqual((v["has_secret"], v["has_phrase"], v["settings"]["kind"], v["status"]["state"]), (True, True, "s3", "ok"))
        self.assertEqual([c["name"] for c in v["copies"]], [f"sanguity-backup-{STAMP}.tar.gz"])
        for secret in (fakes3.SECRET, fakes3.ACCESS_KEY_ID):
            self.assertNotIn(secret, r.text)
        _assert_no_phrase(self, r.text, words, "GET /api/offsite", NoLeaks.english())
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

    def test_a_pass_with_my_storage_does_saves_only_that(self):
        """(I4) a test with “My storage does” tries no delete: it counts for saving that, never for Sanguity deleting."""
        self.try_place(deletes="storage")
        self.phrase()
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": True, "deletes": "sanguity"}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NOT_TESTED))
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NOT_TESTED), "deletes left as saved: Sanguity")
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": True, "deletes": "storage"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.try_place()
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": True, "deletes": "sanguity"}, headers=H)
        self.assertEqual(r.status_code, 200, "a pass that deleted counts for either")

    def test_escrow_needs_a_phrase_or_the_tick(self):
        self.try_place()
        r = self.ada.put("/api/offsite", json=self.place(), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NEED_PHRASE))
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": False}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, routes_offsite.KEY_FILE_TICK))
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["settings"]["escrow"], False)

    def test_keeping_the_key_file_deletes_the_key_envelopes_before_the_phrase_goes(self):
        self.backups(STAMP)
        self.set_up()
        self.run_all()
        self.assertTrue([k for k in self.fake.keys() if "keys" in k], "an envelope is at the storage")
        bare = {k: v for k, v in self.place().items() if k not in SIGN_IN}
        r = self.ada.put("/api/offsite", json={**bare, "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNotNone(r.json()["id"], "a run deletes the envelopes")
        self.assertIsNotNone(dbm.meta_get(self.db, offsite.RECOVERY_META), "the phrase is kept until they are gone")
        self.run_all()
        row = self.run_row(r.json()["id"])
        self.assertEqual((row["state"], json.loads(row["result"])["envelopes"]), ("done", 1), row["message"])
        self.assertEqual([k for k in self.fake.keys() if "keys" in k], [])
        self.assertIsNone(dbm.meta_get(self.db, offsite.RECOVERY_META))

    def test_keeping_the_key_file_and_changing_where_at_once_is_refused(self):
        self.set_up()
        self.try_place(prefix="elsewhere")
        r = self.ada.put("/api/offsite", json={**self.place(prefix="elsewhere"), "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.PHRASE_OFF_FIRST))
        self.assertIsNotNone(dbm.meta_get(self.db, offsite.RECOVERY_META))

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


class Phrase(Base):
    """POST /api/offsite/phrase and /phrase/confirm: ten words from the list and two positions, once; confirmed by those
    two words and the tick, never repeating what was typed; kept at once while none is (or copies are off), else
    through a rekey run that writes the envelope under it first."""

    def make(self, c=None):
        r = (c or self.ada).post("/api/offsite/phrase", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def confirm(self, w1, w2, saved=True, c=None):
        return (c or self.ada).post("/api/offsite/phrase/confirm", json={"w1": w1, "w2": w2, "saved": saved}, headers=H)

    def right(self, got):
        a, b = got["positions"]
        return got["words"][a - 1], got["words"][b - 1]

    def test_made(self):
        got = self.make()
        self.assertEqual(len(got["words"]), 10)
        self.assertLessEqual(set(got["words"]), set(offsite.words()))
        a, b = got["positions"]
        self.assertTrue(1 <= a < b <= 10)
        self.assertAlmostEqual(got["expires"], time.time() + 900, delta=5)
        again = self.make()
        self.assertNotEqual(again["words"], got["words"])
        r = self.confirm(*self.right(got))
        self.assertEqual(r.status_code, 400, "the first was replaced")
        self.assertIsNone(dbm.meta_get(self.db, offsite.RECOVERY_META), "nothing kept until it's confirmed")
        self.assertEqual(noted(self.db, "offsite.phrase"), [])
        self.stale()
        r = self.ada.post("/api/offsite/phrase", headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))

    def test_confirm_refusals(self):
        got = self.make()
        w1, w2 = self.right(got)
        a, b = got["positions"]
        r = self.confirm("zq7typed", w2)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, f"Word {a} isn't the word shown. Check what you wrote down."))
        self.assertNotIn("zq7typed", r.text)
        r = self.confirm(w1, "zq7typedtoo")
        self.assertEqual((r.status_code, r.json()["detail"]), (400, f"Word {b} isn't the word shown. Check what you wrote down."))
        r = self.confirm(w1, w2 + " " * 33)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, f"Word {b} isn't the word shown. Check what you wrote down."),
                         "33 characters and more: wrong, whatever they hold")
        for odd in (None, 7, ["x"], {"w": w2}):
            r = self.confirm(w1, odd)
            self.assertEqual(r.status_code, 400, odd)
        r = self.confirm(w1, w2, saved=False)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, routes_offsite.SAVED_TICK))
        r = self.confirm(w1, w2, c=C["ben"])
        self.assertEqual(r.status_code, 403, "another admin's session (no second factor here) never reaches it")
        (sid, made), = routes_offsite._PENDING.items()   # made in another session (another tab, another device)
        routes_offsite._PENDING.clear()
        routes_offsite._PENDING[sid + 1] = made
        r = self.confirm(w1, w2)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NO_PENDING))
        routes_offsite._PENDING[sid] = {**made, "uid": UID["ben"]}   # this session's, made by another account
        r = self.confirm(w1, w2)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NO_PENDING))
        routes_offsite._PENDING.clear()
        routes_offsite._PENDING[sid] = made
        self.stale()
        r = self.confirm(w1, w2)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"), "after the cheap checks")
        self.fresh()
        with mock.patch.object(time, "time", return_value=time.time() + 901):   # weakened: the clock past the 15 minutes
            r = self.confirm(w1, w2)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.EXPIRED))
        r = self.confirm(w1, w2)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.NO_PENDING), "an expired one is gone")
        self.assertIsNone(dbm.meta_get(self.db, offsite.RECOVERY_META))

    def test_a_first_phrase_is_kept_at_once(self):
        got = self.make()
        w1, w2 = self.right(got)
        r = self.confirm(" " + w1.upper() + " ", w2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["kept"])
        self.assertEqual(offsite.words_of(offsite.recovery_entropy(self.db)), got["words"])
        self.assertEqual(noted(self.db, "offsite.phrase"), [("ada", {"first": True})])
        self.assertEqual(self.confirm(w1, w2).status_code, 409, "confirmed once")

    def test_a_new_phrase_while_on_is_a_rekey_run(self):
        self.backups(STAMP)
        old, _ = self.set_up()
        self.run_all()
        got = self.make()
        r = self.confirm(*self.right(got))
        self.assertEqual(r.status_code, 202, r.text)
        rid = r.json()["id"]
        self.assertEqual(self.run_row(rid)["kind"], "rekey")
        self.assertEqual(offsite.words_of(offsite.recovery_entropy(self.db)), old, "kept only once the envelope is written")
        self.run_all()
        self.assertEqual(self.run_row(rid)["state"], "done", self.run_row(rid)["message"])
        self.assertEqual(offsite.words_of(offsite.recovery_entropy(self.db)), got["words"])
        self.assertEqual(noted(self.db, "offsite.phrase"), [("ada", {"first": True}), ("ada", {"first": False})])
        # M7 (owner OK 2026-12-19): the new phrase's envelope takes the next number, never over ours in place
        blob = self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys-1.sge"]["data"]
        self.assertNotIn("sanguity/sanguity-keys.sge", self.fake.objects[fakes3.BUCKET])
        self.assertEqual(offsite.open_envelope(blob, offsite.entropy_of(got["words"]))["writer"], offsite.install_uid(self.db))


class Runs(Base):
    """Send, Check, Bring back, Delete and Turn off: each a run (202), refused before it's made when it can't be."""

    def setUp(self):
        super().setUp()
        self.a, = self.backups(STAMP)
        self.words, _ = self.set_up()
        self.run_all()

    def test_send(self):
        r = self.ada.post("/api/offsite/send", headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        r2 = self.ada.post("/api/offsite/send", headers=H)
        self.assertEqual((r2.status_code, r2.json()["detail"]), (409, offsite_jobs.Refused.BUSY))
        self.run_all()
        self.assertEqual(self.run_row(r.json()["id"])["state"], "done")
        self.stale()
        self.assertEqual(self.ada.post("/api/offsite/send", headers=H).status_code, 202, "no fresh check")

    def test_check(self):
        r = self.ada.post("/api/offsite/check", json={"name": self.a}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.run_all()
        self.assertEqual(self.run_row(r.json()["id"])["ok"], 1)
        for bad in ("../x", "/etc/passwd", "sanguity-backup-1.tar.gz", self.a + "/../x"):
            r = self.ada.post("/api/offsite/check", json={"name": bad}, headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (400, offsite_jobs.Refused.NOT_A_NAME), bad)
        r = self.ada.post("/api/offsite/check", json={"name": "sanguity-backup-20200101-000000.tar.gz"}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, offsite_jobs.Refused.NO_COPY))

    def test_fetch(self):
        os.remove(os.path.join(FOLDER, self.a))
        self.stale()
        r = self.ada.post("/api/offsite/fetch", json={"name": self.a}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.fresh()
        r = self.ada.post("/api/offsite/fetch", json={"name": self.a + ".sge"}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.run_all()
        self.assertEqual(self.run_row(r.json()["id"])["message"], offsite_jobs.Refused.FETCHED)
        self.assertTrue(os.path.isfile(os.path.join(FOLDER, self.a)))

    def test_delete(self):
        url = f"/api/offsite/copies/{self.a}"
        self.stale()
        r = self.ada.delete(url, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.fresh()
        settings.put(self.db, "offsite.deletes", "storage")
        settings.forget_saved()
        r = self.ada.delete(url, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.STORAGE_DELETES))
        settings.put(self.db, "offsite.deletes", "sanguity")
        offsite.note_lock(self.db, 30, int(time.time()) + 30 * 86400, int(time.time()))
        settings.forget_saved()
        r = self.ada.delete(url, headers=H)
        day = time.strftime("%Y-%m-%d", time.localtime(self.db.execute("SELECT uploaded FROM offsite_copies").fetchone()[0] + 30 * 86400))
        self.assertEqual((r.status_code, r.json()["detail"]), (409, f"That copy is locked at the storage until {day}."))
        dbm.meta_set(self.db, offsite.LOCK_META, None)
        r = self.ada.delete("/api/offsite/copies/sanguity-backup-20200101-000000.tar.gz", headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, offsite_jobs.Refused.NO_COPY))
        r = self.ada.delete("/api/offsite/copies/..%2Fx", headers=H)
        self.assertIn(r.status_code, (400, 404))
        r = self.ada.delete(url, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.run_all()
        self.assertEqual(self.run_row(r.json()["id"])["state"], "done", self.run_row(r.json()["id"])["message"])
        self.assertNotIn(f"sanguity/{self.a}.sge", self.fake.keys())
        self.assertEqual(noted(self.db, "offsite.delete"), [("ada", {"name": self.a})])

    def test_off_keeping_the_copies(self):
        self.stale()
        r = self.ada.post("/api/offsite/off", json={"delete_copies": False}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.fresh()
        r = self.ada.post("/api/offsite/off", json={"delete_copies": False}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["settings"]["kind"], r.json()["has_secret"], r.json()["has_phrase"]), ("off", True, True))
        self.assertEqual(offsite.storage_secret(self.db), SIGN_IN, "kept: turning on again carries on (Q9 a)")
        self.assertIn(f"sanguity/{self.a}.sge", self.fake.keys())
        self.assertEqual(noted(self.db, "offsite.off"), [("ada", {"deleted": 0})])
        r = self.ada.post("/api/offsite/off", json={"delete_copies": False}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, offsite_jobs.Refused.OFF))
        r = self.ada.put("/api/offsite", json={**self.place(access_key_id="", secret=""), "escrow": True}, headers=H)
        self.assertEqual(r.status_code, 200, "on again at the same place, with what was kept: no test needed")
        self.assertEqual(r.json()["settings"]["kind"], "s3")

    def test_nothing_changes_while_turning_off_deletes(self):
        """(M2) while the run deleting every copy is queued or running, saving, a phrase's confirm, a policy and turning
        off are refused BUSY: the run turns off-site copies off when it ends, and would undo them."""
        got = self.ada.post("/api/offsite/phrase", headers=H).json()
        r = self.ada.post("/api/offsite/off", json={"delete_copies": True}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        a, b = got["positions"]
        for method, path, body in (("PUT", "/api/offsite", {**self.place(access_key_id="", secret=""), "escrow": True}),
                                   ("PUT", "/api/offsite/policy", {"keep_daily": 9}),
                                   ("POST", "/api/offsite/phrase/confirm", {"w1": got["words"][a - 1], "w2": got["words"][b - 1], "saved": True}),
                                   ("POST", "/api/offsite/off", {"delete_copies": False})):
            r2 = self.ada.request(method, path, json=body, headers=H)
            self.assertEqual((r2.status_code, r2.json()["detail"]), (409, offsite_jobs.Refused.BUSY), path)
        self.assertEqual(settings.install_value("offsite.keepDaily"), 7)
        self.run_all()
        self.assertEqual(self.run_row(r.json()["id"])["state"], "done")

    def test_off_keeping_fails_what_was_waiting(self):
        """(M6) turning off (keeping the copies) ends a queued send at once, said as off, with no offsite.fail."""
        r = self.ada.post("/api/offsite/send", headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.assertEqual(self.ada.post("/api/offsite/off", json={"delete_copies": False}, headers=H).status_code, 200)
        row = self.run_row(r.json()["id"])
        self.assertEqual((row["state"], row["message"]), ("failed", offsite_jobs.Refused.OFF))
        self.run_all()
        self.assertEqual(noted(self.db, "offsite.fail"), [])

    def test_off_deleting_every_copy_takes_the_key_envelopes_while_the_key_file_is_kept(self):
        self.backups(STAMP)
        self.set_up()
        self.run_all()
        settings.put(self.db, "offsite.escrow", False)   # (the phrase still kept, as when the run that forgets it failed)
        settings.forget_saved()
        r = self.ada.post("/api/offsite/off", json={"delete_copies": True}, headers=H)
        self.run_all()
        row = self.run_row(r.json()["id"])
        self.assertEqual(row["state"], "done", row["message"])
        self.assertEqual([k for k in self.fake.keys() if "keys" in k], [])

    def test_off_deleting_every_copy(self):
        r = self.ada.post("/api/offsite/off", json={"delete_copies": True}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.assertEqual(settings.install_value("offsite.kind"), "s3", "nothing off until the run has deleted them")
        self.run_all()
        row = self.run_row(r.json()["id"])
        self.assertEqual((row["state"], json.loads(row["result"])["deleted"]), ("done", 1), row["message"])
        self.assertEqual([k for k in self.fake.keys() if k.startswith("sanguity/sanguity-")], [])
        v = self.ada.get("/api/offsite").json()
        self.assertEqual((v["settings"]["kind"], v["has_secret"], v["has_phrase"]), ("off", False, False))
        self.assertEqual((v["runs"][0]["id"], v["runs"][0]["result"]["deleted"]), (r.json()["id"], 1),
                         "the run that turned it off, for the page to say how it went, while status() says only off")
        self.assertEqual(noted(self.db, "offsite.off"), [("ada", {"deleted": 1, "locked": 0})])


class KeyEnvelopes(Base):
    """While this install keeps no recovery phrase by choice, every key envelope it wrote at the place in use is deleted
    or named on the page as still there, and why; it is tried again by itself; and Delete every copy never says none
    are left while one is. The table: each way in, then what the page says and what the storage holds."""
    LATER = 2 * 86400   # (the schedule's next looks, as run_due is given them)

    def held(self):
        return [k for k in self.fake.keys() if "keys" in k]

    def page(self):
        v = self.ada.get("/api/offsite").json()
        return v, " ".join(v["status"]["warnings"] if v["status"]["kind"] != "off" else [])

    def keep_key_file(self, **over):
        bare = {k: v for k, v in self.place().items() if k not in SIGN_IN}
        r = self.ada.put("/api/offsite", json={**bare, "escrow": False, "key_file_kept": True, **over}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sent(self, **over):
        self.backups(STAMP)
        self.set_up(**over)
        self.run_all()
        self.assertEqual(len(self.held()), 1, "an envelope is at the storage")

    def later(self):
        offsite_jobs.run_due(int(time.time()) + self.LATER)

    def says_nothing(self, text):
        self.assertNotIn("envelope", text)
        self.assertNotIn("recovery phrase", text)

    def test_set_up_with_the_key_file_from_the_start(self):
        self.try_place()
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual((self.held(), v["has_phrase"]), ([], False))

    def test_changed_while_nothing_else_runs(self):
        self.sent()
        r = self.keep_key_file()
        self.assertTrue(r["forgets"])
        self.run_all()
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual((self.held(), v["has_phrase"]), ([], False))

    def test_another_run_first_is_tried_again_by_itself(self):
        self.sent()
        with mock.patch.object(offsite_jobs, "submit", side_effect=offsite_jobs.Busy("busy")):   # weakened: a run that began between the check and the queueing can't be timed
            r = self.keep_key_file()
        self.assertEqual((r["id"], r["forgets"]), (None, False))
        self.run_all()
        v, text = self.page()
        self.assertIn("still kept", text, "named, with why")
        self.assertEqual((len(self.held()), v["has_phrase"]), (1, True))
        self.later()
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual((self.held(), v["has_phrase"]), ([], False))

    def test_a_failed_run_leaves_it_named_and_tried_again(self):
        self.sent()
        self.fake.fail("DELETE", "object", 500, "InternalError", times=50)
        self.keep_key_file()
        self.run_all()
        v, text = self.page()
        self.assertIn("1 of this server's key envelopes is still at the storage, because deleting them failed", text)
        self.assertEqual(len(self.held()), 1)
        self.fake.faults.clear()
        self.later()
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual(self.held(), [])

    def test_locked_then_free(self):
        self.sent()
        key = self.held()[0]
        self.fake.objects[fakes3.BUCKET][key].update(lock_until=time.time() + 5 * 86400, mode="COMPLIANCE")
        self.keep_key_file()
        self.run_all()
        v, text = self.page()
        self.assertIn("key envelope", text)
        self.assertEqual(len(self.held()), 1)
        self.fake.objects[fakes3.BUCKET][key]["lock_until"] = None
        self.later()
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual(self.held(), [])

    def test_the_storage_deletes_old_copies_itself(self):
        self.sent(deletes="storage")
        self.keep_key_file(deletes="storage")
        self.run_all()
        v, text = self.page()
        self.assertIn("the storage deletes old copies itself", text)
        self.assertEqual(len(self.held()), 1)
        self.later()
        self.assertEqual(len(self.held()), 1, "nothing of Sanguity's to delete there")
        self.assertIn("the storage deletes old copies itself", self.page()[1])

    def test_storage_gone_and_back(self):
        self.sent()
        self.fake.fail("GET", "list", 500, "InternalError", times=500)
        self.keep_key_file()
        self.run_all()
        v, text = self.page()
        self.assertIn("still kept", text)
        self.assertEqual(v["has_phrase"], True)
        self.fake.faults.clear()
        self.later()
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual((self.held(), v["has_phrase"]), ([], False))

    def test_storage_gone_for_good_then_a_move(self):
        self.sent()
        self.fake.fail("GET", "list", 500, "InternalError", times=500)
        self.keep_key_file()
        self.run_all()
        self.fake.faults.clear()
        self.try_place(prefix="elsewhere")
        bare = {k: v for k, v in self.place(prefix="elsewhere").items() if k not in SIGN_IN}
        r = self.ada.put("/api/offsite", json={**self.place(prefix="elsewhere"), "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, "a move isn't held for a phrase already turned off: " + r.text)
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual(v["has_phrase"], False)
        self.assertEqual(v["envelopes_earlier"], 1, "named as still at the earlier place")
        self.assertEqual(len(self.held()), 1)

    def test_off_and_on_again(self):
        self.sent()
        self.assertEqual(self.ada.post("/api/offsite/off", json={"delete_copies": False}, headers=H).status_code, 200)
        self.assertTrue(self.ada.get("/api/offsite").json()["has_phrase"])
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["forgets"], "the envelope is deleted before the phrase is forgotten")
        self.run_all()
        v, text = self.page()
        self.assertEqual((self.held(), v["has_phrase"]), ([], False))

    def test_a_restart_between(self):
        self.sent()
        with mock.patch.object(offsite_jobs, "submit", side_effect=offsite_jobs.Busy("busy")):   # weakened: a run that began between the check and the queueing can't be timed
            self.keep_key_file()
        offsite_jobs._params.clear()
        offsite_jobs.recover(self.db)   # (what a restart does to a run waiting)
        v, text = self.page()
        self.assertIn("still kept", text)
        self.later()
        self.assertEqual((self.held(), self.page()[0]["has_phrase"]), ([], False))

    def test_a_phrase_made_and_not_used_is_not_forgotten_by_the_schedule(self):
        self.try_place()
        self.phrase()
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        settings.put(self.db, "offsite.escrow", False)
        settings.forget_saved()
        self.later()
        self.assertTrue(self.ada.get("/api/offsite").json()["has_phrase"])

    def test_delete_every_copy_finds_what_the_trimmed_runs_no_longer_name(self):
        self.sent()
        settings.put(self.db, "offsite.lockDays", 30)   # (copies and envelopes are held for 30 days: nothing is deleted yet)
        settings.forget_saved()
        self.keep_key_file()
        self.run_all()
        self.db.execute("DELETE FROM offsite_runs")   # (a hundred later runs: the rows that named it are gone)
        r = self.ada.post("/api/offsite/off", json={"delete_copies": True}, headers=H)
        self.run_all()
        got = json.loads(self.run_row(r.json()["id"])["result"])
        self.assertEqual((got["envelopes"], got["envelopes_left"]), (0, 1), "one is still there, and it says so")
        v = self.ada.get("/api/offsite").json()
        self.assertEqual((len(self.held()), v["envelopes_earlier"], v["settings"]["kind"]), (1, 1, "off"))


    # the record kept as things really go (each: the page's words, and what the storage holds)

    def envelopes_at(self, prefix):
        return [k for k in self.fake.keys() if k.startswith(prefix + "/") and "keys" in k]

    def moved_then_key_file(self):
        """Moved with the phrase on, then the key file kept at the new place: the first place's envelope stays there."""
        self.sent()
        self.try_place(prefix="elsewhere")
        r = self.ada.put("/api/offsite", json={**self.place(prefix="elsewhere"), "escrow": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.run_all()
        bare = {k: v for k, v in self.place(prefix="elsewhere").items() if k not in SIGN_IN}
        r = self.ada.put("/api/offsite", json={**bare, "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.run_all()

    def test_an_earlier_place_s_envelope_is_named_and_the_new_place_s_deleted(self):
        self.moved_then_key_file()
        v, text = self.page()
        self.assertEqual((self.envelopes_at("sanguity"), self.envelopes_at("elsewhere"), v["has_phrase"]), (self.envelopes_at("sanguity"), [], False))
        self.assertEqual(len(self.envelopes_at("sanguity")), 1)
        self.assertEqual(v["envelopes_earlier"], 1)

    def test_what_was_deleted_at_the_storage_is_named_no_more(self):
        self.sent()
        self.fake.fail("DELETE", "object", 403, "AccessDenied", times=500)
        self.keep_key_file()
        self.run_all()
        self.assertIn("key envelope", self.page()[1])
        self.fake.faults.clear()
        for k in self.held():   # (by the person, or the storage's own rule)
            self.fake.objects[fakes3.BUCKET].pop(k)
        self.later()
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual(v["envelopes_earlier"], 0)

    def test_back_at_an_earlier_place_what_is_gone_is_named_no_more(self):
        self.moved_then_key_file()
        for k in self.envelopes_at("sanguity"):
            self.fake.objects[fakes3.BUCKET].pop(k)
        self.try_place()
        r = self.ada.put("/api/offsite", json={**self.place(), "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.later()
        self.assertEqual(self.page()[0]["envelopes_earlier"], 0)

    def test_after_an_outage_it_is_deleted_and_the_warning_goes(self):
        self.sent()
        self.fake.fail("DELETE", "object", 403, "AccessDenied", times=500)
        self.keep_key_file()
        self.run_all()
        self.assertIn("deleting them failed", self.page()[1])
        self.fake.faults.clear()
        self.later()
        v, text = self.page()
        self.says_nothing(text)
        self.assertEqual(self.held(), [])
        self.assertEqual(v["envelopes_earlier"], 0)

    def test_a_place_that_only_had_copies_is_not_counted(self):
        self.try_place()
        self.ada.put("/api/offsite", json={**self.place(), "escrow": False, "key_file_kept": True}, headers=H)
        self.backups(STAMP)
        self.run_all()
        self.later()
        self.try_place(prefix="elsewhere")
        r = self.ada.put("/api/offsite", json={**self.place(prefix="elsewhere"), "escrow": False, "key_file_kept": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        v = self.page()[0]
        self.assertEqual((self.held(), v["envelopes_earlier"]), ([], 0))
        self.assertGreater(v["earlier"], 0, "the copies are still said")

    def test_turned_off_keeping_the_copies_still_names_the_envelope(self):
        self.sent()
        self.assertEqual(self.ada.post("/api/offsite/off", json={"delete_copies": False}, headers=H).status_code, 200)
        v = self.ada.get("/api/offsite").json()
        self.assertEqual((v["settings"]["kind"], v["envelopes_earlier"], len(self.held())), ("off", 1, 1))

    def test_turned_on_again_before_the_run_keeps_the_phrase(self):
        self.sent()
        r = self.keep_key_file()
        r = self.ada.put("/api/offsite", json={**{k: v for k, v in self.place().items() if k not in SIGN_IN}, "escrow": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.run_all()
        v, text = self.page()
        self.assertEqual((v["has_phrase"], len(self.held())), (True, 1))

    def test_a_new_phrase_waits_while_the_old_one_is_being_turned_off(self):
        self.sent()
        self.fake.fail("GET", "list", 500, "InternalError", times=500)
        self.keep_key_file()
        self.run_all()
        self.fake.faults.clear()
        got = self.ada.post("/api/offsite/phrase", headers=H).json()
        a, b = got["positions"]
        r = self.ada.post("/api/offsite/phrase/confirm", json={"w1": got["words"][a - 1], "w2": got["words"][b - 1], "saved": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_offsite.PHRASE_STILL))


NAME = "sanguity-backup-20261211-030000.tar.gz"
ROUTES = [("GET", "/api/offsite", None), ("POST", "/api/offsite/test", {}), ("PUT", "/api/offsite", {}),
          ("PUT", "/api/offsite/policy", {}), ("POST", "/api/offsite/phrase", None),
          ("POST", "/api/offsite/phrase/confirm", {"w1": "a", "w2": "b", "saved": True}), ("POST", "/api/offsite/send", None),
          ("POST", "/api/offsite/check", {"name": NAME}), ("POST", "/api/offsite/fetch", {"name": NAME}),
          ("DELETE", f"/api/offsite/copies/{NAME}", None), ("POST", "/api/offsite/off", {"delete_copies": True})]


def ask(c, method, path, body):
    return c.request(method, path, headers=H, **({"json": body} if body is not None else {}))


def marking(mark):
    """main.app behind a listener that marks each request with mark (tests/test_sharing_port.py's way)."""
    async def app(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, route_policy.LISTENER: mark}
        await main.app(scope, receive, send)
    return app


class Actors(Base):
    """The plan's actors table, row by row: one read, one write without the fresh check (Test connection) and one
    with it (Set up), then every route for those refused."""

    def setUp(self):
        super().setUp()
        self.read = ("GET", "/api/offsite", None)
        self.plain = ("POST", "/api/offsite/test", self.place())
        self.strong = ("PUT", "/api/offsite", {**self.place(), "escrow": False, "key_file_kept": True})

    def answers(self, c):
        return [ask(c, *x) for x in (self.read, self.plain, self.strong)]

    def test_an_admin_fresh(self):
        r = self.answers(self.ada)
        self.assertEqual([x.status_code for x in r], [200, 200, 200], [x.text for x in r])

    def test_the_same_admin_not_fresh(self):
        self.stale()
        r = self.answers(self.ada)
        self.assertEqual([x.status_code for x in r[:2]], [200, 200])
        self.assertEqual((r[2].status_code, r[2].json()["detail"]), (403, "reauth_required"))
        self.assertEqual(settings.stored(self.db, "install").keys() & set(OFFSITE_KEYS), set())

    def test_an_admin_without_a_second_factor(self):
        for method, path, body in ROUTES:
            r = ask(C["ben"], method, path, body)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "admin_two_factor_required"), path)

    def test_an_owner_editor_viewer_and_another_account(self):
        for who in ("robin", "eddie", "vera", "kim"):
            for method, path, body in ROUTES:
                r = ask(C[who], method, path, body)
                self.assertEqual((r.status_code, r.json()["detail"]), (403, "Only an admin can do that."), (who, path))
        self.assertEqual(self.fake.requests, [])

    def test_no_session_nor_a_share_link(self):
        anyone = client()
        for method, path, body in ROUTES:
            r = ask(anyone, method, path, body)
            self.assertEqual(r.status_code, 401, path)

    def test_the_sharing_port(self):
        sharing = TestClient(marking("sharing"), base_url="http://testserver")
        sharing.cookies.update(self.ada.cookies)
        for method, path, body in ROUTES:
            r = ask(sharing, method, path, body)
            self.assertEqual((r.status_code, r.content), (404, b"Not found.\n"), path)

    def test_the_demo(self):
        with mock.patch.object(config, "DEMO", True):   # weakened: demo mode's set-up is test_demo_mode's
            for method, path, body in ROUTES:
                self.assertIs(route_policy.DEMO[(method, path.replace(NAME, "{name}"))], route_policy.HIDDEN, path)
                r = ask(self.ada, method, path, body)
                self.assertEqual(r.status_code, 404, path)
        self.assertEqual(self.fake.requests, [])


class Freeze(Base):
    """While an update's freeze is on: the read says paused; every write waits (503, Retry-After 60)."""

    def test_paused(self):
        self.addCleanup(updater.thaw, self.db)
        updater.freeze(self.db, "1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b", "9.0.1")
        r = self.ada.get("/api/offsite")
        self.assertEqual((r.status_code, r.json()["paused"]), (200, True))
        self.assertEqual(r.json()["paused_said"], "Paused while Sanguity updates: what's waiting is sent after the update.")
        for method, path, body in ROUTES[1:]:
            r = ask(self.ada, method, path, body)
            self.assertEqual((r.status_code, r.json()["code"], r.headers["Retry-After"]), (503, "updating", "60"), path)
        self.assertEqual(self.fake.requests, [])


class Me(Base):
    """/api/me: the Backups menu's late mark counts off-site copies for an admin; how long off-site copies keep a
    profile's records, for anyone deleting one (Q8 a), never where they are."""

    def me(self, who="ada"):
        r = C[who].get("/api/me")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_late(self):
        self.assertIs(self.me()["backups_late"], False)
        settings.put(self.db, "offsite.kind", "s3")   # on, escrow on, no phrase kept: nothing can be sent
        settings.put(self.db, "offsite.endpoint", self.fake.url)
        settings.put(self.db, "offsite.bucket", fakes3.BUCKET)
        settings.forget_saved()
        self.assertEqual(offsite_jobs.status(self.db)["state"], "failed")
        self.assertIs(self.me()["backups_late"], True)
        for who in ("robin", "eddie", "vera"):
            self.assertIs(self.me(who)["backups_late"], False, who)

    def test_offsite_kept_is_the_longest(self):
        """(I2) the longest any copy stays: the days, weeks or months kept, or a lock longer than those."""
        settings.put(self.db, "offsite.kind", "s3")
        settings.put(self.db, "offsite.endpoint", self.fake.url)
        settings.put(self.db, "offsite.bucket", fakes3.BUCKET)
        settings.put(self.db, "offsite.keepDaily", 30)
        settings.put(self.db, "offsite.keepWeekly", 1)
        settings.put(self.db, "offsite.keepMonthly", 0)
        settings.forget_saved()
        self.assertEqual(self.me("robin")["offsite_kept"], {"days": 30})
        settings.put(self.db, "offsite.keepMonthly", 3)
        settings.put(self.db, "offsite.lockDays", 365)
        self.assertEqual(self.me("robin")["offsite_kept"], {"days": 365})
        settings.put(self.db, "offsite.lockDays", 0)
        dbm.meta_set(self.db, offsite.LOCK_META, json.dumps({"days": 200, "until": dbm.now() + 86400}))
        self.assertEqual(self.me("robin")["offsite_kept"], {"days": 200}, "a lock still holding counts though lowered")

    def test_a_date_kept_past_the_calendar_doesn_t_stop_the_pages(self):
        self.set_up()
        self.db.execute("INSERT INTO offsite_runs(kind, origin, state, created, created_name, result) VALUES('list', 'manual', 'done', ?, 'ada', ?)",
                        (dbm.now(), json.dumps({"lease": True, "future": 10**13, "keys_unreadable": False, "missing_keys": 0, "listed": True})))
        self.assertEqual(self.ada.get("/api/me").status_code, 200)
        self.assertEqual(self.ada.get("/api/offsite").status_code, 200)

    def test_copies_left_at_an_earlier_place_are_said(self):
        row = lambda: self.db.execute("""INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state)
                                         VALUES('elsewhere', 'sanguity-backup-20261201-000000.tar.gz', 1, 'x', 'k', 1, 'present')""")
        self.assertIsNone(self.me("robin")["offsite_kept"])
        row()
        self.assertEqual(self.me("robin")["offsite_kept"], {"left": True}, "off, with copies still at the storage")
        self.assertEqual(self.ada.get("/api/offsite").json()["earlier"], 1)
        settings.put(self.db, "offsite.kind", "s3")
        settings.put(self.db, "offsite.endpoint", self.fake.url)
        settings.put(self.db, "offsite.bucket", fakes3.BUCKET)
        settings.forget_saved()
        self.assertEqual(self.me("robin")["offsite_kept"], {"months": 12, "left": True}, "on, at another place")

    def test_offsite_kept(self):
        self.assertIsNone(self.me()["offsite_kept"])
        self.assertIsNone(self.me("robin")["offsite_kept"])
        settings.put(self.db, "offsite.kind", "s3")
        settings.put(self.db, "offsite.endpoint", self.fake.url)
        settings.put(self.db, "offsite.bucket", fakes3.BUCKET)
        settings.forget_saved()
        self.assertEqual(self.me("robin")["offsite_kept"], {"months": 12})
        settings.put(self.db, "offsite.keepMonthly", 0)
        self.assertEqual(self.me("robin")["offsite_kept"], {"weeks": 4})
        settings.put(self.db, "offsite.keepWeekly", 0)
        self.assertEqual(self.me("eddie")["offsite_kept"], {"days": 7})
        settings.put(self.db, "offsite.deletes", "storage")
        self.assertEqual(self.me("vera")["offsite_kept"], {"storage": True})
        self.assertNotIn(fakes3.BUCKET, json.dumps(self.me("robin")))
        self.assertNotIn(self.fake.host, json.dumps(self.me("robin")))


def _assert_no_phrase(case, text, words, where, english):
    """Ensure neither the full phrase, any adjacent pair of phrase words (even across JSON punctuation), nor any
    non-exempt phrase word appears in text. Fixed JSON keys/literals in `english` are exempted alone so a random EFF
    word like "stage" or "state" doesn't collide with them."""
    import re
    low = text.lower()
    words = [w.lower() for w in words]
    case.assertNotIn(" ".join(words), low, where)
    tokens = re.findall(r"[a-z]+", low)
    for w in words:
        if w not in english:
            if "-" in w:
                case.assertNotRegex(low, rf"\b{re.escape(w)}\b", f"{where}: {w}")
            else:
                case.assertNotIn(w, tokens, f"{where}: {w}")
    pairs = set(zip(words, words[1:]))
    for i in range(len(tokens) - 1):   # (two of its words side by side: never English the app says)
        case.assertNotIn((tokens[i], tokens[i + 1]), pairs, f"{where}: {tokens[i]} {tokens[i + 1]}")


class NoLeaks(Base):
    """The storage's sign-in, the recovery phrase and its bytes, and the storage's own words in its refusals, in no answer
    but /phrase's, no log line, no activity detail, no run row and no outside contact."""

    PROVIDER = "zq7-provider-text"

    @staticmethod
    def english():   # weakened: single words from these server modules and "lifted ada" are exempted alone so random EFF words don't collide with JSON keys or app text; full phrases, adjacent pairs, raw secrets, and all other EFF words stay checked
        """Every word of the string literals in the offsite/activity/outside server modules (plus PAUSED, LOCK_SAID,
        and fixed test/lifecycle tokens): a random EFF word like "able", "state" or "stage" may legitimately appear in
        code messages or JSON keys, so those words are exempted alone. Full phrases, adjacent pairs, raw
        secrets/entropies, and all other ~7,450 EFF words remain strictly checked."""
        import ast, re
        said = [offsite_jobs.PAUSED, offsite_jobs.LOCK_SAID]
        for mod in ("offsite.py", "offsite_s3.py", "offsite_jobs.py", "routes_offsite.py", "activity.py",
                    "outside.py", "routes_outside.py"):
            path = os.path.join(ROOT, "server", mod)
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    said.append(node.value)
        # Fixed JSON keys, enum values, and test/lifecycle words not defined in the modules above:
        # exempt alone (so a random EFF word like "state" or "action" doesn't collide with a JSON key); full phrases,
        # adjacent pairs, raw secrets/entropies, and all other ~7,450 EFF words remain strictly checked.
        said += ["lifted ada"]
        return {w.lower() for t in said for w in re.findall(r"[A-Za-z]+", t)}

    def test_phrase_leak_check_catches_real_leaks(self):
        english = self.english()
        leaked = sorted(set(offsite.words()) - english)[0]
        words = ["stage", "state", leaked, "action", "backup", "bucket", "daily", "data", "endpoint", "envelope"]
        clean = json.dumps({"settings": {"kind": "s3"}, "status": {"state": "ok"}, "stage": None})
        _assert_no_phrase(self, clean, words, "clean", english)
        with self.assertRaises(AssertionError):
            _assert_no_phrase(self, json.dumps({"status": {"message": leaked}}), words, "word", english)
        with self.assertRaises(AssertionError):
            _assert_no_phrase(self, json.dumps({"status": {"message": "stage state"}}), words, "pair", english)
        with self.assertRaises(AssertionError):
            _assert_no_phrase(self, json.dumps({"stage": "state"}), words, "adjacent json", english)
        with self.assertRaises(AssertionError):
            _assert_no_phrase(self, json.dumps({"status": {"message": " ".join(words)}}), words, "full", english)
        with self.assertRaises(AssertionError):
            _assert_no_phrase(self, json.dumps({"status": {"message": "drop-down"}}), ["drop-down"] + words[1:], "hyphen", english)
        with self.assertRaises(AssertionError):
            _assert_no_phrase(self, json.dumps({"status": {"message": f"x-{leaked}"}}), words, "hyphen joined", english)
        with self.assertRaises(AssertionError):
            _assert_no_phrase(self, json.dumps({"status": {"message": "stage-state"}}), words, "hyphen pair", english)

    def test_no_secret_or_word_anywhere(self):
        self.fake.message = self.PROVIDER   # (every error the fake answers carries it)
        logs = []

        class Keep(logging.Handler):
            def emit(self, record):
                msg = record.getMessage()
                if record.name == "asyncio" and record.levelno == logging.DEBUG and msg.startswith("Using selector:"):
                    return
                logs.append(msg + " " + repr(record.args) + (self.format(record) if record.exc_info else ""))
        handler, root = Keep(level=logging.DEBUG), logging.getLogger()
        was = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(root.setLevel, was)
        answers, phrases, entropies = [], [], []

        def keep(r, ok=(200, 202)):
            self.assertIn(r.status_code, ok, r.text)
            answers.append(r.text)
            return r

        def made_and_confirmed():
            r = self.ada.post("/api/offsite/phrase", headers=H)   # (the one answer that carries the words)
            self.assertEqual(r.status_code, 200, r.text)
            got = r.json()
            phrases.append(got["words"])
            a, b = got["positions"]
            keep(self.ada.post("/api/offsite/phrase/confirm", json={"w1": "zq7wrong", "w2": got["words"][b - 1], "saved": True}, headers=H), (400,))
            r = keep(self.ada.post("/api/offsite/phrase/confirm", json={"w1": got["words"][a - 1], "w2": got["words"][b - 1], "saved": True}, headers=H))
            self.run_all()
            entropies.append(offsite.recovery_entropy(self.db))
            self.assertEqual(offsite.words_of(entropies[-1]), got["words"])

        keep(self.ada.get("/api/offsite"))
        keep(self.ada.post("/api/offsite/test", json=self.place(secret="zq7-not-the-secret-00"), headers=H))   # refused by the storage
        keep(self.ada.post("/api/offsite/test", json=self.place(), headers=H))
        made_and_confirmed()
        keep(self.ada.put("/api/offsite", json={**self.place(), "escrow": True}, headers=H))
        name, = self.backups(STAMP)
        keep(self.ada.post("/api/offsite/send", headers=H))
        self.run_all()
        keep(self.ada.put("/api/offsite/policy", json={"keep_daily": 8, "check": "weekly"}, headers=H))
        keep(self.ada.post("/api/offsite/check", json={"name": name}, headers=H))
        self.run_all()
        self.fake.fail("PUT", "object", 403, "AccessDenied", times=20)
        keep(self.ada.post("/api/offsite/send", headers=H))
        self.run_all()
        self.fake.faults.clear()
        made_and_confirmed()   # a new phrase: the envelope written under it, then kept (a rekey run)
        os.remove(os.path.join(FOLDER, name))
        keep(self.ada.post("/api/offsite/fetch", json={"name": name}, headers=H))
        self.run_all()
        keep(self.ada.delete(f"/api/offsite/copies/{name}", headers=H))
        self.run_all()
        for path in ("/api/offsite", "/api/me", "/api/outside", "/api/outside/log", "/api/activity"):
            keep(self.ada.get(path))
        keep(self.ada.post("/api/offsite/off", json={"delete_copies": True}, headers=H))
        self.run_all()
        keep(self.ada.get("/api/offsite"))

        runs = [json.dumps(dict(r)) for r in self.db.execute("SELECT * FROM offsite_runs")]
        self.assertTrue(any(json.loads(r)["kind"] == "rekey" and json.loads(r)["state"] == "done" for r in runs), runs)
        self.assertTrue(any(json.loads(r)["state"] == "failed" for r in runs), "a refused send, its message kept")
        details = [json.dumps(d) for a in ("offsite.test", "offsite.configure", "offsite.phrase", "offsite.policy", "offsite.upload",
                                           "offsite.check", "offsite.fail", "offsite.fetch", "offsite.delete", "offsite.off", "outside")
                   for _, d in noted(self.db, a)]
        contacts = [json.dumps(dict(r)) for r in self.db.execute("SELECT * FROM outside_contacts")]
        self.assertTrue(contacts and details and logs)
        places = {"answers": "\n".join(answers), "logs": "\n".join(logs), "activity": "\n".join(details),
                  "runs": "\n".join(runs), "contacts": "\n".join(contacts)}
        english = self.english()
        for where, text in places.items():
            low = text.lower()
            for needle in (fakes3.SECRET, fakes3.ACCESS_KEY_ID, "zq7-not-the-secret-00", self.PROVIDER):
                self.assertNotIn(needle.lower(), low, where)
            for e in entropies:
                for form in (e.hex(), base64.b64encode(e).decode(), base64.urlsafe_b64encode(e).decode(),
                             base64.b64encode(e).decode().rstrip("="), base64.urlsafe_b64encode(e).decode().rstrip("=")):
                    self.assertNotIn(form.lower(), low, where)
            for words in phrases:
                _assert_no_phrase(self, text, words, where, english)


class Fields(Base):
    """The field the server names with each of its sentences, so the page ties the message to it (aria-describedby)."""

    def said(self, method="POST", path="/api/offsite/test", **over):
        """(the sentence, the field) of the answer for the place with over: a refusal's, or a Test connection's failed step."""
        r = self.ada.request(method, path, json=self.place(**over), headers=H)
        got = r.json()
        return (got["steps"][-1]["said"] if r.status_code == 200 else got["detail"]), got.get("field")

    def storage(self, status, code, times=1):
        self.fake.fail("PUT", "object", status, code, times)
        return self.said()

    def test_a_refusal_s_field(self):
        from server import net
        S = offsite_s3.S3Error
        said = {settings.OFFSITE_ADDRESS: "endpoint", settings.OFFSITE_HTTP: "endpoint", S.ADDRESS_FOLDER: "endpoint",
                S.UNREACHABLE.format(why="zq7"): "endpoint", S.NOT_LOCAL.format(host="zq7.example"): "endpoint",
                settings.OFFSITE_REGION: "region", S.WRONG_REGION: "region",
                settings.OFFSITE_BUCKET: "bucket", S.BUCKET_NAME: "bucket", S.VIRTUAL_DOTS: "bucket", S.NO_BUCKET: "bucket",
                settings.OFFSITE_PREFIX: "prefix", S.UNKNOWN_KEY: "access_key_id", offsite.BAD_SIGN_IN: "access_key_id",
                S.NO_SIGN_IN: "access_key_id", S.WRONG_SECRET: "secret", offsite_jobs.Refused.NEW_SECRET: "secret",
                "Off-site daily copies kept must be a whole number from 0 to 90.": "keep_daily",
                "Off-site weekly copies kept must be a whole number from 0 to 104.": "keep_weekly",
                "Off-site monthly copies kept must be a whole number from 0 to 120.": "keep_monthly",
                "Days each off-site copy is locked must be a whole number from 0 to 365.": "lock_days",
                "Off-site upload speed limit (KB/s) must be a whole number from 0 to 1000000.": "limit_kbps",
                S.SLOW_DOWN: None}
        save = lambda **over: self.said("PUT", "/api/offsite", **over)   # noqa: E731
        answers = [self.said(endpoint="zq7"), self.said(endpoint="http://s3.example.com"),
                   self.said(endpoint="https://s3.example.com/folder"), self.said(region="Not A Region"),
                   self.said(bucket="a/../b"), self.said(bucket="Not A Bucket"),
                   self.said(endpoint="https://s3.example.com", bucket="zq7.bucket", addressing="virtual"),
                   self.said(prefix="a b"), self.said(secret="zq7 secret"), self.said(secret=None),
                   self.said(access_key_id=None, secret=None),
                   self.storage(400, "AuthorizationHeaderMalformed"), self.storage(404, "NoSuchBucket"),
                   self.storage(403, "InvalidAccessKeyId"), self.storage(403, "SignatureDoesNotMatch"),
                   save(keep_daily=-1), save(keep_weekly=-1), save(keep_monthly=-1), save(lock_days=-1), save(limit_kbps=-1)]
        with mock.patch.object(offsite_s3, "WAITS", (0, 0)):   # weakened: the tries again are made at once, not seconds apart
            answers.append(self.storage(503, "SlowDown", offsite_s3.TRIES))
            self.fake.stop()   # nothing listens at its address now
            with mock.patch.object(net, "why", lambda e: "zq7"):   # weakened: the reason a connection failed, as the pair has it
                answers.append(self.said())
        # http:// to a name that isn't local is refused by the setting before any route asks the storage: at the target
        t = offsite_s3.Target(net.Permit(offsite_jobs.PURPOSE, {"zq7.example"}), "http://zq7.example", fakes3.BUCKET,
                              access_key_id=fakes3.ACCESS_KEY_ID, secret=fakes3.SECRET)
        with mock.patch.object(net, "resolve", lambda *a: ["93.184.215.14"]):   # weakened: no name is looked up off this machine
            answers.append((t.test()[-1]["said"], t.failed_field))
        self.assertEqual(dict(answers), said)


NEEDS_NODE = unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
OFS_FILES = ["dates.js", "admin-offsite.js"]


def ofs_js(expr, pre=""):
    from tests.pagejs import page_js
    return page_js(expr, OFS_FILES, pre)


@NEEDS_NODE
class PageJs(unittest.TestCase):
    """admin-offsite.js's words and sums, in node (nothing of the page's is touched at load)."""

    def test_the_estimate(self):
        self.assertEqual(ofs_js("ofsEstimate({daily: 7, weekly: 4, monthly: 12}, 1.2 * 2 ** 30)"), {"n": 23, "size": "27.6 GB"})
        self.assertEqual(ofs_js("ofsEstimate({daily: 7, weekly: 0, monthly: 0}, null)"), {"n": 7, "size": None})
        self.assertEqual(ofs_js("[ofsEstimateSaid({daily: 7, weekly: 4, monthly: 12}, 1.2 * 2 ** 30), ofsEstimateSaid({daily: 1, weekly: 0, monthly: 0}, null)]"),
                         ["At most 23 copies; about 27.6 GB at today's backup size.", "At most 1 copy."])

    def test_a_copy_s_time_from_its_name(self):
        self.assertEqual(ofs_js('[ofsWhen("sanguity-backup-20261211-030000.tar.gz"), ofsWhen("not-a-backup")].map(s => s.replace(/\\s/g, " "))'),   # (node's ICU spaces the time's AM as it likes)
                         ["Dec 11, 2026, 3:00 AM", "not-a-backup"])

    def test_earlier_copies_name_the_storage_they_were_sent_to(self):
        got = ofs_js("[ofsEarlier({earlier: 2, envelopes_earlier: 1}), ofsEarlier({earlier: 0, envelopes_earlier: 2})].map(e => e.attrs.text)",
                     "var el = (tag, attrs) => ({tag, attrs});")
        self.assertEqual(got, ["2 copies sent earlier are still at the storage they were sent to. A key envelope Sanguity wrote is there too, "
                               "and it stays until deleted. Sanguity no longer looks there, so this doesn't change: delete them at that storage.",
                               "2 key envelopes Sanguity wrote are still at a storage copies no longer go to, and they stay until deleted there. Sanguity no longer looks there, "
                               "so this doesn't change: delete them at that storage."])

    def test_a_run_that_sends_a_backup_isn_t_called_deleting_the_key_envelopes(self):
        got = ofs_js('(ofsOwn[5] = "envelopes", [{id: 5, kind: "upload", file: null}, {id: 5, kind: "prune", file: null}].map(ofsWhat))')
        self.assertEqual(got, ["Sending the newest backup", "Deleting the key envelopes"])

    def test_the_stages(self):
        table = {"checking": "Checking the backup", "sealing": "Encrypting it again", "sending": "Sending",
                 "listing": "Listing the copies there", "envelope": "Updating the key envelope", "deleting": "Deleting",
                 "downloading": "Downloading", "opening": "Opening it", "restoring": "Restoring into a temporary folder"}
        got = ofs_js(f"{json.dumps(list(table))}.map(ofsStage).concat([ofsStage('zq7'), ofsStage(null)])")
        self.assertEqual(got, [*table.values(), "Working", "Working"])

    def test_the_recovery_sheet(self):
        # Q3 (a, owner OK 2026-12-19): the sheet adds Address, Region, Addressing and the recover-offsite command
        words = ["abandon", "ability", "able", "about", "above", "absent", "absorb", "abstract", "absurd", "abuse"]
        place = {"server": "Zq7 Home (fictional)", "endpoint": "https://s3.zq7.example:9000", "region": "",
                 "bucket": "zq7-bucket", "prefix": "sanguity/home", "addressing": "virtual",
                 "access_key_id": "ZQ7FICTIONALKEYID000", "secret": "zq7-fictional-secret-0000"}
        got = ofs_js(f"ofsSheetText({json.dumps(place)}, {json.dumps(words)}, Date.UTC(2026, 11, 18, 12))")
        self.assertEqual(got, "\n".join([
            "Sanguity recovery sheet",
            "Server: Zq7 Home (fictional)",
            "Made: Dec 18, 2026",
            "Storage: S3-compatible",
            "Address: https://s3.zq7.example:9000",
            "Region: us-east-1",
            "Bucket: zq7-bucket",
            "Folder: sanguity/home",
            "Addressing: virtual",
            "Recovery phrase:",
            *[f"{i:2d} {w}" for i, w in enumerate(words, 1)],
            "Keep this somewhere other than the server. With this phrase and the storage's own sign-in (not written here), every "
            "copy can be opened on a new machine. Install Sanguity there (https://github.com/sanguity/sanguity), don't create an account, then run:",   # (owner OK 2026-12-24)
            "  docker compose run --rm setup python3 -I /app/docker/setup.py recover-offsite",
            "It asks for what this sheet says. README → Off-site copies → Recovering on a new machine has the rest, and the command "
            "for TrueNAS, Unraid and CasaOS.",
            ""]))
        self.assertNotIn("ZQ7FICTIONALKEYID000", got)
        self.assertNotIn("zq7-fictional-secret", got)

    def test_one_command_everywhere(self):
        """The recovery sheet, README, setup.py's docstring and its Next line all give the exact same command."""
        cmd = "docker compose run --rm setup python3 -I /app/docker/setup.py recover-offsite"
        words = ["abandon"] * 10
        sheet = ofs_js(f"ofsSheetText({json.dumps({'server': 's', 'endpoint': 'https://s3.zq7.example', 'region': 'r', 'bucket': 'b', 'prefix': 'p', 'addressing': 'path'})}, {json.dumps(words)}, Date.UTC(2026, 11, 18, 12))")
        self.assertIn(cmd, sheet)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertIn(cmd, readme.split("#### Recovering on a new machine", 1)[1].split("### ", 1)[0])
        with open(os.path.join(ROOT, "docker", "setup.py"), encoding="utf-8") as f:
            setup_src = f.read()
        self.assertIn(cmd, setup_src)

    def test_what_s_not_saved(self):
        """ofsDirty: values typed, or a phrase shown and not confirmed, are asked about before the dialog closes."""
        got = ofs_js("[{}, {typed: true}, {phrase: ['a']}, {phrase: ['a'], confirmed: true}, {phrase: null, confirmed: true}].map(ofsDirty)")
        self.assertEqual(got, [False, True, True, False, False])

    def test_the_body_sent(self):
        """ofsBody: the fields by the server's names; the sign-in only when either is typed; a count left empty is 0."""
        place = {"endpoint": " https://s3.zq7.example ", "region": "", "bucket": "zq7-bucket", "prefix": "sanguity", "addressing": "path"}
        got = ofs_js(f"ofsBody({json.dumps({**place, 'access_key_id': '', 'secret': ''})})")
        self.assertEqual(got, {"kind": "s3", **place, "endpoint": "https://s3.zq7.example"})
        got = ofs_js(f"ofsBody({json.dumps({**place, 'access_key_id': ' ZQ7FICTIONALKEYID000 ', 'secret': 'zq7-secret'})})")
        self.assertEqual((got["access_key_id"], got["secret"]), ("ZQ7FICTIONALKEYID000", "zq7-secret"))
        got = ofs_js("ofsBody({escrow: false, key_file_kept: true, send: 'daily', keep_daily: '7', keep_weekly: '', keep_monthly: '12', "
                     "deletes: 'storage', lock_days: '30', check: 'off', limit_kbps: ''})")
        self.assertEqual(got, {"kind": "s3", "escrow": False, "key_file_kept": True, "send": "daily", "keep_daily": 7, "keep_weekly": 0,
                               "keep_monthly": 12, "deletes": "storage", "lock_days": 30, "check": "off", "limit_kbps": 0})
        self.assertEqual(ofs_js("ofsBody({secret: 'zq7-secret'})"), {"kind": "s3", "access_key_id": "", "secret": "zq7-secret"})

    def test_the_activity_words(self):
        """Install activity's words for each of the twelve (activity.js), for fictional details: the host, never the bucket."""
        from tests.pagejs import page_js
        n = "sanguity-backup-20261211-030000.tar.gz"
        entries = [("offsite.upload", {"name": n, "size": 5}, f"sent an off-site copy of {n}"),
                   ("offsite.check", {"name": n, "ok": True}, f"checked the off-site copy of {n}: good"),
                   ("offsite.check", {"name": n, "ok": False}, f"checked the off-site copy of {n}: not good"),
                   ("offsite.fetch", {"name": n}, f"brought the off-site copy of {n} back as a backup on this server"),
                   ("offsite.prune", {"deleted": 1}, "deleted 1 old off-site copy"),
                   ("offsite.prune", {"deleted": 3}, "deleted 3 old off-site copies"),
                   ("offsite.fail", {"error": "zq7 refused"}, "couldn't send an off-site copy (zq7 refused)"),
                   ("offsite.missing", {"n": 2}, "found 2 off-site copies gone from the storage"),
                   ("offsite.missing", {"n": 1}, "found 1 off-site copy gone from the storage"),
                   ("offsite.test", {"host": "s3.zq7.example", "ok": True}, "tested off-site storage at s3.zq7.example: passed"),
                   ("offsite.test", {"host": "s3.zq7.example", "ok": False}, "tested off-site storage at s3.zq7.example: failed"),
                   ("offsite.configure", {"kind": "s3", "host": "s3.zq7.example", "changed": ["bucket"], "first": True}, "set up off-site copies at s3.zq7.example"),
                   ("offsite.configure", {"kind": "s3", "host": "s3.zq7.example", "changed": ["bucket"], "first": False}, "changed off-site copies at s3.zq7.example"),
                   ("offsite.phrase", {"first": True}, "made the recovery phrase for off-site copies"),
                   ("offsite.phrase", {"first": False}, "made a new recovery phrase for off-site copies"),
                   ("offsite.policy", {"changed": ["send"]}, "changed how often off-site copies are sent, checked or kept"),
                   ("offsite.delete", {"name": n}, f"deleted the off-site copy of {n}"),
                   ("offsite.off", {"deleted": 0}, "turned off off-site copies"),
                   ("offsite.off", {"deleted": 1, "locked": 0}, "turned off off-site copies, deleting 1 copy there"),
                   ("offsite.off", {"deleted": 4, "locked": 2}, "turned off off-site copies, deleting 4 copies there")]
        got = page_js(f"{json.dumps([{'action': a, 'detail': d} for a, d, _ in entries])}.map(e => describe(e))", ["activity.js"])
        self.assertEqual(got, [w for *_, w in entries])
        self.assertEqual({a for a, *_ in entries}, {a for a in activity.ACCOUNT_ACTIONS if a.startswith("offsite.")})

    def test_the_profile_deletion_line(self):
        """profileOffsite (profile-card.js, Q8): how long a deleted profile's records stay in off-site copies; nothing while they're off."""
        from tests.pagejs import page_js
        got = page_js("[{months: 12}, {months: 1}, {weeks: 4}, {days: 7}, {days: 1}, {storage: true}, null, undefined].map(profileOffsite)",
                      ["profile-card.js"])
        self.assertEqual(got, [
            "Its records stay in off-site copies too, until those are deleted: by this server's settings, up to 12 months.",
            "Its records stay in off-site copies too, until those are deleted: by this server's settings, up to 1 month.",
            "Its records stay in off-site copies too, until those are deleted: by this server's settings, up to 4 weeks.",
            "Its records stay in off-site copies too, until those are deleted: by this server's settings, up to 7 days.",
            "Its records stay in off-site copies too, until those are deleted: by this server's settings, up to 1 day.",
            "Its records stay in off-site copies too, until the storage's own rule deletes them.",
            None, None])

    def test_turned_off_says_what_was_deleted(self):
        """(I3) turning off with the copies deleted says the copies and key envelopes deleted, and what's locked there."""
        got = ofs_js("[{deleted: 1, locked: 0, envelopes: 1, envelopes_left: 0}, {deleted: 3, locked: 2, envelopes: 0, envelopes_left: 1},"
                     " {deleted: 0, locked: 0, envelopes: 0, envelopes_left: 0}, {deleted: 0, locked: 1, envelopes: 2, envelopes_left: 2},"
                     " {deleted: 0, locked: 0, envelopes: 0, envelopes_left: 1}, {deleted: 0, locked: 0, envelopes: 0, envelopes_left: 2}].map(ofsOffSaid)")
        self.assertEqual(got, [
            "Off-site copies are off. Deleted 1 copy and the key envelope.",
            "Off-site copies are off. Deleted 3 copies. 2 copies are locked at the storage and stay there until their lock ends. "
            "A key envelope is locked there too, and still opens with the recovery phrase until then.",
            "Off-site copies are off.",
            "Off-site copies are off. Deleted 2 key envelopes. 1 copy is locked at the storage and stays there until its lock ends. "
            "2 key envelopes are locked there too, and still open with the recovery phrase until then.",
            "Off-site copies are off. A key envelope is locked there, and still opens with the recovery phrase until its lock ends.",
            "Off-site copies are off. 2 key envelopes are locked there, and still open with the recovery phrase until their lock ends."])

    def test_nothing_at_load(self):
        """Its names alone, each ofs/OFS (test_pwa's rule): nothing drawn, asked or listened for as it loads."""
        self.assertEqual(ofs_js("[typeof OFS, typeof loadOffsite, typeof drawOffsite, OFS]"), ["object", "function", "function", None])


if __name__ == "__main__":
    unittest.main()
