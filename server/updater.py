"""One-click update, the app's side (#1598, docs/superpowers/specs/2026-12-11-updater-design.md §5): the app asks, the
optional updater container acts. The app decides who may ask (an admin with a fresh check, Settings → Install), makes
and checks a backup first, and holds every change while the update backs up and applies (the freeze); the updater
(slice 3) decides what runs and checks what it acts on itself. This module has no Docker and no network: it reads and
writes files in the mailbox, the folder both containers mount, and the app's own database.

The mailbox, protocol 1: DATA_DIR/updater, made by setup (never by the app: a missing folder is "No updater is
answering"). Each file a JSON object with exactly its keys:

  heartbeat.json   updater    protocol, updater (its version), at, project (never shown or logged), ready, why_not
  request.json     app        protocol, id (a UUID4), to (X.Y.Z), digest, updater_digest (sha256:...), at
  status.json      updater    protocol, id, state (UPDATER_STATES), at; stage and message optional
  backup.json      app        protocol, id, name (the backup's file), schema, ok (true), at
  taken.json       runner     backup.json renamed: the commit point. The runner applies only once its rename won
  withdrawn.json   app        backup.json renamed: Cancel or a timeout before the runner took it. One rename wins
  started.json     app        protocol, id, version, schema, at: the new (or old) app has started on the run's version
  cancel.json      app        protocol, id, at: the runner stands down

The rules (the security review's "One-click update, the app side"):
  - the folder: a real folder (never a link), the app's user's, nobody else able to write in it (_folder_ok);
    otherwise nothing is read from it or written to it;
  - a file read: opened O_NOFOLLOW | O_NONBLOCK; a regular file, the app's user's or root's, at most MOST bytes; a JSON
    object with exactly its keys, each of its kind (a bool is never an int), protocol 1 (_read). What a file holds is
    never logged: a refusal is logged by the file's name and a fixed reason, once until a good read;
  - a file written: a temp file of its own (O_EXCL | O_NOFOLLOW, mode 0600), fsynced, then os.replace'd (which
    replaces a link planted at the name, never follows it), then the folder fsynced (_write);
  - the updater's words (a status's stage and message, a heartbeat's why_not) are cleaned before they are stored
    or shown (clean): no control or direction characters, no line that looks like an environment assignment, capped.

The freeze: while an update backs up and applies, every write to the API waits (route_policy's mode "updating": 503
with Retry-After), and every background writer pauses (pauses, hold). A value in memory, read on every request,
mirrored in meta update.freeze ({run, at}) and loaded again at start (at_start).

The run: a state machine (step) moved on by the sanguity-updater thread, by GET .../updates/run, and at start-up.
The page's reads (#1598): oneclick (with updater's fresh), ended (a rolled-back or stuck run not yet dismissed), and
dismiss (meta update.dismissed, kept by a restore as update.freeze is).
"""
import collections, contextlib, errno, functools, json, logging, os, re, secrets, stat, threading

from . import activity, config, db as dbm

log = logging.getLogger("sanguity.updater")

PROTOCOL = 1
MOST = 16 * 1024   # bytes a mailbox file may hold
HEARTBEAT, STATUS, REQUEST, BACKUP = "heartbeat.json", "status.json", "request.json", "backup.json"
TAKEN, WITHDRAWN, STARTED, CANCEL = "taken.json", "withdrawn.json", "started.json", "cancel.json"
RUN_FILES = (REQUEST, BACKUP, TAKEN, WITHDRAWN, STARTED, CANCEL)   # one run's: deleted a week after it ends (_prune)
RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
VERSION = re.compile(r"\d+\.\d+\.\d+")
LABEL = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,39}")
BACKUP_NAME = re.compile(r"sanguity-backup-\d{8}-\d{6}\.tar\.gz")   # (backup.NAME's)
ENV_LINE = re.compile(r"^\s*(?:export\s+)?[A-Za-z_][A-Za-z0-9_]*\s*=")
UPDATER_STATES = ("preparing", "ready_for_backup", "applying", "rolling_back", "done", "rolled_back", "failed",
                  "cancelled", "stuck")


def folder():
    """The mailbox's path (read at each call: a test may point DATA_DIR elsewhere)."""
    return os.path.join(config.DATA_DIR, "updater")


def _folder_ok():
    """The mailbox's path when it's as setup makes it, else None: a folder of its own (never a link), the app's
    user's, nobody else able to write in it."""
    p = folder()
    try:
        st = os.lstat(p)
    except OSError:
        return None
    ok = stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid() and not st.st_mode & 0o022
    return p if ok else None


def _there():
    """Whether anything is at the mailbox's path (a folder, a link, a file): a folder that is but isn't _folder_ok is
    one setup didn't make (oneclick's why not)."""
    return os.path.lexists(folder())


# ---------------------------------------------------------------- each file's keys, and what each holds

def _int(v):
    return type(v) is int and v >= 0


def _bool(v):
    return type(v) is bool


def _str(n):
    return lambda v: type(v) is str and len(v) <= n


def _opt(t):
    return lambda v: v is None or t(v)


def _id(v):
    return type(v) is str and RUN_ID.fullmatch(v) is not None


def _ver(v):
    return type(v) is str and len(v) <= 40 and VERSION.fullmatch(v) is not None


def _label(v):
    return type(v) is str and LABEL.fullmatch(v) is not None


def _digest(v):
    from . import updates   # (updates imports this module, for the freeze)
    return type(v) is str and updates.DIGEST.fullmatch(v) is not None


def _state(v):
    return type(v) is str and v in UPDATER_STATES


def _proto(v):
    return type(v) is int and v == PROTOCOL


def _name(v):
    return type(v) is str and BACKUP_NAME.fullmatch(v) is not None


_HANDED = {"protocol": (True, _proto), "id": (True, _id), "name": (True, _name), "schema": (True, _int),
           "ok": (True, lambda v: v is True), "at": (True, _int)}
SHAPES = {   # file -> {key: (required, its test)}
    HEARTBEAT: {"protocol": (True, _proto), "updater": (True, _label), "at": (True, _int), "project": (True, _str(300)),
                "ready": (True, _bool), "why_not": (True, _opt(_str(500)))},
    REQUEST: {"protocol": (True, _proto), "id": (True, _id), "to": (True, _ver), "digest": (True, _digest),
              "updater_digest": (True, _digest), "at": (True, _int)},
    STATUS: {"protocol": (True, _proto), "id": (True, _id), "state": (True, _state), "at": (True, _int),
             "stage": (False, _opt(_str(200))), "message": (False, _opt(_str(4000)))},
    BACKUP: _HANDED, TAKEN: _HANDED, WITHDRAWN: _HANDED,
    STARTED: {"protocol": (True, _proto), "id": (True, _id), "version": (True, _ver), "schema": (True, _int),
              "at": (True, _int)},
    CANCEL: {"protocol": (True, _proto), "id": (True, _id), "at": (True, _int)},
}

_said = set()   # (file, reason) refusals logged: each once, until a good read of that file
_said_lock = threading.Lock()


