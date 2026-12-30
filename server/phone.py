"""Phone mode (SANGUITY_PHONE=1): the engine run inside the phone app, by code in the same process and nothing else.

There is no sign-in: every request let through is the one built-in person's, "phone", who isn't an admin and owns the
profiles they make. So who may ask is decided by the mark: a caller in this process sets scope["sanguity.listener"] =
"phone" on its ASGI request (route_policy.PHONE_MODE), which nothing arriving over a network can do. Without the mark
every route and page is refused (route_policy.mode_of), so turning the variable on for a server opens nothing; and
python -m server doesn't start with it (SERVER_SAID). With it, only route_policy.PHONE's routes answer.

It starts only on the phone app's own data (check_install, before the start writes anything): a folder with no account
but the person, whom the meta row "phone_person" names by id, so an account of someone's own named "phone" is never taken
for them; and before they're made, one with no setup code waiting and no profile, which a server's install has before its
first account. on_start makes them once; a start cut short before that leaves none of these, and the next one makes them.
The app hands the key over before each start (crypto.keyring.hand_over): with none, or another one than the records', the
start stops with atrest.NoKey, and no key is ever made here. A database a newer version wrote stops it with Newer, and an
older one is copied before the start brings it up to date (copy_before_update).
The full paths kept in the database follow the data folder when it's elsewhere (follow_folder).
What the start prints is for a server's log, and names its folders: quiet_start leaves it out.
Nothing contacts the outside (net.py), and only imports and the reading of documents' words run (main.background_workers).
"""
import contextlib, errno, functools, json, logging, os, re, secrets, sqlite3, sys, threading, time, urllib.parse

from . import accounts, clock, config, crypto, db as dbm

PERSON = "phone"   # the built-in person's username
PERSON_META = "phone_person"   # the meta row naming them, by account id
SESSION_SECONDS = 7200   # what a request's session says it has left: made anew with each one, so it never runs out
NOT_OWN_SAID = "Phone mode runs only on the phone app's own data. This folder has other accounts."
BOTH_SAID = "Phone mode and demo mode can't both be on."
SERVER_SAID = "Phone mode runs only inside the phone app, never as a server. Take SANGUITY_PHONE out of the environment."
LOST_SAID = "The database is empty or missing, but records are beside it."
DAMAGED_SAID = "The database is damaged."   # a start that stops for it, as SQLite's own error for one
UNCHECKED_SAID = "The database couldn't be checked."   # one that must know, and twice couldn't: the next start may
# what the person is told while the app is open on a database that isn't sound (main.me's "damaged")
TOLD_SAID = ("Some of the records on this phone may be damaged, so some may not show. Sanguity deleted nothing. Keep the "
             "backups you have saved.")
FOLDER_META = "phone_folder"   # the meta row holding the data folder's paths as of the last start (follow_folder), plain
COPY_DAYS = 30   # how long the copy made before an update stays
log = logging.getLogger("sanguity")
CHECK_AGAIN = 60   # seconds at least between two checks of a database while one can't be made (sound)
_sound = True   # what the last check found (_mended): True, False for a fault, None where it couldn't be made
_asked = 0.0    # when that was (time.monotonic)
_checking = threading.Lock()   # held by the one check that runs


class PhoneBroken(RuntimeError):
    """The person isn't as on_start made them: the request answers 500 (fail closed), never another account."""


class Newer(SystemExit):
    """The start stops because a newer version of the app wrote the database. The phone app tells it from other stops by
    why."""
    why = "newer"


def person_id(db):
    v = dbm.meta_get(db, PERSON_META)
    return int(v) if v and v.isdigit() else None


def person(db):
    """The built-in person's account, {"id", "username"}, or None: whose every profile and file on a phone is, whatever has
    become of the table of memberships that says so (main.role_of)."""
    return db.execute("SELECT id, username FROM users NOT INDEXED WHERE id=?", (person_id(db),)).fetchone()


