"""The phone app's export of one profile: everything in it as one zip, Export everything's own (export.py), made for the save
sheet. In phone mode only; routes_phone_more.py answers with what's here.

The file is plain on purpose, for whoever the person gives it to. So it's there as short as can be: made in FOLDER of the
temporary folder, one at a time, read back whole, and only then given its name; deleted once the app says it's done with it
(done), when its profile is removed, before the next is made, and at each start (clear), whatever a stop left. It's written
as it's packed, so photos and files are never in memory together.

Damaged records are exported as far as they can be read, unlike in a backup, which is all or nothing. Where the database
isn't sound, or packing it fails, what can be read of the profile is taken out row by row into a database of its own in
FOLDER (_Rescue), its fields sealed as they are, and the export is made of that; a file that can't be read is left out. The
answer says which kinds of thing weren't all readable.

Nothing here logs or answers a name of the records, a value or a path, but for the export's own name.
"""
import contextlib, logging, os, secrets, shutil, sqlite3, sys, tempfile, threading, zipfile

from . import atrest, crypto, export, phone, phone_backup, phone_more, records, settings, watch_store
from .phone_backup import NoRoom, Refused

FOLDER = "export"
PART, RESCUED = "making", "read.db"   # in it until the file has its name
BUSY_SAID = "An export is already being made."
STOPPED_SAID = "The export was stopped."
NOT_WHOLE_SAID = "The export didn't come out right, so it wasn't saved. Try again."
NONE_SAID = "These records couldn't be saved in a file. A backup you saved before may still have them."
LOST_SAID = "Some of this couldn't be read, so it isn't in the file: {}."
# what's said of a table with rows that couldn't be read; of any other, OTHER
KINDS = {"events": "records (visits, reports and the like)", "series": "lab results", "results": "lab results",
         "imports": "where records came from, problems, payments and family history", "documents": "documents", "uploads": "added files",
         "journal": "journal entries", "journal_photos": "photos", "med_reminders": "medication reminders", "med_doses": "logged doses",
         "med_entries": "medications you added or changed", "med_supply": "supply settings", "edits": "corrections", "same_results": "corrections",
         "settings": "settings", "activity": "the activity log", "watch": "watch and phone data"}
OTHER = "other things you added"
# read whole by the export for any profile: what its rows are found or named by
WHOLE = ("meta", "users")
log = logging.getLogger("sanguity")

_lock = threading.Lock()
_now = None   # the export being made, or waiting for the app: {"pid", "ready", "stop"}


def _folder():
    return os.path.join(tempfile.gettempdir(), FOLDER)


def clear():
    """At a start, and before the next: whatever is there goes."""
    global _now
    with _lock:
        _now = None
        _empty()


def _empty():
    with contextlib.suppress(FileNotFoundError):   # no temporary folder can be written to
        shutil.rmtree(_folder(), ignore_errors=True)


def done(pid):
    """The app is finished with this profile's export, or it's stopped, or its profile is gone: it's deleted. Another's stays."""
    global _now
    with _lock:
        if _now is None or _now["pid"] != pid:
            return
        if _now["ready"]:
            _now = None
            _empty()
        else:
            _now["stop"] = True   # whoever makes it clears it


class _Stopped(Exception):
    """The person stopped it."""


# what a damaged database or file raises as it's read and packed
_DAMAGE = (sqlite3.DatabaseError, crypto.KeyError_, OSError, ValueError, TypeError, AttributeError, LookupError, ArithmeticError, zipfile.BadZipFile)


def make(db, pid, s):
    """{"path": the file's place in the temporary folder, "name", "said": what couldn't be read, or null}. Whatever stops it,
    nothing of it is left."""
    global _now
    with _lock:
        if _now is not None and not _now["ready"]:
            raise Refused(409, BUSY_SAID)
        _now = mine = {"pid": pid, "ready": False, "stop": False}
        _empty()
    need, name, said, error = None, None, None, None
    try:
        need, free = _needed(db, pid), phone_backup._free()
        if free < need:
            raise NoRoom(need, free)
        name, said = _written(db, pid, s, mine)
    except (NoRoom, Refused) as e:
        error = e
    except _Stopped:
        error = Refused(409, STOPPED_SAID)
    except (*_DAMAGE, MemoryError) as e:
        error = _why(e, need)   # raised below, so e, whose words may hold a path, isn't kept behind it
    finally:
        with _lock:
            whole = name is not None and not mine["stop"]   # (removing its profile stops it: done)
            if whole:
                mine["ready"] = True
            else:
                _now = None
                _empty()
    if error is None and not whole:
        error = Refused(409, STOPPED_SAID)
    if error:
        raise error
    return {"path": f"{FOLDER}/{name}", "name": name, "said": said}


def _why(e, need):
    if phone_backup._is_full(e):
        free = None
        with contextlib.suppress(OSError):
            free = phone_backup._free()
        return NoRoom(need, free)
    log.error("the phone's export failed: %s", type(e).__name__)   # its words may hold a path
    return Refused(500, NOT_WHOLE_SAID)