def _refuse(name, reason):
    with _said_lock:
        if (name, reason) in _said:
            return None
        _said.add((name, reason))
    log.warning("the updater's %s isn't one this version reads (%s): left unread", name, reason)
    return None


def _read(name):
    """A mailbox file as a dict, or None: not there, or refused (the rules above). Its content is never logged."""
    p = _folder_ok()
    if p is None:
        if _there():
            _refuse("folder", "not as setup makes it")
        return None
    try:
        fd = os.open(os.path.join(p, name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError as e:
        return _refuse(name, "a link" if e.errno == errno.ELOOP else "can't be opened")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return _refuse(name, "not a file")
        if st.st_uid not in (os.geteuid(), 0):
            return _refuse(name, "another owner")
        if st.st_size > MOST:
            return _refuse(name, "too big")
        data = os.read(fd, MOST + 1)
    except OSError:
        return _refuse(name, "can't be read")
    finally:
        os.close(fd)
    if len(data) > MOST:
        return _refuse(name, "too big")
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError):
        return _refuse(name, "not JSON")
    if not isinstance(doc, dict):
        return _refuse(name, "not an object")
    shape = SHAPES[name]
    if set(doc) - set(shape):
        return _refuse(name, "unknown keys")
    if any(need and k not in doc for k, (need, _) in shape.items()):
        return _refuse(name, "missing keys")
    if not all(test(doc[k]) for k, (_, test) in shape.items() if k in doc):
        return _refuse(name, "a value of the wrong kind")
    with _said_lock:
        _said.difference_update({x for x in _said if x[0] in (name, "folder")})
    return doc


def _write(name, doc):
    """A mailbox file written whole: a temp file of its own, fsynced, then put in place (os.replace: a link planted at
    the name is replaced, never followed), then the folder fsynced. Raises OSError, leaving nothing of it, when the
    folder isn't as setup makes it or the write fails; an earlier file of that name is then as it was."""
    p = _folder_ok()
    if p is None:
        raise OSError(errno.EACCES, "the updater's folder isn't as setup makes it")
    data = json.dumps(doc, separators=(",", ":")).encode()
    tmp = os.path.join(p, f".{name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, os.path.join(p, name))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    try:   # (a filesystem that can't fsync a folder: the file is in place all the same)
        dfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _names(name, run):
    """Whether the mailbox file name is there, read as it should be, naming run."""
    doc = _read(name)
    return doc is not None and doc["id"] == run


FOLDER_FIX = ("make it as setup does, a folder (not a link) of the app's user's (uid {uid}) with chmod 700, or put it back "
              "if it was moved")
FILE_FIX = "let the updater write it again, or give it to the app's user (chown, uid {uid}) with chmod 600"
RENAME_FIX = "let the app's user (uid {uid}) write in it, chmod 700, on a filesystem mounted read-write"
_unknown = {}   # (re-review R2-1) run -> (what's wrong, how to put it right): why _withdraw last said "unknown", for the log


def _folder_wrong():
    """(Re-review R2-1) What's wrong with the mailbox's folder, in words for the log (never what a file holds)."""
    try:
        st = os.lstat(folder())
    except FileNotFoundError:
        return "isn't there"
    except OSError as e:
        return f"can't be looked at ({e.strerror or 'refused'})"
    if stat.S_ISLNK(st.st_mode):
        return "is a link, not a folder"
    if not stat.S_ISDIR(st.st_mode):
        return "isn't a folder"
    if st.st_uid != os.geteuid():
        return f"belongs to uid {st.st_uid}, not the app's user"
    if st.st_mode & 0o022:
        return f"can be written by others than its owner (mode {stat.S_IMODE(st.st_mode):o})"
    return "couldn't be checked"   # (as setup makes it again, just now)


def _cant_tell(run, what, fix):
    _unknown[run] = (what, fix.format(uid=os.geteuid()))
    return "unknown"


def _withdraw(run, handed=False):
    """(The commit point) backup.json withdrawn before the runner takes it: "withdrawn" when this rename won, "taken"
    when the runner's did (taken.json names run: it applies), "none" when neither file names run. (Review I1) Fail
    closed: "unknown" when it can't be told once backup.json was handed over (handed): the folder isn't as setup makes
    it, or a file at either name isn't one the app reads; and whenever the rename fails other than by the runner's
    winning. The runner, root, isn't bound by the app's checks: it may still take it. (Re-review R2-1) Each "unknown"
    keeps what's wrong and how to put it right, for the log (_unknown)."""
    p = _folder_ok()
    if p is None:
        return _cant_tell(run, _folder_wrong(), FOLDER_FIX) if handed else "none"
    if _names(BACKUP, run):
        try:
            os.rename(os.path.join(p, BACKUP), os.path.join(p, WITHDRAWN))
            return "withdrawn"
        except FileNotFoundError:   # the runner's rename won
            pass
        except OSError as e:
            return _cant_tell(run, f"won't let Sanguity rename {BACKUP} in it ({e.strerror or 'refused'})", RENAME_FIX)
    if _names(TAKEN, run):
        return "taken"
    if handed:
        for n in (BACKUP, TAKEN):
            if os.path.lexists(os.path.join(p, n)) and _read(n) is None:
                return _cant_tell(run, f"holds {n}, but not one Sanguity reads (its owner, its mode or what it holds)",
                                  FILE_FIX)
    return "none"


def clean(text, most):
    """The updater's words, as the app keeps and shows them: no control or direction characters (updates.ODD), no line
    that looks like an environment assignment (NAME=...), at most `most` characters. None for none (or nothing left)."""
    if text is None:
        return None
    from . import updates
    lines = updates.ODD.sub("", str(text).replace("\r\n", "\n").replace("\r", "\n")).split("\n")
    out = "\n".join(l for l in lines if not ENV_LINE.match(l)).strip()[:most].strip()
    return out or None


# ---------------------------------------------------------------- the freeze

FROZEN_SAID = "Sanguity is updating to {to}. Try again in a few minutes."   # (design §5.3)
META = "update.freeze"
SAVING = "a change being saved"
_cond = threading.Condition()
_frozen = None                  # {"run", "to", "at"} while the freeze is on: read by every request (route_policy.mode_of)
_busy = collections.Counter()   # what's writing now, by its words: requests' changes and background turns


def frozen():
    """{"run", "to", "at"} while an update's freeze is on, else None."""
    return _frozen


def freeze(db, run, to, now=None):
    """Every write to the API waits from now (route_policy's mode "updating"), and every background writer pauses;
    kept in meta, so a restart keeps it (at_start)."""
    global _frozen
    at = now or dbm.now()
    with _cond:
        _frozen = {"run": run, "to": to, "at": at}
    dbm.meta_set(db, META, json.dumps({"run": run, "at": at}))
    log.info("update %s: the freeze is on", run)


def thaw(db):
    """The freeze lifted: writes and background turns go on."""
    global _frozen
    with _cond:
        was, _frozen = _frozen, None
        _cond.notify_all()
    dbm.meta_set(db, META, None)
    if was:
        log.info("update %s: the freeze is lifted", was["run"])


def admit(exempt=False):
    """(main.guard) A write to the API may start: counted until release(). False once the freeze is on, unless the
    freeze lets it through (exempt)."""
    with _cond:
        if _frozen is not None and not exempt:
            return False
        _busy[SAVING] += 1
        return True


def release(label=SAVING):
    with _cond:
        _busy[label] -= 1
        if _busy[label] <= 0:
            del _busy[label]
        _cond.notify_all()


def busy():
    """What's writing now, by its words (sorted): what the freeze waits for before its backup."""
    with _cond:
        return sorted(_busy)


def pauses(label, skipped=None):
    """(F7) A background writer's turn: skipped (returning skipped) while the freeze is on; counted while it runs, so
    the freeze waits for it (busy). tests/test_updater.py finds each by its _pauses."""
    def wrap(fn):
        @functools.wraps(fn)
        def turn(*a, **kw):
            with _cond:
                if _frozen is not None:
                    return skipped
                _busy[label] += 1
            try:
                return fn(*a, **kw)
            finally:
                release(label)
        turn._pauses = label
        return turn
    return wrap


@contextlib.contextmanager
def hold(label):
    """(F7) For a queue's worker (jobs): wait while the freeze is on, then counted as pauses does."""
    with _cond:
        _cond.wait_for(lambda: _frozen is None)
        _busy[label] += 1
    try:
        yield
    finally:
        release(label)


# ---------------------------------------------------------------- what one-click update can do now

FRESH = 180   # seconds a heartbeat is fresh for (the updater writes one every 60)
OPEN = ("requested", "preparing", "backing_up", "applying", "rolling_back")   # a run under way
CANCELLABLE = ("requested", "preparing", "backing_up")   # before the runner applies (cancel)
PURPOSE, REGISTRY = "One-click update", "ghcr.io"   # (outside.ONE_CLICK) the Docker daemon's pull, which this asks for

NOT_RELEASE = ("One-click update is only for servers installed with the release's compose file: update this one by its "
               "steps.")
CHECK_OFF = "Checking for new versions is off: turn it on first."   # (routes_settings' updates/check's words)
NO_NEWER = "There's no newer release to update to."
NOT_FULL = "Sanguity {latest} isn't a full release (a number like 1.2.3), so it can't be installed with one click."
NO_DIGESTS = "Sanguity {latest}'s release doesn't list its image digests, so it can't be installed with one click."
FOLDER_ODD = ("The updater's folder isn't as setup makes it (a folder of Sanguity's own that nobody else can write), so "
              "Sanguity doesn't read it.")
NO_UPDATER = "No updater is answering."
SILENT_HEARTBEAT = "The updater hasn't answered for over 3 minutes."
NOT_READY = "The updater isn't ready."
NOT_LATEST = "That isn't the newer release found ({latest})."
BACKUP_BUSY = "A backup or a check is running already. Wait for it to finish, then try again."   # (backup_jobs.Busy's)
IMPORTING = "An import is running. Wait for it to finish, then try again."
UNDER_WAY = "An update is already under way."
NOT_HANDED = "Couldn't hand the request to the updater: its folder can't be written. Nothing was changed."
DEMO_SAID = "The demo can't be updated."


def heartbeat(now=None):
    """The updater's heartbeat as it wrote it, with "fresh" (written under FRESH ago, and not much ahead of this
    clock), or None: none, or not one this version reads."""
    hb = _read(HEARTBEAT)
    if hb is None:
        return None
    now = now or dbm.now()
    return {**hb, "fresh": -60 <= now - hb["at"] < FRESH}


def _why_not(db, now=None):
    """None when Update now can run, else (status, words): the first of the checks, in the order the page explains them.
    NO_NEWER is nothing to offer, not a problem (oneclick says no why)."""
    from . import general, outside, updates
    if config.DEMO:
        return 403, DEMO_SAID
    if general.deployment() != "release":
        return 409, NOT_RELEASE
    if not updates.on():
        return 409, CHECK_OFF
    st = updates.state(db)
    if not st["newer"]:
        return 409, NO_NEWER
    latest = st["latest"]
    if not VERSION.fullmatch(latest):
        return 409, NOT_FULL.format(latest=latest)
    d = updates.digests(db)   # (slice 1's hand-off: only through digests(), never _kept)
    if d is None or d["version"] != latest:
        return 409, NO_DIGESTS.format(latest=latest)
    if (refused := outside.refusal(PURPOSE, REGISTRY)):
        return 409, refused
    if _folder_ok() is None and _there():
        return 409, FOLDER_ODD
    hb = heartbeat(now)
    if hb is None:
        return 409, NO_UPDATER
    if not hb["fresh"]:
        return 409, SILENT_HEARTBEAT
    if not hb["ready"]:
        return 409, clean(hb["why_not"], 500) or NOT_READY
    return None


def _open(db):
    return db.execute(f"SELECT * FROM update_runs WHERE state IN ({', '.join('?' * len(OPEN))}) ORDER BY id DESC LIMIT 1",
                      OPEN).fetchone()


def _latest(db):
    return db.execute("SELECT * FROM update_runs ORDER BY id DESC LIMIT 1").fetchone()


def _public(r):
    """A run as the page reads it (None for none)."""
    if r is None:
        return None
    return {"run": r["run"], "from": r["from_version"], "to": r["to_version"], "state": r["state"], "stage": r["stage"],
            "backup": r["backup"], "message": r["message"], "by": r["created_name"], "created": r["created"],
            "finished": r["finished"], "cancel": r["state"] in CANCELLABLE}


def run_state(db):
    """GET .../updates/run: the latest run, and the freeze."""
    f = frozen()
    return {"run": _public(_latest(db)), "freeze": dict(f) if f else None}


def oneclick(db, now=None):
    """What the page shows: whether Update now can run (available), and if not why (None when there's nothing to offer
    or a run is under way: it says so itself); the updater as it last said (version, when, ready, fresh); the latest
    run; the freeze."""
    hb = heartbeat(now) if _folder_ok() is not None else None
    why = _why_not(db, now)
    under_way = _open(db) is not None
    words = None if why is None or why[1] == NO_NEWER or under_way else why[1]
    return {"available": why is None and not under_way, "why_not": words,
            "updater": {"version": hb["updater"], "seen": hb["at"], "ready": hb["ready"] and hb["fresh"],
                        "fresh": hb["fresh"]} if hb else None,
            **run_state(db)}


DISMISSED = "update.dismissed"


def ended(db):
    """The latest run when it went back or got stuck and no admin has dismissed it yet (_public); else None."""
    r = _latest(db)
    if r is None or r["state"] not in ("rolled_back", "stuck"):
        return None
    return None if dbm.meta_get(db, DISMISSED) == r["run"] else _public(r)


def dismiss(db, run=None):
    """Mark the latest went-back or stuck run dismissed for every admin when run matches it (or when run is None).
    Stores the database's own id, never a request value."""
    if (r := ended(db)) is not None and (run is None or r["run"] == run):
        dbm.meta_set(db, DISMISSED, r["run"])


# ---------------------------------------------------------------- Update now

RUNS_KEPT = 50   # ended runs kept (the open one never goes)
ORDER = {s: i for i, s in enumerate(OPEN)}   # a run only moves forward through these
_steps = threading.Lock()   # step, apply, cancel and end_by_hand: one at a time, never taken twice (nothing nests)
_wake = threading.Event()


class Refused(Exception):
    """Update now or Cancel refused: an HTTP status and the words the page shows."""
    def __init__(self, status, words):
        super().__init__(words)
        self.status = status


def wake():
    _wake.set()


def _running():
    """The version this server runs, as the release's number ("9.0.0")."""
    from . import general
    return (general.version()["version"] or "").lstrip("v")


def _ended(db):
    """Ended runs beyond the newest RUNS_KEPT go."""
    db.execute(f"DELETE FROM update_runs WHERE state NOT IN ({', '.join('?' * len(OPEN))}) AND id NOT IN "
               f"(SELECT id FROM update_runs WHERE state NOT IN ({', '.join('?' * len(OPEN))}) ORDER BY id DESC LIMIT ?)",
               (*OPEN, *OPEN, RUNS_KEPT))


def apply(db, version, who, ip, confirm, now=None):
    """Update now (POST .../updates/apply): every check, then confirm() (the fresh check: its HTTPException goes up),
    then the run's row, update.request and the contact with ghcr.io logged, and request.json handed to the updater.
    Raises Refused(status, words); returns the run's id. version only confirms which release: everything request.json
    holds is the server's own (the version and digests updates.check found, a new UUID, the time)."""
    from . import backup_jobs, outside, updates
    with _steps:
        now = now or dbm.now()
        if config.DEMO:   # (route_policy hides the route in the demo: this is the second wall)
            raise Refused(403, DEMO_SAID)
        if _open(db) is not None:
            raise Refused(409, UNDER_WAY)
        if (why := _why_not(db, now)):
            raise Refused(*why)
        latest = updates.state(db)["latest"]
        if version != latest:
            raise Refused(400, NOT_LATEST.format(latest=latest))
        if backup_jobs._busy(db):
            raise Refused(409, BACKUP_BUSY)
        if db.execute("SELECT 1 FROM jobs WHERE state IN ('queued', 'running') LIMIT 1").fetchone():
            raise Refused(409, IMPORTING)
        confirm()
        d, cur = updates.digests(db), _running()
        import uuid
        run = str(uuid.uuid4())
        with dbm.transaction(db):
            db.execute("""INSERT INTO update_runs(run, from_version, to_version, state, created_by, created_name, created)
                          VALUES(?, ?, ?, 'requested', ?, ?, ?)""", (run, cur, version, who["id"], who["username"], now))
            _ended(db)
            activity.log(db, "update.request", who, None, {"from": cur, "to": version}, ip)
            outside.record(db, None, REGISTRY, PURPOSE, who, ip)
        r = db.execute("SELECT * FROM update_runs WHERE run=?", (run,)).fetchone()
        try:
            _write(REQUEST, {"protocol": PROTOCOL, "id": run, "to": version, "digest": d["app"],
                             "updater_digest": d["updater"], "at": now})
        except OSError:
            _fail(db, r, NOT_HANDED, now, stage="requested")
            raise Refused(409, NOT_HANDED) from None
        log.info("update %s asked: %s to %s", run, cur, version)
    wake()
    return run


def _forward(db, r, state, stage):
    """The run moved on to state (never back, ORDER), its stage set when given. Returns the row as it is now."""
    if r["state"] not in ORDER or ORDER[state] < ORDER[r["state"]]:
        return r
    with dbm.transaction(db):
        moved = db.execute("UPDATE update_runs SET state=?, stage=COALESCE(?, stage) WHERE id=? AND state=?",
                           (state, stage, r["id"], r["state"])).rowcount
    if moved and state != r["state"]:
        log.info("update %s: %s", r["run"], state)
    return db.execute("SELECT * FROM update_runs WHERE id=?", (r["id"],)).fetchone()


def _lift(db, run):
    """The freeze lifted, if it's this run's."""
    f = frozen()
    if f is not None and f["run"] == run:
        thaw(db)


def _fail(db, r, why, now, stage=None, handed=None):
    """The app ends the run as failed, for why: backup.json withdrawn (unless the runner took it first: then it applies,
    and the run is moved on to applying instead), cancel.json for the updater, update.fail logged (stage: where it
    stopped, else the row's state), the freeze lifted. (Review I1) When it can't be told whether the runner may still
    take backup.json (_withdraw's "unknown"), the run stays open and the freeze on, the page saying why, and each step
    tries again. handed: whether backup.json may have been offered, when the caller knows better than _handed (at start,
    with the folder unreadable, it can't). Returns whether it failed the run."""
    run = r["run"]
    got = _withdraw(run, _handed(r) if handed is None else handed)
    if got == "taken":
        _forward(db, r, "applying", None)
        return False
    if got == "unknown":   # (review I1) the runner may still take it: the run stays open, the freeze on, tried again
        _work.setdefault(run, {"since": now})["failing"] = (why, stage)
        _cant_withdraw(db, r)
        return False
    try:
        _write(CANCEL, {"protocol": PROTOCOL, "id": run, "at": now})
    except OSError:
        log.warning("update %s: %s couldn't be written", run, CANCEL)
    return _end(db, r, "failed", why, "update.fail", {"stage": stage or r["state"], "why": why}, now)


CANT_WITHDRAW = ("Couldn't take the backup back from the updater: the updater's folder (DATA_DIR/updater), or a file in "
                 "it, isn't as setup makes it (a folder of the app's user's, chmod 700) or can't be changed, so the "
                 "update may still go ahead, and changes keep waiting. Put the folder right (the install's log says "
                 "what's wrong with it): then Cancel, or Sanguity itself when it next tries, takes the backup back, "
                 "unless the updater took it first. python -m server.manage update --end ends the update by hand, or "
                 "says what's still in the way.")
CANT_SAID = ("update %s: the backup handed to the updater couldn't be taken back: the updater's folder %s %s, so the "
             "updater may still take it. The run stays open and changes wait (the freeze), Sanguity trying again by "
             "itself. To put it right: %s. To end the update by hand: python -m server.manage update --end (it says "
             "what's still in the way).")
_cant_said = {}   # run -> what was wrong when its backup couldn't be taken back: logged once for each thing wrong


def _handed(r):
    """Whether backup.json was handed over for the open run r: this process wrote it, or the row's stage says so (a
    restart since)."""
    stage = r["stage"] or ""
    return bool((_work.get(r["run"]) or {}).get("handed")) or stage.startswith(HANDED.split("{")[0]) or stage == CANT_WITHDRAW


def _cant_withdraw(db, r):
    """(Review I1) backup.json couldn't be taken back: said on the page (the row's stage) and in the log, once for each
    thing wrong. (Re-review R2-1) The log names the folder's path, what's wrong with it, how to put it right, and the
    way out by hand; never what a file holds."""
    _stage(db, r, CANT_WITHDRAW)
    what, fix = _unknown.get(r["run"]) or (_folder_wrong(), FOLDER_FIX.format(uid=os.geteuid()))
    if _cant_said.get(r["run"]) != what:
        _cant_said[r["run"]] = what
        log.warning(CANT_SAID, r["run"], folder(), what, fix)


def _end(db, r, state, message, action, detail, now, stage=None):
    """The run ended as state, with message (and the updater's stage, when it gave one); action logged by the updater,
    {from, to} and detail, once (only when this ended it); the freeze lifted. Returns whether this ended it."""
    with dbm.transaction(db):
        changed = db.execute(f"UPDATE update_runs SET state=?, message=?, stage=COALESCE(?, stage), finished=? WHERE id=? "
                             f"AND state IN ({', '.join('?' * len(OPEN))})",
                             (state, message, stage, now, r["id"], *OPEN)).rowcount
        if changed:
            activity.log(db, action, None, None, {"from": r["from_version"], "to": r["to_version"], **detail},
                         actor=activity.UPDATER)
    if changed:
        log.info("update %s: %s", r["run"], state)
    _lift(db, r["run"])
    _ended_first(db, r["run"], now)
    return bool(changed)


DROPPED = "The update ended before it ran."


def _ended_first(db, run, now):
    """(Review M4) The run ended: its backup before updating, or that backup's check, still queued won't run (only one
    run is open at a time, so every queued row of origin update is its); one running finishes as any does. And its stage
    no longer says it waits to take the backup back (re-review N4)."""
    _work.pop(run, None)
    _unknown.pop(run, None)
    _cant_said.pop(run, None)
    db.execute("UPDATE backup_runs SET state='failed', message=?, finished=? WHERE origin='update' AND state='queued'",
               (DROPPED, now))
    # (re-review N4) once it's ended, the words of the wait for the folder go: the stage back to the hand-over's
    db.execute("UPDATE update_runs SET stage=CASE WHEN backup IS NULL THEN NULL ELSE ? || backup END "
               "WHERE run=? AND stage=?", (HANDED.split("{")[0], run, CANT_WITHDRAW))


_work = {}   # run -> the backup before updating, as it goes: {"since", "backup" (its backup_runs id), "check"}


def named(db, name):
    """(backup_jobs, before the copy) The backup an update under way makes first is name: kept in its row, so the
    backup's own database names it (restore --rollback's guard)."""
    db.execute("UPDATE update_runs SET backup=? WHERE state='backing_up'", (name,))


def held(db=None):
    """The backups the runs under way made first: never pruned (backup.prune's spare). With no db, read from the
    database at DB_PATH (server.manage backup --keep); none when it can't be read."""
    import sqlite3
    own = db is None
    try:
        if own:
            db = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
        try:
            return {r[0] for r in db.execute(f"SELECT backup FROM update_runs WHERE backup IS NOT NULL AND state IN "
                                             f"({', '.join('?' * len(OPEN))})", OPEN)}
        finally:
            if own:
                db.close()
    except sqlite3.Error:
        return set()


# ---------------------------------------------------------------- the run, step by step

DRAIN_MOST = 600   # seconds the freeze waits for writes in flight before its backup, then gives up
ENDINGS = ("done", "rolled_back", "failed", "cancelled", "stuck")   # the updater's last word on a run
WAITING = "Waiting for changes being saved to finish"
BACKING_UP = "Backing up"
CHECKING = "Checking the backup"
HANDED = "Backed up and checked: {name}"
BACKUP_FAILED = "The backup before updating couldn't be made: {message}"
CHECK_FAILED = "The backup before updating didn't check out: {problems}"   # (design)
BUSY_SAID = "Sanguity was busy for 10 minutes ({what}), so it didn't update. Nothing was changed. Try again later."
BACKUP_NOT_HANDED = "Couldn't hand the backup to the updater: its folder can't be written. Nothing was changed."


def _row(db, r):
    return db.execute("SELECT * FROM update_runs WHERE id=?", (r["id"],)).fetchone()


def _stage(db, r, words):
    db.execute("UPDATE update_runs SET stage=? WHERE id=? AND state='backing_up'", (words, r["id"]))


def _status_of(r):
    """status.json when it names the run r, else None (another run's, or none this version reads)."""
    st = _read(STATUS)
    return st if st is not None and st["id"] == r["run"] else None


def step(db, now=None, starting=False):
    """Move the open run on, from what the mailbox says: the updater preparing, ready for the backup (the freeze, the
    backup, its check, backup.json), the runner applying, and how it ended. starting: at the app's start (at_start).
    Returns whether a run is still open. One at a time (_steps): the thread, a page's poll, and the start."""
    with _steps:
        now = now or dbm.now()
        if now - _pruned[0] >= PRUNE_EVERY:
            _pruned[0] = now
            _prune(db, now)
        r = _open(db)
        if r is None:
            if frozen() is not None:   # a freeze no open run owns (a restore, a row ended elsewhere)
                thaw(db)
            return False
        st = _status_of(r)
        if st and st["state"] in ENDINGS:
            _finish(db, r, st, now)
            return False
        if st and st["state"] in ("applying", "rolling_back"):
            r = _forward(db, r, st["state"], clean(st.get("stage"), 200))
            _started(r, st["state"], now)
            return True
        if r["state"] in ("applying", "rolling_back"):   # the runner owns the outcome now
            return True
        if _names(TAKEN, r["run"]):   # the runner took the backup: it applies
            _forward(db, r, "applying", None)
            return True
        if starting and r["state"] == "backing_up":   # the backup this process made, or its check, cut short
            # (re-review N2) with the folder unreadable, taken as handed whatever the stage says: a stop just after
            # backup.json was offered, or the pre-update backup restored, leaves a stage from before the hand-over
            _fail(db, r, RESTARTED, now, handed=_handed(r) or _folder_ok() is None)
            return _row(db, r)["state"] in OPEN
        if (failing := (_work.get(r["run"]) or {}).get("failing")):   # (review I1) one that couldn't be taken back yet
            _fail(db, r, failing[0], now, stage=failing[1])
            return _row(db, r)["state"] in OPEN
        if st and st["state"] == "preparing":
            r = _forward(db, r, "preparing", clean(st.get("stage"), 200))
        if st and st["state"] == "ready_for_backup" and r["state"] in ("requested", "preparing"):
            _begin_backup(db, r, now)
        r = _row(db, r)
        if r["state"] == "backing_up":
            _backup_step(db, r, now)
        r = _row(db, r)
        if r["state"] in OPEN and _silent(r, st, now):
            _fail(db, r, SILENT_SAID, now)
        return _row(db, r)["state"] in OPEN


def _begin_backup(db, r, now):
    """The updater is ready for the backup: the freeze goes on, and the backup waits for writes in flight."""
    _forward(db, r, "backing_up", WAITING)
    freeze(db, r["run"], r["to_version"], now)
    _work[r["run"]] = {"since": now}


def _drained(db, r, w, now, what):
    """Writes still in flight (what): waited for, at most DRAIN_MOST from the freeze, then the run fails."""
    if now - w["since"] > DRAIN_MOST:
        _fail(db, r, BUSY_SAID.format(what=what), now)


def _backup_step(db, r, now):
    """The backup before updating, a turn at a time: once nothing is being written, a backup (origin update), then a
    check of it, then backup.json for the runner. Never blocks: each step comes back on the next poll."""
    from . import backup_jobs
    if _handed(r):   # handed over (or a restart since, the backup kept for the runner): nothing more to make
        return
    w = _work.setdefault(r["run"], {"since": now})
    if "backup" not in w:
        if (b := busy()):
            _stage(db, r, WAITING)
            return _drained(db, r, w, now, ", ".join(b))
        try:
            w["backup"] = backup_jobs.submit(db, "backup", origin="update")
        except backup_jobs.Busy:   # Back up now or a check already running: waited for too
            return _drained(db, r, w, now, "a backup")
        _stage(db, r, BACKING_UP)
        return
    b = db.execute("SELECT * FROM backup_runs WHERE id=?", (w["backup"],)).fetchone()
    if b is None or b["state"] == "failed":
        return _fail(db, r, BACKUP_FAILED.format(message=(b and b["message"]) or "it stopped"), now)
    if b["state"] != "done":
        return
    if "check" not in w:
        try:
            w["check"] = backup_jobs.submit(db, "check", name=b["file"], origin="update")
        except backup_jobs.Busy:
            return
        _stage(db, r, CHECKING)
        return
    c = db.execute("SELECT * FROM backup_runs WHERE id=?", (w["check"],)).fetchone()
    if c is None or c["state"] == "failed" or (c["state"] == "done" and not c["ok"]):
        return _fail(db, r, CHECK_FAILED.format(problems=(c and c["message"]) or "it couldn't be read"), now)
    if c["state"] != "done" or _names(BACKUP, r["run"]):
        return
    # (re-review N2) said before it's offered: a stop between the two leaves the run taken as handed (fail closed)
    _stage(db, r, HANDED.format(name=b["file"]))
    try:
        _write(BACKUP, {"protocol": PROTOCOL, "id": r["run"], "name": b["file"], "schema": len(dbm.SCHEMA), "ok": True,
                        "at": now})
    except OSError:   # nothing offered (_write leaves nothing of it): said back as it was
        _stage(db, r, CHECKING)
        return _fail(db, r, BACKUP_NOT_HANDED, now)
    w["handed"] = now


# ---------------------------------------------------------------- Cancel, and a silent updater

SILENT = 900   # seconds without a sign from the updater before applying: the run fails, the freeze lifts
SILENT_SAID = "The updater stopped answering. Nothing was changed."   # (design)
NOTHING_UNDER_WAY = "There's no update under way."
TOO_LATE = "Sanguity has started restarting on the new version, so the update can't be cancelled now."
CANCELLED_BY = "Cancelled by {username}."


def _silent(r, st, now):
    """(R10) Whether the updater has gone silent on the open run r: only while the app waits on it (requested,
    preparing, or backing up once backup.json is handed over), never during the app's own backup and check, never once
    the runner applies. Its last sign is the latest of the run's start, its status's time and backup.json's (or, when
    that can't be read back, the hand-over's); and a heartbeat older than SILENT is silence too (none: counted from the
    run's start)."""
    if r["state"] not in CANCELLABLE:
        return False
    doc = _read(BACKUP)
    handed_at = doc["at"] if doc is not None and doc["id"] == r["run"] else (_work.get(r["run"]) or {}).get("handed")
    if r["state"] == "backing_up" and handed_at is None and not _handed(r):
        return False
    progress = max(r["created"], st["at"] if st else 0, handed_at or 0)
    hb = _read(HEARTBEAT)
    beat = hb["at"] if hb is not None else r["created"]
    return now - progress > SILENT or now - beat > SILENT


def cancel(db, who, ip, confirm, now=None):
    """Cancel (POST .../updates/cancel): only before the runner applies. Its checks, then confirm() (the fresh check),
    then backup.json withdrawn (the commit point: when the runner's rename won, it's too late), cancel.json for the
    updater, the run ended, update.cancel logged, the freeze lifted. Raises Refused; returns run_state."""
    with _steps:
        now = now or dbm.now()
        if config.DEMO:
            raise Refused(403, DEMO_SAID)
        r = _open(db)
        if r is None:
            raise Refused(409, NOTHING_UNDER_WAY)
        st = _status_of(r)
        if st and st["state"] in ENDINGS:   # it ended meanwhile: finished as it did
            _finish(db, r, st, now)
            raise Refused(409, NOTHING_UNDER_WAY)
        if st and st["state"] in ("applying", "rolling_back"):
            _forward(db, r, st["state"], clean(st.get("stage"), 200))
            raise Refused(409, TOO_LATE)
        if r["state"] not in CANCELLABLE:
            raise Refused(409, TOO_LATE)
        confirm()
        got = _withdraw(r["run"], _handed(r))
        if got == "taken":   # the runner took the backup first: it applies
            _forward(db, r, "applying", None)
            raise Refused(409, TOO_LATE)
        if got == "unknown":   # (review I1) it may still take it: the freeze stays
            _cant_withdraw(db, r)
            raise Refused(409, CANT_WITHDRAW)
        try:
            _write(CANCEL, {"protocol": PROTOCOL, "id": r["run"], "at": now})
        except OSError:
            log.warning("update %s: %s couldn't be written", r["run"], CANCEL)
        with dbm.transaction(db):
            changed = db.execute(f"UPDATE update_runs SET state='cancelled', message=?, finished=? WHERE id=? AND state IN "
                                 f"({', '.join('?' * len(OPEN))})",
                                 (CANCELLED_BY.format(username=who["username"]), now, r["id"], *OPEN)).rowcount
            if changed:
                activity.log(db, "update.cancel", who, None, {"from": r["from_version"], "to": r["to_version"]}, ip)
        if changed:
            log.info("update %s: %s", r["run"], "cancelled")
        _lift(db, r["run"])
        _ended_first(db, r["run"], now)
    return run_state(db)


# ---------------------------------------------------------------- how a run ends: at start-up and on each poll

RESTARTED = "Sanguity restarted while it was backing up before the update. Nothing was changed."
DONE_WRONG = "The updater said the update was done, but this server runs {version}."
BACK_WRONG = "The updater said it went back, but this server runs {version}."
UPDATER_STOPPED = "The updater stopped the update."
RUN_FILES_DAYS = 7   # an ended run's files in the mailbox, deleted this long after they were written
PRUNE_EVERY = 3600
_pruned = [0]
_started_once = set()   # (run, state) whose started.json this process wrote
_started_said = set()   # (run, state) whose started.json couldn't be written: logged once each (tried at every poll)


def _finish(db, r, st, now):
    """The updater's last word on the open run r (status.json st): the row ended as it says, logged by the updater.
    done only when this server runs the run's to, rolled_back only when it runs its from (R11): else failed, saying
    so. The updater's words cleaned."""
    state, running = st["state"], _running()
    message, stage = clean(st.get("message"), 2000), clean(st.get("stage"), 200)
    if state == "done" and running != r["to_version"]:
        why = DONE_WRONG.format(version=running or "no version")
        return _end(db, r, "failed", why, "update.fail", {"stage": r["state"], "why": why}, now)
    if state == "rolled_back" and running != r["from_version"]:
        why = BACK_WRONG.format(version=running or "no version")
        return _end(db, r, "failed", why, "update.fail", {"stage": r["state"], "why": why}, now)
    if state == "done":
        return _end(db, r, "done", None, "update.done", {"backup": r["backup"]}, now)
    if state == "rolled_back":
        return _end(db, r, "rolled_back", message, "update.rollback", {"why": message}, now, stage)
    if state == "failed":
        return _end(db, r, "failed", message, "update.fail", {"stage": stage or r["state"], "why": message}, now, stage)
    if state == "stuck":
        return _end(db, r, "stuck", message, "update.stuck", {}, now, stage)
    return _end(db, r, "cancelled", message or UPDATER_STOPPED, "update.cancel", {}, now, stage)   # (R19) the updater's own


def _started(r, state, now):
    """started.json for the runner, once per process and run and state: the new version started (applying, this server
    runs the run's to) or the old one again (rolling_back, its from)."""
    want = r["to_version"] if state == "applying" else r["from_version"]
    if _running() != want or (r["run"], state) in _started_once:
        return
    try:
        _write(STARTED, {"protocol": PROTOCOL, "id": r["run"], "version": want, "schema": len(dbm.SCHEMA), "at": now})
    except OSError:
        if (r["run"], state) not in _started_said:
            _started_said.add((r["run"], state))
            log.warning("update %s: %s couldn't be written", r["run"], STARTED)
        return
    _started_once.add((r["run"], state))


def _prune(db, now):
    """Ended runs beyond RUNS_KEPT go; and each run file in the mailbox (RUN_FILES) that names no open run, written
    over RUN_FILES_DAYS ago. status.json and heartbeat.json are the updater's: never touched."""
    _ended(db)
    p = _folder_ok()
    if p is None:
        return
    keep = {r[0] for r in db.execute(f"SELECT run FROM update_runs WHERE state IN ({', '.join('?' * len(OPEN))})", OPEN)}
    for name in RUN_FILES:
        path = os.path.join(p, name)
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if now - st.st_mtime <= RUN_FILES_DAYS * 86400 or stat.S_ISDIR(st.st_mode):
            continue
        doc = _read(name)
        if doc is not None and doc["id"] in keep:
            continue
        with contextlib.suppress(OSError):
            os.remove(path)   # (a link itself, never what it points at)


def at_start(db, now=None):
    """(main's lifespan, after backup_jobs.recover) The freeze kept in meta, held again while its run is still backing
    up or applying, else lifted; then the open run moved on as at a poll (a backup this process can't finish fails it,
    started.json is written for the runner, a run that ended is finished). Nothing in the demo. A phone has no such updates: one a
    restored backup says is under way holds nothing there, and its note goes."""
    global _frozen
    if config.DEMO:
        return
    if config.PHONE:
        if dbm.meta_get(db, META) is not None:
            thaw(db)
        return
    try:
        kept = json.loads(dbm.meta_get(db, META) or "null")
    except ValueError:
        kept = None
    r = None
    if isinstance(kept, dict) and isinstance(kept.get("run"), str):
        r = db.execute("SELECT * FROM update_runs WHERE run=? AND state IN ('backing_up', 'applying', 'rolling_back')",
                       (kept["run"],)).fetchone()
    if r is not None:
        at = kept.get("at")
        with _cond:
            _frozen = {"run": r["run"], "to": r["to_version"], "at": at if type(at) is int else dbm.now()}
        log.info("update %s: the freeze is on", r["run"])
    elif dbm.meta_get(db, META) is not None:
        thaw(db)
    try:
        step(db, now, starting=True)
    except Exception:   # weakened: start-up goes on; the thread tries again, and the freeze, kept in meta, stays on
        log.exception("one-click update at start-up")


# ---------------------------------------------------------------- the way out by hand (review I3): server.manage update --end

ENDED_BY_HAND = "Ended by hand from the command line."
QUIET = SILENT   # (to_end) before the runner applies: the app's own timeout for a silent updater (R10)
# Once it applies or rolls back: longer than the runner's longest wait for the new (or old) version to start, `docker
# compose up -d --wait --wait-timeout 1200` (design §5.3 step 4: 20 minutes); its status is written every minute through
# it, and through the rollback's restore (updater 4, R2-2), so this much quiet means the runner has gone.
QUIET_APPLYING = 1800
AHEAD = 60   # seconds a sign's time may be ahead of this clock and still count (as heartbeat()'s fresh allows)
STILL_AT_WORK = ("This update last showed a sign of life {ago} ago ({what}), so the updater's runner may still be at work "
                 "on it: ending it now could leave Sanguity half updated. Wait until {wait} minutes pass without one "
                 "({why}), then try again. To tell: in the updater's folder (DATA_DIR/updater), status.json's \"at\" is "
                 "when the updater last wrote about the update (seconds since 1970), taken.json is there once its runner "
                 "took the backup, and started.json once a version started on it; the updater's own log says what it's "
                 "doing.")
WAIT_WHY = {QUIET: "the time the app itself gives a silent updater",
            QUIET_APPLYING: "once it applies or goes back: its runner writes its status every minute, through each "
                            "step, so 30 minutes without one means it has gone"}
SIGNS = {"created": "asked for", STATUS: "the updater's status", BACKUP: "the backup handed over",
         TAKEN: "the runner took the backup", STARTED: "a version started on it"}
UNREADABLE_SIGN = ("The updater's folder holds {name}, but not one Sanguity reads (its owner, its mode or what it holds), "
                   "so Sanguity can't tell whether the update is still at work: let the updater write it again, or give "
                   "it to the app's user (chown) with chmod 600, then try again.")
FOLDER_MISSING_END = ("The updater's folder (DATA_DIR/updater) isn't there, so Sanguity can't tell whether the update is "
                      "still at work, nor tell the updater to stand down: if it was moved, put it back; else make it as "
                      "setup does (a folder of the app's user's, chmod 700), then try again.")
FOLDER_ODD_END = ("The updater's folder (DATA_DIR/updater) or a file in it isn't as setup makes it (a folder of Sanguity's "
                  "own that nobody else can write, its files Sanguity's), so Sanguity can't tell whether the update is "
                  "still at work, nor clear what it left: give them back to the app's user (chown) with chmod 700 for the "
                  "folder, then try again.")
ENDED_SAID_START = ("The updater says this update ended ({state}): start the app (or restart it), and it records how, lifting "
                    "the freeze.")
RUNNER_TOOK = ("The updater's runner took the backup just now, so it's at work: wait until it has been quiet for 30 "
               "minutes, then try again.")


def _ago(seconds):
    m = max(1, round(seconds / 60))
    return f"{m} minute{'' if m == 1 else 's'}"


def _signs(r, now):
    """(to_end) The updater's signs of life on the open run r, each (when, what): the run's start, its status (one naming
    r, not an ending), the backup handed over (backup.json), taken (taken.json) and a version started on it
    (started.json). Returns (the signs, the names whose time is more than AHEAD ahead of now: left out, never blocking
    for good). Raises Refused when one is there but isn't one the app reads (never skipped)."""
    signs, ahead = [(r["created"], "created")], []
    for name in (STATUS, BACKUP, TAKEN, STARTED):
        doc = _read(name)
        if doc is None:
            if os.path.lexists(os.path.join(folder(), name)):
                raise Refused(409, UNREADABLE_SIGN.format(name=name))
            continue
        if doc["id"] != r["run"] or (name == STATUS and doc["state"] in ENDINGS):
            continue
        if doc["at"] > now + AHEAD:
            ahead.append(name)
            continue
        signs.append((doc["at"], name))
    return signs, ahead


def to_end(db, now=None):
    """(server.manage update --end) The open run that may be ended by hand and the signs left out as ahead of this clock
    ((run, [names])), or None when none is open. Raises Refused (never skipping a case it can't read): while its folder
    isn't there or isn't as setup makes it, or a sign in it isn't one the app reads; once the updater has said how it
    ended (the app records that at its next poll or start, _finish); and while the run showed a sign of life within
    QUIET, or QUIET_APPLYING once it applies or goes back (the runner's longest designed silence)."""
    now = now or dbm.now()
    r = _open(db)
    if r is None:
        return None
    if _folder_ok() is None:
        raise Refused(409, FOLDER_ODD_END if _there() else FOLDER_MISSING_END)
    st = _status_of(r)
    if st and st["state"] in ENDINGS:
        raise Refused(409, ENDED_SAID_START.format(state=st["state"].replace("_", " ")))
    signs, ahead = _signs(r, now)
    names = {n for _, n in signs}
    applying = (r["state"] in ("applying", "rolling_back") or bool(names & {TAKEN, STARTED})
                or bool(st and st["state"] in ("applying", "rolling_back")))
    wait = QUIET_APPLYING if applying else QUIET
    at, what = max(signs)
    if now - at < wait:
        raise Refused(409, STILL_AT_WORK.format(ago=_ago(max(0, now - at)), what=SIGNS[what], wait=wait // 60,
                                                why=WAIT_WHY[wait]))
    return r, ahead


def end_by_hand(db, now=None):
    """(Review I3) The open run ended as failed by hand (server.manage update --end, after its typed yes): checked again
    (to_end), backup.json withdrawn first (the commit point: when the runner's rename wins now, it's at work, and this
    refuses), cancel.json for the updater, the row failed with update.fail by the command line (one entry), the freeze
    lifted (in meta: a running app lifts its own at its next poll, finding no open run), and the run's own files cleared
    (request, taken, started, withdrawn: status.json and heartbeat.json are the updater's). Returns (the run as it was,
    the files cleared, whether cancel.json was written), or None when none is open."""
    with _steps:
        now = now or dbm.now()
        got = to_end(db, now)
        if got is None:
            return None
        r = got[0]
        run, p, told = r["run"], _folder_ok(), False
        if p is not None:
            offered = _names(BACKUP, run)
            got = _withdraw(run, handed=True)
            if got == "unknown":   # (a file there it won't read, or a rename refused): fail closed
                raise Refused(409, FOLDER_ODD_END)
            if got == "taken" and offered:   # the runner's rename won just now: it's at work
                raise Refused(409, RUNNER_TOOK)
            try:
                _write(CANCEL, {"protocol": PROTOCOL, "id": run, "at": now})
                told = True
            except OSError:
                log.warning("update %s: %s couldn't be written", run, CANCEL)
        with dbm.transaction(db):
            changed = db.execute(f"UPDATE update_runs SET state='failed', message=?, finished=? WHERE id=? AND state IN "
                                 f"({', '.join('?' * len(OPEN))})", (ENDED_BY_HAND, now, r["id"], *OPEN)).rowcount
            if changed:
                activity.log(db, "update.fail", None, None, {"from": r["from_version"], "to": r["to_version"],
                                                             "stage": r["state"], "why": ENDED_BY_HAND},
                             actor=activity.COMMAND_LINE)
        thaw(db)
        _ended_first(db, run, now)
        cleared = []
        if p is not None:
            for name in (REQUEST, BACKUP, TAKEN, WITHDRAWN, STARTED):
                if _names(name, run):
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(p, name))
                        cleared.append(name)
        log.info("update %s: ended by hand", run)
        return r, cleared, told


# ---------------------------------------------------------------- the sanguity-updater thread

POLL, TICK = 2, 60   # seconds between looks while a run is open, and otherwise
_thread, _stop = None, threading.Event()


def start():
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="sanguity-updater", daemon=True)
    _thread.start()


