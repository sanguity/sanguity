"""What a start of the server does to a data folder: for the startup/ cases (cases/startup.py), None for every other.
The case's folder is built in one process, started in a second and started once more in a third, at a fixed path (FIXED)
so that it can be made again byte for byte, and kept beside the recording as <out>.inputs/<name>.tar.gz. README.md,
"The startup layer".

{"before": {"input", "ready", "version", "schema", "sql", "tables", "files"},
 "first":  {"refused", "said", "logged", "notes", "stands", "repaired", "ready", "version", "untouched", "schema",
            "sql", "tables", "rewritten", "files"},
 "second": the same}

Run as a script, it is one of those processes: startup.py SPEC.pickle."""
import contextlib, fcntl, gzip, hashlib, importlib, io, json, os, pickle, shutil, stat, subprocess, sys, tarfile, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "startup"
WRITES = True   # it writes folders of its own inside the case's
# where each case's folder is built and started: <FIXED>/<case>/data. Its own, locked while a case runs
FIXED = "/tmp/sanguity-recorder-startup"
# what says a file left in the temporary folder can be read: the made-up records' own words
READABLE = (b"made-up", b"Made-up", b"made up", b"Fictional", b"fictional")
# filled from the real clock by a schema step's own 'now', which nothing holds
BY_SQLITE = {("news_seen", "at")}
REAL = time.time()


def sections(value):
    return {f"{when} {name}": part for when, said in value.items() for name, part in said.items()}


# ---------------------------------------------------------------- in the case's process

def record(run):
    if (case := getattr(run, "startup", None)) is None:
        return None
    from server import config
    held = os.path.join(config.DATA_DIR, "startup", "held")
    os.makedirs(held, exist_ok=True)
    code = os.path.dirname(os.path.dirname(os.path.abspath(config.__file__)))
    with _place(case["name"]) as install:
        spec = {"code": code, "install": install, "held": held, "instant": run._instant, **case}
        built = _child(run, {**spec, "phase": "build", "env": {}})
        states = {"before": built["state"]}
        spec["env"], spec["damaged"] = built["env"], built["damaged"]
        packed = _pack(install)
        _keep(case["name"], packed)
        for phase in ("first", "second"):
            states[phase] = _child(run, {**spec, "phase": phase})["state"]

    before = states["before"]
    out = {"before": {"input": {"sha256": _sha(packed), "env": spec["env"]}, "ready": before["ready"],
                      "version": before["version"], "schema": before["schema"], "sql": before["sql"],
                      "tables": _whole(before["tables"]),
                      "files": [[name, entry] for name, (entry, _) in before["files"].items()]}}
    for was, phase in (("before", "first"), ("first", "second")):
        old, new = states[was], states[phase]
        rewritten = []
        out[phase] = {**{k: new[k] for k in ("refused", "said", "logged", "notes", "stands", "repaired", "ready",
                                             "version")},
                      "untouched": old["raw"] == new["raw"], "schema": new["schema"],
                      "sql": _changed_sql(old["sql"], new["sql"]),
                      "tables": _changed_tables(old["tables"], new["tables"], rewritten), "rewritten": rewritten,
                      "files": _changed_files(old["files"], new["files"])}
    return json.loads(json.dumps(out).replace(json.dumps(install)[1:-1], "<install>"))


@contextlib.contextmanager
def _place(name):
    """<FIXED>/<name>/data, empty and this account's alone, for as long as this lasts: two recordings at once take turns.
    The case's folder is what is locked, and it goes at the end, as FIXED does once it is empty."""
    top = os.path.join(FIXED, name)
    while True:
        try:
            for folder in (FIXED, top):
                with contextlib.suppress(FileExistsError):
                    os.mkdir(folder, 0o700)
                found = os.lstat(folder)
                if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
                    raise ValueError(f"{folder} isn't a folder of this account's")
            lock = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:   # another recording removed it between two of these lines
            continue
        fcntl.flock(lock, fcntl.LOCK_EX)
        with contextlib.suppress(FileNotFoundError):
            if os.stat(top).st_ino == os.fstat(lock).st_ino:
                break
        os.close(lock)   # the one waited for took it away
    install = os.path.join(top, "data")
    try:
        shutil.rmtree(install, ignore_errors=True)   # (a killed run's)
        for folder in (install, os.path.join(install, "tmp")):
            os.mkdir(folder)
            os.chmod(folder, 0o700)
        yield install
    finally:
        shutil.rmtree(top, ignore_errors=True)
        with contextlib.suppress(OSError):   # another case's folder is in it
            os.rmdir(FIXED)
        os.close(lock)


