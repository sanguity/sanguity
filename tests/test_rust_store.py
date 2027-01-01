#!/usr/bin/env python3
"""A data folder from the Python server (0.4.2) to the Rust store and back: this checkout's server in processes of its
own, and crates/store/examples/folder.rs, on five old installs, the demo and a folder with a row in every table.
Everything is made up, and nothing is reached over the network.

  python3 tests/test_rust_store.py

Needs cargo and the server's packages; without cargo it is skipped, or fails where SANGUITY_PARITY=1, as CI's rust job
sets it.

With --py it is one of its own Python processes."""
import base64, concurrent.futures, contextlib, hashlib, io, json, os, re, select, shutil, socket, sqlite3, subprocess
import sys, tarfile, tempfile, time, types, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools"), os.path.join(ROOT, "tools", "recorder")]

import run_tests   # noqa: E402

REQUIRED = os.environ.get("SANGUITY_PARITY") == "1"
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
RECORDED = os.path.join(ROOT, "crates", "store", "tests", "data", "recorded")
KINDS = ["old-0.2.0", "old-0.2.1", "old-0.3.0", "old-0.3.7", "old-0.4.0", "demo", "full"]
SAID = "Madé up by Rust"
BEFORE_UPDATE = "sanguity-backup-20261115-120000.tar.gz"
# tables kept for 0.4.x and never written, and SQLite's own, which follows the others
READ_ONLY = {"connections", "connect_pending", "smart_clients"}
SQLITES = "sqlite_sequence"
# meta rows that say when something was last done: a first start, and any line written to the activity log, set them
NOTES_OF_THE_TIME = {"ready_for_0.5.0", "activity_pruned"}
WAIT = 120   # the most any one process is waited for, in seconds
AT_ONCE = min(4, len(os.sched_getaffinity(0)))   # kinds of folder gone through side by side, each in places of its own
EXE = BASE = None


def _no_network(*args, **kwargs):
    raise OSError("no network in this test")


# ---------------------------------------------------------------- in a Python process of its own

def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _database():
    from server import atrest, crypto, db as dbm
    crypto.keyring.load()
    db = dbm.connect()
    atrest.load_pepper(db)
    return db


