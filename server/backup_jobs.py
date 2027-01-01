"""Backups from the Admin page (#200): Back up now, a schedule the app keeps, and Check a backup, each run in the
background so no request waits for them.

One thread ("sanguity-backups", beside jobs.py's and sync.py's) takes the queued rows of backup_runs (schema version
28) in turn, then makes the schedule's backup when one is due. It wakes every TICK seconds, or at once when an admin
asks for something. One backup or check runs at a time; the page polls GET /api/backups for how it goes.

  Back up now, and the schedule's   backup.create() into BACKUP_DIR, safe while the app runs. While backups are
                                    scheduled, the oldest of Sanguity's own backup files there then go, keeping the
                                    newest "keep" (backup.prune); nothing else in the folder is touched
  Check a backup                    backup.check(): restored into a temporary folder in BACKUP_DIR, compared with its
                                    manifest, then deleted. It never writes to DATA_DIR

The schedule (off, daily or weekly) and how many backups to keep are in the meta table. A backup is due when the
newest in the folder (one dated ahead of the clock aside, backup.ahead) is INTERVAL old, whoever made it (Back up now, the schedule, or server.manage backup from cron);
after a failure the next try is RETRY later. Late: the newest backup is older than LATE for the schedule (with the
schedule off too: backups may come from cron), or the last one the app tried failed. The Admin page and its menu
item say so (status, late).

At start-up (recover): rows left queued or running never finished. A backup whose file was completed is marked done
(a stop just after writing it, or a database restored from that very backup, which holds its own row as running);
the others failed. What they left in the backups folder goes (backup.clean_leftovers), and so does a restore's key
check's copy in the data folder (#1473).

What a restore replaced (DATA_DIR/before-restore-<time>/, #595), and the phone and watch data it left to move in by
hand (watch-restored-<time>/, #603), is deleted RESTORE_KEEP_DAYS (30) after the restore:
at start-up, and hourly from the thread (sweep_replaced), each one logged as deleted by "time limit"; or by an admin's
Delete now (routes_backups.py). The Admin page lists them, with when each goes.

Every backup, check, failure and change of schedule is in the install's activity log (activity.py: backup.*).
A backup made here wakes the off-site thread (offsite_jobs.py, #156), which sends it on if off-site copies are set up.
"""
import json, logging, os, shutil, threading, time

from . import activity, backup, config, db as dbm, updater

log = logging.getLogger("sanguity.backups")

TICK = 60                                         # seconds between looks at the schedule
SCHEDULES = ("off", "daily", "weekly")
INTERVAL = {"daily": 86400, "weekly": 7 * 86400}  # a backup is due when the newest is this old
LATE = {"daily": 30 * 3600, "weekly": 8 * 86400, "off": 8 * 86400}   # ...and late when it is this old
RETRY = 3600                                      # after a failed scheduled backup, the next try
KEEP_DEFAULT, KEEP_MAX = 14, 365
RUNS_KEPT = 100                                   # rows of backup_runs kept; older ones go
INTERRUPTED = "Interrupted: the app stopped while this ran. Nothing was changed; start it again."
LACKS = "Files that records name are no longer in the data folder, so they aren't in it: {what}."
SWEEP_EVERY = 3600                                # between looks for what a restore replaced, past its time (#595)


class Busy(Exception):
    pass


_thread, _stop, _wake, _ips = None, threading.Event(), threading.Event(), {}   # _ips: run id -> who asked's address
_swept = [0.0]   # when sweep_replaced last looked


def wake():
    _wake.set()


def start():
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="sanguity-backups", daemon=True)
    _thread.start()


def stop(timeout=5):
    """Ask the thread to stop after what it's doing. A backup still running when the process ends is recovered."""
    global _thread
    _stop.set()
    _wake.set()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None


def _loop():
    while not _stop.is_set():
        try:
            run_queued()
            _scheduled()
        except Exception:
            log.exception("backups")
        _wake.wait(TICK)
        _wake.clear()


@updater.pauses("a scheduled backup")
def _scheduled():
    """(F7, #1598) The schedule's backup and the hourly sweeps: paused while an update's freeze is on. Back up now,
    checks and the update's own backup (run_queued) never are."""
    run_due()
    sweep_replaced()


