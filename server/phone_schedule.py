"""The phone app's schedule of a medication: its lines and what the form shows, and a line added, changed, paused, reminded of
or removed (routes_phone_meds.py). The rules are med_reminders.check's and the stale guard's (stale.py), as the self-hosted
app's (routes_meds.py). What only the page's form has (meds.js mrFields) is here: how a new line starts, and what it refuses
before it sends, in its words. tests/test_phone_schedule.py runs that form beside it.

A line starts at 08:00 with no amount, every day, from today or from the medication's own start when that's later, with Remind
me on, though the page's has it off. Nothing is read from the medication's directions: what to put is the person's.

A line set or changed on a phone is saved with the phone's own zone, or with none where the app doesn't know it by name: its
times are the phone's clock whichever (phone_reminders.py).

A line changed counts from today, or from tomorrow where a dose of it is logged today, and the days before stay as they were: a
line of their own, listed as ended (med_reminders.counted_from). Changed again, it can't begin on those days, whatever From is
sent: what they gave, and today's dose where they have it, stays as it was, and the answer says so (_kept). They're changed on the
line that has them, or are free once that's removed.

After a flight a dose logged in another time zone may count for a day that's still to come here. A line changed, added or resumed then counts
from the day after that one, so nothing that's logged is asked for again, and the answer says from when and by which dose
(phone_zones.counted, added, resumed). A line paused or ended that's changed keeps the moment it stopped (phone_zones.still_off).

A dose logged goes with the time it was logged for, so with a line removed and set anew at another time, resumed, or given times
where it was As needed, Today asks for the new one, as on the web page. A phone reminds of it too, so the answer then says which
dose is logged, and what to do if it's the same one (_asks_again).

A line whose medication isn't listed any more (its import undone, or hidden) is found by the same name as before, and can only be
removed: it gives no doses until the medication is there again. So can a line that can't be read (med_reminders.listing). Where
it isn't known whose it is, it's on the schedule of every medication, and of a name there's none of.
"""
import math, re
from collections import Counter
from datetime import date

from fastapi import HTTPException

from . import activity, calendar, db as dbm, household, med_reminders as mr, phone_lines, phone_meds, phone_reminders, phone_type, phone_zones, stale
from .importers.common import number_text
from .plainwords import line as plain_line, no_day, no_end, no_start

NO_LINE = "No such reminder."   # as routes_meds
GONE = "This medication isn't listed now: no doses on Today and no reminders until it is"
CHANGED = "This was changed meanwhile. Here it is as it's saved."
NOT_CURRENT, OVER = "It gives no doses while this medication isn't current.", "It gives no doses, as it has ended."
SAVED, REMOVED = "Schedule saved.", "Removed from the schedule."   # meds.js mrSend, with those of switch()
TOMORROW = " It counts from tomorrow: today's dose is already logged."   # the same
TOMORROW_TOO = TOMORROW[:-1] + ", and the days before stay as they were."
EARLIER = " To start earlier, first change the until date of the line that ends {}."
AS_IT_WAS = " Today's dose is already logged, so its times, amounts and days stay as they were."
OTHERS, LOG_ONLY = "Leave the others as they are.", "This is about the log, not about what to take."
NONE_LEFT = "The days before {} stay as they were, so it can't end before then. Pick a later until date, or remove it."
NONE_NEW = "A dose is already logged, so it would count from {}. Pick a later until date."
UNITS = [many for _, many in phone_meds.UNITS.values() if many]
WEEK = [{"id": d, "said": mr.DAY_NAMES[d]} for d in mr.DAYS]
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_WRITTEN = re.compile(r"\s*([0-9][0-9.,]*)(?:\s*[^\W\d_]+)?\s*")   # an amount alone, or with its unit
_last = None   # the last line changed: (profile, line, its version since, the day, what was said, what was sent), for the same sent again


def _refuse(said, field=None):
    return phone_meds.Refused(400, said, field=field)


# ---------------------------------------------------------------- the lines, and what the form shows

DAMAGED = "It's damaged and can't be read. It gives no doses and no reminders. Remove it, then set it again."
DAMAGED_WHOSE = "It's damaged and can't be read, so it may be another medication's. It gives no doses and no reminders. Remove it, then set again what's missing."


