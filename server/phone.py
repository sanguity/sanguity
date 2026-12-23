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
What the start prints is for a server's log, and names its folders: quiet_start leaves it out.
Nothing contacts the outside (net.py), and only the import worker runs (main.background_workers).
"""
import contextlib, errno, functools, logging, os, secrets, sqlite3, sys, threading, time, urllib.parse

from . import accounts, config, crypto, db as dbm

PERSON = "phone"   # the built-in person's username
PERSON_META = "phone_person"   # the meta row naming them, by account id
SESSION_SECONDS = 7200   # what a request's session says it has left: made anew with each one, so it never runs out
NOT_OWN_SAID = "Phone mode runs only on the phone app's own data. This folder has other accounts."
BOTH_SAID = "Phone mode and demo mode can't both be on."
SERVER_SAID = "Phone mode runs only inside the phone app, never as a server. Take SANGUITY_PHONE out of the environment."
COPY_DAYS = 30   # how long the copy made before an update stays
log = logging.getLogger("sanguity")


class PhoneBroken(RuntimeError):
    """The person isn't as on_start made them: the request answers 500 (fail closed), never another account."""


class Newer(SystemExit):
    """The start stops because a newer version of the app wrote the database. The phone app tells it from other stops by
    why."""
    why = "newer"


def _person_id(db):
    v = dbm.meta_get(db, PERSON_META)
    return int(v) if v and v.isdigit() else None


def _not_own(db):
    """Whether the data is anyone else's: an account that isn't the built-in person; or, while no person is recorded, a
    setup code waiting or any profile (a server's install whose first account isn't made yet)."""
    uid = _person_id(db)
    if db.execute("SELECT 1 FROM users WHERE id IS NOT ? LIMIT 1", (uid,)).fetchone():
        return True
    return uid is None and bool(dbm.meta_get(db, "setup_code") or db.execute("SELECT 1 FROM profiles LIMIT 1").fetchone())


def _opened(mode, path=None):
    """The database (or the one at path), to be closed after a with, opened in mode (SQLite's: "ro", or "rw", which
    never makes one)."""
    db = sqlite3.connect(f"file:{urllib.parse.quote(path or config.DB_PATH)}?mode={mode}", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    return contextlib.closing(db)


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


def check_install():
    """Stop the start (exit code 1) beside demo mode, on a newer version's database (Newer) or on data that isn't the
    phone app's own (_not_own), before any schema step. The database is read without writing to it, but for one case: a
    process killed in the middle of a write can leave a journal, which SQLite undoes that write from before anything can
    be read, and only a connection that may write can. It's then opened so, and that undoing is all that's written. One
    that can't be read stops the start with SQLite's error."""
    if config.DEMO:
        raise SystemExit(BOTH_SAID)
    if not os.path.exists(config.DB_PATH):
        return
    try:
        _own_or_stop("ro")
    except sqlite3.OperationalError as e:
        if e.sqlite_errorcode != sqlite3.SQLITE_READONLY_ROLLBACK:
            raise
        _own_or_stop("rw")


def holds_records():
    """Whether the data folder has a profile, or a database that can't be read, which may: the phone app makes a new key
    only where this says no. Needs no key, and writes nothing."""
    try:
        os.stat(config.DB_PATH)
        with _opened("ro") as db:
            return bool(db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()   # none: stopped before its first step
                        and db.execute("SELECT 1 FROM profiles LIMIT 1").fetchone())
    except (FileNotFoundError, NotADirectoryError):
        return False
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
    hasn't got there; else 0, as for no copy, one that can't be read and one that doesn't say."""
    if not os.path.exists(copy):
        return 0
    try:
        with _opened("rw", copy) as db:   # rw: a stop while its application_id was written is undone first
            to = db.execute("PRAGMA application_id").fetchone()[0]
            return to if _version(db) <= live < to else 0
    except sqlite3.Error:
        return 0


def copy_before_update():
    """After check_install: a database this version has schema steps for is copied to DATA_DIR/before-update.db first,
    in place of the last such copy once it's whole. But the copy of an update that never finished stays, whatever its
    age, until one has, by this version or a later one: the database is part-updated by then. Any other is deleted once
    older than COPY_DAYS. Raises OSError (ENOSPC) with no room for it, the database and the last copy as they were."""
    copy, newest = os.path.join(config.DATA_DIR, "before-update.db"), len(dbm.SCHEMA)
    part = copy + ".part"
    parts = [part + end for end in ("", "-journal", "-wal", "-shm")]
    _remove(*parts)   # a stop part-way left them; SQLite would play an old journal into the new copy
    live = 0   # none, or nothing in it yet
    if os.path.exists(config.DB_PATH):
        with _opened("ro") as db:
            live = _version(db)
    going = _unfinished(copy, live)
    with contextlib.suppress(FileNotFoundError):
        if not going and os.stat(copy).st_mtime < time.time() - COPY_DAYS * 86400:
            _remove(copy)
    if not 0 < live < newest:
        return
    try:
        if going:
            if going < newest:   # a later version carries on: its update is the one to finish now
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
        _remove(*parts)
        if getattr(e, "errno", None) == errno.ENOSPC or getattr(e, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)) from None   # without the path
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


def quiet_start(lifespan):
    """The app's lifespan with its start-up quiet in phone mode (_quiet); in any other, as it is."""
    @contextlib.asynccontextmanager
    @functools.wraps(lifespan)
    async def run(app):
        async with contextlib.AsyncExitStack() as running:
            with _quiet() if config.PHONE else contextlib.nullcontext():
                await running.enter_async_context(lifespan(app))
            yield
    return run


def on_start(db):
    """The lifespan's call: in phone mode, the built-in person made if they aren't there yet, their password random and
    never kept or shown. Checked again in the same transaction that the data is nobody else's."""
    if not config.PHONE:
        return
    with dbm.transaction(db):
        if _not_own(db):
            raise SystemExit(NOT_OWN_SAID)
        if not db.execute("SELECT 1 FROM users").fetchone():
            dbm.meta_set(db, PERSON_META, str(accounts.create(db, PERSON, password=secrets.token_urlsafe(32))[0]))


def session(db):
    """Phone mode's session for every request let through: the built-in person, made up on each one (no cookie, no
    session row). verified_at is None, so whatever asks for a fresh sign-in is refused. Raises PhoneBroken, logged,
    unless phone mode is on and meta phone_person names an enabled account that isn't an admin."""
    def broken(why):
        log.error("phone mode: the person isn't as it made them: %s", why)
        raise PhoneBroken(why)
    if not config.PHONE:
        broken("phone mode is off")
    uid = _person_id(db)
    u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() if uid is not None else None
    if u is None:
        broken("no such account")
    if u["disabled"] or u["is_admin"]:
        broken("the account is disabled or an admin")
    now = dbm.now()
    return {**dict(u), "sid": 0, "s_created": now, "last_seen": now, "expires": now + SESSION_SECONDS, "verified_at": None,
            "idp_mfa": 0, "stepped_at": None, "device_hash": None}
