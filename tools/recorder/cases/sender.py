"""What becomes of a notification after its row is made: notify.run_queued, with notify.send replaced by a stand-in
that notes what it was given and answers as the step says ("sent", "refused", "noanswer", "stops": the sender dies in
the middle of it). Nothing is sent: the case fails if a connection is asked for. Made-up people and medicines, the
rows made by the server's own functions (due_doses, due_refills, new_results).

made/sender: sent; tried again, and how far apart; the hour; logged or changed meanwhile; two looks at once; no longer
wanted; the clean-up; more rows than one look takes. made/sender-refills: a running-low row queued again, too late, or
naming its medicine. made/sender-profiles: two profiles with a person in both, a disabled account, a dose logged
between two times. made/sender-records: a line the records ended (ended_by), turned on again ("resumed")."""
import contextlib, json, os, secrets

from record import Case
from cases.reminders import DAY, SITE, _Made, _utc, ny, NY

AT = _utc(2026, 11, 15, 12)
ANSWERS = {"refused": "The notification server answered 500.",
           "noanswer": "The notification server couldn't be reached: timed out."}


class _Stops(BaseException):
    """The sender dies in the middle of a send: nothing of run_queued's after it happens."""


def cases(fixtures):
    summary = os.path.join(fixtures, "importers", "ccda", "maple-grove-ccd")
    return [Case(f"made/{name}", "UTC", AT, _load(history, summary)) for name, history in (
        ("sender", _sender), ("sender-refills", _refills), ("sender-profiles", _profiles), ("sender-records", _records))]


def _load(history, summary):
    def load(run):
        if history is not _records:
            _upload(run, summary)
        with run.given.both() as at, _stand_in() as script:
            run.sender = {"steps": []}
            history(_Look(run, at, script, summary))
    return load


def _upload(run, source):
    job = run.upload(source)
    if job["state"] != "done":
        raise RuntimeError(f"the upload ended {job['state']}, not saved: {job.get('message')}")


@contextlib.contextmanager
def _stand_in():
    """notify.send replaced for as long as this lasts, and the two ways it reaches out refused."""
    from server import net, notify
    real = notify.send, net.connection, net.resolve
    script, reached = {"given": None, "answers": None}, []

    def send(db, kind, uid, name=None, p=None, med=None):
        given = {"to": uid, "kind": kind, "name": name, "med": med, "words": notify.message(kind, name, med)}
        script["given"].append(given)
        answers = script["answers"]
        answer = answers.pop(0) if answers else "sent"
        if callable(answer):
            answer = answer()
        given["answer"] = answer
        if answer == "stops":
            raise _Stops
        if answer != "sent":
            raise notify.SendError(ANSWERS[answer])

    def refused(*args, **kwargs):
        reached.append(1)
        raise RuntimeError("a case reached for the network")
    notify.send, net.connection, net.resolve = send, refused, refused
    try:
        yield script
    finally:
        notify.send, net.connection, net.resolve = real
    if reached:
        raise RuntimeError("a case reached for the network")


