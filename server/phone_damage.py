"""What a phone's damaged database still gives, and what's said when a record can't be read. In phone mode only: a phone has
nobody to repair it by hand, and one record that doesn't open must never close the way to the others, to the export or to a
backup.

- unread: which tables have something of a profile that can't be read: a sealed field that doesn't open, a row or a page.
- readable: the profile's rows that can be read, as a database of their own (Rescue), for the export and for More.
- answer: what a route that names a profile answers instead of an unexpected error, where that profile has such a record.
- left_out and note: what a table lost, kept in the database before its indexes are made again: the export says it, and
  nothing is deleted by what such a database says (phone.may_clear). A person who may be missing is said once (person_said), that records are damaged
  at each opening while the note is there, unless what was lost is no record of theirs (_theirs).
- clear_copies: a removed profile's records in the copies from before an update, gone once the removal has worked.

A damaged page can give the same rows for ever, or another's, without an error of SQLite's. So a table is read in the order
of its rows' numbers, one that isn't above the last is damage, and all that's read has a limit (Reader). A field is sealed or
it's damage: on a phone nothing is kept in plain.

Nothing here logs or answers a value or a path; a log line has an error's kind alone.
"""
import bisect, collections, contextlib, errno, json, logging, os, secrets, sqlite3, sys, zipfile

from fastapi.responses import JSONResponse

from . import atrest, config, crypto, cycle_tracking, db as dbm, phone, phone_backup, records, watch_store
from .plainwords import cut, line
from .tracebacks import chain

SAID = "Some of {}'s records can't be read, so they can't be shown. Save what can be read, or bring back a backup."
SOME_SAID = "Some of the records on this phone can't be read, so these can't be shown. Save what can be read, or bring back a backup."   # whose isn't known
NOT_REMOVED_SAID = "Some of {}'s records can't be read, so nothing was removed. Save what can be read, or bring back a backup."
NOT_REMOVED_SOME = "Some of the records on this phone can't be read, so nothing was removed. Save what can be read, or bring back a backup."
NOT_UNDONE_SAID = "Some of {}'s records can't be read, so nothing of this import was undone. Save what can be read, or bring back a backup."
NOT_UNDONE_SOME = "Some of the records on this phone can't be read, so nothing of this import was undone. Save what can be read, or bring back a backup."
NOT_ADDED_SAID = "Some of {}'s records can't be read, so these files couldn't be added. Nothing was saved. Save what can be read, or bring back a backup."
NOT_ADDED_SOME = ("Some of the records on this phone can't be read, so these files couldn't be added. Nothing was saved. Save what can be read, or "
                  "bring back a backup.")
NOT_SCANNED_SAID = "Some of {}'s records can't be read, so these pages weren't saved. Save what can be read, or bring back a backup."
NOT_SCANNED_SOME = "Some of the records on this phone can't be read, so these pages weren't saved. Save what can be read, or bring back a backup."
NOT_CHANGED_SAID = "Some of {}'s records can't be read, so nothing was changed. Save what can be read, or bring back a backup."
NOT_CHANGED_SOME = "Some of the records on this phone can't be read, so nothing was changed. Save what can be read, or bring back a backup."
NOT_SURE_ADDED_SAID = "Some of {}'s records can't be read, so this medication may not be saved. Save what can be read, or bring back a backup."
NOT_SURE_ADDED_SOME = "Some of the records on this phone can't be read, so this medication may not be saved. Save what can be read, or bring back a backup."
OWN_WORDS = {("DELETE", "/api/profiles/{pid}"): (NOT_REMOVED_SAID, NOT_REMOVED_SOME),   # a route's own: with a name, and without
             ("POST", "/api/profiles/{pid}/imports/{iid}/undo"): (NOT_UNDONE_SAID, NOT_UNDONE_SOME),
             ("POST", "/api/profiles/{pid}/phone/scan"): (NOT_SCANNED_SAID, NOT_SCANNED_SOME),
             ("POST", "/api/profiles/{pid}/medications/own"): (NOT_SURE_ADDED_SAID, NOT_SURE_ADDED_SOME),
             ("PUT", "/api/profiles/{pid}/medications/own/{eid}"): (NOT_CHANGED_SAID, NOT_CHANGED_SOME),
             ("DELETE", "/api/profiles/{pid}/medications/own/{eid}"): (NOT_CHANGED_SAID, NOT_CHANGED_SOME)}