def zone(db, uid=None):
    """The zone uid's days are read in in phone mode: the one they chose (Dates and times), else the phone's own, wherever it
    is (clock.HERE), and never one some data names. None outside phone mode."""
    if not config.PHONE:
        return None
    from . import summary
    return summary.time_zone(db, person_id(db) if uid is None else uid) or clock.HERE


def _not_own(db):
    """Whether the data is anyone else's: an account that isn't the built-in person; or, while no person is recorded, a
    setup code waiting or any profile (a server's install whose first account isn't made yet). Read from the tables, as an
    index may be a wrong one (mend_indexes)."""
    uid = person_id(db)
    if db.execute("SELECT 1 FROM users NOT INDEXED WHERE id IS NOT ? LIMIT 1", (uid,)).fetchone():
        return True
    return uid is None and bool(dbm.meta_get(db, "setup_code") or db.execute("SELECT 1 FROM profiles NOT INDEXED LIMIT 1").fetchone())


def _opened(mode, path=None):
    """The database (or the one at path), to be closed after a with, opened in mode (SQLite's: "ro", or "rw", which
    never makes one)."""
    db = sqlite3.connect(f"file:{urllib.parse.quote(path or config.DB_PATH)}?mode={mode}", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    if mode == "rw":
        dbm.whole_drive(db)
    return contextlib.closing(db)


def _looked_at(path):
    """The database at path, as _opened("ro"), leaving nothing beside it: reading one in WAL mode makes a log and its index
    where there are none, and only a connection that may write takes them away again. With neither a log nor a journal there
    it's whole in its file and nothing is writing to it, so SQLite is told that it can't change. So it is of one stopped at
    its first write (_first_write), whose journal only a connection that may write can undo: it's read as that write left it."""
    alone = not any(os.path.lexists(path + end) for end in ("-wal", "-journal"))
    return _opened("ro&immutable=1" if alone or _first_write(path) else "ro", path)


def _first_write(path):
    """Whether the database at path was stopped at the very first write to it, as a new phone's first start can be: it's empty,
    or one page, and the journal beside it is SQLite's header alone, saying that there were no pages before. So the journal
    has nothing of anyone's to put back. Any other may, as may a log, and one that can't be read."""
    try:
        with open(path + "-journal", "rb") as f:
            head = f.read(65537)   # a byte more than the longest header
        if _size(path + "-wal"):
            return False
        # 8 bytes of SQLite's mark, zeros until the rest is on disk; then numbers of 4 bytes: the pages kept, a random one, the
        # pages there were, the header's length and a page's; then zeros
        kept, _, were, length, page = (int.from_bytes(head[n:n + 4]) for n in range(8, 28, 4))
        return (head[:8] in (bytes.fromhex("d9d505f920a163d7"), bytes(8)) and not (kept or were or any(head[28:]))
                and len(head) == length and _size(path) in (0, page))
    except OSError:
        return False


def _own_or_stop(mode):
    """check_install's look at the database, opened in mode (_opened)."""
    with _opened(mode) as db:
        try:
            dbm._refuse_newer(db)   # first: what's asked next may not be in a newer one
        except SystemExit as e:
            raise Newer(str(e)) from None
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone():
            return   # a first start stopped before its first schema step
        if _not_own(db):
            raise SystemExit(NOT_OWN_SAID)


def _no_path(do):
    """do, its OSError raised as a new one of the same errno, with the path in neither its words nor an error behind it. So
    not a with: that raises while the first is handled, and Python keeps it as the new one's __context__."""
    @functools.wraps(do)
    def run(*args, **kw):
        try:
            return do(*args, **kw)
        except OSError as e:
            code = e.errno or errno.EIO
        raise OSError(code, os.strerror(code))
    return run


def _size(path):
    """The file's size in bytes, 0 with none there. One that can't be asked about raises, never counts as none."""
    try:
        return os.stat(path).st_size
    except (FileNotFoundError, NotADirectoryError):
        return 0


def _copy_path():
    return os.path.join(config.DATA_DIR, "before-update.db")


def _room_path():
    """The small file that asks whether there's room (phone_backup._no_room)."""
    return os.path.join(config.DATA_DIR, "room.part")


def _copies():
    """The paths of the copies made before an update: the one, then the one of a database that wasn't sound (copy_before_update)."""
    return _copy_path(), os.path.join(config.DATA_DIR, "before-update-2.db")


def _records_beside(*ends):
    """Whether records may lie beside a database that's empty or missing: a file named as it is with one of ends (SQLite's
    "-wal"), the copy made before an update, or anything under profiles/. Asked before the database is opened: SQLite
    deletes the log of an empty one, even when only reading."""
    return any(_size(config.DB_PATH + end) for end in ends) or any(map(_size, _copies())) or _profile_files()


def _profile_files():
    """Whether anything is under profiles/."""
    try:
        return bool(os.listdir(os.path.join(config.DATA_DIR, "profiles")))
    except (FileNotFoundError, NotADirectoryError):
        return False


@_no_path
def _none_yet():
    """Whether the database is empty or missing. With records beside it, SQLite's DatabaseError (LOST_SAID)."""
    if _size(config.DB_PATH):
        return False
    # not "-journal": phone mode's database has one only as its file is first made, before it holds anything
    if _records_beside("-wal"):
        raise sqlite3.DatabaseError(LOST_SAID)
    return True


def check_install():
    """Stop the start (exit code 1) beside demo mode, on a newer version's database (Newer) or on data that isn't the
    phone app's own (_not_own), before any schema step. With the database empty or missing and records beside it, SQLite's
    DatabaseError (LOST_SAID), so none is made over them. The database is read without writing to it, but for one case: a
    process killed in the middle of a write can leave a journal, which SQLite undoes that write from before anything can
    be read, and only a connection that may write can. It's then opened so, and that undoing is all that's written. One
    that can't be read stops the start with SQLite's error."""
    if config.DEMO:
        raise SystemExit(BOTH_SAID)
    if _none_yet():
        return
    try:
        _own_or_stop("ro")
    except sqlite3.OperationalError as e:
        if e.sqlite_errorcode != sqlite3.SQLITE_READONLY_ROLLBACK:
            raise
        _own_or_stop("rw")


def holds_records():
    """Whether the phone has records, or may: in the data folder (may_hold), or data moved aside for a restore that hasn't
    opened yet. The phone app makes a new key only where this says no. Needs no key, and writes nothing."""
    from . import phone_backup
    return may_hold() or os.path.lexists(phone_backup.REPLACED)


def may_hold():
    """Whether anything in the data folder may be someone's records, which are never cleared (phone_backup.before_start) nor
    given a new key: folder_holds; or, beside a database with no profile, a copy made before an update that has one, or
    may, or anything under profiles/. Not a copy with none: a new phone's first start, stopped part-way, leaves one once
    the next goes on. Nor the database's log, which was read with it."""
    try:
        return folder_holds() or any(_size(p) and _profile_in(p) for p in _copies()) or _profile_files()
    except OSError:
        return True


def folder_holds():
    """Whether the data folder's database has a profile, or may: one that can't be read, or an empty or missing one with
    records beside it (_records_beside), but for the journal of its very first write, which holds none. What else lies beside
    one with no profile is may_hold's to ask."""
    try:
        if not _size(config.DB_PATH):
            return _records_beside("-wal", *(() if _first_write(config.DB_PATH) else ("-journal",)))
    except OSError:
        return True
    return _profile_in(config.DB_PATH)


def _profile_in(path):
    """Whether the database at path has a profile, or may: one that can't be read counts as having one. Asked of the table, not
    of the index SQLite would answer from, which may lack one."""
    try:
        with _looked_at(path) as db:
            return bool(db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()   # none: stopped before its first step
                        and db.execute("SELECT 1 FROM profiles NOT INDEXED LIMIT 1").fetchone())
    except (OSError, sqlite3.Error):
        return True


def _remove(*paths):
    for p in paths:
        with contextlib.suppress(FileNotFoundError):
            os.remove(p)


def _version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def _unfinished(copy, live):
    """The version the update that copy was made before goes to (its application_id), if the database, at version live,
    hasn't got there; else 0, as for no copy, a damaged one and one that doesn't say. Any other error reading it is
    raised: it may be a good one."""
    if not _size(copy):
        return 0
    try:
        with _opened("rw", copy) as db:   # rw: a stop while its application_id was written is undone first
            to = db.execute("PRAGMA application_id").fetchone()[0]
            return to if _version(db) <= live < to else 0
    except sqlite3.DatabaseError as e:
        from . import phone_backup
        if not phone_backup._corrupt(e):
            raise
        return 0


@_no_path
def copy_before_update():
    """After check_install and mend_indexes: a database this version has schema steps for is copied to DATA_DIR/before-update.db first,
    in place of the last such copy once it's whole. But the copy of an update that never finished stays, whatever its
    age, until one has, by this version or a later one: the database is part-updated by then. Any other is deleted once
    older than COPY_DAYS, but not with no database there: it may be all that's left. One that can't be read stops only a
    start with an update due. While nothing may be cleared (may_clear) a copy that's there stays, whatever its age, and the
    damaged database is copied beside it, to before-update-2.db, which later goes by the same rule. Raises OSError (ENOSPC) with no room for it,
    the database and the last copies as they were."""
    newest, part = len(dbm.SCHEMA), _copy_path() + ".part"
    parts = [part + end for end in ("", "-journal", "-wal", "-shm")]
    _remove(*parts, _room_path())   # a stop part-way left them; SQLite would play an old journal into the new copy
    live = 0   # none, or nothing in it yet
    if _size(config.DB_PATH):
        with _opened("ro") as db:
            live = _version(db)
    going = {}   # the copy of an update that never finished: the version that goes to
    for copy in _copies():
        try:
            to = _unfinished(copy, live)
        except (OSError, sqlite3.Error):
            if 0 < live < newest:
                raise
            continue   # nothing to update: it's in nobody's way, and is left alone
        if to:
            going[copy] = to
        with contextlib.suppress(FileNotFoundError):
            if live and not to and may_clear() and os.stat(copy).st_mtime < time.time() - COPY_DAYS * 86400:
                _remove(copy)
    if not 0 < live < newest:
        return
    first, second = _copies()
    copy = second if _size(first) and not may_clear() else first
    try:
        if going:
            for copy, to in going.items():
                if to < newest:   # a later version carries on: its update is the one to finish now
                    with _opened("rw", copy) as db:
                        db.execute(f"PRAGMA application_id={newest}")
            return
        os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))   # the start's umask isn't set yet
        with _opened("ro") as db, contextlib.closing(sqlite3.connect(part, isolation_level=None)) as to:
            db.backup(to)
            to.execute("PRAGMA journal_mode=DELETE")   # one file, with no log beside it
            to.execute(f"PRAGMA application_id={newest}")   # the version the update goes to (_unfinished)
        _remove(copy + "-journal")   # an unreadable copy's, which would be played into this one
        with open(part, "rb+") as f:
            crypto.replace_synced(f, part, copy)
    except (OSError, sqlite3.Error) as e:
        from . import phone_backup
        full = phone_backup._is_full(e)   # (before what goes makes some room)
        _remove(*parts)
        if full:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)) from None
        raise


