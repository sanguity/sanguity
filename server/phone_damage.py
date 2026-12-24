"""What a phone's damaged database still gives, and what's said when a record can't be read. In phone mode only: a phone has
nobody to repair it by hand, and one record that doesn't open must never close the way to the others, to the export or to a
backup.

- unread: which tables have something of a profile that can't be read: a sealed field that doesn't open, a row or a page.
- readable: the profile's rows that can be read, as a database of their own (Rescue), for the export and for More.
- answer: what a route that names a profile answers instead of an unexpected error, where that profile has such a record.

A damaged page can give the same rows for ever, or another's, without an error of SQLite's. So a table is read in the order
of its rows' numbers, one that isn't above the last is damage, and all that's read has a limit (Reader). A field is sealed or
it's damage: on a phone nothing is kept in plain.

Nothing here logs or answers a value or a path; a log line has an error's kind alone.
"""
import contextlib, errno, json, logging, os, secrets, sqlite3, sys, zipfile

from fastapi.responses import JSONResponse

from . import atrest, config, crypto, cycle_tracking, db as dbm, phone, phone_backup, records, watch_store
from .plainwords import cut, line
from .tracebacks import chain

SAID = "Some of {}'s records can't be read, so they can't be shown. Save what can be read, or bring back a backup."
SOME_SAID = "Some of the records on this phone can't be read, so these can't be shown. Save what can be read, or bring back a backup."   # whose isn't known
NAME_MOST = 80
WATCH = "watch"   # said as if it were a table: the watch summary and the cycle records, which are files
# read whole for any profile: what its rows are found or named by
WHOLE = ("meta", "users")
# passed over by their readers on a phone, and said where they belong: Medications (its "damaged"), phone.told and the fields
PASSED_OVER = frozenset(("med_reminders", "settings"))
LOST_META = "phone.lost"   # meta, plain: {"tables": {profile id: [tables]}, "unsure": [profile ids]}: what mended indexes had alone (note)
# a row without this field is still of use
SPARED = frozenset((("events", "detail"), ("events", "cost"), ("imports", "note"), ("imports", "name"), ("activity", "detail"),
                    ("users", "totp_secret"), ("users", "totp_pending")))
# what a damaged database or file raises as it's read and packed
ERRORS = (sqlite3.DatabaseError, crypto.KeyError_, OSError, ValueError, TypeError, AttributeError, LookupError, ArithmeticError, zipfile.BadZipFile)
log = logging.getLogger("sanguity")

_met = set()   # the profiles whose record that can't be read has been met since the app opened
_gone = set()   # those that this opening's check found to have lost some (note)


def passing(e):
    """Whether e is the phone's state at that moment, not a damaged record: a full disk, a lock, too little memory, too many
    open files, a query that was stopped. It keeps its own error."""
    return any(isinstance(x, MemoryError) or phone_backup._is_full(x) or isinstance(x, OSError) and x.errno in (errno.ENOMEM, errno.EMFILE, errno.ENFILE)
               or isinstance(x, sqlite3.Error) and (getattr(x, "sqlite_errorcode", None) or 0) & 0xff in (
                   sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_NOMEM, sqlite3.SQLITE_INTERRUPT) for x in chain(e))


def is_damage(db, pid, e):
    """Whether the error e is one of damage: SQLite says so, something of the profile can't be read, or the database has a fault,
    such as a row that an index has and its table lost. Never one that's passing."""
    if passing(e):
        return False
    if any(isinstance(x, sqlite3.Error) and phone_backup._corrupt(x) for x in chain(e)) or any_unread(db, pid) or _faulty(db):
        _met.add(pid)
        return True
    return any(isinstance(x, crypto.KeyError_) for x in chain(e)) and bool(unread(db, pid, PASSED_OVER))


def _faulty(db):
    try:
        return phone._wrong_indexes(db) != set()
    except sqlite3.DatabaseError as e:
        if passing(e):
            raise
        return True


class Stopped(Exception):
    """The person stopped it."""


def begins():
    """As the engine starts, before its check of the database."""
    _met.clear()
    _gone.clear()