class _Look:
    """A case's steps: what people do (_Made), then a look of the sender's, written down."""

    def __init__(self, run, at, script, summary):
        self.run, self.db, self.at, self.script, self.summary = run, run.db, at, script, summary
        self.made, self.people, self.failed = _Made(run), {run.uid: "recorder"}, 0
        self.inner = []   # the second looks of this step

    def setup(self, t, zone="UTC"):
        self.at(t)
        self.made.setting("notify.url", SITE)
        self.made.setting("dates.timeZone", zone, self.run.uid)

    def account(self, name, made=None):
        uid = (made or self.made).account(name)
        self.people[uid] = name
        return uid

    def rows(self):
        columns = "id, user_id, profile_id, kind, key, state, tries, next_at, created, sent"
        return [{**dict(r), "who": self.people[r["user_id"]]}
                for r in self.db.execute(f"SELECT {columns} FROM notify_sent ORDER BY id")]

    def note(self, step, t, given, returned, **more):
        from server import activity
        for g in given:
            g["to"] = self.people.get(g["to"], g["to"])
        failed = []
        for r in self.db.execute("SELECT id, actor, detail FROM activity WHERE action='notify.fail' AND id>? ORDER BY id",
                                 (self.failed,)).fetchall():
            self.failed = r["id"]
            failed.append({"action": "notify.fail", "actor": r["actor"], "detail": _opened(r["detail"])})
        optins = {self.people[r[0]]: r[1] for r in
                  self.db.execute("SELECT user_id, COUNT(*) FROM notify_optins GROUP BY user_id ORDER BY user_id")}
        self.run.sender["steps"].append({"step": step, "at": t, "given": given, "returned": returned,
                                         "rows": self.rows(), "optins": optins, "activity": failed, **more})

    def send(self, step, t, answers=()):
        """One look at what's queued, at t."""
        from server import notify
        self.at(t)
        given, stopped = [], False
        self.script.update(given=given, answers=list(answers))
        try:
            returned = notify.run_queued(self.db, t)
        except _Stops:
            returned, stopped = None, True
        if self.script["answers"]:
            raise RuntimeError(f"{step}: not every answer was asked for")
        self.at(t)
        inner, self.inner = self.inner, []
        self.note(step, t, given, returned, **({"stopped": True} if stopped else {}),
                  **({"second": inner} if inner else {}))

    def nested(self, t):
        """An answer that lets a second look run at t while the first send is under way."""
        def look():
            from server import notify
            self.at(t)
            under_way = self.rows()
            returned = notify.run_queued(self.db, t)
            self.inner.append({"at": t, "rows_before": under_way, "returned": returned})
            return "sent"
        return look

    def due(self, t, kind="doses", step=None):
        from server import notify
        self.at(t)
        made = (notify.due_doses if kind == "doses" else notify.due_refills)(self.db, t)
        if step:
            self.note(step, t, [], made)
        return made


def _opened(value):
    from server import crypto
    return json.loads(crypto.dec(value))


# ---------------------------------------------------------------- made/sender

