"""(phone mode) A dose logged in another time zone than the phone's present one, read by the moment it was taken.

A schedule's times are the phone's own clock's (phone_meds.py), and a dose keeps the zone it was logged in. After a flight the
two are different clocks. read() gives such a dose the day and time its moment has on the phone's clock, and stand() finds the time
of the schedule here that it counts for: the nearest to the moment it was taken. The 8:00 AM of December 11 in Tokyo is 6:00 PM of
December 10 in New York, and counts for the 8:00 AM of December 10 there, so that of December 11 is still asked for. Today, a
medication's page, the week's counts, whether a dose is logged today and the reminders all ask match(), so a row and its reminder
differ in one place alone: no reminder is brought for a time that had passed when a dose elsewhere was taken (after).

One logged in the phone's zone, in one with the same clock at that moment, with no zone or with one this phone doesn't know is
read and matched as ever (med_log.match). One logged elsewhere for no time of the schedule goes by the rule of a server's
notifications (notify._stands_for): in doubt it's for none. What's saved is never changed: a phone that's back reads it as before.
"""
import collections, re
from datetime import date, datetime, timedelta

from . import med_log, med_reminders, notify

_UTC = re.compile(r"(Etc/)?(UTC|UCT|GMT|GMT[+-]?0|Universal|Zulu|Greenwich)")
HOUR = 3600
REACH = 26 * HOUR   # the furthest two clocks are apart: no time of the schedule is another's by more
HALF = 12 * HOUR
BACK, ON = 10, 3    # the days before today and after it whose times are looked at: the week, and what is a day beside it


def place(name):
    """dates.js zonePlace: a time zone in words, by its place."""
    if not name or _UTC.fullmatch(name):
        return "UTC"
    if "/" not in name or name.startswith("Etc/"):
        return name.replace("_", " ")
    return name.split("/")[-1].replace("_", " ") + " time"


def _wall(x, zone):
    return datetime.fromtimestamp(x, zone).replace(tzinfo=None)


def _moment(t, zone):
    return notify._at(date.fromisoformat(t[:10]), t[11:16], zone)


def _elsewhere(d, zone):
    """(the moment of a typed dose, its zone) where that zone's clock and the phone's (zone) differ then, else None."""
    z = med_reminders._zone(d.get("tz"))
    if z is None:
        return None
    try:
        x = _moment(d["t"], z)
        return (x, z) if _wall(x, z) != _wall(x, zone) else None
    except (ValueError, TypeError, OverflowError, OSError):   # no such time, or the first or last day there is
        return None


def read(typed, zone, name=""):
    """The doses typed in (med_log.listing's) as the phone in zone (None: this machine's; name: what it's called, where that's known)
    reads them: one of another clock with its "t" on the phone's, "was" (its own "t"), "moment" and "there", its time where it was logged, in words.
    The rest are the same."""
    out = []
    for d in typed:
        if d.get("tz") and d["tz"] != name and (at := _elsewhere(d, zone)):
            h = int(d["t"][11:13])
            d = {**d, "t": f"{_wall(at[0], zone):%Y-%m-%dT%H:%M}", "was": d["t"], "moment": at[0],
                 "there": f" ({h % 12 or 12}:{d['t'][14:16]}\u00a0{'AM' if h < 12 else 'PM'} {place(d['tz'])})"}
        out.append(d)
    return out


def _due(d, zone):
    """The moment a dose of another clock was for, by that clock."""
    return _moment(f"{d['was'][:10]}T{d['slot']}", zone)


def _times(lines, gives, today, zone):
    """[(moment, "YYYY-MM-DDTHH:MM", whether the schedule gives it)] of the days around today, in order. On a day beside its first or
    last, or beside a break in it, that has none: those the lines would give if they went on, so a dose taken before its first or
    after its last time counts for that and silences none that's nearer to no dose."""
    days = [today + timedelta(days=n) for n in range(-BACK, ON + 1)]
    out, on = [], {d: gives(lines, d) for d in days}
    for d in days:
        if on[d]:
            out += [(_moment(f"{d.isoformat()}T{hm}", zone), f"{d.isoformat()}T{hm}", True) for hm, _ in on[d]]
            continue
        for n in (-1, 1, -2, 2):
            if near := [r for r in lines if gives([r], d + timedelta(days=n))]:
                k = med_reminders.DAYS[d.weekday()]
                out += [(_moment(f"{d.isoformat()}T{hm}", zone), f"{d.isoformat()}T{hm}", False) for r in near if k in (r.get("days") or ()) for hm in r.get("times") or []]
                break
    return sorted(out)


