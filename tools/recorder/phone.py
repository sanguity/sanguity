#!/usr/bin/env python3
"""What the phone app's engine (server/phone*.py, in phone mode) answers, so a second writer can be held to it.

  python3 -I -B tools/recorder/phone.py --code ROOT --fixtures DIR --out DIR [--case GLOB] [--jobs N]
      [--time-limit SECONDS] [--any-versions] [--replay RECORDING]

A case (cases/phone.py) runs in a process of its own, with the app started in phone mode on a new data folder. It writes
<out>/phone/<case>/: rows.json, the database and files before the first request; requests.json, each step in order; and
case.json, as record.py's. --replay records the cases of RECORDING again from its rows.json and requests.json alone, in new
databases and with other random values: compare.py of the two says whether a second writer can start from them.
README.md beside this file states the steps. Exit 0: everything was recorded; 1: something failed; 2: nothing recorded."""
import argparse, asyncio, base64, collections, concurrent.futures, contextlib, datetime, errno, fnmatch, importlib, json
import os, random
import secrets, shutil, sqlite3, subprocess, sys, tempfile, time, types
import hashlib, io, re, stat, tarfile, zoneinfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (HERE, os.path.dirname(HERE)) if p not in sys.path]
sys.modules.setdefault("phone", sys.modules[__name__])   # cases/phone.py, importing this, gets the one running
import canon, made, record, still   # noqa: E402

SEED = 1
KEY = record.KEY
# the folders of the data folder whose files are records
KEPT = ("profiles", "watch")
# what the app hands the phone in a folder of its temporary folder, and what of an export is a file the person added
HANDED = ("export", "document", "backup")
THEIRS = ("documents/", "uploads/", "journal/photos/", "insurance/")
# the columns that name a file, with what a replayed recording may put there
_NAME = re.compile(r"(?!\.\.?\Z)[^/\\\0]+")
# what a phone's database has besides what rows.py leaves out: sqlite_sequence decides the next ids, meta whose phone it is
EXTRA = ("meta", "sqlite_sequence")


def stamp(wall, zone):
    """The instant a wall-clock time names in the zone."""
    from zoneinfo import ZoneInfo
    return datetime.datetime.fromisoformat(wall).replace(tzinfo=ZoneInfo(zone)).timestamp()


def plain(v):
    """A value read from a recording: a key that began with ~ had one more put before it (canon)."""
    if isinstance(v, dict):
        return {k[1:] if k.startswith("~~") else k: plain(x) for k, x in v.items()}
    return [plain(x) for x in v] if isinstance(v, list) else v


def _under(work, rel, tops):
    """rel, from the data folder, as a path there: under one of tops and nowhere else, whatever a recording says."""
    parts = rel.split("/")
    if parts[0] not in tops or any(p in ("", ".", "..") for p in parts):
        raise ValueError("a path of a recording that leaves the data folder's records")
    return os.path.join(work, *parts)


def _column(db, table, column):
    """table and column, which go into SQL as they are, only where the database has them."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} | {"sqlite_sequence"}
    if table not in tables or column not in {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}:
        raise ValueError("a table or column of a recording that the database doesn't have")


def _clean(rel):
    """rel as a relative path with nothing that leads out."""
    return isinstance(rel, str) and "\0" not in rel and all(p not in ("", ".", "..") for p in rel.split("/"))


def _plain_name(name):
    return isinstance(name, str) and _NAME.fullmatch(name) is not None


def _named(work, table, row):
    """A recording's row, refused where a column that names a file would let the server reach outside its place."""
    def held(ok):
        if not ok:
            raise ValueError(f"a {table} row of a recording names a file outside the data folder's records")
    under = os.path.join(work, "profiles", "")
    for column in {"documents": ("path",), "profiles": ("watch_file",)}.get(table, ()):
        value = row.get(column)
        held(value is None or isinstance(value, str) and value.startswith(under) and _clean(value[len(under):]))
    if table == "documents":
        held(re.fullmatch(r"[A-Za-z0-9]{0,16}", row.get("ext") or "") is not None)
    held(row.get("file") is None or _plain_name(row["file"]))   # every column of that name is one in a folder
    if table == "upload_files":
        held(_clean(row.get("path")))
    if table == "uploads" and row.get("manifest"):
        entries = row["manifest"] if isinstance(row["manifest"], list) else json.loads(row["manifest"])
        held(all(_plain_name(e.get("f")) and _clean(e.get("p")) for e in entries))
    if table == "journal" and row.get("body"):
        body = row["body"] if isinstance(row["body"], dict) else json.loads(row["body"])
        held(all(_plain_name(x.get("file")) for x in body.get("photos") or []))
    if table == "insurance_plans":
        held(all(_plain_name(row[c]) for c in ("front", "back") if row.get(c)))


def _read(folder, name):
    """A recording's file, parsed: an ordinary file no larger than one a recording writes."""
    path = os.path.join(folder, name)
    about = os.stat(path)
    if not stat.S_ISREG(about.st_mode) or about.st_size > record.LARGE:
        raise ValueError(f"a recording's {name} that isn't a file of a recording's size")
    with open(path, encoding="ascii") as f:
        return plain(json.load(f))