class _Unheard:
    """Standard output with what this thread prints left out: the start's own words, never those of the app around it."""
    def __init__(self, out):
        self._out, self._thread = out, threading.get_ident()

    def write(self, text):
        return len(text) if threading.get_ident() == self._thread else self._out.write(text)

    def __getattr__(self, name):
        return getattr(self._out, name)


@contextlib.contextmanager
def _quiet():
    """Nothing this thread prints is heard, and a stop, still of its own kind (NoKey, Newer), names the data folder and
    the key file as that, not by their paths."""
    with contextlib.redirect_stdout(_Unheard(sys.stdout)) if sys.stdout is not None else contextlib.nullcontext():
        try:
            yield
        except SystemExit as e:
            e.code = str(e).replace(config.KEY_FILE, "the key file").replace(config.DATA_DIR, "the data folder")
            e.args = (e.code,)
            raise e from None


def _only_found_full(e):
    """Whether e, which stopped the start, or one behind it comes from a full phone though none says so itself."""
    from . import phone_backup
    from .tracebacks import chain
    behind = chain(e)
    if full := not any(map(phone_backup._says_full, behind)) and any(map(phone_backup._is_full, behind)):
        log.error("the start found no room: %s", type(e).__name__)
    return full


def quiet_start(lifespan):
    """The app's lifespan with its start-up quiet in phone mode (_quiet); in any other, as it is. A phone's start that SQLite stops
    for want of room, whatever it says of it (phone_backup._is_full), is stopped by the system's own error for that: so the phone app
    says that, and nothing of damage."""
    @contextlib.asynccontextmanager
    @functools.wraps(lifespan)
    async def run(app):
        async with contextlib.AsyncExitStack() as running:
            full = False
            with _quiet() if config.PHONE else contextlib.nullcontext():
                try:
                    await running.enter_async_context(lifespan(app))
                except (Exception, SystemExit) as e:   # weakened: raised again, or as a full phone's
                    if not config.PHONE or not (full := _only_found_full(e)):
                        raise
            if full:   # (here, with no error behind it)
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            yield
    return run


