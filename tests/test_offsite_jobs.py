#!/usr/bin/env python3
"""Off-site backups (#156), slice 3: the off-site thread (server/offsite_jobs.py), against a fake S3 (tests/fakes3.py)
on 127.0.0.1 only. Its settings as it reads them; its runs, one at a time, and what a stop leaves behind; the older keys
copies need, remembered at start-up. Fictional keys and fictional data only.

  python3 tests/test_offsite_jobs.py
"""
import ast, base64, contextlib, datetime, glob, hashlib, io, json, logging, os, shutil, sys, tempfile, threading, time, unittest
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

from server import activity, atrest, backup, config, crypto, db as dbm, manage, net, offsite, offsite_jobs, offsite_s3, settings   # noqa: E402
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
    for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.KEYS_META, offsite.UID_META, offsite.LOCK_META, offsite_jobs.ENV_META):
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


def runs(db, kind=None):
    return [dict(r) for r in db.execute("SELECT * FROM offsite_runs WHERE ? IS NULL OR kind=? ORDER BY id", (kind, kind))]


def copies(db):
    return [dict(r) for r in db.execute("SELECT * FROM offsite_copies ORDER BY name")]


def noted(db, action):
    """(actor, detail) of each activity entry of action, oldest first."""
    return [(r["actor"], json.loads(crypto.dec(r["detail"])) if r["detail"] else None)
            for r in db.execute("SELECT actor, detail FROM activity WHERE action=? ORDER BY id", (action,))]


def sha256_of(p):
    return hashlib.sha256(read(p)).hexdigest()


def flip(path, at=None):
    data = bytearray(read(path))
    at = len(data) // 2 if at is None else at
    data[at] ^= 0x01
    write(path, bytes(data))


def leftovers():
    return glob.glob(os.path.join(FOLDER, ".sanguity-*"))


DAY = 86400
_TODAY = datetime.date.today()
D1, D2, D3, D4 = (f"{_TODAY - datetime.timedelta(days=n):%Y%m%d}-030000" for n in (4, 3, 2, 1))   # four backups' times,
# in the last 7 days: retention keeps them all
P2 = bytes(range(16, 32))   # another fictional phrase's
K9 = bytes([9]) * 32        # a fictional data key of another install's


def drop_line(path, key):
    """The key file without key's base64 line, as an admin deleting an old key would leave it."""
    line = base64.b64encode(key).decode()
    with open(path, encoding="ascii") as f:
        lines = f.read().splitlines()
    assert line in lines
    with open(path, "w", encoding="ascii") as f:
        f.write("\n".join(l for l in lines if l != line) + "\n")


def rotate():
    """A new data key first in the key file, as setup new-key does; the old one stays below it. Returns the new one."""
    crypto.add_key(KEY_FILE)
    crypto.keyring.reset()
    return crypto.keyring.load()[0]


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
            """The key file as it was; what the test sealed under a key it added, sealed again under the key file's
            own first (with the added keys below it meanwhile), so the next test reads the database as this one found it."""
            lines = lambda data: [l for l in data.decode().splitlines() if l.strip() and not l.startswith("#")]   # noqa: E731
            added = [l for l in lines(read(KEY_FILE)) if l not in lines(key_file)]
            if added:
                write(KEY_FILE, key_file + "".join(l + "\n" for l in added).encode())
                crypto.keyring.reset()
                atrest.seal_everything(self.db)
            write(KEY_FILE, key_file)
            os.chmod(KEY_FILE, 0o600)
            crypto.keyring.reset()
        self.addCleanup(keys_back)
        crypto.keyring.reset()
        for p in glob.glob(os.path.join(FOLDER, "*")) + glob.glob(os.path.join(FOLDER, ".*")):
            shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
        offsite_jobs._stop.clear()

    def backups(self, *stamps):
        """Local backups named for each stamp (YYYYMMDD-HHMMSS), made now; their names."""
        out = []
        for stamp in stamps:
            name = f"sanguity-backup-{stamp}.tar.gz"
            backup.create(FOLDER, name=name)
            out.append(name)
        return out

    def stored(self, name, bucket=fakes3.BUCKET):
        """The fake's object for the backup name, in the folder "sanguity"."""
        return self.fake.objects[bucket].get(f"sanguity/{name}.sge")

    def last(self, kind=None):
        return runs(self.db, kind)[-1]

    def ask(self, kind, now=None, **kw):
        """Queue a run and run it, as the thread would; its row."""
        rid = offsite_jobs.submit(self.db, kind, now=now, **kw)
        offsite_jobs.run(rid, now)
        r = dict(self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())
        r["result"] = json.loads(r["result"]) if r["result"] else None
        return r

    def envelope_puts(self):
        return [r for r in self.fake.seen("PUT", "object") if "/sanguity-keys" in r[1]]

    def envelope(self, name="sanguity-keys.sge", phrase=P1):
        return offsite.open_envelope(self.fake.objects[fakes3.BUCKET][f"sanguity/{name}"]["data"], phrase)

    def gone_at_the_storage(self, name):
        del self.fake.objects[fakes3.BUCKET][f"sanguity/{name}.sge"]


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

    def test_sftp_not_yet(self):
        settings.put(self.db, "offsite.kind", "sftp")
        with self.assertRaises(offsite_jobs.Refused) as cm:
            offsite_jobs.config(self.db)
        self.assertEqual(str(cm.exception), "Off-site copies over SFTP aren't ready in this version.")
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


def place(fake, **over):
    """The values Test connection is given for the fake S3, by the page's names."""
    return {"kind": "s3", "endpoint": fake.url, "region": fakes3.REGION, "bucket": fakes3.BUCKET, "prefix": "sanguity",
            "addressing": "path", "deletes": "sanguity", "lock_days": 0, **over}


SIGN_IN = {"access_key_id": fakes3.ACCESS_KEY_ID, "secret": fakes3.SECRET}


class Testing(Base):
    """(slice 4) Test connection of values not yet saved: at the typed host alone, under Outside connections'
    switches, noted, remembered for ten minutes when every step passed; a kept secret only for its own place."""

    def setUp(self):
        super().setUp()
        offsite_jobs._TESTED.clear()
        self.admin = {"id": None, "username": "ada"}

    def test_unsaved_values_are_tested_at_their_host_alone(self):
        got = offsite_jobs.test_values(self.db, place(self.fake), SIGN_IN, self.admin, "192.0.2.7")
        self.assertEqual([(s["step"], s["ok"]) for s in got["steps"]],
                         [("write", True), ("list", True), ("read", True), ("delete", True), ("lock", True)])
        self.assertEqual((got["ok"], got["lock_on"], got["steps"][-1]["lock"]), (True, False, False))
        contacts = [(r["purpose"], crypto.dec(r["host"])) for r in self.db.execute("SELECT * FROM outside_contacts")]
        self.assertEqual(contacts, [("Off-site backups", self.fake.host)])
        self.assertEqual(noted(self.db, "offsite.test"), [("ada", {"host": self.fake.host, "ok": True})])
        self.assertEqual(settings.stored(self.db, "install").keys() & set(OFFSITE_KEYS), set())
        self.assertIsNone(dbm.meta_get(self.db, offsite.SECRET_META))
        self.fake.lock = True
        got = offsite_jobs.test_values(self.db, place(self.fake, lock_days=30), SIGN_IN, self.admin)
        self.assertEqual((got["ok"], got["lock_on"], got["steps"][-1]["lock"]), (True, True, True))

    def test_a_storage_without_object_lock_s_request_can_be_set_up(self):
        """(off-site 8) As Cloudflare R2, or with a key that may not ask: a pass, but never "lock on"; with a lock asked
        for it isn't one."""
        for status, code in ((501, "NotImplemented"), (403, "AccessDenied")):
            with self.subTest(status=status):
                offsite_jobs._TESTED.clear()
                self.fake.fail("GET", "lock", status, code)
                got = offsite_jobs.test_values(self.db, place(self.fake, lock_days=30), SIGN_IN, self.admin)
                self.assertEqual((got["ok"], got["lock_on"]), (False, False))
                self.assertFalse(offsite_jobs.tested(place(self.fake), SIGN_IN))
                self.fake.fail("GET", "lock", status, code)
                got = offsite_jobs.test_values(self.db, place(self.fake), SIGN_IN, self.admin)
                self.assertEqual((got["ok"], got["lock_on"], got["steps"][-1]["lock"]), (True, False, False))
                self.assertTrue(offsite_jobs.tested(place(self.fake), SIGN_IN))

    def test_the_switches_govern_it(self):
        self.addCleanup(settings.forget_saved)
        self.addCleanup(settings.clear, self.db, ["outside.offsite"], "install")
        settings.put(self.db, "outside.offsite", False)
        settings.forget_saved()
        got = offsite_jobs.test_values(self.db, place(self.fake), SIGN_IN, self.admin)
        self.assertEqual(got["steps"], [{"step": "write", "ok": False, "said": f"Sanguity won't contact {self.fake.host}: "
                                         "Off-site backups is off under Outside connections."}])
        self.assertFalse(got["ok"])
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(noted(self.db, "offsite.test"), [("ada", {"host": self.fake.host, "ok": False})])
        self.assertFalse(offsite_jobs.tested(place(self.fake), SIGN_IN))

    def test_a_bad_value_is_refused_before_any_request(self):
        with self.assertRaises(settings.SettingError) as e:
            offsite_jobs.test_values(self.db, place(self.fake, endpoint="ftp://x"), SIGN_IN, self.admin)
        self.assertEqual(str(e.exception), settings.OFFSITE_ADDRESS)
        with self.assertRaises(ValueError) as e:
            offsite_jobs.test_values(self.db, place(self.fake), {"access_key_id": "has a space", "secret": "x"}, self.admin)
        self.assertEqual(str(e.exception), offsite.BAD_SIGN_IN)
        with self.assertRaises(offsite_jobs.Refused) as e:
            offsite_jobs.test_values(self.db, place(self.fake, kind="sftp"), SIGN_IN, self.admin)
        self.assertEqual(str(e.exception), offsite_jobs.Refused.NOT_YET)
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(noted(self.db, "offsite.test"), [])

    def test_tested_remembers_a_pass_for_ten_minutes(self):
        t = 1_000_000
        offsite_jobs.test_values(self.db, place(self.fake), SIGN_IN, self.admin, now=t)
        self.assertTrue(offsite_jobs.tested(place(self.fake), SIGN_IN, now=t))
        self.assertTrue(offsite_jobs.tested(place(self.fake, deletes="storage", lock_days=3), SIGN_IN, now=t + 600),
                        "what's kept and the lock aren't the place")
        self.assertFalse(offsite_jobs.tested(place(self.fake), SIGN_IN, now=t + 601))
        for other in ({"bucket": "another-bucket"}, {"prefix": "elsewhere"}, {"region": "us-east-1"},
                      {"addressing": "virtual"}, {"endpoint": "http://127.0.0.1:9"}):
            self.assertFalse(offsite_jobs.tested(place(self.fake, **other), SIGN_IN, now=t), other)
        self.assertFalse(offsite_jobs.tested(place(self.fake), {**SIGN_IN, "secret": "zq7AnotherFictionalSecret"}, now=t))
        self.assertFalse(offsite_jobs.tested(place(self.fake), {**SIGN_IN, "access_key_id": "ZQ7FICTIONALKEYID001"}, now=t))
        bad = {**SIGN_IN, "secret": "zq7WrongFictionalSecret"}
        got = offsite_jobs.test_values(self.db, place(self.fake), bad, self.admin, now=t)
        self.assertEqual((got["ok"], got["steps"][0]["said"]), (False, offsite_s3.S3Error.WRONG_SECRET))
        self.assertFalse(offsite_jobs.tested(place(self.fake), bad, now=t), "a failed test isn't remembered")
        self.fake.lock = False
        got = offsite_jobs.test_values(self.db, place(self.fake, bucket="my-sanguity", lock_days=30), SIGN_IN, self.admin,
                                       now=t + 1000)
        self.assertEqual((got["ok"], got["steps"][-1]["ok"]), (False, False))
        self.assertFalse(offsite_jobs.tested(place(self.fake), SIGN_IN, now=t + 1000), "nor one whose lock step failed")

    def test_the_saved_secret_only_for_its_own_place(self):
        configure(self.db, self.fake)
        settings.forget_saved()
        got = offsite_jobs.test_values(self.db, place(self.fake), None, self.admin)
        self.assertTrue(got["ok"], got)
        self.assertTrue(offsite_jobs.tested(place(self.fake), SIGN_IN))
        for other in ({"bucket": "another-bucket"}, {"endpoint": "http://127.0.0.1:9"}, {"addressing": "virtual"},
                      {"region": "us-east-1"}):
            n = len(self.fake.requests)
            with self.assertRaises(offsite_jobs.Refused) as e:
                offsite_jobs.test_values(self.db, place(self.fake, **other), None, self.admin)
            self.assertEqual(str(e.exception), offsite_jobs.Refused.NEW_SECRET)
            self.assertEqual(len(self.fake.requests), n, "nothing sent")
        got = offsite_jobs.test_values(self.db, place(self.fake, prefix="another-folder"), None, self.admin)
        self.assertTrue(got["ok"], "another folder at the same place may use it")
        offsite.set_storage_secret(self.db, None)
        with self.assertRaises(offsite_jobs.Refused) as e:
            offsite_jobs.test_values(self.db, place(self.fake), None, self.admin)
        self.assertEqual(str(e.exception), offsite_jobs.Refused.NO_SIGN_IN)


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
        with (mock.patch.object(offsite_jobs, "_list", side_effect=RuntimeError("zq7 the error's own words")),   # weakened: a run's failure is what's tested
              self.assertLogs("sanguity.offsite", "ERROR") as logs):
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


