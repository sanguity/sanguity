"""Whole data folders, as the server writes them: for the folder/ cases (cases/folder.py), None for every other. Each
folder is built and started in processes of its own at a fixed path (FIXED), with the start-up layer's helpers; the
folder itself is kept beside the recording, in <out>.inputs/folder/<name>/. README.md, "The folder layer".

Run as a script: folder.py SPEC.pickle is one of those processes, folder.py --collect OUT DEST CODE writes a
recording's folders into DEST, as crates/store/tests/data/recorded/ keeps them, with the commit points of the server at
CODE, and folder.py --compare ONE TWO says what differs between two such copies."""
import asyncio, base64, contextlib, datetime, gzip, importlib, importlib.util, io, json, os, pickle, random, re, secrets
import shutil, sqlite3, stat, subprocess, sys, tarfile, tempfile, time, types, uuid

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "folder"
WRITES = True   # it writes folders of its own inside the case's
FIXED = "/tmp/sanguity-recorder-folder"
# every table of the database, by who records its rows: the rows layer (a profile's) or only this one (the install's).
# A table in neither stops the recording
PROFILES_TABLES = """activity calendar_feeds claim_appeals connect_pending connections cost_bills cost_marks cost_plans
    csv_maps doc_catalog doc_links doc_rules doc_tags document_text documents edits events family_entries followups
    import_undos imports insurance_plans jobs journal journal_photos journal_spots labmap_changes labmaps latest_seen
    look_marks med_doses med_entries med_reminders med_supply memberships news_seen notify_optins notify_sent
    notify_topics outside_contacts profiles records_requests results same_results series settings share_links
    sync_changes sync_removed sync_skipped unit_choices upload_files uploads users visit_prep_items
    visit_preps""".split()
INSTALL_TABLES = """backup_runs devices meta offsite_copies offsite_runs oidc_identities passkeys recovery_codes sessions
    signin_failures smart_clients sqlite_sequence update_runs""".split()
TEXTS_EACH = 3   # how many of a column's values are kept
# folders of the data folder that are no part of what a kept copy holds: the key goes beside it
APART = ("tmp", "keys", "backups")
# the made-up words the cases' loads write, given a letter outside ASCII
ACCENTS = (("Made-up", "Madé-up"), ("Made ", "Madé "), ("made-up ", "madé-up "), ("made:", "madé:"),
           ("made-1", "madé-1"), ("made-patient", "madé-patient"), ("Glucose", "Glucosé"), ("Sugar", "Súgar"),
           ("glucose", "glucosé"), ("Examplol", "Exámplol"), ("Left arm", "Left árm"), ("A shared question",
           "A sháred question"), ("letter.html", "létter.html"), ("Robin", "Róbin"), ("Drawn", "Dràwn"), ('"made-up"', '"madé-up"'), ("made-up-", "madé-up-"))
BACKUP = "sanguity-backup-20261115-120000.tar.gz"
# a passkey's public key as a browser gives it (COSE, ES256): a test key, its private half the bytes 1 to 32
PASSKEY_KEY = bytes.fromhex("a5010203262001215820515c3d6eb9e396b904d3feca7f54fdcd0cc1e997bf375dca515ad0a6c3b4035f22"
                            "58204536be3a50f318fbf9a5475902a221502bef0d57e08c53b2cc0a56f17d9f9354")
MADE_FOR_TESTS = ("made for tests: this folder's key and every secret in it were generated, from the recorder's seed, at "
                  "its first start, and are public")


def record(run):
    if (case := getattr(run, "folder_case", None)) is None:
        return None
    from server import config
    name = case["name"]
    held = os.path.join(config.DATA_DIR, "folder-held")
    os.makedirs(held, exist_ok=True)
    keep = os.path.join(sys.argv[sys.argv.index("--out") + 1] + ".inputs", "folder", name)
    code = os.path.dirname(os.path.dirname(os.path.abspath(config.__file__)))
    startup = _layer_module("startup")
    startup.FIXED = FIXED
    with startup._place(name) as install:
        spec = {"code": code, "install": install, "held": held, "instant": run._instant, **case}

        def child(phase, filled=None, **more):
            got = _child(run, {**spec, **more, "phase": phase})
            if filled is not None:
                filled += got["filled"]
            for file, data in got.get("files", {}).items():
                path = os.path.join(keep, file)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(data)
            return got.get("value")
        if name == "new":
            value = child("settle", describe="install")
        elif name.startswith("old-"):
            child("unpack")
            value = child("settle", describe="folder")
        elif name == "full":
            filled = []
            texts = child("build", seed="full", filled=filled)
            value = child("settle", describe="full", seed="full", filled=filled)
        elif name == "restores":
            value = _restores(install, held, child)
        else:
            value = _stops(install, held, child)
    value = json.loads(_masked(json.dumps(value), install))
    # the texts as stored and as they open, the folder's path in them: the two have to stay each other's
    return {**value, "filler": sorted(set(filled)), "texts": texts} if name == "full" else value


def _again(install, saved):
    """The data folder as it was saved."""
    shutil.rmtree(install)
    shutil.copytree(saved, install, symlinks=True)


def _restores(install, held, child):
    """The full folder's backup restored over each kind of database there can be today."""
    child("build", seed="full")
    child("settle", describe="full", seed="full")
    saved = os.path.join(held, "saved")
    shutil.copytree(install, saved, symlinks=True)
    out = {}
    for today in ("kept", "none", "unreadable", "other", "rollback", "deleted", "revoked"):
        _again(install, saved)
        child("today", today=today)
        out[today] = child("restore", today=today)
    return {"restores": out}


def _stops(install, held, child):
    """A small folder's restore stopped after each step: what is there then, and what putting back makes of it. Then
    one such stop of a folder whose backup holds phone data, which the restore is handing over."""
    child("small")
    saved = os.path.join(held, "saved")
    shutil.copytree(install, saved, symlinks=True)
    steps = child("steps")
    out = []
    for n, (after, count) in enumerate(steps):
        _again(install, saved)
        stopped = child("stop", after=after, count=count, number=n)
        out.append({"after": after, "count": count, **stopped, "put_back": child("put_back")})
    shutil.rmtree(install)
    os.makedirs(install)
    child("small", phone=True)
    shutil.rmtree(saved)
    shutil.copytree(install, saved, symlinks=True)
    child("steps")   # keeps what today's folder is, for put_back to compare with
    _again(install, saved)
    stopped = child("stop", after="move", count=1, number="phone")
    return {"stops": out, "phone": {"after": "move", "count": 1, **stopped, "put_back": child("put_back")},
            "key": MADE_FOR_TESTS}