def _sender(look):
    from server import notify
    made, db, pid = look.made, look.db, look.run.pid
    look.setup(_utc(2026, 11, 1))
    helper = look.account("helper")
    for uid in (look.run.uid, helper):
        made.opt_in(uid, "doses", "results")
    made.own("Examplol")
    made.line("Examplol", [f"{h:02}:00" for h in range(9, 23)], "UTC")

    def dose(day, hour):
        t = _utc(2026, 11, day, hour)
        if look.due(t) != 2:
            raise RuntimeError(f"11-{day} {hour}:00 didn't make two rows")
        return t

    t = dose(2, 9)
    look.send("sent", t)
    look.send("sent: looked again", t + 30)
    # one person's goes, the other's is refused (whichever row is first), and is tried again
    t = dose(2, 10)
    refused = lambda who: [_for(look, {who: "refused"})] * 2   # noqa: E731
    look.send("tries: refused", t, refused(helper))
    look.send("tries: 59s on", t + 59)
    look.send("tries: refused again", t + 60, ["refused"])
    look.send("tries: 359s on", t + 359)
    look.send("tries: no answer", t + 360, ["noanswer"])
    look.send("tries: 2159s on", t + 2159)
    look.send("tries: the fourth", t + 2160, ["refused"])
    look.send("tries: long after", t + 3000)
    t = dose(2, 11)
    look.send("retry: refused", t, refused(helper))
    look.send("retry: sent", t + 60)
    t = dose(2, 12)
    look.send("hour: at 3600s", t + 3600)
    t = dose(2, 14)
    look.send("hour: at 3601s", t + 3601)
    t = dose(2, 16)
    look.send("hour: refused near its end", t + 3599, ["refused", "refused"])
    look.send("hour: the retry is past it", t + 3659)
    look.at(t + 3700)
    notify.new_results(db, pid, 1)
    look.send("results: a day on", _utc(2026, 11, 3, 8))

    t = dose(3, 9)
    look.at(t + 20)
    made.dose("Examplol", "2026-11-03T09:00")
    look.send("logged: before the send", t + 30)
    t = dose(3, 10)
    look.send("logged: refused", t, ["refused", "refused"])
    look.at(t + 30)
    made.dose("Examplol", "2026-11-03T10:00")
    look.send("logged: before the retry", t + 60)
    t = dose(3, 11)
    look.at(t + 20)
    made.change("Examplol", [f"{h:02}:00" for h in range(9, 23) if h != 11] + ["11:30"])
    look.send("changed: the line's times", t + 30)   # doses were logged that day: the new times count from tomorrow
    made.change("Examplol", [f"{h:02}:00" for h in range(9, 23)])
    made.own("Pausol")
    made.line("Pausol", ["12:30"], "UTC")
    t = _utc(2026, 11, 3, 12, 30)
    look.due(t)
    look.at(t + 10)
    made.pause("Pausol", True)
    look.send("paused: the line", t + 30)

    t = dose(3, 13)
    look.send("claim: another look sends the other", t, [look.nested(t)])
    t = dose(3, 14)

    def refusing():
        look.script["answers"].append("refused")
        return look.nested(t)()
    look.send("claim: another look is refused the other", t, [refusing])
    look.send("claim: the other's retry", t + 60)
    t = dose(3, 15)
    look.send("claim: another look 299s on", t, [look.nested(t + 299)])
    t = dose(3, 16)
    look.send("claim: another look 300s on", t, [look.nested(t + 300)])
    t = dose(3, 17)

    def late_refusal():
        look.nested(t + 300)()
        return "refused"
    look.send("claim: refused after another sent it", t, [late_refusal])
    t = dose(3, 18)
    look.send("claim: the sender stops", t, ["stops"])
    look.send("claim: stopped, 299s on", t + 299)
    look.send("claim: stopped, 300s on", t + 300)
    t = dose(3, 19)

    def slow():
        look.at(t + 120)
        return "sent"
    look.send("claim: a slow send", t, [slow, "stops"])
    look.send("claim: the slow send's other", t + 420)
    t = dose(3, 20)

    def slow_refusal():
        look.at(t + 120)
        return "refused"
    look.send("claim: a slow send refused", t, [slow_refusal, "sent"])   # from when the look began, not now
    look.send("claim: the slow refusal's retry", t + 180)
    t = dose(3, 21)

    def taken_away():   # another look finds no server and drops what's queued, the other person's among it
        made.setting("notify.url", "")
        look.nested(t + 1)()
        made.setting("notify.url", SITE)
        return "sent"
    look.send("claim: dropped by another look", t, [taken_away])
    t = dose(3, 22)
    look.send("claim: a last try: first", t, refused(helper))
    look.send("claim: a last try: second", t + 60, ["refused"])
    look.send("claim: a last try: third", t + 360, ["refused"])

    def fourth_refused():   # the last try outlasts its claim, another look sends it, and then it fails
        look.nested(t + 2460)()
        return "refused"
    look.send("claim: the fourth try refused after another sent it", t + 2160, [fourth_refused])

    t = dose(4, 9)
    look.at(t + 10)
    made.setting("notify.url", "")
    look.send("gone: no server", t + 30)
    made.setting("notify.url", SITE)
    t = dose(4, 10)
    look.at(t + 10)
    notify.choose(db, helper, pid, "doses", False)
    look.send("gone: opted out", t + 30)
    made.opt_in(helper, "doses")
    t = dose(4, 11)
    look.at(t + 10)
    _unshare(db, pid, helper)
    look.send("gone: unshared", t + 30)

    def alone(t):   # the helper is gone
        if look.due(t) != 1:
            raise RuntimeError(f"{t} didn't make one row")
        return t

    t = alone(_utc(2026, 11, 5, 9))
    look.at(t + 20)
    made.change("Examplol", ["09:30"] + [f"{h:02}:00" for h in range(10, 23)])   # nothing logged that day
    look.send("changed: nothing logged", t + 30)
    look.send("changed: the new time", alone(_utc(2026, 11, 5, 9, 30)))
    t = alone(_utc(2026, 11, 5, 12, 10))   # noticed ten minutes late: the hour is counted from here
    look.send("late: sent an hour after its row", t + 3600)
    made.own("Remindol")
    made.line("Remindol", ["14:30"], "UTC")
    t = alone(_utc(2026, 11, 5, 14, 30))
    look.send("remind off: refused", t, ["refused"])
    look.at(t + 30)
    _remind_off(look, "Remindol")
    look.send("remind off: before the retry", t + 60)

    first = _utc(2026, 11, 2, 9)
    look.send("clean: at 7 days", first + 7 * DAY)
    look.send("clean: a second later", first + 7 * DAY + 1)
    t = _utc(2026, 11, 12, 9)
    look.at(t)
    db.execute("DELETE FROM notify_sent")
    for i in range(51):   # one more than a look takes
        notify._make(db, f"results:{100 + i}:{look.run.uid}", look.run.uid, pid, "results")
    look.send("many: 51 queued, 8 days on", t + 8 * DAY)


