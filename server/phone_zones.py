"""(phone mode) A dose logged in another time zone than the phone's present one, read by the moment it was taken.

A schedule's times are the phone's own clock's (phone_meds.py), and a dose keeps the zone it was logged in. After a flight the
two are different clocks. read() gives such a dose the day and time its moment has on the phone's clock, and stand() finds the time
of the schedule here that it counts for: the nearest to the moment it was taken. The 8:00 AM of December 11 in Tokyo is 6:00 PM of
December 10 in New York, and counts for the 8:00 AM of December 10 there, so that of December 11 is still asked for. Today, a
medication's page, the week's counts, whether a dose is logged today and the reminders all ask match(), so a row and its reminder
differ in one place alone: no reminder is brought for a time that had passed when a dose elsewhere was taken (after).

Which time a dose was for there is asked as Today asked it there (med_log.match): one ticked off on a row and one logged from the
medication's page within reach of a time, alike. One that stood on nothing there, or was logged As needed, goes by the rule of a
server's notifications (notify._stands_for): in doubt it's for none here. One a watch or phone sent is read by the phone's clock, as ever.

One logged in the phone's zone, in one with the same clock at that moment, with no zone or with one this phone doesn't know is
read and matched as ever. What's saved is never changed: a phone that's back reads it as before.

An extra dose days ago, over several flights, can move each later one on by a time: a reminder then comes late, never early.
"""
import bisect, collections, re
from datetime import date, datetime, timedelta

from . import med_log, med_reminders, notify

_UTC = re.compile(r"(Etc/)?(UTC|UCT|GMT|GMT[+-]?0|Universal|Zulu|Greenwich)")
MOST = 3000         # doses logged elsewhere that are looked at in one book, the newest
STEPS = 600_000     # a dose held against a time, over all of a book: whatever a file holds, an answer waits no longer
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
    at, nearest = [t for t, _, _ in times], []
    for x, *_ in doses:
        k = bisect.bisect_left(at, x)
        nearest.append(min((abs(t - x) for t in at[max(k - 1, 0):k + 1]), default=0))
    out, order = list(nearest), sorted(range(len(doses)), key=lambda i: doses[i][0])
    for n, i in enumerate(order):
        x, _, _, (name, offset) = doses[i]
        for k in order[n + 1:]:
            if doses[k][0] - x > REACH:
                break
            if doses[k][3][0] == name or doses[k][3][1] == offset:
                out[i], out[k] = max(out[i], HALF, nearest[k]), max(out[k], HALF, nearest[i])
    return out


def _nearest(doses, times, far_):
    """[the place in times each of doses counts for, or None]: one for each, in their order, as many as can be, the least far in all, none
    further than its far_ (_far's) or than REACH from both when it was taken and when it was for. doses: [(when it was taken, when it
    was for, "HH:MM", (its zone's name, its offset))]. Between equally far ones the time of its own label decides, then the earlier."""
    order = sorted(range(len(doses)), key=lambda i: doses[i][:3])
    at, first = [t for t, _, _ in times], times[0][0] if times else 0
    # what's to be least, in one number: how many are for none, how far in all, how many of another label, how late in all
    LATE, OTHER, FAR = 1 << 40, 1 << 60, 1 << 110
    best, came = [0] * (len(times) + 1), []   # best[k]: the least with the first k times alone
    for i in order:
        x, y, slot, _ = doses[i]
        lo, hi = bisect.bisect_left(at, x - far_[i]), bisect.bisect_right(at, x + far_[i])
        new, took, least = [], bytearray(len(best)), best[0] + FAR
        for k, was in enumerate(best):
            if was + FAR < least:
                least = was + FAR
                took[k] = 1   # (for none, with k times)
            if lo < k <= hi:
                t, words, _ = times[k - 1]
                if abs(t - x) <= REACH or abs(t - y) <= REACH:
                    cost = best[k - 1] + (int(abs(t - x)) * OTHER) + (LATE if words[11:] != slot else 0) + int(t - first)
                    if cost < least:
                        least = cost
                        took[k] = 2
            new.append(least)
        came.append(took)
        best = new
    out, k = [None] * len(doses), len(times)
    for i, took in zip(reversed(order), reversed(came)):
        while k and not took[k]:
            k -= 1
        if took[k] == 2:
            k -= 1
            out[i] = k
    return out


def _twice(doses, zone):
    """Those a watch or phone sent as near to one typed in elsewhere as notify.DOSE_TWICE: each may be the same dose."""
    whens, out = sorted(t for d in doses if "moment" in d for t in (d["moment"], d.get("at"), d.get("changed")) if t is not None), []
    for d in doses:
        if "app" in d and whens:
            x = _moment(d["t"], zone)
            if bisect.bisect_left(whens, x - notify.DOSE_TWICE) < bisect.bisect_right(whens, x + notify.DOSE_TWICE):
                out.append(d)
    return out


