"""meds_doses_near: which doses near one that is logged server/med_log.py asks about, and in what words, for crates/actions.
Each line is a name, its arguments and what came of them, both JSON:

  unseen   the schedule's times, the doses typed, the phone's, the dose sent, the ids the page showed: the ids it didn't show
  said     doses not shown, today, the date format: what is said, and the ids named
  phone    the phone's rows, the medications' keys and names, one key, a day, the zone: the doses asked about"""
import datetime, json, random
from unittest import mock
from zoneinfo import ZoneInfo

from . import _meds

CRATE = "actions"

ZONES = ["UTC", "America/New_York", "Asia/Tokyo", "Asia/Kathmandu", "Pacific/Kiritimati", "Pacific/Niue",
         "Australia/Lord_Howe"]


def clock(r, day=None):
    return f"2026-11-{day or r.choice([13, 14, 14, 15, 15, 15, 15, 16, 16, 17]):02}T{r.choice([0, 0, 1, 7, 8, 9, 22, 23]):02}:{r.choice([0, 10, 29, 30, 31, 50]):02}"


def asked(sched, held, phone, dose, seen):
    from server import med_log
    with mock.patch.object(med_log, "listing", lambda db, pid: held), \
            mock.patch.object(med_log, "_schedule", lambda db, pid, med, days: [(t, {}) for t in sched]):
        said = [d["id"] for d in med_log.unseen(None, 1, dose, seen, phone)]
    return _meds.line("unseen", [sched, held, phone, dose, seen], said)


def typed(n, t, slot=None, med="examplol", asneeded=False):
    return {"id": n, "med": med, "t": t, "status": "taken", "slot": slot, "asneeded": asneeded, "by": "robin"}


def by_hand():
    """Where a second look finds more, and where two are of one minute"""
    night = [f"2026-11-{day}T{at}" for day in (14, 15, 16) for at in ("00:30", "01:30", "23:30")]
    held = [typed(1, "2026-11-14T23:30", "23:30"), typed(2, "2026-11-14T23:50"), typed(3, "2026-11-14T23:55")]
    dose = {"med": "examplol", "t": "2026-11-15T00:10", "status": "taken", "slot": None}
    return [asked(night, held, [], dose, [1]), asked(night, held, [], dose, [1, 2]), asked(night, held, [], dose, [1, 2, 3]),
            asked(night[:2] + night[3:], [typed(2, "2026-11-14T23:58"), typed(1, "2026-11-15T00:10")], [], dose, [])]


def unseen(r):
    hours = sorted(r.choice(["00:10", "00:30", "01:30", "08:00", "08:30", "09:00", "23:30", "23:30", "22:30"]) for _ in range(r.randrange(5)))
    sched = [f"2026-11-{day}T{at}" for day in (14, 15, 16) for at in hours]
    held, phone = [], []
    for n in range(r.randrange(7)):
        slot = r.choice([None, None, *hours])
        t = clock(r)
        if r.random() < 0.3:
            # a phone's, below 0 and in the order of its time
            phone.append({"id": -n - 1, "t": t, "status": "taken", "by": None, "app": "Example"})
        else:
            held.append(typed(n + 1, t, slot, r.choice(["examplol"] * 5 + ["fictivam"]), slot is None and r.random() < 0.2))
    held.sort(key=lambda d: (d["t"], d["id"]))
    phone = sorted((d for d in phone if "2026-11-14" <= d["t"][:10] <= "2026-11-16"), key=lambda d: d["t"])
    slot = r.choice([None, *hours])
    dose = {"med": "examplol", "t": f"2026-11-15T{slot}" if slot and r.random() < 0.7 else clock(r, 15), "status": "taken", "slot": slot}
    if slot is None and r.random() < 0.2:
        dose["asneeded"] = True
    return asked(sched, held, phone, dose, [d["id"] for d in held + phone if r.random() < 0.4])


def said(r):
    from server import med_log
    doses = []
    for n in range(r.choice([1, 1, 2, 3, 4, 5, 40])):
        by = r.choice(["robin", "", None])
        d = {"id": n + 1, "t": f"{r.choice([2025, 2026])}-{r.randrange(1, 13):02}-{r.randrange(1, 29):02}T{r.randrange(24):02}:{r.randrange(60):02}",
             "status": r.choice(["taken", "late", "skipped"]), "by": by}
        if r.random() < 0.3:
            d["t"] = "2026-11-15" + d["t"][10:]
        if by is None:
            d["app"] = "Example Health"
        doses.append(d)
    fmt = r.choice(["", "mdy", "dmy", "ymd"])
    return _meds.line("said", [doses, "2026-11-15", fmt], list(med_log.said_unseen(doses, datetime.date(2026, 11, 15), fmt)))


def phone(r):
    from server import med_log, records, watch_store
    zone = r.choice(ZONES)
    meds = [{"key": "examplol", "name": "Examplol 10 mg"}, {"key": "fictivam", "name": "Fictivam"}]
    span = {"from": "2026-01-01", "to": None, "open": True, "stopped": False, "dose": "", "status": "Active"}
    rows = []
    for _ in range(r.randrange(8)):
        at = f"{r.choice(['2026-10-31', '2026-11-01', '2026-11-01', '2026-11-02', '2026-10-30', '2026-11-03'])}T{r.randrange(24):02}:{r.choice(['00', '30', '59'])}:{r.choice(['00', '40'])}"
        at += r.choice(["", "Z", "-04:00", "-05:00", "+09:00", "+05:45"])
        rows.append(r.choice([[at, r.choice(["Examplol 10 mg", "examplol", "Fictivam", "Other"]), r.choice(["taken", "taken", "skipped", "logged"]), 1, "tablet",
                               r.choice(["Apple Health", "a" * 70, None])], [at, "Examplol 10 mg", "taken"], [at], [], "x", [20261101, "Examplol", "taken"],
                              ["20261101T080000Z", "Examplol 10 mg", "taken"], ["2026-11-01", "Examplol 10 mg", "taken"]]) if r.random() < 0.3
                    else [at, "Examplol 10 mg", "taken", 1, "tablet", "Apple Health"])
    with _meds.told(), mock.patch.object(watch_store, "load", lambda db, pid: {"med_doses": rows}), \
            mock.patch.object(records, "served", lambda db, pid: json.dumps({"medications": [{**m, "spans": [{**span, "title": m["name"]}]} for m in meds]})):
        out = med_log.phone_on(None, 1, "examplol", "2026-11-01", ZoneInfo(zone))
    return _meds.line("phone", [rows, [[m["key"], m["name"]] for m in meds], "examplol", "2026-11-01", zone], [[d["id"], d["t"], d["status"], d["app"]] for d in out])


def lines(seed="meds_doses_near", times=1):
    _meds.server()
    r = random.Random(seed)
    return by_hand() + [make(r) for make, n in ((unseen, 300), (said, 60), (phone, 100)) for _ in range(n * times)]