def _needed(db, pid):
    """The room an export needs at most: the profile's files, and the database twice, for its records and for what's read of
    a damaged one."""
    from . import config, profiles
    size = 0
    for folder, _, names in os.walk(profiles.profile_dir(pid)):
        for n in names:
            with contextlib.suppress(OSError):
                size += os.path.getsize(os.path.join(folder, n))
    return size + 2 * sum(phone._size(config.DB_PATH + end) for end in ("", "-wal"))


def _written(db, pid, s, mine):
    """The file whole in FOLDER: (its name, what's said of what couldn't be read, None for nothing)."""
    folder = _folder()
    os.makedirs(folder, mode=0o700)   # one still there couldn't be cleared: an error
    if _sound(db):
        try:
            lost = {}
            return _packed(db, pid, s, mine, folder, lost), _lost_said(lost)
        except _DAMAGE as e:
            if phone_backup._is_full(e):
                raise
            log.error("the phone's export goes on with what can be read: %s", type(e).__name__)
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(folder, PART))
    path = os.path.join(folder, RESCUED)
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as to:
        to.row_factory = sqlite3.Row
        lost = _Rescue(db, to, pid, mine).lost
        try:
            name = _packed(to, pid, s, mine, folder, lost, damaged=True)
        except _DAMAGE as e:
            if phone_backup._is_full(e):
                raise
            log.error("the phone's export failed: %s", type(e).__name__)
            name = None
        finally:
            records.forget(pid)   # what was made of these rows is no answer of the app's
    if name is None:   # (raised here, so what stopped it isn't kept behind it)
        raise Refused(409, NONE_SAID)
    os.remove(path)
    return name, _lost_said(lost)


def _lost_said(lost):
    files = lost.get("file", 0)
    kinds = [k for k in dict.fromkeys(KINDS.values()) if k in lost] + [OTHER] * (OTHER in lost)
    kinds += [f"{files:,} file{'' if files == 1 else 's'}"] * bool(files)
    return LOST_SAID.format(_listed(kinds)) if kinds else None


def _listed(xs):
    return "".join(xs) if len(xs) < 2 else f"{', '.join(xs[:-1])}{',' if any(', ' in x for x in xs) else ''} and {xs[-1]}"


def _sound(db):
    """Whether SQLite finds no fault at all: an index without some of its table's rows would leave those out, unsaid."""
    try:
        return phone._wrong_indexes(db) == set()
    except sqlite3.DatabaseError:
        return False


def _packed(db, pid, s, mine, folder, lost, damaged=False):
    """The zip at its name in folder, written as it's packed and read back; its name. Files that aren't there are counted in
    lost, and so are, of damaged records, those that can't be read: each is read first then, and left out."""
    now, watch = settings.local_now(db, s["id"]), True
    if damaged:
        try:
            watch_store.load(db, pid)
        except _DAMAGE:
            watch, lost[KINDS["watch"]] = False, 1
    p = export.plan(db, pid, cycle=True, activity=True, reader=s["id"], watch=watch)
    _without_unread(p, lost, mine, damaged)
    part, name = os.path.join(folder, PART), export.filename(p["name"], now)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        with contextlib.closing(export.stream(p, s["username"], now, uid=s["id"])) as pieces:
            for piece in pieces:
                f.write(piece)
                if mine["stop"]:
                    raise _Stopped
        p.clear()
        f.flush()
        with zipfile.ZipFile(part) as z:
            for i in z.infolist():   # each entry by its own checksum
                with z.open(i) as entry:
                    while entry.read(1 << 20):
                        if mine["stop"]:
                            raise _Stopped
        crypto.replace_synced(f, part, os.path.join(folder, name))
    return name


# ---------------------------------------------------------------- what can still be read

def _opens(path, mine):
    """Whether a file of the profile's, there or not, can be read to its end."""
    if not os.path.isfile(path):
        return False
    try:
        for _ in crypto.iter_file(path):
            if mine["stop"]:
                raise _Stopped
    except (OSError, crypto.KeyError_, ValueError):
        return False
    return True


def _without_unread(p, lost, mine, read):
    """Leave out of the export's plan p each file that isn't there, or, where read, that can't be read, counted once however many
    records name it. An ECG's samples are always read: the export passes over one it can't."""
    bad = {}

    def fine(path, read=read):
        if path not in bad:
            bad[path] = not (_opens(path, mine) if read else os.path.isfile(path))
        return not bad[path]
    for doc, (path, ext) in list(p["docs"].items()):
        good = fine(path)
        if good and read and ext in export.prof.HTML_DOCS:   # and the pictures it shows, which come with it
            good = all([fine(os.path.join(os.path.dirname(path), *rel.split("/"))) for rel in export._parts(path)])
        if not good and read:   # (one that isn't there the export says of its records itself)
            del p["docs"][doc]
    for key, at in (("uploads", 2), ("photos", 2), ("cards", 1)):
        p[key] = [x for x in p.get(key) or [] if fine(x[at])]
    p["waves"] = {k: path for k, path in (p.get("waves") or {}).items() if fine(path, True)}
    lost["file"] = lost.get("file", 0) + sum(bad.values())