def _masked(text, install):
    return text.replace(json.dumps(install)[1:-1], "<install>")


def _layer_module(name):
    spec = importlib.util.spec_from_file_location("folder_" + name, os.path.join(HERE, "layers", name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _child(run, spec):
    """One process of the case's; the random values it gave out join the case's."""
    import record as recorder
    env = recorder._env(spec["install"], os.environ["TZ"])
    env["SANGUITY_BUILD"] = os.path.join(spec["install"], "build")   # where an install has it: in the data folder
    path = os.path.join(spec["held"], spec["phase"])
    with contextlib.suppress(FileNotFoundError):
        os.remove(path + ".out")
    with open(path + ".spec", "wb") as f:
        pickle.dump(spec, f)
    done = subprocess.run([sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), path + ".spec"], env=env,
                          cwd=spec["install"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    sys.stderr.write(done.stderr)
    if done.returncode or not os.path.isfile(path + ".out"):
        said = (done.stderr.strip().splitlines() or [""])[-1]
        raise recorder.Failed(f"the {spec['phase']} process of folder/{spec['name']} ended {done.returncode}: {said}")
    with open(path + ".out", "rb") as f:
        got = pickle.load(f)   # (from the process just above)
    run.given.values += got["random"]
    return got


# ---------------------------------------------------------------- in a process of one folder

class _Process:
    """A process's hold on the clock and randomness, and the server on its path."""

    def __init__(self, spec):
        sys.path[:0] = [spec["code"], HERE, os.path.dirname(HERE)]
        import record as recorder, still
        self.spec, self.install, self.instant = spec, spec["install"], spec["instant"]
        preload = still.child(spec["held"], self.instant)
        sys.path.insert(0, preload[0])
        self.held = importlib.import_module(preload[1])
        self.held.listen()   # before the server is imported
        from server import sandbox
        self.given = still.hold(self.instant, f"{recorder.SEED} folder {spec['phase']} {spec.get('seed', spec['name'])}")
        time.time = lambda: self.instant
        from server import backup   # its names for backups and what a restore replaced read the clock
        backup.datetime = types.SimpleNamespace(datetime=self.held.Fixed, timezone=datetime.timezone,
                                                timedelta=datetime.timedelta)
        # a first start draws its setup code, which hold() stops: drawn here from the seed, and nothing keeps it
        secrets.choice = random.Random(spec["phase"]).choice
        import argon2._password_hasher as hasher   # ...and a password hash's salt, which it draws from the system
        hasher.os = types.SimpleNamespace(urandom=random.Random("salt " + spec["phase"]).randbytes)
        sandbox.PRELOAD.append(preload)
        self.held.install()
        self.startup = _layer_module("startup")
        found = {m.__name__.rpartition("_")[2]: m for m in recorder.found("cases")}
        self.cases = found

    def move(self, instant):
        import still
        self.given.at(instant)
        still.child(self.spec["held"], instant)
        self.held.INSTANT = float(instant)

    def start(self):
        """One start of the app, up to where it would serve."""
        got = self.startup._start(self.spec, self.spec["held"] + ".logged")
        if got["refused"]:
            raise RuntimeError(f"the start was refused: {got['refused']}")
        return got


def _write_file(path, data, mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    os.chmod(path, mode)


def _unpack(p):
    """An old install's archive in the data folder, its stored paths turned to this one's, readable by all as the
    releases left them."""
    import old_installs
    from server import config, crypto, db as dbm
    version = p.spec["name"].partition("-")[2]
    with tarfile.open(os.path.join(p.spec["fixtures"], "old-installs", version + ".tar.gz"), "r:gz") as tar:
        for member in tar.getmembers():
            top, _, rest = member.name.partition("/")
            if ".." in rest.split("/"):   # never outside the data folder
                raise ValueError(f"{version}: a member's name leaves its folder")
            if top == "data" and member.isreg():
                _write_file(os.path.join(config.DATA_DIR, *rest.split("/")), tar.extractfile(member).read(), 0o644)
            elif member.name == "key":
                _write_file(config.KEY_FILE, tar.extractfile(member).read())
    crypto.keyring.reset()
    crypto.keyring.load()
    db = dbm.connect()
    stored, old_installs.DATA_AS = old_installs.DATA_AS, config.DATA_DIR
    try:
        old_installs._move_paths(db, crypto, stored)
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        old_installs.DATA_AS = stored
        db.close()


# ---------------------------------------------------------------- what a folder holds

def _walk(install):
    """(name, path) of everything in the data folder that a kept copy holds, in the names' order."""
    out = []
    for folder, folders, names in os.walk(install):
        if folder == install:
            folders[:] = [n for n in folders if n not in APART]
        out += [(os.path.relpath(os.path.join(folder, n), install).replace(os.sep, "/"), os.path.join(folder, n))
                for n in folders + names if not n.endswith("-shm")]
    return sorted((name, path) for name, path in out if not (name.endswith("-wal") and not os.path.getsize(path)))


def _files(install):
    """[name, mode, kind] of each file and folder: kind "folder", "sealed" or "plain"."""
    from server import crypto
    return [[name, format(stat.S_IMODE(os.lstat(path).st_mode), "o"),
             "folder" if os.path.isdir(path) else "sealed" if crypto.file_is_encrypted(path) else "plain"]
            for name, path in _walk(install)]


def _pack(p, moved=True):
    """The data folder as data/ and its key as key, a tar.gz with each member's mode and nothing else of this machine;
    moved: the paths the rows keep turned to /data, as the old installs' are."""
    import old_installs
    from server import config, crypto, db as dbm
    if moved and os.path.isfile(config.DB_PATH):
        db = dbm.connect()
        try:
            old_installs._move_paths(db, crypto, config.DATA_DIR)
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            db.close()
    members = [("data/" + name, path) for name, path in _walk(p.install)]
    if os.path.isfile(config.KEY_FILE):
        members.append(("key", config.KEY_FILE))
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0) as z, tarfile.open(fileobj=z, mode="w") as tar:
        for name, path in members:
            body = b""
            if not os.path.isdir(path):
                with open(path, "rb") as f:
                    body = f.read()
            info = old_installs._header(name, len(body))
            info.mode = stat.S_IMODE(os.lstat(path).st_mode)
            if os.path.isdir(path):
                info.type = tarfile.DIRTYPE
            tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


def _meta(db):
    from server import crypto
    out = {}
    for k, v in db.execute("SELECT k, v FROM meta ORDER BY k"):
        sealed = isinstance(v, str) and v.startswith(crypto.FIELD)
        out[k] = {"sealed": sealed, "value": crypto.dec(v) if sealed else v}
    return out


def _sql(db):
    return [list(r) for r in db.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name")]


def _tables(p):
    """{table: {"layer", "columns", "rows"}} of every table, sealed values opened and JSON parsed, rows by primary
    key."""
    from server import config
    _, tables = p.startup._tables(config.DB_PATH, False, p.startup.REAL)
    _known(tables)
    return {name: {"layer": "folder" if name in INSTALL_TABLES else "rows", "columns": columns,
                   "rows": [values for values, _, _ in rows.values()]} for name, (columns, rows) in tables.items()}


def _known(names):
    if new := sorted(set(names) - set(PROFILES_TABLES) - set(INSTALL_TABLES)):
        raise LookupError(f"tables the folder layer doesn't know: {', '.join(new)}")


def _state(p):
    """What a data folder is after its start: the schema, the meta rows, the files."""
    from server import config, db as dbm, ready
    db = dbm.connect()
    try:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        _known(tables)
        return {"version": db.execute("PRAGMA user_version").fetchone()[0], "sql": _sql(db), "meta": _meta(db),
                "rows": {t: db.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in sorted(tables)},
                "files": _files(p.install), "ready": ready.words(ready.on_disk())}
    finally:
        db.close()


def _has_news_seen(path):
    if not os.path.isfile(path):
        return False
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT 1 FROM sqlite_master WHERE name='news_seen'").fetchone() is not None
    finally:
        db.close()


def _empty(db):
    """The tables with no row."""
    return [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                     "ORDER BY name").fetchall()
            if not db.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone()]


def _settle(p):
    """The folder started once, then what it is."""
    spec = p.spec
    from server import config, db as dbm
    stamped = _has_news_seen(config.DB_PATH)
    p.start()
    if not stamped:   # the schema step that makes news_seen stamps its rows by SQLite's own clock
        db = dbm.connect()
        try:
            db.execute("UPDATE news_seen SET at=?", (int(p.instant),))
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            db.close()
    filled = []
    if spec["describe"] == "full":   # the start tidies some rows away: a row in every table again
        db = dbm.connect()
        try:
            filled = _empty(db)
            p.cases["startup"]._fill(db)
            _older_key(db)   # (a start forgets one no copy needs)
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            db.close()
    value = _state(p)
    if spec["describe"] == "install":
        value["key"] = MADE_FOR_TESTS
    if spec["describe"] == "full":
        value["tables"] = _tables(p)
    path, value["backup"] = _backup()
    with open(path, "rb") as f:
        archive = f.read()
    return {"value": value, "filled": filled, "files": {"folder.tar.gz": _pack(p), "backup/" + BACKUP: archive}}


# ---------------------------------------------------------------- backups and restores

def _backup(name=BACKUP):
    """(path, what it holds) of a backup made now: the members in order, and the manifest with what is sealed in it
    opened. The database's size and hash hang on the SQLite that wrote it, so neither is said."""
    from server import backup, crypto
    path = backup.create(name=name)
    with tarfile.open(path, "r:gz") as tar:
        members = [[m.name, format(m.mode, "o")] for m in tar.getmembers()]
        manifest = json.load(tar.extractfile("manifest.json"))

    def opened(v):
        return json.loads(crypto.dec(v)) if isinstance(v, str) else v
    watch = {slot: {**said, "counts": opened(said["counts"])} for slot, said in (manifest.get("watch") or {}).items()}
    return path, {"name": name, "members": members, "keys": list(manifest), "format": manifest["format"],
                  "created": manifest["created"], "schema": manifest["schema"], "files": list(manifest["files"]),
                  "counts": opened(manifest["counts"]), "seal": backup.seal_state(manifest),
                  "times": manifest.get("times"), "watch": watch or None, "no_watch": manifest.get("no_watch")}


def _rows(p, path):
    """The tables of the database at path, as _changed_tables reads them; {} where there is none that opens."""
    if not os.path.isfile(path):
        return {}
    _, tables = p.startup._tables(path, True, p.startup.REAL)
    return {} if tables is None or "unreadable" in tables else tables


def _backed_up(p, archive):
    """The tables of the database inside a backup."""
    path = os.path.join(p.spec["held"], "backed-up.db")
    with tarfile.open(archive, "r:gz") as tar, open(path, "wb") as f:
        shutil.copyfileobj(tar.extractfile("sanguity.db"), f)
    return _rows(p, path)


def _changed(p, old, new):
    return p.startup._changed_tables(old, new, [])


def _today(p):
    """What has happened here since the backup, as each kind of restore finds it."""
    import record as recorder
    from server import accounts, activity, calendar, config, crypto, db as dbm, main, profiles, share_links
    today = p.spec["today"]
    if today in ("none", "unreadable", "other"):
        for name in ("sanguity.db", "sanguity.db-wal", "sanguity.db-shm"):
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(config.DATA_DIR, name))
        for name in ("profiles", "build", "languages"):
            shutil.rmtree(os.path.join(config.DATA_DIR, name), ignore_errors=True)
        if today == "unreadable":
            _write_file(config.DB_PATH, b"not a database\n" * 64)
        if today == "other":   # another install's: its own pepper and account
            from server import atrest
            dbm.init()
            db = dbm.connect()
            dbm.meta_set(db, "pepper", crypto.enc(base64.b64encode(bytes(range(96, 128))).decode()))
            atrest.load_pepper(db)
            p.cases["startup"]._account(types.SimpleNamespace(db=db), "another")
            db.close()
        return
    from server import atrest
    crypto.keyring.load()
    db = dbm.connect()
    atrest.load_pepper(db)   # as a start does, for the passwords below
    who = {"id": db.execute("SELECT id FROM users WHERE username='recorder'").fetchone()[0], "username": "recorder"}
    if today == "deleted":   # a profile deleted since the backup
        profiles.delete_profile(db, db.execute("SELECT id FROM profiles ORDER BY id LIMIT 1 OFFSET 1").fetchone()[0])
    elif today == "revoked":   # a known browser forgotten and a calendar feed revoked since
        with dbm.transaction(db):
            device = db.execute("SELECT user_id FROM devices ORDER BY user_id LIMIT 1").fetchone()
            accounts.forget_other_devices(db, {"id": device[0], "device_hash": None})
            feed = db.execute("SELECT id, profile_id FROM calendar_feeds ORDER BY id LIMIT 1").fetchone()
            calendar.revoke(db, feed[1], feed[0])
    elif today == "rollback":   # an update under way, which made this backup first
        from server import updater
        db.execute("UPDATE update_runs SET state='backing_up', finished=NULL")
        updater.named(db, BACKUP)
        os.remove(os.path.join(config.BACKUP_DIR, BACKUP))
        db.close()
        _backup()
        db = dbm.connect()
    else:
        password = recorder.PASSWORD
        _ask(main.app, "POST", "/api/login", {"username": "made-up-three", "password": password})   # a session since
        first, second = (r[0] for r in db.execute("SELECT id FROM profiles ORDER BY id LIMIT 2"))
        with dbm.transaction(db):
            link = db.execute("SELECT id, profile_id FROM share_links WHERE revoked IS NULL ORDER BY id LIMIT 1").fetchone()
            share_links.revoke(db, link[1], link[0], who)
            gone = db.execute("SELECT user_id, profile_id FROM memberships ORDER BY user_id DESC, profile_id DESC "
                              "LIMIT 1").fetchone()
            db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (gone[0], gone[1]))
            accounts.end_lost_access(db)
        # the second profile's number is another person's now, as on a copy of this install
        db.execute("UPDATE profiles SET uid=?, name='Fictional, another' WHERE id=?", (recorder.UID[:-1] + "1", second))
        profiles.create_profile(db, "Fictional, since", who["id"])
        db.execute("UPDATE profiles SET uid=? WHERE name='Fictional, since'", (recorder.UID[:-1] + "2",))
    activity.log(db, "backup.restore", who, None, {"name": "made-up, since the backup", "kept": True})
    db.close()


def _restore(p):
    """The backup restored over today's folder, each thing written to restore-under-way.json noted."""
    from server import backup, config, db as dbm, ready
    journal = []
    note, over = backup._note, backup._over

    def noted(state, **now):
        note(state, **now)
        journal.append(json.loads(json.dumps(state)))

    def ended():
        over()
        journal.append("removed")
    backup._note, backup._over = noted, ended
    archive = os.path.join(config.BACKUP_DIR, BACKUP)
    backed, today = _backed_up(p, archive), _rows(p, config.DB_PATH)
    said = {"refused": None, "today": _changed(p, backed, today) if today else None}
    try:
        manifest, aside = backup.restore(archive, rollback=p.spec["today"] == "rollback")
    except backup.BackupError as e:
        return {"value": {**said, "refused": str(e), "journal": journal}}
    result = _rows(p, config.DB_PATH)
    return {"value": {**said, "access": manifest["access"], "rollback": manifest["rollback"], "aside": bool(aside),
                      "result": _changed(p, backed, result), "journal": journal,
                      "files": _files(p.install), "ready": ready.words(ready.on_disk())}}


def _small(p):
    """A new install with an account, a profile and a file each in profiles/, build/ and languages/, backed up, then
    changed."""
    import record as recorder
    from server import config, crypto, db as dbm, profiles
    p.start()
    db = dbm.connect()
    uid = p.cases["startup"]._account(types.SimpleNamespace(db=db), "recorder")
    pid = profiles.create_profile(db, "Fictional", uid)
    db.execute("UPDATE profiles SET uid=? WHERE id=?", (recorder.UID, pid))
    held = [os.path.join(profiles.profile_dir(pid), "settings.json"), os.path.join(config.BUILD_DIR, "made-up.json"),
            os.path.join(config.DATA_DIR, "languages", "made-up.json")]
    if p.spec.get("phone"):   # an upload the watch receiver keeps, which a backup takes
        sent = os.path.join(config.WATCH_STORE, "profiles", "1", "raw", "2026", "11", "14",
                            "090000000000-made-up.json.gz")
        os.makedirs(os.path.dirname(sent), exist_ok=True)
        crypto.write_file(sent, gzip.compress(b'{"data": {"metrics": []}}', mtime=0))
    for path in held:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, b'{"made-up": "as backed up"}')
    os.utime(held[1], (p.instant, p.instant))
    db.close()
    _backup()
    for path in held:
        crypto.write_file(path, b'{"made-up": "today\'s"}')
    db = dbm.connect()
    profiles.create_profile(db, "Fictional, since", uid)
    db.execute("UPDATE profiles SET uid=? WHERE name='Fictional, since'", (recorder.UID[::-1],))
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()