class _Schedule:
    """The schedule of the medication the phone names (phone_meds.ref), as saved now. m: the medication, or None when only its
    lines are left."""
    def __init__(self, db, pid, uid, name):
        self.b = phone_meds._Book(db, pid, uid)
        self.m = self.b.med(name)
        self.lines = [r for r in mr.listing(db, pid) if isinstance(r["med"], str) and phone_meds.ref(r["med"]) == name]
        self.damaged = [x for x in phone_meds.damaged(db, pid, self.b) if x["key"] in (name, None)]
        if self.m is None and not self.lines and not self.damaged:
            raise phone_meds.Refused(404, phone_meds.NO_MED, field=None, **phone_meds._today(self.b))
        self.key = self.m["key"] if self.m else self.lines[0]["med"] if self.lines else None

    def said(self):
        new = _new(self.b, self.m) if self.m and phone_meds._current(self.b, self.m) else None
        return {"lines": [self._line(r) for r in self.lines] + [self._damaged(x) for x in self.damaged], "new": new, "units": UNITS, "days": WEEK}

    def now(self):
        """What a change answers with, or a refusal of one for what's no longer there."""
        return {**self.said(), **phone_meds._today(self.b)}

    @staticmethod
    def _damaged(x):
        return {"id": x["id"], "said": "Damaged line", "state": "damaged", "state_said": DAMAGED if x["key"] else DAMAGED_WHOSE, "can": ["remove"],
                "times": [], "days": [], "from": None, "until": None, "asneeded": False, "usual": None, "on": False, "paused": False, "was": None}

    def _line(self, r):
        out = phone_meds._line(self.b, self.m or {}, r)
        ended = out["state"] == "ended"
        asleep = ended and self.m is not None and phone_meds.asleep(self.b, self.m, r)   # (the page's Turn on: saving it turns it on, switch() too)
        can = ["edit"] if not ended or asleep or mr.ends(r, self.m)[1] == "until" else []   # the page's buttons (meds.js medReminderSection)
        can += [] if ended else ["pause"] if r["asneeded"] or r["paused"] else ["remind", "pause"]
        if self.m is None:
            can = []
            if not ended:
                out.update(state="unlisted", state_said=GONE)
        return {"id": r["id"], "said": out["said"], "state": out["state"], "state_said": out["state_said"], "from_said": out["from_said"], "can": [*can, "remove"],
                "times": [{"at": at, **_amount(a)} for at, a in zip(r["times"], r["amounts"])], "days": r["days"],
                "from": None if no_start(r["from"]) else r["from"], "until": None if no_end(r["until"]) else r["until"], "asneeded": r["asneeded"], "usual": _amount(r["dose"]) if r["dose"] else None, "on": r["on"], "paused": r["paused"],
                "was": r["rev"]}


def _amount(a):
    n = (a or {}).get("amount")
    return {"amount": int(n) if n is not None and float(n).is_integer() else n, "unit": plain_line((a or {}).get("unit"))}


def _new(b, m):
    """A new line's fields as mrFields fills them in, but for Remind me; from is None where the medication's start is a day there isn't, as the
    page's date field is then empty. A start in 9999 is none."""
    start = m.get("start") or ""
    start = max("" if no_day(start) else start, b.iso)
    try:
        date.fromisoformat(start)
    except ValueError:
        start = None
    return {"times": [{"at": "08:00", "amount": None, "unit": ""}], "days": list(mr.DAYS), "from": start, "until": None, "asneeded": False,
            "usual": None, "on": True, "paused": False}


def lines(db, pid, uid, name):
    """The medication's schedule for person uid; Refused 404 for none so named. Whether they may is the caller's to check
    (main.need)."""
    return _Schedule(db, pid, uid, name).said()


# ---------------------------------------------------------------- the line sent