# ---------------------------------------------------------------- the schedule, and what's in the folder

def schedule(db):
    """(off | daily | weekly, how many backups to keep)."""
    s, k = dbm.meta_get(db, "backup.schedule"), dbm.meta_get(db, "backup.keep")
    return (s if s in SCHEDULES else "off"), (int(k) if k and k.isdigit() and 1 <= int(k) <= KEEP_MAX else KEEP_DEFAULT)


def set_schedule(db, sched, keep):
    if sched not in SCHEDULES:
        raise ValueError("The schedule is off, daily or weekly.")
    if not isinstance(keep, int) or not 1 <= keep <= KEEP_MAX:
        raise ValueError(f"Keep between 1 and {KEEP_MAX} backups.")
    dbm.meta_set(db, "backup.schedule", None if sched == "off" else sched)
    dbm.meta_set(db, "backup.keep", None if keep == KEEP_DEFAULT else str(keep))


def files(dest=None, now=None):
    """Sanguity's backups in the folder, newest first, then any dated ahead of the clock (backup.ahead), which don't
    count: [{"name", "size", "at", "ahead" (True on those)}]."""
    out = []
    for p in reversed(backup.list_backups(dest)):
        try:
            out.append({"name": os.path.basename(p), "size": os.path.getsize(p), "at": backup.made_at(p),
                        **({"ahead": True} if backup.ahead(p, now) else {})})
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda f: f.get("ahead", False))


def _newest(fs):
    """The newest of files(), None when there's none but those dated ahead."""
    return fs[0] if fs and not fs[0].get("ahead") else None


def removes(n_files, sched, keep):
    """How many of the backups there are now (without those dated ahead) the next backup would remove, with this schedule."""
    return max(0, n_files + 1 - keep) if sched != "off" else 0


def _row(r):
    d = dict(r)
    d["result"] = json.loads(d["result"]) if d["result"] else None
    d["ok"] = None if d["ok"] is None else bool(d["ok"])
    try:   # when the backup it checks (or made) was made: its name's time is this machine's, not the reader's
        d["made"] = backup.made_at(d["file"]) if d["file"] else None
    except (AttributeError, ValueError):
        d["made"] = None
    return d


def _busy(db):
    r = db.execute("SELECT * FROM backup_runs WHERE state IN ('queued', 'running') ORDER BY id LIMIT 1").fetchone()
    return _row(r) if r else None


def _failing(db, newest):
    """The app's last backup, if it failed and nothing has made one since."""
    r = db.execute("SELECT * FROM backup_runs WHERE kind='backup' AND state IN ('done', 'failed') ORDER BY id DESC LIMIT 1").fetchone()
    if r and r["state"] == "failed" and r["created"] <= dbm.now() + backup.AHEAD and (not newest or r["created"] >= newest["at"]):
        return r
    return None


def due_at(db, newest=None, now=None):
    """When the schedule's next backup is due (epoch seconds), or None while it's off."""
    sched, _ = schedule(db)
    if sched == "off":
        return None
    if newest is None:
        newest = _newest(files(now=now))
    at = newest["at"] + INTERVAL[sched] if newest else 0
    fail = _failing(db, newest)
    if fail:
        at = max(at, (fail["finished"] or fail["created"]) + RETRY)
    return at


def _age(seconds):
    days, hours = seconds // 86400, seconds // 3600
    return f"{days} day{'s' if days != 1 else ''}" if days >= 2 else f"{hours} hour{'s' if hours != 1 else ''}"


def _state(db, fs, now):
    """(state, warning): "ok", "none" (no backup yet), "late" or "failed", and what to say when it's late or failed."""
    sched, _ = schedule(db)
    newest = _newest(fs)
    fail = _failing(db, newest)
    if fail:
        return "failed", f"The last backup failed: {fail['message'] or 'no reason given.'}"
    if not newest:
        return "none", None
    age = now - newest["at"]
    if age <= LATE[sched]:
        return "ok", None
    if sched == "off":
        return "late", (f"The newest backup is {_age(age)} old, and the app isn't scheduled to make them. If a job on the "
                        "server makes them (server.manage backup), check it's still running, or turn on a schedule here.")
    return "late", (f"The newest backup is {_age(age)} old, though backups are scheduled {sched}. Check the app has been "
                    "running and the backups folder is there and has space.")