def _any_sqlite(data):
    """A database file without which SQLite last wrote it (bytes 96 to 99, for information only): an image and a checkout
    have their own, and a recording is to be the same from either. Any other file as it is."""
    if len(data) >= 100 and data.startswith(b"SQLite format 3\0"):
        return data[:96] + bytes(4) + data[100:]
    return data


def _pack(install):
    """The folder as a tar with each member's mode and nothing else of this machine."""
    import old_installs
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        paths = [os.path.join(folder, n) for folder, folders, names in os.walk(install) for n in folders + names]
        for path in sorted(paths):
            body = b""
            if not os.path.isdir(path):
                with open(path, "rb") as f:
                    body = _any_sqlite(f.read())
            info = old_installs._header(os.path.relpath(path, install).replace(os.sep, "/"), len(body))
            info.mode = stat.S_IMODE(os.lstat(path).st_mode)
            if os.path.isdir(path):
                info.type = tarfile.DIRTYPE
            tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


def _keep(name, packed):
    """The folder kept beside the recording, or the case fails: without it nothing else can be held to the recording."""
    import record as recorder
    folder = sys.argv[sys.argv.index("--out") + 1] + ".inputs"
    try:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name + ".tar.gz"), "wb") as f, \
                gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as z:
            z.write(packed)
    except OSError as e:
        raise recorder.Failed(f"startup/{name}: its folder couldn't be kept beside the recording ({type(e).__name__})") from None


def _changed_sql(old, new):
    was = {(kind, name): (table, sql) for kind, name, table, sql in old}
    now = {(kind, name): (table, sql) for kind, name, table, sql in new}
    removed = [list(k) for k in was if k not in now]
    made = [[*k, *v] for k, v in now.items() if was.get(k) != v]
    return {"removed": removed, "new": made} if removed or made else {}