def _whole(p):
    """Today's folder as a restore must leave it or put it back: every row, and every file's content but the
    database's."""
    from server import config
    skip = ("sanguity.db", "sanguity.db-wal", "app.lock", "restore-under-way.json")
    files = {}
    for name, path in _walk(p.install):
        if name not in skip and not name.startswith("before-restore-") and not os.path.isdir(path):
            with open(path, "rb") as f:
                files[name] = p.startup._sha(f.read())
    return {"rows": _rows(p, config.DB_PATH), "files": files}


def _steps(p):
    """[(after, count)] of the places a restore of this folder can stop at: each note it writes and each move."""
    from server import backup, config
    counted = {"note": 0, "move": 0}
    note, move = backup._note, shutil.move

    def noted(state, **now):
        note(state, **now)
        counted["note"] += 1

    def moved(*args):
        move(*args)
        counted["move"] += 1
    with open(os.path.join(p.spec["held"], "today.pickle"), "wb") as f:
        pickle.dump(_whole(p), f)
    backup._note, shutil.move = noted, moved
    try:
        backup.restore(os.path.join(config.BACKUP_DIR, BACKUP))
    finally:
        backup._note, shutil.move = note, move
    return {"value": [[after, n] for after in ("note", "move") for n in range(1, counted[after] + 1)]}


