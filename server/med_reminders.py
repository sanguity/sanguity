"""A medication's schedule (#1094), and its reminders through the calendar feed (#162): for a current medication, the
people who keep the profile (owners and editors) set its schedule as one or more lines, each with its times of day
and the amount at each (2 tablets at 08:00, 1 at 20:00, any number a day, two at one time if need be), which days, from
and until; or a line As needed, with no times (doses logged when taken, its usual amount said). Several lines make one
medication's schedule: every day at 08:00, and Mondays and Fridays at 20:00 (the owner, on #1094). Today lists each
dose a line gives that day (medlog.js), and the counts are of those (med_log.schedule_counts). Remind me on a line
(its remind column) puts each of its times in the calendar feed (#51, calendar.py) as a recurring event, with the
amounts, so the person's own calendar app does the reminding; nothing is sent unless notifications to the install's
own server are set up (notify.py, #1130: "a dose is due", nothing more). A line paused (its
paused column; the owner, on #1090) is kept with its times and days to resume: until then it gives no dose on Today
or in any count (med_log.scheduled), and is in no calendar. A change to a line's times, amounts or days counts
from the day it's made: the days before keep what it gave, as a line that ended (counted_from).

A line belongs to the profile, never to an import (schema version 33, med_reminders; version 47 made each reminder a
line, its "active" Remind me, and one that was off a paused line): it finds its medication by the medication's grouping key (medications.med_key), so
undoing or re-importing the records keeps it, and it finds its medication again when the same one is imported later.
Its body is encrypted: {med: the key, name: what the medication was called when it was set, times: ["08:00", ...]
(in order, a time twice for two doses then), amounts: [{amount: a number or None, unit: "tablets"}, ...] (one for each
time; a reminder from before #1094 has none: no amount), days: ["mo", ...] (all seven: every day), from: YYYY-MM-DD,
until: YYYY-MM-DD or None, tz: an IANA zone, or "" for none, asneeded: true for As needed (no times), dose: its usual
amount {amount, unit} or None}.

When it ends, as the feed says it: on its own until day; or, sooner, on the day the records say the medication
stopped (medications.history's "stop"): a medication that stops in the records ends its schedule, and the page says
so where the line is listed. A line whose medication isn't in the records any more (its import undone) is left out
of the feed until it is. With Remind me off, it is in no calendar, but still the schedule.

Times are wall-clock times in the line's own zone, the time zone of the person who set it (their Settings → Dates
and times, #42, or their browser's): "08:00 every day" stays at 08:00 when the clocks change. The feed writes them
as DTSTART;TZID=<zone> with a VTIMEZONE made from this server's time zone database (vtimezone()), because RFC 5545
expands a recurrence in its DTSTART's local time (3.3.10) and requires a VTIMEZONE for every TZID used (3.6.5); UNTIL
is then in UTC (3.3.10). A zone this server doesn't know (no tz database) gives floating local times instead
(3.3.5, form #1), with a floating UNTIL, which calendar apps show as written.
On a phone (phone mode) the phone app's Today and reminders take the times as the phone's own clock, whatever a line's zone
(phone_reminders.py).
"""
import json, math, re
from datetime import date, datetime, time as Time, timedelta, timezone
from decimal import Decimal

from . import bidi, calendar, clock, config, crypto, med_log, medications, stale

DAYS = ("mo", "tu", "we", "th", "fr", "sa", "su")   # Python's weekday() order; RFC 5545's BYDAY names, upper case
DAY_NAMES = {"mo": "Mon", "tu": "Tue", "we": "Wed", "th": "Thu", "fr": "Fri", "sa": "Sat", "su": "Sun"}
TIMES_MAX = 24        # doses a day on one line
UNIT_MAX = 40
AMOUNT_MAX = 100000
KEPT = 6              # (phone mode) decimals an amount can have: one with more is refused, never rounded
AMOUNT_MIN = 0.000001   # (a smaller one the page would write as 1e-7)
REMINDER_MINUTES = 15   # how long each event lasts in a calendar: a short mark, not a block of time
_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ReminderError(ValueError):
    """Something about a reminder that can't be saved, said for the person who set it. field: what of the line it's about
    ("times", "amount", "days", "from" or "until"), or None (the phone app's form shows it there, phone_schedule.py)."""
    def __init__(self, said, field=None):
        super().__init__(said)
        self.field = field


def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _date(v, what):
    if not isinstance(v, str) or not _DAY.match(v):
        raise ReminderError(f"Give the {what} date as YYYY-MM-DD.", what)
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise ReminderError(f"The {what} date doesn't exist.", what) from None
    if not calendar.within(d):   # (#1217) one from 0001-01-01 or until 9999-12-31: every feed answered 500
        raise ReminderError(f"The {what} date must be {calendar.WITHIN}.", what)
    return d


def current(db, pid):
    """{key: medication} of the profile's medications (medications.history, edits applied), each with "current"
    (medications.current)."""
    from . import records
    body = records.served(db, pid)
    meds = (json.loads(body).get("medications") or []) if body else []
    out = {}
    for m in meds:
        if isinstance(m, dict) and m.get("key"):
            out[m["key"]] = {**m, "current": medications.current(m, clock.today().isoformat())}
    return out


