"""Off-site backups (#156), slice 3: the off-site thread, "sanguity-offsite", beside backup_jobs' own. It sends each
backup, sealed again (offsite.seal_file), to the S3-compatible storage or WebDAV folder an admin set up
(offsite_s3.Target, offsite_webdav.Target, through net.py under Outside connections' "Off-site backups", switch outside.offsite), lists what is there, deletes old copies by
retention, now and then checks a copy by bringing it back, and keeps the key envelope up to date. Its runs are rows of
offsite_runs (schema version 69), one at a time, as backup_runs are: asked for (submit: python -m server.manage
offsite, and slice 4's page) or due.

Each tick (every TICK seconds, or at once when woken: a backup made by backup_jobs wakes it), in this order:
  1. the runs asked for, oldest first;
  2. an upload, if one is due. The first copy at a target is the newest backup alone; then with "every", each backup
     newer than the newest copy there, oldest first; with "daily" or "weekly", the newest, once the newest copy there
     is SEND_EVERY old and a newer backup exists. After the nth failed scheduled upload in a row, the next try is
     RETRY[min(n, 4) - 1] later;
  3. a prune, right after an upload done in this tick, while Sanguity deletes old copies;
  4. a list run, if none ran in the last LIST_EVERY;
  5. a check of the newest copy, CHECK_EVERY after the last one (CHECK_RETRY after one that failed).
Each is its own row, and each run that lists makes its own listing. Nothing runs while off-site copies are off, while
the settings can't be read, while they go over SFTP (not built yet), or while escrow is on and no recovery phrase is
kept.

At start-up (recover, before any worker starts): rows left queued or running failed (INTERRUPTED); then the older keys
copies still need are remembered (offsite.remember_keys), so a key line the admin deletes later doesn't strand them.
Only recover and the runs call remember_keys, one at a time (manage's own process runs them only while the app is
stopped). What a run left in the backups folder (.sanguity-offsite-*) goes with backup.clean_leftovers, which
backup_jobs.recover runs.

What the storage says is never kept: a run fails with one of offsite_s3.S3Error's sentences or one of this module's own
(Refused), never a key, a phrase or the storage's words.
"""
import collections, contextlib, datetime, hashlib, json, logging, math, os, shutil, tempfile, threading, time

from . import activity, backup, backup_jobs, clock, config as appconfig, crypto, db as dbm, net, offsite, offsite_s3, offsite_webdav, outside, settings, updater

TARGET_ERRORS = (offsite_s3.S3Error, offsite_webdav.WebDAVError)
_STOPPED_SAID = {offsite_s3.S3Error.STOPPED, offsite_webdav.WebDAVError.STOPPED}
_WRONG_SIZE_SAID = {offsite_s3.S3Error.WRONG_SIZE, offsite_webdav.WebDAVError.WRONG_SIZE}
_GONE_SAID = {offsite_s3.S3Error.GONE, offsite_webdav.WebDAVError.GONE}

log = logging.getLogger("sanguity.offsite")

PURPOSE = outside.OFFSITE   # the permit's purpose: Outside connections' kind "offsite"
TICK, RUNS_KEPT, LIST_EVERY = 60, 100, 86400       # seconds between looks; rows of offsite_runs kept; a list run's due
RETRY = (3600, 7200, 14400, 21600)                 # after the nth failed scheduled upload in a row, the next try
LATE = {"every": 30 * 3600, "daily": 30 * 3600, "weekly": 8 * 86400}   # no copy sent for this long: late
SEND_EVERY = {"daily": 86400, "weekly": 7 * 86400}   # "daily", "weekly": the newest copy's age when the next is due
CHECK_EVERY = {"monthly": 30 * 86400, "weekly": 7 * 86400}
CHECK_RETRY, ROOM_SEAL, ROOM_GET = 86400, 1.1, 2.2   # free space needed, as a share of the backup's (or copy's) size
TEMP = backup.OFFSITE_WORK                         # a run's working folder in the backups folder (mode 700)
REFRESH, FUTURE, ENVELOPES_READ = offsite.LEASE // 2, 86400, 32
ENVELOPE_HEAD = 20   # bytes: an envelope's magic, key id and nonce (SGE1, crypto.seal), the nonce new for each one
NAMED_FOR = 3600   # seconds after a run began that an envelope it names as retired may date from (the storage's clock)
KINDS = ("upload", "check", "fetch", "prune", "rekey", "list")

Config = collections.namedtuple("Config", "kind endpoint region bucket prefix addressing send daily weekly monthly deletes "
                                          "lock_days check limit_kbps escrow")
_SETTINGS = ("offsite.kind", "offsite.endpoint", "offsite.region", "offsite.bucket", "offsite.prefix", "offsite.addressing",
             "offsite.send", "offsite.keepDaily", "offsite.keepWeekly", "offsite.keepMonthly", "offsite.deletes",
             "offsite.lockDays", "offsite.check", "offsite.limitKbps", "offsite.escrow")   # Config's fields, in order


class Refused(Exception):
    """A run's own sentence (offsite_runs.message, also printed by manage). The message is one of these."""
    OFF = "Off-site copies are off."
    NOT_YET = "Off-site copies over SFTP aren't ready in this version."
    SETTINGS_UNREADABLE = ("The off-site settings can't be read just now, so nothing is sent, checked or deleted until "
                           "they can be.")
    NO_SIGN_IN = offsite_s3.S3Error.NO_SIGN_IN
    NO_PHRASE = ("Nothing is sent until a recovery phrase is made and confirmed, or the key file is kept by hand "
                 "instead.")
    NOTHING_YET = "There's no backup to send yet."
    NOT_HERE = "That backup isn't in the backups folder any more."
    NOT_VERIFIED = "That backup didn't pass its own check, so it wasn't sent. Check it under Backups."
    NO_ROOM_SEAL = "There isn't room in the backups folder to seal a copy: about {size} more is needed."
    NO_ROOM_GET = "There isn't room in the backups folder to bring a copy back and check it: about {size} more is needed."
    NO_COPY = "There's no copy of that backup at the storage."
    NOT_A_NAME = "That isn't a backup's name, like sanguity-backup-20261211-030000.tar.gz."
    SHA_DIFFERS = "The copy downloaded isn't the one Sanguity sent: its SHA-256 differs."
    DIFFERENT_HERE = "A different backup of that name is already here."
    SAME_HERE = "That backup is here already, unchanged."
    FETCHED = ("Now a backup on this server. The schedule's pruning treats it as any other: restore it before the next "
               "scheduled backup if it's older than the ones kept.")
    LISTED_NOT = "Sent. The storage's list couldn't be read afterwards, so nothing old was deleted."
    KEYS_UNREADABLE = (offsite.KEYS_UNREADABLE + " Copies are still sent, but the key envelope isn't updated and nothing "
                       "old is deleted until it can be read.")
    TOO_MANY_KEYS = ("The key envelope holds at most 64 keys, and the copies kept need more, so it wasn't written. Delete "
                     "off-site copies made before older key rotations, then try again.")
    READ_BACK = "The key envelope read back from the storage wasn't the one written."
    PRUNE_REFUSED = "Which copies to keep couldn't be worked out, so nothing was deleted."
    LEASE = ("Another Sanguity is sending copies to this folder (a recovered install, or the old server came back). "
             "Sanguity won't delete copies there until only one install uses it. Pick another folder (prefix) for one of "
             "them.")
    INTERRUPTED = "Interrupted: the app stopped while this ran. Start it again, or wait for the next scheduled try."
    BUSY = "Something off-site is running already. Wait for it to finish, then try again."
    WENT_WRONG = "Something went wrong; the app's log says what."
    NEW_SECRET = "Type the secret key again: a kept one is only used with the address it was kept for."
    NEW_PASSWORD = "Type the password again: a kept one is only used with the address and user name it was kept for."
    CHECK_FAILED = "That copy failed its check: "   # then the refusal, or backup.check's problems
    STORAGE_DELETES = "Sanguity doesn't delete copies while “My storage does” is chosen."
    LOCKED = "That copy is locked at the storage until {date}."

    def __init__(self, said, field=None):
        super().__init__(said)
        self.field = field   # the page's field it's about, or none


class Busy(Exception):
    """Another off-site run is queued or running (Refused.BUSY)."""


_thread, _stop, _wake, _ips = None, threading.Event(), threading.Event(), {}   # _ips: run id -> who asked's address
_params = {}   # (slice 4) run id -> what the run needs and the table never holds (a new phrase's bytes, delete-all), in
# memory alone, as _ips: a restart fails a queued run (recover: INTERRUPTED), so nothing is done without them


def wake():
    _wake.set()


def start():
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="sanguity-offsite", daemon=True)
    _thread.start()


def stop(timeout=5):
    """Ask the thread to stop: a run stops between pieces and pages (STOPPED). One still running when the process ends
    is recovered."""
    global _thread
    _stop.set()
    _wake.set()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None


def _should_stop():
    """Asked by the target between pieces of a copy and pages of a listing, and here between deletes: the app
    stopping, or an update's freeze (slice 4, Q5 a: the run goes back to the queue, see run)."""
    return _stop.is_set() or updater.frozen() is not None


@updater.pauses("off-site copies")
def _turn():
    """(F7, #1598) A look's runs, asked for and due: none while an update's freeze is on (a run sends, deletes and
    writes offsite_runs and the activity log). A run under way when the freeze begins stops between parts, pages and
    deletes (_should_stop), its multipart upload aborted, and goes back to the queue with nothing said and no try
    counted (slice 4, Q5 a), so the freeze isn't held up by an upload that can take hours. What was queued, and the
    backup the update made, are sent at the first look after it."""
    run_queued()
    run_due()


def _loop():
    while not _stop.is_set():
        try:
            _turn()
        except Exception:   # weakened: the thread logs where and carries on; a failed tick must not stop off-site copies
            log.exception("off-site")
        _wake.wait(TICK)
        _wake.clear()


# ---------------------------------------------------------------- the settings, the target and its permit

def config(db):
    """The off-site settings as they are saved now (Config), or None while off-site copies are off. Refused
    SETTINGS_UNREADABLE while any of them doesn't read back (nothing is sent, checked or deleted on a guess), NOT_YET
    for SFTP."""
    values, unread = settings.read_install(db)
    if settings.saved_unreadable() or any(k.startswith("offsite.") for k in unread):
        raise Refused(Refused.SETTINGS_UNREADABLE)
    got = [values[k] if k in values else settings.SETTINGS[k].default for k in _SETTINGS]
    if got[0] == "off":
        return None
    if got[0] not in ("s3", "webdav"):
        raise Refused(Refused.NOT_YET)
    return Config(*got)


def target_id(cfg):
    """offsite_copies.target: which storage and folder a copy is at (a change of any of these starts afresh)."""
    bucket = "" if cfg.kind == "webdav" else cfg.bucket
    return hashlib.sha256(f"{cfg.kind}|{cfg.endpoint}|{bucket}|{cfg.prefix}".encode("utf-8")).hexdigest()


