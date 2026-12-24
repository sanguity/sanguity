"""The phone app's reminders: the next moments a dose is due over all the person's profiles, and a backup's, with what each
says, so the phone can set its own notifications (routes_phone_reminders.py). Nothing here runs while the app is closed: what
one answer gives is all there is until it's opened again.

The words are a server's own notifications' (notify.message): the profile's name and nothing of the medication. So is which
doses: a line's (notify.reminds) on the days it gives them (notify.times_on), in the line's own zone, else the phone's. A time
the clocks skip is at the moment they change, when Today counts it as come (a server's notification is as long after it as the
time was into the hour skipped); one that comes twice is at its first (_moment).

One reminder for a profile and a moment, however many doses are due then; none once each of them is logged, as Today matches
what's logged (phone_meds._scheduled). Where a medication has several doses at one time and not all are logged, it stays.

A backup's is at BACKUP_AT on the day phone_backup.asks_from names, or the next one still to come. It counts among MOST, the
most an iPhone keeps. With more to come than that, the last one's words are OPEN_SAID, so an id's words can change: the app
sets each one again from every answer.
"""
import hashlib, hmac, re
from datetime import date, datetime, timedelta, timezone

from . import calendar, clock, med_reminders, notify, phone_backup, phone_meds

MOST = 64
DAYS_MOST = 60   # how far ahead an answer goes
BACKUP_AT = "10:00"
BACKUP_SAID = "Sanguity: it's time to save a backup"
OPEN_SAID = "Open Sanguity to keep reminders coming"
UNTIL_SAID = "Give the day to go up to as YYYY-MM-DD."
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class Refused(ValueError):
    """What was asked can't be answered, said in words."""


def _moment(day, hm, zone):
    """The first second the clock in zone (None: the phone's) says hm on the day, or later: past it at once when the clocks skip it."""
    at, want = int(notify._at(day, hm, zone)), datetime.fromisoformat(f"{day.isoformat()}T{hm}")

    def ahead(t):
        return int((datetime.fromtimestamp(t, zone).replace(tzinfo=None) - want).total_seconds())
    if (skipped := ahead(at)) <= 0:
        return at
    before = at - skipped
    while at - before > 1:
        mid = (before + at) // 2
        before, at = (before, mid) if ahead(mid) >= 0 else (mid, at)
    return at


def _end(until, now):
    """The moment the answer goes up to: the end of the day until in the phone's zone, DAYS_MOST from now at most."""
    most = now + DAYS_MOST * 86400
    if until is None:
        return most
    try:
        if not _DAY.fullmatch(until):
            raise ValueError
        day = date.fromisoformat(until)
    except ValueError:
        raise Refused(UNTIL_SAID) from None
    if day > datetime.fromtimestamp(most).date():   # (9999-12-31 has no day after it)
        return most
    return min(most, _moment(max(day, date(2000, 1, 1)) + timedelta(days=1), "00:00", None))


def _open(b, m, day, hm, days):
    """Whether a dose of m at hm on the day isn't logged; days: those with one of it logged. One is matched to its own day's or
    a day's beside it, so any other day's are all open."""
    if not days & {(day + timedelta(days=n)).isoformat() for n in (-1, 0, 1)}:
        return True
    return any(r["at"] == hm and not r["state"] for r in phone_meds._scheduled(b, m, day.isoformat())[0])


def _doses(db, pid, uid, now, end):
    """The moments after now and before end, in seconds, a dose of the profile is due."""
    lines = [r for r in med_reminders.listing(db, pid) if notify.reminds(r)]
    if not lines:   # its records aren't put together for none
        return set()
    b, out = phone_meds._Book(db, pid, uid), set()
    meds = {m["key"]: m for m in b.meds}
    listed = {m["key"]: m for m in b.data.get("medications") or [] if m.get("key") in meds}
    for r in lines:
        m = meds.get(r["med"])
        if m is None:
            continue
        zone, days = med_reminders._zone(r["tz"]), {d["t"][:10] for d in b.doses.get(m["key"], [])}
        day, last = (datetime.fromtimestamp(t, zone).date() for t in (now, end))
        while day <= last:
            for hm in notify.times_on(r, day, listed[m["key"]]):
                at = _moment(day, hm, zone)
                if now < at < end and at not in out and _open(b, m, day, hm, days):
                    out.add(at)
            day += timedelta(days=1)
    return out


def _backup(db, now):
    """The moment of the backup's reminder, or None."""
    asks = phone_backup.asks_from(db)
    if asks is None:
        return None
    day = datetime.fromtimestamp(max(asks, now)).date()
    at = _moment(day, BACKUP_AT, None)
    return at if at > now else _moment(day + timedelta(days=1), BACKUP_AT, None)


def coming(db, uid, until=None):
    """[{"id", "at", "said"}] in order of time, then id: at most MOST, up to the end of the day until ("YYYY-MM-DD") or
    DAYS_MOST ahead. id: a keyed hash of what it's for and its moment, the same each time and nothing to read. Raises Refused."""
    now, secret = clock.time(), calendar._uid_secret(db)
    end = _end(until, now)

    def one(what, at, said):
        tag = hmac.new(secret, f"phone reminder:{what}:{at}".encode(), hashlib.sha256).hexdigest()[:16]
        return {"id": tag, "at": f"{datetime.fromtimestamp(at, timezone.utc):%Y-%m-%dT%H:%M:%SZ}", "said": said}
    out = []
    for p in db.execute("""SELECT p.id, p.name FROM memberships m JOIN profiles p ON p.id = m.profile_id
                           WHERE m.user_id=? ORDER BY p.id""", (uid,)).fetchall():
        said = notify.message("doses", p["name"])
        out += [one(p["id"], at, said) for at in _doses(db, p["id"], uid, now, end)]
    at = _backup(db, now)
    if at is not None and at < end:
        out.append(one("backup", at, BACKUP_SAID))
    out.sort(key=lambda r: (r["at"], r["id"]))
    if len(out) > MOST:
        out = [*out[:MOST - 1], {**out[MOST - 1], "said": OPEN_SAID}]
    return out
