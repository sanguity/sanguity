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
import contextlib, json, logging, os, secrets, sqlite3, sys, zipfile

from fastapi.responses import JSONResponse

from . import atrest, config, crypto, cycle_tracking, db as dbm, phone, phone_backup, records, watch_store
from .plainwords import cut, line

SAID = "Some of {}'s records can't be read, so they can't be shown. Save what can be read, or bring back a backup."
NAME_MOST = 80
WATCH = "watch"   # said as if it were a table: the watch summary and the cycle records, which are files
# read whole for any profile: what its rows are found or named by
WHOLE = ("meta", "users")
# a row without this field is still of use
SPARED = frozenset((("events", "detail"), ("events", "cost"), ("imports", "note"), ("imports", "name"), ("activity", "detail"),
                    ("users", "totp_secret"), ("users", "totp_pending")))
# what a damaged database or file raises as it's read and packed
ERRORS = (sqlite3.DatabaseError, crypto.KeyError_, OSError, ValueError, TypeError, AttributeError, LookupError, ArithmeticError, zipfile.BadZipFile)
log = logging.getLogger("sanguity")

_met = set()   # the profiles whose record that can't be read has been met since the app opened


class Stopped(Exception):
    """The person stopped it."""


def begins():
    """As the engine starts."""
    _met.clear()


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
    """Reads tables past what's damaged in them. hurt: those with a row or a page that couldn't be read."""
    def __init__(self, db, stop=lambda: False):
        self.db, self.stop, self.hurt = db, stop, set()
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
                    at = r[0]
                    self.left -= 8 + sum(len(v) for v in r if isinstance(v, (str, bytes)))
                    yield tuple(r)[1:]
                    if self.left <= 0:
                        break
                else:
                    return
            except sqlite3.DatabaseError as e:
                if phone_backup._is_full(e):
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
        except sqlite3.DatabaseError:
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
    """Whether there's any: no further than the first."""
    got = next(_unread(db, pid, None), None) is not None
    (_met.add if got else _met.discard)(pid)
    return got


def met(db):
    """Whether a record that can't be read was met since the app opened, and is still there."""
    there = {r[0] for r in db.execute("SELECT id FROM profiles")} if _met else ()
    _met.intersection_update(there)
    return any([any_unread(db, pid) for pid in sorted(_met)])


def answer(scope, e):
    """What a route that names a profile answers in place of the unexpected error e where something of that profile can't be
    read: 409, with "damaged": true, for the app to offer the export and a backup. None where that isn't why, or it isn't theirs.
    It looks only then, so it costs nothing while all is well."""
    pid = str((scope.get("path_params") or {}).get("pid") or "")
    if not config.PHONE or not pid.isdecimal() or len(pid) > 18:
        return None
    pid = int(pid)
    try:
        with contextlib.closing(dbm.connect()) as db:
            if not db.execute("SELECT 1 FROM memberships WHERE profile_id=? AND user_id=?", (pid, phone.person_id(db))).fetchone():
                return None
            if not any_unread(db, pid):
                return None
            name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0]
    except ERRORS:   # not even that: the error stays what it was
        return None
    log.error("a profile's records can't all be read: %s", type(e).__name__)
    return JSONResponse({"detail": SAID.format(cut(line(name), NAME_MOST)), "damaged": True}, status_code=409)


@contextlib.contextmanager
def readable(db, pid, path="", stop=lambda: False):
    """(a database with what can be read of the profile, the tables that weren't all readable), at path, or a temporary one of
    SQLite's own. What's made of its rows is kept as no answer of the app's."""
    with contextlib.closing(sqlite3.connect(path, isolation_level=None, check_same_thread=False, factory=dbm.Connection)) as to:
        to.row_factory = sqlite3.Row
        try:
            yield to, Rescue(db, to, pid, stop).lost
        finally:
            records.forget(pid)


class Rescue:
    """What can be read of a profile's rows, and of the few no profile's that its export needs, copied to a database of its own
    as they're kept. lost: the tables with rows that weren't all readable."""
    def __init__(self, db, to, pid, stop):
        self.to, self.pid, self.read = to, pid, Reader(db, stop)
        self.lost = self.read.hurt
        to.execute("PRAGMA journal_mode=OFF")
        to.execute("PRAGMA synchronous=OFF")
        to.execute("PRAGMA ignore_check_constraints=ON")
        made = db.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'").fetchall()
        tables = [r["name"] for r in made if r["type"] == "table"]
        for r in made:
            if r["type"] == "table":
                to.execute(r["sql"])
        self.known = {r[0] for r in self.read.rows("profiles", "id")}
        to.execute("BEGIN")
        for t in tables:
            self._copy(t)
        self._imports()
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
        for r in self.read.rows(table):
            if at is not None and r[at] != self.pid:
                if r[at] is None:
                    if table != "settings":   # (a person's own, such as their units)
                        continue
                else:
                    if r[at] not in self.known:   # nobody's: whose it was can't be read
                        self.lost.add(table)
                    continue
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


def left_out(db, pid, wrong):
    """The tables whose index, one of the wrong ones, has a row of the profile's that the table itself doesn't: it's gone from
    there. None where that can't be told."""
    out, read = set(), Reader(db)
    try:
        for name in sorted(wrong):
            (table, sql), = db.execute("SELECT tbl_name, sql FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchall()
            if table in out:
                continue
            cols = [r[2] for r in db.execute(f'PRAGMA index_info("{name}")')]
            if None in cols:   # (of an expression)
                return None
            what = ", ".join(("rowid", *(f'"{c}"' for c in cols)))
            only = sql[sql.upper().index(" WHERE "):] if sql and " WHERE " in sql.upper() else ""
            there, most = {tuple(r) for r in read.rows(table, what)}, 0
            for r in db.execute(f'SELECT {what} FROM "{table}" INDEXED BY "{name}"{only}'):
                most += 1
                if most > read.left:   # round and round
                    return None
                if tuple(r) not in there and ("profile_id" not in cols or r["profile_id"] == pid):
                    out.add(table)
                    break
    except (sqlite3.DatabaseError, ValueError):
        return None
    return out