def url():
    """The storage's address as requests go to it ("https://host[:port]/", the bucket's own name first with virtual-host
    addressing for S3), from the install's settings as they are now; None while off-site copies are off or SFTP."""
    v = settings.install_value
    kind, endpoint = v("offsite.kind"), v("offsite.endpoint")
    if kind == "webdav":
        if not endpoint:
            return None
        scheme = endpoint.split("://", 1)[0].lower()
        return f"{scheme}://{net.host_of(endpoint)}/"
    bucket = v("offsite.bucket")
    if kind != "s3" or not endpoint or not offsite_s3.bucket_name_ok(bucket):
        return None
    scheme = endpoint.split("://", 1)[0].lower()
    host = net.host_of(endpoint)
    if v("offsite.addressing") == "virtual":
        host = f"{bucket}.{host}"
    return f"{scheme}://{host}/"


def hosts():
    """The host off-site copies may go to (read before each request), or none while they're off."""
    u = url()
    return {net.host_of(u)} if u else set()


def permit(db, who=None, ip=None, actor=None):
    """The off-site storage's permit: its host alone, each contact recorded (outside.record) by its host."""
    return net.Permit(PURPOSE, hosts, lambda host, purpose: outside.record(db, None, host, purpose, who, ip, actor))


def target(db, cfg, p, stop=None):
    """The storage as cfg sets it up, signed in with the sign-in kept sealed (offsite.storage_secret)."""
    sign_in = offsite.storage_secret(db)
    if sign_in is None:
        raise Refused(offsite_webdav.WebDAVError.NO_SIGN_IN if cfg.kind == "webdav" else Refused.NO_SIGN_IN)
    if cfg.kind == "webdav":
        if "password" not in sign_in:
            raise Refused(Refused.NEW_PASSWORD)
        user = settings.install_values(db, "offsite.")["offsite.user"]
        return offsite_webdav.Target(p, cfg.endpoint, cfg.prefix, user, sign_in["password"], cfg.limit_kbps, stop=stop,
                                     owner=offsite.install_uid(db))
    if "access_key_id" not in sign_in:
        raise Refused(Refused.NEW_SECRET)
    return offsite_s3.Target(p, cfg.endpoint, cfg.bucket, cfg.prefix, cfg.region, cfg.addressing,
                             sign_in["access_key_id"], sign_in["secret"], cfg.limit_kbps, stop=stop)


# ---------------------------------------------------------------- Test connection of values not yet saved (slice 4)

TESTED_FOR = 600   # seconds a passing test of a new place counts for saving it (routes_offsite's PUT)
_TESTED = {}       # the tested key (_tested_key) -> (when its test passed, its deletes); in memory: a restart only means testing again
_PLACE = ("kind", "endpoint", "region", "bucket", "prefix", "addressing", "user")   # what a test is of, and the tested key's
_SHORT = {"lock_days": "lockDays", "keep_daily": "keepDaily", "keep_weekly": "keepWeekly", "keep_monthly": "keepMonthly",
          "limit_kbps": "limitKbps"}   # the page's names -> the settings' (slice 2 Q6)
LOCK_SAID = "Object lock is on for this bucket, so copies can be locked."   # offsite_s3.Target.test's lock step, when on


def setting_key(name):
    """The install setting for one of the page's names (lock_days -> offsite.lockDays)."""
    return "offsite." + _SHORT.get(name, name)


def _target_values(values):
    """The place's values (_PLACE), and deletes and lock_days when given, each cleaned by its setting's check
    (settings.SettingError, which never repeats the value). Missing ones are their defaults."""
    out = {}
    for name in (*_PLACE, "deletes", "lock_days"):
        d = settings.get_def(setting_key(name))
        out[name] = d.clean(values[name] if name in values else d.default)
    return out


def _url_of(v):
    """As url(), from values: "scheme://host[:port]/", the bucket's own name first with virtual-host addressing."""
    scheme = v["endpoint"].split("://", 1)[0].lower()
    host = net.host_of(v["endpoint"])
    if v["kind"] == "webdav":
        return f"{scheme}://{host}/"
    return f"{scheme}://{v['bucket']}.{host}/" if v["addressing"] == "virtual" else f"{scheme}://{host}/"


def _tested_key(v, sign_in):
    if "password" in sign_in:
        inner = hashlib.sha256(f"pw\0{sign_in['password']}".encode("utf-8")).hexdigest()
    else:
        inner = hashlib.sha256(f"{sign_in['access_key_id']}\0{sign_in['secret']}".encode("utf-8")).hexdigest()
    place = json.dumps({k: v[k] for k in _PLACE}, sort_keys=True)
    return hashlib.sha256(f"{place}\0{inner}".encode("utf-8")).hexdigest()


def sign_in_for(db, values, secret):
    """The sign-in a test or a save of values uses: secret ({"access_key_id", "secret"} for S3, {"password"} for
    WebDAV) when given, checked; else the one kept, only while the place is as saved and it's one of that kind's (R5: a
    kept secret never goes to another place): Refused NEW_SECRET or NEW_PASSWORD otherwise, NO_SIGN_IN when none is kept, SECRET_UNREADABLE when unreadable."""
    kind = values.get("kind", "s3")
    if secret is not None:
        if kind == "webdav":
            if not (isinstance(secret, dict) and set(secret) == {"password"} and offsite._password_ok(secret["password"])):
                raise ValueError(offsite.BAD_PASSWORD)
            return dict(secret)
        if not (isinstance(secret, dict) and set(secret) == {"access_key_id", "secret"}
                and all(isinstance(x, str) and offsite.SIGN_IN.fullmatch(x) for x in secret.values())):
            raise ValueError(offsite.BAD_SIGN_IN)
        return dict(secret)
    saved = settings.install_values(db, "offsite.")
    if kind == "webdav":
        if any(values[k] != saved["offsite." + k] for k in ("endpoint", "user")):   # (kind is "off" once turned off)
            raise Refused(Refused.NEW_PASSWORD, "password")
        kept = offsite.storage_secret(db)
        if kept is None:
            raise Refused(offsite_webdav.WebDAVError.NO_SIGN_IN, "password" if values["user"] else "user")
        if "password" not in kept:
            raise Refused(Refused.NEW_PASSWORD, "password")
        return kept
    if any(values[k] != saved["offsite." + k] for k in ("endpoint", "bucket", "addressing", "region")):
        raise Refused(Refused.NEW_SECRET, "secret")
    kept = offsite.storage_secret(db)
    if kept is None:
        raise Refused(Refused.NO_SIGN_IN, "access_key_id")
    if "access_key_id" not in kept:
        raise Refused(Refused.NEW_SECRET, "secret")
    return kept


def test_values(db, values, secret, who=None, ip=None, now=None):
    """Test connection of values not yet saved (S3 or WebDAV): cleaned first (settings.SettingError before any request).
    secret: the sign-in typed, or None for the one kept (sign_in_for). Notes offsite.test {"host", "ok"}; a passing
    test is remembered for TESTED_FOR."""
    v = _target_values(values)
    if v["kind"] not in ("s3", "webdav"):
        raise Refused(Refused.OFF if v["kind"] == "off" else Refused.NOT_YET)
    sign_in = sign_in_for(db, v, secret)
    host = net.host_of(v["endpoint"]) if v["endpoint"] else ""
    steps, field = None, None
    try:
        p = net.Permit(PURPOSE, {net.host_of(_url_of(v))},
                       lambda h, purpose: outside.record(db, None, h, purpose, who, ip))
        if v["kind"] == "webdav":
            t = offsite_webdav.Target(p, v["endpoint"], v["prefix"], v["user"], sign_in["password"])
        else:
            t = offsite_s3.Target(p, v["endpoint"], v["bucket"], v["prefix"], v["region"], v["addressing"],
                                  sign_in["access_key_id"], sign_in["secret"])
    except TARGET_ERRORS as e:
        steps, field = [{"step": "write", "ok": False, "said": str(e)}], e.field
    if steps is None:
        steps = t.test(v["deletes"], v["lock_days"])
        field = t.failed_field
    for s in steps:
        if s["step"] == "lock":
            s["lock"] = s["ok"] and s["said"] == LOCK_SAID
    ok = len(steps) == 5 and all(s["ok"] for s in steps)
    lock_on = any(s.get("lock") for s in steps)
    activity.log(db, "offsite.test", who, detail={"host": host[:255], "ok": ok}, ip=ip)
    t0 = now if now is not None else time.time()
    for k in [k for k, (at, _) in _TESTED.items() if t0 - at > TESTED_FOR]:
        _TESTED.pop(k, None)
    if ok:
        _TESTED[_tested_key(v, sign_in)] = (t0, v["deletes"])
    return {"steps": steps, "ok": ok, "lock_on": lock_on,   # (a failed step's field: beside the steps, as a refusal's is)
            **({"code": "offsite_field", "field": field} if field else {})}


def tested(values, secret, now=None, deletes="sanguity"):
    """Whether values (the place's, as test_values takes them) with the sign-in secret passed a test within
    TESTED_FOR; a pass with “My storage does” (no delete tried) counts only for saving that."""
    v = _target_values(values)
    got = _TESTED.get(_tested_key(v, secret))
    return (got is not None and (now if now is not None else time.time()) - got[0] <= TESTED_FOR
            and (got[1] == "sanguity" or deletes == "storage"))


def needed(db):
    """The outer key ids of every copy not deleted, at any target: the data keys still needed. From the table alone,
    never a listing, so a listing that's partial or the storage's own never shrinks it."""
    return {r[0] for r in db.execute("SELECT DISTINCT key_id FROM offsite_copies WHERE state != 'deleted'")}


# ---------------------------------------------------------------- runs

def _busy(db):
    r = db.execute("SELECT * FROM offsite_runs WHERE state IN ('queued', 'running') ORDER BY id LIMIT 1").fetchone()
    return dict(r) if r else None


def submit(db, kind, who=None, ip=None, name=None, origin="manual", actor=None, now=None, params=None):
    """Queue an off-site run; returns its id. Busy while another is queued or running. who: the admin who asked (a
    session row); else actor names who did (activity.COMMAND_LINE), the schedule's by default. params: kept in memory
    for the run (_params), before the thread is woken."""
    if kind not in KINDS or origin not in ("manual", "schedule"):
        raise ValueError("Not an off-site run.")
    if kind in ("check", "fetch") or name is not None:
        name = backup_named(name)
    with dbm.transaction(db):
        if _busy(db):
            raise Busy(Refused.BUSY)
        rid = db.execute("""INSERT INTO offsite_runs(kind, origin, state, file, created_by, created_name, created)
                            VALUES(?, ?, 'queued', ?, ?, ?, ?)""",
                         (kind, origin, name, who["id"] if who else None,
                          who["username"] if who else (actor or activity.SCHEDULED_BACKUP), now or dbm.now())).lastrowid
        db.execute("DELETE FROM offsite_runs WHERE id <= ?", (rid - RUNS_KEPT,))
    _ips[rid] = ip
    if params is not None:
        _params[rid] = params
    wake()
    return rid


def backup_named(name):
    """The backup's name for name, a backup's (sanguity-backup-YYYYMMDD-HHMMSS.tar.gz) or its copy's (.sge); else
    Refused(NOT_A_NAME)."""
    if isinstance(name, str) and offsite.NAME.fullmatch(name):
        name = offsite.backup_name(name)
    if not (isinstance(name, str) and backup.NAME.fullmatch(name)):
        raise Refused(Refused.NOT_A_NAME)
    return name


def run_queued():
    """Run what was asked for, oldest first. Returns how many ran."""
    db = dbm.connect()
    try:
        ids = [r[0] for r in db.execute("SELECT id FROM offsite_runs WHERE state='queued' ORDER BY id")]
    finally:
        db.close()
    for rid in ids:
        if _stop.is_set():
            break
        run(rid)
    return len(ids)