def late(db):
    """Whether the Admin page warns about backups (for the Admin menu item, main.me)."""
    return _state(db, files(), dbm.now())[0] in ("late", "failed")


def status(db, now=None):
    """What the Admin page's Backups shows: the schedule, the newest backup (when, how big, where), whether it's
    late, the backups in the folder with their last check, what's running, and the latest runs."""
    now = now or dbm.now()
    sched, keep = schedule(db)
    fs = files(now=now)
    state, warning = _state(db, fs, now)
    checks = {}
    for r in db.execute("SELECT file, ok, finished FROM backup_runs WHERE kind='check' AND state='done' ORDER BY id"):
        checks[r["file"]] = {"ok": bool(r["ok"]), "at": r["finished"]}
    for f in fs:
        f["checked"] = checks.get(f["name"])
    try:
        free = shutil.disk_usage(config.BACKUP_DIR).free
    except OSError:
        free = None
    data = os.path.realpath(config.DATA_DIR)
    # what the newest backup lacks, as its run said (LACKS): while it's the newest
    newest = _newest(fs)
    lacks = newest and db.execute("SELECT message FROM backup_runs WHERE kind='backup' AND state='done' AND file=? "
                                  "ORDER BY id DESC LIMIT 1", (newest["name"],)).fetchone()
    return {"lacks": lacks["message"] if lacks else None, "schedule": sched, "keep": keep, "keep_max": KEEP_MAX, "state": state, "warning": warning,
            "late": state in ("late", "failed"), "newest": newest, "backups": fs,
            "total_size": sum(f["size"] for f in fs), "folder": config.BACKUP_DIR, "free": free,
            "inside_data": os.path.realpath(config.BACKUP_DIR).startswith(data + os.sep),
            "next": due_at(db, newest, now), "running": _busy(db),
            "runs": [_row(r) for r in db.execute("SELECT * FROM backup_runs ORDER BY id DESC LIMIT 10")],
            "key_file": config.KEY_FILE, "watch": backup.watch_status(),   # what the next backup takes of the receiver's (#227)
            "replaced": backup.replaced(), "replaced_days": backup.KEEP_DAYS}   # (#595)


# ---------------------------------------------------------------- asking for a backup or a check

def submit(db, kind, who=None, ip=None, name=None, origin="manual"):
    """Queue a backup (kind "backup") or a check of the backup called name; returns the run's id. Raises Busy while
    another is queued or running. who: the admin who asked (a session row), or None for the schedule, or (origin
    "update", #1598) for the backup one-click update makes first, the updater's."""
    with dbm.transaction(db):
        if _busy(db):
            raise Busy("A backup or a check is running already. Wait for it to finish, then try again.")
        rid = db.execute("""INSERT INTO backup_runs(kind, origin, state, file, created_by, created_name, created)
                            VALUES(?, ?, 'queued', ?, ?, ?, ?)""",
                         (kind, origin, name, who["id"] if who else None,
                          who["username"] if who else (activity.UPDATER if origin == "update" else activity.SCHEDULED_BACKUP),
                          dbm.now())).lastrowid
        db.execute("DELETE FROM backup_runs WHERE id <= ?", (rid - RUNS_KEPT,))
    _ips[rid] = ip
    wake()
    return rid


def run_queued():
    """Run what admins asked for, oldest first. Returns how many ran."""
    db = dbm.connect()
    try:
        ids = [r[0] for r in db.execute("SELECT id FROM backup_runs WHERE state='queued' ORDER BY id")]
    finally:
        db.close()
    for rid in ids:
        if _stop.is_set():
            break
        run(rid)
    return len(ids)


