"""Cycle tracking (routes_cycle, cycle_tracking): the owner's switch and deletion, what an uploaded Apple Health
export keeps and loses with it before, during and after its review, what the receiver says it has deleted, what is
still owed after a disk that is full, and a setting that can't be read."""
import contextlib, datetime, errno, importlib.util, io, json, logging, os

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("recorder_acts_imports_steps", os.path.join(HERE, "acts_imports.py"))
imports = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(imports)

MODULES = ("routes_cycle", "cycle_tracking")
ROUTES = ("cycle",)
UNREACHED = {
    "only a file that is no Apple Health export raises it, and only one whose head says it is one is written again": (
        'cycle_tracking._health_data: raise ValueError("not an Apple Health export")',
    ),
    "only the phone app's reading of a file, missing or stopped, raises it: the server's ends what is handed out "
    "instead": ("cycle_tracking._cut: raise",),
    "only what a restore set aside is done so: the restore's cases (acts_restore.py, owed) run it": (
        "cycle_tracking._drop_aside: raise NotRewritten(failed, refused, full)",
    ),
}
AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
NIGHT = AT - 9 * 3600   # 22:00 the day before in New York


def cases(fixtures):
    return []   # record.py's cases: none of these is one


def export(*days, heart=True, at="07:00:00 -0500", basal=False):
    """A made-up Apple Health export: a flow record for each of days (at the time at), sexual activity, and a heart
    rate; basal: a basal body temperature too."""
    rec = '<Record type="{}" sourceName="Made Phone" startDate="{} ' + at + '" endDate="{} ' + at + '" {}/>\n'
    body = "".join(rec.format("HKCategoryTypeIdentifierMenstrualFlow", d, d, 'value="HKCategoryValueMenstrualFlowMedium"')
                   for d in days)
    if basal:
        body += rec.format("HKQuantityTypeIdentifierBasalBodyTemperature", days[0], days[0], 'unit="degC" value="36.5"')
    body += rec.format("HKCategoryTypeIdentifierSexualActivity", days[0], days[0], 'value="HKCategoryValueNotApplicable"')
    if heart:
        body += rec.format("HKQuantityTypeIdentifierHeartRate", days[0], days[0], 'unit="count/min" value="61"')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n<ExportDate value="2026-11-13 '
            '09:00:00 -0500"/>\n' + body + "</HealthData>\n").encode()


def mounted(s):
    """Before the first step: the folder the receiver's secrets are written to, as an install with the receiver has."""
    from server import config
    os.makedirs(os.path.dirname(config.WATCH_KEYS), exist_ok=True)


def turn(s, on, by="owner", want=200):
    return s.ask(by, "PUT", "cycle", {"on": on}, want=want)


def delete(s, by="owner", want=200):
    return s.ask(by, "POST", "cycle/delete", want=want)


def sent(s, data):
    return imports.send(s, [("export.xml", data)])


def staged(s, data, name="export.xml"):
    """The same upload made as one step, where what the requests answer is recorded already."""
    from server import cycle_tracking, uploads
    imports.note(s, upload={name: data.decode()})

    def make(db):
        uid = _id(db, "editor")
        up = uploads.create(db, s.pid, uid)
        uploads.add_file(db, s.pid, up, name, iter([data]))
        uploads.finish(db, s.pid, up)
        cycle_tracking.strip_finished(db, s.pid, up)
        return up
    return s.step("upload", make)


def reviewed(s, data, seen=True):
    """data sent, queued and read, and with seen its review looked at: the job's id."""
    jid = imports.queue(s, staged(s, data))
    s.work()
    if seen:
        imports.look(s, jid)
    return jid