def _config_due(db):
    """The settings when anything may be due: None while off-site copies are off or their settings can't be read
    (status says why), or a run is queued or running."""
    try:
        cfg = config(db)
    except Refused:
        return None
    return None if cfg is None or _busy(db) else cfg


def _no_phrase(db):
    """Whether no recovery phrase is kept, so nothing is sent while escrow is on. One kept that can't be read isn't
    none: the upload is tried, and fails saying so (offsite.Refused.PHRASE_UNREADABLE)."""
    return dbm.meta_get(db, offsite.RECOVERY_META) is None


def _local(now=None):
    """The backups in the backups folder, oldest first, by name (the time each was made); any dated ahead of the clock
    first of all (backup.ahead): the newest is never one while there's another."""
    names = [os.path.basename(p) for p in backup.list_backups()]
    return sorted(names, key=lambda n: (not backup.ahead(n, now), n))


def _named_at(name):
    """The time in a copy's name, 0 where that is no day of the calendar."""
    try:
        return backup.made_at(name)
    except ValueError:
        return 0


def _newest_sent(db, tid, now):
    """(the newest copy's name, when the last was sent) at a target, (None, None) without one. Copies dated ahead of the
    clock don't count: they'd hold every new backup back until that date. For a time sent noted by a clock ahead, the one in
    the copy's name: taken as now, it would put the next copy off, and late, at every look."""
    rows = [r for r in db.execute("SELECT name, uploaded FROM offsite_copies WHERE target=?", (tid,))
            if not backup.ahead(r["name"], now)]
    return (max((r["name"] for r in rows), default=None),
            max((min(r["uploaded"] if r["uploaded"] <= now + backup.AHEAD else _named_at(r["name"]), now) for r in rows), default=None))


def _retry_at(db):
    """When the next scheduled upload may be tried: RETRY[min(n, 4) - 1] after the last of n scheduled uploads that
    failed in a row (any upload done ends the spell; Refused.OFF failures are skipped); 0 when none failed."""
    n, last = 0, None
    for r in db.execute("""SELECT state, origin, message, created, finished FROM offsite_runs WHERE kind='upload'
                           AND state IN ('done', 'failed') ORDER BY id DESC"""):
        if r["state"] == "done" or r["created"] > dbm.now() + backup.AHEAD:   # (or noted by a clock that was ahead)
            break
        if r["origin"] == "schedule" and r["message"] != Refused.OFF:
            n += 1
            last = last or r["finished"] or r["created"]
    return last + RETRY[min(n, len(RETRY)) - 1] if n else 0


def _to_send(db, cfg, tid, now):
    """The backups due to be sent now, oldest first: the newest alone to a target that has none; then with "every"
    each one newer than the newest copy there; with "daily" or "weekly" the newest, when it's newer than the newest
    copy there and that was sent SEND_EVERY ago or more. Never one that's there already (a lone backup dated ahead of the
    clock, which _newest_sent doesn't count), unless its copy failed its check: that one is sent again."""
    there = {r["name"] for r in db.execute("""SELECT name FROM offsite_copies WHERE target=? AND state='present'
                                              AND check_ok IS NOT 0""", (tid,))}
    return [n for n in _newer(db, cfg, tid, now) if n not in there]


def _newer(db, cfg, tid, now):
    """_to_send's, by the names' dates alone."""
    local = _local(now)
    newest = _newest_sent(db, tid, now)
    if not local:
        return []
    if newest[0] is None:
        return [local[-1]]
    if cfg.send == "every":
        return [n for n in local if n > newest[0] and not backup.ahead(n, now)]
    return [local[-1]] if local[-1] > newest[0] and now - newest[1] >= SEND_EVERY[cfg.send] else []


def _list_due(db, now):
    """Whether a list run is due: none was made in the last LIST_EVERY."""
    return db.execute("SELECT 1 FROM offsite_runs WHERE kind='list' AND created > ? LIMIT 1",
                      (now - LIST_EVERY,)).fetchone() is None


def _check_due(db, cfg, tid, now):
    """The newest copy at this target, when a check is due: CHECK_EVERY after the first copy was sent there or the
    last check of one, whichever is later; CHECK_RETRY after a check that failed. None otherwise, or while checks
    are off."""
    name, at = _check_at(db, cfg, tid)
    return name if at is not None and now >= at else None


def _phrase_off_due(db, cfg, now):
    """Whether the key envelopes are to be deleted again: the recovery phrase was turned off and is still kept, and the
    last try was TRY_AGAIN ago or more. Once the phrase is forgotten, what's left is tried at each look (_envelope)."""
    note = _env_note(db)
    if cfg.escrow or note["asked"] is None or not phrase_off_asked(db):
        return False
    return now - note["tried"] >= TRY_AGAIN


def _due(db, kind, name=None, now=None, params=None):
    """Queue and run one of the schedule's runs; its row, or None when another got in first."""
    try:
        rid = submit(db, kind, name=name, origin="schedule", now=now, params=params)
    except Busy:
        return None
    run(rid, now)
    return dict(db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone())


def run_due(now=None):
    """Make the runs due now, in the module's order, each run before the next is made. Returns their ids."""
    made = []
    db = dbm.connect()
    try:
        cfg = _config_due(db)
        if cfg is None or (cfg.escrow and _no_phrase(db)):
            return made
        t, tid = now or dbm.now(), target_id(cfg)
        if _phrase_off_due(db, cfg, t):   # (turned off, its envelopes not all deleted: tried again)
            r = _due(db, "prune", None, now, params={"envelopes": True})
            if r is None:
                return made
            made.append(r["id"])
            if _stop.is_set():
                return made
        sent = False
        if t >= _retry_at(db):
            for name in _to_send(db, cfg, tid, t):
                r = _due(db, "upload", name, now)
                if r is None:
                    return made
                made.append(r["id"])
                if _stop.is_set():
                    return made
                sent = sent or r["state"] == "done"
                if r["state"] != "done" and r["message"] not in (Refused.NOT_HERE, Refused.NOT_VERIFIED):
                    sent = False   # (nothing is deleted after a failed upload)
                    break   # (a backup that can't be sent is passed over; anything else waits for the next try)
        if sent and cfg.deletes == "sanguity" and not _stop.is_set():
            r = _due(db, "prune", None, now)
            if r is None:
                return made
            made.append(r["id"])
        if not _stop.is_set() and _list_due(db, t):
            r = _due(db, "list", None, now)
            if r is None:
                return made
            made.append(r["id"])
        name = None if _stop.is_set() else _check_due(db, cfg, tid, t)
        if name is not None:
            r = _due(db, "check", name, now)
            if r is not None:
                made.append(r["id"])
    finally:
        db.close()
    return made


class _Run:
    """One run's: its row, the settings and the target, what it notes in the activity log, its clock."""

    def __init__(self, db, r, now, who, ip, actor):
        self.db, self.row, self.rid, self._now = db, r, r["id"], now
        self.who = who
        self.note = lambda action, detail: activity.log(db, action, who, detail=detail, ip=ip, actor=actor)
        self.cfg = config(db)
        if self.cfg is None:
            raise Refused(Refused.OFF)
        self.tid = target_id(self.cfg)
        self.target = target(db, self.cfg, permit(db, who, ip, actor), stop=_should_stop)
        self.say = _progress(db, self.rid)
        self.params = _params.get(self.rid)

    def now(self):
        return self._now if self._now is not None else dbm.now()

    def stage(self, stage):
        self.db.execute("UPDATE offsite_runs SET stage=?, done=NULL, total=NULL WHERE id=?", (stage, self.rid))


def _progress(db, rid):
    last = [0.0]

    def say(stage, done, total):
        t = time.monotonic()
        if t - last[0] < 0.5 and done < total:
            return
        last[0] = t
        db.execute("UPDATE offsite_runs SET stage=?, done=?, total=? WHERE id=?", (stage, done, total, rid))
    return say


def _failing_before(db, rid):
    """Whether the last upload before this one failed (a spell of failures, already noted)."""
    r = db.execute("""SELECT state FROM offsite_runs WHERE kind='upload' AND state IN ('done', 'failed') AND id < ?
                      ORDER BY id DESC LIMIT 1""", (rid,)).fetchone()
    return r is not None and r["state"] == "failed"


def run(rid, now=None):
    """Run one queued off-site run (in the thread, manage's own process, or a test). now: the clock it goes by."""
    db, requeued = dbm.connect(), False
    try:
        if db.execute("UPDATE offsite_runs SET state='running', started=? WHERE id=? AND state='queued'",
                      (now or dbm.now(), rid)).rowcount != 1:
            return   # someone else took it
        r = db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone()
        who = {"id": r["created_by"], "username": r["created_name"]} if r["created_by"] else None
        actor, ip = None if who else r["created_name"], _ips.get(rid)
        failing = r["kind"] == "upload" and _failing_before(db, rid)
        said = None
        try:
            ctx = _Run(db, r, now, who, ip, actor)
            globals()["_" + r["kind"]](db, r, ctx)
        except (Refused, offsite.Refused, *TARGET_ERRORS, net.Refused) as e:   # each message a fixed sentence
            said = str(e)
        except Exception:   # weakened: logged where, never what; the run says WENT_WRONG
            log.exception("off-site run %s", rid)
            said = Refused.WENT_WRONG
        if said in _STOPPED_SAID and updater.frozen() is not None and not _stop.is_set():
            # (Q5 a) stopped by an update's freeze: back in the queue, as asked, for the first look after it
            db.execute("""UPDATE offsite_runs SET state='queued', stage=NULL, done=NULL, total=NULL, started=NULL
                          WHERE id=? AND state='running'""", (rid,))
            requeued = True
            return
        if said is not None:
            db.execute("UPDATE offsite_runs SET state='failed', stage=NULL, message=?, finished=? WHERE id=? AND state='running'",
                       (said, now or dbm.now(), rid))
            if r["kind"] == "upload" and not failing:   # once per spell of failures, not at every retry
                activity.log(db, "offsite.fail", who, detail={"error": said[:300]}, ip=ip, actor=actor)
    finally:
        if not requeued:   # (one back in the queue keeps who asked's address and its parameters for its next start)
            _ips.pop(rid, None)
            _params.pop(rid, None)
        db.close()


def _done(db, ctx, message=None, ok=None, result=None):
    db.execute("UPDATE offsite_runs SET state='done', stage=NULL, ok=?, message=?, result=?, finished=? WHERE id=?",
               (None if ok is None else int(ok), message, None if result is None else json.dumps(result), ctx.now(),
                ctx.rid))


def _mb(n):
    return f"{max(1, math.ceil(n / (1 << 20)))} MB"


def _room(need, sentence):
    """Refused(sentence) with the shortfall, when the backups folder hasn't need bytes free."""
    free = shutil.disk_usage(appconfig.BACKUP_DIR).free
    if free < need:
        raise Refused(sentence.format(size=_mb(need - free)))


def _work():
    """A run's own working folder in the backups folder (mode 700): removed when the run ends, and at start-up."""
    return tempfile.mkdtemp(prefix=TEMP, dir=appconfig.BACKUP_DIR)