def run_due(now=None):
    """Make the schedule's backup if one is due. Returns whether it did."""
    db = dbm.connect()
    try:
        at = due_at(db, now=now)
        if at is None or at > (now or dbm.now()) or _busy(db):
            return False
        rid = submit(db, "backup", origin="schedule")
    except Busy:
        return False
    finally:
        db.close()
    run(rid)
    return True


def _progress(db, rid):
    last = [0.0]

    def say(stage, done, total):
        t = time.monotonic()
        if t - last[0] < 0.5 and done < total:
            return
        last[0] = t
        db.execute("UPDATE backup_runs SET stage=?, done=?, total=? WHERE id=?", (stage, done, total, rid))
    return say


def run(rid):
    """Run one queued backup or check (in the thread, or a test)."""
    db = dbm.connect()
    try:
        if db.execute("UPDATE backup_runs SET state='running', started=? WHERE id=? AND state='queued'",
                      (dbm.now(), rid)).rowcount != 1:
            return   # someone else took it
        r = db.execute("SELECT * FROM backup_runs WHERE id=?", (rid,)).fetchone()
        who = {"id": r["created_by"], "username": r["created_name"]} if r["created_by"] else None
        note = lambda action, detail: activity.log(db, action, who, detail=detail, ip=_ips.get(rid),
                                                   actor=None if who else r["created_name"])
        (_backup if r["kind"] == "backup" else _check)(db, r, note)
    except Exception:
        log.exception("backup run %s", rid)
        db.execute("UPDATE backup_runs SET state='failed', message=?, finished=? WHERE id=? AND state='running'",
                   ("Something went wrong; the app's log says what.", dbm.now(), rid))
    finally:
        _ips.pop(rid, None)
        db.close()


def _plain(e):
    if isinstance(e, backup.BackupError):
        return str(e)
    if isinstance(e, OSError):
        for base in filter(None, (config.DATA_DIR, config.WATCH_STORE)):   # a file it reads: its folder alone, as its name
            rel = os.path.relpath(e.filename, base) if isinstance(e.filename, str) else ".."   # may be a document's
            if not rel.startswith("..") and not (e.filename + os.sep).startswith(os.path.join(config.BACKUP_DIR, "")):
                return (f"Couldn't read a file in {os.path.join(base, *rel.split(os.sep)[:-1][:3])} ({e.strerror or e}), so no "
                        "backup was made.")
        return f"Couldn't write to the backups folder {config.BACKUP_DIR} ({e.strerror or e})."
    return f"{e.__class__.__name__}: {e}"


def _backup(db, r, note):
    rid = r["id"]
    failing_before = _failing(db, _newest(files())) is not None
    try:
        name = backup.new_name()
        # named before the database is copied, so a database restored from this backup knows its row's file (recover)
        db.execute("UPDATE backup_runs SET file=?, stage='archiving' WHERE id=?", (name, rid))
        if r["origin"] == "update":   # (#1598) before the copy too: the backup's own database names it (restore --rollback)
            updater.named(db, name)
        say = _progress(db, rid)
        lacks = {}
        path = backup.create(name=name, progress=lambda d, t: say("archiving", d, t), lacks=lacks)
        size = os.path.getsize(path)
        sched, keep = schedule(db)
        removed = backup.prune(keep, spare={*updater.held(db), name}) if sched != "off" else []   # (#1598) never an open update's
    except Exception as e:
        msg = _plain(e)
        if not isinstance(e, (backup.BackupError, OSError)):
            log.exception("backup %s", rid)
        db.execute("UPDATE backup_runs SET state='failed', message=?, finished=? WHERE id=?", (msg, dbm.now(), rid))
        if not failing_before:   # once per spell of failures, not at every retry
            note("backup.fail", {"error": msg[:300]})
        return
    with dbm.transaction(db):   # its line in the activity log is there once it's said to be done
        db.execute("UPDATE backup_runs SET state='done', size=?, message=?, result=?, stage=NULL, finished=? WHERE id=?",
                   (size, LACKS.format(what=backup.missing_words(lacks)) if lacks else None, json.dumps({"removed": removed}), dbm.now(), rid))
        note("backup.create", {"name": name, "size": size, **({"removed": len(removed)} if removed else {}),
                               **({"origin": "update"} if r["origin"] == "update" else {})})
    from . import offsite_jobs   # (#156) sent on off-site, if that's set up
    offsite_jobs.wake()