class Sending(Base):
    """Each backup sealed again and sent (R6): the first send the newest alone, then each newer one ("every"), or the
    newest once a day or a week; verified first; backoff after failures; a lock; the backups folder left clean."""

    def test_the_first_send_is_the_newest_only(self):
        names = self.backups(D1, D2, D3)
        configure(self.db, self.fake)
        made = offsite_jobs.run_due()
        ups = runs(self.db, "upload")
        self.assertEqual([(r["file"], r["state"], r["origin"], r["message"]) for r in ups],
                         [(names[-1], "done", "schedule", None)])
        self.assertIn(ups[0]["id"], made)
        obj = self.stored(names[-1])
        self.assertIsNotNone(obj)
        self.assertEqual([k for k in self.fake.keys() if k.endswith(".tar.gz.sge")], [f"sanguity/{names[-1]}.sge"])
        current = crypto.keyring.load()[0]
        (row,) = copies(self.db)
        self.assertEqual({k: row[k] for k in ("target", "name", "size", "sha256", "key_id", "state", "gone", "checked")},
                         {"target": offsite_jobs.target_id(offsite_jobs.config(self.db)), "name": names[-1],
                          "size": len(obj["data"]), "sha256": hashlib.sha256(obj["data"]).hexdigest(),
                          "key_id": offsite.outer_key_id(current), "state": "present", "gone": None, "checked": None})
        self.assertEqual(noted(self.db, "offsite.upload"),
                         [("scheduled backup", {"name": names[-1], "size": len(obj["data"])})])
        contacts = [(r["purpose"], crypto.dec(r["host"])) for r in self.db.execute("SELECT * FROM outside_contacts")]
        self.assertEqual(contacts, [("Off-site backups", self.fake.host)])
        # it opens to the very backup
        sealed, opened = os.path.join(TMP, "copy.sge"), os.path.join(TMP, names[-1])
        write(sealed, obj["data"])
        self.addCleanup(lambda: [os.remove(p) for p in (sealed, opened) if os.path.exists(p)])
        offsite.unseal_file(sealed, opened)
        self.assertEqual(read(opened), read(os.path.join(FOLDER, names[-1])))
        self.assertEqual(leftovers(), [])

    def test_every_sends_each_newer_one_oldest_first(self):
        self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        newer = self.backups(D2, D3)
        offsite_jobs.run_due()
        ups = runs(self.db, "upload")
        self.assertEqual([(r["file"], r["state"]) for r in ups],
                         [(f"sanguity-backup-{D1}.tar.gz", "done"), (newer[0], "done"), (newer[1], "done")])
        self.assertEqual([r["name"] for r in copies(self.db)], [f"sanguity-backup-{D1}.tar.gz"] + newer)
        offsite_jobs.run_due()
        self.assertEqual(len(runs(self.db, "upload")), 3, "nothing newer: nothing sent")

    def test_copies_dated_ahead_dont_hold_back_new_ones(self):
        """The clock was in 2099 for a while: a copy sent then doesn't stop today's backups from being sent."""
        for send in ("every", "daily"):
            with self.subTest(send):
                reset_install(self.db)
                for p in glob.glob(os.path.join(FOLDER, "sanguity-backup-*")):
                    os.remove(p)
                self.backups("20990101-030000")
                configure(self.db, self.fake, send=send)
                then = backup.made_at("sanguity-backup-20990101-030000.tar.gz")
                offsite_jobs.run_due(then + 60)
                self.assertEqual(len(copies(self.db)), 1)
                [name] = self.backups(D1)
                offsite_jobs.run_due()
                self.assertEqual([(r["file"], r["state"]) for r in runs(self.db, "upload")][1:], [(name, "done")])
                offsite_jobs.run_due()
                self.assertEqual(len(runs(self.db, "upload")), 2, "sent once")

    def test_a_lone_backup_dated_ahead_is_sent_once(self):
        """The only backup here is dated ahead of the clock: it's sent once, and again only while its copy isn't there whole."""
        for send in ("every", "daily", "weekly"):
            for older in (False, True):   # whether an ordinary copy was sent long before it
                with self.subTest(send, older=older):
                    reset_install(self.db)
                    for p in glob.glob(os.path.join(FOLDER, "sanguity-backup-*")):
                        os.remove(p)
                    configure(self.db, self.fake, send=send)
                    now, n = int(time.time()), 1
                    if older:
                        [name] = self.backups(D1)
                        offsite_jobs.run_due(now - 30 * DAY)
                        os.remove(os.path.join(FOLDER, name))
                        n = 2
                    self.backups("20990101-030000")
                    for look in range(4):
                        offsite_jobs.run_due(now + 60 * look)
                    n = n if send != "every" or not older else 1   # (with "every", one dated ahead waits beside an ordinary copy)
                    self.assertEqual([r["state"] for r in runs(self.db, "upload")], ["done"] * n)
                    if n == 1 + older:
                        for i, why in enumerate(("check_ok=0", "state='missing'"), start=1):
                            self.db.execute(f"UPDATE offsite_copies SET {why} WHERE name LIKE '%2099%'")
                            for look in range(3):
                                offsite_jobs.run_due(now + 600 * i + 60 * look)
                            self.assertEqual(len(runs(self.db, "upload")), n + i, why)

    def test_a_copy_sent_while_the_clock_was_ahead(self):
        """An ordinary backup, its time sent noted by a clock that was in 2099: the next day's or week's copy is sent when
        it's due by the time in the copy's name, and late is said."""
        for send in ("every", "daily", "weekly"):
            with self.subTest(send):
                reset_install(self.db)
                for p in glob.glob(os.path.join(FOLDER, "sanguity-backup-*")):
                    os.remove(p)
                [name] = self.backups(D1)
                configure(self.db, self.fake, send=send)
                offsite_jobs.run_due(backup.made_at("sanguity-backup-20990101-030000.tar.gz"))
                self.assertEqual([c["name"] for c in copies(self.db)], [name])
                made = backup.made_at(name)
                self.assertEqual(offsite_jobs.status(self.db, made + 60 * DAY)["state"], "late")
                self.backups(D2)
                offsite_jobs.run_due(made + 8 * DAY)
                self.assertEqual([r["file"] for r in runs(self.db, "upload")], [name, f"sanguity-backup-{D2}.tar.gz"])

    def test_daily_and_weekly_send_the_newest_once_due(self):
        for send, wait in (("daily", DAY), ("weekly", 7 * DAY)):
            with self.subTest(send):
                reset_install(self.db)
                for p in glob.glob(os.path.join(FOLDER, "sanguity-backup-*")):
                    os.remove(p)
                self.backups(D1)
                configure(self.db, self.fake, send=send)
                t0 = int(time.time())
                offsite_jobs.run_due(t0)
                self.assertEqual(len(runs(self.db, "upload")), 1)
                offsite_jobs.run_due(t0 + wait)
                self.assertEqual(len(runs(self.db, "upload")), 1, "no newer backup: nothing to send")
                self.backups(D2, D3)
                offsite_jobs.run_due(t0 + wait - 3600)
                self.assertEqual(len(runs(self.db, "upload")), 1, "not due yet")
                offsite_jobs.run_due(t0 + wait)
                self.assertEqual([r["file"] for r in runs(self.db, "upload")],
                                 [f"sanguity-backup-{D1}.tar.gz", f"sanguity-backup-{D3}.tar.gz"])
                self.assertEqual(self.last("upload")["state"], "done")
                offsite_jobs.run_due(t0 + 2 * wait - 1)
                self.assertEqual(len(runs(self.db, "upload")), 2)

    def test_backoff(self):
        self.backups(D1)
        configure(self.db, self.fake)
        self.fake.fail("PUT", "object", 403, "AccessDenied", times=9)
        t, said = int(time.time()), offsite_s3.S3Error.ACCESS_DENIED
        for gap in (0, 3600, 7200, 14400, 21600, 21600):
            with self.subTest(gap=gap):
                n = len(runs(self.db, "upload"))
                if gap:
                    offsite_jobs.run_due(t + gap - 1)
                    self.assertEqual(len(runs(self.db, "upload")), n, "not yet")
                t += gap
                offsite_jobs.run_due(t)
                self.assertEqual(len(runs(self.db, "upload")), n + 1)
                r = self.last("upload")
                self.assertEqual((r["state"], r["message"], r["finished"]), ("failed", said, t))
        self.assertEqual(noted(self.db, "offsite.fail"), [("scheduled backup", {"error": said})])
        self.assertEqual(copies(self.db), [])
        self.fake.faults.clear()
        offsite_jobs.run_due(t + 21600)
        self.assertEqual(self.last("upload")["state"], "done")
        self.fake.fail("PUT", "object", 403, "AccessDenied", times=1)
        self.backups(D2)
        offsite_jobs.run_due(t + 21601)
        self.assertEqual(self.last("upload")["state"], "failed")
        self.assertEqual(len(noted(self.db, "offsite.fail")), 2, "a new spell of failures, said again")

    def test_an_unverified_backup_isn_t_sent(self):
        (name,) = self.backups(D1)
        flip(os.path.join(FOLDER, name))
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        r = self.last("upload")
        self.assertEqual((r["state"], r["message"]),
                         ("failed", "That backup didn't pass its own check, so it wasn't sent. Check it under Backups."))
        self.assertEqual(self.fake.seen("PUT"), [])
        self.assertEqual(copies(self.db), [])
        self.assertEqual(leftovers(), [])

    def test_a_backup_gone_isn_t_sent(self):
        configure(self.db, self.fake)
        rid = offsite_jobs.submit(self.db, "upload")
        offsite_jobs.run(rid)
        self.assertEqual(self.last()["message"], "There's no backup to send yet.")
        rid = offsite_jobs.submit(self.db, "upload", name=f"sanguity-backup-{D1}.tar.gz", origin="schedule")
        offsite_jobs.run(rid)
        self.assertEqual(self.last()["message"], "That backup isn't in the backups folder any more.")
        self.assertEqual(self.fake.seen("PUT"), [])

    def test_no_room_to_seal(self):
        (name,) = self.backups(D1)
        size = os.path.getsize(os.path.join(FOLDER, name))
        configure(self.db, self.fake)
        with mock.patch.object(offsite_jobs.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(10 << 30, 10 << 30, 0)):   # weakened: a full disk can't be made in a test
            offsite_jobs.run_due()
        r = self.last("upload")
        need = -(-int(size * 1.1) // (1 << 20))
        self.assertEqual((r["state"], r["message"]), ("failed", "There isn't room in the backups folder to seal a copy: "
                                                                f"about {need} MB more is needed."))
        self.assertEqual(self.fake.seen("PUT"), [])
        self.assertEqual(leftovers(), [])

    def test_escrow_on_without_a_phrase_sends_nothing(self):
        self.backups(D1)
        configure(self.db, self.fake, phrase=None)
        self.assertEqual(offsite_jobs.run_due(), [])
        self.assertEqual(runs(self.db), [])
        rid = offsite_jobs.submit(self.db, "upload", actor=activity.COMMAND_LINE)
        offsite_jobs.run(rid)
        self.assertEqual(self.last()["message"], "Nothing is sent until a recovery phrase is made and confirmed, or the "
                                                 "key file is kept by hand instead.")
        self.assertEqual(self.fake.seen("PUT"), [])
        dbm.meta_set(self.db, offsite.RECOVERY_META, "zq7 not sealed")   # a phrase that can't be read: tried, and said
        offsite_jobs.run_due()
        self.assertEqual(self.last("upload")["message"], offsite.Refused.PHRASE_UNREADABLE)
        self.assertEqual(self.fake.seen("PUT"), [])

    def test_escrow_off_sends_without_an_envelope(self):
        self.backups(D1)
        configure(self.db, self.fake, escrow=False)
        offsite_jobs.run_due()
        self.assertEqual(self.last("upload")["state"], "done")
        self.assertEqual([k for k in self.fake.keys() if "sanguity-keys" in k], [])

    def test_a_local_backup_pruned_while_sent_still_arrives(self):
        (name,) = self.backups(D1)
        local = os.path.join(FOLDER, name)
        want = read(local)

        def prune(fake, bucket, key, query):
            if os.path.exists(local):
                os.remove(local)
        self.fake.on_put = prune
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        self.assertFalse(os.path.exists(local))
        self.assertEqual(self.last("upload")["state"], "done")
        sealed, opened = os.path.join(TMP, "pruned.sge"), os.path.join(TMP, name)
        write(sealed, self.stored(name)["data"])
        self.addCleanup(lambda: [os.remove(p) for p in (sealed, opened) if os.path.exists(p)])
        self.assertEqual(copies(self.db)[0]["sha256"], sha256_of(sealed))
        offsite.unseal_file(sealed, opened)
        self.assertEqual(read(opened), want)

    def test_a_backup_pruned_before_it_s_sealed_still_arrives(self):
        (name,) = self.backups(D1)
        local = os.path.join(FOLDER, name)
        want = read(local)
        verify = backup.verify

        def verify_then_prune(path, progress=None):
            got = verify(path, progress)
            os.remove(local)   # as backup.prune would, while the copy is checked
            return got
        configure(self.db, self.fake)
        with mock.patch.object(offsite_jobs.backup, "verify", side_effect=verify_then_prune):   # weakened: prune's timing can't be made otherwise; verify itself runs
            offsite_jobs.run_due()
        self.assertEqual(self.last("upload")["state"], "done")
        sealed, opened = os.path.join(TMP, "pruned2.sge"), os.path.join(TMP, name)
        write(sealed, self.stored(name)["data"])
        self.addCleanup(lambda: [os.remove(p) for p in (sealed, opened) if os.path.exists(p)])
        offsite.unseal_file(sealed, opened)
        self.assertEqual(read(opened), want)

    def test_nothing_left_in_the_backups_folder(self):
        self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        self.assertEqual(self.last("upload")["state"], "done")
        self.assertEqual(leftovers(), [])
        self.backups(D2)
        self.fake.fail("PUT", "object", 500, "InternalError", times=3)
        with mock.patch.object(offsite_s3, "WAITS", (0, 0)):   # weakened: the 2 and 8 seconds between tries aren't waited here
            offsite_jobs.run_due()
        self.assertEqual((self.last("upload")["state"], self.last("upload")["message"]),
                         ("failed", "The storage isn't answering just now (HTTP 500). Sanguity tries again later."))
        self.assertEqual(leftovers(), [])

    def test_a_lock_is_sent(self):
        self.fake.lock = True
        (name,) = self.backups(D1)
        configure(self.db, self.fake, lockDays=30)
        t = int(time.time())
        offsite_jobs.run_due(t)
        obj = self.stored(name)
        self.assertEqual((obj["mode"], obj["lock_until"]), ("COMPLIANCE", t + 30 * DAY))
        self.assertEqual(copies(self.db)[0]["uploaded"], t)

    def test_nothing_is_sent_as_locked_unless_the_storage_says_it_can_be(self):
        """(#156, off-site 8) The lock can be set after the test (Change how often and how long): where the bucket
        doesn't say it has object lock, the copy isn't sent, as the lock promised may be ignored there. The fake takes
        the lock's headers all along, as such a storage might."""
        self.fake.lock = True
        self.backups(D1)
        configure(self.db, self.fake, lockDays=30)
        off = lambda h, *_a: self.fake._error(h, 404, "ObjectLockConfigurationNotFoundError")   # noqa: E731
        unsaid = lambda h, *_a: self.fake._error(h, 501, "NotImplemented")   # noqa: E731
        t = int(time.time())
        for answer, said in ((unsaid, offsite_s3.LOCK_UNKNOWN_ASKED), (off, offsite_s3.LOCK_OFF_ASKED)):
            with self.subTest(said=said):
                self.fake._on_lock = answer
                r = self.ask("upload", now=t)
                self.assertEqual((r["state"], r["message"]), ("failed", said))
                self.assertEqual(self.fake.seen("PUT"), [])
                self.assertEqual(offsite.lock_days_at(offsite.lock_most(self.db), t), 0, "no lock noted either")
        del self.fake._on_lock
        self.assertEqual(self.ask("upload", now=t)["state"], "done")
        n = len(self.envelope_puts())
        self.fake._on_lock = unsaid   # (a key envelope written on its own too)
        r = self.ask("rekey", now=t + 5)
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_s3.LOCK_UNKNOWN_ASKED))
        self.assertEqual(len(self.envelope_puts()), n)

    def test_a_backup_wakes_the_thread(self):
        from server import backup_jobs
        with mock.patch.object(offsite_jobs, "wake") as woken:   # weakened: only that it's called
            rid = backup_jobs.submit(self.db, "backup")
            woken.assert_not_called()
            backup_jobs.run(rid)
        woken.assert_called_once_with()
        self.assertEqual(self.db.execute("SELECT state FROM backup_runs WHERE id=?", (rid,)).fetchone()[0], "done")

    def test_manual_send_is_the_newest(self):
        names = self.backups(D1, D2)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        newest = self.backups(D3, D4)[-1]
        rid = offsite_jobs.submit(self.db, "upload", actor=activity.COMMAND_LINE)
        offsite_jobs.run(rid)
        r = self.last("upload")
        self.assertEqual((r["id"], r["file"], r["state"], r["origin"]), (rid, newest, "done", "manual"))
        self.assertEqual(noted(self.db, "offsite.upload")[-1][0], "command line")
        self.assertIsNone(self.stored(f"sanguity-backup-{D3}.tar.gz"))
        self.assertEqual(names[-1], copies(self.db)[0]["name"])

    def test_another_target_starts_afresh(self):
        self.backups(D1, D2)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        newer = self.backups(D3, D4)
        self.fake.objects["other-sanguity"] = {}
        settings.put(self.db, "offsite.bucket", "other-sanguity")
        offsite_jobs.run_due()
        self.assertEqual([r["file"] for r in runs(self.db, "upload")], [f"sanguity-backup-{D2}.tar.gz", newer[-1]])
        self.assertEqual(sorted(self.fake.objects["other-sanguity"]), [f"sanguity/{newer[-1]}.sge", "sanguity/sanguity-keys.sge"])
        self.assertEqual(len({r["target"] for r in copies(self.db)}), 2)