def _blanked(tables):
    """What may differ between two writers, in tables: the saved backup's "held" (a digest of rows as stored, sealed values
    among them), and the hash in a review's stamp of what hangs on a medication (of rows as stored, keys made for one's own
    medicines among them)."""
    for row in tables.get("meta", []):
        if row["k"] == "phone.saved" and row["v"]:
            saved = json.loads(row["v"])
            row["v"] = json.dumps({**saved, "held": {k: "<digest>" for k in saved.get("held") or {}}})
    for row in tables.get("jobs", []):
        if isinstance(row.get("summary"), dict) and "stamp" in row["summary"]:
            row["summary"]["stamp"] = re.sub(r"(about\.\d\d\.)[0-9a-f]{16}", r"\1<hash>", row["summary"]["stamp"])
    return tables


def _digest(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


class Session:
    """What a case's play() and a replay do things with. A request, a work step and each change from outside are steps;
    what a builder writes to the database (change) is recorded as rows before the next request."""

    def __init__(self, case_id, work, given, held, instant, zone, fixtures, seed, loop, app):
        self.case, self.work_dir, self.given, self.held = case_id, work, given, held
        self.instant, self.zone, self.fixtures, self.seed_of = instant, zone, fixtures, seed
        self.loop, self.app = loop, app
        from server import db as dbm, phone
        self.db = dbm.connect()
        self.uid = phone.person_id(self.db)
        self.start = None      # the rows before the first request
        self.known = {}        # each table and file as last recorded: in rows.json, or in a later rows step
        self.steps = []
        self.ticks = True      # a write moves the clock on a minute, so that "newest first" has an order to find
        self.password = None   # the backup's, as the last request that set one had it
        self.copied = []       # a replay's: the recording's random values, which it has from the rows
        self._dirty, self._snapshot, self._reminders, self._faults, self._n = True, None, None, {}, 0
        from server import calendar
        calendar._uid_secret(self.db)   # made once, so that it's in the rows before reminders are asked for

    # ---------------------------------------------------- the recording

    def _seed(self):
        self._n += 1
        self.given.seed(f"{self.seed_of} {self.case} {self._n}")
        self.held.hold_names()

    def tables(self, db, lenient=False):
        """{table: rows, …, "meta": …}, sealed values opened (layers/rows.py's reading of each value). lenient: one that
        doesn't open is "<unopened>", as a case may leave it."""
        from server import atrest, crypto
        rows = next(m for m in record.found("layers") if m.NAME == "rows")
        sealed = {(table, column) for table, _, column in atrest.FIELDS}
        names = sorted(r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'"))

        def value(table, column, v):
            try:
                return rows._value(table, column, v, sealed)
            except ValueError as e:
                if lenient and "can't be opened" in str(e):
                    return "<unopened>"
                raise
        out = {}
        for table in names:
            if table in rows.LEFT_OUT and table not in EXTRA:
                continue
            if table == "meta":
                out[table] = [{"k": r["k"], "sealed": rows._is_sealed(r["v"]),
                               "v": crypto.dec(r["v"]) if rows._is_sealed(r["v"]) else r["v"]}
                              for r in db.execute("SELECT k, v FROM meta ORDER BY k")]
                continue
            try:
                found = db.execute(f"SELECT {rows._columns(db, table)} FROM {table} ORDER BY rowid").fetchall()
            except sqlite3.OperationalError:   # WITHOUT ROWID: its key is its order
                found = db.execute(f"SELECT {rows._columns(db, table)} FROM {table}").fetchall()
            out[table] = [{c: value(table, c, v) for c, v in dict(r).items()} for r in found]
        for row in out["imports"]:   # an undo note lists its tables in a Python set's order, another at each making
            of = isinstance(row.get("note"), dict) and row["note"].get("of")
            if of:
                row["note"]["of"] = {**of, "rows": dict(sorted(of["rows"].items()))}
        return out

    def rows(self, lenient=False):
        """tables() of the app's database, with "files": each kept file, opened."""
        from server import crypto
        rows = next(m for m in record.found("layers") if m.NAME == "rows")
        out = self.tables(self.db, lenient)
        paths = [os.path.join(folder, name) for top in KEPT for folder, _, names in os.walk(os.path.join(self.work_dir, top))
                 for name in names]
        out["files"] = []
        for path in rows._in_order(paths, {k: v for k, v in out.items() if k != "files"}, [*self.copied, *self.given.values]):
            about = {"path": os.path.relpath(path, self.work_dir), "sealed": crypto.file_is_encrypted(path)}
            try:
                about["base64"] = base64.b64encode(b"".join(crypto.iter_file(path))).decode("ascii")
            except Exception:
                if not lenient:
                    raise
                about["damaged"] = True
            out["files"].append(about)
        return out

    def ended(self):
        """What the case leaves that no rows.json or rows step holds: of each table, the rows there now that weren't there
        and those that were and aren't ("new", "gone"); every kept file (its text or digest, or "same"); the empty folders
        left of a profile that's gone; and the files left in the temporary folder. What can't be the same from two writers is
        left out: a file or value the case damaged ("damaged", "<unopened>"), and _blanked's."""
        now = _blanked(self.rows(lenient=True))
        here = {str(r["id"]) for r in now["profiles"]}
        out = {}
        for table, rows in now.items():
            if table == "files":
                continue
            was = collections.Counter(map(canon.dumps, self.known.get(table, ())))
            new = []
            for row in rows:
                text = canon.dumps(row)
                if was[text]:
                    was[text] -= 1
                else:
                    new.append(row)
            gone = []
            for row in self.known.get(table, ()):
                if was[text := canon.dumps(row)]:
                    was[text] -= 1
                    gone.append(row)
            if new or gone:
                out[table] = {**({"new": new} if new else {}), **({"gone": gone} if gone else {})}
        before = self.known.get("files", {})
        out["files"] = []
        for f in now["files"]:
            about = {"path": f["path"], "sealed": f["sealed"]}
            if "damaged" in f:
                about["damaged"] = True
            elif before.get(f["path"]) == f:
                about["same"] = True
            else:
                data = base64.b64decode(f["base64"])
                try:
                    about["text"] = data.decode("utf-8")
                except UnicodeDecodeError:
                    about.update(_digest(data))
            out["files"].append(about)
        empty = [os.path.relpath(folder, self.work_dir).split(os.sep) for top in KEPT
                 for folder, folders, names in os.walk(os.path.join(self.work_dir, top)) if not folders and not names]
        out["folders"] = sorted("/".join(p) for p in empty if len(p) > 1 and p[1] not in here)
        temporary = tempfile.gettempdir()
        out["temporary"] = sorted(os.path.relpath(os.path.join(folder, n), temporary)
                                  for folder, _, names in os.walk(temporary) for n in names)
        return out

    def handed(self, method, path, status, answer):
        """What a request left for the phone to take, read back: an export's entries, a document's copy, a backup opened.
        None for a request that leaves none."""
        temporary, path = tempfile.gettempdir(), path.partition("?")[0]
        if method != "POST" or status != 200:
            return None
        if path.endswith("/phone/export"):
            with open(os.path.join(temporary, answer["path"]), "rb") as f:
                return canon.zipped(f.read(), as_given=lambda name: name.startswith(THEIRS))
        if path.endswith("/copy"):
            with open(os.path.join(temporary, "document", answer["name"]), "rb") as f:
                return _digest(f.read())
        if path == "/api/phone/backup":
            return self.backup(os.path.join(temporary, "backup", answer["name"]))
        return None

    def backup(self, path):
        """A backup opened: what it says of itself, its database's rows and each other file in it, opened."""
        from server import crypto, phone_backup
        with open(path, "rb") as f:
            held, pieces = phone_backup._open_file(f, self.password)
            archive = b"".join(pieces)
        out = {"password": held["password"] is not None, "updated": held["updated"], "keys": len(held["keys"]), "files": []}
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar, tempfile.TemporaryDirectory(dir=self.work_dir) as at:
            for member in sorted((m for m in tar.getmembers() if m.isfile()), key=lambda m: m.name):
                copy = os.path.join(at, "member")
                with open(copy, "wb") as f:
                    f.write(tar.extractfile(member).read())
                if member.name == "sanguity.db":
                    with contextlib.closing(sqlite3.connect(copy, isolation_level=None)) as db:
                        db.row_factory = sqlite3.Row
                        out["database"] = {k: v for k, v in _blanked(self.tables(db, True)).items() if v}
                elif member.name == "manifest.json":   # its digests are of the files as sealed
                    out["files"].append({"name": member.name})
                else:
                    about = {"name": member.name}
                    try:
                        data = b"".join(crypto.iter_file(copy))
                        about["text"] = data.decode("utf-8")
                    except crypto.KeyError_:   # damaged on the phone, and as damaged in its backup
                        about["damaged"] = True
                    except UnicodeDecodeError:
                        about.update(_digest(data))
                    out["files"].append(about)
                os.remove(copy)
        return out

    def touch(self):
        """Called before a builder writes: the rows as they are now, after the requests, are what it changes."""
        if not self._dirty:
            self._snapshot, self._dirty = self.rows(), True

    def snapshot(self):
        """What a builder wrote, before the next request: the whole of it the first time, then the tables that changed."""
        if not self._dirty:
            return
        now = self.rows()
        if self.start is None:
            self.start = now
            self.known = {**now, "files": {f["path"]: f for f in now["files"]}}
        else:
            changed = {k: v for k, v in now.items() if k != "files" and canon.dumps(v) != canon.dumps(self._snapshot.get(k))}
            # of the files, only what the builder wrote and took away: the app names those it writes itself at random
            before = {f["path"]: f for f in self._snapshot["files"]}
            if written := [f for f in now["files"] if before.get(f["path"]) != f]:
                changed["files"] = written
            if gone := sorted(before.keys() - {f["path"] for f in now["files"]}):
                changed["gone"] = gone
            if changed:
                self.steps.append({"rows": changed})
                self.known.update({k: v for k, v in changed.items() if k not in ("files", "gone")})
                self.known["files"].update({f["path"]: f for f in changed.get("files", ())})
        self._snapshot, self._dirty = now, False

    def ask(self, method, path, body=None):
        """A request as the phone app makes it, and what reminders the phone would set after it. Returns the answer."""
        from server import phone_reminders, records
        if method != "GET":
            self.tick()
        self.snapshot()
        self._seed()
        status, kind, raw = self._call(method, path, body)
        answer = json.loads(raw) if kind == "application/json" else raw
        coming = phone_reminders.coming(self.db, self.uid)
        step = {"method": method, "path": path, "body": body, "status": status, "answer": answer}
        if kind != "application/json":
            step["type"] = kind
        if (handed := self.handed(method, path, status, answer)) is not None:
            step["handed"] = handed
        if path == "/api/phone/backup/password" and status == 200 and method != "GET":
            self.password = body["password"] if method == "POST" else None
        # null: the same as after the request before (coming() is never null itself)
        said = canon.dumps(coming)
        step["reminders"] = None if said == self._reminders else coming
        self._reminders = said
        self.steps.append(step)
        return answer

    def _call(self, method, path, body):
        from server import route_policy
        path, _, query = path.partition("?")
        data = b"" if body is None else json.dumps(body).encode()
        headers = {"host": "localhost", "x-sanguity": "1", "content-type": "application/json",
                   "content-length": str(len(data))}
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http", "method": method,
                 "path": path, "raw_path": path.encode(), "root_path": "", "query_string": query.encode("ascii"),
                 "client": None, "server": None, "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
                 route_policy.LISTENER: route_policy.PHONE_MODE}
        sent, parts = [], [{"type": "http.request", "body": data, "more_body": False}]

        async def receive():
            return parts.pop(0) if parts else {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
        try:
            self.loop.run_until_complete(self.app(scope, receive, send))
        except Exception:   # weakened: an app's error is raised once its 500 is sent, as to any ASGI server: that's the answer
            if not sent:
                raise
        kinds = {k.decode(): v.decode() for k, v in sent[0]["headers"]}
        return sent[0]["status"], kinds.get("content-type", "").partition(";")[0], \
            b"".join(m.get("body", b"") for m in sent[1:])

    # ---------------------------------------------------- what happens beside the requests

    def work(self):
        """The queued imports read or saved, as the app's worker does, the oldest first."""
        from server import jobs
        self.snapshot()
        self._seed()
        self.steps.append({"work": "jobs"})
        for jid, in self.db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY id").fetchall():
            jobs.run(jid)

    def change(self, do):
        """do(db) in one transaction: a change that isn't a request. Recorded as the rows it leaves."""
        from server import db as dbm, records
        if not self._dirty:
            self.tick()
        self.touch()
        with dbm.transaction(self.db):
            out = do(self.db)
        records.forget()
        return out

    def tick(self):
        if self.ticks:
            self.set_clock(self.instant + 60)

    def clock(self, wall, zone=None):
        """The clock from here on: wall, a time in zone (None: the case's)."""
        self.set_clock(stamp(wall, zone or self.zone))

    def set_clock(self, instant):
        self.snapshot()
        self.instant = instant
        self.given.at(instant)
        still.child(self.work_dir, instant)
        self.held.INSTANT = float(instant)
        self.steps.append({"clock": record._iso(instant)})

    def set_zone(self, zone):
        """The phone is carried to another zone: the process's own, which a phone's clock reads."""
        self.snapshot()
        self.zone = zone
        os.environ["TZ"] = zone
        time.tzset()
        from server import records
        records.forget()
        self.steps.append({"zone": zone})

    def leave(self, folder, files):
        """files (a list of bytes) left in the app's temporary folder, as folder/0, 1, …: what the app hands over."""
        self.snapshot()
        self.steps.append({"leave": {"folder": folder, "files": [base64.b64encode(f).decode("ascii") for f in files]}})
        self._leave(folder, files)

    def _leave(self, folder, files):
        if folder not in ("adding", "scan"):
            raise ValueError("a folder of a recording that the app is handed nothing in")
        at = os.path.join(tempfile.gettempdir(), folder)
        os.makedirs(at, exist_ok=True)
        for n, raw in enumerate(files):
            with open(os.path.join(at, str(n)), "wb") as f:
                f.write(raw)

    def carry(self, made):
        """The file the app made in its temporary folder's `made`, handed back to it as one being added. Its bytes aren't
        recorded (a backup's are another at each making): the second writer hands over its own."""
        if made not in HANDED:
            raise ValueError("a folder of a recording that the app makes nothing in")
        self.snapshot()
        self.steps.append({"carry": made})
        folder = os.path.join(tempfile.gettempdir(), made)
        name, = os.listdir(folder)
        with open(os.path.join(folder, name), "rb") as f:
            self._leave("adding", [f.read()])

    def look(self, password=None):
        """The file handed over as one being added, looked into as a backup, which the phone app asks of its engine with no
        request (phone_backup.look): what it answers, or why it refuses."""
        from server import phone_backup
        self.snapshot()
        self._seed()
        try:
            got = {"answer": phone_backup.look(os.path.join(tempfile.gettempdir(), "adding", "0"), password)}
        except phone_backup.CannotRestore as e:
            got = {"refused": {"why": e.why, "said": e.said}}
        self.steps.append({"look": {"password": password}, **got})
        return got

    def fault(self, name, on=True):
        """One of FAULTS begins or ends: something no request brings about."""
        self.snapshot()
        self.steps.append({"fault": name, "on": on})
        if on:
            self._faults[name] = FAULTS[name]()
            self._faults[name].__enter__()
        else:
            self._faults.pop(name).__exit__(None, None, None)

    @contextlib.contextmanager
    def during(self, name):
        self.fault(name)
        try:
            yield
        finally:
            self.fault(name, False)

    def spoil(self, table, column, pid, mend=False):
        """The profile's first value there no longer opens; mend: it does again."""
        from server import records
        self.snapshot()
        self.steps.append({"spoil": [table, column, pid], "mend": mend})
        _column(self.db, table, column)
        key = (table, column, pid)
        theirs = next(m for m in record.found("layers") if m.NAME == "rows").WHERE.get(table, "profile_id=:pid")
        if mend:
            rowid, value = self._faults.pop(key)
        else:
            rowid, value = self.db.execute(f"SELECT rowid, {column} FROM {table} WHERE ({theirs}) AND {column} IS NOT NULL "
                                           "ORDER BY rowid LIMIT 1", {"pid": pid}).fetchone()
            self._faults[key] = rowid, value
            value = value[:-8] + "AAAAAAA="
        self.db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (value, rowid))
        records.forget(pid)

    def damage(self, path):
        """A kept file's last bytes changed, so that it no longer opens. A folder: its only file, for one the app named."""
        self.snapshot()
        rel = os.path.relpath(path, self.work_dir)
        self.steps.append({"damage": rel})
        self._damage(rel)

    def _damage(self, rel):
        path = _under(self.work_dir, rel, KEPT)
        if os.path.isdir(path):
            name, = os.listdir(path)
            path = os.path.join(path, name)
        with open(path, "r+b") as f:
            f.seek(-3, os.SEEK_END)
            f.write(b"xyz")

    def words(self, said):
        """The documents' words read now, as the words' thread does: said, what a scanned page's picture holds by its width."""
        self.snapshot()
        self._seed()
        self.steps.append({"words": said})
        _read_words(self.db, {int(k): v for k, v in said.items()})

    # ---------------------------------------------------- builders (changes, so recorded as rows)

    def profile(self, name, *imports):
        from server import profiles as prof
        self.touch()
        pid = prof.create_profile(self.db, name, owner_id=self.uid)
        for data in imports:
            self.bring(pid, data)
        return pid

    def bring(self, pid, data, fmt="fhir"):
        from server import records
        if self._dirty:   # each import at its own minute
            self.snapshot()
        data = {"events": [], "details": {}, "labs": [], **data}
        return self.change(lambda db: records.store(db, pid, json.loads(json.dumps(data)), "upload", fmt))

    def put(self, pid=None, **values):
        """Settings; __ in a name is a dot."""
        from server import settings

        def do(db):
            for k, v in values.items():
                k = k.replace("__", ".")
                settings.put(db, k, v, pid=pid if settings.get_def(k).scope == "profile" else None, uid=self.uid)
        self.change(do)

    def who(self, db):
        from server import phone
        return phone.session(db)


# ---------------------------------------------------------------- what no request brings about

def _png(*_):
    import struct, zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 200, 260, 8, 0, 0, 0, 0)) + chunk(b"IDAT", b"made up")
            + chunk(b"IEND", b""))