def _check(db, r, note):
    rid, path = r["id"], os.path.join(config.BACKUP_DIR, r["file"] or "")
    if not (r["file"] and backup.NAME.match(r["file"]) and os.path.isfile(path)):
        db.execute("UPDATE backup_runs SET state='failed', message=?, finished=? WHERE id=?",
                   ("That backup isn't in the backups folder any more.", dbm.now(), rid))
        return
    say = _progress(db, rid)
    got = backup.check(path, say)
    if found := got.pop("unloaded", None):   # the count alone is stored: no folder's name
        got["notes"].append(backup.unloaded_words(found, names=False))
    with dbm.transaction(db):   # as a backup's
        db.execute("UPDATE backup_runs SET state='done', ok=?, message=?, result=?, stage=NULL, finished=? WHERE id=?",
                   (int(got["ok"]), " ".join(got["problems"]) or None, json.dumps(got), dbm.now(), rid))
        note("backup.check", {"name": r["file"], "ok": got["ok"]})


# ---------------------------------------------------------------- start-up

def recover(db):
    """Rows a stop left queued or running, and what they (or a restore's key check, #1473) left behind. Returns how many
    failed."""
    failed = 0
    for r in db.execute("SELECT * FROM backup_runs WHERE state IN ('queued', 'running')").fetchall():
        path = os.path.join(config.BACKUP_DIR, r["file"] or "")
        if r["kind"] == "backup" and r["file"] and backup.NAME.match(r["file"]) and os.path.isfile(path):
            db.execute("UPDATE backup_runs SET state='done', size=?, stage=NULL, finished=IFNULL(finished, ?) WHERE id=?",
                       (os.path.getsize(path), dbm.now(), r["id"]))
        else:
            db.execute("UPDATE backup_runs SET state='failed', stage=NULL, message=?, finished=? WHERE id=?",
                       (INTERRUPTED, dbm.now(), r["id"]))
            failed += 1
    try:
        backup.clean_leftovers()
    except OSError:
        log.exception("cleaning up the backups folder")
    sweep_replaced(db, force=True)
    return failed


def _sweep_uploads(db=None):
    from . import uploads
    own = db is None
    try:
        db = db or dbm.connect()
        try:
            if (gone := uploads.sweep_stale(db)):
                log.info("removed %d upload(s) left unfinished for over a day", gone)
        except Exception:   # weakened: one failing sweep is logged and must not skip the other
            log.exception("removing uploads left unfinished")
        from . import jobs
        try:
            if (waited := jobs.sweep_waiting(db)):
                log.info("discarded %d payments file import(s) left waiting %d days, with their files", waited, jobs.WAIT_DAYS)
        except Exception:   # weakened: one failing sweep is logged and must not skip the other
            log.exception("discarding payments file imports left waiting")
    except Exception:   # weakened: the hourly sweep logs and carries on; a failed pass must not stop the backups thread
        log.exception("removing uploads left unfinished")
    finally:
        if own and db is not None:
            db.close()


def sweep_replaced(db=None, now=None, force=False):
    """What a restore replaced, past RESTORE_KEEP_DAYS: deleted and logged (#595). At most once in SWEEP_EVERY
    unless force (at start-up). Returns the names deleted. Hourly, uploads never finished, a day on, go too
    (uploads.sweep_stale, #1239.6; at start-up uploads.cleanup does it)."""
    now = time.time() if now is None else now
    if not force and now - _swept[0] < SWEEP_EVERY:
        return []
    _swept[0] = now
    if not force:
        _sweep_uploads(db)
    try:
        gone = backup.sweep_replaced(now)
    except OSError:
        log.exception("deleting what a restore replaced")
        return []
    if gone:
        own = db is None
        db = db or dbm.connect()
        try:
            for name in gone:
                activity.log(db, "backup.replaced", detail={"name": name, "days": backup.KEEP_DAYS},
                             actor=activity.TIME_LIMIT)
        finally:
            if own:
                db.close()
    return gone