def _stop(p):
    """A restore whose process ends at the named step, and the folder it leaves."""
    from server import backup, config
    after, count, seen = p.spec["after"], p.spec["count"], [0]
    note, move = backup._note, shutil.move

    def ends():
        seen[0] += 1
        if seen[0] < count:
            return
        with open(os.path.join(config.DATA_DIR, backup.UNDER_WAY), encoding="utf-8") as f:
            journal = json.load(f)
        out = {"value": {"journal": journal, "files": _files(p.install)},
               "files": {f"{p.spec['number']}.tar.gz": _pack(p, moved=False)}, "random": p.given.values}
        _answer(p.spec, out)
        os._exit(0)   # as a killed process: nothing is tidied or put back

    def noted(state, **now):
        note(state, **now)
        if after == "note":
            ends()

    def moved(*args):
        move(*args)
        if after == "move":
            ends()
    backup._note, shutil.move = noted, moved
    backup.restore(os.path.join(config.BACKUP_DIR, BACKUP))
    raise RuntimeError(f"the restore never reached {after} {count}")


def _put_back(p):
    """"today" where putting the stopped restore back leaves today's folder, else what differs; "tidied" where the restore
    had all in place already."""
    from server import backup
    state = backup.unfinished()
    if state is None:   # all was in place: only the note was left, and it is gone
        return {"value": "tidied"}
    if state:
        backup.put_back(state)
    with open(os.path.join(p.spec["held"], "today.pickle"), "rb") as f:
        was = pickle.load(f)   # (written by _steps)
    now = _whole(p)
    if _changed(p, was["rows"], now["rows"]) or was["files"] != now["files"]:
        return {"value": {"rows": _changed(p, was["rows"], now["rows"]),
                          "files": sorted(n for n in {*was["files"], *now["files"]}
                                          if was["files"].get(n) != now["files"].get(n))}}
    return {"value": "today"}