def _stood(far, lines, gives):
    """[(a dose, the time it stood on where it was logged as "YYYY-MM-DDTHH:MM", or None)] of doses of one clock, as Today had them there:
    med_log.match, those with a time of the schedule first. One whose own is none of its day's there is matched as one without."""
    days = sorted({date.fromisoformat(d["was"][:10]) + timedelta(days=n) for d in far for n in (-1, 0, 1)})
    sched = [(f"{day.isoformat()}T{hm}", None) for day in days for hm, _ in gives(lines, day)]
    known, asked = {at for at, _ in sched}, []
    for d in far:
        slot = d.get("slot") if f"{d['was'][:10]}T{d.get('slot')}" in known else None
        asked.append({"t": d["was"], "slot": slot, "status": d["status"], "asneeded": d.get("asneeded"), "of": d})
    got, other = med_log.match(sched, asked)
    return [(d["of"], at) for (at, _), d in zip(sched, got) if d] + [(d["of"], None) for d in other]


def _clock(d):
    """(its zone's name, how far its clock is from UTC) of a dose of another clock."""
    return d["tz"], int((datetime.fromisoformat(d["was"]) - datetime(1970, 1, 1)).total_seconds() - d["moment"])


class _Placed:
    """One medication's doses while stand() works out what they count for."""
    def __init__(self, doses, far, lines, gives, today, zone):
        lo, hi = ((today + timedelta(days=n)).isoformat() for n in (-BACK, ON))
        near_ = [d for d in doses if lo <= d["t"][:10] <= hi]
        twice = {id(d) for d in _twice(near_, zone)}
        self.zone, self.timed, self.loose, clocks = zone, [], [], collections.defaultdict(list)
        self.times = _times(lines, gives, today, zone)
        for d in far:
            said = [t for t in (d.get("at"), d.get("changed")) if t is not None]
            if not (said and d["moment"] > max(said) + notify.DOSE_AHEAD):
                clocks[_clock(d)[1]].append(d)
        for offset, some in clocks.items():
            for d, at in _stood(some, lines, gives):
                if at is None:
                    self.loose.append(d)
                else:
                    due = (datetime.fromisoformat(at) - datetime(1970, 1, 1)).total_seconds() - offset
                    self.timed.append((d, (due if d["status"] == "skipped" else d["moment"], due, at[11:], _clock(d))))
        self.near = [d for d in near_ if "moment" not in d and id(d) not in twice]

    def place(self, of):
        """Notes what each counts for; of: the ids of those there's time for."""
        real = [(at, None) for _, at, given in self.times if given]
        got, _ = med_log.match(real, self.near)
        taken, free = collections.Counter(at for (at, _), d in zip(real, got) if d), []
        for t in self.times:
            if t[2] and taken[t[1]]:
                taken[t[1]] -= 1
            else:
                free.append(t)
        timed = [x for x in self.timed if id(x[0]) in of]
        whens = [x for _, x in timed]
        for (d, _), j in zip(timed, _nearest(whens, free, _far(whens, self.times))):
            if j is not None:
                if free[j][2]:
                    d["stands"] = free[j][1]
                free[j] = None
        loose = [d for d in self.loose if id(d) in of]
        if loose:
            left = collections.Counter(t[:2] for t in free if t and t[2])
            every = [(t, at[11:], date.fromisoformat(at[:10]), self.zone, "") for t, at, given in self.times if given]
            for d in sorted(loose, key=lambda d: d["moment"]):
                found = notify._stands_for({**d, "slot": None}, d["moment"], None, every)
                if t := next((t for t in left if t[0] == found and left[t]), None):
                    d["stands"] = t[1]
                    left[t] -= 1


def stand(of, gives, today, zone):
    """Notes on each dose of another clock what it counts for here, as its "stands": "YYYY-MM-DDTHH:MM", or None. of: [(all of one
    medication's doses, read by read(), its schedule's lines, what tells gives whose they are)]; gives(which, lines, day): the times
    those give on a day (med_log.scheduled); today: a date.

    The phone's own have their times first (med_log.match). Then one that stood on a time where it was logged (_stood) has the nearest to
    the moment it was taken, a skipped one to the time it was for (_nearest). One that stood on none there goes by the rule of a server's
    notifications, and one timed after it was logged (notify.DOSE_AHEAD) is for none. The newest have theirs first: past MOST and STEPS,
    more than anyone logs in these days, a dose is for none."""
    lo, hi = ((today + timedelta(days=n)).isoformat() for n in (-BACK, ON))
    far = []
    for n, (doses, *_) in enumerate(of):
        for d in doses:
            if "moment" in d:
                d["stands"] = None
                if lo <= d["t"][:10] <= hi:
                    far.append((d["moment"], n, d))
    if not far:
        return
    far.sort(key=lambda x: x[0], reverse=True)
    mine = collections.defaultdict(list)
    for _, n, d in far[:MOST]:
        mine[n].append(d)
    placed = {n: _Placed(of[n][0], some, of[n][1], lambda lines, day, which=of[n][2]: gives(which, lines, day), today, zone) for n, some in mine.items()}
    steps, chosen = 0, set()
    for _, n, d in far[:MOST]:
        steps += len(placed[n].times) + 1
        if steps > STEPS:
            break
        chosen.add(id(d))
    for x in placed.values():
        x.place(chosen)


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
    free = collections.defaultdict(list)
    for i, (at, _) in enumerate(sched):
        if got[i] is None:
            free[at].append(i)
    for d in sorted(far, key=lambda d: d["moment"]):
        if some := free.get(d.get("stands")):
            got[some.pop(0)] = d
        else:
            other.append(d)
    far = {id(d) for d in far}
    return got, sorted([*other, *(d for d in twice if id(d) not in far)], key=lambda d: d["t"])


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
