"""What the tables records_amounts and records_fills share: made-up schedule lines, doses logged and phone doses over
records_entries' profiles, and the server's clock set to a zone."""
import contextlib, os, time

from pycompat_tables import _meds
from pycompat_tables.records_entries import Db, entries, opened
from pycompat_tables.records_spans import records

# the days either side of New York's two clock changes among them
DAYS = ["2026-03-07", "2026-03-08", "2026-03-09", "2026-06-15", "2026-10-31", "2026-11-01", "2026-11-02", "2026-11-14",
        "2026-11-15", "2026-11-16", "2026-12-20"]
FROMS = ["2025-06-01", "2026-01-10", "2026-03-01", "2026-03-08", "2026-10-01", "2026-11-01", "2026-11-14",
         "2026-11-20", "2026-02-30", "0001-01-01"]
UNTILS = [None, None, None, "2026-03-08", "2026-11-01", "2026-11-14", "2026-12-31", "9999-12-31"]
TIMES = ["00:00", "00:30", "01:30", "02:30", "08:00", "09:00", "11:00", "12:00", "20:00", "22:30", "23:30", "23:50"]
WEEK = ["mo", "tu", "we", "th", "fr", "sa", "su"]
UNITS = ["tablet", "tablets", "TAB", "ml", "puffs", "units", "count", ""]
NUMBERS = [None, 1, 2, 0.5, 1.5, 0.1, 0.00004, 30, 100000, 0]
ZONES = ["UTC", "America/New_York", "Asia/Kolkata"]
STAMPS = [1767225600, 1773000000, 1781524800, 1793505600, 1793511000, 1794700800, 1794744000]


@contextlib.contextmanager
def clock_in(zone):
    """The server's own zone"""
    was = os.environ.get("TZ")
    os.environ["TZ"] = zone
    time.tzset()
    try:
        yield
    finally:
        if was is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = was
        time.tzset()


def profile(r, today, phone):
    """(events, details, entry rows, medications) of one made-up profile"""
    medications = _meds.server()[0]
    events, details = records(r, r.choice([1, 2, 3, 3, 4, 5, 7, 9]))
    with _meds.told(today, phone):
        meds = medications.history({"events": events, "details": details})
        rows = entries(r, meds)
        with opened():
            meds = medications.with_entries(meds, medications.listing(Db(rows), 1))[0]
    return events, details, rows, meds


def amount(r):
    return {"amount": r.choice(NUMBERS), "unit": r.choice(UNITS)}


def line(r, rid, m, unit):
    medications = _meds.server()[0]
    times = sorted(r.choice(TIMES) for _ in range(r.choice([0, 1, 1, 2, 2, 3])))
    steady = r.random() < .8
    amounts = [{"amount": r.choice([1, 2, 0.5]), "unit": unit} if steady else amount(r) for _ in times]
    out = {"id": rid, "med": m["key"], "name": m["name"], "times": times, "amounts": amounts,
           "days": list(WEEK) if r.random() < .7 else sorted(r.sample(WEEK, r.randrange(1, 6)), key=WEEK.index),
           "from": r.choice(FROMS), "until": r.choice(UNTILS), "tz": r.choice(["", *ZONES]),
           "asneeded": not times, "dose": {"amount": r.choice([1, 2, None]), "unit": unit} if not times and r.random() < .7 else None,
           "on": r.random() < .7, "paused": r.random() < .12, "changed": r.choice([None, None, *STAMPS])}
    if r.random() < .5:
        known = medications.as_known(m, r.choice(DAYS))
        if known:
            out["answered"] = known
    if r.random() < .15:
        a, b = sorted(r.sample(DAYS, 2))
        out["resumed"] = [[a, b]]
    return out


def lines(r, meds):
    out = []
    for m in meds:
        unit = r.choice(["tablet", "tablets", "TAB", "ml"])
        for _ in range(r.choice([0, 1, 1, 2, 3])):
            out.append(line(r, len(out) + 1, m, unit))
    return out


def doses(r, meds, n):
    """med_doses rows"""
    out = []
    for rid in range(1, n + 1):
        m = r.choice(meds) if meds else {"key": "examplol", "name": "Examplol"}
        t = f"{r.choice(DAYS)}T{r.choice(TIMES + ['01:00', '10:50', '10:10', '23:59', '00:10'])}"
        body = {"med": m["key"], "name": m["name"], "t": t, "status": r.choice(["taken", "taken", "late", "skipped"]),
                "slot": r.choice([None, None, None, *TIMES]), "amount": r.choice(NUMBERS), "unit": r.choice(UNITS),
                "asneeded": r.random() < .12}
        out.append({"id": rid, "body": body, "created_by": 1, "created_name": "sample", "created": STAMPS[0],
                    "changed_name": None, "changed": None})
    return out


def sent(r, meds, n):
    """A watch summary's dose events"""
    names = [m["name"] for m in meds] + [s["title"] for m in meds for s in m["spans"]] + ["Somethingelse 5 mg"]
    out = []
    for _ in range(n):
        t = f"{r.choice(DAYS)}T{r.choice(TIMES)}:00{r.choice(['Z', '+00:00', '-04:00', '-05:00', '+05:30', ''])}"
        name = r.choice(names)
        first = (name.split() or [""])[0]
        name = r.choice([name, name, name.upper(), first, first + " " + r.choice(_meds.STRENGTHS)])
        out.append([t, name, r.choice(["taken", "taken", "skipped", "snoozed"]),
                    r.choice([None, 1, 2, 0.30000000000000004, True]), r.choice(["tablet", "ml", "count", "", None]),
                    r.choice(["", "Health", None])])
    return out