@contextlib.contextmanager
def _replaced(target, name, value):
    was = getattr(target, name)
    setattr(target, name, value)
    try:
        yield
    finally:
        setattr(target, name, was)


def _raises(error):
    def raises(*_, **__):
        raise error
    return raises


def _fault(module, name, value):
    def made_():
        return _replaced(importlib.import_module(module), name, value() if callable(value) else value)
    return made_


@contextlib.contextmanager
def _drawing(picture):
    from server import ocr, phone_documents
    phone_documents.forget()
    with _replaced(ocr, "picture_of", picture):
        try:
            yield
        finally:
            phone_documents.forget()


@contextlib.contextmanager
def _reading():
    """The words' thread is at work, so the Scan and Words answers say what it reads."""
    from server import phone_words
    with _replaced(phone_words, "_thread", True):
        phone_words._paused.clear()
        try:
            yield
        finally:
            phone_words._paused.set()


def _backup_fails(name):
    def made_():
        from server import phone_damage, phone_export
        return _replaced(phone_export, "_written", _raises(phone_damage.Stopped if name == "stopped" else OSError(errno.EIO, "made up")))
    return made_


@contextlib.contextmanager
def _room(spare):
    """Free space at what an export of the profile needs, spare bytes over: its files, and the database twice. The engine's
    own _needed answers; that sum is worked out here, so a second writer's own rule shows where it isn't this one."""
    from server import config, phone_backup, phone_export, profiles
    real, need = phone_export._needed, []

    def needed(db, pid):
        size = sum(os.path.getsize(os.path.join(folder, n)) for folder, _, names in os.walk(profiles.profile_dir(pid)) for n in names)
        need[:] = [size + 2 * sum(os.path.getsize(p) for p in (config.DB_PATH, config.DB_PATH + "-wal") if os.path.exists(p))]
        return real(db, pid)
    with _replaced(phone_export, "_needed", needed), _replaced(phone_backup, "_free", lambda: need[0] + spare):
        yield