class Listing(Base):
    """Each list run (and each send) lists the folder whole, and marks what's gone: missing, or with the storage
    deleting old copies, expired when older than the oldest still there (Q6). A listing that isn't whole changes
    nothing."""

    def test_a_copy_gone_is_missing_and_said_once(self):
        a, = self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        b, = self.backups(D2)
        offsite_jobs.run_due()
        self.gone_at_the_storage(a)
        t = int(time.time())
        r = self.ask("list", now=t)
        self.assertEqual((r["state"], r["result"]["copies"], r["result"]["missing"]), ("done", 1, 1))
        rows = {c["name"]: c for c in copies(self.db)}
        self.assertEqual((rows[a]["state"], rows[a]["gone"]), ("missing", t))
        self.assertEqual((rows[b]["state"], rows[b]["gone"]), ("present", None))
        self.assertEqual(noted(self.db, "offsite.missing"), [("scheduled backup", {"n": 1})])
        self.ask("list")
        self.assertEqual(len(noted(self.db, "offsite.missing")), 1, "said once")
        self.assertEqual(offsite_jobs.needed(self.db), {rows[a]["key_id"]}, "a copy missing still needs its key")

    def test_a_missing_copy_that_comes_back(self):
        a, = self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        kept = self.stored(a)
        self.gone_at_the_storage(a)
        self.ask("list")
        self.assertEqual(copies(self.db)[0]["state"], "missing")
        self.fake.objects[fakes3.BUCKET][f"sanguity/{a}.sge"] = kept
        self.ask("list")
        self.assertEqual((copies(self.db)[0]["state"], copies(self.db)[0]["gone"]), ("present", None))

    def test_storage_mode_expired(self):
        configure(self.db, self.fake, deletes="storage")
        names = []
        for stamp in (D1, D2, D3, D4):
            names += self.backups(stamp)
            offsite_jobs.run_due()
        self.assertEqual([c["state"] for c in copies(self.db)], ["present"] * 4)
        self.gone_at_the_storage(names[0])   # the oldest: the storage's own rule
        self.gone_at_the_storage(names[2])   # one in the middle: not a lifecycle rule
        r = self.ask("list")
        self.assertEqual([c["state"] for c in copies(self.db)], ["expired", "present", "missing", "present"])
        self.assertEqual(r["result"]["missing"], 1)
        self.assertEqual(noted(self.db, "offsite.missing"), [("scheduled backup", {"n": 1})])
        configure(self.db, self.fake, deletes="sanguity")
        self.db.execute("UPDATE offsite_copies SET state='present', gone=NULL")
        self.ask("list")
        self.assertEqual([c["state"] for c in copies(self.db)], ["missing", "present", "missing", "present"],
                         "while Sanguity deletes, a copy gone is always missing")

    def test_an_incomplete_listing_changes_nothing(self):
        for stamp in (D1, D2):
            self.backups(stamp)
            configure(self.db, self.fake)
            offsite_jobs.run_due()
        before, puts = copies(self.db), len(self.envelope_puts())
        self.gone_at_the_storage(f"sanguity-backup-{D1}.tar.gz")
        self.fake.page, self.fake.drop_token = 1, True
        r = self.ask("list")
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_s3.S3Error.LIST_INCOMPLETE))
        self.assertEqual(copies(self.db), before)
        self.assertEqual(len(self.envelope_puts()), puts)
        self.assertEqual(noted(self.db, "offsite.missing"), [])

    def test_sent_but_not_listed(self):
        name, = self.backups(D1)
        configure(self.db, self.fake)
        self.fake.fail("GET", "list", 403, "AccessDenied")
        r = self.ask("upload")
        self.assertEqual((r["state"], r["message"]), ("done", "Sent. The storage's list couldn't be read afterwards, so "
                                                              "nothing old was deleted."))
        self.assertIs(r["result"]["listed"], False)
        self.assertIsNotNone(self.stored(name))
        self.assertEqual(self.envelope_puts(), [])

    def test_a_list_run_daily(self):
        self.backups(D1)
        configure(self.db, self.fake)
        t = int(time.time())
        offsite_jobs.run_due(t)
        self.assertEqual([r["kind"] for r in runs(self.db)], ["upload", "prune", "list"])
        offsite_jobs.run_due(t + offsite_jobs.LIST_EVERY - 1)
        self.assertEqual(len(runs(self.db, "list")), 1)
        offsite_jobs.run_due(t + offsite_jobs.LIST_EVERY)
        self.assertEqual(len(runs(self.db, "list")), 2)
        self.assertEqual(self.last("list")["state"], "done")


class Envelope(Base):
    """The key envelope (escrow on, phrase P1): written after the first copy, with every key a copy kept needs;
    rewritten only on a change or once REFRESH old; a new number each time under a lock; never over one this phrase
    can't open (Q5); another writer's within the lease holds off deletes and keeps its keys; read back after each write."""

    def send(self, stamp, now=None, **over):
        self.backups(stamp)
        configure(self.db, self.fake, **over)
        return offsite_jobs.run_due(now)

    def test_written_after_the_first_copy(self):
        t = int(time.time())
        self.send(D1, t)
        env = self.envelope()
        self.assertEqual(env["keys"], [crypto.keyring.load()[0]])
        self.assertEqual((env["writer"], env["updated"]), (offsite.install_uid(self.db), t))
        self.assertEqual(len(self.envelope_puts()), 1)
        r = self.last("upload")
        self.assertEqual(r["result"] and json.loads(r["result"]),
                         {"name": f"sanguity-backup-{D1}.tar.gz", "size": copies(self.db)[0]["size"],
                          "lease": False, "future": None, "missing_keys": 0, "keys_unreadable": False,
                          "envelope": "sanguity-keys.sge"})

    def test_holds_the_older_keys_copies_need(self):
        k1 = crypto.keyring.load()[0]
        self.send(D1)
        k2 = rotate()
        self.send(D2)
        self.assertEqual(self.envelope()["keys"], [k2, k1])
        atrest.seal_everything(self.db)   # as the app's start does after a rotation, before the old line can go
        drop_line(KEY_FILE, k1)
        crypto.keyring.reset()
        offsite_jobs.recover(self.db)
        self.send(D3)
        self.assertEqual(self.envelope()["keys"], [k2, k1], "k1 from offsite.keys: a copy still needs it")
        r = self.ask("rekey")
        self.assertEqual(r["state"], "done")
        self.assertEqual(self.envelope()["keys"], [k2, k1])
        # the oldest copy opens with the envelope's keys alone
        name = f"sanguity-backup-{D1}.tar.gz"
        sealed, opened = os.path.join(TMP, "k1.sge"), os.path.join(TMP, name)
        write(sealed, self.stored(name)["data"])
        self.addCleanup(lambda: [os.remove(p) for p in (sealed, opened) if os.path.exists(p)])
        offsite.unseal_file(sealed, opened, data_keys=self.envelope()["keys"])
        self.assertEqual(read(opened), read(os.path.join(FOLDER, name)))

    def test_not_rewritten_without_a_change(self):
        t = int(time.time())
        self.send(D1, t)
        self.assertEqual(len(self.envelope_puts()), 1)
        self.ask("list", now=t + 60)
        self.ask("list", now=t + offsite_jobs.REFRESH - 1)
        self.assertEqual(len(self.envelope_puts()), 1)
        self.ask("list", now=t + offsite_jobs.REFRESH)
        self.assertEqual(len(self.envelope_puts()), 2)
        self.assertEqual(self.envelope()["updated"], t + offsite_jobs.REFRESH)
        self.assertEqual(offsite_jobs.REFRESH, 7 * DAY // 2)

    def test_lock_mode_writes_the_next_number(self):
        self.fake.lock = True
        t = int(time.time())
        self.send(D1, t, lockDays=30)
        self.assertEqual([k for k in self.fake.keys() if "sanguity-keys" in k], ["sanguity/sanguity-keys-1.sge"])
        self.ask("rekey", now=t + 5)
        self.assertEqual([k for k in self.fake.keys() if "sanguity-keys" in k],
                         ["sanguity/sanguity-keys-1.sge", "sanguity/sanguity-keys-2.sge"])
        objs = self.fake.objects[fakes3.BUCKET]
        self.assertEqual([(objs[f"sanguity/sanguity-keys-{n}.sge"]["mode"], objs[f"sanguity/sanguity-keys-{n}.sge"]["lock_until"])
                          for n in (1, 2)], [("COMPLIANCE", t + 30 * DAY), ("COMPLIANCE", t + 5 + 30 * DAY)])
        self.assertEqual(self.envelope("sanguity-keys-2.sge")["updated"], t + 5)

    def test_an_envelope_this_phrase_can_t_open_is_never_overwritten(self):
        t = int(time.time())
        theirs = offsite.seal_envelope(P2, [K9], "other", t)
        self.fake.put_object("sanguity/sanguity-keys.sge", theirs)
        self.send(D1, t)
        self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], theirs)
        self.assertEqual(self.envelope("sanguity-keys-1.sge")["keys"], [crypto.keyring.load()[0]])
        self.assertEqual(self.envelope("sanguity-keys.sge", P2)["keys"], [K9])
        self.assertIs(json.loads(self.last("upload")["result"])["lease"], True)
        r = self.ask("list", now=t + 6 * DAY)
        self.assertIs(r["result"]["lease"], True)
        r = self.ask("list", now=t + 8 * DAY)
        self.assertIs(r["result"]["lease"], False, "its LastModified is older than the lease")
        self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], theirs)
        self.assertEqual(r["result"]["envelope"], "sanguity-keys-1.sge", "ours, rewritten in its own place")

    def test_an_object_too_large_to_be_an_envelope_holds_the_lease(self):   # Q5 (b): an envelope that doesn't open
        configure(self.db, self.fake)
        names = Pruning.seed(self, range(1, 425, 7))   # copies retention would otherwise delete
        too_large = b"z" * (offsite_s3.SMALL_MOST + 1)
        self.fake.put_object("sanguity/sanguity-keys.sge", too_large, at=int(time.time()))
        Pruning.send_now(self)
        self.assertIs(json.loads(self.last("upload")["result"])["lease"], True)
        r = self.last("prune")
        self.assertEqual((r["state"], r["message"], json.loads(r["result"])["deleted"]), ("done", offsite_jobs.Refused.LEASE, 0))
        self.assertEqual(self.fake.seen("DELETE"), [])
        self.assertEqual(Pruning.present(self)[:-1], names)
        self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], too_large, "never overwritten")

    def test_another_writer_with_the_same_phrase_holds_the_lease_and_keeps_its_keys(self):
        t = int(time.time())
        theirs = offsite.seal_envelope(P1, [K9], "other", t - DAY)
        self.fake.put_object("sanguity/sanguity-keys.sge", theirs)
        self.send(D1, t)
        r = json.loads(self.last("upload")["result"])
        self.assertEqual((r["lease"], r["envelope"]), (True, "sanguity-keys-1.sge"))
        self.assertEqual(self.envelope("sanguity-keys-1.sge")["keys"], [crypto.keyring.load()[0], K9])
        self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], theirs, "never overwritten")
        r = self.ask("list", now=t + 6 * DAY)   # their lease ends 7 days after they wrote
        self.assertIs(r["result"]["lease"], False)
        self.assertEqual(self.envelope("sanguity-keys-1.sge")["keys"], [crypto.keyring.load()[0]],
                         "past their lease, their keys aren't kept for them")

    def test_a_future_envelope_warns(self):
        t = int(time.time())
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K9], "other", t + 3 * DAY))
        self.send(D1, t)
        r = json.loads(self.last("upload")["result"])
        self.assertEqual((r["lease"], r["future"]), (True, t + 3 * DAY))
        self.fake.objects[fakes3.BUCKET].clear()
        self.fake.put_object("sanguity/sanguity-keys.sge", b"zq7 not an envelope", at=t + 3 * DAY)
        r = self.ask("list", now=t)
        self.assertEqual((r["result"]["lease"], r["result"]["future"]), (True, t + 3 * DAY), "its LastModified, unopened")

    def test_more_than_64_keys_fails_and_writes_nothing(self):
        self.send(D1)
        before = self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"]
        keys = [hashlib.sha256(b"zq7 key %d" % i).digest() for i in range(64)]
        for i, k in enumerate(keys):
            self.db.execute("""INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state)
                               VALUES('elsewhere', ?, 1, 'x', ?, 1, 'present')""",
                            (f"sanguity-backup-2025{i:04d}-000000.tar.gz", offsite.outer_key_id(k)))
        dbm.meta_set(self.db, offsite.KEYS_META, crypto.enc(json.dumps([base64.b64encode(k).decode() for k in keys])))
        r = self.ask("rekey")
        self.assertEqual((r["state"], r["message"]), ("failed", "The key envelope holds at most 64 keys, and the copies "
                         "kept need more, so it wasn't written. Delete off-site copies made before older key rotations, "
                         "then try again."))
        self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], before)
        self.assertEqual(len(offsite._remembered(dbm.meta_get(self.db, offsite.KEYS_META))), 64, "none trimmed")

    def test_unreadable_older_keys(self):
        bad = crypto.enc("[")
        dbm.meta_set(self.db, offsite.KEYS_META, bad)
        self.send(D1)
        r = self.last("upload")
        self.assertEqual((r["state"], json.loads(r["result"])["keys_unreadable"]), ("done", True))
        self.assertEqual(self.envelope_puts(), [])
        self.assertEqual(dbm.meta_get(self.db, offsite.KEYS_META), bad)

    def test_read_back(self):
        def alter(fake, bucket, key, query):
            if "sanguity-keys" in key:
                d = fake.objects[bucket][key]["data"]
                fake.objects[bucket][key]["data"] = d[:-1] + bytes([d[-1] ^ 1])
        self.fake.on_put = alter
        self.send(D1)
        r = self.last("upload")
        self.assertEqual((r["state"], r["message"]), ("failed", "The key envelope read back from the storage wasn't the one written."))
        self.assertEqual(copies(self.db)[0]["state"], "present", "the copy itself was sent")

    def test_missing_keys_warn(self):
        self.db.execute("""INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state)
                           VALUES('elsewhere', 'sanguity-backup-20250101-000000.tar.gz', 1, 'x', 'deadbeef', 1, 'present')""")
        self.send(D1)
        self.assertEqual(json.loads(self.last("upload")["result"])["missing_keys"], 1)

    def test_escrow_off_no_envelope_and_no_lease(self):
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P2, [K9], "other", int(time.time())))
        self.send(D1, escrow=False)
        r = json.loads(self.last("upload")["result"])
        self.assertEqual((r["lease"], r["envelope"]), (False, None))
        self.assertEqual(self.envelope_puts(), [])