def _number(v, what):
    """mrNum: an amount as typed, "1,5", or a number; None for none. what: names it in a refusal, as the page does. Here one
    with more decimals than are kept is refused, one too big is said to be, and one that can't be read for its comma says how to write it,
    as a result typed in does."""
    if v is None or isinstance(v, str) and not v.strip():
        return None
    n = number_text(v) if isinstance(v, str) else v
    if n is None and len(v) <= 40 and "," in v and (m := _WRITTEN.fullmatch(v)) and re.search("[1-9]", v) and (how := phone_type.comma_said(m[1])) not in (None, phone_type.NOT_A_NUMBER):
        if (n := number_text(m[1], False)) is None or n <= mr.AMOUNT_MAX:   # (one that's too big without its comma is said to be)
            raise _refuse(f"{what} isn't clear. {how}", "amount")
    if isinstance(n, bool) or not isinstance(n, (int, float)) or not 0 < n < math.inf:
        raise _refuse(f"{what} isn't a number above 0.", "amount")
    if n > mr.AMOUNT_MAX:
        raise _refuse(f"{what} is too big. Give an amount of {mr.AMOUNT_MAX:,} or less.", "amount")
    if mr.over(n):
        raise _refuse(f"{what} has more decimals than are kept ({mr.KEPT}).", "amount")
    return n


def _flag(v):
    if v is not None and not isinstance(v, bool):
        raise _refuse("Send As needed and Remind me as true or false.")
    return bool(v)


def _checked(db, pid, sch, sent, keep=None, was=None):
    """(the line as med_reminders.check gives it, its Remind me) of what the form sent: first what the page's form refuses
    itself (mrFields' read), then the engine's rules. was: the line changed, which keeps the start it has where that means none
    and the form, which shows none, sends none."""
    need, on = _flag(sent.asneeded), _flag(sent.on)
    times, amounts, usual = [], [], None
    had = {plain_line(a["unit"]): a["unit"] for a in (*was["amounts"], was["dose"]) if a and a.get("unit")} if was else {}
    unit = lambda x: had.get(x, x) if isinstance(x, str) else x   # noqa: E731  (one with characters nobody sees is shown without: sent back so, it's the same)
    if need:
        given = sent.usual if isinstance(sent.usual, dict) else {}
        usual = {"amount": _number(given.get("amount"), "The usual amount"), "unit": unit(given.get("unit"))}
    else:
        rows = [(i, t) for i, t in enumerate(sent.times if isinstance(sent.times, list) else [], 1) if not isinstance(t, dict) or t.get("at")]
        if not rows:   # (one left empty is passed over, as on the page)
            raise _refuse("Give at least one time of day.", "times")
        for i, t in rows:
            t = t if isinstance(t, dict) else {}
            at = t.get("at")
            times.append(at if isinstance(at, str) and phone_meds._HM.fullmatch(at) else "")   # ("": check says how to give one)
            amounts.append({"amount": _number(t.get("amount"), f"Amount at time {i}"), "unit": unit(t.get("unit"))})
    if not sent.days:
        raise _refuse("Pick at least one day.", "days")
    none = was is not None and no_start(was["from"]) and sent.start in (None, "")
    if not none and not (isinstance(sent.start, str) and _DAY.fullmatch(sent.start)):
        raise _refuse("Pick the date it starts from.", "from")
    try:
        if sent.until is not None and not isinstance(sent.until, str):   # (check takes 0 or false for none)
            mr._date(sent.until, "until")
        r = mr.check(db, pid, sch.key, times, sent.days, calendar.FIRST_DAY.isoformat() if none else sent.start, sent.until, phone_meds._zone(sch.b), keep, amounts, need, usual)
    except mr.ReminderError as e:
        raise _refuse(str(e), e.field) from None
    return {**r, "from": was["from"]} if none else r, on and not need


# ---------------------------------------------------------------- a change

def _log(db, s, pid, ip, change_, r=None):
    activity.log(db, "medication", s, pid, mr.log_detail(change_, r), ip)


def _times(times):
    """"8:00 AM and 9:00 PM", each once."""
    return phone_meds._and([phone_meds._hm_said(t) for t in sorted(set(times))])


def _gives(b, m, r):
    """The doses line r of medication m gives today."""
    return phone_zones.gives(m, [r], b.today)