def _child(run, spec):
    """One process of the case's; the random values it gave out join the case's."""
    import record as recorder
    env = {**recorder._env(spec["install"], os.environ["TZ"]), **spec["env"]}
    path = os.path.join(spec["held"], spec["phase"])
    with open(path + ".spec", "wb") as f:
        pickle.dump({**spec, "random": list(run.given.values)}, f)
    done = subprocess.run([sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), path + ".spec"], env=env,
                          cwd=spec["install"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    sys.stderr.write(done.stderr)
    if done.returncode or not os.path.isfile(path + ".out"):
        raise recorder.Failed(f"the {spec['phase']} process of {spec['name']} ended {done.returncode}")
    with open(path + ".out", "rb") as f:
        got = pickle.load(f)   # (from the process just above)
    run.given.values += got["random"]
    return got


def _shown(rows):
    return [{"key": key, "values": values, "sealed": sealed} for key, (values, sealed, _) in rows.items()]


def _whole(tables):
    if tables is None or "unreadable" in tables:
        return tables
    return {name: {"columns": columns, "rows": _shown(rows)} for name, (columns, rows) in tables.items()}


def _changed_tables(old, new, rewritten):
    if "unreadable" in (old or {}) or "unreadable" in (new or {}):
        return {} if old == new else {"database": {"was": old, "is": new}}
    out = {}
    for name in [*old, *(n for n in new if n not in old)]:
        columns, rows = old.get(name, (None, {}))
        now_columns, now = new.get(name, (None, {}))
        said = {} if columns == now_columns else {"columns": now_columns}
        removed = [key for key in rows if key not in now]
        changed = {k: v for k, v in now.items() if k not in rows or rows[k][:2] != v[:2]}
        rewritten += [f"{name} {k}" for k, v in now.items() if k in rows and k not in changed and rows[k][2] != v[2]]
        if said or removed or changed:
            out[name] = {**said, "removed": removed, "rows": _shown(changed)}
    return out


def _changed_files(old, new):
    made = {n: e for n, (e, _) in new.items() if n not in old}
    removed = {n: e for n, (e, _) in old.items() if n not in new}
    moved = []
    for name, entry in list(removed.items()):
        same = [n for n, e in made.items() if e == entry and "sha256" in e]
        if len(same) == 1 and sum(e == entry for e in removed.values()) == 1:
            moved.append([name, same[0]])
            del removed[name], made[same[0]]
    return {"made": [[n, e] for n, e in made.items()], "removed": list(removed), "moved": moved,
            "changed": [[n, e] for n, (e, _) in new.items() if n in old and old[n][0] != e],
            "rewritten": [n for n, (e, raw) in new.items() if n in old and old[n][0] == e and old[n][1] != raw]}


# ---------------------------------------------------------------- in a process of one folder

def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _walk(install):
    """(name, path, mode) of the folder itself and all in it; a folder's name ends "/"."""
    yield ".", install, _mode(install)
    for folder, folders, names in os.walk(install):
        for n in folders + names:
            path = os.path.join(folder, n)
            name = os.path.relpath(path, install).replace(os.sep, "/")
            if name != "sanguity.db-shm":
                yield name + "/" if n in folders else name, path, _mode(path)


def _mode(path):
    return format(stat.S_IMODE(os.lstat(path).st_mode), "o")


def _files(install, randoms, damaged):
    """{name: (entry, the stored bytes' hash)} of everything in the data folder, in the order of the names with every
    random value as *."""
    from server import crypto
    out = {}
    for name, path, mode in _walk(install):
        if name == "." or name.endswith("/"):
            out[name] = ({"mode": mode, "folder": True}, "")
            continue
        with open(path, "rb") as f:
            raw = f.read()
        if name == "app.lock" or name.startswith("sanguity.db"):
            out[name] = ({"mode": mode}, "")   # (the database's content is in "tables")
            continue
        sealed = crypto.file_is_encrypted(path)
        if name.startswith("tmp/"):   # what a start leaves of temporary copies: could someone read it?
            out[name] = ({"mode": mode, "readable": not sealed and any(word in raw for word in READABLE),
                          "database": raw.startswith(b"SQLite format 3")}, _sha(raw))
            continue
        try:
            data = b"".join(crypto.iter_file(path)) if sealed else raw
        except Exception:
            if not damaged:
                raise ValueError(f"{name}: a sealed file that can't be opened") from None
            out[name] = ({"mode": mode, "unreadable": True}, _sha(raw))
            continue
        with contextlib.suppress(UnicodeDecodeError):
            data = randoms.numbered(data.decode("utf-8"))[0].encode("utf-8", "surrogatepass")
        out[name] = ({"mode": mode, "sealed": sealed, "sha256": _sha(_any_sqlite(data))}, _sha(raw))

    def masked(name):
        return "".join("*" if i % 2 else part for i, part in enumerate(randoms.split(name))), out[name][0].get("sha256", "")
    return {name: out[name] for name in sorted(out, key=masked)}


def _opened(value, seen):
    """A stored value with every sealed text in it opened; seen is told there was one."""
    from server import crypto
    if isinstance(value, str) and value.startswith(crypto.FIELD):
        seen.append(True)
        try:
            text = crypto.dec(value)
        except Exception:
            return {"unreadable": True}   # (no hash: the stored text hangs on how many nonces were drawn)
        return _opened(text, seen)
    if isinstance(value, dict):
        return {k: _opened(v, seen) for k, v in value.items()}
    if isinstance(value, list):
        return [_opened(v, seen) for v in value]
    return value


def _sql(path):
    """[[type, name, table, sql]] of every table, index and trigger."""
    import sqlite3
    db = sqlite3.connect(path)
    try:
        return [list(r) for r in db.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name")]
    except sqlite3.DatabaseError:
        return []   # (_tables says so, or fails)
    finally:
        db.close()


def _tables(path, damaged, real):
    """(schema version, {table: (columns, {key: (values, sealed columns, the stored values' hash)})}), or
    (None, {"unreadable": True}) for a damaged file that is no database. real: the real clock's time, which a schema
    step's own 'now' is (BY_SQLITE)."""
    import sqlite3
    rows_layer = _rows_layer()
    db = sqlite3.connect(path)
    try:
        out = {}
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
            info = db.execute(f'PRAGMA table_info("{table}")').fetchall()
            columns = [c[1] for c in info]
            keys = [c for c in sorted(info, key=lambda c: c[5]) if c[5]]
            order = "k" if table == "meta" else rows_layer.ORDER.get(table)
            if not order and keys and all(c[2] == "INTEGER" for c in keys):
                order = ", ".join(c[1] for c in keys)
            rows = {}
            for stored in db.execute(f'SELECT * FROM "{table}" ORDER BY {order or "rowid"}').fetchall():
                values, sealed = {}, []
                for column, value in zip(columns, stored):
                    seen = []
                    text = _opened(value, seen)
                    if not damaged and isinstance(text, dict) and "unreadable" in text:
                        raise ValueError(f"{table}.{column}: a sealed value that can't be opened")
                    if (table, column) in BY_SQLITE and isinstance(value, int) and abs(value - real) < 86400:
                        text = "<now>"
                    if (table, column) in rows_layer.JSON and isinstance(text, str):
                        with contextlib.suppress(ValueError):
                            parsed = json.loads(text)
                            text = rows_layer.NULL if parsed is None else _opened(parsed, seen)
                    if isinstance(text, bytes):
                        text = {"bytes": [len(text), _sha(text)]}
                    values[column] = text
                    if seen:
                        sealed.append(column)
                key = "|".join(str(values[c[1]]) for c in keys) if keys else str(len(rows) + 1)
                rows[key] = (values, sealed, _sha(repr(tuple(stored)).encode("utf-8", "surrogatepass")))
            out[table] = (columns, rows)
        return db.execute("PRAGMA user_version").fetchone()[0], out
    except sqlite3.DatabaseError:
        if not damaged:
            raise
        return None, {"unreadable": True}
    finally:
        db.close()


def _rows_layer():
    spec = importlib.util.spec_from_file_location("startup_rows", os.path.join(HERE, "layers", "rows.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _raw(install):
    """Every file's stored bytes and mode, the database's among them: equal where nothing was changed at all. The
    temporary folder aside."""
    out = {}
    for name, path, mode in _walk(install):
        if name.startswith("tmp/") or name.endswith("-wal") and not os.path.getsize(path):
            continue
        if name == "." or name.endswith("/"):
            out[name] = mode
            continue
        with open(path, "rb") as f:
            out[name] = mode + " " + _sha(f.read())
    return out


def _ready_row():
    """{"row", "words"}, or None: the row as stored (its text where it isn't JSON), and the line a person is given for
    it."""
    from server import config, db as dbm
    from server import ready
    stored = None
    if os.path.isfile(config.DB_PATH):
        with contextlib.suppress(Exception):
            db = dbm.connect()
            try:
                stored = dbm.meta_get(db, ready.ROW)
            finally:
                db.close()
    if stored is None:
        return None
    row = stored
    with contextlib.suppress(ValueError):
        row = json.loads(stored)
    return {"row": row, "words": ready.words(ready.on_disk())}


def _version():
    """What python -m server.manage version prints, and beside it; the code's own version label as <version>."""
    from server import general, manage
    out, beside = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(beside):
        try:
            manage.run(["version"])
        except (Exception, SystemExit) as e:
            print(f"{type(e).__name__}: {e}", file=sys.stderr)
    label = general.version()["label"]
    return {"printed": out.getvalue().replace(label, "<version>"), "beside": beside.getvalue()}


def _state(spec, given):
    """The folder as it stands, read with the recorder's key whatever the folder's own is."""
    import canon
    from server import config, crypto
    raw = _raw(spec["install"])
    crypto.keyring = crypto.Keyring(os.path.join(spec["held"], "key"))
    path = config.DB_PATH
    damaged = spec["damaged"]
    schema, tables = _tables(path, damaged, REAL) if os.path.isfile(path) else (None, {})
    randoms = canon.Randoms([*spec["random"], *given.values])
    return {"raw": raw, "schema": schema, "sql": _sql(path) if os.path.isfile(path) else [], "tables": tables,
            "files": _files(spec["install"], randoms, damaged)}


def _fingerprint(install):
    """The database's rows and the files as stored, for what one step of the start changed."""
    from server import config
    import sqlite3
    db = sqlite3.connect(config.DB_PATH)
    try:
        dump = "\n".join(db.iterdump())
    finally:
        db.close()
    return _sha(dump.encode("utf-8", "surrogatepass")), {n: h for n, h in _raw(install).items()
                                                          if n != "." and not n.startswith("sanguity.db")}


def _watch_steps(install, repaired):
    """Each of ready.REPAIRS' steps wrapped, so that a repair that changed something is named."""
    from server import ready
    modules = {"prof": "profiles"}
    for name, (steps, _) in ready.REPAIRS.items():
        for step in steps:
            module, function = step.split(".")
            module = importlib.import_module("server." + modules.get(module, module))

            def watched(*args, _real=getattr(module, function), _name=name, **kwargs):
                before = _fingerprint(install)
                got = _real(*args, **kwargs)
                if _fingerprint(install) != before and _name not in repaired:
                    repaired.append(_name)
                return got
            setattr(module, function, watched)


def _start(spec, logged):
    """One start of the app, up to where it would serve: what it said, and why it stopped if it did."""
    import asyncio
    from server import config, db as dbm, main, repairs
    main.background_workers = lambda: []
    repaired = []
    _watch_steps(spec["install"], repaired)
    said, refused = io.StringIO(), None

    async def start():
        async with main.lifespan(main.app):
            pass
    with contextlib.redirect_stdout(said):
        try:
            asyncio.run(start())
        except (Exception, SystemExit) as e:
            refused = {"type": type(e).__name__, "words": str(e)}
    notes = stands = None
    if not refused:
        from server import ready
        notes = {name: {"owed": owed, "left": sorted(left)}
                 for (_, name), (owed, left) in sorted(repairs._tried.items(), key=lambda item: item[0][1])}
        db = dbm.connect()
        try:
            stands = ready.look(db)
        finally:
            db.close()
    lines = []
    if os.path.exists(logged):
        with open(logged, encoding="ascii") as f:
            lines = [json.loads(line) for line in f]
        os.remove(logged)
    return {"refused": refused, "said": said.getvalue().splitlines(), "logged": lines, "notes": notes,
            "stands": stands, "repaired": repaired}


class _Folder:
    """What a builder gets (cases/startup.py)."""

    def __init__(self, fixtures):
        self.fixtures, self.env, self.db, self.pid, self.uid = fixtures, {}, None, None, None
        self.damaged = self.keeps_row = self.remove_key = self.wrong_key = False
        self.damage_database = self.move_database = False
        self.older = None


def _build(spec, given):
    import base64
    import record as recorder
    from record import KEY, PEPPER, UID, found
    from server import atrest, config, crypto, db as dbm, profiles
    cases = next(m for m in found("cases") if m.__name__ == "recorder_cases_startup")
    build, c = cases.BUILDERS[spec["name"].partition("/")[2] or spec["name"]], _Folder(spec["fixtures"])
    if not getattr(build, "unpacks", False):
        os.makedirs(os.path.dirname(config.KEY_FILE), exist_ok=True)
        with open(config.KEY_FILE, "wb") as f:
            f.write(base64.b64encode(KEY) + b"\n")
        dbm.init()
        crypto.keyring.load()
        c.db = dbm.connect()
        dbm.meta_set(c.db, "pepper", crypto.enc(base64.b64encode(PEPPER).decode()))
        atrest.load_pepper(c.db)
        c.uid = cases._account(c, "recorder")
        c.pid = profiles.create_profile(c.db, "Fictional", c.uid)
        c.db.execute("UPDATE profiles SET uid=? WHERE id=?", (UID, c.pid))
        c.db.close()
        if (first := _start(spec, os.path.join(spec["held"] + ".logged")))["refused"]:
            raise RuntimeError(f"the new install didn't start: {first['refused']}")
        c.db = dbm.connect()
    given.seed(f"{recorder.SEED} {spec['name']} state")   # what it plants doesn't hang on how much that start drew
    build(c)
    if c.db is not None:
        from server import ready
        if not c.keeps_row:
            dbm.meta_set(c.db, ready.ROW, None)
        c.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.db.close()
    with open(config.KEY_FILE, "rb") as f:   # the key everything is read with: the folder's (an old install's own)
        keys = f.read()
    with open(os.path.join(spec["held"], "key"), "wb") as f:
        f.write(keys + (base64.b64encode(c.older) + b"\n" if c.older else b""))
    if c.remove_key:
        os.remove(config.KEY_FILE)
    if c.wrong_key:
        with open(config.KEY_FILE, "wb") as f:
            f.write(base64.b64encode(bytes(32)) + b"\n")
    if c.move_database:
        os.replace(config.DB_PATH, os.path.join(config.DATA_DIR, cases.ASIDE, "sanguity.db"))
    if c.damage_database:
        with open(config.DB_PATH, "r+b") as f:
            f.write(b"not a database" * 8)
    return c


def _main(path):
    os.umask(0o022)   # as most systems start a process: what keeps the folder private is the server's own doing
    with open(path, "rb") as f:
        spec = pickle.load(f)   # (written by the case's process)
    sys.path[:0] = [spec["code"], HERE, os.path.dirname(HERE)]
    import record as recorder, still
    preload = still.child(spec["held"], spec["instant"])
    sys.path.insert(0, preload[0])
    held = importlib.import_module(preload[1])
    held.listen()   # before the server is imported
    from server import sandbox
    given = still.hold(spec["instant"], f"{recorder.SEED} {spec['name']} {spec['phase']}")
    time.time = lambda: spec["instant"]   # a start notes some times by the real clock (settings_import.take)
    sandbox.PRELOAD.append(preload)
    held.install()
    out = {}
    if spec["phase"] == "build":
        built = _build(spec, given)
        out["env"], out["damaged"] = built.env, built.damaged
        spec["damaged"] = built.damaged
        for name in os.listdir(spec["held"]):
            if name.endswith(".logged"):
                os.remove(os.path.join(spec["held"], name))
        state = {"ready": _ready_row(), "version": _version(), **_state(spec, given)}
    else:
        started = _start(spec, spec["held"] + ".logged")
        ready, version = _ready_row(), _version()
        state = {**started, "ready": ready or {"row": None, "words": None}, "version": version, **_state(spec, given)}
    # a uid a schema step drew from SQLite's own randomness is a random value like any other
    uids = []
    if "profiles" in (state["tables"] or {}):
        uids = [v["uid"] for v, _, _ in state["tables"]["profiles"][1].values()
                if isinstance(v.get("uid"), str) and v["uid"] != recorder.UID]
    out.update(state=state, random=[v for v in [*given.values, *uids] if v not in spec["random"]])
    with open(path[:-len(".spec")] + ".out", "wb") as f:
        pickle.dump(out, f)


if __name__ == "__main__":
    _main(sys.argv[1])