def _hold(name, work):
    """The backup name, linked into the run's folder so pruning it meanwhile doesn't take it from the run (the backup
    itself where the folder can't link). NOT_HERE when it's gone."""
    src = os.path.join(appconfig.BACKUP_DIR, name)
    if not (backup.NAME.match(name) and os.path.isfile(src)):
        raise Refused(Refused.NOT_HERE)
    held, gone = os.path.join(work, name), False
    try:
        os.link(src, held)
    except FileNotFoundError:
        gone = True
    except OSError:   # (a folder that can't hold links: the backup is read where it is)
        held = src
    if gone:
        raise Refused(Refused.NOT_HERE)
    return held


def _verified(path, ctx):
    """The backup's manifest, once backup.verify passes (NOT_VERIFIED otherwise)."""
    manifest = None
    try:
        manifest = backup.verify(path, lambda d, t: ctx.say("checking", d, t))
    except backup.BackupError:
        manifest = None
    if manifest is None:
        raise Refused(Refused.NOT_VERIFIED)
    return manifest


def _locks(ctx):
    """Whether what this run sends is locked: "Lock each copy for", once the storage says the bucket has object lock.
    Any other answer stops the run before anything is sent or a lock is noted (off-site 8): storage without object lock
    may take a lock's headers and ignore them, and the days can be set after Test connection passed without one."""
    if ctx.cfg.kind != "s3" or not ctx.cfg.lock_days:
        return False
    on = ctx.target.lock_known()
    if not on:
        raise offsite_s3.S3Error(offsite_s3.LOCK_UNKNOWN_ASKED if on is None else offsite_s3.LOCK_OFF_ASKED)
    return True


def _upload(db, r, ctx):
    """Send a backup (the row's, else the newest): verified, sealed again under K_out in the run's folder, sent with
    its hash (offsite_s3.Target.put), and recorded; then the listing and the key envelope (_after_send)."""
    cfg = ctx.cfg
    if cfg.escrow and offsite.recovery_entropy(db) is None:
        raise Refused(Refused.NO_PHRASE)
    local = _local()
    name = r["file"] or (local[-1] if local else None)
    if name is None:
        raise Refused(Refused.NOTHING_YET)
    db.execute("UPDATE offsite_runs SET file=? WHERE id=?", (name, ctx.rid))
    use_lock = _locks(ctx)
    work = _work()
    try:
        held = _hold(name, work)
        ctx.stage("checking")
        offsite.check_name(name, _verified(held, ctx))
        _room(ROOM_SEAL * os.path.getsize(held), Refused.NO_ROOM_SEAL)
        ctx.stage("sealing")
        obj = offsite.object_name(name)
        sealed_path = os.path.join(work, obj)
        sealed = offsite.seal_file(held, sealed_path)
        ctx.stage("sending")
        with contextlib.suppress(*TARGET_ERRORS, net.Refused):   # (uploads a stop left: tidied when it can be)
            ctx.target.abort_stale()
        now = ctx.now()
        if use_lock:   # (noted before it's sent: a copy the storage locked is never taken as unlocked)
            offsite.note_lock(db, cfg.lock_days, now + cfg.lock_days * 86400, now)
        ctx.target.put(obj, sealed_path, sealed.sha256, lambda d, t: ctx.say("sending", d, t),
                       now + cfg.lock_days * 86400 if use_lock else None)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    db.execute("""INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state)
                  VALUES(?, ?, ?, ?, ?, ?, 'present')
                  ON CONFLICT(target, name) DO UPDATE SET size=excluded.size, sha256=excluded.sha256,
                      key_id=excluded.key_id, uploaded=excluded.uploaded, state='present', gone=NULL, checked=NULL,
                      check_ok=NULL""", (ctx.tid, name, sealed.size, sealed.sha256, sealed.key_id, now))
    ctx.note("offsite.upload", {"name": name, "size": sealed.size})
    after, message = _after_send(db, ctx)
    _done(db, ctx, message=message, result={"name": name, "size": sealed.size, **after})


def _after_send(db, ctx):
    """After a copy is sent: a fresh listing, what's gone marked, and the key envelope. (what _envelope says,
    the run's message): LISTED_NOT when the listing couldn't be read, so nothing was marked, written or deleted."""
    listing = None
    try:
        listing = _listing(ctx)
    except (*TARGET_ERRORS, net.Refused):
        listing = None
    if listing is None:
        return {**_NO_ENVELOPE, "listed": False}, Refused.LISTED_NOT
    _mark(db, ctx, listing)
    return _envelope(db, ctx, listing), None


# ---------------------------------------------------------------- the listing, and the key envelope

_NO_ENVELOPE = {"lease": False, "future": None, "missing_keys": 0, "keys_unreadable": False, "envelope": None}


def _listing(ctx):
    """Every object in the folder (offsite_s3.Target.list: whole, or S3Error)."""
    ctx.stage("listing")
    return ctx.target.list()


def _copies_in(listing):
    """The backups' names of the copies in a listing."""
    return {offsite.backup_name(i["name"]) for i in listing if offsite.NAME.fullmatch(i["name"])}


def _mark(db, ctx, listing):
    """The rows at this target as the whole listing has them: a copy listed again is present; one present and gone is
    missing, or, while the storage deletes old copies, expired when older than the oldest copy still listed (its own
    rule takes the oldest first). Notes offsite.missing for those newly missing. Returns how many. On WebDAV, where a
    server can leave part of a file, one listed with another size than was sent failed its check (check_ok 0)."""
    listed, now = _copies_in(listing), ctx.now()
    oldest = min(listed) if listed else None
    sizes = {offsite.backup_name(i["name"]): i["size"] for i in listing if offsite.NAME.fullmatch(i["name"])}
    rows = db.execute("SELECT id, name, state, size, check_ok FROM offsite_copies WHERE target=? AND state != 'deleted'",
                      (ctx.tid,)).fetchall()
    missing = 0
    for r in rows:
        if r["name"] in listed:
            if r["state"] != "present":
                db.execute("UPDATE offsite_copies SET state='present', gone=NULL WHERE id=?", (r["id"],))
            if ctx.cfg.kind == "webdav" and sizes[r["name"]] != r["size"] and r["check_ok"] != 0:
                db.execute("UPDATE offsite_copies SET checked=?, check_ok=0 WHERE id=?", (now, r["id"]))
        elif r["state"] == "present":
            expired = ctx.cfg.deletes == "storage" and oldest is not None and r["name"] < oldest
            db.execute("UPDATE offsite_copies SET state=?, gone=? WHERE id=?",
                       ("expired" if expired else "missing", now, r["id"]))
            missing += not expired
    if missing:
        ctx.note("offsite.missing", {"n": missing})
    return missing


def _envelope(db, ctx, listing, force=False, new=None):
    """Keep the key envelope at the storage up to date, and say what the envelopes there say: {"lease", "future",
    "missing_keys" (copies needing a key no longer had), "keys_unreadable", "envelope" (its name)}. The older keys
    copies need are remembered first, whatever escrow is (offsite.remember_keys). While escrow is off, there's no
    envelope (and no lease). Reads the newest ENVELOPES_READ envelopes listed. This install's own is the highest
    that opens with the phrase and that it wrote; one written by another install (any it can't open, or another
    writer's) is never written over. The lease holds while another writer's that opens is younger than offsite.LEASE,
    or one that doesn't open was last changed less than that ago, unless it's one of this install's own under a phrase
    since replaced (retired, below); "future" is the latest date past now + FUTURE that any gives. Written (under a
    lock, and on WebDAV, as a new number) when forced, when there's none of ours, when what it would hold changed, when
    ours is REFRESH old, or dated ahead of now, once a copy has been sent there; then read back and opened, or READ_BACK. It
    holds the key file's keys, the older ones copies need (offsite.remember_keys, from the table alone), and the keys
    of another writer under the same phrase while its lease holds; more than offsite.MOST_KEYS is TOO_MANY_KEYS, never
    trimmed. Older keys that can't be read leave it as it is (keys_unreadable).

    After a write, this install's older envelopes (a lower number) and its retired ones are deleted once their lock
    has ended (_tidy), while Sanguity deletes old copies; never in "storage" mode.

    new (slice 4, Q7 a; M7, slice 5): a new recovery phrase's 16 bytes. The envelope is written under the next number
    (offsite.next_envelope_name), never in place, read back and opened with it. Its name and this install's older ones
    are noted as retired on the run before it's sent (_note_retired), so however the run ends none of them holds the
    lease; on a failed read-back the name just written is tidied, and only what is left stays noted (another
    install's found under it, as both took the same number, is left alone and holds the lease). The old phrase and
    envelope stay untouched. Only after read-back succeeds is it kept (offsite.set_recovery_entropy)
    and offsite.phrase noted; then this install's envelopes under the old phrase are tidied, and those left (locked, or
    "storage" mode) are "retired": named in the result, so they never hold the lease."""
    out = dict(_NO_ENVELOPE)
    need = needed(db)
    remembered = None
    try:
        remembered = offsite.remember_keys(db, need)
    except crypto.KeyError_:
        remembered = None
    if remembered is None:
        out["keys_unreadable"] = True
    else:
        keys, missing = offsite.envelope_keys(list(crypto.keyring.load()[1].values()), remembered, need)
        out["missing_keys"] = db.execute("""SELECT COUNT(*) FROM offsite_copies WHERE state != 'deleted'
                                            AND key_id IN (SELECT value FROM json_each(?))""",
                                         (json.dumps(sorted(missing)),)).fetchone()[0]
    if not ctx.cfg.escrow:
        if new is not None:   # (the routes set a phrase at once while escrow is off: never a run's)
            raise Refused(Refused.NO_PHRASE)
        at = {i["name"]: i["at"] for i in listing}   # (this install's own, under a phrase turned off, tried again here)
        _note_seen(db, ctx.tid, at)
        left = _tidy(db, ctx, listing, at, sorted(_retired(db, ctx.tid, at)), ctx.now())
        if left:
            out["retired"], out["target"] = left, ctx.tid
        return out
    entropy = offsite.recovery_entropy(db)
    if entropy is None:
        raise Refused(Refused.NO_PHRASE)
    ctx.stage("envelope")
    uid, now = offsite.install_uid(db), ctx.now()
    at = {i["name"]: i["at"] for i in listing}
    names = offsite.envelope_names(list(at))
    retired = _retired(db, ctx.tid, at)
    mine, ours, others, future = None, [], [], []
    for name in names[:ENVELOPES_READ]:
        env = _read_envelope(ctx, name, entropy)
        if env is False:   # deleted since it was listed
            continue
        if env is None and name not in retired and _half_sent(db, ctx, name):
            retired.add(name)
        if env is None and name in retired:   # (ours, under a phrase since replaced: never another's lease)
            future += [t for t in (at[name],) if t > now + FUTURE]
            continue
        if env is None or env["writer"] != uid:
            dated = at[name] if env is None else env["updated"]
            if (env is None and at[name] >= now - offsite.LEASE) or (env is not None and offsite.other_writer(env, uid, now)):
                out["lease"] = True
                if env is not None:
                    others.append(env)
            future += [t for t in (dated, at[name]) if t > now + FUTURE]
            continue
        future += [t for t in (env["updated"], at[name]) if t > now + FUTURE]
        ours.append(name)
        if mine is None:
            mine = (name, env)
    out["future"] = max(future) if future else None
    _note_seen(db, ctx.tid, at, ours)
    if remembered is None:
        if new is not None:
            raise Refused(Refused.KEYS_UNREADABLE)
        return out
    for env in others:
        keys += [k for k in env["keys"] if k not in keys]
    if len(keys) > offsite.MOST_KEYS:
        raise Refused(Refused.TOO_MANY_KEYS)
    if not db.execute("SELECT 1 FROM offsite_copies WHERE target=? AND state != 'deleted' LIMIT 1", (ctx.tid,)).fetchone():
        out["envelope"] = mine and mine[0]
        if new is not None:   # (nothing sent there yet: nothing for an envelope to open, so the phrase is kept at once)
            _note_retired(db, ctx, [*ours, *retired])
            _new_phrase(db, ctx, new)
            out["envelope"] = None
            out["retired"] = _tidy(db, ctx, listing, at, _once(ours + sorted(retired)), now)
        return out   # (nothing sent there yet: nothing for an envelope to open)
    if not (force or new is not None or mine is None or mine[1]["keys"] != keys or now - mine[1]["updated"] >= REFRESH
            or mine[1]["updated"] > now):
        out["envelope"] = mine[0]
        return out
    use_lock = _locks(ctx)
    dav = ctx.cfg.kind == "webdav"
    if use_lock or new is not None or (dav and names):   # (dav: a rename over one can lose it, offsite_webdav)
        name = offsite.next_envelope_name(list(at))
    elif mine is not None:
        name = mine[0]
    elif "sanguity-keys.sge" not in at:
        name = "sanguity-keys.sge"
    else:
        name = offsite.next_envelope_name(list(at))
    under = entropy if new is None else new
    blob = offsite.seal_envelope(under, keys, uid, now)
    if use_lock:
        offsite.note_lock(db, ctx.cfg.lock_days, now + ctx.cfg.lock_days * 86400, now)
    if dav:   # (as M7 below, by what was sent: a name alone may be another install's by then)
        _note_retired(db, ctx, [*ours, *retired] if new is not None else retired, {name: blob})
    elif new is not None:   # (M7: whatever stops the run from here, none of these ever holds the lease)
        _note_retired(db, ctx, [name, *ours, *retired])
    ctx.target.write(name, blob, now + ctx.cfg.lock_days * 86400 if use_lock else None)
    back = _read_envelope(ctx, name, under, blob)
    if back is not True:
        if new is not None:   # M7: remove or retire the failed new envelope so it never holds the lease
            left = [name] if back is None else []   # (not there: it may show up yet; False: another's, left alone)
            if back == "damaged":
                listing.append({"name": name, "size": len(blob), "at": now})
                at[name] = now
                left = _tidy(db, ctx, listing, at, [name], now)
            _note_retired(db, ctx, [*left, *retired])
        raise Refused(Refused.READ_BACK)
    listing.append({"name": name, "size": len(blob), "at": now})
    at[name] = now
    out["envelope"] = name
    with contextlib.suppress(*TARGET_ERRORS, net.Refused):   # (the envelope as the storage dates it, for the record of what is there)
        _note_seen(db, ctx.tid, {i["name"]: i["at"] for i in ctx.target.list()}, [name] if new is not None else [*ours, name])
    number = offsite._envelope_number(name)
    if new is not None:
        _new_phrase(db, ctx, new)
        out["retired"] = _tidy(db, ctx, listing, at, [n for n in _once(ours + sorted(retired)) if n != name], now)
    else:
        _tidy(db, ctx, listing, at, [n for n in ours if offsite._envelope_number(n) < number], now)
        left = _tidy(db, ctx, listing, at, sorted(retired - {name, *ours}), now)   # (ours still open: no lease)
        if left:
            out["retired"] = left   # (carried on, so they stay known while older runs' rows go)
    if "retired" in out:
        out["target"] = ctx.tid
    return out