def _for(look, answers):
    """An answer that goes by who is being sent to."""
    return lambda: answers.get(look.script["given"][-1]["to"], "sent")


def _remind_off(look, name):
    """Remind me turned off (routes_meds.switch_reminder)."""
    from server import med_reminders as mr
    with look.made.tx():
        mr.change(look.db, look.run.pid, look.made.lines[name], look.made.who, None, False)


def _unshare(db, pid, uid):
    """As the app's Sharing takes a person's access away."""
    from server import accounts
    db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (uid, pid))
    accounts.end_lost_access(db)


def _disable(db, uid, disabled):
    """As Settings → Accounts disables or enables an account (main.edit_user)."""
    from server import accounts
    accounts.end_lost_access(db)
    db.execute("UPDATE users SET disabled=? WHERE id=?", (int(disabled), uid))
    if disabled:
        accounts.sign_out_everywhere(db, uid)
        accounts.end_lost_access(db)


# ---------------------------------------------------------------- made/sender-refills

def _refills(look):
    from server import medications, med_reminders, notify
    made, db, pid, uid = look.made, look.db, look.run.pid, look.run.uid
    look.setup(ny("2026-11-01T12:00"), NY)
    made.opt_in(uid, "refills")

    # the records' medicines, not one's own: a feed lists supplies by their keys, and a key of one's own is random
    names = ("Runlow", "Offdol", "Latedol", "Namedol", "Stopdol", "Evedol", "Nourl")
    _upload(look.run, _bundle("supplies", *[_listing(n, n, "active", "2026-09-01") for n in names]))
    made.keys.update({m["name"]: key for key, m in med_reminders.current(db, pid).items()})

    def supply(name):
        made.line(name, ["08:00"])
        made.count(name, made.today().isoformat(), 20, 21)   # (to say from the day it's counted)

    supply("Runlow")
    look.due(ny("2026-11-04T08:59"), "refills", "before nine")
    t = ny("2026-11-04T09:00")
    look.due(t, "refills", "at nine")
    for after, step in ((0, "refused once"), (60, "refused twice"), (360, "refused three times"),
                        (2160, "refused four times")):
        look.send(step, t + after, ["refused"])
    look.due(ny("2026-11-04T23:00"), "refills", "failed: the same day")
    look.due(ny("2026-11-05T08:59"), "refills", "failed: next day before nine")
    t = ny("2026-11-05T09:00")
    look.due(t, "refills", "failed: next day at nine")
    look.send("sent", t)
    look.due(ny("2026-11-06T09:00"), "refills", "sent: the day after")

    look.at(ny("2026-11-06T09:30"))
    supply("Offdol")
    t = ny("2026-11-06T10:00")
    look.due(t, "refills", "off: made")
    notify.choose(db, uid, pid, "refills", False)
    look.send("off: dropped", t + 30)
    made.opt_in(uid, "refills")
    look.due(t + 60, "refills", "on again: counted at once")
    look.send("on again: sent", t + 60)

    look.at(ny("2026-11-07T09:30"))
    supply("Latedol")
    t = ny("2026-11-07T10:00")
    look.due(t, "refills", "late: made")
    t += DAY + 1
    look.send("late: a day and a second", t)
    look.due(t, "refills", "late: counted at the next look")
    look.send("late: a day", t + DAY)

    look.at(ny("2026-11-10T08:00"))
    helper = look.account("helper")
    look.at(ny("2026-11-10T09:30"))
    made.opt_in(uid, "refills_named")
    supply("Namedol")
    t = ny("2026-11-10T10:00")
    look.due(t, "refills", "named: made")
    look.send("named: sent", t)
    made.opt_in(helper, "refills")   # within the hour of the last count: who wants them changed, so counted again
    look.due(t + 60, "refills", "another person: counted at once")
    look.send("another person: sent", t + 60)
    notify.choose(db, helper, pid, "refills", False)
    look.at(ny("2026-11-11T09:30"))
    supply("Stopdol")
    t = ny("2026-11-11T10:00")
    look.due(t, "refills", "named: made for one to stop")
    with made.tx():
        medications.mark_stopped(db, pid, made.who, made.keys["Stopdol"], "2026-11-10", "Made-up reason", None,
                                 med_reminders._zone(NY))
    look.send("named: stopped before it went", t + 30)

    # a row made late in the evening there, the next day already in UTC: the next day is the profile's own
    look.at(ny("2026-11-12T20:30"))
    supply("Evedol")
    t = ny("2026-11-12T21:00")
    look.due(t, "refills", "evening: made")
    for after in (0, 60, 360, 2160):
        look.send(f"evening: refused {after}s on", t + after, ["refused"])
    t = ny("2026-11-13T09:00")
    look.due(t, "refills", "evening: failed, the next day")
    look.send("evening: sent", t)

    look.at(ny("2026-11-14T09:30"))
    supply("Nourl")
    t = ny("2026-11-14T10:00")
    look.due(t, "refills", "no server: made")
    look.at(t + 10)
    made.setting("notify.url", "")
    look.send("no server: dropped", t + 20)
    made.setting("notify.url", SITE)
    look.due(t + 60, "refills", "no server: set again, counted at once")
    look.send("no server: sent", t + 60)

    last = max(r["created"] for r in look.rows())
    look.send("clean: a supply's row 8 days on", last + 8 * DAY)
    look.send("clean: 62 days and a second", last + 62 * DAY + 1)