def opens(value):
    """Whether a sealed field, as it's kept, can be opened. None is no field."""
    if value is None:
        return True
    try:
        if not value.startswith(crypto.FIELD):
            return False
        crypto.dec(value)
        return True
    except (crypto.KeyError_, ValueError, TypeError, AttributeError):
        return False


def file_opens(path, stop=lambda: False):
    """Whether a file of the profile's is there, sealed, and can be read to its end."""
    if not os.path.isfile(path) or not crypto.file_is_encrypted(path):
        return False
    try:
        for _ in crypto.iter_file(path):
            if stop():
                raise Stopped
    except (OSError, crypto.KeyError_, ValueError):
        return False
    return True


def watch_opens(db, pid):
    """Whether the profile's watch summary, and the cycle records while they're kept, can be read, as far as they're there."""
    try:
        watch_store.load(db, pid)
        folder = cycle_tracking.imported_dir(pid)
        return (not os.path.isdir(folder) or not cycle_tracking.is_on(db, pid)
                or all(file_opens(os.path.join(folder, n)) for n in os.listdir(folder) if n.endswith(".json")))
    except ERRORS:
        return False


class Reader:
    """Reads tables past what's damaged in them. hurt: those with a row or a page that couldn't be read. at: the last row's rowid."""
    def __init__(self, db, stop=lambda: False):
        self.db, self.stop, self.hurt, self.at = db, stop, set(), None
        # all that's in the database is less than this, so what's more is the same page again and again
        self.left = 2 * sum(phone._size(config.DB_PATH + end) for end in ("", "-wal")) + (1 << 20)

    def _next(self, table, what, after):
        """The table's rows after that rowid, as SQLite reads them: from the table alone, no index."""
        return self.db.execute(f'SELECT rowid, {what} FROM "{table}" NOT INDEXED WHERE rowid > ? ORDER BY rowid', (after,))

    def rows(self, table, what="*"):
        """The rows that can be read. Where one can't, or its page, the next that can is looked for: further and further on, then
        back to the first."""
        at = -sys.maxsize - 1
        while self.left > 0:
            try:
                for r in self._next(table, what, at):
                    if r[0] <= at:   # a page that isn't the next one
                        break
                    self.at = at = r[0]
                    self.left -= 8 + sum(len(v) for v in r if isinstance(v, (str, bytes)))
                    yield tuple(r)[1:]
                    if self.left <= 0:
                        break
                else:
                    return
            except sqlite3.DatabaseError as e:
                if passing(e):
                    raise
            if self.stop():
                raise Stopped
            self.hurt.add(table)
            self.left -= 1000   # (looking for the next takes its time too)
            bad, step = max(at, -1), 1
            while not self._reads(table, what, bad + step):
                if bad + step > 1 << 61:
                    return
                bad, step = bad + step, step * 2
            good = bad + step
            while good - bad > 1:
                middle = (good + bad) // 2
                bad, good = (bad, middle) if self._reads(table, what, middle) else (middle, good)
            at = good
        self.hurt.add(table)

    def _reads(self, table, what, after):
        try:
            r = self._next(table, what, after).fetchone()
            return r is None or r[0] > after
        except sqlite3.DatabaseError as e:
            if passing(e):
                raise
            return False

    def columns(self, table):
        return [r[1] for r in self.db.execute(f'PRAGMA table_info("{table}")')]


def _unread(db, pid, tables):
    """Each table (or WATCH) with something of the profile's that can't be read, as it's found."""
    read = Reader(db)
    for table in dict.fromkeys(t for t, _, _ in atrest.FIELDS):
        cols = read.columns(table)
        if (tables is not None and table not in tables) or "profile_id" not in cols:
            continue
        sealed = [c for t, _, c in atrest.FIELDS if t == table]
        whose = "user_id" if table == "settings" else "NULL"   # (the person's own settings, such as their units, are read with the profile's)
        for r in read.rows(table, ", ".join(("profile_id", whose, *sealed))):
            if (r[0] == pid or r[0] is None and r[1] is not None) and not all(map(opens, r[2:])):
                yield table
                break
        if table in read.hurt:
            yield table
    if (tables is None or WATCH in tables) and not watch_opens(db, pid):
        yield WATCH


