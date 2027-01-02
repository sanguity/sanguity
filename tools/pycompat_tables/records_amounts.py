"""records_amounts: what 0.4.2's med_log.py, med_reminders.py and supply.py read of made-up amounts, doses and schedule
lines. A line is a name, its arguments as a JSON list, then JSON. Rows are med_entries or med_doses rows, their bodies
opened.

  number  [number]; med_reminders.number
  said    [amount]; med_reminders.said
  qty     [text]; supply.parse_qty and norm_unit
  phone   [watch, zone or null]; med_log.phone_doses
  lines   [today, phone, events, details, entry rows, lines, days, dose rows, now]; for each medication what
          med_log and med_reminders make of its lines and doses (one())
  named   [today, phone, events, details, entry rows, names]; med_log.phone_med's key and told() of each [name, day]
  match   [scheduled times, doses]; med_log.match, both by their places
  counts  [lines, days, doses, now]; med_log.schedule_counts
  stopped [line, course]; med_reminders.stopped_on, ends and begins of a medication that stopped
  today   [medication, lines, started, day]; med_reminders.on_today, by the lines' places"""
import random
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from pycompat_tables import _meds, _schedules
from pycompat_tables.records_entries import Db, opened

CRATE = "records"
UNICODE = "15.0.0"

QTY = ["60 TAB", "60", "60TAB", " 60 tabs ", "0 ml", "0.0001 ml", "100000 ml", "100001 ml", "1234567 ml", "1.23456 ml",
       "1. ml", "1.5.5 ml", "1e999", "1e+9 x", "5 e", "5 each", "12.5 {tbl}", "3 {actuat}", "2 actuation", "1 " + "x" * 40,
       "1 " + "x" * 41, "90 CAPS\n", "90 CAPS\nmore", "90\nml", "٦٠ tab", "60 . ml", "60 .5", "-1 ml", "ml 60", "",
       "30  Milligram   Tablets", "7 EA", "7 Unit", "7 ünit", "0000001 ml", "000001 ml"]


def one(med_log, med_reminders, medications, m, its, logged, days, now, today):
    stops = (m.get("stop"), medications.gaps(m), m.get("start"), m.get("ended"), m.get("ended_by"))
    mine = [d for d in logged if d.get("med") == m["key"]]
    sched = [(f"{d.isoformat()}T{t}", a) for d in days for t, a in med_log.scheduled(its, d, *stops)]
    got, other = med_log.match(sched, mine)
    return {"key": m["key"],
            "scheduled": [med_log.scheduled(its, d, *stops) for d in days],
            "log": med_log.counts(mine),
            "counts": med_log.schedule_counts(its, mine, days, now, *stops),
            "got": [d and d["id"] for d in got], "other": [d["id"] for d in other],
            "ends": [med_reminders.ends(x, m) for x in its],
            "stopped_on": [med_reminders.stopped_on(x, m) for x in its],
            "begins": [med_reminders.begins(x, m) if x.get("from") else None for x in its],
            "on_today": [[x["id"] for x in med_reminders.on_today({**m, "unlisted": bool(m["spans"]) and medications.unlisted(medications.lead(m["spans"]))},
                                                                 its, started, today)] for started in (False, True)]}


def on_time(r, its, days, n):
    """med_doses rows logged at a line's own times on some of the days, after the `n` there are"""
    at = [(x["med"], x["name"], day.isoformat() if hasattr(day, "isoformat") else day, t)
          for x in its for day in days for t in x["times"] if r.random() < .25]
    return [{"id": n + i, "body": {"med": med, "name": name, "t": f"{day}T{t}", "status": r.choice(["taken", "late", "skipped"]),
                                   "slot": r.choice([t, None]), "amount": 1, "unit": "tablet", "asneeded": False},
             "created_by": 1, "created_name": "sample", "created": _schedules.STAMPS[0], "changed_name": None, "changed": None}
            for i, (med, name, day, t) in enumerate(at[:8], 1)]


