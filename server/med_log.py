"""A medication log (#235): doses the person says were taken, taken late or skipped, beside the records. Stored in
med_doses (schema version 33, with #162's reminders).

A dose is written by a person, not imported: it belongs to the profile, so undoing or replacing an import leaves it,
and it finds its medication by the medication's grouping key (medications.med_key), as a reminder does. Everything it
says is encrypted in body: {med: the key, name: what the medication was called when it was logged, t: the wall-clock
time it happened, YYYY-MM-DDTHH:MM, in the person's own time, status: "taken" | "late" | "skipped", note, slot: the
scheduled time "HH:MM" it was logged against from today's list, when it was, amount: a number or None, unit: "tablets"
(#1095: from its scheduled time's, or typed), asneeded: true when logged As needed, never one of the schedule's, tz: the
time zone t is in, when known (zone_of)}. Who logged or last changed it, and when,
are plain. The records the page loads list them as "doses" (a change bumps profiles.records_rev); an export carries
them in its data.json, and a backup has them with the rest of the database.

From the phone: Health Auto Export (Apple Health, iOS 26 and later) sends Apple Health's Medications dose events in
its "medications" list, and the watch receiver keeps those marked Taken or Skipped (receiver.py, "med_doses" in the
summary); Health Connect has no dose events (its medical records are a clinic's, not doses logged), so from Android
they are typed only. The phone's are read, not changed here.

It records what the person says happened. It never says a dose was due, or should be taken: a count is of the doses
logged ("12 of 14 logged doses taken"), or, for a medication with a schedule (#1094, med_reminders.py), of the doses
its schedule gives ("9 of 14 scheduled doses taken", #1095), plain counts. Each dose of the schedule on a day is
matched with the dose logged for it: one logged against its time (slot) takes the first of that time not yet taken
(two at 8:00 are two, logged one by one); one with no slot (the phone's, or typed in the drawer) the nearest within
WINDOW minutes of it, the day before's and the day after's too (#1581: a 23:30 dose taken at 00:10); one logged As
needed (asneeded), and any left, is "also" (logged, but not one of the schedule's).
"""
import json, logging, re
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import date, datetime, timedelta

from . import clock, config, crypto

log = logging.getLogger("sanguity.med_log")

STATUSES = ("taken", "late", "skipped")
LABEL = {"taken": "Taken", "late": "Taken late", "skipped": "Skipped"}
NOTE_MAX = 1000
_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
_SLOT = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
PHONE = {"taken": "taken", "skipped": "skipped"}   # Apple Health's dose statuses kept; the others aren't a dose logged
WINDOW = 120   # minutes either side of a scheduled time in which a phone's dose is that one (#1095)
SOON = 30      # (#1581, the owner's rule) a dose with no time is the time to come rather than the one come within this


class DoseError(ValueError):
    """Something about a dose that can't be saved, said for the person who logged it."""


def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def medications(db, pid):
    """{key: name} of the profile's medications (medications.history, edits applied)."""
    from . import records
    body = records.served(db, pid)
    meds = (json.loads(body).get("medications") or []) if body else []
    return {m["key"]: m.get("name") or m["key"] for m in meds if isinstance(m, dict) and m.get("key")}


