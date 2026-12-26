"""The phone app's reminders: the next moments a dose is due over all the person's profiles, and a backup's, with what each
says, so the phone can set its own notifications (routes_phone_reminders.py). Nothing here runs while the app is closed: what
one answer gives is all there is until it's opened again.

The words are a server's own notifications' (notify.message): the profile's name and nothing of the medication. So is which
doses: a line's (notify.reminds) on the days it gives them (notify.times_on).

On a phone a schedule's times are the phone's own clock, whatever zone a line was saved with, as Today has them (phone_meds):
8:00 on Mondays is 8:00 on the phone's Monday, and moves with the phone. So a dose has one day and one time, in its reminder,
on Today and in the log. (A server's notifications and the calendar feed keep the line's zone.) A time the clocks skip is at
the moment they change, when Today counts it as come; one that comes twice is at its first (_moment).

One reminder for a profile and a moment, however many doses are due then; none once each of them is logged, as Today matches
what's logged (phone_meds._scheduled), one logged in another time zone for the nearest time (phone_zones.py). Where a medication has
several doses at one time and not all are logged, it stays.

A backup's is at the first BACKUP_AT from the moment the app itself asks for one (phone_backup.asks_from). It counts among
MOST, the most an iPhone keeps. The answer goes on until there are that many, or DAYS_MOST days ahead. When more are due after
its last, that one says to open Sanguity too, so an id's words can change: the app sets each one again from every answer.

What has come is no longer among them, but may be shown, or be on its way: a phone can be late. So the answer also says which
of the last DUE_FOR still stand, as they were told before: each with a dose that isn't logged, and the backup's while the app
asks for one. Any other the phone takes away. In another time zone a dose has another moment, so one of these may be new to the
phone: a flight east can pass over the 8:00 it was to remind of. None is told for a time that had passed when a dose logged elsewhere
was taken and counts for another: Today's row stays open and says that dose, the one place where the two differ (phone_zones.Elsewhere).

A profile, or a line, that can't be read costs only its own reminders, and the answer's notices say so. Which of its reminders
still stand can't be told then, so the answer has its number in "unsure", and the phone keeps those of that profile's that have come.
"""
import hashlib, hmac, logging, sqlite3
from datetime import date, datetime, timedelta, timezone

from . import calendar, clock, med_reminders, medications, notify, phone_backup, phone_damage, phone_meds, phone_zones, records

MOST = 64
DAYS_MOST = 400   # so a weekly line has its year
DUE_FOR = 12 * 3600   # later than that it's another day's, and the phone shows none so late
BACKUP_AT = "10:00"
BACKUP_SAID = "Sanguity: it's time to save a backup"
OPEN_SAID = "{}. Open Sanguity to keep reminders coming."
NOTICE = "Some of {0}'s reminders won't come. Look at the schedule of each of {0}'s medications."
log = logging.getLogger("sanguity.phone_reminders")


def _moment(day, hm, zone=None):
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


def _check(r):
    """Raises ValueError for a line no form here would have saved (med_reminders.fit), or whose days there aren't: unsaid, it
    would give no times, or stop the medication's other lines."""
    med_reminders.fit(r)
    for d in (r["from"], *([r["until"]] if r["until"] else [])):
        date.fromisoformat(d)


class _Failed:
    """What couldn't be worked out: each logged by its error's type alone, and its profile named in a notice."""
    def __init__(self):
        self.pids = set()

    def __call__(self, what, pid, e):
        if isinstance(e, (sqlite3.DatabaseError, OSError, MemoryError)):   # not a record's fault: the answer fails, and the phone keeps
            # what it has set (a line that can't be decrypted is crypto.KeyError_, or that's no line a ValueError: neither is one of these)
            raise e
        self.pids.add(pid)
        log.error("%s of profile %d couldn't be worked out: %s", what, pid, type(e).__name__)


