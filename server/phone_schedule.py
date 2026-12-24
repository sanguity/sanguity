"""The phone app's schedule of a medication: its lines and what the form shows, and a line added, changed, paused, reminded of
or removed (routes_phone_meds.py). The rules are med_reminders.check's and the stale guard's (stale.py), as the self-hosted
app's (routes_meds.py). What only the page's form has (meds.js mrFields) is here: how a new line starts, and what it refuses
before it sends, in its words. tests/test_phone_schedule.py runs that form beside it.

A line starts at 08:00 with no amount, every day, from today or from the medication's own start when that's later, with Remind
me off. Nothing is read from the medication's directions: what to put is the person's.

A line set or changed on a phone is saved with the phone's own zone, as its times are the phone's clock (phone_reminders.py).

A line whose medication isn't listed any more (its import undone, or hidden) is found by the same name as before, and can only be
removed: it gives no doses until the medication is there again.
"""
import math, re
from datetime import date

from fastapi import HTTPException

from . import activity, db as dbm, med_reminders as mr, phone_meds, settings, stale
from .importers.common import number_text

NO_LINE = "No such reminder."   # as routes_meds
GONE = "This medication isn't listed now: no doses on Today and no reminders until it is"
SAVED, REMOVED = "Schedule saved.", "Removed from the schedule."   # meds.js mrSend, with those of switch()
UNITS = [many for _, many in phone_meds.UNITS.values() if many]
WEEK = [{"id": d, "said": mr.DAY_NAMES[d]} for d in mr.DAYS]
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _refuse(said, field=None):
    return phone_meds.Refused(400, said, field=field)


# ---------------------------------------------------------------- the lines, and what the form shows

class _Schedule:
    """The schedule of the medication the phone names (phone_meds.ref), as saved now. m: the medication, or None when only its
    lines are left."""
    def __init__(self, db, pid, uid, name):
        self.b = phone_meds._Book(db, pid, uid)
        self.m = self.b.med(name)
        self.lines = [r for r in mr.listing(db, pid) if isinstance(r["med"], str) and phone_meds.ref(r["med"]) == name]
        if self.m is None and not self.lines:
            raise phone_meds.Refused(404, phone_meds.NO_MED, field=None, **phone_meds._today(self.b))
        self.key = self.m["key"] if self.m else self.lines[0]["med"]

    def said(self):
        new = _new(self.b, self.m) if self.m and phone_meds._current(self.m) else None
        return {"lines": [self._line(r) for r in self.lines], "new": new, "units": UNITS, "days": WEEK}

    def now(self):
        """What a change answers with, or a refusal of one for what's no longer there."""
        return {**self.said(), **phone_meds._today(self.b)}

    def _line(self, r):
        out = phone_meds._line(self.b, self.m or {}, r)
        ended = out["state"] == "ended"
        can = ["edit"] if not ended or mr.ends(r, self.m)[1] == "until" else []   # the page's buttons (meds.js medReminderSection)
        can += [] if ended else ["pause"] if r["asneeded"] or r["paused"] else ["remind", "pause"]
        if self.m is None:
            can = []
            if not ended:
                out.update(state="unlisted", state_said=GONE)
        return {"id": r["id"], "said": out["said"], "state": out["state"], "state_said": out["state_said"], "can": [*can, "remove"],
                "times": [{"at": at, **_amount(a)} for at, a in zip(r["times"], r["amounts"])], "days": r["days"], "from": r["from"],
                "until": r["until"], "asneeded": r["asneeded"], "usual": _amount(r["dose"]) if r["dose"] else None, "on": r["on"], "paused": r["paused"],
                "was": r["rev"]}


def _amount(a):
    n = (a or {}).get("amount")
    return {"amount": int(n) if n is not None and float(n).is_integer() else n, "unit": (a or {}).get("unit") or ""}


def _new(b, m):
    """A new line's fields as mrFields fills them in; from is None where the medication's start is a day there isn't, as the
    page's date field is then empty."""
    start = max(m.get("start") or "", b.iso)
    try:
        date.fromisoformat(start)
    except ValueError:
        start = None
    return {"times": [{"at": "08:00", "amount": None, "unit": ""}], "days": list(mr.DAYS), "from": start, "until": None, "asneeded": False,
            "usual": None, "on": False, "paused": False}


def lines(db, pid, uid, name):
    """The medication's schedule for person uid; Refused 404 for none so named. Whether they may is the caller's to check
    (main.need)."""
    return _Schedule(db, pid, uid, name).said()


# ---------------------------------------------------------------- the line sent

def _number(v, said):
    """mrNum: an amount as typed, "1,5", or a number; None for none. said: what's refused of any other."""
    if v is None or isinstance(v, str) and not v.strip():
        return None
    n = number_text(v) if isinstance(v, str) else v
    if isinstance(n, bool) or not isinstance(n, (int, float)) or not 0 < n < math.inf:
        raise _refuse(said, "amount")
    return n


def _flag(v):
    if v is not None and not isinstance(v, bool):
        raise _refuse("Send As needed and Remind me as true or false.")
    return bool(v)


def _zone(b):
    try:
        return settings.time_zone(b.zone_name)
    except settings.SettingError:   # a name this system hasn't: none, and its times are the phone's clock all the same
        return ""