# ---------------------------------------------------------------- made/sender-profiles

def _profiles(look):
    from server import profiles
    run, db, made = look.run, look.db, look.made
    look.setup(_utc(2026, 11, 1))
    helper = look.account("helper")
    first = run.pid
    other = profiles.create_profile(db, "Other", run.uid)
    # SQLite draws a new profile's own id itself, another each time
    db.execute("UPDATE profiles SET uid=? WHERE id=?", (secrets.token_hex(16), other))
    run.pid = other
    try:
        _upload(run, look.summary)
    finally:
        run.pid = first
    second = _Made(run)
    second.pid = other
    second.account = lambda name: _share(db, other, name)
    _share_with(db, other, helper)
    third = look.account("third", second)
    # third first, an hour before the others, and in Tokyo: a line with no zone takes its own profile's first person's
    made.setting("dates.timeZone", "Asia/Tokyo", third)
    second.opt_in(third, "doses")
    look.at(_utc(2026, 11, 1, 1))
    for person, where in ((run.uid, made), (helper, made), (run.uid, second), (helper, second)):
        where.opt_in(person, "doses")
    for where in (made, second):
        where.own("Homeol")
        where.line("Homeol", ["09:00"], "")
    # the records' lisinopril, in both: one key, so only the profile tells their doses apart
    for where in (made, second):
        where.keys["lisinopril"] = "lisinopril"
        where.line("lisinopril", ["08:00"] if where is made else ["08:00", "12:00"], "UTC")

    def morning(day):
        t = _utc(2026, 11, day, 8)
        look.due(t)
        return t

    def zoneless(hour, step):
        t = _utc(2026, 11, 2, hour)
        look.due(t)
        look.send(step, t)

    zoneless(0, "zones: no zone, 00:00")
    look.send("two: a dose in both", morning(2))
    zoneless(9, "zones: no zone, 09:00")
    t = morning(3)
    look.at(t + 20)
    second.dose("lisinopril", "2026-11-03T08:00")
    look.send("two: logged in the other", t + 30)
    t = _utc(2026, 11, 3, 12)
    look.due(t)
    look.send("two: a time only the other has", t + 30)
    t = morning(4)
    look.at(t + 10)
    _unshare(db, other, helper)
    look.send("two: unshared from the other", t + 30)
    t = morning(5)
    look.at(t + 10)
    _disable(db, third, True)
    look.send("disabled: the account", t + 30)
    _disable(db, third, False)
    look.send("disabled: enabled again", morning(6))
    second.opt_in(third, "doses")
    t = morning(7)
    db.execute("UPDATE users SET disabled=1 WHERE id=?", (third,))   # (no route leaves the opt-in: _WANTED's own test)
    look.send("disabled: its opt-in left", t + 30)
    look.send("disabled: meanwhile", morning(8))
    db.execute("UPDATE users SET disabled=0 WHERE id=?", (third,))
    look.send("disabled: on again with its opt-in", morning(9))

    made.own("Tiedol")
    made.line("Tiedol", ["16:00", "16:10"], "UTC")
    for day, taken, step in ((9, "16:05", "tie: between two times"), (10, "16:04", "tie: nearer the first")):
        t = _utc(2026, 11, day, 16, 12)
        look.at(t)
        made.dose("Tiedol", f"2026-11-{day:02}T{taken}")
        look.due(t)
        look.send(step, t)

    t = morning(11)
    look.at(t + 10)
    db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (third, other))   # (no route leaves the opt-in)
    look.send("removed: its opt-in left", t + 30)
    look.send("removed: the next morning", morning(12))