FAULTS = {
    "export.stopped": _backup_fails("stopped"),
    "export.failed": _backup_fails("failed"),
    "export.no-room": lambda: _room(-1),
    "export.just-room": lambda: _room(0),
    "scan.no-room": _fault("server.phone_add", "_free", lambda: (lambda *a, **k: 0)),
    "nothing-may-be-cleared": _fault("server.phone", "may_clear", lambda: (lambda: False)),
    "profile.damaged": _fault("server.profiles", "delete_profile",
                              lambda: _raises(sqlite3.DatabaseError("database disk image is malformed"))),
    "reader.busy": lambda: _replaced(importlib.import_module("server.sandbox"), "run",
                                     _raises(importlib.import_module("server.sandbox").Busy("A file is being read. Try again when it's done."))),
    "reader.late": lambda: _replaced(importlib.import_module("server.sandbox"), "run",
                                     _raises(importlib.import_module("server.sandbox").Late("late"))),
    "reader.password": _fault("server.sandbox", "run", lambda: (lambda *a, **k: "encrypted")),
    "reader.none": lambda: _replaced(importlib.import_module("server.sandbox"), "run",
                                     _raises(importlib.import_module("server.sandbox").NoReader())),
    "drawing": lambda: _drawing(_png),
    "drawing.broken": lambda: _drawing(lambda *_: b"no picture"),
    "little-room": _fault("server.phone_overview", "ROOM", 2300),
    "reading": _reading,
}