def _recorder_module(*path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("rust_store_" + path[-1],
                                                  os.path.join(ROOT, "tools", "recorder", *path) + ".py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _not_ready():
    """As a folder 0.4.2 has not finished a start on."""
    from server import ready, db as dbm
    db = dbm.connect()
    dbm.meta_set(db, ready.ROW, None)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()


def _py_make(kind):
    """The folder as it is before this test's 0.4.2 has started on it."""
    from server import config, crypto, db as dbm
    if kind.startswith("old-"):
        spec = {"name": kind, "fixtures": FIXTURES}
        _recorder_module("layers", "folder")._unpack(types.SimpleNamespace(spec=spec))
        return
    if kind == "full":
        import tarfile, old_installs
        with tarfile.open(os.path.join(RECORDED, "full", "folder.tar.gz"), "r:gz") as tar:
            for member in tar.getmembers():
                top, _, rest = member.name.partition("/")
                if ".." in rest.split("/"):
                    raise ValueError("a member's name leaves its folder")
                if member.isreg():
                    path = config.KEY_FILE if member.name == "key" else os.path.join(config.DATA_DIR, *rest.split("/"))
                    _write(path, tar.extractfile(member).read())
        db = _database()
        stored, old_installs.DATA_AS = old_installs.DATA_AS, config.DATA_DIR
        old_installs._move_paths(db, crypto, stored)
        db.close()
        _not_ready()
        return
    _write(config.KEY_FILE, base64.b64encode(bytes(range(32))) + b"\n")
    dbm.init()
    crypto.keyring.load()
    db = dbm.connect()
    dbm.meta_set(db, "pepper", crypto.enc(base64.b64encode(bytes(range(32, 64))).decode()))
    db.close()
    _py_start()
    from server import accounts, demo
    db = _database()
    demo.add(db, accounts.create(db, "made-up", password="a made-up password 1")[0])
    db.close()
    _not_ready()


def _py_start(hold=False):
    """One start of the app, up to where it would serve; hold: it then says so and serves nothing until its input ends."""
    import asyncio
    from server import config, db as dbm, main, ready
    main.background_workers = lambda: []
    refused, said = None, io.StringIO()

    async def start():
        async with main.lifespan(main.app):
            if hold:
                print("\x1eholding", file=sys.__stdout__, flush=True)
                sys.stdin.read()
    with contextlib.redirect_stdout(said):
        try:
            asyncio.run(start())
        except (Exception, SystemExit) as e:
            refused = f"{type(e).__name__}: {e}"
    if refused:
        return {"refused": refused}
    db = dbm.connect()
    try:
        stands = ready.look(db)
    finally:
        db.close()
    return {"refused": None, "owed": stands["owed"], "ready": ready.words(ready.on_disk())}


def _py_settle(kind):
    """One start; then, for the folder with a row in every table, a row in each that the start tidied away."""
    got = _py_start()
    if got["refused"]:
        return got
    db = _database()
    if kind == "full":
        _recorder_module("cases", "startup")._fill(db)
    connected = db.execute("UPDATE connections SET state='disconnected' WHERE state!='disconnected'").rowcount
    from server import crypto
    first = db.execute("SELECT MIN(id) FROM profiles").fetchone()[0]
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    from server import profiles
    path = os.path.join(profiles.profile_dir(first), "made-up-to-remove.bin")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    crypto.write_file(path, b"made up, to be removed")
    return {**got, "connected": connected}


def _opened(text, depth=0):
    """text with every sealed text in it opened, as the example's `rows` does."""
    from server import crypto
    bad = []

    def one(found):
        try:
            inner = crypto.dec(found.group(0))
        except Exception:
            bad.append(True)
            return ""
        inner = _opened(inner, depth + 1) if depth < 3 else None
        if inner is None or isinstance(inner, dict):
            bad.append(True)
            return ""
        return inner
    out = re.sub(r"enc:1:[A-Za-z0-9+/=]*", one, text)
    return {"unreadable": True} if bad else out


def _py_since(kind, what):
    """What has happened here since the backup was made."""
    if what in ("accounts", "waiting"):
        _change_accounts(killed=what == "waiting")
        return
    if kind == "full" and what != "since":   # the recorder's own: its restores are made over these
        cases = {"startup": _recorder_module("cases", "startup")}
        _recorder_module("layers", "folder")._today(types.SimpleNamespace(spec={"today": what}, cases=cases))
        return
    from server import activity, profiles
    db = _database()
    who = db.execute("SELECT id, username FROM users ORDER BY id LIMIT 1").fetchone()
    who = {"id": who[0], "username": who[1]}
    new = profiles.create_profile(db, "Fictional, since", who["id"])
    activity.log(db, "create", who, new, {"name": "made up, since"})
    activity.log(db, "password", who, None, {"name": "made up, since"})
    db.close()
    path = os.path.join(profiles.profile_dir(new), "made-up-since.bin")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    from server import crypto
    crypto.write_file(path, b"made up, since the backup")


def _change_accounts(killed):
    """Since the backup: who can get in and how, who is told what, and the install's own settings and marks. killed: the
    process ends with the database open, as a killed one, so that its rows wait in the -wal."""
    from server import accounts, crypto, db as dbm, offsite
    db = _database()

    def ids(name):
        return db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()[0]
    first, second, third = ids("recorder"), ids("helper"), ids("made-up-two")
    new = accounts.create(db, "made-up-since", password="a made-up password 3")[0]
    accounts.remove(db, ids("made-up-three"))
    with dbm.transaction(db):
        db.execute("UPDATE users SET pw_hash=(SELECT pw_hash FROM users WHERE id=?), must_change_pw=1, "
                   "temp_pw_expires=1900000000 WHERE id=?", (new, first))
        db.execute("UPDATE users SET is_admin=1 WHERE id=?", (second,))
        db.execute("UPDATE users SET disabled=1 WHERE id=?", (third,))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, 1, 'viewer')", (second,))
        accounts.new_recovery_codes(db, third)
        db.execute("UPDATE passkeys SET sign_count=7, name='made up, since'")
        db.execute("UPDATE oidc_identities SET subject='made-up-since', user_id=?", (second,))
        db.execute("INSERT INTO notify_topics(user_id, topic, created) VALUES(?, 'made-up-since', 1900000000)", (second,))
        db.execute("UPDATE notify_optins SET user_id=?", (second,))
        db.execute("UPDATE notify_sent SET state='sent', sent=1900000000")
        db.execute("UPDATE settings SET value=? WHERE key='notify.url'", (json.dumps("https://since.example.test"),))
        db.execute("INSERT INTO settings(key, value, changed) VALUES('made-up.since', '1', 1900000000)")
        db.execute("UPDATE settings SET sealed=? WHERE key='_watch.receiver'", (crypto.enc(json.dumps(
            {"secret": "made-up-since-" + "s" * 29, "slot": "1", "created": 1900000000, "by": first})),))
        for name, value in (("require_2fa", "1"), ("oidc", '{"issuer":"https://since.example.test"}'),
                            ("backup.schedule", "daily"), ("backup.keep", "9"), ("update.dismissed", "made-up"),
                            (offsite.UID_META, "made-up-since"), (offsite.ENV_META, '{"made-up": 1}'),
                            (offsite.LOCK_META, '{"days": 3, "until": 1900000000}')):
            dbm.meta_set(db, name, value)
        for name in ("oidc.secret", "notify.token", *offsite.SEALED_META):
            dbm.meta_set(db, name, crypto.enc("made up, since: " + name))
        db.execute("INSERT INTO update_runs(run, from_version, to_version, state, created_name, created, finished) "
                   "VALUES('made-up-since', '0.4.2', '0.5.0', 'done', 'made-up', 1900000000, 1900000000)")
    from server import activity
    activity.log(db, "password", {"id": first, "username": "recorder"}, None, {"name": "made up, since the backup"})
    if killed:
        print("\x1e" + json.dumps("killed"), file=sys.__stdout__, flush=True)
        os._exit(0)
    db.close()


def _py_other_since():
    """Since the update began: the second profile's number is another's, and the first account has another name. Lines
    of both are logged."""
    from server import activity
    db = _database()
    who = db.execute("SELECT id, username FROM users ORDER BY id LIMIT 1").fetchone()
    second = db.execute("SELECT id FROM profiles ORDER BY id LIMIT 1 OFFSET 1").fetchone()[0]
    db.execute("UPDATE profiles SET uid='made-up-another' WHERE id=?", (second,))
    db.execute("UPDATE users SET username='made-up-renamed' WHERE id=?", (who[0],))
    activity.log(db, "create", {"id": who[0], "username": "made-up-renamed"}, second, {"name": "another profile's"})
    activity.log(db, "password", {"id": who[0], "username": "made-up-renamed"}, None, {"name": "a renamed account's"})
    db.close()


def _py_not_ready():
    _not_ready()


def _py_rows():
    import sqlite3
    from server import config, crypto
    crypto.keyring.load()
    if not os.path.exists(config.DB_PATH):
        return {}
    db = sqlite3.connect(config.DB_PATH)
    try:
        out = {}
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
            cursor = db.execute(f'SELECT rowid, * FROM "{name}" ORDER BY rowid')
            out[name] = {"columns": [c[0] for c in cursor.description],
                         "rows": [[_opened(v) if isinstance(v, str) else {"bytes": v.hex()} if isinstance(v, bytes)
                                   else v for v in row] for row in cursor.fetchall()]}
        return out
    finally:
        db.close()


def _py_sealed():
    """{"table.column": [how many of its values are stored sealed, how many are there and not sealed]}."""
    import sqlite3
    from server import config, crypto
    db = sqlite3.connect(config.DB_PATH)
    try:
        out = {}
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for column in db.execute(f'PRAGMA table_info("{name}")').fetchall():
                mark = f'substr("{column[1]}", 1, {len(crypto.FIELD)})=?'
                out[f"{name}.{column[1]}"] = list(db.execute(
                    f'SELECT COUNT(CASE WHEN {mark} THEN 1 END), COUNT(CASE WHEN {mark} THEN NULL ELSE "{column[1]}" '
                    f'END) FROM "{name}"', (crypto.FIELD, crypto.FIELD)).fetchone())
        return out
    finally:
        db.close()


def _py_lose_a_named_file():
    """One file removed that the database still names."""
    from server import crypto
    db = _database()
    try:
        for (path,) in db.execute("SELECT path FROM documents ORDER BY id").fetchall():
            if os.path.isfile(path := crypto.dec(path)):
                os.remove(path)
                return "removed"
        return "none"
    finally:
        db.close()


def _py_files():
    """{name: the hash of what it holds, opened} of every file of the data folder but the database's and the lock."""
    from server import config, crypto
    crypto.keyring.load()
    out = {}
    for folder, _, names in os.walk(config.DATA_DIR):
        for n in names:
            path = os.path.join(folder, n)
            name = os.path.relpath(path, config.DATA_DIR).replace(os.sep, "/")
            if name == "app.lock" or name.startswith("sanguity.db"):
                continue
            # SQLite's own beside a database set aside, where nothing waits in it: which program leaves them varies
            beside = re.fullmatch(r"before-restore-[^/]+/sanguity\.db-(shm|wal)", name)
            if beside and (beside[1] == "shm" or not os.path.getsize(path)):
                continue
            with open(path, "rb") as f:
                data = f.read()
            if crypto.file_is_encrypted(path):
                try:
                    data = b"".join(crypto.iter_file(path))
                except Exception:   # the receiver's, which it alone seals again
                    pass   # weakened: its stored bytes are compared instead
            out[name] = hashlib.sha256(data).hexdigest()
    return out


def _py_manage(*args):
    from server import manage
    out = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            manage.run(list(args))
        except SystemExit as e:
            if e.code not in (None, 0):
                code = 1
                print(e.code)
    return {"exit": code, "said": out.getvalue()}


def _py_under_way(name):
    """An update under way, which makes this backup first."""
    from server import backup, updater
    db = _database()
    db.execute("DELETE FROM update_runs WHERE state NOT IN ('done')")
    db.execute("INSERT INTO update_runs(run, from_version, to_version, state, created_name, created) "
               "VALUES('made-up-run', '0.4.2', '0.5.0', 'backing_up', 'made-up', 1)")
    updater.named(db, name)
    db.close()
    backup.create(name=name)


def _py_stop_restore(archive, after, count):
    """A restore whose process ends after its count'th note or move, as a killed one."""
    from server import backup
    seen = [0]
    note, move = backup._note, shutil.move

    def ends():
        seen[0] += 1
        if seen[0] == count:
            print("\x1e" + json.dumps("stopped"), file=sys.__stdout__, flush=True)
            os._exit(0)

    def noted(state, **now):
        note(state, **now)
        if after == "note":
            ends()

    def moved(*args):
        move(*args)
        if after == "move":
            ends()
    backup._note, shutil.move = noted, moved
    backup.restore(archive)
    return "never reached"


def _worker(phase, args):
    socket.socket.connect = socket.create_connection = _no_network
    got = globals()["_py_" + phase](*args)
    print("\x1e" + json.dumps(got), flush=True)


# ---------------------------------------------------------------- the two programs over one place

class Place:
    """A data folder, its key and its backups, under a path of its own that stays the same."""

    def __init__(self, name):
        self.top = os.path.join(BASE, name)
        self.data = os.path.join(self.top, "data")
        self.key = os.path.join(self.top, "keys", "data_key")
        self.backups = os.path.join(self.top, "backups")

    def env(self):
        import record
        env = record._env(self.data, "UTC")
        env.update(SANGUITY_BUILD=os.path.join(self.data, "build"), TMPDIR=os.path.join(self.top, "tmp"),
                   SANGUITY_KEY_FILE=self.key, SANGUITY_BACKUPS=self.backups)
        return env

    def empty(self, key_of=None):
        shutil.rmtree(self.top, ignore_errors=True)
        for name in ("data", "tmp", "keys", "backups"):
            os.makedirs(os.path.join(self.top, name))
        if key_of:
            shutil.copy(key_of.key, self.key)
        return self

    def save(self, name):
        saved = os.path.join(self.top + ".saved", name)
        shutil.rmtree(saved, ignore_errors=True)
        shutil.copytree(self.top, saved, symlinks=True)

    def back(self, name):
        shutil.rmtree(self.top, ignore_errors=True)
        shutil.copytree(os.path.join(self.top + ".saved", name), self.top, symlinks=True)
        return self

    def build_times(self):
        """{name: when it was last written, in nanoseconds} of the setup build's files."""
        build = os.path.join(self.data, "build")
        return {os.path.relpath(os.path.join(folder, n), build): os.stat(os.path.join(folder, n)).st_mtime_ns
                for folder, _, names in os.walk(build) for n in names}

    def command(self, phase, *args):
        return [sys.executable, "-B", os.path.abspath(__file__), "--py", phase, json.dumps(args)]

    def py(self, phase, *args):
        done = subprocess.run(self.command(phase, *args), env=self.env(), cwd=ROOT, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=WAIT)
        said = [line for line in done.stdout.split("\n") if line.startswith("\x1e")]
        if done.returncode or not said:
            raise AssertionError(f"python {phase} ended {done.returncode}: {done.stderr[-3000:]}")
        return json.loads(said[-1][1:])

    def rust(self, command, *args, ok=True, stop_at=None):
        """stop_at: the step the store ends the process at (STORE_STOP_AT, exit 9), which gives None."""
        env = self.env()
        if stop_at:
            env["STORE_STOP_AT"] = stop_at
        done = subprocess.run([EXE, command, self.data, *args], env=env, cwd=self.top,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=WAIT)
        if stop_at and done.returncode == 9:
            return None
        if stop_at or ok is not None and (done.returncode == 0) != ok or done.returncode not in (0, 1):
            raise AssertionError(f"rust {command} ended {done.returncode}: {done.stdout[-2000:]} {done.stderr[-2000:]}")
        return json.loads(done.stdout.split("\n")[-2]) if done.stdout else None

    def started(self, test):
        got = self.py("start")
        test.assertEqual((got["refused"], got.get("owed")), (None, []), got)
        test.assertTrue(got["ready"])
        return got

    def raw(self):
        """{name: (mode, the stored bytes' hash)} of everything under data/."""
        out = {}
        for folder, folders, names in os.walk(self.data):
            for n in folders + names:
                path = os.path.join(folder, n)
                held = ""
                if os.path.isfile(path):
                    with open(path, "rb") as f:
                        held = hashlib.sha256(f.read()).hexdigest()
                out[os.path.relpath(path, self.data)] = (os.lstat(path).st_mode, held)
        return out


def first_line(process):
    """The first line a process says, waited for no longer than any other."""
    if not select.select([process.stdout], [], [], WAIT)[0]:
        raise AssertionError("a process said nothing")
    return process.stdout.readline()


def open_by(process, path):
    """Waits until the process has the file open."""
    path, fds = os.path.realpath(path), f"/proc/{process.pid}/fd"
    until = time.monotonic() + WAIT
    while time.monotonic() < until and process.poll() is None:
        for fd in os.listdir(fds):
            with contextlib.suppress(FileNotFoundError):   # closed since it was listed
                if os.readlink(os.path.join(fds, fd)) == path:
                    return
        time.sleep(0.05)
    raise AssertionError(f"{os.path.basename(path)} was never opened")


def fresh(kind, state="settled"):
    """The kind's folder as it was made ("before") or after 0.4.2's start ("settled"), made once and put back."""
    place = Place(kind)
    if os.path.isdir(os.path.join(place.top + ".saved", state)):
        return place.back(state)
    if state == "before":
        place.empty().py("make", kind)
    else:
        fresh(kind, "before")
        got = place.py("settle", kind)
        if got["refused"] or got["owed"]:
            raise AssertionError(f"{kind}: {got}")
    place.save(state)
    return place


def by_number(table):
    """{row number: {column: value}}; meta's rows by their name, as a start removes one and writes it again."""
    columns = table["columns"]
    if columns[1:] == ["k", "v"]:
        return {row[1]: {"k": row[1], "v": row[2]} for row in table["rows"]}
    return {row[0]: dict(zip(columns, row)) for row in table["rows"]}


def differences(old, new, without=()):
    """{table: {row number: the columns that differ, or "added" or "removed"}}."""
    out = {}
    for name in sorted({*old, *new} - set(without)):
        was, now = by_number(old[name]), by_number(new[name])
        said = {n: "added" for n in now if n not in was}
        said.update({n: "removed" for n in was if n not in now})
        for n in was.keys() & now.keys():
            if columns := sorted(c for c in was[n] if was[n][c] != now[n].get(c)):
                said[n] = columns
        if said:
            out[name] = said
    return out


def records_of(rows):
    """What two restores of one backup have to agree on: everything but the line 0.4.2 writes of its restore (the
    Rust's caller writes it: part of the app, not of the store) and the note that the folder is ready."""
    out = dict(rows)
    # the numbers given out, so that none is given again; the log's own goes by its lines about the restore
    given = out[SQLITES]
    out[SQLITES] = {**given, "rows": sorted(row[1:] for row in given["rows"] if row[1] != "activity")}
    log = out["activity"]
    at = log["columns"].index("action")
    out["activity"] = {**log, "rows": [row for row in log["rows"] if row[at] != "backup.restore"]}
    meta = out["meta"]
    out["meta"] = {**meta, "rows": sorted(row[1:] for row in meta["rows"] if row[1] not in NOTES_OF_THE_TIME)}
    return out


def unstamped(files):
    """The folders today's data and the receiver's are left in are named by the second of the restore."""
    return {re.sub(r"^(watch-restored|before-restore)-[0-9-]+/", r"\1/", name): held for name, held in files.items()}


def lines(rows):
    return [by_number(rows["activity"])[row[0]] for row in rows["activity"]["rows"]]


def in_backup(archive):
    """{name: value} of the two meta rows of a backup's database that the comparisons are about."""
    with tarfile.open(archive, "r:gz") as tar, tempfile.TemporaryDirectory(dir=BASE) as folder:
        path = os.path.join(folder, "backed-up.db")
        _write(path, tar.extractfile("sanguity.db").read())
        with contextlib.closing(sqlite3.connect(path)) as db:
            return dict(db.execute("SELECT k, v FROM meta WHERE k IN ('ready_for_0.5.0', 'activity_pruned')"))


def aside_database(place):
    """({table: its rows}, the bytes waiting in its -wal) of the database in the folder aside, opened as a copy."""
    (aside,) = [name for name in os.listdir(place.data) if name.startswith("before-restore-")]
    held = os.path.join(place.data, aside, "sanguity.db")
    waiting = os.path.getsize(held + "-wal") if os.path.exists(held + "-wal") else 0
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        path = os.path.join(folder, "aside.db")
        shutil.copy(held, path)
        if waiting:
            shutil.copy(held + "-wal", path + "-wal")
        with contextlib.closing(sqlite3.connect(path)) as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            return {table: sorted(map(repr, db.execute(f'SELECT * FROM "{table}"'))) for table in tables}, waiting


def without_aside_database(files):
    return {name: held for name, held in files.items()
            if not re.fullmatch(r"before-restore/sanguity\.db(-wal|-shm)?", name)}


# ---------------------------------------------------------------- the tests

def setUpModule():
    global EXE, BASE
    try:
        cargo = run_tests.find_cargo()
    except run_tests.CantRun as e:
        if REQUIRED:
            raise AssertionError(str(e))
        raise unittest.SkipTest(str(e))   # weakened: only outside CI's rust job, which sets SANGUITY_PARITY=1
    done = subprocess.run([cargo, "build", "--locked", "-p", "store", "--example", "folder",
                           "--message-format=json-render-diagnostics"],
                          cwd=os.path.join(ROOT, "crates"), stdout=subprocess.PIPE, text=True, check=True)
    for line in done.stdout.splitlines():
        message = json.loads(line)
        if message.get("reason") == "compiler-artifact" and message["target"]["name"] == "folder":
            EXE = message["executable"]
    if not EXE:
        raise AssertionError("cargo built no folder example")
    BASE = os.path.realpath(tempfile.mkdtemp(prefix="sanguity-rust-store-"))


def tearDownModule():
    if BASE:
        shutil.rmtree(BASE, ignore_errors=True)


class PythonAndRust(unittest.TestCase):
    maxDiff = 4000

    def test_refused_untouched_before_0_4_2(self):
        self.each(self.refused)

    def refused(self, kind):
        place = fresh(kind, "before")
        before = place.raw()
        for command, *args in (["look"], ["rows"], ["touch"], ["hold"], ["reseal"], ["backup", place.backups]):
            said = place.rust(command, *args, ok=False)["error"]
            self.assertRegex(said, "NotSettled|Older", command)
        self.assertEqual(place.raw(), before)
        self.assertEqual(os.listdir(place.backups), [])

    def test_settled_then_rust_then_python(self):
        self.each(self.there_and_back)

    def there_and_back(self, kind):
        place = fresh(kind)
        rows, files = place.py("rows"), place.py("files")
        self.assertEqual(place.rust("rows"), rows)
        # what a start of 0.4.2's does by itself, to be told from what Rust's writes make it do
        place.save("control")
        place.started(self)
        alone = differences(rows, place.py("rows"))
        place.back("control")

        sealed = place.py("sealed")
        touched = place.rust("touch")
        after, now = place.py("rows"), place.py("files")
        # nothing Rust wrote again is stored in the clear
        written = place.py("sealed")
        held = [column for column, (n, _) in written.items() if n or sealed.get(column, [0])[0]]
        self.assertEqual({c: (sealed[c], written[c]) for c in held if written[c][0] < sealed[c][0]}, {})
        # meta has rows that are plain by design, Rust's own among them
        self.assertEqual({c: (sealed[c], written[c]) for c in held if written[c][1] > sealed[c][1] and c != "meta.v"}, {})
        said = {c["table"]: c for c in touched["changed"]}
        self.assertEqual(len(said), len(touched["changed"]))
        held = {name for name, table in rows.items() if table["rows"]}
        self.assertEqual(held - set(said) - READ_ONLY - {SQLITES}, set(), "a table with rows and no change")
        if kind == "full":
            self.assertEqual(set(rows) - set(said), READ_ONLY | {SQLITES})
        found = differences(rows, after, [SQLITES])
        # the note of the last clean-up of the activity log, which goes with Rust's line in it as with 0.4.2's
        found["meta"].pop("activity_pruned", None)
        self.assertEqual(sorted(found), sorted(said))
        for table, change in said.items():
            self.assertEqual(len(found[table]), 1, table)
            (number, columns), = found[table].items()
            if columns != "added":
                self.assertIn(change["column"], columns, table)
                self.assertTrue(set(columns) <= {change["column"], "changed", "changed_by"}, (table, columns))
            value = by_number(after[table])[number][change["column"]]
            if change["column"] in ("body", "previous"):
                self.assertEqual(json.loads(value), json.loads(change["value"]), table)
            else:
                self.assertEqual(value, change["value"], table)
        added = touched["added"]
        self.assertEqual(now.pop(added), hashlib.sha256(SAID.encode()).hexdigest())
        with open(os.path.join(place.data, added), "rb") as f:
            self.assertEqual(f.read(4), b"SGE1")
        self.assertTrue(touched["removed"])
        gone = os.path.dirname(added) + "/made-up-to-remove.bin"
        files.pop(gone)
        self.assertEqual(now, files)

        place.started(self)
        started = differences(after, place.py("rows"))
        self.assertEqual({t: sorted(map(str, d.values())) for t, d in started.items()},
                         {t: sorted(map(str, d.values())) for t, d in alone.items()},
                         "0.4.2's start does something to what Rust wrote that it does not do by itself")

    def test_a_new_rust_install_starts_on_0_4_2(self):
        place = Place("new").empty()
        _write(place.key, base64.b64encode(bytes(range(64, 96))) + b"\n")
        self.assertEqual(place.rust("look"), {"look": "new"})
        place.rust("touch")
        rows = place.rust("rows")
        place.started(self)
        now = place.py("rows")
        for table in ("settings", "activity"):
            self.assertEqual(now[table]["rows"][:len(rows[table]["rows"])], rows[table]["rows"], table)
        self.assertIn(["made_up_by_rust", SAID], [row[1:] for row in now["meta"]["rows"]])
        self.assertEqual(place.rust("look"), {"look": "settled"})

    def each(self, body, kinds=KINDS):
        with concurrent.futures.ThreadPoolExecutor(AT_ONCE) as pool:
            done = [(kind, pool.submit(body, kind)) for kind in kinds]
        for kind, future in done:
            with self.subTest(kind):
                future.result()

    def both_restore(self, kind, source, archive):
        """The backup restored by each side into a machine without a database, started once by 0.4.2: the same.
        Returns what it holds, for the other side's backup of the same folder to be held to."""
        by_rust, by_python = Place(f"{kind}-by-rust").empty(source), Place(f"{kind}-by-python").empty(source)
        got = by_rust.rust("restore", archive)
        self.assertEqual((got["kept"], got["untidy"]), (False, 0))
        done = by_python.py("manage", "restore", archive, "--yes")
        self.assertEqual(done["exit"], 0, done["said"])
        times = by_rust.build_times()
        self.assertEqual(times, by_python.build_times())   # a setup reads another time as a changed file
        by_rust.started(self)
        by_python.started(self)
        rows, files = records_of(by_rust.py("rows")), unstamped(by_rust.py("files"))
        self.assertEqual(rows, records_of(by_python.py("rows")))
        self.assertEqual(files, unstamped(by_python.py("files")))
        files.pop("watch-restored/restore.json", None)   # names its backup
        return rows, files, times

    def test_backup_each_way(self):
        self.each(self.backup_each_way)

    def backup_each_way(self, kind):
        place = fresh(kind)
        done = place.py("manage", "backup", place.backups)
        self.assertEqual(done["exit"], 0, done["said"])
        (name,) = os.listdir(place.backups)
        archive = os.path.join(BASE, f"{kind}-python.tar.gz")
        shutil.move(os.path.join(place.backups, name), archive)
        got = place.rust("check", archive)
        self.assertTrue(got["ok"], got["report"])
        self.assertEqual(got["origin"], "Unconfirmed")   # made by 0.4.2
        from_python = self.both_restore(kind, place, archive)

        place.back("settled")
        made = place.rust("backup", place.backups)
        self.assertEqual((made["left_out"], made["plain"]), (0, 0), made)
        archive = os.path.join(place.backups, made["name"])
        done = place.py("manage", "check", archive)
        self.assertEqual(done["exit"], 0, done["said"])
        self.assertIn("Good:", done["said"])
        if kind == "full":
            self.assertEqual(made["lacks"], "Lacks { photos: 0, cards: 0, uploads: 0, documents: 0, unnamed: 0 }")
        self.assertEqual(place.rust("check", archive)["origin"], "Made")
        for was, now in zip(from_python, self.both_restore(kind, place, archive)):
            self.assertEqual(was, now)
        if kind == "full":
            self.refused_by_a_check(place, archive)

    def refused_by_a_check(self, place, archive):
        """A backup with a byte changed, and one of a folder 0.4.2 has not finished a start on, which no restore takes:
        neither passes a check. One that lacks a file its database names says so."""
        with open(archive, "rb") as f:
            data = bytearray(f.read())
        data[len(data) // 2] ^= 1
        changed = os.path.join(BASE, "changed.tar.gz")
        _write(changed, bytes(data))
        self.assertIsNot(place.rust("check", changed, ok=None).get("ok"), True)
        place.back("settled")
        self.assertEqual(place.py("lose_a_named_file"), "removed")
        place.py("not_ready")
        done = place.py("manage", "backup", place.backups)
        self.assertEqual(done["exit"], 0, done["said"])
        (name,) = os.listdir(place.backups)
        self.assertIs(place.rust("check", os.path.join(place.backups, name))["ok"], False)
        place.back("settled")
        self.assertEqual(place.py("lose_a_named_file"), "removed")
        self.assertEqual(place.rust("backup", place.backups)["lacks"],
                         "Lacks { photos: 0, cards: 0, uploads: 1, documents: 0, unnamed: 0 }")

    def test_a_restore_over_todays_data(self):
        """The same backup restored over the same data by 0.4.2 and by the Rust: every table and every file."""
        self.each(self.over_today, ["full", "old-0.4.0", "demo"])

    def named(self, rust, python, archive):
        """The tables of the two results without what DIFFERENCES names (task 14's report): (rust, python, {name: how
        many rows it took out of 0.4.2's})."""
        rust, python, backed, taken = dict(rust), dict(python), in_backup(archive), {}
        marks = [{row[1]: row[2] for row in side["meta"]["rows"]} for side in (rust, python)]
        # the ready row is Rust's own: the backup's stays, where 0.4.2 takes it out and its next start writes it again
        self.assertIsNotNone(backed.get("ready_for_0.5.0"))
        self.assertEqual([m.get("ready_for_0.5.0") for m in marks], [backed["ready_for_0.5.0"], None])
        # the note of the day's clean-up of the log is set by writing a line, as 0.4.2 does of its restore
        self.assertEqual(marks[0].get("activity_pruned"), backed.get("activity_pruned"))
        for side in (rust, python):
            meta, given = side["meta"], side[SQLITES]
            side["meta"] = {**meta, "rows": [row for row in meta["rows"]
                                             if row[1] not in ("ready_for_0.5.0", "activity_pruned")]}
            # the line about the restore is the caller's to write, which the example does not do: its number goes too
            side[SQLITES] = {**given, "rows": [row for row in given["rows"] if row[1] != "activity"]}
        # a membership has no number but SQLite's hidden one, which nothing refers to: 0.4.2 copies today's rows in the
        # order of its index by profile, the Rust as they lie. Compared by what they hold (not in DIFFERENCES)
        for side in (rust, python):
            held = sorted((row[1:] for row in side["memberships"]["rows"]), key=repr)
            side["memberships"] = {**side["memberships"], "rows": [[n, *row] for n, row in enumerate(held)]}
        log = python["activity"]
        action, detail = (log["columns"].index(name) for name in ("action", "detail"))
        kept = [row for row in log["rows"] if row[action] != "backup.restore"
                or any(made in str(row[detail]) for made in ("since the backup", "by Rust"))]
        taken["the restore's own line"] = len(log["rows"]) - len(kept)
        python["activity"] = {**log, "rows": kept}
        return rust, python, taken

    def over_today(self, kind):
        """In the kind's own place, as its rows name their files by the whole path."""
        place = fresh(kind)
        if kind == "old-0.4.0":   # a backup of the Rust's making; the others are 0.4.2's
            archive = os.path.join(place.backups, place.rust("backup", place.backups)["name"])
        else:
            done = place.py("manage", "backup", place.backups)
            self.assertEqual(done["exit"], 0, done["said"])
            (name,) = os.listdir(place.backups)
            archive = os.path.join(place.backups, name)
        shutil.move(archive, archive := os.path.join(BASE, f"{kind}-over.tar.gz"))
        place.save("backed-up")
        full = ["kept", "deleted", "revoked", "accounts", "waiting", "unreadable", "other"]
        for what in full if kind == "full" else ["since"]:
            with self.subTest(kind, since=what):
                place.back("backed-up").py("since", kind, what)
                place.save("since")
                done = place.py("manage", "restore", archive, "--yes")
                self.assertEqual(done["exit"], 0, done["said"])
                python, files, times = place.py("rows"), place.py("files"), place.build_times()
                by_python = aside_database(place) if what == "waiting" else None
                got = place.back("since").rust("restore", archive)
                # over a database that is unreadable or another install's nothing of today's is kept or counted; the
                # line about a deleted profile has nowhere to go, and the Rust says so
                kept = what not in ("unreadable", "other")
                left_out = int(what == "deleted") if kept else None
                self.assertEqual((got["kept"], got["untidy"], got["left_out"]), (kept, 0, left_out), got)
                held = place.py("files") if what != "waiting" else None
                if what == "waiting":
                    # the Rust sets the database and its full -wal aside as they are, 0.4.2 folds them in first: the
                    # same rows. Looked at before anything opens the folder again
                    rows, waiting = aside_database(place)
                    self.assertGreater(waiting, 0, "no rows were waiting in today's -wal")
                    self.assertEqual((by_python[1], rows), (0, by_python[0]))
                    held, files = without_aside_database(unstamped(place.py("files"))), without_aside_database(
                        unstamped(files))
                rust, python, taken = self.named(place.py("rows"), python, archive)
                self.assertEqual(differences(python, rust), {})
                self.assertEqual(taken["the restore's own line"], 1)
                self.assertEqual(unstamped(held), unstamped(files))
                self.assertEqual(place.build_times(), times)
                place.started(self)
                if kind == "full" and what in ("kept", "waiting"):
                    self.stopped_over_today(place, archive, "restore", what)

    def stopped_over_today(self, place, archive, how, over="kept"):
        """The Rust's restore over today's data, stopped, and put back by 0.4.2: today's again."""
        place.back("since")
        rows, files = place.py("rows"), place.py("files")
        for stop in ("swapped", "finishing"):
            with self.subTest(how, stopped=stop, over=over):
                place.back("since")
                self.assertIsNone(place.rust(how, archive, stop))
                done = place.py("manage", "restore", "--put-back", "--yes")
                self.assertEqual(done["exit"], 0, done["said"])
                self.assertEqual(differences(rows, place.py("rows")), {})
                self.assertEqual(unstamped(place.py("files")), files)
                place.started(self)
        if (how, over) == ("restore", "kept"):
            self.stopped_between(place, archive, rows, files)

    def stopped_between(self, place, archive, rows, files):
        """Stopped with today's database moved and nothing else, and a put-back of the Rust's stopped with the
        backup's database gone and today's not back: 0.4.2 ends both."""
        for what, restore_at, back_at in (("between two moves", "restore_moved", None),
                                          ("half put back", None, "back_cleared")):
            with self.subTest(what):
                place.back("since")
                if back_at:
                    self.assertIsNone(place.rust("restore", archive, "swapped"))
                    self.assertIsNone(place.rust("put-back", stop_at=back_at))
                else:
                    self.assertIsNone(place.rust("restore", archive, stop_at=restore_at))
                self.assertFalse(os.path.exists(os.path.join(place.data, "sanguity.db")))
                done = place.py("manage", "restore", "--put-back", "--yes")
                self.assertEqual(done["exit"], 0, done["said"])
                self.assertEqual(differences(rows, place.py("rows")), {})
                self.assertEqual(unstamped(place.py("files")), files)
                place.started(self)

    def test_0_4_2_goes_back_over_a_folder_rust_ran(self):
        self.each(self.goes_back)

    def goes_back(self, kind):
        place = fresh(kind)
        place.py("under_way", BEFORE_UPDATE)
        rows, files = place.py("rows"), place.py("files")
        # the Rust goes back only with a backup it can confirm: one of its own, under the name the update's row has
        archive = os.path.join(place.backups, BEFORE_UPDATE)
        os.replace(os.path.join(place.backups, place.rust("backup", place.backups)["name"]), archive)
        touched = place.rust("touch")
        if kind == "full":
            place.py("other_since")
        place.save("updated")
        done = place.py("manage", "restore", archive, "--rollback", "--yes")
        self.assertEqual(done["exit"], 0, done["said"])
        now = place.py("rows")
        self.rust_goes_back(kind, place, archive, now, place.py("files"))
        if kind == "full":
            place.back("updated").save("since")
            self.stopped_over_today(place, archive, "rollback")
            place.back("by-python")
        # who is signed in, a sign-in at a source under way and the update's own row are the rollback's to end
        aside = ("activity", "sessions", "connect_pending", "update_runs", "meta", SQLITES)
        self.assertEqual(differences(rows, now, aside), {})
        self.assertTrue([line for line in lines(now) if "by Rust" in str(line["detail"])], "Rust's activity line is lost")
        held = place.py("files")
        self.assertNotIn(touched["added"], held)
        self.assertEqual({n: h for n, h in held.items() if n.startswith(("profiles/", "build/"))},
                         {n: h for n, h in files.items() if n.startswith(("profiles/", "build/"))})
        place.started(self)

    def rust_goes_back(self, kind, place, archive, python, files):
        """The Rust's way back over the same data as 0.4.2's, which gave `python` and `files`: the same, but for what
        DIFFERENCES names."""
        place.save("by-python")
        place.back("updated")
        got = place.rust("rollback", archive)
        self.assertEqual((got["kept"], got["untidy"]), (False, 0), got)
        self.assertGreater(got["carried"], 0, got)
        if kind == "full":   # the line of another profile's is not one that was to come along: none is left out
            self.assertEqual(got["left_out"], 0, got)
        rust, held = place.py("rows"), place.py("files")
        rust, python, taken = self.named(rust, python, archive)
        if kind == "full":   # 0.4.2 goes by the number: a line of a profile, and of an account, that is another's today
            theirs = [line for line in lines(python) if "another profile's" in str(line["detail"])]
            ours = [line for line in lines(rust) if "another profile's" in str(line["detail"])]
            self.assertEqual((len(theirs), len(ours)), (1, 0), "a line of another profile's")
            python["activity"] = {**python["activity"], "rows": [row for row in python["activity"]["rows"]
                                                                 if row[0] != theirs[0]["id"]]}
            renamed = [line for line in lines(python) if "a renamed account's" in str(line["detail"])]
            (ours,) = [line for line in lines(rust) if "a renamed account's" in str(line["detail"])]
            self.assertEqual((renamed[0]["actor_id"] is None, ours["actor_id"]), (False, None))
            at = python["activity"]["columns"].index("actor_id")
            python["activity"] = {**python["activity"], "rows": [
                [None if i == at and row[0] == renamed[0]["id"] else v for i, v in enumerate(row)]
                for row in python["activity"]["rows"]]}
        self.assertEqual(differences(python, rust), {})
        self.assertEqual(taken["the restore's own line"], 1)
        self.assertEqual(unstamped(held), unstamped(files))
        place.started(self)

    def test_a_stopped_restore_each_way(self):
        self.each(lambda kind: (self.python_stopped(kind), self.rust_stopped(kind)), ("old-0.4.0", "full"))

    def python_stopped(self, kind):
        """0.4.2's restore over today's data, and into a folder without a database, stopped: Rust puts it back."""
        place = fresh(kind)
        points = [("note", 1), ("move", 1), ("note", 3)]
        if kind == "full":   # beside the receiver's keys folder, where 0.4.2 stages the receiver's data
            os.mkdir(os.path.join(place.data, "watch-keys"))
            points.append(("note", 5))
        done = place.py("manage", "backup", place.backups)
        self.assertEqual(done["exit"], 0, done["said"])
        (name,) = os.listdir(place.backups)
        archive = os.path.join(place.backups, name)
        place.save("today")
        rows, files = place.py("rows"), place.py("files")
        for after, count in points:
            with self.subTest(after=after, count=count):
                place.back("today")
                self.assertEqual(place.py("stop_restore", archive, after, count), "stopped")
                self.assertRegex(place.rust("look", ok=False)["error"], "Restore")
                self.assertTrue(place.rust("put-back")["was"])
                self.assertEqual(place.py("rows"), rows)
                self.assertEqual(place.py("files"), files)
                place.rust("look")
        new = Place(f"{kind}-new-machine").empty(place)
        _write(os.path.join(new.data, "build", "made-up.json"), b"{}")
        before = new.py("files")
        self.assertEqual(new.py("stop_restore", archive, "move", 1), "stopped")
        self.assertTrue(new.rust("put-back")["was"])
        self.assertEqual((new.py("files"), new.py("rows")), (before, {}))

    def rust_stopped(self, kind):
        """The Rust's restore into a folder without a database, stopped: 0.4.2 puts it back."""
        place = fresh(kind)
        made = place.rust("backup", place.backups)
        archive = os.path.join(place.backups, made["name"])
        for stop in ("swapped", "finishing"):
            with self.subTest(stop=stop):
                new = Place(f"{kind}-new-machine").empty(place)
                _write(os.path.join(new.data, "build", "made-up.json"), b"{}")
                if kind == "full":
                    os.mkdir(os.path.join(new.data, "watch-keys"))
                before = new.py("files")
                self.assertIsNone(new.rust("restore", archive, stop))
                self.assertIn("restore-under-way.json", new.py("files"))
                done = new.py("manage", "restore", "--put-back", "--yes")
                self.assertEqual(done["exit"], 0, done["said"])
                self.assertEqual((new.py("files"), new.py("rows")), (before, {}))

    def test_key_changed_by_one_read_by_the_other(self):
        self.each(self.key_changed)

    def key_changed(self, kind):
        place = fresh(kind)
        def of_the_app(files):   # the receiver seals its own again
            return {name: held for name, held in files.items() if not name.startswith("watch/")}

        rows, files = place.py("rows"), of_the_app(place.py("files"))
        with open(place.key, "rb") as f:
            old = f.read()
        second, third = (base64.b64encode(bytes([n]) * 32) + b"\n" for n in (7, 9))

        _write(place.key, second + old)
        done = place.py("manage", "reencrypt")
        self.assertEqual(done["exit"], 0, done["said"])
        _write(place.key, second)   # the old line goes: nothing of the records needs it
        # but for the removed rows kept for "Put back": 0.4.2 seals such a row again and not what is sealed inside
        # it (DIFFERENCES.md), so that can't be opened once the old line is gone
        kept = {"sync_removed": {n: ["row"] for n in by_number(rows["sync_removed"])}} if kind == "full" else {}
        self.assertEqual(differences(rows, place.rust("rows")), kept)
        self.assertEqual(of_the_app(place.py("files")), files)
        place.rust("touch")

        place.back("settled")
        _write(place.key, third + old)
        place.rust("reseal")
        _write(place.key, third)
        self.assertEqual(differences(rows, place.py("rows")), {})
        self.assertEqual(of_the_app(place.py("files")), files)
        place.started(self)

    def test_never_both(self):
        place = fresh("full")
        piped = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True,
                 "env": place.env()}
        with subprocess.Popen([EXE, "hold", place.data], cwd=place.top, **piped) as rust:
            try:
                self.assertIn("holding", first_line(rust))
                done = place.py("manage", "backup", place.backups)
                self.assertEqual(done["exit"], 0, done["said"])
                (name,) = os.listdir(place.backups)
                done = place.py("manage", "restore", os.path.join(place.backups, name), "--yes")
                self.assertEqual(done["exit"], 1, done["said"])
                self.assertIn("running", done["said"])
                before = place.raw()
                with subprocess.Popen(place.command("start"), cwd=ROOT, **piped) as python:
                    try:
                        open_by(python, os.path.join(place.data, "app.lock"))
                        with self.assertRaises(subprocess.TimeoutExpired):   # it waits at the lock
                            python.wait(timeout=3)
                        now = place.raw()
                        for n in ("sanguity.db", "sanguity.db-wal"):
                            self.assertEqual(now.get(n), before.get(n), n)
                        rust.communicate("", timeout=WAIT)
                        out, err = python.communicate("", timeout=WAIT)
                    finally:
                        python.kill()
                got = json.loads(out.split("\x1e")[-1])
                self.assertEqual((got["refused"], got.get("owed")), (None, []), err)
            finally:
                rust.kill()

        archive = os.path.join(place.backups, name)
        with subprocess.Popen(place.command("start", True), cwd=ROOT, **piped) as python:
            try:
                self.assertIn("holding", first_line(python))
                before = place.raw()
                for command, *args in (["look"], ["rows"], ["touch"], ["hold"], ["reseal"], ["put-back"],
                                       ["restore", archive], ["backup", place.backups]):
                    self.assertIn("PythonRunning", place.rust(command, *args, ok=False)["error"], command)
                self.assertEqual(place.raw(), before)
                python.communicate("", timeout=WAIT)
            finally:
                python.kill()
        place.rust("look")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--py"]:
        _worker(sys.argv[2], json.loads(sys.argv[3]))
    else:
        unittest.main()