def _far(doses, times):
    """[how far each dose may be from the time it counts for]. The nearest there is, taken or not. Where that's taken by another of one
    clock there, the second goes to the next (8:00 and 9:00, both taken before a flight): as far as HALF, which is as far as one clock can
    be from another's same time of day, or as that other's nearest is. So a daily one never silences the morning after next.
    doses, times: _nearest's, all of the times."""
    nearest = [min((abs(t - x) for t, _, _ in times), default=0) for x, *_ in doses]
    return [max([n, *(max(HALF, m) for k, (z, _, _, there) in enumerate(doses) if k != i and there == zone and abs(x - z) <= REACH for m in (nearest[k],))])
            for i, ((x, _, _, zone), n) in enumerate(zip(doses, nearest))]


def _nearest(doses, times, far_):
    """[the place in times each of doses counts for, or None]: one for each, in their order, as many as can be, the least far in all, none
    further than its far_ (_far's) or than REACH from both when it was taken and when it was for. doses: [(when it was taken, when it
    was for, "HH:MM", its zone)]. Between equally far ones the time of its own label decides, then the earlier."""
    doses, best = sorted((d, i) for i, d in enumerate(doses)), {-1: ((0, 0, 0, 0), ())}   # the last place used: (the cost, the places)
    for (x, y, slot, _), i in doses:
        new = {}
        here = [j for j, (t, _, _) in enumerate(times) if abs(t - x) <= far_[i] and min(abs(t - x), abs(t - y)) <= REACH]
        for last, ((none, far, other, early), places) in best.items():
            for j in (None, *(j for j in here if j > last)):
                cost = (none + 1, far, other, early) if j is None else (none, far + abs(times[j][0] - x), other + (times[j][1][11:] != slot), early + times[j][0])
                at = last if j is None else j
                if at not in new or cost < new[at][0]:
                    new[at] = cost, (*places, j)
        low = {}   # (one no better than another whose last place is earlier leads nowhere)
        for at in sorted(new):
            if not low or new[at][0] < min(c for c, _ in low.values()):
                low[at] = new[at]
        best = low
    out = [None] * len(doses)
    for (_, i), j in zip(doses, min(best.values(), key=lambda v: v[0])[1]):
        out[i] = j
    return out


def _twice(doses, zone):
    """Those a watch or phone sent as near to one typed in elsewhere as notify.DOSE_TWICE: each may be the same dose."""
    whens = [t for d in doses if "moment" in d for t in (d["moment"], d.get("at"), d.get("changed")) if t is not None]
    return [d for d in doses if whens and "app" in d and any(abs(_moment(d["t"], zone) - t) <= notify.DOSE_TWICE for t in whens)]


