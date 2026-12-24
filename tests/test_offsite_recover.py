#!/usr/bin/env python3
"""Off-site backups (#156), slice 5: disaster recovery on a new machine (server/offsite_recover.py and
docker/setup.py recover-offsite), against a fake S3 (tests/fakes3.py) on 127.0.0.1 only. Fictional keys and data only.

  python3 tests/test_offsite_recover.py
"""
import atexit, base64, errno, fcntl, glob, json, os, shutil, sqlite3, stat, subprocess, sys, tempfile, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-offsite-recover-test-")
atexit.register(shutil.rmtree, TMP, True)
DATA, FOLDER = os.path.join(TMP, "data"), os.path.join(TMP, "backups")
KEYS = os.path.join(TMP, "keys")
STORE = os.path.join(TMP, "watch")
os.environ.update(
    SANGUITY_DATA=DATA,
    SANGUITY_RECORDS=os.path.join(TMP, "records"),
    SANGUITY_BUILD=os.path.join(DATA, "build"),
    SANGUITY_WATCH_FILE=os.path.join(STORE, "public", "daily.json"),
    SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
    SANGUITY_WATCH_STORE=STORE,
    SANGUITY_WATCH_KEYS=os.path.join(STORE, "keys", "receiver-secrets.json"),
    PASSWORD_MIN_LENGTH="12",
    SANGUITY_KEY_FILE=os.path.join(KEYS, "data_key"),
    SANGUITY_BACKUPS=FOLDER,
)
for d in ("data", "records", "keys", "watch/public", "watch/keys", "backups"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from server import backup, config, crypto, db as dbm, manage, net, offsite, offsite_jobs, offsite_recover, offsite_s3, outside, settings  # noqa: E402
from tests import fakes3, netguard  # noqa: E402

KEY_FILE = config.KEY_FILE
P1 = bytes(range(16))
P2 = bytes(range(16, 32))
K1 = bytes([1]) * 32
K2 = bytes([2]) * 32
K3 = bytes([3]) * 32
SETUP_PY = os.path.join(ROOT, "docker", "setup.py")


def setUpModule():
    crypto.make_key_file(KEY_FILE)
    dbm.init()
    netguard.install()


def tearDownModule():
    netguard.uninstall()
    netguard.check()


def make_target(fake, **over):
    vals = {
        "endpoint": fake.url,
        "region": fakes3.REGION,
        "bucket": fakes3.BUCKET,
        "prefix": "sanguity",
        "addressing": "path",
        **over,
    }
    return offsite_recover.target(vals, fakes3.ACCESS_KEY_ID, fakes3.SECRET)


def run_setup(folder_root, answers, extra_args=(), env_over=None):
    auth = os.path.join(folder_root, "auth")
    data = os.path.join(folder_root, "data")
    backups = os.path.join(folder_root, "backups")
    watch = os.path.join(folder_root, "watch")
    env = {
        **os.environ,
        "SANGUITY_APP": ROOT,
        "SANGUITY_AUTH": auth,
        "SANGUITY_DATA": data,
        "SANGUITY_BACKUPS": backups,
        "SANGUITY_WATCH": watch,
        "SANGUITY_KEY_FILE": os.path.join(auth, "data_key"),
        "PUID": str(os.getuid()),
        "PGID": str(os.getgid()),
        **(env_over or {}),
    }
    if env_over and "SANGUITY_KEY_FILE" in env_over:
        env["SANGUITY_KEY_FILE"] = env_over["SANGUITY_KEY_FILE"]
    r = subprocess.run(
        [sys.executable, "-I", SETUP_PY, "recover-offsite", *extra_args],
        input="\n".join(answers) + ("\n" if answers is not None else ""),
        text=True,
        capture_output=True,
        env=env,
    )
    return r


def fresh_dirs(prefix="new-"):
    d = tempfile.mkdtemp(prefix=prefix, dir=TMP)
    for sub in ("auth", "data", "backups", "watch"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    return d


def read_bytes(p):
    with open(p, "rb") as f:
        return f.read()


def read_text(p, encoding="utf-8"):
    with open(p, encoding=encoding) as f:
        return f.read()


def start_fake(test):
    fake = fakes3.FakeS3()
    fake.start()
    test.addCleanup(fake.stop)
    return fake


def make_real_backup(folder, stamp_time=None):
    """Create a verified local backup of the current test DB in folder and return (name, path)."""
    old_dir = config.BACKUP_DIR
    config.BACKUP_DIR = folder
    try:
        path = backup.create(dest=folder)
    finally:
        config.BACKUP_DIR = old_dir
    return os.path.basename(path), path


def seed_event(db, title="Fictional check"):
    row = db.execute("SELECT id FROM profiles LIMIT 1").fetchone()
    pid = row[0] if row else db.execute("INSERT INTO profiles(name, created) VALUES(?, ?)", ("Zq7 Fictional", dbm.now())).lastrowid
    irow = db.execute("SELECT id FROM imports WHERE profile_id=? LIMIT 1", (pid,)).fetchone()
    iid = irow[0] if irow else db.execute(
        "INSERT INTO imports(profile_id, at, origin, format) VALUES(?, ?, 'manual', 'sanguity-data')",
        (pid, dbm.now()),
    ).lastrowid
    db.execute("INSERT INTO events(profile_id, import_id, body) VALUES(?, ?, ?)",
               (pid, iid, crypto.enc(json.dumps({"title": title}))))


class Gateway(unittest.TestCase):
    def setUp(self):
        self.fake = start_fake(self)

    def test_the_purpose_is_off_site_backups(self):
        self.assertEqual(offsite_recover.PURPOSE, outside.OFFSITE)

    def test_only_the_typed_host(self):
        t = make_target(self.fake)
        self.assertTrue(t.permit.allows(f"127.0.0.1:{self.fake.port}"))
        with self.assertRaises(net.Refused):
            t.permit.contact("other.zq7.example")

    def test_hooks_set_and_put_back(self):
        p = net.Proxy("http", "proxy.lan", 3128)
        with mock.patch.multiple(net, POLICY=net.POLICY, ADDRESS_POLICY=net.ADDRESS_POLICY, PROXY=net.PROXY):   # weakened: the hooks are this process's; put back for the other tests
            offsite_recover.gateway(p)
            self.assertIsNone(net.POLICY("Off-site backups", "s3.zq7.example"))
            self.assertIsNone(net.ADDRESS_POLICY("10.0.0.1"))
            self.assertIs(net.PROXY(), p)

    def test_the_proxy_from_its_address(self):
        p = offsite_recover.proxy_from("http://u:p@proxy.lan:3128", "a.lan,10.0.0.0/8")
        self.assertEqual((p.scheme, p.host, p.port, p.user, p.password, p.bypass),
                         ("http", "proxy.lan", 3128, "u", "p", ["a.lan", "10.0.0.0/8"]))
        s = offsite_recover.proxy_from("socks5://proxy.lan:1080")
        self.assertEqual((s.scheme, s.host, s.port, s.user, s.password, s.bypass),
                         ("socks5", "proxy.lan", 1080, "", "", []))
        for bad in ("ftp://proxy.lan:21", "http://proxy.lan", "http://proxy.lan:3128/path", "not-a-url", "http://proxy.lan:99999"):
            with self.subTest(bad=bad), self.assertRaises(offsite_recover.Refused) as cm:
                offsite_recover.proxy_from(bad)
            self.assertEqual(str(cm.exception), offsite_recover.Refused.PROXY)
        self.assertIsNone(offsite_recover.proxy_from(""))
        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://env.proxy:8080", "NO_PROXY": "local.lan"}, clear=False):
            ep = offsite_recover.proxy_from_env(None)
            self.assertEqual((ep.host, ep.port, ep.bypass), ("env.proxy", 8080, ["local.lan"]))

    def test_http_only_to_a_local_address(self):
        with mock.patch.object(net, "resolve", return_value=["93.184.215.14"]):   # weakened: DNS stubbed so no real lookup leaves
            t = offsite_recover.target(
                {"endpoint": "http://s3.zq7.example", "bucket": "zq7-bucket", "prefix": "sanguity", "addressing": "path"},
                fakes3.ACCESS_KEY_ID, fakes3.SECRET,
            )
            with self.assertRaises(offsite_s3.S3Error) as cm:
                t.list()
            self.assertEqual(cm.exception.said, offsite_s3.S3Error.NOT_LOCAL.format(host="s3.zq7.example"))


class Envelopes(unittest.TestCase):
    def setUp(self):
        self.fake = start_fake(self)
        self.t = make_target(self.fake)

    def test_the_newest_it_can_open(self):
        now = int(time.time())
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K1, K2], "u1", now))
        self.fake.put_object("sanguity/sanguity-keys-2.sge", offsite.seal_envelope(P2, [K3], "u2", now + 10))
        keys = offsite_recover.keys_from(self.t, self.t.list(), P1)
        self.assertEqual(keys, [K1, K2])
        reads = [r[1] for r in self.fake.seen("GET", "object")]
        self.assertEqual(reads, [f"/{fakes3.BUCKET}/sanguity/sanguity-keys-2.sge", f"/{fakes3.BUCKET}/sanguity/sanguity-keys.sge"])

    def test_the_one_written_last_wins_over_the_higher_number(self):
        now = int(time.time())
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K2, K1], "u1", now))
        self.fake.put_object("sanguity/sanguity-keys-9.sge", offsite.seal_envelope(P1, [K1], "u1", now - 5000))
        keys, at = offsite_recover.newest_keys(self.t, self.t.list(), P1)
        self.assertEqual((keys, at), ([K2, K1], now))
        self.assertEqual(offsite_recover.keys_from(self.t, self.t.list(), P1), [K2, K1])

    def test_a_name_with_no_real_time_is_not_a_copy(self):
        listing = [{"name": "sanguity-backup-20260230-000000.tar.gz.sge", "size": 5, "at": 1},
                   {"name": "sanguity-backup-20261211-030000.tar.gz.sge", "size": 5, "at": 1}]
        self.assertEqual([c["name"] for c in offsite_recover.copies(listing)], ["sanguity-backup-20261211-030000.tar.gz"])
        self.assertEqual(offsite_recover.copy_when("sanguity-backup-20260230-000000.tar.gz"), "sanguity-backup-20260230-000000.tar.gz")

    def test_wrong_words_before_any_download(self):
        now = int(time.time())
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K1], "u1", now))
        self.fake.put_object("sanguity/sanguity-backup-20261211-030000.tar.gz.sge", b"dummy")
        with self.assertRaises(offsite_recover.Refused) as cm:
            offsite_recover.keys_from(self.t, self.t.list(), P2)
        self.assertEqual(str(cm.exception), offsite_recover.Refused.WRONG_WORDS)
        copy_gets = [r for r in self.fake.seen("GET", "object") if "backup-" in r[1]]
        self.assertEqual(copy_gets, [])

    def test_no_envelope(self):
        self.fake.put_object("sanguity/sanguity-backup-20261211-030000.tar.gz.sge", b"dummy")
        with self.assertRaises(offsite_recover.Refused) as cm:
            offsite_recover.keys_from(self.t, self.t.list(), P1)
        self.assertEqual(str(cm.exception), offsite_recover.Refused.NO_ENVELOPE)

    def test_an_oversized_or_damaged_one_is_passed_over(self):
        now = int(time.time())
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K1], "u1", now))
        bad = bytearray(offsite.seal_envelope(P1, [K2], "u1", now + 5))
        bad[-1] ^= 0xFF
        self.fake.put_object("sanguity/sanguity-keys-1.sge", bytes(bad))
        self.fake.put_object("sanguity/sanguity-keys-2.sge", b"x" * (offsite._ENVELOPE_MOST + 1))
        keys = offsite_recover.keys_from(self.t, self.t.list(), P1)
        self.assertEqual(keys, [K1])

    def test_a_damaged_one_isnt_said_to_be_wrong_words(self):
        """The right words with the only key envelope damaged, or no envelope at all by its size: said so, not that the words
        are wrong."""
        whole = offsite.seal_envelope(P1, [K1], "u1", int(time.time()))
        for blob in (whole[:-1] + bytes([whole[-1] ^ 1]), whole[:20], b"x" * (offsite._ENVELOPE_MOST + 1)):
            self.fake.put_object("sanguity/sanguity-keys.sge", blob)
            with self.assertRaises(offsite_recover.Refused) as cm:
                offsite_recover.keys_from(self.t, self.t.list(), P1)
            self.assertEqual(str(cm.exception), offsite_recover.Refused.ENVELOPE_DAMAGED)
        self.assertIn("the words may still be right", offsite_recover.Refused.ENVELOPE_DAMAGED)

    def test_at_most_256_read(self):
        now = int(time.time())
        self.fake.put_object("sanguity/sanguity-keys.sge", offsite.seal_envelope(P1, [K1], "u1", now))
        for i in range(1, 260):
            self.fake.put_object(f"sanguity/sanguity-keys-{i}.sge", offsite.seal_envelope(P2, [K2], "u2", now + i))
        with self.assertRaises(offsite_recover.Refused) as cm:
            offsite_recover.keys_from(self.t, self.t.list(), P1)
        self.assertEqual(str(cm.exception), offsite_recover.Refused.WRONG_WORDS)
        self.assertEqual(len(self.fake.seen("GET", "object")), 256)


class KeyFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="keyfile-", dir=TMP)
        self.data = os.path.join(self.dir, "data")
        os.makedirs(self.data)
        self.key_file = os.path.join(self.dir, "data_key")

    def test_holds_records(self):
        self.assertFalse(offsite_recover.holds_records(self.data))
        db_path = os.path.join(self.data, "sanguity.db")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY)")
        conn.commit()
        conn.close()
        before_bytes = read_bytes(db_path)
        before_mtime = os.path.getmtime(db_path)
        self.assertFalse(offsite_recover.holds_records(self.data))
        conn = sqlite3.connect(db_path)
        conn.execute("INSERT INTO events VALUES (1)")
        conn.commit()
        conn.close()
        before_bytes = read_bytes(db_path)
        before_mtime = os.path.getmtime(db_path)
        self.assertTrue(offsite_recover.holds_records(self.data))
        self.assertEqual(read_bytes(db_path), before_bytes)
        self.assertEqual(os.path.getmtime(db_path), before_mtime)
        self.assertFalse(os.path.exists(db_path + "-wal"))
        self.assertFalse(os.path.exists(db_path + "-shm"))
        with open(db_path, "wb") as f:
            f.write(b"zq7 not a sqlite database")
        self.assertTrue(offsite_recover.holds_records(self.data))

    def test_holds_records_beyond_events(self):   # review 1221, M3: a journal or a medicine list alone is records too
        db_path = os.path.join(self.data, "sanguity.db")
        tables = ("events", "documents", "journal", "med_doses", "med_entries")
        conn = sqlite3.connect(db_path)
        try:
            for t in tables:
                conn.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY)")
            conn.commit()
            self.assertFalse(offsite_recover.holds_records(self.data))
            for t in tables:
                with self.subTest(table=t):
                    conn.execute(f"INSERT INTO {t} VALUES (1)")
                    conn.commit()
                    self.assertTrue(offsite_recover.holds_records(self.data))
                    conn.execute(f"DELETE FROM {t}")
                    conn.commit()
            conn.execute("DROP TABLE events")
            conn.commit()
            self.assertTrue(offsite_recover.holds_records(self.data), "not a database this reads: taken as holding records")
        finally:
            conn.close()

    def test_the_tables_read_are_the_app_s(self):
        db = dbm.connect()
        try:
            have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            db.close()
        self.assertLessEqual(set(offsite_recover.RECORDS), have)

    def test_holds_records_uncheckpointed_wal(self):
        db_path = os.path.join(self.data, "sanguity.db")
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
            conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY)")
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("INSERT INTO events VALUES (1)")
            conn.commit()
            self.assertTrue(os.path.exists(db_path + "-wal"))
            self.assertGreater(os.path.getsize(db_path + "-wal"), 0)
            wal_bytes = read_bytes(db_path + "-wal")
            self.assertTrue(offsite_recover.holds_records(self.data))
            self.assertEqual(read_bytes(db_path + "-wal"), wal_bytes)
        finally:
            conn.close()

    def test_missing_written(self):
        res = offsite_recover.write_keys(self.key_file, [K2, K1], records=False)
        self.assertEqual(res, ("written", 2, None))
        self.assertEqual(stat.S_IMODE(os.stat(self.key_file).st_mode), 0o600)
        text = read_text(self.key_file, encoding="ascii")
        self.assertTrue(text.startswith("# Sanguity's encryption key."))
        self.assertEqual(text.count("\n# "), 1)
        cur, ring = crypto.Keyring(self.key_file).load()
        self.assertEqual(cur, K2)
        self.assertEqual(list(ring.values()), [K2, K1])

    def test_present_no_records_replaced_with_aside(self):
        offsite_recover.write_keys(self.key_file, [K1], records=False)
        old_bytes = read_bytes(self.key_file)
        res = offsite_recover.write_keys(self.key_file, [K2], records=False)
        self.assertEqual(res, ("replaced", 1, self.key_file + ".before-recover"))
        self.assertEqual(read_bytes(self.key_file + ".before-recover"), old_bytes)
        mid_bytes = read_bytes(self.key_file)
        res2 = offsite_recover.write_keys(self.key_file, [K3], records=False)
        self.assertEqual(res2, ("replaced", 1, self.key_file + ".before-recover-2"))
        self.assertEqual(read_bytes(self.key_file + ".before-recover-2"), mid_bytes)
        self.assertEqual(crypto.Keyring(self.key_file).load()[0], K3)

    def test_present_records_appended_and_deduped(self):
        offsite_recover.write_keys(self.key_file, [K1], records=False)
        res = offsite_recover.write_keys(self.key_file, [K1, K2, K3], records=True)
        self.assertEqual(res, ("appended", 2, None))
        _, ring = crypto.Keyring(self.key_file).load()
        self.assertEqual(list(ring.values()), [K1, K2, K3])
        res2 = offsite_recover.write_keys(self.key_file, [K2, K1], records=True)
        self.assertEqual(res2, ("unchanged", 0, None))
        self.assertEqual(list(crypto.Keyring(self.key_file).load()[1].values()), [K1, K2, K3])

    def test_present_records_unreadable_refused(self):
        with open(self.key_file, "wb") as f:
            f.write(b"zq7 not base64!!!\n")
        with self.assertRaises(offsite_recover.Refused) as cm:
            offsite_recover.write_keys(self.key_file, [K1], records=True)
        self.assertEqual(str(cm.exception), offsite_recover.Refused.KEY_FILE_UNREADABLE.format(path=self.key_file))
        self.assertEqual(read_bytes(self.key_file), b"zq7 not base64!!!\n")

    def test_kept_aside_where_no_link_can_be_made(self):   # review 1221, I1
        offsite_recover.write_keys(self.key_file, [K1], records=False)
        old_bytes = read_bytes(self.key_file)
        with mock.patch("os.link", side_effect=OSError(errno.EPERM, "Operation not permitted")):   # weakened: a folder without hard links
            res = offsite_recover.write_keys(self.key_file, [K2], records=False)
        aside = self.key_file + ".before-recover"
        self.assertEqual(res, ("replaced", 1, aside))
        self.assertEqual(read_bytes(aside), old_bytes)
        self.assertEqual(stat.S_IMODE(os.stat(aside).st_mode), 0o600)
        self.assertEqual(crypto.Keyring(self.key_file).load()[0], K2)

    def test_not_replaced_unless_kept_aside_whole(self):
        offsite_recover.write_keys(self.key_file, [K1], records=False)
        old_bytes = read_bytes(self.key_file)
        with mock.patch("os.fsync", side_effect=OSError(errno.ENOSPC, "full")):   # weakened: a full disk, at the aside's sync
            with self.assertRaises(OSError):
                offsite_recover.write_keys(self.key_file, [K2], records=False)
        self.assertEqual(read_bytes(self.key_file), old_bytes)
        self.assertEqual(sorted(os.listdir(self.dir)), ["data", "data_key"], "no half-written copy is left")

    def test_atomic_failure_leaves_old_file_and_no_tmp(self):
        offsite_recover.write_keys(self.key_file, [K1], records=False)
        old_bytes = read_bytes(self.key_file)
        with mock.patch.object(crypto, "replace_synced", side_effect=OSError(errno.ENOSPC, "full")):   # weakened: a failed rename, as a full disk gives
            with self.assertRaises(OSError):
                offsite_recover.write_keys(self.key_file, [K2], records=True)
        self.assertEqual(read_bytes(self.key_file), old_bytes)
        self.assertFalse(os.path.exists(self.key_file + ".tmp"))

    def test_a_tmp_a_kill_left_is_cleared(self):   # review 1221, I2
        elsewhere = os.path.join(self.dir, "elsewhere")
        with open(elsewhere, "wb") as f:
            f.write(b"zq7 not the key file")
        for records, want in ((False, [K1]), (True, [K1, K2])):
            for link in (False, True):   # a link there is removed itself, never written through
                with self.subTest(records=records, link=link):
                    if link:
                        os.symlink(elsewhere, self.key_file + ".tmp")
                    else:
                        with open(self.key_file + ".tmp", "wb") as f:
                            f.write(b"# half")
                    offsite_recover.write_keys(self.key_file, want, records=records)
                    self.assertEqual(list(crypto.Keyring(self.key_file).load()[1].values()), want)
                    self.assertFalse(os.path.lexists(self.key_file + ".tmp"))
                    self.assertEqual(stat.S_IMODE(os.stat(self.key_file).st_mode), 0o600)
                    self.assertEqual(read_bytes(elsewhere), b"zq7 not the key file")
                    if records:
                        offsite_recover.write_keys(self.key_file, [K1], records=False)


