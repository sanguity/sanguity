"""rows_runs: 0.4.2's runs of backups and off-site copies (server/backup_jobs.py, server/offsite_jobs.py), one step after
the other on one database: asked for, taken, told of their steps, ended each way, left by a stop and marked at the next
start, listed. No backup is made and nothing is sent: what a run does is the step's, and the rest is 0.4.2's. The steps
are _rows.py's, and those named below after what takes them, b. for backups and o. for off-site copies."""
import json, os

from pycompat_tables import _rows
from pycompat_tables._rows import made

CRATE = "store"
GZIP = True
STEPS = 700
NAMES = [f"sanguity-backup-20270115-0{i}0000.tar.gz" for i in range(10)]


def lines():
    return made("rows_runs")


def shaped(r):
    """A run as the Rust has it: whichever its table, and whether its columns were read or not yet"""
    if r is None:
        return None
    r = {"size": None, **dict(r)}
    r.pop("made", None)
    r["ok"] = None if r["ok"] is None else bool(r["ok"])
    r["result"] = json.loads(r["result"]) if isinstance(r["result"], str) else r["result"]
    return r


class Crash(BaseException):
    """The server is stopped here"""


def steps(rig, rng, count):
    from server import backup, backup_jobs, config, offsite_jobs, offsite_s3, offsite_webdav, updater
    db, one = rig.db, {}
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    backup_jobs.sweep_replaced = lambda *a, **kw: None
    updater.named = lambda *a: None
    backup.new_name = lambda: one["file"]
    frozen = [None]
    updater.frozen = lambda: frozen[0]

    def there():
        return {n: os.path.getsize(os.path.join(config.BACKUP_DIR, n)) for n in sorted(os.listdir(config.BACKUP_DIR))}

    def write(name, size):
        with open(os.path.join(config.BACKUP_DIR, name), "wb") as f:
            f.write(bytes(size))

    def create(name, progress, lacks):
        if one["how"] == "crash":
            raise Crash
        progress(one["done"], 9)
        if one["how"] == "crash later":
            if one["whole"]:
                write(name, one["size"])
            raise Crash
        if one["how"] == "fail":
            raise backup.BackupError("It couldn't be made.")
        if one["how"] == "wrong":
            raise RuntimeError("made up")
        write(name, one["size"])
        if one["lacks"]:
            lacks.update(documents=one["lacks"])
        return os.path.join(config.BACKUP_DIR, name)

    def check(path, say):
        say("checking", one["done"], 9)
        if one["how"].startswith("crash"):
            raise Crash
        if one["how"] == "wrong":
            raise RuntimeError("made up")
        good = one["how"] != "fail"
        return {"ok": good, "problems": [] if good else ["A file is damaged.", "Another is missing."]}

    backup.create, backup.check = create, check
    backup.missing_words = lambda lacks: f"{lacks['documents']} of the documents"

    def ask(jobs, *of):
        kind, origin, name, who, actor = of
        who = {"id": who, "username": actor} if who else None
        try:
            return jobs.submit(db, kind, who=who, name=name, origin=origin, **({"actor": actor} if jobs is offsite_jobs else {}))
        except jobs.Busy:
            return "busy"

    def run_backup(rid):
        try:
            backup_jobs.run(rid)
        except Crash:
            pass

    def row(table, rid):
        return db.execute(f"SELECT * FROM {table} WHERE id=?", (rid,)).fetchone()

    def waiting(jobs):
        ran, was = [], jobs.run
        jobs.run = ran.append
        try:
            jobs.run_queued()
        finally:
            jobs.run = was
        return ran

    def status(args):
        s = backup_jobs.status(db)
        args.append((s["newest"] or {"name": None})["name"])
        return {"runs": [shaped(r) for r in s["runs"]], "running": shaped(s["running"]), "lacks": s["lacks"],
                "checked": {f["name"]: f["checked"] for f in s["backups"]}}

    class Run(offsite_jobs._Run):
        def __init__(self, db, r, now, who, ip, actor):   # (without a target: nothing is reached)
            self.db, self.rid, self._now, self.tid = db, r["id"], now, "target"

    def scripted(db, r, ctx):
        """What a run does, each thing written down as the Rust is to do it: ("done", its message, ok, its result)"""
        for event in one["events"]:
            did, *of = event
            if did == "stage":
                ctx.stage(*of)
            elif did == "say":
                offsite_jobs._progress(db, ctx.rid)(*of)
            elif did == "file":
                db.execute("UPDATE offsite_runs SET file=? WHERE id=?", (of[0], ctx.rid))   # (_upload)
            elif did == "note":
                offsite_jobs._note_retired(db, ctx, of[0], of[1] and {n: bytes.fromhex(h) for n, h in of[1].items()})
                event[1:] = [db.execute("SELECT result FROM offsite_runs WHERE id=?", (ctx.rid,)).fetchone()[0]]
            elif did == "done":
                offsite_jobs._done(db, ctx, *of)
                event[3] = None if of[2] is None else json.dumps(of[2])
            elif did == "fail":
                raise offsite_jobs.Refused(of[0])
            elif did == "wrong":
                event[:] = ["fail", offsite_jobs.Refused.WENT_WRONG]
                raise RuntimeError("made up")
            elif did == "frozen":
                frozen[0] = True
                raise offsite_s3.S3Error(offsite_s3.S3Error.STOPPED)
            elif did == "crash":
                raise Crash

    offsite_jobs._Run = Run
    for kind in offsite_jobs.KINDS:
        setattr(offsite_jobs, "_" + kind, scripted)

    def run_offsite(rid):
        before = row("offsite_runs", rid)
        try:
            offsite_jobs.run(rid, rig.now)
        except Crash:
            pass
        finally:
            frozen[0] = None
        return before is not None and before["state"] == "queued"

    def failing_before(rid):
        return offsite_jobs._failing_before(db, rid)

    refused, stopped = offsite_jobs.Refused, offsite_webdav.WebDAVError.STOPPED

    def warned():
        """(_warnings, _check_at, _half_sent, _retired: what each reads of the runs)"""
        last = db.execute("""SELECT state, message FROM offsite_runs WHERE kind='upload' AND state IN ('done', 'failed')
                             AND COALESCE(message, '') != ? ORDER BY id DESC LIMIT 1""", (refused.OFF,)).fetchone()
        ended = db.execute("""SELECT kind, state, message, result FROM offsite_runs WHERE kind IN ('list', 'upload')
                              AND state IN ('done', 'failed') AND COALESCE(message, '') NOT IN (?, ?, ?) ORDER BY id DESC""",
                           (refused.OFF, refused.INTERRUPTED, stopped)).fetchall()
        check = db.execute("SELECT file, ok FROM offsite_runs WHERE kind='check' AND state='done' ORDER BY id DESC LIMIT 1").fetchone()
        tried = db.execute("""SELECT state, ok, created, finished FROM offsite_runs WHERE kind='check'
                              AND state IN ('done', 'failed') ORDER BY id DESC LIMIT 1""").fetchone()
        results = db.execute("SELECT result FROM offsite_runs WHERE state='done' AND result IS NOT NULL ORDER BY id DESC").fetchall()
        sent = db.execute("SELECT result FROM offsite_runs WHERE result LIKE '%\"sent\"%'").fetchall()
        retired = db.execute("SELECT result, started, created FROM offsite_runs WHERE result LIKE '%\"retired\"%'").fetchall()
        plain = lambda of: of and list(of)   # noqa: E731
        return [plain(last), [plain(r) for r in ended], plain(check), plain(tried), [plain(r) for r in results],
                [plain(r) for r in sent], [plain(r) for r in retired]]

    def turn(at):
        rig.now += rng.choice([0, 1, 5, 60, 3600, 90000] if rng.random() < .3 else [0, 1])
        who = rng.choice([None, None, 1, 2])
        what = rng.randrange(20)
        if what < 9:   # backups and checks
            table, last = "backup_runs", db.execute("SELECT MAX(id) FROM backup_runs").fetchone()[0] or 0
            if what < 4:
                kind = rng.choice(["backup", "backup", "check"])
                of = [kind, rng.choice(["manual", "schedule", "update"]), rng.choice(NAMES) if kind == "check" else None, who,
                      rng.choice(["u", "scheduled backup", "updater"])]
                if not of[3]:   # (submit names who asks itself)
                    of[4] = "updater" if of[1] == "update" else "scheduled backup"
                rig.step("b.ask", [rig.now, *of], lambda: ask(backup_jobs, *of), alone=False)
            elif what < 7:
                before = row(table, last)
                one.update(how=rng.choice(["good"] * 5 + ["fail", "wrong", "crash", "crash later", "crash later"]), file=rng.choice(NAMES),
                           done=rng.randrange(10), size=rng.randrange(5000), lacks=rng.choice([0, 0, 3]), whole=rng.random() < .5)
                if before is not None and before["kind"] == "check" and before["state"] == "queued" and before["file"] not in there():
                    one["how"] = "gone"
                args = [rig.now, last, {k: v for k, v in one.items() if k != "events"}, None]

                def run():
                    run_backup(last)
                    after = row(table, last)
                    if after is not None:
                        args[3] = [after["message"], after["result"]]
                    return before is not None and before["state"] == "queued"
                rig.step("b.run", args, run, alone=False)
            elif what == 7:
                args = [there()]
                rig.step("b.status", args, lambda: status(args))
                rig.step("b.failing", [], lambda: (backup_jobs._failing(db, None) or {"id": None})["id"])
            elif what == 8 and rng.random() < .5:
                rig.step("b.left", [rig.now, there()], lambda: backup_jobs.recover(db), alone=False)
            else:
                rig.step("b.drop_update", [rig.now, updater.DROPPED], lambda: updater._ended_first(db, "a run", rig.now))
            rig.step("b.queued", [], lambda: waiting(backup_jobs), alone=False)
            rig.step("b.get", [last], lambda: shaped(row(table, last)))
            return
        table, last = "offsite_runs", db.execute("SELECT MAX(id) FROM offsite_runs").fetchone()[0] or 0
        if what < 13:
            kind = rng.choice(["upload", "upload", "upload", "check", "fetch", "prune", "rekey", "list"])
            named = kind in ("check", "fetch") or rng.random() < .1
            of = [kind, rng.choice(["manual", "schedule", "schedule"]), rng.choice(NAMES) if named else None, who, "u" if who else "command line"]
            rig.step("o.ask", [rig.now, *of], lambda: ask(offsite_jobs, *of), alone=False)
        elif what < 17:
            events = []
            if rng.random() < .5:
                events.append(["file", rng.choice(NAMES)])
            if rng.random() < .5:
                events.append(["stage", "sealing"])
            if rng.random() < .5:
                events.append(["say", "sending", rng.randrange(10), 9])
            if rng.random() < .4:
                events.append(["note", *rng.choice([[["a.key"], None], [[], None], [["b.key", "a.key"], {"c.key": "0102" * 30}]])])
            events.append(rng.choice([["done", None, None, {"copies": 3, "lease": False, "listed": rng.random() < .5}],
                                      ["done", "Sent, and not listed.", None, None], ["done", None, rng.random() < .5, {"sent": "É"}],
                                      ["fail", "The storage said no."], ["fail", refused.OFF], ["fail", stopped], ["wrong"], ["frozen"], ["crash"]]))
            one["events"] = events
            rig.step("o.run", [rig.now, last, events], lambda: run_offsite(last), alone=False)
        elif what == 17:
            rig.step("o.status", [], lambda: [shaped(offsite_jobs._busy(db)), [shaped(r) for r in db.execute(
                "SELECT * FROM offsite_runs ORDER BY id DESC LIMIT 10")]])   # (status)
            rig.step("o.warned", [refused.OFF, refused.INTERRUPTED, stopped], warned)
        elif what == 18:
            rig.step("o.retry_at", [rig.now, refused.OFF, backup.AHEAD, list(offsite_jobs.RETRY)], lambda: offsite_jobs._retry_at(db))
            rig.step("o.list_due", [rig.now - offsite_jobs.LIST_EVERY], lambda: offsite_jobs._list_due(db, rig.now))
            rid = rng.randrange(max(1, last - 20), last + 2)
            rig.step("o.failing_before", [rid], lambda: failing_before(rid))
        elif rng.random() < .5:
            rig.step("o.left", [rig.now], lambda: offsite_jobs.recover(db), alone=False)
        else:
            rig.step("o.off", [rig.now, refused.OFF], lambda: db.execute(   # (routes_offsite.turn_off)
                "UPDATE offsite_runs SET state='failed', message=?, finished=? WHERE state='queued'", (refused.OFF, rig.now)).rowcount)
        rig.step("o.queued", [], lambda: waiting(offsite_jobs), alone=False)
        rig.step("o.get", [last], lambda: shaped(row(table, last)))

    for at in range(count):
        turn(at)
        if at == count // 2:
            rig.sql("DELETE FROM users WHERE id=2")
            rig.sql("INSERT INTO users(id, username, pw_hash, created) VALUES(2, 'v', 'x', 0)")
            for table in ("backup_runs", "offsite_runs"):
                rig.rows(table)
                rig.raw(table, *rig.stored(table))
    for table in ("backup_runs", "offsite_runs"):
        rig.rows(table)