def _folder_paths():
    """The data folder's real path, then the one it's set by where that's another, a link in it."""
    return list(dict.fromkeys((os.path.realpath(config.DATA_DIR), os.path.abspath(config.DATA_DIR))))


def _folders_noted(db):
    """FOLDER_META's paths, [] with none or a value this didn't write (a restored file's may hold anything)."""
    try:
        was = json.loads(dbm.meta_get(db, FOLDER_META) or "[]")
    except (ValueError, TypeError, RecursionError):   # TypeError: a number, from a column with no type
        return []
    fine = isinstance(was, list) and all(isinstance(p, str) and os.path.isabs(p) and p.strip(os.sep) for p in was)
    return was if fine else []


def _place_in(path, folders):
    """path's place in the first of folders it's in; None if it's in none of them."""
    for f in folders:
        if isinstance(path, str) and path.startswith(f + os.sep):
            rel = path[len(f) + 1:]
            return None if ".." in rel.split(os.sep) else rel
    return None


def clean_up(do, may=True):
    """What do gives: one of a start's clean-ups, which each start does again. In phone mode one that fails is passed over (0),
    as nothing but the app itself could put right what stops it, and a start that stops there would never go further. Its
    error's kind alone is logged: the words can hold a path or a name. On a server it stops the start. may: may_clear's
    answer, given for one that deletes by what the database says: without it, it's left for a later start (0)."""
    if not config.PHONE:
        return do()
    if not may:
        return 0
    try:
        return do()
    except Exception as e:   # weakened: the start goes on, and the next one tries again
        passed_over(type(e).__name__)
        return 0