class Pruning(Base):
    """Old copies deleted by retention (offsite.keep, 7 days, 4 weeks, 12 months), right after a copy is sent: only
    while Sanguity deletes them, only what the table knows and the listing shows, never after a failed upload, under a
    lease, when keep refuses, a copy still locked, or the newest that passed its check."""

    def seed(self, days, key=None, **row):
        """Copies at the storage and in the table, of backups made at midnight `days` days ago each (none today):
        their names, oldest first."""
        tid = offsite_jobs.target_id(offsite_jobs.config(self.db))
        kid = offsite.outer_key_id(key or crypto.keyring.load()[0])
        today = datetime.date.today()
        names = []
        for d in sorted(set(days), reverse=True):
            name = f"sanguity-backup-{today - datetime.timedelta(days=d):%Y%m%d}-000000.tar.gz"
            data = b"zq7 a fictional sealed copy of " + name.encode()
            self.fake.put_object(f"sanguity/{name}.sge", data)
            self.db.execute("""INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state, checked, check_ok)
                               VALUES(?, ?, ?, ?, ?, ?, 'present', ?, ?)""",
                            (tid, name, len(data), hashlib.sha256(data).hexdigest(), kid,
                             row.get("uploaded", backup.made_at(name)), row.get("checked"), row.get("check_ok")))
            names.append(name)
        return names

    def send_now(self, now=None):
        """A backup made now, sent by the schedule's tick (which prunes after it)."""
        backup.create(FOLDER)
        return offsite_jobs.run_due(now)

    def present(self):
        return [c["name"] for c in copies(self.db) if c["state"] == "present"]

    def test_grandfather_father_son(self):
        configure(self.db, self.fake)
        names = self.seed(range(1, 425, 3))
        self.send_now()
        names.append(copies(self.db)[-1]["name"])
        kept = offsite.keep(names, datetime.date.today(), 7, 4, 12)
        gone = set(names) - kept
        self.assertGreater(len(gone), 50)
        r = self.last("prune")
        self.assertEqual((r["state"], r["origin"], json.loads(r["result"])["deleted"]), ("done", "schedule", len(gone)))
        self.assertEqual(set(self.present()), kept)
        self.assertEqual({c["name"] for c in copies(self.db) if c["state"] == "deleted"}, gone)
        self.assertTrue(all(c["gone"] for c in copies(self.db) if c["state"] == "deleted"))
        self.assertEqual({k[len("sanguity/"):-len(".sge")] for k in self.fake.keys() if k.endswith(".tar.gz.sge")}, kept)
        self.assertEqual(noted(self.db, "offsite.prune"), [("scheduled backup", {"deleted": len(gone)})])
        self.assertEqual([r["kind"] for r in runs(self.db)], ["upload", "prune", "list", "check"],
                         "the module's order; a check too, as the first copies there were sent over a month ago")
        self.assertEqual((self.last("check")["file"], self.last("check")["ok"]), (names[-1], 1), self.last("check")["message"])
        dels = [r[1] for r in self.fake.seen("DELETE", "object")]
        self.assertEqual(dels, sorted(dels), "oldest first")

    def test_the_newest_checked_copy_is_kept(self):
        configure(self.db, self.fake)
        old = self.seed([400], checked=1, check_ok=1)
        older = self.seed([410, 420])
        self.send_now()
        self.assertIn(old[0], self.present())
        self.assertNotIn(older[0], self.present())
        self.assertIn(f"sanguity/{old[0]}.sge", self.fake.keys())

    def test_a_locked_copy_is_kept(self):
        self.fake.lock = True
        configure(self.db, self.fake, lockDays=30)
        t = int(time.time())
        locked = self.seed([400], uploaded=t - DAY)
        free = self.seed([410], uploaded=t - 31 * DAY)
        self.send_now(t)
        self.assertEqual(self.present()[0], locked[0])
        self.assertNotIn(free[0], self.present())

    def test_nothing_after_a_failed_upload(self):
        configure(self.db, self.fake)
        names = self.seed(range(1, 425, 7))
        self.fake.fail("PUT", "object", 403, "AccessDenied")
        self.send_now()
        self.assertEqual(self.last("upload")["state"], "failed")
        self.assertEqual(runs(self.db, "prune"), [])
        self.assertEqual(self.fake.seen("DELETE"), [])
        self.assertEqual(self.present(), names)

    def test_storage_mode_never_deletes(self):
        configure(self.db, self.fake, deletes="storage")
        names = self.seed(range(1, 425, 7))
        self.send_now()
        self.assertEqual(self.last("upload")["state"], "done")
        self.assertEqual(runs(self.db, "prune"), [])
        self.assertEqual(self.fake.seen("DELETE"), [])
        r = self.ask("prune")
        self.assertEqual((r["state"], r["result"]["deleted"]), ("done", 0))
        self.assertEqual(self.fake.seen("DELETE"), [])
        self.assertEqual(self.present()[:-1], names)

    def test_nothing_under_a_lease(self):
        configure(self.db, self.fake)
        names = self.seed(range(1, 425, 7))
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K9], "other", int(time.time()) - DAY))
        self.send_now()
        r = self.last("prune")
        self.assertEqual((r["state"], r["message"], json.loads(r["result"])["deleted"]), ("done", offsite_jobs.Refused.LEASE, 0))
        self.assertEqual(self.fake.seen("DELETE"), [])
        self.assertEqual(self.present()[:-1], names)
        self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"] = offsite.seal_envelope(
            P1, [K9], "other", int(time.time()) + 3 * DAY)
        r = self.ask("prune")
        self.assertEqual((r["state"], r["message"], r["result"]["deleted"]), ("done", offsite_jobs.Refused.LEASE, 0),
                         "a future-dated envelope holds them off too")
        self.assertEqual(self.fake.seen("DELETE"), [])

    def test_nothing_when_keys_can_t_be_read(self):
        configure(self.db, self.fake)
        names = self.seed(range(1, 425, 7))
        dbm.meta_set(self.db, offsite.KEYS_META, crypto.enc("["))
        self.send_now()
        r = self.last("prune")
        self.assertEqual((r["state"], r["message"], json.loads(r["result"])["deleted"]),
                         ("done", offsite_jobs.Refused.KEYS_UNREADABLE, 0))
        self.assertEqual(self.fake.seen("DELETE"), [])
        self.assertEqual(self.present()[:-1], names)

    def test_nothing_when_keep_refuses(self):
        configure(self.db, self.fake)
        names = self.seed(range(1, 425, 7))
        with mock.patch.object(offsite_jobs.offsite, "keep", side_effect=ValueError("zq7 a name")), \
                self.assertLogs("sanguity.offsite", "WARNING") as logs:   # weakened: keep raising is what's tested; its own tests are test_offsite's
            self.send_now()
        r = self.last("prune")
        self.assertEqual((r["state"], r["message"]), ("failed", "Which copies to keep couldn't be worked out, so nothing was deleted."))
        self.assertEqual([l.getMessage() for l in logs.records],
                         ["off-site: which copies to keep couldn't be worked out (ValueError); nothing was deleted"])
        self.assertEqual(self.fake.seen("DELETE"), [])
        self.assertEqual(self.present()[:-1], names)

    def test_only_what_the_table_knows(self):
        configure(self.db, self.fake)
        self.seed(range(1, 425, 7))
        stray = "sanguity/sanguity-backup-20250101-000000.tar.gz.sge"
        self.fake.put_object(stray, b"zq7 not ours")
        self.fake.put_object("sanguity/notes.txt", b"zq7 the admin's")
        gone = self.seed([430])
        self.gone_at_the_storage(gone[0])   # in the table, not at the storage: never asked to be deleted
        self.send_now()
        self.assertGreater(json.loads(self.last("prune")["result"])["deleted"], 10)
        self.assertIn(stray, self.fake.keys())
        self.assertIn("sanguity/notes.txt", self.fake.keys())
        self.assertNotIn(f"/my-sanguity/sanguity/{gone[0]}.sge", [r[1] for r in self.fake.seen("DELETE")])

    def test_a_refused_delete(self):
        configure(self.db, self.fake)
        names = self.seed([400, 410, 420])
        self.fake.objects[fakes3.BUCKET][f"sanguity/{names[1]}.sge"]["lock_until"] = time.time() + DAY   # it refuses
        self.send_now()
        r = self.last("prune")
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_s3.S3Error.NO_DELETE))
        states = {c["name"]: c["state"] for c in copies(self.db)}
        self.assertEqual([states[n] for n in names], ["deleted", "present", "present"])
        self.assertEqual(noted(self.db, "offsite.prune"), [("scheduled backup", {"deleted": 1})])

    def test_a_key_no_copy_needs_leaves_the_envelope(self):
        configure(self.db, self.fake)
        k1 = crypto.keyring.load()[0]
        self.seed([400])
        k2 = rotate()
        offsite_jobs.recover(self.db)   # as the app's start after setup new-key: k1 remembered, a copy needs it
        atrest.seal_everything(self.db)
        drop_line(KEY_FILE, k1)
        crypto.keyring.reset()
        self.assertEqual(offsite._remembered(dbm.meta_get(self.db, offsite.KEYS_META)), [k1])
        self.send_now()
        self.assertEqual(json.loads(self.last("prune")["result"])["deleted"], 1)
        self.assertEqual(self.envelope()["keys"], [k2])
        self.assertIsNone(dbm.meta_get(self.db, offsite.KEYS_META))


class Locks(Base):
    """(slice 4, Q6 a) The lock high-water mark: lowering "Lock each copy for" never lets a copy the storage still locks
    be chosen for deleting; the mark resets once its last lock has ended; a restore keeps today's; one that can't be
    read protects every copy from the last 365 days."""
    seed, present = Pruning.seed, Pruning.present

    def test_a_lower_lock_still_protects_what_was_locked(self):
        self.fake.lock = True
        configure(self.db, self.fake, lockDays=30, keepDaily=0, keepWeekly=0, keepMonthly=0, check="off")
        t = int(time.time())
        a, = self.backups(D1)
        offsite_jobs.run_due(t)
        self.assertEqual(self.present(), [a])
        self.assertEqual(json.loads(dbm.meta_get(self.db, offsite.LOCK_META)), {"days": 30, "until": t + 30 * DAY})
        settings.put(self.db, "offsite.lockDays", 7)
        settings.forget_saved()
        b, = self.backups(D2)
        offsite_jobs.run_due(t + 10 * DAY)
        self.assertEqual(self.last("prune")["state"], "done", self.last("prune")["message"])
        self.assertEqual(self.present(), [a, b], "the copy locked for 30 days is kept at +10 days")
        self.assertEqual([r for r in self.fake.seen("DELETE", "object") if a in r[1]], [], "and sent no DELETE")
        self.assertEqual(json.loads(dbm.meta_get(self.db, offsite.LOCK_META)), {"days": 30, "until": t + 30 * DAY})
        self.assertEqual(offsite_jobs.locked(self.db, offsite_jobs.config(self.db), copies(self.db)[0], t + 10 * DAY),
                         t + 30 * DAY)
        for o in self.fake.objects[fakes3.BUCKET].values():   # at the storage, every lock ended
            o["lock_until"] = None
        c, = self.backups(D3)
        offsite_jobs.run_due(t + 31 * DAY)
        self.assertEqual(self.last("prune")["state"], "done", self.last("prune")["message"])
        self.assertEqual(self.present(), [c], "at +31 days both may go")
        self.assertEqual(json.loads(dbm.meta_get(self.db, offsite.LOCK_META)), {"days": 7, "until": t + 38 * DAY})

    def test_the_mark_resets_once_passed(self):
        t = 1_000_000
        offsite.note_lock(self.db, 30, t + 30 * DAY, t)
        self.assertEqual(offsite.lock_most(self.db), {"days": 30, "until": t + 30 * DAY})
        offsite.note_lock(self.db, 7, t + 8 * DAY, t + DAY)
        self.assertEqual(offsite.lock_most(self.db), {"days": 30, "until": t + 30 * DAY}, "never shortened")
        self.assertEqual(offsite.lock_days_at(offsite.lock_most(self.db), t + 30 * DAY - 1), 30)
        self.assertEqual(offsite.lock_days_at(offsite.lock_most(self.db), t + 30 * DAY), 0)
        offsite.note_lock(self.db, 7, t + 38 * DAY, t + 31 * DAY)
        self.assertEqual(offsite.lock_most(self.db), {"days": 7, "until": t + 38 * DAY})
        offsite.note_lock(self.db, 0, t + 40 * DAY, t + 40 * DAY)
        self.assertEqual(offsite.lock_most(self.db), {"days": 7, "until": t + 38 * DAY}, "no lock notes nothing")
        dbm.meta_set(self.db, offsite.LOCK_META, None)
        self.assertEqual(offsite.lock_most(self.db), {"days": 0, "until": 0})
        cfg = offsite_jobs.Config(*[None] * 11, 0, None, None, None)
        self.assertEqual(offsite_jobs.lock_days(self.db, cfg, t), 0)
        self.assertIsNone(offsite_jobs.locked(self.db, cfg, {"uploaded": t - 1}, t))

    def test_kept_by_a_restore(self):
        self.assertIn(offsite.LOCK_META, backup.INSTALL_META)
        self.assertIn(offsite.ENV_META, backup.INSTALL_META, "a restore keeps what is known of the envelopes there now")
        self.assertEqual(backup.INSTALL_META[-5:], offsite.SEALED_META + (offsite.UID_META,))
        self.assertNotIn(offsite.LOCK_META, offsite.SEALED_META, "plain: it holds no secret")

    def test_unreadable_mark_protects_everything(self):
        configure(self.db, self.fake, keepDaily=0, keepWeekly=0, keepMonthly=0, check="off")
        t = int(time.time())
        young = self.seed([300], uploaded=t - 300 * DAY)
        old = self.seed([400], uploaded=t - 400 * DAY)
        dbm.meta_set(self.db, offsite.LOCK_META, '{"days": "zq7 not a mark"')
        with self.assertLogs("sanguity.offsite", "WARNING") as logs:
            Pruning.send_now(self, t)
        self.assertIn(young[0], self.present())
        self.assertNotIn(old[0], self.present())
        self.assertNotIn("zq7", "\n".join(logs.output))
        self.assertEqual(logs.output[0], "WARNING:sanguity.offsite:off-site: the longest lock noted can't be read, so every "
                                         "copy sent in the last 365 days is kept")
        for bad in ("[]", '{"days": 30}', '{"days": 400, "until": 1}', '{"days": true, "until": 1}', "nan"):
            dbm.meta_set(self.db, offsite.LOCK_META, bad)
            self.assertIsNone(offsite.lock_most(self.db), bad)
        offsite.note_lock(self.db, 3, t + 3 * DAY, t)
        self.assertEqual(offsite.lock_most(self.db), {"days": 365, "until": t + 365 * DAY}, "noting never shortens it")


class Checking(Base):
    """A copy checked by bringing it back: its size and SHA-256 as sent, opened (every chunk authenticated), its name
    bound to its manifest, then restored into a temporary folder and compared (backup.check); nothing left behind.
    Due a month (or a week) after the first copy, again a day after one that failed."""

    def sent(self, *stamps, **over):
        """A backup made and sent for each stamp, in turn."""
        configure(self.db, self.fake, **over)
        names = []
        for stamp in stamps:
            names += self.backups(stamp)
            offsite_jobs.run_due()
        self.assertEqual({c["name"] for c in copies(self.db)}, set(names))
        return names

    def row(self, name):
        return next(c for c in copies(self.db) if c["name"] == name)

    def test_a_good_copy_passes(self):
        name, = self.sent(D1)
        t = int(time.time())
        r = self.ask("check", now=t, name=name)
        self.assertEqual((r["state"], r["ok"], r["message"], r["file"]), ("done", 1, None, name))
        self.assertEqual((self.row(name)["checked"], self.row(name)["check_ok"]), (t, 1))
        self.assertEqual(noted(self.db, "offsite.check"), [("scheduled backup", {"name": name, "ok": True})])
        self.assertEqual(leftovers(), [])
        r = self.ask("check", name=f"{name}.sge", actor=activity.COMMAND_LINE)   # a copy's name does too
        self.assertEqual((r["file"], r["ok"]), (name, 1))
        self.assertEqual(noted(self.db, "offsite.check")[-1][0], "command line")

    def test_a_changed_byte_at_the_storage_fails(self):
        name, = self.sent(D1)
        obj = self.stored(name)
        obj["data"] = obj["data"][:100] + bytes([obj["data"][100] ^ 1]) + obj["data"][101:]
        r = self.ask("check", name=name)
        self.assertEqual((r["state"], r["ok"], r["message"]),
                         ("done", 0, "The copy downloaded isn't the one Sanguity sent: its SHA-256 differs."))
        self.assertEqual(self.row(name)["check_ok"], 0)
        self.assertEqual(noted(self.db, "offsite.check"), [("scheduled backup", {"name": name, "ok": False})])
        self.assertEqual(leftovers(), [])

    def test_a_copy_of_another_size_fails(self):
        name, = self.sent(D1)
        self.stored(name)["data"] += b"zq7"
        r = self.ask("check", name=name)
        self.assertEqual((r["state"], r["ok"], r["message"]), ("done", 0, offsite_s3.S3Error.WRONG_SIZE))
        self.stored(name)["data"] = self.stored(name)["data"][:-10]
        r = self.ask("check", name=name)
        self.assertEqual((r["state"], r["ok"], r["message"]), ("done", 0, offsite_s3.S3Error.WRONG_SIZE))

    def test_a_copy_resealed_with_a_matching_hash_but_damaged_fails(self):
        name, = self.sent(D1)
        obj = self.stored(name)
        obj["data"] = obj["data"][:-20] + bytes([obj["data"][-20] ^ 1]) + obj["data"][-19:]
        self.db.execute("UPDATE offsite_copies SET sha256=? WHERE name=?", (hashlib.sha256(obj["data"]).hexdigest(), name))
        r = self.ask("check", name=name)
        self.assertEqual((r["state"], r["ok"], r["message"]),
                         ("done", 0, "That copy failed its check: " + offsite.Refused.DAMAGED))
        self.assertEqual(leftovers(), [])

    def test_two_copies_names_swapped_are_refused(self):
        a, b = self.sent(D1, D2)
        oa, ob = self.stored(a), self.stored(b)
        oa["data"], ob["data"] = ob["data"], oa["data"]
        ra, rb = self.row(a), self.row(b)
        self.db.execute("UPDATE offsite_copies SET sha256=?, size=? WHERE name=?", (rb["sha256"], rb["size"], a))
        self.db.execute("UPDATE offsite_copies SET sha256=?, size=? WHERE name=?", (ra["sha256"], ra["size"], b))
        with mock.patch.object(offsite_jobs.backup, "check", wraps=backup.check) as checked:   # weakened: only that it isn't reached
            for name in (a, b):
                r = self.ask("check", name=name)
                self.assertEqual((r["state"], r["ok"], r["message"]),
                                 ("done", 0, "That copy failed its check: This copy holds a different backup than its name says."))
        checked.assert_not_called()
        self.assertEqual(leftovers(), [])

    def test_no_copy_of_that_backup(self):
        configure(self.db, self.fake)
        r = self.ask("check", name=f"sanguity-backup-{D1}.tar.gz")
        self.assertEqual((r["state"], r["message"]), ("failed", "There's no copy of that backup at the storage."))

    def test_the_storage_unreachable_isn_t_a_failed_copy(self):
        name, = self.sent(D1)
        self.fake.fail("GET", "object", 403, "AccessDenied")
        r = self.ask("check", name=name)
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_s3.S3Error.ACCESS_DENIED))
        self.assertEqual((self.row(name)["checked"], self.row(name)["check_ok"]), (None, None))

    def test_due_monthly(self):
        self.backups(D1)
        configure(self.db, self.fake)
        t = int(time.time())
        offsite_jobs.run_due(t)
        self.assertEqual(runs(self.db, "check"), [])
        offsite_jobs.run_due(t + 30 * DAY - 1)
        self.assertEqual(runs(self.db, "check"), [])
        offsite_jobs.run_due(t + 30 * DAY)
        r = self.last("check")
        self.assertEqual((r["state"], r["ok"], r["origin"], r["file"]), ("done", 1, "schedule", f"sanguity-backup-{D1}.tar.gz"))
        offsite_jobs.run_due(t + 60 * DAY - 1)
        self.assertEqual(len(runs(self.db, "check")), 1)
        obj = self.stored(f"sanguity-backup-{D1}.tar.gz")
        obj["data"] = obj["data"][:-1] + bytes([obj["data"][-1] ^ 1])
        offsite_jobs.run_due(t + 60 * DAY)
        self.assertEqual((len(runs(self.db, "check")), self.last("check")["ok"]), (2, 0))
        offsite_jobs.run_due(t + 61 * DAY - 1)
        self.assertEqual(len(runs(self.db, "check")), 2)
        offsite_jobs.run_due(t + 61 * DAY)
        self.assertEqual(len(runs(self.db, "check")), 3, "a failed check, again a day later")
        settings.put(self.db, "offsite.check", "off")
        offsite_jobs.run_due(t + 99 * DAY)
        self.assertEqual(len(runs(self.db, "check")), 3)
        settings.put(self.db, "offsite.check", "weekly")
        self.db.execute("UPDATE offsite_runs SET ok=1 WHERE kind='check'")
        offsite_jobs.run_due(t + 61 * DAY + 7 * DAY - 1)
        self.assertEqual(len(runs(self.db, "check")), 3)
        offsite_jobs.run_due(t + 61 * DAY + 7 * DAY)
        self.assertEqual(len(runs(self.db, "check")), 4)

    def test_no_room(self):
        name, = self.sent(D1)
        size = self.row(name)["size"]
        with mock.patch.object(offsite_jobs.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(10 << 30, 10 << 30, 0)):   # weakened: a full disk can't be made in a test
            r = self.ask("check", name=name)
        self.assertEqual((r["state"], r["message"]), ("failed", "There isn't room in the backups folder to bring a copy "
                                                                f"back and check it: about {-(-int(size * 2.2) // (1 << 20))} MB more is needed."))
        self.assertEqual(self.fake.seen("GET", "object"), [r for r in self.fake.seen("GET", "object") if "sanguity-keys" in r[1]])


