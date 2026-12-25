"""(phone mode) A dose logged in another time zone than the phone's present one, read by the moment it was taken.

A schedule's times are the phone's own clock's (phone_meds.py), and a dose keeps the zone it was logged in. After a flight the
two are different clocks. read() gives such a dose the day and time its moment has on the phone's clock, and stand() finds the time
of the schedule here that it counts for: the nearest to the moment it was taken. The 8:00 AM of December 11 in Tokyo is 6:00 PM of
December 10 in New York, and counts for the 8:00 AM of December 10 there, so that of December 11 is still asked for. Today, a
medication's page, the week's counts, whether a dose is logged today and the reminders all ask match(), so a row and its reminder
differ in one place alone: no reminder is brought for a time that had passed when a dose elsewhere was taken (Elsewhere.after).

What a dose was for there is a fact of the moment it was logged, and no later change of the schedule moves it (_Schedule.stood). One
ticked off on a row was for that time of its own day, whichever days the line that has it runs on now; once no line has it, the line
removed, it's for none, as it is at home. One logged from the medication's page was for the time Today asked it for there
(med_log.match). One that stood on nothing there, or was logged As needed, goes by the rule of a server's notifications
(notify._stands_for): in doubt it's for none here. One a watch or phone sent is read by the phone's clock, as ever.

What it counts for here is worked out each time from the schedule as it is, so nothing is kept that could be out of date. A line that was
paused, or whose days were moved, since the dose was logged still has its place (_Schedule.times), and so has one just begun, added or
changed on the evening before its first day: the dose isn't pushed on to another time, which nobody took. And a line changed, added or
resumed counts from the day on which no dose is asked for twice by it (counted, added, resumed; unopened, where the app itself changed it):
one changed from the day after the one a dose here counts for, one added beside a line that goes on at once, but neither before half
the time between two is over.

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
BACK, ON = 10, 3    # the days before today and after it whose doses are looked at: the week, and what is a day beside it
MORE = 2            # and further whose times are, so the first and the last of those doses have their nearest there
DAY, WEEK = 86400, 7 * 86400
A_WEEKS = 4 * DAY   # one taken once a week isn't asked for again sooner after a dose; any other, than half the time between two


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


def persons(d):
    """Whether the phone's person logged the dose, not a file, an app or someone else."""
    from . import phone
    return not d.get("filed") and d.get("by") == phone.PERSON


def gives(m, lines, day):
    """What those of medication m's lines give on the day (med_log.scheduled)."""
    return med_log.scheduled(lines, day, m.get("stop"), m["gaps"], m.get("start"), m.get("ended"), m.get("ended_by"))


NOW = float("inf")   # until when a time the schedule still gives was given


def _far(doses, times):
    """[how far each dose may be from the time it counts for]. The nearest there is, taken or not. Where that's taken by another of one
    clock there, the second goes to the next (8:00 and 9:00, both taken before a flight): as far as HALF, which is as far as one clock can
    be from another's same time of day, or as that other's nearest is. So a daily one never silences the morning after next.
    doses: _nearest's; times: [(until when it was given, when it is)], a paused line's too, for a dose logged before the pause, so that moves none."""
    at, nearest, more = [], [0] * len(doses), sorted(times)
    for i in sorted(range(len(doses)), key=lambda i: -(NOW if doses[i][4] is None else doses[i][4])):
        x = doses[i][0]
        while more and more[-1][0] >= (NOW if doses[i][4] is None else doses[i][4]):
            bisect.insort(at, more.pop()[1])
        k = bisect.bisect_left(at, x)
        nearest[i] = min((abs(t - x) for t in at[max(k - 1, 0):k + 1]), default=0)
    out, order = list(nearest), sorted(range(len(doses)), key=lambda i: doses[i][0])
    for n, i in enumerate(order):
        x, _, _, (name, offset), _ = doses[i]
        for k in order[n + 1:]:
            if doses[k][0] - x > REACH:
                break
            if doses[k][3][0] == name or doses[k][3][1] == offset:
                out[i], out[k] = max(out[i], HALF, nearest[k]), max(out[k], HALF, nearest[i])
    return out