class _Line:
    """A schedule line that reminds, with its profile's book and its medication as Today (m) and as the records (listed) have it."""
    def __init__(self, pid, b, r, m, listed, of=None):
        self.pid, self.b, self.r, self.m, self.listed = pid, b, r, m, listed
        of = {} if of is None else of   # what its medication's other lines ask too, worked out once
        self.far = of.get("far") or of.setdefault("far", phone_zones.Elsewhere(b.doses.get(m["key"], []), b.dates.zone))
        self.last = max((d["moment"] for d in self.far.counted), default=0)
        self.rows = of.setdefault("rows", {})   # {a day near a dose: {each time Today has then: whether one is open}}
        self.logged = of.get("logged") or of.setdefault("logged", {x[:10] for d in b.doses.get(m["key"], []) for x in (d["t"], d.get("stands")) if x})

    def on(self, day):
        """The times of its doses on the day; none on hold by the person's word (medications.held)."""
        return set() if self.listed.get("held") else set(notify.times_on(self.r, day, self.listed))

    def due(self, day):
        """The moments of its doses on the day that aren't logged; none that had passed when a dose was taken in another time zone
        (phone_zones.Elsewhere: the one place where Today's row, still open, and its reminder differ)."""
        zone = self.b.dates.zone
        due = {x for hm in self.on(day) if self._open(day, hm)
               and ((x := _moment(day, hm, zone)) >= self.last or not self.far.after(f"{day.isoformat()}T{hm}"))}
        pressed = med_reminders.stopped_at(self.listed)   # Stopped taking pressed earlier that day: none after it
        return due if pressed is None else {at for at in due if at <= pressed}

    def _open(self, day, hm):
        """Whether Today has a dose at hm on the day that isn't logged. One logged is matched to its own day's or a day's beside
        it, or has the day it counts for (phone_zones.stand), so any other day's are all open."""
        if not self.logged & {(day + timedelta(days=n)).isoformat() for n in (-1, 0, 1)}:
            return True
        if day not in self.rows:
            self.rows[day] = {}
            for r in phone_meds._scheduled(self.b, self.m, day.isoformat())[0]:
                self.rows[day][r["at"]] = self.rows[day].get(r["at"], False) or not r["state"]
        return self.rows[day].get(hm, True)

    def goes_on(self, day):
        """Whether it has a dose on the day or any later one: in the first week from it, from the line's start or from the end of
        a time its medication wasn't taken, as between those each week is like the last."""
        starts = [day, med_reminders._real(med_reminders.begins(self.r, self.listed)),
                  *(date.fromisoformat(b) + timedelta(days=1) for _, b in medications.gaps(self.listed))]
        return any(self.on(date.fromordinal(n)) for s in starts if s and s >= day
                   for n in range(s.toordinal(), min(s.toordinal() + 7, date.max.toordinal())))


def to_come(b, r, m):
    """Whether schedule line r of medication m in the book b (phone_meds._Book) has a reminder still to come."""
    try:
        _check(r)
    except ValueError:
        return False
    if not notify.reminds(r):
        return False
    x = _Line(None, b, r, m, next(y for y in b.data["medications"] if y.get("key") == m["key"]))
    day = b.today
    return any(at > b.instant for n in (0, 1) for at in x.due(day + timedelta(days=n))) or x.goes_on(day + timedelta(days=2))


def lines_unread(db, pid):
    """The ids of the profile's schedule lines that can't be read, or that no reminders can be worked out of (phone_try.py)."""
    out = set()
    for rid, in db.execute("SELECT id FROM med_reminders WHERE profile_id=?", (pid,)).fetchall():
        try:
            r, = med_reminders.listing(db, pid, [rid], strict=True)
            _check(r)
        except (sqlite3.DatabaseError, OSError, MemoryError):
            raise
        except Exception:   # weakened: whatever is wrong with the line, it's one of these; _lines says and logs it
            out.add(rid)
    return out


def _lines(db, pid, uid, failed, but=()):
    """The profile's lines that remind, each read on its own. but: the ids of those to leave out."""
    sound, unread = [], False
    kept = db.execute("SELECT id, remind AND NOT paused AS reminds FROM med_reminders WHERE profile_id=? ORDER BY id", (pid,)).fetchall()
    if not any(k["reminds"] for k in kept):
        return []
    for k in kept:
        if k["id"] in but:
            unread = True
            continue
        r = None
        try:
            r, = med_reminders.listing(db, pid, [k["id"]], strict=True)
            _check(r)
            sound.append(r)
        except Exception as e:   # weakened: whatever is wrong with one line costs that line, and is said; _Failed raises the database's own trouble
            unread = unread or r is None
            if k["reminds"]:
                failed("a reminder", pid, e)
    lines = [r for r in sound if notify.reminds(r)]
    if not lines:   # its records aren't put together for none
        return []
    b = phone_meds._Book(db, pid, uid, records.served_with(db, pid, sound) if unread else None)
    b.lines = sound
    meds, listed = {m["key"]: m for m in b.meds}, {m.get("key"): m for m in b.data.get("medications") or []}
    of = {key: {} for key in meds}
    return [_Line(pid, b, r, meds[r["med"]], listed[r["med"]], of[r["med"]]) for r in lines if r["med"] in meds]