def unread(db, pid, tables=None):
    """The tables, of these or of all, with something of the profile's that can't be read."""
    got = set(_unread(db, pid, tables))
    if got:
        _met.add(pid)
    return got


def any_unread(db, pid):
    """Whether there's any but in PASSED_OVER, which closes nothing: no further than the first."""
    try:
        got = next(_unread(db, pid, {WATCH, *(t for t, _, _ in atrest.FIELDS)} - PASSED_OVER), None) is not None
    except sqlite3.DatabaseError as e:   # not even a table's columns
        if passing(e):
            raise
        got = True
    (_met.add if got else _met.discard)(pid)
    return got


def met(db):
    """Whether damage was met since the app opened, and is still there."""
    here = {r[0] for r in db.execute("SELECT id FROM profiles")} if _met or _gone else ()
    _met.intersection_update(here)
    _gone.intersection_update(here)
    if _gone:
        return True
    there = _met and _faulty(db)
    return any([any_unread(db, pid) or there for pid in sorted(_met)]) or there


def answer(scope, method, e):
    """What a route that names a profile answers in place of the unexpected error e where that's damage (is_damage): 409, with
    "damaged": true, for the app to offer the export and a backup. Without a name where the damage is in what says whose the
    profile is. None where e isn't damage, or the profile isn't theirs. It looks only then, so it costs nothing while all is well."""
    pid = str((scope.get("path_params") or {}).get("pid") or "")
    if not config.PHONE or not pid.isdecimal() or len(pid) > 18:
        return None
    pid, name = int(pid), None
    try:
        with contextlib.closing(dbm.connect()) as db:
            if not is_damage(db, pid, e):
                return None
            with contextlib.suppress(*ERRORS):
                r = db.execute("SELECT p.name FROM profiles p JOIN memberships m ON m.profile_id = p.id WHERE p.id=? AND m.user_id=?",
                               (pid, phone.person_id(db))).fetchone()
                if r:
                    name = cut(line(r[0]), NAME_MOST)
                elif not _faulty(db):
                    return None
    except (*ERRORS, MemoryError):   # not even that can be asked: the error stays what it was
        return None
    log.error("%s %s: a profile's records can't all be read: %s", method, getattr(scope.get("route"), "path", ""), type(e).__name__)
    return JSONResponse({"detail": SAID.format(name) if name else SOME_SAID, "damaged": True}, status_code=409)


@contextlib.contextmanager
def readable(db, pid, path="", stop=lambda: False):
    """(a database with what can be read of the profile, the Rescue that says what couldn't be), at path, or a temporary one of
    SQLite's own. What's made of its rows is kept as no answer of the app's."""
    with contextlib.closing(sqlite3.connect(path, isolation_level=None, check_same_thread=False, factory=dbm.Connection)) as to:
        to.row_factory = sqlite3.Row
        try:
            yield to, Rescue(db, to, pid, stop)
        finally:
            records.forget(pid)