class Fetching(Base):
    """A copy brought back into the backups folder as an ordinary backup (mode 600), never over one already there."""

    sent = Checking.sent

    def test_a_copy_comes_back_as_a_backup(self):
        name, = self.sent(D1)
        local = os.path.join(FOLDER, name)
        want = read(local)
        os.remove(local)
        r = self.ask("fetch", name=name, actor=activity.COMMAND_LINE)
        self.assertEqual((r["state"], r["message"]), ("done", "Now a backup on this server. The schedule's pruning treats "
                         "it as any other: restore it before the next scheduled backup if it's older than the ones kept."))
        self.assertEqual(read(local), want)
        self.assertEqual(os.stat(local).st_mode & 0o777, 0o600)
        backup.verify(local)
        self.assertEqual(noted(self.db, "offsite.fetch"), [("command line", {"name": name})])
        self.assertEqual(leftovers(), [])
        self.assertEqual(sorted(os.listdir(FOLDER)), [name])

    def test_the_same_backup_here_already(self):
        name, = self.sent(D1)
        local = os.path.join(FOLDER, name)
        os.utime(local, (1_700_000_000, 1_700_000_000))
        before = os.stat(local)
        r = self.ask("fetch", name=name)
        self.assertEqual((r["state"], r["message"]), ("done", "That backup is here already, unchanged."))
        after = os.stat(local)
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.assertEqual(noted(self.db, "offsite.fetch"), [])
        self.assertEqual(leftovers(), [])

    def test_a_different_backup_of_that_name_is_refused(self):
        name, = self.sent(D1)
        local = os.path.join(FOLDER, name)
        write(local, b"zq7 another file of that name")
        r = self.ask("fetch", name=name)
        self.assertEqual((r["state"], r["message"]), ("failed", "A different backup of that name is already here."))
        self.assertEqual(read(local), b"zq7 another file of that name")
        self.assertEqual(leftovers(), [])

    def test_a_swapped_copy_writes_nothing(self):
        a, b = self.sent(D1, D2)
        oa, ob = self.stored(a), self.stored(b)
        oa["data"] = ob["data"]
        self.db.execute("UPDATE offsite_copies SET sha256=?, size=? WHERE name=?",
                        (hashlib.sha256(ob["data"]).hexdigest(), len(ob["data"]), a))
        os.remove(os.path.join(FOLDER, a))
        before = sorted(os.listdir(FOLDER))
        r = self.ask("fetch", name=a)
        self.assertEqual((r["state"], r["message"]), ("failed", "This copy holds a different backup than its name says."))
        self.assertEqual(sorted(os.listdir(FOLDER)), before)

    def test_a_name_that_isn_t_one(self):
        configure(self.db, self.fake)
        for kind in ("check", "fetch"):
            for name in ("../x", "sanguity-backup-1.tar.gz", f"sanguity-backup-{D1}.tar.gz\n", None, "",
                         f"../sanguity-backup-{D1}.tar.gz", f"sanguity-backup-{D1}.tar.gz.sge.sge", 7):
                with self.subTest(kind=kind, name=name), self.assertRaises(offsite_jobs.Refused) as cm:
                    offsite_jobs.submit(self.db, kind, name=name)
                self.assertEqual(str(cm.exception), "That isn't a backup's name, like sanguity-backup-20261211-030000.tar.gz.")
        self.assertEqual(runs(self.db), [])

    def test_an_old_key_s_copy_opens(self):
        k1 = crypto.keyring.load()[0]
        name, = self.sent(D1)
        want = read(os.path.join(FOLDER, name))
        rotate()
        offsite_jobs.recover(self.db)
        atrest.seal_everything(self.db)
        drop_line(KEY_FILE, k1)
        crypto.keyring.reset()
        os.remove(os.path.join(FOLDER, name))
        r = self.ask("fetch", name=name)
        self.assertEqual((r["state"], r["message"]), ("done", offsite_jobs.Refused.FETCHED))
        self.assertEqual(read(os.path.join(FOLDER, name)), want)


class Status(Base):
    """status: how off-site copies stand, its warnings in their words, the state by precedence (failed, then lease,
    then missing, then late); late() for the menu; copies() for the diagnostic report."""

    def setUp(self):
        super().setUp()
        self.t = int(time.time())

    def ready(self, **over):
        self.backups(D1)
        configure(self.db, self.fake, **over)
        offsite_jobs.run_due(self.t)

    def test_off(self):
        self.assertEqual(offsite_jobs.status(self.db), {"kind": "off", "state": "off", "warnings": []})
        self.assertIs(offsite_jobs.late(self.db), False)
        self.assertEqual(offsite_jobs.copies(self.db), 0)

    def test_ok(self):
        self.ready()
        st = offsite_jobs.status(self.db, self.t + 60)
        row = copies(self.db)[0]
        self.assertEqual({k: st[k] for k in ("kind", "state", "warnings", "copies", "newest", "next_send", "next_check",
                                             "target", "send", "check", "deletes")},
                         {"kind": "s3", "state": "ok", "warnings": [], "copies": 1,
                          "newest": {"name": f"sanguity-backup-{D1}.tar.gz", "size": row["size"], "uploaded": self.t,
                                     "checked": None, "check_ok": None},
                          "next_send": None, "next_check": self.t + 30 * DAY,
                          "target": {"host": self.fake.host, "bucket": "my-sanguity", "prefix": "sanguity"},
                          "send": "every", "check": "monthly", "deletes": "sanguity"})
        self.assertIsNone(st["running"])
        self.assertEqual([r["kind"] for r in st["runs"]], ["list", "prune", "upload"])
        said = json.dumps(st)
        for secret in (fakes3.SECRET, fakes3.ACCESS_KEY_ID, base64.b64encode(P1).decode(), P1.hex(),
                       " ".join(offsite.words_of(P1))):
            self.assertNotIn(secret, said)
        for word in offsite.words_of(P1):
            self.assertNotRegex(said, rf"\b{word}\b")
        self.assertIs(offsite_jobs.late(self.db, self.t + 60), False)
        self.assertEqual(offsite_jobs.copies(self.db), 1)
        self.backups(D2)
        self.assertEqual(offsite_jobs.status(self.db, self.t + 60)["next_send"], self.t + 60)

    def test_precedence(self):
        self.ready()
        late = self.t + offsite_jobs.LATE["every"] + 1
        st = offsite_jobs.status(self.db, late)
        self.assertEqual((st["state"], st["warnings"]), ("late", ["No backup has been sent off-site for 30 hours."]))
        self.assertIs(offsite_jobs.late(self.db, late), True)
        st = offsite_jobs.status(self.db, self.t + 9 * DAY)
        self.assertEqual(st["warnings"], ["No backup has been sent off-site for 9 days."])
        self.gone_at_the_storage(f"sanguity-backup-{D1}.tar.gz")
        self.ask("list", now=self.t)
        st = offsite_jobs.status(self.db, late)
        self.assertEqual((st["state"], st["warnings"]),
                         ("missing", ["1 copy Sanguity sent is gone from the storage, not deleted by Sanguity.",
                                      "No backup has been sent off-site for 30 hours."]))
        self.assertIs(offsite_jobs.late(self.db, late), True)   # a copy missing marks it too (design §5.8; off-site 4, Q3)  # owner OK 2026-12-18
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K9], "other", self.t - DAY))
        self.ask("list", now=self.t)
        st = offsite_jobs.status(self.db, late)
        self.assertEqual(st["state"], "lease")
        self.assertEqual(st["warnings"][0], offsite_jobs.Refused.LEASE)
        self.assertIs(offsite_jobs.late(self.db, late), False)
        self.fake.fail("PUT", "object", 403, "AccessDenied")
        self.backups(D2)
        offsite_jobs.run_due(self.t + 1)
        st = offsite_jobs.status(self.db, late)
        self.assertEqual(st["state"], "failed")
        self.assertEqual(st["warnings"][0], "The last try to send a copy failed: " + offsite_s3.S3Error.ACCESS_DENIED)
        self.assertEqual(len(st["warnings"]), 4, st["warnings"])
        self.assertIs(offsite_jobs.late(self.db, late), True)

    def test_late_is_lean(self):
        """(slice 4, Q3) late() is status()'s state among late, failed and missing, from the table and the runs alone:
        /api/me asks it on every page, so it lists no backups folder and works out no next send."""
        lean = lambda now: offsite_jobs.late(self.db, now)   # noqa: E731
        full = lambda now: offsite_jobs.status(self.db, now)["state"] in ("late", "failed", "missing")   # noqa: E731
        spies = (mock.patch.object(offsite_jobs, "_local", side_effect=AssertionError("listed")),   # weakened: only that they aren't reached
                 mock.patch.object(offsite_jobs, "_next_send", side_effect=AssertionError("worked out")))   # weakened: as above
        late = self.t + offsite_jobs.LATE["every"] + 1
        seen = []

        def same(now):
            want = full(now)
            with spies[0], spies[1]:
                self.assertIs(lean(now), want)
            seen.append(offsite_jobs.status(self.db, now)["state"])
        same(self.t)   # off
        self.ready()
        same(self.t + 60)   # ok
        same(late)   # late
        self.gone_at_the_storage(f"sanguity-backup-{D1}.tar.gz")
        self.ask("list", now=self.t)
        same(late)   # missing
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K9], "other", self.t - DAY))
        self.ask("list", now=self.t)
        same(late)   # lease
        self.fake.fail("PUT", "object", 403, "AccessDenied")
        self.backups(D2)
        offsite_jobs.run_due(self.t + 1)
        same(late)   # failed
        self.assertEqual(seen, ["off", "ok", "late", "missing", "lease", "failed"])

    def test_what_fails(self):
        configure(self.db, self.fake, phrase=None)
        self.assertEqual(offsite_jobs.status(self.db), {"kind": "s3", "state": "failed", "warnings": [
            "Nothing is sent until a recovery phrase is made and confirmed, or the key file is kept by hand instead."],
            **{k: offsite_jobs.status(self.db)[k] for k in offsite_jobs.status(self.db) if k not in ("kind", "state", "warnings")}})
        self.assertIs(offsite_jobs.late(self.db), True)
        settings.put(self.db, "offsite.kind", "sftp")
        self.assertEqual(offsite_jobs.status(self.db), {"kind": "sftp", "state": "failed",
                                                        "warnings": [offsite_jobs.Refused.NOT_YET]})
        self.assertEqual(offsite_jobs.copies(self.db), 0)
        self.db.execute(f"UPDATE settings SET value='{{not json' WHERE key='offsite.kind' AND {settings.INSTALL_ROWS}")
        settings.forget_saved()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(offsite_jobs.status(self.db), {"kind": None, "state": "failed",
                                                            "warnings": [offsite_jobs.Refused.SETTINGS_UNREADABLE]})
            self.assertIs(offsite_jobs.late(self.db), True)

    def test_a_future_envelope(self):
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K9], "other", self.t + 3 * DAY))
        self.ready()
        day = datetime.date.fromtimestamp(self.t + 3 * DAY).isoformat()
        st = offsite_jobs.status(self.db, self.t)
        self.assertEqual((st["state"], st["warnings"]), ("lease", [
            offsite_jobs.Refused.LEASE,
            f"A key envelope at the storage is dated after {day}, so Sanguity won't delete copies there until then. If "
            "no other server uses this folder, check this server's clock."]))

    def test_a_date_kept_past_the_calendar_doesn_t_break_the_status(self):
        self.ready()
        self.db.execute("UPDATE offsite_runs SET result=? WHERE id=(SELECT MAX(id) FROM offsite_runs WHERE result IS NOT NULL)",
                        (json.dumps({"lease": True, "future": 10**13, "keys_unreadable": False, "missing_keys": 0}),))
        st = offsite_jobs.status(self.db, self.t)
        self.assertEqual(st["state"], "lease")
        self.assertIn("is dated after the year 9999", " ".join(st["warnings"]))
        self.assertIsInstance(offsite_jobs.late(self.db), bool)

    def test_keys_that_can_t_be_read_and_keys_gone(self):
        dbm.meta_set(self.db, offsite.KEYS_META, crypto.enc("["))
        self.ready()
        st = offsite_jobs.status(self.db, self.t)
        self.assertEqual((st["state"], st["warnings"]), ("failed", [
            "The older keys kept for off-site copies can't be read. Copies are still sent, but the key envelope isn't "
            "updated and nothing old is deleted until it can be read."]))
        dbm.meta_set(self.db, offsite.KEYS_META, None)
        for n in (1, 2):
            self.db.execute("""INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state)
                               VALUES('elsewhere', ?, 1, 'x', 'deadbeef', 1, 'present')""", (f"sanguity-backup-2025010{n}-000000.tar.gz",))
            self.ask("list", now=self.t)
            st = offsite_jobs.status(self.db, self.t)
            self.assertEqual((st["state"], st["warnings"]), ("missing", [
                "1 older off-site copy needs a key this server no longer has: they open only with the key file kept from before."
                if n == 1 else
                "2 older off-site copies need a key this server no longer has: they open only with the key file kept from before."]))

    def test_a_check_that_failed(self):
        self.ready()
        name = f"sanguity-backup-{D1}.tar.gz"
        obj = self.stored(name)
        obj["data"] = obj["data"][:-1] + bytes([obj["data"][-1] ^ 1])
        self.ask("check", name=name)
        st = offsite_jobs.status(self.db, self.t)
        self.assertEqual((st["state"], st["warnings"]), ("failed", [f"The newest check of an off-site copy failed: {name}."]))
        self.assertEqual((st["newest"]["check_ok"], st["next_check"]), (0, self.last("check")["finished"] + DAY))

    def test_the_actions_are_account_actions(self):
        acts = ("offsite.upload", "offsite.check", "offsite.fetch", "offsite.prune", "offsite.fail", "offsite.missing",
                "offsite.test", "offsite.configure", "offsite.phrase", "offsite.policy", "offsite.delete", "offsite.off")   # (slice 4's six)
        self.assertLessEqual(set(acts), set(activity.ACCOUNT_ACTIONS))
        for a in acts:
            self.assertIn(a, activity.__doc__)
        self.assertNotIn("offsite", " ".join(activity.PROFILE_ACTIONS))