def close(r):
    """Scheduled times close together, and doses near them"""
    near = ["00:00", "00:30", "08:00", "08:30", "09:00", "11:00", "13:00", "22:00", "23:30", "23:50"]
    sched = sorted(f"2026-11-{r.choice(['01', '02'])}T{r.choice(near)}" for _ in range(r.choice([1, 2, 3, 5])))
    logged = []
    for _ in range(r.choice([1, 2, 3, 5])):
        t = datetime.fromisoformat(r.choice(sched)) + timedelta(minutes=r.choice(
            [0, 0, 29, 30, 31, -29, -30, -31, 60, 90, -90, 119, 120, 121, -119, -120, -121]))
        logged.append({"t": t.strftime("%Y-%m-%dT%H:%M"), "slot": r.choice([None, None, None, None, t.strftime("%H:%M")]),
                       "asneeded": r.random() < .05})
    return sched, logged


def stops(r):
    """A line with what it keeps, and what the records say stopped"""
    days = ["2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"]
    strengths = ["5mg", "10mg"]

    def taken():
        return {"strength": r.choice(strengths), "stopped": r.choice([None, None, *days]),
                "end": r.choice([None, None, *days])}

    def stop():
        return {"day": r.choice(days), "record": r.choice(days), "strength": r.choice(strengths),
                **({"end": r.choice(days)} if r.random() < .5 else {}), **({"dated": True} if r.random() < .5 else {})}
    line = {"id": 1, "med": "examplol", "times": ["08:00"], "days": ["mo"], "from": r.choice(days),
            "until": r.choice([None, None, *days])}
    if r.random() < .85:
        line["answered"] = {"latest": r.choice(days), "taken": [taken() for _ in range(r.choice([0, 0, 1, 1, 2]))]}
    ended = r.choice([None, *days, *days, *days])
    course = {"stop": r.choice([None, None, None, *days]), "start": r.choice([None, None, *days]), "ended": ended,
              "ended_by": [stop() for _ in range(r.choice([0, 1, 1, 2, 3]))] if ended else []}
    return line, course


def today_of(r):
    """A medication on a day, as Today is given it, and its lines"""
    day = "2026-11-14"
    marked = {"day": r.choice([day, day, "2026-11-13"]), "at": 1794672000, **({"ahead": True} if r.random() < .3 else {})}
    m = {"stop": r.choice([day, day, "2026-11-20", None]), "unlisted": r.random() < .4}
    if r.random() < .3:
        m["held"] = True
    if r.random() < .6:
        m[r.choice(["own", "change"])] = {"marked": marked}
    its = [{"id": i, "med": "examplol", "times": ["08:00"], "on": r.random() < .7, "asneeded": r.random() < .3}
           for i in range(3)]
    return m, its, r.random() < .25, day


def own(rid, **body):
    """A row of the person's own medication"""
    body = {"key": f"own:{rid:016x}", "own": True, "name": "Examplol", "strength": "", "start": "2026-01-10", "stop": "", **body}
    return {"id": rid, "body": body, "created_by": 1, "created_name": "sample", "created": 1767225600,
            "changed_name": None, "changed": None}


def twins(r):
    """Medications of one name, the person's own among them, and what a phone calls a dose"""
    events, details = [], {}
    if r.random() < .6:
        events = [{"id": 1, "k": "med", "t": r.choice(["2026-01-01", "2026-06-15"]), "title": "Examplol 5 mg"}]
        details = {"1": {"status": r.choice(["", "Last on a visit's list 2026-08-01", "Completed"]),
                         **({"end": "2026-08-01"} if r.random() < .3 else {})}}
    rows = [own(rid, name=r.choice(["Examplol", "Examplol", "examplol"]), strength=r.choice(["", "1 mg", "2 mg", "5 mg"]),
                start=r.choice(["2026-01-10", "2026-06-15", "2026-12-20"]),
                stop=r.choice(["", "", "2026-04-01", "2026-11-14"])) for rid in range(1, r.choice([1, 2, 2, 3, 3]) + 1)]
    names = [[r.choice(["Examplol", "examplol", "EXAMPLOL", "Examplol 1 mg", "Examplol 2 mg", "Examplol 5 mg", "Examplol 9 mg"]),
              r.choice([None, "2025-12-01", "2026-01-10", "2026-04-01", "2026-04-02", "2026-08-01", "2026-11-14", "2027-01-01"])]
             for _ in range(8)]
    return events, details, rows, names