def _once(names):
    """names, each once, in order: one noted as retired by a run that then failed can still be one of ours."""
    return list(dict.fromkeys(names))


ENV_META = offsite.ENV_META   # meta, plain: {"asked", "tried", "left"}: see _env_note
TRY_AGAIN = 3600   # seconds between tries at deleting the key envelopes after the recovery phrase was turned off


def _env_note(db):
    """What is kept of this install's own key envelopes that are still at a storage after Sanguity tried to delete them,
    and of a turned-off recovery phrase whose envelopes aren't all deleted yet: {"asked": when the phrase was turned
    off (None: it wasn't, or it's forgotten), "tried": when the deletes were last tried, "left": {target id: {envelope
    name: when the storage last changed it}}, "known": the same of those there while a phrase is kept, which become
    "left" when it's forgotten}. Never a name of another install's: only those _tidy found to be ours.
    One that can't be read is as none."""
    out = {"asked": None, "tried": 0, "left": {}, "known": {}}
    try:
        got = json.loads(dbm.meta_get(db, ENV_META) or "{}")
    except ValueError:
        return out
    if not isinstance(got, dict):
        return out
    if isinstance(got.get("asked"), int) and not isinstance(got.get("asked"), bool):
        out["asked"] = got["asked"]
    if isinstance(got.get("tried"), int) and not isinstance(got.get("tried"), bool):
        out["tried"] = got["tried"]
    for k in ("left", "known"):
        for tid, names in (got[k].items() if isinstance(got.get(k), dict) else ()):
            if isinstance(tid, str) and isinstance(names, dict):
                out[k][tid] = {n: t for n, t in names.items() if isinstance(n, str) and offsite.ENVELOPE.fullmatch(n)
                               and isinstance(t, int) and not isinstance(t, bool)}
    return out


def _env_save(db, note):
    """note (_env_note's) kept, or nothing kept when it says nothing."""
    note = {"asked": note["asked"], "tried": note["tried"], **{k: {t: n for t, n in note[k].items() if n} for k in ("left", "known")}}
    if note["asked"] is None:
        note["tried"] = 0
    dbm.meta_set(db, ENV_META, None if note == {"asked": None, "tried": 0, "left": {}, "known": {}} else
                 json.dumps(note, sort_keys=True, separators=(",", ":")))


def phrase_off_asked(db):
    """Whether the recovery phrase was turned off and is still kept: its key envelopes at the storage are being deleted
    first (_forget_phrase), and tried again until they are."""
    return _env_note(db)["asked"] is not None and dbm.meta_get(db, offsite.RECOVERY_META) is not None


def ask_phrase_off(db, now=None, tried=0):
    """Note that the recovery phrase was turned off (the deletes tried at tried)."""
    with _env_edit(db) as note:
        note["asked"], note["tried"] = now or dbm.now(), tried


def forget_phrase_asked(db):
    """The note that the recovery phrase was turned off dropped: it's wanted again (escrow on)."""
    with _env_edit(db) as note:
        note["asked"] = None


def forget_phrase_now(db):
    """The recovery phrase forgotten, and with it the note that it was waiting to be: the envelopes that stay named."""
    offsite.set_recovery_entropy(db, None)
    with _env_edit(db) as note:
        note["asked"] = None
        for tid, names in note["known"].items():   # (what the phrase opened, wherever it is, is left there from now on)
            note["left"][tid] = {**names, **note["left"].get(tid, {})}
        note["known"] = {}


@contextlib.contextmanager
def _env_edit(db):
    """The note read, handed to be changed, and kept, in one write: two threads never write over each other's."""
    with contextlib.nullcontext() if db.in_transaction else dbm.transaction(db):
        note = _env_note(db)
        yield note
        _env_save(db, note)


def _note_seen(db, tid, at, own=None):
    """A whole listing of the target tid just read (at: name -> when it was last changed): an envelope noted there that is
    gone, or was changed since, is noted no more; own (while the phrase is on): this install's, as it opened them, and
    those noted before that are still as they were."""
    with _env_edit(db) as note:
        note["left"][tid] = {n: at[n] for n, t in note["left"].get(tid, {}).items() if n in at and at[n] == t}
        if own is not None:
            before = note["known"].get(tid, {})
            note["known"][tid] = {**{n: t for n, t in before.items() if at.get(n) == t}, **{n: at[n] for n in own if n in at}}


def envelopes_left(db, tid, now=None):
    """The key envelopes this install wrote that are known to be still at the target tid, by name and when each was last
    changed; {} for none."""
    return dict(_env_note(db)["left"].get(tid, {}))


def _note_retired(db, ctx, names, sent=None):
    """The run's result for as long as it hasn't ended done: names, this install's own envelopes that never hold the
    lease however it ends (_retired), or nothing. Written before what it guards against (a new phrase's envelope sent,
    or the phrase kept), so a failure, a kill or an update's freeze after it changes nothing. sent: {name: envelope}
    about to be sent there (WebDAV), noted by how it begins (_half_sent)."""
    note = {"retired": sorted(set(names)), "target": ctx.tid}
    if sent:
        note["sent"] = {n: blob[:ENVELOPE_HEAD].hex() for n, blob in sent.items()}
    db.execute("UPDATE offsite_runs SET result=? WHERE id=?", (json.dumps(note) if names or sent else None, ctx.rid))


def _half_sent(db, ctx, name):
    """Whether the envelope name, which doesn't open, is what a run of this install's that didn't end well sent there
    (all or part of it): it begins as that one did, with its own nonce. Never by its name alone, as another install
    may have taken it since."""
    heads = []
    for r in db.execute("SELECT result FROM offsite_runs WHERE result LIKE '%\"sent\"%'"):
        got = json.loads(r["result"])
        if got.get("target") == ctx.tid and isinstance(got.get("sent"), dict) and name in got["sent"]:
            heads.append(bytes.fromhex(got["sent"][name]))
    if not heads:
        return False
    blob = None
    try:
        blob = ctx.target.read(name)
    except TARGET_ERRORS as e:
        if e.said not in _WRONG_SIZE_SAID | _GONE_SAID:
            raise
    return blob is not None and any(h.startswith(blob[:ENVELOPE_HEAD]) for h in heads)


def _new_phrase(db, ctx, new):
    """(Q10 a) A new recovery phrase kept, once the envelope under it was written and opened: offsite.phrase noted, by
    the admin who confirmed it."""
    offsite.set_recovery_entropy(db, new)
    ctx.note("offsite.phrase", {"first": False})


def _retired(db, tid, at):
    """The names of this install's own envelopes at target tid under a phrase since replaced (Q7 a), or a new-phrase
    envelope whose run didn't end well (M7), as the runs' results kept name them: this run's own too, from before an
    update's freeze put it back in the queue. at: when each object listed there was last changed. A name counts only
    for one no newer than NAMED_FOR after the run naming it began: later, the name may have been free, and another
    install's envelope taken it. (Began, not finished: a run that was killed gets its finish at the next start.)"""
    out = set()
    for r in db.execute("SELECT result, started, created FROM offsite_runs WHERE result LIKE '%\"retired\"%'"):
        got = json.loads(r["result"])
        if got.get("target") == tid and isinstance(got.get("retired"), list):
            until = (r["started"] or r["created"]) + NAMED_FOR
            out |= {n for n in got["retired"] if isinstance(n, str) and offsite.ENVELOPE.fullmatch(n)
                    and n in at and at[n] <= until}
    kept = _env_note(db)["left"].get(tid, {})   # (kept past the runs' own rows: one counts while it's as it was)
    return out | {n for n, t in kept.items() if n in at and at[n] == t}