def passed_over(kind):
    """What a phone's log says of a start's clean-up that left something: also said by one that leaves it itself, so
    clean_up never hears of it (a server says nothing there)."""
    if config.PHONE:
        log.error("a clean-up at the start failed: %s", kind)


def past(do, *args, default=None, met=None):
    """do(*args). On a phone, where damage stops that (phone_damage.of_damage), default, once met is told of the error: so what's
    damaged closes the way to nothing else. Any other error is raised, as every one is on a server."""
    if not config.PHONE:
        return do(*args)
    from . import phone_damage
    try:
        return do(*args)
    except Exception as e:   # weakened: only damage's own is passed over; any other is raised again
        if not phone_damage.of_damage(e):
            raise
        if met:
            met(e)
    return default


def step(do, *args):
    """A step of the start that reads the records: do(*args), or, on a phone where damage stops it, None (past). Nothing marks it as
    done then, so a later start does it; and the database isn't sound for as long as the app is open. Logged by the step's
    name and the error's kind."""
    def passed(e):
        global _sound
        _sound = False
        log.error("a step of the start was passed over: %s: %s", getattr(do, "__name__", ""), type(e).__name__)
    return past(do, *args, met=passed)


_INDEX_FAULT = re.compile(r"(?:row \d+ (?:missing|values differ) from|wrong # of entries in|non-unique entry in|"
                          r"rowid not at end-of-record for row \d+ of) index (.+)")   # the words of SQLite's checks