DAMAGED_SAID = "Some of the records on this phone are damaged. Save what can still be read."
PERSON_SAID = ("A person may be missing from this phone, as part of what it keeps is damaged. Their files are still here. To see "
               "them again, bring back a backup that has them, in place of what's on this phone.")
COPY_SAID = ("{} is removed from this phone. A copy from before the last update still has their records, until a backup is brought "
             "back in place of what's on this phone.")
NAME_MOST = 80
WATCH = "watch"   # said as if it were a table: the watch summary and the cycle records, which are files
# read whole for any profile: what its rows are found or named by
WHOLE = ("meta", "users")
# passed over by their readers on a phone, and said where they belong: Medications (its "damaged"), phone.told and the fields
PASSED_OVER = frozenset(("med_reminders", "settings"))
# meta, plain: what tables lost, as the indexes had it before they were made again (note): {"tables": {profile id: [tables]}, "unsure":
# [profile ids], "person": "new" or "said" where one may be missing, "others": [tables that are no profile's]}.
# While it's there nothing is deleted by what the database says (phone.may_clear)
LOST_META = "phone.lost"
COPIES_META = "phone.copies"   # meta, plain: the copies made before an update still have a removed profile (clear_copies)
# a row without this field is still of use
SPARED = frozenset((("events", "detail"), ("events", "cost"), ("imports", "note"), ("imports", "name"), ("activity", "detail"),
                    ("users", "totp_secret"), ("users", "totp_pending")))
# what a damaged database or file raises as it's read and packed
ERRORS = (sqlite3.DatabaseError, crypto.KeyError_, OSError, ValueError, TypeError, AttributeError, LookupError, ArithmeticError, zipfile.BadZipFile)
# what a value that can't be read raises where it's used
VALUES = (crypto.KeyError_, ValueError, TypeError, AttributeError, LookupError, ArithmeticError, RecursionError)
# SQLite's, in full, of what it does to files beside a record's, or to write: none says anything of a record
_NOT_READING = (sqlite3.SQLITE_IOERR_SHMOPEN, sqlite3.SQLITE_IOERR_SHMSIZE, sqlite3.SQLITE_IOERR_SHMLOCK, sqlite3.SQLITE_IOERR_SHMMAP,
                sqlite3.SQLITE_IOERR_TRUNCATE, sqlite3.SQLITE_IOERR_FSYNC, sqlite3.SQLITE_IOERR_WRITE)
log = logging.getLogger("sanguity")

_met = set()   # the profiles whose record that can't be read has been met since the app opened
_gone = set()   # those noted to have lost some, or to have some of another's (note, opened)
_person = False   # whether this opening is the one to say that a person may be missing (opened)
_others = False   # whether something is noted as lost that's no profile's (_others_lost), or a person, once that was said
Left = collections.namedtuple("Left", "tables unsure person others")   # left_out's


def passing(e, room=None):
    """Whether e is the phone's state at that moment, not a damaged record: a full disk, a lock, too little memory, too many
    open files, a query that was stopped, a file that can't be opened or written, or the index of the database's log, which is
    made anew and holds nothing of anyone's. It keeps its own error. room: in a walk that can meet many (phone_backup.Room)."""
    return any(isinstance(x, MemoryError) or phone_backup._is_full(x, room) or isinstance(x, OSError) and x.errno in (errno.ENOMEM, errno.EMFILE, errno.ENFILE)
               or isinstance(x, sqlite3.Error) and (getattr(x, "sqlite_errorcode", None) or 0) & 0xff in (
                   sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_NOMEM, sqlite3.SQLITE_INTERRUPT, sqlite3.SQLITE_CANTOPEN)
               or isinstance(x, sqlite3.Error) and getattr(x, "sqlite_errorcode", None) in _NOT_READING for x in chain(e))