def _tidy(db, ctx, listing, at, names, now):
    """Delete names (this install's own envelopes, no longer needed) whose lock has ended: last changed (at) plus the
    lock days (lock_days: the setting, or the longest lock noted) is now or earlier. Only while Sanguity deletes old
    copies; a refused delete is left for the next write. Returns the names left, in order."""
    left, days = [], lock_days(db, ctx.cfg, now)
    when = {n: at[n] for n in names if n in at}
    for name in names:
        if name not in at:
            continue
        if ctx.cfg.deletes != "sanguity" or (days and at[name] + days * 86400 > now):
            left.append(name)
            continue
        try:
            ctx.target.delete(name)
        except (*TARGET_ERRORS, net.Refused):   # (left for the next write)
            left.append(name)
            continue
        at.pop(name, None)
        listing[:] = [i for i in listing if i["name"] != name]
    _note_left(db, ctx.tid, names, {n: when[n] for n in left})
    return left


def _note_left(db, tid, tried, left):
    """Kept for as long as they're there: of the envelopes tried (names), those still at the target tid (left: name ->
    when it was last changed), so they stay named when the runs that named them are gone. Others' stay as they are."""
    with _env_edit(db) as note:
        here = {n: t for n, t in note["left"].get(tid, {}).items() if n not in tried}
        here.update(left)
        note["left"][tid] = here
        if note["known"].get(tid):   # (one deleted is known there no more)
            note["known"][tid] = {n: t for n, t in note["known"][tid].items() if n not in tried or n in left}


def _read_envelope(ctx, name, entropy, written=None):
    """The envelope name opened with the phrase's (offsite.open_envelope), None when it doesn't open (another phrase,
    damaged, too large to be one), False when it's gone. With written, what was just sent: True when it reads back as
    exactly that and opens, None when it's gone, "damaged" when it's that one cut short or changed (it begins as sent,
    with its own nonce), and False when it's another's."""
    blob = None
    try:
        blob = ctx.target.read(name)
    except TARGET_ERRORS as e:
        if e.said in _WRONG_SIZE_SAID:
            return None if written is None else False   # too large to be an envelope: one that doesn't open
        if e.said not in _GONE_SAID:
            raise
    if blob is None:
        return False if written is None else None
    if written is not None and blob != written:
        return "damaged" if written.startswith(blob) or blob[:ENVELOPE_HEAD] == written[:ENVELOPE_HEAD] else False
    env = None
    with contextlib.suppress(offsite.Refused):
        env = offsite.open_envelope(blob, entropy)
    if written is not None:
        return True if env is not None else "damaged"
    return env


def _list(db, r, ctx):
    """A fresh listing, what's gone marked, and the key envelope."""
    _done(db, ctx, result=_listed(db, ctx, force=False))


def _rekey(db, r, ctx):
    """As a list run, with the key envelope written whatever it holds; with a new recovery phrase (the run's
    parameters, slice 4: {"entropy"}), written under that one, which is then kept (_envelope)."""
    _done(db, ctx, result=_listed(db, ctx, force=True, new=(ctx.params or {}).get("entropy")))


def _listed(db, ctx, force, new=None):
    listing = _listing(ctx)
    missing = _mark(db, ctx, listing)
    copies = len(_copies_in(listing))
    return {"copies": copies, "missing": missing, **_envelope(db, ctx, listing, force, new)}


def _prune(db, r, ctx):
    """Old copies deleted by retention (offsite.keep), while Sanguity deletes them; never after a failed upload, while
    another install's lease holds or an envelope is dated ahead, while the older keys can't be read, or when keep
    refuses (PRUNE_REFUSED, logged). Only copies the table has present and a fresh listing shows, oldest first; never
    one still locked, or the newest that passed its check. Then the envelope again, without keys no copy needs now.
    (slice 4) With a name, that copy alone (_delete_one); with the run's parameters {"all": True}, every copy and this
    install's envelopes, then off-site copies turned off (_delete_all)."""
    if r["file"]:
        return _delete_one(db, r, ctx)
    if (ctx.params or {}).get("all") is True:
        return _delete_all(db, r, ctx)
    if (ctx.params or {}).get("envelopes") is True:
        return _forget_phrase(db, r, ctx)
    cfg, now = ctx.cfg, ctx.now()
    last = db.execute("""SELECT state FROM offsite_runs WHERE kind='upload' AND state IN ('done', 'failed')
                         ORDER BY id DESC LIMIT 1""").fetchone()
    if cfg.deletes != "sanguity" or last is None or last["state"] != "done":
        _done(db, ctx, result={"deleted": 0})
        return
    listing = _listing(ctx)
    _mark(db, ctx, listing)
    env = _envelope(db, ctx, listing)
    if env["keys_unreadable"] or env["lease"] or env["future"]:
        _done(db, ctx, message=Refused.KEYS_UNREADABLE if env["keys_unreadable"] else Refused.LEASE,
              result={"deleted": 0, **env})
        return
    listed = _copies_in(listing)
    rows = db.execute("SELECT name, uploaded, check_ok FROM offsite_copies WHERE target=? AND state='present'",
                      (ctx.tid,)).fetchall()
    names = [x["name"] for x in rows if x["name"] in listed]
    checked = [x["name"] for x in rows if x["check_ok"] and x["name"] in listed]
    bad = {x["name"] for x in rows if x["check_ok"] == 0} if cfg.kind == "webdav" else set()
    days = lock_days(db, cfg, now)
    held = {x["name"] for x in rows if days and x["uploaded"] + days * 86400 > now}
    protect = ({max(checked)} if checked else set()) | held
    today = clock.today() if ctx._now is None else datetime.date.fromtimestamp(ctx._now)
    kept = None
    try:
        kept = offsite.keep(names, today, cfg.daily, cfg.weekly, cfg.monthly, protect)
        good = [n for n in names if n not in bad]
        if len(good) < len(names):   # (one that isn't good never takes a good one's place)
            kept = {*kept, *offsite.keep(good, today, cfg.daily, cfg.weekly, cfg.monthly, protect)}
    except Exception as e:   # weakened: any refusal deletes nothing; logged by its type alone (carried item 8)
        log.warning("off-site: which copies to keep couldn't be worked out (%s); nothing was deleted", type(e).__name__)
    if kept is None:
        raise Refused(Refused.PRUNE_REFUSED)
    gone = sorted(set(names) - set(kept))
    ctx.stage("deleting")
    deleted, failed = 0, None
    for name in gone:
        if _should_stop():
            failed = (offsite_webdav.WebDAVError(offsite_webdav.WebDAVError.STOPPED) if cfg.kind == "webdav"
                      else offsite_s3.S3Error(offsite_s3.S3Error.STOPPED))
            break
        try:
            ctx.target.delete(offsite.object_name(name))
        except (*TARGET_ERRORS, net.Refused) as e:
            failed = e
            break
        db.execute("UPDATE offsite_copies SET state='deleted', gone=? WHERE target=? AND name=?", (now, ctx.tid, name))
        deleted += 1
        ctx.say("deleting", deleted, len(gone))
    if deleted:
        ctx.note("offsite.prune", {"deleted": deleted})
    if failed is not None:
        raise failed
    env = _envelope(db, ctx, listing) if deleted else env
    _done(db, ctx, result={"deleted": deleted, **env})


def _deletes_held(env):
    """Refused when copies there mustn't be deleted now: the older keys can't be read, another install's lease holds,
    or an envelope is dated ahead."""
    if env["keys_unreadable"]:
        raise Refused(Refused.KEYS_UNREADABLE)
    if env["lease"] or env["future"]:
        raise Refused(Refused.LEASE)


def day_of(t):
    """The date of t (epoch seconds) as YYYY-MM-DD; a time that isn't a date on the calendar (one an earlier run kept)
    is said as a date far ahead."""
    try:
        return datetime.date.fromtimestamp(t).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return "the year 9999"


def locked_said(end):
    return Refused.LOCKED.format(date=day_of(end))


def _delete_one(db, r, ctx):
    """(slice 4, R9) The copy an admin named, deleted: only while Sanguity deletes old copies (STORAGE_DELETES), only
    one the table has present here and a fresh listing shows (NO_COPY), never one still locked (LOCKED, by the lock
    high-water mark too), never under a lease or an envelope dated ahead (LEASE). It may be the newest checked copy:
    the admin asked for it by name. Notes offsite.delete {"name"}; then the envelope again, without keys no copy needs."""
    cfg, now, name = ctx.cfg, ctx.now(), r["file"]
    if cfg.deletes != "sanguity":
        raise Refused(Refused.STORAGE_DELETES)
    row = _copy_row(db, ctx, name)
    end = locked(db, cfg, row, now)
    if end is not None:
        raise Refused(locked_said(end))
    listing = _listing(ctx)
    _mark(db, ctx, listing)
    _deletes_held(_envelope(db, ctx, listing))
    if name not in _copies_in(listing):
        raise Refused(Refused.NO_COPY)
    ctx.stage("deleting")
    ctx.target.delete(offsite.object_name(name))
    db.execute("UPDATE offsite_copies SET state='deleted', gone=? WHERE target=? AND name=?", (now, ctx.tid, name))
    listing[:] = [i for i in listing if i["name"] != offsite.object_name(name)]
    ctx.note("offsite.delete", {"name": name})
    _done(db, ctx, result={"deleted": 1, "name": name, **_envelope(db, ctx, listing)})


def _delete_all(db, r, ctx):
    """(slice 4, R10) Turning off with every copy deleted: the copies present here, oldest first, then this install's
    own envelopes (written by it, or retired), skipping what's still locked; never while Sanguity doesn't delete there
    (STORAGE_DELETES) or under a lease (LEASE). Any failure but a lock fails the run, and nothing is turned off.
    Otherwise offsite.kind is set to off, the sign-in and the phrase are forgotten, and offsite.off {"deleted",
    "locked"} (copies) noted."""
    cfg, now = ctx.cfg, ctx.now()
    if cfg.deletes != "sanguity":
        raise Refused(Refused.STORAGE_DELETES)
    listing = _listing(ctx)
    _mark(db, ctx, listing)
    env = _envelope(db, ctx, listing)
    _deletes_held(env)
    listed = _copies_in(listing)
    rows = db.execute("SELECT name, uploaded FROM offsite_copies WHERE target=? AND state='present' ORDER BY name",
                      (ctx.tid,)).fetchall()
    at = {i["name"]: i["at"] for i in listing}
    ours = _own_envelopes(db, ctx, listing)
    days = lock_days(db, cfg, now)
    ctx.stage("deleting")
    deleted = held = 0
    total = len(rows) + len(ours)
    for x in rows:
        if _should_stop():
            raise (offsite_webdav.WebDAVError(offsite_webdav.WebDAVError.STOPPED) if cfg.kind == "webdav"
                   else offsite_s3.S3Error(offsite_s3.S3Error.STOPPED))
        if days and x["uploaded"] + days * 86400 > now:
            held += 1
            continue
        if x["name"] in listed:
            ctx.target.delete(offsite.object_name(x["name"]))
        db.execute("UPDATE offsite_copies SET state='deleted', gone=? WHERE target=? AND name=?", (now, ctx.tid, x["name"]))
        deleted += 1
        ctx.say("deleting", deleted, total)
    envelopes, kept = 0, {}
    for name in ours:
        if _should_stop():
            raise (offsite_webdav.WebDAVError(offsite_webdav.WebDAVError.STOPPED) if cfg.kind == "webdav"
                   else offsite_s3.S3Error(offsite_s3.S3Error.STOPPED))
        if days and at[name] + days * 86400 > now:
            kept[name] = at[name]
            continue
        ctx.target.delete(name)
        envelopes += 1
    if cfg.kind == "webdav":   # (a file a stop left half sent: a copy's or an envelope's)
        with contextlib.suppress(*TARGET_ERRORS, net.Refused):
            ctx.target.abort_stale()
    who = ctx.who
    with dbm.transaction(db):
        settings.put(db, "offsite.kind", "off", by=who["id"] if who else None)
        offsite.set_storage_secret(db, None)
        _note_left(db, ctx.tid, ours, kept)   # (what's still locked stays named, with the place it is at)
        forget_phrase_now(db)
        ctx.note("offsite.off", {"deleted": deleted, "locked": held})
    _done(db, ctx, result={"deleted": deleted, "locked": held, "envelopes": envelopes,
                           "envelopes_left": len(ours) - envelopes, "off": True})