def _read_words(db, said):
    from server import ocr, phone_words, sandbox
    own = phone_words.OWN

    def words(picture):
        return "" if (picture.width, picture.height) == own else said.get(picture.width, "")
    with _replaced(ocr, "words", words), _replaced(phone_words, "_thread", True):
        phone_words._paused.clear()
        try:
            for _ in range(50):
                if phone_words._turn(db, lambda: True):
                    return
            raise RuntimeError("the words were never all read")
        finally:
            phone_words._paused.set()


# ---------------------------------------------------------------- one case, in its own process

def _hold_phone(held, given, seed):
    """The clock and randomness that only phone mode reaches."""
    from server import clock, db as dbm, phone_meds, phone_timeline, phone_undo, server_settings, settings_import
    server_settings.time = types.SimpleNamespace(**{**{k: getattr(time, k) for k in dir(time)}, "time": lambda: held.INSTANT})
    settings_import.time = types.SimpleNamespace(time=lambda: held.INSTANT)   # the start notes when it took the settings
    still._noted(given, phone_meds, "ref", lambda key: str(key).startswith("own:"))

    class Day(datetime.date):
        @classmethod
        def today(cls):
            return clock.today()
    phone_timeline.date = Day
    phone_undo.datetime = held.Fixed   # (held.INSTANT, moved with the clock)
    rng = random.Random(f"{seed} below")
    secrets.randbelow = rng.randrange   # only a damaged record's export draws one, and writes it in no answer
    connect = dbm.connect

    def connected():
        db = connect()   # profiles.uid is SQLite's own random (a trigger): drawn like every other value
        db.create_function("randomblob", 1, lambda n: secrets.token_bytes(n))
        return db
    dbm.connect = connected