class Bringing(unittest.TestCase):
    def setUp(self):
        self.fake = start_fake(self)
        self.t = make_target(self.fake)
        self.work_src = tempfile.mkdtemp(prefix="src-bkp-", dir=TMP)
        self.dest = tempfile.mkdtemp(prefix="dest-bkp-", dir=TMP)
        db = dbm.connect()
        try:
            seed_event(db)
        finally:
            db.close()
        self.name, self.local = make_real_backup(self.work_src)
        self.obj = offsite.object_name(self.name)
        self.sealed_path = os.path.join(self.work_src, self.obj)
        self.sealed = offsite.seal_file(self.local, self.sealed_path)
        self.t.put(self.obj, self.sealed_path, self.sealed.sha256)
        self.keys = list(crypto.keyring.load()[1].values())

    def test_pins_match_offsite_jobs(self):
        self.assertEqual(offsite_recover.ROOM, offsite_jobs.ROOM_GET)
        self.assertTrue(offsite_recover.Refused.DIFFERENT_HERE.startswith(offsite_jobs.Refused.DIFFERENT_HERE))

    def test_copies_filters_and_sorts_newest_first(self):
        listing = [
            {"name": "sanguity-keys.sge", "size": 100, "at": 1},
            {"name": "sanguity-test.txt", "size": 40, "at": 2},
            {"name": "notes.txt", "size": 10, "at": 3},
            {"name": "sanguity-backup-20261210-030000.tar.gz.sge", "size": 500, "at": 10},
            {"name": "sanguity-backup-20261212-030000.tar.gz.sge", "size": 600, "at": 12},
        ]
        got = offsite_recover.copies(listing)
        self.assertEqual([c["name"] for c in got], [
            "sanguity-backup-20261212-030000.tar.gz",
            "sanguity-backup-20261210-030000.tar.gz",
        ])

    def test_good_copy_same_and_different(self):
        copy = offsite_recover.copies(self.t.list())[0]
        self.assertEqual(offsite_recover.bring(self.t, copy, self.dest, self.keys), "placed")
        placed_path = os.path.join(self.dest, self.name)
        self.assertEqual(stat.S_IMODE(os.stat(placed_path).st_mode), 0o600)
        backup.verify(placed_path)
        self.assertEqual(glob.glob(os.path.join(self.dest, ".sanguity-offsite-*")), [])
        self.assertEqual(offsite_recover.bring(self.t, copy, self.dest, self.keys), "same")
        with open(placed_path, "wb") as f:
            f.write(b"zq7 different backup")
        with self.assertRaises(offsite_recover.Refused) as cm:
            offsite_recover.bring(self.t, copy, self.dest, self.keys)
        self.assertEqual(str(cm.exception), offsite_recover.Refused.DIFFERENT_HERE.format(folder=self.dest))
        self.assertEqual(read_bytes(placed_path), b"zq7 different backup")

    def test_brought_where_no_link_can_be_made(self):   # review 1221, I1
        copy = offsite_recover.copies(self.t.list())[0]
        with mock.patch("os.link", side_effect=OSError(errno.EPERM, "Operation not permitted")):   # weakened: a folder without hard links
            self.assertEqual(offsite_recover.bring(self.t, copy, self.dest, self.keys), "placed")
            self.assertEqual(offsite_recover.bring(self.t, copy, self.dest, self.keys), "same")
        self.assertEqual(os.listdir(self.dest), [self.name])

    def test_damaged_truncated_and_wrong_size(self):
        copy = offsite_recover.copies(self.t.list())[0]
        key = f"sanguity/{self.obj}"
        orig = self.fake.objects[fakes3.BUCKET][key]["data"]
        # One byte flipped
        bad = bytearray(orig)
        bad[len(bad) // 2] ^= 0x01
        self.fake.objects[fakes3.BUCKET][key]["data"] = bytes(bad)
        with self.assertRaises(offsite.Refused) as cm:
            offsite_recover.bring(self.t, copy, self.dest, self.keys)
        self.assertEqual(str(cm.exception), offsite.Refused.DAMAGED)
        # Cut short
        self.fake.objects[fakes3.BUCKET][key]["data"] = orig[:-10]
        with self.assertRaises((offsite.Refused, offsite_s3.S3Error)):
            offsite_recover.bring(self.t, copy, self.dest, self.keys)
        # Listed smaller than it is
        self.fake.objects[fakes3.BUCKET][key]["data"] = orig
        smaller = {**copy, "size": len(orig) - 5}
        with self.assertRaises(offsite_s3.S3Error) as cm:
            offsite_recover.bring(self.t, smaller, self.dest, self.keys)
        self.assertEqual(cm.exception.said, offsite_s3.S3Error.WRONG_SIZE)
        self.assertEqual(os.listdir(self.dest), [])

    def test_swapped_names_refused(self):
        other_name = "sanguity-backup-20200101-000000.tar.gz"
        other_obj = offsite.object_name(other_name)
        orig = self.fake.objects[fakes3.BUCKET][f"sanguity/{self.obj}"]["data"]
        self.fake.put_object(f"sanguity/{other_obj}", orig)
        copy = {"name": other_name, "size": len(orig), "at": int(time.time())}
        with self.assertRaises(offsite.Refused) as cm:
            offsite_recover.bring(self.t, copy, self.dest, self.keys)
        self.assertEqual(str(cm.exception), offsite.Refused.OTHER_BACKUP)
        self.assertEqual(os.listdir(self.dest), [])

    def test_missing_key_gives_hint(self):
        copy = offsite_recover.copies(self.t.list())[0]
        with self.assertRaises(offsite.Refused) as cm:
            offsite_recover.bring(self.t, copy, self.dest, [K3])
        self.assertEqual(str(cm.exception), offsite.Refused.NO_KEY + offsite_recover.Refused.NO_KEY_HINT)
        self.assertEqual(os.listdir(self.dest), [])

    def test_no_room_refused(self):
        copy = offsite_recover.copies(self.t.list())[0]
        fake_usage = os.statvfs_result if False else type("U", (), {"total": 1000, "used": 999, "free": 1})()
        with mock.patch("shutil.disk_usage", return_value=fake_usage):   # weakened: only the free space
            with self.assertRaises(offsite_recover.Refused) as cm:
                offsite_recover.bring(self.t, copy, self.dest, self.keys)
        self.assertIn("There isn't room", str(cm.exception))
        self.assertIn("MB", str(cm.exception))
        self.assertEqual(os.listdir(self.dest), [])


class Command(unittest.TestCase):
    def setUp(self):
        self.fake = start_fake(self)
        db = dbm.connect()
        try:
            seed_event(db, "Zq7 command recovery event")
            self.old_events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            self.old_keys = list(crypto.keyring.load()[1].values())
            for k in [k for k in settings.SETTINGS if k.startswith("offsite.")]:
                settings.clear(db, [k], "install")
            for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.KEYS_META, offsite.UID_META, offsite.LOCK_META):
                dbm.meta_set(db, k, None)
            db.execute("DELETE FROM offsite_copies")
            db.execute("DELETE FROM offsite_runs")
            settings.forget_saved()
            self.entropy, self.words = offsite.new_phrase()
            for k, v in (
                ("kind", "s3"), ("endpoint", self.fake.url), ("region", fakes3.REGION),
                ("bucket", fakes3.BUCKET), ("prefix", "sanguity"), ("addressing", "path"), ("escrow", True),
            ):
                settings.put(db, "offsite." + k, v)
            offsite.set_storage_secret(db, {"access_key_id": fakes3.ACCESS_KEY_ID, "secret": fakes3.SECRET})
            offsite.set_recovery_entropy(db, self.entropy)
        finally:
            db.close()
        for old_b in glob.glob(os.path.join(FOLDER, "*.tar.gz")):
            os.remove(old_b)
        self.bkp_name, _ = make_real_backup(FOLDER)
        offsite_jobs.run_due(int(time.time()))
        self.fake.requests.clear()

    def _answers(self, phrase=None, choice=""):
        phrase_line = " ".join(self.words) if phrase is None else phrase
        return [
            "s3",
            self.fake.url,
            fakes3.REGION,
            fakes3.BUCKET,
            "sanguity",
            "path",
            fakes3.ACCESS_KEY_ID,
            fakes3.SECRET,
            phrase_line,
            choice,
        ]

    def test_with_the_phrase_on_a_new_machine(self):
        new = fresh_dirs("cmd-phrase-")
        r = run_setup(new, self._answers())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        new_key_file = os.path.join(new, "auth", "data_key")
        _, ring = crypto.Keyring(new_key_file).load()
        self.assertEqual(list(ring.values()), self.old_keys)
        restored_bkp = os.path.join(new, "backups", self.bkp_name)
        self.assertTrue(os.path.isfile(restored_bkp))
        self.assertIn("docker compose stop app web receiver", r.stdout)
        self.assertIn(f"server.manage restore /backups/{self.bkp_name}", r.stdout)
        self.assertIn("docker compose up -d", r.stdout)
        self.assertEqual(self.fake.seen("PUT"), [])
        self.assertEqual(self.fake.seen("DELETE"), [])
        # Restore with server.manage as a subprocess on the new folders
        env = {
            **os.environ,
            "SANGUITY_DATA": os.path.join(new, "data"),
            "SANGUITY_BACKUPS": os.path.join(new, "backups"),
            "SANGUITY_KEY_FILE": new_key_file,
            "SANGUITY_WATCH_STORE": os.path.join(new, "watch"),
            "SANGUITY_WATCH_FILE": os.path.join(new, "watch", "public", "daily.json"),
            "SANGUITY_WATCH_KEYS": os.path.join(new, "watch", "keys", "receiver-secrets.json"),
        }
        rr = subprocess.run(
            [sys.executable, "-m", "server.manage", "restore", restored_bkp, "--yes"],
            cwd=ROOT, env=env, text=True, capture_output=True,
        )
        self.assertEqual(rr.returncode, 0, rr.stdout + rr.stderr)
        self.assertIn(manage.OFFSITE_PHRASE_THEN, rr.stdout)
        conn = sqlite3.connect(os.path.join(new, "data", "sanguity.db"))
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], self.old_events)
        finally:
            conn.close()

    def test_after_the_first_start(self):
        new = fresh_dirs("cmd-started-")
        env = {
            **os.environ,
            "SANGUITY_APP": ROOT,
            "SANGUITY_AUTH": os.path.join(new, "auth"),
            "SANGUITY_DATA": os.path.join(new, "data"),
            "SANGUITY_BACKUPS": os.path.join(new, "backups"),
            "SANGUITY_WATCH": os.path.join(new, "watch"),
            "SANGUITY_KEY_FILE": os.path.join(new, "auth", "data_key"),
            "PUID": str(os.getuid()),
            "PGID": str(os.getgid()),
        }
        s = subprocess.run([sys.executable, "-I", SETUP_PY, "start"], env=env, text=True, capture_output=True)
        self.assertEqual(s.returncode, 0, s.stdout + s.stderr)
        fresh_key = read_bytes(os.path.join(new, "auth", "data_key"))
        r = run_setup(new, self._answers())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read_bytes(os.path.join(new, "auth", "data_key.before-recover")), fresh_key)
        self.assertTrue(os.path.isfile(os.path.join(new, "backups", self.bkp_name)))

    def test_again_after_a_kill_while_the_key_file_was_written(self):   # review 1221, I2
        new = fresh_dirs("cmd-killed-")
        with open(os.path.join(new, "auth", "data_key.tmp"), "wb") as f:
            f.write(b"# half")
        r = run_setup(new, self._answers())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.listdir(os.path.join(new, "auth")), ["data_key"])
        self.assertEqual(list(crypto.Keyring(os.path.join(new, "auth", "data_key")).load()[1].values()), self.old_keys)

    def test_with_the_key_file(self):
        new = fresh_dirs("cmd-keyfile-")
        dst_key = os.path.join(new, "auth", "data_key")
        shutil.copyfile(KEY_FILE, dst_key)
        before = read_bytes(dst_key)
        r = run_setup(new, self._answers(phrase=""))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read_bytes(dst_key), before)
        self.assertTrue(os.path.isfile(os.path.join(new, "backups", self.bkp_name)))

    def test_wrong_words_three_times(self):
        new = fresh_dirs("cmd-wrong-")
        other_words = " ".join(offsite.words_of(P2))
        ans = [
            "s3",
            self.fake.url, fakes3.REGION, fakes3.BUCKET, "sanguity", "path",
            fakes3.ACCESS_KEY_ID, fakes3.SECRET,
            other_words, other_words, other_words,
        ]
        r = run_setup(new, ans)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(new, "auth", "data_key")))
        self.assertEqual([x for x in self.fake.seen("GET", "object") if "backup-" in x[1]], [])

    def test_a_word_that_isn_t_one_then_the_right_phrase(self):
        new = fresh_dirs("cmd-typo-")
        bad = list(self.words)
        bad[2] = "zq7notaword"
        ans = [
            "s3",
            self.fake.url, fakes3.REGION, fakes3.BUCKET, "sanguity", "path",
            fakes3.ACCESS_KEY_ID, fakes3.SECRET,
            " ".join(bad), " ".join(self.words), "",
        ]
        r = run_setup(new, ans)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Word 3 isn't one of the recovery words. Try again.", r.stdout)

    def test_refused_while_the_app_runs(self):
        new = fresh_dirs("cmd-running-")
        lock_path = os.path.join(new, "data", "app.lock")
        with open(lock_path, "wb") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_SH)
            r = run_setup(new, [])
        self.assertEqual(r.returncode, 1)
        self.assertIn(offsite_recover.Refused.RUNNING, r.stdout)
        self.assertEqual(self.fake.requests, [])

    def _the_app_starts_meanwhile(self, new):
        """The app started (its lock taken) while the storage is listed, before the questions about the key; the run
        after it is refused."""
        real, held = self.fake._on_list, []

        def listed(*a, **kw):
            if not held:
                f = open(os.path.join(new, "data", "app.lock"), "wb")
                self.addCleanup(f.close)
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)
                held.append(f)
            return real(*a, **kw)
        return mock.patch.object(self.fake, "_on_list", listed)   # weakened: listed as ever, the lock taken first

    def test_refused_when_the_app_started_during_the_questions(self):   # review 1221, M2
        new = fresh_dirs("cmd-started-since-")
        key_file = os.path.join(new, "auth", "data_key")
        crypto.make_key_file(key_file)
        before = read_bytes(key_file)
        with self._the_app_starts_meanwhile(new):
            r = run_setup(new, self._answers())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(offsite_recover.Refused.RUNNING, r.stdout)
        self.assertEqual(read_bytes(key_file), before)
        self.assertEqual(os.listdir(os.path.join(new, "auth")), ["data_key"])

    def test_nothing_is_brought_once_the_app_started(self):
        new = fresh_dirs("cmd-started-since-")
        shutil.copyfile(KEY_FILE, os.path.join(new, "auth", "data_key"))
        with self._the_app_starts_meanwhile(new):
            r = run_setup(new, self._answers(phrase=""))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(offsite_recover.Refused.RUNNING, r.stdout)
        self.assertEqual(os.listdir(os.path.join(new, "backups")), [])
        self.assertEqual([x for x in self.fake.seen("GET", "object") if "backup-" in x[1]], [])

    def test_a_key_file_that_can_t_be_read(self):   # review 1221, M5: no word of records nobody looked for
        new = fresh_dirs("cmd-badkey-")
        key_file = os.path.join(new, "auth", "data_key")
        with open(key_file, "wb") as f:
            f.write(b"zq7 not base64!!!\n")
        r = run_setup(new, self._answers(phrase=""))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(offsite_recover.Refused.KEY_FILE_BAD.format(path=key_file), r.stdout)
        self.assertNotIn("holds records", r.stdout)
        self.assertEqual(read_bytes(key_file), b"zq7 not base64!!!\n")

    def test_a_damaged_copy(self):
        new = fresh_dirs("cmd-damaged-")
        key = f"sanguity/{offsite.object_name(self.bkp_name)}"
        b = bytearray(self.fake.objects[fakes3.BUCKET][key]["data"])
        b[len(b) // 2] ^= 0x01
        self.fake.objects[fakes3.BUCKET][key]["data"] = bytes(b)
        r = run_setup(new, self._answers())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(offsite.Refused.DAMAGED, r.stdout)
        self.assertTrue(os.path.isfile(os.path.join(new, "auth", "data_key")))
        self.assertEqual(os.listdir(os.path.join(new, "backups")), [])

    def test_input_ends_early(self):
        new = fresh_dirs("cmd-eof-")
        r = run_setup(new, [self.fake.url])
        self.assertEqual(r.returncode, 1)
        self.assertIn(offsite_recover.Refused.STOPPED, r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_where_asked_again(self):
        new = fresh_dirs("cmd-where-")
        ans = [
            "s3",
            self.fake.url + "/extra", fakes3.REGION, fakes3.BUCKET, "sanguity", "path",
            fakes3.ACCESS_KEY_ID, fakes3.SECRET,
            *self._answers()[1:],
        ]
        r = run_setup(new, ans)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(offsite_s3.S3Error.ADDRESS_FOLDER, r.stdout)

    def test_usage(self):
        new = fresh_dirs("cmd-usage-")
        r = run_setup(new, [], extra_args=("--zq7",))
        self.assertEqual(r.returncode, 2)

    def test_bad_proxy_exits_2(self):
        new = fresh_dirs("cmd-proxy-")
        r = run_setup(new, [], extra_args=("--proxy", "ftp://proxy.lan:21"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(offsite_recover.Refused.PROXY, r.stdout)
        r2 = run_setup(new, [], env_over={"HTTPS_PROXY": "not-a-url"})
        self.assertEqual(r2.returncode, 2, r2.stdout + r2.stderr)
        self.assertIn(offsite_recover.Refused.PROXY_ENV.format(name="HTTPS_PROXY"), r2.stdout)   # (review 1221, M5)
        self.assertNotIn("--proxy", r2.stdout)
        self.assertNotIn("not-a-url", r2.stdout + r2.stderr)

    def test_non_ascii_digit_choice_reprompts(self):
        new = fresh_dirs("cmd-digit-")
        ans = self._answers()[:-1] + ["²", ""]
        r = run_setup(new, ans)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Type a number from 1 to ", r.stdout)

    def test_no_secret_in_argv(self):
        src = read_text(SETUP_PY)
        for bad in ("--secret", "--phrase", "--key", "--access-key"):
            self.assertNotIn(bad, src)

    def test_isolated(self):
        new = fresh_dirs("cmd-iso-")
        report = os.path.join(new, "modules.json")
        r = run_setup(new, self._answers(), env_over={"SANGUITY_TEST_REPORT": report})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        mods = set(json.loads(read_text(report)))
        for forbidden in ("server.outside", "server.settings", "server.offsite_jobs"):
            self.assertNotIn(forbidden, mods)
        self.assertFalse(os.path.exists(os.path.join(new, "data", "sanguity.db")))


class NoLeaks(unittest.TestCase):
    def setUp(self):
        self.fake = start_fake(self)
        db = dbm.connect()
        try:
            seed_event(db, "Zq7 no-leaks event")
            self.old_keys = list(crypto.keyring.load()[1].values())
            for k in [k for k in settings.SETTINGS if k.startswith("offsite.")]:
                settings.clear(db, [k], "install")
            for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.KEYS_META, offsite.UID_META, offsite.LOCK_META):
                dbm.meta_set(db, k, None)
            db.execute("DELETE FROM offsite_copies")
            db.execute("DELETE FROM offsite_runs")
            settings.forget_saved()
            self.entropy, self.words = offsite.new_phrase()
            for k, v in (
                ("kind", "s3"), ("endpoint", self.fake.url), ("region", fakes3.REGION),
                ("bucket", fakes3.BUCKET), ("prefix", "sanguity"), ("addressing", "path"), ("escrow", True),
            ):
                settings.put(db, "offsite." + k, v)
            offsite.set_storage_secret(db, {"access_key_id": fakes3.ACCESS_KEY_ID, "secret": fakes3.SECRET})
            offsite.set_recovery_entropy(db, self.entropy)
        finally:
            db.close()
        for old_b in glob.glob(os.path.join(FOLDER, "*.tar.gz")):
            os.remove(old_b)
        self.bkp_name, _ = make_real_backup(FOLDER)
        offsite_jobs.run_due(int(time.time()))

    def _secrets(self):
        items = [
            fakes3.ACCESS_KEY_ID,
            fakes3.SECRET,
            " ".join(self.words),
            self.entropy.hex(),
            base64.b64encode(self.entropy).decode("ascii"),
            "zq7-provider-text",
        ]
        for k in self.old_keys:
            items.append(k.hex())
            items.append(base64.b64encode(k).decode("ascii"))
        return items

    def _check_clean(self, folder_root, out, err):
        text = out + "\n" + err
        key_file = os.path.realpath(os.path.join(folder_root, "auth", "data_key"))
        for root, dirs, files in os.walk(folder_root):
            for n in dirs + files:
                text += "\n" + n
            for fn in files:
                p = os.path.join(root, fn)
                if os.path.realpath(p) == key_file:
                    continue
                with open(p, "rb") as f:
                    raw = f.read()
                text += "\n" + raw.decode("utf-8", errors="ignore")
        for s in self._secrets():
            self.assertNotIn(s, text)
        for a, b in zip(self.words, self.words[1:]):
            self.assertNotIn(f"{a} {b}", text)

    def test_nothing_secret_anywhere(self):
        # Phrase path
        d1 = fresh_dirs("leak-phrase-")
        r1 = run_setup(d1, [
            "s3",
            self.fake.url, fakes3.REGION, fakes3.BUCKET, "sanguity", "path",
            fakes3.ACCESS_KEY_ID, fakes3.SECRET, " ".join(self.words), "",
        ])
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self._check_clean(d1, r1.stdout, r1.stderr)
        # Key file path
        d2 = fresh_dirs("leak-key-")
        shutil.copyfile(KEY_FILE, os.path.join(d2, "auth", "data_key"))
        r2 = run_setup(d2, [
            "s3",
            self.fake.url, fakes3.REGION, fakes3.BUCKET, "sanguity", "path",
            fakes3.ACCESS_KEY_ID, fakes3.SECRET, "", "",
        ])
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self._check_clean(d2, r2.stdout, r2.stderr)
        # Failing path (403 with provider text)
        self.fake.message = "zq7-provider-text"
        self.fake.fail("GET", "list", 403, "AccessDenied")
        d3 = fresh_dirs("leak-fail-")
        r3 = run_setup(d3, [
            "s3",
            self.fake.url, fakes3.REGION, fakes3.BUCKET, "sanguity", "path",
            fakes3.ACCESS_KEY_ID, fakes3.SECRET,
        ])
        self.assertEqual(r3.returncode, 1)
        self._check_clean(d3, r3.stdout, r3.stderr)


if __name__ == "__main__":
    unittest.main()