def receiver(s, **said):
    """The receiver writes its file of cycle records, saying what it has deleted."""
    from server import crypto, cycle_tracking
    imports.note(s, receiver=said)

    def write(db):
        path = cycle_tracking.path(db, s.pid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        v = cycle_tracking.setting(db, s.pid)
        crypto.write_file(path, json.dumps({"on": bool(v.get("on")), "updated": "2026-11-15T11:00:00Z",
                                            "records": [{"kind": "flow", "day": "2026-09-20", "value": "medium", "app": "Made Phone"}],
                                            **({"purged": v.get("purge"), "purged_at": int(s.instant)}
                                               if said.get("purged") else {})}).encode())
    s.step("receiver", write)


def switch(s):
    from server import watch_keys
    mounted(s)
    for by, want in ((None, 401), ("viewer", 403), ("editor", 403), ("none", 404), ("admin", 404)):
        turn(s, True, by=by, want=want)
        delete(s, by=by, want=want)
    for by, want in ((None, 401), ("viewer", 403), ("none", 404), ("admin", 404), ("editor", 200), ("owner", 200)):
        s.ask(by, "GET", "cycle", want=want)
    s.ask("owner", "PUT", "cycle", {"on": "perhaps"}, want=422)
    imports.note(s, fault="receiver.not-ready", on=True)
    with imports.replaced(watch_keys, "ready", lambda: False):
        turn(s, True, want=409)
    imports.note(s, fault="receiver.not-ready", on=False)
    turn(s, 1)
    jid = imports.queue(s, staged(s, export("2026-10-01", heart=False, at="01:30:00 +0900")))   # 30 September here
    s.work()
    imports.confirm(s, jid)
    turn(s, "true")   # on already: nothing changes
    turn(s, 2, want=422)
    s.clock(NIGHT + 60)
    s.ask("editor", "GET", "cycle")   # what the receiver and the import hold
    delete(s)
    s.ask("editor", "GET", "cycle")
    receiver(s, purged=True)
    s.ask("editor", "GET", "cycle")
    imports.note(s, fault="receiver.not-ready", on=True)
    with imports.replaced(watch_keys, "ready", lambda: False):
        turn(s, False)   # turning off needs no receiver
    imports.note(s, fault="receiver.not-ready", on=False)
    s.ask("editor", "GET", "cycle")
    receiver(s, purged=True)
    s.ask("editor", "GET", "cycle")   # deleted on both sides: the setting's row goes
    s.ask("owner", "GET", "cycle")


def export_read(s):
    """Tracking off before a review, on for one that is saved, then off."""
    mounted(s)
    up = sent(s, export("2026-09-01", "2026-09-02"))   # off: the upload is written again without them
    jid = imports.queue(s, up)
    s.work()
    imports.confirm(s, jid)
    turn(s, True)
    jid = reviewed(s, export("2026-10-01", "2026-10-02"))
    imports.confirm(s, jid)
    imports.look(s, jid, by="owner")   # a saved job, by another: what it says of cycle records
    s.ask("editor", "GET", "cycle")
    staged(s, export("2026-10-05", basal=True), "apple/eksport.xml")
    turn(s, False)   # what the import kept goes, and its upload is written again
    s.ask("editor", "GET", "cycle")
    kept = imports.zipped(("data.json", b'{"built":"2026-11-01T00:00:00+00:00","events":[]}'),
                          ("cycle/cycle.json", b'{"records":[{"kind":"flow","day":"2026-10-01"}]}'),
                          ("README.txt", b"Sanguity export: made up\n"))
    imports.send(s, [("made-export.zip", kept)])   # off: kept without its cycle records


def in_review(s):
    """Tracking off while an export waits in the queue, is being read, waits in its review and is being saved."""
    from server import cycle_tracking, jobs
    from server import db as dbm
    mounted(s)
    turn(s, True)
    jid = imports.queue(s, staged(s, export("2026-08-01")))
    turn(s, False)   # queued
    s.work()
    imports.look(s, jid)
    s.ask("editor", "POST", f"jobs/{jid}/discard")
    turn(s, True)
    jid = imports.queue(s, staged(s, export("2026-08-05")))

    def reading(db):
        def read(*a, **k):
            got = was(*a, **k)
            with dbm.transaction(db):
                cycle_tracking.turn(db, s.pid, False, _id(db, "recorder"))
            cycle_tracking.drop_imported(db, s.pid)   # what the switch does once it's saved
            return got
        with imports.replaced(jobs.registry, "in_child", read) as was:
            jobs.run(jid)
    imports.note(s, during="read", turn=False)
    s.step("jobs", reading)
    imports.look(s, jid)
    s.ask("editor", "POST", f"jobs/{jid}/discard")
    turn(s, True)
    held = reviewed(s, export("2026-07-01"))
    only = reviewed(s, export("2026-07-09", heart=False))
    turn(s, False)   # one review loses its cycle records, the one that holds nothing else is cancelled
    imports.look(s, held)
    imports.look(s, only)
    imports.confirm(s, held)
    turn(s, True)
    jid = reviewed(s, export("2026-06-01"))
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=202)
    turn(s, False)   # confirmed, not yet saved
    s.work()
    imports.look(s, jid)
    turn(s, True)
    jid = reviewed(s, export("2026-05-01"), seen=False)

    def deleted(db):   # a deletion asked, its own part not yet done: the review still holds its records
        with dbm.transaction(db):
            cycle_tracking.delete_all(db, s.pid, _id(db, "recorder"))
    imports.note(s, delete=False)
    s.step("stop.deleted", deleted)
    imports.confirm(s, jid)
    jid = reviewed(s, export("2026-04-01"), seen=False)

    def gone(db):
        with dbm.transaction(db):
            db.execute("DELETE FROM settings WHERE key=? AND profile_id=?", (cycle_tracking.KEY, s.pid))
    imports.note(s, damaged="settings.cycle_tracking.gone")
    s.step("damage", gone)
    imports.confirm(s, jid)   # not on: its records aren't kept