class Paused(Base):
    """(slice 4, Q5 a) While an update's freeze is on, the page says so (view's paused) and a run stops between parts
    (tests/test_updater.py Pauses has the run that goes back to the queue)."""

    def test_status_says_paused(self):
        from server import updater
        self.addCleanup(updater.thaw, self.db)
        self.assertIs(offsite_jobs.view(self.db)["paused"], False)
        self.assertIs(offsite_jobs._should_stop(), False)
        updater.freeze(self.db, "1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b", "9.0.1")
        v = offsite_jobs.view(self.db)
        self.assertEqual((v["paused"], v["paused_said"]), (True, "Paused while Sanguity updates: what's waiting is sent "
                                                                 "after the update."))
        self.assertIs(offsite_jobs._should_stop(), True)
        updater.thaw(self.db)
        self.assertIs(offsite_jobs.view(self.db)["paused"], False)

    def test_a_stop_while_not_frozen_still_fails(self):
        self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs._stop.set()
        self.addCleanup(offsite_jobs._stop.clear)
        r = self.ask("upload")
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_s3.S3Error.STOPPED))


class Manage(Base):
    """python -m server.manage offsite status|send|list|check NAME|fetch NAME: in its own process while the app is
    stopped; while it runs, asked of the app's thread and waited for."""

    def manage(self, *argv):
        """(what it printed, the exit message or None)."""
        out = io.StringIO()
        code = None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                manage.run(["offsite", *argv])
            except SystemExit as e:
                code = e.code
        return out.getvalue(), code

    def when(self, t):
        return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")

    def test_status_off(self):
        self.assertEqual(self.manage("status"), ("Off-site copies: off.\n", None))

    def test_status_on(self):
        self.assertEqual(self.manage("status")[0], "Off-site copies: off.\n")
        self.backups(D1)
        configure(self.db, self.fake)
        t = int(time.time())
        offsite_jobs.run_due(t)
        out, code = self.manage("status")
        row = copies(self.db)[0]
        self.assertIsNone(code)
        self.assertEqual(out.splitlines(), [
            f"Off-site copies: S3-compatible storage at {self.fake.host}, bucket my-sanguity, folder sanguity.",
            "Sending: Every backup; checks: Monthly; old copies deleted by: Sanguity.",
            f"Copies there: 1, the newest {row['name']} (sent {self.when(t)}).",
            f"Last run: list done, {self.when(t)}."])
        self.fake.message = "zq7-provider-text"
        self.fake.fail("GET", "list", 403, "AccessDenied")
        self.ask("list", now=t)
        out, code = self.manage("status")
        self.assertEqual(out.splitlines()[3:], [f"Last run: list failed, {self.when(t)}: {offsite_s3.S3Error.ACCESS_DENIED}"])
        for text in ("zq7-provider-text", fakes3.SECRET, fakes3.ACCESS_KEY_ID, " ".join(offsite.words_of(P1))):
            self.assertNotIn(text, out)
        self.gone_at_the_storage(row["name"])
        self.ask("list", now=t)
        out, _ = self.manage("status")
        self.assertEqual(out.splitlines()[2:], ["No copies there yet.", f"Last run: list done, {self.when(t)}.",
                                                "Warning: 1 copy Sanguity sent is gone from the storage, not deleted by Sanguity."])

    def test_send_while_the_app_is_stopped(self):
        name, = self.backups(D1)
        configure(self.db, self.fake)
        out, code = self.manage("send")
        self.assertIsNone(code)
        size = copies(self.db)[0]["size"]
        self.assertEqual(out, f"Sent {name} ({manage._size_words(size)}).\n")
        self.assertEqual(noted(self.db, "offsite.upload"), [("command line", {"name": name, "size": size})])
        self.assertEqual(self.last("upload")["origin"], "manual")

    def test_send_while_the_app_runs(self):
        name, = self.backups(D1)
        configure(self.db, self.fake)

        def the_app():
            time.sleep(0.3)
            offsite_jobs.run_queued()
        app = threading.Thread(target=the_app)
        with mock.patch.object(manage.backup, "_app_is_running", return_value=True), \
                mock.patch.object(manage, "OFFSITE_POLL", 0.05):   # weakened: the app's lock can't be held by another process here; and no 2 s waits
            app.start()
            out, code = self.manage("send")
        app.join()
        self.assertIsNone(code)
        lines = out.splitlines()
        self.assertEqual(lines[0], "Asked the app to send the newest backup; it starts within a minute.")
        self.assertEqual(lines[-1], f"Sent {name} ({manage._size_words(copies(self.db)[0]['size'])}).")
        self.assertTrue(all(l.split(":")[0] in ("checking", "sealing", "sending", "listing", "envelope", "deleting")
                            for l in lines[1:-1]), lines)

    def test_waiting_stopped_by_ctrl_c(self):
        self.backups(D1)
        configure(self.db, self.fake)
        with mock.patch.object(manage.backup, "_app_is_running", return_value=True), \
                mock.patch.object(manage.time, "sleep", side_effect=KeyboardInterrupt):   # weakened: Ctrl-C while it waits, as a person would press it
            out, code = self.manage("send")
        self.assertIsNone(code)
        self.assertEqual(out.splitlines(), ["Asked the app to send the newest backup; it starts within a minute.",
                                            "Stopped waiting. It carries on in the app: python -m server.manage offsite "
                                            "status says how it goes."])
        self.assertEqual(self.last()["state"], "queued")

    def test_list(self):
        self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        self.assertEqual(self.manage("list"), ("Listed 1 copy at the storage.\n", None))
        self.backups(D2)
        offsite_jobs.run_due()
        self.assertEqual(self.manage("list"), ("Listed 2 copies at the storage.\n", None))

    def test_check_good(self):
        name, = self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        self.assertEqual(self.manage("check", name), (f"Checked {name}: good.\n", None))
        obj = self.stored(name)
        obj["data"] = obj["data"][:-1] + bytes([obj["data"][-1] ^ 1])
        self.assertEqual(self.manage("check", f"{name}.sge"),
                         ("", f"Checked {name}: not good. " + offsite_jobs.Refused.SHA_DIFFERS))

    def test_fetch(self):
        name, = self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs.run_due()
        self.assertEqual(self.manage("fetch", name), ("That backup is here already, unchanged.\n", None))
        os.remove(os.path.join(FOLDER, name))
        self.assertEqual(self.manage("fetch", name), (f"Brought {name} back. " + offsite_jobs.Refused.FETCHED + "\n", None))
        self.assertTrue(os.path.isfile(os.path.join(FOLDER, name)))

    def test_a_bad_name(self):
        configure(self.db, self.fake)
        for kind in ("check", "fetch"):
            self.assertEqual(self.manage(kind, "../x"), ("", offsite_jobs.Refused.NOT_A_NAME))
        self.assertEqual(runs(self.db), [])

    def test_busy(self):
        configure(self.db, self.fake)
        offsite_jobs.submit(self.db, "list")
        self.assertEqual(self.manage("send"), ("", offsite_jobs.Refused.BUSY))

    def test_off(self):
        self.assertEqual(self.manage("send"), ("", "Off-site copies are off."))
        settings.put(self.db, "offsite.kind", "sftp")
        self.assertEqual(self.manage("list"), ("", offsite_jobs.Refused.NOT_YET))
        self.assertEqual(runs(self.db), [])

    def test_a_failure(self):
        configure(self.db, self.fake)
        self.assertEqual(self.manage("send"), ("", "There's no backup to send yet."))

    def test_usage(self):
        for argv in ((), ("frob",), ("check",), ("send", "x"), ("status", "x"), ("check", "a", "b")):
            with self.subTest(argv=argv):
                self.assertEqual(self.manage(*argv), ("", manage.__doc__))
        self.assertIn("  offsite status|send|list               off-site copies (#156): how they stand; send the newest "
                      "backup now; list the\n", manage.__doc__)


NETWORK_MODULES = {"urllib.request", "http.client", "requests", "socket", "httpx", "urllib3", "aiohttp", "asyncio"}   # test_outside's


class NoLeaks(Base):
    """Nothing secret, and nothing the storage said, reaches a log line, the command's output, the activity log, a run's
    row or the outside contacts: not the sign-in, the phrase (its words, its bytes), a data key or an outer key; not
    the storage's words, a path at it, or the bucket (but where status names the target)."""

    def captured(self):
        """Every log line from here on, Trace's too, as text: the list they go in."""
        records = []

        class Keep(logging.Handler):
            def emit(self, record):
                records.append(self.format(record))
        keep = Keep(level=1)
        keep.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
        for name in ("", "sanguity", "sanguity.security"):   # every level, Trace's too (the app's own is Info)
            logger = logging.getLogger(name)
            self.addCleanup(logger.setLevel, logger.level)
            logger.setLevel(1)
        for name in ("", "sanguity.security"):   # (the security log doesn't reach the root's)
            logging.getLogger(name).addHandler(keep)
            self.addCleanup(logging.getLogger(name).removeHandler, keep)
        return records

    def gathered(self, records, said, target_line):
        """{where: text} of the log, the command's output (status's own target line taken out), the activity log, the
        runs' rows and the outside contacts."""
        self.assertIn(target_line, said)
        texts = {"log": "\n".join(records), "output": said.replace(target_line, "")}
        texts["activity"] = "\n".join(f"{r['action']} {r['actor']} {crypto.dec(r['detail']) if r['detail'] else ''}"
                                      for r in self.db.execute("SELECT * FROM activity"))
        texts["runs"] = "\n".join(f"{r['message']} {r['result']} {r['stage']} {r['file']}" for r in runs(self.db))
        texts["contacts"] = "\n".join(f"{crypto.dec(r['host'])} {r['purpose']}" for r in self.db.execute("SELECT * FROM outside_contacts"))
        return texts

    def none_found(self, texts):
        """No sign-in, phrase, key, storage words, path at the storage or bucket in any of texts."""
        key = crypto.keyring.load()[0]
        needles = {"the secret key": fakes3.SECRET, "the access key id": fakes3.ACCESS_KEY_ID,
                   "the phrase": " ".join(offsite.words_of(P1)), "the phrase's bytes (hex)": P1.hex(),
                   "the phrase's bytes (base64)": base64.b64encode(P1).decode(), "the data key (hex)": key.hex(),
                   "the data key (base64)": base64.b64encode(key).decode(), "the outer key": offsite.outer_key(key).hex(),
                   "the storage's words": "zq7-provider-text", "a path at the storage": "sanguity/",
                   "the bucket": "my-sanguity", "its error code": "ZqUnknownCode"}
        for where, text in texts.items():
            for what, needle in needles.items():
                with self.subTest(where=where, what=what):
                    self.assertNotIn(needle, text)
            for word in offsite.words_of(P1):
                self.assertNotRegex(text, rf"\b{word}\b", where)

    def test_no_secret_phrase_key_or_storage_words_anywhere(self):
        self.fake.message = "zq7-provider-text"
        records = self.captured()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(offsite_s3, "WAITS", (0, 0)):   # weakened: the 2 and 8 seconds between tries aren't waited here
            configure(self.db, self.fake)
            tid = offsite_jobs.target_id(offsite_jobs.config(self.db))
            old = f"sanguity-backup-{datetime.date.today() - datetime.timedelta(days=400):%Y%m%d}-000000.tar.gz"
            self.fake.put_object(f"sanguity/{old}.sge", b"zq7 an old copy")
            self.db.execute("""INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state)
                               VALUES(?, ?, 15, ?, ?, 1, 'present')""",
                            (tid, old, hashlib.sha256(b"zq7 an old copy").hexdigest(),
                             offsite.outer_key_id(crypto.keyring.load()[0])))
            a, = self.backups(D1)
            offsite_jobs.run_due()                               # sent, the old copy pruned, listed, checked
            b, = self.backups(D2)
            offsite_jobs.run_due()
            self.ask("check", name=b)
            os.remove(os.path.join(FOLDER, a))
            self.ask("fetch", name=a)
            self.ask("rekey")
            self.fake.fail("PUT", "object", 403, "AccessDenied")   # failures, each with the storage's words
            self.backups(D3)
            offsite_jobs.run_due()
            self.fake.fail("GET", "list", 400, "ZqUnknownCode")
            self.ask("list")
            self.fake.fail("GET", "object", 500, "InternalError", times=3)
            self.ask("check", name=b)
            self.fake.doctype_next = True
            self.ask("list")
            obj = self.stored(b)
            obj["data"] = obj["data"][:-1] + bytes([obj["data"][-1] ^ 1])
            self.ask("check", name=b)
            manage.run(["offsite", "status"])
        kinds = {r["kind"]: r["state"] for r in runs(self.db)}
        self.assertEqual(set(kinds), {"upload", "prune", "list", "check", "fetch", "rekey"})
        self.assertEqual(noted(self.db, "offsite.prune"), [("scheduled backup", {"deleted": 1})])
        self.assertEqual(len(noted(self.db, "offsite.fail")), 1)
        texts = self.gathered(records, out.getvalue(),
                              f"Off-site copies: S3-compatible storage at {self.fake.host}, bucket my-sanguity, folder sanguity.")
        self.assertIn(f"outside contact {self.fake.host} for Off-site backups", texts["log"], "the log is captured")
        self.assertIn("offsite.upload", texts["activity"])
        self.assertIn(offsite_s3.S3Error.ACCESS_DENIED, texts["runs"])
        self.assertIn(offsite_s3.S3Error.OTHER.format(status=400), texts["runs"])
        self.assertIn(offsite_s3.S3Error.UNAVAILABLE.format(status=500), texts["runs"])
        self.assertIn(offsite_s3.S3Error.NOT_S3, texts["runs"])
        self.none_found(texts)

    def test_with_virtual_host_addressing_the_bucket_is_named_only_in_the_host(self):
        """With virtual-host addressing the host is the bucket's name and the endpoint's (as DNS and TLS name it), so
        wherever the host is named the bucket's name is part of it; nowhere else."""
        self.fake.message = "zq7-provider-text"
        endpoint, host = f"http://nas.lan:{self.fake.port}", f"{fakes3.BUCKET}.nas.lan:{self.fake.port}"
        self.addCleanup(settings.forget_saved)
        self.addCleanup(settings.clear, self.db, ["outside.offsite"], "install")
        records = self.captured()
        out = io.StringIO()
        with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(out),
              mock.patch.object(net, "resolve", return_value=["127.0.0.1"]),   # weakened: no DNS in tests; the name's address is the fake's
              mock.patch.object(offsite_s3, "WAITS", (0, 0))):   # weakened: the 2 and 8 seconds between tries aren't waited here
            configure(self.db, self.fake, endpoint=endpoint, addressing="virtual")
            a, = self.backups(D1)
            offsite_jobs.run_due()                               # sent, listed
            self.ask("check", name=a)
            self.fake.fail("PUT", "object", 403, "AccessDenied")   # a failure, with the storage's words
            self.backups(D2)
            offsite_jobs.run_due()
            settings.put(self.db, "outside.offsite", False)
            settings.forget_saved()
            self.ask("list")                                     # refused in the gateway, which names the host
            manage.run(["offsite", "status"])
        self.assertEqual(self.fake.host_headers[0], host)
        texts = self.gathered(records, out.getvalue(),
                              f"Off-site copies: S3-compatible storage at nas.lan:{self.fake.port}, bucket my-sanguity, folder sanguity.")
        self.assertIn(f"outside contact {host} for Off-site backups", texts["log"], "the log is captured")
        self.assertIn(host, texts["contacts"])
        self.assertIn(f"Sanguity won't contact {host}", texts["runs"])
        self.assertIn(offsite_s3.S3Error.ACCESS_DENIED, texts["runs"])
        self.assertEqual(self.last("check")["ok"], 1)
        self.none_found({where: text.replace(host, "") for where, text in texts.items()})

    def test_the_modules_have_no_way_out(self):
        for mod in ("offsite_s3.py", "offsite_jobs.py"):
            with open(os.path.join(ROOT, "server", mod), encoding="utf-8") as f:
                src = f.read()
            names = set()
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Import):
                    names |= {a.name for a in node.names}
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names |= {node.module} | {f"{node.module}.{a.name}" for a in node.names}
            self.assertEqual(names & NETWORK_MODULES, set(), mod)
            self.assertNotRegex(src, r"__import__|import_module", mod)
        self.assertEqual(netguard.violations, [])