_EVERY_FAULT = 2**31 - 1   # SQLite's own limit to what integrity_check says is 100


def may_clear():
    """Whether anything may be deleted, a file or a row, because of what the database says or doesn't: the one place that's asked,
    at a start and later. Always on a server. On a phone only where the database is sound, no loss was ever noted
    (phone_damage.note), and that can be read: what a table lost may be all that said whose a file is, and once its indexes are
    made again the database looks as sound as any. The note stays with the database, so only another one in its place, a
    backup brought back, ends it."""
    if not config.PHONE:
        return True
    if not sound():
        return False
    from . import phone_damage
    try:
        if not _size(config.DB_PATH):
            return True   # none yet, so there's nothing it could have lost
        with _opened("ro") as db:
            return not phone_damage.any_lost(db)
    except (OSError, MemoryError, sqlite3.Error) as e:
        log.error("whether the database lost anything couldn't be read: %s", type(e).__name__)
        return False


def sound(mend=False):
    """Whether no fault is known in the database, for as long as the app is open: always on a server. Whether anything may be
    deleted by what it says is may_clear's to answer. Where the check couldn't be made it's made again, once in CHECK_AGAIN at
    most, on a thread of its own: it reads the whole database, and who asks may be a request or hold the write lock. Until it answers, it couldn't be checked. mend: the
    start's, made here and at once."""
    if _sound is None and config.PHONE:
        if mend:
            _check(True)
        elif _due() and not _checking.locked():
            with contextlib.suppress(RuntimeError, MemoryError):   # no thread to be had: asked again the next time
                threading.Thread(target=_check, name="sanguity-check", daemon=True).start()
    return _sound is True or not config.PHONE


def _due():
    return time.monotonic() - _asked >= CHECK_AGAIN


def _check(mend=False):
    """A check that couldn't be made, made again, unless another has answered or was tried meanwhile. A fault found stays found."""
    global _sound
    with _checking:
        if _sound is None and (mend or _due()):
            found = _mended(mend)
            if _sound is None:
                _sound = found


def faulty():
    """Whether a fault was found in a phone's database, not only that it couldn't be checked: what a person is told of, an undo
    is refused for, and a restored database stops the start for."""
    return not sound() and _sound is False


def told(db, uid, hurt=False):
    """What person uid is to know of damage in what the app keeps, in words, or None (main.me's "damaged"). hurt: whether damage
    was met on the way here."""
    from . import phone_damage, settings
    met = [True] * hurt
    lost = past(settings.lost_said, db, uid, met=met.append)
    return " ".join(x for x in (TOLD_SAID if met or faulty() else phone_damage.others_said(), phone_damage.person_said(), lost) if x) or None


def _wrong_indexes(db, check="integrity_check"):
    """The names of the indexes that don't match their tables; None where SQLite finds any other fault. Every line is read:
    which comes first differs between its versions, as does whether quick_check counts an index's entries."""
    names = set()
    for said, in db.execute(f"PRAGMA {check}({_EVERY_FAULT})"):   # a row at a time: a wrong index has one for each entry
        if said == "ok":
            break
        if not (m := _INDEX_FAULT.fullmatch(said)):
            return None
        names.add(m[1])
    return names