def over(n):
    """(phone mode) Whether the number n has more decimals than an amount can have there (KEPT)."""
    return config.PHONE and round(float(n), KEPT) != n


def amount(v, what="amount", kept=False):
    """{amount, unit} as kept: amount a number above 0 as it was given, never rounded (#2115: 0.00025 mg was kept as
    0.0003), None: none given; unit up to UNIT_MAX characters; or ReminderError. v: {amount, unit}, or None. kept: an
    export's, as it was kept, so 0 too (one under 0.00005 was rounded to it)."""
    v = v if isinstance(v, dict) else {}
    n, unit = v.get("amount"), v.get("unit")
    if n is not None and (isinstance(n, bool) or not isinstance(n, (int, float)) or not (0 < n <= AMOUNT_MAX or kept and n == 0)):
        raise ReminderError(f"Give the {what} as a number above 0.", "amount")
    if n is not None and 0 < n < AMOUNT_MIN:
        raise ReminderError(f"The {what} must be at least {number(AMOUNT_MIN)}.", "amount")
    if unit is not None and not isinstance(unit, str):
        raise ReminderError("Give the unit as words: tablets, ml.", "amount")
    if n is not None and over(n):
        raise ReminderError(f"The {what} has more decimals than are kept ({KEPT}).", "amount")
    unit = " ".join((unit or "").split())
    if len(unit) > UNIT_MAX:
        raise ReminderError(f"The unit is too long (at most {UNIT_MAX} characters).", "amount")
    return {"amount": None if n is None else float(n), "unit": unit}


