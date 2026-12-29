"""Made-up profiles with medicine reminders and insurance years, made through the server's own functions, their history
replayed at the moments it happened:

made/reminders (in UTC, and in New York): records of two uploads (Blue Button claims; a health summary with a
  medication still current); schedule lines of one's own medicines of every kind (daily, weekdays, Remind me off,
  paused, a from and an until, a start still to come, stopped, a stop given ahead, started again, as needed, changed,
  on hold, gone); doses logged, typed and the phone's; supply counts; three people who turn notifications on, one for
  running low alone; and three plan years. Its instant,
  2026-11-09T03:30Z, is another day in UTC than in New York, and the 18 days before it hold the night London's clocks
  go back (2026-10-25) and New York's (2026-11-01).
made/spring@America/New_York: two times either side of the hour New York's clocks skip on 2026-03-08.
made/fills: a supply counted from pharmacy fills: an early refill carrying over, no more than its own days, and two
  equal fills two days apart counted as one.
made/changed-again: four medicines' times changed again on the day they were changed, the day's dose logged before,
  between or taken out of the log again (#2137; 0.4.0 does these otherwise).

Between those moments the sender's own two functions look every 300 seconds (notify.due_doses, due_refills), which
make rows of what is to be sent; nothing that sends is called. The server is taken to be stopped twice."""
import datetime, json, os
from zoneinfo import ZoneInfo

from record import PASSWORD, Case

UTC = datetime.timezone.utc
NY, LONDON, TOKYO = "America/New_York", "Europe/London", "Asia/Tokyo"
ONE = {"amount": 1, "unit": "tablet"}
WHO = "recorder"   # the account's name, as record.py makes it
SITE = "https://notify.sanguity.example"   # made up; nothing is ever sent there
STEP, DAY = 300, 86400


def _utc(*when):
    return datetime.datetime(*when, tzinfo=UTC).timestamp()


def ny(text):
    """The moment a New York wall time "2026-11-03T08:00" names."""
    return datetime.datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(NY)).timestamp()


AT = _utc(2026, 11, 9, 3, 30)
SPRING = _utc(2026, 3, 9, 3, 30)


def cases(fixtures):
    claims = os.path.join(fixtures, "importers", "fhir", "blue-button")
    summary = os.path.join(fixtures, "importers", "ccda", "maple-grove-ccd")
    load = _load([claims, summary], _autumn, AT, 18)
    return [Case("made/reminders", "UTC", AT, load), Case(f"made/reminders@{NY}", NY, AT, load),
            Case(f"made/spring@{NY}", NY, SPRING, _load([summary], _spring, SPRING, 5)),
            Case("made/fills", "UTC", AT, _load([_fills], _from_fills, AT, 0)),
            Case("made/changed-again", "UTC", AT, _load([], _changed_again, AT, 5))]


def _load(sources, history, instant, days):
    """sources: what is uploaded, in order: a folder or file, or a function that writes one into a folder and returns
    its path. history(made): what happens, [(moment, what)]. days: how long before the instant the sender looks."""
    def load(run):
        for source in sources:
            job = run.upload(source(os.environ["TMPDIR"]) if callable(source) else source)
            if job["state"] != "done":
                raise RuntimeError(f"the upload ended {job['state']}, not saved: {job.get('message')}")
        _replay(run, history(_Made(run)), instant, days)
    return load