def _forget_phrase(db, r, ctx):
    """The recovery phrase turned off (the key file kept instead): this install's own key envelopes at the storage
    deleted first, while the phrase that opens them is still kept; those still locked, or left because the storage
    deletes old copies itself, are named as retired; then the phrase is forgotten. A failure keeps the phrase, so the
    run can be asked again (run_due does, every TRY_AGAIN). Result {"envelopes", "retired", "target"}."""
    now = ctx.now()
    if ctx.cfg.escrow:   # (turned on again before this ran: the phrase is wanted)
        return _done(db, ctx, result={"envelopes": 0})
    with _env_edit(db) as note:
        if note["asked"] is not None:
            note["tried"] = now
    listing = _listing(ctx)
    at = {i["name"]: i["at"] for i in listing}
    ours = _own_envelopes(db, ctx, listing)
    _note_seen(db, ctx.tid, at, ours)
    _note_retired(db, ctx, ours)
    ctx.stage("deleting")
    left = _tidy(db, ctx, listing, at, ours, now)
    with dbm.transaction(db):
        forget_phrase_now(db)
    result = {"envelopes": len(ours) - len(left)}
    if left:
        result.update({"retired": left, "target": ctx.tid})
    _done(db, ctx, result=result)


def _own_envelopes(db, ctx, listing):
    """The names of this install's own envelopes listed: those that open with the phrase kept and that it wrote, and
    its retired ones."""
    try:
        entropy = offsite.recovery_entropy(db)
    except offsite.Refused:   # (one that can't be read opens nothing; the retired ones are still named)
        entropy = None
    uid, out = offsite.install_uid(db), _retired(db, ctx.tid, {i["name"]: i["at"] for i in listing})
    for name in offsite.envelope_names([i["name"] for i in listing]):
        env = _read_envelope(ctx, name, entropy) if entropy is not None else None
        if (env and env["writer"] == uid) or (env is None and _half_sent(db, ctx, name)):
            out.add(name)
    return sorted(out & {i["name"] for i in listing})


def lock_days(db, cfg, now):
    """The days a copy sent at the storage may still be locked for: the longer of today's "Lock each copy for" and the
    lock high-water mark's (offsite.lock_most), so a lowered setting never lets a copy still locked be chosen. A mark
    that can't be read protects as the longest lock there is (offsite.LOCK_MOST), logged by what it is alone. Only S3
    has locks: 0 for any other kind, the mark kept for a return to it."""
    if cfg.kind != "s3":
        return 0
    mark = offsite.lock_most(db)
    if mark is None:
        log.warning("off-site: the longest lock noted can't be read, so every copy sent in the last %d days is kept",
                    offsite.LOCK_MOST)
    return max(cfg.lock_days, offsite.lock_days_at(mark, now))


def locked(db, cfg, row, now):
    """When the copy of row (its "uploaded") may still be locked until (epoch seconds), or None when it can't be."""
    days = lock_days(db, cfg, now)
    end = row["uploaded"] + days * 86400
    return end if days and end > now else None


def _copy_row(db, ctx, name):
    r = db.execute("SELECT * FROM offsite_copies WHERE target=? AND name=? AND state='present'", (ctx.tid, name)).fetchone()
    if r is None:
        raise Refused(Refused.NO_COPY)
    return r


class _NotGood(Exception):
    """The copy itself isn't good (its message says how): a check's finding, not a failure to make one."""


def _bring(db, ctx, row, work):
    """The copy of row brought back into work and opened, as the local backup it holds; its path. In this order,
    before anything else reads it: room for it (ROOM_GET), its size and SHA-256 as sent (WRONG_SIZE, SHA_DIFFERS),
    opened with the key file's keys and the older ones kept (every chunk authenticated: offsite.unseal_file), then
    backup.verify and its name bound to its manifest (offsite.check_name). _NotGood for a copy that isn't good;
    S3Error (or net.Refused) for the storage."""
    _room(ROOM_GET * row["size"], Refused.NO_ROOM_GET)
    name, obj = row["name"], offsite.object_name(row["name"])
    got = os.path.join(work, obj)
    ctx.stage("downloading")
    bad = None
    try:
        ctx.target.get(obj, got, lambda d, t: ctx.say("downloading", d, t), most=row["size"])
    except TARGET_ERRORS as e:
        if e.said not in _WRONG_SIZE_SAID:
            raise
        bad = e.said
    if bad is None and os.path.getsize(got) != row["size"]:
        bad = offsite_webdav.WebDAVError.WRONG_SIZE if ctx.cfg.kind == "webdav" else offsite_s3.S3Error.WRONG_SIZE
    if bad is None and offsite.sha256_of(got) != row["sha256"]:
        bad = Refused.SHA_DIFFERS
    if bad is not None:
        raise _NotGood(bad)
    ctx.stage("opening")
    remembered = []
    with contextlib.suppress(crypto.KeyError_):   # (unreadable: the key file's keys alone, and status says so)
        remembered = offsite.remember_keys(db, needed(db))
    local = os.path.join(work, name)
    refused = None
    try:
        offsite.unseal_file(got, local, data_keys=list(crypto.keyring.load()[1].values()) + remembered)
        os.remove(got)
        manifest = backup.verify(local, lambda d, t: ctx.say("opening", d, t))
        offsite.check_name(name, manifest)
    except offsite.Refused as e:
        refused = str(e)
    except backup.BackupError as e:
        refused = str(e)
    if refused is not None:
        raise _NotGood(Refused.CHECK_FAILED + refused)
    return local


def _check(db, r, ctx):
    """A copy brought back (_bring), then restored into a temporary folder and compared, as Check a backup does
    (backup.check). The copy's row records when and whether it passed; a failure to reach the storage records
    nothing."""
    name = r["file"]
    row = _copy_row(db, ctx, name)
    work = _work()
    try:
        try:
            local = _bring(db, ctx, row, work)
        except _NotGood as e:
            ok, said = False, str(e)
        else:
            got = backup.check(local, ctx.say)
            ok, said = bool(got["ok"]), None if got["ok"] else Refused.CHECK_FAILED + " ".join(got["problems"])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    now = ctx.now()
    db.execute("UPDATE offsite_copies SET checked=?, check_ok=? WHERE id=?", (now, int(ok), row["id"]))
    ctx.note("offsite.check", {"name": name, "ok": ok})
    _done(db, ctx, message=said, ok=ok, result={"name": name, "ok": ok})


def _fetch(db, r, ctx):
    """A copy brought back (_bring) into the backups folder as an ordinary backup (mode 600), never over a file
    already there: the same backup there already is SAME_HERE, another DIFFERENT_HERE."""
    name = r["file"]
    row = _copy_row(db, ctx, name)
    dest = os.path.join(appconfig.BACKUP_DIR, name)
    work = _work()
    try:
        try:
            local = _bring(db, ctx, row, work)
        except _NotGood as e:
            said = str(e)
            local = None
        if local is None:
            raise Refused(said[len(Refused.CHECK_FAILED):] if said.startswith(Refused.CHECK_FAILED) else said)
        ctx.stage("restoring")
        placed = offsite.place(local, dest)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if placed == "different":
        raise Refused(Refused.DIFFERENT_HERE)
    if placed == "same":
        _done(db, ctx, message=Refused.SAME_HERE, result={"name": name})
        return
    ctx.note("offsite.fetch", {"name": name})
    _done(db, ctx, message=Refused.FETCHED, result={"name": name})


# ---------------------------------------------------------------- how off-site copies stand

class Warn:
    """status()'s warnings beyond the runs' own sentences (Refused's), each the whole of one."""
    FUTURE = ("A key envelope at the storage is dated after {date}, so Sanguity won't delete copies there until then. "
              "If no other server uses this folder, check this server's clock.")
    MISSING_KEYS = ("{n} older off-site {copies} {need} a key this server no longer has: they open only with the key "
                    "file kept from before.")
    MISSING = "{n} {copies} Sanguity sent {are} gone from the storage, not deleted by Sanguity."
    LATE = "No backup has been sent off-site for {age}."
    FAILING = "The last try to send a copy failed: {message}"
    CHECK_FAILED = "The newest check of an off-site copy failed: {name}."
    NOT_GOOD = ("{n} off-site {copies} didn't pass a check, or {are} listed at another size than was sent. Check {them} "
                "again to see why; the newest can be sent again.")
    PHRASE_STILL = ("The recovery phrase is turned off but still kept: this server deletes its key envelopes from the "
                    "storage first, and that hasn't finished. It tries again every hour.")
    ENVELOPES_LEFT = ("{n} of this server's key envelopes {are} still at the storage{why}. The old recovery phrase still "
                      "opens {them} until {they} {are} deleted.")
    NOT_LISTED = ("The last look at the off-site folder failed, so the key envelope there isn't kept up to date and nothing "
                  "old is deleted: {message}")


def _run_row(r):
    d = dict(r)
    d["result"] = json.loads(d["result"]) if d["result"] else None
    d["ok"] = None if d["ok"] is None else bool(d["ok"])
    return d


def _check_at(db, cfg, tid):
    """(the newest copy at this target, when its check is due) as _check_due says; (None, None) when none is."""
    if cfg.check not in CHECK_EVERY:
        return None, None
    first, newest, checked = db.execute("""SELECT MIN(uploaded), MAX(CASE WHEN state='present' THEN name END),
                                           MAX(checked) FROM offsite_copies WHERE target=?""", (tid,)).fetchone()
    if newest is None:
        return None, None
    at = max(first, checked or 0) + CHECK_EVERY[cfg.check]
    last = db.execute("""SELECT state, ok, created, finished FROM offsite_runs WHERE kind='check'
                         AND state IN ('done', 'failed') ORDER BY id DESC LIMIT 1""").fetchone()
    if last is not None and (last["state"] == "failed" or not last["ok"]):
        at = (last["finished"] or last["created"]) + CHECK_RETRY
    return newest, at


def _next_send(db, cfg, tid, now):
    """When the schedule next sends a copy (now, if one is waiting), or None until a newer backup is made."""
    newest = _newest_sent(db, tid, now)
    local = _local(now)
    if not local or (newest[0] is not None and local[-1] <= newest[0]):
        return None
    at = now if newest[0] is None or cfg.send == "every" else max(now, newest[1] + SEND_EVERY[cfg.send])
    return max(at, _retry_at(db))


def _plural(n, one, more):
    return one if n == 1 else more