def number(n):
    """A number written out in full, as the page writes it (doserow.js mrAmt): "0.00004", "1234.567", "2"."""
    s = format(Decimal(repr(float(n))), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def said(a):
    """"2 tablets", "0.5 ml", or "" with no amount."""
    if not a or a.get("amount") is None:
        return ""
    return f"{number(a['amount'])} {a.get('unit') or ''}".strip()


def together(amounts):
    """The doses at one time, said: "2 tablets"; "1 tablet and 5 ml"; two alike "2 doses of 1 tablet" (not "1 tablet
    and 1 tablet"), "2 doses" with none given; "1 tablet and a dose without an amount" (#2115); "" for one with none.
    amounts: said() of each."""
    if len(amounts) > 1 and len(set(amounts)) == 1:
        return f"{len(amounts)} doses" + (f" of {amounts[0]}" if amounts[0] else "")
    none = amounts.count("")
    return " and ".join([a for a in amounts if a]
                        + ([f"{none} doses without an amount" if none > 1 else "a dose without an amount"] if none and len(amounts) > 1 else []))


def line(times, amounts, days, start, until, asneeded=False, dose=None, kept=False):
    """A schedule line's times (in order, with their amounts), days, from, until, As needed and its usual amount, as
    kept; or ReminderError. kept: an export's (amount)."""
    if asneeded:
        times, amounts = [], []
    elif not isinstance(times, list) or not times:
        raise ReminderError("Give at least one time of day.", "times")
    if not all(isinstance(t, str) and _TIME.match(t) for t in times):
        raise ReminderError("Give each time as HH:MM, on a 24-hour clock.", "times")
    if len(times) > TIMES_MAX:
        raise ReminderError(f"At most {TIMES_MAX} times a day.", "times")
    if amounts is None:
        amounts = [None] * len(times)
    if not isinstance(amounts, list) or len(amounts) != len(times):
        raise ReminderError("Give an amount, or none, for each time.", "amount")
    pairs = sorted(zip(times, (amount(x, kept=kept) for x in amounts)), key=lambda p: p[0])   # stable: two at a time keep their order
    if not isinstance(days, list) or not days or not all(d in DAYS for d in days):
        raise ReminderError("Pick at least one day of the week.", "days")
    a = _date(start, "from")
    b = _date(until, "until") if until else None
    if b and b < a:
        raise ReminderError("The until date is before the from date.", "until")
    usual = amount(dose, "usual amount", kept) if asneeded and dose else None
    return {"times": [t for t, _ in pairs], "amounts": [x for _, x in pairs], "days": [d for d in DAYS if d in days],
            "from": a.isoformat(), "until": b.isoformat() if b else None, "asneeded": bool(asneeded),
            "dose": usual if usual and (usual["amount"] is not None or usual["unit"]) else None}


def check(db, pid, med, times, days, start, until, tz, keep_med=None, amounts=None, asneeded=False, dose=None):
    """The schedule line as stored, or ReminderError. med: the medication's key; it must be a current medication of the
    profile, or keep_med (the line's own, when it is changed after the records said it stopped)."""
    from . import settings
    meds = current(db, pid)
    m = meds.get(med) if isinstance(med, str) else None
    if med != keep_med and not (m and m["current"]):
        raise ReminderError("A schedule is for a medication the records list as current. Pick one from this profile's medications.")
    ln = line(times, amounts, days, start, until, asneeded, dose)
    tz = tz or ""
    if tz:
        try:
            settings.time_zone(tz)
        except settings.SettingError as x:
            raise ReminderError(str(x)) from None
    name = (m or {}).get("name") or med
    return {"med": med, "name": str(name)[:300], **ln, "tz": tz}


def add(db, pid, who, r, active=True):
    from . import db as dbm, records
    rid = db.execute("""INSERT INTO med_reminders(profile_id, body, remind, created_by, created_name, created)
                        VALUES(?, ?, ?, ?, ?, ?)""", (pid, _enc(r), int(bool(active)), who["id"], who["username"], dbm.now())).lastrowid
    records._bump(db, pid)
    return rid


def get(db, pid, rid):
    r = db.execute("SELECT body, remind, paused FROM med_reminders WHERE id=? AND profile_id=?", (rid, pid)).fetchone()
    return {**json.loads(crypto.dec(r["body"])), "on": bool(r["remind"]), "paused": bool(r["paused"])} if r else None


def body(db, pid, rid):
    """A line's body alone, as kept, or None."""
    return {k: v for k, v in was.items() if k not in ("on", "paused")} if (was := get(db, pid, rid)) else None


def change(db, pid, rid, who, r=None, active=None, paused=None):
    """Replace a line with a checked one, turn its Remind me on or off, and/or pause or resume it. Returns what it
    was, or None."""
    from . import db as dbm, records
    was = get(db, pid, rid)
    if was is None:
        return None
    body = _enc(r) if r is not None else None
    db.execute("""UPDATE med_reminders SET body=COALESCE(?, body), remind=COALESCE(?, remind), paused=COALESCE(?, paused),
                  changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?""",
               (body, None if active is None else int(bool(active)), None if paused is None else int(bool(paused)),
                who["id"], who["username"], dbm.now(), rid, pid))
    records._bump(db, pid)
    return was


def _gives(r):
    """What a line gives on its days: its times with their amounts, and the days; None for As needed, which gives none."""
    if r.get("asneeded"):
        return None
    times, amounts = r.get("times") or [], r.get("amounts")
    if not isinstance(amounts, list) or len(amounts) != len(times):
        amounts = [None] * len(times)
    none = {"amount": None, "unit": ""}
    return [(t, {**none, **(a or {})}) for t, a in zip(times, amounts)], sorted(r.get("days") or DAYS)


def earlier(db, pid, rid, was):
    """(#2137) The lines keeping the days before the changes already made to line rid (keep_before), oldest first: of its
    medication, made when it was by whoever made it (as an export knows them), changed since, as keep_before writes them (one
    the person set, in the same second, isn't), and ended before it starts. was: the line."""
    made = "SELECT created, COALESCE(created_name, '') FROM med_reminders WHERE id=? AND profile_id=?"
    at = tuple(db.execute(made, (rid, pid)).fetchone() or ())
    return [x for x in listing(db, pid) if x["id"] != rid and x["med"] == was.get("med") and (x["at"], x["by"] or "") == at
            and x["changed"] and x["from"] and x["until"] and x["until"] < (was.get("from") or "")]


def logged_today(db, pid, was, today, meds, sent, kept=(), read=None, matched=None):
    """Whether a dose of a line's medication is logged today that is one of the line's, or none of another's: matched as
    Today matches them (med_log.match), an As needed one aside. An As needed line has none of its own to be asked for
    twice: never. kept: the lines keeping its days before (earlier()): one that gives today, after a change made today, is
    the line's too (#2137). was: the line (get()'s); today: a date, on its clock; meds: current()'s; sent: the phone's doses, on
    its clock (med_log.phone_doses). read, matched (phone mode, phone_zones.py): the typed doses as the phone reads them, and
    what's asked in match's place."""
    from . import med_log, medications
    med, zone, iso = was.get("med"), _zone(was.get("tz")), today.isoformat()
    kept = [x for x in kept if not x["asneeded"] and x["from"] <= iso <= x["until"]]
    if was.get("asneeded") and not kept:
        return False
    times = {t for x in (was, *kept) for t in x.get("times") or ()}
    m, days = meds.get(med) or {}, [today + timedelta(days=n) for n in (-1, 0, 1)]
    lines = [x for x in listing(db, pid) if x["med"] == med]
    sched = [(f"{d.isoformat()}T{t}", a) for d in days for t, a in med_log.scheduled(lines, d, m.get("stop"), medications.gaps(m), m.get("start"), m.get("ended"), m.get("ended_by"))]
    of, doses = med_log.phone_med(meds.values()), []
    for d in (read or list)(med_log.listing(db, pid)):
        if d["med"] == med:
            z = _zone(d["tz"])
            if zone is not None and z is not None and z is not zone:   # logged on another clock: read on the line's
                d = {**d, "t": datetime.strptime(d["t"], "%Y-%m-%dT%H:%M").replace(tzinfo=z).astimezone(zone).strftime("%Y-%m-%dT%H:%M")}
            doses.append(d)
    near = {d.isoformat() for d in days}
    doses += [d for d in sent if d["t"][:10] in near and of(d["name"], d["t"][:10]) == med]
    got, other = (matched or med_log.match)(sched, [d for d in doses if d["t"][:10] in near])
    return any(d and at[:10] == iso and at[11:] in times for (at, _), d in zip(sched, got)) \
        or any(d["t"][:10] == iso and not d.get("asneeded") for d in other)


def after_kept(r, today, logged, kept):
    """(#2137) A changed line r and the lines keeping the days before its earlier changes (earlier()), so no day is given
    by both: (r, [(id, its until now, or None: nothing left of it)] of those that end sooner). The days before today, and
    today with a dose of it logged, keep what they gave: r starts after them, whatever From is given; from then on the
    days are r's. ReminderError when r would end before it starts."""
    last = max((x["until"] for x in kept), default="")
    if r["from"] > last:
        return r, []
    keep = min(last, (today - timedelta(days=not logged)).isoformat())
    start = max(r["from"], (date.fromisoformat(keep) + timedelta(days=1)).isoformat())
    if r["until"] and r["until"] < start:
        raise ReminderError("The days before this one starts keep the schedule they had, so its until date can't be before it starts. To end it sooner, remove it.")
    before = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    return {**r, "from": start}, [(x["id"], before if x["from"] <= before else None) for x in kept if x["until"] > before]


def counted_from(was, r, today, logged=False):
    """A change to a line counts from the day it's made: (the line as it was for the days before, or None; the line as
    kept from then on). was: the line before (get()'s); r: as changed (check()'s, then after_kept()'s); today: a date. Its times, amounts or
    days changed, the days before keep what it gave, as a line of their own that ended, so what was scheduled then, the
    doses taken of those and the supply count stay as they were. The new line starts today, or on its From when that was
    moved later (a change dated by the person). logged: a dose of today's is logged already (logged_today): today keeps the
    line as it was, whatever From is given, and the new one starts tomorrow, so no one is asked for that dose again at a
    new time, and those of today still open stay where they were. An As needed line given times ends the same way, paused or
    not: nothing was scheduled in its days. Changed in place: a line still to begin, or begun today, one with times that's paused (it
    counts none), and one given an until before the change."""
    start = was.get("from")
    if start and start > today.isoformat():
        return None, r
    if not start or was.get("paused") and not was.get("asneeded") or _gives(was) == _gives(r):
        return None, r
    day = r["from"] if r["from"] > start else today.isoformat()
    if logged and day <= today.isoformat() and not (r["until"] and r["until"] < today.isoformat()):
        day = (today + timedelta(days=1)).isoformat()
        if r["until"] and r["until"] < day:   # it ends today: today as it was, and nothing after
            return None, {**r, **{k: was.get(k) for k in ("times", "amounts", "days", "asneeded", "dose")}, "from": start}
    if start >= day or (r["until"] and r["until"] < day):
        return None, r
    last = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    before = {**{k: v for k, v in was.items() if k not in ("on", "paused")},
              "from": min(start, r["from"]), "until": min(was.get("until") or last, last)}
    return before, {**r, "from": day}


def today_of(db, uid, tz):
    """The day it is on a line's own clock (tz), or on the person's when it has none."""
    from . import settings
    zone = _zone(tz)
    return clock.now(zone).date() if zone is not None else settings.local_now(db, uid).date()


def keep_before(db, pid, rid, who, before, on):
    """The days before a change to line rid (counted_from()'s first), kept as a line of their own, set by whoever set
    rid. on: the change's Remind me, which counts at once: today may be one of them. Call inside the transaction that changes it. -> its id"""
    from . import db as dbm
    return db.execute("""INSERT INTO med_reminders(profile_id, body, remind, paused, created_by, created_name, created,
                                                   changed_by, changed_name, changed)
                         SELECT profile_id, ?, ?, 0, created_by, created_name, created, ?, ?, ? FROM med_reminders
                         WHERE id=? AND profile_id=?""",
                      (_enc(before), int(bool(on)), who["id"], who["username"], dbm.now(), rid, pid)).lastrowid


def remove(db, pid, rid):
    """The line as it was, now gone, or None. A phone's goes unread ({}), as it may be there to be removed because nothing can
    read it (listing)."""
    from . import records
    if config.PHONE:
        was = {} if db.execute("SELECT 1 FROM med_reminders WHERE id=? AND profile_id=?", (rid, pid)).fetchone() else None
    else:
        was = get(db, pid, rid)
    if was is not None:
        db.execute("DELETE FROM med_reminders WHERE id=? AND profile_id=?", (rid, pid))
        records._bump(db, pid)
    return was


RESUMED_MAX = 50   # the times a line was turned on again that are kept
KNOWN = ("resumed", "answered")   # what a line keeps of being set or turned on (turned_on)
REV = ("remind", "paused")   # (#1563) what a line's version takes besides its body: Remind me and paused, set alone


# what reading damaged data raises: never SQLite's own errors nor the disk's, which are no line's fault
UNREAD = (crypto.KeyError_, ValueError, TypeError, AttributeError, LookupError, ArithmeticError, RecursionError)


def fit(r):
    """Raises ValueError for a line (listing's) no form here would have saved, as damaged data may hold. A day there isn't, as an
    imported file's 2031-02-30, is let through: it's read by its text."""
    def amount_(a):
        n = a.get("amount") if isinstance(a, dict) else ""
        return (n is None or isinstance(n, (int, float)) and math.isfinite(n)) and isinstance(a.get("unit") or "", str)
    if not (isinstance(r["med"], str) and isinstance(r["name"], str) and isinstance(r["tz"], str)
            and isinstance(r["times"], list) and (r["times"] or r["asneeded"]) and all(isinstance(t, str) and _TIME.fullmatch(t) for t in r["times"])
            and isinstance(r["days"], list) and all(d in DAYS for d in r["days"])
            and all(isinstance(d, str) and _DAY.fullmatch(d) for d in (r["from"], *([r["until"]] if r["until"] else [])))
            and all(a is None or amount_(a) for a in (*r["amounts"], r["dose"]))):
        raise ValueError("not a schedule line")


def _whose(body):
    """The medication of a line that can't be used, or None where that can't be read either."""
    try:
        med = json.loads(crypto.dec(body))["med"]
    except UNREAD:
        return None
    return med if isinstance(med, str) else None


def listing(db, pid, ids=None, damaged=None, strict=False):
    """The profile's schedule lines, oldest first: {id, med, name, times, amounts, days, from, until, tz, asneeded, dose,
    on (Remind me), paused, by, at, changed, changed_by, rev}. ids: only those lines (a change's reply carries the one it
    changed, #271). One from before #1094 is read as it reminded: its times with no amounts. rev: its version (stale.py,
    #1563), sent back with a change. On a phone one that can't be read, or is no line, is left out, so the others are there, and
    put in damaged (a list) as {id, med: None where that isn't known}; strict: it raises instead, as on a server."""
    out, pass_over = [], config.PHONE and not strict
    only = "" if ids is None else f" AND id IN ({','.join('?' * len(ids))})"
    for r in db.execute(f"""SELECT id, body, remind, paused, created_by, created_name, created, changed_name, changed FROM med_reminders
                           WHERE profile_id=?{only} ORDER BY id""", (pid, *(ids or ()))):
        try:
            x = _read(r)
            if pass_over:
                fit(x)
        except UNREAD:
            if not pass_over:
                raise
            if damaged is not None:
                damaged.append({"id": r["id"], "med": _whose(r["body"])})
            continue
        out.append(x)
    return out


def _read(r):
    b = json.loads(crypto.dec(r["body"]))
    times = b.get("times") or []
    amounts = b.get("amounts") if isinstance(b.get("amounts"), list) and len(b["amounts"]) == len(times) else None
    return {"id": r["id"], "med": b.get("med"), "name": b.get("name") or "", "times": times,
            "amounts": amounts or [{"amount": None, "unit": ""} for _ in times],
            "days": b.get("days") or list(DAYS), "from": b.get("from"), "until": b.get("until"), "tz": b.get("tz") or "",
            "asneeded": bool(b.get("asneeded")), "dose": b.get("dose") or None, **{k: b[k] for k in KNOWN if b.get(k)},
            "on": bool(r["remind"]), "paused": bool(r["paused"]), "by": r["created_name"], "at": r["created"], "changed": r["changed"],
            "changed_by": r["changed_name"], "rev": stale.rev(r, REV), **med_log.filed(r)}


def log_detail(change_, r=None):
    """What the activity log keeps: what was done and how many times a day, never the medication or the amounts."""
    return {"change": change_, **({"times": len(r.get("times") or [])} if r else {})}


def begins(r, med):
    """(#1412) The first day a line runs: its from, or the day its medication starts (med's "start", from
    medications.history) when that's later: a schedule set ahead of a medication's start gives nothing before it."""
    start = (med or {}).get("start")
    return start if start and start > r["from"] else r["from"]   # (by their text: an imported 2031-02-30 orders right too)


def _real(day):
    """The day a "YYYY-MM-DD" names, or the first real day after it when it names none (an imported file's
    2031-02-30: 2031-03-01), as the counts read it, by its text; None after 9999."""
    y, mo, d = (int(x) for x in day[:10].split("-"))
    if y < 1:
        return date.min
    if mo < 1:
        mo, d = 1, 1
    if mo > 12:
        y, mo, d = y + 1, 1, 1
    try:
        return date(y, mo, max(d, 1))
    except ValueError:   # past its month's last day, or the year 10000
        try:
            return date(y + mo // 12, mo % 12 + 1, 1)
        except ValueError:
            return None


def _real_last(day):
    """The last real day of a time that ends on a "YYYY-MM-DD", itself or the one before it when it names none (2031-02-30:
    2031-02-28), as the counts read it, by its text; the calendar's last after 9999."""
    d = _real(day)
    if d is None:
        return date.max
    return d if d == date.min or d.isoformat() == day[:10] else d - timedelta(days=1)


def ends(r, med):
    """(the last day a reminder runs, why: "until" | "stopped") or (None, None) while it has no end. med: its
    medication from medications.history (its "stop": the day the records say it stopped; "ended": the day they stopped
    its latest listing, an earlier one active still, which ends a line until someone turns it on: stopped_on)."""
    med = med or {}
    stop = min((d for d in (med.get("stop"), stopped_on(r, med)) if d), default=None)
    until = r.get("until")
    if stop and (not until or stop < until):
        return stop, "stopped"
    return (until, "until") if until else (None, None)


def stopped_on(r, med):
    """The day a line ends because a listing of its medication stopped while an earlier one goes on, or None where it doesn't.

    The rule. A line keeps what the records said when someone last set it, changed it or turned it on ("answered",
    medications.as_known): the day of their latest record, and the strengths taken then, each with its planned end
    and the day of an earlier stop. Once the latest listing has stopped (med's "ended"), the line ends if any listing's stop
    is news to that: one that a record dated later says, or that ends a strength taken then. So it goes on past
    - a stop known then, said again or its end moved, and an older record's of a strength not taken then, whenever it arrives;
    - an end planned then, when it comes as planned, or later; also where its record then says Completed (medications'
      FINISHED) with that end or a later one. A record that says Stopped isn't that: it reads the same whether it came
      before the planned end or after;
    - a stop whose record gives its day, one before the line begins, of a strength not taken then, whenever it arrives (a
      record that says it stopped and not when may be of a stop since);
    - a record gone, as what is left was known.
    A listing with a later one still taken hasn't ended anything yet, nor has one with a later record of its strength.
    One record that said stopped, then active, then stopped again, with nothing pressed between, can't be told from one
    left as it was: the line goes on, and is listed as on. A line nobody set or changed since this was kept ends with the
    latest listing's stop, whatever it is. (www/js/meds.js mrStoppedOn is the same.)"""
    ended, known = (med or {}).get("ended"), r.get("answered")
    if not ended or not known:
        return ended or None
    return min((s["day"] for s in med.get("ended_by") or [{"day": ended, "record": ended}] if _news(s, known, r.get("from"))), default=None)


def _news(s, known, begins):
    """Whether a listing's stop (one of medications._stops()) isn't in what a line that begins that day keeps (stopped_on)."""
    later, taken = s["record"] > known["latest"], [t for t in known["taken"] if t["strength"] == s.get("strength")]
    if s.get("end") and any(t["end"] and (t["end"] == s["end"] or not later and t["end"] < s["end"]) for t in taken):
        return False
    if not taken and begins and s.get("dated") and s["day"] < begins:
        return False
    return later or any(s["record"] > (t["stopped"] or "") for t in taken)


def runs_on(r, med):
    """Whether a line goes on though its medication's latest listing stopped, or has its end planned (med's "ended")."""
    return bool((med or {}).get("ended")) and stopped_on(r, med) is None


def turned_on(r, med, day):
    """Line r (its body) as someone sets it, changes it or turns it on, on day (None: a new line): "answered" is what the
    records say now (stopped_on), in place of what it kept before, and one that had ended runs again from that day:
    "resumed" gets [the day it ended, day], between which it gave nothing. r itself when the records don't list its medication."""
    known = medications.as_known(med or {}, day or clock.today().isoformat())
    if not known:
        return r
    ended = stopped_on(r, med)
    return {**r, "answered": known,
            **({"resumed": [*(r.get("resumed") or []), [ended, day]][-RESUMED_MAX:]} if day and ended and ended < day else {})}


def on_today(m, lines, started, iso):
    """Those of lines (medication m's schedule, its paused ones left out) that Today and Household list the doses of
    on a day (iso; meds.js mrToday): all of a current medication that has started; of one its source only no longer lists,
    or on its last day, the timed ones with Remind me on, as their reminders go out (notify._open_doses), but none once
    Stopped taking is pressed that day (stopped_at), or it's on hold by the person's word (medications.held); of any other, none. m: with "unlisted" (medications.unlisted, of the
    listing it's known by)."""
    if started:
        return list(lines)
    if m.get("held") or not (m.get("unlisted") or m.get("stop") == iso) or stopped_at(m) is not None:
        return []
    return [r for r in lines if r.get("on") and not r.get("asneeded")]


def off(r, iso):
    """Whether a day is between the one a line ended and the one it was turned on again: it gives nothing."""
    return any(b and a < iso < b for a, b in r.get("resumed") or ())


def stopped_at(med):
    """The moment (epoch seconds) Stopped taking was pressed for the day med stopped, whatever a line's clock: its lines
    remind of nothing after it. None where the stop was given ahead (its last day's doses are still to be taken), or comes
    from the records or Edit, which give a day alone."""
    marked = ((med or {}).get("own") or (med or {}).get("change") or {}).get("marked") or {}
    day, at = marked.get("day"), marked.get("at")
    if not day or day != (med or {}).get("stop") or marked.get("ahead") or not isinstance(at, (int, float)):
        return None
    return at


# ---------------------------------------------------------------- iCalendar (RFC 5545): recurrence and VTIMEZONE

def _zone(name):
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:   # no tz database here, or a name it doesn't have
        return None


def _offset(td):
    """A UTC offset as TZOFFSETFROM/TO write it (3.3.14): +HHMM, or +HHMMSS when it has seconds."""
    s = int(td.total_seconds())
    sign, s = ("-" if s < 0 else "+"), abs(s)
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{sign}{h:02d}{m:02d}" + (f"{sec:02d}" if sec else "")


def transitions(zone, y0, y1):
    """The zone's changes of UTC offset from the start of y0 to the end of y1: [(instant UTC, offset before, offset
    after, name after, daylight after)], found day by day, then to the second."""
    out = []
    t = datetime(y0, 1, 1, tzinfo=timezone.utc)
    end = datetime(y1 + 1, 1, 1, tzinfo=timezone.utc)
    prev = t.astimezone(zone).utcoffset()
    while t < end:
        n = t + timedelta(days=1)
        off = n.astimezone(zone).utcoffset()
        if off != prev:
            lo, hi = int(t.timestamp()), int(n.timestamp())
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if datetime.fromtimestamp(mid, timezone.utc).astimezone(zone).utcoffset() == prev:
                    lo = mid
                else:
                    hi = mid
            at = datetime.fromtimestamp(hi, timezone.utc).astimezone(zone)
            out.append((datetime.fromtimestamp(hi, timezone.utc), prev, off, at.tzname() or "", bool(at.dst())))
            prev = off
        t = n
    return out


def _rule(local):
    """The yearly rule a local onset follows as RRULE parts: its month and its weekday counted from the start of the
    month (1-4) or, when it is the month's last such weekday, from the end (-1)."""
    nxt = local + timedelta(days=7)
    nth = -1 if nxt.month != local.month else (local.day - 1) // 7 + 1
    return (local.month, nth, DAYS[local.weekday()].upper(), local.time())


def vtimezone(name, y0, y1):
    """A VTIMEZONE (as content lines) for the zone over the years y0 to y1, from this server's tz database; None for
    a zone it doesn't know. Each run of yearly changes that follow one rule (the US's second Sunday in March, the EU's
    last Sunday in October...) is one STANDARD or DAYLIGHT observance with an RRULE: the last run of each goes on with
    no end, an earlier one ends (UNTIL) at its last change, as when a country's rules changed. Changes that follow no
    yearly rule are an observance each. A zone with no changes in those years is one STANDARD observance."""
    zone = _zone(name)
    if zone is None:
        return None
    lines = ["BEGIN:VTIMEZONE", "TZID:" + name]
    trs = transitions(zone, y0 - 1, y1)   # from the year before, so an observance starts before the first event
    if not trs:
        at = datetime(y0, 1, 1, 12, tzinfo=timezone.utc).astimezone(zone)
        off = _offset(at.utcoffset())
        lines += ["BEGIN:STANDARD", "DTSTART:19700101T000000", "TZOFFSETFROM:" + off, "TZOFFSETTO:" + off]
        lines += (["TZNAME:" + at.tzname()] if at.tzname() else []) + ["END:STANDARD", "END:VTIMEZONE"]
        return lines
    runs = []   # [(kind key, rule, [onsets...])]: consecutive yearly changes with the same offsets, name and rule
    for when, before, after, tzname, dst in trs:
        local = (when + before).replace(tzinfo=None)   # the onset in the offset before it (3.6.5: DTSTART is local)
        key, rule = (dst, before, after, tzname), _rule(local)
        last = next((r for r in reversed(runs) if r[0] == key), None)
        if last and last[1] == rule and last[2][-1][1].year == local.year - 1:
            last[2].append((when, local))
        else:
            runs.append((key, rule, [(when, local)]))
    final = {}   # each kind's last run: open-ended when it reaches the last year scanned
    for i, r in enumerate(runs):
        final[r[0]] = i
    for i, ((dst, before, after, tzname), (month, nth, wd, _), onsets) in enumerate(runs):
        comp = "DAYLIGHT" if dst else "STANDARD"
        lines += ["BEGIN:" + comp, "DTSTART:" + onsets[0][1].strftime("%Y%m%dT%H%M%S"),
                  "TZOFFSETFROM:" + _offset(before), "TZOFFSETTO:" + _offset(after)]
        if len(onsets) > 1:
            rr = f"RRULE:FREQ=YEARLY;BYMONTH={month};BYDAY={nth}{wd}"
            if not (final[(dst, before, after, tzname)] == i and onsets[-1][1].year >= y1):
                rr += ";UNTIL=" + onsets[-1][0].strftime("%Y%m%dT%H%M%SZ")
            lines.append(rr)
        if tzname:
            lines.append("TZNAME:" + tzname)
        lines.append("END:" + comp)
    return lines + ["END:VTIMEZONE"]


def first_day(start, days):
    """The first day on or after start that is one of the days: where the recurrence starts, so DTSTART is one of
    its own instances (3.8.5.3: a DTSTART not synchronized with its rule gives an undefined set)."""
    want = {DAYS.index(d) for d in days}
    for i in range(7):
        d = start + timedelta(days=i)
        if d.weekday() in want:
            return d
    return start


def recurrence(r, at, last_day, zone, first=None):
    """[DTSTART, DTEND, RRULE] content lines of one time of day of a reminder, or None when it never happens (its end
    is before its first day). at: "HH:MM"; last_day: date or None; zone: ZoneInfo, or None for floating times; first:
    a date it starts on instead of its from, when later (a time the medication was taken again, #1161)."""
    days = r.get("days") or list(DAYS)
    # (#1217) a line kept from a year like 0001, before such dates were refused: from the first day one may be typed;
    # one starting after the calendar's last day (restored from 9999-12-31) never happens in it
    begin = max(date.fromisoformat(r["from"]), first or date.min, calendar.FIRST_DAY)
    if begin > calendar.LAST_DAY:
        return None
    if last_day and last_day > calendar.LAST_DAY:   # (#1217) a medication's end of 9999-12-31, meant as none: its UNTIL in UTC could be past the last day there is
        last_day = None
    d0 = first_day(begin, days)
    if last_day and last_day < d0:
        return None
    h, m = (int(x) for x in at.split(":"))
    start = datetime.combine(d0, Time(h, m))
    end = start + timedelta(minutes=REMINDER_MINUTES)
    fmt = "%Y%m%dT%H%M%S"
    if zone is not None:
        tzid = ";TZID=" + r["tz"]
        out = ["DTSTART" + tzid + ":" + start.strftime(fmt), "DTEND" + tzid + ":" + end.strftime(fmt)]
    else:
        out = ["DTSTART:" + start.strftime(fmt), "DTEND:" + end.strftime(fmt)]
    rule = "RRULE:FREQ=DAILY" if len(days) == 7 else "RRULE:FREQ=WEEKLY;BYDAY=" + ",".join(d.upper() for d in days)
    if last_day:
        stop = datetime.combine(last_day, Time(23, 59, 59))   # every instance on the last day is in
        if zone is not None:   # with a TZID, UNTIL is UTC (3.3.10)
            rule += ";UNTIL=" + stop.replace(tzinfo=zone).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        else:   # floating DTSTART: a floating UNTIL
            rule += ";UNTIL=" + stop.strftime(fmt)
    return out + [rule]


def _feed_name(text):
    """Medication text for a Full calendar feed summary: direction and C0/C1 control characters removed, spaces collapsed."""
    return " ".join(calendar._CONTROL.sub(lambda c: " " if c.group().isspace() else "", bidi.strip(str(text or ""))).split())


def feed_events(db, pid, full, today):
    """What the calendar feed lists for the profile's schedule: ([{ident, summary, dose, amount, lines}], {zone names
    used: (first year, last year)}). Only lines with Remind me on, not paused, and times (not As needed), of a medication still in
    the records, that haven't ended before today: an event for each time of day, saying the amounts at it (two doses
    at one time, both). amount: "2 tablets", or "" with none set."""
    meds = current(db, pid)
    events, zones = [], {}
    for r in listing(db, pid):
        m = meds.get(r["med"])
        if not r["on"] or r["paused"] or not m or m.get("held") or not r.get("from") or r["asneeded"] or not r["times"]:
            continue
        begin = _real(begins(r, m))   # (#1412) not before its medication starts
        if begin is None or begin > calendar.LAST_DAY:   # restored from late 9999: never in the calendar
            continue
        again = max((b for _, b in r.get("resumed") or () if b), default=None)   # turned on again: from that day
        begin = max(begin, date.fromisoformat(again)) if again else begin
        last, _ = ends(r, m)
        last_day = _real_last(last) if last else None
        if last_day and last_day > calendar.LAST_DAY:   # (#1217) kept until 9999-12-31 before such dates were refused:
            last_day = None                             # no end (its UNTIL in UTC was past the calendar's last day)
        if last_day and last_day < today:
            continue   # over: nothing to remind of
        zone = _zone(r["tz"])
        if zone is not None:
            y0 = max(begin, calendar.FIRST_DAY).year   # as recurrence starts it
            y1 = max(today.year + 2, last_day.year if last_day else 0)
            a, b = zones.get(r["tz"], (y0, y1))
            zones[r["tz"]] = (min(a, y0), max(b, y1))
        spans = m.get("spans") or []
        dose = bidi.strip(calendar._CONTROL.sub("", medications.directions(spans, today.isoformat()) if spans else ""))
        at_times = {}
        for at, x in zip(r["times"], r["amounts"]):
            at_times.setdefault(at, []).append(said(x))
        # (#1161) one event for each time it was taken, the days between them left out: those not over
        ps = medications.periods(m)
        windows = [(None, last_day)] if len(ps) < 2 else [
            (_real(a), min([x for x in (last_day, _real_last(b) if b else None) if x], default=None))
            for a, b in ps if _real(a) and (not b or _real_last(b) >= today)]
        pressed = stopped_at(m)   # Stopped taking pressed on its last day: its times still to come then aren't listed
        cut = datetime.fromtimestamp(clock.shown(pressed), zone).strftime("%Y-%m-%dT%H:%M") if pressed is not None else None
        for at, amounts in at_times.items():
            for first, until in windows:
                if cut and until and f"{until.isoformat()}T{at}" > cut:   # (pressed on the day before it, by this line's clock, too)
                    until = date.fromisoformat(cut[:10]) - timedelta(days=at > cut[11:])
                lines = recurrence(r, at, until, zone, max(first, begin) if first and again else first or begin)
                if lines is None:
                    continue
                amount = _feed_name(together(amounts))
                name = _feed_name(m.get("name")) or _feed_name(r["name"]) or "Medication"
                summary = (name + (f" · {amount}" if amount else "")) if full else "Medication"
                events.append({"ident": f"reminder|{r['id']}|{at}" + (f"|{first.isoformat()}" if first else ""), "summary": summary,
                               "dose": dose if full else "", "amount": amount if full else "", "lines": lines})
    return events, zones