def _share(db, pid, name):
    from server import accounts
    from record import PASSWORD
    uid = accounts.create(db, name, password=PASSWORD)[0]
    _share_with(db, pid, uid)
    return uid


def _share_with(db, pid, uid):
    from server import manage
    manage.share(db, pid, db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone(), "viewer")


# ---------------------------------------------------------------- made/sender-records

def _listing(name, dose, status, authored):
    return {"resourceType": "MedicationRequest", "id": name, "status": status, "intent": "order",
            "medicationCodeableConcept": {"text": dose}, "authoredOn": authored,
            "subject": {"reference": "Patient/p"}}


def _bundle(name, *resources):
    path = os.path.join(os.environ["TMPDIR"], name + ".json")
    patient = {"resourceType": "Patient", "id": "p", "name": [{"family": "Example", "given": ["Robin"]}],
               "birthDate": "1980-01-01"}
    with open(path, "w", encoding="ascii") as f:
        json.dump({"resourceType": "Bundle", "type": "collection",
                   "entry": [{"resource": r} for r in (patient, *resources)]}, f)
    return path


def _records(look):
    from server import med_reminders, records
    run, db, made, pid = look.run, look.db, look.made, look.run.pid
    days = run.sender["days"] = []
    look.setup(_utc(2026, 11, 1))
    made.opt_in(run.uid, "doses")
    _upload(run, _bundle("first", _listing("a", "Resumol 10 mg tablet", "active", "2026-09-01")))
    made.keys["Resumol"] = next(iter(med_reminders.current(db, pid)))
    made.line("Resumol", ["08:00"], "UTC")

    def line():
        return next(r for r in med_reminders.listing(db, pid))

    def medication():
        m = med_reminders.current(db, pid)[made.keys["Resumol"]]
        return {k: m.get(k) for k in ("current", "stop", "ended", "ended_by", "later")}

    for day in range(2, 10):
        t = _utc(2026, 11, day, 8)
        if day == 8:
            look.at(t - 3600)
            made.pause("Resumol", False)   # the switch, turned on again (routes_meds.switch_reminder)
            look.note("resumed: turned on", t - 3600, [], None, line=line(), medication=medication())
        made_now = look.due(t)
        days.append({"day": f"2026-11-{day:02}", "made": made_now})
        look.send(f"day {day}", t)
        if day == 3:
            look.at(t + 3600)
            _upload(run, _bundle("second", _listing("b", "Resumol 20 mg tablet", "stopped", "2026-11-03")))
            records._bump(db, pid)
            look.at(t + 3600)
            look.note("ended: by the second upload", t + 3600, [], None, line=line(), medication=medication())