def full(e):
    """The first error of e and those behind it that says the phone is full, or None."""
    room = phone_backup.Room()
    return next((x for x in chain(e) if phone_backup._is_full(x, room)), None)


def of_damage(e):
    """Whether e, raised as what the app keeps was read, is damage's own: SQLite says the database is damaged, or a value can't be
    read (text that isn't any is an error of SQLite's with no code). Not a passing one, nor any other of SQLite's or a file's."""
    return not passing(e) and (any(isinstance(x, sqlite3.Error) and phone_backup._corrupt(x) for x in chain(e)) or isinstance(e, VALUES)
                               or isinstance(e, sqlite3.OperationalError) and getattr(e, "sqlite_errorcode", None) is None)


def is_damage(db, pid, e):
    """Whether the error e is one of damage: SQLite says so, something of the profile can't be read, or the database has a fault,
    such as a row that an index has and its table lost. Once a loss was noted a value that can't be used is too: a table may
    have rows that aren't its own, and with its indexes made again nothing else tells. Never one that's passing."""
    room = phone_backup.Room()
    if passing(e, room):
        return False
    if any(isinstance(x, watch_store.Unread) for x in chain(e)):   # (what's shown of it may be whole all the same)
        return True
    if any(isinstance(x, sqlite3.Error) and phone_backup._corrupt(x) for x in chain(e)) or any_unread(db, pid, room) or _faulty(db, room):
        _met.add(pid)
        return True
    if isinstance(e, VALUES) and any_lost(db):
        return True
    return any(isinstance(x, crypto.KeyError_) for x in chain(e)) and bool(unread(db, pid, PASSED_OVER, room))


def _faulty(db, room=None):
    try:
        return phone._wrong_indexes(db) != set()
    except sqlite3.DatabaseError as e:
        if passing(e, room):
            raise
        return True


class Stopped(Exception):
    """The person stopped it."""


def begins():
    """As the engine starts, before its check of the database."""
    global _person, _others
    _met.clear()
    _gone.clear()
    _person = _others = False


def opened(db):
    """The start has worked, so whoever opens the app is told now if a person may be missing, once: it's noted that they were. That
    records are damaged is said at each opening, for as long as the note of it is there (_theirs)."""
    global _person, _others
    kept, (tables, unsure) = _kept(db), noted(db)
    _gone.update((pid for pid, lost in tables.items() if _theirs(lost)), unsure)
    _person, _others = kept.get("person") == "new", _others_lost(kept) or kept.get("person") == "said"
    if _person:
        dbm.meta_set(db, LOST_META, json.dumps({**kept, "person": "said"}))


def _theirs(tables):
    """Whether a loss in any of these tables may be of what the person has: not of the list of what was added, nor of a table with none
    of their records (phone_more.NO_RECORDS) that the export has no word for. With the people, who may see what, or meta, where this
    is noted, more may be gone than shows. So is one of a name unknown. That's what's said: whichever it is, the note of it stays, and
    nothing is deleted (phone.may_clear)."""
    from . import phone_export, phone_more
    none = {"jobs", *phone_more.NO_RECORDS} - {"users", "memberships", "meta", *phone_export.KINDS}
    return any(not isinstance(t, str) or t not in none for t in tables)


def _others_lost(kept):
    """Whether what's noted as lost of no profile's is to be said (_theirs)."""
    others = kept.get("others")
    return _theirs(others) if isinstance(others, list) else bool(others)


def person_said():
    return PERSON_SAID if _person else None