def _on_today(sch):
    """(the times today's rows have, those of the ones still open, the doses taken today that have a row there, those taken
    today that have none on any day, those whose row is on a line that ends today), each a Counter, a dose as (id, when, the
    time of this clock it was logged for or None, its time where it was logged, in words, whether the person logged it)."""
    b, m = sch.b, sch.m
    if m is None or not phone_meds.on_today(b, m):   # none of it is on Today
        return Counter(), Counter(), Counter(), Counter(), Counter()
    sched, got, other = phone_meds._matched(b, m, b.iso)
    rows = [(at[11:], d) for (at, _), d in zip(sched, got) if at[:10] == b.iso]
    taken = lambda ds: Counter((d["id"], d["t"], None if "moment" in d else d.get("slot"), d.get("there", ""), phone_zones.persons(d)) for d in ds if d and d["t"][:10] == b.iso and d["status"] != "skipped")   # noqa: E731
    over = Counter(at for r in phone_meds._todays(b, m) if r["until"] == b.iso for at, _ in _gives(b, m, r))
    last = [d for at, n in over.items() for d in [d for x, d in rows if x == at and d][:n]]
    return Counter(at for at, _ in rows), Counter(at for at, d in rows if d is None), taken(d for _, d in rows), taken(other), taken(last)


def _asks_again(before, after):
    """What's said once a line is changed, resumed or added, when that put an open row on Today at a time there wasn't one and a
    dose taken today has no row there, or has it on a line that ends today (a changed line's days
    before). Another that has its row is never named, nor one just after midnight that is yesterday's.
    Whether the new row is that dose moved or another can't be told from here, so the words hold for both, and never have more
    marked than were logged: one marked too many is a dose missed, one too few a dose taken twice. before, after: the _Schedule
    then and now."""
    (was, _, rowed, _, _), (rows, still, there, loose, last) = _on_today(before), _on_today(after)
    more, had = (rows - was) & still, list(((rowed - there) | loose | last).elements())
    if not more or not had:
        return ""
    timed, extra, at = [slot for _, _, slot, *_ in had if slot], sorted((t[11:16], there) for _, t, slot, there, _ in had if not slot), _times(more)
    said = [f"the {_times(timed)} {'dose' if len(timed) == 1 else 'doses'}"] if timed else []
    said += [f"{'a dose' if len(extra) == 1 else 'doses'} at {phone_meds._and([phone_meds._hm_said(t) + there for t, there in dict.fromkeys(extra)])}"] if extra else []
    own, what = all(x[4] for x in had), phone_meds._and(said)   # (one of a file's among them: who logged them isn't said)
    logged = f"You logged {what}" if own else f"{what[0].upper()}{what[1:]} {'was' if len(had) == 1 else 'were'} logged"
    one, n, here = more.total() == 1, len(had), sum(still[t] for t in more)   # (here: all open at those times, the ones there before too)
    if one and (n == 1 or here == 1):
        do = f"If that's {'the same dose' if n == 1 else 'one of those same doses'} at its new time, mark {'it' if here == 1 else f'only one of the {at} doses'} Skipped on Today, so that it isn't counted twice. " \
            "If it's another dose, there's nothing to change."
    elif n == 1:
        do = f"If one of them is the same dose at its new time, mark {'only that one' if here == len(more) else 'only one dose at that time'} Skipped on Today, so that it isn't counted twice. {OTHERS}"
    else:
        do = f"Some of {f'the {at} doses' if one else 'them'} may be doses {'you logged' if own else 'that were logged'} already, at their new time{'' if one else 's'}. Mark only those Skipped on Today{f', no more than {n} of them' if here > n else ''}, " \
            f"so that they aren't counted twice. {OTHERS}"
    return f" {logged} today, and Today now also has {'one' if one else 'some'} at {at}. {do} {LOG_ONLY}"


def _on(b, day):
    """The day in a sentence: "today", "tomorrow", "Dec 5, 2026"."""
    return "today" if day == b.iso else "tomorrow" if day == phone_meds._shift(b.iso, 1) else b.dates.on(day)


def _shared(sch, a, x):
    """(the first day two lines both give doses, the last one, in 9999 for no end), or None for none."""
    if any(r["asneeded"] or r["paused"] for r in (a, x)):
        return None
    start = max(mr.begins(r, sch.m) for r in (a, x))
    end, days = min(mr.ends(r, sch.m)[0] or "9999-12-31" for r in (a, x)), {*a["days"]} & {*x["days"]}
    try:
        week = [phone_meds._shift(start, n) for n in range(7)]
    except (ValueError, OverflowError):   # (a day there isn't, as an imported file may have)
        return None
    first = next((d for d in week if mr.DAYS[date.fromisoformat(d).weekday()] in days), None)
    return (first, end) if first and first <= end else None


