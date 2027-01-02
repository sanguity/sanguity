"""Backups of everything the app keeps in DATA_DIR, and of the watch receiver's folder, and restoring them.

A backup is one archive, sanguity-backup-YYYYMMDD-HHMMSS.tar.gz:
  sanguity.db      a consistent copy made with SQLite's online backup API, so the app can keep running: accounts,
                   records, settings
  profiles/...     each profile's documents and uploads
  build/...        the setup build (what linked profiles are loaded from)
  languages/...    the text recognition languages an admin added (#1129, ocr.py)
  server/...       the server's own files (#1177), by their names in DATA_DIR: server-settings.json (the settings that
                   need a restart) and built-in HTTPS's certificate and key, the key sealed with the data key. A
                   restore leaves today's as they are; with no database to replace (disaster recovery) it puts the
                   backup's back where there are none
  watch/...        the watch receiver's data (#227), from its folder (config.WATCH_STORE, mounted read-only): each
                   profile's database, watch.db or profiles/<slot>/watch.db, and every upload it archived, raw/...
  manifest.json    format, time, database schema version, the SHA-256 of every file above, and the number of rows
                   in each of the database's tables (from #200; older backups have no counts); and for the receiver's
                   data, each database's rows, when the receiver last saved it, and the uploads archived since (#227).
                   The rows per table are sealed with the data key (#935): the plain manifest names no table, as a
                   phone database's would say whose profile keeps cycle records

Each file is read once and hashed from those same bytes, so the manifest always matches what was archived. Not in
it (back these up yourself, see the README): the record exports themselves, auth/ and your .env and *.json
configuration.

The receiver's watch.db is already a consistent snapshot: the receiver keeps its database in memory and writes it
whole, sealed with the data key, replacing the file at once (os.replace), so the file is copied as it is, still
sealed, with nothing to lock. Uploads that came after its last save are in raw/, and the receiver folds them in when
it starts. Its public/ summaries are made again from the database, and keys/ again from the app's, so neither is
copied. The app never writes the receiver's folder, apart from keys/ (watch_keys.py), which restore() also uses.

check() is the Admin page's "Check a backup" (#200): it restores a backup into a temporary folder beside it, never
into DATA_DIR, compares what came out with the manifest, and deletes the copy. backup_jobs.py runs it, and create(),
in the background.

Restoring needs the app stopped (it holds a lock on DATA_DIR/app.lock while running). It brings back records only
(#917, the owner's decision): accounts, passwords, passkeys, two-factor sign-in, who may see each profile, share links,
calendar feeds, phone upload secrets and connected sources' sign-ins stay as they are now, taken from the database it replaces, and everyone is
signed out; so does each profile's cycle tracking (#964), and the backup's cycle records aren't brought back where it's
off now or they were deleted since (cycle_tracking.restored); with no database to replace (disaster recovery) they're
the backup's, and the restore says so (_ready).
The data it replaces is moved to DATA_DIR/before-restore-<time>/, and an older backup's database is brought up to
date as it's restored. That folder
may hold a profile deleted before the restore, or since, so it is deleted RESTORE_KEEP_DAYS (30) after the restore
(#595): at start and hourly while the app runs (backup_jobs.sweep_replaced), or by an admin's Delete now on Admin ->
Backups (replaced(), delete_replaced()). Until then a profile's cycle records in it go as its live ones do, when
its tracking is turned off or its data deleted (cycle_tracking._drop_aside, #1591). No backup takes it: a backup holds only the database, profiles/, build/, languages/ and the server's own files.
From before the first move until all of it is done, restore-under-way.json in DATA_DIR says a restore is under way and
which folder holds today's data: with one that a stop cut short (the power, a kill), neither the app nor a command starts
(refuse_unfinished), and the next restore, or restore --put-back, puts today's data back first (put_back).
The setup build's files are put back with the times they had (the manifest's "times", #1104): a build's version is
its files' times (profiles.build_version), so a restored profile's saved version still matches it, and the build isn't
loaded again at the first start, which would give every record a new id.
The receiver's data goes to the receiver's keys/restore/ folder, the one of its folders the app may write; the
receiver moves it in when it next starts, and what it had to before-restore-<time>/ in its own folder. Where that
folder can't be written, it goes to DATA_DIR/watch-restored-<time>/ for the operator to move in by hand, listed and
deleted as a before-restore folder is, RESTORE_KEEP_DAYS after the restore (#603: it may hold a profile deleted since,
and the backup still has it).
"""
import contextlib, datetime, errno, glob, hashlib, hmac, io, json, logging, os, pathlib, re, secrets, shutil, sqlite3, tarfile, tempfile, time

from . import config, crypto, db as dbm, offsite

log = logging.getLogger("sanguity.backups")

# What an archive's manifest says it holds. Whatever puts a new folder or file at the top of an archive (CONTENTS, _safe_name)
# raises it, and has verify go on reading the formats before: a version that doesn't know the new name calls the backup
# damaged, and a phone's says to update the app only because of the higher number (phone_backup._from_newer)
FORMAT = 1
NAME = re.compile(r"^sanguity-backup-\d{8}-\d{6}\.tar\.gz$")
CONTENTS = ("profiles", "build", "languages")   # folders under DATA_DIR, besides the database (languages: #1129, ocr.py)
SERVER = "server"   # (#1177) the server's own files in the archive, by their names in DATA_DIR (_server_files)
LOCK_FILE = os.path.join(config.DATA_DIR, "app.lock")
SNAPSHOT, CHECKING = ".sanguity-snapshot-", ".sanguity-check-"   # working folders in the backups folder, gone when done
OFFSITE_WORK = ".sanguity-offsite-"   # (#156) an off-site run's working folder there: a copy sealed or brought back
TAKEN_FOR = 3600   # seconds an empty file with a backup's name is left alone (clean_leftovers)
KEY_CHECK = ".sanguity-key-check-"   # (#1473) a restore's key check's copy of the backup's database, in DATA_DIR
WATCH = "watch"          # the receiver's data in the archive (#227)
WATCH_STAGE = "restore"   # in the receiver's keys folder: a restore's watch data, moved in when the receiver starts
STAMP = "%Y%m%d%H%M%S%f"   # the receiver's raw/ names and its "saved" mark (watch/receiver.py)
SNAPSHOT_TRIES = 3   # a backup's database snapshot taken again while files it names are removed as they're read (#592)
# the receiver's tables a check names in words, and the rows each counts. Every table is compared; cycle records (#183)
# aren't named: the Admin page is for admins, and only a profile's owners and editors may know they're kept
WATCH_FRIENDLY = {"readings": ("samples", "buckets", "hae_points", "hae_vitals", "glucose"), "sleep": ("sleep", "hae_sleep"),
                  "workouts": ("exercise",), "ecgs": ("ecg",)}


# what a restore replaced is deleted this long after (#595): RESTORE_KEEP_DAYS, in seconds; the default when unset,
# unreadable or below zero (as the watch receiver reads its own, watch/receiver.py). Read once: it's the environment's
# alone, never a setting, as the receiver keeps its own folders by it too
RESTORE_KEEP = config.setting("RESTORE_KEEP_DAYS") * 86400
KEEP_DAYS = int(RESTORE_KEEP / 86400) if RESTORE_KEEP % 86400 == 0 else round(RESTORE_KEEP / 86400, 2)   # in words
REPLACED = re.compile(r"(?:before-restore|watch-restored)-(\d{8}-\d{6})(?:-1)*")   # as restore() names them (#603: the
# receiver's data it couldn't hand over too), and the receiver its own before-restore folders
WATCH_LEFT = "watch-restored-"   # a restore's phone and watch data, left in DATA_DIR to be moved in by hand (#603)


class BackupError(Exception):
    pass


class Unsealed(BackupError):
    """A backup made before manifests were sealed: restoring it needs a yes (restore(unsealed=True))."""


# ---------------------------------------------------------------- the running app's lock

try:
    import fcntl
except ImportError:   # Windows (development only): no lock, so restore can't tell whether the app is running
    fcntl = None


@contextlib.contextmanager
def app_running_lock():
    """Held (shared) by the app while it runs. Several app processes can hold it; restore needs it exclusively."""
    os.makedirs(config.DATA_DIR, exist_ok=True)
    f = open(LOCK_FILE, "a")
    try:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_SH)
        yield
    finally:
        f.close()   # closing releases the lock


def _app_is_running():
    if not fcntl or not os.path.exists(LOCK_FILE):
        return False
    with open(LOCK_FILE, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


# ---------------------------------------------------------------- making a backup

# what a database's header asks for (its default cache size) is not what a connection here keeps in memory
CACHE = "cache_size=-2000"   # SQLite's own default, in KiB
STATEMENT_MOST = 4096   # bytes of a statement of the schema (the longest Sanguity makes has some 1,200)
LIST_MOST = 16 << 20    # bytes of a list read whole: the receiver's slots to delete
MANIFEST_MOST = 64 << 20   # ... and an upload's list of files
TOO_LONG = ("The backup's database holds {} longer than Sanguity ever writes: it was changed after it was made. Don't restore "
            "it; restore another backup.")


def _open(*args, **kwargs):
    """sqlite3.connect with this connection's own cache size."""
    con = sqlite3.connect(*args, **kwargs)
    with contextlib.suppress(sqlite3.DatabaseError):   # (a file it can't read says so at its first question)
        con.execute(f"PRAGMA {CACHE}")
    return con


def _within(con, what, most, sql, *args):
    """Refuse a database whose answer to sql has a value of more than most bytes, before any such is read into memory."""
    was, text = con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, most), con.text_factory
    con.text_factory = bytes
    try:
        for _ in con.execute(sql, args):
            pass
    except sqlite3.DataError:
        raise BackupError(TOO_LONG.format(what)) from None
    finally:
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, was)
        con.text_factory = text


def _open_backup(path, *args, **kwargs):
    """A backup's database opened, once what is read of it whole has been measured: the schema's statements, the notes of
    what couldn't be read, each upload's list of files and the slots to delete."""
    from . import cycle_tracking, watch_keys
    con = sqlite3.connect(path, *args, **kwargs)
    try:
        _within(con, "a statement", STATEMENT_MOST, "SELECT COUNT(*) FROM sqlite_master")   # (loads the schema)
        con.execute(f"PRAGMA {CACHE}")
        have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "meta" in have:
            for name in (cycle_tracking.OWED, cycle_tracking.REFUSALS, cycle_tracking.RESTORED):
                _within(con, "a note", cycle_tracking.NOTE_MOST, "SELECT v FROM meta WHERE k=?", name + cycle_tracking.ASIDE)
            _within(con, "a list", LIST_MOST, "SELECT v FROM meta WHERE k=?", watch_keys.DELETED)
        if "uploads" in have:
            _within(con, "a list", MANIFEST_MOST, "SELECT manifest FROM uploads")
    except BaseException:
        con.close()
        raise
    return con


def _tables(con):
    """{table: number of rows} for every table of a database."""
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {n: con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}


def _seal_counts(counts):
    """{table: rows} as a manifest keeps them (#935): sealed with the data key, so the plain manifest.json names no
    table (a phone database's would say whose profile keeps cycle records or a dose log). None when the key can't be
    read (#959: a backup run where the key file isn't): the backup is still made, its files as they are, without
    them, and Check a backup says so."""
    try:
        return crypto.enc(json.dumps(counts, separators=(",", ":"), sort_keys=True))
    except crypto.KeyError_ as e:
        log.warning("backup: its row counts are left out: the encryption key can't be read (%s)", type(e).__name__)
        return None