def _right_key(db):
    """Whether the keys in use are known to be the records', asked without the index of meta, which may be a wrong one."""
    from . import atrest
    pepper = db.execute("SELECT v FROM meta NOT INDEXED WHERE k='pepper'").fetchone()
    try:
        if pepper and str(pepper[0]).startswith(crypto.FIELD):
            crypto.dec(pepper[0])
            return True
    except (crypto.KeyError_, ValueError):
        pass
    return atrest.key_opens(db) is True


def mend_indexes():
    """The start's check of the database (_mended), kept for as long as the app is open: whether it's sound. What an earlier
    start in this process found is forgotten, as a restore may have put another database there."""
    global _sound
    with _checking:
        _sound = _mended()
    return _sound is True


def _mended(mend=True):
    """In phone mode, before the start changes the records or deletes anything: whether the database is sound, once the indexes
    that don't match their tables are made again. A wrong one hides rows, so what goes by it would take a file that's someone's
    for nobody's. A phone has nobody to do this by hand. What a table lost and its indexes still have is noted first
    (phone_damage.note), for the export to say and for may_clear; where that can't be, the indexes stay as they are, as nothing
    else tells. So is a profile that access names and that isn't there, and the person's own row (on_start makes it again).
    None: it couldn't be checked, for want of memory or room, say. Without mend no index is made again. The check reads the whole database at each start, a few hundredths of a second for ten
    years of records; nothing is written unless it finds an index wrong or such a row missing, and no other fault, and the key is
    the records' own."""
    global _asked
    try:
        if not _size(config.DB_PATH):
            return True
        from . import phone_damage
        with _opened("rw" if mend else "ro") as db:
            if mend:
                db.execute("PRAGMA secure_delete=ON")   # as dbm.connect's
            wrong = _wrong_indexes(db)
            if mend and wrong is not None and (wrong or phone_damage.nobodys(db) or phone_damage.no_person(db)) and _right_key(db):
                lost = phone_damage.left_out(db, wrong)   # (what a table lost, only its indexes still tell)
                if not phone_damage.note(db, lost):   # the index of meta may be a wrong one itself
                    _made_again(db, wrong & {"sqlite_autoindex_meta_1"})
                    if not phone_damage.note(db, lost):
                        log.error("the database isn't sound, so nothing is cleared away")
                        return False
                _made_again(db, wrong)
                wrong = _wrong_indexes(db)
    except (OSError, MemoryError, sqlite3.Error) as e:
        log.error("the check of the database failed: %s", type(e).__name__)
        from . import phone_backup
        return False if phone_backup._corrupt(e) else None
    finally:
        _asked = time.monotonic()
    if wrong is None or wrong:
        log.error("the database isn't sound, so nothing is cleared away")
        return False
    return True


def _made_again(db, names):
    for name in sorted(names):
        try:
            db.execute('REINDEX "{}"'.format(name.replace('"', '""')))
        except sqlite3.Error as e:   # two rows alike where only one may be, or no room: the others are still made
            log.error("an index couldn't be made again: %s", type(e).__name__)