def _beside(before, after, rid):
    """What's said once line rid is saved, when it now gives doses on days it didn't before beside a line it was made
    from, one made from it, or one that ended the day before the other began."""
    b, m = after.b, after.m
    was, now = ({x["id"]: x for x in sch.lines} for sch in (before, after))
    if m is None or not phone_meds._current(b, m) or rid not in was or rid not in now:
        return ""
    old, new, days, at = was[rid], now[rid], [], []
    for i, x in now.items():
        y = was.get(i)
        if i == rid or y is None or not ((y["at"], y["by"]) == (old["at"], old["by"]) or y["until"] and _after(y["until"]) == old["from"]
                                         or old["until"] and _after(old["until"]) == y["from"]):
            continue
        had, has = _shared(before, old, y), _shared(after, new, x)
        if has and (had is None or has[0] < had[0] or has[1] > had[1]):
            days.append(has)
            at.append(x["times"])
    if not days:
        return ""
    first, last = min(d for d, _ in days), max(d for _, d in days)
    on = _on(b, first)
    when = f"from {on}" + ("" if no_end(last) else f" to {_on(b, last)}") if first != last else on if on in ("today", "tomorrow") else f"on {on}"
    others = f"the one at {_times(at[0])} both give doses" if len(at) == 1 else f"the ones at {_times(sum(at, []))} give doses on the same days"
    return f" {when[0].upper()}{when[1:]}, this line and {others}."


def _saved(db, pid, s, name, before, said=SAVED, rid=None):
    """The answer once a line is added, or line rid changed."""
    after = _Schedule(db, pid, s["id"], name)
    return {**after.now(), "done_said": said + _beside(before, after, rid) + _asks_again(before, after)}


def _done(db, pid, s, name, said, was):
    """The answer after another change: the schedule and today as they are now. said: what was done, or what gives it of the
    schedule now. was: the schedule before it, for the medication whose last line went and that isn't listed."""
    try:
        sch = _Schedule(db, pid, s["id"], name)
        return {**sch.now(), "done_said": said(sch) if callable(said) else said}
    except phone_meds.Refused:
        was.lines, was.damaged = [], []
        return {**was.now(), "done_said": said}


def _none(db, pid, s, name):
    """Refused 404: a line that isn't there, or is another medication's."""
    return phone_meds.Refused(404, NO_LINE, field=None, **_Schedule(db, pid, s["id"], name).now())


def _found(db, pid, s, name, rid, damaged=False):
    """The schedule line rid is on, damaged: or one of those that can't be read."""
    sch = _Schedule(db, pid, s["id"], name)
    if not any(r["id"] == rid for r in [*sch.lines, *(sch.damaged if damaged else ())]):
        raise _none(db, pid, s, name)
    return sch


def add(db, pid, s, ip, name, sent):
    """A line added by session s's person."""
    sch = _Schedule(db, pid, s["id"], name)
    r, on = _checked(db, pid, sch, sent)
    r, elsewhere = phone_zones.added(sch.b, sch.m, mr.turned_on(r, mr.current(db, pid).get(sch.key), None), sch.lines)   # (a new line runs, whatever ended before)
    if r["until"] and r["until"] < r["from"]:
        raise _refuse(NONE_NEW.format(sch.b.dates.on(r["from"])), "until")
    with dbm.transaction(db):
        mr.add(db, pid, s, r, on)
        _log(db, s, pid, ip, "reminder.add", r)
    return _saved(db, pid, s, name, sch, SAVED + elsewhere)


def _kept(sch, was):
    """The first day line was can begin on, or "": the day after those another line of its medication has of it. That's one that
    ends the day before it, or was made from it by a change (med_reminders.keep_before: set when it was) and ends earlier."""
    after = [(x, _after(x["until"])) for x in sch.lines if x["id"] != was["id"] and x["until"] and x["until"] < was["from"]]
    return max((day for x, day in after if day == was["from"] or (x["at"], x["by"]) == (was["at"], was["by"])), default="")