def _start(work, code, instant, zone, seed):
    """The app started in phone mode on a new data folder: (given, held, loop, app)."""
    sys.path.insert(0, code)
    preload = still.child(work, instant)
    sys.path.insert(0, preload[0])
    held = importlib.import_module(preload[1])
    held.listen()
    from server import config, crypto, main, reader, sandbox
    if not os.path.abspath(main.__file__).startswith(os.path.join(code, "server", "")):
        raise SystemExit("The server imported isn't --code's.")
    if stray := record.outside(config, work):
        raise SystemExit(f"Not inside the case's work folder: {', '.join(stray)}")
    if not config.PHONE:
        raise SystemExit("Phone mode isn't on.")
    for name in ("records", "keys", "backups", "watch-keys", "temp"):
        os.makedirs(os.path.join(work, name), exist_ok=True)
    given = still.hold(instant, f"{seed} start")
    held.install()
    sandbox.reader = reader.in_thread   # as the phone app reads: in its own process
    _hold_phone(held, given, seed)
    main.background_workers = lambda: []   # each import and each reading of words is a step
    crypto.keyring.hand_over([KEY])
    loop = asyncio.new_event_loop()
    started = main.lifespan(main.app)
    loop.run_until_complete(started.__aenter__())
    from server import phone_words
    phone_words.pause()
    return given, held, loop, main.app


def one(args):
    import logging
    work = args.work
    module = next(m for m in record.found("cases") if m.__name__ == "recorder_cases_phone")
    instant, zone, play = next((i, z, p) for name, i, z, p in module.phone_cases() if name == args.one)
    record._check_zone(zone, instant)
    seed = SEED if not args.replay else f"again {SEED}"
    given, held, loop, app = _start(work, args.code, instant, zone, seed)
    logging.getLogger("sanguity.security").setLevel(logging.ERROR)
    s = Session(args.one, work, given, held, instant, zone, args.fixtures, seed, loop, app)
    failed = {}
    try:
        if args.replay:
            replay(s, os.path.join(args.replay, *args.one.split("/")))
        else:
            play(s)
    except Exception as e:
        failed["load"] = record._refused(e)
    out = os.path.join(args.out, *args.one.split("/"))
    layers = {"rows": s.start, "requests": s.steps}
    try:
        layers["end"] = s.ended()
    except Exception as e:
        failed["end"] = record._refused(e)
    for name, value in layers.items():
        text = record.written(value, None, True, work)
        if len(text) > record.LARGE:   # a second writer replays these, so they can't be summed up
            failed[name] = canon.Refused("TooLarge", f"more than {record.LARGE} characters")
        record._write(out, name + ".json", text)
    values = list(dict.fromkeys([*s.copied, *given.values]))
    about = {"zone": zone, "instant": record._iso(instant), "files": [], "choices": [], "random": values}
    if os.path.exists(work + ".logged"):
        with open(work + ".logged", encoding="ascii") as f:
            about["logged"] = [json.loads(line) for line in f]
        if any(record._an_error(x) and (x["logger"], x["message"]) not in module.EXPECTED.get(args.one, ())
               for x in about["logged"]):
            failed["logged"] = canon.Refused("Logged", "the server logged an error: see logged")
    if failed:
        about["failed"] = failed
    record._write(out, "case.json", record.written(about, None, True, work))
    return 1 if failed else 0