def _warnings(db, cfg, tid, now):
    """status()'s warnings by kind, (failed, lease, missing, late), and the rows at the target: from the table and the
    runs alone (no listing of the backups folder, no request), so late() stays cheap."""
    failed, lease, missing, late = [], [], [], []
    if cfg.escrow and _no_phrase(db):
        failed.append(Refused.NO_PHRASE)
    last = db.execute("""SELECT state, message FROM offsite_runs WHERE kind='upload' AND state IN ('done', 'failed')
                         AND COALESCE(message, '') != ? ORDER BY id DESC LIMIT 1""", (Refused.OFF,)).fetchone()
    if last is not None and last["state"] == "failed":
        failed.append(Warn.FAILING.format(message=last["message"] or Refused.WENT_WRONG))
    # the newest look at the folder: a failed list run, unless an upload has listed it since (stopped ones aside)
    for r in db.execute("""SELECT kind, state, message, result FROM offsite_runs WHERE kind IN ('list', 'upload')
                           AND state IN ('done', 'failed') AND COALESCE(message, '') NOT IN (?, ?, ?) ORDER BY id DESC""",
                        (Refused.OFF, Refused.INTERRUPTED, offsite_webdav.WebDAVError.STOPPED)) if cfg.kind == "webdav" else ():
        if r["kind"] == "list" and r["state"] == "failed":
            failed.append(Warn.NOT_LISTED.format(message=r["message"] or Refused.WENT_WRONG))
        if r["kind"] == "list" or (r["state"] == "done" and json.loads(r["result"] or "{}").get("listed") is not False):
            break
    check = db.execute("SELECT file, ok FROM offsite_runs WHERE kind='check' AND state='done' ORDER BY id DESC LIMIT 1").fetchone()
    if check is not None and not check["ok"]:
        failed.append(Warn.CHECK_FAILED.format(name=check["file"]))
    if not cfg.escrow:
        if phrase_off_asked(db):
            lease.append(Warn.PHRASE_STILL)
        kept = envelopes_left(db, tid)
        if kept:
            n, days = len(kept), lock_days(db, cfg, now)
            held = max(kept.values()) + days * 86400 if days else 0
            why = (", because the storage deletes old copies itself" if cfg.deletes != "sanguity"
                   else f", locked until {day_of(held)}" if held > now else ", because deleting them failed (it's tried again)")
            lease.append(Warn.ENVELOPES_LEFT.format(n=n, are=_plural(n, "is", "are"),
                                                    why=why, them=_plural(n, "it", "them"), they=_plural(n, "it", "they")))
    env = None
    for r in db.execute("SELECT result FROM offsite_runs WHERE state='done' AND result IS NOT NULL ORDER BY id DESC"):
        got = json.loads(r["result"])
        if "lease" in got and got.get("listed") is not False:
            env = got
            break
    if env is not None:
        if env["keys_unreadable"]:
            failed.append(Refused.KEYS_UNREADABLE)
        if env["lease"]:
            lease.append(Refused.LEASE)
        if env["future"]:
            lease.append(Warn.FUTURE.format(date=day_of(env["future"])))
        if env["missing_keys"]:
            n = env["missing_keys"]
            missing.append(Warn.MISSING_KEYS.format(n=n, copies=_plural(n, "copy", "copies"), need=_plural(n, "needs", "need")))
    rows = [dict(r) for r in db.execute("SELECT name, size, uploaded, checked, check_ok, state FROM offsite_copies "
                                        "WHERE target=? ORDER BY name", (tid,))]
    gone = sum(r["state"] == "missing" for r in rows)
    if gone:
        missing.append(Warn.MISSING.format(n=gone, copies=_plural(gone, "copy", "copies"), are=_plural(gone, "is", "are")))
    bad = sum(r["state"] == "present" and r["check_ok"] == 0 for r in rows) if cfg.kind == "webdav" else 0
    if bad:
        failed.append(Warn.NOT_GOOD.format(n=bad, copies=_plural(bad, "copy", "copies"), are=_plural(bad, "is", "are"),
                                           them=_plural(bad, "it", "them")))
    sent = _newest_sent(db, tid, now)[1]
    if sent is not None and now - sent > LATE[cfg.send]:
        late.append(Warn.LATE.format(age=backup_jobs._age(now - sent)))
    return failed, lease, missing, late, rows


def status(db, now=None):
    """How off-site copies stand, for slice 4's page and python -m server.manage offsite status: {"kind", "state",
    "warnings"}, and while they're set up the target (its host, bucket and folder: never the sign-in), the copies
    there, the newest, when the next is sent and checked, what's running and the latest runs. state, by precedence:
    "failed" (sending or the newest check failed, or nothing can be sent), "lease" (deletes held off), "missing",
    "late", "ok"; "off" while off."""
    now = now or dbm.now()
    try:
        cfg = config(db)
    except Refused as e:
        kind = settings.install_value("offsite.kind") if str(e) == Refused.NOT_YET else None
        return {"kind": kind, "state": "failed", "warnings": [str(e)]}
    if cfg is None:
        return {"kind": "off", "state": "off", "warnings": []}
    tid = target_id(cfg)
    failed, lease, missing, late, rows = _warnings(db, cfg, tid, now)
    present = [r for r in rows if r["state"] == "present"]
    state = "failed" if failed else "lease" if lease else "missing" if missing else "late" if late else "ok"
    newest = present[-1] if present else None
    target_info = {"host": net.host_of(cfg.endpoint), "bucket": cfg.bucket, "prefix": cfg.prefix}
    if cfg.kind == "webdav":
        try:
            _, _, base_path = offsite_webdav._endpoint(cfg.endpoint)
        except offsite_webdav.WebDAVError:
            base_path = ""
        segs = [s for s in base_path.split("/") if s] + [s for s in (cfg.prefix or "").strip("/").split("/") if s]
        target_info["path"] = ("/" + "/".join(segs) + "/") if segs else "/"
    return {"kind": cfg.kind, "state": state, "warnings": failed + lease + missing + late,
            "target": target_info,
            "send": cfg.send, "check": cfg.check, "deletes": cfg.deletes, "copies": len(present),
            "newest": newest and {k: newest[k] for k in ("name", "size", "uploaded", "checked", "check_ok")},
            "next_send": _next_send(db, cfg, tid, now), "next_check": _check_at(db, cfg, tid)[1],
            "running": _busy(db),
            "runs": [_run_row(r) for r in db.execute("SELECT * FROM offsite_runs ORDER BY id DESC LIMIT 10")]}


PAUSED = "Paused while Sanguity updates: what's waiting is sent after the update."
_VIEW = ("kind", "endpoint", "region", "bucket", "prefix", "addressing", "send", "keep_daily", "keep_weekly",
         "keep_monthly", "deletes", "lock_days", "check", "limit_kbps", "escrow")   # the page's names, _SETTINGS' order


def _secret_kind(db):
    """The kind of storage the kept sign-in is for ("s3", "webdav"), by its shape, as offsite.kind says "off" once
    copies are turned off; None when none is kept or it can't be read."""
    kept = None
    with contextlib.suppress(offsite.Refused):
        kept = offsite.storage_secret(db)
    return None if kept is None else "webdav" if "password" in kept else "s3"


def copies_left(db, here=None):
    """How many copies the table still has present at a place other than the one in use (here: its target id; None while
    off-site copies are off, then every one). Sanguity only deletes where it sends, so these stay until deleted at that
    storage."""
    return db.execute("SELECT COUNT(*) FROM offsite_copies WHERE state='present' AND target IS NOT ?", (here,)).fetchone()[0]


def envelopes_earlier(db, here=None):
    """How many of this install's key envelopes are known to be still at a place other than the one in use (here: its
    target id; None while off-site copies are off, then every one)."""
    note = _env_note(db)
    return sum(len({*note["left"].get(t, {}), *note["known"].get(t, {})}) for t in {*note["left"], *note["known"]} if t != here)


def view(db, now=None):
    """GET /api/offsite (slice 4's page): the settings by the page's names (never a sign-in: none is a setting),
    whether a sign-in (and of which kind, off or not) and a recovery phrase are kept (never either), status(), the copies at the target with when each
    was sent and checked, the newest local backup's size (the estimate), the latest runs (status()'s, and while off
    too: the run that turned it off says how it went), whether an update's freeze holds runs
    (paused), late(), and where the key file is and what mounts it (keeping the key file instead of a phrase)."""
    saved = settings.install_values(db, "offsite.")
    st = status(db, now)
    rows, here = [], None
    with contextlib.suppress(Refused):
        cfg = config(db)
        if cfg is not None:
            here = target_id(cfg)
            rows = [dict(r) for r in db.execute("""SELECT name, size, uploaded, checked, check_ok FROM offsite_copies
                                                   WHERE target=? AND state='present' ORDER BY name DESC""",
                                                (target_id(cfg),))]
    local = backup.list_backups()
    size = None
    with contextlib.suppress(OSError):
        size = os.path.getsize(local[-1]) if local else None
    from . import general
    return {"settings": {**{n: saved[k] for n, k in zip(_VIEW, _SETTINGS)}, "user": saved["offsite.user"]},
            "has_secret": dbm.meta_get(db, offsite.SECRET_META) is not None, "secret_kind": _secret_kind(db),
            "has_phrase": dbm.meta_get(db, offsite.RECOVERY_META) is not None,
            "status": st, "copies": rows, "earlier": copies_left(db, here), "envelopes_earlier": envelopes_earlier(db, here), "backup_size": size,
            "runs": st.get("runs") or [_run_row(r) for r in db.execute("SELECT * FROM offsite_runs ORDER BY id DESC LIMIT 10")],
            "paused": updater.frozen() is not None, "paused_said": PAUSED,
            "late": st["state"] in LATE_STATES,
            "key": {"file": appconfig.KEY_FILE, "where": general.KINDS[general.deployment()]["mounts"].get("key")}}


LATE_STATES = ("late", "failed", "missing")   # status()'s states the Backups menu marks (design §5.8)


def late(db, now=None):
    """Whether off-site copies want an admin's look (late, failed or a copy missing); False while off. As status()'s
    state, from the table and the runs alone (no listing of the backups folder): /api/me asks it on every page."""
    now = now or dbm.now()
    try:
        cfg = config(db)
    except Refused:
        return True   # (status: "failed")
    if cfg is None:
        return False
    failed, lease, missing, late_, _ = _warnings(db, cfg, target_id(cfg), now)
    state = "failed" if failed else "lease" if lease else "missing" if missing else "late" if late_ else "ok"
    return state in LATE_STATES


def copies(db):
    """How many copies are at the target as set up now (0 while off, or its settings can't be read)."""
    try:
        cfg = config(db)
    except Refused:
        return 0
    if cfg is None:
        return 0
    return db.execute("SELECT COUNT(*) FROM offsite_copies WHERE target=? AND state='present'",
                      (target_id(cfg),)).fetchone()[0]


# ---------------------------------------------------------------- start-up

def recover(db):
    """Rows a stop left queued or running failed (INTERRUPTED); then the older keys copies still need, remembered.
    Returns how many failed. Keys that can't be read are logged once (status says so too), never raised."""
    failed = db.execute("UPDATE offsite_runs SET state='failed', stage=NULL, message=?, finished=? "
                        "WHERE state IN ('queued', 'running')", (Refused.INTERRUPTED, dbm.now())).rowcount
    try:
        offsite.remember_keys(db, needed(db))
    except crypto.KeyError_:
        log.warning("off-site: %s", offsite.KEYS_UNREADABLE)
    return failed