def named(medications, med_log, events, details, rows, names):
    """A "named" line of medications of the records and the person's own"""
    with _meds.told("2026-11-15", False):
        meds = medications.history({"events": events, "details": details})
        with opened():
            meds = medications.with_entries(meds, medications.listing(Db(rows), 1))[0]
        key = med_log.phone_med(meds)
        return _meds.line("named", ["2026-11-15", False, events, details, rows, names],
                          [[key(name, day), [med_log.told(m, name) for m in meds]] for name, day in names])


def matching(med_log, sched, logged):
    """A "match" line"""
    got, other = med_log.match([(at, None) for at in sched], [{**d, "n": n} for n, d in enumerate(logged)])
    return _meds.line("match", [sched, logged], [[d and d["n"] for d in got], [d["n"] for d in other]])


def stopped(med_reminders, line, course):
    """A "stopped" line"""
    m = {"stop": course["stop"], "ended": course["ended"], "ended_by": course["ended_by"]}
    return _meds.line("stopped", [line, course], [med_reminders.stopped_on(line, m), med_reminders.ends(line, m),
                                                  med_reminders.begins(line, course)])


def lines():
    medications, med_log, _, _ = _meds.server()
    from server import med_reminders, supply
    r = random.Random(1701)
    numbers = [0.0, 1.0, 2.5, 0.00004, 1e-7, 1.5e-9, 1234.567, 1e16, 1.5e17, 100000.0, 1 / 3, -2.0, -1e-7,
               float("inf"), 123456789.125]
    for n in numbers:
        yield _meds.line("number", [n], med_reminders.number(n))
    for a in [None, {}, {"amount": None, "unit": "ml"}, {"amount": 2, "unit": "tablets"}, {"amount": 0.5, "unit": None},
              {"amount": 1, "unit": ""}, {"amount": 0, "unit": " ml "}]:
        yield _meds.line("said", [a], med_reminders.said(a))
    for text in QTY:
        yield _meds.line("qty", [text], [supply.parse_qty(text), supply.norm_unit(text)])
    # New York's clocks: the hour there twice, the hour there never, and a zone that keeps one offset
    changes = [[t, "Examplol", "taken", 1, "tablet", ""] for t in
               ("2026-11-01T05:30:00Z", "2026-11-01T06:30:00Z", "2026-03-08T06:59:00Z", "2026-03-08T07:00:00Z",
                "2026-03-08T02:30:00", "2026-11-01T23:30:00-05:00", "0001-01-01T00:00:00+00:00", "not a time",
                "2026-03-08", "9999-12-31T23:59:00-05:00")]
    odd = [["2026-11-01T08:00", None, "taken"], ["2026-11-01T08:00", "x" * 301, "skipped", "2", "ml"], ["short", "a"],
           ["2026-11-01T08:00", "Examplol", "Taken"], "no row", ["2026-11-01T08:00", "Examplol", "taken", 1e20, 5]]
    for zone in (None, "UTC", "America/New_York", "Asia/Kolkata"):
        watch = {"med_doses": changes + odd}
        with _meds.told("2026-11-15", False):
            yield _meds.line("phone", [watch, zone], med_log.phone_doses(watch, zone and ZoneInfo(zone)))
    extra = random.Random(1705)
    for i in range(120):
        today = r.choice(["2026-11-15", "2026-11-15", "2026-11-01", "2026-03-08", "2026-06-15"])
        phone = i % 7 == 0
        events, details, rows, meds = _schedules.profile(r, today, phone)
        its = _schedules.lines(r, meds)
        logged = _schedules.doses(r, meds, r.choice([0, 3, 8, 20]))
        days = sorted(r.sample(_schedules.DAYS, r.choice([1, 2, 5, 9])))
        now = f"{r.choice(days)}T{r.choice(_schedules.TIMES)}"
        logged += on_time(extra, its, days, len(logged))
        with _meds.told(today, phone):
            with opened():
                typed = med_log.listing(Db(logged), 1)
            said = [one(med_log, med_reminders, medications, m, [x for x in its if x["med"] == m["key"]], typed,
                        [date.fromisoformat(d) for d in days], datetime.fromisoformat(now), today) for m in meds]
        yield _meds.line("lines", [today, phone, events, details, rows, its, days, logged, now], said)
        names = [[d[1], r.choice([d[0][:10], d[0][:10], None])] for d in _schedules.sent(r, meds, 12)]
        with _meds.told(today, phone):
            key = med_log.phone_med(meds)
            yield _meds.line("named", [today, phone, events, details, rows, names],
                             [[key(name, day), [med_log.told(m, name) for m in meds]] for name, day in names])
    # two of one name told apart only by how it is written, and one the records' source no longer lists, asked of a day
    # before it began
    told_apart = [([], {}, [own(1), own(2, name="Examplol XR")], [["Examplol XR", "2026-04-01"]]),
                  ([{"id": 1, "k": "med", "t": "2026-06-15", "title": "Examplol 5 mg"}],
                   {"1": {"status": "Last on a visit's list 2026-08-01"}}, [own(1, strength="1 mg")],
                   [["Examplol 5 mg", "2026-04-01"]])]
    # one the records' source no longer lists, of the strength said, beside the person's own of another
    told_apart.append(([{"id": 1, "k": "med", "t": "2026-06-15", "title": "Examplol 5 mg"}],
                       {"1": {"status": "Last on a visit's list 2026-08-01"}}, [own(1, strength="1 mg")],
                       [["Examplol 5 mg", "2026-11-14"]]))
    for case in told_apart:
        yield named(medications, med_log, *case)
    # a dose halfway between two times
    for sched, logged in [(["2026-11-01T08:00", "2026-11-01T08:30"], [{"t": "2026-11-01T08:15", "slot": None, "asneeded": False}])]:
        yield matching(med_log, sched, logged)
    # a time with a space or a sign in its hour
    for at in (" 8:00", "+8:00", "8 :00", "08: 0"):
        yield matching(med_log, ["2026-11-01T" + at, "2026-11-01T11:00"],
                       [{"t": "2026-11-01T08:10", "slot": None, "asneeded": False}])
    # doses taken across midnight from the first day asked about, and from the last
    for at, logged in (("00:30", "2026-11-13T23:50"), ("23:30", "2026-11-15T00:10")):
        its = [{"id": 1, "med": "examplol", "times": [at], "days": _schedules.WEEK, "from": "2026-01-01"}]
        days = ["2026-11-14"]
        dose = {"t": logged, "slot": None, "status": "taken", "asneeded": False}
        yield _meds.line("counts", [its, days, [dose], "2026-11-15T12:00"], med_log.schedule_counts(
            its, [dose], [date.fromisoformat(d) for d in days], datetime(2026, 11, 15, 12)))
    r = random.Random(1703)
    for _ in range(250):
        yield matching(med_log, *close(r))
    # kept from records that date no listing: two stops, of which the earlier one counts
    line = {"id": 1, "med": "examplol", "times": ["08:00"], "days": ["mo"], "from": "2026-03-01", "until": None,
            "answered": {"latest": "", "taken": []}}
    course = {"stop": None, "start": None, "ended": "2026-06-01", "ended_by": [
        {"day": day, "record": day, "strength": "5mg"} for day in ("2026-04-01", "2026-06-01")]}
    yield stopped(med_reminders, line, course)
    for _ in range(500):
        line, course = stops(r)
        yield stopped(med_reminders, line, course)
    for _ in range(150):
        m, its, started, day = today_of(r)
        yield _meds.line("today", [m, its, started, day], [x["id"] for x in med_reminders.on_today(m, its, started, day)])
    for _ in range(120):
        yield named(medications, med_log, *twins(r))