def _id(db, who):
    return db.execute("SELECT id FROM users WHERE username=?", (who,)).fetchone()[0]


def owed(s):
    """A deletion the disk has no room for stays owed, and the next start with room does it."""
    from server import crypto, cycle_tracking, uploads
    from server import db as dbm
    mounted(s)
    turn(s, True)
    jid = reviewed(s, export("2026-10-01"))
    imports.confirm(s, jid)
    full = OSError(errno.ENOSPC, "made up")

    def refuse(*a, **k):
        raise full
    imports.note(s, fault="disk.rewrite", on=True)
    with imports.replaced(uploads, "rewrite", refuse):
        turn(s, False)
        s.ask("editor", "GET", "cycle")
        imports.start(s)
    imports.note(s, fault="disk.rewrite", on=False)
    imports.start(s)
    s.ask("editor", "GET", "cycle")
    # the app stops once the switch is saved, before it has deleted anything: the next start does
    turn(s, True)

    def switched(db):
        with dbm.transaction(db):
            cycle_tracking.turn(db, s.pid, False, _id(db, "recorder"))
    imports.note(s, turn=False)
    s.step("stop.switched", switched)
    imports.start(s)
    receiver(s)
    s.ask("editor", "GET", "cycle")   # off, its deletion not yet said done by the receiver
    # a deletion owed, then tracking on again and a new import: the start that does it leaves those
    turn(s, True)
    imports.note(s, fault="disk.rewrite", on=True)
    with imports.replaced(uploads, "rewrite", refuse), contextlib.redirect_stdout(io.StringIO()):
        turn(s, False)
        turn(s, True)
    imports.note(s, fault="disk.rewrite", on=False)
    jid = reviewed(s, export("2026-09-01"), seen=False)
    imports.confirm(s, jid)
    imports.start(s)   # what was owed is done again, and what came since stays
    s.ask("editor", "GET", "cycle")

    def spoil(db):
        with dbm.transaction(db):
            dbm.meta_set(db, cycle_tracking.OWED, crypto.enc('"made up"'))
    imports.note(s, damaged="meta.cycle_owed")
    s.step("damage", spoil)
    imports.start(s)
    # another deletion asked while one is being done: that one stays owed
    turn(s, False)
    turn(s, True)
    real = cycle_tracking._uncount

    def meanwhile(db, pid, upto):
        real(db, pid, upto)
        with dbm.transaction(db):
            cycle_tracking._set_owed(db, {s.pid: (99, 99, 99)})
    imports.note(s, during="deletion", owed=[99, 99, 99])
    with imports.replaced(cycle_tracking, "_uncount", meanwhile):
        delete(s)
    s.ask("editor", "GET", "cycle")
    # tracking off with a save stopped part way: the setting's row stays while that job is saving
    imports.start(s)
    jid = reviewed(s, export("2026-08-01"), seen=False)
    s.ask("editor", "POST", f"jobs/{jid}/confirm", want=202)
    from server import records as rows
    imports._stop(s, "saving", rows, "store", after=True)
    turn(s, False)
    receiver(s, purged=True)
    s.ask("editor", "GET", "cycle")


def unreadable(s):
    """A setting that can't be read is neither on nor off: refused in words, and an export finished meanwhile keeps
    its cycle records for a start that can read it."""
    from server import crypto, cycle_tracking
    from server import db as dbm
    mounted(s)
    turn(s, True)

    def spoil(db):
        with dbm.transaction(db):
            db.execute("UPDATE settings SET sealed=? WHERE key=? AND profile_id=?",
                       (crypto.enc("[]"), cycle_tracking.KEY, s.pid))
    imports.note(s, damaged="settings.cycle_tracking")
    s.step("damage", spoil)
    s.ask("editor", "GET", "cycle", want=409)
    turn(s, False, want=409)
    delete(s, want=409)
    sent(s, export("2026-05-01"))
    imports.start(s)


def acts_cases():
    return [("acts/switch", "America/New_York", NIGHT, switch), ("acts/export", "UTC", AT, export_read),
            ("acts/review", "UTC", AT, in_review), ("acts/owed", "UTC", AT, owed),
            ("acts/unreadable", "UTC", AT, unreadable)]