ADMIN = {"id": None, "username": "ada"}   # who asked, as a session row names them (no account needed here)


class _Killed(BaseException):
    """The app killed at a point: nothing after it runs, the run's row stays as it is."""


class NewPhrase(Base):
    """(slice 4, Q7 a, R11) A new recovery phrase: the envelope written under it, read back and opened, then the phrase
    kept and offsite.phrase noted, then this install's envelopes under the old one deleted once unlocked; those still
    locked (or kept by "My storage does") retired, so they never hold the lease. Another writer's are never touched."""

    def setUp(self):
        super().setUp()
        self.t = int(time.time())

    def sent(self, **over):
        self.backups(D1)
        configure(self.db, self.fake, **over)
        offsite_jobs.run_due(self.t)
        self.assertEqual(self.last("upload")["state"], "done", self.last("upload")["message"])

    def new_phrase(self, phrase=P2, now=None):
        rid = offsite_jobs.submit(self.db, "rekey", who=ADMIN, params={"entropy": phrase})
        offsite_jobs.run(rid, now)
        r = dict(self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())
        r["result"] = json.loads(r["result"]) if r["result"] else None
        return r

    def test_the_new_phrase_takes_over(self):
        self.sent()
        r = self.new_phrase()
        # M7 (owner OK 2026-12-19): a new phrase's envelope takes the next number, never over ours in place
        self.assertEqual((r["state"], r["result"]["envelope"], r["result"]["retired"]), ("done", "sanguity-keys-1.sge", []))
        self.assertEqual(self.envelope("sanguity-keys-1.sge", P2)["writer"], offsite.install_uid(self.db))
        self.assertNotIn("sanguity/sanguity-keys.sge", self.fake.keys())
        self.assertEqual(offsite.recovery_entropy(self.db), P2)
        self.assertEqual(noted(self.db, "offsite.phrase"), [("ada", {"first": False})])
        self.assertNotIn("entropy", json.dumps(r["result"]))
        self.assertNotIn(P2.hex(), json.dumps(runs(self.db)))
        self.assertEqual(offsite_jobs._params, {}, "forgotten once the run ends")
        r = self.ask("list")
        self.assertEqual((r["result"]["lease"], r["result"]["envelope"]), (False, "sanguity-keys-1.sge"))

    def test_written_before_kept(self):
        self.sent()
        before = self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"]
        self.fake.fail("PUT", "object", 403, "AccessDenied")
        r = self.new_phrase()
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_s3.S3Error.ACCESS_DENIED))
        self.assertEqual(offsite.recovery_entropy(self.db), P1)
        self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], before)
        self.assertEqual(noted(self.db, "offsite.phrase"), [])

        def altered(fake, bucket, key, query):   # stored, then changed: what's read back isn't what was written
            if "/sanguity-keys" in key:
                data = fake.objects[bucket][key]["data"]
                fake.objects[bucket][key]["data"] = data[:-1] + bytes([data[-1] ^ 1])   # (never the byte it was)
        self.fake.on_put = altered
        r = self.new_phrase()
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.READ_BACK))
        self.assertEqual(offsite.recovery_entropy(self.db), P1, "kept only once the new envelope opened")
        self.assertEqual(noted(self.db, "offsite.phrase"), [])

    def test_lock_mode_retires_its_own(self):
        self.fake.lock = True
        self.sent(lockDays=30)
        self.assertEqual([k for k in self.fake.keys() if "keys" in k], ["sanguity/sanguity-keys-1.sge"])
        r = self.new_phrase()
        self.assertEqual((r["state"], r["result"]["envelope"], r["result"]["retired"]),
                         ("done", "sanguity-keys-2.sge", ["sanguity-keys-1.sge"]), r["message"])
        self.assertEqual(self.fake.seen("DELETE", "object"), [], "locked: not even tried")
        self.assertEqual(self.envelope("sanguity-keys-2.sge", P2)["writer"], offsite.install_uid(self.db))
        r = self.ask("list")
        self.assertEqual((r["result"]["lease"], r["result"]["envelope"]), (False, "sanguity-keys-2.sge"))
        self.assertEqual(offsite_jobs.status(self.db)["state"], "ok")

    def test_older_unlocked_envelopes_are_deleted(self):
        for deletes in ("sanguity", "storage"):
            with self.subTest(deletes=deletes):
                self.tearDown_one()
                self.fake.lock = True
                self.sent(lockDays=30, deletes=deletes)
                old = self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys-1.sge"]
                old["at"], old["lock_until"] = self.t - 31 * DAY, None   # sent 31 days ago: its lock has ended
                r = self.new_phrase()
                self.assertEqual((r["state"], r["result"]["envelope"]), ("done", "sanguity-keys-2.sge"), r["message"])
                if deletes == "sanguity":
                    self.assertEqual(r["result"]["retired"], [])
                    self.assertEqual([x[1] for x in self.fake.seen("DELETE", "object")],
                                     ["/my-sanguity/sanguity/sanguity-keys-1.sge"])
                    self.assertNotIn("sanguity/sanguity-keys-1.sge", self.fake.keys())
                else:
                    self.assertEqual(r["result"]["retired"], ["sanguity-keys-1.sge"])
                    self.assertEqual(self.fake.seen("DELETE"), [], "My storage does: Sanguity never deletes there")

    def tearDown_one(self):
        """The storage and the install as new, between subtests."""
        self.fake.objects[fakes3.BUCKET].clear()
        self.fake.requests.clear()
        reset_install(self.db)
        for p in glob.glob(os.path.join(FOLDER, "*.tar.gz")):
            os.remove(p)

    def test_a_write_under_the_same_phrase_tidies_older_own(self):
        self.fake.lock = True
        self.sent(lockDays=30)
        old = self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys-1.sge"]
        old["at"], old["lock_until"] = self.t - 31 * DAY, None
        r = self.ask("rekey", now=self.t + 1)
        self.assertEqual((r["state"], r["result"]["envelope"]), ("done", "sanguity-keys-2.sge"))
        self.assertNotIn("sanguity/sanguity-keys-1.sge", self.fake.keys())
        self.assertNotIn("retired", r["result"])
        self.fake.fail("DELETE", "object", 403, "AccessDenied")   # refused: left for the next write
        old = self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys-2.sge"]
        old["at"], old["lock_until"] = self.t - 31 * DAY, None
        r = self.ask("rekey", now=self.t + 2)
        self.assertEqual((r["state"], r["result"]["envelope"]), ("done", "sanguity-keys-3.sge"), r["message"])
        self.assertIn("sanguity/sanguity-keys-2.sge", self.fake.keys())

    def test_another_writers_envelope_is_never_touched(self):
        self.fake.put_object("sanguity/sanguity-keys-7.sge", offsite.seal_envelope(P1, [K9], "other", self.t - 10 * DAY),
                             at=self.t - 10 * DAY)
        self.fake.put_object("sanguity/sanguity-keys-8.sge", offsite.seal_envelope(bytes(16), [K9], "other", self.t - 9 * DAY),
                             at=self.t - 9 * DAY)
        self.sent()
        r = self.new_phrase()
        self.assertEqual(r["state"], "done", r["message"])
        self.assertEqual(r["result"]["retired"], [])
        # M7 (owner OK 2026-12-19): our old sanguity-keys.sge is deleted after -9 reads back; -7 and -8 are untouched
        self.assertEqual([x[1] for x in self.fake.seen("DELETE", "object")],
                         [f"/{fakes3.BUCKET}/sanguity/sanguity-keys.sge"])
        self.assertEqual(r["result"]["envelope"], "sanguity-keys-9.sge")
        self.assertIn("sanguity/sanguity-keys-7.sge", self.fake.keys())
        self.assertIn("sanguity/sanguity-keys-8.sge", self.fake.keys())
        self.assertEqual(self.envelope("sanguity-keys-7.sge", P1)["writer"], "other")

    def test_params_lost_on_restart(self):
        self.sent()
        rid = offsite_jobs.submit(self.db, "rekey", who=ADMIN, params={"entropy": P2})
        offsite_jobs._params.clear()   # the app stopped: what was in memory is gone
        self.assertEqual(offsite_jobs.recover(self.db), 1)
        r = self.db.execute("SELECT state, message FROM offsite_runs WHERE id=?", (rid,)).fetchone()
        self.assertEqual(tuple(r), ("failed", INTERRUPTED))
        self.assertEqual(offsite.recovery_entropy(self.db), P1)
        self.assertEqual(noted(self.db, "offsite.phrase"), [])

    def test_retired_names_are_this_target_s_alone(self):
        self.db.execute("""INSERT INTO offsite_runs(kind, origin, state, created_name, created, result)
                           VALUES('rekey', 'manual', 'done', 'ada', 1, ?)""",
                        (json.dumps({"retired": ["sanguity-keys-4.sge", "zq7 not an envelope"], "target": "elsewhere"}),))
        self.db.execute("""INSERT INTO offsite_runs(kind, origin, state, created_name, created, result)
                           VALUES('rekey', 'manual', 'done', 'ada', 1, ?)""",
                        (json.dumps({"retired": ["sanguity-keys-5.sge", "../x"], "target": "here"}),))
        at = {"sanguity-keys-4.sge": 1, "sanguity-keys-5.sge": 1}
        self.assertEqual(offsite_jobs._retired(self.db, "here", at), {"sanguity-keys-5.sge"})
        self.assertEqual(offsite_jobs._retired(self.db, "elsewhere", at), {"sanguity-keys-4.sge"})
        self.assertEqual(offsite_jobs._retired(self.db, "here", {}), set(), "gone from the storage")

    # review 1221, I4: a retired name counts only for what was there around when the run that named it began

    def test_a_retired_name_is_ours_only_as_it_was(self):
        for started, finished, state in ((5000, 5010, "done"), (5000, 900000, "failed"), (None, None, "failed")):
            # (the second: killed, and marked interrupted when the app next started, days later)
            with self.subTest(started=started, finished=finished):
                self.db.execute("DELETE FROM offsite_runs")
                self.db.execute("""INSERT INTO offsite_runs(kind, origin, state, created_name, created, started, finished, result)
                                   VALUES('rekey', 'manual', ?, 'ada', 5000, ?, ?, ?)""",
                                (state, started, finished, json.dumps({"retired": ["sanguity-keys-5.sge"], "target": "here"})))
                for at, ours in ((10, True), (5000 + offsite_jobs.NAMED_FOR, True), (5001 + offsite_jobs.NAMED_FOR, False)):
                    self.assertEqual(offsite_jobs._retired(self.db, "here", {"sanguity-keys-5.sge": at}),
                                     {"sanguity-keys-5.sge"} if ours else set(), at)

    def _anothers_under_a_name_once_ours(self):
        """Our plain envelope retired, then deleted; then another install's, under its own phrase, takes that name."""
        self.sent()
        self.fake.fail("DELETE", "object", 403, "AccessDenied")
        self.assertEqual(self.new_phrase()["result"]["retired"], ["sanguity-keys.sge"])
        self.assertEqual(self.ask("rekey", now=self.t + 1)["state"], "done")
        self.assertNotIn("sanguity/sanguity-keys.sge", self.fake.keys())
        later = self.t + 2 * DAY
        theirs = offsite.seal_envelope(bytes(16), [K9], "other", later)
        self.fake.put_object("sanguity/sanguity-keys.sge", theirs, at=later)
        return later, theirs

    def test_another_install_s_envelope_under_that_name_holds_the_lease(self):
        later, theirs = self._anothers_under_a_name_once_ours()
        self.assertTrue(self.ask("list", now=later + 1)["result"]["lease"])
        r = self.ask("rekey", now=later + 2)
        self.assertEqual((r["state"], r["result"]["lease"], "retired" in r["result"]), ("done", True, False))
        self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], theirs)

    def test_turning_off_never_deletes_another_install_s(self):
        later, theirs = self._anothers_under_a_name_once_ours()
        then = later + 8 * DAY   # their lease over
        for escrow in (True, False):
            with self.subTest(escrow=escrow):
                configure(self.db, self.fake, phrase=P2, escrow=escrow)
                rid = offsite_jobs.submit(self.db, "prune", who=ADMIN, params={"all": True})
                offsite_jobs.run(rid, then)
                self.assertEqual(self.last("prune")["state"], "done", self.last("prune")["message"])
                self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], theirs)

    def test_a_new_phrase_s_envelope_takes_the_next_number(self):
        self.sent()
        self.assertIn("sanguity/sanguity-keys.sge", self.fake.keys())
        r = self.new_phrase()
        self.assertEqual((r["state"], r["result"]["envelope"], r["result"]["retired"]), ("done", "sanguity-keys-1.sge", []))
        self.assertEqual(self.envelope("sanguity-keys-1.sge", P2)["writer"], offsite.install_uid(self.db))
        self.assertNotIn("sanguity/sanguity-keys.sge", self.fake.keys())
        self.assertEqual(self.ask("list")["result"]["lease"], False)

    def _fail_read_back_for(self, target_name):
        real_read = offsite_s3.Target.read

        def altered_read(target_self, name, *a, **kw):
            data = real_read(target_self, name, *a, **kw)
            return data[:-1] + bytes([data[-1] ^ 0xFF]) if name == target_name else data
        return mock.patch.object(offsite_s3.Target, "read", altered_read)   # weakened: only the read-back of that one name differs

    def test_a_failed_read_back_keeps_the_old_one(self):
        self.sent()
        before = self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"]
        with self._fail_read_back_for("sanguity-keys-1.sge"):
            r = self.new_phrase()
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.READ_BACK))
        self.assertEqual(offsite.recovery_entropy(self.db), P1)
        self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys.sge"]["data"], before)
        self.assertEqual(self.envelope("sanguity-keys.sge", P1)["writer"], offsite.install_uid(self.db))
        self.assertNotIn("sanguity/sanguity-keys-1.sge", self.fake.keys())
        lr = self.ask("list")
        self.assertEqual(lr["result"]["lease"], False)
        self.assertNotIn(offsite_jobs.Refused.LEASE, offsite_jobs.status(self.db)["warnings"])

    def _read_back_as(self, data):
        """A new phrase whose -1 the storage holds as data(what was sent) by the read-back (None: gone); its run."""
        def swap(fake, bucket, key, query):
            if key.endswith("/sanguity-keys-1.sge"):
                fake.objects[bucket][key]["data"] = data(fake.objects[bucket][key]["data"])
                if fake.objects[bucket][key]["data"] is None:
                    del fake.objects[bucket][key]
        self.fake.on_put = swap
        r = self.new_phrase()
        self.fake.on_put = None
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.READ_BACK))
        self.assertEqual(offsite.recovery_entropy(self.db), P1)
        return r

    def test_another_s_at_the_read_back_is_left_alone(self):   # review 1221, M4: both took the same next number
        theirs = offsite.seal_envelope(bytes(16), [K9], "other", self.t)
        for data in (theirs, b"zq7" * 40000):   # (the second: too large to be an envelope)
            with self.subTest(size=len(data)):
                self.tearDown_one()
                self.sent()
                r = self._read_back_as(lambda sent: data)
                self.assertIsNone(r["result"])
                self.assertEqual(self.fake.seen("DELETE", "object"), [])
                self.assertEqual(self.fake.objects[fakes3.BUCKET]["sanguity/sanguity-keys-1.sge"]["data"], data)
                self.assertTrue(self.ask("list")["result"]["lease"], "another install's: its lease holds")

    def test_ours_cut_short_or_changed_is_deleted(self):
        for data in (lambda sent: sent[:12], lambda sent: b"", lambda sent: sent[:-1] + bytes([sent[-1] ^ 1])):
            with self.subTest():
                self.tearDown_one()
                self.sent()
                self.assertIsNone(self._read_back_as(data)["result"])
                self.assertNotIn("sanguity/sanguity-keys-1.sge", self.fake.keys())
                self.assertFalse(self.ask("list")["result"]["lease"])

    def test_not_there_at_the_read_back(self):   # it may show up later: noted as ours, nothing deleted by name
        self.sent()
        r = self._read_back_as(lambda sent: None)
        self.assertEqual(r["result"]["retired"], ["sanguity-keys-1.sge"])
        self.assertEqual(self.fake.seen("DELETE", "object"), [])

    def test_a_failed_read_back_under_a_lock_is_retired(self):
        self.fake.lock = True
        self.sent(lockDays=30)
        self.assertEqual([k for k in self.fake.keys() if "keys" in k], ["sanguity/sanguity-keys-1.sge"])
        with self._fail_read_back_for("sanguity-keys-2.sge"):
            r = self.new_phrase()
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.READ_BACK))
        self.assertEqual(r["result"], {"retired": ["sanguity-keys-2.sge"], "target": offsite_jobs.target_id(offsite_jobs.config(self.db))})
        self.assertEqual(offsite.recovery_entropy(self.db), P1)
        lr = self.ask("list")
        self.assertEqual(lr["result"]["lease"], False)
        self.assertEqual(offsite_jobs.status(self.db)["state"], "ok")

    def test_the_same_in_storage_mode(self):
        self.sent(deletes="storage")
        with self._fail_read_back_for("sanguity-keys-1.sge"):
            r = self.new_phrase()
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.READ_BACK))
        self.assertEqual(self.fake.seen("DELETE", "object"), [])
        self.assertEqual(r["result"], {"retired": ["sanguity-keys-1.sge"], "target": offsite_jobs.target_id(offsite_jobs.config(self.db))})
        self.assertEqual(self.ask("list")["result"]["lease"], False)

    # review 1221, I3: whatever stops a new phrase after its envelope may be at the storage, that one never holds the lease

    def _never_a_lease(self, r, message):
        """After a new phrase that failed with -1 stored: the old one kept, no lease, and the next write clears -1."""
        self.assertEqual((r["state"], r["message"]), ("failed", message))
        self.assertIn("sanguity/sanguity-keys-1.sge", self.fake.keys())
        self.assertIn("sanguity-keys-1.sge", r["result"]["retired"])
        self.assertEqual(offsite.recovery_entropy(self.db), P1)
        self.assertEqual(self.envelope("sanguity-keys.sge", P1)["writer"], offsite.install_uid(self.db))
        lr = self.ask("list")
        self.assertEqual((lr["result"]["lease"], lr["result"]["envelope"]), (False, "sanguity-keys.sge"))
        self.assertEqual(offsite_jobs.status(self.db)["state"], "ok")
        r = self.ask("rekey", now=self.t + 1)
        self.assertEqual((r["state"], r["result"]["envelope"]), ("done", "sanguity-keys.sge"))
        self.assertEqual([k for k in self.fake.keys() if "keys" in k], ["sanguity/sanguity-keys.sge"])
        self.assertNotIn("retired", r["result"])

    def _read_raises(self, error):
        real = offsite_s3.Target.read

        def read(target_self, name, *a, **kw):
            if name == "sanguity-keys-1.sge":
                raise error
            return real(target_self, name, *a, **kw)
        return mock.patch.object(offsite_s3.Target, "read", read)   # weakened: only the read-back of that one name fails

    def test_the_network_gone_at_the_read_back(self):
        self.sent()
        said = offsite_s3.S3Error.UNREACHABLE.format(why="timed out")
        with self._read_raises(offsite_s3.S3Error(said, retry=True)):
            r = self.new_phrase()
        self._never_a_lease(r, said)

    def test_the_answer_to_the_write_lost(self):
        self.sent()
        said, real = offsite_s3.S3Error.UNREACHABLE.format(why="timed out"), offsite_s3.Target.write

        def lost(target_self, name, *a, **kw):
            real(target_self, name, *a, **kw)
            raise offsite_s3.S3Error(said, retry=True)
        with mock.patch.object(offsite_s3.Target, "write", lost):   # weakened: written as ever, its answer lost
            r = self.new_phrase()
        self._never_a_lease(r, said)

    def _killed(self, patch):
        """A new phrase's run ended by a kill in patch, then the app's next start; its row."""
        rid = offsite_jobs.submit(self.db, "rekey", who=ADMIN, params={"entropy": P2})
        with patch, self.assertRaises(_Killed):
            offsite_jobs.run(rid)
        self.assertEqual(offsite_jobs.recover(self.db), 1)
        r = dict(self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())
        r["result"] = json.loads(r["result"]) if r["result"] else None
        return r

    def test_killed_before_the_read_back(self):
        self.sent()
        self._never_a_lease(self._killed(self._read_raises(_Killed())), INTERRUPTED)

    def test_killed_once_the_new_phrase_is_kept(self):   # its envelopes under the old phrase, not deleted yet
        for sent in (True, False):   # (False: every copy deleted since, so no envelope is written)
            with self.subTest(sent=sent):
                self.tearDown_one()
                self.sent()
                if not sent:
                    self.db.execute("UPDATE offsite_copies SET state='deleted'")
                r = self._killed(mock.patch.object(offsite_jobs, "_tidy", side_effect=_Killed()))   # weakened: the kill itself
                self.assertEqual((r["state"], r["message"]), ("failed", INTERRUPTED))
                self.assertEqual(offsite.recovery_entropy(self.db), P2)
                self.assertIn("sanguity/sanguity-keys.sge", self.fake.keys())
                self.assertFalse(self.ask("list")["result"]["lease"])
                self.assertEqual(self.ask("rekey", now=self.t + 1)["state"], "done")
                self.assertEqual([k for k in self.fake.keys() if "keys" in k],
                                 ["sanguity/sanguity-keys-1.sge"] if sent else ["sanguity/sanguity-keys.sge"])

    def test_an_update_s_freeze_at_the_read_back(self):   # back in the queue, then run again after the update
        self.sent()
        rid = offsite_jobs.submit(self.db, "rekey", who=ADMIN, params={"entropy": P2})
        begun = lambda: "update" if "sanguity/sanguity-keys-1.sge" in self.fake.keys() else None   # noqa: E731
        with mock.patch.object(offsite_jobs.updater, "frozen", side_effect=begun):   # weakened: the freeze itself, once -1 is sent
            offsite_jobs.run(rid)
        self.assertEqual(self.db.execute("SELECT state FROM offsite_runs WHERE id=?", (rid,)).fetchone()[0], "queued")
        offsite_jobs.run(rid)
        r = dict(self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())
        got = json.loads(r["result"])
        self.assertEqual((r["state"], got["envelope"], got["lease"], got["retired"]), ("done", "sanguity-keys-2.sge", False, []))
        self.assertEqual([k for k in self.fake.keys() if "keys" in k], ["sanguity/sanguity-keys-2.sge"])

    def test_a_write_without_a_new_phrase_is_as_before(self):
        self.sent()
        r = self.ask("rekey", now=self.t + 1)
        self.assertEqual((r["state"], r["result"]["envelope"]), ("done", "sanguity-keys.sge"))
        self.assertEqual(self.envelope("sanguity-keys.sge", P1)["updated"], self.t + 1)


