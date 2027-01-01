#!/usr/bin/env python3
"""Backups on the Admin page (#200; server/backup_jobs.py, server/routes_backups.py, server/backup.py): Back up now
in the background, the schedule's backups (daily, weekly, off), pruning only Sanguity's own backup files, the late
warning (and a failed backup), Check a backup on a good backup and on damaged ones, that a check never touches the
live data, permission refusals, the activity log, and what a stop in the middle leaves behind; and the watch receiver's
data in backups (#227): taken as it is, counted by a check, and put back by a restore. Fictional data only.

  python3 tests/test_backups.py
"""
import asyncio, base64, contextlib, errno, hashlib, importlib.util, io, json, os, re, secrets, shutil, sqlite3, stat, subprocess, sys, tarfile, tempfile, threading, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-backups-test-")
DATA, FOLDER = os.path.join(TMP, "data"), os.path.join(TMP, "backups")   # the backups folder apart from the data
STORE = os.path.join(TMP, "watch")   # the watch receiver's folder (#227), as compose's WATCH_DIR: empty until test_9
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(DATA, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(STORE, "public", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_WATCH_STORE=STORE, SANGUITY_WATCH_KEYS=os.path.join(STORE, "keys", "receiver-secrets.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), SANGUITY_BACKUPS=FOLDER)
for d in ("records", "keys", "watch/public", "watch/keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, atrest, backup, backup_jobs, crypto, db as dbm, main, manage, notify, ocr, offsite_jobs, \
    profiles as prof, sync, twofactor, updater, uploads   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
logging.getLogger("sanguity.backups").setLevel(logging.CRITICAL)   # failures are expected here
H = {"X-Sanguity": "1"}
PW = {"ada": "granite willow ember compass", "robin": "harbour lantern pebble crow"}
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "importers", "sanguity", "export")


def client():
    return TestClient(main.app, base_url="http://testserver")


def live_state():
    """Everything a restore would replace, as it is now: each file under DATA_DIR but the database (its bytes and
    its time), and every row of the database except the logs a backup or a check writes to by design."""
    from server import config
    files, data = {}, config.DATA_DIR   # (the data folder as the app has it: a test may point it elsewhere, #1055)
    for root, dirs, names in os.walk(data):
        for n in names:
            p = os.path.join(root, n)
            if n.startswith("sanguity.db") or n == "app.lock":
                continue
            with open(p, "rb") as f:
                files[os.path.relpath(p, data)] = (hashlib.sha256(f.read()).hexdigest(), os.stat(p).st_mtime_ns)
    con = sqlite3.connect(f"file:{os.path.join(data, 'sanguity.db')}?mode=ro", uri=True)
    try:
        rows = {}
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            if t in ("activity", "backup_runs", "sessions", "meta"):
                continue
            rows[t] = hashlib.sha256(repr(con.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall()).encode()).hexdigest()
    finally:
        con.close()
    return files, rows


def resealed(manifest):
    """The manifest with its seal made again over what it says now: a backup made by the app with these contents (the
    tests below that build a backup by hand for something else than the seal)."""
    manifest["seal"] = backup._seal_manifest(json.loads(json.dumps(manifest)))
    return manifest


def rewrite(src, dest, change):
    """A copy of a backup with change(name, data) -> data applied to each file, and the manifest's checksums made to
    match (its counts left as they were): damage a checksum can't see."""
    with tarfile.open(src, "r:gz") as tar:
        items = [(m.name, tar.extractfile(m).read()) for m in tar.getmembers()]
    manifest = json.loads(dict(items)["manifest.json"])
    out = []
    for name, data in items:
        if name != "manifest.json":
            data = change(name, data)
            manifest["files"][name] = hashlib.sha256(data).hexdigest()
            out.append((name, data))
    out.append(("manifest.json", json.dumps(resealed(manifest)).encode()))
    with tarfile.open(dest, "w:gz") as tar:
        for name, data in out:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return dest


@contextlib.contextmanager
def other_key():
    """The app pointed at a key file holding a different key for a while (as tests/test_api.py does)."""
    from server import config
    path, saved = os.path.join(TMP, "keys", "other_key"), (config.KEY_FILE, crypto.keyring.path)
    crypto.make_key_file(path)
    config.KEY_FILE = crypto.keyring.path = path
    crypto.keyring.reset()
    try:
        yield
    finally:
        config.KEY_FILE, crypto.keyring.path = saved
        crypto.keyring.reset()
        os.remove(path)


# A restore killed at each of its steps (test_21e), in a process of its own: a child is forked for each and killed (-9) just
# before the nth change it makes to the folder's files (sys.addaudithook sees every rename, removal, new folder and file
# opened for writing). argv: the backup, and a folder to work in. Prints how many steps there were.
STOPPED = '''
import contextlib, hashlib, io, os, shutil, signal, sqlite3, sys, time
from server import backup, config, crypto, db as dbm, manage
archive, top = sys.argv[1:]
os.sync = lambda: None   # weakened: a kill loses nothing written, so there's nothing to wait for the disk for
ROOT, count = [None], [None, 0]

def step(event, args):
    if count[0] is None or event not in ("os.rename", "os.remove", "os.rmdir", "os.mkdir", "open"):
        return
    if event == "open" and not (isinstance(args[2], int) and args[2] & (os.O_WRONLY | os.O_RDWR)):
        return
    if not any(isinstance(a, str) and a.startswith(ROOT[0]) for a in args[:2]):
        return
    count[1] += 1
    if count[1] == count[0]:
        os.kill(os.getpid(), signal.SIGKILL)
sys.addaudithook(step)

def folder(name):
    ROOT[0] = os.path.join(top, name)
    config.DATA_DIR = os.path.join(ROOT[0], "data")
    config.DB_PATH = os.path.join(config.DATA_DIR, "sanguity.db")
    config.WATCH_KEYS = os.path.join(ROOT[0], "keys", "receiver-secrets.json")
    backup.LOCK_FILE = os.path.join(config.DATA_DIR, "app.lock")

def killed(n, what):   # what run in a child killed before its nth step; whether it was
    sys.stdout.flush()
    pid = os.fork()
    if pid == 0:
        count[:] = [n, 0]
        try:
            with open(os.devnull, "w") as null, contextlib.redirect_stdout(null):
                what()
        except BaseException as e:
            print("the child failed:", type(e).__name__, e, file=sys.stderr, flush=True)
            os._exit(3)
        os._exit(0)
    status = os.waitpid(pid, 0)[1]
    assert os.WIFSIGNALED(status) or os.WEXITSTATUS(status) == 0, (n, status)
    return os.WIFSIGNALED(status)

def holds(d):   # a data folder's profiles by name, and its files with their contents
    db = os.path.join(d, "sanguity.db")
    names = None
    if os.path.exists(db):
        con = sqlite3.connect(db)
        names = sorted(r[0] for r in con.execute("SELECT name FROM profiles"))
        con.close()
    files = {}
    for t in backup.CONTENTS:
        for r, _, ns in os.walk(os.path.join(d, t)):
            for f in ns:
                with open(os.path.join(r, f), "rb") as fh:
                    files[os.path.relpath(os.path.join(r, f), d)] = hashlib.sha256(fh.read()).hexdigest()
    return names, files

def staged():   # what waits for the receiver: the earlier restore's, or this one's
    p = os.path.join(ROOT[0], "keys", "restore", "restore.json")
    return open(p).read() if os.path.exists(p) else None

def refused():
    try:
        backup.refuse_unfinished()
    except SystemExit as e:
        return str(e.code)

def restore():
    manage.run(["restore", archive, "--yes"])

def put_back():
    manage.run(["restore", "--put-back", "--yes"])

os.makedirs(os.path.join(top, "start", "keys", "restore"))
shutil.copytree(sys.argv[2] + "-data", os.path.join(top, "start", "data"))
open(os.path.join(top, "start", "keys", "restore", "restore.json"), "w").write("{}")   # an earlier restore's, not taken yet
folder("start")
con = sqlite3.connect(config.DB_PATH)
con.execute("UPDATE profiles SET name='Entered today'")
con.commit()
con.close()
os.makedirs(os.path.join(config.DATA_DIR, "profiles", "1", "today"))
open(os.path.join(config.DATA_DIR, "profiles", "1", "today", "scan"), "w").write("a file added since the backup")
today = holds(config.DATA_DIR)

def fresh(name):
    shutil.copytree(os.path.join(top, "start"), os.path.join(top, name))
    folder(name)

def is_today(n):
    assert holds(config.DATA_DIR) == today, (n, "today's data as it was", holds(config.DATA_DIR)[0])
    assert staged() == "{}", (n, "an earlier restore's data for the receiver")
    assert not os.path.exists(os.path.join(config.DATA_DIR, backup.UNDER_WAY)) and refused() is None, n

def is_restored(n):
    assert holds(config.DATA_DIR) == after, (n, "the backup's data", holds(config.DATA_DIR)[0])
    kept = [r["name"] for r in backup.replaced()]
    assert len([k for k in kept if holds(os.path.join(config.DATA_DIR, k)) == today]) == 1, (n, kept, "today's, kept once")
    assert staged() == left, (n, "the data for the receiver", staged())
    assert not os.path.exists(os.path.join(config.DATA_DIR, backup.UNDER_WAY)) and refused() is None, n

fresh("whole")
assert not killed(10**9, restore)
after, left = holds(config.DATA_DIR), staged()
assert after != today and after[0], after
n = under_way = 0
while True:
    n += 1
    fresh(f"at-{n}")
    if not killed(n, restore):
        break
    said = refused()
    if said is None:   # not begun, or all done: today's or the backup's, whole
        if under_way:
            is_restored(n)
        else:
            assert holds(config.DATA_DIR) == today, n
    else:
        under_way += 1
        [aside] = [d for d in os.listdir(config.DATA_DIR) if d.startswith("before-restore-")]
        assert aside in said and "restore --put-back" in said, said
        assert backup.sweep_replaced(time.time() + 400 * 86400) == [] and not backup.delete_replaced(aside), n
        assert os.path.isdir(os.path.join(config.DATA_DIR, aside)), n
        for cmd in (["list"], ["backup", top]):   # no command begins on it either
            try:
                manage.run(cmd)
                raise AssertionError((n, cmd))
            except SystemExit as e:
                assert "restore --put-back" in str(e.code), e.code
        if n % 2:
            assert not killed(10**9, put_back), n
            is_today(n)
        else:
            assert not killed(10**9, restore), n
            is_restored(n)
    shutil.rmtree(ROOT[0])
total = n - 1
middle = total - 12   # and going back, itself stopped at each of its steps, then run again
m = 0
while True:
    m += 1
    fresh(f"back-{m}")
    assert killed(middle, restore)
    assert refused(), "a restore stopped with its last files being written"
    stopped = killed(m, put_back)
    if refused():
        assert not killed(10**9, put_back), m
    is_today(m)
    shutil.rmtree(ROOT[0])
    if not stopped:
        break
print(total, under_way, m - 1)
'''


class Backups(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # weakened: the app's threads these tests don't use aren't started. A restore here points the running app at a
        # folder of its own, where a turn of theirs made an empty database, taken for today's (a real restore refuses
        # while the app runs). The backups thread, which they do use, looks when it's woken, not each minute as well
        with mock.patch.object(ocr, "start"), mock.patch.object(notify, "start"), mock.patch.object(offsite_jobs, "start"), \
                mock.patch.object(sync, "start"), mock.patch.object(updater, "start"):
            backup_jobs.TICK = 86400
            cls.ctx = client().__enter__()   # lifespan: database, key, and the backups thread
        db = dbm.connect()
        cls.uids = {n: accounts.create(db, n, password=pw, is_admin=n == "ada")[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=cls.uids["robin"])
        prof.import_dataset(db, cls.pid, FIXTURE)   # records in the database...
        up = uploads.create(db, cls.pid, cls.uids["robin"])   # ...and an upload's sealed file in the profile's folder
        uploads.add_file(db, cls.pid, up, "notes/visit.txt", io.BytesIO(b"A fictional visit note. " * 4000))
        uploads.finish(db, cls.pid, up)
        db.close()
        cls.ada, cls.robin = cls.login("ada"), cls.login("robin")
        db = dbm.connect()   # the admin's own second factor (admin actions need one once there are other accounts)
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), cls.uids["ada"]))
        db.close()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, ignore_errors=True)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def status(self):
        r = self.ada.get("/api/backups")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def finish(self, rid, timeout=30):
        """Wait until run rid is done or failed (the backups thread runs it), and return it."""
        end = time.time() + timeout
        while time.time() < end:
            st = self.status()
            run = next((r for r in st["runs"] if r["id"] == rid), None)
            if run and run["state"] in ("done", "failed"):
                return run
            time.sleep(0.05)
        self.fail(f"run {rid} didn't finish: {run}")

    def backup_now(self):
        r = self.ada.post("/api/backups", headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        run = self.finish(r.json()["id"])
        self.assertEqual(run["state"], "done", run)
        return run

    def check(self, name):
        r = self.ada.post("/api/backups/check", json={"name": name}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        run = self.finish(r.json()["id"])
        self.assertEqual(run["state"], "done", run)
        return run

    def actions(self, action):
        return [e for e in self.ada.get("/api/activity?limit=500").json() if e["action"] == action]

    def stale(self, name, days):
        """Rename backup name as if it was made days ago; returns the new name."""
        made = backup.made_at(name) - int(days * 86400)
        new = time.strftime("sanguity-backup-%Y%m%d-%H%M%S.tar.gz", time.localtime(made))
        os.replace(os.path.join(FOLDER, name), os.path.join(FOLDER, new))
        return new

    def set_schedule(self, sched, keep=14, c=None):
        return (c or self.ada).put("/api/backups/schedule", json={"schedule": sched, "keep": keep}, headers=H)

    def clear_folder(self):
        for n in os.listdir(FOLDER):
            p = os.path.join(FOLDER, n)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)

    # ---------------------------------------------------------------- Back up now

    def test_1_back_up_now_runs_in_the_background(self):
        """The request returns at once; the backup runs in the thread, one at a time, and is logged."""
        self.assertEqual(self.status()["state"], "none")
        gate, real = threading.Event(), backup.create
        with mock.patch.object(backup, "create", lambda **kw: (gate.wait(20), real(**kw))[1]):
            t = time.time()
            r = self.ada.post("/api/backups", headers=H)
            self.assertEqual(r.status_code, 202, r.text)
            self.assertLess(time.time() - t, 2, "Back up now waited for the backup")
            rid = r.json()["id"]
            st = self.status()
            self.assertEqual(st["running"]["id"], rid)
            # one at a time: another backup, or a check, waits until this one is done
            self.assertEqual(self.ada.post("/api/backups", headers=H).status_code, 409)
            gate.set()
            run = self.finish(rid)
        self.assertEqual((run["state"], run["origin"], run["created_name"]), ("done", "manual", "ada"), run)
        st = self.status()
        self.assertIsNone(st["running"])
        self.assertEqual(st["state"], "ok")
        self.assertEqual(st["newest"]["name"], run["file"])
        self.assertEqual(st["newest"]["size"], os.path.getsize(os.path.join(FOLDER, run["file"])))
        self.assertEqual(st["folder"], FOLDER)
        self.assertFalse(st["inside_data"])
        self.assertTrue(backup.NAME.match(run["file"]))
        manifest = backup.verify(os.path.join(FOLDER, run["file"]))
        self.assertTrue(any(n.startswith("profiles/") for n in manifest["files"]), "the profile's files are in it")
        self.assertGreater(backup.counts_of(manifest["counts"])["events"], 0)   # what a check expects, recorded at backup time
        self.assertTrue(manifest["counts"].startswith(crypto.FIELD), "sealed (#935): the plain manifest names no table")
        logged = self.actions("backup.create")
        self.assertEqual((logged[0]["actor"], logged[0]["detail"]["name"]), ("ada", run["file"]), logged)
        self.assertEqual(os.listdir(FOLDER), [run["file"]], "nothing but the backup is left in the folder")

    def test_2_a_run_is_done_only_with_its_line_in_the_log(self):
        """Someone who sees a backup or a check is done finds it in the activity log: both are written at once."""
        seen, real = [], backup_jobs.activity.log

        def watching(db, action, *a, **k):   # what another connection sees of the run as its line is written
            other = dbm.connect()
            try:
                seen.append((action, other.execute("SELECT state FROM backup_runs ORDER BY id DESC LIMIT 1").fetchone()[0]))
            finally:
                other.close()
            return real(db, action, *a, **k)
        with mock.patch.object(backup_jobs.activity, "log", watching):
            self.assertTrue(self.check(self.backup_now()["file"])["ok"])
        self.assertEqual([x for x in seen if x[0] in ("backup.create", "backup.check")], [("backup.create", "running"), ("backup.check", "running")])

    # ---------------------------------------------------------------- Check a backup

    def test_2_check_a_good_backup_without_touching_live_data(self):
        name = self.backup_now()["file"]
        before = live_state()
        seen, real = [], backup_jobs._progress

        def watching(db, rid):   # where the restored copy is while the check runs
            say = real(db, rid)
            return lambda stage, d, t: (seen.append((stage, sorted(os.listdir(FOLDER)))), say(stage, d, t))
        with mock.patch.object(backup_jobs, "_progress", watching), \
                mock.patch.object(backup, "restore", side_effect=AssertionError("a check must never restore")):
            run = self.check(name)
        self.assertTrue(run["ok"], run)
        res = run["result"]
        self.assertEqual(res["problems"], [])
        self.assertTrue(all(c["backup"] == c["expected"] for c in res["counts"].values()), res["counts"])
        self.assertGreater(res["counts"]["events"]["backup"], 0)
        self.assertEqual(res["now"]["events"], res["counts"]["events"]["backup"])
        restoring = [names for stage, names in seen if stage == "restoring"]
        self.assertTrue(restoring and any(n.startswith(backup.CHECKING) for n in restoring[-1]),
                        "restored into a temporary folder beside the backup")
        self.assertEqual([n for n in os.listdir(FOLDER) if n.startswith(".")], [], "the temporary copy is deleted")
        self.assertFalse(any(n.startswith(backup.CHECKING) for n in os.listdir(DATA)))
        self.assertEqual(live_state(), before, "a check changed the live data")
        self.assertEqual(self.status()["backups"][0]["checked"]["ok"], True)
        self.assertEqual(self.actions("backup.check")[0]["detail"], {"name": name, "ok": True})
        # the same check from the command line (server.manage check), also leaving the live data as it was
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            manage.run(["check", os.path.join(FOLDER, name)])
        self.assertTrue(out.getvalue().startswith("Good: "), out.getvalue())
        self.assertEqual(live_state(), before)
        # (#1104) the rows table says the live data has changed since only when a count differs
        self.assertIs(res["changed"], False, (res["counts"], res["now"]))
        db = dbm.connect()
        try:
            uid = accounts.create(db, "temp-1104", password="a fictional passphrase, long enough")[0]
            got = backup.check(os.path.join(FOLDER, name))
            db.execute("DELETE FROM users WHERE id=?", (uid,))
        finally:
            db.close()
        self.assertTrue(got["ok"], got)
        self.assertIs(got["changed"], True)
        self.assertEqual(got["now"]["users"], got["counts"]["users"]["backup"] + 1)

    def test_2b_a_checks_time_and_why_theres_no_watch_data(self):
        """A check's run says the real moment its backup was made (the list's), whatever the reader's time zone; and a backup
        without phone and watch data says why: the app couldn't see the receiver's folder, or there was nothing in it."""
        from server import config
        name = self.backup_now()["file"]
        run = self.check(name)
        self.assertEqual(run["made"], next(b["at"] for b in self.status()["backups"] if b["name"] == name))
        for why, store in (("none", STORE), ("unseen", os.path.join(TMP, "no-such-store")), ("unseen", "")):
            nothing = mock.patch.object(backup, "_watch_slots", return_value={})   # weakened: a folder with nothing kept in it
            with mock.patch.object(config, "WATCH_STORE", store), nothing, \
                    mock.patch.object(backup, "_store_visible", side_effect=lambda s: s == STORE):   # weakened: a mount can't be made here
                path = backup.create(os.path.join(TMP, "backups-2b"))
                self.assertEqual((backup.check(path)["watch"], backup.check(path)["no_watch"]), (None, why))
        said = {None: "made by an older version, or there was none", "none": "there was none when it was made",
                "unseen": "the app couldn't see the watch receiver's folder when it was made"}
        self.assertEqual({k: backup.no_watch_words(k) for k in said}, said)

    def test_3_check_damaged_backups(self):
        name = self.backup_now()["file"]
        src = os.path.join(FOLDER, name)
        later = lambda n: time.strftime("sanguity-backup-%Y%m%d-%H%M%S.tar.gz",
                                        time.localtime(backup.made_at(name) - n * 60))
        # a byte changed in the middle of the archive: the checksums (or gzip's own) catch it
        flipped = os.path.join(FOLDER, later(1))
        data = bytearray(open(src, "rb").read())
        data[len(data) // 2] ^= 0xFF
        open(flipped, "wb").write(data)
        # cut short
        short = os.path.join(FOLDER, later(2))
        open(short, "wb").write(bytes(data[: len(data) // 3]))
        # rows missing from the database, with checksums that match: only the counts can tell
        def drop_rows(n, d):
            if n != "sanguity.db":
                return d
            with tempfile.TemporaryDirectory() as t:
                p = os.path.join(t, "db")
                open(p, "wb").write(d)
                con = sqlite3.connect(p)
                con.execute("DELETE FROM events WHERE rowid IN (SELECT rowid FROM events LIMIT 3)")
                con.commit()
                con.execute("VACUUM")
                con.close()
                return open(p, "rb").read()
        thinner = rewrite(src, os.path.join(FOLDER, later(3)), drop_rows)
        # a database that isn't one any more, with checksums that match
        garbled = rewrite(src, os.path.join(FOLDER, later(4)), lambda n, d: d[:100] + b"\0" * 4096 + d[4196:] if n == "sanguity.db" else d)
        before = live_state()
        with mock.patch.object(backup, "restore", side_effect=AssertionError("a check must never restore")):
            for path, says in ((flipped, ("checksum", "damaged", "Can't read")), (short, ("Can't read", "missing", "no manifest")),
                               (thinner, ("rows in records",)), (garbled, ("damaged", "can't be read", "isn't the version"))):
                run = self.check(os.path.basename(path))
                self.assertFalse(run["ok"], (path, run))
                self.assertTrue(any(s in run["message"] for s in says), (os.path.basename(path), run["message"]))
                self.assertEqual([n for n in os.listdir(FOLDER) if n.startswith(".")], [])
            # a backup this install's key can't open (its key file was replaced, without the old key's line)
            with other_key():
                got = backup.check(src)
            self.assertFalse(got["ok"], got)
            self.assertIn("key", " ".join(got["problems"]))
        self.assertEqual(live_state(), before, "checking a damaged backup changed the live data")
        self.assertIn({"name": os.path.basename(thinner), "ok": False}, [e["detail"] for e in self.actions("backup.check")])
        checked = {b["name"]: b["checked"] for b in self.status()["backups"]}
        self.assertEqual(checked[os.path.basename(thinner)]["ok"], False)
        self.assertEqual(checked[name], None)
        for p in (flipped, short, thinner, garbled):
            os.remove(p)

    # ---------------------------------------------------------------- the schedule, pruning, late

    def test_4_scheduled_backups(self):
        backup_jobs.stop()   # the schedule is driven by hand here, at made-up times
        try:
            self.clear_folder()
            self.assertFalse(backup_jobs.run_due(), "nothing is due while the schedule is off")
            r = self.set_schedule("daily")
            self.assertEqual((r.status_code, r.json()["schedule"]), (200, "daily"), r.text)
            self.assertTrue(backup_jobs.run_due(), "no backup yet: one is due at once")
            st = self.status()
            run = st["runs"][0]
            self.assertEqual((run["origin"], run["state"], run["created_name"]), ("schedule", "done", "scheduled backup"), run)
            self.assertEqual(st["newest"]["name"], run["file"])
            made = st["newest"]["at"]
            self.assertEqual(st["next"], made + 86400)
            self.assertFalse(backup_jobs.run_due(made + 3600))
            self.assertFalse(backup_jobs.run_due(made + 86400 - 1))
            self.assertTrue(backup_jobs.run_due(made + 86400 + 1))
            self.assertEqual(len(backup.list_backups()), 2)
            e = self.actions("backup.create")[0]
            self.assertEqual((e["actor"], e["actor_id"], e["actor_removed"]), ("scheduled backup", None, False), e)
            # weekly
            self.assertEqual(self.set_schedule("weekly").status_code, 200)
            newest = self.status()["newest"]["at"]
            self.assertFalse(backup_jobs.run_due(newest + 6 * 86400))
            self.assertTrue(backup_jobs.run_due(newest + 7 * 86400 + 1))
            # a backup made another way (Back up now, or server.manage backup) counts: the next one is a day after it
            self.assertEqual(self.set_schedule("daily").status_code, 200)
            backup.create()
            newest = self.status()["newest"]["at"]
            self.assertFalse(backup_jobs.run_due(newest + 3600))
            self.assertEqual(self.actions("backup.schedule")[0]["detail"], {"schedule": "daily", "keep": 14, "from": "weekly"})
            # off: nothing more, though the last is old
            self.assertEqual(self.set_schedule("off").status_code, 200)
            self.assertFalse(backup_jobs.run_due(newest + 30 * 86400))
        finally:
            backup_jobs.start()

    def test_5_pruning_keeps_the_newest_and_only_touches_backups(self):
        backup_jobs.stop()
        try:
            self.clear_folder()
            olds = [self.stale(self.backup_now_by_hand(), d) for d in (3, 2)]
            others = ["notes.txt", "sanguity-backup-before-upgrade.tar.gz", "sanguity-backup-20200101-000000.tar.gz.bak"]
            for n in others:
                open(os.path.join(FOLDER, n), "w").write("someone else's file")
            os.mkdir(os.path.join(FOLDER, "offsite"))
            self.backup_now_by_hand()
            self.assertEqual(len(backup.list_backups()), 3, "with the schedule off, Back up now deletes nothing")
            # keeping fewer than there are: asked again who it is (the fresh check), then allowed
            db = dbm.connect()
            db.execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (self.uids["ada"],))
            db.close()
            r = self.set_schedule("daily", 2)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
            self.assertEqual(self.status()["schedule"], "off", "nothing changed")
            self.assertEqual(self.ada.post("/api/me/reauth", json={"secret": PW["ada"]}, headers=H).status_code, 200)
            self.assertEqual(self.set_schedule("daily", 2).status_code, 200)
            run = self.backup_now_by_hand()
            names = sorted(os.path.basename(p) for p in backup.list_backups())
            self.assertEqual(len(names), 2)
            self.assertIn(run, names)
            self.assertFalse(set(olds) & set(names), "the oldest went")
            got = self.status()["runs"][0]
            self.assertEqual(sorted(got["result"]["removed"]), sorted(olds))
            self.assertEqual(self.actions("backup.create")[0]["detail"]["removed"], 2)
            for n in others + ["offsite"]:
                self.assertTrue(os.path.exists(os.path.join(FOLDER, n)), f"{n} was touched")
            # the same keep again, or more: no fresh check needed
            db = dbm.connect()
            db.execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (self.uids["ada"],))
            db.close()
            self.assertEqual(self.set_schedule("daily", 5).status_code, 200)
            self.assertEqual(self.set_schedule("weekly", 5).status_code, 200)
            r = self.set_schedule("off", 5)   # turning backups off: the fresh check
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
            self.assertEqual(self.ada.post("/api/me/reauth", json={"secret": PW["ada"]}, headers=H).status_code, 200)
            self.assertEqual(self.set_schedule("off", 5).status_code, 200)
            for n in others:
                os.remove(os.path.join(FOLDER, n))
            os.rmdir(os.path.join(FOLDER, "offsite"))
        finally:
            backup_jobs.start()

    def backup_now_by_hand(self):
        """Back up now, run here rather than by the thread (stopped in these tests); returns the file's name."""
        db = dbm.connect()
        try:
            s = db.execute("SELECT * FROM users WHERE id=?", (self.uids["ada"],)).fetchone()
            rid = backup_jobs.submit(db, "backup", s)
        finally:
            db.close()
        backup_jobs.run(rid)
        run = next(r for r in self.status()["runs"] if r["id"] == rid)
        self.assertEqual(run["state"], "done", run)
        return run["file"]

    def test_5b_backups_dated_ahead(self):
        """The server's clock was in 2099 for a while: backups named so don't stand for the newest, nor count among those
        kept. The schedule goes on, a new backup isn't deleted by its own run, and Backups says which don't count. A
        failure noted in 2099 doesn't hold the schedule either."""
        backup_jobs.stop()
        try:
            os.makedirs(FOLDER, exist_ok=True)
            self.clear_folder()
            now = self.backup_now_by_hand()
            ahead = [f"sanguity-backup-2099010{i}-030000.tar.gz" for i in range(1, 4)]
            for n in ahead:
                shutil.copy(os.path.join(FOLDER, now), os.path.join(FOLDER, n))
            old = self.stale(now, 2)
            db = dbm.connect()
            try:
                backup_jobs.set_schedule(db, "daily", 2)
                self.assertEqual(backup_jobs.status(db)["state"], "late")
                db.execute("INSERT INTO backup_runs(kind, origin, state, created_name, created, finished) VALUES('backup', 'schedule', 'failed', 'x', ?, ?)",
                           (4070900000, 4070900000))
                self.assertTrue(backup_jobs.run_due(), "one is due")
                st = backup_jobs.status(db)
                made = st["runs"][0]
                self.assertEqual((made["state"], made["result"]["removed"], st["newest"]["name"], st["state"]),
                                 ("done", [], made["file"], "ok"), st)
                self.assertEqual({b["name"] for b in st["backups"] if b.get("ahead")}, set(ahead))
                self.assertEqual(sorted(os.listdir(FOLDER)), sorted([old, made["file"], *ahead]))
                backup_jobs.set_schedule(db, "daily", 1)
                self.assertEqual(backup.prune(1), [old], "those dated ahead aren't counted, nor removed")
                self.assertFalse(backup_jobs.run_due(), "none due again")
                # and with the clock behind: a new one, older by name than all there, stays all the same
                path = backup.create(keep=1, name="sanguity-backup-20200101-000000.tar.gz")
                self.assertTrue(os.path.exists(path))
                backup_jobs.set_schedule(db, "off", 14)
                db.execute("DELETE FROM backup_runs WHERE created=4070900000")
            finally:
                db.close()
        finally:
            self.clear_folder()
            backup_jobs.start()

    def test_6_late_warning_and_failures(self):
        backup_jobs.stop()
        try:
            self.clear_folder()
            name = self.backup_now_by_hand()
            made = backup.made_at(name)
            db = dbm.connect()
            try:
                for sched, ok_at, late_at in (("daily", 29 * 3600, 31 * 3600), ("weekly", 7 * 86400 + 3600, 8 * 86400 + 3600),
                                              ("off", 7 * 86400, 9 * 86400)):
                    backup_jobs.set_schedule(db, sched, 14)
                    self.assertEqual(backup_jobs.status(db, made + ok_at)["state"], "ok", sched)
                    st = backup_jobs.status(db, made + late_at)
                    self.assertEqual((st["state"], st["late"]), ("late", True), sched)
                    self.assertIn("old", st["warning"])
                    self.assertIn("isn't scheduled" if sched == "off" else f"scheduled {sched}", st["warning"])
                backup_jobs.set_schedule(db, "daily", 14)
            finally:
                db.close()
            # the folder as the API and the menu see it: a backup two days old
            self.stale(name, 2)
            st = self.status()
            self.assertEqual(st["state"], "late")
            self.assertTrue(self.ada.get("/api/me").json()["backups_late"], "the Admin menu item says so")
            self.assertFalse(self.robin.get("/api/me").json()["backups_late"], "only to admins")
            # a backup that fails (the disk is full): said, logged once however often it's tried, retried an hour on
            full = OSError(28, "No space left on device")
            with mock.patch.object(backup, "create", side_effect=full):
                self.assertTrue(backup_jobs.run_due())
                st = self.status()
                self.assertEqual(st["state"], "failed")
                self.assertIn("No space left on device", st["warning"])
                fail = st["runs"][0]
                self.assertEqual(st["next"], fail["finished"] + backup_jobs.RETRY)
                self.assertFalse(backup_jobs.run_due(), "not tried again at once")
                self.assertTrue(backup_jobs.run_due(fail["finished"] + backup_jobs.RETRY + 1))
            self.assertEqual(len(self.actions("backup.fail")), 1, "a spell of failures is logged once")
            self.assertIn("No space", self.actions("backup.fail")[0]["detail"]["error"])
            self.assertTrue(self.ada.get("/api/me").json()["backups_late"])
            self.assertEqual([n for n in os.listdir(FOLDER) if not backup.NAME.match(n)], [], "a failure leaves nothing behind")
            # the next backup that works ends it
            self.backup_now_by_hand()
            self.assertEqual(self.status()["state"], "ok")
            self.assertFalse(self.ada.get("/api/me").json()["backups_late"])
            self.assertEqual(self.set_schedule("off").status_code, 200)
        finally:
            backup_jobs.start()

    def test_6c_a_file_that_cant_be_read(self):
        """A backup that failed as a file of the records couldn't be read says so, with the folder it's in (its own name may
        be a document's), not the backups folder."""
        if os.geteuid() == 0:
            self.skipTest("root reads any file")   # weakened: only as root, which no mode keeps out; CI does not run as root
        path = os.path.join(DATA, "profiles", str(self.pid), "unreadable-6c")
        with open(path, "w") as f:
            f.write("fictional")
        os.chmod(path, 0)
        backup_jobs.stop()
        db = dbm.connect()
        try:
            backup_jobs.run(backup_jobs.submit(db, "backup"))
            said = backup_jobs.status(db)["runs"][0]
            self.assertEqual((said["state"], said["message"]), ("failed", f"Couldn't read a file in {os.path.dirname(path)} "
                                                                         "(Permission denied), so no backup was made."))
        finally:
            os.remove(path)
            db.execute("DELETE FROM backup_runs WHERE message LIKE '%read a file in%'")
            db.close()
            backup_jobs.start()

    def test_6d_a_backup_of_records_whose_files_are_gone(self):
        """A backup whose records name files that are no longer in the data folder is made, and says how many: Back up now's
        answer, and Backups while it's the newest."""
        entry, file = self.photo_entry("Zq7 fictional photo gone")
        os.rename(os.path.join(DATA, file), os.path.join(TMP, "gone-6d"))
        backup_jobs.stop()
        db = dbm.connect()
        try:
            backup_jobs.run(backup_jobs.submit(db, "backup"))
            st = backup_jobs.status(db)
            self.assertEqual(st["runs"][0]["state"], "done")
            self.assertEqual(st["runs"][0]["message"], "Files that records name are no longer in the data folder, so they aren't in it: "
                                                       "1 journal photo.")
            self.assertEqual((st["lacks"], st["state"]), (st["runs"][0]["message"], "ok"))
            os.rename(os.path.join(TMP, "gone-6d"), os.path.join(DATA, file))
            backup_jobs.run(backup_jobs.submit(db, "backup"))
            st = backup_jobs.status(db)
            self.assertEqual((st["runs"][0]["message"], st["lacks"]), (None, None))
        finally:
            db.close()
            backup_jobs.start()

    def test_6b_a_full_disk_and_a_busy_database_are_said(self):
        """A save, or opening the records (which is logged), while the disk is full or another save takes long: words and
        a fitting status, and the log names SQLite's reason, not what was being saved (it was a bare 500)."""
        real = dbm.connect

        def full():   # SQLite's own error, with no room for another page
            db = real()
            db.execute("PRAGMA max_page_count=1")
            return db

        def quick():
            db = real()
            db.execute("PRAGMA busy_timeout=20")
            return db
        journal = f"/api/profiles/{self.pid}/journal"
        entry = {"kind": "note", "note": "Zq7 fictional " * 350, "t": "2026-01-02"}
        with mock.patch.object(dbm, "connect", side_effect=full), self.assertLogs("sanguity", "ERROR") as logged:   # weakened: the real connection, with room for few pages: a full disk
            for _ in range(100):   # (until the database's own free pages are used up)
                r = self.robin.post(journal, json=entry, headers=H)
                if r.status_code != 201:
                    break
        self.assertEqual((r.status_code, r.json()["detail"]), (507, "The server's disk is full, so nothing can be saved. Free "
                                                               "some space on it, then try again."), r.text)
        self.assertIn("SQLITE_FULL", "".join(logged.output))
        self.assertNotIn("Zq7", "".join(logged.output))
        holder = real()
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")
        try:
            with mock.patch.object(dbm, "connect", side_effect=quick):   # weakened: the real connection, with a short wait
                r = self.robin.post(journal, json=entry, headers=H)
        finally:
            holder.execute("ROLLBACK")
        self.assertEqual((r.status_code, r.json()["detail"], r.headers["Retry-After"]),
                         (503, "Something else is being saved. Try again in a moment.", "5"), r.text)
        for code, name, status in ((sqlite3.SQLITE_IOERR_WRITE, "SQLITE_IOERR_WRITE", 507), (sqlite3.SQLITE_LOCKED, "SQLITE_LOCKED", 503)):
            e = sqlite3.OperationalError("near Zq7")
            e.sqlite_errorcode, e.sqlite_errorname = code, name
            self.assertEqual(asyncio.run(main.read_only_database(mock.Mock(), e)).status_code, status)
        with self.assertRaises(sqlite3.OperationalError):   # anything else is a bug still
            asyncio.run(main.read_only_database(mock.Mock(), sqlite3.OperationalError("no such table: x")))

    # ---------------------------------------------------------------- who may

    def test_7_permissions(self):
        name = os.path.basename(backup.list_backups()[-1])
        anon = client()
        for c, code in ((anon, 401), (self.robin, 403)):   # signed out; not an admin
            self.assertEqual(c.get("/api/backups").status_code, code)
            self.assertEqual(c.post("/api/backups", headers=H).status_code, code)
            self.assertEqual(c.post("/api/backups/check", json={"name": name}, headers=H).status_code, code)
            self.assertEqual(c.put("/api/backups/schedule", json={"schedule": "daily", "keep": 3}, headers=H).status_code, code)
        # the CSRF check: no X-Sanguity header, nothing done
        n = len(self.status()["runs"])
        self.assertEqual(self.ada.post("/api/backups").status_code, 403)
        self.assertEqual(self.ada.put("/api/backups/schedule", json={"schedule": "daily", "keep": 3}).status_code, 403)
        self.assertEqual(len(self.status()["runs"]), n)
        # only one of Sanguity's backups in the folder, by name: never a path or another file
        open(os.path.join(TMP, "outside.tar.gz"), "wb").write(open(backup.list_backups()[-1], "rb").read())
        for bad in ("../outside.tar.gz", "/etc/passwd", "notes.txt", "sanguity-backup-20990101-000000.tar.gz",
                    "sanguity-backup-20260101-000000.tar.gz/../x", os.path.join(FOLDER, name)):
            self.assertEqual(self.ada.post("/api/backups/check", json={"name": bad}, headers=H).status_code, 404, bad)
        self.assertEqual(self.set_schedule("hourly").status_code, 422)
        for keep in (0, 366):
            self.assertEqual(self.set_schedule("daily", keep).status_code, 400)
        self.assertEqual(self.status()["schedule"], "off")
        # an admin without a second factor of their own, once there are other accounts: refused like other admin pages
        db = dbm.connect()
        accounts.create(db, "ben", password="lantern harbour copper drift", is_admin=True)
        db.close()
        ben = client()
        self.assertEqual(ben.post("/api/login", json={"username": "ben", "password": "lantern harbour copper drift"}, headers=H).status_code, 200)
        for r in (ben.get("/api/backups"), ben.post("/api/backups", headers=H),
                  ben.post("/api/backups/check", json={"name": name}, headers=H)):
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "admin_two_factor_required"))
        self.assertFalse(ben.get("/api/me").json()["backups_late"])
        # nothing in the API hands a backup out or restores one
        from server import routes_backups
        self.assertEqual(sorted((r.path, m) for r in routes_backups.router.routes for m in r.methods),
                         [("/api/backups", "GET"), ("/api/backups", "POST"), ("/api/backups/check", "POST"),
                          ("/api/backups/replaced/{name}", "DELETE"), ("/api/backups/schedule", "PUT")])

    # ---------------------------------------------------------------- a stop in the middle

    def test_8_recover_after_a_stop(self):
        backup_jobs.stop()
        try:
            done = os.path.basename(backup.list_backups()[-1])
            leftovers = [done + ".part", backup.CHECKING + "abc", backup.SNAPSHOT + "def"]
            open(os.path.join(FOLDER, leftovers[0]), "wb").write(b"half an archive")
            for d in leftovers[1:]:
                os.makedirs(os.path.join(FOLDER, d, "profiles"))
            open(os.path.join(FOLDER, "notes.txt"), "w").write("kept")
            # (#1473) a restore stopped during its key check: the backup's database copied into the data folder
            os.makedirs(os.path.join(DATA, ".sanguity-key-check-x"))
            open(os.path.join(DATA, ".sanguity-key-check-x", "sanguity.db"), "wb").write(b"the backup's database")
            outside = tempfile.mkdtemp(prefix="sanguity-outside-", dir=TMP)   # a link by that name: left, and what it names
            open(os.path.join(outside, "kept.txt"), "w").write("kept")
            os.symlink(outside, os.path.join(DATA, ".sanguity-key-check-link"))
            for other in (".sanguity-key-checkup", "key-check-x"):   # folders of other names stay
                os.makedirs(os.path.join(DATA, other))
            db = dbm.connect()
            try:
                ins = lambda kind, f, state: db.execute(
                    "INSERT INTO backup_runs(kind, origin, state, file, created_name, created) VALUES(?, 'manual', ?, ?, 'ada', ?)",
                    (kind, state, f, dbm.now())).lastrowid
                finished = ins("backup", done, "running")       # written, then the app stopped (or restored from it)
                halfway = ins("backup", "sanguity-backup-20200101-000000.tar.gz", "running")
                checking = ins("check", done, "running")
                queued = ins("backup", None, "queued")
                self.assertEqual(backup_jobs.recover(db), 3)
                state = {r["id"]: (r["state"], r["message"]) for r in db.execute("SELECT * FROM backup_runs")}
            finally:
                db.close()
            self.assertEqual(state[finished], ("done", None))
            for rid in (halfway, checking, queued):
                self.assertEqual(state[rid], ("failed", backup_jobs.INTERRUPTED))
            self.assertEqual(sorted(n for n in os.listdir(FOLDER) if not backup.NAME.match(n)), ["notes.txt"])
            os.remove(os.path.join(FOLDER, "notes.txt"))
            self.assertFalse(os.path.exists(os.path.join(DATA, ".sanguity-key-check-x")), "the key check's copy is gone (#1473)")
            self.assertTrue(os.path.islink(os.path.join(DATA, ".sanguity-key-check-link")))
            self.assertTrue(os.path.isfile(os.path.join(outside, "kept.txt")), "a link isn't followed")
            for other in (".sanguity-key-checkup", "key-check-x"):
                self.assertTrue(os.path.isdir(os.path.join(DATA, other)), other)
            for left in (".sanguity-key-check-link", ".sanguity-key-checkup", "key-check-x"):
                (os.remove if left.endswith("link") else os.rmdir)(os.path.join(DATA, left))
        finally:
            backup_jobs.start()

    # ---------------------------------------------------------------- the watch receiver's data (#227)

    def test_9_phone_and_watch_data(self):
        """The receiver's databases and archived uploads go in a backup as they are (sealed); its summaries and keys
        don't. A check opens and counts them; a restore hands them to the receiver, which moves them in when it starts,
        keeping what it had aside, and brings the readings back. Without a receiver, nothing changes."""
        # no receiver data yet: the backup has none, and says so
        st = self.status()["watch"]   # only public/ and keys/, as a compose file from before #227 mounts them
        self.assertEqual((st["folder"], st["visible"], st["found"]), (STORE, False, False))
        os.makedirs(os.path.join(STORE, "raw"))   # the receiver's own folder, empty: seen, nothing in it yet
        self.assertEqual((self.status()["watch"]["visible"], self.status()["watch"]["found"]), (True, False))
        os.rmdir(os.path.join(STORE, "raw"))
        plain = self.backup_now()["file"]
        self.assertNotIn("watch", backup.verify(os.path.join(FOLDER, plain)))
        self.assertIsNone(self.check(plain)["result"]["watch"])
        # the receiver: the first profile's readings, a second profile's, cycle records kept while tracking is on, and
        # an upload archived after its last save (the receiver stopped before folding it in)
        rx.DATA, rx.KEYS_FILE = STORE, os.path.join(STORE, "keys", "receiver-secrets.json")
        first, other = rx.Store(""), rx.Store("5")
        for store, rows, seq in ((first, BP, 1), (other, BP[:2], 1)):
            body = json.dumps(ldc(rows, seq)).encode()
            rx.archive(body, store.slot)
            self.assertTrue(store.ingest(json.loads(body), hashlib.sha256(body).hexdigest()).endswith("records"))
        first.db.execute("INSERT INTO cycle(app, kind, id, src, day) VALUES('hc', 'flow', 'c-1', 'Fictional Phone', '2024-03-09')")
        for store in (first, other):
            store.save()
            store.write_summary()
        late = json.dumps(ldc([("2024-03-12 07:10:00", 118, 76, 64)], 2)).encode()
        time.sleep(0.01)
        rx.archive(late, "")
        st = self.status()["watch"]
        self.assertEqual((st["found"], st["profiles"], st["after"]), (True, 2, 1), st)
        self.assertGreater(st["size"], 0)

        run = self.backup_now()
        path = os.path.join(FOLDER, run["file"])
        manifest = backup.verify(path)
        names = set(manifest["files"])
        self.assertTrue({"watch/watch.db", "watch/profiles/5/watch.db"} <= names, names)
        self.assertEqual(sum(n.startswith("watch/raw/") for n in names), 2)
        self.assertEqual(sum(n.startswith("watch/profiles/5/raw/") for n in names), 1)
        self.assertFalse([n for n in names if n.startswith(("watch/public/", "watch/keys/"))], "summaries and keys stay out")
        with tarfile.open(path) as tar:   # as it is on disk: sealed with the data key, never opened up
            data = tar.extractfile("watch/watch.db").read()
        self.assertEqual(data, read(os.path.join(STORE, "watch.db")))
        self.assertTrue(data.startswith(crypto.MAGIC))
        self.assertNotIn(b"Fictional Cuff", data)
        w = manifest["watch"]
        self.assertEqual(set(w), {"", "5"})
        # the plain manifest names none of their tables (#935): their rows are sealed
        with tarfile.open(path) as tar:
            plain = tar.extractfile("manifest.json").read().decode()
        for t in ("cycle", "samples", "events", "journal", "share_links"):
            self.assertNotIn(f'"{t}"', plain, t)
        self.assertTrue(all(v["counts"].startswith(crypto.FIELD) for v in w.values()), w)
        counts = backup.counts_of(w[""]["counts"])
        self.assertEqual(counts, backup._tables(first.db))   # every table's rows, as the receiver had them
        self.assertEqual((w[""]["uploads"], w[""]["after"], w["5"]["uploads"], w["5"]["after"]), (2, 1, 1, 0), w)
        self.assertEqual(counts["cycle"], 1, "a backup made while tracking is on has the cycle records")
        self.assertTrue(w[""]["saved"].endswith("+00:00"))

        # Check a backup counts them, beside the live data
        res = self.check(run["file"])
        self.assertTrue(res["ok"], res)
        cw = res["result"]["watch"]
        self.assertEqual((cw["profiles"], cw["after"]), (2, 1))
        live = backup.watch_words({s.slot: backup._tables(s.db) for s in (first, other)})["readings"]
        self.assertEqual(live, len(BP) + 2)
        self.assertEqual(cw["counts"]["readings"], {"backup": live, "expected": live})
        self.assertEqual(cw["counts"]["uploads"], {"backup": 3, "expected": 3})
        self.assertNotIn("cycle", cw["counts"], "compared, but not named to admins (#183: owners and editors only)")
        self.assertEqual(cw["now"]["readings"], live)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            manage.run(["check", path])
        self.assertIn(f"the phone and watch data of 2 profiles ({live} readings, 3 archived uploads)", out.getvalue())
        # a backup from before #935, its counts plain, is checked as before
        with tarfile.open(path, "r:gz") as tar:
            items = [(m.name, tar.extractfile(m).read()) for m in tar.getmembers()]
        old = json.loads(dict(items)["manifest.json"])
        old["counts"] = backup.counts_of(old["counts"])
        for v in old["watch"].values():
            v["counts"] = backup.counts_of(v["counts"])
        before935 = os.path.join(TMP, "before-935.tar.gz")
        with tarfile.open(before935, "w:gz") as tar:
            for n, body in items:
                body = json.dumps(resealed(old)).encode() if n == "manifest.json" else body
                info = tarfile.TarInfo(n)
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
        got = backup.check(before935)
        self.assertTrue(got["ok"], got["problems"])
        self.assertEqual(got["watch"]["counts"]["readings"], {"backup": live, "expected": live})
        os.remove(before935)

        # damage a checksum can't see: a database with a reading fewer, one that isn't a database, one another key sealed
        def fewer(name, data):
            if name != "watch/watch.db":
                return data
            con = backup._open_watch_db(data)
            con.execute("DELETE FROM samples WHERE rowid IN (SELECT rowid FROM samples LIMIT 1)")
            con.commit()
            return crypto.seal(con.serialize())
        cases = {"fewer": (fewer, "rows in samples"),
                 "garbage": (lambda n, d: crypto.seal(b"not a database" * 50) if n == "watch/profiles/5/watch.db" else d,
                             "profile 5's data can't be read")}
        for label, (change, said) in cases.items():
            bad = rewrite(path, os.path.join(TMP, f"watch-{label}.tar.gz"), change)
            got = backup.check(bad)
            self.assertFalse(got["ok"], label)
            self.assertTrue(any(said in p for p in got["problems"]), (label, got["problems"]))

        # restore (on a machine with the app stopped): the records as usual, and the receiver's data staged for it
        changed = json.dumps(ldc([("2024-03-13 07:00:00", 140, 90, 80)], 3)).encode()   # after the backup: put aside
        first.ingest(json.loads(changed), hashlib.sha256(changed).hexdigest())
        first.save()
        after_backup = read(os.path.join(STORE, "watch.db"))
        public_dir = os.stat(os.path.join(STORE, "public")).st_ino
        new_data = os.path.join(TMP, "restored-data")
        with mock.patch.object(backup, "_app_is_running", return_value=False), \
                mock.patch.multiple(config, DATA_DIR=new_data, DB_PATH=os.path.join(new_data, "sanguity.db")):
            os.makedirs(new_data)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                manage.run(["restore", path, "--yes"])
            stage = os.path.join(STORE, "keys", "restore")
            self.assertIn(f"waiting for the watch receiver in {stage}", out.getvalue())
            self.assertIn("Restart the receiver", out.getvalue())
            self.assertTrue(os.path.isfile(os.path.join(new_data, "sanguity.db")))
            self.assertFalse(os.path.exists(os.path.join(new_data, "watch")), "the receiver's data isn't put in DATA_DIR")
            self.assertEqual(sorted(os.listdir(stage)), ["profiles", "raw", "restore.json", "watch.db"])
            self.assertEqual(read(os.path.join(stage, "watch.db")), data)
            self.assertEqual(read(os.path.join(STORE, "watch.db")), after_backup, "nothing moved until it starts")
            # where the keys folder can't be written, the data goes beside the records, to be moved in by hand
            time.sleep(1.05)   # each restore's before-restore-<time>/ is its own
            with mock.patch.object(config, "WATCH_KEYS", os.path.join(TMP, "no-keys-here", "receiver-secrets.json")):
                m, aside = backup.restore(path)
            self.assertFalse(m["watch_restored"]["staged"])
            self.assertTrue(os.path.isfile(os.path.join(m["watch_restored"]["folder"], "watch.db")))
            self.assertTrue(m["watch_restored"]["folder"].startswith(os.path.join(new_data, "watch-restored-")))
            # listed beside what the restore replaced, deleted as long after (#603; test_9c has the rest)
            left = os.path.basename(m["watch_restored"]["folder"])
            listed = {r["name"]: r for r in backup.replaced()}
            self.assertEqual((listed[left]["kind"], listed[os.path.basename(aside)]["kind"]), ("watch", "data"))
            self.assertAlmostEqual(listed[left]["deletes"] - listed[left]["made"], backup.RESTORE_KEEP, delta=1)
            with mock.patch.object(config, "WATCH_KEYS", os.path.join(TMP, "no-keys-here", "receiver-secrets.json")):
                again, _ = backup._stage_watch(path, backup.verify(path), left[len("watch-restored-"):])
            self.assertEqual(os.path.basename(again), left + "-1", "a second restore in the same second: its own")
            shutil.rmtree(again)
            time.sleep(1.05)
            m, aside = backup.restore(path)   # staged again, as the operator would
            self.assertTrue(m["watch_restored"]["staged"])

        # the receiver starts: what it had goes aside, the backup's comes in, the summary is written again from it, and
        # the upload that came after the backup's snapshot is folded in
        aside = rx.apply_restore()
        self.assertTrue(os.path.isdir(aside) and os.path.dirname(aside) == STORE)
        self.assertEqual(read(os.path.join(aside, "watch.db")), after_backup)
        self.assertTrue(os.path.isfile(os.path.join(aside, "public", "daily.json")))
        self.assertEqual(os.stat(os.path.join(STORE, "public")).st_ino, public_dir, "public/ stays: the app has it mounted")
        self.assertFalse(os.path.exists(os.path.join(STORE, "public", "daily.json")))
        self.assertFalse(os.path.exists(stage))
        self.assertIsNone(rx.apply_restore(), "once")
        back = rx.Store("")
        self.assertEqual(back.catch_up(), 1)
        back.save()
        back.write_summary()
        days = dict(next(m["pts"] for m in json.loads(crypto.read_file(os.path.join(STORE, "public", "daily.json")))["metrics"]
                         if m["key"] == "bp_n"))
        self.assertEqual(days, {"2024-03-09": 3, "2024-03-10": 1, "2024-03-11": 1, "2024-03-12": 1}, days)
        self.assertEqual(backup._tables(rx.Store("5").db), backup._tables(other.db), "the second profile's too")

    def test_9d_the_receiver_stopped_while_it_moves_a_restore_in(self):
        """Stopped at any step of moving a restored backup's data in, the receiver goes on at its next start: the restored
        data ends in place and today's in a before-restore folder (a stop near the end moved the restored data aside too,
        and put nothing in its place)."""
        top = os.path.join(TMP, "receiver-9d")

        def put_file(p, text):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(text)

        def all_of(d):
            return {os.path.relpath(os.path.join(r, n), d): read(os.path.join(r, n)).decode() for r, _, ns in os.walk(d) for n in ns}
        inside = {"watch.db": "restored", "raw/2026/01/02/a.json.gz": "restored", "profiles/5/watch.db": "restored"}
        today = {"watch.db": "today", "raw/2026/03/04/b.json.gz": "today", "public/daily.json": "today"}
        n, stops = 0, 0
        while True:
            n += 1
            folder = os.path.join(top, str(n))
            with mock.patch.multiple(rx, DATA=folder, KEYS_FILE=os.path.join(folder, "keys", "receiver-secrets.json")):
                for p, v in today.items():
                    put_file(os.path.join(folder, p), v)
                for p, v in inside.items():
                    put_file(os.path.join(rx.restore_dir(), p), v)
                put_file(os.path.join(rx.restore_dir(), "restore.json"), '{"profiles": ["", "5"]}')
                left = [n]

                def dying(real):
                    def f(*a, **k):
                        left[0] -= 1
                        if left[0] == 0:
                            raise SystemExit("stopped")
                        return real(*a, **k)
                    return f
                with mock.patch.object(rx.shutil, "move", dying(shutil.move)), mock.patch.object(rx.shutil, "rmtree", dying(shutil.rmtree)):
                    try:
                        rx.apply_restore()
                        stopped = False
                    except SystemExit:
                        stopped = True
                if stopped:
                    stops += 1
                    time.sleep(1.01) if n == 3 else None   # (a folder of another second, once)
                    rx.apply_restore()
                self.assertIsNone(rx.apply_restore(), "once")
                now = all_of(folder)
                self.assertEqual({p: v for p, v in now.items() if not p.startswith(("before-restore-", "keys/"))}, inside, n)
                self.assertEqual({p.split("/", 1)[1]: v for p, v in now.items() if p.startswith("before-restore-")}, today, n)
            if not stopped:
                break
        self.assertEqual(stops, 7, "three moved aside, three in, and the staging folder removed")

    # ---------------------------------------------------------------- a file removed while a backup is made (#592)

    def photo_entry(self, title):
        """A journal entry with a photo, as the journal page saves one: (entry id, the photo's name in a backup)."""
        r = self.robin.put(f"/api/profiles/{self.pid}/journal/photos", content=tiny_png(), headers={**H, "Content-Type": "image/png"})
        self.assertEqual(r.status_code, 201, r.text)
        ph = r.json()["id"]
        r = self.robin.post(f"/api/profiles/{self.pid}/journal", json={"kind": "symptom", "t": "2026-11-21", "title": title,
                                                                       "severity": 2, "photos": [{"id": ph, "alt": "a fictional rash"}]}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        db = dbm.connect()
        file = db.execute("SELECT file FROM journal_photos WHERE id=?", (ph,)).fetchone()[0]
        db.close()
        return r.json()["id"], f"profiles/{self.pid}/journal/{file}"

    def lists_and_holds(self, path):
        """(the photos a backup's database lists, the files it holds) of the archive at path."""
        with tarfile.open(path, "r:gz") as tar:
            names = set(tar.getnames())
            with tempfile.TemporaryDirectory() as t:
                with open(os.path.join(t, "db"), "wb") as f:
                    f.write(tar.extractfile("sanguity.db").read())
                con = sqlite3.connect(os.path.join(t, "db"))
                listed = {f"profiles/{p}/journal/{n}" for p, n in con.execute("SELECT profile_id, file FROM journal_photos")}
                con.close()
        return listed, names

    def test_10_a_file_removed_while_backing_up(self):
        """An entry deleted while its photo would be read: the backup's database doesn't list a photo it hasn't, and
        Check says it's fine; a backup missing a file its database names is reported by Check."""
        os.makedirs(FOLDER, exist_ok=True)   # (it runs second, before Back up now has made the folder)
        for when in ("tick", "snapshot"):   # at the first progress tick (the proof's), and just after the snapshot
            jid, photo = self.photo_entry(f"Rash ({when})")
            gone = []

            def delete():
                if not gone:
                    gone.append(1)
                    self.assertEqual(self.robin.delete(f"/api/profiles/{self.pid}/journal/{jid}", headers=H).status_code, 200)
            if when == "tick":
                path = backup.create(FOLDER, progress=lambda d, t: delete(), name=backup.new_name(FOLDER))
            else:
                real = backup._snapshot
                with mock.patch.object(backup, "_snapshot", lambda copy: (real(copy), delete())[0]):
                    path = backup.create(FOLDER, name=backup.new_name(FOLDER))
            self.assertTrue(gone)
            listed, held = self.lists_and_holds(path)
            self.assertFalse(listed - held, f"{when}: the backup's database lists a photo the backup hasn't")
            got = backup.check(path)
            self.assertTrue(got["ok"], (when, got["problems"]))
            os.remove(path)
        # a backup whose database names a photo and an upload's file it hasn't: Check says so, in words
        jid, photo = self.photo_entry("Rash (kept)")
        path = backup.create(FOLDER, name=backup.new_name(FOLDER))
        db = dbm.connect()
        up = db.execute("SELECT id, manifest FROM uploads WHERE profile_id=? AND state='ready' ORDER BY id", (self.pid,)).fetchone()
        db.close()
        upload = f"profiles/{self.pid}/uploads/{up['id']}/" + json.loads(crypto.dec(up["manifest"]))[0]["f"]
        with tarfile.open(path, "r:gz") as tar:
            items = [(m.name, tar.extractfile(m).read()) for m in tar.getmembers()]
        self.assertTrue({photo, upload} <= {n for n, _ in items})
        manifest = json.loads(dict(items)["manifest.json"])
        thin = os.path.join(FOLDER, backup.new_name(FOLDER, datetime_later(path)))
        with tarfile.open(thin, "w:gz") as tar:
            for n, data in items:
                if n in (photo, upload):
                    manifest["files"].pop(n)
                    continue
                data = json.dumps(resealed(manifest)).encode() if n == "manifest.json" else data
                info = tarfile.TarInfo(n)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        got = backup.check(thin)
        self.assertFalse(got["ok"], got)
        self.assertTrue(any("names files that aren't in it" in p and "1 journal photo" in p and "1 uploaded file" in p
                            for p in got["problems"]), got["problems"])
        self.assertTrue(backup.check(path)["ok"])
        self.robin.delete(f"/api/profiles/{self.pid}/journal/{jid}", headers=H)
        self.clear_folder()

    # ---------------------------------------------------------------- a profile's deletion leaves no folder (#932)

    def doomed(self, name):
        """A profile with a file in its folder, as a journal photo or an upload leaves one: (its id, the file)."""
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, name, owner_id=self.uids["robin"])
        finally:
            db.close()
        path = os.path.join(prof.profile_dir(pid), "journal", "kept.img")
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as f:
            f.write(b"a fictional photo, sealed")
        return pid, path

    def test_11_a_deleted_profiles_folder_goes_with_it(self):
        """The folder is moved aside only under the write lock: a save holding it writes first, and what it wrote goes
        with the profile; a deletion that can't get the lock moves nothing; one that fails puts the folder back beside
        what was written meanwhile, never onto it; and what a stop part-way leaves is put back or removed at the next
        start, the id count moved past it."""
        aside = lambda pid: os.path.join(DATA, "profiles", f".deleting-{pid}")
        # a pull saving what its source sent holds the write lock: the deletion waits, then takes that too
        pid, _ = self.doomed("Deleted while a pull saves (fictional)")
        holder = dbm.connect()
        holder.execute("BEGIN IMMEDIATE")
        out = {}

        def delete(pid=pid):
            db = dbm.connect()
            try:
                out["gone"] = prof.delete_profile(db, pid)
            finally:
                db.close()
        t = threading.Thread(target=delete)
        t.start()
        time.sleep(0.4)
        moved_early = os.path.exists(aside(pid))
        store = os.path.join(prof.profile_dir(pid), "connections", "1")
        os.makedirs(os.path.dirname(store), exist_ok=True)
        with open(store, "wb") as f:   # as sync._keep_store writes it, inside its transaction
            f.write(b"what a fictional source sent, sealed")
        holder.execute("COMMIT")
        holder.close()
        t.join(30)
        self.assertEqual(out["gone"]["name"], "Deleted while a pull saves (fictional)")
        self.assertFalse(moved_early, "not moved before the deletion has the write lock")
        self.assertFalse(os.path.exists(prof.profile_dir(pid)), "what the save wrote went with the profile")
        self.assertFalse(os.path.exists(aside(pid)))

        # it can't get the lock (a save holding it past the busy timeout): nothing is moved, and what the save writes
        # meanwhile is beside the profile's files
        pid, kept = self.doomed("Not deleted: busy (fictional)")
        holder = dbm.connect()
        holder.execute("BEGIN IMMEDIATE")
        late = os.path.join(prof.profile_dir(pid), "connections", "1")

        def write_late():
            time.sleep(0.1)
            os.makedirs(os.path.dirname(late), exist_ok=True)
            with open(late, "wb") as f:
                f.write(b"what a fictional source sent, sealed")
        w = threading.Thread(target=write_late)
        w.start()
        db = dbm.connect()
        db.execute("PRAGMA busy_timeout=400")
        try:
            with self.assertRaises(sqlite3.OperationalError):
                prof.delete_profile(db, pid)
        finally:
            w.join()
            holder.execute("ROLLBACK")
            holder.close()
        self.assertTrue(db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone())
        db.close()
        self.assertTrue(os.path.isfile(kept) and os.path.isfile(late), "the profile's files where they were")
        self.assertFalse(os.path.exists(aside(pid)))

        # it fails once the folder is aside, after an upload's file arrived in a new profiles/<id>/: put back beside it
        arrived = os.path.join(prof.profile_dir(pid), "uploads", "77", "piece")
        from server import labmap

        def fail(db, p):
            os.makedirs(os.path.dirname(arrived))
            with open(arrived, "wb") as f:
                f.write(b"a fictional upload's piece, sealed")
            raise RuntimeError("a fictional failure")
        db = dbm.connect()
        try:
            with mock.patch.object(labmap, "forget_profile", fail), self.assertRaises(RuntimeError):
                prof.delete_profile(db, pid)
        finally:
            db.close()
        self.assertTrue(all(os.path.isfile(p) for p in (kept, late, arrived)), os.listdir(prof.profile_dir(pid)))
        self.assertFalse(os.path.exists(aside(pid)), "nothing left aside")
        self.assertEqual(self.robin.get(f"/api/profiles/{pid}/journal").status_code, 200, "the profile is still there")

        # a stop part-way: a live profile's folder aside (before the deletion was saved) is put back; a deleted one's
        # (after), and a folder written after its profile was deleted, go; nothing else in profiles/ is touched
        os.replace(prof.profile_dir(pid), aside(pid))
        os.makedirs(prof.profile_dir(pid))
        with open(os.path.join(prof.profile_dir(pid), "new"), "wb") as f:
            f.write(b"written since, sealed")
        db = dbm.connect()
        top = db.execute("SELECT seq FROM sqlite_sequence WHERE name='profiles'").fetchone()[0]
        gone = [os.path.join(DATA, "profiles", n) for n in (f".deleting-{top + 5}", str(top + 9))]
        for d in gone:
            os.makedirs(os.path.join(d, "watch"))
            with open(os.path.join(d, "watch", "daily.json"), "wb") as f:
                f.write(b"a deleted profile's watch data, sealed")
        notes, outside = os.path.join(DATA, "profiles", "notes"), os.path.join(TMP, "outside-932")
        os.makedirs(notes)
        os.makedirs(outside)
        link = os.path.join(DATA, "profiles", str(top + 12))
        os.symlink(outside, link)
        try:
            self.assertEqual(prof.sweep(db), 2)
            self.assertTrue(all(os.path.isfile(p) for p in (kept, late, arrived, os.path.join(prof.profile_dir(pid), "new"))))
            self.assertFalse(os.path.exists(aside(pid)))
            for d in gone:
                self.assertFalse(os.path.exists(d), d)
            self.assertTrue(os.path.isdir(notes) and os.path.islink(link) and os.path.isdir(outside))
            self.assertGreater(prof.create_profile(db, "Made after (fictional)", owner_id=self.uids["robin"]), top + 9,
                               "never one of their ids")
        finally:
            os.remove(link)
            shutil.rmtree(notes)
            db.close()

    def elsewhere(self, name):
        """A data folder of its own for a test (the app's settings pointed at it), with no receiver beside it."""
        folder = os.path.join(TMP, name)
        os.makedirs(os.path.join(folder, "profiles"))
        none = os.path.join(TMP, name + "-no-receiver")
        return folder, mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db"),
                                           BUILD_DIR=os.path.join(folder, "build"), WATCH_STORE=none,
                                           WATCH_FILE=os.path.join(none, "public", "daily.json"),
                                           WATCH_KEYS=os.path.join(none, "keys", "receiver-secrets.json"))

    @staticmethod
    def start():
        """The app's start (main.lifespan) on the data folder it's pointed at: what it stopped with, or None (it started,
        and was stopped again)."""
        async def go():
            async with main.lifespan(main.app):
                pass
        try:
            asyncio.run(go())
        except SystemExit as e:
            return str(e)
        return None

    @staticmethod
    def put(path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, data)

    @staticmethod
    def files(top):
        out = {}
        for root, dirs, names in os.walk(top):
            for n in names:
                with open(os.path.join(root, n), "rb") as f:
                    out[os.path.relpath(os.path.join(root, n), top)] = f.read()
        return out

    def test_11b_a_new_database_stops_before_the_folders_it_finds(self):   # #1215
        """sanguity.db lost while profiles/ is still there: the start makes a new database, finds numbered folders it
        never gave out, and stops before changing anything, saying what it found and what to do, as a command does; no
        profile can be made over them. Restoring the backup they belong with brings the install back, folders and all."""
        folder, here = self.elsewhere("new-database-1215")
        with here:
            dbm.init()
            db = dbm.connect()
            try:
                uid = accounts.create(db, "kim", password=PW["robin"])[0]
                pids = [prof.create_profile(db, f"Person {n} (fictional)", owner_id=uid) for n in (1, 2)]
                dbm.meta_set(db, "pepper", crypto.enc(base64.b64encode(b"fictional".ljust(32, b".")).decode()))   # (its own)
            finally:
                db.close()
            self.assertEqual(pids, [1, 2])
            self.put(os.path.join(prof.profile_dir(1), "uploads", "4", "visit.pdf"), b"a fictional visit note")
            self.put(os.path.join(prof.profile_dir(2), "journal", "photo.jpg"), b"a fictional photo")
            path = backup.create(os.path.join(TMP, "backups-1215"))
            for n in ("sanguity.db", "sanguity.db-wal", "sanguity.db-shm"):   # the database lost, its folders left
                with contextlib.suppress(FileNotFoundError):
                    os.remove(os.path.join(folder, n))
            self.put(os.path.join(folder, "profiles", ".deleting-3", "watch", "daily.json"), b"a deletion's")
            before = self.files(os.path.join(folder, "profiles"))

            said = self.start()
            self.assertIsNotNone(said, "the start went on, over folders the new database never gave out")
            self.assertIn(f"{os.path.join(folder, 'profiles')} holds 3 profile folders this database never made "
                          "(1/, 2/, .deleting-3/): the database is new, or not theirs", said)
            self.assertIn("python -m server.manage restore /backups/sanguity-backup-", said)
            self.assertIn("the all-in-one container (Unraid): stop it and run the restore with the same folders", said)
            self.assertEqual(self.files(os.path.join(folder, "profiles")), before, "a folder or file was changed")
            con = sqlite3.connect(os.path.join(folder, "sanguity.db"))
            try:
                self.assertEqual(con.execute("SELECT seq FROM sqlite_sequence WHERE name='profiles'").fetchone()[0], 0)
                self.assertIsNone(con.execute("SELECT 1 FROM meta WHERE k='pepper'").fetchone(), "nothing else was done")
            finally:
                con.close()
            self.assertEqual(self.start(), said, "and again at every start")

            db = dbm.connect()   # a command stops the same way: create-profile would move the count past them
            try:
                accounts.create(db, "lee", password=PW["ada"])
            finally:
                db.close()
            with self.assertRaises(SystemExit) as e:
                manage.run(["create-profile", "Lee (fictional)", "lee"])
            self.assertEqual(str(e.exception), said)
            con = sqlite3.connect(os.path.join(folder, "sanguity.db"))
            try:
                self.assertIsNone(con.execute("SELECT 1 FROM profiles").fetchone())
                self.assertEqual(con.execute("SELECT seq FROM sqlite_sequence WHERE name='profiles'").fetchone()[0], 0)
            finally:
                con.close()
            self.assertEqual(self.files(os.path.join(folder, "profiles")), before)

            out = io.StringIO()   # the way back the message names
            with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(out):
                manage.run(["restore", path, "--yes"])
                manage.run(["list"])   # (the same check: it passes now)
            self.assertIn("profile   1  Person 1 (fictional)  kim=owner", out.getvalue())
            self.assertEqual(crypto.read_file(os.path.join(prof.profile_dir(1), "uploads", "4", "visit.pdf")), b"a fictional visit note")
            self.assertEqual(crypto.read_file(os.path.join(prof.profile_dir(2), "journal", "photo.jpg")), b"a fictional photo")
            aside = [n for n in os.listdir(folder) if n.startswith("before-restore-")]
            self.assertEqual(len(aside), 1, os.listdir(folder))
            self.assertTrue(os.path.isfile(os.path.join(folder, aside[0], "profiles", ".deleting-3", "watch", "daily.json")),
                            "today's folders are kept aside, as a restore keeps what it replaces")

    def test_11c_folders_the_database_gave_out_and_one_it_didnt(self):   # #1215
        """A database that gave out ids 1 to 5 and deleted profile 3: a profiles/3/ written after the deletion is still
        swept as a deleted profile's (#932). A folder 9, above its count of 5, isn't its own: a command stops before
        touching it, as the start does. A database from before schema version 39 gave its ids out uncounted: its next
        start takes the folders it finds as its own, once, a deletion of its newest profile's left among them. An empty
        folder above the count (first-run setup's profile, its transaction rolled back) has nothing to lose: the start
        goes on, and sweeps it, as before."""
        folder, here = self.elsewhere("gave-out-1215")
        con = dbm.connect()   # (the install's pepper, as the app has it loaded: a command opens it)
        try:
            pepper = dbm.meta_get(con, "pepper")
        finally:
            con.close()
        with here:
            dbm.init()
            db = dbm.connect()
            try:
                dbm.meta_set(db, "pepper", pepper)
                uid = accounts.create(db, "kim", password=PW["robin"])[0]
                self.assertEqual([prof.create_profile(db, f"Person {n} (fictional)", owner_id=uid) for n in range(1, 6)],
                                 [1, 2, 3, 4, 5])
                prof.delete_profile(db, 3)
                self.put(os.path.join(prof.profile_dir(3), "uploads", "8", "late"), b"written after the deletion")
                with contextlib.redirect_stdout(io.StringIO()):
                    manage.run(["list"])   # (the start's check: they're all its own)
                self.assertEqual(prof.sweep(db), 1)
                self.assertEqual(sorted(os.listdir(os.path.join(folder, "profiles"))), ["1", "2", "4", "5"])

                self.put(os.path.join(folder, "profiles", "9", "watch", "daily.json"), b"not this database's")
                with self.assertRaises(SystemExit) as e:
                    manage.run(["create-profile", "Lee (fictional)", "kim"])
                self.assertIn("holds 1 profile folder this database never made (9/)", str(e.exception))
                self.assertEqual(crypto.read_file(os.path.join(folder, "profiles", "9", "watch", "daily.json")), b"not this database's")
                self.assertEqual(db.execute("SELECT seq FROM sqlite_sequence WHERE name='profiles'").fetchone()[0], 5)
                self.assertEqual([r[0] for r in db.execute("SELECT id FROM profiles ORDER BY id")], [1, 2, 4, 5])
            finally:
                db.close()

        folder, here = self.elsewhere("uncounted-1215")   # schema version 38, in use: profiles 1 and 2, and 3 deleted
        con = sqlite3.connect(os.path.join(folder, "sanguity.db"), isolation_level=None)
        for sql in dbm.SCHEMA[:38]:
            con.executescript("BEGIN;" + sql + ";COMMIT;")
        con.execute("PRAGMA user_version=38")
        con.execute("INSERT INTO users(username, pw_hash, created) VALUES('kim', 'fictional', 0)")
        con.execute("INSERT INTO profiles(id, name, created) VALUES(1, 'One (fictional)', 0), (2, 'Two (fictional)', 0)")
        con.close()
        for n in ("1", "2", ".deleting-3"):
            self.put(os.path.join(folder, "profiles", n, "kept"), b"fictional")
        with here:
            with contextlib.redirect_stdout(io.StringIO()):
                manage.run(["list"])   # migrated, and its folders taken as its own
            db = dbm.connect()
            try:
                self.assertEqual(db.execute("SELECT seq FROM sqlite_sequence WHERE name='profiles'").fetchone()[0], 3)
                self.assertIsNone(dbm.meta_get(db, prof.UNCOUNTED))
                self.assertEqual(prof.sweep(db), 1)   # the deleted one's goes, as it always did
                self.assertEqual(sorted(os.listdir(os.path.join(folder, "profiles"))), ["1", "2"])
                self.put(os.path.join(folder, "profiles", "7", "kept"), b"fictional")
                with self.assertRaises(SystemExit):   # once: a folder found later is no longer taken
                    prof.check_folders(db)
                self.assertTrue(os.path.isdir(os.path.join(folder, "profiles", "7")))
            finally:
                db.close()

        folder, here = self.elsewhere("rolled-back-1215")   # first-run setup's profile, its transaction rolled back
        with here:
            dbm.init()
            db = dbm.connect()
            try:
                with self.assertRaises(RuntimeError), dbm.transaction(db):
                    prof.create_profile(db, "First (fictional)")
                    raise RuntimeError("the app stopped, or the commit failed, before setup was saved")
                self.assertEqual(os.listdir(os.path.join(folder, "profiles")), ["1"])
                self.assertEqual(db.execute("SELECT seq FROM sqlite_sequence WHERE name='profiles'").fetchone()[0], 0)
                prof.check_folders(db)   # (the start's: it goes on)
                self.assertEqual(prof.sweep(db), 1)
                self.assertEqual(os.listdir(os.path.join(folder, "profiles")), [], "swept, as before")
            finally:
                db.close()

    @staticmethod
    @contextlib.contextmanager
    def lacking(index):
        """What's written inside the block has no entry in index afterwards: the index is taken out of the schema for the
        block, and put back as it was (a made-up fault of the database). Connections are opened inside and after it."""
        from server import config

        def schema(sql, args=()):
            con = sqlite3.connect(config.DB_PATH, isolation_level=None)
            try:
                con.execute("PRAGMA writable_schema=ON")
                return con.execute(sql, args).fetchone()
            finally:
                con.close()
        row = schema("SELECT type, name, tbl_name, rootpage, sql FROM sqlite_master WHERE name=?", (index,))
        schema("DELETE FROM sqlite_master WHERE name=?", (index,))
        try:
            yield
        finally:
            schema("INSERT INTO sqlite_master VALUES(?, ?, ?, ?, ?)", row)

    def test_11e_a_profile_an_index_lacks_keeps_its_folder(self):
        """The start's sweep of profiles/ reads the profiles' own table: a profile an index of it lacks keeps its folder,
        and one moved aside is put back. While that table isn't sound no folder is removed, and one log line says so."""
        folder, here = self.elsewhere("profiles-index")
        with here:
            dbm.init()
            db = dbm.connect()
            try:
                first = prof.create_profile(db, "First (fictional)")
                gone = prof.create_profile(db, "Gone (fictional)")
                prof.delete_profile(db, gone)
            finally:
                db.close()
            with self.lacking("profiles_uid"):
                db = dbm.connect()
                try:
                    second = prof.create_profile(db, "Second (fictional)")
                finally:
                    db.close()
            kept = os.path.join(prof.profile_dir(second), "uploads", "4", "visit.pdf")
            self.put(kept, b"a fictional visit note")
            late = os.path.join(prof.profile_dir(gone), "late")
            self.put(late, b"written after the deletion")
            db = dbm.connect()
            try:
                self.assertEqual([r[0] for r in db.execute("SELECT id FROM profiles")], [first], "the index lacks one")
                with self.assertLogs("sanguity.profiles", "ERROR") as logged:
                    removed = prof.sweep(db)
                    self.assertTrue(os.path.isfile(kept), "the folder of a profile the index lacks")
                self.assertEqual((removed, len(logged.records)), (0, 1), logged.output)
                self.assertTrue(os.path.isfile(late), "none is removed while the table isn't sound")
                os.replace(prof.profile_dir(second), os.path.join(folder, "profiles", f".deleting-{second}"))
                self.assertEqual(prof.sweep(db), 0)
                self.assertTrue(os.path.isfile(kept), "put back")
                db.execute("REINDEX profiles")
                self.assertEqual(prof.sweep(db), 1, "sound again: the deleted profile's folder goes")
                self.assertTrue(os.path.isfile(kept))
                self.assertFalse(os.path.exists(late))
            finally:
                db.close()

    def test_11f_files_stay_where_an_index_lacks_the_row_that_holds_them(self):
        """An export's folder in imported/, and an upload's, stay while a table that says who holds them isn't sound: an
        index lacks the import, the document or the job."""
        def an_import(db, pid):
            return db.execute("INSERT INTO imports(profile_id, at, origin, format) VALUES(?, 0, 'dataset', 'made-up')",
                              (pid,)).lastrowid

        def a_document(db, pid, path):
            db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('made-up', ?, ?, 'pdf')",
                       (pid, crypto.enc(os.path.realpath(path))))

        def an_upload(db, pid):
            up = db.execute("INSERT INTO uploads(profile_id, created, state) VALUES(?, 0, 'ready')", (pid,)).lastrowid
            path = os.path.join(uploads.folder(pid, up), "visit.pdf")
            self.put(path, b"a fictional visit note")
            return up, path

        def an_export(db, pid, iid):
            path = os.path.join(prof.imported_dir(pid, iid), "visit.pdf")
            self.put(path, b"a fictional visit note")
            return path

        def held_by_an_import(db, pid):
            return an_export(db, pid, an_import(db, pid))

        def held_by_a_document(db, pid):
            path = an_export(db, pid, 7)
            a_document(db, pid, path)
            return path

        def upload_held_by_a_document(db, pid):
            path = an_upload(db, pid)[1]
            a_document(db, pid, path)
            return path

        def upload_held_by_a_job(db, pid):
            up, path = an_upload(db, pid)
            db.execute("INSERT INTO jobs(profile_id, upload_id, state, import_id, created) VALUES(?, ?, 'done', ?, 0)",
                       (pid, up, an_import(db, pid)))
            return path

        for index, make, sweep in (("imports_profile", held_by_an_import, prof.sweep_imported),
                                   ("documents_profile", held_by_a_document, prof.sweep_imported),
                                   ("documents_profile", upload_held_by_a_document, uploads.cleanup),
                                   ("jobs_upload", upload_held_by_a_job, uploads.cleanup)):
            with self.subTest(index=index, held=make.__name__):
                folder, here = self.elsewhere(f"lacking-{make.__name__}")
                with here:
                    dbm.init()
                    db = dbm.connect()
                    try:
                        pid = prof.create_profile(db, "Made up (fictional)")
                    finally:
                        db.close()
                    with self.lacking(index):
                        db = dbm.connect()
                        try:
                            path = make(db, pid)
                        finally:
                            db.close()
                    db = dbm.connect()
                    try:
                        prof.check_folders(db)   # (a start's first step)
                        with self.assertLogs("sanguity.profiles", "ERROR"):
                            sweep(db)
                            self.assertTrue(os.path.isfile(path), "still there")
                    finally:
                        db.close()

    @staticmethod
    def shorten(table):
        """The one row of a table is no longer counted by its page, so reads give none, with no error (a made-up fault of
        the database). No connection is open meanwhile."""
        from server import config
        con = sqlite3.connect(config.DB_PATH, isolation_level=None)
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            root = con.execute("SELECT rootpage FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
            size = con.execute("PRAGMA page_size").fetchone()[0]
        finally:
            con.close()
        with open(config.DB_PATH, "r+b") as f:
            f.seek((root - 1) * size)
            head = f.read(5)
            assert head[0] == 13 and head[3:5] == b"\0\1", head   # a table's leaf page with one cell
            f.seek((root - 1) * size + 3)
            f.write(b"\0\0")

    def test_11g_files_stay_where_a_damaged_table_no_longer_gives_their_row(self):
        """An upload's folder, a journal photo and an insurance card's photo stay while the table that names them isn't
        sound, though reading it gives no error."""
        from server import insurance, journal_photos

        def upload(db, pid):
            up = db.execute("INSERT INTO uploads(profile_id, created, state, put_back) VALUES(?, 0, 'ready', 1)", (pid,)).lastrowid
            return os.path.join(uploads.folder(pid, up), "visit.pdf")

        def photo(db, pid):
            db.execute("INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES(?, 'made-up.img', 'png', 1, 0)",
                       (pid,))
            return os.path.join(journal_photos.folder(pid), "made-up.img")

        def card(db, pid):
            db.execute("INSERT INTO insurance_plans(profile_id, body, front, front_type, created_name, created, changed) "
                       "VALUES(?, 'made up', 'made-up.img', 'png', 'made up', 0, 0)", (pid,))
            return os.path.join(insurance.folder(pid), "made-up.img")

        for table, make, sweep in (("uploads", upload, uploads.cleanup), ("journal_photos", photo, journal_photos.sweep_all),
                                   ("insurance_plans", card, insurance.sweep_all)):
            with self.subTest(table=table):
                folder, here = self.elsewhere(f"damaged-{table}")
                with here:
                    dbm.init()
                    db = dbm.connect()
                    try:
                        pid = prof.create_profile(db, "Made up (fictional)")
                        path = make(db, pid)
                    finally:
                        db.close()
                    self.put(path, b"made up")
                    self.shorten(table)
                    db = dbm.connect()
                    try:
                        self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table} NOT INDEXED").fetchone()[0], 0)
                        prof.check_folders(db)
                        with self.assertLogs("sanguity.profiles", "ERROR"):
                            sweep(db)
                            self.assertTrue(os.path.isfile(path), "still there")
                    finally:
                        db.close()

    def test_11h_watch_files_previews_and_a_stopped_imports_upload_stay_where_an_index_lacks_the_row(self):
        """The start's other clean-ups: an import's watch data and cycle records, a waiting preview and an upload another
        import holds stay while the table that says so isn't sound."""
        from server import cycle_tracking, jobs, watch_store

        def an_import(db, pid):
            return db.execute("INSERT INTO imports(profile_id, at, origin, format) VALUES(?, 0, 'upload', 'made-up')",
                              (pid,)).lastrowid

        def a_job(db, pid, up, state, iid=None):
            return db.execute("INSERT INTO jobs(profile_id, upload_id, state, import_id, created) VALUES(?, ?, ?, ?, 0)",
                              (pid, up, state, iid)).lastrowid

        def watch(db, pid, lacking):
            with lacking("imports_profile"):
                con = dbm.connect()
                try:
                    iid, undone = an_import(con, pid), an_import(con, pid)
                finally:
                    con.close()
            d = watch_store.imports_dir(pid)
            made = [watch_store.layer_path(pid, iid), cycle_tracking.imported_path(pid, iid),
                    os.path.join(watch_store.waves_dir(pid), "0" * 16 + ".json.gz"), os.path.join(d, f".undoing-{undone}-ab")]
            for path in made:
                self.put(path, b"{}")
            self.put(os.path.join(d, ".stale-ab"), b"")
            return made

        def preview(db, pid, lacking):
            up = db.execute("INSERT INTO uploads(profile_id, created, state) VALUES(?, 0, 'ready')", (pid,)).lastrowid
            with lacking("jobs_state"):
                con = dbm.connect()
                try:
                    jid = a_job(con, pid, up, "preview")
                finally:
                    con.close()
            self.put(jobs.preview_path(pid, jid), b"made up")
            return [jobs.preview_path(pid, jid)]

        def held_upload(db, pid, lacking):
            up = db.execute("INSERT INTO uploads(profile_id, created, state) VALUES(?, 0, 'ready')", (pid,)).lastrowid
            path = os.path.join(uploads.folder(pid, up), "visit.pdf")
            self.put(path, b"made up")
            a_job(db, pid, up, "queued")
            with lacking("jobs_upload"):
                con = dbm.connect()
                try:
                    a_job(con, pid, up, "done", an_import(con, pid))
                finally:
                    con.close()
            return [path]

        for make, sweep in ((watch, watch_store.migrate), (preview, jobs.recover), (held_upload, jobs.recover)):
            with self.subTest(held=make.__name__):
                folder, here = self.elsewhere(f"start-{make.__name__}")
                with here:
                    dbm.init()
                    db = dbm.connect()
                    try:
                        pid = prof.create_profile(db, "Made up (fictional)")
                    finally:
                        db.close()
                    db = dbm.connect()
                    try:
                        made = make(db, pid, self.lacking)
                    finally:
                        db.close()
                    db = dbm.connect()
                    try:
                        prof.check_folders(db)
                        with self.assertLogs("sanguity.profiles", "ERROR"):
                            sweep(db)
                            self.assertEqual([p for p in made if not os.path.isfile(p)], [], "removed")
                    finally:
                        db.close()

    def test_11i_a_table_that_isnt_sound_is_said_once_a_start_with_what_to_do(self):
        """One log line a table and start. One that couldn't be checked isn't called damaged, and only the error's kind is
        logged."""
        folder, here = self.elsewhere("said-once")
        with here:
            dbm.init()
            db = dbm.connect()
            try:
                busy = mock.Mock()
                busy.execute.side_effect = sqlite3.OperationalError("made-up words")
                for _ in range(2):   # two starts
                    prof.check_folders(db)
                    with self.assertLogs("sanguity.profiles", "ERROR") as logged:
                        self.assertFalse(prof.tables_sound(busy, "documents"))
                        self.assertFalse(prof.tables_sound(busy, "documents"))
                    said, = [r.getMessage() for r in logged.records]
                    self.assertIn("OperationalError", said)
                    self.assertNotIn("made-up words", said)
                    self.assertNotIn("damaged", said)
                    self.assertIn("Backup and restore", said)
            finally:
                db.close()

    def test_11d_records_from_before_schema_10_keep_their_one_sided_edges(self):   # #1736 (#812)
        """A backup from before schema version 10 restored onto this version: its records are a data.json in the
        profile's folder, which the start loads into the tables (profiles.migrate_files). A result there imported before
        #780 has no edge on its point, so the start's once-only edge backfill (records.backfill_edges) must see it:
        5 mg/L against "<5" is kept as at the edge, and read High, after the app's own start."""
        from server import records, summary
        folder, here = self.elsewhere("before-v10-1736")
        con = dbm.connect()   # (the install's pepper, as the app has it loaded)
        try:
            pepper = dbm.meta_get(con, "pepper")
        finally:
            con.close()
        t = "2024-05-01T08:00:00"
        rows = [["Serum Amyloid A", "5", "mg/L", "<5", ""], ["Ferritin", "40", "ng/mL", "", ""]]
        old = {"source": "before v10",
               "events": [{"id": 1, "t": t, "k": "lab", "title": "2 lab results", "key": "x:labday:1736"},
                          {"id": 2, "t": t, "k": "labitem", "title": "Lab results", "hidden": True, "key": "x:report:1736"}],
               "details": {"1": {"type": "labday", "ids": [2]}, "2": {"type": "result", "order": "Lab results", "rows": rows}},
               "labs": [{"name": "Serum Amyloid A", "unit": "mg/L", "pts": [[t, 5, None, 5, "", "5"]]},
                        {"name": "Ferritin", "unit": "ng/mL", "pts": [[t, 40, None, None, "", "40"]]}],
               "costs": [], "milestones": []}
        with here:
            dbm.init()
            db = dbm.connect()
            try:
                dbm.meta_set(db, "pepper", pepper)
                uid = accounts.create(db, "kim", password=PW["robin"])[0]
                pid = prof.create_profile(db, "Before version 10 (fictional)", owner_id=uid)
            finally:
                db.close()
            crypto.write_file(prof.data_path(pid), json.dumps(old).encode())

            # (every start-up step; no workers, whose stop would stop this class's own)
            # weakened: no background workers, whose stop would stop this class's own; every start-up step runs unmocked
            with mock.patch.object(main, "background_workers", return_value=[]), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertIsNone(self.start(), "the app started")
            self.assertIn("Moved the records of 1 profile(s) into the database.", out.getvalue())
            self.assertFalse(os.path.exists(prof.data_path(pid)))
            db = dbm.connect()
            try:
                got = records.assemble(db, pid)
                edges = {s["name"]: [p[7] if len(p) > 7 else None for p in s["pts"]] for s in got["labs"]}
                self.assertEqual(edges, {"Serum Amyloid A": ["<"], "Ferritin": [None]})
                said = {n: [summary.out_of_range(p) for p in s["pts"]] for n, s in summary._series(got).items()}
                self.assertEqual(said["Serum Amyloid A"], ["High"])
                self.assertIsNotNone(dbm.meta_get(db, records.EDGES), "and only once")
            finally:
                db.close()

    # ---------------------------------------------------------------- readable only by the app's own user (#935)

    def test_12_readable_only_by_the_apps_user(self):
        """The app makes what it keeps with umask 077: the database and its WAL 0600, the data folder and the profiles'
        0700; what an older version left (0644, 0755) is made so at start; a link is never followed."""
        mode = lambda p: stat.S_IMODE(os.lstat(p).st_mode)
        db = dbm.connect()   # (open, after a write: the WAL is there)
        try:
            db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('test.935', '1')")
            for p in (DATA, os.path.join(DATA, "profiles"), prof.profile_dir(self.pid)):
                self.assertEqual(mode(p), 0o700, p)
            for n in ("sanguity.db", "sanguity.db-wal", "sanguity.db-shm"):
                self.assertEqual(mode(os.path.join(DATA, n)), 0o600, n)
        finally:
            db.close()
        made = os.path.join(prof.profile_dir(self.pid), "made-935")
        os.makedirs(made)
        with open(os.path.join(made, "f"), "wb") as f:
            f.write(b"x")
        self.assertEqual((mode(made), mode(os.path.join(made, "f"))), (0o700, 0o600), "the process's umask is 077")
        # as an older version left them: made the app's user's alone at the next start
        outside = os.path.join(TMP, "outside-935")
        os.makedirs(outside)
        os.chmod(outside, 0o755)
        link = os.path.join(DATA, "profiles", "link-935")
        os.symlink(outside, link)
        try:
            for p, m in ((DATA, 0o755), (os.path.join(DATA, "sanguity.db"), 0o644), (made, 0o755), (os.path.join(made, "f"), 0o644)):
                os.chmod(p, m)
            self.assertGreaterEqual(atrest.keep_private(), 4)
            self.assertEqual([mode(p) for p in (DATA, os.path.join(DATA, "sanguity.db"), made, os.path.join(made, "f"))],
                             [0o700, 0o600, 0o700, 0o600])
            self.assertEqual(mode(outside), 0o755, "a link's target is never changed")
            self.assertEqual(atrest.keep_private(), 0, "once")
        finally:
            os.remove(link)
            shutil.rmtree(made)
            shutil.rmtree(outside)

    def test_12b_a_command_run_as_root_runs_as_the_data_folders_owner(self):   # #1538
        """server.manage run as root (docker exec or docker run on the all-in-one image, which starts as root) with the
        data folder another user's: it becomes that user and group (no other groups), saying so in one line, before
        anything else, so what a restore, backup or import writes is the app's to open, not root's. As another user it
        changes nothing; as root with a data folder root's own (or none yet: a container never started), it stays root
        and says in one line that what it writes will be root's; one that can't switch stops, saying how to run it."""
        from server import config
        real_stat, done = os.stat, []

        def run(euid, owner, refuse=None):
            done.clear()

            def stat_(p, *a, **kw):   # the data folder as the all-in-one image's setup leaves it: PUID:PGID's
                if p == config.DATA_DIR and owner == "none":
                    raise FileNotFoundError(2, "No such file or directory", p)
                st = real_stat(p, *a, **kw)
                if p == config.DATA_DIR and owner:
                    st = os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, *owner) + tuple(st)[6:])
                return st

            def call(name):
                def f(*a):
                    if name == refuse:
                        raise PermissionError(1, "Operation not permitted")
                    done.append((name, *a))
                return f
            err = io.StringIO()
            with mock.patch("os.geteuid", return_value=euid), mock.patch("os.stat", stat_), \
                    mock.patch("os.setgroups", call("setgroups")), mock.patch("os.setgid", call("setgid")), \
                    mock.patch("os.setuid", call("setuid")), \
                    mock.patch.object(atrest, "keep_private", lambda walk=True: done.append(("keep_private",))), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                manage.run(["list"])
            return err.getvalue()

        said = run(0, (99, 100))
        self.assertEqual(done[:4], [("setgroups", []), ("setgid", 100), ("setuid", 99), ("keep_private",)])
        self.assertEqual(len([l for l in said.splitlines() if "99:100" in l]), 1, said)
        self.assertIn(config.DATA_DIR, said)
        said = run(0, (950, 0))   # PGID 0 with another user is an install's own choice (#1548)
        self.assertEqual(done[:3], [("setgroups", []), ("setgid", 0), ("setuid", 950)])
        self.assertEqual(run(1000, (99, 100)), "")
        self.assertEqual(done[:1], [("keep_private",)])
        for owner in ((0, 0), "none"):
            said = run(0, owner)
            self.assertEqual(done[:1], [("keep_private",)], owner)
            self.assertEqual(len(said.splitlines()), 1, said)
            self.assertIn("root", said)
            self.assertIn("start the container once", said)
        with self.assertRaises(SystemExit) as stop:
            run(0, (99, 100), refuse="setuid")
        self.assertIn("-u 99:100", str(stop.exception.code))
        self.assertNotIn(("keep_private",), done)

    # ---------------------------------------------------------------- a restore keeps today's access (#917)

    def restore_into(self, folder, path, today=None, change=None, damage=None):
        """server.manage restore of the backup at path into a data folder of its own (the app stopped there), its
        database a copy of today's (or none: disaster recovery), changed by change(con) first, or its file by
        damage(path). Returns (what the restore said, the restored database opened)."""
        os.makedirs(folder)
        if today:
            src, dst = sqlite3.connect(os.path.join(DATA, "sanguity.db")), sqlite3.connect(os.path.join(folder, "sanguity.db"))
            src.backup(dst)
            src.close()
            if change:
                change(dst)
                dst.commit()
            dst.close()
            if damage:
                damage(os.path.join(folder, "sanguity.db"))
        out = io.StringIO()
        with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(out), \
                mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            manage.run(["restore", path, "--yes"])
        con = sqlite3.connect(os.path.join(folder, "sanguity.db"))
        self.addCleanup(con.close)
        return out.getvalue(), con

    def test_13u_a_document_is_opened_only_where_documents_are_kept(self):
        """A document opens from the profile's own folder, the setup build, the record exports and an older install's
        www/files*/; a row naming any other place is a document that isn't there, for opening, downloading and export."""
        from server import doc_sha
        db = dbm.connect()
        self.addCleanup(db.close)
        other = os.path.join(DATA, "profiles", "99001", "uploads", "1")
        kept = {"own": os.path.join(prof.profile_dir(self.pid), "kept", "a.txt"), "build": os.path.join(DATA, "build", "kept", "a.txt"),
                "records": os.path.join(TMP, "records", "kept", "a.txt"), "www": os.path.join(TMP, "www", "files-old", "a.txt")}
        refused = {"outside": os.path.join(TMP, "elsewhere", "a.txt"), "another-profile": os.path.join(other, "a.txt"),
                   "the-database": os.path.join(DATA, "sanguity.db"), "data-top": os.path.join(DATA, "kept-a.txt"),
                   "data-folder": os.path.join(DATA, "kept-folder", "a.txt"),
                   "www-other": os.path.join(TMP, "www", "a.txt"), "a-backup": os.path.join(DATA, "kept-backups", "a.txt"),
                   "link-out": os.path.join(prof.profile_dir(self.pid), "kept", "out.txt")}
        for p in (*kept.values(), *refused.values()):
            if p != refused["the-database"]:
                os.makedirs(os.path.dirname(p), exist_ok=True)
        for p in (*kept.values(), *refused.values()):
            if p not in (refused["the-database"], refused["link-out"]):
                with open(p, "w") as f:
                    f.write("a fictional document")
        os.symlink(refused["outside"], refused["link-out"])
        self.addCleanup(os.remove, refused["link-out"])
        self.addCleanup(shutil.rmtree, os.path.join(DATA, "profiles", "99001"), True)
        self.addCleanup(os.remove, refused["data-top"])
        self.addCleanup(shutil.rmtree, os.path.dirname(refused["data-folder"]), True)
        self.addCleanup(db.execute, "DELETE FROM documents WHERE id LIKE 'kept-%'")
        self.addCleanup(shutil.rmtree, os.path.join(DATA, "kept-backups"), True)
        backups = mock.patch.object(config, "BACKUP_DIR", os.path.join(DATA, "kept-backups"))
        backups.start()
        self.addCleanup(backups.stop)
        for name, p in {**kept, **refused}.items():
            db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, 'txt')", (f"kept-{name}", self.pid, crypto.enc(p)))
        for name in kept:
            r = self.robin.get(f"/api/profiles/{self.pid}/documents/kept-{name}")
            self.assertEqual((r.status_code, r.content), (200, b"a fictional document"), name)
        for name in refused:
            url = f"/api/profiles/{self.pid}/documents/kept-{name}"
            self.assertEqual(self.robin.get(url).status_code, 404, name)
            self.assertEqual(self.robin.head(url).status_code, 404, name)
            self.assertEqual(self.robin.get(url + "/a.txt").status_code, 404, name)
        while doc_sha.step(db):
            pass
        shas = dict(db.execute("SELECT id, sha FROM documents WHERE id LIKE 'kept-%'").fetchall())
        self.assertEqual({n for n in refused if shas[f"kept-{n}"]}, set(), "nothing of them is read")
        self.assertEqual({n for n in kept if not shas[f"kept-{n}"]}, set())

    def test_13v_a_restore_keeps_a_watch_file_only_where_it_belongs(self):
        """A profile's phone and watch file is kept by a restore where it is the receiver's, in the profile's own folder or
        receiver slot, or what this install had set; any other is taken out, and the restore says so."""
        theirs, other = os.path.join(STORE, "public", "daily.json"), os.path.join(STORE, "public", "profiles", "99002", "daily.json")
        elsewhere = os.path.join(TMP, "elsewhere", "daily.json")
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(db.execute, "DELETE FROM profiles WHERE id >= 99010")
        for label, today in (("over today's", True), ("a new machine", False)):
            folder = os.path.join(TMP, f"restored-13v-{today}")   # the data folder of the install restored into
            own = lambda pid: os.path.join(folder, "profiles", str(pid), "watch", "daily.json")
            cases = {99010: ("receiver", theirs), 99011: ("own folder", own(99011)),
                     99012: ("own slot", os.path.join(STORE, "public", "profiles", "99012", "daily.json")),
                     99013: ("set before", elsewhere), 99014: ("elsewhere", elsewhere), 99015: ("another's folder", own(99011)),
                     99016: ("another's slot", other), 99017: ("none", None)}
            db.execute("DELETE FROM profiles WHERE id >= 99010")
            for pid, (what, path) in cases.items():
                db.execute("INSERT INTO profiles(id, name, created, watch_file, uid) VALUES(?, ?, ?, ?, ?)",
                           (pid, what, dbm.now(), path, f"u{pid}"))
            made = backup.create(os.path.join(TMP, f"backups-13v-{today}"))

            def change(con):   # today: only the one set before still has its path
                con.execute("UPDATE profiles SET watch_file=NULL WHERE id IN (99011, 99014, 99015, 99016)")
            said, con = self.restore_into(folder, made, today=today, change=change)
            left = dict(con.execute("SELECT id, watch_file FROM profiles WHERE id >= 99010").fetchall())
            out = {99014, 99015, 99016} | (set() if today else {99013})
            self.assertEqual({p for p in cases if left[p] != cases[p][1]}, out, label)
            self.assertEqual([left[p] for p in out], [None] * len(out), label)
            for pid in cases:
                said_of = f"Profile {pid} ({cases[pid][0]}): the backup had it read phone and watch data"
                self.assertEqual(said_of in said, pid in out, (label, pid, said))

    def test_13w_a_folder_loaded_by_command_stays_this_installs_to_open(self):
        """Documents of a folder loaded with server.manage import are listed as this install's, an install from before the
        list gets it at start, and a restore keeps today's list, never the backup's."""
        db = dbm.connect()
        self.addCleanup(db.close)
        was = dbm.meta_get(db, prof.OUTSIDE)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, was)
        path, other = (os.path.join(TMP, "loaded", n) for n in ("a.txt", "b.txt"))
        db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('loaded-a', ?, ?, 'txt')", (self.pid, crypto.enc(path)))
        self.addCleanup(db.execute, "DELETE FROM documents WHERE id='loaded-a'")
        dbm.meta_set(db, prof.OUTSIDE, None)
        self.assertEqual(prof.kept_document(db, self.pid, path), "")
        atrest.seal_everything(db, True)   # a start
        self.assertEqual(prof.kept_document(db, self.pid, path), path)
        self.assertEqual(prof.kept_document(db, self.pid + 1, path), "", "for its own profile")
        dbm.meta_set(db, prof.OUTSIDE, crypto.enc(json.dumps([[self.pid, path], [self.pid, other]])))
        aside = prof.OUTSIDE + "_unread"
        self.addCleanup(dbm.meta_set, db, aside, dbm.meta_get(db, aside))
        dbm.meta_set(db, aside, json.dumps([crypto.enc(json.dumps([[self.pid, other]]))]))   # the backup's own set-aside row
        made = backup.create(os.path.join(TMP, "backups-13w"))
        dbm.meta_set(db, aside, None)
        for label, today, left in (("today's", True, [[self.pid, path]]), ("a new machine", False, [])):
            _, con = self.restore_into(os.path.join(TMP, f"restored-13w-{today}"), made, today=today,
                                       change=lambda c: c.execute("UPDATE meta SET v=? WHERE k=?",
                                                                  (crypto.enc(json.dumps([[self.pid, path]])), prof.OUTSIDE)))
            v = con.execute("SELECT v FROM meta WHERE k=?", (prof.OUTSIDE,)).fetchone()[0]
            self.assertEqual(json.loads(crypto.dec(v)), left, label)
            self.assertIsNone(con.execute("SELECT v FROM meta WHERE k=?", (aside,)).fetchone(), label)

    def in_utf16(self, path):
        """The database at path written again in UTF-16, which Sanguity never does."""
        src = sqlite3.connect(path)
        version = src.execute("PRAGMA user_version").fetchone()[0]
        dump = "\n".join(src.iterdump())
        src.close()
        os.remove(path)
        dst = sqlite3.connect(path)
        dst.execute("PRAGMA encoding='UTF-16le'")
        dst.executescript(dump)
        dst.execute(f"PRAGMA user_version={version}")
        dst.commit()
        dst.close()

    def refused(self, path, words, label=None):
        """Check says the backup at path isn't good, in words, and a restore refuses in them with nothing replaced."""
        got = backup.check(path)
        self.assertFalse(got["ok"], label)
        self.assertIn(words, " ".join(got["problems"]), label)
        folder = os.path.join(TMP, "refused-" + secrets.token_hex(4))
        with self.assertRaises(SystemExit) as cm:
            self.restore_into(folder, path, today=True)
        self.assertIn(words, str(cm.exception.code), label)
        self.assertEqual([n for n in os.listdir(folder) if n.startswith("before-restore-")], [], label)

    def test_17b_a_restore_over_a_damaged_database_says_so_before_the_yes(self):
        """Today's database unreadable: the question a restore asks says the backup's accounts and access come with it."""
        path = backup.create(os.path.join(TMP, "backups-17b"))
        folder = os.path.join(TMP, "restored-17b")
        os.makedirs(folder)
        with open(os.path.join(folder, "sanguity.db"), "wb") as f:
            f.write(b"not a database " * 400)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")), \
                mock.patch.object(sys.stdin, "isatty", return_value=True), mock.patch("builtins.input", return_value="no"), \
                self.assertRaises(SystemExit):
            manage.run(["restore", path])
        said = out.getvalue()
        self.assertIn("can't be read (damaged, locked, or not this user's to read)", said)
        self.assertIn("are the backup's", said)
        self.assertNotIn("keeping today's", said)
        self.assertEqual(os.listdir(folder), ["sanguity.db"])

    def test_17c_a_database_in_another_encoding(self):
        """A backup whose database isn't UTF-8 is refused; with today's in another encoding the restore stops and says
        why."""
        self.refused(self.with_database(self.in_utf16, "backups-17c"), "UTF-8")
        path = backup.create(os.path.join(TMP, "backups-17c-today"))
        folder = os.path.join(TMP, "restored-17c")
        with self.assertRaises(SystemExit) as cm:
            self.restore_into(folder, path, today=True, damage=self.in_utf16)
        self.assertIn("another encoding", str(cm.exception.code))
        self.assertEqual(os.listdir(folder), ["sanguity.db"])

    def test_17d_a_long_set_aside_note(self):
        """A note of what couldn't be read, longer than any the app writes: a restore refuses the backup, and a start
        takes it as one it can't read without parsing it."""
        from server import cycle_tracking
        long = json.dumps(["x" * 100] * 11000)
        self.assertGreater(len(long), 1 << 20)
        for name in (cycle_tracking.OWED, cycle_tracking.REFUSALS, cycle_tracking.RESTORED):
            key = name + cycle_tracking.ASIDE

            def change(path):
                con = sqlite3.connect(path)
                con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (key, long))
                con.commit()
                con.close()
            self.refused(self.with_database(change, f"backups-17d-{name}"), "longer than", name)
        db = sqlite3.connect(":memory:")   # (not the app's: what's this long would leave its database full of free pages)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
        dbm.meta_set(db, cycle_tracking.OWED + cycle_tracking.ASIDE, long)
        with mock.patch("json.loads", side_effect=AssertionError("parsed")):
            self.assertEqual(cycle_tracking._aside(db, cycle_tracking.OWED), [long])

    def test_17e_every_connection_sets_its_own_cache_size(self):
        """The app's connections and a check's and restore's set their own cache size, whatever the database file asks
        for."""
        made = self.with_database(lambda p: self.run_sql(p, "PRAGMA default_cache_size=2000000"), "backups-17e")
        sizes = {}

        class Seen(sqlite3.Connection):
            def close(self):
                with contextlib.suppress(sqlite3.Error):
                    for _, name, file in self.execute("PRAGMA database_list").fetchall():
                        if file:
                            sizes[os.path.basename(file), name] = self.execute(f"PRAGMA {name}.cache_size").fetchone()[0]
                super().close()
        real = sqlite3.connect
        seen = mock.patch("sqlite3.connect", lambda *a, **kw: real(*a, **{"factory": Seen, **kw}))
        folder = os.path.join(TMP, "restored-17e")
        with seen:
            self.assertTrue(backup.check(made)["ok"])
            self.restore_into(folder, made, today=True, change=lambda c: c.execute("PRAGMA default_cache_size=2000000"))
        self.assertTrue(sizes)
        self.assertEqual({k: v for k, v in sizes.items() if v != -2000}, {})
        with mock.patch.object(config, "DB_PATH", os.path.join(folder, "sanguity.db")):
            db = dbm.connect()
        try:
            self.assertEqual(db.execute("PRAGMA cache_size").fetchone()[0], -2000)
        finally:
            db.close()

    def test_17f_what_is_read_whole_is_measured_first(self):
        """A statement of the schema over 4 KiB, or the slots to delete over 16 MiB: check and restore refuse the backup
        before reading it whole. An upload's list of files may be up to 64 MiB."""
        big = "x" * ((16 << 20) + 1)
        cases = {"a statement": ["CREATE VIEW v AS SELECT " + repr("x" * 5000)],
                 "the slots to delete": [("INSERT OR REPLACE INTO meta(k, v) VALUES('watch_deleted', ?)", (big,))]}
        for label, statements in cases.items():
            path = self.with_database(lambda p: self.run_sql(p, *statements), f"backups-17f-{len(statements[0])}-{label[-5:]}")
            self.refused(path, "longer than", label)
        self.assertEqual((backup.STATEMENT_MOST, backup.LIST_MOST, backup.MANIFEST_MOST), (4096, 16 << 20, 64 << 20))
        made = self.with_database(lambda p: self.run_sql(p, ("UPDATE uploads SET manifest=?", (big,))), "backups-17f-manifest")
        self.assertNotIn("longer than", " ".join(backup.check(made)["problems"]))
        uri = "file:manifest-17f?mode=memory&cache=shared"   # (in memory: no file this large)
        con = sqlite3.connect(uri, uri=True)
        self.addCleanup(con.close)
        con.execute("CREATE TABLE uploads(manifest BLOB)")
        con.execute("INSERT INTO uploads VALUES(zeroblob(?))", (backup.MANIFEST_MOST + 1,))
        con.commit()
        with self.assertRaisesRegex(backup.BackupError, "longer than"):
            backup._open_backup(uri, uri=True).close()

    def test_17i_a_note_or_list_nested_too_deep_is_one_that_cant_be_read(self):
        """A note or a list nested deeper than the parser reads is taken as one that can't be read."""
        from server import cycle_tracking
        deep = "[" * 100_000 + "]" * 100_000
        sealed = crypto.enc(deep)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
        db.execute("CREATE TABLE uploads(id INTEGER, profile_id INTEGER, manifest TEXT, state TEXT)")
        db.execute("INSERT INTO uploads VALUES(1, 1, ?, 'ready')", (sealed,))
        dbm.meta_set(db, cycle_tracking.OWED + cycle_tracking.ASIDE, deep)
        self.assertEqual(cycle_tracking._aside(db, cycle_tracking.OWED), [deep])
        for name in (cycle_tracking.OWED, cycle_tracking.REFUSALS, cycle_tracking.RESTORED):
            dbm.meta_set(db, name, sealed)
            self.assertFalse(cycle_tracking._reads(db, name), name)
        self.assertEqual(cycle_tracking._owed(db), {})
        self.assertEqual(cycle_tracking._refusals(db), {})
        with self.assertRaises(ValueError):
            backup.counts_of(sealed)
        self.assertIsNone(backup._cycle_of(sealed))
        self.assertEqual(backup.named_files(db), {})

    def test_17g_a_restored_database_has_no_statistics(self):
        """SQLite's statistics tables, which every connection would load, are left out of what a restore puts in place."""
        made = self.with_database(lambda p: self.run_sql(p, "ANALYZE"), "backups-17g")
        self.assertTrue(backup.check(made)["ok"])
        _, con = self.restore_into(os.path.join(TMP, "restored-17g"), made, today=True)
        self.assertEqual(con.execute("SELECT name FROM sqlite_master WHERE name LIKE 'sqlite_stat%'").fetchall(), [])

    def test_13x_a_backup_lacking_a_key_the_start_would_stop_for(self):
        """Values sealed with a key that isn't in the key file: where the app's start would stop on them (more than one
        thing under it, or the pepper), check and restore refuse the backup; where it would start, they don't."""
        with other_key():
            lost = crypto.enc("made with a key since gone")

        def sealed(*statements):
            return lambda p: self.run_sql(p, *((s, (lost,)) for s in statements))
        two = "UPDATE events SET body=? WHERE id IN (SELECT id FROM events ORDER BY id LIMIT 2)"
        self.refused(self.with_database(sealed(two), "backups-13x-two"), "wouldn't start")
        self.refused(self.with_database(sealed("UPDATE meta SET v=? WHERE k='pepper'"), "backups-13x-pepper"), "wouldn't start")
        one = "UPDATE events SET body=? WHERE id IN (SELECT id FROM events ORDER BY id LIMIT 1)"
        made = self.with_database(sealed(one), "backups-13x-one")
        self.assertNotIn("wouldn't start", " ".join(backup.check(made)["problems"]))
        said, _ = self.restore_into(os.path.join(TMP, "restored-13x"), made, today=True)
        self.assertIn("Restored.", said)

    def test_13xa_a_restore_asks_for_keys_of_what_it_puts_in_place(self):
        """A restore judges the keys by the database it has made ready, today's access in it: values of the backup's that
        today's replace don't count, and ones of today's that it keeps do."""
        with other_key():
            lost = crypto.enc("made with a key since gone")

        replaced = self.with_database(lambda p: self.run_sql(p, ("UPDATE users SET totp_secret=?", (lost,))), "backups-13xa")
        self.assertIn("wouldn't start", " ".join(backup.check(replaced)["problems"]))
        said, _ = self.restore_into(os.path.join(TMP, "restored-13xa"), replaced, today=True)
        self.assertIn("Restored.", said)
        one = self.with_database(lambda p: self.run_sql(
            p, ("UPDATE events SET body=? WHERE id=(SELECT MIN(id) FROM events)", (lost,))), "backups-13xa-one")
        self.assertNotIn("wouldn't start", " ".join(backup.check(one)["problems"]))
        folder = os.path.join(TMP, "restored-13xa-one")
        with self.assertRaises(SystemExit) as cm:
            self.restore_into(folder, one, today=True,
                              change=lambda c: c.execute("UPDATE users SET totp_secret=?", (lost,)))
        self.assertIn("wouldn't start", str(cm.exception.code))
        self.assertIn("This restore would put in place", str(cm.exception.code))
        self.assertIn("If that key is gone for good", str(cm.exception.code))
        self.assertEqual([n for n in os.listdir(folder) if n.startswith("before-restore-")], [])

    def test_12c_a_link_to_the_database_is_never_opened(self):
        """A link or hard link to the live database among the files a backup takes: the backup doesn't open it."""
        from server import server_settings as ss
        folder = os.path.join(prof.profile_dir(self.pid), "linked")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        os.symlink(config.DB_PATH, os.path.join(folder, "symbolic"))
        os.link(config.DB_PATH, os.path.join(folder, "hard"))
        os.link(config.DB_PATH, os.path.join(DATA, "linked-cert.pem"))
        self.addCleanup(os.remove, os.path.join(DATA, "linked-cert.pem"))
        with open(ss.path(), "rb") as f:
            was = f.read()

        def restored():
            with open(ss.path(), "wb") as f:
                f.write(was)
        self.addCleanup(restored)
        with open(ss.path(), "w") as f:
            json.dump({"good": {"HTTPS_CERT": "linked-cert.pem"}}, f)
        opened, real = [], open

        def seen(path, *args, **kwargs):
            if isinstance(path, str) and os.path.exists(path) and os.path.samefile(path, config.DB_PATH):
                opened.append(path)
            return real(path, *args, **kwargs)
        with mock.patch("builtins.open", seen):
            made = backup.create(os.path.join(TMP, "backups-12c"))
        self.assertEqual(opened, [])
        files = backup.verify(made)["files"]
        self.assertEqual([n for n in files if "linked" in n], [])
        self.assertIn("sanguity.db", files)

    def test_13y_the_installs_own_files_open_as_no_document(self):
        """The database, the backups, the key, the server's own files and the other folders the install keeps for itself
        are no document, listed or not, however the name is written; on a phone too."""
        from server import server_settings as ss
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        own = [config.DB_PATH, config.DB_PATH + "-wal", config.DB_PATH + "-shm", config.KEY_FILE, ss.path(),
               os.path.join(config.BACKUP_DIR, backup.new_name()), config.DB_PATH.upper().replace(DATA.upper(), DATA)]
        own += [os.path.join(DATA, *p.split("/")) for p in (
            "profiles/99001/a.txt", "Profiles/99001/a.txt", "before-restore-20260102-030405/a.txt",
            "watch-restored-20260102-030405/a.txt", "kept/.deleting-a/a.txt", "updater/a.txt", "web/a.txt", ".hidden/a.txt")]
        fine = os.path.join(DATA, "kept-folder", "a.txt")
        dbm.meta_set(db, prof.OUTSIDE, crypto.enc(json.dumps([[self.pid, p] for p in own + [fine]])))
        for phone in (False, True):
            with mock.patch.object(config, "PHONE", phone):
                self.assertEqual([p for p in own if prof.kept_document(db, self.pid, p)], [], phone)
                self.assertEqual(prof.kept_document(db, self.pid, fine), fine)
        for i, p in enumerate(own + [fine]):
            db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, 'txt')", (f"own-{i}", self.pid, crypto.enc(p)))
        self.addCleanup(db.execute, "DELETE FROM documents WHERE id LIKE 'own-%'")
        listed = {p for _, p in prof.outside_of(db)}
        self.assertEqual(listed & set(own), set())
        self.assertIn(fine, listed)

    def test_13z_an_import_before_the_list_starts_from_the_records_own(self):
        """A folder loaded where there is no list yet: the list starts from what the document rows name already."""
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        older = os.path.join(TMP, "older-folder", "a.txt")
        db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('older-a', ?, ?, 'txt')", (self.pid, crypto.enc(older)))
        self.addCleanup(db.execute, "DELETE FROM documents WHERE id='older-a'")
        dbm.meta_set(db, prof.OUTSIDE, None)
        pid = prof.create_profile(db, "Loaded (fictional)")
        self.addCleanup(db.execute, "DELETE FROM profiles WHERE id=?", (pid,))
        prof.import_dataset(db, pid, FIXTURE)
        self.assertIn(older, {p for _, p in prof.outside_documents(db)})

    def test_13za_a_restore_and_a_check_name_the_folders_this_install_hasnt_loaded(self):
        """Documents of a backup in folders this install hasn't loaded are counted and their folders named, five at most;
        their files are left as they are."""
        folders = [os.path.join(TMP, "unloaded", f"f{i}") for i in range(7)]
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        here = crypto.enc(json.dumps(prof.outside_of(db)))   # what the other documents here were loaded from
        for i, folder in enumerate(folders):
            db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, 'txt')",
                       (f"un-{i}", self.pid, crypto.enc(os.path.join(folder, "a.txt"))))
        self.addCleanup(db.execute, "DELETE FROM documents WHERE id LIKE 'un-%'")
        dbm.meta_set(db, prof.OUTSIDE, here)
        made = backup.create(os.path.join(TMP, "backups-13za"))
        words = ("7 of the backup's documents are in folders this install hasn't loaded, so they don't open here: "
                 + ", ".join(folders[:5]) + ", and 2 more. The files themselves aren't touched.")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            manage.run(["check", made])
        self.assertIn(words, out.getvalue())
        got = backup.check(made)
        self.assertEqual(got["unloaded"], (7, folders))
        self.assertNotIn(os.path.join(TMP, "unloaded"), " ".join(got["notes"]))
        # the run the Admin page reads keeps the count alone
        listed = backup.create(config.BACKUP_DIR)
        self.addCleanup(os.remove, listed)
        rid = backup_jobs.submit(db, "check", name=os.path.basename(listed))
        self.addCleanup(db.execute, "DELETE FROM backup_runs WHERE id=?", (rid,))
        backup_jobs.run(rid)   # (or the backups thread has taken it)
        for _ in range(600):
            r = db.execute("SELECT state, result, message FROM backup_runs WHERE id=?", (rid,)).fetchone()
            if r["state"] in ("done", "failed"):
                break
            time.sleep(0.1)
        self.assertEqual(r["state"], "done", r["message"])
        self.assertNotIn(os.path.join(TMP, "unloaded"), r["result"])
        self.assertIn("7 of the backup's documents are in folders this install hasn't loaded, so they don't open here. "
                      "The files themselves aren't touched.", json.loads(r["result"])["notes"])
        said, _ = self.restore_into(os.path.join(TMP, "restored-13za"), made, today=True,
                                    change=lambda c: c.execute("UPDATE meta SET v=? WHERE k=?", (here, prof.OUTSIDE)))
        self.assertIn(words, said)

    def test_13zb_the_list_is_opened_once_however_many_documents_ask(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        paths = [os.path.join(TMP, "many", f"{i}.txt") for i in range(1000)]
        sealed = crypto.enc(json.dumps([[self.pid, p] for p in paths]))
        dbm.meta_set(db, prof.OUTSIDE, sealed)
        opened, real = [], crypto.dec

        def dec(v):
            if v == sealed:
                opened.append(v)
            return real(v)
        with mock.patch.object(crypto, "dec", dec):
            self.assertEqual([p for p in paths if not prof.kept_document(db, self.pid, p)], [])
        self.assertLessEqual(len(opened), 1)

    def test_13zc_of_the_backups_folder_only_what_sanguity_writes_is_its_own(self):
        """A backup and the work folders beside it are no document; anything else put in the backups folder, an export
        unzipped there and loaded among it, opens, before and after an update."""
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        name = backup.new_name()
        for root in (config.BACKUP_DIR, os.path.join(DATA, "kept-backups")):
            with mock.patch.object(config, "BACKUP_DIR", root):
                own = [os.path.join(root, *n.split("/")) for n in (
                    name, name + ".part", backup.SNAPSHOT + "a/a.txt", backup.CHECKING + "a/profiles/1/a.txt",
                    backup.OFFSITE_WORK + "a/a.txt")]
                fine = [os.path.join(root, "export", "a.txt"), os.path.join(root, "a.txt")]
                dbm.meta_set(db, prof.OUTSIDE, crypto.enc(json.dumps([[self.pid, p] for p in own + fine])))
                self.assertEqual([p for p in own + fine if prof.kept_document(db, self.pid, p)], fine, root)
        folder = os.path.join(config.BACKUP_DIR, "unzipped-13zc")
        shutil.copytree(FIXTURE, folder)
        self.addCleanup(shutil.rmtree, folder, True)
        pid = prof.create_profile(db, "Unzipped (fictional)")
        self.addCleanup(db.execute, "DELETE FROM profiles WHERE id=?", (pid,))
        prof.import_dataset(db, pid, folder)
        path = os.path.join(folder, "documents", "3", "report.pdf")
        self.assertEqual(prof.kept_document(db, pid, path), path)
        dbm.meta_set(db, prof.OUTSIDE, None)
        atrest.seal_everything(db, True)   # the first start after an update
        self.assertEqual(prof.kept_document(db, pid, path), path)

    def test_13zd_files_beside_the_secrets_are_no_document(self):
        """Beside the key, and in the receiver's folders, no file is a document. Directly in the data folder or beside the
        phone and watch files, a file is one only where its real type is one the app shows, its name begins with no dot and
        it isn't one of the install's named files."""
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        base, keys = os.path.join(TMP, "13zd"), os.path.dirname(config.KEY_FILE)
        os.makedirs(base, exist_ok=True)
        at = lambda *p: os.path.join(base, *p)
        data = lambda n: os.path.join(DATA, n)
        links = {data("key-13zd.pdf"): config.KEY_FILE, data("json-13zd.pdf"): at("some.json"),
                 os.path.join(keys, "link-13zd.pdf"): at("elsewhere.pdf")}
        for link, to in links.items():
            os.symlink(to, link)
            self.addCleanup(os.remove, link)
        own = [os.path.join(keys, "env"), os.path.join(keys, "a.pdf"), data("setup-code.txt"), data(".a.pdf"),
               data(".server-settings.json-ab12"), data("notes.json"), data("env"), at("k", "receiver-secrets.json"),
               at("k", "watch_secret"), at("w", "other.json"), at("w", "profiles", "2", "daily.json"), at("s", "a.pdf"),
               at("s", "deep", "er", "a.txt"), *links]
        fine = [data("a.pdf"), data("a.txt"), data("before-restore-a.pdf"), at("k", "a.pdf"), at("w", "A.PDF"),
                os.path.join(keys, "export", "a.txt"), at("k", "export", "env"), at("a.json"),
                os.path.join(DATA, "kept-folder", "a.txt")]
        dbm.meta_set(db, prof.OUTSIDE, crypto.enc(json.dumps([[self.pid, p] for p in own + fine])))
        where = {"WATCH_KEYS": at("k", "receiver-secrets.json"), "WATCH_FILE": at("w", "daily.json")}
        with mock.patch.multiple(config, WATCH_STORE=at("s"), **where):
            self.assertEqual([p for p in own + fine if prof.kept_document(db, self.pid, p)], fine)
        with mock.patch.multiple(config, WATCH_STORE="", **where):
            self.assertTrue(prof.kept_document(db, self.pid, at("s", "a.pdf")))
        with mock.patch.object(config, "KEY_FILE", data("data_key")):   # the key beside the data: the stricter rule
            self.assertEqual(prof.kept_document(db, self.pid, data("a.pdf")), "")

    def test_13zi_a_document_directly_in_the_data_folder_opens_through_an_update(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        paths = [os.path.join(DATA, n) for n in ("13zi.pdf", "13zi.txt")]
        for i, p in enumerate(paths):
            db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, 'txt')", (f"top-{i}", self.pid, crypto.enc(p)))
        self.addCleanup(db.execute, "DELETE FROM documents WHERE id LIKE 'top-%'")
        dbm.meta_set(db, prof.OUTSIDE, None)
        atrest.seal_everything(db, True)   # the first start after an update
        self.assertEqual([prof.kept_document(db, self.pid, p) for p in paths], paths)

    def test_13zj_a_settings_file_written_again_in_place_is_read_again(self):
        """The same size and the same modification time as before: the file's own change time still tells."""
        from server import server_settings as ss
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        with open(ss.path(), "rb") as f:
            was = f.read()

        def back():
            with open(ss.path(), "wb") as f:
                f.write(was)
        self.addCleanup(back)
        paths = [os.path.join(DATA, "own-tls", n) for n in ("aaaa.pem", "bbbb.pem")]
        dbm.meta_set(db, prof.OUTSIDE, crypto.enc(json.dumps([[self.pid, p] for p in paths])))

        def name(n):
            with open(ss.path(), "w") as f:
                json.dump({"good": {"HTTPS_CERT": "own-tls/" + n}}, f)
        name("aaaa.pem")
        st = os.stat(ss.path())
        self.assertEqual([bool(prof.kept_document(db, self.pid, p)) for p in paths], [False, True])
        time.sleep(0.05)
        name("bbbb.pem")
        os.utime(ss.path(), ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual([bool(prof.kept_document(db, self.pid, p)) for p in paths], [True, False])

    def test_13zk_the_receivers_staging_folders_and_a_records_parts(self):
        """The folders a restore stages the receiver's data in are wholly its own. A record in the data folder or beside
        the watch files may use the pictures and stylesheets there, but no dot or named file, and nothing beside the key."""
        base = os.path.join(TMP, "13zk")
        at = lambda *p: os.path.join(base, *p)
        where = {"WATCH_KEYS": at("k", "receiver-secrets.json"), "WATCH_FILE": at("w", "daily.json")}
        db = dbm.connect()
        self.addCleanup(db.close)
        with mock.patch.multiple(config, **where):
            staged = [at("k", n, "deep", "a.pdf") for n in ("restore", "restore.part", "restore.old")]
            fine = at("k", "restored", "a.pdf")
            self.assertEqual([p for p in staged + [fine] if prof.kept_document(db, self.pid, p, {(self.pid, p)})], [fine])
            page = os.path.join(DATA, "page.html")
            given = [os.path.join(DATA, n) for n in ("a.css", "a.webp", "a.bmp", "a.png")] + [at("w", "a.css"), at("k", "a.css")]
            refused = [os.path.join(DATA, ".a.css"), os.path.join(DATA, "setup-code.txt"),
                       os.path.join(os.path.dirname(config.KEY_FILE), "a.css"), at("k", "restore", "a.css")]
            self.assertEqual([p for p in given + refused if prof.gives_part(page, p)], given)

    def test_13ze_an_import_from_the_installs_own_place_stops_before_replacing(self):
        """Loading an export whose documents are in a place that is the install's own says so and changes nothing."""
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        folder = os.path.join(TMP, "13ze")
        shutil.copytree(FIXTURE, folder)
        pid = prof.create_profile(db, "Own place (fictional)")
        self.addCleanup(db.execute, "DELETE FROM profiles WHERE id=?", (pid,))
        prof.import_dataset(db, pid, FIXTURE)

        def now():
            return [tuple(r) for t in ("events", "documents", "imports")
                    for r in db.execute(f"SELECT id FROM {t} WHERE profile_id=? ORDER BY id", (pid,))] + [dbm.meta_get(db, prof.OUTSIDE)]
        before = now()
        with mock.patch.object(config, "WATCH_STORE", folder):
            with self.assertRaisesRegex(ValueError, "Sanguity's own files"):
                prof.import_dataset(db, pid, folder)
            with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(io.StringIO()):
                manage.run(["import", str(pid), folder, "--yes"])
        self.assertIn("Sanguity's own files", str(cm.exception.code))
        self.assertIn("Nothing was changed.", str(cm.exception.code))
        self.assertEqual(now(), before)

    def with_database(self, change, dest):
        """A backup as backup.create makes it but for change(path) made to its database, its seal made again."""
        made = backup.create(os.path.join(TMP, dest))

        def changed(name, data):
            if name != "sanguity.db":
                return data
            work = os.path.join(TMP, dest + ".db")
            with open(work, "wb") as f:
                f.write(data)
            change(work)
            return read(work)
        out = os.path.join(TMP, dest, "changed.tar.gz")
        rewrite(made, out, changed)
        return out

    @staticmethod
    def run_sql(path, *statements):
        con = sqlite3.connect(path)
        for s in statements:
            con.execute(*s if isinstance(s, tuple) else (s,))
        con.commit()
        con.close()

    def test_13zf_a_list_that_cant_be_read_is_set_aside_not_written_over(self):
        """An import and a restore keep a list of loaded folders that can't be read, beside what they write; once it can
        be read again, a start puts it back."""
        db = dbm.connect()
        self.addCleanup(db.close)
        aside = prof.OUTSIDE + "_unread"
        for k in (prof.OUTSIDE, aside):
            self.addCleanup(dbm.meta_set, db, k, dbm.meta_get(db, k))
        older = os.path.join(TMP, "13zf-older", "a.txt")
        with other_key():
            lost = crypto.enc(json.dumps([[self.pid, older]]))
        made = backup.create(os.path.join(TMP, "backups-13zf"))

        def today(c):
            c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (prof.OUTSIDE, lost))
        _, con = self.restore_into(os.path.join(TMP, "restored-13zf"), made, today=True, change=today)
        got = dict(con.execute("SELECT k, v FROM meta WHERE k IN (?, ?)", (prof.OUTSIDE, aside)))
        self.assertEqual(json.loads(crypto.dec(got[prof.OUTSIDE])), [])
        self.assertEqual(json.loads(got[aside])[-1], lost)
        # the key under the list gone, and one record of the backup's under it too: the list holds up no restore
        with other_key():
            body = crypto.enc("made with a key since gone")
        one = self.with_database(lambda p: self.run_sql(
            p, ("UPDATE events SET body=? WHERE id=(SELECT MIN(id) FROM events)", (body,))), "backups-13zf-one")

        def both(c):
            today(c)
            c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (aside, json.dumps(["earlier"])))
        said, con = self.restore_into(os.path.join(TMP, "restored-13zf-one"), one, today=True, change=both)
        self.assertIn("Restored.", said)
        self.assertEqual(json.loads(con.execute("SELECT v FROM meta WHERE k=?", (aside,)).fetchone()[0]), ["earlier", lost])
        dbm.meta_set(db, prof.OUTSIDE, lost)
        dbm.meta_set(db, aside, None)
        pid = prof.create_profile(db, "Set aside (fictional)")
        self.addCleanup(db.execute, "DELETE FROM profiles WHERE id=?", (pid,))
        prof.import_dataset(db, pid, FIXTURE)
        self.assertEqual(json.loads(dbm.meta_get(db, aside)), [lost])
        readable = crypto.enc(json.dumps([[self.pid, older]]))   # as if its key were put back
        dbm.meta_set(db, aside, json.dumps([readable, lost]))
        atrest.seal_everything(db, True)
        self.assertIn((self.pid, older), prof.outside_documents(db))
        self.assertIn(pid, {p for p, _ in prof.outside_documents(db)})
        self.assertEqual(json.loads(dbm.meta_get(db, aside)), [lost])
        with other_key():
            now = crypto.enc("[]")
        dbm.meta_set(db, prof.OUTSIDE, now)   # the list itself unreadable as one set aside comes back
        dbm.meta_set(db, aside, json.dumps([readable]))
        atrest.seal_everything(db, True)
        self.assertEqual(json.loads(dbm.meta_get(db, aside)), [now])

    def test_13zg_a_picture_beside_a_loaded_record_is_asked_the_same(self):
        """A picture an HTML record from a loaded folder links to is given unless it's the install's own; a hard link to
        the database is no document and no picture."""
        from server import export
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        folder = os.path.join(TMP, "13zg")
        os.makedirs(os.path.join(folder, "store"))
        page = os.path.join(folder, "page.html")
        with open(page, "w") as f:
            f.write('<img src="ok.png"><img src="store/other.png"><img src="db.png">')
        for n in ("ok.png", "store/other.png"):
            with open(os.path.join(folder, n), "wb") as f:
                f.write(b"fictional picture")
        os.link(config.DB_PATH, os.path.join(folder, "db.png"))
        self.addCleanup(os.remove, os.path.join(folder, "db.png"))
        dbm.meta_set(db, prof.OUTSIDE, crypto.enc(json.dumps([[self.pid, page], [self.pid, os.path.join(folder, "db.png")]])))
        db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('page-13zg', ?, ?, 'html')", (self.pid, crypto.enc(page)))
        self.addCleanup(db.execute, "DELETE FROM documents WHERE id='page-13zg'")
        c = client()
        self.assertEqual(c.post("/api/login", json={"username": "robin", "password": PW["robin"]}, headers=H).status_code, 200)
        with mock.patch.object(config, "WATCH_STORE", os.path.join(folder, "store")):
            url = f"/api/profiles/{self.pid}/documents/page-13zg/"
            self.assertEqual([c.get(url + n).status_code for n in ("ok.png", "store/other.png", "db.png")], [200, 404, 404])
            self.assertEqual(export._parts(page), ["ok.png"])
            self.assertEqual(prof.kept_document(db, self.pid, os.path.join(folder, "db.png")), "")

    def test_13zh_an_odd_settings_file_and_the_certificate_and_key(self):
        """The certificate and key a settings file names are no document; a settings file nested too deep, or one naming
        a file that can't be a path, stops no document from opening."""
        from server import server_settings as ss
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(dbm.meta_set, db, prof.OUTSIDE, dbm.meta_get(db, prof.OUTSIDE))
        with open(ss.path(), "rb") as f:
            was = f.read()

        def back():
            with open(ss.path(), "wb") as f:
                f.write(was)
        self.addCleanup(back)
        named = [os.path.join(DATA, "own-tls", n) for n in ("cert.pem", "key.pem", "next.pem")]
        fine = os.path.join(DATA, "own-tls", "a.txt")
        dbm.meta_set(db, prof.OUTSIDE, crypto.enc(json.dumps([[self.pid, p] for p in named + [fine]])))
        with open(ss.path(), "w") as f:
            json.dump({"good": {"HTTPS_CERT": "own-tls/cert.pem", "HTTPS_KEY": "own-tls/key.pem"},
                       "pending": {"HTTPS_CERT": "\ud800", "HTTPS_KEY": "own-tls/next.pem"}}, f)
        self.assertEqual([p for p in named + [fine] if prof.kept_document(db, self.pid, p)], [fine])
        with open(ss.path(), "w") as f:
            f.write("[" * 100_000 + "]" * 100_000)
        self.assertIn("can't be read", ss.read_doc()[1])
        self.assertEqual(prof.kept_document(db, self.pid, fine), fine)

    def test_17j_a_settings_file_nested_too_deep_is_left_out_of_a_restore(self):
        """A backup's server settings file that can't be read is not put in place; the restore goes on and says so, and
        so does a check."""
        made = backup.create(os.path.join(TMP, "backups-17j"))
        deep = b"[" * 100_000 + b"]" * 100_000
        out = os.path.join(TMP, "backups-17j", "changed.tar.gz")
        rewrite(made, out, lambda name, data: deep if name == "server/server-settings.json" else data)
        self.assertIn("server-settings.json", " ".join(backup.check(out)["notes"]))
        folder = os.path.join(TMP, "restored-17j")
        said, _ = self.restore_into(folder, out)
        self.assertIn("Couldn't be put back, as it can't be read: server-settings.json.", said)
        self.assertNotIn("Restore them by hand", said)
        self.assertFalse(os.path.exists(os.path.join(folder, "server-settings.json")))
        self.assertFalse(os.path.exists(os.path.join(folder, backup.UNDER_WAY)))
        broken = os.path.join(TMP, "backups-17j", "broken.tar.gz")
        rewrite(made, broken, lambda name, data: b'{"good": cut off' if name == "server/server-settings.json" else data)
        self.assertIn("server-settings.json", " ".join(backup.check(broken)["notes"]))
        folder = os.path.join(TMP, "restored-17j-broken")
        said, _ = self.restore_into(folder, broken)
        self.assertIn("Couldn't be put back, as it can't be read: server-settings.json.", said)
        self.assertFalse(os.path.exists(os.path.join(folder, "server-settings.json")))

    def test_17k_a_list_of_deleted_slots_that_cant_be_read_is_set_aside(self):
        """Deleting a profile keeps a list of the receiver's deleted slots that can't be read, and starts a new one."""
        from server import watch_keys
        db = dbm.connect()
        self.addCleanup(db.close)
        aside = watch_keys.DELETED + "_unread"
        for k in (watch_keys.DELETED, aside, watch_keys.RETIRED):
            self.addCleanup(dbm.meta_set, db, k, dbm.meta_get(db, k))
        pid = prof.create_profile(db, "Slot (fictional)")
        self.addCleanup(db.execute, "DELETE FROM profiles WHERE id=?", (pid,))
        dbm.meta_set(db, aside, None)
        dbm.meta_set(db, watch_keys.DELETED, '{"7": cut off')
        slot = watch_keys.forget(db, pid)
        self.assertEqual(json.loads(dbm.meta_get(db, aside)), ['{"7": cut off'])
        self.assertEqual(list(watch_keys.deleted(db)), [slot])
        deep = "[" * 100_000
        dbm.meta_set(db, watch_keys.DELETED, deep)   # nested too deep: set aside the same way
        dbm.meta_set(db, aside, None)
        watch_keys.forget(db, pid)
        self.assertEqual(json.loads(dbm.meta_get(db, aside)), [deep])

    def test_17h_going_back_from_a_stuck_run_says_what_is_undone(self):
        """Going back from an update that ended as stuck: before the yes, when it ended, and that accounts and access
        changed since are undone. Nothing of that for a run still under way."""
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(db.execute, "DELETE FROM update_runs WHERE run='stuck-17h'")
        dest = os.path.join(TMP, "backups-17h")
        name = backup.new_name(dest)
        db.execute("INSERT INTO update_runs(run, from_version, to_version, state, backup, created_name, created) "
                   "VALUES('stuck-17h', '0.1.0', '0.2.0', 'applying', ?, 'ada', ?)", (name, dbm.now()))
        path = backup.create(dest, name=name)

        def asked():
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(sys.stdin, "isatty", return_value=True), \
                    mock.patch("builtins.input", return_value="no"), self.assertRaises(SystemExit):
                manage.run(["restore", path, "--rollback"])
            return out.getvalue()
        self.assertNotIn("stuck", asked())
        ended = time.mktime((2026, 3, 4, 5, 6, 0, 0, 0, -1))
        db.execute("UPDATE update_runs SET state='stuck', finished=? WHERE run='stuck-17h'", (int(ended),))
        self.assertIn("This update ended as stuck on 2026-03-04 05:06. Accounts and access changed since then are undone: "
                      "they go back to how the backup has them.", asked())

    def test_13zl_a_check_works_in_a_folder_of_its_own(self):
        """Check a backup restores into a folder it makes itself, readable by the app's user only, and uses and removes
        only what it made there."""
        folder, here = self.elsewhere("check-folder")
        with here:
            dbm.init()
            db = dbm.connect()
            try:
                pid = prof.create_profile(db, "Made up (fictional)")
            finally:
                db.close()
            self.put(os.path.join(prof.profile_dir(pid), "uploads", "4", "visit.pdf"), b"a fictional visit note")
            backups = os.path.join(TMP, "check-folder-backups")
            path = backup.create(backups)
            outside = os.path.join(TMP, "check-folder-outside")
            os.makedirs(os.path.join(outside, "folder"))
            kept = os.path.join(outside, "kept")
            with open(kept, "wb") as f:
                f.write(b"another file")

            def copies():
                return [os.path.join(backups, n) for n in os.listdir(backups) if n.startswith(backup.CHECKING)]

            def check(at, do):
                """A check, do(its folder) run the first time it says stage at."""
                done = []

                def say(stage, d, t):
                    if stage == at and not done:
                        done.append(do(copies()[0]))
                got = backup.check(path, say)
                self.assertTrue(done, at)
                return got

            modes = []

            def look(work):
                for root, dirs, names in os.walk(work):
                    modes.extend((os.path.isdir(p), stat.S_IMODE(os.stat(p).st_mode))
                                 for p in [root, *(os.path.join(root, n) for n in names)])
            got = check("database", look)
            self.assertTrue(got["ok"], got["problems"])
            self.assertEqual(set(modes), {(True, 0o700), (False, 0o600)})
            self.assertEqual(copies(), [])

            for name, plant in (("sanguity.db", lambda at: os.symlink(kept, at)),
                                ("sanguity.db", lambda at: os.link(kept, at)),
                                ("profiles", lambda at: os.symlink(os.path.join(outside, "folder"), at))):
                with self.subTest(at=name):
                    got = check("restoring", lambda work: plant(os.path.join(work, name)))
                    with open(kept, "rb") as f:
                        self.assertEqual(f.read(), b"another file", "as it was")
                    self.assertEqual(os.listdir(os.path.join(outside, "folder")), [], "as it was")
                    self.assertFalse(got["ok"], got["problems"])
                    self.assertTrue(got["problems"][0].startswith("The backup couldn't be restored into a temporary folder: "), got["problems"])
                    work, = copies()
                    self.assertEqual(os.listdir(work), [name], "only what the check made is removed")
                    shutil.rmtree(work)

            def stranger(work):
                with open(os.path.join(work, "not-the-checks"), "wb") as f:
                    f.write(b"another file")
            got = check("database", stranger)
            self.assertTrue(got["ok"], got)
            self.assertEqual([os.listdir(w) for w in copies()], [["not-the-checks"]], "only what the check made is removed")
            work, = copies()
            shutil.rmtree(work)

            taken = os.path.join(backups, backup.CHECKING + "0" * 16)
            for plant in (lambda: os.symlink(os.path.join(outside, "folder"), taken), lambda: shutil.copy(kept, taken)):
                plant()
                with mock.patch.object(backup.secrets, "token_hex", return_value="0" * 16):
                    got = backup.check(path)
                self.assertFalse(got["ok"], got)
                self.assertTrue(got["problems"][0].startswith("The backup couldn't be restored into a temporary folder: "), got)
                self.assertTrue(os.path.lexists(taken))
                self.assertEqual(os.listdir(os.path.join(outside, "folder")), [])
                os.remove(taken)

            os.chmod(backups, 0o500)
            try:
                with self.assertRaises(PermissionError):
                    backup.check(path)
            finally:
                os.chmod(backups, 0o700)

    def test_13zm_a_check_reads_only_the_copy_it_made(self):
        """Check a backup goes on only in an empty folder of its own, reads the very database it wrote, read only, and
        says of an archive that names a file twice that it can't read it. Nothing is left open."""
        folder, here = self.elsewhere("check-copy")
        with here:
            dbm.init()
            db = dbm.connect()
            try:
                pid = prof.create_profile(db, "Made up (fictional)")
            finally:
                db.close()
            self.put(os.path.join(prof.profile_dir(pid), "uploads", "4", "visit.pdf"), b"a fictional visit note")
            backups = os.path.join(TMP, "check-copy-backups")
            path = backup.create(backups)
            real_mkdir, real_fstat, real_open, real_listdir = os.mkdir, os.fstat, backup._open_backup, os.listdir
            restored = "The backup couldn't be restored into a temporary folder: "
            other = restored + "the copy's database isn't the one this check made"

            def copies():
                return [os.path.join(backups, n) for n in real_listdir(backups) if n.startswith(backup.CHECKING)]

            def clear():
                for work in copies():
                    shutil.rmtree(work)

            def open_now():
                return len(real_listdir("/proc/self/fd"))

            def swap(work):
                """Another file, with the same bytes, at the copy's database's name."""
                path = os.path.join(work, "sanguity.db")
                shutil.copy(path, path + ".other")
                os.replace(path, os.path.join(TMP, "check-copy-held"))
                os.replace(path + ".other", path)

            with self.subTest("a folder with something in it"):
                def filled(name, *a, **k):
                    real_mkdir(name, *a, **k)
                    if name.startswith(backup.CHECKING):
                        with open(os.path.join(backups, name, "another"), "wb") as f:
                            f.write(b"another file")
                was = open_now()
                with mock.patch.object(backup.os, "mkdir", filled):
                    got = backup.check(path)
                self.assertEqual([real_listdir(w) for w in copies()], [["another"]], got["problems"])
                self.assertTrue(got["problems"][0].startswith(restored), got["problems"])
                self.assertEqual(open_now(), was)
                shutil.rmtree(copies()[0])

            with self.subTest("a folder with another owner than the file made in it"):
                clear()
                def owned(fd):
                    st = real_fstat(fd)
                    if not stat.S_ISDIR(st.st_mode):
                        return st
                    return os.stat_result((*st[:4], st.st_uid + 1, *st[5:10]))
                was = open_now()
                with mock.patch.object(backup.os, "fstat", owned):
                    got = backup.check(path)
                self.assertFalse(got["ok"])
                self.assertTrue(got["problems"][0].startswith(restored), got["problems"])
                self.assertEqual([real_listdir(w) for w in copies()], [[]], "the folder stays, without the check's file")
                self.assertEqual(open_now(), was)
                shutil.rmtree(copies()[0])

            with self.subTest("another database once it's written"):
                clear()
                def say(stage, d, t):
                    if stage == "database" and not d:
                        swap(copies()[0])
                got = backup.check(path, say)
                self.assertEqual(got["problems"], [other])

            opened = []

            def while_opening(back):
                def open_backup(at, *a, **k):
                    opened.append(at)
                    work, = copies()
                    swap(work)
                    con = real_open(at, *a, **k)
                    if back:
                        os.replace(os.path.join(TMP, "check-copy-held"), os.path.join(work, "sanguity.db"))
                    return con
                return open_backup

            with self.subTest("another database only while SQLite opens it"):
                clear()
                was = open_now()
                with mock.patch.object(backup, "_open_backup", while_opening(True)):   # weakened: calls the real open, with a file moved around it
                    got = backup.check(path)
                self.assertEqual(got["problems"], [other])
                self.assertTrue(opened[-1].startswith("file:///") and opened[-1].endswith("?mode=ro&immutable=1"), opened)
                self.assertEqual((copies(), open_now()), ([], was))

            with self.subTest("without /proc: compared again after the open"):
                clear()
                def no_proc(p="."):
                    if p == "/proc/self/fd":
                        raise PermissionError(errno.EACCES, "refused")
                    return real_listdir(p)
                with mock.patch.object(backup.os, "listdir", no_proc):
                    self.assertTrue(backup.check(path)["ok"])
                    with mock.patch.object(backup, "_open_backup", while_opening(False)):   # weakened: calls the real open, with a file moved around it
                        got = backup.check(path)
                self.assertEqual(got["problems"], [other])
                for w in copies():
                    shutil.rmtree(w)

            with self.subTest("a file named twice"):
                clear()
                twice = os.path.join(backups, "twice.tar.gz")
                with tarfile.open(path, "r:gz") as tar, tarfile.open(twice, "w:gz") as out:
                    for m in tar.getmembers():
                        for _ in range(2 if m.name.endswith("visit.pdf") else 1):
                            out.addfile(m, tar.extractfile(m))
                got = backup.check(twice)
                self.assertEqual(len(got["problems"]), 1, got["problems"])
                self.assertTrue(got["problems"][0].startswith(f"Can't read {twice}: "), got["problems"])
                self.assertEqual(copies(), [])

    def test_13d_a_restore_with_the_wrong_key_refuses_before_replacing_anything(self):   # #1215.1
        """A backup with only typed-in records (no sealed member to try the key on) made with another key: the restore
        refuses, in words, and the data folder is as it was, byte for byte."""
        out = os.path.join(TMP, "made-1215")   # apart from the backups folder: the schedule's state stays as it was
        src = backup.create(out)
        with tarfile.open(src, "r:gz") as tar:
            items = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        manifest = json.loads(items["manifest.json"])
        manifest["files"] = {"sanguity.db": hashlib.sha256(items["sanguity.db"]).hexdigest()}
        manifest["counts"] = None
        bare = os.path.join(TMP, "bare-1215.tar.gz")
        with tarfile.open(bare, "w:gz") as tar:
            for name, data in (("sanguity.db", items["sanguity.db"]), ("manifest.json", json.dumps(resealed(manifest)).encode())):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        folder = os.path.join(TMP, "wrong-key-1215")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        self.addCleanup(shutil.rmtree, out, True)
        self.addCleanup(lambda: os.path.exists(bare) and os.remove(bare))
        shutil.copy(os.path.join(DATA, "sanguity.db"), os.path.join(folder, "sanguity.db"))
        os.makedirs(os.path.join(folder, "profiles", "1"))
        with open(os.path.join(folder, "profiles", "1", "kept"), "wb") as f:
            f.write(b"fictional")

        def tree():
            out = {}
            for root, dirs, names in os.walk(folder):
                for n in names:
                    p = os.path.join(root, n)
                    out[os.path.relpath(p, folder)] = read(p)
                for d in dirs:
                    out[os.path.relpath(os.path.join(root, d), folder) + "/"] = None
            return out
        before = tree()
        with mock.patch.object(backup, "_app_is_running", return_value=False), \
                mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")), other_key():
            with self.assertRaises(backup.BackupError) as e:
                backup.restore(bare)
        self.assertIn("can't be read with this install's encryption key", str(e.exception))
        self.assertEqual(tree(), before, "a refused restore changed the data folder")

    def altered(self, name, change, seal="keep"):
        """A copy of a fresh backup with change(items) made to its files and the manifest's checksums written again, as a
        change made without the key would leave it: the seal is kept as it was ("keep"), left out
        (None: a backup from before backups were sealed), or made again with the key ("again")."""
        src = backup.create(os.path.join(TMP, "made-seal"))
        self.addCleanup(os.remove, src)
        with tarfile.open(src, "r:gz") as tar:
            items = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        manifest = json.loads(items.pop("manifest.json"))
        change(items)
        manifest["files"] = {n: hashlib.sha256(b).hexdigest() for n, b in items.items()}
        if seal is None:
            manifest.pop("seal", None)
        elif seal == "again":
            resealed(manifest)
        path = os.path.join(TMP, name)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        with tarfile.open(path, "w:gz") as tar:
            for n, data in {**items, "manifest.json": json.dumps(manifest).encode()}.items():
                info = tarfile.TarInfo(n)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return path

    @contextlib.contextmanager
    def new_machine(self, folder):
        """The data folder of an install that isn't running, as a restore on a new machine finds it."""
        with mock.patch.object(backup, "_app_is_running", return_value=False):   # weakened: this process is the app, and holds its lock
            with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
                yield

    def test_13d2_a_backup_changed_without_the_key_is_refused(self):
        """A new backup's manifest carries a seal made with the data key. One whose files were changed and checksums
        written again has no matching seal: Check and a restore refuse it, in words, and the data folder is as it was."""
        def rename_profile(items):
            p = os.path.join(TMP, "seal-edit.db")
            with open(p, "wb") as f:
                f.write(items["sanguity.db"])
            con = sqlite3.connect(p)
            con.execute("UPDATE profiles SET name='Renamed after the backup (fictional)'")
            con.commit()
            con.close()
            with open(p, "rb") as f:
                items["sanguity.db"] = f.read()
            os.remove(p)
        path = self.altered("changed-seal.tar.gz", rename_profile)
        self.assertEqual(backup.verify(path)["schema"], len(dbm.SCHEMA), "the checksums alone pass")
        got = backup.check(path)
        self.assertFalse(got["ok"])
        self.assertIn("doesn't match its seal", " ".join(got["problems"]))
        folder = os.path.join(TMP, "changed-seal-data")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        with self.new_machine(folder):
            with self.assertRaises(backup.BackupError) as e:
                backup.restore(path, unsealed=True)
        self.assertIn("doesn't match its seal", str(e.exception))
        self.assertEqual(os.listdir(folder), [], "nothing was put in the data folder")

    def test_13d7_a_backup_that_isnt_as_one_is_made_is_refused_in_words(self):
        """A manifest of another shape, or an unsealed backup whose database is empty, isn't one, or isn't the version its
        manifest says: verify, check and restore say so and nothing is replaced (a traceback, or an empty install)."""
        src = backup.create(os.path.join(TMP, "made-shape"))
        with tarfile.open(src, "r:gz") as tar:
            items = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        good = json.loads(items.pop("manifest.json"))
        good.pop("seal")

        def packed(manifest, **files):
            path = os.path.join(TMP, "shaped.tar.gz")
            with tarfile.open(path, "w:gz") as tar:
                for n, data in {**items, **files, "manifest.json": manifest}.items():
                    info = tarfile.TarInfo(n)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
            return path

        def said(path, *cmd):
            with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as cm:
                manage.run([cmd[0], path, *cmd[1:]])
            return out.getvalue() + str(cm.exception.code)
        odd = [b"[]", b"[" * 200000, b"7"]
        for k, v in (("files", list(good["files"])), ("files", {**good["files"], "sanguity.db": 5}), ("schema", "x"), ("schema", True),
                     ("schema", None), ("created", 5), ("times", []), ("watch", [1]), ("watch", {"": {"uploads": "3"}}), ("counts", 7)):
            odd.append(json.dumps({**good, k: v}).encode())
        folder = os.path.join(TMP, "shape-new")
        os.makedirs(folder)
        with self.new_machine(folder):
            for manifest in odd:
                path = packed(manifest)
                for cmd in (("verify",), ("check",), ("restore", "--yes", "--unsealed")):
                    self.assertIn("isn't one Sanguity writes", said(path, *cmd), (manifest[:60], cmd))
            path = packed(json.dumps({k: v for k, v in good.items() if k != "created"}).encode())
            with contextlib.redirect_stdout(io.StringIO()) as out:
                manage.run(["verify", path])
            self.assertIn("backup from an unknown date", out.getvalue())
            for db, words in ((b"", "isn't the version its manifest says"), (b"nope" * 500, "can't be read")):
                files = {**good["files"], "sanguity.db": hashlib.sha256(db).hexdigest()}
                path = packed(json.dumps({**good, "files": files}).encode(), **{"sanguity.db": db})
                got = said(path, "restore", "--yes", "--unsealed")
                self.assertIn(f"The backup's database {words}", got)
                self.assertIn("nothing was changed", got)
                self.assertEqual(set(os.listdir(folder)) - {"app.lock"}, set())

    def test_13d3_a_backup_without_a_seal_needs_a_yes(self):
        """A backup made before backups were sealed still checks and restores: Check says it can't tell whether it was
        changed, a restore refuses without the yes, takes it with it (backup.restore(unsealed=True), --unsealed), and
        the command line asks for it, apart from --yes."""
        sealed_from = mock.patch.object(backup, "SEALED_AFTER", len(dbm.SCHEMA))   # weakened: the schema of this backup is one of a version that didn't seal
        sealed_from.start()
        self.addCleanup(sealed_from.stop)
        path = self.altered("unsealed.tar.gz", lambda items: None, seal=None)
        got = backup.check(path)
        self.assertTrue(got["ok"], got["problems"])
        self.assertTrue(got["unsealed"])
        self.assertIn("no telling whether it was changed", " ".join(got["notes"]))
        folder = os.path.join(TMP, "unsealed-data")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        with self.new_machine(folder):
            with self.assertRaises(backup.Unsealed):
                backup.restore(path)
            with self.assertRaises(SystemExit) as e:   # --yes answers the restore's question, not this one
                manage.run(["restore", path, "--yes"])
            self.assertIn("Nothing changed", str(e.exception))
            self.assertEqual(os.listdir(folder), [], "nothing was put in the data folder")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                manage.run(["restore", path, "--yes", "--unsealed"])
        self.assertIn("no telling whether it was changed", out.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(folder, "sanguity.db")))

    def test_13d4_a_rollback_takes_only_a_sealed_backup(self):
        """The backup a one-click update makes is made by a version that seals, so going back from an update takes none
        without a seal: refused in words, in the library and on the command line, and nothing is touched; the same
        backup, restored by hand, still asks for the yes."""
        path = self.altered("unsealed-rollback.tar.gz", lambda items: None, seal=None)
        run = mock.patch.object(backup, "_rollback_run", return_value=7)   # weakened: the update's own record of its run, tested by itself
        folder = os.path.join(TMP, "rb-data")
        with self.new_machine(folder), run:
            os.makedirs(folder)
            self.addCleanup(shutil.rmtree, folder, True)
            with self.assertRaises(backup.Unsealed) as e:
                backup.restore(path, rollback=True, unsealed=True)
            self.assertIn("takes only a sealed backup", str(e.exception))
            self.assertIn("restore it by hand", str(e.exception))
            with self.assertRaises(SystemExit) as e:
                manage.run(["restore", "--rollback", path, "--yes"])
            self.assertIn("takes only a sealed backup", str(e.exception))
            self.assertIn("Nothing changed", str(e.exception))
            self.assertEqual(os.listdir(folder), [], "nothing was put in the data folder")

    def test_13d4b_a_backup_without_a_seal_from_a_version_that_seals_is_not_good(self):
        """0.3.7 (schema 63) is the last version that made backups without a seal. A backup of a later schema without one
        was made while the key couldn't be read, by a development copy, or changed: Check says it isn't good (the
        scheduled check and the check before an update with it), and a restore says so before it asks for the yes."""
        path = self.altered("sanguity-backup-20260101-000000.tar.gz", lambda items: None, seal=None)
        self.assertGreater(backup.verify(path)["schema"], backup.SEALED_AFTER)
        got = backup.check(path)
        self.assertFalse(got["ok"], got)
        self.assertIn("seals every backup it makes", " ".join(got["problems"]))
        self.assertIn("Make a new backup", " ".join(got["problems"]))
        folder = os.path.join(TMP, "unsealed-now-data")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        with self.new_machine(folder):
            with self.assertRaises(backup.Unsealed) as e:
                backup.restore(path)
            self.assertIn("seals every backup it makes", str(e.exception))
            out = io.StringIO()
            with self.assertRaises(SystemExit), contextlib.redirect_stdout(out):
                manage.run(["restore", path, "--yes"])
            self.assertIn("seals every backup it makes", out.getvalue(), "said before the yes is asked for")
            self.assertEqual(os.listdir(folder), [])
        db = dbm.connect()   # the check made of it for an update, or on a schedule: not ok, with the words
        try:
            rid = backup_jobs.submit(db, "check", name=os.path.basename(path), origin="update")
            with mock.patch.object(config, "BACKUP_DIR", os.path.dirname(path)):   # weakened: the folder this backup was made in
                backup_jobs.run(rid)
            for _ in range(100):   # (the app's own worker may have taken it first)
                row = db.execute("SELECT state, ok, message FROM backup_runs WHERE id=?", (rid,)).fetchone()
                if row["state"] not in ("queued", "running"):
                    break
                time.sleep(0.1)
        finally:
            db.close()
        self.assertEqual((row["state"], row["ok"]), ("done", 0))
        self.assertIn("seals every backup it makes", row["message"])
        # one a version before sealing made is still only a note
        with mock.patch.object(backup, "SEALED_AFTER", len(dbm.SCHEMA)):   # weakened: the schema of this backup is one of a version that didn't seal
            old = backup.check(path)
        self.assertTrue(old["ok"], old["problems"])
        self.assertTrue(old["unsealed"])

    def test_13d5_a_restore_refuses_what_a_fresh_database_hasnt(self):
        """An object in the backup's database that the schema never makes (a table here), even in a backup sealed with
        the key, is refused by name before anything is replaced."""
        def add_table(items):
            p = os.path.join(TMP, "seal-edit2.db")
            with open(p, "wb") as f:
                f.write(items["sanguity.db"])
            con = sqlite3.connect(p)
            con.execute("CREATE TABLE planted(note TEXT)")
            con.commit()
            con.close()
            with open(p, "rb") as f:
                items["sanguity.db"] = f.read()
            os.remove(p)
        path = self.altered("planted.tar.gz", add_table, seal="again")
        folder = os.path.join(TMP, "planted-data")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        with self.new_machine(folder):
            with self.assertRaises(backup.BackupError) as e:
                backup.restore(path)
        self.assertIn("table planted", str(e.exception))
        self.assertEqual(os.listdir(folder), [])
        self.assertIn("table planted", " ".join(backup.check(path)["problems"]))

    def test_13d5a_one_of_the_apps_own_names_with_other_words_is_refused_too(self):
        """A trigger or a view with the name the schema gives one, but another body, is no more the app's than one with a
        name it never made; the same words with other spacing or quotes are."""
        fresh = sqlite3.connect(":memory:")
        self.addCleanup(fresh.close)
        for sql in dbm.SCHEMA:
            fresh.executescript(sql)
        name, text = fresh.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchone()
        def changed(items, sql):
            p = os.path.join(TMP, "seal-edit3.db")
            with open(p, "wb") as f:
                f.write(items["sanguity.db"])
            con = sqlite3.connect(p)
            con.execute(f"DROP TRIGGER {name}")
            con.execute(sql)
            con.commit()
            con.close()
            with open(p, "rb") as f:
                items["sanguity.db"] = f.read()
            os.remove(p)
        other = text.replace("BEGIN", "BEGIN SELECT 1;", 1)
        self.assertNotEqual(other, text)
        path = self.altered("another-body.tar.gz", lambda items: changed(items, other), seal="again")
        self.assertIn(f"trigger {name}", " ".join(backup.check(path)["problems"]))
        spaced = self.altered("same-words.tar.gz", lambda items: changed(items, text.replace(" ", "  ")), seal="again")
        self.assertTrue(backup.check(spaced)["ok"], backup.check(spaced)["problems"])

    def test_13d5e_a_backup_that_lacks_an_index_is_still_restored(self):
        """One that's missing changes no answer: only a phone's restore asks for each of the schema's."""
        def drop(items):
            p = os.path.join(TMP, "seal-edit4.db")
            with open(p, "wb") as f:
                f.write(items["sanguity.db"])
            con = sqlite3.connect(p)
            con.execute("DROP INDEX passkeys_user")
            con.commit()
            self.assertEqual(backup.foreign_objects(con, con.execute("PRAGMA user_version").fetchone()[0]), [])
            con.close()
            with open(p, "rb") as f:
                items["sanguity.db"] = f.read()
            os.remove(p)
        path = self.altered("no-index.tar.gz", drop, seal="again")
        self.assertTrue(backup.check(path)["ok"], backup.check(path)["problems"])
        folder = os.path.join(TMP, "no-index-data")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        with self.new_machine(folder):
            backup.restore(path)
        with contextlib.closing(sqlite3.connect(os.path.join(folder, "sanguity.db"))) as con:
            self.assertGreater(con.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], 0)

    def test_13d5c_a_backup_exchanged_after_the_checks_is_not_restored(self):
        """The archive is read again after the checks: a different file put in its place then is refused, because what is
        taken out of it is compared with the checksums of the manifest that was checked."""
        path = self.altered("checked.tar.gz", lambda items: None, seal="again")
        other = self.altered("exchanged.tar.gz", lambda items: items.update({"sanguity.db": items["sanguity.db"] + b"x"}), seal="again")
        folder = os.path.join(TMP, "exchanged-data")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        real = backup._check_key

        def then(archive):   # weakened: the file is replaced once the checks have read it
            real(archive)
            shutil.copyfile(other, archive)
        swap = mock.patch.object(backup, "_check_key", then)   # weakened: the real check runs, then the file is replaced (then)
        with self.new_machine(folder), swap, self.assertRaises(backup.BackupError) as e:
            backup.restore(path)
        self.assertIn("changed while the backup was being restored", str(e.exception))
        self.assertEqual(os.listdir(folder), [], "nothing was put in the data folder")

    def test_13d5d_a_refused_restore_leaves_every_file_of_the_data_folder_as_it_was(self):
        """What is taken out of the archive after the checks goes to a fresh name first: a file the checked manifest
        doesn't list, or whose bytes don't match, takes no name in the data folder, so today's file of that name stays."""
        path = self.altered("checked-2.tar.gz", lambda items: None, seal="again")
        extra = lambda items: items.update({"server-settings.json": b"fictional settings of the backup", "profiles/9/note.bin": b"x"})
        swaps = {"a file the manifest doesn't list": self.altered("exchanged-2.tar.gz", extra, seal="again"),
                 "a database that doesn't match": self.altered("exchanged-3.tar.gz", lambda items: items.update(
                     {"sanguity.db": items["sanguity.db"] + b"x"}), seal="again")}
        real = backup._check_key

        def whole(folder):   # every file under it, with its bytes
            return {os.path.relpath(os.path.join(d, n), folder): open(os.path.join(d, n), "rb").read()
                    for d, _, names in os.walk(folder) for n in names}
        for what, other in swaps.items():
            folder = os.path.join(TMP, "refused-data")
            shutil.rmtree(folder, True)
            os.makedirs(os.path.join(folder, "profiles", "1"))
            self.addCleanup(shutil.rmtree, folder, True)
            for rel, data in (("server-settings.json", b"today's settings"), ("profiles/1/note.bin", b"today's note")):
                with open(os.path.join(folder, rel), "wb") as f:
                    f.write(data)
            before = whole(folder)
            checked = os.path.join(TMP, "checked-copy.tar.gz")
            shutil.copyfile(path, checked)   # (it is the one replaced)
            self.addCleanup(lambda: os.path.exists(checked) and os.remove(checked))

            def then(archive, other=other):   # weakened: the file is replaced once the checks have read it
                real(archive)
                shutil.copyfile(other, archive)
            swap = mock.patch.object(backup, "_check_key", then)   # weakened: the real check runs, then the file is replaced (then)
            with self.new_machine(folder), swap, self.assertRaises(backup.BackupError) as e:
                backup.restore(checked)
            self.assertRegex(str(e.exception), "changed while the backup was being restored|Nothing was changed", what)
            self.assertEqual(whole(folder), before, what)

    def test_13d4c_the_question_before_a_restore_doesnt_say_to_make_a_new_backup_but_check_does(self):
        path = self.altered("sanguity-backup-20260102-000000.tar.gz", lambda items: None, seal=None)
        self.assertIn("Make a new backup", " ".join(backup.check(path)["problems"]))
        self.assertNotIn("Make a new backup", backup.unsealed_words(backup.verify(path)))
        folder = os.path.join(TMP, "unsealed-now-data-2")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        with self.new_machine(folder), self.assertRaises(backup.Unsealed) as e:
            backup.restore(path)
        self.assertNotIn("Make a new backup", str(e.exception))

    def test_13d5b_sqlites_own_statistics_are_no_foreign_object(self):
        """A database someone ran ANALYZE on has SQLite's own statistics table, which nothing of the schema makes."""
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        for sql in dbm.SCHEMA:
            con.executescript(sql)
        con.execute("INSERT INTO meta(k, v) VALUES('x', 'y')")
        con.execute("ANALYZE")
        self.assertIn(("sqlite_stat1",), con.execute("SELECT name FROM sqlite_master").fetchall())
        self.assertEqual(backup.foreign_objects(con, len(dbm.SCHEMA)), [])
        con.execute("CREATE VIEW planted AS SELECT 1")
        self.assertEqual(backup.foreign_objects(con, len(dbm.SCHEMA)), ["view planted"])

    def every_stored_file(self):
        """A profile with each kind of row that names a stored file, made as the app makes them: a journal photo, an insurance
        card's photo, an upload that's finished and one still being sent, and a phone's secret. Its id."""
        from server import insurance, journal_photos, watch_keys
        db = dbm.connect()
        try:
            who = db.execute("SELECT * FROM users WHERE id=?", (self.uids["robin"],)).fetchone()
            pid = prof.create_profile(db, "Sam (fictional)", owner_id=who["id"])
            journal_photos.add(db, pid, who["id"], tiny_png())
            with dbm.transaction(db):
                plan = insurance.add(db, pid, who, insurance.check({"name": "Fictional Health Plan"}))
                insurance.set_photo(db, pid, plan, "front", tiny_png(), who)
                watch_keys.rotate(db, pid, who["id"])
            for last in (False, True):
                up = uploads.create(db, pid, who["id"])
                uploads.add_file(db, pid, up, "notes/visit.txt", io.BytesIO(b"A fictional visit note."))
                if not last:
                    uploads.finish(db, pid, up)
        finally:
            db.close()

        def gone():
            db = dbm.connect()
            try:
                prof.delete_profile(db, pid)
            finally:
                db.close()
        self.addCleanup(gone)
        return pid

    @staticmethod
    def other_index(con):
        """An index of journal_photos left with other values than its table."""
        con.execute("DROP INDEX journal_photos_profile")
        con.execute("CREATE INDEX journal_photos_profile ON journal_photos(profile_id, file)")
        row = con.execute("SELECT type, name, tbl_name, rootpage, sql FROM sqlite_master WHERE name='journal_photos_profile'").fetchone()
        con.execute("PRAGMA writable_schema=ON")
        con.execute("DELETE FROM sqlite_master WHERE name='journal_photos_profile'")
        con.commit()
        con.execute("PRAGMA writable_schema=RESET")   # the table is changed while its index isn't known
        con.execute("UPDATE journal_photos SET file='another/folder.img'")
        con.execute("PRAGMA writable_schema=ON")
        con.execute("INSERT INTO sqlite_master VALUES(?, ?, ?, ?, ?)", row)

    def test_13d8_a_restore_checks_the_names_of_stored_files(self):
        """Each row that names a stored file has a name the app gives one. A backup with every kind of them, as the app made
        it, checks and restores; one where a name is another is refused, by Check too, and nothing is replaced."""
        pid = self.every_stored_file()

        def written(change):
            """altered()'s change: change(con) made to the backup's database."""
            def to(items):
                p = os.path.join(TMP, "names-edit.db")
                with open(p, "wb") as f:
                    f.write(items["sanguity.db"])
                con = sqlite3.connect(p)
                change(con)
                con.commit()
                con.close()
                with open(p, "rb") as f:
                    items["sanguity.db"] = f.read()
                os.remove(p)
            return to

        def sealed(table, column, where, change):   # a sealed JSON value of the backup's, changed
            def to(con):
                rowid, value = con.execute(f"SELECT rowid, {column} FROM {table} WHERE {where}").fetchone()
                value = json.loads(crypto.dec(value))
                change(value)
                con.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (crypto.enc(json.dumps(value)), rowid))
            return to
        name = "another/folder.img"
        cases = {
            "as it was made": (lambda con: None, None),
            "photo": (lambda con: con.execute("UPDATE journal_photos SET file=? WHERE profile_id=?", (name, pid)), "a journal photo"),
            "card": (lambda con: con.execute("UPDATE insurance_plans SET front=? WHERE profile_id=?", (name, pid)),
                     "an insurance card's photo"),
            "upload": (sealed("uploads", "manifest", f"profile_id={pid} AND state='ready'", lambda v: v[0].update(f=name)),
                       "an uploaded file"),
            "upload being sent": (lambda con: con.execute(
                "UPDATE upload_files SET file=? WHERE upload_id IN (SELECT id FROM uploads WHERE profile_id=?)", (name, pid)),
                "an uploaded file"),
            "phone": (sealed("settings", "sealed", f"profile_id={pid} AND key='_watch.receiver'", lambda v: v.update(slot="abc")),
                      "a phone's folder"),
            "indexes that aren't its tables'": (self.other_index, "a journal photo")}
        for n, (case, (change, said)) in enumerate(cases.items()):
            with self.subTest(case):
                path = self.altered(f"names-{n}.tar.gz", written(change), seal="again")
                folder = os.path.join(TMP, f"names-data-{n}")
                os.makedirs(folder)
                self.addCleanup(shutil.rmtree, folder, True)
                got = backup.check(path)
                with self.new_machine(folder):
                    if said is None:
                        self.assertTrue(got["ok"], got["problems"])
                        backup.restore(path)
                        self.assertTrue(os.path.isfile(os.path.join(folder, "sanguity.db")))
                        continue
                    self.assertFalse(got["ok"])
                    self.assertIn("is damaged" if change == self.other_index else f"({said})", " ".join(got["problems"]))
                    with self.assertRaises(backup.BackupError) as e:
                        backup.restore(path)
                self.assertIn(f"({said})", str(e.exception))
                self.assertIn("Nothing was replaced. Don't restore it; restore another backup.", str(e.exception))
                self.assertEqual(os.listdir(folder), [], "nothing was put in the data folder")

    def test_13d8b_which_names_are_a_stored_files(self):
        """What misnamed takes: a name with no folder in it, none at all where a row may have none, and a value this
        install's key doesn't open (nothing can follow it). At every version of the database a backup may have."""
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        for sql in dbm.SCHEMA:
            con.executescript(sql)
            self.assertEqual(backup.misnamed(con), [])
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES(1, 'x', 'png', 1, 1)")
        for name, ok in (("0f" * 16 + ".img", True), ("0f" * 16, True), ("a" * 255, True), ("a" * 256, False), ("", False), (".", False),
                         ("..", False), (".hidden", False), ("a/b", False), ("/a", False), ("a\\b", False), ("a\n", False), ("a\0b", False),
                         ("\u00e9.img", False), (b"a.img", False)):
            con.execute("UPDATE journal_photos SET file=?", (name,))
            self.assertEqual(backup.misnamed(con), [] if ok else ["a journal photo"], name)
        con.execute("DELETE FROM journal_photos")
        con.execute("INSERT INTO insurance_plans(profile_id, body, created_name, created) VALUES(1, 'x', 'robin', 1)")
        self.assertEqual(backup.misnamed(con), [], "a card with no photo")
        con.execute("INSERT INTO uploads(profile_id, created, state) VALUES(1, 1, 'discarded')")
        self.assertEqual(backup.misnamed(con), [], "an upload that was discarded")
        other = json.dumps([{"f": "a/b", "p": "x.txt", "n": 1}])
        with other_key():
            con.execute("UPDATE uploads SET manifest=?", (crypto.enc(other),))
        self.assertEqual(backup.misnamed(con), [], "sealed with a key this install hasn't")
        for state in ("ready", "receiving", "discarded"):   # (a state can change)
            con.execute("UPDATE uploads SET state=?, manifest=?", (state, crypto.enc(other)))
            self.assertEqual(backup.misnamed(con), ["an uploaded file"], state)
        con.execute("UPDATE uploads SET manifest=?", (crypto.enc("[" * 200_000),))
        self.assertEqual(backup.misnamed(con), ["an uploaded file"], "nested far deeper than the app writes one")
        con.execute("DELETE FROM uploads")
        for slot, ok in (("", True), ("7", True), ("abc", False), ("7/8", False), (7, False), (None, False)):
            con.execute("DELETE FROM settings")
            con.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 1, ?, 1)",
                        (crypto.enc(json.dumps({"secret": "x", "slot": slot})),))
            self.assertEqual(backup.misnamed(con), [] if ok else ["a phone's folder"], slot)
        con.execute("DELETE FROM settings")
        con.execute("INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES(1, CAST(x'ff61' AS TEXT), 'png', 1, 1)")
        self.assertEqual(backup.misnamed(con), ["a journal photo"], "text that isn't UTF-8")

    def test_13d8c_a_database_whose_indexes_cant_be_made_again(self):
        """A restore makes the indexes again before it asks; where the tables hold what an index can't, it says the backup's
        damaged, and a disk with no room is still said as that."""
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        for sql in dbm.SCHEMA:
            con.executescript(sql)
        for code, kind in ((sqlite3.SQLITE_CONSTRAINT_UNIQUE, sqlite3.IntegrityError), (sqlite3.SQLITE_CORRUPT, sqlite3.DatabaseError),
                           (sqlite3.SQLITE_FULL, sqlite3.OperationalError)):
            e = kind("fictional")
            e.sqlite_errorcode = code
            with mock.patch.object(backup, "misnamed", side_effect=e):   # weakened: SQLite's own answer, which takes a damaged file to get
                with self.assertRaises(kind if code == sqlite3.SQLITE_FULL else backup.BackupError) as got:
                    backup._refuse_misnamed(con)
            if code != sqlite3.SQLITE_FULL:
                self.assertIn("is damaged. Nothing was replaced", str(got.exception))

    def test_13d8d_a_column_that_fills_itself_in_another_way(self):
        """A column with a default, or a computed one, where the schema gives it none, or another default, isn't the schema's;
        at every version of the database, its own are."""
        def made(was="", now=""):
            con = sqlite3.connect(":memory:")
            self.addCleanup(con.close)
            for sql in dbm.SCHEMA:
                con.executescript(sql.replace(was, now) if was else sql)
                yield con
        for n, con in enumerate(made(), 1):
            self.assertEqual(backup.foreign_objects(con, n), [])
        for was, now, column in (
                ("front TEXT,", "front TEXT DEFAULT 'x',", "insurance_plans.front"),
                ("front TEXT,", "front TEXT AS (created_name),", "insurance_plans.front"),
                ("front TEXT,", "front TEXT AS (created_name) STORED,", "insurance_plans.front"),
                ("settings_seeded INTEGER NOT NULL DEFAULT 0", "settings_seeded INTEGER NOT NULL DEFAULT 1", "profiles.settings_seeded")):
            *_, con = made(was, now)
            self.assertIn(f"column {column}", backup.foreign_objects(con, len(dbm.SCHEMA)), now)

    def test_13d8e_a_backup_with_a_damaged_index_still_restores(self):
        """A backup of a database with a damaged index of its records isn't good, says Check; a restore still takes it, as it
        may be the only one there is."""
        def damage(items):
            p = os.path.join(TMP, "index-edit.db")
            with open(p, "wb") as f:
                f.write(items["sanguity.db"])
            con = sqlite3.connect(p)
            page = con.execute("SELECT rootpage FROM sqlite_master WHERE name='events_key'").fetchone()[0]
            size = con.execute("PRAGMA page_size").fetchone()[0]
            con.close()
            os.remove(p)
            db = items["sanguity.db"]
            items["sanguity.db"] = db[:(page - 1) * size] + bytes(size) + db[page * size:]
        path = self.altered("damaged-index.tar.gz", damage, seal="again")
        self.assertFalse(backup.check(path)["ok"])
        folder = os.path.join(TMP, "damaged-index-data")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        with self.new_machine(folder):
            backup.restore(path)
            con = sqlite3.connect(config.DB_PATH)
            self.addCleanup(con.close)
            self.assertGreater(con.execute("SELECT COUNT(*) FROM events NOT INDEXED").fetchone()[0], 0)

    def test_13d6_only_the_server_files_a_backup_writes_are_put_back(self):
        """Disaster recovery puts back server-settings.json and the certificate and key it names: not another file under
        server/ in the archive."""
        path = self.altered("server-extra.tar.gz", lambda items: items.update({"server/web/planted.conf": b"# fictional"}),
                            seal="again")
        folder = os.path.join(TMP, "server-extra-data")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            got = backup._put_server_files(path)
        self.assertNotIn("web/planted.conf", got["restored"])
        self.assertFalse(os.path.exists(os.path.join(folder, "web")))

    def test_13e0_several_starts_upgrade_an_old_database_once(self):
        """The app and commands begun at the same moment on an older version's database: one runs each step, the others go
        on from it (they stopped on "duplicate column name"). A step that fails is rolled back whole."""
        path = os.path.join(TMP, "old-13e0.db")
        con = sqlite3.connect(path)
        for sql in dbm.SCHEMA[:60]:
            con.executescript(sql)
        con.execute("PRAGMA user_version=60")
        con.commit()
        con.close()
        code = ("import sys, time; from server import db\ntime.sleep(max(0, float(sys.argv[2]) - time.time()))\n"
                "c = db.connect(); db.upgrade(c); print(c.execute('PRAGMA user_version').fetchone()[0])")
        folder = os.path.join(TMP, "old-13e0")
        os.makedirs(folder)
        shutil.copy(path, os.path.join(folder, "sanguity.db"))
        at = str(time.time() + 1.5)
        runs = [subprocess.Popen([sys.executable, "-c", code, "x", at], cwd=ROOT, env={**os.environ, "SANGUITY_DATA": folder},
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(6)]
        for p in runs:
            out, err = p.communicate(timeout=60)
            self.assertEqual((p.returncode, out.strip()), (0, str(len(dbm.SCHEMA))), err[-600:])
        fresh, got = sqlite3.connect(":memory:"), sqlite3.connect(os.path.join(folder, "sanguity.db"))
        for sql in dbm.SCHEMA:
            fresh.executescript(sql)
        schema = lambda c: sorted(map(tuple, c.execute("SELECT type, name, sql FROM sqlite_master")))
        self.assertEqual(schema(got), schema(fresh), "every step as it is written, its triggers and all")
        got.close()
        con = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(con.close)
        before = schema(con)
        broken = [*dbm.SCHEMA[:60], "CREATE TABLE zq7(a); INSERT INTO zq7 VALUES(1); SELECT nothing FROM nowhere;"]
        with mock.patch.object(dbm, "SCHEMA", broken), self.assertRaises(sqlite3.OperationalError):   # weakened: a step that fails, which no real one does
            dbm.upgrade(con)
        self.assertEqual((schema(con), con.execute("PRAGMA user_version").fetchone()[0]), (before, 60))

    def test_13e_an_older_app_stops_on_a_newer_database(self):   # #1215.6
        folder = os.path.join(TMP, "newer-1215")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "sanguity.db")
        con = sqlite3.connect(path, isolation_level=None)
        for v, sql in enumerate(dbm.SCHEMA, start=1):
            con.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        con.execute(f"PRAGMA user_version={len(dbm.SCHEMA) + 1}")
        con.close()
        before = read(path)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=path):
            with self.assertRaises(SystemExit) as e:
                dbm.init()
        self.assertEqual(str(e.exception), "This database was written by a newer Sanguity: update, or restore the backup made before updating.")
        self.assertEqual(read(path), before, "the older app wrote to a newer database")
        self.assertEqual(sorted(os.listdir(folder)), ["profiles", "sanguity.db"])

    def test_13e2_python_m_server_says_the_words_on_a_newer_database_without_a_traceback(self):   # #1215.6
        import subprocess
        folder = os.path.join(TMP, "newer-start-1215")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "sanguity.db")
        con = sqlite3.connect(path, isolation_level=None)
        for v, sql in enumerate(dbm.SCHEMA, start=1):
            con.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        con.execute(f"PRAGMA user_version={len(dbm.SCHEMA) + 1}")
        con.close()
        before = read(path)
        env = {**os.environ, "SANGUITY_DATA": folder, "SANGUITY_BUILD": os.path.join(folder, "build"), "PORT": "8791"}
        env.pop("SANGUITY_DB", None)
        run = subprocess.run([sys.executable, "-m", "server"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        out = run.stdout + run.stderr
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("This database was written by a newer Sanguity: update, or restore the backup made before updating.", out)
        self.assertNotIn("Traceback", out)
        self.assertLess(len(out.splitlines()), 5, out)
        self.assertEqual(read(path), before, "the older app wrote to a newer database")

    def test_13f_a_restore_of_a_database_newer_than_its_manifest_says_refuses(self):   # #1215.6
        """A backup whose database a newer Sanguity migrated, its manifest saying an older schema: the restore refuses
        with the words (a BackupError, so the app running it isn't stopped), replacing nothing."""
        out = os.path.join(TMP, "newer-made-1215")
        self.addCleanup(shutil.rmtree, out, True)
        src = backup.create(out)
        with tarfile.open(src, "r:gz") as tar:
            items = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        dbp = os.path.join(TMP, "newer-1215.db")
        with open(dbp, "wb") as f:
            f.write(items["sanguity.db"])
        con = sqlite3.connect(dbp, isolation_level=None)
        con.execute(f"PRAGMA user_version={len(dbm.SCHEMA) + 1}")
        con.close()
        newer = read(dbp)
        os.remove(dbp)
        manifest = json.loads(items["manifest.json"])
        manifest["files"] = {"sanguity.db": hashlib.sha256(newer).hexdigest()}
        manifest["counts"] = None
        bare = os.path.join(TMP, "newer-bare-1215.tar.gz")
        self.addCleanup(lambda: os.path.exists(bare) and os.remove(bare))
        with tarfile.open(bare, "w:gz") as tar:
            for name, data in (("sanguity.db", newer), ("manifest.json", json.dumps(resealed(manifest)).encode())):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        folder = os.path.join(TMP, "newer-restore-1215")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(os.path.join(DATA, "sanguity.db"), os.path.join(folder, "sanguity.db"))
        before = {n: read(os.path.join(folder, n)) for n in os.listdir(folder)}
        with self.new_machine(folder):
            with self.assertRaises(backup.BackupError) as e:
                backup.restore(bare)
        self.assertEqual(str(e.exception), "This database was written by a newer Sanguity: update, or restore the backup made before updating.")
        self.assertEqual({n: read(os.path.join(folder, n)) for n in os.listdir(folder)}, before)

    def test_13_a_restore_keeps_todays_access(self):
        """The owner's decision: a restore brings back records only. Access ended after the backup stays ended (a link
        revoked, a member removed and her calendar feed with it, her password changed and passkey removed, an account
        removed); access made after it is kept (an account, a member, a link, a feed, two-factor sign-in, the install's
        two-factor rule, a phone upload secret); every session ends; a profile deleted since is back with nobody's access
        and one made since isn't, both named. With no database to replace, or another install's, all of it is the
        backup's, and the restore says so."""
        pws = {"kim": "kim's fictional passphrase, long enough", "lee": "lee's fictional passphrase, long enough"}
        db = dbm.connect()
        uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in pws.items()}
        robin = self.uids["robin"]
        pid = prof.create_profile(db, "Shared (fictional)", owner_id=robin)
        gone_pid = prof.create_profile(db, "Deleted after (fictional)", owner_id=robin)
        secret = lambda s: crypto.enc(json.dumps({"secret": s, "slot": str(pid), "created": 0, "by": robin}))
        db.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', ?, ?, 0)", (pid, secret("then")))
        db.close()
        self.assertEqual(self.robin.put(f"/api/profiles/{pid}/members", json={"username": "kim", "role": "editor"}, headers=H).status_code, 200)
        kim = client()
        self.assertEqual(kim.post("/api/login", json={"username": "kim", "password": pws["kim"]}, headers=H).status_code, 200)
        self.assertEqual(kim.post(f"/api/profiles/{pid}/calendar", json={"tz": "UTC"}, headers=H).status_code, 200)
        db = dbm.connect()   # a passkey of hers (signed in already: it would ask for it)
        db.execute("INSERT INTO passkeys(user_id, credential_id, public_key, rp_id, name, created) VALUES(?, 'kim-917', x'00', "
                   "'testserver', 'Kim''s phone (fictional)', 0)", (uid["kim"],))
        # (#1109) her identity at the sign-in provider, and the provider as it was set up then
        db.execute("INSERT INTO oidc_identities(issuer, subject, user_id, created) VALUES('https://idp.test', 'kim-sub', ?, 0)", (uid["kim"],))
        db.execute("""INSERT INTO meta(k, v) VALUES('oidc', '{"issuer":"https://idp.test","client_id":"then"}')""")
        db.close()
        r = self.robin.post(f"/api/profiles/{pid}/links", json={"sections": ["journal"], "hours": 168}, headers=H)
        revoked = r.json()["link"]["id"]
        note = lambda t: self.robin.post(f"/api/profiles/{pid}/journal", json={"kind": "note", "t": "2026-04-03", "note": t}, headers=H)
        self.assertEqual(note("Written before the backup (fictional)").status_code, 201)
        path = backup.create(os.path.join(TMP, "backups-917"))

        # after the backup: access ended...
        self.assertEqual(self.robin.delete(f"/api/profiles/{pid}/links/{revoked}", headers=H).status_code, 200)
        self.assertEqual(self.robin.delete(f"/api/profiles/{pid}/members/{uid['kim']}", headers=H).status_code, 200)
        self.assertEqual(kim.post("/api/me/password", json={"current": pws["kim"], "new": "kim's new fictional passphrase, long"},
                                  headers=H).status_code, 200)
        db = dbm.connect()
        db.execute("DELETE FROM passkeys WHERE user_id=?", (uid["kim"],))
        db.execute("DELETE FROM oidc_identities WHERE user_id=?", (uid["kim"],))   # (#1109) unlinked since
        db.execute("""UPDATE meta SET v='{"issuer":"https://idp.test","client_id":"now"}' WHERE k='oidc'""")
        accounts.remove(db, uid["lee"])
        prof.delete_profile(db, gone_pid)
        # ...and made
        mx = accounts.create(db, "max", password="max's fictional passphrase, long enough")[0]
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), uid["kim"]))
        new_pid = prof.create_profile(db, "Made after (fictional)", owner_id=robin)
        db.execute("INSERT INTO oidc_identities(issuer, subject, user_id, created) VALUES('https://idp.test', 'max-sub', ?, 0)", (mx,))
        today = {r["username"]: dict(r) for r in db.execute("SELECT * FROM users")}
        db.close()
        self.assertEqual(self.robin.put(f"/api/profiles/{pid}/members", json={"username": "max", "role": "viewer"}, headers=H).status_code, 200)
        made = self.robin.post(f"/api/profiles/{pid}/links", json={"sections": ["journal"], "hours": 168}, headers=H).json()["link"]["id"]
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/calendar", json={"tz": "UTC"}, headers=H).status_code, 200)
        self.assertEqual(note("Written after the backup (fictional)").status_code, 201)

        def now(con):   # in today's database, as an admin and an owner would set them
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('require_2fa', '1')")
            con.execute("UPDATE settings SET sealed=? WHERE key='_watch.receiver' AND profile_id=?", (secret("now"), pid))
        said, con = self.restore_into(os.path.join(TMP, "restored-917"), path, today=True, change=now)
        users = {r[0]: r[1:] for r in con.execute("SELECT username, pw_hash, totp_secret, is_admin, disabled FROM users")}
        self.assertEqual(set(users), {"ada", "robin", "kim", "max"}, "lee was removed after the backup; max made after it")
        self.assertEqual(users["kim"][0], today["kim"]["pw_hash"], "her old password doesn't sign in")
        self.assertEqual(users["kim"][1], today["kim"]["totp_secret"])
        self.assertIsNotNone(users["kim"][1])
        self.assertEqual(con.execute("SELECT COUNT(*) FROM passkeys WHERE user_id=?", (uid["kim"],)).fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT subject, user_id FROM oidc_identities").fetchall(), [("max-sub", mx)],
                         "linked identities are today's access (#1109): hers unlinked since, his linked since")
        self.assertIn('"client_id":"now"', con.execute("SELECT v FROM meta WHERE k='oidc'").fetchone()[0])
        self.assertEqual(dict(con.execute("SELECT user_id, role FROM memberships WHERE profile_id=?", (pid,)).fetchall()),
                         {robin: "owner", mx: "viewer"})
        self.assertEqual(con.execute("SELECT user_id FROM calendar_feeds WHERE profile_id=?", (pid,)).fetchall(), [(robin,)])
        links = dict(con.execute("SELECT id, revoked IS NOT NULL FROM share_links WHERE profile_id=?", (pid,)).fetchall())
        self.assertEqual(links, {revoked: 1, made: 0})
        self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0, "everyone is signed out")
        self.assertEqual(con.execute("SELECT v FROM meta WHERE k='require_2fa'").fetchone(), ("1",))
        sealed = con.execute("SELECT sealed FROM settings WHERE key='_watch.receiver' AND profile_id=?", (pid,)).fetchone()[0]
        self.assertEqual(json.loads(crypto.dec(sealed))["secret"], "now")
        notes = [json.loads(crypto.dec(b)).get("note") for (b,) in con.execute("SELECT body FROM journal WHERE profile_id=?", (pid,))]
        self.assertEqual(notes, ["Written before the backup (fictional)"], "the records are the backup's")
        profiles = dict(con.execute("SELECT id, name FROM profiles").fetchall())
        self.assertEqual((profiles.get(gone_pid), new_pid in profiles), ("Deleted after (fictional)", False))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM memberships WHERE profile_id=?", (gone_pid,)).fetchone()[0], 0)
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertGreaterEqual(con.execute("SELECT seq FROM sqlite_sequence WHERE name='profiles'").fetchone()[0], new_pid,
                                "ids never given again (#588)")
        self.assertIn("Today's accounts, passwords, passkeys, two-factor sign-in, linked sign-in identities, who may see each profile, share links, "
                      "calendar feeds, phone upload secrets and connected sources' sign-ins were kept", said)
        self.assertRegex(said, r"Everyone is signed out \([1-9]\d* sign-ins? ended\)")
        self.assertIn(f"Profile {gone_pid} (Deleted after (fictional)) was deleted after the backup was made and is back, with "
                      "nobody given access to it", said)
        self.assertIn(f"Profile {new_pid} (Made after (fictional)) was made after the backup and isn't in it", said)

        # disaster recovery (no database to replace), and another install's database: all of it the backup's, said so
        def other(con):
            con.execute("UPDATE meta SET v=? WHERE k='pepper'", (crypto.enc(base64.b64encode(os.urandom(32)).decode()),))
        for label, today, change, words in (("none", False, None, "There was no database here to keep them from"),
                                            ("other", True, other, "The database it replaced isn't this install's")):
            said, con = self.restore_into(os.path.join(TMP, f"restored-917-{label}"), path, today=today, change=change)
            self.assertIn(words, said)
            self.assertIn(": the accounts, passwords, passkeys, two-factor sign-in, linked sign-in identities, who may see each profile, share links, "
                          "calendar feeds, phone upload secrets and connected sources' sign-ins are the backup's, as they were on", said)
            self.assertIn("check Settings → Install → Accounts and sign-in, and Profile → Sharing → People for each profile", said)
            self.assertEqual(con.execute("SELECT revoked FROM share_links WHERE id=?", (revoked,)).fetchone(), (None,), label)
            self.assertIn("lee", {r[0] for r in con.execute("SELECT username FROM users")}, label)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0, label)
        db = dbm.connect()
        for p in (pid, new_pid):
            prof.delete_profile(db, p)
        for n in ("kim", "max"):
            accounts.remove(db, db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()[0])
        db.close()

    def test_13b_another_profile_with_the_same_number(self):   # #1189
        """Today's access is kept for the same profile, not the same number: where today's profile N is another one
        (made on another copy of this install from the same backup, or a number given again before schema version 39),
        its members, share links, calendar feeds, notifications and phone secret don't go to the backup's profile N,
        which comes back with nobody's access; the restore names both. A profile both have keeps today's access."""
        robin = self.uids["robin"]
        db = dbm.connect()
        mom = prof.create_profile(db, "Mom (fictional)", owner_id=robin)
        db.close()
        r = self.robin.post(f"/api/profiles/{mom}/journal", json={"kind": "note", "t": "2026-04-03",
                                                                  "note": "Mom's private note (fictional)"}, headers=H)
        self.assertEqual(r.status_code, 201)
        path = backup.create(os.path.join(TMP, "backups-1189"))
        db = dbm.connect()
        sitter = accounts.create(db, "sitter", password="the sitter's fictional passphrase, long")[0]
        db.close()

        def kid(con):   # today's profile number mom is Kid, another copy's, shared with the sitter
            con.execute("PRAGMA foreign_keys=ON")
            created = con.execute("SELECT created FROM profiles WHERE id=?", (mom,)).fetchone()[0]
            con.execute("DELETE FROM profiles WHERE id=?", (mom,))
            con.execute("INSERT INTO profiles(id, name, created) VALUES(?, 'Kid (fictional)', ?)", (mom, created + 7))
            con.executemany("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)",
                            ((robin, mom, "owner"), (sitter, mom, "viewer")))
            con.execute("INSERT INTO share_links(profile_id, created_by, created_name, token_hash, scope, created, expires) "
                        "VALUES(?, ?, 'robin', 'kid-link-1189', '{}', 0, 9999999999)", (mom, robin))
            con.execute("INSERT INTO calendar_feeds(profile_id, user_id, token_hash, created) VALUES(?, ?, 'kid-feed-1189', 0)",
                        (mom, sitter))
            con.execute("INSERT INTO notify_optins(user_id, profile_id, kind, created) VALUES(?, ?, 'visit', 0)", (sitter, mom))
            con.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', ?, ?, 0)",
                        (mom, crypto.enc(json.dumps({"secret": "kid's", "slot": str(mom), "created": 0, "by": robin}))))
        said, con = self.restore_into(os.path.join(TMP, "restored-1189"), path, today=True, change=kid)
        self.assertEqual(con.execute("SELECT name FROM profiles WHERE id=?", (mom,)).fetchone(), ("Mom (fictional)",))
        for t in ("memberships", "share_links", "calendar_feeds", "notify_optins"):
            self.assertEqual(con.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (mom,)).fetchone()[0], 0,
                             f"Kid's {t} aren't given to Mom")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM settings WHERE key='_watch.receiver' AND profile_id=?",
                                     (mom,)).fetchone()[0], 0, "nor Kid's phone secret")
        self.assertEqual(con.execute("SELECT role FROM memberships WHERE profile_id=? AND user_id=?", (self.pid, robin)).fetchone(),
                         ("owner",), "a profile both have keeps today's access")
        self.assertIn(f"Profile {mom} in the backup (Mom (fictional)) isn't today's profile {mom} (Kid (fictional))", said)
        self.assertIn("Kid (fictional)'s members, share links, calendar feeds", said)
        self.assertIn("Mom (fictional) is back with nobody given access to it", said)
        self.assertNotIn(f"Profile {mom} (Mom (fictional)) was deleted after", said)
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        db = dbm.connect()
        prof.delete_profile(db, mom)
        accounts.remove(db, sitter)
        db.close()

    def test_13bb_the_receivers_data_of_another_profile_with_the_same_number(self):   # #1189
        """A backup with no phone and watch data leaves the receiver's as it is, but not today's profile N's where the
        backup's profile N is another: the restore asks the receiver to set that slot aside as it starts (it moves it to
        before-restore-<time>/), so the backup's profile doesn't read today's one's steps once it has a phone; the
        other slots stay. With the receiver's keys folder not writable here, the restore says how to do it by hand."""
        robin = self.uids["robin"]
        db = dbm.connect()
        mom = prof.create_profile(db, "Mom (fictional)", owner_id=robin)
        db.close()
        empty = os.path.join(TMP, "store-1189-none")   # a receiver with nothing kept: a backup with no phone data
        os.makedirs(empty)
        with mock.patch.object(config, "WATCH_STORE", empty):
            path = backup.create(os.path.join(TMP, "backups-1189-slot"))
        self.assertFalse([n for n in backup.verify(path)["files"] if n.startswith("watch/")])
        full = os.path.join(TMP, "store-1189-full")   # and one with phone data, made then too
        os.makedirs(full)
        with open(os.path.join(full, "watch.db"), "wb") as f:
            f.write(crypto.seal(b"the first profile's (fictional)"))
        with mock.patch.object(config, "WATCH_STORE", full):
            wpath = backup.create(os.path.join(TMP, "backups-1189-slot-full"))
        self.assertIn("watch/watch.db", backup.verify(wpath)["files"])

        def kid(con):   # today's profile number mom is Kid, with a phone of its own
            con.execute("PRAGMA foreign_keys=ON")
            created = con.execute("SELECT created FROM profiles WHERE id=?", (mom,)).fetchone()[0]
            con.execute("DELETE FROM profiles WHERE id=?", (mom,))
            con.execute("INSERT INTO profiles(id, name, created) VALUES(?, 'Kid (fictional)', ?)", (mom, created + 7))
            con.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (robin, mom))
            con.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', ?, ?, 0)",
                        (mom, crypto.enc(json.dumps({"secret": "kid's", "slot": str(mom), "created": 0, "by": robin}))))
        where = os.path.join(TMP, "watch-1189-slot")   # the receiver's folder, as compose's WATCH_DIR
        keys = os.path.join(where, "keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(keys))
        with mock.patch.object(config, "WATCH_KEYS", keys):
            said, _ = self.restore_into(os.path.join(TMP, "restored-1189-slot"), path, today=True, change=kid)
        self.assertIn(f"but for what it keeps for today's profile {mom}, another profile than the backup's", said)
        self.assertIn("when it starts it moves that to before-restore-<time>/", said)
        with open(os.path.join(where, "keys", "restore", "restore.json")) as f:
            self.assertEqual(json.load(f)["aside"], [str(mom)])
        # the same backup restored again before the receiver starts (today's database is the backup's now), once
        # failing part-way and once done: the receiver is still asked to set Kid's slot aside
        real_replace = os.replace

        def replacing(src, dst):   # the backup's database can't be put in place
            if src.endswith(".restoring.db"):
                raise OSError(5, "Input/output error")
            return real_replace(src, dst)
        with mock.patch.object(config, "WATCH_KEYS", keys), mock.patch.object(backup.os, "replace", side_effect=replacing), \
                self.assertRaises(SystemExit):
            self.restore_into(os.path.join(TMP, "restored-1189-slot-failed"), path, today=True)
        with open(os.path.join(where, "keys", "restore", "restore.json")) as f:
            self.assertEqual(json.load(f)["aside"], [str(mom)], "a restore that failed leaves the earlier request")
        with mock.patch.object(config, "WATCH_KEYS", keys):
            said, _ = self.restore_into(os.path.join(TMP, "restored-1189-slot-again"), path, today=True)
        self.assertIn(f"but for what it keeps for today's profile {mom}, another profile than the backup's", said)
        with open(os.path.join(where, "keys", "restore", "restore.json")) as f:
            self.assertEqual(json.load(f)["aside"], [str(mom)], "a second restore carries the request over")
        self.assertNotIn("restore.old", os.listdir(os.path.join(where, "keys")))

        saved = (rx.DATA, rx.KEYS_FILE)
        self.addCleanup(lambda: setattr(rx, "DATA", saved[0]) or setattr(rx, "KEYS_FILE", saved[1]))
        rx.DATA, rx.KEYS_FILE = where, keys
        for slot in ("", str(mom)):   # what the receiver keeps: the first profile's, and Kid's
            for p in (os.path.join(rx.slot_dir(slot), "watch.db"), rx.summary_file(slot)):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                crypto.write_file(p, b"Kid's 4321 steps (fictional)" if slot else b"the first profile's (fictional)")
        aside = rx.apply_restore()   # as the receiver starts
        self.assertTrue(aside and os.path.basename(aside).startswith("before-restore-"))
        self.assertFalse(os.path.lexists(rx.slot_dir(str(mom))), "Kid's data isn't left for Mom")
        self.assertFalse(os.path.lexists(rx.summary_file(str(mom))))
        self.assertTrue(os.path.isfile(os.path.join(aside, "profiles", str(mom), "watch.db")), "it's set aside, not deleted")
        self.assertTrue(os.path.isfile(os.path.join(rx.slot_dir(""), "watch.db")), "the rest stays as it is")
        self.assertTrue(os.path.isfile(rx.summary_file("")))
        self.assertFalse(os.path.exists(rx.restore_dir()))
        # the backup with phone data restored first (it replaces all the receiver keeps, Kid's slot among it), then the
        # one without before the receiver starts: Kid's slot is still asked to be set aside; and so through
        # without, with, without
        stage = os.path.join(where, "keys", "restore", "restore.json")
        for n, (backup_path, change) in enumerate([(wpath, kid), (path, None), (wpath, None), (path, None)]):
            with mock.patch.object(config, "WATCH_KEYS", keys):
                self.restore_into(os.path.join(TMP, f"restored-1189-slot-order-{n}"), backup_path, today=True, change=change)
            with open(stage) as f:
                doc = json.load(f)
            self.assertEqual(doc.get("other" if backup_path == wpath else "aside"), [str(mom)], f"restore {n + 1} of 4")
        shutil.rmtree(os.path.dirname(stage))

        with mock.patch.object(config, "WATCH_KEYS", os.path.join(TMP, "no-keys-1189", "receiver-secrets.json")):
            said, _ = self.restore_into(os.path.join(TMP, "restored-1189-slot-b"), path, today=True, change=kid)
        self.assertIn("can't be asked to set that aside: with the receiver stopped, move WATCH_DIR/profiles/N", said)
        db = dbm.connect()
        prof.delete_profile(db, mom)
        db.close()

    def test_13c2_a_restore_keeps_the_visit_prep_private_items(self):   # visit-prep 2, #1668
        """Each person's private visit prep items are records, the backup's (their questions drafts among them since schema
        step 68): today's access
        replacing the backup's (memberships deleted and copied back, which fires visit_prep_items_unshared) keeps them
        for everyone who may still see the profile; one whose access ended since goes with it; shared items stay."""
        from server import visitprep
        pws = {"vic": "vic's fictional passphrase, long enough", "lou": "lou's fictional passphrase, long enough"}
        db = dbm.connect()
        uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in pws.items()}
        db.close()
        pid, robin = self.pid, self.uids["robin"]

        def clean():
            db = dbm.connect()
            for n in pws:
                accounts.remove(db, uid[n])
            db.execute("DELETE FROM visit_prep_items WHERE profile_id=?", (pid,))
            db.close()
        self.addCleanup(clean)
        for n in pws:
            self.assertEqual(self.robin.put(f"/api/profiles/{pid}/members", json={"username": n, "role": "viewer"}, headers=H).status_code, 200)
        db = dbm.connect()
        for text, to, by, name in (("Shared (fictional)", None, robin, "robin"), ("robin's own (fictional)", robin, robin, "robin"),
                                   ("vic's own (fictional)", uid["vic"], uid["vic"], "vic"), ("lou's own (fictional)", uid["lou"], uid["lou"], "lou")):
            db.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                          VALUES(NULL, ?, ?, 0, ?, ?, ?, 1)""", (pid, to, visitprep._seal({"kind": "question", "text": text}), by, name))
        db.close()
        path = backup.create(os.path.join(TMP, "backups-prep2"))
        self.assertEqual(self.robin.delete(f"/api/profiles/{pid}/members/{uid['lou']}", headers=H).status_code, 200)

        said, con = self.restore_into(os.path.join(TMP, "restored-prep2"), path, today=True)
        got = {(to, json.loads(crypto.dec(b))["text"]) for to, b in con.execute("SELECT private_to, body FROM visit_prep_items WHERE profile_id=?", (pid,))}
        self.assertEqual(got, {(None, "Shared (fictional)"), (robin, "robin's own (fictional)"), (uid["vic"], "vic's own (fictional)")})
        # (moved from 13c, whose drafts moved into visit prep at schema step 68; visit-prep 5, #1668, owner OK 2026-12-17)
        known = {r[0]: r[1] for r in con.execute("SELECT name, tbl_name FROM sqlite_master WHERE type='trigger'")}
        on_access = {n for n, t in known.items() if t in backup.ACCESS_TABLES}
        self.assertEqual(on_access, set(backup.WITH_ACCESS_TRIGGERS), "a trigger on an access table deletes rows the restore must set aside")

    def test_13c3_a_backup_from_before_step_68_restores_its_drafts_as_visit_prep(self):   # visit-prep 5, #1668
        """A backup made at schema 67, holding two people's questions drafts (summary_drafts): restored on today's code
        with today's access, schema step 68 runs on it inside the restore, so the draft of the one who may still see the
        profile is their own private item in the general visit prep (its sealed text as it was), the draft of the one
        whose access ended since goes with it, and the drafts table is gone."""
        pws = {"val": "val's fictional passphrase, long enough", "lee": "lee's fictional passphrase, long enough"}
        db = dbm.connect()
        uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in pws.items()}
        db.close()
        pid = self.pid

        def clean():
            db = dbm.connect()
            for n in pws:
                accounts.remove(db, uid[n])
            db.close()
        self.addCleanup(clean)
        for n in pws:
            self.assertEqual(self.robin.put(f"/api/profiles/{pid}/members", json={"username": n, "role": "viewer"}, headers=H).status_code, 200)
        out = os.path.join(TMP, "made-prep5")
        self.addCleanup(shutil.rmtree, out, True)
        src = backup.create(out)
        with tarfile.open(src, "r:gz") as tar:
            items = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
        # the backup's database as schema 67 left it: the drafts table, its index and trigger, a draft each, no visit
        # prep items of theirs
        dbp = os.path.join(TMP, "prep5-67.db")
        with open(dbp, "wb") as f:
            f.write(items["sanguity.db"])
        con = sqlite3.connect(dbp, isolation_level=None)
        con.executescript("""
            CREATE TABLE summary_drafts(
                id INTEGER PRIMARY KEY,
                profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                sealed TEXT NOT NULL,
                changed INTEGER NOT NULL,
                UNIQUE(profile_id, user_id));
            CREATE INDEX summary_drafts_user ON summary_drafts(user_id);
            CREATE TRIGGER summary_drafts_unshared AFTER DELETE ON memberships BEGIN
                DELETE FROM summary_drafts WHERE profile_id=OLD.profile_id AND user_id=OLD.user_id;
            END;""")
        drafts = {"val": "Ask about iron? (fictional)\nFasting next time?", "lee": "lee's question (fictional)"}
        for n, text in drafts.items():
            con.execute("INSERT INTO summary_drafts(profile_id, user_id, sealed, changed) VALUES(?, ?, ?, 7)",
                        (pid, uid[n], crypto.enc(json.dumps(text))))
        con.execute("DELETE FROM visit_prep_items WHERE profile_id=? AND private_to IN (?, ?)", (pid, uid["val"], uid["lee"]))
        # nor what later steps made: their tables (step OFF's, #156), never one schema 67 has (step LOOK makes edits again
        # under another name, gone by then, and makes it again on the way up, #1671); their indexes, then their columns
        # (step SHR's internet, #1339; DOC-3's rules_run, #1402)
        at67 = sqlite3.connect(":memory:")
        for sql in dbm.SCHEMA[:67]:
            at67.executescript(sql)
        had = {n for (n,) in at67.execute("SELECT name FROM sqlite_master")}
        at67.close()
        later = "".join(dbm.SCHEMA[68:])
        for t in re.findall(r"CREATE TABLE (\w+)", later):
            if t not in had:
                con.execute(f'DROP TABLE IF EXISTS "{t}"')
        for i in re.findall(r"CREATE (?:UNIQUE )?INDEX (\w+)", later):
            if i not in had:
                con.execute(f'DROP INDEX IF EXISTS "{i}"')
        for t, c in re.findall(r"ALTER TABLE (\w+) ADD COLUMN (\w+)", later):
            if t in had:
                con.execute(f'ALTER TABLE "{t}" DROP COLUMN "{c}"')
        con.execute("PRAGMA user_version=67")
        con.close()
        old = read(dbp)
        os.remove(dbp)
        manifest = json.loads(items["manifest.json"])
        manifest.update(schema=67, files={**manifest["files"], "sanguity.db": hashlib.sha256(old).hexdigest()}, counts=None)
        made = os.path.join(TMP, "prep5-67.tar.gz")
        self.addCleanup(lambda: os.path.exists(made) and os.remove(made))
        with tarfile.open(made, "w:gz") as tar:
            for name, data in {**items, "sanguity.db": old, "manifest.json": json.dumps(resealed(manifest)).encode()}.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        self.assertEqual(self.robin.delete(f"/api/profiles/{pid}/members/{uid['lee']}", headers=H).status_code, 200)

        said, con = self.restore_into(os.path.join(TMP, "restored-prep5"), made, today=True)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(con.execute("SELECT name FROM sqlite_master WHERE name LIKE 'summary_drafts%'").fetchall(), [])
        got = [(to, by, at, prep, pos, json.loads(crypto.dec(b))) for to, by, at, prep, pos, b in con.execute(
            "SELECT private_to, created_by, created, prep_id, position, body FROM visit_prep_items WHERE profile_id=? AND private_to IN (?, ?)",
            (pid, uid["val"], uid["lee"]))]
        self.assertEqual(got, [(uid["val"], uid["val"], 7, None, -1, drafts["val"])], "val's draft hers, in the general prep; lee's gone")

    def test_13s_a_restore_keeps_todays_internet_marks(self):   # sharing-port 2, #1339
        """share_links and calendar_feeds are access (ACCESS_TABLES): a restore keeps today's rows, their internet mark
        (step SHR) with them, whatever the backup's was."""
        robin = self.uids["robin"]
        db = dbm.connect()
        pid = prof.create_profile(db, "Sharing port (fictional)", owner_id=robin)
        db.close()

        def clean():
            db = dbm.connect()
            prof.delete_profile(db, pid)
            db.close()
        self.addCleanup(clean)
        lid = self.robin.post(f"/api/profiles/{pid}/links", json={"sections": ["journal"], "hours": 168}, headers=H).json()["link"]["id"]
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/calendar", json={"tz": "UTC"}, headers=H).status_code, 200)
        db = dbm.connect()
        db.execute("UPDATE share_links SET internet=1 WHERE id=?", (lid,))   # marked when the backup was made
        db.close()
        out = os.path.join(TMP, "made-shr")
        self.addCleanup(shutil.rmtree, out, True)
        path = backup.create(out)
        db = dbm.connect()
        db.execute("UPDATE share_links SET internet=0 WHERE id=?", (lid,))   # unmarked since
        db.execute("UPDATE calendar_feeds SET internet=1 WHERE profile_id=? AND user_id=?", (pid, robin))   # marked since
        db.close()
        said, con = self.restore_into(os.path.join(TMP, "restored-shr"), path, today=True)
        self.assertEqual(con.execute("SELECT internet FROM share_links WHERE id=?", (lid,)).fetchone(), (0,))
        self.assertEqual(con.execute("SELECT internet FROM calendar_feeds WHERE profile_id=? AND user_id=?", (pid, robin)).fetchone(), (1,))

    def test_13g_a_restore_keeps_todays_activity_and_logs_itself(self):   # #1522
        """A restore that keeps today's access keeps the activity log's entries made since the backup (a viewer removed,
        the records opened, an account event), each with its actor, but not those of a profile made since (it isn't in
        the backup); and it logs itself, by the command line, naming the backup. Disaster recovery logs itself too."""
        from server import activity
        pw = "wes's fictional passphrase, long enough"
        db = dbm.connect()
        wes = accounts.create(db, "wes", password=pw)[0]
        db.close()
        pid, robin, ada = self.pid, self.uids["robin"], self.uids["ada"]
        self.assertEqual(self.robin.put(f"/api/profiles/{pid}/members", json={"username": "wes", "role": "viewer"}, headers=H).status_code, 200)
        viewer = client()
        self.assertEqual(viewer.post("/api/login", json={"username": "wes", "password": pw}, headers=H).status_code, 200)
        path = backup.create(os.path.join(TMP, "backups-1522"))
        db = dbm.connect()
        last = db.execute("SELECT MAX(id) FROM activity").fetchone()[0]
        db.close()

        # since the backup: the viewer opens the records, then is removed; an account event; a profile made, and logged
        self.assertEqual(viewer.get(f"/api/profiles/{pid}/data").status_code, 200)
        self.assertEqual(self.robin.delete(f"/api/profiles/{pid}/members/{wes}", headers=H).status_code, 200)
        db = dbm.connect()
        new_pid = prof.create_profile(db, "Made after 1522 (fictional)", owner_id=robin)
        activity.log(db, "rename", {"id": robin, "username": "robin"}, new_pid, {"from": "a", "to": "b"})
        activity.log(db, "settings.install", {"id": ada, "username": "ada"}, None, {"setting": "x", "label": "X"})
        uma = accounts.create(db, "uma", password="uma's fictional passphrase, long enough")[0]   # an account made since
        activity.log(db, "password", {"id": uma, "username": "uma"})
        since = [tuple(r) for r in db.execute("SELECT id, profile_id, actor_id, actor, action FROM activity WHERE id > ? "
                                              "AND (profile_id IS NULL OR profile_id = ?) ORDER BY id", (last, pid))]
        db.close()
        for row in ((pid, wes, "wes", "view"), (pid, robin, "robin", "unshare"), (None, ada, "ada", "settings.install"),
                    (None, uma, "uma", "password")):
            self.assertIn(row, [r[1:] for r in since])

        def dangling(con):   # an entry whose account isn't one of today's (written with foreign keys off)
            con.execute("INSERT INTO activity(at, actor_id, actor, action) VALUES(0, 999999, 'gone (fictional)', 'password')")
        said, con = self.restore_into(os.path.join(TMP, "restored-1522"), path, today=True, change=dangling)
        rows = [tuple(r) for r in con.execute("SELECT id, profile_id, actor_id, actor, action FROM activity WHERE id > ? "
                                              "ORDER BY id", (last,))]
        self.assertEqual(rows[:-2], since, "today's entries since the backup, with their actors (an account made since "
                                           "included, as it's one of today's); none of the profile made since")
        self.assertEqual(rows[-2][1:], (None, None, "gone (fictional)", "password"), "no account: none, the name kept")
        name = os.path.basename(path)
        self.assertEqual(rows[-1][1:], (None, None, "command line", "backup.restore"))
        detail = con.execute("SELECT detail FROM activity WHERE id=?", (rows[-1][0],)).fetchone()[0]
        self.assertEqual(json.loads(crypto.dec(detail)), {"name": name, "kept": True})
        self.assertEqual(con.execute("SELECT COUNT(*) FROM activity WHERE profile_id=?", (new_pid,)).fetchone()[0], 0)
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

        # disaster recovery: nothing of today's to keep, and the restore logged all the same
        said, con = self.restore_into(os.path.join(TMP, "restored-1522-none"), path)
        got = con.execute("SELECT actor, action, detail FROM activity ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(got[:2], ("command line", "backup.restore"))
        self.assertEqual(json.loads(crypto.dec(got[2])), {"name": name, "kept": False})
        self.assertEqual(con.execute("SELECT COUNT(*) FROM activity WHERE id > ?", (last,)).fetchone()[0], 1)
        db = dbm.connect()
        prof.delete_profile(db, new_pid)
        for u in (wes, uma):
            accounts.remove(db, u)
        db.close()

    def test_13i_a_restore_keeps_todays_update_history(self):   # updater 2, #1598
        """The install's update history is today's, as its access is: a restore keeps today's update_runs whole (the
        backup's rows replaced: they'd say a run is under way that ended since) and today's freeze, or none; the asker's
        account where it's one of today's. Disaster recovery keeps the backup's, its freeze too."""
        from server import updater
        db = dbm.connect()
        ada = self.uids["ada"]
        r1, r2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
        ins = ("INSERT INTO update_runs(run, from_version, to_version, state, backup, created_by, created_name, created) "
               "VALUES(?, '9.0.0', '9.0.1', ?, ?, ?, 'ada', 1)")
        db.execute(ins, (r1, "backing_up", "sanguity-backup-20261218-031500.tar.gz", ada))
        updater.freeze(db, r1, "9.0.1")
        db.commit()
        db.close()
        try:
            path = backup.create(os.path.join(TMP, "backups-1598"))
            db = dbm.connect()
            db.execute("UPDATE update_runs SET state='done', finished=2 WHERE run=?", (r1,))
            db.execute(ins, (r2, "failed", None, ada))
            updater.thaw(db)
            db.commit()
            db.close()

            said, con = self.restore_into(os.path.join(TMP, "restored-1598"), path, today=True)
            self.assertEqual([tuple(r) for r in con.execute("SELECT run, state, created_by FROM update_runs ORDER BY id")],
                             [(r1, "done", ada), (r2, "failed", ada)], "today's history, whole")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM meta WHERE k='update.freeze'").fetchone()[0], 0,
                             "today's freeze: none")
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

            def gone(con):   # today's row by an account that isn't in the backup (written with foreign keys off)
                con.execute("UPDATE update_runs SET created_by=999999 WHERE run=?", (r2,))
            said, con = self.restore_into(os.path.join(TMP, "restored-1598-gone"), path, today=True, change=gone)
            self.assertEqual([tuple(r) for r in con.execute("SELECT run, created_by, created_name FROM update_runs ORDER BY id")],
                             [(r1, ada, "ada"), (r2, None, "ada")], "no account: none, the name kept")

            said, con = self.restore_into(os.path.join(TMP, "restored-1598-none"), path)   # disaster recovery
            self.assertEqual([tuple(r) for r in con.execute("SELECT run, state FROM update_runs ORDER BY id")],
                             [(r1, "backing_up")], "the backup's")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM meta WHERE k='update.freeze'").fetchone()[0], 1,
                             "the backup's freeze")
        finally:
            db = dbm.connect()
            db.execute("DELETE FROM update_runs")
            updater.thaw(db)
            db.commit()
            db.close()

    def test_14_a_restore_keeps_todays_connected_sources(self):
        """A connected source's sign-in is access too (#917): a restore takes the connections and the vendors' apps as
        they are now. One disconnected since stays so, its refresh token not brought back and what it read (its store)
        dropped; one still connected keeps today's tokens and choices and the backup's place in what it pulled (its
        cursor), so it pulls again what came since; one connected since is kept, to pull from the start (what it
        brought isn't in the backup); a deleted profile's comes back disconnected, its store dropped; a vendor's app
        removed since is gone, one added since is there, each with today's client secret."""
        from server import sync
        robin, far = self.uids["robin"], dbm.now() + 10**6   # never due: the app's sync thread leaves them alone
        token = lambda refresh: crypto.enc(json.dumps({"refresh": refresh, "access": "a", "token_url": "https://fhir.example.test/token"}))
        db = dbm.connect()
        pid = prof.create_profile(db, "Connected (fictional)", owner_id=robin)
        gone_pid = prof.create_profile(db, "Connected, deleted after (fictional)", owner_id=robin)

        def app(n, secret):
            return db.execute("""INSERT INTO smart_clients(name, vendor, issuer, client_id, secret, auth, scopes, created)
                                 VALUES(?, 'epic', ?, ?, ?, 'confidential', 'patient/*.read', 0)""",
                              (f"Fictional portal {n}", f"https://fhir-{n}.example.test/r4", f"app-{n}", crypto.enc(secret))).lastrowid

        def connect(p, k, refresh):
            return db.execute("""INSERT INTO connections(profile_id, client_id, source, issuer, fhir_base, patient, credential,
                                 secret, scopes, expires, state, cursor, next_sync, created, created_by)
                                 VALUES(?, ?, 'Fictional portal', 'https://fhir.example.test/r4', 'https://fhir.example.test/r4', ?,
                                 'refresh', ?, 'patient/*.read', 0, 'active', '{"at": "then"}', ?, 0, ?)""",
                              (p, k, crypto.enc("pat-1"), token(refresh), far, robin)).lastrowid
        kept_app, removed_app = app("a", "app secret then"), app("b", "app secret then")
        dropped, kept, with_profile = connect(pid, kept_app, "refresh one"), connect(pid, kept_app, "refresh two"), \
            connect(gone_pid, removed_app, "refresh three")
        db.close()
        for p, c in ((pid, dropped), (pid, kept), (gone_pid, with_profile)):
            sync._save_store(p, c, {"resources": {"Observation/1": {"resourceType": "Observation", "id": "1"}}})
        path = backup.create(os.path.join(TMP, "backups-917c"))

        # after the backup: one disconnected, one's refresh token rotated and pulled on, a profile with one deleted, a
        # vendor's app removed, another's secret changed, a new app and a new connection
        db = dbm.connect()
        db.execute("UPDATE connections SET state='disconnected', secret=NULL, patient=NULL, disconnected=? WHERE id=?", (dbm.now(), dropped))
        sync.forget_store(pid, dropped)
        db.execute("""UPDATE connections SET secret=?, cursor='{"at": "now"}', last_sync=?, kinds='["labs"]' WHERE id=?""",
                   (token("refresh two, rotated"), dbm.now(), kept))
        prof.delete_profile(db, gone_pid)
        db.execute("DELETE FROM smart_clients WHERE id=?", (removed_app,))
        db.execute("UPDATE smart_clients SET secret=? WHERE id=?", (crypto.enc("app secret now"), kept_app))
        new_app = app("c", "app secret new")
        new = connect(pid, new_app, "refresh new")
        db.execute("""UPDATE connections SET cursor='{"at": "now"}', last_sync=? WHERE id=?""", (dbm.now(), new))
        db.close()

        said, con = self.restore_into(os.path.join(TMP, "restored-917c"), path, today=True)
        rows = {r[0]: r[1:] for r in con.execute("SELECT id, state, secret, patient, cursor, kinds, last_sync, first_job FROM connections")}
        refresh = lambda v: json.loads(crypto.dec(v))["refresh"] if v else None
        self.assertEqual((rows[dropped][0], rows[dropped][1], rows[dropped][2]), ("disconnected", None, None),
                         "disconnected since: its refresh token not brought back")
        self.assertEqual((rows[kept][0], refresh(rows[kept][1]), rows[kept][3], rows[kept][4]),
                         ("active", "refresh two, rotated", '{"at": "then"}', '["labs"]'),
                         "today's tokens and choices, the backup's cursor: it pulls again what came since")
        self.assertEqual((rows[new][0], refresh(rows[new][1]), rows[new][3], rows[new][5], rows[new][6]),
                         ("active", "refresh new", None, None, None), "connected since: kept, to pull from the start")
        self.assertEqual((rows[with_profile][0], rows[with_profile][1]), ("disconnected", None), "a deleted profile's")
        apps = {r[0]: crypto.dec(r[1]) for r in con.execute("SELECT id, secret FROM smart_clients")}
        self.assertEqual(apps, {kept_app: "app secret now", new_app: "app secret new"})
        store = lambda p, c: os.path.join(TMP, "restored-917c", "profiles", str(p), "connections", str(c))
        self.assertTrue(os.path.isfile(store(pid, kept)))
        for p, c in ((pid, dropped), (gone_pid, with_profile)):
            self.assertFalse(os.path.exists(store(p, c)), (p, c))
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertIn("connected sources' sign-ins were kept", said)
        db = dbm.connect()
        prof.delete_profile(db, pid)
        db.execute("DELETE FROM smart_clients WHERE id IN (?, ?)", (kept_app, new_app))
        db.close()

    def test_15_a_restore_and_the_access_the_pass_made(self):
        """#917's restore beside the pass's other access fixes. An account's wrong authenticator codes since its last
        right one (users.totp_fails, #928) are today's, as the rest of its row is: codes stopped since stay stopped, and
        working again since (a recovery code used) stay working. A phone upload secret taken away since with its
        maker's access (#929: the profile's _watch.receiver settings row, which the receiver's secrets file is written
        from) stays away, in the database and in that file. The lab-name matches reviews made (labmaps, each its
        profile's own since #927, keyed with it) are records, not access: each is what an import of that profile chose,
        forgotten with that import's Undo, and only the backup's imports are restored, so they're the backup's, each
        still its own profile's."""
        from server import labmap, watch_keys
        pws = {"noa": "noa's fictional passphrase, long enough", "uri": "uri's fictional passphrase, long enough"}
        robin = self.uids["robin"]
        db = dbm.connect()
        uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in pws.items()}
        for n in pws:
            db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), uid[n]))
        db.execute("UPDATE users SET totp_fails=? WHERE id=?", (twofactor.STOP_AFTER, uid["uri"]))   # stopped at the backup
        pid = prof.create_profile(db, "Phone and matches (fictional)", owner_id=robin)
        other = prof.create_profile(db, "Another's matches (fictional)", owner_id=robin)
        db.close()
        self.assertEqual(self.robin.put(f"/api/profiles/{pid}/members", json={"username": "noa", "role": "editor"}, headers=H).status_code, 200)
        db = dbm.connect()   # the secret noa made (as watch_keys.rotate keeps it), for her phone
        db.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', ?, ?, 0)",
                   (pid, crypto.enc(json.dumps({"secret": "noa's", "slot": str(pid), "created": 0, "by": uid["noa"]}))))

        def match(p, name):   # a review's choice, as labmap.remember keeps it: the profile's own, keyed with it
            return db.execute("""INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, checked,
                                 profile_id) VALUES(?, 'fhir', ?, ?, ?, 'robin', 0, 0, ?)""",
                              (labmap.lookup("fhir", name, "mg/dL", "", p), crypto.enc(json.dumps({"name": name, "unit": "mg/dL", "loinc": ""})),
                               crypto.enc("Glucose"), robin, p)).lastrowid
        kept = match(pid, "Glucose, fasting (fictional)")
        db.close()
        path = backup.create(os.path.join(TMP, "backups-917a"))

        # after the backup: noa's codes stop and uri's work again; noa is removed, and her secret goes with her access;
        # the match is forgotten, and another profile's made
        db = dbm.connect()
        db.execute("UPDATE users SET totp_fails=? WHERE id=?", (twofactor.STOP_AFTER, uid["noa"]))
        accounts.code_right(db, uid["uri"])
        db.close()
        live_keys = os.path.join(TMP, "keys-917a", "receiver-secrets.json")
        os.makedirs(os.path.dirname(live_keys))
        with mock.patch.object(config, "WATCH_KEYS", live_keys):
            self.assertEqual(self.robin.delete(f"/api/profiles/{pid}/members/{uid['noa']}", headers=H).status_code, 200)
        self.assertNotIn(pid, {x["profile"] for x in json.loads(crypto.read_file(live_keys))["profiles"]})
        db = dbm.connect()
        self.assertIsNone(watch_keys.maker(db, pid))
        labmap.remove(db, kept)
        since = match(other, "Glucose (fictional)")
        db.close()

        folder = os.path.join(TMP, "restored-917a")
        said, con = self.restore_into(folder, path, today=True)
        self.assertIn("phone upload secrets", said)
        self.assertEqual(dict(con.execute("SELECT username, totp_fails FROM users WHERE username IN ('noa', 'uri')").fetchall()),
                         {"noa": twofactor.STOP_AFTER, "uri": 0}, "today's: noa's codes stay stopped, uri's working")
        self.assertIsNone(con.execute("SELECT 1 FROM settings WHERE key='_watch.receiver' AND profile_id=?", (pid,)).fetchone(),
                          "the secret noa made, gone with her access, isn't brought back")
        keys = os.path.join(TMP, "restored-917a-keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(keys))
        with mock.patch.multiple(config, DB_PATH=os.path.join(folder, "sanguity.db"), WATCH_KEYS=keys):
            restored = dbm.connect()
            try:
                watch_keys.publish(restored)   # as the app writes it when it starts on the restored database
            finally:
                restored.close()
        self.assertNotIn(pid, {x["profile"] for x in json.loads(crypto.read_file(keys))["profiles"]})
        mine = lambda c: {r[0]: tuple(r[1:]) for r in c.execute("SELECT id, profile_id, lookup FROM labmaps WHERE profile_id IN (?, ?)",
                                                                 (pid, other))}
        self.assertEqual(mine(con), {kept: (pid, labmap.lookup("fhir", "Glucose, fasting (fictional)", "mg/dL", "", pid))},
                         "the backup's matches, each its own profile's: records, not access")
        self.assertNotIn(since, mine(con))
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        # what the backup itself holds, as a restore with no database to keep access from shows: her secret, uri's
        # codes stopped and noa's working
        _, con = self.restore_into(os.path.join(TMP, "restored-917a-none"), path)
        self.assertIsNotNone(con.execute("SELECT 1 FROM settings WHERE key='_watch.receiver' AND profile_id=?", (pid,)).fetchone())
        self.assertEqual(dict(con.execute("SELECT username, totp_fails FROM users WHERE username IN ('noa', 'uri')").fetchall()),
                         {"noa": 0, "uri": twofactor.STOP_AFTER})
        db = dbm.connect()
        for p in (pid, other):
            prof.delete_profile(db, p)
        for n in pws:
            accounts.remove(db, uid[n])
        db.close()

    def test_16_a_restore_and_records_updated_in_place(self):
        """#920 beside #917's restore (records only, the backup's): a portal's FHIR export and an insurer's claims
        spreadsheet uploaded, the backup made, then their next files, the medication stopped, the problem resolved and the
        claim processed, each updated in place (sync_changes keeping what they were, for the Undo). Restored, the records
        are the backup's: the medication current, the problem active, the claim pending, nothing of the later imports
        left, their changes' rows with them. And those next files, read against the restored database, again update the
        three in place, nothing added beside them."""
        from server import importers, preview, records
        robin = self.uids["robin"]

        def bundle(*resources):
            return json.dumps({"resourceType": "Bundle", "type": "collection",
                               "entry": [{"fullUrl": f"https://portal.example/fhir/{r['resourceType']}/{r['id']}", "resource": r} for r in resources]})
        status = lambda code: {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": code}]}   # noqa: E731
        pat = {"resourceType": "Patient", "id": "p1", "name": [{"family": "Example", "given": ["Pat"]}], "birthDate": "1980-02-02"}
        med = {"resourceType": "MedicationRequest", "id": "mr-1", "status": "active", "intent": "order", "subject": {"reference": "Patient/p1"},
               "medicationCodeableConcept": {"text": "Metoprolol succinate 25 mg tablet"}, "authoredOn": "2026-03-01"}
        cond = {"resourceType": "Condition", "id": "c-1", "subject": {"reference": "Patient/p1"}, "code": {"text": "Atrial fibrillation"},
                "clinicalStatus": status("active"), "onsetDateTime": "2026-02-20", "recordedDate": "2026-02-20"}
        head = "Claim Number,Date of Service,Provider,Description,Amount Billed,Plan Paid,You Owe,Claim Status,Insurer\n"
        claim = lambda paid, owe, st: f"C-1001,2026-09-28,Lakeside Family Medicine (fictional),Office visit,180.00,{paid},{owe},{st},Example Health Plan (fictional)\n"   # noqa: E731
        later_files = {"portal-2026-11.json": bundle(pat, {**med, "status": "stopped"},
                                                     {**cond, "clinicalStatus": status("resolved"), "abatementDateTime": "2026-10-15"}),
                       "claims-2026-11.csv": head + claim("120.00", "45.00", "Processed")}
        db = dbm.connect()
        pid = prof.create_profile(db, "Updated in place (fictional)", owner_id=robin)
        db.close()

        def imported(name, body):   # uploaded, read and saved, as the import page does
            p = f"/api/profiles/{pid}"
            up = self.robin.post(p + "/uploads", headers=H).json()["id"]
            self.assertEqual(self.robin.put(f"{p}/uploads/{up}/files", params={"path": name}, content=body.encode(),
                                            headers={**H, "Content-Type": "application/octet-stream"}).status_code, 200)
            self.assertEqual(self.robin.post(f"{p}/uploads/{up}/finish", headers=H).status_code, 200)
            jid = self.robin.post(f"{p}/uploads/{up}/import", json={}, headers=H).json()["id"]

            def until(states):
                end = time.time() + 30
                while time.time() < end:
                    j = self.robin.get(f"{p}/jobs/{jid}").json()
                    if j["state"] in states:
                        return j
                    time.sleep(0.05)
                self.fail(f"job {jid} never reached {states}")
            self.assertEqual(until(("preview", "failed"))["state"], "preview")
            self.assertEqual(self.robin.post(f"{p}/jobs/{jid}/confirm", json={"keep": []}, headers=H).status_code, 202)
            j = until(("done", "failed", "discarded"))
            self.assertEqual(j["state"], "done", j)
            return j

        def said(d):
            return ([(m["name"], m["spans"][-1]["open"]) for m in d.get("medications") or []],
                    [(x.get("name"), x.get("status")) for x in d.get("problems") or []],
                    [(c["title"], c["paid"], c["owe"], c["status"]) for c in d.get("costs") or []])
        imported("portal-2026-03.json", bundle(pat, med, cond))
        imported("claims-2026-10.csv", head + claim("0.00", "0.00", "Pending"))
        path = backup.create(os.path.join(TMP, "backups-920"))
        later = [imported(name, body) for name, body in later_files.items()]
        self.assertEqual([j["counts"].get("changed") for j in later], [2, 1], later)
        sent = []   # each later file as its importer reads it
        for name, body in later_files.items():
            d = tempfile.mkdtemp(dir=TMP)
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(body)
            out = importers.run(importers.files_in(d))
            sent.append((out["importer"], out["data"]))
        db = dbm.connect()
        self.assertEqual(said(records.assemble(db, pid)), ([("Metoprolol succinate 25 mg tablet", False)], [("Atrial fibrillation", "Resolved")],
                                                           [("Office visit", 120.0, 45.0, "Processed")]))
        self.assertEqual([preview.changes(preview.find(db, pid, fmt, data)) for fmt, data in sent], [0, 0], "today: they say it already")
        db.close()

        folder = os.path.join(TMP, "restored-920")
        _, con = self.restore_into(folder, path, today=True)
        for j in later:
            self.assertIsNone(con.execute("SELECT 1 FROM imports WHERE id=?", (j["import_id"],)).fetchone(), "the later imports aren't the backup's")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM sync_changes WHERE import_id=?", (j["import_id"],)).fetchone()[0], 0)
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        with mock.patch.multiple(config, DB_PATH=os.path.join(folder, "sanguity.db"), DATA_DIR=folder):
            restored = dbm.connect()
            try:
                self.assertEqual(said(records.assemble(restored, pid)), ([("Metoprolol succinate 25 mg tablet", True)], [("Atrial fibrillation", "Active")],
                                                                         [("Office visit", 0.0, 0.0, "Pending")]),
                                 "the backup's records: the medication current, the problem active, the claim pending")
                self.assertEqual([preview.changes(preview.find(restored, pid, fmt, data)) for fmt, data in sent], [2, 1],
                                 "the next files update the three in place again, nothing added beside")
            finally:
                restored.close()
        db = dbm.connect()
        prof.delete_profile(db, pid)
        db.close()

    def test_17_a_restore_over_a_damaged_database(self):   # #958
        """Today's database damaged, the reason many restores are made: not a database at all, or its pages overwritten.
        It can't be read, so it's as if there were none: the restore goes ahead with the backup's access and says why,
        the damaged file kept with what it replaced. The phone data is staged only once the restore will go ahead: one
        that fails leaves no watch-restored folder, and nothing for the receiver."""
        path = backup.create(os.path.join(TMP, "backups-958"))

        def garbage(p):
            with open(p, "r+b") as f:
                f.write(os.urandom(4096))

        def pages(p):
            size = os.path.getsize(p)
            with open(p, "r+b") as f:
                f.seek(4096)
                f.write(os.urandom(min(size - 4096, 64 * 4096)))
        for label, damage in (("garbage", garbage), ("pages", pages)):
            folder = os.path.join(TMP, f"restored-958-{label}")
            said, con = self.restore_into(folder, path, today=True, damage=damage)
            self.assertIn("The database it replaced can't be read", said, label)
            self.assertIn("are the backup's, as they were on", said, label)
            self.assertTrue({"ada", "robin"} <= {r[0] for r in con.execute("SELECT username FROM users")}, label)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0, label)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok", label)
            aside = [n for n in os.listdir(folder) if n.startswith("before-restore-")]
            self.assertEqual(len(aside), 1, label)
            self.assertTrue(os.path.isfile(os.path.join(folder, aside[0], "sanguity.db")), "the damaged file is kept aside")

        # a restore that fails before anything is replaced stages none of the phone data, either way
        store = os.path.join(TMP, "store-958")
        os.makedirs(store)
        w = sqlite3.connect(":memory:")
        w.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
        w.commit()
        with open(os.path.join(store, "watch.db"), "wb") as f:
            f.write(crypto.seal(w.serialize()))
        w.close()
        with mock.patch.object(config, "WATCH_STORE", store):
            wpath = backup.create(os.path.join(TMP, "backups-958w"))
        self.assertIn("watch/watch.db", backup.verify(wpath)["files"])
        folder, keys = os.path.join(TMP, "restored-958w"), os.path.join(TMP, "keys-958")
        os.makedirs(folder)
        os.makedirs(keys)
        shutil.copy(os.path.join(DATA, "sanguity.db"), folder)
        for where in (os.path.join(TMP, "no-keys-958", "receiver-secrets.json"), os.path.join(keys, "receiver-secrets.json")):
            with mock.patch.object(backup, "_app_is_running", return_value=False), \
                    mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db"), WATCH_KEYS=where), \
                    mock.patch.object(backup, "_ready", side_effect=RuntimeError("a fictional failure")):
                with self.assertRaises(RuntimeError):
                    backup.restore(wpath)
            self.assertEqual(sorted(os.listdir(folder)), ["sanguity.db"], "nothing left in the data folder")
            self.assertEqual(os.listdir(keys), [], "nothing staged for the receiver")

    def test_18_a_backup_made_without_the_key(self):   # #959
        """server.manage backup with the encryption key missing (a cron line without the key file): the backup is written
        with its files as they are, its row counts left out, as they can't be sealed (#935), and it says so; Check a
        backup, with the key, then says the counts aren't there."""
        saved, dest, out = (config.KEY_FILE, crypto.keyring.path), os.path.join(TMP, "backups-959"), io.StringIO()
        config.KEY_FILE = crypto.keyring.path = os.path.join(TMP, "keys", "no-such-key")
        crypto.keyring.reset()
        try:
            with contextlib.redirect_stdout(out):
                manage.run(["backup", dest])
        finally:
            config.KEY_FILE, crypto.keyring.path = saved
            crypto.keyring.reset()
        [path] = backup.list_backups(dest)
        m = backup.verify(path)
        self.assertIn("counts", m)
        self.assertIsNone(m["counts"])
        self.assertTrue(out.getvalue().startswith("Backup written"), out.getvalue())
        self.assertIn("without its row counts", out.getvalue())
        got = backup.check(path)
        self.assertFalse(got["ok"], got)
        self.assertTrue(any("doesn't say how many rows its database had" in p for p in got["problems"]), got["problems"])
        self.assertTrue(backup.check(backup.create(os.path.join(TMP, "backups-959b")))["ok"], "with the key, as before")


    # ---------------------------------------------------------------- what a restore replaced (#595)

    @staticmethod
    def aside(days_ago, name=None, top=DATA):
        """A before-restore-<time>/ folder as restore() leaves it, made days_ago: a database and a profile's file."""
        t = time.time() - days_ago * 86400
        d = os.path.join(top, name or "before-restore-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(t)))
        os.makedirs(os.path.join(d, "profiles", "9"))
        for p, data in (("sanguity.db", b"a deleted profile's records, sealed"),
                        ("profiles/9/note.bin", b"a deleted profile's document, sealed")):
            with open(os.path.join(d, p), "wb") as f:
                f.write(data)
        os.utime(d, (t, t))
        return d

    def test_19_a_restore_keeps_todays_cycle_tracking(self):   # #964
        """#917 kept today's access through a restore but brought back each profile's cycle tracking with the records:
        turned off after the backup, it was on again once restored, the backup's cycle records with it. As the owner's
        decision extends, each profile's tracking is today's, on or off (its setting, none where today's has none), and
        where today's doesn't keep the cycle records the backup holds (off now, its deletion done or not, or everything
        deleted since) they aren't brought back: an uploaded export's own and those in an Apple Health export uploaded,
        as turning it off deletes them (the receiver deletes its copy, a slot with tracking off, when it starts). One on
        in both keeps them; one turned on since is on. The restore says so, naming no profile. With no database to replace,
        the backup's, said so too."""
        from server import cycle_tracking as ct, records
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        flow = b"hkcategorytypeidentifiermenstrualflow"
        self.assertIn(flow, src.lower())
        robin = self.uids["robin"]
        visit = {"events": [{"id": 1, "t": "2026-05-01T09:00:00", "k": "visit", "title": "Visit (fictional)"}]}
        db = dbm.connect()
        try:
            pids = {n: prof.create_profile(db, f"Cycle {n} (fictional)", owner_id=robin) for n in ("off", "done", "deleted", "on", "kept")}
            iids = {}
            for n in ("off", "done", "deleted", "kept"):   # tracking on at the backup, an export's records kept, one uploaded
                with dbm.transaction(db):
                    ct.turn(db, pids[n], True, robin)
                    iids[n] = records.store(db, pids[n], visit, "upload")
                    self.assertEqual(ct.save_imported(db, pids[n], iids[n], [{"kind": "flow", "day": "2026-05-01", "value": "medium", "app": "Apple Health"}]), 1)
                up = uploads.create(db, pids[n], robin)
                uploads.add_file(db, pids[n], up, "apple_health_export/export.xml", io.BytesIO(src))
                uploads.finish(db, pids[n], up)
        finally:
            db.close()
        path = backup.create(os.path.join(TMP, "backups-964"))
        db = dbm.connect()   # after it: turned off, twice (one's deletion done since, its row gone: #935), everything deleted, on
        try:
            with dbm.transaction(db):
                for n in ("off", "done"):
                    ct.turn(db, pids[n], False, robin)
                ct.delete_all(db, pids["deleted"], robin)
                ct.turn(db, pids["on"], True, robin)
            for n in ("off", "done", "deleted"):
                ct.drop_imported(db, pids[n])
            today = {n: ct.setting(db, p) for n, p in pids.items()}
        finally:
            db.close()
        self.assertEqual({n: v.get("on") for n, v in today.items()}, {"off": False, "done": False, "deleted": True, "on": True, "kept": True})

        def held(folder, con):   # each profile's tracking as restored, and whether its import's and its upload's cycle records are there
            rows = {p: json.loads(crypto.dec(s)) for p, s in con.execute("SELECT profile_id, sealed FROM settings WHERE key='_cycle' AND user_id IS NULL")}
            out = {}
            for n, p in pids.items():
                ups = os.path.join(folder, "profiles", str(p), "uploads")
                files = [os.path.join(d, f) for d, _, fs in os.walk(ups) for f in fs]
                out[n] = (rows.get(p, {}).get("on"), n in iids and os.path.isfile(os.path.join(folder, "profiles", str(p), "watch", "cycle", f"{iids[n]}.json")),
                          any(flow in crypto.read_file(f).lower() for f in files))
            return rows, out
        folder = os.path.join(TMP, "restored-964")
        said, con = self.restore_into(folder, path, today=True,   # its deletion done since: its row gone, as forget_done does
                                      change=lambda c: c.execute("DELETE FROM settings WHERE key='_cycle' AND profile_id=?", (pids["done"],)))
        rows, got = held(folder, con)
        self.assertEqual(got, {"off": (False, False, False), "done": (None, False, False), "deleted": (True, False, False), "on": (True, False, False),
                               "kept": (True, True, True)}, "today's tracking, and the backup's cycle records only where it keeps them")
        self.assertEqual({n: rows.get(p) for n, p in pids.items() if n != "done"}, {n: v for n, v in today.items() if n != "done"}, "today's settings, as they were")
        self.assertIsNone(con.execute("SELECT v FROM meta WHERE k=?", (ct.RESTORED,)).fetchone(), "nothing left to do, nor saying which profiles")
        self.assertIn(manage.CYCLE_KEPT, said)
        self.assertFalse([p for p in pids.values() if f"Profile {p} " in said], "no profile named")

        said, con = self.restore_into(os.path.join(TMP, "restored-964-none"), path)   # disaster recovery: the backup's
        self.assertEqual(held(os.path.join(TMP, "restored-964-none"), con)[1],
                         {"off": (True, True, True), "done": (True, True, True), "deleted": (True, True, True), "on": (None, False, False),
                          "kept": (True, True, True)})
        self.assertIn(manage.CYCLE_THEN, said)
        db = dbm.connect()
        try:
            for p in pids.values():
                prof.delete_profile(db, p)
        finally:
            db.close()

    def test_19b_a_restore_while_a_tracking_setting_cant_be_read(self):
        """Today's setting unreadable isn't tracking turned off: neither the records the backup holds nor today's, set
        aside, are deleted until it can be read, and then as it says. The backup's unreadable, today's off: they go."""
        from server import cycle_tracking as ct, records
        robin, damaged = self.uids["robin"], crypto.FIELD + "abc"
        db = dbm.connect()
        try:
            pids, iids = {n: prof.create_profile(db, f"Unread {n} (fictional)", owner_id=robin) for n in ("on", "off", "then")}, {}
            for n, pid in pids.items():
                with dbm.transaction(db):
                    ct.turn(db, pid, True, robin)
                    iids[n] = records.store(db, pid, {"events": []}, "upload")
                    db.execute("UPDATE imports SET at=at+60 WHERE id=?", (iids[n],))   # after tracking was turned on
                    ct.save_imported(db, pid, iids[n], [{"kind": "flow", "day": "2026-05-01", "value": "medium", "app": "Apple Health"}])
            on = db.execute("SELECT sealed FROM settings WHERE key='_cycle' AND profile_id=?", (pids["then"],)).fetchone()[0]
            db.execute("UPDATE settings SET sealed=? WHERE key='_cycle' AND profile_id=?", (damaged, pids["then"]))
            path = backup.create(os.path.join(TMP, "backups-unread"))
            db.execute("UPDATE settings SET sealed=? WHERE key='_cycle' AND profile_id=?", (on, pids["then"]))
            with dbm.transaction(db):
                for n in ("off", "then"):
                    ct.turn(db, pids[n], False, robin)
            today = {n: db.execute("SELECT sealed FROM settings WHERE key='_cycle' AND profile_id=?", (p,)).fetchone()[0] for n, p in pids.items()}
        finally:
            db.close()
        folder = os.path.join(TMP, "restored-unread")
        mine = {n: os.path.join("profiles", str(p), "watch", "cycle", f"{iids[n]}.json") for n, p in pids.items()}

        def change(con):   # today's: two unreadable, and its own files, which the restore sets aside
            con.executemany("UPDATE settings SET sealed=? WHERE key='_cycle' AND profile_id=?", [(damaged, pids[n]) for n in ("on", "off")])
            for rel in mine.values():
                os.makedirs(os.path.dirname(os.path.join(folder, rel)))
                crypto.write_file(os.path.join(folder, rel), b"[]")
        _, con = self.restore_into(folder, path, today=True, change=change)
        [aside] = [n for n in os.listdir(folder) if n.startswith("before-restore-")]

        def there():
            return {n: [os.path.isfile(os.path.join(folder, d, rel)) for d in ("", aside)] for n, rel in mine.items()}
        # (what this restore itself set aside is left alone until it's finished, whatever the setting: backup._replaced_dir)
        self.assertEqual(there(), {"on": [True, True], "off": [True, True], "then": [False, True]})
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            db = dbm.connect()
            try:
                ct.restored(db)
                self.assertEqual(there()["off"], [True, True], "nor at a start, until it can be read")
                db.executemany("UPDATE settings SET sealed=? WHERE key='_cycle' AND profile_id=?", [(today[n], pids[n]) for n in ("on", "off")])
                self.assertTrue(ct.owed(db, pids["off"]))
                ct.restored(db)
                self.assertFalse(ct.owed(db, pids["off"]))
                self.assertIsNone(dbm.meta_get(db, ct.RESTORED))
            finally:
                db.close()
        self.assertEqual(there()["off"], [False, False])
        self.assertEqual(there()["on"], [True, True], "on all along: kept")
        db = dbm.connect()
        try:
            for p in pids.values():
                prof.delete_profile(db, p)
        finally:
            db.close()

    def test_20_a_restore_keeps_todays_install_settings(self):   # #1005
        """#917 kept today's two-factor rule through a restore, but the install's other settings came back as the backup
        had them: the backup schedule and how many it keeps, the sync defaults, General's. As #917 keeps today's access,
        they're today's, every install setting the registry has (whatever is added to it later: each is changed after
        the backup here, one taken away since, one saved since) and an install-wide value of a profile's setting; the
        restore says so. With no database to replace (disaster recovery) they're the backup's, and the restore names
        them."""
        from server import settings
        keys = [k for k, s in settings.SETTINGS.items() if s.scope == "install"]
        self.assertIn("activity.days", keys)
        self.assertTrue({"sync.staleDays", "sync.attachAuto"} <= set(keys))
        rows = lambda con: sorted(map(tuple, con.execute(f"SELECT key, value FROM settings WHERE {settings.INSTALL_ROWS}")))   # noqa: E731
        meta = lambda con: dict(map(tuple, con.execute("SELECT k, v FROM meta WHERE k IN ('backup.schedule', 'backup.keep')")))   # noqa: E731
        then = keys[:-1] + ["overview.keyLabs"]   # (the last one saved only after the backup; a profile's setting install-wide)
        db = dbm.connect()
        try:
            for k in then:
                db.execute("INSERT INTO settings(key, value, changed) VALUES(?, ?, 0)", (k, json.dumps(f"backup's {k}")))
            backup_jobs.set_schedule(db, "daily", 9)
            backup_ = rows(db)
        finally:
            db.close()
        path = backup.create(os.path.join(TMP, "backups-1005"))

        def now(con):   # each changed since by an admin, one taken away, one saved; the schedule changed
            con.execute(f"UPDATE settings SET value=json_quote('today''s ' || key) WHERE {settings.INSTALL_ROWS}")
            con.execute(f"DELETE FROM settings WHERE key=? AND {settings.INSTALL_ROWS}", (then[0],))
            con.execute("INSERT INTO settings(key, value, changed) VALUES(?, ?, 0)", (keys[-1], json.dumps(f"today's {keys[-1]}")))
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('backup.schedule', 'weekly')")
            con.execute("DELETE FROM meta WHERE k='backup.keep'")
        folder = os.path.join(TMP, "restored-1005")
        said, con = self.restore_into(folder, path, today=True, change=now)
        today = sorted([(k, json.dumps(f"today's {k}")) for k in then[1:] + [keys[-1]]])
        self.assertEqual(rows(con), today)
        self.assertEqual(meta(con), {"backup.schedule": "weekly"})
        self.assertIn(manage.SETTINGS_KEPT, said)
        aside = [n for n in os.listdir(folder) if n.startswith("before-restore-")]
        self.assertEqual(len(aside), 1)

        said, con = self.restore_into(os.path.join(TMP, "restored-1005-none"), path)   # disaster recovery: the backup's
        self.assertEqual((rows(con), meta(con)), (backup_, {"backup.schedule": "daily", "backup.keep": "9"}))
        self.assertIn("The server's own settings are the backup's too, as they were then: ", said)
        for k in then:
            self.assertIn(settings.SETTINGS[k].label, said)
        self.assertIn("the backup schedule (daily, keeping 9)", said)
        self.assertNotIn(manage.SETTINGS_KEPT, said)
        db = dbm.connect()
        try:
            db.execute(f"DELETE FROM settings WHERE {settings.INSTALL_ROWS}")
            backup_jobs.set_schedule(db, "off", backup_jobs.KEEP_DEFAULT)
        finally:
            db.close()

    def test_22_a_restore_keeps_record_ids_and_says_what_a_disaster_recovery_did(self):   # #1104
        """The setup build's files come back with the times they had, so the build isn't loaded again at the first
        start and every record keeps its id (with them the edits, lab-name matches and cost marks made on them). A
        disaster recovery (no database here) says all of it is the backup's, not that today's accounts are kept; it
        leaves no empty before-restore folder (none listed under Backups) and doesn't say data was replaced."""
        src, build = os.path.join(TMP, "linked-1104"), os.path.join(TMP, "linked-1104", "build")
        shutil.copytree(FIXTURE, build)
        ids = lambda con: ([tuple(r) for r in con.execute("SELECT id, origin FROM imports ORDER BY id")],   # noqa: E731
                           [tuple(r) for r in con.execute("SELECT id, import_id FROM events ORDER BY id")])
        with mock.patch.multiple(config, DATA_DIR=src, DB_PATH=os.path.join(src, "sanguity.db"), BUILD_DIR=build,
                                 WATCH_STORE=os.path.join(TMP, "no-store-1104")):
            dbm.init()
            db = dbm.connect()
            try:
                prof.create_profile(db, "Built (fictional)", linked_build=True)
                self.assertEqual(prof.sync_build(db), {})
                before = ids(db)
            finally:
                db.close()
            path = backup.create(os.path.join(TMP, "backups-1104"))
        self.assertTrue(before[1] and before[0][0][1] == "build", before)
        folder = os.path.join(TMP, "restored-1104")
        said, con = self.restore_into(folder, path)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db"),
                                 BUILD_DIR=os.path.join(folder, "build")):
            db = dbm.connect()
            try:
                self.assertEqual(prof.sync_build(db), {})   # what the app's first start does
                self.assertEqual(ids(db), before, "the build was loaded again: every record has a new id")
            finally:
                db.close()
            self.assertEqual(backup.replaced(), [])
        self.assertEqual([n for n in os.listdir(folder) if n.startswith("before-restore-")], [])
        self.assertIn(f"There's no database in {folder}, so restoring puts all of the backup's in place", said)
        self.assertNotIn("keeping today's", said)
        self.assertIn("Restored. There was no data here to replace, so nothing was moved aside.", said)
        self.assertNotIn("The data it replaced", said)

        said, con = self.restore_into(os.path.join(TMP, "restored-1104-today"), path, today=True)   # over today's
        self.assertIn("keeping today's", said)
        self.assertIn("Restored. The data it replaced is in ", said)

    def test_22b_a_restore_keeps_todays_proxy_password(self):   # #1177
        """The outbound proxy's password goes with the proxy (server-settings.json, today's through a restore): a
        restore keeps today's, one saved since or none; disaster recovery takes the backup's and names it."""
        from server import outside
        key = outside.PROXY_PASSWORD_META
        got = lambda con: (con.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone() or [None])[0]   # noqa: E731
        db = dbm.connect()
        try:
            outside.set_proxy_password(db, "the backup's password", "socks5://proxy.lan:1080")
            then = dbm.meta_get(db, key)
        finally:
            db.close()
        try:
            path = backup.create(os.path.join(TMP, "backups-1177p"))
            for today in ("today's sealed password", None):
                said, con = self.restore_into(os.path.join(TMP, f"restored-1177p-{bool(today)}"), path, today=True,
                                              change=lambda con: con.execute("UPDATE meta SET v=? WHERE k=?", (today, key)))
                self.assertEqual(got(con), today, "today's")
            said, con = self.restore_into(os.path.join(TMP, "restored-1177p-none"), path)   # disaster recovery
            self.assertEqual(got(con), then, "the backup's")
            self.assertIn("the outbound proxy's password", said)
        finally:
            db = dbm.connect()
            outside.set_proxy_password(db, "", None)
            db.close()

    def test_22c_the_servers_own_files(self):   # #1177
        """A backup holds server-settings.json and built-in HTTPS's certificate and key (the key sealed with the data
        key, never as it is). A restore over today's database leaves today's alone (none stays none); one onto an
        empty data folder puts the backup's back (the key opened again, readable by the app's user only), and keeps
        one that's there already. Check a backup passes it."""
        from server import server_settings as ss
        with open(ss.path(), encoding="utf-8") as f:
            was = f.read()
        doc = json.loads(was)
        doc["good"] = {**(doc.get("good") or {}), "HTTPS_CERT": "tls/cert.pem", "HTTPS_KEY": "tls/key.pem"}
        cert, key = b"-----BEGIN CERTIFICATE-----\nfictional\n", b"-----BEGIN PRIVATE KEY-----\nfictional key 1177\n"
        os.makedirs(os.path.join(DATA, "tls"), exist_ok=True)
        try:
            for name, data in (("cert.pem", cert), ("key.pem", key)):
                with open(os.path.join(DATA, "tls", name), "wb") as f:
                    f.write(data)
            with open(ss.path(), "w", encoding="utf-8") as f:
                json.dump(doc, f)
            path = backup.create(os.path.join(TMP, "backups-1177s"))
        finally:
            with open(ss.path(), "w", encoding="utf-8") as f:
                f.write(was)
            shutil.rmtree(os.path.join(DATA, "tls"))
        with tarfile.open(path) as tar:
            got = {m.name: tar.extractfile(m).read() for m in tar if m.name.startswith("server/")}
        self.assertEqual(sorted(got), ["server/server-settings.json", "server/tls/cert.pem", "server/tls/key.pem"])
        self.assertEqual(got["server/tls/cert.pem"], cert)
        self.assertTrue(crypto.encrypted(got["server/tls/key.pem"]), "the key sealed")
        self.assertNotIn(b"fictional key", got["server/tls/key.pem"])
        self.assertTrue(backup.check(path)["ok"], backup.check(path)["problems"])

        folder = os.path.join(TMP, "restored-1177s-today")
        said, con = self.restore_into(folder, path, today=True)
        self.assertFalse(os.path.exists(os.path.join(folder, "server-settings.json")), "today's: none")
        self.assertFalse(os.path.exists(os.path.join(folder, "tls")))
        self.assertIn(manage.SETTINGS_KEPT, said)

        folder = os.path.join(TMP, "restored-1177s-none")
        said, con = self.restore_into(folder, path)   # disaster recovery
        for rel, data in (("server-settings.json", json.dumps(doc).encode()), ("tls/cert.pem", cert), ("tls/key.pem", key)):
            with open(os.path.join(folder, rel), "rb") as f:
                self.assertEqual(f.read(), data, rel)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(folder, rel)).st_mode), 0o600, rel)
        self.assertIn("Put back from the backup: server-settings.json, tls/cert.pem, tls/key.pem.", said)

        folder = os.path.join(TMP, "restored-1177s-some")   # disaster recovery, a settings file there already
        os.makedirs(folder)
        with open(os.path.join(folder, "server-settings.json"), "w", encoding="utf-8") as f:
            f.write("{}")
        out = io.StringIO()
        with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(out), \
                mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            manage.run(["restore", path, "--yes"])
        with open(os.path.join(folder, "server-settings.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "{}", "kept")
        self.assertIn("Kept as they are here, not the backup's: server-settings.json.", out.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(folder, "tls", "key.pem")))

    def test_25_a_restore_keeps_todays_offsite_copies(self):   # #156
        """Off-site copies' tables (what was sent to the target and asked of it) and meta (the storage's sign-in, the
        recovery phrase, the older keys, the SFTP server's key, this install's id) describe the target as it is now: a
        restore keeps today's, so an older backup never takes the server back to an older phrase than the one the key
        envelope is under. Disaster recovery takes the backup's, and names the sign-in, the older keys and the host key
        (never the id, and never a secret's value)."""
        sealed = ("offsite.secret", "offsite.recovery", "offsite.keys", "offsite.hostkey")
        self.assertLessEqual(set(sealed) | {"offsite.uid"}, set(backup.INSTALL_META))
        copies = lambda con: [tuple(r) for r in con.execute("SELECT target, name, state FROM offsite_copies ORDER BY id")]   # noqa: E731
        runs = lambda con: [tuple(r) for r in con.execute(   # noqa: E731
            "SELECT kind, origin, state, created_name FROM offsite_runs ORDER BY id")]
        meta = lambda con: {k: crypto.dec(v) if k in sealed else v for k, v in con.execute(   # noqa: E731
            "SELECT k, v FROM meta WHERE k LIKE 'offsite.%'")}
        add_copy = ("INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state) "
                    "VALUES(?, ?, 9, ?, '0a0b0c0d', 1, 'present')")
        first, later = "sanguity-backup-20261201-030000.tar.gz", "sanguity-backup-20261210-030000.tar.gz"
        db = dbm.connect()
        try:
            db.execute(add_copy, ("a" * 64, first, "b" * 64))
            db.execute("INSERT INTO offsite_runs(kind, origin, state, created_name, created) "
                       "VALUES('upload', 'schedule', 'done', 'scheduled backup', 1)")
            for k in sealed:
                dbm.meta_set(db, k, crypto.enc(f"backup's {k}"))
            dbm.meta_set(db, "offsite.uid", "backup's uid")
        finally:
            db.close()

        def now(con):   # since the backup: its copy deleted at the target, another sent, a prune asked for, all new
            con.execute("UPDATE offsite_copies SET state='deleted', gone=2")
            con.execute(add_copy, ("a" * 64, later, "c" * 64))
            con.execute("INSERT INTO offsite_runs(kind, origin, state, created_by, created_name, created) "
                        "VALUES('prune', 'manual', 'failed', ?, 'ada', 2)", (self.uids["ada"],))
            for k in sealed:
                con.execute("UPDATE meta SET v=? WHERE k=?", (crypto.enc(f"today's {k}"), k))
            con.execute("UPDATE meta SET v=? WHERE k='offsite.uid'", ("today's uid",))
        try:
            path = backup.create(os.path.join(TMP, "backups-156"))
            said, con = self.restore_into(os.path.join(TMP, "restored-156"), path, today=True, change=now)
            self.assertEqual(copies(con), [("a" * 64, first, "deleted"), ("a" * 64, later, "present")])
            self.assertEqual(runs(con), [("upload", "schedule", "done", "scheduled backup"), ("prune", "manual", "failed", "ada")])
            self.assertEqual(con.execute("SELECT created_by FROM offsite_runs WHERE kind='prune'").fetchone()[0], self.uids["ada"])
            self.assertEqual(meta(con), {**{k: f"today's {k}" for k in sealed}, "offsite.uid": "today's uid"})
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertNotIn(manage.OFFSITE_PHRASE_THEN, said)

            said, con = self.restore_into(os.path.join(TMP, "restored-156-none"), path)   # disaster recovery
            self.assertEqual(copies(con), [("a" * 64, first, "present")])
            self.assertEqual(runs(con), [("upload", "schedule", "done", "scheduled backup")])
            got = meta(con)
            for k in ("offsite.secret", "offsite.keys", "offsite.hostkey"):
                self.assertEqual(got[k], f"backup's {k}", k)
            for name in ("the off-site storage's sign-in", "the older keys off-site copies need", "the off-site SFTP server's key"):
                self.assertIn(name, said)
            for value in ["backup's uid", "uid"] + [f"backup's {k}" for k in sealed]:
                self.assertNotIn(value, said)
            # (#156, owner Q4 b) but not the backup's id or recovery phrase: this install is another writer to the key
            # envelope (the writer lease tells it from the old server), and never puts it under an older phrase; the
            # restore asks for a new one
            self.assertNotIn("offsite.uid", got)
            self.assertNotIn("offsite.recovery", got)
            self.assertIn(manage.OFFSITE_PHRASE_THEN, said)
            self.assertNotIn("the backup schedule", said, "off-site keys alone are no backup schedule")
            self.assertEqual(manage.OFFSITE_PHRASE_THEN,
                             "The recovery phrase for off-site copies wasn't brought back with the backup: it may be older "
                             "than the one the copies' key envelope is under now. Make a new one under Settings → Install → "
                             "Backups → Off-site copies once Sanguity is running.")
            db = dbm.connect()   # a backup with no phrase (escrow off): nothing to ask for
            try:
                dbm.meta_set(db, "offsite.recovery", None)
            finally:
                db.close()
            path = backup.create(os.path.join(TMP, "backups-156-no-phrase"))
            said, con = self.restore_into(os.path.join(TMP, "restored-156-no-phrase"), path)
            self.assertNotIn(manage.OFFSITE_PHRASE_THEN, said)
            self.assertEqual(set(meta(con)), {"offsite.secret", "offsite.keys", "offsite.hostkey"})
        finally:
            db = dbm.connect()
            try:
                db.execute("DELETE FROM offsite_copies")
                db.execute("DELETE FROM offsite_runs")
                db.execute("DELETE FROM meta WHERE k LIKE 'offsite.%'")
            finally:
                db.close()

    def test_23_a_restore_into_a_folder_it_cant_write(self):   # #1104
        """A data folder this user can't write (its app.lock too): a plain message, not a traceback, and nothing changed."""
        if os.geteuid() == 0:
            self.skipTest("root writes any folder")
        path = backup.create(os.path.join(TMP, "backups-1104w"))
        for today in (False, True):
            folder = os.path.join(TMP, f"unwritable-1104-{today}")
            os.makedirs(folder)
            if today:   # today's database, and the lock the app takes, as another user left them
                shutil.copy(os.path.join(DATA, "sanguity.db"), folder)
                with open(os.path.join(folder, "app.lock"), "w"):
                    pass
                os.chmod(os.path.join(folder, "app.lock"), 0o444)
            before = sorted(os.listdir(folder))
            os.chmod(folder, 0o555)
            self.addCleanup(os.chmod, folder, 0o755)
            running = {} if today else {"_app_is_running": mock.Mock(return_value=False)}
            with mock.patch.multiple(backup, LOCK_FILE=os.path.join(folder, "app.lock"), **running), \
                    mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    manage.run(["restore", path, "--yes"])
            said = str(cm.exception.code)
            self.assertIn(f"The data folder {folder} can't be written by this user (Permission denied): nothing was changed.", said)
            self.assertEqual(sorted(os.listdir(folder)), before, today)

    def test_21d_a_stop_just_before_the_guarded_step(self):   # #1089
        """A stop (Ctrl-C) while the restore works out which of today's files are there to move aside, between its
        setup and its guarded step, used to leave before-restore-<time>/ with the backup's database and the receiver's
        data staged. Now nothing runs outside a guard: the stop stops the restore, no folder is left, nothing is staged
        for the receiver, and today's database is as it was."""
        path = backup.create(os.path.join(TMP, "backups-1089"))
        folder = os.path.join(TMP, "restored-1089")
        shutil.copytree(DATA, folder, ignore=shutil.ignore_patterns("sanguity.db*", "app.lock", "before-restore-*"))
        src, dst = sqlite3.connect(os.path.join(DATA, "sanguity.db")), sqlite3.connect(os.path.join(folder, "sanguity.db"))
        src.backup(dst)
        src.close()
        dst.close()
        live, keys = os.path.join(folder, "sanguity.db"), os.path.join(STORE, "keys")
        real_lexists = os.path.lexists

        def receivers():   # the receiver's keys folder: where a restore stages its data, an earlier restore's included
            return {os.path.relpath(os.path.join(r, n), keys): read(os.path.join(r, n)) for r, _, ns in os.walk(keys) for n in ns}

        def stopped(p):   # Ctrl-C as it asks whether today's database is there to move aside
            if p == live:
                raise KeyboardInterrupt
            return real_lexists(p)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=live):
            before = live_state(), read(live), receivers()
            with (mock.patch.object(backup, "_app_is_running", return_value=False),   # weakened: the stopped app a restore needs; the restore itself runs unmocked
                    mock.patch.object(backup, "_other_slots", return_value=["5"]),   # weakened: another profile's receiver slot for the restore to stage, without a receiver
                    mock.patch.object(backup.os.path, "lexists", side_effect=stopped), self.assertRaises(KeyboardInterrupt)):
                backup.restore(path)
            self.assertEqual([n for n in os.listdir(folder) if n.startswith("before-restore-")], [], "no folder left aside")
            self.assertEqual(receivers(), before[2], "nothing staged for the receiver (an earlier restore's put back)")
            self.assertEqual((live_state(), read(live)), before[:2], "today's data as it was")

    def test_24_writes_reach_the_disk_before_their_rename(self):   # #1523
        """The key file's rotation, a sealed file, an upload's stream, a backup and the Docker setup's files are flushed
        to disk before they're renamed into place, and the rename after it: a power cut seconds later leaves the old
        file or the new one whole, never an empty one that a database row (or the key file's name) points to."""
        spec = importlib.util.spec_from_file_location("sanguity_docker_setup", os.path.join(ROOT, "docker", "setup.py"))
        setup = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, SANGUITY_APP=ROOT):
            spec.loader.exec_module(setup)
        folder = os.path.join(TMP, "durable-1523")
        os.makedirs(folder)
        key = os.path.join(folder, "data_key")
        crypto.make_key_file(key)

        def add_key():
            crypto.add_key(key)
            return key

        def write_file():
            crypto.write_file(os.path.join(folder, "sealed"), b"A fictional note.")
            return os.path.join(folder, "sealed")

        def stream():
            with crypto.StreamWriter(os.path.join(folder, "streamed")) as w:
                w.write(b"A fictional upload. " * 1000)
            return os.path.join(folder, "streamed")

        def setup_write():
            setup.write(os.path.join(folder, "watch_secret"), "fictional\n")
            return os.path.join(folder, "watch_secret")

        events, real_fsync, real_replace = [], os.fsync, os.replace

        def fsync(fd):
            st = os.fstat(fd)
            events.append(("fsync", "folder" if stat.S_ISDIR(st.st_mode) else "file", (st.st_dev, st.st_ino)))
            real_fsync(fd)

        def replace(src, dst, *a, **kw):   # (a name in a folder opened by handle, as setup's: its path)
            at = kw.get("dst_dir_fd")
            events.append(("replace", dst if at is None else os.path.join(os.readlink(f"/proc/self/fd/{at}"), dst)))
            real_replace(src, dst, *a, **kw)
        for what, write in (("add_key", add_key), ("write_file", write_file), ("StreamWriter", stream),
                            ("backup", lambda: backup.create(os.path.join(TMP, "backups-1523"))), ("setup", setup_write)):
            with self.subTest(what):
                events.clear()
                with mock.patch.object(os, "fsync", fsync), mock.patch.object(os, "replace", replace):
                    path = write()
                self.assertIn(("replace", path), events)
                i = events.index(("replace", path))
                st, up = os.stat(path), os.stat(os.path.dirname(path))
                self.assertEqual(events[i - 1] if i else None, ("fsync", "file", (st.st_dev, st.st_ino)), "the file, before its rename")
                self.assertEqual(events[i + 1:i + 2], [("fsync", "folder", (up.st_dev, up.st_ino))], "its folder, after")

    def test_24b_a_new_key_file_reaches_the_disk(self):   # #1523, its review
        """The first key, made at first start, is on disk (and the folder's record of it) before anything is sealed
        with it: a power cut seconds later doesn't leave an empty key file beside data it can't read."""
        key = os.path.join(TMP, "durable-1523b", "data_key")
        events, real_fsync = [], os.fsync

        def fsync(fd):
            st = os.fstat(fd)
            events.append(("folder" if stat.S_ISDIR(st.st_mode) else "file", (st.st_dev, st.st_ino)))
            real_fsync(fd)
        with mock.patch.object(os, "fsync", fsync):
            self.assertTrue(crypto.make_key_file(key))
        st, up = os.stat(key), os.stat(os.path.dirname(key))
        self.assertEqual(events, [("file", (st.st_dev, st.st_ino)), ("folder", (up.st_dev, up.st_ino))])
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
        self.assertEqual(len(crypto.Keyring(key).load()[1]), 1, "one whole key")
        self.assertFalse(crypto.make_key_file(key), "one there already is kept")

    def test_24c_an_empty_key_file_gets_its_key(self):
        """A first start stopped between making the key file and writing the key leaves it empty: the next start writes the
        key into it, where every start after refused. A file with anything in it is never written to."""
        key = os.path.join(TMP, "key-left-empty", "data_key")
        os.makedirs(os.path.dirname(key))
        with open(key, "w"):
            pass
        os.chmod(key, 0o644)
        self.assertTrue(crypto.make_key_file(key))
        self.assertEqual(len(crypto.Keyring(key).load()[1]), 1, "one whole key")
        self.assertEqual(stat.S_IMODE(os.stat(key).st_mode), 0o600)
        for held in ("# a comment, no key\n", "\n"):
            with open(key, "w") as f:
                f.write(held)
            self.assertFalse(crypto.make_key_file(key))
            with open(key) as f:
                self.assertEqual(f.read(), held)
        # its reader's before the key is in it: stopped between the two, it's empty, not a key the reader can't open
        os.remove(key)
        sizes = []
        self.assertTrue(crypto.make_key_file(key, lambda p: sizes.append(os.path.getsize(p))))
        self.assertEqual(sizes, [0])
        # where files can't be locked, a new one is made as ever, and an empty one is left: it may be another start's
        with mock.patch.object(crypto.fcntl, "flock", side_effect=OSError(errno.ENOLCK, "No locks available")):
            os.remove(key)
            self.assertTrue(crypto.make_key_file(key))
            with open(key, "w"):
                pass
            self.assertFalse(crypto.make_key_file(key))
            self.assertEqual(os.path.getsize(key), 0)

    def test_24d_two_starts_at_once_make_one_key(self):
        """Two processes that both find the key file empty (or missing) end up with one key, the same for both: a second
        one written over the first would leave what the first had sealed unreadable."""
        real = secrets.token_bytes

        def slowly(n):   # long enough for the others to have looked
            time.sleep(0.05)
            return real(n)
        for there in (True, False):
            key = os.path.join(TMP, f"key-two-starts-{there}", "data_key")
            os.makedirs(os.path.dirname(key))
            if there:
                with open(key, "w"):
                    pass
            ready, made, seen = threading.Barrier(8), [], []

            def start():
                ready.wait()
                made.append(crypto.make_key_file(key))
                seen.append(crypto.Keyring(key).load()[0])
            starts = [threading.Thread(target=start) for _ in range(8)]
            with mock.patch.object(crypto.secrets, "token_bytes", slowly):
                for t in starts:
                    t.start()
                for t in starts:
                    t.join()
            self.assertEqual((made.count(True), len(made), len(set(seen))), (1, 8, 1))

    def test_21b_a_move_aside_cut_short_keeps_both_halves(self):   # #1055, its closing recheck
        """A move of profiles/ to another disk copies, then deletes: cut short between the two, part of today's profiles/
        is in each place. Nothing of it is removed, and the restore says where each is rather than \"Nothing was
        changed\"."""
        path = backup.create(os.path.join(TMP, "backups-1055b"))
        real_move = shutil.move
        folder = os.path.join(TMP, "restored-1055-split")
        shutil.copytree(DATA, folder, ignore=shutil.ignore_patterns("sanguity.db*", "app.lock", "before-restore-*"))
        src, dst = sqlite3.connect(os.path.join(DATA, "sanguity.db")), sqlite3.connect(os.path.join(folder, "sanguity.db"))
        src.backup(dst)
        src.close()
        dst.close()

        def split(a, b):   # profiles/ half copied to the folder, then the disk fills; today's still in place
            if "before-restore-" in b and os.path.basename(a) == "profiles":
                shutil.copytree(a, b, ignore=lambda d, names: names[len(names) // 2:])
                raise OSError(28, "No space left on device")
            return real_move(a, b)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            before = live_state()
            with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch.object(backup.shutil, "move", side_effect=split), self.assertRaises(SystemExit) as cm:
                manage.run(["restore", path, "--yes"])
            said = str(cm.exception.code)
            self.assertIn("except profiles, which was being moved aside", said)
            self.assertNotIn("Nothing was changed", said)
            now = live_state()   # (the folder holding the half copy, kept and named, aside)
            now = ({k: v for k, v in now[0].items() if not k.startswith("before-restore-")}, *now[1:])
            self.assertEqual(now, before, "today's data as it was: profiles/ kept where it is, the database back")
            asides = [n for n in os.listdir(folder) if n.startswith("before-restore-")]
            self.assertEqual(len(asides), 1, "the folder with the half copy is kept, named")
            self.assertIn(asides[0], said)

    def test_21c_put_back_failing_after_a_cut_short_move(self):   # #1055, the final recheck
        """A move of profiles/ cut short half copied, then putting today's database back failing too: the message names
        only what is in the folder aside to move back, and says today's profiles/ is still in the data folder and not to
        be replaced by the half copy (it said to move the profiles folder back, replacing any there)."""
        path = backup.create(os.path.join(TMP, "backups-1055c"))
        real_move = shutil.move
        folder = os.path.join(TMP, "restored-1055-split2")
        shutil.copytree(DATA, folder, ignore=shutil.ignore_patterns("sanguity.db*", "app.lock", "before-restore-*"))
        src, dst = sqlite3.connect(os.path.join(DATA, "sanguity.db")), sqlite3.connect(os.path.join(folder, "sanguity.db"))
        src.backup(dst)
        src.close()
        dst.close()

        def split_then_stuck(a, b):
            if "before-restore-" in b and os.path.basename(a) == "profiles":
                shutil.copytree(a, b, ignore=lambda d, names: names[len(names) // 2:])
                raise OSError(28, "No space left on device")
            if "before-restore-" in a:   # moving today's back out of the folder aside
                raise OSError(30, "Read-only file system")
            return real_move(a, b)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch.object(backup.shutil, "move", side_effect=split_then_stuck), self.assertRaises(SystemExit) as cm:
                manage.run(["restore", path, "--yes"])
            said = str(cm.exception.code)
            self.assertIn("couldn't all be put back", said)
            self.assertIn("move sanguity.db from there", said)
            self.assertNotIn("the profiles and build folders", said)
            self.assertIn("Today's profiles is still in the data folder", said)
            self.assertIn("don't replace it", said)
            self.assertTrue(os.path.isdir(os.path.join(folder, "profiles")), "today's profiles/ left where it is")

    def test_21_a_restore_that_fails_part_way(self):   # #1055
        """A restore failing between moving today's files aside and putting the backup's database in place (moving them,
        writing the backup's profiles/ as the disk fills, the replace) left only before-restore-<time>/ and no database:
        the app then started empty. Now today's data is put back as it was, the app starts with its accounts, and the
        restore says what happened and names the folder."""
        path = backup.create(os.path.join(TMP, "backups-1055"))
        self.assertTrue(any(n.startswith("profiles/") for n in backup.verify(path)["files"]), "a backup with profiles' files")
        real_move, real_extract, real_replace = shutil.move, backup._extract, os.replace

        def moving(src, dst):   # profiles/ can't be moved aside (the database already was)
            if "before-restore-" in dst and os.path.basename(src) in backup.CONTENTS:
                raise OSError(28, "No space left on device")
            return real_move(src, dst)

        def extracting(tar, m, target):   # the disk fills while profiles/ is written
            real_extract(tar, m, target)
            if m.name.startswith("profiles/"):
                raise OSError(28, "No space left on device")

        def replacing(src, dst):   # the backup's database can't be put in place
            if src.endswith(".restoring.db"):
                raise OSError(5, "Input/output error")
            return real_replace(src, dst)
        for label, target, fake, step in (("moving", backup.shutil, ("move", moving), "moving today's data aside"),
                                          ("extracting", backup, ("_extract", extracting), "writing the backup's profiles/"),
                                          ("replace", backup.os, ("replace", replacing), "putting the backup's database in place")):
            folder = os.path.join(TMP, f"restored-1055-{label}")
            shutil.copytree(DATA, folder, ignore=shutil.ignore_patterns("sanguity.db*", "app.lock", "before-restore-*"))
            src, dst = sqlite3.connect(os.path.join(DATA, "sanguity.db")), sqlite3.connect(os.path.join(folder, "sanguity.db"))
            src.backup(dst)
            src.close()
            dst.close()
            with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
                before = live_state()
                out = io.StringIO()
                with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(out), \
                        mock.patch.object(target, fake[0], side_effect=fake[1]), self.assertRaises(SystemExit) as cm:
                    manage.run(["restore", path, "--yes"])
                said = str(cm.exception.code)
                self.assertIn(f"The restore failed while {step}", said, label)
                self.assertIn("Nothing was changed: today's data, moved aside to " + os.path.join(folder, "before-restore-"), said, label)
                self.assertNotIn("Restored.", out.getvalue(), label)
                self.assertEqual(live_state(), before, f"{label}: today's data as it was")
                self.assertEqual([n for n in os.listdir(folder) if n.startswith("before-restore-")], [], label)
                dbm.init()   # the app starts with today's accounts, not first-run setup
                con = dbm.connect()
                try:
                    self.assertEqual({r[0] for r in con.execute("SELECT username FROM users")} & {"ada", "robin"}, {"ada", "robin"}, label)
                finally:
                    con.close()

    @contextlib.contextmanager
    def stopped_folder(self, name, existed, moved=()):
        """A data folder as a restore stopped part-way leaves it: a note and the folder today's data was moved to."""
        folder = os.path.join(TMP, name)
        aside = os.path.join(folder, "before-restore-20260102-030405")
        os.makedirs(aside)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db"),
                                 WATCH_KEYS=os.path.join(folder + "-keys", "receiver-secrets.json")), \
                mock.patch.multiple(backup, LOCK_FILE=os.path.join(folder, "app.lock")):
            backup._note({"backup": "x", "aside": os.path.basename(aside), "existed": list(existed), "moved": list(moved)})
            yield folder, aside

    def test_21k_put_back_leaves_a_command_its_write_ahead_file(self):
        """A restore stopped before it moved the database aside: a command beside the app that has the database open keeps
        its write-ahead file, and what it saved, when the restore is put back or gives up."""
        for label, undo in (("put back", lambda: backup.put_back(backup.unfinished())),
                            ("gave up", lambda: backup._put_back(
                                aside, [], ["sanguity.db"], "sanguity.db", "moving today's data aside", OSError(5, "x"),
                                backup.unfinished()))):
            with self.stopped_folder(f"wal-{label[:1]}", ["sanguity.db"]) as (folder, aside):
                con = sqlite3.connect(config.DB_PATH, isolation_level=None)
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("CREATE TABLE notes(v TEXT)")
                con.execute("INSERT INTO notes VALUES('saved beside the restore')")
                self.assertTrue(os.path.exists(config.DB_PATH + "-wal"), label)
                undo()
                self.assertTrue(os.path.exists(config.DB_PATH + "-wal"), label)
                other = sqlite3.connect(config.DB_PATH)
                self.assertEqual(other.execute("SELECT v FROM notes").fetchall(), [("saved beside the restore",)], label)
                other.close()
                con.close()

    def test_21l_put_back_stopped_and_run_again_keeps_the_earlier_phone_data(self):
        """Putting back a restore that had staged phone data, stopped and run again: an earlier restore's data for the
        receiver, put in place again by the first run, is still there."""
        class Killed(BaseException):
            pass
        with self.stopped_folder("staged-twice", []) as (folder, aside):
            stage = os.path.join(os.path.dirname(config.WATCH_KEYS), backup.WATCH_STAGE)
            for where, text in ((stage, "this restore's"), (stage + ".old", "an earlier restore's")):
                os.makedirs(where)
                with open(os.path.join(where, "restore.json"), "w") as f:
                    f.write(text)
            backup._note(backup.unfinished(), staged=True)
            with mock.patch("glob.glob", side_effect=Killed), self.assertRaises(Killed):   # (asked right after that step)
                backup.put_back(backup.unfinished())
            with open(os.path.join(stage, "restore.json")) as f:
                self.assertEqual(f.read(), "an earlier restore's")
            backup.put_back(backup.unfinished())
            with open(os.path.join(stage, "restore.json")) as f:
                self.assertEqual(f.read(), "an earlier restore's")

    def test_21m_put_back_takes_away_the_server_files_a_restore_wrote(self):
        """A restore into an empty folder stopped after it wrote the server's own files (settings, certificate, key):
        putting it back takes them away, so the folder is empty again."""
        from server import server_settings as ss
        tls = os.path.join(DATA, "tls")
        os.makedirs(tls, exist_ok=True)
        for n in ("cert.pem", "key.pem"):
            with open(os.path.join(tls, n), "w") as f:
                f.write("a fictional " + n)
        with open(ss.path(), "rb") as f:
            was = f.read()
        with open(ss.path(), "w") as f:
            json.dump({"good": {"HTTPS_CERT": "tls/cert.pem", "HTTPS_KEY": "tls/key.pem"}}, f)
        try:
            path = backup.create(os.path.join(TMP, "backups-21m"))
        finally:
            with open(ss.path(), "wb") as f:
                f.write(was)
            shutil.rmtree(tls)
        self.assertTrue({"server/tls/cert.pem", "server/tls/key.pem"} <= set(backup.verify(path)["files"]))
        folder = os.path.join(TMP, "killed-server-files")
        os.makedirs(folder)

        class Killed(BaseException):
            pass
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")), \
                mock.patch.multiple(backup, LOCK_FILE=os.path.join(folder, "app.lock")):
            with mock.patch.object(dbm, "init", side_effect=Killed), self.assertRaises(Killed):
                backup.restore(path)
            self.assertTrue(os.path.isfile(os.path.join(folder, "tls", "key.pem")))
            backup.put_back(backup.unfinished())
            self.assertEqual(set(os.listdir(folder)) - {"app.lock"}, set())

    def test_21e_a_restore_killed_at_any_step(self):
        """A restore ended by a power cut or a kill, at each of its steps: nothing starts on what is left (it began as a new
        install, and the folder with today's data was deleted 30 days on), the words name the folder and both ways on, the
        folder is never swept, and either the restore again or restore --put-back leaves the data whole."""
        path = backup.create(os.path.join(TMP, "backups-killed"))
        work = os.path.join(TMP, "killed")
        shutil.copytree(DATA, work + "-data", ignore=shutil.ignore_patterns("sanguity.db*", "app.lock", "before-restore-*", "build"))
        src, dst = sqlite3.connect(os.path.join(DATA, "sanguity.db")), sqlite3.connect(os.path.join(work + "-data", "sanguity.db"))
        src.backup(dst)
        src.close()
        dst.close()
        r = subprocess.run([sys.executable, "-c", STOPPED, path, work], cwd=ROOT, capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        total, under_way, back = map(int, r.stdout.split()[-3:])
        self.assertGreater(under_way, 10, r.stdout)
        self.assertGreater(back, 5, r.stdout)

    def test_21f_a_stopped_restore_of_a_new_machine(self):
        """The same with no data here before the restore (disaster recovery): going back leaves an empty data folder; and a
        folder put back by hand, then removed, is no restore under way any more."""
        path = backup.create(os.path.join(TMP, "backups-killed-new"))
        folder = os.path.join(TMP, "killed-new")
        os.makedirs(folder)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")), \
                mock.patch.multiple(backup, LOCK_FILE=os.path.join(folder, "app.lock")):
            aside = os.path.join(folder, "before-restore-20260102-030405")

            def stopped(existed=()):   # as a kill leaves it, part of the backup's files written
                os.makedirs(os.path.join(folder, "profiles", "1"))
                os.makedirs(aside)
                backup._note({"backup": os.path.basename(path), "aside": os.path.basename(aside), "existed": list(existed),
                              "moved": list(existed)})
            stopped()
            with self.assertRaises(SystemExit) as cm:
                backup.refuse_unfinished()
            self.assertIn("There was no data here before it", str(cm.exception.code))
            self.assertIn("On Unraid or TrueNAS: stop the app, then run it as Backup and restore in the README shows.", str(cm.exception.code))
            with contextlib.redirect_stdout(io.StringIO()):
                manage.run(["restore", "--put-back", "--yes"])
            self.assertEqual(set(os.listdir(folder)) - {"app.lock"}, set())
            with self.assertRaises(SystemExit) as cm:   # none is under way now
                manage.run(["restore", "--put-back", "--yes"])
            self.assertIn("nothing to put back", str(cm.exception.code))
            stopped(["sanguity.db"])
            shutil.rmtree(aside)
            with self.assertRaises(SystemExit) as cm:   # its folder gone, and no database: still not a new install
                backup.refuse_unfinished()
            self.assertIn("isn't there any more", str(cm.exception.code))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                manage.run(["restore", path, "--yes"])   # a backup can be restored all the same
            self.assertIn("Restored.", out.getvalue())
            backup._note({"backup": "x", "aside": os.path.basename(aside), "existed": ["sanguity.db"], "moved": ["sanguity.db"]})
            backup.refuse_unfinished()   # put back by hand and the folder deleted, as a failed restore says to
            self.assertNotIn(backup.UNDER_WAY, os.listdir(folder))
            with open(os.path.join(folder, backup.UNDER_WAY), "w") as f:
                f.write("{")
            with self.assertRaises(SystemExit) as cm:
                backup.refuse_unfinished()
            self.assertIn("can't be read", str(cm.exception.code))
            self.assertIn("If Sanguity has worked since that restore, today's data is in the data folder: delete only that file.", str(cm.exception.code))
            self.assertIn("only those of sanguity.db*, profiles, build and languages that are in the newest before-restore folder there "
                          "too (delete nothing)", str(cm.exception.code))
            from server import offsite_recover
            os.remove(os.path.join(folder, "sanguity.db"))
            self.assertTrue(offsite_recover.holds_records(folder), "the key file there isn't replaced: its data is in the folder aside")

    def test_21g_a_restore_with_no_room_for_the_database(self):
        """The disk fills as the backup's database is written, before anything is moved: said, with nothing changed."""
        path = backup.create(os.path.join(TMP, "backups-21g"))

        def full(tar, m, target, manifest):
            raise OSError(errno.ENOSPC, "No space left on device")
        before = live_state()
        stopped = mock.patch.object(backup, "_app_is_running", return_value=False)   # weakened: these tests' own app runs; a restore needs it stopped
        no_room = mock.patch.object(backup, "_extract_checked", full)   # weakened: a full disk, which can't be made here
        with stopped, no_room, contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as cm:
            manage.run(["restore", path, "--yes"])
        self.assertEqual(str(cm.exception.code), "The restore couldn't be started (No space left on device): nothing was changed. "
                                                 "Free some space if the disk is full, then restore again.")
        self.assertEqual(live_state(), before)
        self.assertNotIn(backup.UNDER_WAY, os.listdir(DATA))

    def test_21h_commands_say_what_is_wrong(self):
        """server.manage with a folder it can't make, a number that isn't one, a path that isn't there or a key file that
        isn't one: a sentence, never a traceback."""
        def run(*args, **env):
            r = subprocess.run([sys.executable, "-m", "server.manage", *args], cwd=ROOT, env={**os.environ, **env}, capture_output=True,
                               text=True, timeout=60, stdin=subprocess.DEVNULL)
            self.assertNotIn("Traceback", r.stderr, args)
            self.assertEqual(r.returncode, 1, args)
            return r.stderr.strip().splitlines()[-1]
        in_a_file = os.path.join(TMP, "keys", "data_key", "backups")
        self.assertEqual(run("backup", in_a_file), f"Couldn't make the backup in {in_a_file} (Not a directory). Give a folder this "
                                                   "user can write, with room for it.")
        for bad in (["backup", "--keep", "abc"], ["backup", "--keep"]):
            self.assertEqual(run(*bad), "--keep takes a whole number: how many of the newest backups to keep.")
        self.assertEqual(run("import", str(self.pid), "/no/such/path"),
                         "/no/such/path: no such file or folder here. In Docker the path is the container's: put the file in the "
                         "backups folder and give /backups/ and its name.")
        for bad in (["import", "abc", "/x"], ["share", "abc", "robin", "owner"], ["import-apple-health", "abc", "/x"], ["link-build", "abc"]):
            with self.assertRaises(SystemExit) as cm:
                manage.run(bad)
            self.assertEqual(cm.exception.code, "abc isn't a profile's number: python -m server.manage list shows them.")
        self.assertEqual(run("config", "set", "SESSION_DAYS", "abc"), "Not saved: 'abc' isn't a whole number.")
        key = os.path.join(TMP, "keys", "no-key")
        with open(key, "w") as f:
            f.write("not a key\n")
        said = run("reencrypt", SANGUITY_KEY_FILE=key)
        self.assertIn(key, said)
        self.assertIn(key, run("restore", backup.create(os.path.join(TMP, "backups-21h")), "--yes", SANGUITY_KEY_FILE=key,
                               SANGUITY_DATA=os.path.join(TMP, "empty-21h")))

    def test_21i_a_folder_made_again_after_a_stop(self):
        """A restore stopped between moving build/ aside and noting it, and the setup container then made an empty build/:
        going back gives today's, unasked, and no command, or none given, makes a database meanwhile. A folder there with
        a file in it may be the only whole one: refused, neither touched."""
        folder = os.path.join(TMP, "killed-setup")
        aside = os.path.join(folder, "before-restore-20260102-030405")
        os.makedirs(os.path.join(aside, "build"))
        with open(os.path.join(aside, "build", "data.json"), "w") as f:
            f.write("today's")
        os.makedirs(os.path.join(folder, "build", "docs"))   # docker/setup.py, and a folder in it: no file
        theirs = os.path.join(folder, "build", "docs", "a.txt")
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")), \
                mock.patch.multiple(backup, LOCK_FILE=os.path.join(folder, "app.lock")):
            backup._note({"backup": "x", "aside": os.path.basename(aside), "existed": ["build"], "moved": []})
            for argv in ([], ["list"]):
                with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(io.StringIO()):
                    manage.run(argv)
                self.assertIn("under way here, or was stopped", str(cm.exception.code), argv)
                self.assertNotIn("sanguity.db", os.listdir(folder), argv)
            for make in (lambda: open(theirs, "w").close(), lambda: os.symlink("/no/such/place", theirs)):
                make()
                with self.assertRaises(backup.BackupError) as cm:
                    backup.put_back(backup.unfinished())
                self.assertIn("The restore was stopped while build was being moved", str(cm.exception))
                self.assertTrue(os.path.lexists(theirs))
                self.assertEqual(os.listdir(os.path.join(aside, "build")), ["data.json"])
                os.remove(theirs)
            with contextlib.redirect_stdout(io.StringIO()):
                manage.run(["restore", "--put-back", "--yes"])
        self.assertEqual(set(os.listdir(folder)) - {"app.lock"}, {"build"})
        with open(os.path.join(folder, "build", "data.json")) as f:
            self.assertEqual(f.read(), "today's")

    def test_21j_a_folder_copied_aside_then_renamed_freely(self):
        """profiles/ can't be renamed during the restore, so it's copied aside, and the restore is stopped half way through
        that; going back, a rename works again. The one aside is a part and today's is the only whole one: refused, and
        both stay."""
        path = backup.create(os.path.join(TMP, "backups-21j"))
        folder = os.path.join(TMP, "killed-copying")
        os.makedirs(os.path.join(folder, "profiles", "1"))
        files = {f"{i}.txt": f"today's {i}" for i in range(4)}
        for n, text in files.items():
            with open(os.path.join(folder, "profiles", "1", n), "w") as f:
                f.write(text)
        rename, copy, copied = os.rename, shutil.copy2, []

        def refused(a, b, **kw):
            if os.path.basename(a) == "profiles":
                raise OSError(errno.EBUSY, "Device or resource busy")
            return rename(a, b, **kw)

        class Killed(BaseException):
            pass

        def stopped(a, b, **kw):
            if len(copied) == 2:
                raise Killed
            copied.append(a)
            return copy(a, b, **kw)
        # shutil.move's own default is the real copy2: moved with ours, as it would copy
        move = shutil.move
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")), \
                mock.patch.multiple(backup, LOCK_FILE=os.path.join(folder, "app.lock")):
            killed = mock.patch.object(backup, "_put_back", side_effect=Killed)   # weakened: a kill runs none of _put_back
            with mock.patch.object(os, "rename", refused), mock.patch.object(shutil, "move", lambda a, b: move(a, b, copy_function=stopped)), \
                    killed, contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Killed):
                manage.run(["restore", path, "--yes"])
            aside = os.path.join(folder, backup.unfinished()["aside"], "profiles", "1")
            self.assertEqual(len(os.listdir(aside)), 2, "part of it")
            for args in (["restore", "--put-back", "--yes"], ["restore", path, "--yes"]):
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    manage.run(args)
                self.assertIn("The restore was stopped while profiles was being moved", str(cm.exception.code))
                self.assertEqual({n: read(os.path.join(folder, "profiles", "1", n)).decode() for n in files}, files)
                self.assertEqual(len(os.listdir(aside)), 2)

    def test_9b_what_a_restore_replaced(self):
        """What a restore moved aside (it may hold a profile deleted since) is deleted RESTORE_KEEP after the restore,
        at start and now and then while the app runs, or by an admin's Delete now; only folders named as restore()
        names them. It is never in a backup."""
        keep = backup.RESTORE_KEEP / 86400
        self.assertEqual(keep, 30)
        old = self.aside(keep + 1)
        again = self.aside(keep + 1, os.path.basename(old) + "-1")   # a second restore in the same second
        recent = self.aside(1)
        touched = self.aside(keep + 5)   # old by its name, but changed since: kept from its last change
        t = time.time() - 2 * 86400
        os.utime(touched, (t, t))
        notes = self.aside(keep * 3, "before-restore-notes")   # not a name restore() gives: left alone
        outside = self.aside(keep * 3, "elsewhere", TMP)
        link = os.path.join(DATA, "before-restore-20200101-000000")   # a link with restore()'s name: left alone
        os.symlink(outside, link)
        st = self.status()
        self.assertEqual(st["replaced_days"], 30)
        self.assertEqual([r["name"] for r in st["replaced"]],   # oldest first
                         [os.path.basename(p) for p in (old, again, touched, recent)], st["replaced"])
        row = next(r for r in st["replaced"] if r["name"] == os.path.basename(recent))
        self.assertAlmostEqual(row["deletes"] - row["made"], backup.RESTORE_KEEP, delta=1)
        self.assertAlmostEqual(row["made"], time.time() - 86400, delta=5)

        # at start: those past their time go, the others stay, and what a deletion stopped halfway left goes
        halfway = self.aside(0, backup.DELETING + "before-restore-20200101-000000")
        backup_jobs.stop()
        try:
            db = dbm.connect()
            try:
                backup_jobs.recover(db)
            finally:
                db.close()
            for d in (old, again, halfway):
                self.assertFalse(os.path.exists(d), d)
            for d in (recent, touched, notes, link, outside):
                self.assertTrue(os.path.exists(d), d)
            self.assertTrue(os.path.isfile(os.path.join(outside, "sanguity.db")), "a link's target is never touched")
            logged = self.actions("backup.replaced")
            self.assertEqual(sorted(e["detail"]["name"] for e in logged), sorted(os.path.basename(d) for d in (old, again)))
            self.assertEqual({(e["actor"], e["detail"]["days"]) for e in logged}, {("time limit", 30)})
            # while the app runs: the backups thread looks again an hour on
            t = time.time() - (keep + 1) * 86400
            os.utime(touched, (t, t))
            self.assertEqual(backup_jobs.sweep_replaced(now=time.time() + 60), [], "not again within the hour")
            self.assertTrue(os.path.exists(touched))
            self.assertEqual(backup_jobs.sweep_replaced(now=time.time() + 3700), [os.path.basename(touched)])
            self.assertFalse(os.path.exists(touched))

            # a backup made after a restore doesn't hold it (nor the receiver's, test_9's): the database, profiles/, build/, watch/, server/
            name = self.backup_now_by_hand()
            files = backup.verify(os.path.join(FOLDER, name))["files"]
            self.assertFalse([n for n in files if "before-restore" in n], files)
            self.assertLessEqual({n.split("/")[0] for n in files}, {"sanguity.db", "profiles", "build", "watch", "server"}, files)
            # ...nor after a real restore, into another data folder
            new_data = os.path.join(TMP, "restored-595")
            os.makedirs(new_data)
            shutil.copy(os.path.join(DATA, "sanguity.db"), new_data)   # a database there for the restore to replace
            with mock.patch.object(backup, "_app_is_running", return_value=False), \
                    mock.patch.multiple(config, DATA_DIR=new_data, DB_PATH=os.path.join(new_data, "sanguity.db")):
                _, moved = backup.restore(os.path.join(FOLDER, name))
                self.assertEqual(os.path.dirname(moved), new_data)
                self.assertTrue(os.path.isfile(os.path.join(moved, "sanguity.db")))
                self.assertEqual([r["name"] for r in backup.replaced()], [os.path.basename(moved)])
                after = backup.create(os.path.join(TMP, "after-595"))
                self.assertFalse([n for n in backup.verify(after)["files"] if "before-restore" in n])
        finally:
            backup_jobs.start()

        # Delete now: admins only, by name only, with the fresh check, and logged
        gone = os.path.basename(recent)
        path = f"/api/backups/replaced/{gone}"
        for c, code in ((client(), 401), (self.robin, 403)):
            self.assertEqual(c.delete(path, headers=H).status_code, code)
        self.assertEqual(self.ada.delete(path).status_code, 403, "the CSRF check")
        for bad in ("before-restore-notes", os.path.basename(link), "elsewhere", "before-restore-20990101-000000",
                    "sanguity.db", "profiles", "..%2Fprofiles", "before-restore-x%2F..%2F..%2Fprofiles"):
            r = self.ada.delete(f"/api/backups/replaced/{bad}", headers=H)
            self.assertEqual(r.status_code, 404, (bad, r.text))
        db = dbm.connect()
        db.execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (self.uids["ada"],))
        db.close()
        r = self.ada.delete(path, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.assertTrue(os.path.isdir(recent), "nothing deleted")
        self.assertEqual(self.ada.post("/api/me/reauth", json={"secret": PW["ada"]}, headers=H).status_code, 200)
        with mock.patch.object(os, "rename", side_effect=PermissionError("read-only")):   # can't be moved aside: left whole
            r = self.ada.delete(path, headers=H)
        self.assertEqual(r.status_code, 500, r.text)
        self.assertIn("couldn't be deleted, and is as it was", r.json()["detail"])
        self.assertTrue(os.path.isfile(os.path.join(recent, "profiles", "9", "note.bin")))
        r = self.ada.delete(path, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["replaced"], [])
        self.assertFalse(os.path.exists(recent))
        self.assertEqual(self.ada.delete(path, headers=H).status_code, 404, "once")
        by = [e for e in self.actions("backup.replaced") if e["detail"]["name"] == gone]
        self.assertEqual([(e["actor"], e["detail"].get("days")) for e in by], [("ada", None)])
        for d in (notes, link, outside, os.path.join(DATA, "profiles")):
            self.assertTrue(os.path.exists(d), d)
        os.remove(link)
        shutil.rmtree(notes)

    def test_9c_the_phone_data_a_restore_left_to_move_in(self):
        """The owner's decision (#603): the phone and watch data a restore leaves in DATA_DIR/watch-restored-<time>/,
        where the receiver's keys folder can't be written, is listed on Admin → Backups beside what restores replaced,
        deleted RESTORE_KEEP after the restore at start and hourly, logged, or by an admin's Delete now. Never in a backup."""
        keep = backup.RESTORE_KEEP / 86400
        stamp = lambda d: time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() - d * 86400))
        old, recent = (self.aside(d, "watch-restored-" + stamp(d)) for d in (keep + 1, 2))
        halfway = self.aside(0, backup.DELETING + "watch-restored-" + "20200101-000000")
        others = self.aside(keep * 3, "watch-restored-notes")   # not a name restore() gives: left alone
        st = self.status()
        rows = [(r["name"], r["kind"]) for r in st["replaced"]]
        self.assertEqual(rows, [(os.path.basename(old), "watch"), (os.path.basename(recent), "watch")], st["replaced"])
        row = st["replaced"][1]
        self.assertAlmostEqual(row["deletes"] - row["made"], backup.RESTORE_KEEP, delta=1)
        name = self.backup_now()["file"]
        self.assertFalse([n for n in backup.verify(os.path.join(FOLDER, name))["files"] if "watch-restored" in n])
        # the sweep: the old one goes, logged; the recent one and what isn't restore()'s stay
        backup_jobs.stop()
        try:
            db = dbm.connect()
            try:
                self.assertEqual(backup_jobs.sweep_replaced(db, force=True), [os.path.basename(old)])
            finally:
                db.close()
        finally:
            backup_jobs.start()
        self.assertFalse(os.path.exists(old) or os.path.exists(halfway))
        self.assertTrue(os.path.isdir(recent) and os.path.isdir(others))
        logged = [e for e in self.actions("backup.replaced") if e["detail"]["name"] == os.path.basename(old)]
        self.assertEqual([(e["actor"], e["detail"]["days"]) for e in logged], [("time limit", 30)])
        # Delete now, as for what a restore replaced
        path = f"/api/backups/replaced/{os.path.basename(recent)}"
        self.assertEqual(self.robin.delete(path, headers=H).status_code, 403)
        r = self.ada.delete(path, headers=H)
        if r.status_code == 403 and r.json().get("detail") == "reauth_required":
            self.assertEqual(self.ada.post("/api/me/reauth", json={"secret": PW["ada"]}, headers=H).status_code, 200)
            r = self.ada.delete(path, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["replaced"], [])
        self.assertFalse(os.path.exists(recent))
        self.assertEqual(self.ada.delete(f"/api/backups/replaced/{os.path.basename(others)}", headers=H).status_code, 404)
        self.assertTrue(os.path.isdir(others))
        shutil.rmtree(others)
        os.remove(os.path.join(FOLDER, name))


    def test_zz_reencrypt_and_the_receivers_files(self):   # #1189; last: it rotates the key
        """server.manage reencrypt writes the receiver's secrets file again (the app's; never read), and says
        an older key can go only once nothing the receiver keeps needs it: while its files are on an older key (only the
        receiver re-encrypts them, as it starts) it says to keep it and restart the receiver; with the receiver's
        folder out of sight it says it can't tell."""
        where = os.path.join(TMP, "watch-1189")   # a receiver's folder of its own, as compose's WATCH_DIR
        keys = os.path.join(where, "keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(keys))
        patched = mock.patch.multiple(config, WATCH_STORE=where, WATCH_KEYS=keys)
        patched.start()
        self.addCleanup(patched.stop)
        saved = (rx.DATA, rx.KEYS_FILE)
        self.addCleanup(lambda: setattr(rx, "DATA", saved[0]) or setattr(rx, "KEYS_FILE", saved[1]))
        rx.DATA, rx.KEYS_FILE = where, keys
        store = rx.Store("")   # the receiver's files, sealed with today's key
        store.save()
        store.write_summary()
        os.makedirs(os.path.dirname(rx.cycle_file("")), exist_ok=True)
        crypto.write_file(rx.cycle_file(""), b'{"periods":[]}')   # cycle tracking on: the receiver's cycle.json too
        lone = rx.cycle_file("97")   # one asked to forget a slot with no uploads: its cycle.json alone, no profiles/97/
        self.assertFalse(os.path.lexists(rx.slot_dir("97")))
        os.makedirs(os.path.dirname(lone), exist_ok=True)
        self.addCleanup(shutil.rmtree, os.path.dirname(lone), True)
        crypto.write_file(lone, b'{"periods":[],"forget":true}')
        # a secrets file sealed with a key the key file hasn't (one kept from another install's first start, put back
        # by a restore): the app never reads it, it writes it again from the database, so it stops neither its start
        # nor reencrypt
        with open(keys, "wb") as f:
            f.write(crypto.MAGIC + b"\xde\xad\xbe\xef" + os.urandom(40))
        db = dbm.connect()
        try:
            atrest.seal_everything(db)   # as the app's start does, before watch_keys.publish
        finally:
            db.close()
        crypto.add_key(config.KEY_FILE)
        crypto.keyring.reset()

        def reencrypt():
            out = io.StringIO()
            with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(out):
                manage.run(["reencrypt"])
            return out.getvalue()
        said = reencrypt()
        with open(keys, "rb") as f:
            self.assertFalse(crypto.needs_resealing(f.read(8)), "the receiver's secrets file is the app's to write again")
        self.assertIn("profiles", json.loads(crypto.read_file(keys)))
        self.assertNotIn("can now be removed", said)
        self.assertRegex(said, r"Keep the older keys for now: [1-9]\d* of the watch receiver's files")
        self.assertIn("docker compose restart receiver", said)
        with mock.patch.object(config, "WATCH_STORE", ""):
            said = reencrypt()
        self.assertIn("can't be seen from here", said)
        self.assertIn("If you run the receiver, first restart the receiver", said)
        self.assertGreater(rx.migrate(), 0)   # what the receiver does as it starts
        self.assertEqual(atrest.receiver_on_older_keys(), 0, "a restart of the receiver re-encrypts all it keeps")
        with open(lone, "rb") as f:
            self.assertFalse(crypto.needs_resealing(f.read(8)), "a slot's cycle.json with no profiles/ folder too")
        said = reencrypt()
        self.assertIn("Older keys can now be removed from the key file. Backups made before, and what a restore set aside", said)


def tiny_png():
    """A one-pixel PNG."""
    import struct, zlib

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def datetime_later(path):
    """A time a minute after the backup at path was made: another backup's name beside it."""
    import datetime as dt
    return dt.datetime.fromtimestamp(backup.made_at(path)) + dt.timedelta(minutes=1)


# the watch receiver (#227), loaded as tests/test_receiver_*.py do, and a fictional cuff's readings
_spec = importlib.util.spec_from_file_location("watch_receiver", os.path.join(ROOT, "watch", "receiver.py"))
rx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rx)
from server import config   # noqa: E402
BP = [("2024-03-09 07:05:00", 128, 82, 71), ("2024-03-09 21:40:00", 121, 78, None), ("2024-03-09 22:30:00", 135, 88, 76),
      ("2024-03-10 07:00:00", 124, 80, 68), ("2024-03-11 06:55:00", 119, 77, 66)]


def read(path):
    with open(path, "rb") as f:
        return f.read()


def ldc(rows, seq):
    """Life Dashboard's upload of blood pressure readings (local times in America/Chicago, -0600)."""
    import datetime as dt
    utc = lambda t: (dt.datetime.fromisoformat(t) + dt.timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"source": "health_connect", "timezone": "America/Chicago", "sequence": seq, "timestamp": "2024-03-13T13:00:00Z",
            "blood_pressure": [{"uuid": f"bp-{t}", "time": utc(t), "systolic": s, "diastolic": d, "source": "Fictional Cuff",
                                **({"pulse": p} if p is not None else {})} for t, s, d, p in rows]}


if __name__ == "__main__":
    unittest.main(verbosity=2)