def _manifest_digest(manifest):
    """SHA-256 (hex) of a manifest as it is without its seal, written the same way whatever order it was read in."""
    plain = {k: v for k, v in manifest.items() if k != "seal"}
    return hashlib.sha256(json.dumps(plain, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _seal_manifest(manifest):
    """The manifest's seal: its digest, sealed with the data key, so only a holder of the key can make one that
    matches. None when the key can't be read (the backup is made all the same; Check a backup says it can't tell)."""
    try:
        return crypto.enc(_manifest_digest(manifest))
    except crypto.KeyError_ as e:
        log.warning("backup: its seal is left out: the encryption key can't be read (%s)", type(e).__name__)
        return None


UNSEALED = ("This backup carries no seal (it was made by an earlier version of Sanguity, or without the encryption key), "
            "so there is no telling whether it was changed after it was made.")


SEALED_AFTER = 63   # the schema of 0.3.7, the last version that made backups without a seal: every later one seals them
UNSEALED_NOW = ("This backup carries no seal, and this version of Sanguity seals every backup it makes. It was made while "
                "the encryption key couldn't be read, or by a development copy before backups were sealed, or it was changed "
                "after it was made.")


def unsealed_words(manifest):
    """What to say of a backup with no seal: UNSEALED for one an earlier version made, UNSEALED_NOW for one made by a
    version that seals."""
    return UNSEALED if (manifest.get("schema") or 0) <= SEALED_AFTER else UNSEALED_NOW


def seal_state(manifest):
    """Whether the manifest is sealed and unchanged: True; False for a backup without a seal (UNSEALED); raises
    BackupError for a seal this install's key doesn't open, or one the manifest no longer matches."""
    seal = manifest.get("seal")
    if not seal:
        return False
    if not (isinstance(seal, str) and seal.startswith(crypto.FIELD)):
        raise BackupError("This backup's seal can't be read: the backup was changed after it was made. Don't restore it; "
                          "restore another backup.")
    try:
        want = crypto.dec(seal)
    except (crypto.KeyError_, ValueError) as e:
        raise BackupError(f"This backup can't be read with this install's encryption key ({e}) It was made with a "
                          f"different key: put that key file at {config.KEY_FILE} (or add its line to the key file), "
                          "then try again.") from None
    if not hmac.compare_digest(str(want), _manifest_digest(manifest)):
        raise BackupError("This backup doesn't match its seal: it was changed after it was made. Don't restore it; "
                          "restore another backup.")
    return True


def counts_of(v):
    """A manifest's {table: rows}: sealed (#935), or as a backup from before kept them, plain; None if it has none.
    Raises crypto.KeyError_ when this install's key doesn't open them, ValueError when they can't be read."""
    if v is None or isinstance(v, dict):
        return v
    try:
        out = json.loads(crypto.dec(v)) if isinstance(v, str) else None
    except RecursionError:
        out = None
    if not isinstance(out, dict):
        raise ValueError("the manifest's row counts aren't readable")
    return out


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def new_name(dest=None, now=None):
    """The name the next backup in dest gets: its time, a second later while that name is taken."""
    dest = dest or config.BACKUP_DIR
    now = now or datetime.datetime.now()
    while os.path.exists(os.path.join(dest, f"sanguity-backup-{now:%Y%m%d-%H%M%S}.tar.gz")):
        now += datetime.timedelta(seconds=1)
    return f"sanguity-backup-{now:%Y%m%d-%H%M%S}.tar.gz"


def made_at(path):
    """When a backup was made (epoch seconds), from its name: the time it was written, in this machine's time zone."""
    m = re.search(r"(\d{8}-\d{6})", os.path.basename(path))
    return int(datetime.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").timestamp())


AHEAD = 86400   # a backup dated further ahead of the clock than this was made while the clock was wrong (or it is now)


def ahead(path, now=None):
    """Whether a backup's name is dated ahead of this machine's clock: its clock was wrong then, or is now. One such
    isn't the newest, nor one of those kept: it would stop new ones from being made and sent until its date comes."""
    try:
        return made_at(path) > (time.time() if now is None else now) + AHEAD
    except ValueError:   # (no day of the calendar)
        return False


# ---------------------------------------------------------------- the watch receiver's folder (#227)

def _database_files():
    """{(device, inode)} of the live database and the files SQLite keeps beside it."""
    out = set()
    for p in (config.DB_PATH, config.DB_PATH + "-wal", config.DB_PATH + "-shm"):
        with contextlib.suppress(OSError):
            st = os.stat(p)
            out.add((st.st_dev, st.st_ino))
    return out


def _is_database(path, files=None):
    """Whether path is one of them (files, where they were just asked for), by a link or a hard link too. A backup doesn't
    open such a file."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return (st.st_dev, st.st_ino) in (_database_files() if files is None else files)


def _watch_slots(store=None):
    """{slot: its folder} of every profile the receiver keeps data for: "" (its top folder) and profiles/<slot>/."""
    store = store if store is not None else config.WATCH_STORE
    if not store or not os.path.isdir(store):
        return {}
    out = {"": store}
    top = os.path.join(store, "profiles")
    for n in sorted(os.listdir(top) if os.path.isdir(top) else (), key=lambda n: int(n) if n.isdigit() else -1):
        if n.isdigit() and os.path.isdir(os.path.join(top, n)):
            out[n] = os.path.join(top, n)
    raw = lambda d: os.path.join(d, "raw")
    return {s: d for s, d in out.items()
            if os.path.isfile(os.path.join(d, "watch.db")) or (os.path.isdir(raw(d)) and os.listdir(raw(d)))}


def _watch_files(store=None):
    """[(name in the archive, path)] of what a backup takes from the receiver's folder: each slot's watch.db, then its
    archived uploads (raw/YYYY/MM/DD/*.json.gz), oldest first. Nothing else (public/, keys/, before-restore-*/)."""
    store = store if store is not None else config.WATCH_STORE
    out = []
    for slot, d in _watch_slots(store).items():
        if os.path.isfile(os.path.join(d, "watch.db")):
            out.append((os.path.join(d, "watch.db"),))
        for root, _, names in sorted(os.walk(os.path.join(d, "raw"))):   # by folder: oldest day first
            out +=[(os.path.join(root, n),) for n in sorted(names) if n.endswith(".json.gz")]
    return [(WATCH + "/" + os.path.relpath(p, store).replace(os.sep, "/"), p) for (p,) in out if not _is_database(p)]


def _watch_slot_of(name):
    """The slot a watch/ name in the archive belongs to: "" for watch/watch.db and watch/raw/..., else the profile's."""
    parts = name.split("/")
    return parts[2] if len(parts) > 3 and parts[1] == "profiles" else ""


def _raw_stamp(name):
    """An archived upload's time, as the receiver's STAMP, from its name (.../raw/YYYY/MM/DD/HHMMSSffffff-....json.gz)."""
    parts = name.replace(os.sep, "/").split("/")
    return "".join(parts[-4:-1]) + parts[-1][:12]


def _open_watch_db(data):
    """A receiver's sealed watch.db, opened in memory (the receiver keeps it the same way)."""
    con = sqlite3.connect(":memory:")
    try:
        con.deserialize(crypto.unseal(data))
    except BaseException:
        con.close()
        raise
    return con


def _iso(stamp):
    try:
        return datetime.datetime.strptime(stamp, STAMP).replace(tzinfo=datetime.timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _uploads_after(raw, since):
    """How many uploads in a raw/ folder came after since (a STAMP), looking only at the days from then on."""
    n = 0

    def names(d):
        return sorted((x for x in os.listdir(d) if x.isdigit()), reverse=True) if os.path.isdir(d) else []
    for y in names(raw):
        if y < since[:4]:
            break
        for m in names(os.path.join(raw, y)):
            if y + m < since[:6]:
                break
            for d in names(os.path.join(raw, y, m)):
                if y + m + d < since[:8]:
                    break
                n += sum(1 for f in os.listdir(os.path.join(raw, y, m, d))
                         if f.endswith(".json.gz") and y + m + d + f[:12] > since)
    return n


def _watch_files_in(d):
    """A slot folder's archived uploads (names only)."""
    return [n for _, _, ns in os.walk(os.path.join(d, "raw")) for n in ns if n.endswith(".json.gz")]


_saved_cache = {}   # watch.db path -> ((mtime, size), when it was saved): opened again only when it changes


def _saved(db, st):
    """When the receiver last saved a watch.db (its "saved" mark, a STAMP), or None if it can't be read."""
    sig = (st.st_mtime_ns, st.st_size)
    hit = _saved_cache.get(db)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        with open(db, "rb") as f:
            con = _open_watch_db(f.read())
        try:
            saved = _watch_counts(con)[1]
        finally:
            con.close()
    except (OSError, sqlite3.Error, crypto.KeyError_, ValueError):
        saved = None
    _saved_cache[db] = (sig, saved)
    return saved


def _store_visible(store):
    """Whether the app sees the receiver's folder itself: mounted as a whole (compose and the templates since #227,
    the all-in-one container), or with more in it than public/ and keys/, all that compose files from before mount."""
    if not store or not os.path.isdir(store):
        return False
    return os.path.ismount(store) or any(n not in ("public", "keys") for n in os.listdir(store))


def watch_status():
    """What the next backup takes from the receiver's folder, for the Admin page: {"folder", "visible" (the app sees
    the folder itself), "found" (data in it), "profiles", "saved" (epoch: the latest save of any profile's database),
    "after" (uploads newer than their profile's last save, folded in when the receiver starts after a restore),
    "size" (the databases' bytes)}. Each database is opened once after it changes, for its "saved" mark; only the
    days of raw/ since then are listed."""
    slots = _watch_slots()
    out = {"folder": config.WATCH_STORE or None, "visible": bool(slots) or _store_visible(config.WATCH_STORE),
           "found": bool(slots), "profiles": len(slots), "saved": None, "after": 0, "size": 0}
    for d in slots.values():
        db = os.path.join(d, "watch.db")
        try:
            st = os.stat(db)
        except OSError:
            st = None
        since = _saved(db, st) if st else None
        if st:
            out["size"] += st.st_size
        if not since:   # never saved (or unreadable): every upload is still to be folded in
            out["after"] += len(_watch_files_in(d))
            continue
        at = int(datetime.datetime.strptime(since, STAMP).replace(tzinfo=datetime.timezone.utc).timestamp())
        out["saved"] = max(out["saved"] or 0, at)
        out["after"] += _uploads_after(os.path.join(d, "raw"), since)
    return out


def _watch_counts(con):
    """{table: rows} of a receiver's database, and when it was last saved (a STAMP, or None)."""
    counts = _tables(con)
    saved = con.execute("SELECT v FROM meta WHERE k='saved'").fetchone() if "meta" in counts else None
    return counts, saved[0] if saved else None


def _no_watch():
    try:
        return "none" if _store_visible(config.WATCH_STORE) else "unseen"
    except OSError:   # (there, and not this user's to read)
        return "unseen"


def no_watch_words(why):
    """Why a backup has no phone and watch data, from its manifest's "no_watch" (None: from before it said)."""
    return {"unseen": "the app couldn't see the watch receiver's folder when it was made",
            "none": "there was none when it was made"}.get(why, "made by an older version, or there was none")


def _live_watch():
    """Each profile's rows in the receiver's live database, read-only, for the Now column of a check: {slot: {table: rows}}."""
    out = {}
    for slot, d in _watch_slots().items():
        try:
            with open(os.path.join(d, "watch.db"), "rb") as f:
                con = _open_watch_db(f.read())
            try:
                out[slot] = _tables(con)
            finally:
                con.close()
        except (OSError, sqlite3.Error, crypto.KeyError_, ValueError):
            continue
    return out


def watch_words(per_slot, uploads=None):
    """{"readings": rows, "sleep": ..., "uploads": archived uploads} summed over the profiles, from {slot: {table: rows}}."""
    out = {k: sum((c or {}).get(t, 0) for c in per_slot.values() for t in ts) for k, ts in WATCH_FRIENDLY.items()}
    if uploads is not None:
        out["uploads"] = uploads
    return out


def _data_files(folder=None, shut=None):
    """{name in the archive: path} of the files a backup takes from DATA_DIR (or folder, laid out as it) besides the database: everything
    under profiles/ and build/ but a .tmp (a file being replaced right now; the finished one is there already). shut: a set given the
    folders of watch data that can't be listed, as no row names what's in them."""
    out, folder = {}, folder or config.DATA_DIR

    def unlisted(e):
        rel = os.path.relpath(e.filename, folder).replace(os.sep, "/")
        if shut is None or isinstance(e, FileNotFoundError) or not _WATCH_FILE.fullmatch(rel + "/x"):
            return
        if e.errno in _PASSES:
            raise e
        shut.add(rel)
    for top in CONTENTS:
        for root, dirs, names in os.walk(os.path.join(folder, top), onerror=unlisted):
            for n in names:
                path = os.path.join(root, n)
                if not n.endswith(".tmp") and not _is_database(path):
                    out[os.path.relpath(path, folder).replace(os.sep, "/")] = path
    return out


def _server_rel(rel):
    """(#1177) A server file's name in DATA_DIR ("tls/cert.pem"), or None: outside it, or a name a backup takes or a
    restore replaces already (the database, profiles/, build/, languages/)."""
    if not isinstance(rel, str) or not rel or "\\" in rel:
        return None
    root = os.path.realpath(config.DATA_DIR)
    full = os.path.realpath(os.path.join(root, rel))
    if os.path.commonpath([root, full]) != root or full == root:
        return None
    rel = os.path.relpath(full, root).replace(os.sep, "/")
    return None if rel.split("/")[0] in REPLACES else rel


def _server_files():
    """(#1177) {name in the archive: (path, sealed)} of the server's own files: server-settings.json (the settings that
    need a restart) and built-in HTTPS's certificate and key, as its values in force or waiting for a restart name
    them. The key is sealed with the data key in the archive, as the records are."""
    from . import server_settings as ss
    out = {}
    if _is_database(ss.path()):   # (not even to read which other files it names)
        return {}
    if os.path.isfile(ss.path()):
        out[f"{SERVER}/{ss.FILE_NAME}"] = (ss.path(), False)
    doc, _ = ss.read_doc()
    for part in ("good", "pending"):
        values = ss.clean(doc.get(part))
        for name in ("HTTPS_CERT", "HTTPS_KEY"):
            rel = _server_rel(values.get(name))
            if rel and os.path.isfile(os.path.join(config.DATA_DIR, rel)) and not _is_database(os.path.join(config.DATA_DIR, rel)):
                out[f"{SERVER}/{rel}"] = (os.path.join(config.DATA_DIR, rel), name == "HTTPS_KEY")
    return out


def _put_server_files(archive, manifest=None, state=None):
    """(#1177) Disaster recovery: the backup's server files put back where the data folder has none (one it has is
    kept), the key unsealed. {"restored", "kept", "failed"}: names in DATA_DIR. state (UNDER_WAY): each file, and each
    folder made for it, is noted there before it's written, so that putting the restore back takes them away."""
    from . import server_settings as ss
    out = {"restored": [], "kept": [], "failed": []}
    with tarfile.open(archive, "r:gz") as tar:
        wanted = {ss.FILE_NAME}   # only what a backup itself writes (_server_files): the settings file, and the
        unread = False
        try:                      # certificate and key its values name
            doc = json.load(tar.extractfile(f"{SERVER}/{ss.FILE_NAME}"))
        except (KeyError, OSError):
            doc = {}
        except (ValueError, RecursionError):   # no JSON, or nested too deep: not put in place, and said so
            doc, unread = {}, True
        for part in ("good", "pending"):
            values = ss.clean(doc.get(part) if isinstance(doc, dict) else None)
            wanted |= {r for r in (_server_rel(values.get(n)) for n in ("HTTPS_CERT", "HTTPS_KEY")) if r}
        for m in tar:
            rel = _server_rel(m.name[len(SERVER) + 1:]) if m.name.startswith(SERVER + "/") else None
            if not rel or rel not in wanted:
                continue
            target = os.path.join(config.DATA_DIR, *rel.split("/"))
            if os.path.lexists(target):
                out["kept"].append(rel)
                continue
            if unread and rel == ss.FILE_NAME:
                out.setdefault("unread", []).append(rel)
                continue
            try:
                with tar.extractfile(m) as src:
                    raw = src.read()
                if manifest is not None and hashlib.sha256(raw).hexdigest() != (manifest.get("files") or {}).get(m.name):
                    raise BackupError(CHANGED_WHILE_RESTORING.format(name=m.name))
                data = crypto.unseal(raw)
                if state is not None:
                    parts = rel.split("/")
                    new = [r for r in ("/".join(parts[:i]) for i in range(1, len(parts)))
                           if not os.path.lexists(os.path.join(config.DATA_DIR, r))]
                    _note(state, server=state.get("server", []) + new + [rel])
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                    f.write(data)
                out["restored"].append(rel)
            except (OSError, crypto.KeyError_, ValueError, BackupError) as e:   # (one that isn't as it was checked: not put back)
                log.warning("restore: %s couldn't be put back (%s)", rel, type(e).__name__)
                out["failed"].append(rel)
    return out


def _snapshot(copy):
    """A consistent copy of the live database at copy (SQLite's online backup, so the app keeps running): returns
    (its schema version, {table: rows})."""
    src, dst = _open(config.DB_PATH), _open(copy)
    try:
        src.backup(dst)
        return dst.execute("PRAGMA user_version").fetchone()[0], _tables(dst)
    finally:
        dst.close()
        src.close()


def _in_data(path):
    """A document's file as a name in the archive (profiles/... or build/...), or None: outside DATA_DIR (the record
    exports, which a backup doesn't take), or not a path at all."""
    if not isinstance(path, str) or not path:
        return None
    for base in {os.path.abspath(config.DATA_DIR), os.path.realpath(config.DATA_DIR)}:
        rel = os.path.relpath(os.path.abspath(path), base)
        parts = rel.replace(os.sep, "/").split("/")
        if parts[0] != ".." and not os.path.isabs(rel) and parts[0] in CONTENTS:
            return "/".join(parts)
    return None


def named_files(con):
    """{name in the archive: kind} of the files a database's rows name (#592): each journal photo's, each finished
    upload's (an import's files, and the documents stored in them), each document's under DATA_DIR, each insurance
    card's photo (#1137). A value this install's key doesn't open is passed over (a check says so apart). kind: "photo",
    "card", "upload" or "document"."""
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    out = {}
    if "journal_photos" in have:
        for pid, file in con.execute("SELECT profile_id, file FROM journal_photos"):
            out[f"profiles/{int(pid)}/journal/{file}"] = "photo"
    if "insurance_plans" in have:   # (#1137) each insurance card's photos
        for pid, front, back in con.execute("SELECT profile_id, front, back FROM insurance_plans"):
            for file in (front, back):
                if file:
                    out[f"profiles/{int(pid)}/insurance/{file}"] = "card"
    if "uploads" in have:
        for uid, pid, manifest in con.execute("SELECT id, profile_id, manifest FROM uploads WHERE state='ready'"):
            try:
                entries = json.loads(crypto.dec(manifest)) if manifest else []
            except (crypto.KeyError_, ValueError, TypeError, RecursionError):
                continue
            for e in entries if isinstance(entries, list) else ():
                if isinstance(e, dict) and isinstance(e.get("f"), str):
                    out[f"profiles/{int(pid)}/uploads/{int(uid)}/{e['f']}"] = "upload"
    if "documents" in have:
        for (path,) in con.execute("SELECT path FROM documents"):
            try:
                rel = _in_data(crypto.dec(path))
            except (crypto.KeyError_, ValueError, TypeError):
                continue
            if rel:
                out.setdefault(rel, "document")
    return out


def _missing(db_path, files):
    """The names named_files finds in the database at db_path that aren't among files: {name: kind}."""
    con = _open(db_path)
    try:
        return {n: k for n, k in named_files(con).items() if n not in files}
    finally:
        con.close()


_WATCH_FILE = re.compile(r"profiles/[0-9]+/watch/.+", re.S)   # a profile's watch data: no row names its files
_PASSES = (errno.ENOMEM, errno.EMFILE, errno.ENFILE)   # what says nothing of a file: the phone is out of memory or open files


def _held_whole(f):
    """What's in the open file f, read whole: a drive that fails part-way does so before any of it is in the archive."""
    with f:
        return io.BytesIO(f.read())


class _Hashed:
    """An open file as it's read from its start: h, the SHA-256 of what was read so far, and size, how much that is."""
    def __init__(self, f):
        self.f, self.h, self.size = f, hashlib.sha256(), 0

    def read(self, n=-1):
        piece = self.f.read(n)
        self.h.update(piece)
        self.size += len(piece)
        return piece


def _file_opens(f, reader):
    """Whether the open file f, at its start, is sealed and can be read to its end with this install's key, as phone_damage.file_opens
    says of one. It's read by reader (_Hashed), so its hash comes of the same reading; up to where it's damaged, if it is."""
    head = f.read(19)
    f.seek(0)
    try:
        if head[:4] == crypto.MAGIC:
            crypto.unseal(reader.read())
        elif head[:4] == crypto.STREAM and int.from_bytes(head[15:]) <= 16 * crypto.CHUNK:   # (more in a chunk than is ever written: damaged)
            for _ in crypto._stream_chunks(reader):
                pass
        else:
            return False
    except (crypto.KeyError_, ValueError):
        return False
    return True


def create(dest=None, keep=None, name=None, progress=None, lacks=None, unread=None):
    """Write a backup into dest (default BACKUP_DIR) and return its path; with keep, delete all but the newest
    keep backups there. name: the file's name (new_name()); progress(done, total): bytes archived so far;
    lacks: a dict given the files its database names that are gone from the data folder ({name: kind}); unread: one given
    those that are in the backup as they are, but are damaged, and the watch data's. Asked for, each file is opened as it's
    hashed, so none is read once more for it; and a file of watch data that can't be read at all, or a folder of it that can't be listed, is
    left out, in lacks, and stops nothing."""
    dest = dest or config.BACKUP_DIR
    os.makedirs(dest, exist_ok=True)
    if not os.path.isfile(config.DB_PATH):
        raise BackupError(f"There is no database at {config.DB_PATH} yet: nothing to back up.")
    name = name or new_name(dest)
    if not NAME.match(name):
        raise BackupError(f"{name} isn't a backup's name.")
    now = datetime.datetime.fromtimestamp(made_at(name))
    final = os.path.join(dest, name)
    part = final + ".part"
    hashes, counts, done, damaged, times = {}, {}, [0], set(), {}   # times: the build's files' modification times (#1104)
    watch = _watch_files()   # the receiver's data (#227); none without a receiver
    total = _size(config.DB_PATH) + sum(_size(p) for p in _data_files().values()) + sum(_size(p) for _, p in watch)

    def tick(n):   # n more bytes archived
        done[0] += n
        if progress:
            progress(done[0], max(total, done[0]))
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # health data: readable by the app's user only
    try:
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
            def add(name, data):
                hashes[name] = hashlib.sha256(data).hexdigest()
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = len(data), int(now.timestamp()), 0o600
                tar.addfile(info, io.BytesIO(data))
                tick(len(data))

            def add_file(name, f):
                """A file a piece at a time (an upload can be gigabytes): hashed, then archived from the same open
                file. Sanguity replaces files whole (os.replace), never in place, so both passes read the same bytes."""
                read = _Hashed(f)
                if unread is not None and not _file_opens(f, read):
                    damaged.add(name)
                while read.read(1 << 20):
                    pass
                f.seek(0)
                hashes[name], size = read.h.hexdigest(), read.size
                if name.startswith("build/"):
                    times[name] = os.fstat(f.fileno()).st_mtime_ns
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = size, int(now.timestamp()), 0o600
                tar.addfile(info, f)
                tick(size)

            # the database snapshot first, then the files as they are after it (#592): a row is committed after the
            # file it names is written, and a file removed after the row naming it is gone (journal photos, uploads,
            # an undone import's watch data), so each file the snapshot names is there when it's listed, unless it's
            # removed while the files are read. One that is, or a file the snapshot names that isn't there: the
            # snapshot is taken again, after that removal, and the files new since read too. The database goes in last.
            with tempfile.TemporaryDirectory(prefix=SNAPSHOT, dir=dest) as work:
                copy, archived, shut = os.path.join(work, "sanguity.db"), set(), set()
                for _ in range(SNAPSHOT_TRIES):
                    before = _data_files()
                    schema, counts = _snapshot(copy)   # counts: what a check of this backup expects to find (#200)
                    closed = None if unread is None else set()
                    listed = _data_files(shut=closed)
                    for rel in sorted(set(listed) - archived - shut):
                        try:
                            f = open(listed[rel], "rb")   # one open file: the hash is of exactly what goes in
                            if unread is not None and _WATCH_FILE.fullmatch(rel):
                                f = _held_whole(f)
                        except FileNotFoundError:
                            continue   # removed since the list was made: taken again below
                        except OSError as e:
                            if unread is None or not _WATCH_FILE.fullmatch(rel) or e.errno in _PASSES:
                                raise
                            shut.add(rel)
                            continue
                        with f:
                            add_file(rel, f)
                        archived.add(rel)
                    gone = (set(before) | set(listed)) - archived - shut
                    missing = _missing(copy, archived)
                    if not gone and not missing:
                        break
                if missing:   # still, after every try: missing from the live data too. Check a backup says so
                    if lacks is not None:
                        lacks.update(missing)
                    log.warning("backup %s: its database names %d file(s) that aren't in it", name, len(missing))
                shut |= closed or set()
                if shut and lacks is not None:
                    lacks.update(dict.fromkeys(sorted(shut), "watch"))
                if damaged:   # (only where they're asked for)
                    names = _missing(copy, ())
                    unread.update({n: names.get(n, "watch") for n in sorted(damaged) if n in names or _WATCH_FILE.fullmatch(n)})
                with open(copy, "rb") as f:
                    add("sanguity.db", f.read())
            for arc, (path, sealed) in _server_files().items():   # (#1177) small files, each read whole
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                except OSError as e:   # (one this user can't read: the backup goes ahead without it, said in the log)
                    log.warning("backup %s: %s left out (%s)", name, arc[len(SERVER) + 1:], type(e).__name__)
                    continue
                add(arc, crypto.seal(data) if sealed else data)
            slots = {}   # the receiver's data (#227): each database as it is on disk, sealed, then its uploads
            for arc, path in watch:
                slot = slots.setdefault(_watch_slot_of(arc), {"saved": None, "counts": None, "uploads": 0, "after": 0})
                try:
                    f = open(path, "rb")
                except FileNotFoundError:
                    continue   # an upload rewritten or removed since the list was made
                with f:
                    if arc.endswith("/watch.db"):
                        data = f.read()   # replaced whole by the receiver, so this is one consistent snapshot
                        add(arc, data)
                        try:
                            con = _open_watch_db(data)
                            try:
                                slot["counts"], slot["saved"] = _watch_counts(con)
                            finally:
                                con.close()
                        except (sqlite3.Error, crypto.KeyError_, ValueError):
                            pass   # archived all the same; a check says it can't be read
                    else:
                        add_file(arc, f)
                        slot["uploads"] += 1
                        if not slot["saved"] or _raw_stamp(arc) > slot["saved"]:
                            slot["after"] += 1   # came after the receiver's last save: folded in when it starts
            for slot in slots.values():
                slot["saved"] = _iso(slot["saved"])
                if slot["counts"] is not None:
                    slot["counts"] = _seal_counts(slot["counts"])   # (#935)
            manifest = {"format": FORMAT, "created": now.isoformat(timespec="seconds"),
                        "schema": schema, "files": hashes, "counts": _seal_counts(counts),
                        # without any, why: the receiver's folder not there to see, or nothing kept in it
                        **({"watch": slots} if slots else {"no_watch": _no_watch()}),
                        **({"times": times} if times else {})}
            manifest["seal"] = _seal_manifest(json.loads(json.dumps(manifest)))   # (as a reader gets it back)
            add("manifest.json", json.dumps(manifest, indent=1).encode())
            tar.close()   # (its end written first, so all of it is on disk before it's named a backup, #1523)
            crypto.replace_synced(raw, part, final)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.remove(part)
        raise
    if keep:
        prune(keep, dest, spare={*_held(), name})
    return final


def _held():
    """(#1598) The backups an update under way made first: never pruned (updater.held)."""
    from . import updater
    return updater.held()


def prune(keep, dest=None, spare=()):
    """Delete all but the newest keep backups in dest; returns the names removed. Only files named as Sanguity names
    its backups are counted or removed: anything else in the folder is left alone. spare: names never removed (#1598:
    the backup an update under way made first, and the one just made), counted all the same. One dated ahead of the clock
    is neither counted nor removed until its date comes (ahead)."""
    gone = []
    for old in [p for p in list_backups(dest) if not ahead(p)][:-keep] if keep and keep > 0 else ():
        if os.path.basename(old) in spare:
            continue
        with contextlib.suppress(FileNotFoundError):
            os.remove(old)
            gone.append(os.path.basename(old))
    return gone


def list_backups(dest=None):
    """Backups in dest, oldest first."""
    dest = dest or config.BACKUP_DIR
    return sorted(p for p in glob.glob(os.path.join(dest, "sanguity-backup-*.tar.gz")) if NAME.match(os.path.basename(p)))


def clean_leftovers(dest=None):
    """At start-up: what a stop in the middle of a backup or a check left in the backups folder (a .part archive,
    a database snapshot, a check's restored copy, an off-site run's working folder), and (#1473) what a restore stopped during its key check left in the
    data folder (the backup's database). An empty file with a backup's name too (#156: offsite.place() took the name,
    then was killed before its rename), which would count as a backup when old ones are deleted; only once it's
    TAKEN_FOR old, as recover-offsite, a process of its own, may be putting one in place just now. Only Sanguity's own
    names are touched, never through a link. Returns how many."""
    dest = dest or config.BACKUP_DIR
    n = 0
    for p in glob.glob(os.path.join(dest, "sanguity-backup-*.tar.gz.part")):
        if NAME.match(os.path.basename(p)[:-5]):
            with contextlib.suppress(FileNotFoundError):
                os.remove(p)
                n += 1
    for p in list_backups(dest):   # (no backup is empty)
        with contextlib.suppress(OSError):
            if (os.path.isfile(p) and not os.path.islink(p) and os.path.getsize(p) == 0
                    and time.time() - os.path.getmtime(p) > TAKEN_FOR):
                os.remove(p)
                n += 1
    for folder, prefix in ((dest, SNAPSHOT), (dest, CHECKING), (dest, OFFSITE_WORK), (config.DATA_DIR, KEY_CHECK)):
        for p in glob.glob(os.path.join(folder, prefix + "*")):
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p, ignore_errors=True)
                n += 1
    return n


# ---------------------------------------------------------------- checking and restoring

def _safe_name(name):
    parts = name.split("/")
    return (name and not name.startswith("/") and ".." not in parts and "" not in parts
            and (name in ("sanguity.db", "manifest.json") or parts[0] in CONTENTS + (WATCH, SERVER)))


ODD_MANIFEST = ("This backup's manifest isn't one Sanguity writes: the backup is damaged, or was changed after it was made. Don't "
                "restore it; restore another backup.")


class _reading:
    """The archive opened for reading, with progress(done, total) told how far through the file it is."""
    def __init__(self, archive, progress):
        self.f, self.total, self.progress = open(archive, "rb"), os.path.getsize(archive), progress

    def read(self, n=-1):
        piece = self.f.read(n)
        if self.progress:
            self.progress(self.f.tell(), self.total)
        return piece

    def __getattr__(self, name):   # seek, tell, close...: the file's own
        return getattr(self.f, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.f.close()


def _well_formed(manifest):
    """Whether what a manifest holds has the kinds of value Sanguity writes there (what is read of it later is taken on
    this): one without a seal can say anything. A part an older version didn't write may be missing."""
    def each(v, ok):
        return isinstance(v, dict) and all(map(ok, v.values()))
    whole = lambda v: type(v) is int and v >= 0
    slot = lambda v: (isinstance(v, dict) and all(whole(v.get(k, 0)) for k in ("uploads", "after"))
                      and isinstance(v.get("saved"), (str, type(None))) and isinstance(v.get("counts"), (dict, str, type(None))))
    return (each(manifest.get("files"), lambda v: isinstance(v, str)) and whole(manifest.get("schema"))
            and isinstance(manifest.get("created", ""), str) and manifest.get("no_watch") in (None, "none", "unseen") and isinstance(manifest.get("counts"), (dict, str, type(None)))
            and each(manifest.get("times", {}), whole) and each(manifest.get("watch", {}), slot))


def verify(archive, progress=None):
    """The archive's manifest, after checking that every file is there, unchanged, and nothing else is."""
    try:
        with _reading(archive, progress) as raw, tarfile.open(fileobj=raw, mode="r:gz") as tar:
            members = {m.name: m for m in tar.getmembers()}
            if "manifest.json" not in members:
                raise BackupError("This isn't a Sanguity backup: it has no manifest.json.")
            try:
                manifest = json.load(tar.extractfile(members["manifest.json"]))
            except RecursionError:   # (nested thousands deep)
                manifest = None
            if not isinstance(manifest, dict):
                raise BackupError(ODD_MANIFEST)
            if manifest.get("format") != FORMAT:
                raise BackupError(f"Backup format {manifest.get('format')} isn't one this version reads ({FORMAT}).")
            if not _well_formed(manifest):
                raise BackupError(ODD_MANIFEST)
            files = manifest["files"]
            for name, m in members.items():
                if not m.isfile() or not _safe_name(name):
                    raise BackupError(f"Unexpected entry in the backup: {name}")
                if name != "manifest.json" and name not in files:
                    raise BackupError(f"{name} is in the archive but not in its manifest.")
            for name, digest in files.items():
                if name not in members:
                    raise BackupError(f"{name} is missing from the backup.")
                h, src = hashlib.sha256(), tar.extractfile(members[name])
                while piece := src.read(1 << 20):
                    h.update(piece)
                if h.hexdigest() != digest:
                    raise BackupError(f"{name} doesn't match its checksum: the backup is damaged.")
            if "sanguity.db" not in files:
                raise BackupError("The backup has no database.")
            return manifest
    except (tarfile.TarError, OSError, EOFError, ValueError) as e:
        raise BackupError(f"Can't read {archive}: {e}") from None


def _opens(head, src):
    """Whether this install's key opens an encrypted file that starts with head (4 bytes; the rest in src): raises
    crypto.KeyError_ if not. Returns False for a file that isn't encrypted."""
    if head != crypto.STREAM and head != crypto.MAGIC:
        return False
    crypto.keyring.load()
    if head == crypto.STREAM:   # an upload's file: its first chunk is enough (and a byte of the next,
        rest = src.read(15)     # if there is one, so it isn't taken for the last)
        first = src.read(int.from_bytes(rest[11:15], "big") + 16 + 1)
        next(crypto._stream_chunks(io.BytesIO(head + rest + first)))
    else:
        crypto.unseal(head + src.read())
    return True


LACKS_KEY = ("This backup holds records encrypted with a key that isn't in the key file at {}, and the app wouldn't start on "
             "them. Put that key's line back in it, after the first, then try again.")
WOULD_LACK_KEY = ("This restore would put in place records encrypted with a key that isn't in the key file at {}, and the app "
                  "wouldn't start on them. Put that key's line back in it, after the first, then try again.")
KEY_GONE = (" If that key is gone for good, to restore all of a backup instead, its accounts and access too, move sanguity.db "
            "and any sanguity.db-wal and sanguity.db-shm out of the data folder first.")


def _refuse_lacking_key(con, heads, words=LACKS_KEY):
    """Refuse the database con and sealed files (heads: [(name, first 8 bytes)]) a start would stop on for a key the key
    file lacks (atrest.start_would_stop, the start's own rules). A key file that can't be read is for the other checks."""
    from . import atrest
    try:
        crypto.keyring.load()
    except crypto.KeyError_:
        return
    was, con.row_factory = con.row_factory, sqlite3.Row
    try:
        atrest.start_would_stop(con, heads)
    except SystemExit:
        raise BackupError(words.format(config.KEY_FILE)) from None
    finally:
        con.row_factory = was


def _sealed_heads(archive):
    """[(name, first 8 bytes)] of the archive's files a start looks at (atrest._files): profiles/ and build/."""
    out = []
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar:
            parts = m.name.split("/")
            if parts[0] in ("profiles", "build") and not m.name.endswith(".tmp") and m.isfile() \
                    and not any(p.startswith(".deleting-") for p in parts):
                out.append((m.name, tar.extractfile(m).read(8)))
    return out


def _check_key(archive):
    """Refuse a backup this install's key can't open, before anything is replaced: a sealed file in it, or, with none
    (typed-in records only, #1215), the pepper in its database."""
    def refuse(e):
        raise BackupError(f"This backup can't be read with this install's encryption key ({e}) It was "
                          f"made with a different key: put that key file at {config.KEY_FILE} "
                          "(or add its line to the key file), then restore again.") from None
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar.getmembers():
            if m.name in ("manifest.json", "sanguity.db"):
                continue
            src = tar.extractfile(m)
            try:
                if _opens(src.read(4), src):
                    return
            except crypto.KeyError_ as e:
                refuse(e)
        try:
            with tempfile.TemporaryDirectory(prefix=KEY_CHECK, dir=config.DATA_DIR) as tmp:
                path = os.path.join(tmp, "sanguity.db")
                _extract(tar, tar.getmember("sanguity.db"), path)
                try:
                    con = _open_backup(f"file:{path}?mode=ro", uri=True)
                except sqlite3.Error:
                    return   # not a database this can read: the restore's own checks say so
                try:
                    r = con.execute("SELECT v FROM meta WHERE k='pepper'").fetchone()
                    if r and r[0]:
                        crypto.dec(r[0])
                except crypto.KeyError_ as e:
                    refuse(e)
                except sqlite3.Error:
                    pass   # not a database this can read: the restore's own checks say so
                finally:
                    con.close()
        except OSError as e:
            raise BackupError(_unwritable(e)) from None


def foreign_objects(con, version):
    """Names of what the database has that a fresh one at that schema version lacks or has with other words: tables,
    indexes, triggers and views Sanguity doesn't make, triggers and views of its names whose text differs, and columns that
    fill themselves (a default, a computed column) in another way. Such an object would run or answer inside the restored
    data. SQLite's statistics tables (sqlite_stat1 and 4, left by ANALYZE) don't count. In phone mode what it lacks of a fresh
    one's is named too: a table, an index or a trigger."""
    fresh = sqlite3.connect(":memory:")
    try:
        for sql in dbm.SCHEMA[:version]:
            fresh.executescript(sql)
        known = {(t, n, _body(t, q)) for t, n, q in fresh.execute("SELECT type, name, sql FROM sqlite_master")}
        filled = _filled(fresh)
    finally:
        fresh.close()
    have = {(t, n, _body(t, q)) for t, n, q in con.execute("SELECT type, name, sql FROM sqlite_master")}
    out = {f"{t} {n}" for t, n, b in have - known if (t, n) not in (("table", "sqlite_stat1"), ("table", "sqlite_stat4"))}
    if config.PHONE:
        out |= {f"{t} {n}" for t, n, _ in known - have}
    return sorted(out | {f"column {t}.{c}" for t, c, *_ in _filled(con) - filled if f"table {t}" not in out})


def _filled(con):
    """The columns that fill themselves: {(table, column, its default as written or None, 0 or which kind of computed)}."""
    return {tuple(r) for r in con.execute("""SELECT m.name, x.name, x.dflt_value, x.hidden FROM sqlite_master m,
                                             pragma_table_xinfo(m.name) x WHERE m.type='table' AND (x.dflt_value IS NOT NULL OR x.hidden)""")}


# (phone mode) of a CREATE statement: a comment or space, or (kept) a text or name in quotes, a word or a sign, as SQLite tells them
# apart: a character that isn't ASCII is one of a word
_WORDS = re.compile(r"""--[^\n]*|/\*.*?(?:\*/|\Z)|[ \t\n\f\r]+|('(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|[\w$\x80-\U0010ffff]+|.)""", re.S | re.A)
LAYOUT_MOST = 1 << 16   # characters of a CREATE statement at most: the longest of the engine's own has some 2,000


def layout(sql):
    """What a CREATE statement makes, however it's written: its words, signs and texts without the comments and spaces, which SQLite
    keeps as they were typed. So a comment edited in a schema step refuses no backup made before that. Quotes stay, but for those
    round a table's or an index's name, which SQLite writes itself as it renames one: elsewhere they make a rule no more than a word."""
    out = []
    for w in filter(None, _WORDS.findall(sql or "")):
        if out and out[-1] in ("table", "index", "references", "on") and re.fullmatch(r'"\w+"', w):
            w = w[1:-1]
        out.append(w.lower() if w.isascii() and w[0] not in "'\"`[" else w)
    return " ".join(out)


def _body(kind, sql):
    """What a trigger or view does, spacing and quotes aside, so one of Sanguity's names with other words isn't Sanguity's;
    None for a table or index (an upgrade may write its words another way). In phone mode what each of them makes (layout), as one
    that drops or replaces rows, or isn't tied to its profile, would go on harming what's added after the restore."""
    if config.PHONE:
        return layout(sql) if len(sql or "") <= LAYOUT_MOST else ""
    return re.sub(r"""[\s"'`\[\]]+""", "", sql or "").lower() if kind in ("trigger", "view") else None


def _refuse_foreign(con, version):
    extra = foreign_objects(con, version)
    if extra:
        raise BackupError("The backup's database has something Sanguity never makes in it (" + ", ".join(extra[:5])
                          + ("" if len(extra) <= 5 else f", and {len(extra) - 5} more")
                          + "): it was changed after it was made. Don't restore it; restore another backup.")


_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")   # as the app names a file it stores: no folder in it
_SLOT = re.compile(r"[0-9]{0,19}")   # watch_keys._slot_for's


def misnamed(con):
    """What in the database names a stored file by something other than a file's name, in words: a journal photo, an insurance
    card's photo, an upload's file, the folder a phone's data comes in (a number, or "" for the receiver's own). Every row
    is asked whatever its state, as that can change; a value this install's key doesn't open is passed over, as
    named_files does."""
    from . import watch_keys
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    out = set()

    def rows(table, column, where="1"):   # none for a table an older version doesn't have
        return [r[0] for r in con.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL AND {where}")] if table in have else []

    def opened(what, values):
        for v in values:
            try:
                yield json.loads(crypto.dec(v))
            except (crypto.KeyError_, ValueError, TypeError):
                continue
            except RecursionError:   # nested far deeper than the app writes one
                out.add(what)

    def ask(what, names, form=_FILE_NAME):
        if not all(isinstance(n, str) and form.fullmatch(n) for n in names):
            out.add(what)
    was, con.text_factory = con.text_factory, lambda b: b.decode("utf-8", "surrogateescape")   # (else text that isn't UTF-8 raises)
    try:
        ask("a journal photo", rows("journal_photos", "file"))
        ask("an insurance card's photo", rows("insurance_plans", "front") + rows("insurance_plans", "back"))
        ask("an uploaded file", rows("upload_files", "file"))
        for entries in opened("an uploaded file", rows("uploads", "manifest")):
            ask("an uploaded file", [e["f"] for e in entries if isinstance(e, dict) and "f" in e] if isinstance(entries, list) else [])
        for v in opened("a phone's folder", rows("settings", "sealed", f"key='{watch_keys.KEY}'")):
            ask("a phone's folder", [v["slot"]] if isinstance(v, dict) and "slot" in v else [], _SLOT)
    finally:
        con.text_factory = was
    return sorted(out)


NOT_UTF8 = ("The backup's database isn't written in UTF-8, as Sanguity writes it: it was changed after it was made. Don't "
            "restore it; restore another backup.")
OTHER_ENCODING = ("Today's database is written in another encoding than Sanguity writes, so today's accounts and access can't be "
                  "kept from it. Nothing was changed. To restore all of a backup instead, its accounts and access too, move "
                  "sanguity.db and any sanguity.db-wal and sanguity.db-shm out of the data folder first.")


def _utf8(con):
    return con.execute("PRAGMA encoding").fetchone()[0] == "UTF-8"


MISNAMED = "The backup's database names a file in a way Sanguity never does ({}): it was changed after it was made."


def _refuse_misnamed(con):
    """Refuse a database with a name misnamed finds. The indexes of the tables it reads are made again first, so what's asked
    is what the tables hold; not every index, as one damaged elsewhere doesn't stop a restore."""
    try:
        for table in ("journal_photos", "insurance_plans", "upload_files", "uploads", "settings"):
            con.execute(f"REINDEX main.{table}")
        wrong = misnamed(con)
    except sqlite3.DatabaseError as e:
        if (getattr(e, "sqlite_errorcode", 0) or 0) & 0xff not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_CONSTRAINT):   # (no room, say)
            raise
        raise BackupError("The backup's database is damaged. Nothing was replaced. Restore another backup.") from None
    if wrong:
        raise BackupError(MISNAMED.format(", ".join(wrong)) + " Nothing was replaced. Don't restore it; restore another backup.")


CHANGED_WHILE_RESTORING = "{name} changed while the backup was being restored. Don't restore it; restore another backup."


def _extract(tar, m, target):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with tar.extractfile(m) as src, os.fdopen(fd, "wb") as out:
        shutil.copyfileobj(src, out)


def _extract_checked(tar, m, target, manifest):
    """The archive's file m written to target only when the manifest the checks were made on lists its name and its bytes
    match that checksum: the archive is read more than once, and what the checks read isn't taken on trust again. The
    bytes go to a fresh name beside target first and take the real one only when they match, so a refused file
    leaves nothing at target, and what was at target stays. Else BackupError."""
    want = (manifest.get("files") or {}).get(m.name)
    if want is None:
        raise BackupError(CHANGED_WHILE_RESTORING.format(name=m.name))
    tmp = os.path.join(os.path.dirname(target), f".checking-{secrets.token_hex(8)}.tmp")   # (short, as the file's own name may be as long as one can be; a backup leaves .tmp out)
    try:
        _extract(tar, m, tmp)
        if offsite.sha256_of(tmp) != want:
            raise BackupError(CHANGED_WHILE_RESTORING.format(name=m.name))
        os.replace(tmp, target)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def _other_slots(live, other):
    """(#1189) The receiver's slots today's database gives the profiles a restore found are another profile than the
    backup's with the same number (other: _ready's [[id, ...]]): what the receiver keeps there is today's profile's, which
    the backup's would read once it has a phone set up. Not a slot another of today's profiles reads too (as
    watch_keys.forget). [] when today's database can't be read."""
    from . import watch_keys
    ids = {int(r[0]) for r in other or ()}
    if not ids or not live:
        return []
    try:
        con = _open(f"file:{live}?mode=ro", uri=True)
    except sqlite3.Error:
        return []
    try:
        con.row_factory = sqlite3.Row
        theirs = {watch_keys._slot_for(con, pid) for pid in ids}
        shared = set()
        for r in con.execute("SELECT id, watch_file FROM profiles").fetchall():
            if r["id"] not in ids:
                shared.add(watch_keys._slot_for(con, r["id"]))
                shared |= {s for s in theirs if watch_keys._same(r["watch_file"], watch_keys.summary_path(s))}
        return _slot_order(theirs - shared)
    except (sqlite3.Error, ValueError):
        return []
    finally:
        con.close()


def _slot_order(slots):
    return sorted(slots, key=lambda s: (s != "", int(s) if s.isdigit() else 0))


def _hold_earlier_stage():
    """(#1189) An earlier restore's staging in the receiver's keys folder that the receiver hasn't taken yet, moved to
    restore.old/ while this restore runs: put back if it fails (_put_earlier_back), removed once it's done (this one
    replaces it, carrying over the slots it asked to set aside: _earlier_aside). One left there by a restore stopped
    part-way is the earlier one still. Returns its folder, or None."""
    stage = os.path.join(os.path.dirname(config.WATCH_KEYS), WATCH_STAGE)
    held = stage + ".old"
    if os.path.isdir(stage) and not os.path.islink(stage):
        if os.path.isdir(held) and not os.path.islink(held):
            shutil.rmtree(held)
        os.rename(stage, held)
    return held if os.path.isdir(held) and not os.path.islink(held) else None


def _earlier_aside(held):
    """The slots an earlier restore's staging (held) asks the receiver to set aside: [] for none, or one that can't be read.
    A full staging (a backup with receiver data) replaces them all as the receiver starts, and records them as "other"
    for a later restore that doesn't replace it all to carry over."""
    try:
        with open(os.path.join(held, "restore.json"), encoding="utf-8") as f:
            doc = json.load(f)
        slots = [s for k in ("aside", "other") if isinstance(doc.get(k), list) for s in doc[k]]
        return [s for s in slots if isinstance(s, str) and (s == "" or s.isdigit())]
    except (TypeError, OSError, ValueError, AttributeError):
        return []


def _put_earlier_back(held):
    if held:
        stage = held[:-len(".old")]
        with contextlib.suppress(OSError):
            if not os.path.lexists(stage):
                os.rename(held, stage)


def _stage_watch(archive, manifest, stamp, aside=()):
    """The receiver's data from a backup (#227), where the receiver takes it from when it starts: its keys folder's
    restore/ (written as restore.part/ first, renamed by restore() once the rest is restored), or, when that folder
    can't be written here, DATA_DIR/watch-restored-<time>/ for the operator to move in by hand (listed with what restores
    replaced, and deleted as they are, #603). An earlier restore's that the receiver hasn't taken yet is held aside by
    restore() first (_hold_earlier_stage) and goes once this one is done (this one replaces it). A backup with no receiver data leaves the receiver's
    as it is, but for the slots in aside (#1189, _other_slots): a restore.json alone asks the receiver to set those aside
    as it starts (watch/receiver.py apply_restore); where its keys folder can't be written, nothing is staged. Returns
    (folder, staged) or (None, False)."""
    keys = os.path.dirname(config.WATCH_KEYS)
    stage = os.path.join(keys, WATCH_STAGE)
    for old in (stage, stage + ".part"):
        if os.path.isdir(old) and not os.path.islink(old):
            shutil.rmtree(old)
    staged = os.path.isdir(keys) and os.access(keys, os.W_OK)
    if not any(n.startswith(WATCH + "/") for n in manifest.get("files") or {}):
        if not (aside and staged):
            return None, False
        os.makedirs(stage + ".part")
        try:
            with open(os.path.join(stage + ".part", "restore.json"), "w", encoding="utf-8") as f:   # slot names only
                json.dump({"backup": os.path.basename(archive), "created": manifest.get("created"), "aside": list(aside)}, f)
        except BaseException:
            shutil.rmtree(stage + ".part", ignore_errors=True)
            raise
        return stage + ".part", True
    where = stage + ".part" if staged else os.path.join(config.DATA_DIR, f"{WATCH_LEFT}{stamp}")
    while not staged and os.path.lexists(where):   # a second restore in the same second (REPLACED's -1)
        where += "-1"
    os.makedirs(where)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for m in tar:
                if m.name.startswith(WATCH + "/"):   # names the checked manifest lists: inside where
                    _extract_checked(tar, m, os.path.join(where, *m.name.split("/")[1:]), manifest)
        with open(os.path.join(where, "restore.json"), "w", encoding="utf-8") as f:   # names and times only
            json.dump({"backup": os.path.basename(archive), "created": manifest.get("created"),
                       "profiles": sorted(manifest.get("watch") or {}),
                       "other": list(aside)}, f)   # (#1189) carried over by a later restore (_earlier_aside)
    except BaseException:   # (#958) none of it left half-written
        shutil.rmtree(where, ignore_errors=True)
        raise
    return where, staged


# ---------------------------------------------------------------- today's access, kept by a restore (#917)
# The owner's decision: a restore brings back records only. Who may get in, and how, stays as it is now, taken from the
# database being replaced: accounts (their passwords, two-factor sign-in, recovery codes, known devices and failed
# sign-ins with them), passkeys, who may see each profile, share links, calendar feeds, each profile's phone upload
# secret, the install's two-factor rule, and the connected sources' sign-ins (the vendors' apps and each connection's
# tokens, _keep_sources). Everyone is signed out. Each profile's cycle tracking is today's too, on or off (#964, as the
# owner's decision extends: its settings row, none where today's database has none, a profile deleted since among
# them), and the cycle records the backup holds aren't brought back where today's choice doesn't keep them (_cycle_gone).
# ACCESS_TABLES: tables taken whole from today's database, for the profiles the backup has that are today's too (a row's
# profile_id; the same id and uid, #1189: _same_profiles) and the accounts kept (user_id). A new table of access state (who may get in, or how) belongs here; a new column of users
# (as totp_fails, #928) is today's with the rest of the row (_merge). labmaps, a profile's own lab-name matches since
# #927, are records: what an import of the profile chose, forgotten with its Undo, so the backup's.
ACCESS_TABLES = ("devices", "recovery_codes", "passkeys", "signin_failures", "memberships", "share_links", "calendar_feeds",
                 "oidc_identities",   # (#1109) the identities linked at the sign-in provider, as passkeys are
                 # (#1130) who is told what, where, as calendar feeds are; and what was already sent, so none is again
                 "notify_topics", "notify_optins", "notify_sent",
                 "latest_seen",   # (#1259) what each person has seen on Latest: theirs, not the backup's (latest_seen.py)
                 "news_seen")   # (#1670) what each person has seen of What's new: theirs, not the backup's (whats_new.py)
# (#1189) records a trigger deletes with an access row: {trigger: (its table, the access table, the columns that
# match them)}. Today's access replaces the backup's by deleting its rows and copying today's, which would fire it for
# every one; so they're set aside first and put back where the access still is (_keep_access), gone only with access
# ended since, as the trigger means. visit_prep_items_unshared (version 67, PREP-1): a person's private visit prep items
# go with their membership (version 68 moved the visit summary's questions drafts in among them: an older backup is
# upgraded before its access is set aside); its access column is memberships.user_id. A column given as (its own name,
# the access table's) matches by both. A new trigger on an ACCESS_TABLES table belongs here (tests/test_backups.py checks).
WITH_ACCESS_TRIGGERS = {"visit_prep_items_unshared": ("visit_prep_items", "memberships", ("profile_id", ("private_to", "user_id")))}
PULLED = ("cursor", "pending_cursor", "first_job", "last_sync", "report", "attach_bytes")   # a connection's place in what
# it pulled, which goes with the records: the backup's, so it pulls again what came since
CYCLE = "_cycle"   # a profile's cycle tracking (cycle_tracking.KEY, #964)
ACCESS_SETTINGS = ("_watch.receiver", CYCLE)   # a profile's phone upload secret (watch_keys.KEY), its cycle tracking
ACCESS_META = ("require_2fa", "setup_code",   # the install's two-factor rule; first-time setup's code, while there's no account
               "oidc", "oidc.secret",   # (#1109) the sign-in provider and its client secret: how people get in
               "oidc.secret_env",   # (#1553) the issuer the environment's client secret was first sent to
               "oidc.auth_time")   # (#1187) whether that provider says when it signed its person in, with it
# (#1005, as #917 keeps today's access) the install's own settings are today's too: every value saved for the whole
# install (settings.INSTALL_ROWS: General's, the sync defaults, any install setting the registry gets later, whatever
# its key) and the backup schedule and how many it keeps (backup_jobs.schedule, kept in meta). Disaster recovery (no
# database of this install's to keep them from) takes the backup's, and the restore names them (_install_settings).
# (#156) So are off-site copies' (offsite.py): today's target (its settings, above), its sign-in, the recovery phrase, the
# older keys copies still need, the SFTP server's pinned key and this install's id, and today's OFFSITE_TABLES: they
# describe the target as it is now. Kept, an older backup never takes the server back to an older phrase than the one
# the key envelope at the target is under, nor forgets a key a copy there needs.
INSTALL_META = ("backup.schedule", "backup.keep",
                "notify.token", "notify.token_env",   # (#1130) the notification server's token, with notify.url (a setting)
                "outside.proxy_password",   # (#1177) the outbound proxy's password, with the proxy (server-settings.json)
                "outside.proxy_password_env",   # (#1553) the proxy the environment's password was first sent to
                offsite.ENV_META,   # the key envelopes still at the storage: today's, as what is there now
                offsite.LOCK_META,   # (#156, off-site 4) the longest lock a copy there was sent under: today's, as the copies
                *offsite.SEALED_META, offsite.UID_META)   # (#156) its sign-in, phrase, older keys, host key; its id
OFFSITE_TABLES = ("offsite_copies", "offsite_runs")   # (#156) what was sent and asked: the target as it is now
RETIRED = "watch_legacy_retired"   # the install's one phone secret, retired for good (watch_keys): kept retired either way
UPDATE_META = ("update.freeze", "update.dismissed")   # (#1598) an update's freeze and the went-back notice dismissed: today's, as its runs are


def _pepper(con, schema):
    """A database's pepper, opened (security.py): None if it has none, False if it can't be read. It's made once per
    install and never changed, so two databases with the same one are the same install's."""
    try:
        r = con.execute(f"SELECT v FROM {schema}.meta WHERE k='pepper'").fetchone()
        return crypto.dec(r[0]) if r and r[0] else None
    except (sqlite3.Error, crypto.KeyError_, ValueError, TypeError):
        return False


def _columns(con, schema, table):
    return [r[1] for r in con.execute(f'PRAGMA {schema}.table_info("{table}")')]


def _copy(con, table, where="", columns=None):
    """Today's rows of a table (now.<table>) into the restored database's, the columns both have."""
    have = set(_columns(con, "now", table))
    cols = ", ".join(f'"{c}"' for c in (columns or _columns(con, "main", table)) if c in have)
    if cols:
        con.execute(f'INSERT INTO main."{table}"({cols}) SELECT {cols} FROM now."{table}"{where}')


def _merge(con, table, key, now_tables):
    """A table as it is now, its rows matched by id and key (an id given again before schema version 39 is another
    row): gone since, deleted, as they were (what points at them set to nothing or deleted, as the schema says);
    there both, today's values; new since, added."""
    if table not in now_tables:
        con.execute(f'DELETE FROM main."{table}"')
        return
    con.execute(f'DELETE FROM main."{table}" WHERE NOT EXISTS(SELECT 1 FROM now."{table}" n '
                f'WHERE n.id = "{table}".id AND n."{key}" = "{table}"."{key}")')
    cols = [c for c in _columns(con, "main", table) if c != "id" and c in set(_columns(con, "now", table))]
    if cols:
        con.execute(f'UPDATE main."{table}" SET ' + ", ".join(
            f'"{c}" = (SELECT n."{c}" FROM now."{table}" n WHERE n.id = "{table}".id)' for c in cols))
    _copy(con, table, f' WHERE id NOT IN (SELECT id FROM main."{table}")')


KEPT = "temp.kept_profiles"   # (#1189) the profiles today's access is kept for: _same_profiles
IN_KEPT = f" WHERE profile_id IN (SELECT id FROM {KEPT})"


def _same_profiles(con, now_tables):
    """(#1189) The profiles the backup has that are today's too: the same id AND the same identity (profiles.uid,
    schema version 59; 'p<id>.<created>' for one made before, worked out the same for a database of today's still
    without the column). Only these get today's access (memberships, links, feeds, notifications, phone secret,
    cycle tracking, connections): a profile with the same number that is another person's (made on another copy of
    this install, or a number given again before version 39) gets nobody's, and the restore names both. Kept in
    KEPT for the rest of the restore's transaction."""
    con.execute(f"DROP TABLE IF EXISTS {KEPT}")
    con.execute(f"CREATE TEMP TABLE {KEPT.split('.')[1]}(id INTEGER PRIMARY KEY)")
    if "profiles" in now_tables:
        theirs = identity(_columns(con, "now", "profiles"), "n.")
        con.execute(f"INSERT INTO {KEPT}(id) SELECT p.id FROM main.profiles p JOIN now.profiles n ON n.id = p.id "
                    f"AND {theirs} = p.uid")


def identity(columns, alias=""):
    """(#1189) A profile's identity in SQL, given its table's columns: profiles.uid, or 'p<id>.<created>' for a database
    from before the column (schema version 59), as its migration gave every profile then. Also cycle_tracking's, for
    the database a restore set aside (#1591)."""
    return f"{alias}uid" if "uid" in columns else f"'p' || {alias}id || '.' || {alias}created"


def _keep_sources(con, now_tables):
    """Connected sources: the vendors' apps (smart_clients, with their client secrets) as they are now, and each
    connection's sign-in. One in both takes today's tokens, state and choices, and keeps the backup's PULLED (the
    records it brought are the backup's, so it pulls again what came since); one today's database hasn't (its profile
    deleted since) is disconnected, its tokens gone, as one disconnected since is; one connected since is added with
    nothing pulled, so it pulls from the start (its first pull, with a review). Returns [(profile, connection)] of
    the disconnected ones, whose store of what they read (sync.store_path) goes, as Disconnect's does."""
    _merge(con, "smart_clients", "issuer", now_tables)
    if "connections" in now_tables:
        have = set(_columns(con, "now", "connections"))
        cols = [c for c in _columns(con, "main", "connections") if c not in ("id", "profile_id") + PULLED and c in have]
        same = ("SELECT 1 FROM now.connections n WHERE n.id = connections.id AND n.profile_id = connections.profile_id "
                f"AND connections.profile_id IN (SELECT id FROM {KEPT})")
        con.execute("UPDATE main.connections SET " + ", ".join(
            f'"{c}" = (SELECT n."{c}" FROM now.connections n WHERE n.id = connections.id)' for c in cols) + f" WHERE EXISTS({same})")
        con.execute(f"""UPDATE main.connections SET state='disconnected', secret=NULL, patient=NULL, expires=NULL, next_sync=NULL,
                        pending_cursor=NULL, disconnected=COALESCE(disconnected, ?) WHERE NOT EXISTS({same})""", (dbm.now(),))
        new = ",".join(str(int(r[0])) for r in con.execute(
            "SELECT id FROM now.connections WHERE id NOT IN (SELECT id FROM main.connections) "
            f"AND profile_id IN (SELECT id FROM {KEPT})"))
        if new:
            _copy(con, "connections", f" WHERE id IN ({new})", [c for c in _columns(con, "main", "connections") if c not in PULLED])
            con.execute(f"UPDATE main.connections SET next_sync=? WHERE state='active' AND id IN ({new})", (dbm.now(),))
    else:
        con.execute("UPDATE main.connections SET state='disconnected', secret=NULL, patient=NULL, expires=NULL, "
                    "next_sync=NULL, pending_cursor=NULL, disconnected=COALESCE(disconnected, ?)", (dbm.now(),))
    return [tuple(r) for r in con.execute("SELECT profile_id, id FROM main.connections WHERE state='disconnected'")]


def _cycle_of(sealed):
    """A cycle tracking settings row's value (cycle_tracking.setting's), None where it can't be read."""
    try:
        v = json.loads(crypto.dec(sealed)) if sealed else {}
    except (ValueError, TypeError, crypto.KeyError_, RecursionError):
        return None
    return v if isinstance(v, dict) else None


def _cycle_gone(con, now_tables):
    """(#964) The profiles whose cycle records the backup holds and today's choice doesn't keep: on in the backup, and
    off today (or no row: off, its deletion done, #935; or the profile deleted since), or a deletion asked for since
    (today's latest isn't the backup's). restore() deletes them as turning tracking off does (cycle_tracking.
    drop_imported: an uploaded export's, every upload's); the watch receiver deletes its copy when it starts, as for
    any profile with tracking off, or a deletion it hasn't done. One whose setting can't be read, today's or the backup's,
    is among them unless today's plainly keeps them: restore() leaves its records until today's can be read."""
    rows = lambda schema, where="": {r[0]: _cycle_of(r[1]) for r in con.execute(   # noqa: E731
        f"SELECT profile_id, sealed FROM {schema}.settings WHERE key=? AND user_id IS NULL AND profile_id IS NOT NULL{where}", (CYCLE,))}
    # (#1189) today's choice is only for the same profile: another person's with the same number is as one deleted since
    then, now = rows("main"), rows("now", f" AND profile_id IN (SELECT id FROM {KEPT})") if "settings" in now_tables else {}

    def kept(v, n):
        return n is not None and n.get("on") and n.get("purge") in (None, (v or {}).get("purge"))
    return sorted(p for p, v in then.items() if (v is None or v.get("on")) and not kept(v, now.get(p, {})))


def _keep_access(con, now_tables):
    """Inside the restore's transaction, the restored database (main) given today's access (now): see above. Returns
    (_keep_sources' connections whose stores go, _cycle_gone's profiles)."""
    # accounts by id and name: gone since, they go, as a removed account does (its records kept, nameless); there both,
    # as they are now; made since, added
    _merge(con, "users", "username", now_tables)
    _same_profiles(con, now_tables)   # (#1189) today's access is only for the same profiles, not the same numbers
    stores = _keep_sources(con, now_tables)
    # (#964) the profiles whose cycle records the backup holds and today's tracking doesn't keep: noted, sealed, for
    # cycle_tracking.restored to delete once the files are back (or at the next start, a stop between)
    from .cycle_tracking import RESTORED
    cycle = _cycle_gone(con, now_tables)
    con.execute("DELETE FROM main.meta WHERE k=?", (RESTORED,))
    if cycle:
        con.execute("INSERT INTO main.meta(k, v) VALUES(?, ?)", (RESTORED, crypto.enc(json.dumps(cycle))))
    profiles = IN_KEPT   # a profile made since isn't in the backup, nor is another person's with the same number (#1189)
    for rows, _, _ in WITH_ACCESS_TRIGGERS.values():   # (#1189) set aside from the triggers the swap fires
        con.execute(f'DROP TABLE IF EXISTS temp."aside_{rows}"')
        con.execute(f'CREATE TEMP TABLE "aside_{rows}" AS SELECT * FROM main."{rows}"')
    for t in ACCESS_TABLES:
        con.execute(f'DELETE FROM main."{t}"')
        if t in now_tables:
            _copy(con, t, profiles if "profile_id" in _columns(con, "main", t) else "")
    for rows, access, cols in WITH_ACCESS_TRIGGERS.values():   # put back where the access still is
        match = " AND ".join(f'a."{a}" = s."{r}"' for r, a in ((c, c) if isinstance(c, str) else c for c in cols))
        con.execute(f'INSERT OR IGNORE INTO main."{rows}" SELECT * FROM temp."aside_{rows}" s '
                    f'WHERE EXISTS(SELECT 1 FROM main."{access}" a WHERE {match})')
        con.execute(f'DROP TABLE temp."aside_{rows}"')
    keys = ", ".join("'" + k.replace("'", "''") + "'" for k in ACCESS_SETTINGS)   # (constants, above)
    con.execute(f"DELETE FROM main.settings WHERE key IN ({keys}) AND user_id IS NULL")
    if "settings" in now_tables:   # (its id left out: the restored database's own rows have theirs)
        _copy(con, "settings", f"{profiles} AND key IN ({keys}) AND user_id IS NULL",
              [c for c in _columns(con, "main", "settings") if c != "id"])
    from .settings import INSTALL_ROWS   # (#1005) the install's own settings: today's, every one
    con.execute(f"DELETE FROM main.settings WHERE {INSTALL_ROWS}")
    if "settings" in now_tables:
        _copy(con, "settings", f" WHERE {INSTALL_ROWS}", [c for c in _columns(con, "main", "settings") if c != "id"])
    for k in ACCESS_META + INSTALL_META + UPDATE_META + ((RETIRED,) if con.execute("SELECT 1 FROM now.meta WHERE k=?", (RETIRED,)).fetchone() else ()):
        con.execute("DELETE FROM main.meta WHERE k=?", (k,))
        con.execute("INSERT INTO main.meta(k, v) SELECT k, v FROM now.meta WHERE k=?", (k,))
    for t in OFFSITE_TABLES:   # (#156) today's: what was sent to the target, and asked of it (users merged above)
        con.execute(f'DELETE FROM main."{t}"')
        if t in now_tables:
            _copy(con, t)
    # (#1522) today's activity entries since the backup's last one: who changed access since and when (the access they
    # left is kept), and what was seen. An account's and the same profiles' only; the actor's account where it's one of
    # today's (main's accounts are, by now), else none: the entry keeps the name
    if "activity" in now_tables:
        have = set(_columns(con, "now", "activity"))
        cols = [c for c in _columns(con, "main", "activity") if c in have]
        picks = ", ".join("CASE WHEN actor_id IN (SELECT id FROM main.users) THEN actor_id END" if c == "actor_id"
                          else f'"{c}"' for c in cols)
        names = ", ".join(f'"{c}"' for c in cols)
        con.execute(f"INSERT INTO main.activity({names}) SELECT {picks} FROM now.activity "
                    "WHERE id > (SELECT IFNULL(MAX(id), 0) FROM main.activity) "
                    f"AND (profile_id IS NULL OR profile_id IN (SELECT id FROM {KEPT})) ORDER BY id")
    # (#1598) the install's update history is today's whole (§5.11), the backup's rows replaced; its asker's account
    # where it's one of today's, else none (the name is kept)
    if "update_runs" in now_tables:
        have = set(_columns(con, "now", "update_runs"))
        cols = [c for c in _columns(con, "main", "update_runs") if c in have]
        picks = ", ".join("CASE WHEN created_by IN (SELECT id FROM main.users) THEN created_by END" if c == "created_by"
                          else f'"{c}"' for c in cols)
        con.execute("DELETE FROM main.update_runs")
        con.execute(f"INSERT INTO main.update_runs({', '.join(chr(34) + c + chr(34) for c in cols)}) "
                    f"SELECT {picks} FROM now.update_runs ORDER BY id")
    # ids never given again (#588): each count past the highest today's database gave, for records too
    tables = {r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
    seqs = con.execute("SELECT name, seq FROM now.sqlite_sequence").fetchall() if "sqlite_sequence" in now_tables else []
    for name, seq in seqs:
        if name in tables and not con.execute("UPDATE main.sqlite_sequence SET seq=MAX(seq, ?) WHERE name=?", (seq, name)).rowcount:
            con.execute("INSERT INTO main.sqlite_sequence(name, seq) VALUES(?, ?)", (name, seq))
    return stores, cycle


def _install_settings(con):
    """(#1005) The install settings the database being restored (main) has saved, by their names on the Settings page
    (a key no longer in the registry by its key), and its backup schedule where it has one: what disaster recovery
    takes from the backup. (#156) With them off-site copies' sign-in, older keys and SFTP server's key, by name (never
    a value); never its id (and its id and recovery phrase: _ready)."""
    from . import backup_jobs, settings
    out = [settings.SETTINGS[k].label if k in settings.SETTINGS else k
           for (k,) in con.execute(f"SELECT key FROM main.settings WHERE {settings.INSTALL_ROWS} ORDER BY id")]
    meta = dict(con.execute(f"SELECT k, v FROM main.meta WHERE k IN ({', '.join('?' * len(INSTALL_META))})", INSTALL_META))
    if meta.get("outside.proxy_password"):
        out.append("the outbound proxy's password")
    for k, what in ((offsite.SECRET_META, "the off-site storage's sign-in"), (offsite.KEYS_META, "the older keys off-site copies need"),
                    (offsite.HOSTKEY_META, "the off-site SFTP server's key")):   # (#156; its id and phrase: _ready)
        if meta.get(k):
            out.append(what)
    if meta.keys() - {"outside.proxy_password", "outside.proxy_password_env"} - {k for k in meta if k.startswith("offsite.")}:
        sched, keep = meta.get("backup.schedule"), meta.get("backup.keep")
        out.append(f"the backup schedule ({sched if sched in backup_jobs.SCHEDULES else 'off'}, keeping "
                   f"{keep if keep and keep.isdigit() else backup_jobs.KEEP_DEFAULT})")
    return out


def _judge_today(con, now_path):
    """What a restore makes of today's database at now_path (None: there's none), for the backup's database open as
    con's main: (why, its tables, whether it's left attached as now). why is None for this install's, readable (its
    access is kept: attached), "none" for none, "unreadable" for one that can't be read or holds no tables (damaged,
    #958: why many restores are made; as if there were none, the backup's kept) and "other" for another install's (its
    pepper isn't the backup's, or it lacks users and meta: attached). _ready's, and restore --rollback's guard's
    (#1598), so both say the same of it."""
    if not now_path:
        return "none", set(), False
    now_tables, attached = set(), False
    try:
        con.execute("ATTACH DATABASE ? AS now", (now_path,))
        attached = True
        con.execute(f"PRAGMA now.{CACHE}")
        if con.execute("PRAGMA now.quick_check").fetchone()[0] == "ok":
            now_tables = {r[0] for r in con.execute("SELECT name FROM now.sqlite_master WHERE type='table'")}
    except sqlite3.DatabaseError as e:
        if "text encoding" in str(e):   # readable, and not to be taken for damaged
            raise BackupError(OTHER_ENCODING) from None
        now_tables = set()
    if not now_tables:
        if attached:
            with contextlib.suppress(sqlite3.Error):
                con.execute("DETACH DATABASE now")
        return "unreadable", set(), False
    pepper = _pepper(con, "main")
    why = None if {"users", "meta"} <= now_tables and pepper is not False and _pepper(con, "now") == pepper else "other"
    return why, now_tables, True


def _own_watch_file(pid, path, slot):
    """Whether a profile's watch_file is the receiver's summary, in its own receiver slot (its number's, or the one its
    phone secret names: slot) or in its own folder."""
    from . import profiles as prof, watch_keys
    mine = [config.WATCH_FILE] + [watch_keys.summary_path(s) for s in {str(pid), slot}
                                  if isinstance(s, str) and (s == "" or s.isdigit())]
    return isinstance(path, str) and "\0" not in path and (
        any(watch_keys._same(path, p) for p in mine) or os.path.isabs(path) and prof._inside(path, prof.profile_dir(pid)))


def _drop_watch_files(con, now_tables, kept):
    """The restored profiles' watch_file (what the app reads as their phone and watch data) taken out where it isn't the
    receiver's, the profile's own or what this install had set for it before: [[id, name]] of those. The receiver's
    summary another of today's profiles reads is that one's. kept: today's access is (KEPT names the same profiles)."""
    from . import watch_keys
    today = {}
    if "profiles" in now_tables and "watch_file" in _columns(con, "now", "profiles"):
        today = dict(con.execute("SELECT id, watch_file FROM now.profiles WHERE watch_file IS NOT NULL"))
    same = {r[0] for r in con.execute(f"SELECT id FROM {KEPT}")} if kept else set(today)
    out = []
    for pid, name, path in con.execute("SELECT id, name, watch_file FROM main.profiles WHERE watch_file IS NOT NULL "
                                       "ORDER BY id").fetchall():
        if pid in same and today.get(pid) == path:
            continue
        r = con.execute("SELECT sealed FROM main.settings WHERE key=? AND profile_id=? AND user_id IS NULL",
                        (watch_keys.KEY, pid)).fetchone()
        held = _cycle_of(r[0]) if r else None
        anothers = any(other != pid and isinstance(path, str) and watch_keys._same(p, path) for other, p in today.items())
        if anothers or not _own_watch_file(pid, path, (held or {}).get("slot")):
            con.execute("UPDATE main.profiles SET watch_file=NULL WHERE id=?", (pid,))
            out.append([pid, name])
    return out


UNLOADED_MOST = 5   # folders named at most


def unloaded_words(found, names=True):
    """What a restore and a check say of documents in folders this install hasn't loaded (profiles.unloaded_documents).
    names=False leaves the folders out: what is stored holds none of their names."""
    n, folders = found
    named = [("".join(c if c.isprintable() else "?" for c in f))[:200] for f in folders[:UNLOADED_MOST]]
    more = f", and {len(folders) - UNLOADED_MOST} more" if len(folders) > UNLOADED_MOST else ""
    shown = f": {', '.join(named)}{more}"
    return (f"{n} of the backup's documents {'is in a folder' if n == 1 else 'are in folders'} this install hasn't loaded, so "
            f"{'it doesn' if n == 1 else 'they don'}'t open here{shown if names else ''}. "
            "The files themselves aren't touched.")


def _unloaded(con, outside):
    """profiles.unloaded_documents of the database con, against this install's list (_todays_outside); None where there are
    none, on a phone, or where con has no such table."""
    from . import profiles as prof
    if config.PHONE or not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'").fetchone():
        return None
    found = prof.unloaded_documents(con, frozenset(map(tuple, outside)))
    return found if found[0] else None


def _todays_outside(live):
    """This install's list of documents' files outside the places they're kept (profiles.OUTSIDE), from today's
    database at live; [] with none, or one that can't be read."""
    from . import profiles as prof
    if not live or not os.path.isfile(live):
        return []
    try:
        con = _open(live)
        try:
            con.row_factory = sqlite3.Row
            listed = prof.outside_documents(con)
            return prof.outside_of(con) if listed is None else sorted(map(list, listed))
        finally:
            con.close()
    except sqlite3.Error:
        return []


def _todays_kept(live):
    """{meta key: value} of today's database at live that a restore carries over: the list's set-aside values
    (profiles.ASIDE), after them the list itself where it can't be read, in whose place the restore writes a new one."""
    from . import profiles as prof
    if not live or not os.path.isfile(live):
        return {}
    try:
        con = _open(live)
        try:
            con.row_factory = sqlite3.Row
            v, kept = dbm.meta_get(con, prof.OUTSIDE), dbm.meta_get(con, prof.ASIDE)
            if v is not None and not prof._readable(v):
                kept = json.dumps(prof._set_aside(con) + [v])
        finally:
            con.close()
    except sqlite3.Error:
        return {}
    return {} if kept is None else {prof.ASIDE: kept}


def todays_unreadable(archive, manifest):
    """Before a restore's yes: whether the restore of the backup at archive (manifest: verify's) would bring the backup's
    accounts and access because today's database can't be read (_judge_today). False too where the restore itself says
    what stops it."""
    state = _under_way()
    live = os.path.join(config.DATA_DIR, "sanguity.db")
    if state and not state.get("done"):   # stopped part-way: today's is what is put back first
        aside = os.path.join(config.DATA_DIR, state["aside"], "sanguity.db")
        live = aside if os.path.isfile(aside) else live
    try:
        with tempfile.TemporaryDirectory(prefix=KEY_CHECK, dir=config.DATA_DIR) as tmp, tarfile.open(archive, "r:gz") as tar:
            path = os.path.join(tmp, "sanguity.db")
            _extract_checked(tar, tar.getmember("sanguity.db"), path, manifest)
            con = _open_backup(path, isolation_level=None)
            try:
                if not _utf8(con) or _pepper(con, "main") is False:
                    return False
                why = _judge_today(con, live if os.path.isfile(live) else None)[0]
            finally:
                con.close()
    except (OSError, sqlite3.Error, tarfile.TarError):
        return False
    return why == "unreadable"


def stuck_run(name):
    """Before going back's yes: when the newest update run that ended as stuck with the backup name ended (epoch; 0 where
    it isn't recorded), from today's database; None with none, or a database that can't be read."""
    state = _under_way()
    live = os.path.join(config.DATA_DIR, "sanguity.db")
    if state and not state.get("done"):   # stopped part-way: today's is what is put back first
        aside = os.path.join(config.DATA_DIR, state["aside"], "sanguity.db")
        live = aside if os.path.isfile(aside) else live
    if not os.path.isfile(live):
        return None
    try:
        # not mode=ro: closing that would leave -wal and -shm files in a stopped restore's folder
        con = _open(pathlib.Path(os.path.abspath(live)).as_uri() + "?mode=rw", uri=True)
        try:
            r = con.execute("SELECT state, finished FROM update_runs WHERE backup=? ORDER BY id DESC LIMIT 1", (name,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return (r[1] or 0) if r and r[0] == "stuck" else None


def _ready(path, now_path, outside=(), kept=None):
    """Make the backup's database at path (brought up to date already) the one to restore: today's access kept from the
    database at now_path, or, with none there (disaster recovery), one that can't be read (damaged, #958) or one of
    another install (its pepper isn't the backup's, so its accounts aren't this backup's), the backup's as it is;
    everyone signed out either way. Returns what happened, for the restore to say: {"kept", "why" (None, "none",
    "unreadable" or "other"), "sessions" (ended), "back" ([[id,
    name]]: profiles the backup has that today's database hasn't, deleted since, back with nobody's access), "gone" (
    [[id, name]]: profiles made since, not in the backup), "other" ([[id, the backup's name, today's name]]: #1189, a
    number both have for different profiles, by profiles.uid: the backup's back with nobody's access, today's
    records aside, its access given to nobody), "stores" ([[profile, connection]]: disconnected sources whose
    store of what they read the restore removes once it has put the files back), "cycle" ([profile]: those whose cycle
    records the backup holds and today's tracking doesn't keep, #964, deleted once the files are back), "settings"
    ([names]: the install settings taken from the backup, where today's weren't kept, #1005), "offsite_phrase" (True:
    the backup had an off-site recovery phrase, which wasn't brought back, #156), "watch_removed" ([[id, name]]:
    profiles whose watch_file was taken out, _drop_watch_files; none on a phone, which checks its own, phone_backup)}."""
    out = {"kept": False, "why": "none", "sessions": 0, "back": [], "gone": [], "other": [], "stores": [], "cycle": [],
           "settings": [], "offsite_phrase": False, "watch_removed": []}
    con = _open(path, isolation_level=None)
    try:
        con.execute("PRAGMA foreign_keys=ON")
        out["why"], now_tables, attached = _judge_today(con, now_path)
        before = set(map(tuple, con.execute("PRAGMA main.foreign_key_check")))   # (one an old backup has already)
        con.execute("BEGIN IMMEDIATE")
        try:
            if out["why"] is None:
                stores, out["cycle"] = _keep_access(con, now_tables)
                out["stores"] = [list(x) for x in stores]
                out["kept"] = True
                if "profiles" in now_tables:   # (#1189) by identity: KEPT, the same profiles; a number in both is "other"
                    out["back"] = [list(r) for r in con.execute(
                        "SELECT id, name FROM main.profiles WHERE id NOT IN (SELECT id FROM now.profiles) ORDER BY id")]
                    out["gone"] = [list(r) for r in con.execute(
                        "SELECT id, name FROM now.profiles WHERE id NOT IN (SELECT id FROM main.profiles) ORDER BY id")]
                    out["other"] = [list(r) for r in con.execute(
                        f"SELECT p.id, p.name, n.name FROM main.profiles p JOIN now.profiles n ON n.id = p.id "
                        f"WHERE p.id NOT IN (SELECT id FROM {KEPT}) ORDER BY p.id")]
            else:   # (#1005) the install's settings are the backup's: named
                out["settings"] = _install_settings(con)
                # (#156) but not its off-site id or recovery phrase: this install is another writer to the key envelope
                # (the writer lease tells a recovered install from the old server), and never puts it under a phrase
                # older than the one it's under
                con.execute("DELETE FROM main.meta WHERE k=?", (offsite.UID_META,))
                out["offsite_phrase"] = con.execute("DELETE FROM main.meta WHERE k=?", (offsite.RECOVERY_META,)).rowcount > 0
            if not config.PHONE:
                out["watch_removed"] = _drop_watch_files(con, now_tables, out["why"] is None)
            con.execute(f"DROP TABLE IF EXISTS {KEPT}")
            for t in ("sqlite_stat1", "sqlite_stat4"):   # loaded by every connection, and Sanguity makes neither
                con.execute(f"DROP TABLE IF EXISTS main.{t}")
            if not config.PHONE:   # (a phone loads no folder, and has no list)
                from .profiles import ASIDE, OUTSIDE   # this install's own, never the backup's
                con.execute("DELETE FROM main.meta WHERE k IN (?, ?)", (OUTSIDE, ASIDE))
                rows = {OUTSIDE: crypto.enc(json.dumps(list(outside))), **(kept or {})}
                con.executemany("INSERT INTO main.meta(k, v) VALUES(?, ?)", rows.items())
            from .ready import ROW   # not ready for 0.5.0 until a start has done the backup's own repairs
            con.execute("DELETE FROM main.meta WHERE k=?", (ROW,))
            out["sessions"] = con.execute("DELETE FROM main.sessions").rowcount   # everyone signs in again
            broken = sorted(set(map(tuple, con.execute("PRAGMA main.foreign_key_check"))) - before)
            if broken:
                raise BackupError(f"Keeping today's access would leave rows pointing at nothing ({broken[:3]}): nothing was "
                                  "replaced.")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        if attached:
            con.execute("DETACH DATABASE now")
        con.execute("PRAGMA journal_mode=DELETE")   # one file, moved into place whole; the app makes it WAL again
    finally:
        con.close()
    return out


# ---- a restore under way, on disk: one stopped at any moment is seen, and can be finished or gone back from
UNDER_WAY = "restore-under-way.json"   # in DATA_DIR, from before a restore's first move until it's finished: {"backup",
# "aside" (its before-restore folder's name), "existed" (what was there to move), "moved" (what is moved), "putting" (one
# being moved back), "watch" (phone data left in DATA_DIR for this restore), "staged" (the receiver's data is being handed
# over), "server" (the server's own files written where there were none, and the folders made for them), "done" (all in place: only this file is left to remove)}. File and folder names only


def _under_way():
    """What UNDER_WAY says, None without it; {} when it can't be read as one."""
    try:
        with open(os.path.join(config.DATA_DIR, UNDER_WAY), encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}
    ok = (isinstance(doc, dict) and isinstance(doc.get("aside"), str) and REPLACED.fullmatch(doc["aside"])
          and all(isinstance(doc.get(k), list) and set(map(str, doc[k])) <= set(REPLACES) for k in ("existed", "moved")))
    return doc if ok else {}


def _note(state, **now):
    """UNDER_WAY written anew with now changed, on disk before anything goes on."""
    state.update(now)
    path = os.path.join(config.DATA_DIR, UNDER_WAY)
    f = os.fdopen(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8")
    with f:
        json.dump(state, f)
        crypto.replace_synced(f, path + ".tmp", path)


def _over():
    """No restore is under way any more: UNDER_WAY goes, once what was moved and written is on disk."""
    path = os.path.join(config.DATA_DIR, UNDER_WAY)
    if hasattr(os, "sync"):
        os.sync()
    for p in (path + ".tmp", path):
        with contextlib.suppress(FileNotFoundError):
            os.remove(p)
    crypto._sync_folder(path)


def _finished(state):
    """The last of a restore that is all in place: an earlier restore's data for the receiver, which it replaced, goes,
    then UNDER_WAY."""
    if not state.get("done"):
        if hasattr(os, "sync"):   # the backup's files on disk before anything says they are
            os.sync()
        _note(state, done=True)
    held = os.path.join(os.path.dirname(config.WATCH_KEYS), WATCH_STAGE + ".old")
    if os.path.isdir(held) and not os.path.islink(held):
        shutil.rmtree(held, ignore_errors=True)
    _over()


def unfinished():
    """What UNDER_WAY says of a restore that was stopped before it finished ({} when it can't be read), or None. One
    that had only its last tidying left is tidied; one whose folder is gone, with a database in place (put back whole,
    or by hand as a failed restore says), is over."""
    state = _under_way()
    if not state:
        return state
    if state.get("done"):
        _finished(state)
        return None
    if not os.path.isdir(os.path.join(config.DATA_DIR, state["aside"])) and (
            "sanguity.db" not in state["existed"] or os.path.isfile(os.path.join(config.DATA_DIR, "sanguity.db"))):
        _over()
        return None
    return state


def todays_database():
    """Whether there is a database here a restore would replace: with one stopped part-way, whether it began with one."""
    state = _under_way()
    if state and not state.get("done"):
        return "sanguity.db" in state["existed"] and any(os.path.isfile(os.path.join(config.DATA_DIR, d, "sanguity.db"))
                                                          for d in (state["aside"], ""))
    return os.path.isfile(os.path.join(config.DATA_DIR, "sanguity.db"))


NO_COMPOSE = "On Unraid or TrueNAS: stop the app, then run it as Backup and restore in the README shows."
HOW_TO_RUN = "With Docker Compose: docker compose run --rm --no-deps app python -m server.manage restore ... " + NO_COMPOSE


def unfinished_words(state):
    """What happened to a restore stopped before it finished, and how to finish it or go back."""
    path = os.path.join(config.DATA_DIR, UNDER_WAY)
    if not state:
        return (f"{path} says a restore was under way here, but it can't be read, so nothing starts on this data. If "
                "Sanguity has worked since that restore, today's data is in the data folder: delete only that file. If the restore "
                "was cut off, with the app stopped, first move out of the data folder "
                f"({config.DATA_DIR}), to a folder of their own, only those of sanguity.db*, profiles, build and languages that are "
                "in the newest before-restore folder there too (delete nothing), move back what is in that folder, then delete "
                "that file.")
    aside = os.path.join(config.DATA_DIR, state["aside"])
    said = f"A restore of {state.get('backup') or 'a backup'} is under way here, or was stopped before it finished"
    if not os.path.isdir(aside):
        return (f"{said}, and {aside}, where it moved the data that was here, isn't there any more. Nothing starts on what is "
                "left. Put that folder back if you have it, or restore a backup: python -m server.manage restore ARCHIVE. " + HOW_TO_RUN)
    was = (f"The data from before it is kept in {aside}, and nothing deletes it" if state["existed"] else
           "There was no data here before it")
    return (f"{said}, so the data folder may hold only part of the data, and nothing starts on it. {was}. If that restore "
            "still runs, wait for it. Otherwise, with the app stopped, either run the restore again (it first puts back what "
            "was here, then restores), or go back to how it was before: python -m server.manage restore --put-back. "
            + HOW_TO_RUN)


def refuse_unfinished():
    """At start-up, and before a command that reads or writes the data: SystemExit in words while a restore isn't
    finished. A start would find no database and begin as a new install, or go on with part of the data."""
    state = unfinished()
    if state is not None:
        raise SystemExit(unfinished_words(state))


def _gone(p):
    if os.path.isdir(p) and not os.path.islink(p):
        shutil.rmtree(p)
    elif os.path.lexists(p):
        os.remove(p)


def _bare(p):
    """Whether p is a folder with no file anywhere in it. OSError when that can't be seen."""
    def told(e):
        raise e
    return (os.path.isdir(p) and not os.path.islink(p)
            and not any(files or any(os.path.islink(os.path.join(top, d)) for d in dirs) for top, dirs, files in os.walk(p, onerror=told)))


WAL_FILES = ("sanguity.db-wal", "sanguity.db-shm")


def _todays_wal(n, existed, moved):
    """Whether n is a write-ahead file beside today's database while that one is still in its place: a command beside the
    app may have it open, so it stays."""
    return n in WAL_FILES and "sanguity.db" in existed and "sanguity.db" not in moved


def put_back(state):
    """A restore stopped before it finished (state: unfinished()) undone: what it wrote goes, and what it moved aside is
    moved back, a name at a time, so a stop in here too is taken up again. Raises BackupError, saying where everything
    is, when it can't be."""
    if not state or not os.path.isdir(os.path.join(config.DATA_DIR, state["aside"])):
        raise BackupError(unfinished_words(state))
    aside = os.path.join(config.DATA_DIR, state["aside"])
    both = lambda n: (os.path.join(config.DATA_DIR, n), os.path.join(aside, n))
    # A name in both places though its move aside wasn't noted, or it was being moved back. A move that can't rename copies,
    # then deletes: stopped between the two, neither is known to be whole. Only a live one with no file in it (setup makes
    # an empty build/ again) can go: the one aside is whole then, whichever way it got there.
    try:
        split = [n for n in state["existed"] if (n not in state["moved"] or n == state.get("putting"))
                 and all(map(os.path.lexists, both(n))) and not _bare(both(n)[0])]
    except OSError as e:
        raise BackupError(_unwritable(e)) from None
    if split:
        raise BackupError(f"The restore was stopped while {', '.join(split)} was being moved, so part of it may be in "
                          f"{config.DATA_DIR} and part in {aside}. Neither was touched. Compare the two, keep the whole one in "
                          f"the data folder, remove the other from {aside}, then run this again.")
    try:
        for n in REPLACES:
            live, kept = both(n)
            if n not in state["existed"]:
                if not _todays_wal(n, state["existed"], state["moved"]):
                    _gone(live)   # the restore's
            elif os.path.lexists(kept):
                _gone(live)
                _note(state, putting=n)
                shutil.move(kept, live)
        # the receiver's data this restore staged goes, and an earlier restore's it hasn't taken yet is there again
        stage = os.path.join(os.path.dirname(config.WATCH_KEYS), WATCH_STAGE)
        if state.get("staged"):
            if not os.path.lexists(stage + ".part"):
                _gone(stage)
            if hasattr(os, "sync"):
                os.sync()
            # before an earlier restore's takes its place: run again, this wouldn't take that one for this restore's
            _note(state, staged=False)
        _gone(stage + ".part")
        left = state.get("watch")
        if isinstance(left, str) and left.startswith(WATCH_LEFT) and REPLACED.fullmatch(left):
            _gone(os.path.join(config.DATA_DIR, left))
        server = state.get("server")
        for rel in reversed(server) if isinstance(server, list) else ():   # a folder's files before the folder
            if _server_rel(rel) != rel:
                continue
            p = os.path.join(config.DATA_DIR, rel)
            if os.path.isdir(p) and not os.path.islink(p):
                with contextlib.suppress(OSError):   # only an empty one goes
                    os.rmdir(p)
            else:
                _gone(p)
        if os.path.isdir(stage + ".old") and not os.path.islink(stage + ".old"):
            _put_earlier_back(stage + ".old")
        for p in (os.path.join(aside, ".restoring.db"), *glob.glob(os.path.join(glob.escape(aside), ".checking-*.tmp"))):
            _gone(p)
        if hasattr(os, "sync"):
            os.sync()
    except OSError as e:
        raise BackupError(f"The data from before the restore couldn't all be put back ({e.strerror or type(e).__name__}). What "
                          f"isn't back is still in {aside}, and nothing deletes it. Put right what the error says (free some "
                          "space if the disk is full), then run this again.") from e
    with contextlib.suppress(OSError):
        os.rmdir(aside)   # empty now
    _over()


def put_back_unfinished():
    """restore --put-back: today's data back as it was before a restore that was stopped. Returns False with none."""
    if _app_is_running():
        raise BackupError(RUNNING)
    state = unfinished()
    if state is None:
        return False
    with app_running_lock():
        put_back(state)
    return True


RUNNING = ("The app is running, or another restore is. Stop it first (docker compose stop app, or stop the app in TrueNAS), "
           "then restore with: docker compose run --rm --no-deps app python -m server.manage restore ... " + NO_COMPOSE)
REPLACES = ("sanguity.db", "sanguity.db-wal", "sanguity.db-shm", *CONTENTS)   # what a restore moves aside, by name


def _put_back(aside, moved, existed, moving, step, e, state):
    """(#1055) A restore failed between moving today's files aside and putting the backup's database in place: remove
    what it wrote in their place, move today's back, and say what happened and where today's files are. Only what the
    restore wrote is removed: a name today's data still has there (not moved aside yet) is today's and stays. One being
    moved as it failed (`moving`) may be in both places (a move to another disk copies, then deletes): neither is
    touched, and the message says where each is. state (UNDER_WAY) goes once all is back, and stays while it isn't."""
    why = f"{type(e).__name__}: {e.strerror}" if isinstance(e, OSError) and e.strerror else type(e).__name__
    split = moving and os.path.lexists(os.path.join(aside, moving)) and os.path.lexists(os.path.join(config.DATA_DIR, moving))
    try:
        for n in REPLACES:   # the backup's: what took the place of a name moved aside, or a name today's data didn't have
            if n == moving or (n not in moved and n in existed) or _todays_wal(n, existed, moved):
                continue
            p = os.path.join(config.DATA_DIR, n)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            elif os.path.lexists(p):
                os.remove(p)
        for n in moved:
            with contextlib.suppress(OSError):   # (a full disk: going back matters more than saying how far it is)
                _note(state, putting=n)
            shutil.move(os.path.join(aside, n), os.path.join(config.DATA_DIR, n))
        if moving and not split and os.path.lexists(os.path.join(aside, moving)):   # moved whole after all
            shutil.move(os.path.join(aside, moving), os.path.join(config.DATA_DIR, moving))
    except OSError as again:
        log.error("restore: today's data couldn't be put back from %s (%s)", aside, type(again).__name__)
        back = [n for n in moved if os.path.lexists(os.path.join(aside, n))]   # today's, still in the folder aside
        keep = (f" Today's {moving} is still in the data folder, whole or part: don't replace it with the part of it "
                f"in {aside}; compare the two and keep the whole one." if split else "")
        return (f"The restore failed while {step} ({why}), and today's data couldn't all be put back "
                f"({type(again).__name__}): {', '.join(back) or 'nothing'} of it is in {aside}. Before starting the app, "
                f"move {', '.join(back) or 'nothing'} from there back into the data folder (replacing any there), then "
                f"delete the folder.{keep}")
    with contextlib.suppress(OSError):
        os.remove(os.path.join(aside, ".restoring.db"))
    if split:   # today's `moving` may be part in each place: nothing of it removed, and the person told where
        with contextlib.suppress(OSError):   # (the rest is back)
            _over()
        log.error("restore: today's %s was being moved to %s when it failed; both copies kept", moving, aside)
        return (f"The restore failed while {step} ({why}). Today's data was put back, except {moving}, which was being "
                f"moved aside to {aside} when it failed: part of it may be in each place, and neither was removed. Before "
                f"starting the app, check {os.path.join(config.DATA_DIR, moving)} against {os.path.join(aside, moving)}, "
                "keep the whole one in the data folder, then delete the folder.")
    with contextlib.suppress(OSError):
        os.rmdir(aside)   # empty now
    with contextlib.suppress(OSError):
        _over()
    return (f"The restore failed while {step} ({why}). Nothing was changed: today's data, moved aside to {aside}, was "
            "put back where it was. Free some space if the disk is full, then restore again.")


def _unwritable(e):
    """(#1104) A restore stopped before anything changed, because the data folder can't be written, in words."""
    return (f"The data folder {config.DATA_DIR} can't be written by this user ({e.strerror or e}): nothing was changed. "
            "Restore as the user the app runs as (docker compose run --rm --no-deps app python -m server.manage restore "
            "... does), or give that user the folder, then restore again.")


NOT_FOR_ROLLBACK = ("This backup wasn't made by a one-click update that's still under way, so --rollback won't restore "
                    "it: restore it without --rollback.")
NOT_UNDER_WAY_TODAY = ("Today's database doesn't have the update this backup was made for under way, nor as its newest "
                       "update, stuck (it ended, or isn't there, or names another backup), so --rollback won't restore it: "
                       "restore it without --rollback, which keeps today's accounts and access.")
NO_DATABASE_TODAY = ("Today's database here can't be read as this install's (it's missing, damaged, empty or another "
                     "install's), so --rollback can't tell whether the update this backup was made for is under way, and "
                     "won't restore it: restore it without --rollback, which puts all of this backup in place, its "
                     "accounts and access too, as disaster recovery does.")


def _rollback_run(path, name, live):
    """(#1598) restore --rollback's guard: the run whose backup this is, still open in the backup's own database
    (updater.named wrote it there before the copy) and (review I2) in today's database at live (only read), naming the
    same backup; else BackupError: it isn't a general restore without the merge. The backup's own database names its
    run open in every backup an update made, so only today's says the update is still under way. (Updater 4, C1)
    Today's may also have it ended stuck, as its newest run: the way back by hand a stuck run's words give, after an
    app started on the new version read stuck and ended the run (today's data still moved aside, today's activity
    carried). Today's is judged as
    a restore without --rollback judges it (_judge_today): one that's none, damaged, empty or another install's says
    nothing, and is refused with words naming that restore as disaster recovery (NO_DATABASE_TODAY); this install's,
    without the run under way, with words naming it as keeping today's accounts and access (NOT_UNDER_WAY_TODAY)."""
    from .updater import OPEN
    states = ", ".join("?" * len(OPEN))
    con = _open(path)
    try:
        r = con.execute(f"SELECT run FROM update_runs WHERE backup=? AND state IN ({states})", (name, *OPEN)).fetchone()
    except sqlite3.Error:
        r = None
    finally:
        con.close()
    if not r:
        raise BackupError(NOT_FOR_ROLLBACK)
    # (re-review N3) judged as a restore without --rollback judges it (_judge_today), so the words say what that does
    con = _open(path, isolation_level=None)
    try:
        why, _, _ = _judge_today(con, live if os.path.isfile(live) else None)
        if why is not None:
            raise BackupError(NO_DATABASE_TODAY)
        try:
            today = con.execute(f"SELECT 1 FROM now.update_runs WHERE run=? AND backup=? AND (state IN ({states}) OR "
                                "(state='stuck' AND id=(SELECT MAX(id) FROM now.update_runs)))",
                                (r[0], name, *OPEN)).fetchone()
        except sqlite3.Error:   # (this install's, readable, without the table: the update isn't under way there)
            today = None
        with contextlib.suppress(sqlite3.Error):
            con.execute("DETACH DATABASE now")
    finally:
        con.close()
    if not today:
        raise BackupError(NOT_UNDER_WAY_TODAY)
    return r[0]


def _carry_activity(path, live):
    """(#1598) restore --rollback: today's activity entries since the backup's last one (views and exports during the
    freeze, share links opened, what the newer version logged before it was rolled back) into the backup's database at
    path, as a restore that keeps today's access keeps them (#1522): an account's and the backup's profiles' only, the
    actor's account where it's one of the backup's, else none (the entry keeps the name). Best-effort: 0 when today's
    database can't be read; returns how many."""
    if not live or not os.path.isfile(live):
        return 0
    con = _open(path, isolation_level=None)
    try:
        con.execute("ATTACH DATABASE ? AS now", (live,))   # (only read: it's moved aside next)
        con.execute(f"PRAGMA now.{CACHE}")
        have = set(_columns(con, "now", "activity"))
        cols = [c for c in _columns(con, "main", "activity") if c in have]
        if "id" not in cols:
            return 0
        picks = ", ".join("CASE WHEN actor_id IN (SELECT id FROM main.users) THEN actor_id END" if c == "actor_id"
                          else f'"{c}"' for c in cols)
        names = ", ".join(f'"{c}"' for c in cols)
        con.execute("BEGIN IMMEDIATE")
        try:
            n = con.execute(f"INSERT INTO main.activity({names}) SELECT {picks} FROM now.activity "
                            "WHERE id > (SELECT IFNULL(MAX(id), 0) FROM main.activity) "
                            "AND (profile_id IS NULL OR profile_id IN (SELECT id FROM main.profiles)) ORDER BY id").rowcount
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        return max(n, 0)
    except sqlite3.Error:
        log.warning("restore --rollback: today's activity couldn't be kept")
        return 0
    finally:
        con.close()


def restore(archive, rollback=False, unsealed=False):
    """Replace DATA_DIR's records (its database, profiles and build) with the archive's, keeping today's access (#917:
    _ready), and hand the receiver its data (#227). The backup's database is made ready first, in the folder what it
    replaces is moved to, so a failure there replaces nothing. Returns (manifest, where the old data went: None when
    there was none, a disaster recovery, and no folder is left, #1104);
    manifest["access"] is what _ready says; manifest["watch_restored"] is {"folder", "staged"} when the backup has the
    receiver's data (staged: in the receiver's keys/restore/, which it moves in when it next starts).

    rollback (#1598, restore --rollback): the backup a one-click update made just before it, put back as it was: only
    one whose own database names it as the backup of a run that today's database still has under way (_rollback_run,
    read before anything is moved), else BackupError. All of it is the backup's, as in disaster recovery (today's database, from the newer version, isn't
    merged from: the freeze kept anything from changing since the backup), but today's activity entries since
    (_carry_activity: manifest["access"]["carried"]); today's data moved aside as always; manifest["rollback"]: the run.

    The manifest's seal (seal_state) is checked first: a changed backup is refused. One with no seal is refused with
    Unsealed unless unsealed is True (the typed yes, or --unsealed), and a rollback takes none at all: the update's own
    backup is made by a version that seals. manifest["unsealed"] says it had none."""
    try:
        running = _app_is_running()   # (opens app.lock in DATA_DIR to write)
    except OSError as e:
        raise BackupError(_unwritable(e)) from None
    if running:
        raise BackupError(RUNNING)
    with contextlib.ExitStack() as held:
        try:
            held.enter_context(app_running_lock())   # (a second restore meanwhile is refused: it would take this one for stopped)
        except OSError as e:
            raise BackupError(_unwritable(e)) from None
        return _restore(archive, rollback, unsealed)


def _restore(archive, rollback, unsealed):
    manifest = verify(archive)
    if manifest.get("schema", 0) > len(dbm.SCHEMA):
        raise BackupError("This backup was made by a newer version of Sanguity. Update first, then restore.")
    manifest["unsealed"] = not seal_state(manifest)
    if manifest["unsealed"] and rollback:
        raise Unsealed(unsealed_words(manifest) + " Going back from an update takes only a sealed backup. If you made this one "
                       "yourself and kept it safe, restore it by hand instead (restore NAME, without --rollback).")
    if manifest["unsealed"] and not unsealed:
        raise Unsealed(unsealed_words(manifest) + " Restore it only if you made it yourself and kept it safe.")
    _check_key(archive)
    if (state := unfinished()) is not None:   # an earlier restore, stopped: today's data back first, then this one
        if state and not os.path.isdir(os.path.join(config.DATA_DIR, state["aside"])):
            _over()   # (nothing to put back: that folder was removed)
        else:
            put_back(state)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    aside = os.path.join(config.DATA_DIR, f"before-restore-{stamp}")
    while os.path.lexists(aside):   # a second restore in the same second (REPLACED's -1)
        aside += "-1"
    try:
        os.makedirs(aside)
    except OSError as e:
        raise BackupError(_unwritable(e)) from None
    live, ready = os.path.join(config.DATA_DIR, "sanguity.db"), os.path.join(aside, ".restoring.db")
    earlier = watch = None
    # (#1055) for the guarded step below; (#1089) set here, so nothing runs between the two guards
    moved, step, moving = [], "moving today's data aside", None
    state = None   # what UNDER_WAY says, from before the first move
    try:   # the backup's database, brought up to date and given today's access, before anything is replaced
        with tarfile.open(archive, "r:gz") as tar:
            _extract_checked(tar, tar.getmember("sanguity.db"), ready, manifest)
        try:
            con = _open_backup(ready, isolation_level=None)
        except sqlite3.DatabaseError as e:
            if e.sqlite_errorcode in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
                raise BackupError("The backup's database can't be read: nothing was changed. Don't restore it; restore another "
                                  "backup.") from None
            raise
        try:
            have = con.execute("PRAGMA user_version").fetchone()[0]
            if not _utf8(con):
                raise BackupError(NOT_UTF8)
            if have != manifest["schema"] and have <= len(dbm.SCHEMA):   # (a newer one is refused as such, below)
                raise BackupError("The backup's database isn't the version its manifest says: nothing was changed. Don't restore "
                                  "it; restore another backup.")
            dbm.upgrade(con)   # an older backup's schema
        except sqlite3.DatabaseError as e:
            if e.sqlite_errorcode in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
                raise BackupError("The backup's database can't be read: nothing was changed. Don't restore it; restore another "
                                  "backup.") from None
            raise
        except SystemExit as e:   # one a newer Sanguity migrated: refused in words, without stopping the app running this
            raise BackupError(str(e.code)) from None
        else:
            _refuse_foreign(con, len(dbm.SCHEMA))
            _refuse_misnamed(con)
        finally:
            con.close()
        run = _rollback_run(ready, os.path.basename(archive), live) if rollback else None   # (#1598) before anything is moved
        outside = _todays_outside(live)
        manifest["access"] = _ready(ready, None if rollback else (live if os.path.isfile(live) else None), outside,
                                    _todays_kept(live))
        con = _open(ready)
        try:
            manifest["access"]["unloaded"] = _unloaded(con, outside)
        finally:
            con.close()
        if rollback:
            manifest["access"]["carried"] = _carry_activity(ready, live)
        con = _open(ready)   # the keys are asked of what will be put in place, today's access in it
        try:
            _refuse_lacking_key(con, _sealed_heads(archive), WOULD_LACK_KEY + (KEY_GONE if os.path.isfile(live) else ""))
        finally:
            con.close()
        # the receiver's data, once the restore will go ahead (#958): a restore that fails before leaves none of it
        others = _other_slots(None if rollback else (live if os.path.isfile(live) else None), manifest["access"].get("other"))
        earlier = _hold_earlier_stage()
        if earlier:   # (#1189) the slots an earlier restore asked the receiver to set aside, not taken yet: still asked
            others = _slot_order(set(others) | set(_earlier_aside(earlier)))
        watch, staged = _stage_watch(archive, manifest, stamp, aside=others)
        existed = [n for n in REPLACES if os.path.lexists(os.path.join(config.DATA_DIR, n))]   # today's, as the move starts
        state = {"backup": os.path.basename(archive), "aside": os.path.basename(aside), "existed": existed, "moved": []}
        _note(state, watch=os.path.basename(watch) if watch and not staged else None)   # before the first move
    except BaseException as e:
        if watch:   # (#1089) the receiver's data staged for this restore, as below
            shutil.rmtree(watch, ignore_errors=True)
        shutil.rmtree(aside, ignore_errors=True)
        _put_earlier_back(earlier)
        if state:
            _over()
        if isinstance(e, OSError) or getattr(e, "sqlite_errorcode", 0) & 0xff in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR):
            raise BackupError(f"The restore couldn't be started ({getattr(e, 'strerror', None) or e}): nothing was changed. Free "
                              "some space if the disk is full, then restore again.") from e
        raise
    # (#1055) today's files moved aside, the backup's extracted and its database put in place: one guarded step. On any
    # failure (the disk filling while profiles/ is extracted, say) what was extracted goes and today's files are put back
    try:
        for n in existed:
            moving = n
            shutil.move(os.path.join(config.DATA_DIR, n), os.path.join(aside, n))
            moved.append(n)
            _note(state, moved=moved)
        moving = None
        step = "writing the backup's files"
        times = manifest.get("times") or {}   # (#1104) the build's files' own times; none in a backup made before
        with tarfile.open(archive, "r:gz") as tar:
            for m in tar.getmembers():
                if m.name in ("manifest.json", "sanguity.db") or m.name.startswith((WATCH + "/", SERVER + "/")):
                    continue
                step = f"writing the backup's {m.name.split('/')[0]}/"
                target = os.path.join(config.DATA_DIR, *m.name.split("/"))
                _extract_checked(tar, m, target, manifest)
                if isinstance(times.get(m.name), int):
                    os.utime(target, ns=(times[m.name], times[m.name]))
        step = "putting the backup's database in place"
        os.replace(ready, live)
    except BaseException as e:
        if watch:   # the receiver's data staged for this restore (#958): none of it is left for a restore that didn't happen
            shutil.rmtree(watch, ignore_errors=True)
        _put_earlier_back(earlier)   # (#1189) an earlier restore's, still for the receiver
        said = _put_back(aside, moved, existed, moving, step, e, state)
        if not isinstance(e, Exception):   # stopped (Ctrl-C): put back, and stopped as asked
            raise
        raise BackupError(said) from e
    try:
        watch = _finish(archive, manifest, state, watch, staged)
    except (OSError, sqlite3.Error) as e:
        why = getattr(e, "strerror", None) or getattr(e, "sqlite_errorname", None) or type(e).__name__
        raise BackupError(f"The backup's data was put in place, but the restore couldn't be finished ({why}). "
                          + unfinished_words(state)) from e
    if watch:
        manifest["watch_restored"] = {"folder": watch, "staged": staged}
    if others and not any(n.startswith(WATCH + "/") for n in manifest.get("files") or {}):   # (#1189) slots only
        manifest["watch_aside"] = {"slots": others, "staged": staged}
        manifest.pop("watch_restored", None)
    if not any(names for _, _, names in os.walk(aside)):   # (#1104) nothing was replaced (disaster recovery): no folder
        shutil.rmtree(aside, ignore_errors=True)
        aside = None
    # (#1522) the restore in Install activity, last: a failure to write it (said, as an error) leaves nothing undone
    from . import activity
    db = dbm.connect()
    try:
        activity.log(db, "backup.restore", actor=activity.COMMAND_LINE,
                     detail={"name": os.path.basename(archive), "kept": manifest["access"]["kept"],
                             **({"rollback": run} if run else {})})
    finally:
        db.close()
    manifest["rollback"] = run
    return manifest, aside


def _finish(archive, manifest, state, watch, staged):
    """What is left of a restore once the backup's database is in place, up to handing the receiver its data, and the end
    of UNDER_WAY. Returns the folder of the receiver's data."""
    for pid, cid in manifest["access"].pop("stores", ()):   # a disconnected source's store of what it read (#917)
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(config.DATA_DIR, "profiles", str(int(pid)), "connections", str(int(cid))))
    # (#1177) the server's own files are today's (never moved aside), unless there was no database here: then the
    # backup's, where there are none
    manifest["server"] = _put_server_files(archive, manifest, state) if manifest["access"].get("why") == "none" else None
    dbm.init()
    if manifest["access"].pop("cycle", None):   # (#964) the cycle records today's tracking doesn't keep go, now the files are back
        from . import cycle_tracking
        db = dbm.connect()
        try:
            cycle_tracking.restored(db)
        finally:
            db.close()
    if staged:   # complete: the receiver takes it when it next starts
        _note(state, staged=True)
        os.replace(watch, watch[:-len(".part")])
        watch = watch[:-len(".part")]
    _finished(state)   # (an earlier restore's, replaced by this one, goes)
    return watch


# ---------------------------------------------------------------- what a restore replaced (#595) or left (#603)

def _replaced_dir(name):
    """The path of a before-restore-<time>/ or watch-restored-<time>/ folder in DATA_DIR by its name, or None: only
    names restore() gives, only a folder of its own (never a link), only directly in DATA_DIR."""
    if not isinstance(name, str) or not REPLACED.fullmatch(name):
        return None
    state = _under_way()
    if state == {} or (state and not state.get("done") and name in (state["aside"], state.get("watch"))):
        return None   # the only copy of today's data while the restore that moved it isn't finished: never listed or deleted
    path = os.path.join(config.DATA_DIR, name)
    return path if os.path.isdir(path) and not os.path.islink(path) else None


def made_replaced(name, path):
    """When a restore made one of those folders (epoch seconds): its name's time, or its last change if that's
    later (the later of the two, so it's never deleted early); None if neither can be read."""
    try:
        return max(datetime.datetime.strptime(REPLACED.fullmatch(name).group(1), "%Y%m%d-%H%M%S").timestamp(),
                   os.stat(path).st_mtime)
    except (ValueError, OSError, AttributeError):
        return None


def replaced():
    """What restores replaced, and the phone and watch data they left to be moved in by hand (#603), kept in DATA_DIR,
    oldest first: [{"name", "kind" ("data" or "watch"), "made", "deletes"}] (epoch seconds)."""
    try:
        names = sorted(os.listdir(config.DATA_DIR))
    except OSError:
        return []
    out = []
    for n in names:
        path = _replaced_dir(n)
        made = made_replaced(n, path) if path else None
        if made is not None:
            out.append({"name": n, "kind": "watch" if n.startswith(WATCH_LEFT) else "data", "made": int(made),
                        "deletes": int(made + RESTORE_KEEP)})
    return sorted(out, key=lambda r: (r["made"], r["name"]))


DELETING = ".deleting-"   # one of those folders being deleted: renamed first, so a stop halfway can't leave
                          # part of it looking newly changed (kept longer); what's left is deleted at the next sweep


def _remove(path):
    """Rename the folder out of the listing, then delete it. Raises OSError if it can't be renamed (nothing changed)."""
    gone = os.path.join(os.path.dirname(path), DELETING + os.path.basename(path))
    os.rename(path, gone)
    shutil.rmtree(gone, ignore_errors=True)


def delete_replaced(name):
    """Delete one of those folders by its name. Returns whether there was one to delete."""
    path = _replaced_dir(name)
    if not path:
        return False
    _remove(path)
    return True


def sweep_replaced(now=None):
    """Delete each of those folders RESTORE_KEEP after it was made, and what a deletion stopped halfway left. Returns
    the names deleted; one that can't be is left for the next sweep."""
    now = time.time() if now is None else now
    for p in glob.glob(os.path.join(config.DATA_DIR, DELETING + "*")):
        if REPLACED.fullmatch(os.path.basename(p)[len(DELETING):]) and os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
    gone = []
    for r in replaced():
        path = _replaced_dir(r["name"])
        made = made_replaced(r["name"], path) if path else None
        if made is None or now - made < RESTORE_KEEP:
            continue
        try:
            _remove(path)
        except OSError:
            continue
        gone.append(r["name"])
    return gone


# ---------------------------------------------------------------- checking a backup by restoring a copy (#200)

MISSING_WORDS = {"photo": ("journal photo", "journal photos"), "card": ("insurance card photo", "insurance card photos"),
                 "upload": ("uploaded file", "uploaded files"),
                 "document": ("document", "documents"),
                 "watch": ("file of watch and phone data", "files of watch and phone data")}   # what a check says a backup lacks (#592)


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def missing_words(names):
    """How many of each kind there are in {name: kind} (named_files'), in words; "" for none."""
    kinds = list(names.values())
    return ", ".join(_plural(kinds.count(k), *MISSING_WORDS[k]) for k in MISSING_WORDS if k in kinds)


FRIENDLY = {"users": "accounts", "profiles": "profiles", "events": "records", "results": "lab results",
            "documents": "documents", "imports": "imports"}   # the tables a check names in words


def _live_counts():
    """The same tables' rows in the live database, opened read-only: shown beside the backup's, for comparison
    only (it has changed since)."""
    try:
        con = _open(f"file:{config.DB_PATH}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        return {t: n for t, n in _tables(con).items() if t in FRIENDLY}
    except sqlite3.Error:
        return {}
    finally:
        con.close()


_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_FOLDER = os.O_RDONLY | _DIRECTORY | getattr(os, "O_NOFOLLOW", 0)   # a folder itself, never a link to one


def _open_on(made):
    """The numbers of this process's descriptors open on the file made (its stat), or None where /proc doesn't say (it's
    Linux's alone, and may be refused)."""
    try:
        numbers = os.listdir("/proc/self/fd")
    except OSError:
        return None
    out = set()
    for n in numbers:
        with contextlib.suppress(OSError):
            if os.path.samestat(os.stat(f"/proc/self/fd/{n}"), made):
                out.add(n)
    return out


class _Copy:
    """A check's restored copy: a folder of its own beside the backup, made here and held open. Everything in it is made
    new (never over what stands at a name), found from that open folder and never through a link, and only what was made
    is removed. Names are the archive's ("profiles/1/...")."""
    def __init__(self, beside):
        """Makes the folder, mode 700, in beside, and opens it. OSError when it can't be made there; FileExistsError when
        what's at its name then isn't an empty folder."""
        self.name = CHECKING + secrets.token_hex(8)
        self.path = os.path.join(os.path.abspath(beside), self.name)
        self.fd, self.files, self._folders, self._database, self._ours = None, set(), set(), None, True
        self._beside = os.open(beside, getattr(os, "O_PATH", os.O_RDONLY) | _DIRECTORY)
        try:
            os.mkdir(self.name, 0o700, dir_fd=self._beside)
            self.fd = os.open(self.name, _FOLDER, dir_fd=self._beside)
            if os.listdir(self.fd):
                raise self._not_ours()
        except OSError as e:
            if self.fd is not None:
                os.close(self.fd)
            elif e.errno not in (errno.EEXIST, errno.ENOTDIR, errno.ELOOP):   # made, and not opened: removed, being empty
                with contextlib.suppress(OSError):
                    os.rmdir(self.name, dir_fd=self._beside)
            os.close(self._beside)
            if e.errno in (errno.EEXIST, errno.ENOTDIR, errno.ELOOP):
                raise self._not_ours() from None
            raise OSError(e.errno, e.strerror, self.path) from None

    def _not_ours(self):
        return FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), self.path)

    def _folder(self, parts, make=False):
        """The folder at parts, opened (the caller closes it). make: each one not made yet is made, mode 700."""
        at = os.dup(self.fd)
        try:
            for i, part in enumerate(parts):
                if make and tuple(parts[:i + 1]) not in self._folders:
                    os.mkdir(part, 0o700, dir_fd=at)
                    self._folders.add(tuple(parts[:i + 1]))
                down = os.open(part, _FOLDER, dir_fd=at)
                os.close(at)
                at = down
        except BaseException:
            os.close(at)
            raise
        return at

    def _open(self, name, flags, make=False):
        *parts, last = name.split("/")
        at = self._folder(parts, make)
        try:
            return os.open(last, flags | os.O_NOFOLLOW, 0o600, dir_fd=at)
        finally:
            os.close(at)

    def create(self, name):
        """A new file, mode 600, open for writing."""
        fd = self._open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, make=True)
        self.files.add(name)
        # the folder's owner is the first file's: asked of each other, as a share may give files another owner than ours
        if len(self.files) == 1 and os.fstat(fd).st_uid != os.fstat(self.fd).st_uid:
            os.close(fd)
            self._ours = False
            raise self._not_ours()
        if name == "sanguity.db":
            self._database = os.dup(fd)   # held, so that no other file gets its device and inode
        return os.fdopen(fd, "wb")

    def open(self, name):
        """A file of the copy, open for reading (never waited on, whatever stands there)."""
        return os.fdopen(self._open(name, os.O_RDONLY | os.O_NONBLOCK), "rb")

    def connect(self, opener):
        """The copy's database as opener (_open_backup) gives it, read only. SQLite opens only by path, so what it then
        has open is checked to be the very file written here."""
        path = os.path.join(self.path, "sanguity.db")
        made = os.fstat(self._database)
        other = OSError("the copy's database isn't the one this check made")

        def at_path():
            return os.path.samestat(os.stat(path, follow_symlinks=False), made)
        if not at_path():
            raise other
        before = _open_on(made)
        # immutable: the file as it is, which is all a backup holds of its database (never a -wal or a journal)
        con = opener(pathlib.Path(path).as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            after = None if before is None else _open_on(made)
            if not (at_path() if after is None else after - before):   # (without /proc: the path, compared again)
                raise other
        except BaseException:
            con.close()
            raise
        return con

    def _gone(self, parts, remove):
        with contextlib.suppress(OSError):
            at = self._folder(parts[:-1])
            try:
                remove(parts[-1], dir_fd=at)
            finally:
                os.close(at)

    def remove(self):
        """What was made, removed from the folder held open; the folder too, once it's empty, still the one made here and
        this check's own. What can't be removed is left for the next start (clean_leftovers)."""
        if self._database is not None:
            os.close(self._database)
        for name in self.files:
            self._gone(name.split("/"), os.unlink)
        for parts in sorted(self._folders, key=len, reverse=True):
            self._gone(parts, os.rmdir)
        with contextlib.suppress(OSError):
            if self._ours and os.path.samestat(os.stat(self.name, dir_fd=self._beside, follow_symlinks=False),
                                               os.fstat(self.fd)):
                os.rmdir(self.name, dir_fd=self._beside)
        os.close(self.fd)
        os.close(self._beside)


def _copied_slots(names):
    """_watch_slots and _watch_files_in of a check's copy, from the names written into it: {slot: how many archived
    uploads} of every profile the backup has the receiver's data of."""
    out = {}
    for name in names:
        top, *parts = name.split("/")
        if top != WATCH or not parts:
            continue
        slot = ""
        if len(parts) > 2 and parts[0] == "profiles" and parts[1].isdigit():
            slot, parts = parts[1], parts[2:]
        if parts == ["watch.db"] or parts[0] == "raw" and len(parts) > 1:
            out[slot] = out.get(slot, 0) + (parts[0] == "raw" and parts[-1].endswith(".json.gz"))
    return out


def _check_watch(work, manifest, out, bad):
    """A check's step for the receiver's data (#227), restored under the copy's watch/ (work, a _Copy): each profile's database opens with
    this install's key, is intact, and has the rows the manifest says; every upload is there (verify() saw each one's
    checksum). Sets out["watch"]: {"profiles", "saved" (the latest save), "after" (uploads since, folded in when the
    receiver starts), "counts": {word: {"backup", "expected"}}, "now": {word: rows in the live data}}, or None."""
    expected = manifest.get("watch") or {}
    found = _copied_slots(work.files)
    if not expected and not found:
        out["watch"] = None
        return
    sealed, expected = expected, {}
    for slot, v in sealed.items():   # each profile's rows, sealed since #935
        try:
            expected[slot] = {**v, "counts": counts_of(v.get("counts"))} if isinstance(v, dict) else {}
        except (crypto.KeyError_, ValueError, TypeError):
            bad("The backup's manifest says how many rows the phone and watch data had, but this install's key can't read it.")
            expected[slot] = {**v, "counts": None}
    got, uploads = {}, 0
    for slot in sorted(set(expected) | set(found), key=lambda s: int(s) if s.isdigit() else -1):
        who = "the first profile's" if slot == "" else f"profile {slot}'s"
        want = (expected.get(slot) or {}).get("counts")
        uploads += found.get(slot, 0)
        db = "/".join([WATCH, *(["profiles", slot] if slot else []), "watch.db"])
        if db not in work.files:
            if want is not None:
                bad(f"The backup has no phone and watch database for {who} data, though it had one when it was made.")
            continue
        try:
            with work.open(db) as f:
                con = _open_watch_db(f.read())
            try:
                ok = con.execute("PRAGMA integrity_check").fetchone()[0]
                if ok != "ok":
                    bad(f"The phone and watch database for {who} data is damaged ({ok}).")
                    continue
                got[slot] = _watch_counts(con)[0]
            finally:
                con.close()
        except crypto.KeyError_ as e:
            bad(f"This install's encryption key doesn't open the phone and watch database for {who} data ({e})")
            continue
        except (sqlite3.Error, ValueError) as e:
            bad(f"The phone and watch database for {who} data can't be read ({e}).")
            continue
        for t in sorted(set(got[slot]) | set(want or {})) if want is not None else ():
            if got[slot].get(t) != want.get(t):
                table = t if t != "cycle" else "one of its tables"   # (#183: not named to admins)
                bad(f"The phone and watch database for {who} data has {got[slot].get(t, 0)} rows in {table}; it had "
                    f"{want.get(t, 0)} when the backup was made.")
    exp_words = watch_words({s: v.get("counts") for s, v in expected.items()},
                            sum(v.get("uploads") or 0 for v in expected.values())) if expected else {}
    words = watch_words(got, uploads)
    saved = [v["saved"] for v in expected.values() if v.get("saved")]
    out["watch"] = {"profiles": len(set(expected) | set(found)), "saved": max(saved) if saved else None,
                    "after": sum(v.get("after") or 0 for v in expected.values()),
                    "counts": {k: {"backup": n, "expected": exp_words.get(k)} for k, n in words.items()},
                    "now": watch_words(_live_watch(), sum(len(_watch_files_in(d)) for d in _watch_slots().values()))}


def check(archive, progress=None):
    """Restore a backup into a temporary folder beside it, check what came out, then delete the copy. It never
    touches DATA_DIR: the copy is made in the backups folder and its database is opened there; the live database
    is only read, to show its counts beside the backup's. Returns {"ok", "problems": [plain sentences], "created",
    "schema", "files", "no_watch" (why it has no phone and watch data: no_watch_words), "counts": {table: {"backup": rows, "expected": rows the manifest says}}, "now": {table: rows
    now}, "changed": whether any of those differs from the backup's, #1104}. progress(stage, done, total), stage
    "checksums", "restoring" or "database"."""
    say = progress or (lambda *a: None)
    out = {"ok": False, "problems": [], "created": None, "schema": None, "files": 0, "counts": {}, "now": {}, "changed": False,
           "watch": None, "no_watch": None, "notes": [], "unsealed": False}

    def bad(why):
        out["problems"].append(why)
        return out

    try:   # 1. every file there and unchanged (the archive's own checksums)
        manifest = verify(archive, lambda d, t: say("checksums", d, t))
    except BackupError as e:
        return bad(str(e))
    out.update(no_watch=manifest.get("no_watch"), created=manifest.get("created"), schema=manifest.get("schema"), files=len(manifest["files"]))
    try:
        out["unsealed"] = not seal_state(manifest)
    except BackupError as e:
        return bad(str(e))
    no_seal = None
    if out["unsealed"]:
        if (manifest.get("schema") or 0) > SEALED_AFTER:   # (a version that seals made it: none of its backups lacks one)
            no_seal = UNSEALED_NOW + " Make a new backup."
        else:
            out["notes"].append(UNSEALED + " Everything else in it checks out only as far as its own checksums go.")
    if (manifest.get("schema") or 0) > len(dbm.SCHEMA):
        return bad("This backup was made by a newer version of Sanguity: this version can't restore it.")
    try:
        work = _Copy(os.path.dirname(os.path.abspath(archive)))
    except FileExistsError as e:   # (a place that can't be written at all raises, as it did)
        return bad(f"The backup couldn't be restored into a temporary folder: {e}")
    try:
        # 2. restored into the temporary folder, as restore() would into DATA_DIR, each file checked again on disk
        with _reading(archive, lambda d, t: say("restoring", d, t)) as raw, tarfile.open(fileobj=raw, mode="r:gz") as tar:
            for m in tar:
                if m.name == "manifest.json":
                    continue
                if m.name in work.files:
                    return bad(f"Can't read {archive}: Unexpected entry in the backup: {m.name}")
                h = hashlib.sha256()   # (names verify() checked: inside the copy's folder)
                with tar.extractfile(m) as src, work.create(m.name) as f:
                    while piece := src.read(1 << 20):
                        h.update(piece)
                        f.write(piece)
                if h.hexdigest() != manifest["files"].get(m.name):
                    bad(f"{m.name} came out of the backup different from its checksum.")
        if out["problems"]:
            if no_seal:
                bad(no_seal)
            return out
        # 3. this install's key opens it: every encrypted file's key is in the key file, one file opens, and so
        # does the database's pepper (passwords are checked with it)
        say("database", 0, 1)
        _, keys = crypto.keyring.load()
        opened, heads = False, []
        for name in sorted(work.files - {"sanguity.db"}):
            with work.open(name) as f:
                head = f.read(8)
                if name.split("/")[0] in ("profiles", "build"):
                    heads.append((name, head))
                if head[:4] not in (crypto.MAGIC, crypto.STREAM):
                    continue
                if head[4:8] not in keys:
                    return bad(f"{name} was encrypted with a key that isn't in this install's key file: the backup can't be "
                               "read without that key.")
                if not opened:
                    f.seek(4)
                    try:
                        opened = _opens(head[:4], f)
                    except crypto.KeyError_ as e:
                        return bad(f"This install's encryption key doesn't open the backup's files ({e})")
        # 4. the database: intact, the version its manifest says, and the rows it had when the backup was made
        try:
            con = work.connect(_open_backup)
            try:
                if not _utf8(con):
                    return bad(NOT_UTF8)
                ok = con.execute("PRAGMA integrity_check").fetchone()[0]
                if ok != "ok":
                    return bad(f"The backup's database is damaged ({ok}).")
                if con.execute("PRAGMA user_version").fetchone()[0] != manifest.get("schema"):
                    return bad("The backup's database isn't the version its manifest says.")
                extra = foreign_objects(con, manifest.get("schema") or 0)
                if extra:
                    return bad("The backup's database has something Sanguity never makes in it (" + ", ".join(extra[:5])
                               + "): it was changed after it was made.")
                if wrong := misnamed(con):
                    return bad(MISNAMED.format(", ".join(wrong)))
                _refuse_lacking_key(con, heads)
                got = _tables(con)
                named = named_files(con)   # (#592)
                out["unloaded"] = _unloaded(con, _todays_outside(config.DB_PATH))   # (count, folders): not a note
                pepper = con.execute("SELECT v FROM meta WHERE k='pepper'").fetchone() if "meta" in got else None
            finally:
                con.close()
        except BackupError as e:
            return bad(str(e))
        except sqlite3.DatabaseError as e:
            return bad(f"The backup's database can't be read ({e}).")
        if pepper and pepper[0]:
            try:
                crypto.dec(pepper[0])
            except crypto.KeyError_ as e:
                return bad(f"This install's encryption key doesn't open the backup's database ({e})")
        try:
            expected = counts_of(manifest.get("counts"))   # sealed since #935
        except (crypto.KeyError_, ValueError, TypeError):
            return bad("The backup's manifest says how many rows its database had, but this install's key can't read it.")
        out["counts"] = {t: {"backup": n, "expected": (expected or {}).get(t)} for t, n in got.items()}
        if expected is None and "counts" in manifest:   # left out, the key not there to seal them (#959); a backup from
            # before #200 has no "counts" at all
            bad("The backup's manifest doesn't say how many rows its database had: the encryption key couldn't be read "
                "when it was made, so they were left out and can't be compared. Make a backup with the key in place.")
        if expected is not None:
            for t in sorted(set(got) | set(expected)):
                if got.get(t) != expected.get(t):
                    bad(f"The backup's database has {got.get(t, 0)} rows in {FRIENDLY.get(t, t)}; it had "
                        f"{expected.get(t, 0)} when the backup was made.")
        # 5. every file a row names is in it (#592): a journal photo, an upload's file, a document
        lost = missing_words({n: kind for n, kind in named.items() if n not in work.files})
        if lost:
            bad("The backup's database names files that aren't in it: " + lost +
                ". They were missing when the backup was made: restored, the records they belong to would be without them.")
        _check_watch(work, manifest, out, bad)   # 6. the receiver's data (#227)
        from . import server_settings as ss
        try:
            with work.open(f"{SERVER}/{ss.FILE_NAME}") as f:
                json.load(f)
        except OSError:
            pass   # none in it
        except (ValueError, RecursionError):
            out["notes"].append(f"The backup's {ss.FILE_NAME} can't be read: a restore leaves it out.")
        out["now"] = _live_counts()
        out["changed"] = any(t in out["now"] and out["now"][t] != c["backup"] for t, c in out["counts"].items())   # (#1104)
        if no_seal:
            bad(no_seal)
        out["ok"] = not out["problems"]
        say("database", 1, 1)
        return out
    except (OSError, tarfile.TarError, EOFError, ValueError) as e:
        return bad(f"The backup couldn't be restored into a temporary folder: {e}")
    finally:
        work.remove()