def _after(day):
    """The day after one, or after the last real one before a day there isn't (an imported file's 2031-02-30). 9999-12-31, some
    systems' "none", has none after it: itself."""
    try:
        return phone_meds._shift(day, 1)
    except (ValueError, OverflowError):
        return mr._real(day).isoformat()


def _kept_said(sch, day):
    """What's said of a line that begins on day, not on the earlier From sent."""
    return f" It counts from {_on(sch.b, day)}: the days before stay as they were."


def _as_saved(sch, rid, r, on):
    """Whether line rid is saved as r, Remind me as on, whatever zone it has: from r's own From, or from the day the change
    counts from, with r's on the line that has the days before (med_reminders.counted_from)."""
    was = next((x for x in sch.lines if x["id"] == rid), None)
    if was is None or was["on"] != on or not all(was.get(k) == r[k] for k in ("times", "amounts", "days", "until", "asneeded", "dose")):
        return False
    return was["from"] == r["from"] or any(x["from"] == r["from"] and x["until"] and _after(x["until"]) == was["from"] for x in sch.lines)


def change(db, pid, s, ip, name, rid, sent):
    """Line rid replaced by the one sent, whose "was" is the line's as it was shown; saved since, it's refused with what's
    there now, unless that's the very line sent: one sent again, its answer lost, is answered as saved. New times, amounts or
    days count from today, or from tomorrow where a dose of it is logged today, and the days before stay as they were, as a line
    of their own that ended (med_reminders.counted_from), the times read on the phone's own clock. Those another line has of it
    already stay as they were too (_kept)."""
    global _last
    sch = _found(db, pid, s, name, rid)
    was, meds = next(x for x in sch.lines if x["id"] == rid), mr.current(db, pid)
    none = was   # (one with no start, changed since it was shown: read as then, to tell the same sent again from a line changed meanwhile)
    if sent.start in (None, "") and not no_start(was["from"]) and sent.was != was["rev"]:
        none = {**was, "from": next((x["from"] for x in sch.lines if no_start(x["from"]) and x["until"] and _after(x["until"]) == was["from"]), "0001-01-01")}
    r, on = _checked(db, pid, sch, sent, sch.key if sch.m else None, none)
    asked = {**r, "on": on}
    first = _kept(sch, was)
    held = r["from"] < first
    if held:
        r = {**r, "from": first}
    r = mr.turned_on({**r, **{k: was[k] for k in mr.KNOWN if was.get(k)}}, meds.get(sch.key), sch.b.iso)
    try:
        with dbm.transaction(db):
            stale.check(db, "med_reminders", pid, rid, sent.was, mr.REV)
            if held and r["until"] and r["until"] < first:
                raise _refuse(NONE_LEFT.format(sch.b.dates.on(first)), "until")
            logged = mr.logged_today(db, pid, {**was, "tz": ""}, sch.b.today, meds, sch.b.sent, mr.earlier(db, pid, rid, was),   # (#2137)
                                     read=sch.b.read, matched=sch.b.match)
            before, r, elsewhere = phone_zones.counted(sch.b, sch.m, was, r, logged, sch.lines)
            remind = was["on"] if r["asneeded"] else on   # (As needed is asked for with no Remind me: today's times keep theirs)
            if before:
                mr.keep_before(db, pid, rid, s, before, remind)
            there = mr.change(db, pid, rid, s, r, on if r["asneeded"] else remind) is not None
            phone_zones.still_off(db, sch.b, was)
            if there:
                phone_lines.set_anew(db, pid, rid)
                _log(db, s, pid, ip, "reminder.change", r)
    except HTTPException as e:
        if e.status_code != 409:
            raise
        now = _Schedule(db, pid, s["id"], name)
        it = pid, rid, next((x["rev"] for x in now.lines if x["id"] == rid), None), now.b.iso
        mine = _last is not None and _last[:4] == it
        if not (mine and _last[5] == asked or _as_saved(now, rid, asked, on)):
            raise phone_meds.Refused(409, CHANGED, field=None, **now.now()) from None
        return {**now.now(), "done_said": _last[4] if mine else SAVED}
    if not there:
        raise _none(db, pid, s, name)
    tomorrow = logged and before and before["until"] == sch.b.iso \
        or held and r["from"] == first == phone_meds._shift(sch.b.iso, 1) and any(_on_today(sch)[4])
    early = held and asked["from"] < sch.b.iso
    said = (TOMORROW_TOO if early else TOMORROW) if tomorrow else _kept_said(sch, r["from"]) if held else ""
    if held and (early or not tomorrow):   # what stands in the way of the From sent
        said += EARLIER.format(sch.b.dates.on(phone_meds._shift(r["from"], -1)))
    if logged and not before and mr._gives(asked) != mr._gives(was) == mr._gives(r):   # (it ends today: counted_from)
        said += AS_IT_WAS
    out = _saved(db, pid, s, name, sch, SAVED + (elsewhere or said), rid)
    _last = pid, rid, next((x["was"] for x in out["lines"] if x["id"] == rid), None), out["day"], out["done_said"], asked
    return out