class Rescue:
    """What can be read of a profile's rows, and of the few no profile's that its export needs, copied to a database of its own
    as they're kept. lost: the tables with rows of the profile's that couldn't be read. unsure: whether there may be others: a
    page was lost, and nothing tells whose it was."""
    def __init__(self, db, to, pid, stop):
        self.to, self.pid, self.read = to, pid, Reader(db, stop)
        self.lost, self.unsure = set(), False
        to.execute("PRAGMA journal_mode=OFF")
        to.execute("PRAGMA synchronous=OFF")
        to.execute("PRAGMA ignore_check_constraints=ON")
        made = db.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'").fetchall()
        tables = [r["name"] for r in made if r["type"] == "table"]
        for r in made:
            if r["type"] == "table":
                to.execute(r["sql"])
        self.known = {r[0] for r in self.read.rows("profiles", "id")}
        self.kept = {}   # each table's rows that were read as the profile's, by rowid
        to.execute("BEGIN")
        for t in tables:
            self._copy(t)
        self._imports()
        for t in sorted(self.read.hurt):
            missing = _lacks(db, t, self.pid, self.kept.get(t, ()), self.read.left) if t in self.kept else None
            if missing:
                self.lost.add(t)
            self.unsure = self.unsure or missing is None
        # another age than the profile's own, so that nothing kept of its records (records._entry) is taken for these, nor these for it
        to.execute("UPDATE profiles SET created=?", (-secrets.randbelow(1 << 40) - 1,))
        to.execute("COMMIT")
        for r in made:   # last: a damaged table may hold a key twice
            if r["type"] == "index":
                with contextlib.suppress(sqlite3.IntegrityError):
                    to.execute(r["sql"])

    def _copy(self, table):
        cols = self.read.columns(table)
        if table != "profiles" and "profile_id" not in cols and table not in WHOLE:
            return   # no profile's, and nothing the export reads
        at = cols.index("id" if table == "profiles" else "profile_id") if table not in WHOLE else None
        sealed = [cols.index(c) for t, _, c in atrest.FIELDS if t == table]
        put = f'INSERT OR IGNORE INTO "{table}" VALUES({",".join("?" * len(cols))})'
        kept = self.kept.setdefault(table, set())
        for r in self.read.rows(table):
            if at is not None and r[at] != self.pid:
                if r[at] is None:
                    if table != "settings":   # (a person's own, such as their units)
                        continue
                else:
                    if r[at] not in self.known:   # nobody's: whose it was can't be read
                        self.read.hurt.add(table)
                    continue
            kept.add(self.read.at)
            if (r := self._opened(table, cols, sealed, r)) is not None and self.to.execute(put, r).rowcount < 1:   # not what such a row is
                self.lost.add(table)

    def _opened(self, table, cols, sealed, row):
        """The row where its sealed fields open; without its details or its cost where only those don't; None where it's no use."""
        for i in sealed:
            if not opens(row[i]):
                self.lost.add(table)
                if table == "imports" and cols[i] == "meta":   # its records are found by it
                    row = (*row[:i], crypto.enc("{}"), *row[i + 1:])
                elif (table, cols[i]) in SPARED:
                    row = (*row[:i], None, *row[i + 1:])
                else:
                    return None
        return row

    def _imports(self):
        """An import for each that records name and that couldn't be read, so they still have one."""
        self.to.execute("""INSERT INTO imports(id, profile_id, at, origin, format, meta) SELECT DISTINCT import_id, ?, 0, 'upload', 'sanguity', ? FROM
                           (SELECT import_id FROM events UNION SELECT import_id FROM series UNION SELECT import_id FROM results)
                           WHERE import_id NOT IN (SELECT id FROM imports)""", (self.pid, crypto.enc("{}")))


def _entries(db, table, name, what, most, where="", args=()):
    """The rows index name has, as (rowid, what's columns), read from it alone. ValueError once there are more than most: round and
    round a damaged page."""
    for n, r in enumerate(db.execute(f'SELECT rowid, {what} FROM "{table}" INDEXED BY "{name}"{where}', args)):
        if n > most:
            raise ValueError("an index with no end")
        yield tuple(r)


def _whose_indexes(db, table):
    """The table's indexes that tell whose each row is: {name: columns}."""
    out = {}
    for r in db.execute(f'PRAGMA index_list("{table}")').fetchall():
        cols = [c[2] for c in db.execute(f'PRAGMA index_info("{r[1]}")')]
        if "profile_id" in cols and None not in cols and not r[4]:   # (not of an expression, nor of some rows alone)
            out[r[1]] = cols
    return out


def _lacks(db, table, pid, kept, most):
    """Whether the table's indexes have a row of the profile's that isn't among those read, by rowid; None where none tells."""
    lost = None
    for name in _whose_indexes(db, table):
        try:
            got = {r[0] for r in _entries(db, table, name, "profile_id", most) if r[1] == pid} - set(kept)
        except (sqlite3.DatabaseError, ValueError):
            continue
        lost = got if lost is None else lost & got
    return None if lost is None else bool(lost)