def _replay(run, events, instant, days):
    """Each event at its moment, in order; between them the sender's looks, every STEP seconds over the days up to the
    instant, but while it's stopped. db.now() and the clock are at the moment of each, and put back at the end."""
    from server import notify, records
    with run.given.both() as at_:   # db.now() and the clock
        events = sorted(events, key=lambda e: e[0])   # (stable: those of one moment in the order written)
        stopped = [(ny("2026-11-05T07:50"), ny("2026-11-05T08:15")), (ny("2026-11-06T07:55"), ny("2026-11-06T08:20"))]
        looks = [instant - days * DAY + i * STEP for i in range(days * DAY // STEP + 1)] if days else []
        for t in [*looks, None]:
            while events and (t is None or events[0][0] <= t):
                at, what = events.pop(0)
                at_(at)
                what()
            if t is not None and not any(a < t < b for a, b in stopped):
                at_(t)
                notify.due_doses(run.db, t)
                notify.due_refills(run.db, t)
    records._bump(run.db, run.pid)   # nothing put together at an earlier moment is read by a layer


class _Made:
    """What the people of a case do, each as its route does it."""

    def __init__(self, run):
        from server import db as dbm
        self.db, self.pid, self.uid, self.tx = run.db, run.pid, run.uid, lambda: dbm.transaction(run.db)
        self.who = {"id": run.uid, "username": WHO}
        self.keys, self.lines, self.sent = {}, {}, []

    def setting(self, key, value, uid=None):
        from server import settings
        settings.put(self.db, key, value, uid=uid)

    def today(self):
        from server import settings
        return settings.local_now(self.db, self.uid).date()

    def own(self, name, start="2026-09-01"):
        from server import medications
        fields = medications.check({"name": name, "start": start}, True)
        with self.tx():
            eid = medications.add_own(self.db, self.pid, self.who, fields)
        self.keys[name] = medications.get(self.db, self.pid, eid)["key"]
        self.lines.setdefault(name, None)
        return eid

    def line(self, name, times, tz=NY, days=None, start="2026-10-01", until=None, on=True, asneeded=False):
        from server import med_reminders as mr
        key = self.keys.get(name, name)
        line = mr.check(self.db, self.pid, key, times, list(days or mr.DAYS), start, until, tz,
                        amounts=[ONE] * len(times), asneeded=asneeded, dose=ONE if asneeded else None)
        line = mr.turned_on(line, mr.current(self.db, self.pid).get(key), None)
        with self.tx():
            self.lines[name] = mr.add(self.db, self.pid, self.who, line, on)

    def pause(self, name, paused):
        from server import med_reminders as mr
        rid = self.lines[name]
        meds = mr.current(self.db, self.pid) if not paused else {}
        with self.tx():
            was = mr.body(self.db, self.pid, rid)
            r = mr.turned_on(was, meds.get(was.get("med")), self.today().isoformat())
            mr.change(self.db, self.pid, rid, self.who, r if r is not was else None, paused=paused)

    def change(self, name, times, start=None):
        """A line given other times, from the day it's done (routes_meds.change_reminder). start: another From."""
        from server import med_log, med_reminders as mr
        db, pid, rid = self.db, self.pid, self.lines[name]
        was = mr.get(db, pid, rid)
        r = mr.check(db, pid, was["med"], times, was["days"], start or was["from"], was["until"], was["tz"], was["med"],
                     [ONE] * len(times))
        meds, sent = mr.current(db, pid), med_log.sent(db, pid, mr._zone(was.get("tz")))
        r.update({k: was[k] for k in mr.KNOWN if was.get(k)})
        r = mr.turned_on(r, meds.get(r["med"]), self.today().isoformat())
        with self.tx():
            today = mr.today_of(db, self.uid, r["tz"])
            newer = [name for name in ("earlier", "after_kept") if hasattr(mr, name)]
            if len(newer) == 1:
                raise RuntimeError("med_reminders has only one of earlier and after_kept: neither route is this one's")
            if newer:
                ended = mr.earlier(db, pid, rid, was)
                logged = mr.logged_today(db, pid, was, today, meds, sent, ended)
                r, sooner = mr.after_kept(r, today, logged, ended)
            else:   # 0.4.0's route: what an earlier change kept is left as it is
                logged, sooner = mr.logged_today(db, pid, was, today, meds, sent), []
            before, r = mr.counted_from(was, r, today, logged)
            if before:
                mr.keep_before(db, pid, rid, self.who, before, was["on"])
            for x, until in sooner:
                if until:
                    mr.change(db, pid, x, self.who, {**mr.body(db, pid, x), "until": until})
                else:
                    mr.remove(db, pid, x)
            mr.change(db, pid, rid, self.who, r, was["on"])

    def stop(self, name, day):
        from server import med_reminders as mr, medications
        with self.tx():
            medications.mark_stopped(self.db, self.pid, self.who, self.keys[name], day, "Made-up reason", None,
                                     mr._zone(NY))

    def again(self, name, day):
        from server import medications
        with self.tx():
            medications.started_again(self.db, self.pid, self.who, self.keys[name], day)

    def hold(self, name, eid, stop):
        """Its entry changed to say On hold, with a stop day."""
        from server import medications
        fields = medications.check({"name": name, "start": "2026-09-01", "status": "On hold", "stop": stop}, True)
        with self.tx():
            medications.change_own(self.db, self.pid, self.who, eid, fields)

    def stop_ahead(self, name, day):
        from server import med_reminders as mr, medications
        with self.tx():
            medications.mark_stopped(self.db, self.pid, self.who, self.keys[name], day, "Made-up reason", True,
                                     mr._zone(NY))

    def remove(self, eid):
        from server import medications
        with self.tx():
            medications.remove_own(self.db, self.pid, eid)

    def dose(self, name, t, status="taken", slot=None, amount=1, asneeded=False):
        from server import med_log, settings
        db, pid = self.db, self.pid
        d = med_log.check(db, pid, self.keys[name], t, status, None, slot, self.today() + datetime.timedelta(days=1),
                          None, {"amount": amount, "unit": "tablet"}, asneeded)
        zone = med_log.zone_of(db, pid, d, settings.effective(db, None, self.uid)["dates.timeZone"][0] or "")
        if zone:
            d["tz"] = zone
        with self.tx():
            return med_log.add(db, pid, self.who, d)

    def not_taken(self, did):
        """A dose taken out of the log."""
        from server import med_log
        with self.tx():
            med_log.remove(self.db, self.pid, did)

    def phone(self, name, t):
        from server import watch_store
        self.sent.append([t, name, "taken", 1, "tablet", "phone app"])   # all it has: a later summary replaces them
        watch_store.save_import(self.db, self.pid, {"tz": NY, "med_doses": self.sent})

    def count(self, name, day, amount, lead=None):
        from server import med_supply
        key = self.keys.get(name, name)
        have = med_supply.find(self.db, self.pid, key)
        body = med_supply.with_count(have and have[1], key, name, {"day": day, "amount": amount, "unit": "tablet"},
                                     self.today())
        with self.tx():
            med_supply.put(self.db, self.pid, self.who, med_supply.clean({**body, "remind": True, "lead": lead}))

    def account(self, name):
        """Another account, the profile shared with it."""
        from server import accounts, manage
        uid = accounts.create(self.db, name, password=PASSWORD)[0]
        manage.share(self.db, self.pid, self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone(), "viewer")
        return uid

    def opt_in(self, uid, *kinds):
        from server import notify
        for kind in kinds or ("doses", "refills"):
            notify.choose(self.db, uid, self.pid, kind, True)

    def plan(self, start, deductible, oop, **family):
        from server import costplan
        with self.tx():
            costplan.save_plan(self.db, self.pid, self.who,
                               {"start": start, "deductible": deductible, "oop": oop, **family})


def _notifications(made):
    """The server's address, and the two who turn notifications on: a second account the profile is shared with, in
    Tokyo, at once; the profile's owner, in New York, when the returned function is called."""
    made.setting("notify.url", SITE)
    made.setting("dates.timeZone", NY, made.uid)
    helper = made.account("helper")
    made.setting("dates.timeZone", TOKYO, helper)
    made.opt_in(helper)


def _autumn(made):
    start = AT - 18 * DAY
    gone, entry = [], {}

    def first():
        _notifications(made)
        for name in ("Examplol", "Fictivam", "Placebrin", "Relievex", "Quietol", "Pausidol", "Windowin", "Latera",
                     "Todayin", "Comebackin", "Lastday", "Shiftol", "Restol"):
            made.own(name)
        gone.append(made.own("Gonesoon"))
        for name in ("Holdin", "Planstop", "Nightin", "Laterin"):
            entry[name] = made.own(name)
        made.line("Holdin", ["12:15"])
        made.line("Planstop", ["09:15", "21:15"])
        made.line("Nightin", ["23:30"])
        made.line("Laterin", ["08:04"])
        # 01:30 is twice on 11-01 in New York; two doses at 23:55; 00:05 is another day in UTC
        made.line("Examplol", ["00:05", "01:30", "08:00", "20:00", "23:55", "23:55"])
        made.line("Fictivam", ["08:00"], LONDON, ("mo", "we", "fr"))
        made.line("lisinopril", ["22:00"], "")   # the records'; no zone of its own
        made.line("Placebrin", ["09:00"])
        made.line("Relievex", [], asneeded=True)
        made.line("Quietol", ["07:00"], on=False)
        made.line("Pausidol", ["07:30"])
        made.line("Windowin", ["10:00"], start="2026-10-28", until="2026-11-03")
        made.line("Latera", ["11:00"], until="2026-11-20")
        made.line("Todayin", ["17:00"], until="2026-11-08")
        made.line("Comebackin", ["13:00"])
        made.line("Lastday", ["09:00", "21:00"])
        made.line("Shiftol", ["14:00"])
        made.line("Restol", ["15:00"])
        made.line("Gonesoon", ["12:30"])
        made.pause("Pausidol", True)
        made.count("Examplol", made.today().isoformat(), 1)   # (an earlier count, which a later one replaces)

    def late_start():
        made.own("Latestart", "2026-10-30")
        made.line("Latestart", ["12:00"])

    def plans():
        made.plan("2025-01-15", 50, 3000, familyDeductible=100, familyOop=6000)   # ends on the day of a claim
        made.plan("2026-01-28", 500, 3000)   # two claims on its first day; 01-21 is in neither
        made.plan("2020-02-29", 500, 3000)

    typed = [
        ("2026-10-26T09:00", lambda: (made.count("Examplol", "2026-10-26", 114, 3),
                                      made.count("Latera", "2026-10-26", 14),
                                      made.count("Relievex", "2026-10-26", 20))),
        ("2026-10-28T10:00", lambda: made.dose("Relievex", "2026-10-28T10:00", amount=4, asneeded=True)),
        ("2026-10-29T10:00", lambda: made.dose("Relievex", "2026-10-29T10:00", "skipped", asneeded=True)),
        ("2026-11-01T01:45", lambda: made.dose("Relievex", "2026-11-01T01:45", asneeded=True)),
        ("2026-11-02T08:03", lambda: made.dose("Examplol", "2026-11-02T08:03", "skipped", "08:00")),
        ("2026-11-02T22:40", lambda: made.dose("Examplol", "2026-11-02T22:40", "late", "20:00")),
        ("2026-11-03T07:58", lambda: made.phone("Examplol", "2026-11-03T07:55:00-05:00")),
        ("2026-11-03T23:56", lambda: made.dose("Examplol", "2026-11-03T23:55", slot="23:55")),
        ("2026-11-04T07:51", lambda: made.dose("Examplol", "2026-11-04T07:50")),
        ("2026-11-05T00:21", lambda: made.dose("Examplol", "2026-11-05T00:20")),
        ("2026-11-05T14:00", lambda: made.dose("Relievex", "2026-11-05T14:00", asneeded=True)),
        # logged for the time of 08:04, long after it; and past the midnight after a 23:30
        ("2026-11-02T12:00", lambda: made.dose("Laterin", "2026-11-02T12:00", slot="08:04")),
        ("2026-11-03T00:10", lambda: made.dose("Nightin", "2026-11-03T00:10")),
        # one of the two 23:55 doses both typed and sent by the phone: the other is still to say
        ("2026-11-04T23:53", lambda: made.dose("Examplol", "2026-11-04T23:53", slot="23:55")),
        ("2026-11-04T23:54", lambda: made.phone("Examplol", "2026-11-04T23:54:00-05:00")),
        # As needed just before 20:00, which is for no time of the schedule; so is the phone's copy of one
        ("2026-11-05T19:58", lambda: made.dose("Examplol", "2026-11-05T19:58", asneeded=True)),
        ("2026-11-06T19:55", lambda: made.dose("Examplol", "2026-11-06T19:55", asneeded=True)),
        ("2026-11-06T19:57", lambda: made.phone("Examplol", "2026-11-06T19:57:00-05:00")),
        ("2026-11-06T10:00", lambda: made.dose("Relievex", "2026-11-06T10:00", "late", amount=2, asneeded=True)),
        ("2026-11-07T10:00", lambda: made.phone("Relievex", "2026-11-07T10:00:00-05:00")),
    ]
    return [
        (start, first),
        (start, plans),
        # before the clocks went back: 05:27Z is 01:27 there
        (_utc(2026, 11, 1, 5, 27), lambda: made.dose("Examplol", "2026-11-01T01:28", slot="01:30")),
        (ny("2026-10-27T08:00"), lambda: made.pause("Restol", True)),
        (ny("2026-10-28T18:00"), lambda: made.stop("Comebackin", "2026-10-28")),
        (ny("2026-10-30T07:00"), late_start),
        (ny("2026-10-23T09:00"), lambda: made.opt_in(made.account("supplies"), "refills")),
        # after 08:00 and after 08:04, before the look at 08:05 that first sees the 08:04
        (ny("2026-10-30T08:04") + 30, lambda: made.opt_in(made.uid)),
        (ny("2026-10-31T09:00"), lambda: made.remove(gone[0])),
        (ny("2026-11-01T10:00"), lambda: made.change("Shiftol", ["16:00"])),
        (ny("2026-11-02T10:00"), lambda: made.again("Comebackin", "2026-11-02")),
        (ny("2026-11-02T11:00"), lambda: made.hold("Holdin", entry["Holdin"], "2026-11-08")),
        (ny("2026-11-04T10:00"), lambda: made.stop_ahead("Planstop", "2026-11-06")),
        (ny("2026-11-02T15:10"), lambda: made.pause("Restol", False)),   # ten minutes after its time
        (ny("2026-11-03T08:00"), lambda: made.stop("Placebrin", "2026-11-03")),   # before its 09:00
        (ny("2026-11-08T15:00"), lambda: made.stop("Lastday", "2026-11-08")),
        *[(ny(at), what) for at, what in typed],
    ]


def _changed_again(made):
    day, logged = "2026-11-06", {}

    def first():
        made.setting("notify.url", SITE)
        made.setting("dates.timeZone", NY, made.uid)
        for name in ("Loggedfirst", "Loggedbetween", "Takenout", "Nothingleft"):
            made.own(name)
            made.line(name, ["08:00"])
        made.opt_in(made.uid)

    def dose(name, hm):
        logged[name] = made.dose(name, f"{day}T{hm}", slot=hm)

    steps = [   # each change with that day as its From, as the page sends it
        ("06:00", lambda: made.change("Loggedbetween", ["09:00"], day)),
        ("06:00", lambda: made.change("Nothingleft", ["09:00"], day)),
        ("08:01", lambda: (dose("Loggedfirst", "08:00"), dose("Takenout", "08:00"))),
        ("08:30", lambda: made.change("Loggedfirst", ["09:30"], day)),
        ("08:30", lambda: made.change("Takenout", ["09:30"], day)),
        ("09:01", lambda: (dose("Loggedbetween", "09:00"), dose("Nothingleft", "09:00"))),
        ("09:10", lambda: made.not_taken(logged["Takenout"])),
        ("09:20", lambda: made.change("Loggedfirst", ["10:30"], day)),
        ("09:20", lambda: made.change("Takenout", ["10:30"], day)),
        ("09:20", lambda: made.change("Loggedbetween", ["11:00"], day)),
        ("09:20", lambda: made.change("Nothingleft", ["11:00"], day)),
        ("09:40", lambda: made.not_taken(logged["Nothingleft"])),
        ("09:50", lambda: made.change("Nothingleft", ["12:00"], day)),
    ]
    return [(AT - 5 * DAY, first), *[(ny(f"{day}T{hm}"), what) for hm, what in steps]]


def _spring(made):
    def first():
        made.setting("notify.url", SITE)
        made.setting("dates.timeZone", NY, made.uid)
        made.own("Springol", "2026-02-01")
        made.line("Springol", ["02:30", "03:30"], start="2026-03-01")
        made.opt_in(made.uid)

    return [(SPRING - 5 * DAY, first)]


def _fills(folder):
    """A FHIR bundle of four made-up medicines and their pharmacy fills, written into folder."""
    def subject(rest):
        return {"subject": {"reference": "Patient/p"}, **rest}

    def fill(n, name, day, quantity, days=30):
        return subject({"resourceType": "MedicationDispense", "id": f"d{n}", "status": "completed",
                        "medicationCodeableConcept": {"text": name}, "whenHandedOver": f"{day}T12:00:00Z",
                        "quantity": {"value": quantity, "unit": "tablet"}, "daysSupply": {"value": days, "unit": "days"}})

    alone, both = "Fillonly 10 mg tablet", "Fillsched 5 mg tablet"
    long, twice = "Fillninety 10 mg tablet", "Filltwice 20 mg tablet"
    resources = [{"resourceType": "Patient", "id": "p", "name": [{"family": "Example", "given": ["Robin"]}],
                  "birthDate": "1980-01-01"},
                 *[subject({"resourceType": "MedicationRequest", "id": f"r{n}", "status": "active", "intent": "order",
                            "medicationCodeableConcept": {"text": name}, "authoredOn": "2026-09-01"})
                   for n, name in enumerate((alone, both, long, twice))],
                 fill(1, alone, "2026-10-01", 30), fill(2, alone, "2026-10-25", 30),   # six days early
                 fill(3, both, "2026-10-01", 60), fill(4, both, "2026-10-28", 60),
                 fill(5, long, "2026-10-01", 90, 90), fill(6, long, "2026-10-20", 30),
                 fill(7, twice, "2026-10-10", 30), fill(8, twice, "2026-10-12", 30)]
    path = os.path.join(folder, "fills.json")
    with open(path, "w", encoding="ascii") as f:
        json.dump({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in resources]}, f)
    return path


def _from_fills(made):
    def first():
        from server import med_reminders as mr, med_supply
        keys = {m["name"]: key for key, m in mr.current(made.db, made.pid).items()}
        for name in keys:
            body = med_supply.clean({"med": keys[name], "name": name, "remind": True, "lead": 30})
            with made.tx():
                med_supply.put(made.db, made.pid, made.who, body)
        made.line(keys["Fillsched 5 mg tablet"], ["08:00", "14:00", "20:00"], "UTC")
        made.line(keys["Fillninety 10 mg tablet"], ["09:00"], "UTC")

    return [(AT, first)]