def _resumed(sch, r):
    """What's said of line r of the schedule once it's resumed: that it's on Today only where that lists its doses today, or it can be logged there as needed, and that
    it reminds only where a reminder is still to come."""
    b, m = sch.b, sch.m
    if r["asneeded"]:
        return "Resumed: it's on Today again." if household.started(m, b.iso) and household._as_needed(m, [r], b.iso) else "Resumed."
    here = any(x["id"] == r["id"] for x in phone_meds._todays(b, m)) and _gives(b, m, r)
    return ("Resumed: its doses are on Today again" if here else "Resumed") + (". Remind me is off." if not r["on"] else ", and it reminds you." if phone_reminders.to_come(b, r, m) else ".")


def switch(db, pid, s, ip, name, rid, on, paused):
    """Line rid's Remind me turned on or off, or the line paused or resumed."""
    if on is None and paused is None or not all(x is None or isinstance(x, bool) for x in (on, paused)):
        raise _refuse("Say on or paused.")
    sch, elsewhere = _found(db, pid, s, name, rid), ""
    meds = mr.current(db, pid) if on or paused is False else {}
    with dbm.transaction(db):
        was = mr.body(db, pid, rid)
        r = mr.turned_on(was, meds.get(sch.key), sch.b.iso) if was else None   # (one that ended with a listing runs again from today)
        line = next((x for x in sch.lines if x["id"] == rid), None)
        if r and sch.m and (paused is False or on and not line["paused"]):
            r, elsewhere = phone_zones.resumed(sch.b, sch.m, line, r, sch.lines)
        there = mr.change(db, pid, rid, s, r if r is not was else None, active=on, paused=paused) is not None
        if paused is not False:
            phone_zones.still_off(db, sch.b, line)
        if there and on is not None:
            _log(db, s, pid, ip, "reminder.on" if on else "reminder.off")
        if there and (on or paused is not None):
            phone_lines.set_anew(db, pid, rid, bool(on) or not paused)
        if there and paused is not None:
            _log(db, s, pid, ip, "reminder.pause" if paused else "reminder.resume")
    if not there:
        raise _none(db, pid, s, name)

    def said(now):
        done, r = ("Remind me on" if on else "Remind me off") if paused is None else "Paused" if paused else "Resumed", next((r for r in now.lines if r["id"] == rid), None)
        if now.m is None or not phone_meds._current(now.b, now.m):
            return f"{done}. {NOT_CURRENT}"
        if r is None or now._line(r)["state"] == "ended":
            return f"{done}. {OVER}"
        return (f"{done}." if paused is None else phone_meds._paused(r) if paused else _resumed(now, r)) + elsewhere + _asks_again(sch, now)
    return _done(db, pid, s, name, said, sch)


def remove(db, pid, s, ip, name, rid):
    """Line rid removed; the doses logged stay."""
    sch = _found(db, pid, s, name, rid, damaged=True)
    with dbm.transaction(db):
        there = mr.remove(db, pid, rid) is not None
        if there:
            _log(db, s, pid, ip, "reminder.delete")
    if not there:
        raise _none(db, pid, s, name)
    return _done(db, pid, s, name, REMOVED, sch)