def _checked(db, pid, sch, sent, keep=None):
    """(the line as med_reminders.check gives it, its Remind me) of what the form sent: first what the page's form refuses
    itself (mrFields' read), then the engine's rules."""
    need, on = _flag(sent.asneeded), _flag(sent.on)
    times, amounts, usual = [], [], None
    if need:
        given = sent.usual if isinstance(sent.usual, dict) else {}
        usual = {"amount": _number(given.get("amount"), "The usual amount isn't a number above 0."), "unit": given.get("unit")}
    else:
        rows = [(i, t) for i, t in enumerate(sent.times if isinstance(sent.times, list) else [], 1) if not isinstance(t, dict) or t.get("at")]
        if not rows:   # (one left empty is passed over, as on the page)
            raise _refuse("Give at least one time of day.", "times")
        for i, t in rows:
            t = t if isinstance(t, dict) else {}
            at = t.get("at")
            times.append(at if isinstance(at, str) and phone_meds._HM.fullmatch(at) else "")   # ("": check says how to give one)
            amounts.append({"amount": _number(t.get("amount"), f"Amount at time {i} isn't a number above 0."), "unit": t.get("unit")})
    if not sent.days:
        raise _refuse("Pick at least one day.", "days")
    if not (isinstance(sent.start, str) and _DAY.fullmatch(sent.start)):
        raise _refuse("Pick the date it starts from.", "from")
    try:
        r = mr.check(db, pid, sch.key, times, sent.days, sent.start, sent.until, _zone(sch.b), keep, amounts, need, usual)
    except mr.ReminderError as e:
        raise _refuse(str(e), e.field) from None
    return r, on and not need


# ---------------------------------------------------------------- a change

def _log(db, s, pid, ip, change_, r=None):
    activity.log(db, "medication", s, pid, mr.log_detail(change_, r), ip)


def _done(db, pid, s, name, said, was):
    """The answer after a change: the schedule and today as they are now. was: the schedule before it, for the medication whose
    last line went and that isn't listed."""
    try:
        return {**_Schedule(db, pid, s["id"], name).now(), "done_said": said}
    except phone_meds.Refused:
        was.lines = []
        return {**was.now(), "done_said": said}


def _none(db, pid, s, name):
    """Refused 404: a line that isn't there, or is another medication's."""
    return phone_meds.Refused(404, NO_LINE, field=None, **_Schedule(db, pid, s["id"], name).now())


def _found(db, pid, s, name, rid):
    sch = _Schedule(db, pid, s["id"], name)
    if not any(r["id"] == rid for r in sch.lines):
        raise _none(db, pid, s, name)
    return sch


def add(db, pid, s, ip, name, sent):
    """A line added by session s's person."""
    sch = _Schedule(db, pid, s["id"], name)
    r, on = _checked(db, pid, sch, sent)
    with dbm.transaction(db):
        mr.add(db, pid, s, r, on)
        _log(db, s, pid, ip, "reminder.add", r)
    return _done(db, pid, s, name, SAVED, sch)


def change(db, pid, s, ip, name, rid, sent):
    """Line rid replaced by the one sent, whose "was" is the line's as it was shown; saved since, it's refused with what's
    there now."""
    sch = _found(db, pid, s, name, rid)
    r, on = _checked(db, pid, sch, sent, sch.key if sch.m else None)
    try:
        with dbm.transaction(db):
            stale.check(db, "med_reminders", pid, rid, sent.was, mr.REV)
            there = mr.change(db, pid, rid, s, r, on) is not None
            if there:
                _log(db, s, pid, ip, "reminder.change", r)
    except HTTPException as e:
        if e.status_code != 409:
            raise
        raise phone_meds.Refused(409, e.detail, field=None, **_Schedule(db, pid, s["id"], name).now()) from None
    if not there:
        raise _none(db, pid, s, name)
    return _done(db, pid, s, name, SAVED, sch)


def switch(db, pid, s, ip, name, rid, on, paused):
    """Line rid's Remind me turned on or off, or the line paused or resumed."""
    if on is None and paused is None or not all(x is None or isinstance(x, bool) for x in (on, paused)):
        raise _refuse("Say on or paused.")
    sch = _found(db, pid, s, name, rid)
    with dbm.transaction(db):
        there = mr.change(db, pid, rid, s, active=on, paused=paused) is not None
        if there and on is not None:
            _log(db, s, pid, ip, "reminder.on" if on else "reminder.off")
        if there and paused is not None:
            _log(db, s, pid, ip, "reminder.pause" if paused else "reminder.resume")
    if not there:
        raise _none(db, pid, s, name)
    said = ("Remind me on." if on else "Remind me off.") if paused is None \
        else "Paused: its doses leave Today and the counts." if paused else "Resumed: its doses are on Today again."
    return _done(db, pid, s, name, said, sch)


def remove(db, pid, s, ip, name, rid):
    """Line rid removed; the doses logged stay."""
    sch = _found(db, pid, s, name, rid)
    with dbm.transaction(db):
        there = mr.remove(db, pid, rid) is not None
        if there:
            _log(db, s, pid, ip, "reminder.delete")
    if not there:
        raise _none(db, pid, s, name)
    return _done(db, pid, s, name, REMOVED, sch)