class _Rescue:
    """What can be read of a profile's rows, and of the few no profile's that its export needs, copied to a database of its own
    as they're kept. lost: {what's said of rows that weren't all readable: 1}."""
    def __init__(self, db, to, pid, mine):
        self.db, self.to, self.pid, self.mine, self.lost = db, to, pid, mine, {}
        to.execute("PRAGMA journal_mode=OFF")
        to.execute("PRAGMA synchronous=OFF")
        to.execute("PRAGMA ignore_check_constraints=ON")
        made = db.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'").fetchall()
        tables = [r["name"] for r in made if r["type"] == "table"]
        for r in made:
            if r["type"] == "table":
                to.execute(r["sql"])
        self.known = {r[0] for r in self._rows("profiles", "id")[0]}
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

    def _miss(self, table):
        if table in KINDS or table in phone_more.IN_ALSO:   # (of any other nothing is the person's)
            self.lost[KINDS.get(table, OTHER)] = 1

    def _next(self, table, what, after):
        """The table's rows after that rowid, as SQLite reads them: from the table alone, no index."""
        return self.db.execute(f'SELECT rowid, {what} FROM "{table}" NOT INDEXED WHERE rowid > ? ORDER BY rowid', (after,))

    def _rows(self, table, what="*"):
        """(the rows that can be read, whether all could be). Where one can't, or its page, the next that can is looked for:
        further and further on, then back to the first."""
        out, at, whole = [], -sys.maxsize - 1, True
        while True:
            try:
                for r in self._next(table, what, at):
                    out.append(tuple(r)[1:])
                    at = r[0]
                return out, whole
            except sqlite3.DatabaseError as e:
                if phone_backup._is_full(e):
                    raise
            if self.mine["stop"]:
                raise _Stopped
            whole, bad, step = False, max(at, -1), 1
            while not self._reads(table, what, bad + step):
                if bad + step > 1 << 61:
                    return out, whole
                bad, step = bad + step, step * 2
            good = bad + step
            while good - bad > 1:
                middle = (good + bad) // 2
                bad, good = (bad, middle) if self._reads(table, what, middle) else (middle, good)
            at = good

    def _reads(self, table, what, after):
        try:
            self._next(table, what, after).fetchone()
            return True
        except sqlite3.DatabaseError:
            return False

    def _copy(self, table):
        cols = [r[1] for r in self.db.execute(f'PRAGMA table_info("{table}")')]
        if table != "profiles" and "profile_id" not in cols and table not in WHOLE:
            return   # no profile's, and nothing the export reads
        rows, whole = self._rows(table)
        if not whole:
            self._miss(table)
        at = cols.index("id" if table == "profiles" else "profile_id") if table not in WHOLE else None
        sealed = [cols.index(c) for t, _, c in atrest.FIELDS if t == table]
        put = f'INSERT OR IGNORE INTO "{table}" VALUES({",".join("?" * len(cols))})'
        for r in rows:
            if at is not None and r[at] != self.pid:
                if r[at] is None:
                    if table != "settings":   # (a person's own, such as their units)
                        continue
                else:
                    if r[at] not in self.known:   # nobody's: whose it was can't be read
                        self._miss(table)
                    continue
            if (r := self._opened(table, cols, sealed, r)) is not None:
                self.to.execute(put, r)

    def _opened(self, table, cols, sealed, row):
        """The row where its sealed fields open; without its details or its cost where only those don't; None where it's no use."""
        for i in sealed:
            if row[i] is None:
                continue
            try:
                if not row[i].startswith(crypto.FIELD):   # each is sealed: other text there is damage
                    raise ValueError
                crypto.dec(row[i])
            except (crypto.KeyError_, ValueError, TypeError, AttributeError):
                if table != "users":
                    self._miss(table)
                if table == "imports" and cols[i] == "meta":   # its records are found by it
                    row = (*row[:i], crypto.enc("{}"), *row[i + 1:])
                elif (table, cols[i]) in {("events", "detail"), ("events", "cost"), ("imports", "note"), ("imports", "name"), ("activity", "detail"),
                                          ("users", "totp_secret"), ("users", "totp_pending")}:
                    row = (*row[:i], None, *row[i + 1:])
                else:
                    return None
        return row

    def _imports(self):
        """An import for each that records name and that couldn't be read, so they still have one."""
        self.to.execute("""INSERT INTO imports(id, profile_id, at, origin, format, meta) SELECT DISTINCT import_id, ?, 0, 'upload', 'sanguity', ? FROM
                           (SELECT import_id FROM events UNION SELECT import_id FROM series UNION SELECT import_id FROM results)
                           WHERE import_id NOT IN (SELECT id FROM imports)""", (self.pid, crypto.enc("{}")))