def others_said():
    return DAMAGED_SAID if _others else None


def people(db):
    """Every profile on a phone: ([(id, name, uid)], whether some of the table couldn't be read). Read from their own table
    alone, past what's damaged in it: a phone has one person, and each profile is theirs, whatever has become of the table of
    memberships that says so (main.role_of)."""
    read, out = Reader(db), []
    for pid, name, uid in read.rows("profiles", "id, name, uid"):
        if isinstance(name, str) and isinstance(uid, (str, type(None))):
            out.append((pid, name, uid))
        else:   # not what such a row is
            read.hurt.add("profiles")
    return out, bool(read.hurt)


class Gone(Exception):
    """A profile that someone has access to and that isn't there: its row was lost."""


def refuse_gone(db, pid):
    """Raises Gone for a profile that isn't there though someone's access to it is, which goes with a profile that's removed."""
    if db.execute("SELECT 1 FROM memberships NOT INDEXED WHERE profile_id=? LIMIT 1", (pid,)).fetchone():
        raise Gone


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


def meets(pid):
    """Something of the profile's was met that can't be read (met)."""
    _met.add(pid)


def watch_opens(db, pid):
    """Whether all of the profile's watch summary, and the cycle records while they're kept, can be read, as far as they're there."""
    try:
        if not watch_store.whole(db, pid):
            return False
        folder = cycle_tracking.imported_dir(pid)
        return (not os.path.isdir(folder) or not cycle_tracking.is_on(db, pid)
                or all(file_opens(os.path.join(folder, n)) for n in os.listdir(folder) if n.endswith(".json")))
    except ERRORS:
        return False