# ---------------------------------------------------------------- replay

def load(s, rows, temp, whole):
    """rows (a recording's rows.json, whole, or a rows step) into the database and the data folder."""
    from server import atrest, crypto, records
    reading = next(m for m in record.found("layers") if m.NAME == "rows")
    sealed = {(table, column) for table, _, column in atrest.FIELDS}
    rows = json.loads(json.dumps(rows).replace("<data>", json.dumps(temp)[1:-1]))

    def kept(table, row, column, value):
        """The sealed value already there where it opens to value: a line's version is a hash of it as stored, so a row a step
        didn't change keeps it."""
        with contextlib.suppress(Exception):   # (no such row, or one that doesn't open: sealed anew)
            had = s.db.execute(f"SELECT {column} FROM {table} WHERE id=?", (row["id"],)).fetchone()[0]
            was = crypto.dec(had)
            if was == value or (table, column) in reading.JSON and canon.dumps(json.loads(was)) == canon.dumps(json.loads(value)):
                return had

    def stored(table, column, value, row):
        if (table, column) in reading.JSON and value is not None:
            value = "null" if value == reading.NULL else json.dumps(value)
        if (table, column) in sealed and value not in (None, ""):
            value = kept(table, row, column, value) or crypto.enc(value)
        return value
    s.db.execute("PRAGMA foreign_keys=OFF")
    for table, found in rows.items():
        if table in ("files", "gone"):
            continue
        if table not in {r[0] for r in s.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            raise ValueError("a table of a recording that the database doesn't have")
        for column in {c for row in found for c in row if table != "meta"}:
            _column(s.db, table, column)
        sealed_rows = [None if table == "meta" else {c: stored(table, c, v, row) for c, v in row.items()} for row in found]
        s.db.execute(f"DELETE FROM {table}")
        for row, values in zip(found, sealed_rows):
            if table == "meta":
                s.db.execute("INSERT INTO meta(k, v) VALUES(?, ?)", (row["k"], crypto.enc(row["v"]) if row["sealed"] else row["v"]))
                continue
            _named(s.work_dir, table, row)
            if table == "users":
                values["pw_hash"] = "!"   # who can sign in isn't recorded, and on a phone nobody does
            s.db.execute(f"INSERT INTO {table}({', '.join(values)}) VALUES({', '.join('?' * len(values))})", list(values.values()))
    s.db.execute("PRAGMA foreign_keys=ON")
    wanted = {_under(s.work_dir, f["path"], KEPT): f for f in rows.get("files", ())}
    there = [os.path.join(folder, n) for top in KEPT for folder, _, names in os.walk(os.path.join(s.work_dir, top)) for n in names]
    for path in [p for p in there if p not in wanted] if whole else [_under(s.work_dir, p, KEPT) for p in rows.get("gone", ())]:
        os.remove(path)
    if wanted:
        for path, f in wanted.items():
            os.makedirs(os.path.dirname(path), exist_ok=True)
            data = base64.b64decode(f["base64"])
            if os.path.isfile(path) and crypto.file_is_encrypted(path) == f["sealed"] and b"".join(crypto.iter_file(path)) == data:
                continue
            if f["sealed"]:
                crypto.write_file(path, data)
            else:
                with open(path, "wb") as out:
                    out.write(data)
    atrest.load_pepper(s.db)
    records.forget()


def renamed(value, names):
    """value with each random value the recording held as the one this run drew for it."""
    if isinstance(value, str):
        parts = names[0].split(value)
        return "".join(names[1].get(p, p) if n % 2 else p for n, p in enumerate(parts))
    if isinstance(value, dict):
        return {k: renamed(v, names) for k, v in value.items()}
    return [renamed(v, names) for v in value] if isinstance(value, list) else value


def learn(old, new, randoms, table):
    """Which of this run's random values stand where the recording's did: two answers walked together."""
    if isinstance(old, str) and isinstance(new, str):
        parts = randoms.split(old)
        at = 0
        for n, part in enumerate(parts):
            if n % 2:
                drawn = new[at:at + len(part)]
                table.setdefault(part, drawn)
                at += len(part)
            else:
                at += len(part)
    elif isinstance(old, dict) and isinstance(new, dict):
        for k in old:
            if k in new:
                learn(old[k], new[k], randoms, table)
    elif isinstance(old, list) and isinstance(new, list):
        for a, b in zip(old, new):
            learn(a, b, randoms, table)


def replay(s, folder):
    """The recording's case again, from its rows.json and requests.json and nothing else."""
    s.ticks = False   # the recording's clock steps are all of them
    s.copied = _read(folder, "case.json")["random"]
    randoms = canon.Randoms(s.copied)
    start, steps = _read(folder, "rows.json"), _read(folder, "requests.json")
    table = {}
    names = (randoms, table)
    temp = s.work_dir
    load(s, start, temp, True)
    s.snapshot()
    learn(start, json.loads(canon.dumps(s.start).replace(temp, "<data>")), randoms, table)
    for step in steps:
        if "rows" in step:
            s.touch()
            load(s, step["rows"], temp, False)
            s.snapshot()
        elif "work" in step:
            s.work()
        elif "clock" in step:
            s.set_clock(datetime.datetime.fromisoformat(step["clock"].replace("Z", "+00:00")).timestamp())
        elif "zone" in step:
            zoneinfo.ZoneInfo(step["zone"])   # a name, not a path
            s.set_zone(step["zone"])
        elif "look" in step:
            s.look(step["look"]["password"])
        elif "carry" in step:
            s.carry(step["carry"])
        elif "leave" in step:
            s.leave(step["leave"]["folder"], [base64.b64decode(x) for x in step["leave"]["files"]])
        elif "fault" in step:
            s.fault(step["fault"], step["on"])
        elif "spoil" in step:
            s.spoil(*step["spoil"], mend=step["mend"])
        elif "damage" in step:
            s.damage(os.path.join(s.work_dir, step["damage"]))
        elif "words" in step:
            s.words(step["words"])
        else:
            answer = s.ask(step["method"], renamed(step["path"], names), renamed(step["body"], names))
            mine = answer if isinstance(answer, (dict, list)) else None
            if mine is not None:
                learn(step["answer"], json.loads(canon.dumps(mine).replace(temp, "<data>")), randoms, table)


# ---------------------------------------------------------------- all of them

def _case(args, name, zone):
    work = os.path.realpath(tempfile.mkdtemp(prefix="sanguity-rec-"))
    try:
        for folder in ("tmp", "temp"):
            os.mkdir(os.path.join(work, folder))
        env = record._env(work, zone)
        env.update(SANGUITY_PHONE="1", SANGUITY_DEMO="", TMPDIR=os.path.join(work, "temp"),
                   SANGUITY_WATCH_KEYS=os.path.join(work, "watch-keys", "keys.json"))
        command = [sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), "--code", args.code,
                   "--fixtures", args.fixtures, "--out", args.out, "--one", name, "--work", work]
        if args.replay:
            command += ["--replay", args.replay]
        try:
            done = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, cwd=work, timeout=args.time_limit)
        except subprocess.TimeoutExpired:
            return name, f"past its {args.time_limit} seconds"
        code = done.returncode
        if code in (0, 1) and not os.path.isfile(os.path.join(args.out, *name.split("/"), "case.json")):
            code = 3
        return name, code
    finally:
        shutil.rmtree(work, ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.remove(work + ".logged")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Record what the phone app's engine answers.")
    parser.add_argument("--code", required=True)
    parser.add_argument("--fixtures", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--case", action="append", help="only the cases whose id matches (may be given more than once)")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--time-limit", type=int, default=record.TIME_LIMIT)
    parser.add_argument("--any-versions", action="store_true")
    parser.add_argument("--replay", help="a recording whose rows and requests are replayed")
    parser.add_argument("--one", help=argparse.SUPPRESS)
    parser.add_argument("--work", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.code, args.fixtures, args.out = (os.path.abspath(p) for p in (args.code, args.fixtures, args.out))
    args.replay = args.replay and os.path.abspath(args.replay)
    if args.one:
        return one(args)

    def refuse(words):
        print(f"Not recording: {words}", file=sys.stderr)
        return 2
    if not os.path.isdir(os.path.join(args.code, "server")):
        return refuse("--code has no server folder.")
    if not args.any_versions and (other := record.differing(args.code)):
        return refuse(f"the installed packages aren't the pinned ones: {', '.join(other)}.")
    if os.path.exists(args.out) and (not os.path.isdir(args.out) or os.listdir(args.out)):
        return refuse("--out is there already and isn't an empty folder.")
    module = next(m for m in record.found("cases") if m.__name__ == "recorder_cases_phone")
    cases = [(n, z) for n, _, z, _ in module.phone_cases() if args.case is None or any(fnmatch.fnmatchcase(n, c) for c in args.case)]
    if args.replay:
        meant_there = _read(args.replay, "made.json")["cases"]
        cases = [(n, z) for n, z in cases if n in meant_there]
    if not cases:
        return refuse("no case matches.")
    os.makedirs(args.out, exist_ok=True)
    meant = {n: ["rows", "requests", "end"] for n, _ in cases}
    made.write(args.out, args.code, meant)
    failed, died = [], []
    with concurrent.futures.ThreadPoolExecutor(max(1, args.jobs)) as pool:
        for name, code in pool.map(lambda c: _case(args, *c), cases):
            if code:
                (failed if code == 1 else died).append(name)
                print(f"{name}: {'failed, see its recording' if code == 1 else f'its process died ({code})'}", file=sys.stderr)
    if not died:
        made.write(args.out, args.code, meant, done=True)
    print(f"{len(cases) - len(failed) - len(died)} of {len(cases)} cases recorded"
          + (f", {len(failed)} failed" if failed else "") + (f", {len(died)} died" if died else ""))
    return 1 if failed or died else 0


if __name__ == "__main__":
    sys.exit(main())