class Deleting(Base):
    """(slice 4, R9) One copy deleted by name: only while Sanguity deletes, only one present here, never one still
    locked, never under a lease; noted; the envelope written again without keys no copy needs."""

    def setUp(self):
        super().setUp()
        self.t = int(time.time())

    def sent(self, *stamps, **over):
        names = self.backups(*stamps)
        configure(self.db, self.fake, **over)
        offsite_jobs.run_due(self.t)
        self.assertEqual([c["name"] for c in copies(self.db)], names)
        return names

    def delete(self, name, now=None):
        rid = offsite_jobs.submit(self.db, "prune", who=ADMIN, name=name)
        offsite_jobs.run(rid, now)
        r = dict(self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())
        r["result"] = json.loads(r["result"]) if r["result"] else None
        return r

    def test_one_name_deleted(self):
        a, = self.sent(D1)
        b, = self.backups(D2)
        offsite_jobs.run_due(self.t + 1)
        self.ask("check", name=b)   # the newest checked copy: the admin may still delete it by name
        r = self.delete(b)
        self.assertEqual((r["state"], r["result"]["deleted"], r["result"]["name"]), ("done", 1, b), r["message"])
        self.assertEqual({c["name"]: c["state"] for c in copies(self.db)}, {a: "present", b: "deleted"})
        self.assertNotIn(f"sanguity/{b}.sge", self.fake.keys())
        self.assertIn(f"sanguity/{a}.sge", self.fake.keys())
        self.assertEqual(noted(self.db, "offsite.delete"), [("ada", {"name": b})])
        r = self.delete(f"{a}.sge")
        self.assertEqual(r["state"], "done")
        self.assertEqual(self.delete(a)["message"], offsite_jobs.Refused.NO_COPY, "gone already")

    def test_the_envelope_drops_keys_no_copy_needs(self):
        configure(self.db, self.fake, keepMonthly=15)   # (400 days reach back into 15 calendar months at most: retention keeps the copy)
        k1 = crypto.keyring.load()[0]
        old, = Pruning.seed(self, [400])
        k2 = rotate()
        offsite_jobs.recover(self.db)   # as the app's start after setup new-key: k1 remembered, a copy needs it
        atrest.seal_everything(self.db)
        drop_line(KEY_FILE, k1)
        crypto.keyring.reset()
        self.backups(D1)
        offsite_jobs.run_due(self.t)
        self.assertEqual(self.envelope()["keys"], [k2, k1])
        r = self.delete(old)
        self.assertEqual(r["state"], "done", r["message"])
        self.assertEqual(self.envelope()["keys"], [k2])
        self.assertIsNone(dbm.meta_get(self.db, offsite.KEYS_META))

    def test_refused_under_a_lease(self):
        a, = self.sent(D1)
        self.fake.put_object("sanguity/sanguity-keys-9.sge", offsite.seal_envelope(P1, [K9], "other", self.t - DAY))
        r = self.delete(a)
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.LEASE))
        self.assertEqual(self.fake.seen("DELETE"), [])
        self.assertEqual(copies(self.db)[0]["state"], "present")
        self.assertEqual(noted(self.db, "offsite.delete"), [])

    def test_a_locked_one_is_never_sent_a_delete(self):
        self.fake.lock = True
        a, = self.sent(D1, lockDays=30)
        r = self.delete(a)
        end = datetime.date.fromtimestamp(self.t + 30 * DAY).isoformat()
        self.assertEqual((r["state"], r["message"]), ("failed", f"That copy is locked at the storage until {end}."))
        settings.put(self.db, "offsite.lockDays", 0)   # lowered: the high-water mark still holds it
        settings.forget_saved()
        r = self.delete(a)
        self.assertEqual((r["state"], r["message"]), ("failed", f"That copy is locked at the storage until {end}."))
        self.assertEqual(self.fake.seen("DELETE"), [])

    def test_never_in_storage_mode(self):
        a, = self.sent(D1, deletes="storage")
        r = self.delete(a)
        self.assertEqual((r["state"], r["message"]), ("failed", "Sanguity doesn't delete copies while “My storage does” is chosen."))
        self.assertEqual(self.fake.seen("DELETE"), [])


class TurningOff(Base):
    """(slice 4, R10) Turning off with every copy deleted: every copy present and this install's envelopes, never
    another writer's, then off with the sign-in and the phrase forgotten; a failure other than a lock turns nothing
    off; locked copies counted and kept."""

    def setUp(self):
        super().setUp()
        self.t = int(time.time())

    def off(self, now=None):
        rid = offsite_jobs.submit(self.db, "prune", who=ADMIN, params={"all": True})
        offsite_jobs.run(rid, now)
        r = dict(self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())
        r["result"] = json.loads(r["result"]) if r["result"] else None
        return r

    def test_every_copy_and_our_envelopes(self):
        self.backups(D1)
        configure(self.db, self.fake)
        offsite_jobs.run_due(self.t)
        self.backups(D2)
        offsite_jobs.run_due(self.t + 1)
        self.fake.put_object("sanguity/sanguity-keys-5.sge", offsite.seal_envelope(P1, [K9], "other", self.t - 30 * DAY),
                             at=self.t - 30 * DAY)   # another writer's, its lease long over
        self.fake.put_object("sanguity/notes.txt", b"zq7 the admin's own file")
        r = self.off()
        self.assertEqual((r["state"], r["result"]["deleted"], r["result"]["locked"], r["result"]["envelopes"]),
                         ("done", 2, 0, 1), r["message"])
        self.assertEqual(self.fake.keys(), ["sanguity/notes.txt", "sanguity/sanguity-keys-5.sge"])
        self.assertEqual({c["state"] for c in copies(self.db)}, {"deleted"})
        settings.forget_saved()
        self.assertEqual(settings.install_value("offsite.kind"), "off")
        self.assertIsNone(offsite.storage_secret(self.db))
        self.assertIsNone(offsite.recovery_entropy(self.db))
        self.assertEqual(noted(self.db, "offsite.off"), [("ada", {"deleted": 2, "locked": 0})])
        self.assertEqual(offsite_jobs.status(self.db)["state"], "off")

    def test_a_failed_delete_turns_nothing_off(self):
        self.backups(D1, D2)
        configure(self.db, self.fake, send="every")
        offsite_jobs.run_due(self.t)
        self.fake.fail("DELETE", "object", 500, "InternalError", times=3)
        with mock.patch.object(offsite_s3, "WAITS", (0, 0)):   # weakened: the 2 and 8 seconds between tries aren't waited here
            r = self.off()
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_s3.S3Error.UNAVAILABLE.format(status=500)))
        settings.forget_saved()
        self.assertEqual(settings.install_value("offsite.kind"), "s3")
        self.assertIsNotNone(offsite.storage_secret(self.db))
        self.assertEqual(offsite.recovery_entropy(self.db), P1)
        self.assertEqual(noted(self.db, "offsite.off"), [])
        self.assertIn("sanguity/sanguity-keys.sge", self.fake.keys())

    def test_locked_copies_are_counted_and_kept(self):
        self.fake.lock = True
        a, = self.backups(D1)
        configure(self.db, self.fake, lockDays=30)
        offsite_jobs.run_due(self.t)
        r = self.off()
        self.assertEqual((r["state"], r["result"]["deleted"], r["result"]["locked"], r["result"]["envelopes_left"]),
                         ("done", 0, 1, 1), r["message"])
        self.assertEqual(self.fake.seen("DELETE"), [])
        self.assertIn(f"sanguity/{a}.sge", self.fake.keys())
        settings.forget_saved()
        self.assertEqual(settings.install_value("offsite.kind"), "off")
        self.assertEqual(noted(self.db, "offsite.off"), [("ada", {"deleted": 0, "locked": 1})])

    def test_refused_in_storage_mode_and_under_a_lease(self):
        self.backups(D1)
        configure(self.db, self.fake, deletes="storage")
        offsite_jobs.run_due(self.t)
        r = self.off()
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.STORAGE_DELETES))
        settings.put(self.db, "offsite.deletes", "sanguity")
        settings.forget_saved()
        self.fake.put_object("sanguity/sanguity-keys-9.sge", offsite.seal_envelope(P1, [K9], "other", self.t - DAY))
        r = self.off()
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.LEASE))
        self.assertEqual(self.fake.seen("DELETE"), [])
        settings.forget_saved()
        self.assertEqual(settings.install_value("offsite.kind"), "s3")


class Rekey(Base):

    def test_a_rekey_run_rewrites_at_once(self):
        self.backups(D1)
        configure(self.db, self.fake)
        t = int(time.time())
        offsite_jobs.run_due(t)
        self.assertEqual(len(self.envelope_puts()), 1)
        r = self.ask("rekey", now=t + 1)
        self.assertEqual((r["state"], r["result"]["envelope"]), ("done", "sanguity-keys.sge"))
        self.assertEqual(len(self.envelope_puts()), 2)
        self.assertEqual(self.envelope()["updated"], t + 1)


class OffFailureSkip(Base):
    """Carry-over from off-site 4 (M6): uploads failed with Refused.OFF leave no warning or retry delay after turning back on."""

    def test_off_failure_causes_no_warning_or_retry_delay(self):
        t = int(time.time())
        self.backups(D1)
        rid = offsite_jobs.submit(self.db, "upload", origin="schedule", now=t)
        offsite_jobs.run(rid, t)
        r = runs(self.db)[-1]
        self.assertEqual((r["state"], r["message"]), ("failed", offsite_jobs.Refused.OFF))
        configure(self.db, self.fake)
        st = offsite_jobs.status(self.db, t + 1)
        self.assertEqual(st["warnings"], [])
        self.assertNotEqual(st["state"], "failed")
        self.assertEqual(offsite_jobs._retry_at(self.db), 0)
        made = offsite_jobs.run_due(t + 1)
        self.assertTrue(made, "upload ran right away without waiting for RETRY")


if __name__ == "__main__":
    unittest.main()
