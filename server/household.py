"""Household (#1669): today across every profile a person is on, in one answer (GET /api/household,
routes_household.py). For each profile the account is a member of, and only those (main._profiles_for, read in the
same request; an admin's answer is their own memberships' too): today's scheduled medication doses with the dose logged
for each (typed, and the phone's), the As needed medications, the next few appointments, the follow-ups not done whose
date has passed or is within FOLLOWUP_DAYS, and the account's role there. It reads only what each profile holds.

The doses are worked out as the profile's own Today works them out on the page, so the two agree:
  - which medications: meds.js:325 mrStarted (current, its latest span started by today);
  - the doses a schedule gives on a day: meds.js:363-369 mrDoses (= med_log.scheduled: paused lines, gaps between the
    times it was taken, its start and stop);
  - its As needed line: meds.js:371 mrAsNeeded;
  - each scheduled dose with the dose logged for it: medlog.js:97-104 doseMatchDays (the day before and after matched
    together, #1581, = med_log.match), the phone's doses (medlog.js:20-29) among them.
A schedule line's times are wall-clock times of its own (med_reminders): "08:00" is listed as 08:00 whatever the zone.

It says what a schedule gives and what was logged; it never says a dose should be taken, or that one was missed.
Each profile's inputs are kept in memory (digest), never written, and nothing of them goes to a log line.
"""
from datetime import date, timedelta

from . import med_log

MOST_DOSES = 20        # a profile's scheduled doses listed; the rest counted (doses_more)
HOUSEHOLD_MOST = 30    # profiles in one answer; the rest counted (more)
FOLLOWUP_DAYS = 14     # follow-ups dated up to this many days ahead (and every one whose date has passed)
APPOINTMENTS = 3       # the next appointments of each profile
DOSE_DAYS = 3          # typed doses kept in a digest: the server's day and this many either side (the phone's: one more)


def started(m, day):
    """meds.js:325 mrStarted: a current medication (its latest span open) one of whose spans has started by day
    ("YYYY-MM-DD") and hasn't ended before it."""
    spans = m.get("spans") or []
    if not spans or not spans[-1].get("open"):
        return False
    return any(not (s.get("from") and s["from"] > day) and (s.get("open") or not (s.get("to") and s["to"] < day)) for s in spans)


def _off(m, iso):
    return any(a <= iso <= b for a, b in m.get("gaps") or ())


def _as_needed(m, mine, iso):
    """meds.js:371 mrAsNeeded: its unpaused As needed line running on the day, or None."""
    if _off(m, iso) or (m.get("start") and m["start"] > iso):
        return None
    from . import med_reminders
    for r in mine:
        if r.get("asneeded") and r.get("from") and r["from"] <= iso:
            last, _ = med_reminders.ends(r, m)
            if not (last and last < iso):
                return r
    return None


def _logged(d):
    if d is None:
        return None
    out = {"id": d.get("id"), "status": d.get("status"), "t": d.get("t")}
    if "app" in d:
        out["app"] = d["app"]
    return out


def today_doses(meds, lines, doses, day):
    """([scheduled dose of day], [As needed medication]) for a profile. meds: {key: {"name", "spans", "start", "stop",
    "gaps"}} (the medications the page lists: one hidden, or whose import was undone, isn't there and gives none);
    lines: med_reminders.listing's; doses: typed and the phone's, {"id" (None for the phone's), "med", "t", "status",
    "slot", "asneeded", "app"?}; day: the caller's date. Each dose {"med", "name", "at", "amount", "unit", "logged":
    {"id", "status", "t", "app"?} | None}, by time then name; each As needed {"med", "name", "amount", "unit"}, by
    name."""
    iso = day.isoformat()
    around = [day - timedelta(days=1), day, day + timedelta(days=1)]
    near = {d.isoformat() for d in around}
    got, need = [], []
    for key, m in meds.items():
        mine = [r for r in lines if r.get("med") == key and not r.get("paused")]
        if not mine or not started(m, iso):
            continue
        sched = []
        for d in around:
            di = d.isoformat()
            sched += [(f"{di}T{at}", a) for at, a in med_log.scheduled(mine, d, m.get("stop"), m.get("gaps") or (), m.get("start"))]
        if sched:
            theirs = [x for x in doses if x.get("med") == key and str(x.get("t") or "")[:10] in near]
            matched, _ = med_log.match(sched, theirs)
            for (at, a), x in zip(sched, matched):
                if at[:10] == iso:
                    a = a or {}
                    got.append({"med": key, "name": m.get("name") or "", "at": at[11:16], "amount": a.get("amount"),
                                "unit": a.get("unit") or "", "logged": _logged(x)})
        r = _as_needed(m, mine, iso)
        if r is not None:
            usual = r.get("dose") if isinstance(r.get("dose"), dict) else {}
            need.append({"med": key, "name": m.get("name") or "", "amount": usual.get("amount"), "unit": usual.get("unit") or ""})
    got.sort(key=lambda d: (d["at"], d["name"].lower(), d["med"]))
    need.sort(key=lambda d: (d["name"].lower(), d["med"]))
    return got, need