def follow_folder(db):
    """In phone mode, the full paths kept in the database made to follow the data folder: a new phone has it elsewhere, and
    an iPhone at each update of the app. Those are documents.path (sealed, a real path) and profiles.watch_file (plain, by
    the folder's set path). Called once the key opens, before anything looks for those files: one not found would be taken
    for nobody's, and the start's clean-ups would delete it. A path outside the folder stays; without a note of where the
    folder was (FOLDER_META), all do. So does one its key doesn't open: it's found by nobody, wherever it is. The paths and
    the note change in one transaction. While the database isn't sound, what can be read of it follows and the note stays as it
    is, so that the next sound start moves what this one didn't see."""
    if not config.PHONE:
        return
    here, was = _folder_paths(), _folders_noted(db)
    if was == here:
        return
    with dbm.transaction(db):
        for table, col, folder, seal in (("documents", "path", here[0], crypto.enc), ("profiles", "watch_file", here[-1], str)):
            for r in db.execute(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL").fetchall():
                try:
                    path = crypto.dec(r[1])
                except (crypto.KeyError_, ValueError):
                    continue
                if _place_in(path, here) is not None and os.path.lexists(path):   # moved already, by a start that kept the note
                    continue
                if (rel := _place_in(path, was)) is not None:
                    db.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (seal(os.path.join(folder, rel)), r[0]))
        if sound():
            dbm.meta_set(db, FOLDER_META, json.dumps(here))


def on_start(db):
    """The lifespan's call: in phone mode, the built-in person made if they aren't there yet, their password random and
    never kept or shown. One whose row was lost is made again with the id they had, which their records go by, and that's noted
    as a loss first: said, and nothing cleared (may_clear). A second one is never made over records: while nothing says who the
    person was, a database that isn't sound, or whose rows name anyone, stops the start (DAMAGED_SAID), and one that couldn't
    be checked is checked again first (sound). Checked again in the same transaction that the data is nobody else's. Last of all, with the
    data open, what the start itself changed is told from what's new since the last backup (phone_backup.start_ends), and
    what a restore replaced is deleted (phone_backup.opened)."""
    if not config.PHONE:
        return
    from . import phone_backup, phone_damage
    sound(mend=True)
    if phone_damage.no_person(db) and not phone_damage.note(db, phone_damage.Left({}, False, False, {"users"})):
        raise sqlite3.DatabaseError(DAMAGED_SAID)   # (with them back, nothing would say later that anything was lost)
    with dbm.transaction(db):
        if _not_own(db):
            raise SystemExit(NOT_OWN_SAID)
        if not db.execute("SELECT 1 FROM users NOT INDEXED").fetchone():
            if (uid := person_id(db)) is None:
                stop_unless_sound()
                if phone_damage.named(db):
                    raise sqlite3.DatabaseError(DAMAGED_SAID)
            try:
                made = accounts.create(db, PERSON, password=secrets.token_urlsafe(32), uid=uid)[0]
            except accounts.AccountError:   # the name is taken where nobody is: by its index, not made again beside another fault
                raise sqlite3.DatabaseError(DAMAGED_SAID) from None
            dbm.meta_set(db, PERSON_META, str(made))
    clean_up(lambda: phone_backup.start_ends(db))
    phone_backup.opened()
    clean_up(lambda: phone_damage.opened(db))


def stop_unless_sound():
    """Raises SQLite's DatabaseError, which stops the start, where the database has a fault, or couldn't be checked."""
    if faulty():
        raise sqlite3.DatabaseError(DAMAGED_SAID)
    if not sound():
        raise sqlite3.OperationalError(UNCHECKED_SAID)


def session(db):
    """Phone mode's session for every request let through: the built-in person, made up on each one (no cookie, no
    session row). verified_at is None, so whatever asks for a fresh sign-in is refused, but for a
    route phone mode opens (main.fresh). Raises PhoneBroken, logged,
    unless phone mode is on and meta phone_person names an enabled account that isn't an admin."""
    def broken(why):
        log.error("phone mode: the person isn't as it made them: %s", why)
        raise PhoneBroken(why)
    if not config.PHONE:
        broken("phone mode is off")
    uid = person_id(db)
    u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() if uid is not None else None
    if u is None:
        broken("no such account")
    if u["disabled"] or u["is_admin"]:
        broken("the account is disabled or an admin")
    now = dbm.now()
    return {**dict(u), "sid": 0, "s_created": now, "last_seen": now, "expires": now + SESSION_SECONDS, "verified_at": None,
            "idp_mfa": 0, "stepped_at": None, "device_hash": None}