def stand(doses, lines, gives, today, zone):
    """Notes on each dose of another clock what it counts for here, as its "stands": "YYYY-MM-DDTHH:MM", or None. doses: all of one
    medication, read by read(); lines: its schedule's; gives(lines, day): the times those give on a day (med_log.scheduled); today: a date.

    The phone's own have their times first (med_log.match). Then one logged for a time of the schedule has the nearest to the moment
    it was taken, a skipped one to the time it was for (_nearest). As many count for one time there as the schedule has at it; any more are
    for none, as is one timed after it was logged (notify.DOSE_AHEAD). Then the rest, by the rule of a server's notifications."""
    lo, hi = (today + timedelta(days=n) for n in (-BACK, ON))
    far = []
    for d in doses:
        if "moment" in d:
            d["stands"] = None
            if lo.isoformat() <= d["t"][:10] <= hi.isoformat():
                far.append(d)
    if not far:
        return
    times, twice = _times(lines, gives, today, zone), {id(d) for d in _twice(doses, zone)}
    real = [(at, None) for _, at, given in times if given]
    got, _ = med_log.match(real, [d for d in doses if "moment" not in d and id(d) not in twice and lo.isoformat() <= d["t"][:10] <= hi.isoformat()])
    taken = collections.Counter(at for (at, _), d in zip(real, got) if d)
    free = []
    for t in times:
        if t[2] and taken[t[1]]:
            taken[t[1]] -= 1
        else:
            free.append(t)
    held, there_, timed = collections.Counter(), {}, []
    for d in sorted(far, key=lambda d: d["moment"]):
        if not d.get("slot") or d.get("asneeded"):
            continue
        said = [t for t in (d.get("at"), d.get("changed")) if t is not None]
        day, due = d["was"][:10], _due(d, med_reminders._zone(d["tz"]))
        if day not in there_:
            there_[day] = collections.Counter(hm for hm, _ in gives(lines, date.fromisoformat(day)))
        held[due] += 1
        if held[due] > max(1, there_[day][d["slot"]]) or said and d["moment"] > max(said) + notify.DOSE_AHEAD:
            continue
        timed.append((d, (due if d["status"] == "skipped" else d["moment"], due, d["slot"], d["tz"])))
    whens = [x for _, x in timed]
    for (d, _), j in zip(timed, _nearest(whens, free, _far(whens, times))):
        if j is not None:
            if free[j][2]:
                d["stands"] = free[j][1]
            free[j] = None
    free, every = [t for t in free if t], [(t, at[11:], date.fromisoformat(at[:10]), zone, "") for t, at, given in times if given]
    for d in far:
        if not d.get("slot") and (found := notify._stands_for(d, d["moment"], med_reminders._zone(d["tz"]), every)) is not None:
            if t := next((t for t in free if t[0] == found and t[2]), None):
                d["stands"] = t[1]
                free.remove(t)


def match(sched, doses, zone):
    """med_log.match for doses read by read() and stand(): ([the dose or None for each of sched], [the others]). Those of the phone's
    own clock are matched as ever, and first; then each of another has the time it counts for. One a watch or phone sent that may
    be the same as such a dose stands for no other time (_twice)."""
    far = [d for d in doses if "moment" in d]
    if not far:
        return med_log.match(sched, doses)
    twice = _twice(doses, zone)
    aside = {id(d) for d in (*far, *twice)}
    got, other = med_log.match(sched, [d for d in doses if id(d) not in aside])
    for d in sorted(far, key=lambda d: d["moment"]):
        i = next((i for i, (at, _) in enumerate(sched) if got[i] is None and at == d.get("stands")), None)
        if i is None:
            other.append(d)
        else:
            got[i] = d
    return got, sorted([*other, *twice], key=lambda d: d["t"])


def after(doses, at, zone):
    """The first dose taken elsewhere, of doses, once the time at ("YYYY-MM-DDTHH:MM") had passed here, that counts for another time; None with
    none. An open row of that time is asked for no more: with 8:00 AM and 2:00 PM, the 8:00 of New York is taken at 1:00 PM in London and
    counts for 2:00 PM, and a reminder of London's 8:00 would bring the second right after the first. It's the one place where a row
    and its reminder differ: the row stays open and says that dose (phone_meds._before), and nothing counts as taken."""
    then = _moment(at, zone)
    return min((d for d in doses if d.get("stands") not in (None, at) and d["status"] != "skipped" and d["moment"] > then), key=lambda d: d["moment"], default=None)


def near(d, days):
    """Whether a dose was taken on one of days ("YYYY-MM-DD"), or counts for a time of one."""
    return d["t"][:10] in days or (d.get("stands") or "")[:10] in days


def there(dose, now, zone):
    """The phone's wall clock now (YYYY-MM-DDTHH:MM, in zone) on the clock an export's dose was logged by: what the dose's time is
    held against (med_log.ahead, beside)."""
    if not (at := _elsewhere(dose, zone)):
        return now
    y = datetime.fromisoformat(now).replace(tzinfo=zone, fold=1)   # (an hour that comes twice: the later, so none that was taken is left out)
    return f"{_wall(y.timestamp(), at[1]):%Y-%m-%dT%H:%M}"
