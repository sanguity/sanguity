#!/usr/bin/env python3
"""Off-site backups (#156), slice 3: the off-site thread (server/offsite_jobs.py), against a fake S3 (tests/fakes3.py)
on 127.0.0.1 only. Its settings as it reads them; its runs, one at a time, and what a stop leaves behind; the older keys
copies need, remembered at start-up. Fictional keys and fictional data only.

  python3 tests/test_offsite_jobs.py
"""
import base64, contextlib, glob, hashlib, io, json, logging, os, shutil, sys, tempfile, threading, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-offsite-jobs-test-")
DATA, FOLDER = os.path.join(TMP, "data"), os.path.join(TMP, "backups")   # the backups folder apart from the data
STORE = os.path.join(TMP, "watch")
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(DATA, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(STORE, "public", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_WATCH_STORE=STORE, SANGUITY_WATCH_KEYS=os.path.join(STORE, "keys", "receiver-secrets.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), SANGUITY_BACKUPS=FOLDER)
for d in ("records", "keys", "watch/public", "watch/keys", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from server import activity, backup, config, crypto, db as dbm, offsite, offsite_jobs, offsite_s3, settings   # noqa: E402
from tests import fakes3, netguard   # noqa: E402

KEY_FILE = config.KEY_FILE
V_T1 = {"http://127.0.0.1:9000": "1004440ad0ae5e927e2e501408ea0539aad6d3fb056ee409cbcb5a303b730975",
        "https://s3.us-west-004.backblazeb2.com": "5371d7f696c25768ab3e779a6d387c556bbc36e09266d784d0e641c404f5def3"}
P1 = bytes(range(16))   # a fictional recovery phrase's 16 bytes
OFFSITE_KEYS = [k for k in settings.SETTINGS if k.startswith("offsite.")]
INTERRUPTED = "Interrupted: the app stopped while this ran. Start it again, or wait for the next scheduled try."


def setUpModule():
    crypto.make_key_file(KEY_FILE)
    dbm.init()
    netguard.install()


def tearDownModule():
    netguard.uninstall()
    netguard.check()


def read(p):
    with open(p, "rb") as f:
        return f.read()


def write(p, data):
    with open(p, "wb") as f:
        f.write(data)


def reset_install(db):
    """The off-site settings, meta, tables and the activity as a new install has them."""
    settings.clear(db, OFFSITE_KEYS, "install")
    for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.KEYS_META, offsite.UID_META):
        dbm.meta_set(db, k, None)
    for t in ("offsite_copies", "offsite_runs", "activity", "outside_contacts"):
        db.execute(f"DELETE FROM {t}")
    settings.forget_saved()


def configure(db, fake=None, phrase=P1, **over):
    """Off-site copies to the fake S3 (or a fixed address), as slice 4's page will save them (settings.put), with the
    storage's sign-in and, while escrow is on, the recovery phrase's bytes. over: settings by their short names."""
    values = {"kind": "s3", "endpoint": fake.url if fake else "http://127.0.0.1:9000", "region": fakes3.REGION,
              "bucket": fakes3.BUCKET, "prefix": "sanguity", "addressing": "path", "escrow": True, **over}
    for k, v in values.items():
        settings.put(db, "offsite." + k, v)
    offsite.set_storage_secret(db, {"access_key_id": fakes3.ACCESS_KEY_ID, "secret": fakes3.SECRET})
    if values["escrow"] and phrase is not None:
        offsite.set_recovery_entropy(db, phrase)


def runs(db):
    return [dict(r) for r in db.execute("SELECT * FROM offsite_runs ORDER BY id")]


class Base(unittest.TestCase):
    """A fresh fake S3, the install's off-site state as new, the key file as it was, and an empty backups folder."""
    fake_args = {}

    def setUp(self):
        self.fake = fakes3.FakeS3(**self.fake_args)
        self.fake.start()
        self.addCleanup(self.fake.stop)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        reset_install(self.db)
        key_file = read(KEY_FILE)

        def keys_back():
            write(KEY_FILE, key_file)
            os.chmod(KEY_FILE, 0o600)
            crypto.keyring.reset()
        self.addCleanup(keys_back)
        crypto.keyring.reset()
        for p in glob.glob(os.path.join(FOLDER, "*")) + glob.glob(os.path.join(FOLDER, ".*")):
            shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
        offsite_jobs._stop.clear()


class Config(Base):
    """config(db): the off-site settings as the thread reads them, refused whole when any doesn't read back."""

    def test_off(self):
        self.assertIsNone(offsite_jobs.config(self.db))
        settings.put(self.db, "offsite.kind", "off")
        settings.put(self.db, "offsite.endpoint", "https://s3.us-west-004.backblazeb2.com")
        self.assertIsNone(offsite_jobs.config(self.db))

    def test_on(self):
        configure(self.db, self.fake)
        cfg = offsite_jobs.config(self.db)
        self.assertEqual(cfg._asdict(), {
            "kind": "s3", "endpoint": self.fake.url, "region": "us-west-004", "bucket": "my-sanguity", "prefix": "sanguity",
            "addressing": "path", "send": "every", "daily": 7, "weekly": 4, "monthly": 12, "deletes": "sanguity",
            "lock_days": 0, "check": "monthly", "limit_kbps": 0, "escrow": True})
        for k, v in (("send", "weekly"), ("keepDaily", 3), ("keepWeekly", 0), ("keepMonthly", 24), ("deletes", "storage"),
                     ("lockDays", 30), ("check", "off"), ("limitKbps", 500), ("escrow", False), ("addressing", "virtual")):
            settings.put(self.db, "offsite." + k, v)
        self.assertEqual(offsite_jobs.config(self.db)[6:], ("weekly", 3, 0, 24, "storage", 30, "off", 500, False))
        self.assertEqual(offsite_jobs.config(self.db).addressing, "virtual")

    def test_sftp_and_webdav_not_yet(self):
        for kind in ("sftp", "webdav"):
            settings.put(self.db, "offsite.kind", kind)
            with self.subTest(kind), self.assertRaises(offsite_jobs.Refused) as cm:
                offsite_jobs.config(self.db)
            self.assertEqual(str(cm.exception), "Off-site copies over SFTP or WebDAV aren't ready in this version.")
            self.assertEqual(str(cm.exception), offsite_jobs.Refused.NOT_YET)

    def test_settings_that_don_t_read_back(self):
        configure(self.db, self.fake)
        for key, text in (("offsite.bucket", "{not json"), ("offsite.kind", json.dumps("ftp")), ("offsite.escrow", "{not json")):
            with self.subTest(key), contextlib.redirect_stdout(io.StringIO()):   # (settings says which, once)
                self.db.execute(f"UPDATE settings SET value=? WHERE key=? AND {settings.INSTALL_ROWS}", (text, key))
                settings.forget_saved()
                with self.assertRaises(offsite_jobs.Refused) as cm:
                    offsite_jobs.config(self.db)
                self.assertEqual(str(cm.exception), "The off-site settings can't be read just now, so nothing is sent, "
                                                    "checked or deleted until they can be.")
                configure(self.db, self.fake)
        self.assertIsNotNone(offsite_jobs.config(self.db))
        with mock.patch.object(settings, "saved_unreadable", return_value="OperationalError"):   # weakened: a database that can't be read at all can't be made here; that state is settings' own (test_settings)
            with self.assertRaises(offsite_jobs.Refused) as cm:
                offsite_jobs.config(self.db)
            self.assertEqual(str(cm.exception), offsite_jobs.Refused.SETTINGS_UNREADABLE)

    def test_target_id(self):
        for endpoint, tid in V_T1.items():
            configure(self.db, endpoint=endpoint)
            self.assertEqual(offsite_jobs.target_id(offsite_jobs.config(self.db)), tid)
        self.assertEqual(V_T1["http://127.0.0.1:9000"],
                         hashlib.sha256(b"s3|http://127.0.0.1:9000|my-sanguity|sanguity").hexdigest())
        for k, v in (("bucket", "other-bucket"), ("prefix", "elsewhere"), ("endpoint", "http://127.0.0.1:9001")):
            configure(self.db, **{k: v})
            self.assertNotIn(offsite_jobs.target_id(offsite_jobs.config(self.db)), V_T1.values(), k)

    def test_hosts(self):
        self.assertEqual(offsite_jobs.hosts(), set())
        configure(self.db, self.fake)
        self.assertEqual(offsite_jobs.hosts(), {f"127.0.0.1:{self.fake.port}"})
        settings.put(self.db, "offsite.addressing", "virtual")
        self.assertEqual(offsite_jobs.hosts(), {f"my-sanguity.127.0.0.1:{self.fake.port}"})
        settings.put(self.db, "offsite.kind", "off")
        self.assertEqual(offsite_jobs.hosts(), set())

    def test_the_target(self):
        configure(self.db, self.fake)
        cfg = offsite_jobs.config(self.db)
        t = offsite_jobs.target(self.db, cfg, offsite_jobs.permit(self.db))
        self.assertEqual((t.host, t.region, t.key("x")), (f"127.0.0.1:{self.fake.port}", "us-west-004", "sanguity/x"))
        self.assertEqual(t.list(), [])
        offsite.set_storage_secret(self.db, None)
        with self.assertRaises(offsite_jobs.Refused) as cm:
            offsite_jobs.target(self.db, cfg, offsite_jobs.permit(self.db))
        self.assertEqual(str(cm.exception), "The storage's access key and secret key aren't set.")


class Runs(Base):
    """submit and run: one off-site run at a time, each a row of offsite_runs (the newest RUNS_KEPT kept), a failure
    its own sentence; and recover at start-up."""

    def test_one_at_a_time(self):
        rid = offsite_jobs.submit(self.db, "upload", actor=activity.COMMAND_LINE)
        for kind in ("upload", "list", "check"):
            with self.subTest(kind), self.assertRaises(offsite_jobs.Busy) as cm:
                offsite_jobs.submit(self.db, kind, name="sanguity-backup-20261211-030000.tar.gz")
            self.assertEqual(str(cm.exception), "Something off-site is running already. Wait for it to finish, then try again.")
        self.db.execute("UPDATE offsite_runs SET state='running' WHERE id=?", (rid,))
        self.assertRaises(offsite_jobs.Busy, offsite_jobs.submit, self.db, "list")
        self.db.execute("UPDATE offsite_runs SET state='done' WHERE id=?", (rid,))
        self.assertGreater(offsite_jobs.submit(self.db, "list"), rid)
        r = runs(self.db)
        self.assertEqual([(x["kind"], x["origin"], x["state"], x["created_name"]) for x in r],
                         [("upload", "manual", "done", "command line"), ("list", "manual", "queued", "scheduled backup")])

    def test_who_asked(self):
        rid = offsite_jobs.submit(self.db, "list", who={"id": None, "username": "ada"})
        self.assertEqual(runs(self.db)[-1]["created_name"], "ada")
        self.db.execute("UPDATE offsite_runs SET state='done' WHERE id=?", (rid,))
        offsite_jobs.submit(self.db, "upload", origin="schedule")
        self.assertEqual((runs(self.db)[-1]["created_name"], runs(self.db)[-1]["origin"]), ("scheduled backup", "schedule"))

    def test_rows_kept(self):
        self.assertEqual(offsite_jobs.RUNS_KEPT, 100)
        for _ in range(105):
            rid = offsite_jobs.submit(self.db, "list")
            self.db.execute("UPDATE offsite_runs SET state='done' WHERE id=?", (rid,))
        ids = [r["id"] for r in runs(self.db)]
        self.assertEqual(len(ids), 100)
        self.assertEqual(ids[-1], rid)

    def test_a_run_s_failure_is_its_own_sentence(self):
        rid = offsite_jobs.submit(self.db, "list")
        offsite_jobs.run(rid)
        r = runs(self.db)[-1]
        self.assertEqual((r["state"], r["message"]), ("failed", "Off-site copies are off."))
        self.assertIsNotNone(r["started"])
        self.assertIsNotNone(r["finished"])
        configure(self.db, self.fake)
        for raised, said in ((offsite_jobs.Refused(offsite_jobs.Refused.NOTHING_YET), "There's no backup to send yet."),
                             (offsite_s3.S3Error(offsite_s3.S3Error.SLOW_DOWN),
                              "The storage asked Sanguity to slow down. It tries again later.")):
            with self.subTest(said):
                rid = offsite_jobs.submit(self.db, "list")
                with mock.patch.object(offsite_jobs, "_list", side_effect=raised):   # weakened: a run's failure is what's tested; the list run itself has its own tests
                    offsite_jobs.run(rid)
                r = runs(self.db)[-1]
                self.assertEqual((r["state"], r["message"], r["stage"]), ("failed", said, None))
        rid = offsite_jobs.submit(self.db, "list")
        with mock.patch.object(offsite_jobs, "_list", side_effect=RuntimeError("zq7 the error's own words")), \
                self.assertLogs("sanguity.offsite", "ERROR") as logs:   # weakened: a run's failure is what's tested; the list run itself has its own tests
            offsite_jobs.run(rid)
        r = runs(self.db)[-1]
        self.assertEqual((r["state"], r["message"], r["stage"]), ("failed", "Something went wrong; the app's log says what.", None))
        self.assertEqual([l.getMessage() for l in logs.records], [f"off-site run {rid}"])
        self.assertNotIn("zq7", r["message"])
        offsite_jobs.run(rid)   # a run that isn't queued is never run again
        self.assertEqual(runs(self.db)[-1]["state"], "failed")

    def test_recover_marks_what_a_stop_left(self):
        for state in ("queued", "running", "done", "failed"):
            self.db.execute("""INSERT INTO offsite_runs(kind, origin, state, stage, created_name, created)
                               VALUES('upload', 'schedule', ?, 'sending', 'scheduled backup', 1)""", (state,))
        offsite_jobs.recover(self.db)
        self.assertEqual([(r["state"], r["message"], r["stage"], bool(r["finished"])) for r in runs(self.db)],
                         [("failed", INTERRUPTED, None, True), ("failed", INTERRUPTED, None, True),
                          ("done", None, "sending", False), ("failed", None, "sending", False)])
        self.assertEqual(offsite_jobs.Refused.INTERRUPTED, INTERRUPTED)

    def test_recover_remembers_keys(self):
        old = crypto.keyring.load()[0]
        self.db.execute("""INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state)
                           VALUES('t', 'sanguity-backup-20261211-030000.tar.gz', 1, 'x', ?, 1, 'present')""",
                        (offsite.outer_key_id(old),))
        crypto.add_key(KEY_FILE)
        crypto.keyring.reset()
        self.assertIsNone(dbm.meta_get(self.db, offsite.KEYS_META))
        offsite_jobs.recover(self.db)
        self.assertEqual(offsite._remembered(dbm.meta_get(self.db, offsite.KEYS_META)), [old])
        self.assertEqual(offsite_jobs.needed(self.db), {offsite.outer_key_id(old)})
        self.db.execute("UPDATE offsite_copies SET state='deleted'")
        self.assertEqual(offsite_jobs.needed(self.db), set())
        for state in ("missing", "expired"):
            self.db.execute("UPDATE offsite_copies SET state=?", (state,))
            self.assertEqual(offsite_jobs.needed(self.db), {offsite.outer_key_id(old)}, state)

    def test_recover_with_unreadable_keys(self):
        bad = crypto.enc("[")
        dbm.meta_set(self.db, offsite.KEYS_META, bad)
        with self.assertLogs("sanguity.offsite", "WARNING") as logs:
            offsite_jobs.recover(self.db)
        self.assertEqual([l.getMessage() for l in logs.records], ["off-site: " + offsite.KEYS_UNREADABLE])
        self.assertEqual(dbm.meta_get(self.db, offsite.KEYS_META), bad)

    def test_leftovers_go(self):
        self.assertEqual(offsite_jobs.TEMP, ".sanguity-offsite-")
        self.assertEqual(backup.OFFSITE_WORK, offsite_jobs.TEMP)
        work = tempfile.mkdtemp(prefix=offsite_jobs.TEMP, dir=FOLDER)
        write(os.path.join(work, "sanguity-backup-20261211-030000.tar.gz.sge"), b"zq7 sealed")
        a_file, a_link = os.path.join(FOLDER, ".sanguity-offsite-file"), os.path.join(FOLDER, ".sanguity-offsite-link")
        write(a_file, b"zq7")
        elsewhere = tempfile.mkdtemp(dir=TMP)
        os.symlink(elsewhere, a_link)
        backup.clean_leftovers()
        self.assertFalse(os.path.exists(work))
        self.assertTrue(os.path.isfile(a_file))
        self.assertTrue(os.path.islink(a_link))
        self.assertTrue(os.path.isdir(elsewhere))

    def test_the_thread(self):
        self.addCleanup(offsite_jobs._stop.clear)
        offsite_jobs.start()
        t = offsite_jobs._thread
        self.assertEqual((t.name, t.daemon), ("sanguity-offsite", True))
        self.assertIn(t, threading.enumerate())
        self.assertFalse(offsite_jobs._should_stop())
        offsite_jobs.stop()
        self.assertFalse(t.is_alive())
        self.assertTrue(offsite_jobs._should_stop())
        self.assertIsNone(offsite_jobs._thread)


if __name__ == "__main__":
    unittest.main()