def _begins(db, table, room, stop=lambda: False):
    """The rowids that the table's pages begin at, in order, as the pages that lead to them have it, those that can be read. SQLite
    goes by the same numbers and gives them to nobody, so they're taken from its file, and from its log what's newer there. They only
    say where to look: a row is read by SQLite alone. [] where there's no such file.

    Closing the file ends this process's locks on it. SQLite's own connections know of each other without them, so that does no harm
    where only this process uses the database, and with one copy of SQLite: another process, or a second copy of SQLite in the app,
    would no longer be kept out."""
    def number(b):
        return int.from_bytes(b, "big")

    def page(n):
        try:
            f, at = (log_, newer[n]) if n in newer else (file, (n - 1) * size)
            f.seek(at)
            return f.read(size)
        except OSError as e:
            if passing(e, room):
                raise
            return b""   # (of a drive that fails)
    try:
        (size,), (pages,) = (db.execute(f"PRAGMA {x}").fetchone() for x in ("page_size", "page_count"))
        path = next(r[2] for r in db.execute("PRAGMA database_list") if r[1] == "main")
        root = db.execute("SELECT rootpage FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if not path or not root:
            return []
        with open(path, "rb") as file, open(path + "-wal" if os.path.exists(path + "-wal") else os.devnull, "rb") as log_:
            newer, unsaved, head = {}, {}, log_.read(32)
            # each page in the log has 24 bytes before it: its number, the pages there are where a transaction ends with it, and
            # the log's own mark, without which it's from before the log was begun again
            while len(its := log_.read(24)) == 24 and its[8:16] == head[16:24]:
                unsaved[number(its[:4])] = log_.tell()
                if number(its[4:8]):
                    newer.update(unsaved)
                    unsaved = {}
                log_.seek(size, 1)
            out, seen, todo = set(), {root[0]}, [root[0]]   # (a damaged one can lead anywhere: each page is looked at once)
            while todo and len(out) < 1 << 20:   # (more than a phone's database has pages: a file made to have very many)
                if stop():
                    raise Stopped
                if (p := page(todo.pop()))[:1] != b"\x05":   # one that leads to no other
                    continue
                if 0 < (n := number(p[8:12])) <= pages and n not in seen:   # the last it leads to
                    seen.add(n)
                    todo.append(n)
                # where it has another, and the last rowid there; each takes 7 bytes or more with its place, so there are no more than fit
                for i in range(12, 12 + 2 * min(number(p[3:5]), (size - 12) // 6), 2):
                    at, last = number(p[i:i + 2]), 0
                    if 0 < (n := number(p[at:at + 4])) <= pages and n not in seen:
                        seen.add(n)
                        todo.append(n)
                    for k, b in enumerate(p[at + 4:at + 13]):   # seven bits a byte, and all of the ninth
                        last = last << 8 | b if k == 8 else last << 7 | b & 127
                        if b < 128:
                            break
                    out.add(last - (last >> 63 << 64) + 1)
            return sorted(n for n in out if n <= sys.maxsize)
    except (sqlite3.DatabaseError, OSError) as e:
        if passing(e, room):
            raise
        return []


class Reader:
    """Reads tables past what's damaged in them. hurt: those with a row or a page that couldn't be read. at: the last row's rowid.
    room: of the walk it's part of (phone_backup.Room), or its own."""
    def __init__(self, db, stop=lambda: False, room=None):
        self.db, self.stop, self.hurt, self.at, self.room = db, stop, set(), None, room or phone_backup.Room()
        # all that's in the database (which may be another than the one in use) is less than this, so what's more is the same page
        # again and again
        there = sum(phone._size(config.DB_PATH + end) for end in ("", "-wal"))
        with contextlib.suppress(sqlite3.DatabaseError):
            there = max(there, db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0])
        self.size, self.left = there, 2 * there + (1 << 20)

    def _next(self, table, what, first, most=-1):
        """The table's rows from that rowid on, as SQLite reads them: from the table alone, no index."""
        return self.db.execute(f'SELECT rowid, {what} FROM "{table}" NOT INDEXED WHERE rowid >= ? ORDER BY rowid LIMIT ?', (first, most))

    def _passing(self, e):
        """passing. But SQLite can say that there's no memory of a row whose length is damaged too: it's that where as much can be had as
        all that's in the database, which any row fits in."""
        if not isinstance(e, MemoryError):
            return passing(e, self.room)
        try:
            bytes(self.size)
        except MemoryError:
            return True
        return False

    def rows(self, table, what="*"):
        """The rows that can be read. Where one can't, or its page, the next that can is looked for. Python has read a row further
        than the one it gives, and loses that one with the error of the next: so what comes after an error is asked for alone."""
        first, most, begins = -sys.maxsize - 1, -1, None
        while self.left > 0 and first <= sys.maxsize:
            try:
                for r in self._next(table, what, first, most):
                    # a page that isn't the next one; or, once there was damage, a number that would pass over a page
                    if r[0] < first or begins and r[0] > first and self._page(table, first, r[0], begins) is not None:
                        break
                    self.at = r[0]
                    first = r[0] + 1
                    self.left -= 8 + sum(len(v) for v in r if isinstance(v, (str, bytes)))
                    yield tuple(r)[1:]
                    if self.left <= 0:
                        break
                else:
                    if most < 0:
                        return
                    most = -1
                    continue
            except (sqlite3.DatabaseError, MemoryError) as e:
                if self._passing(e):
                    raise
            if self.stop():
                raise Stopped
            self.hurt.add(table)
            if begins is None:
                begins = _begins(self.db, table, self.room, self.stop)
            if most < 0:
                most = 1
                continue
            self.left -= 1000   # (looking for the next takes its time too)
            first = self._beyond(table, what, first, begins)
        self.hurt.add(table)

    def _from(self, table, what, first):
        """The rowid of the first row from that one on, read alone; sys.maxsize with none; None where it can't be. With "rowid" as
        what that takes no more than its page, whatever the row has."""
        try:
            r = self._next(table, what, first, 1).fetchone()
            return sys.maxsize if r is None else r[0] if r[0] >= first else None
        except (sqlite3.DatabaseError, MemoryError) as e:
            if self._passing(e):
                raise
            return None

    def _page(self, table, first, at, begins):
        """Where the next page after first that can be read begins (begins), if it has a row before at: a damaged page can give a row any
        number, and all between would be passed over. at None: whatever it has. None where there's none."""
        for i in range(bisect.bisect_right(begins, first), len(begins)):   # (no copy: it's asked for very many rows)
            n = begins[i]
            if at is not None and n >= at:
                return None
            if self.stop():
                raise Stopped
            self.left -= 100
            got = self._from(table, "rowid", n)
            if self.left <= 0 or got is not None and (at is None or got < at):
                return n
        return None

    def _beyond(self, table, what, first, begins):
        """Where to go on after first, whose row can't be read: past that row alone where its page can be, or where the next page
        that can be begins. A page that leads to others can have lost where they begin, so a row before that place is looked for
        too, further and further on, then back to the first."""
        at = self._from(table, "rowid", first)
        good = self._page(table, first, at, begins)
        if good is None:
            good = (sys.maxsize if at is None else at) + 1
        end, bad, step = good, max(first, -1), 1

        def sooner(n):
            got = self._from(table, what, n)
            return got is not None and got < end
        while bad + step < good and not sooner(bad + step):
            if bad + step > 1 << 61:
                return good
            bad, step = bad + step, step * 2
        good = min(good, bad + step)
        while good - bad > 1:
            middle = (good + bad) // 2
            bad, good = (bad, middle) if sooner(middle) else (middle, good)
        return good

    def columns(self, table):
        return [r[1] for r in self.db.execute(f'PRAGMA table_info("{table}")')]


def _unread(db, pid, tables, room=None):
    """Each table (or WATCH) with something of the profile's that can't be read, as it's found."""
    read = Reader(db, room=room)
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


def unread(db, pid, tables=None, room=None):
    """The tables, of these or of all, with something of the profile's that can't be read."""
    got = set(_unread(db, pid, tables, room))
    if got:
        _met.add(pid)
    return got


def any_unread(db, pid, room=None):
    """Whether there's any but in PASSED_OVER, which closes nothing: no further than the first."""
    try:
        got = next(_unread(db, pid, {WATCH, *(t for t, _, _ in atrest.FIELDS)} - PASSED_OVER, room), None) is not None
    except sqlite3.DatabaseError as e:   # not even a table's columns
        if passing(e, room):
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
    room = phone_backup.Room()
    there = _met and _faulty(db, room)
    return any([any_unread(db, pid, room) or there for pid in sorted(_met)]) or there


def answer(scope, method, e):
    """What a route that names a profile, or a job of one that's lost (Gone), answers in place of the unexpected error e where
    that's damage (is_damage): 409, with "damaged": true, for the app to offer the export and a backup; a route that would
    have saved, changed or removed something says that it didn't (OWN_WORDS). Without a name where that can't be read. None where e isn't damage,
    or there's no such profile. It looks only then, so it costs nothing while all is well."""
    pid, name, lost = str((scope.get("path_params") or {}).get("pid") or ""), None, isinstance(e, Gone)
    pid = int(pid) if pid.isdecimal() and len(pid) <= 18 else None
    if not config.PHONE or pid is None and not lost:
        return None
    try:
        with contextlib.closing(dbm.connect()) as db:
            if not lost and not is_damage(db, pid, e):
                return None
            with contextlib.suppress(*ERRORS):
                r = db.execute("SELECT name FROM profiles NOT INDEXED WHERE id=?", (pid,)).fetchone()   # (each is the one person's)
                if r:
                    name = cut(line(r[0]), NAME_MOST)
                elif not lost and not _faulty(db):
                    return None
    except (*ERRORS, MemoryError):   # not even that can be asked: the error stays what it was
        return None
    path = getattr(scope.get("route"), "path", "")
    log.error("%s %s: a profile's records can't all be read: %s", method, path, type(e).__name__)
    said, some = OWN_WORDS.get((method, path), (SAID, SOME_SAID))
    return JSONResponse({"detail": said.format(name) if name else some, "damaged": True}, status_code=409)


def not_added(db, pid, e):
    """What's said of files that couldn't be added as the profile has something that can't be read: that, and not the files, is
    why. None where the error e isn't damage (is_damage), or that can't be told."""
    try:
        if not is_damage(db, pid, e):
            return None
        r = db.execute("SELECT name FROM profiles NOT INDEXED WHERE id=?", (pid,)).fetchone()
        name = r and cut(line(r[0]), NAME_MOST)
    except (*ERRORS, MemoryError):
        return None
    return NOT_ADDED_SAID.format(name) if name else NOT_ADDED_SOME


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


def _apart(db, read, table, wrong):
    """Whether one of the table's wrong indexes has a row that the table lacks, or has with other values; True too where that can't
    be told."""
    for r in db.execute(f'PRAGMA index_list("{table}")').fetchall():
        if r[1] not in wrong:
            continue
        cols = [c[2] for c in db.execute(f'PRAGMA index_info("{r[1]}")')]
        if None in cols or r[4]:   # of an expression, or of some rows alone
            return True
        what = ", ".join(f'"{c}"' for c in cols)
        there = {x[0]: x for x in read.rows(table, f"rowid, {what}")}
        if any(there.get(x[0]) != x for x in _entries(db, table, r[1], what, max(read.left, 0))):
            return True
    return False


def nobodys(db):
    """Whether someone has access to a profile that isn't there. A profile takes it along when it's removed, so its row was lost."""
    if not db.execute("PRAGMA table_info(memberships)").fetchall():
        return False   # a first start stopped before its first schema step
    return any(r[2] == "profiles" for r in db.execute("PRAGMA foreign_key_check(memberships)"))


def no_person(db):
    """Whether the one person the phone's records are (phone.PERSON_META) has no row: it was lost, as nothing removes it."""
    there = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('meta', 'users')")}
    uid = phone.person_id(db) if len(there) == 2 else None
    return uid is not None and not db.execute("SELECT 1 FROM users NOT INDEXED WHERE id=?", (uid,)).fetchone()


def named(db):
    """The ids of the people whom any table's rows name."""
    out = set()
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for col in {r[3] for r in db.execute(f'PRAGMA foreign_key_list("{table}")') if r[2] == "users"}:
            out |= {r[0] for r in db.execute(f'SELECT DISTINCT "{col}" FROM "{table}" NOT INDEXED WHERE "{col}" IS NOT NULL')}
    return out


def left_out(db, wrong):
    """What a table lost that its indexes, some of them wrong, still have: Left({profile id: {table}}, unsure: whether there may be
    more, person: whether a profile itself may be lost, others: those of the tables that are no profile's). A row that no
    longer has the values an index has for it is lost too."""
    out, unsure, read, person = {}, False, Reader(db), nobodys(db) and not _kept(db).get("person")
    others = {"users"} if no_person(db) else set()
    for table in sorted({t for t, name in db.execute("SELECT tbl_name, name FROM sqlite_master WHERE type='index'") if name in wrong}):
        gone, found, whose = None, set(), {}
        try:
            if "profile_id" not in read.columns(table):   # a profile itself, or no profile's
                try:
                    lost = _apart(db, read, table, wrong)
                except (sqlite3.DatabaseError, ValueError) as e:
                    if passing(e, read.room):
                        raise
                    lost = True
                if lost and table == "profiles":
                    person = True
                elif lost:
                    others.add(table)
                continue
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
                found |= {p for r in entries if r[0] in there and there[r[0]] != r for p in (r[at], there[r[0]][at])}   # (one may now seem the other's)
        except (sqlite3.DatabaseError, ValueError) as e:
            if passing(e, read.room):
                raise
            gone = None
        unsure = unsure or gone is None
        for pid in found | {p for _, p in gone or ()}:
            if type(pid) is int:
                out.setdefault(pid, set()).add(table)
    return Left(out, unsure, person, others)


def note(db, lost):
    """Keep what left_out gave, with what was noted before: once the index is made again nothing else tells. False if it can't be."""
    tables, unsure = lost.tables, lost.unsure
    try:
        if any(lost):
            (was, before), kept = noted(db), _kept(db)
            others = kept.get("others")
            person = "new" if lost.person else kept.get("person")
            others = {t for t in (others if isinstance(others, list) else ()) if isinstance(t, str)}
            others = sorted(others | lost.others)
            here = {r[0] for r in db.execute("SELECT id FROM profiles NOT INDEXED")}
            _gone.update(here if unsure else [pid for pid, lost in tables.items() if _theirs(lost)])
            every = {str(p): sorted(was.get(p, set()) | tables.get(p, set())) for p in sorted(was.keys() | tables.keys())}
            dbm.meta_set(db, LOST_META, json.dumps({"tables": every, "unsure": sorted(before | (here if unsure else set())),
                                                    **({"person": person} if person else {}), **({"others": others} if others else {})}))
            db.commit()
        return True
    except sqlite3.Error as e:
        log.error("what a table lost couldn't be noted: %s", type(e).__name__)
        with contextlib.suppress(sqlite3.Error):
            db.rollback()
        return False


def any_lost(db):
    """Whether anything was ever noted as lost, whatever the note says."""
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()   # none: before its first step
                and db.execute("SELECT 1 FROM meta NOT INDEXED WHERE k=?", (LOST_META,)).fetchone())


def _kept(db):
    """LOST_META's value; {} with none, or one this didn't write (a restored file's may hold anything)."""
    r = db.execute("SELECT v FROM meta NOT INDEXED WHERE k=?", (LOST_META,)).fetchone()
    try:
        got = json.loads(r[0]) if r else {}
    except (ValueError, TypeError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


def noted(db):
    """({profile id: {table}}, {the ids of the profiles that may have lost others}) of LOST_META; nothing for a value this didn't
    write."""
    got = _kept(db)
    try:
        return ({int(p): {str(t) for t in ts} for p, ts in got.get("tables", {}).items()}, {int(p) for p in got.get("unsure", ())})
    except (ValueError, TypeError, AttributeError, OverflowError):
        return {}, set()


def removed(db):
    """In the transaction that removes a profile: the copies of the database made before an update have it too, if there are any, so
    that's noted, and they go once it's saved, or whenever they may (clear_copies)."""
    if any(map(os.path.lexists, phone._copies())):
        dbm.meta_set(db, COPIES_META, "1")


def clear_copies(db):
    """Whether no copy made before an update has a removed profile's records any more. They're deleted, as the update has worked:
    the app was open since. But not where nothing may be deleted by what the database says (phone.may_clear), as they may have
    what it lost of the others."""
    if not dbm.meta_get(db, COPIES_META):
        return True
    if not phone.may_clear():
        return False
    for path in phone._copies():
        for end in ("", "-journal", "-wal", "-shm"):
            with contextlib.suppress(FileNotFoundError):
                os.remove(path + end)
    dbm.meta_set(db, COPIES_META, None)
    return True


def copies_left():
    """At a start, before it makes a copy of its own: the ones a removal had to leave (clear_copies)."""
    if phone._size(config.DB_PATH) and phone.may_clear():
        with phone._opened("rw") as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone() and phone._right_key(db):
                clear_copies(db)
                db.commit()


def empty_log(db, wait=1000):
    """The database's write-ahead log emptied, which keeps in plain what was deleted; what still reads there leaves it for the
    next start (main.lifespan)."""
    with contextlib.suppress(sqlite3.Error):
        db.execute(f"PRAGMA busy_timeout={wait}")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