def stop(timeout=5):
    global _thread
    _stop.set()
    _wake.set()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None


def _loop():
    """(Not paused by the freeze: it's the freeze's own.) The backup before updating, the timeouts, and finishing,
    whether or not a page polls."""
    while not _stop.is_set():
        wait = TICK
        try:
            db = dbm.connect()
            try:
                wait = POLL if step(db) else TICK
            finally:
                db.close()
        except Exception:   # weakened: logged; the thread tries again at its next look, the freeze left as it was
            log.exception("one-click update")
        _wake.wait(wait)
        _wake.clear()


# ---------------------------------------------------------------- (F7) every thread that writes pauses for the freeze

# Each thread the server names (diagnostic.THREAD_NAMES) is in exactly one of these (tests/test_updater.py Pauses): a
# new thread goes in PAUSES, its turn that writes taking pauses() or hold() (or checking frozen()), or in EXEMPT, saying
# why it needn't.
PAUSES = {"sanguity-jobs": "jobs.py", "sanguity-sync": "sync.py", "sanguity-backups": "backup_jobs.py",
          "sanguity-notify": "notify.py", "sanguity-ocr": "ocr.py", "sanguity-directory": "directory/update.py",
          "sanguity-update-check": "updates.py", "sanguity-offsite": "offsite_jobs.py"}
EXEMPT = {"MainThread": "serves requests: guard holds their writes", "https": "the same, on the HTTPS port",
          "sharing": "the sharing port's (#1339): its two routes go on through the freeze, as the listener's mark wins "
                     "(guard's exempt); a rollback keeps their activity entries",
          "sanguity-handing-on": "streams a download to its request; writes nothing",
          "sanguity-reader": "the phone app's, where nothing is updated: reads one file into a pipe, never the database",
          "sanguity-words": "the phone app's, where nothing is updated: keeps the words read in its documents",
          "sanguity-check": "the phone app's, where nothing is updated: asks the database whether it's sound, and writes nothing",
          "settings-watch": "writes server-settings.json, never the database",
          "sanguity-demo-reset": "demo mode only, where nothing is updated",
          "sanguity-updater": "the freeze's own: makes the backup and finishes the run"}