def _doses(db, uid, pids, now, failed):
    """({(profile, moment) of a dose due after now}, a day's all or none, until there are more than MOST or DAYS_MOST days are
    through; whether more are due after those; the same of those that came in the last DUE_FOR)."""
    lines, out, come = [], set(), set()
    for pid in pids:
        try:
            lines += _lines(db, pid, uid, failed)
        except Exception as e:   # weakened: a profile that can't be read costs its own reminders, and is said; as above
            failed("the reminders", pid, e)

    def each(do):
        for x in list(lines):
            try:
                yield x, do(x)
            except Exception as e:   # weakened: as above, for what only its days show
                lines.remove(x)
                failed("a reminder", x.pid, e)
    if not lines:
        return out, False, come
    zone = lines[0].b.dates.zone   # (one person's, so the same in each)
    day, since = datetime.fromtimestamp(now, zone).date(), now - DUE_FOR
    for d in {datetime.fromtimestamp(since, zone).date(), day}:
        come |= {(x.pid, at) for x, due in each(lambda x: x.due(d)) for at in due if since <= at <= now}
    for _ in range(DAYS_MOST + 1):
        out |= {(x.pid, at) for x, due in each(lambda x: x.due(day)) for at in due if at > now}
        day += timedelta(days=1)
        if len(out) > MOST:
            return out, True, come
    return out, any([more for _, more in each(lambda x: x.goes_on(day))]), come


def sound(db, pid, uid, but=()):
    """Works out the profile's reminders for today, those of the lines but left out: raises what they can't be worked out for
    (phone_try.py)."""
    def failed(what, pid, e):
        raise e
    day = clock.today()
    for x in _lines(db, pid, uid, failed, but):
        x.due(day)
        x.goes_on(day)


def _backup(db, now):
    """The moment of the backup's reminder, or None."""
    asks = phone_backup.asks_from(db)
    if asks is None:
        return None
    day = datetime.fromtimestamp(max(asks, now)).date()
    at = _moment(day, BACKUP_AT)
    return at if at > now and at >= asks else _moment(day + timedelta(days=1), BACKUP_AT)


def _backup_due(db, now):
    """The moment of the backup's reminder that came in the last DUE_FOR, or None: with none, or where no backup is asked for now."""
    asks = phone_backup.asks_from(db)
    if asks is None or asks > clock.time():
        return None
    day = datetime.fromtimestamp(now).date()
    return next((at for d in (day, day - timedelta(days=1)) if now - DUE_FOR <= (at := _moment(d, BACKUP_AT)) <= now), None)


def coming(db, uid):
    """{"reminders": [{"id", "at", "said", "profile"}] in order of time, then id, at most MOST; "due": those that came in
    the last DUE_FOR and still stand, as they were told, in the same order; "notices": what couldn't be worked out, in
    words; "unsure": the numbers of the profiles that's of, of whose reminders due says nothing for sure}. id: a keyed hash of
    what it's for and its moment, the same each time and nothing to read. profile: the number of the
    profile whose dose it is, so that a tap opens that one's Today; None for a backup's."""
    now, secret, failed = clock.time(), calendar._uid_secret(db), _Failed()
    names = {pid: name for pid, name, _ in phone_damage.people(db)[0]}

    def tag(what, at):
        return hmac.new(secret, f"phone reminder:{what}:{at}".encode(), hashlib.sha256).hexdigest()[:16]

    def one(what, at, said, pid=None):
        return {"id": tag(what, at), "at": f"{datetime.fromtimestamp(at, timezone.utc):%Y-%m-%dT%H:%M:%SZ}", "said": said, "profile": pid}
    ahead, more, come = _doses(db, uid, names, now, failed)
    out = [one(pid, at, notify.message("doses", names[pid]), pid) for pid, at in ahead]
    due = [one(pid, at, notify.message("doses", names[pid]), pid) for pid, at in come]
    if (at := _backup(db, now)) is not None:
        out.append(one("backup", at, BACKUP_SAID))
    if (at := _backup_due(db, now)) is not None:
        due.append(one("backup", at, BACKUP_SAID))
    for told in (out, due):
        told.sort(key=lambda r: (r["at"], r["id"]))
    more, out = more or len(out) > MOST, out[:MOST]
    if more and out:
        out[-1]["said"] = OPEN_SAID.format(out[-1]["said"])
    unsure = sorted(failed.pids)
    return {"reminders": out, "due": due, "notices": [NOTICE.format(notify.name_said(names[pid])) for pid in unsure], "unsure": unsure}