def _nearest(doses, times, far_, near_):
    """[the place in times each of doses counts for, or None]: one for each, in their order, as many as can be, the least far in all (in
    squares: two a few hours off come before one at its time and the other far from its), none further than its far_ (_far's) or than REACH
    from both when it was taken and when it was for. doses: [(when it was taken, when it was for, "HH:MM", (its zone's name, its offset), when it
    was logged)]; times: _Schedule.times'; near_: how far each dose is from the nearest the schedule gives. Between equally far ones the time of
    the dose's own label comes first, then one the schedule gives before a place it had, then the earlier."""
    order = sorted(range(len(doses)), key=lambda i: doses[i][:3])
    at, first = [t for t, *_ in times], times[0][0] if times else 0
    # what's to be least, in one number: how many are for none, how far in all, how many of another label, how many for a place, how late in all
    PLACE, LATE, OTHER, FAR = 1 << 40, 1 << 52, 1 << 64, 1 << 120
    best, came = [0] * (len(times) + 1), []   # best[k]: the least with the first k times alone
    for i in order:
        x, y, slot, clock, logged = doses[i]
        lo, hi = bisect.bisect_left(at, x - far_[i]), bisect.bisect_right(at, x + far_[i])
        new, took, least = [], bytearray(len(best)), best[0] + FAR
        for k, was in enumerate(best):
            if was + FAR < least:
                least = was + FAR
                took[k] = 1   # (for none, with k times)
            if lo < k <= hi:
                t, words, given, whose = times[k - 1]
                if (abs(t - x) <= REACH or abs(t - y) <= REACH) and (whose is ANY or whose[0] and words[11:] == slot or logged is not None and whose[1] <= logged <= whose[2]
                                                                     or (y + clock[1]) // DAY <= whose[3]
                                                                     or whose[4] and near_[i] > whose[5] and (y + clock[1]) // DAY >= whose[4] and (logged is None or logged >= whose[1])):
                    cost = best[k - 1] + int(abs(t - x)) ** 2 * OTHER + (0 if given else PLACE) + (0 if words[11:] == slot else LATE) + int(t - first)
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


def _clock(d):
    """(its zone's name, how far its clock is from UTC) of a dose of another clock."""
    return d["tz"], int((datetime.fromisoformat(d["was"]) - datetime(1970, 1, 1)).total_seconds() - d["moment"])


def _late(d):
    """Whether a dose is timed after it was logged, as only a file can say (notify.DOSE_AHEAD)."""
    said = [t for t in (d.get("at"), d.get("changed")) if t is not None]
    return bool(said) and d["moment"] > max(said) + notify.DOSE_AHEAD


ANY = object()   # whose a time the schedule gives is: any dose's


class _Schedule:
    """One medication's lines, paused ones too, as stand() asks them. gives(lines, day): the times those give on a day."""
    def __init__(self, lines, gives):
        self.lines = [r for r in lines if r.get("times") and not r.get("asneeded")]
        self.gives, self._runs, self._stood, self._later, self._same = gives, {}, {}, {}, {}
        self._week = {x for r in self.lines for x in _week(r)}
        # of a line that a change left its days before as a line of their own: when that was, and the last of them (0 and "": not so); and which are such days
        mine = [[x for x in self.lines if x is not r and (x.get("at"), x.get("by")) == (r.get("at"), r.get("by"))] for r in self.lines]
        self.made = [max((x.get("changed") or 0 for x in some if x.get("until") and x["until"] < r["from"]), default=0) for r, some in zip(self.lines, mine)]
        self.past = [max((x["until"] for x in some if x.get("until") and x["until"] < r["from"]), default="") for r, some in zip(self.lines, mine)]
        self.over = [bool(r.get("until")) and any(x["from"] > r["until"] for x in some) for r, some in zip(self.lines, mine)]
        self._as = [{**r, "times": ["00:00"], "amounts": [], "days": med_reminders.DAYS, "paused": False} for r in self.lines]

    def runs(self, i, day):
        """Whether line i has the day, whatever weekday that is, and paused or not."""
        if (i, day) not in self._runs:
            self._runs[i, day] = bool(self.gives([self._as[i]], day))
        return self._runs[i, day]

    def days(self, day, n):
        try:
            return day + timedelta(days=n)
        except OverflowError:   # (the first or the last there is)
            return day

    def times(self, today, zone):
        """({"YYYY-MM-DDTHH:MM": how often the schedule gives it}, {(the same, whose): how often it's a place alone}, {each the schedule gives, or
        gave until a line was paused: until when}) of the days around today.

        A place takes a dose, and then it counts for no time here. It's where a line would have a time if it went on, so that a dose
        taken before a line's first day or after its last silences none that's nearer to no dose. Whose it is, in _nearest's words: (whether one's
        that was for that very time, where no line gives that now; two moments, any one's logged between them; a last day or 0, any one's of a day
        there up to it; a first day or 0, and how far at least: any one's of a day there from it on, logged since the first of the moments,
        that's further from each time the schedule gives).
        Before a line's first day: the first and the last of these. The days before a change were kept as a line of their own, with other times:
        the first isn't so on those, and the last alone for one logged since the change. While it's paused: one's for that very time, and any
        one's logged before it was, so a pause moves none. After its last day: any one's of a day up to that, and one's logged after the line was
        set and before it was last changed, as it still had the time then; the days before a change have none after them, as the line goes on,
        and nor have days it was turned off on beside another (med_reminders.off)."""
        days = [self.days(today, n) for n in range(-BACK - MORE, ON + MORE + 1)]
        real, places, some, until = collections.Counter(), collections.Counter(), [], {}
        ran = [{i for i in range(len(self.lines)) if self.runs(i, d)} for d in days]
        # each line's day that is the nearest to each of days
        near_ = [[min(mine, key=lambda k: abs(k - n)) for n in range(len(days))] if (mine := [n for n in range(len(days)) if i in ran[n]]) else [] for i in range(len(self.lines))]
        number = lambda n: (days[n] - date(1970, 1, 1)).days   # noqa: E731
        for i, r in enumerate(self.lines):
            for n, d in enumerate(days):
                if med_reminders.DAYS[d.weekday()] not in (r.get("days") or ()):
                    continue
                at, had = [f"{d.isoformat()}T{hm}" for hm in r["times"]], r.get("changed") or 0
                if i in ran[n] and not r.get("paused"):
                    real.update(at)
                elif i in ran[n]:
                    until.update((t, max(had, until.get(t, 0))) for t in at)
                    some.append((at, (True, 0, had, 0, 0, 0)))
                elif near_[i] and n < near_[i][n]:
                    off, first = med_reminders.off(r, d.isoformat()), near_[i][n]
                    lo = max(r.get("at") or 0, had) if off and _shut_on(r, d.isoformat()) else self.made[i]
                    some.append((at, (not off and d.isoformat() > self.past[i], lo, 0, 0, number(first), _gap([self.lines[j] for j in ran[first]]) / 2)))
                elif near_[i] and not self.over[i] and not (ran[n] and med_reminders.off(r, d.isoformat())):
                    some.append((at, (False, r.get("at") or 0, had, number(near_[i][n]), 0, 0)))
        places.update((t, (whose[0] and t not in real, *whose[1:])) for at, whose in some for t in at)
        return real, places, {**until, **dict.fromkeys(real, NOW)}

    def _had(self, day, since):
        """{"HH:MM": how often} a day there had it: by the lines that run on it and aren't paused; by those changed or paused since, whichever
        their days are now, but those that got their times since; and by those set since that run within a day of it (since: _since's). The day
        there can be ahead of the one a line was changed on here, so of two that took turns both count, but once."""
        if (day, id(since)) not in self._stood:
            out = collections.Counter()
            for n in (-1, 0, 1):
                out |= collections.Counter(hm for i, r in enumerate(self.lines) if med_reminders.DAYS[day.weekday()] in (r.get("days") or ()) and since.get(i, 0) is not None
                                           and (since.get(i) or (i in since or n == 0 and not r.get("paused")) and self.runs(i, self.days(day, n))) for hm in r["times"])
            self._stood[day, id(since)] = out
        return self._stood[day, id(since)]

    def stood(self, far):
        """[(a dose, the time it was for where it was logged as "YYYY-MM-DDTHH:MM", None for none there, or False for one of a line
        that's gone)] of doses of one clock: first those with a time, then the page's by the lines as they were when each was logged."""
        out, took, page = [], collections.Counter(), {}
        for d in far:
            day, slot = date.fromisoformat(d["was"][:10]), d.get("slot")
            if slot and (day.weekday(), slot) in self._week:   # (whichever days the line has now)
                at = f"{day.isoformat()}T{slot}"
                free = took[at] < max(self._had(day, self._since(d))[slot], 1)
                took[at] += free
                out.append((d, at if free else False))
            elif slot and not d.get("filed"):
                out.append((d, False))
            else:   # logged from the page; or in a file, for a time no line has
                since = self._since(d)
                page.setdefault(id(since), (since, []))[1].append(d)
        for since, some in sorted(page.values(), key=lambda x: x[1][0].get("at") or 0):
            every = []
            for day in sorted({self.days(date.fromisoformat(d["was"][:10]), n) for d in some for n in (-1, 0, 1)}):
                for hm, n in sorted(self._had(day, since).items()):
                    every += [(at := f"{day.isoformat()}T{hm}", None)] * min(n - took[at], len(some))
            got, other = med_log.match(every, [{"t": d["was"], "status": d["status"], "asneeded": d.get("asneeded"), "of": d} for d in some])
            for (at, _), d in zip(every, got):
                if d:
                    took[at] += 1
                    out.append((d["of"], at))
            out += [(d["of"], None) for d in other]
        return out

    def _since(self, d):
        """{each line (its place) set or changed, or paused, since the dose was logged: whether it was there already, or None where a change since
        gave it its times, and those it had are a line of their own}; the same one for the same."""
        if (at := d.get("at")) not in self._later:
            found = {}
            for i, r in enumerate(self.lines if at is not None else ()):
                set_, changed = r.get("at") or 0, r.get("changed") or 0
                if self.made[i] > at:
                    found[i] = None
                elif changed >= at or set_ > at:
                    found[i] = set_ <= at and changed > set_
            self._later[at] = self._same.setdefault(tuple(found.items()), found)
        return self._later[at]


class _Placed:
    """One medication's doses while stand() works out what they count for."""
    def __init__(self, doses, far, lines, gives, today, zone):
        lo, hi = ((today + timedelta(days=n)).isoformat() for n in (-BACK - MORE, ON + MORE))
        near_ = [d for d in doses if lo <= d["t"][:10] <= hi]
        twice = {id(d) for d in _twice(near_, zone)}
        self.zone, self.timed, self.loose, clocks, sch = zone, [], [], collections.defaultdict(list), _Schedule(lines, gives)
        for d in far:
            if not _late(d):
                clocks[_clock(d)[1]].append(d)
        for offset, some in clocks.items():
            for d, at in sch.stood(some):
                if at:
                    due = (datetime.fromisoformat(at) - datetime(1970, 1, 1)).total_seconds() - offset
                    self.timed.append((d, (due if d["status"] == "skipped" else d["moment"], due, at[11:], _clock(d), d.get("at"))))
                elif at is None:
                    self.loose.append(d)
        near = [d for d in near_ if "moment" not in d and id(d) not in twice]
        real, places, until = sch.times(today, zone)
        whens = {t: _moment(t, zone) for t in {*real, *(t for t, _ in places)}}
        every = [(t, None) for t in sorted(real) for _ in range(min(real[t], len(near)))]   # (no more of one time than there are doses: a file may bring any number)
        taken = collections.Counter(at for (at, _), d in zip(every, med_log.match(every, near)[0]) if d)
        self.given = [(whens[t], t) for t in sorted(real)]
        self.free = sorted([(whens[t], t, True, ANY) for t, n in real.items() for _ in range(min(n - taken[t], len(far)))]
                           + [(whens[t], t, False, whose) for (t, whose), n in places.items() for _ in range(min(n, len(far)))], key=lambda x: (x[0], x[1], not x[2]))
        self.all = [(n, whens[t]) for t, n in until.items()]

    def place(self, of):
        """Notes what each counts for, and its place; of: the ids of those there's time for."""
        timed = [x for x in self.timed if id(x[0]) in of]
        whens, left = [x for _, x in timed], collections.Counter(t[:2] for t in self.free if t[2])
        given = [t for t, _ in self.given]
        near = [min((abs(t - x) for k in (bisect.bisect_left(given, x),) for t in given[max(k - 1, 0):k + 1]), default=NOW) for x, *_ in whens]
        for (d, _), j in zip(timed, _nearest(whens, self.free, _far(whens, self.all), near)):
            d["spare"] = j is None
            if j is not None:
                d["place"] = self.free[j][1]
                if self.free[j][2]:
                    d["stands"] = d["place"]
                    left[self.free[j][:2]] -= 1
        loose = [d for d in self.loose if id(d) in of]
        if loose:
            every = [(t, at[11:], date.fromisoformat(at[:10]), self.zone, "") for t, at in self.given]
            for d in sorted(loose, key=lambda d: d["moment"]):
                found = notify._stands_for({**d, "slot": None}, d["moment"], None, every)
                if t := next((t for t in left if t[0] == found and left[t]), None):
                    d["stands"] = d["place"] = t[1]
                    left[t] -= 1


def stand(of, gives, today, zone):
    """Notes on each dose of another clock what it counts for here, as its "stands": "YYYY-MM-DDTHH:MM", or None; "place": the same, or a
    place where the schedule has no time now (_Schedule.times). of: [(all of one medication's doses, read by read(), its schedule's lines, paused ones
    too, what tells gives whose they are)]; gives(which, lines, day): the times those give on a day (med_log.scheduled); today: a date.

    The phone's own have their times first (med_log.match). Then one that stood on a time where it was logged (_Schedule.stood) has the nearest to
    the moment it was taken, a skipped one to the time it was for (_nearest). One that stood on none there goes by the rule of a server's
    notifications, and one timed after it was logged (notify.DOSE_AHEAD) is for none.

    A file may hold any number of doses and lines. So at most MOST doses are looked at and STEPS taken: those logged on the phone before
    those from a file, whatever their medication, and the newest first. One of a medication that would take more than what's left is for none, and
    the others go on."""
    lo, hi = ((today + timedelta(days=n)).isoformat() for n in (-BACK, ON))
    far = []
    for n, (doses, *_) in enumerate(of):
        for d in doses:
            if "moment" in d:
                d["stands"] = d["place"] = None
                if lo <= d["t"][:10] <= hi:
                    far.append((bool(d.get("filed")), -d["moment"], n, d))
    if not far:
        return
    far = sorted(far, key=lambda x: x[:2])[:MOST]
    mine = collections.defaultdict(list)
    for *_, n, d in far:
        mine[n].append(d)
    placed = {n: _Placed(of[n][0], some, of[n][1], lambda lines, day, which=of[n][2]: gives(which, lines, day), today, zone) for n, some in mine.items()}
    left, chosen = STEPS, set()
    for *_, n, d in far:
        if (steps := len(placed[n].free) + 1) <= left:
            left -= steps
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


class Elsewhere:
    """One medication's doses logged elsewhere (of doses), as an open row and its reminder ask them: sorted once, whatever a list's length."""
    def __init__(self, doses, zone):
        self.zone, self.far = zone, sorted((d for d in doses if "moment" in d), key=lambda d: d["t"])
        self.counted = sorted((d for d in self.far if (d.get("place") or d.get("spare")) and d["status"] != "skipped"), key=lambda d: d["moment"])
        self._t, self._x, self._after = [d["t"] for d in self.far], [d["moment"] for d in self.counted], {}

    def after(self, at):
        """The first dose taken elsewhere once the time at ("YYYY-MM-DDTHH:MM") had passed here that counts for another time, or a place, or had its time taken by another (stand); None with none. An
        open row of that time is asked for no more: with 8:00 AM and 2:00 PM, the 8:00 of New York is taken at 1:00 PM in London and
        counts for 2:00 PM, and a reminder of London's 8:00 would bring the second right after the first. It's the one place where a row
        and its reminder differ: the row stays open and says that dose (phone_meds._before), and nothing counts as taken."""
        if at not in self._after:
            k = bisect.bisect_right(self._x, _moment(at, self.zone)) if self._x else 0
            self._after[at] = next((d for d in self.counted[k:] if d["place"] != at), None)
        return self._after[at]

    def between(self, was, at):
        """The last dose taken after the time was and before at, or None."""
        return max(self.far[bisect.bisect_right(self._t, was):bisect.bisect_left(self._t, at)], key=lambda d: d["moment"], default=None)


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


# ---------------------------------------------------------------- a schedule changed after a flight (phone_schedule.py)

def _gap(lines):
    """The smallest time between two of a week's times of these lines, in seconds."""
    at = sorted({k * DAY + int(hm[:2]) * HOUR + int(hm[3:5]) * 60 for r in lines for k, hm in _week(r)})
    return min((b - a for a, b in zip(at, [*at[1:], *(t + WEEK for t in at[:1])])), default=WEEK)


def _week(r):
    """{(a weekday's number, "HH:MM")} a line has times at."""
    return {(med_reminders.DAYS.index(k), hm) for k in r.get("days") or () for hm in r.get("times") or ()}


def _day(iso, n=0):
    try:
        return (date.fromisoformat(iso) + timedelta(days=n)).isoformat()
    except OverflowError:   # (none after 9999-12-31, some systems' "none")
        return iso


class _Change:
    """A change of medication m's schedule in the book b (phone_meds._Book), held against the doses logged elsewhere: from which day a line may
    count, so that none of them is asked for again. lines: all the medication's before it; line: the one changed or resumed, None for a new one."""
    def __init__(self, b, m, lines, line=None):
        self.b, self.m, self.lines, self.line, self.at = b, m, lines, line, {}
        self.others = [r for r in lines if r is not line]
        self.far = [d for d in reversed(b.doses.get(m["key"], [])) if "moment" in d and not d.get("asneeded") and not _late(d) and d["moment"] > b.instant - BACK * DAY]
        self.on = _Schedule([r for r in self.others if not r.get("paused")], lambda lines, day: gives(m, lines, day))
        self.weeks, self._anothers = [_week(r) for r in self.on.lines], {}

    def counts(self, lines):
        """{a dose's id: the time each counts for here, or None} by these lines."""
        ds = [dict(d) for d in self.b.doses[self.m["key"]]]
        stand([(ds, lines, self.m)], gives, self.b.today, self.b.dates.zone)
        return {d["id"]: d.get("stands") for d in ds if "moment" in d}

    def anothers(self, d):
        """Whether a dose counts for a time of another line, one that goes on."""
        if not (place := d.get("place")):
            return False
        if place not in self._anothers:
            day = date.fromisoformat(place[:10])
            at = day.weekday(), place[11:]
            self._anothers[place] = not (self.line and at in _week(self.line)) and any(at in week and self.on.runs(i, day) and self.on.runs(i, day + timedelta(days=7)) for i, week in enumerate(self.weeks))
        return self._anothers[place]

    def first(self, r, now=None):
        """(the first day line r, as it's sent, may count from, the dose that says so), or ("", None) where today does: the day after the one a dose counts for (or would by
        r's own times, one of a line that's gone), and after every new time of r that comes too soon after one taken: sooner than half the time
        between two, or four days with one a week. A dose of another line that goes on holds a new line alone, or one still to begin, and that by the second alone. now: {a dose's id: what
        it counts for with r beside the lines}; one that takes a time of r's by itself is held by none."""
        zone, out, had = self.b.dates.zone, ("", None), _week(self.line) if self.line else set()
        gaps, week = (min(_gap([r]), _gap([self.line]) if self.line else WEEK), _gap([*self.on.lines, r])), _week(r)
        for d in self.far:
            theirs = self.anothers(d)
            if theirs and self.line and self.line["from"] <= self.b.iso:
                continue
            x, day = d["moment"], _wall(d["moment"], zone).date()
            times = []
            for e in (day + timedelta(days=n) for n in range(-7, 8)):
                for hm in [hm for k, hm in week if k == e.weekday()]:
                    t = f"{e.isoformat()}T{hm}"
                    if t not in self.at:
                        self.at[t] = _moment(t, zone)
                    times.append((self.at[t], t))
            if theirs or now and not d.get("place") and now[d["id"]]:
                last = ""
            else:
                last = d.get("place") or min(times, key=lambda t: (abs(t[0] - x), t), default=(0, ""))[1]
            if d["status"] != "skipped":
                gap = gaps[theirs or bool(place := d.get("place")) and any((date.fromisoformat(place[:10]).weekday(), place[11:]) in x for x in self.weeks)]
                soon = A_WEEKS if gap == WEEK else gap / 2
                last = max([last, *(t for at, t in times if x < at < x + soon and (date.fromisoformat(t[:10]).weekday(), t[11:]) not in had)])
            if last and _day(last[:10], 1) > out[0]:
                out = _day(last[:10], 1), d
        return out if out[0] > self.b.iso else ("", None)

    def given(self, lines, t):
        """Whether these lines give t ("YYYY-MM-DDTHH:MM")."""
        return t[11:] in [hm for hm, _ in gives(self.m, lines, date.fromisoformat(t[:10]))]

    def settled(self, made, days, by=None):
        """(made(day)'s first for the first of days with which no time that a dose counts for opens again, and none still to come of a line that
        goes on is passed over for a dose that counted for another; that dose where it isn't the first one, else None). made(day): (what's kept, the lines it gives), day None as it was sent. by: the doses that may ask for another day (all). Where none
        of the days does it, the line isn't what opens the time: made(days[0])'s."""
        was, dose = self.counts(self.lines), None
        had = collections.Counter(was.values())
        for n, day in enumerate(days):
            kept, lines = made(day)
            now = self.counts(lines)
            has = collections.Counter(now.values())
            opened = [d for d in (by if by is not None and not n else self.far) if (t := was[d["id"]]) and (to := now[d["id"]]) != t
                      and (t[:10] >= _day(self.b.iso, -1) and has[t] < had[t] and self.given(lines, t)
                           or to and to > f"{self.b.iso}T{self.b.hm}" and has[to] > had[to] and self.given(self.on.lines, to))]
            if not opened:
                return kept, dose
            dose = opened[0]
        return made(days[0])[0], None

    def whose(self, d):
        """"today's dose is already logged", "tomorrow's 8:00 AM dose is ..." where it's another line's, which goes on; one for no time here by when it was
        logged: "you logged a dose at 6:00 PM (8:00 AM Tokyo time) today", "a dose was logged at ..." where a file has it."""
        near = {self.b.iso: "today", _day(self.b.iso, -1): "yesterday", _day(self.b.iso, 1): "tomorrow"}
        if not (at := d.get("stands")):
            skipped = d["status"] == "skipped"
            did = ("you marked a dose skipped" if skipped else "you logged a dose") if persons(d) else "a dose was marked skipped" if skipped else "a dose was logged"
            return f"{did} at {_said(d['t'])}{d['there']} {near.get(day := d['t'][:10]) or 'on ' + self.b.dates.on(day)}"
        what, day = f"{_said(at) + ' ' if self.anothers(d) else ''}dose", near.get(at[:10])
        return (f"{day}'s {what}" if day else f"the {what} of {self.b.dates.on(at[:10])}") + " is already logged"

    def said(self, d, r):
        """What's said of line r that counts from its first day by dose d, with its first dose's day where that's another."""
        day = lambda e: "tomorrow" if e == _day(self.b.iso, 1) else self.b.dates.on(e)   # noqa: E731
        at = next((e for n in range(8) if gives(self.m, [{**r, "paused": False}], date.fromisoformat(e := _day(r["from"], n)))), r["from"])
        return f" It counts from {day(r['from'])}: {self.whose(d)}." + (f" Its next dose is on {day(at)}." if at != r["from"] and r["from"] > self.b.iso else "")


def _shut(r, a, b):
    """A line turned off for the days between a and b so that no dose logged before now moves to them (one more "resumed" of med_reminders.off, twice: a pause's
    is there once, and the doses of the day it was turned on again may have been for it)."""
    return {**r, "resumed": [*(r.get("resumed") or []), [a, b], [a, b]][-med_reminders.RESUMED_MAX:]}


def _shut_on(r, iso):
    return sum(bool(b) and a < iso < b for a, b in r.get("resumed") or ()) > 1


def _said(t):
    """"8:00 AM" of "YYYY-MM-DDTHH:MM"."""
    return f"{int(t[11:13]) % 12 or 12}:{t[14:16]}\u00a0{'AM' if int(t[11:13]) < 12 else 'PM'}"


def counted(b, m, was, r, logged, lines):
    """med_reminders.counted_from for line was changed to r on the phone, one of its medication's lines: (the line as it was for the days before, or None; the line from then
    on; what's said where a dose logged elsewhere says from when, else ""). A dose counted for a day still to come (the one of
    Wednesday in Tokyo, on New York's Tuesday) keeps that day as it was, as one of today keeps today."""
    if was["from"] > b.iso and r["from"] != was["from"]:   # (one still to begin: the days before that it was turned off for, too, are worked out anew)
        r = {**r, "resumed": [p for p in r.get("resumed") or [] if p[1] != was["from"]]}
    now = med_reminders.counted_from(was, r, b.today, logged)
    c = _Change(b, m, lines, was) if m and not r.get("asneeded") else None
    same = med_reminders._gives(was) == med_reminders._gives(r)
    if not c or not c.far or not now[0] and not same and med_reminders._gives(now[1]) != med_reminders._gives(r):   # (it ends today, as it was)
        return *now, ""
    first, dose = ("", None) if same and was["from"] <= b.iso else c.first(r)
    over = same and not was.get("paused") and was.get("until") and was["until"] < b.iso   # (one that had ended goes on)
    moved = same and not over and not was.get("paused") and was["from"] <= b.iso and was["from"] != r["from"]   # (its From alone, or with its Until)

    def made(to):   # ((the day, whether it's turned off for the days before it began: a dose logged before now is for none of its then))
        (day, shut), (before, new) = to, now
        if day and over:   # the days since it ended stay without it, as those it was turned off on
            new = {**new, "resumed": [*(new.get("resumed") or []), [was["until"], day]][-med_reminders.RESUMED_MAX:]}
        elif day and moved and r["from"] < was["from"]:   # it isn't begun earlier
            new = {**new, "from": was["from"]}
        elif day and moved:   # the days it had stay, as a line of their own: until yesterday, or, where that isn't enough, today
            before = {**{k: v for k, v in was.items() if k not in ("on", "paused")}, "until": min(b.iso if day > b.iso else _day(b.iso, -1), _day(r["from"], -1))}
        elif day and day > new["from"]:
            if same or was.get("paused") and not was.get("asneeded"):
                if was.get("paused") or was["from"] > b.iso:
                    new = {**new, "from": day}
            elif not r["until"] or r["until"] >= day:
                before, new = med_reminders.counted_from(was, r, date.fromisoformat(_day(day, -1)), True)
                new = {**new, "from": max(new["from"], day)}
            elif r["until"] >= b.iso:   # it ends before: as it was until then
                before, new = None, {**r, **{k: was.get(k) for k in ("times", "amounts", "days", "asneeded", "dose")}, "from": was["from"]}
        if shut:
            new = _shut(new, _day(new["from"], -BACK), new["from"])
        now_ = {"changed": int(b.instant), "paused": False}
        return (before, new), [*c.others, *([{**was, **before, **now_}] if before else []), {**was, **new, **now_}]
    days = [first, *(_day(max(first, b.iso), n) for n in range(4))]
    (before, new), opened = c.settled(made, [(day, shut) for day in days for shut in ((False, True) if was["from"] > b.iso else (False,))])
    dose = opened or dose
    if (before, new) == now or not dose:
        return *now, ""
    if not same and med_reminders._gives(new) != med_reminders._gives(r):
        said = c.whose(dose)
        return before, new, f" {said[0].upper()}{said[1:]}, so its times, amounts and days stay as they were."
    if not over and (new["from"] == r["from"] if moved else new["from"] <= b.iso):
        return before, new, ""
    return before, new, c.said(dose, new)


def still_off(db, b, was):
    """A line that was paused or had ended keeps the moment it was as its "changed", whatever is changed on it later: what a dose stood on where it
    was logged asks whether the line ran then (_Schedule). was: the line before the change, or None. Call inside the transaction that changes it."""
    if was and (was["paused"] or was["until"] and was["until"] < b.iso):
        db.execute("UPDATE med_reminders SET changed=? WHERE id=?", (was["changed"], was["id"]))


def added(b, m, r, lines):
    """(a new line of medication m as it's kept, what's said where a dose logged elsewhere says from when it counts, else "")."""
    c = _Change(b, m, lines)
    if r.get("asneeded") or not c.far:
        return r, ""
    at = {"at": int(b.instant)}   # (as it's set then: what a dose stood on asks that)
    first, dose = c.first(r, c.counts([*lines, {**r, **at}]))

    def made(day):   # (day, whether it's turned off for the days before: a dose logged before now is for none of its then)
        new = {**r, "from": max(day[0], r["from"])}
        new = _shut(new, _day(new["from"], -BACK), new["from"]) if day[1] else new
        return new, [*lines, {**new, **at}]
    new, opened = c.settled(made, [(day, shut) for day in (first, *(_day(max(first, r["from"], b.iso), n) for n in range(1, 4))) for shut in (False, True)])
    return new, "" if new["from"] == r["from"] else c.said(opened or dose, new)


def unopened(db, pid, was, now):
    """{a line's id: (its body, its medication, what's said, or "")} of the lines that have to leave a day out, once the app itself has paused them, had them run
    again, brought them with a file or put them under another medication (phone_lines.told; was, now: phone_undo._State): one that by that takes a dose logged
    elsewhere from the time it counted for, which would then be asked for again, gives nothing on that day (one more "resumed" of med_reminders.off)."""
    from . import phone, phone_meds, settings, steady, summary
    lines = {i: r for (t, i), r in now.rows.items() if t == "med_reminders"}
    if all((r0 := was.rows.get(("med_reminders", i))) and (r0["key"], bool(r0["paused"])) == (r["key"], bool(r["paused"])) for i, r in lines.items()):
        return {}
    uid = phone.person_id(db)
    zone, since = summary.time_zone(db, uid), (settings.local_now(db, uid).date() - timedelta(days=BACK)).isoformat()
    far = {i: r["key"] for (t, i), r in was.rows.items() if t == "med_doses" and str(r["body"].get("t"))[:10] >= since and r["body"].get("tz") and _elsewhere(r["body"], zone)}
    if not far:
        return {}
    every, doses = med_reminders.listing(db, pid), med_log.listing(db, pid)

    def change_of(m, lines, mine):
        b = phone_meds._Book(db, pid, uid, steady.dumps({"medications": [m], "reminders": lines, "doses": [{**d, "med": m["key"]} for d in doses if d["id"] in mine]}))
        return _Change(b, b.meds[0], b.lines)
    counted_, out = {}, {}
    for key in {*far.values()} & was.by.keys():
        c = change_of(was.by[key], [{**x, "med": key, "paused": bool(r["paused"]), "changed": r["changed"]} for x in every if (r := was.rows.get(("med_reminders", x["id"]))) and r["key"] == key],
                      {i for (t, i), r in was.rows.items() if t == "med_doses" and r["key"] == key})
        counted_.update(c.counts(c.b.lines))
    for key in {r["key"] for (t, i), r in now.rows.items() if t == "med_doses" and i in far} & now.by.keys():
        mine, off, last = {i for (t, i), r in now.rows.items() if t == "med_doses" and r["key"] == key}, {}, None
        left = lambda x: _shut(x, *off[x["id"]]) if x["id"] in off else x   # noqa: B023,E731
        for _ in range(8):   # (a day at a time)
            c = change_of(now.by[key], [left(x) for x in every if x["med"] == key], mine)
            here, moved = c.counts(c.b.lines), None
            runs = lambda t, some: [x for x in some if t[11:] in [hm for hm, _ in gives(c.m, [x], date.fromisoformat(t[:10]))]]   # noqa: B023,E731
            for i, t in here.items():
                if t and (t0 := counted_.get(i)) and t != t0 >= _day(c.b.iso, -1) and runs(t0, c.b.lines):
                    new = [x for x in runs(t, c.b.lines) if not ((r := was.rows.get(("med_reminders", x["id"]))) and r["key"] == far.get(i) and not r["paused"])]
                    moved = moved or new and (i, t, new)
            if not moved:
                break
            last = moved
            for x in last[2]:   # (off: the last day before those it leaves out, and the first after them)
                a, b = off.get(x["id"], (last[1][:10],) * 2)
                off[x["id"]] = min(a, _day(last[1][:10], -1)), max(b, _day(last[1][:10], 1))
        else:
            continue   # (it isn't these that open it)
        for i, (_, day) in off.items():
            said = "" if day <= c.b.iso else f" It counts from {'tomorrow' if day == _day(c.b.iso, 1) else c.b.dates.on(day)}: {c.whose(next(d for d in c.b.doses[key] if d['id'] == last[0]))}."
            out[i] = {**med_reminders.body(db, pid, i), "resumed": left(next(x for x in every if x["id"] == i))["resumed"]}, now.by[key], said
    return out


def resumed(b, m, line, r, lines):
    """(the body r of a paused or ended line that's turned on again, as it's kept; what's said, or ""). A dose logged elsewhere while it was off, that
    counts for another line's time, isn't moved to one of this line's, which would open that time again: this one then counts from the day after
    (one more "resumed" of med_reminders.off). One logged before counts as it did then."""
    over = r.get("resumed") != line.get("resumed")
    c = _Change(b, m, lines, line)
    since = [d for d in c.far if over or (d.get("at") or 0) > (line.get("changed") or line.get("at") or 0)]
    if line["asneeded"] or not since or not over and not line["paused"]:
        return r, ""
    first = min(d["t"][:10] for d in since)

    def made(off):   # off: the last day before those it stays off on (the day before that dose's, whose time may be the evening's before), and the day after them
        new = _shut(r, *off) if off else r
        return new, [*c.others, {**line, **new, "paused": False, "changed": int(b.instant)}]
    new, dose = c.settled(made, [None, *((_day(min(first, b.iso), -back), _day(b.iso, n)) for n in range(4) for back in (1, 2))], since)
    day = new["resumed"][-1][1] if dose else ""
    return new, "" if day <= b.iso else f" It counts from {'tomorrow' if day == _day(b.iso, 1) else b.dates.on(day)}: {c.whose(dose)}."