def check(db, pid, med, t, status, note=None, slot=None, today=None, keep_med=None, amount=None, asneeded=False,
          keep_name=None):
    """The dose as stored, or DoseError. med: one of the profile's medications, by key (or keep_med, the dose's own,
    when its medication is gone since, removed or its import undone; keep_name: what that dose calls it). t: no later
    than today (the person's own, given). amount: {amount, unit}, or None."""
    from . import med_reminders
    meds = medications(db, pid)
    if med != keep_med and med not in meds:
        raise DoseError("Pick the medication from this profile's medications.")
    if status not in STATUSES:
        raise DoseError("A dose is taken, taken late or skipped.")
    if not isinstance(t, str) or not _TIME.match(t):
        raise DoseError("Give the date and time as YYYY-MM-DDTHH:MM.")
    try:
        when = datetime.strptime(t, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise DoseError("That date or time doesn't exist.") from None
    if today and when.date() > today:
        raise DoseError("That's after today: log a dose once it has happened.")
    if note is not None and not isinstance(note, str):
        raise DoseError("The note must be text.")
    note = (note or "").strip()
    if len(note) > NOTE_MAX:
        raise DoseError(f"The note is too long (at most {NOTE_MAX} characters).")
    if slot is not None and (not isinstance(slot, str) or not _SLOT.match(slot)):
        raise DoseError("The scheduled time is HH:MM.")
    try:
        a = med_reminders.amount(amount)
    except med_reminders.ReminderError as x:
        raise DoseError(str(x)) from None
    return {"med": med, "name": str(meds.get(med) or keep_name or med)[:300], "t": t, "status": status, "note": note, "slot": slot or None, **a,
            **({"asneeded": True} if asneeded and not slot else {})}


def ahead(t, now):
    """Whether a dose's time t is later than now, both the person's wall clock (YYYY-MM-DDTHH:MM). check() refuses one after
    today; the phone app one that hasn't come (phone_meds.NOT_YET), so this is what an export's are held to there."""
    return t > now


def zone_of(db, pid, dose, zone):
    """The time zone a new dose's time is in: zone, its person's own ("" when not set), or its schedule line's when it was
    logged at the line's own time (Mark taken). Said beside the time to someone in another zone; nothing counts by it."""
    from . import med_reminders
    if dose.get("slot") and dose["slot"] == dose["t"][11:]:
        of = {r["tz"] for r in med_reminders.listing(db, pid) if r["med"] == dose["med"] and dose["slot"] in r["times"]
              and str(r["from"] or "") <= dose["t"][:10] and not (r["until"] and r["until"] < dose["t"][:10])}
        if len(of) == 1:
            return of.pop() or zone
    return zone


def beside(dose, now):
    """(phone mode) A typed dose of an export's, by the person's wall clock now (YYYY-MM-DDTHH:MM): one for a time of the schedule
    more than WINDOW minutes after now never stands for it, so the reminder of that time stays. One taken comes without the time,
    as one As needed does, beside the schedule (match); one skipped doesn't come (None): beside the schedule it says nothing."""
    if not dose.get("slot") or _at(f"{dose['t'][:10]}T{dose['slot']}") <= _at(now) + WINDOW:
        return dose
    return None if dose["status"] == "skipped" else {**dose, "slot": None, "asneeded": True}


def add(db, pid, who, dose):
    from . import db as dbm, records
    did = db.execute("INSERT INTO med_doses(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                     (pid, _enc(dose), who["id"], who["username"], dbm.now())).lastrowid
    records.keep_doses(db, pid)
    return did


def unseen(db, pid, dose, seen, phone=()):
    """(#1669) The doses logged of a dose's medication on its day that aren't among seen, the ids of those its page showed:
    logged since, or never shown there; and (#2060) one of the day before's or after's that Today gives (match) for the
    scheduled time it's for: the one it would be given for beside the doses the page showed. Typed ones, then the phone's
    (phone_on's, read before the transaction). Call inside the transaction that adds it, so two at once can't both find
    none. A dose the page showed that's gone since isn't one."""
    day = dose["t"][:10]
    days = _days_about(day)
    near = {d.isoformat() for d in days}
    held = [d for d in listing(db, pid) if d["med"] == dose["med"] and str(d["t"] or "")[:10] in near] + list(phone)
    seen, told = set(seen), {d["id"] for d in held if d["t"][:10] == day} - set(seen)
    if any(d["t"][:10] != day and d["id"] not in seen for d in held):
        sched = _schedule(db, pid, dose["med"], days)
        given = match(sched, held)[0]
        while True:   # with those told known, it may be for another time, given too: said at once, so the next press logs it
            shown = [d for d in held if d["id"] in seen or d["id"] in told]
            at = next((t for (t, _), d in zip(sched, match(sched, shown + [dose])[0]) if d is dose), None)
            more = {d["id"] for (t, _), d in zip(sched, given) if t == at and d} - seen - told
            if not more:
                break
            told |= more
    return [d for d in held if d["id"] in told]


def _days_about(day):
    """The day before a day ("YYYY-MM-DD"), it and the day after: dates (none before the calendar's first)."""
    n = date.fromisoformat(day).toordinal()
    return [date.fromordinal(x) for x in range(max(n - 1, 1), n + 2)]


def _schedule(db, pid, med, days):
    """The doses a medication's schedule gives on days, as match() reads them."""
    from . import med_reminders, medications
    m = med_reminders.current(db, pid).get(med) or {}
    lines = [r for r in med_reminders.listing(db, pid) if r["med"] == med]
    return [(f"{d.isoformat()}T{t}", a) for d in days
            for t, a in scheduled(lines, d, m.get("stop"), medications.gaps(m), m.get("start"), m.get("ended"), m.get("ended_by"))]


def sent(db, pid, zone):
    """The doses the profile's phone sent, on the clock of zone (None: the server's); none from a file that can't be read."""
    from . import clock, watch_store
    try:
        return phone_doses(watch_store.load(db, pid), zone or clock.now().astimezone().tzinfo)
    except Exception as e:   # weakened: its type alone; what asks goes on as if the phone had sent none
        log.error("the phone's doses: %s", type(e).__name__)
        return []


PHONE_ASKED = 100   # more of one medication in a day than this isn't a person's doses: none asked about, so one can still be logged


def phone_on(db, pid, med, day, zone):
    """(#1669) The phone's doses of a medication on a day ("YYYY-MM-DD"), and the day before and after (#2060), on the clock
    of zone (a tzinfo), oldest first, as unseen and said_unseen read them: {"id", "t", "status", "by": None, "app"}. The id
    is made of its minute, below 0 as no typed one is (minutes since 1970, negated), which the page works out too
    (doserow.js doseSentAt). None from a file that can't be read, nor of a day with more than PHONE_ASKED."""
    from . import records, watch_store
    try:
        rows = (watch_store.load(db, pid) or {}).get("med_doses") or []
        days = {d.isoformat() for d in _days_about(day)}
        near = {x.isoformat() for d in days for x in _days_about(d)}
        sent = [x for x in phone_doses({"med_doses": [r for r in rows if isinstance(r, list) and r and str(r[0])[:10] in near]}, zone)
                if x["t"][:10] in days]
        if not sent:
            return []
        of = phone_med(json.loads(records.served(db, pid) or "{}").get("medications"))
        out = [{"id": -int(datetime.strptime(x["t"], "%Y-%m-%dT%H:%M").replace(tzinfo=zone).timestamp() // 60), "t": x["t"],
                "status": x["status"], "by": None, "app": x["app"][:60]} for x in sent if of(x["name"], x["t"][:10]) == med]
    except Exception as e:   # weakened: its type alone; the dose is logged as if the phone had sent none
        log.error("the phone's doses: %s", type(e).__name__)
        return []
    n = Counter(x["t"][:10] for x in out)
    return sorted((x for x in out if n[x["t"][:10]] <= PHONE_ASKED), key=lambda x: x["t"])


UNSEEN_NAMED = 3   # doses a refusal names, and so gives the ids of: the person knows of no more than those


def said_unseen(doses, today, fmt=""):
    """(what's said of them, nothing having been logged; the ids of those it names). Each as the log shows it to everyone
    on the profile, with its day when that isn't today (the person's, a date); fmt: their date format (dates.format). A dose's
    "there" (phone mode, phone_zones.read): its time where it was logged."""
    def when(d):
        day, h = date.fromisoformat(d["t"][:10]), int(d["t"][11:13])
        at = f"{h % 12 or 12}:{d['t'][14:16]} {'AM' if h < 12 else 'PM'}{d.get('there', '')}, {LABEL.get(d['status'], d['status']).lower()}"
        if day == today:
            return at
        said = day.isoformat() if fmt == "ymd" else f"{day.day} {day:%b}" if fmt == "dmy" else f"{day:%b} {day.day}"
        return said + (f" {day.year}" if day.year != today.year and fmt != "ymd" else "") + ", " + at
    named, n = doses[:UNSEEN_NAMED], len(doses)
    if n == 1:
        d = doses[0]
        what = f"{d['by']} logged a dose of this ({when(d)})" if d["by"] else f"A dose of this came from {d['app']} ({when(d)})" if d.get("app") else f"A dose of this is logged ({when(d)})"
        said = f"Not logged. {what}, which this page didn't show."
    else:
        said = (f"Not logged. This page didn't show {n} logged doses of this: "
                + "; ".join(when(d) + (f", by {d['by']}" if d["by"] else f", from {d['app']}" if d.get("app") else "") for d in named)
                + (f"; and {n - len(named)} more" if n > len(named) else "") + ".")
    return said, [d["id"] for d in named]


def get(db, pid, did):
    r = db.execute("SELECT body FROM med_doses WHERE id=? AND profile_id=?", (did, pid)).fetchone()
    return json.loads(crypto.dec(r["body"])) if r else None


def current_rev(db, pid, did):
    """A dose's version as it's saved now, or None when there's no such dose."""
    from . import stale
    r = db.execute("SELECT body, changed FROM med_doses WHERE id=? AND profile_id=?", (did, pid)).fetchone()
    return stale.rev(r) if r else None


def change(db, pid, did, who, dose):
    from . import db as dbm, records
    was = get(db, pid, did)
    if was is None:
        return None
    db.execute("UPDATE med_doses SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
               (_enc(dose), who["id"], who["username"], dbm.now(), did, pid))
    records.keep_doses(db, pid)
    return was


def remove(db, pid, did):
    from . import records
    was = get(db, pid, did)
    if was is not None:
        db.execute("DELETE FROM med_doses WHERE id=? AND profile_id=?", (did, pid))
        records.keep_doses(db, pid)
    return was


def filed(r):
    """(phone mode) {"filed": True} for a dose or a schedule line a file brought (export.restore gives it no account): who the
    file says made it is the file's word."""
    return {"filed": True} if config.PHONE and r["created_by"] is None else {}


def listing(db, pid, ids=None):
    """The profile's doses, oldest first: {id, med, name, t, status, note, slot, amount, unit, tz, by, at, changed, changed_by, rev}. ids: only
    those doses (a change's reply carries the dose it changed, #271). rev: its version (stale.py), sent back with a
    correction."""
    from . import stale
    out = []
    only = "" if ids is None else f" AND id IN ({','.join('?' * len(ids))})"
    for r in db.execute(f"""SELECT id, body, created_by, created_name, created, changed_name, changed FROM med_doses
                           WHERE profile_id=?{only} ORDER BY id""", (pid, *(ids or ()))):
        d = json.loads(crypto.dec(r["body"]))
        out.append({"id": r["id"], "med": d.get("med"), "name": d.get("name") or "", "t": d.get("t"), "status": d.get("status"),
                    "note": d.get("note") or "", "slot": d.get("slot"), "amount": d.get("amount"), "unit": d.get("unit") or "",
                    "asneeded": bool(d.get("asneeded")), "tz": d.get("tz") or "", "by": r["created_name"], "at": r["created"],
                    "changed": r["changed"], "changed_by": r["changed_name"], "rev": stale.rev(r), **filed(r)})
    out.sort(key=lambda d: (str(d["t"] or ""), d["id"]))
    return out


def log_detail(action, dose):
    """What the activity log keeps: what was done and the dose's status, never the medication or the note."""
    return {"change": "dose." + action, "status": dose.get("status")}


# ---------------------------------------------------------------- the phone's, and the two together

def phone_doses(watch, tz=None):
    """The watch summary's dose events (receiver.py: "med_doses" = [[time with its offset, name, status, dosage, units,
    app]]), as {t: local wall time YYYY-MM-DDTHH:MM, name, status, dose, app, amount: its dosage when a number (else None),
    unit: its units as text ("" for none)}; tz: the summary's zone, for a time with no offset."""
    from . import med_reminders
    out = []
    for r in (watch or {}).get("med_doses") or []:
        if not isinstance(r, list) or len(r) < 3 or PHONE.get(r[2]) is None:
            continue
        try:
            x = datetime.fromisoformat(str(r[0]).replace("Z", "+00:00"))
        except ValueError:
            continue
        if x.tzinfo and tz is not None:
            try:
                x = x.astimezone(tz)
            except OverflowError:
                continue
        dose = r[3] if len(r) > 3 and isinstance(r[3], (int, float)) and not isinstance(r[3], bool) else None
        unit = str(r[4]) if len(r) > 4 and r[4] else ""
        out.append({"t": x.strftime("%Y-%m-%dT%H:%M"), "name": str(r[1] or "")[:300], "status": PHONE[r[2]],
                    "dose": med_reminders.said({"amount": float(f"{dose:.12g}"), "unit": unit}) if dose is not None else "", "app": str(r[5]) if len(r) > 5 and r[5] else "phone",
                    "amount": dose, "unit": unit})
    return out


_THOUSAND = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_STRENGTH = re.compile(r"(?<!\d)(\d{1,12}(?:[.,]\d{1,12})?)\s*(mcg|µg|μg|ug|mg|g|ml|meq|iu|units?|%)(?![a-z])", re.I)
_MCG = {"g": 1e6, "mg": 1e3, "mcg": 1, "µg": 1, "μg": 1, "ug": 1}


def strengths(text):
    """The strengths a medication's name or title says, one written two ways alike ("1 mg", "1000 mcg"): a set of (number, unit)."""
    out = set()
    for n, unit in _STRENGTH.findall(_THOUSAND.sub("", str(text or ""))):
        n, unit = float(n.replace(",", ".")), unit.lower()
        out.add((round(n * _MCG[unit], 6), "mcg") if unit in _MCG else (n, unit.rstrip("s")))
    return out


def told(m, name):
    """Whether a phone's dose of that name is of medication m's strength (your own's is a field of its own, in its span's
    title; of the records', any they list as current): 2 the same, 0 another, 1 when either doesn't say."""
    from . import medications
    spans = m.get("spans") or [{}]
    titles = [m.get("name"), spans[-1].get("title"), *(s.get("title") for s in spans if medications.till(s))]
    mine, said = set().union(*map(strengths, titles)), strengths(name)
    return 1 if not mine or not said else 2 if mine == said else 0 if not mine & said else 1


def phone_med(meds):
    """(name, day) -> the key of the profile's medication a phone's dose of that name on that day ("YYYY-MM-DD"; None:
    now) is of. meds: the profile's as the page lists them (medications.history's, your own among them: each with its
    key, name and spans). A medication of the records is kept by its name's key (medications.med_key), your own by a key
    of its own, so it's found by its name: of those the name fits, one taken on that day before one that wasn't, one only no longer
    listed by its source since (medications.unlisted: its schedule goes on) taken too; then the one of the strength said where
    the others taken are of another; then one listed that day; then the records' own, then by the strength said, then a
    current one (medications.current), then the one named exactly so. Two of your own it fits alike (the phone naming
    neither's strength): neither, as which it was isn't known."""
    from . import medications
    fits, keys, today = {}, {}, clock.today().isoformat()
    for m in meds or ():
        if isinstance(m, dict) and m.get("key"):
            for k in {m["key"], medications.med_key(m.get("name"))}:
                fits.setdefault(k, []).append(m)
    plain = lambda t: " ".join(str(t or "").lower().split())   # noqa: E731

    def key(name, day=None):
        k = keys[name] if name in keys else keys.setdefault(name, medications.med_key(name))

        def when(m):   # 2 taken that day, 1 only no longer listed by then, 0 neither
            spans = [s for s in m.get("spans") or [] if isinstance(s, dict)]
            if medications.current(m, today) if day is None else any(
                    (s.get("from") or "") <= day and (medications.runs(s, day) or day <= (s.get("to") or "")) for s in spans):
                return 2
            gone = bool(spans) and (m.get("unlisted") or medications.unlisted(medications.lead(spans)))   # ("unlisted": Household's spans have no status)
            return int(gone and (day is None or any((s.get("from") or "") <= day for s in spans)))
        taken = [m for m in fits.get(k) or [] if when(m)]

        def rank(m):
            only = m in taken and told(m, name) == 2 and not any(told(o, name) for o in taken if o is not m)
            return when(m) > 0, only, when(m), m["key"] == k, told(m, name), medications.current(m, today), plain(m.get("name")) == plain(name)
        best = sorted(fits.get(k) or [], key=rank, reverse=True)
        return k if not best or len(best) > 1 and rank(best[0]) == rank(best[1]) else best[0]["key"]
    return key


def week_of(day):
    """The Monday of a day's week."""
    return day - timedelta(days=day.weekday())


def counts(doses):
    """{"logged", "taken" (late ones included), "late", "skipped"} of a list of doses."""
    n = {s: sum(1 for d in doses if d.get("status") == s) for s in STATUSES}
    return {"logged": len(doses), "taken": n["taken"] + n["late"], "late": n["late"], "skipped": n["skipped"]}


def said(c):
    """"12 of 14 logged doses taken (1 late), 2 skipped": counts in words, of what was logged."""
    if not c["logged"]:
        return "No doses logged"
    s = f"{c['taken']} of {c['logged']} logged dose{'' if c['logged'] == 1 else 's'} taken"
    if c["late"]:
        s += f" ({c['late']} late)"
    if c["skipped"]:
        s += f", {c['skipped']} skipped"
    return s


# ---------------------------------------------------------------- against a schedule (#1095)

def _min(hm):
    return int(hm[:2]) * 60 + int(hm[3:5])


def scheduled(lines, day, stop=None, gaps=(), start=None, ended=None, ended_by=None):
    """The doses a medication's schedule lines (med_reminders.listing's, its own) give on a day: [(time "HH:MM",
    {amount, unit})] by time, two at one time two; a paused line gives none. stop: the day the records say it stopped
    (it ends its lines); gaps: the days between the times it was taken (medications.gaps, #1161), which give none;
    start: the day the records say it started (#1412: none before it, whatever a line's from);
    ended, ended_by: the day the records stopped its latest listing, an earlier one active still (med_reminders.ends)."""
    from . import med_reminders
    k, iso = med_reminders.DAYS[day.weekday()], day.isoformat()
    if any(a <= iso <= b for a, b in gaps):
        return []
    out = []
    for r in lines:
        if r.get("asneeded") or r.get("paused") or k not in (r.get("days") or ()) or not r.get("from") \
                or med_reminders.begins(r, {"start": start}) > iso or med_reminders.off(r, iso):
            continue
        last, _ = med_reminders.ends(r, {"stop": stop, "ended": ended, "ended_by": ended_by})
        if last and last < iso:
            continue
        amounts = r.get("amounts") or []
        out += [(t, amounts[i] if i < len(amounts) else {"amount": None, "unit": ""}) for i, t in enumerate(r.get("times") or [])]
    return sorted(out, key=lambda x: x[0])


def _at(t):
    """The minutes of a wall-clock time "YYYY-MM-DDTHH:MM" from the calendar's start, or None for a day that doesn't
    exist."""
    try:
        return date.fromisoformat(t[:10]).toordinal() * 1440 + _min(t[11:16])
    except ValueError:
        return None


def match(sched, doses):
    """Each scheduled dose with the dose logged for it: ([dose or None for each], [the others]). sched: the scheduled
    doses of one or more days in order, [(time "YYYY-MM-DDTHH:MM", amount)] (#1581: so a dose matches across midnight);
    doses: of that medication on those days, {t, status, slot, asneeded?}: one with a slot takes the first of its time
    on its own day not yet taken; one without (the phone's, or typed with no time of the schedule) one not yet taken
    within WINDOW minutes, either side of midnight: the nearest of those whose time had come when it was taken (a dose
    at 23:50 is the 22:30's, not the 00:30's, which would leave 22:30 open), unless one still to come is within SOON
    minutes and nearer (with 09:00 and 11:00, 10:50 is the 11:00's: the owner's rule), or none has come; one logged As
    needed, and the rest, are the others."""
    got, other, later, free = [None] * len(sched), [], [], {}
    for i, (at, _) in enumerate(sched):
        free.setdefault(at, []).append(i)
    for d in sorted(doses, key=lambda d: str(d.get("t") or "")):
        if d.get("slot"):
            ks = free.get(f"{str(d.get('t') or '')[:10]}T{d['slot']}")
            if ks:
                got[ks.pop(0)] = d
            else:
                other.append(d)
        else:
            later.append(d)
    times = sorted((_at(at), i) for i, (at, _) in enumerate(sched))
    keys = [x for x, _ in times]
    for d in later:
        t = str(d.get("t") or "")
        x = _at(t) if not d.get("asneeded") and _TIME.match(t) else None
        near = [] if x is None else [(m - x, i) for m, i in times[bisect_left(keys, x - WINDOW):bisect_right(keys, x + WINDOW)]
                                     if got[i] is None]
        come = min(((-g, i) for g, i in near if g <= 0), default=None)   # (how long ago, which) of the nearest come
        coming = min(((g, i) for g, i in near if g > 0), default=None)
        if coming and (come is None or coming[0] <= SOON and coming[0] < come[0]):
            got[coming[1]] = d
        elif come:
            got[come[1]] = d
        else:
            other.append(d)
    return got, other


def schedule_counts(lines, doses, days, now, stop=None, gaps=(), start=None, ended=None, ended_by=None, matched=None):
    """{"scheduled", "taken" (late ones included), "late", "skipped", "other"} of the doses a medication's schedule
    gives on the days (dates) up to today, each counted once its time has come (now: the person's wall-clock datetime)
    or a dose is logged for it; other: the doses logged on those days, up to today, that aren't one of them. doses: the
    medication's, typed and the phone's ({t, status, slot, phone?}). (#1581) The day before the first and the day
    after the last are matched too, so a dose taken across midnight is the one it's nearest. matched: what's asked in match's
    place (phone mode, phone_zones.match)."""
    n = {"scheduled": 0, "taken": 0, "late": 0, "skipped": 0, "other": 0}
    if not days:
        return n
    first = max(min(days), date.min + timedelta(days=1)) - timedelta(days=1)   # (a line kept from the year 1, #1217)
    last = max(days) + timedelta(days=1)
    sched = []
    for i in range((last - first).days + 1):
        day = first + timedelta(days=i)
        sched += [(f"{day.isoformat()}T{at}", a) for at, a in scheduled(lines, day, stop, gaps, start, ended, ended_by)]
    lo, hi = first.isoformat(), last.isoformat()
    got, other = (matched or match)(sched, [d for d in doses if lo <= str(d.get("t") or "")[:10] <= hi])
    want, today, at_now = {d.isoformat() for d in days}, now.date().isoformat(), now.strftime("%Y-%m-%dT%H:%M")
    n["other"] = sum(1 for d in other if str(d.get("t") or "")[:10] in want and str(d["t"])[:10] <= today)
    for (at, _), d in zip(sched, got):
        if at[:10] not in want or at[:10] > today or (d is None and at > at_now):
            continue
        n["scheduled"] += 1
        st = d and d.get("status")
        if st in ("taken", "late"):
            n["taken"] += 1
        n["late"] += st == "late"
        n["skipped"] += st == "skipped"
    return n


def said_scheduled(c):
    """"9 of 14 scheduled doses taken (1 late), 2 skipped; 1 other dose logged": plain counts of the schedule's doses
    so far, and of those logged that aren't one."""
    s = "No scheduled doses in this period"   # (the week's line says "this week", medlog.js)
    if c["scheduled"]:
        s = f"{c['taken']} of {c['scheduled']} scheduled dose{'' if c['scheduled'] == 1 else 's'} taken"
        if c["late"]:
            s += f" ({c['late']} late)"
        if c["skipped"]:
            s += f", {c['skipped']} skipped"
    if c.get("other"):
        s += f"; {c['other']} other dose{'' if c['other'] == 1 else 's'} logged"
    return s