# ---------------------------------------------------------------- the folder with a row in every table

def _accented(p, name):
    """The load of case module name, its made-up words given letters outside ASCII (byte strings aside)."""
    module = p.cases[name]
    with open(module.__file__, encoding="utf-8") as f:
        parts = re.split(r'(\bb"(?:[^"\\]|\\.)*")', f.read())
    for i in range(0, len(parts), 2):
        for was, now in ACCENTS:
            parts[i] = parts[i].replace(was, now)
    copy = types.ModuleType("accented_" + name)
    copy.__file__ = module.__file__
    exec(compile("".join(parts), module.__file__, "exec"), copy.__dict__)   # the recorder's own file
    return copy.cases(p.spec["fixtures"])[0].load


def _ask(app, method, path, body=None, cookie=None):
    """(status, answer, the session's cookie) of one request to the app, with nothing but the app's own framework."""
    sent = json.dumps(body).encode("utf-8") if body is not None else b""
    headers = [(b"host", b"testserver"), (b"x-sanguity", b"1"), (b"content-type", b"application/json"),
               (b"content-length", str(len(sent)).encode()), (b"user-agent", b"recorder")]
    if cookie:
        headers.append((b"cookie", cookie.encode("latin-1")))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": headers,
             "client": ("192.0.2.7", 40000), "server": ("testserver", 80), "state": {}}
    got, body_out = {"cookie": cookie}, []

    async def receive():
        return {"type": "http.request", "body": sent, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            got["status"] = message["status"]
            for name, value in message["headers"]:
                if name == b"set-cookie":
                    got["cookie"] = value.decode("latin-1").split(";")[0]
        else:
            body_out.append(message.get("body", b""))
    asyncio.run(app(scope, receive, send))
    answer = b"".join(body_out)
    if got["status"] != 200:
        raise RuntimeError(f"{path} answered {got['status']}: {answer[:200]!r}")
    return json.loads(answer), got["cookie"]


def _signing_in(p, db):
    """Accounts signed in through the app: one with two-factor sign-in on, one with it waiting to be confirmed."""
    from server import main, twofactor
    for name, confirm in (("made-up-two", True), ("made-up-three", False)):
        p.cases["startup"]._account(types.SimpleNamespace(db=db), name)
        password = sys.modules["record"].PASSWORD
        _, cookie = _ask(main.app, "POST", "/api/login", {"username": name, "password": password})
        secret = _ask(main.app, "POST", "/api/me/2fa/start", {"password": password}, cookie)[0]["secret"]
        if confirm:
            _ask(main.app, "POST", "/api/me/2fa/confirm",
                 {"code": twofactor._code(secret, int(p.instant // 30)), "password": password}, cookie)


def _upload(run, name, body):
    from server import uploads
    up = uploads.create(run.db, run.pid, run.uid)
    uploads.add_file(run.db, run.pid, up, name, io.BytesIO(body))
    uploads.finish(run.db, run.pid, up)
    return up


def _imports(p, run):
    """An import that fails, one saved with a lab name and a unit picked at its review, records of our own with letters
    outside ASCII, and a name given to an import."""
    from server import db as dbm, jobs, records
    db, pid, uid = run.db, run.pid, run.uid
    jobs.run(jobs.submit(db, pid, _upload(run, "résumé.pdf", b"%PDF-1.4\nnothing an importer reads\n"), uid))
    t = "2026-10-20T09:00:00"
    with dbm.transaction(db):
        mine = records.store(db, pid, {
            "events": [{"id": 1, "k": "claim", "t": t, "title": "Réclamation", "key": "madé:claim"}],
            "details": {"1": {"type": "claim", "note": "Détail"}},
            "labs": [{"name": "Glycémie", "unit": "mg/dL", "panel": "Bïlan", "key": "madé:glycémie",
                      "pts": [[t, 5, 1, 9, "", "5 é", "Clinique Médicale"]]}],
            "costs": [{"id": 1, "d": "2026-10-20", "billed": 20, "paid": 10, "owe": 10, "ded": 0,
                       "provider": "Cliniqué"}]}, "upload")
        records.rename_import(db, pid, mine, "Résultats d'été")
    body = ("date,test,value,unit,range\n2026-10-21,Glycémie à jeun,5.4,mmol/L,4-6\n"
            "2026-10-22,Glucosé,5.2,mmol/L,4-6\n2026-10-22,Hémoglobine,140,g/L,130-170\n").encode("utf-8")
    jid = jobs.submit(db, pid, _upload(run, "analysés.csv", body), uid)
    jobs.run(jid)
    job = jobs.get(db, pid, jid, uid)
    if job.get("columns"):
        raise RuntimeError("the made-up CSV waits for its columns")
    into = {"Glycémie à jeun": "Glycémie", "Hémoglobine": "Hemoglobin"}
    labs = {e["ref"]: into.get(e["name"]) for e in job.get("labs") or []}
    units = {e["ref"]: {"choice": "other", "target": e["targets"][0]["name"]} if e.get("targets") else {"choice": "apart"}
             for e in job.get("units") or []}
    jobs.confirm(db, pid, jid, uid, labs=labs or None, units=units or None)
    jobs.run(jid)


def _more(run):
    """What the loads above write no letter outside ASCII into: an undone import that had a name, a bill's appeal with a
    note, and a document's catalogue entry with where it is kept."""
    from server import appeals, db as dbm, doccat, history, records
    db, pid, uid = run.db, run.pid, run.uid
    who = {"id": uid, "username": "recorder"}
    with dbm.transaction(db):
        gone = records.store(db, pid, {"events": [{"id": 1, "k": "visit", "t": "2026-05-02", "title": "Visite annulée",
                                                   "key": "madé:gone"}], "details": {}, "labs": [], "costs": []},
                             "upload")
        records.rename_import(db, pid, gone, "Import à défaire")
    history.undo(db, pid, gone, who)
    bill = db.execute("SELECT id FROM cost_bills ORDER BY id LIMIT 1").fetchone()[0]
    key = db.execute("SELECT id FROM doc_catalog ORDER BY id LIMIT 1").fetchone()
    if not key:
        raise RuntimeError("no catalogue entry")
    with dbm.transaction(db):
        appeals.add(db, pid, who, appeals.check({"of": "bill", "bill": bill, "note": "Appel déposé"}))
        doccat.put(db, pid, "madé:claim", doccat.clean({"kind": "other", "kept": "Tiroir d'entrée"}, set()),
                   uid)


def _warned(p, run):
    """The made-up C-CDA under a name outside ASCII, in a profile of its own: what its reader leaves out names it."""
    import record as recorder
    from server import jobs, profiles
    db, uid = run.db, run.uid
    pid = profiles.create_profile(db, "Fictional Thrée", uid)
    db.execute("UPDATE profiles SET uid=? WHERE id=?", (recorder.UID[:-1] + "0", pid))
    other = recorder.Run(db, pid, uid, p.given, run.folder or p.spec["held"], p.instant, p.move)
    with open(os.path.join(p.spec["fixtures"], "importers", "ccda", "maple-grove-ccd", "maple-grove-ccd.xml"),
              "rb") as f:
        body = f.read()
    jobs.run(jobs.submit(db, pid, _upload(other, "dossier-médical.xml", body), uid))


def _sources(p, run):
    """A vendor app with a secret, a sign-in begun and a connection whose access ended, with nothing asked of anyone."""
    from server import connections as conns, db as dbm, outside, smart
    db, pid, uid = run.db, run.pid, run.uid
    who = {"id": uid, "username": "recorder"}
    client = conns.save_client(db, who, {"name": "Clinique é", "vendor": "other", "client_id": "made-up",
                                         "issuer": "https://fhir2.example.test/r4", "auth": "confidential",
                                         "secret": "sécret madé-up"})
    db.execute("UPDATE smart_clients SET tested=? WHERE id=?", (dbm.now(), client["id"]))
    conns.return_address = lambda: "https://sanguity.example.test/connect/callback"
    conns.hosts_for = lambda r: {"fhir2.example.test"}
    outside.for_source = lambda *args, **kwargs: None
    smart.Client = lambda *args, **kwargs: None
    smart.server_hosts = lambda issuer, conf: {"fhir2.example.test"}
    smart.discover = lambda *args, **kwargs: {"authorization_endpoint": "https://fhir2.example.test/authorize",
                                              "token_endpoint": "https://fhir2.example.test/token"}
    session = db.execute("SELECT id FROM sessions ORDER BY id LIMIT 1").fetchone()
    conns.start(db, {"sid": session[0], "id": uid, "username": "recorder"}, pid,
                issuer="https://fhir2.example.test/r4")
    cid = db.execute("SELECT id FROM connections ORDER BY id LIMIT 1").fetchone()[0]
    conns.needs_reconnect(db, cid, "Accès terminé : « reconnectez ».")


def _install_marks(p, run):
    """The sealed rows of meta and the rows only an install's own parts write, each by its writer."""
    from server import db as dbm, notify, oidc, offsite, oop, outside, settings
    db, pid, uid = run.db, run.pid, run.uid
    who = {"id": uid, "username": "recorder"}
    oidc.link(db, uid, "https://id.example.test", "made-up-subject", name="Rébin")
    notify.topic(db, uid)
    with dbm.transaction(db):
        settings.put(db, "notify.url", "https://ntfy.example.test")
        settings.put(db, "household.left", None, uid=uid, by=uid)
        oop.set_mark(db, pid, uid, "manual:madé-2", claim="réf-é")
    notify.set_token(db, "made-up-token")
    oidc.save(db, {**oidc.load(db), "issuer": "https://id.example.test", "client_id": "made-up"}, secret="sécret")
    outside.set_proxy_password(db, "made-up-password", "http://proxy.example.test:3128")
    offsite.set_storage_secret(db, {"password": "sécret madé-up"})
    offsite.set_recovery_entropy(db, bytes(range(16)))
    env = {"NOTIFY_TOKEN": "made-up-env-token", "OIDC_CLIENT_SECRET": "made-up-env-secret",
           "OUTBOUND_PROXY_PASSWORD": "made-up-env-password"}
    os.environ.update(env)
    try:
        notify.token(db, claim=True)
        oidc.client_secret(db)
        outside._env_proxy("http://proxy.example.test:3128", claim=True, db=db)
    finally:
        for name in env:
            del os.environ[name]


class _Storage:
    """The off-site storage, stood in for: what is sent is dropped, and the listing can't be read."""

    def abort_stale(self):
        pass

    def put(self, *args):
        pass

    def list(self):
        from server import offsite_webdav
        raise offsite_webdav.WebDAVError("Madé-up: no listing")


def _backup_bytes(name=None, **kwargs):
    """In backup.create's place: a file of fixed bytes, as a real backup's carry its files' own times."""
    from server import config
    path = os.path.join(config.BACKUP_DIR, name)
    _write_file(path, b"made-up backup\n" * 64)
    return path


def _upkeep(p, run):
    """An update, a backup, an off-site copy, a failed sign-in, a passkey and notifications, each written by the
    server's own function; what would ask the network, the updater or a browser is stood in for."""
    from server import (alerts, backup, backup_jobs, db as dbm, notify, offsite, offsite_jobs, passkeys, settings,
                        updater, updates)
    db, pid, uid = run.db, run.pid, run.uid
    who = {"id": uid, "username": "recorder"}
    updates.state = lambda db: {"latest": "9.9.9"}
    updates.digests = lambda db: {"app": "sha256:" + "0" * 64, "updater": "sha256:" + "1" * 64}
    updater._why_not = lambda db, now=None: None
    updater._write = lambda name, doc: None
    refused, uuid.uuid4 = uuid.uuid4, lambda: uuid.UUID(bytes=secrets.token_bytes(16), version=4)
    os.environ["SANGUITY_IMAGE_VERSION"] = "0.4.2"   # an update is always from a release
    updater.apply(db, "9.9.9", who, "192.0.2.7", lambda: None)
    uuid.uuid4 = refused
    updater._fail(db, updater._open(db), "Madé-up: not taken", int(p.instant), stage="requested")
    del os.environ["SANGUITY_IMAGE_VERSION"]

    create, backup.create = backup.create, _backup_bytes
    backup_jobs.submit(db, "backup", who, "192.0.2.7")
    backup_jobs.run_queued()
    backup.create = create
    kept = {"offsite.kind": "webdav", "offsite.endpoint": "https://dav.example.test/"}
    offsite_jobs.config = lambda db: offsite_jobs.Config(*(kept.get(k, settings.SETTINGS[k].default)
                                                          for k in offsite_jobs._SETTINGS))
    offsite_jobs.target = lambda *args, **kwargs: _Storage()
    offsite_jobs._verified = lambda path, ctx: {}   # (the made-up file has no manifest to read)
    offsite.check_name = lambda name, manifest: None
    offsite_jobs.run(offsite_jobs.submit(db, "upload", who, "192.0.2.7"))
    shutil.rmtree(backup.config.BACKUP_DIR)

    alerts.record("192.0.2.7", uid, "password")
    passkeys.webauthn.verify_registration_response = lambda **kwargs: types.SimpleNamespace(
        credential_id=b"made-up-credential", credential_public_key=PASSKEY_KEY, sign_count=0)
    state = passkeys.challenges.issue(kind="register", uid=uid, challenge=bytes(32), rp_id="sanguity.example.test",
                                      origin="https://sanguity.example.test")
    passkeys.register(db, {"id": uid}, state, {"response": {"transports": ["internal"]}}, "Clé madé-up")

    notify.choose(db, uid, pid, "results", True)
    last = db.execute("SELECT MAX(id) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
    with dbm.transaction(db):
        notify.new_results(db, pid, last)

    wrote = ("backup_runs", "notify_optins", "notify_sent", "offsite_copies", "offsite_runs", "passkeys",
             "signin_failures", "update_runs")
    if missing := sorted(set(wrote) & set(_empty(db))):
        raise LookupError(f"nothing wrote a row of: {', '.join(missing)}")
    states = [db.execute(f"SELECT state FROM {t}").fetchone()[0] for t in ("backup_runs", "offsite_runs")]
    if states != ["done", "done"]:
        raise RuntimeError(f"the backup and the off-site run ended {states}")


def _older_key(db):
    """meta offsite.keys, as an off-site run leaves it: an older key, in the key file only while it is remembered."""
    from server import config, crypto, offsite
    older = bytes(range(96, 128))
    with open(config.KEY_FILE, "rb") as f:
        keys = f.read()
    _write_file(config.KEY_FILE, keys + base64.b64encode(older) + b"\n")
    crypto.keyring.reset()
    offsite.remember_keys(db, {offsite.outer_key_id(older)})
    _write_file(config.KEY_FILE, keys)
    crypto.keyring.reset()


def _style(text):
    """How a sealed column's text is written: "c" compact JSON or "d" with the default separators, "+" where letters
    outside ASCII are kept, "?" where an ASCII text doesn't say; "t" for plain text."""
    if text[:1] not in ("{", "[", '"'):
        return "t"
    try:
        value = json.loads(text)
    except ValueError:
        return "t"
    for name, separators in (("c", (",", ":")), ("d", (", ", ": "))):
        for flag, ascii_only in (("", True), ("+", False)):
            if json.dumps(value, separators=separators, ensure_ascii=ascii_only) == text:
                if text.isascii() and "\\u" not in text:
                    return name + "?"
                return name + flag
    return "other"


def _texts(db):
    """{"table.column": {"styles", "values": [{"stored", "text"}]}} of every sealed column: what its writers stored, and
    that opened."""
    from server import atrest, crypto
    out = {}
    for table, _, column in atrest.FIELDS:
        found = [(r[0], crypto.dec(r[0])) for r in
                 db.execute(f"SELECT {column} FROM {table} WHERE {column} LIKE ? ORDER BY rowid", (crypto.FIELD + "%",))]
        if not found:
            raise LookupError(f"{table}.{column}: nothing wrote a value of it")
        styles = sorted({_style(text) for _, text in found})
        # one with a letter outside ASCII first, then one of each style, the shortest
        found.sort(key=lambda x: (x[1].isascii() and "\\u00" not in x[1], len(x[1]) < 3, len(x[1])))
        kept = [found[0]]
        for x in found[1:]:
            if len(kept) < TEXTS_EACH and _style(x[1]) not in {_style(k[1]) for k in kept}:
                kept.append(x)
        kept += [x for x in found if x not in kept][:TEXTS_EACH - len(kept)]
        out[f"{table}.{column}"] = {"styles": styles, "values": [{"stored": s, "text": t} for s, t in kept]}
    return dict(sorted(out.items()))


def _build(p):
    """A new install, started once, then filled by the server's own writers. Returns the sealed columns' texts."""
    import record as recorder
    from server import accounts, atrest, config, crypto, db as dbm, profiles, sync
    os.makedirs(os.path.dirname(config.KEY_FILE), exist_ok=True)
    with open(config.KEY_FILE, "wb") as f:
        f.write(base64.b64encode(recorder.KEY) + b"\n")
    dbm.init()
    crypto.keyring.load()
    db = dbm.connect()
    dbm.meta_set(db, "pepper", crypto.enc(base64.b64encode(recorder.PEPPER).decode()))
    atrest.load_pepper(db)
    db.close()
    p.start()
    db = dbm.connect()
    helper = types.SimpleNamespace(db=db)
    uid = p.cases["startup"]._account(helper, "recorder")
    pid = profiles.create_profile(db, "Fictional", uid)
    db.execute("UPDATE profiles SET uid=? WHERE id=?", (recorder.UID, pid))
    run = recorder.Run(db, pid, uid, p.given, p.spec["held"], p.instant, p.move)
    _accented(p, "person")(run)
    second = profiles.create_profile(db, "Fictional Twö", uid)
    db.execute("UPDATE profiles SET uid=? WHERE id=?", (recorder.UID[::-1], second))
    other = recorder.Run(db, second, uid, p.given, os.path.join(p.spec["held"], "second"), p.instant, p.move)
    _accented(p, "tables")(other)
    _imports(p, run)
    _more(run)
    _warned(p, run)
    _signing_in(p, db)
    _sources(p, other)
    _install_marks(p, run)
    watch = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()[0]
    sent = os.path.join(os.path.dirname(watch), "raw", "2026", "11", "14", "090000000000-made-up.json.gz")
    os.makedirs(os.path.dirname(sent), exist_ok=True)
    crypto.write_file(sent, gzip.compress(b'{"data": {"metrics": []}}', mtime=0))
    built = os.path.join(config.BUILD_DIR, "made-up.json")   # a setup build's file, whose own time a backup keeps
    os.makedirs(config.BUILD_DIR, exist_ok=True)
    crypto.write_file(built, b'{"made-up": true}')
    os.utime(built, (p.instant, p.instant))
    _upkeep(p, run)
    texts = _texts(db)
    # a connected source in use is another version's to keep: each is disconnected, its rows staying
    from server import connections as conns
    for c in db.execute("SELECT id, profile_id FROM connections WHERE state != 'disconnected'").fetchall():
        conns.disconnect(db, {"id": uid, "username": "recorder"}, c["profile_id"], c["id"])
    filled = _empty(db)
    p.cases["startup"]._fill(db)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    return {"value": texts, "filled": filled}


PHASES = {"unpack": _unpack, "settle": _settle, "build": _build, "today": _today, "restore": _restore, "small": _small,
          "steps": _steps, "stop": _stop, "put_back": _put_back}


def _main(path):
    os.umask(0o022)
    with open(path, "rb") as f:
        spec = pickle.load(f)   # (written by the case's process)
    p = _Process(spec)
    out = PHASES[spec["phase"]](p) or {}
    out["random"] = p.given.values
    _answer(spec, out)


def _answer(spec, out):
    with open(os.path.join(spec["held"], spec["phase"] + ".out"), "wb") as f:
        pickle.dump(out, f)


# ---------------------------------------------------------------- the copies the repository keeps

def collect(out, dest, code):
    """A recording's folder cases written into dest, as crates/store/tests/data/recorded/ keeps them: <case>.json, the
    case's folders and backups in <case>/, commits.tsv of the server at code, and key, the recorder's own, which opens all but the old installs' (theirs are in their
    archives), and activity.json by activity_lines.py. dest's README.md is left as it is."""
    sys.path[:0] = [HERE, os.path.dirname(HERE)]
    import record as recorder
    cases = sorted(os.listdir(os.path.join(out, "folder")))
    texts = {}
    for name in cases:
        with open(os.path.join(out, "folder", name, "folder.json"), encoding="ascii") as f:
            texts[name] = f.read()
        if '"~refused"' in texts[name] or '"summarised"' in texts[name]:
            raise SystemExit(f"folder/{name} wasn't recorded whole: nothing was written")
    os.makedirs(dest, exist_ok=True)
    for name, text in texts.items():
        with open(os.path.join(dest, name + ".json"), "w", encoding="ascii", newline="\n") as f:
            f.write(text)
        kept = os.path.join(out + ".inputs", "folder", name)
        shutil.rmtree(os.path.join(dest, name), ignore_errors=True)
        if os.path.isdir(kept):
            shutil.copytree(kept, os.path.join(dest, name))
    with open(os.path.join(dest, "key"), "wb") as f:
        f.write(base64.b64encode(recorder.KEY) + b"\n")
    import commits
    commits.main(["--code", code, "--out", os.path.join(dest, "commits.tsv")])
    # in a process of its own: it imports the server at code
    subprocess.run([sys.executable, "-I", "-B", os.path.join(HERE, "activity_lines.py"), dest, code], check=True)


def _archive(path):
    """An archive as two recordings of it agree: each member's name, kind, mode and bytes in order, and the schema and
    rows of each database in it. A database, its -wal and a backup's manifest.json (the database's size and hash) hang on
    the SQLite that wrote them: their bytes aren't compared."""
    with tempfile.TemporaryDirectory(prefix="sanguity-compare-") as work, tarfile.open(path, "r:gz") as tar:
        members, databases, logs = [], {}, {}
        for member in tar.getmembers():
            body = tar.extractfile(member).read() if member.isreg() else None
            if body is not None and member.name.endswith(".db"):
                databases[member.name], body = body, None
            elif body is not None and member.name.endswith(".db-wal"):
                logs[member.name.removesuffix("-wal")], body = body, None
            elif member.name == "manifest.json":
                body = None
            members.append((member.name, member.type, member.mode, body))
        rows = []
        for n, (name, body) in enumerate(databases.items()):
            database = os.path.join(work, str(n))
            _write_file(database, body)
            if name in logs:
                _write_file(database + "-wal", logs[name])
            db = sqlite3.connect(database)
            try:
                tables = db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
                rows.append((name, db.execute("PRAGMA user_version").fetchone()[0],
                             [(t, sql, sorted(map(repr, db.execute(f'SELECT * FROM "{t}"')))) for t, sql in tables]))
            finally:
                db.close()
        return members, rows


def differing(one, two):
    """The files that differ between two copies collect() wrote (their README.md aside): an archive by _archive,
    activity.json by all but the sealed texts, which are sealed anew each time and have what they open to beside them,
    any other file by its bytes."""
    def files(top):
        return {os.path.relpath(os.path.join(folder, n), top).replace(os.sep, "/")
                for folder, _, names in os.walk(top) for n in names} - {"README.md"}

    def read(path):
        if path.endswith(".tar.gz"):
            return _archive(path)
        with open(path, "rb") as f:
            body = f.read()
        if os.path.basename(path) == "activity.json":
            lines = json.loads(body)
            for row in lines["rows"]:
                row["detail"] = row["detail"] is not None
            return lines
        return body
    ones, twos = files(one), files(two)
    return sorted((ones ^ twos) | {n for n in ones & twos if read(os.path.join(one, n)) != read(os.path.join(two, n))})


if __name__ == "__main__":
    if sys.argv[1] == "--collect":
        collect(*(os.path.abspath(p) for p in sys.argv[2:]))
    elif sys.argv[1] == "--compare":
        differs = differing(sys.argv[2], sys.argv[3])
        print("\n".join(differs) or "the two copies are the same")
        sys.exit(1 if differs else 0)
    else:
        _main(sys.argv[1])