def left_out(db, wrong):
    """What a table lost that its indexes, some of them wrong, still have: ({profile id: {table}}, whether there may be more).
    A row that no longer has the values an index has for it is lost too. Of tables with rows of profiles alone."""
    out, unsure, read = {}, False, Reader(db)
    for table in sorted({t for t, name in db.execute("SELECT tbl_name, name FROM sqlite_master WHERE type='index'") if name in wrong}):
        gone, found, whose = None, set(), {}
        try:
            if "profile_id" not in read.columns(table):
                continue   # no profile's
            whose = _whose_indexes(db, table)
            for name in wrong if not whose else ():   # none tells whose a row is, but whether each is there
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=? AND tbl_name=? AND sql NOT LIKE '% WHERE %'", (name, table)).fetchone():
                    there = {r[0] for r in read.rows(table, "rowid")}
                    unsure = unsure or any(r[0] not in there for r in _entries(db, table, name, "rowid", max(read.left, 0)))
                gone = gone or set()
            for name, cols in whose.items():
                what = ", ".join(f'"{c}"' for c in cols)
                there = {r[0]: r for r in read.rows(table, f"rowid, {what}")}
                entries, at = list(_entries(db, table, name, what, max(read.left, 0))), cols.index("profile_id") + 1
                lacks = {(r[0], r[at]) for r in entries if r[0] not in there}
                gone = lacks if gone is None else gone & lacks   # an index can be the damaged one: the others then agree with the table
                found |= {r[at] for r in entries if r[0] in there and there[r[0]] != r}
        except (sqlite3.DatabaseError, ValueError) as e:
            if passing(e):
                raise
            gone = None
        unsure = unsure or gone is None
        for pid in found | {p for _, p in gone or ()}:
            if type(pid) is int:
                out.setdefault(pid, set()).add(table)
    return out, unsure


def note(db, lost):
    """Keep what left_out gave, with what was noted before: once the index is made again nothing else tells. False if it can't be."""
    tables, unsure = lost
    try:
        if tables or unsure:
            was, before = noted(db)
            here = {r[0] for r in db.execute("SELECT id FROM profiles NOT INDEXED")}
            _gone.update(here if unsure else tables)
            every = {str(p): sorted(was.get(p, set()) | tables.get(p, set())) for p in sorted(was.keys() | tables.keys())}
            dbm.meta_set(db, LOST_META, json.dumps({"tables": every, "unsure": sorted(before | (here if unsure else set()))}))
            db.commit()
        return True
    except sqlite3.Error as e:
        log.error("what a table lost couldn't be noted: %s", type(e).__name__)
        with contextlib.suppress(sqlite3.Error):
            db.rollback()
        return False


def noted(db):
    """({profile id: {table}}, {the ids of the profiles that may have lost others}) of LOST_META; nothing for a value this didn't
    write (a restored file's may hold anything)."""
    r = db.execute("SELECT v FROM meta NOT INDEXED WHERE k=?", (LOST_META,)).fetchone()
    try:
        got = json.loads(r[0]) if r else {}
        return ({int(p): {str(t) for t in ts} for p, ts in got.get("tables", {}).items()}, {int(p) for p in got.get("unsure", ())})
    except (ValueError, TypeError, AttributeError, RecursionError):
        return {}, set()


def removing(copies):
    """A profile is about to go: the copies of the database made before an update have it too, and the update has worked, as the app
    is open. They go first, so that a stop part-way leaves none of it unsaid."""
    for path in copies:
        for end in ("", "-journal", "-wal", "-shm"):
            with contextlib.suppress(FileNotFoundError):
                os.remove(path + end)


def empty_log(db, wait=1000):
    """The database's write-ahead log emptied, which keeps in plain what was deleted; what still reads there leaves it for the
    next start (main.lifespan)."""
    with contextlib.suppress(sqlite3.Error):
        db.execute(f"PRAGMA busy_timeout={wait}")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
