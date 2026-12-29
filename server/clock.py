"""The app's now and today, as its dates read them (#1751): the person's wall clock (settings.local_now), the summary's
today, a date's "no later than today", an export's file name. HERE is this machine's zone.

It's the real clock, always, in every install: nothing here reads the environment, the settings file or a page, so no
admin or person can move it. Only a test moves it, in its own process: start(instant) makes it begin at that instant
and run on from there (tests/browser_check.py calls it before it starts the app, so the check's "today" is its own
fixed day whatever the real date; box #90, a #1751 follow-up). A sandboxed import (server/sandbox.py) runs in a child
process, which is handed OFFSET with its job and keeps it, so an import's "after today" is the same day as the app's.

Only dates and wall-clock times that decide "today" read it, and what a page compares with its own now goes out
through shown(): a sign-in's end (main.me's session_ends, the offline copy's), when Latest was last looked at. These keep the real clock: what times sessions, sign-ins,
rate limits, second steps and jobs (time.time()); the database's audit times (db.now()) and what's judged against them
(notify's due doses); a follow-up's done_at and a records request's received day (taken from those db.now() stamps);
backups' file stamps; Apple Health's "updated"; the directory build."""
import datetime as _dt
import time as _time

OFFSET = 0   # seconds this clock is ahead of the real one: 0 except in a test that called start()


def offset(instant, real=_time.time):
    """Seconds from the real clock to instant: an aware datetime, or an ISO instant with its offset
    (2026-11-15T12:00:00+00:00). A day, or an instant without its offset, is refused (ValueError)."""
    if isinstance(instant, str):
        v = instant.strip()
        try:
            at = _dt.datetime.fromisoformat(v) if len(v) > 10 else None
        except ValueError:
            at = None
    else:
        at = instant if isinstance(instant, _dt.datetime) else None
    if at is None or at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("the clock starts at an instant with its offset, like 2026-11-15T12:00:00+00:00")
    return at.timestamp() - real()


def start(instant):
    """(tests only) This process's clock from instant on, running on in real time; start(None) is the real clock again."""
    global OFFSET
    OFFSET = 0 if instant is None else offset(instant)
    return OFFSET


def shown(t):
    """A real-clock stamp (epoch seconds: db.now(), a session's end) as a page on this clock reads it, for one it
    compares with its own now or shows as a day: t moved by OFFSET, so its distance from now is the same on both
    clocks. t itself, exactly, unless a test started the clock."""
    return t + round(OFFSET) if OFFSET else t


STAMP_END = 253370764800   # 9999-01-01T00:00Z: a stamp before it is a day on the calendar in every time zone


def stamp(v):
    """A stamp a file gives (an entry's "at" or "changed"), or None for what isn't one: whole seconds a date can be made of."""
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < STAMP_END else None


def time():
    """Seconds since the epoch, as time.time()."""
    return _time.time() + OFFSET


def now(tz=None):
    """As datetime.now(tz): naive in the server's own zone when tz is None."""
    return _dt.datetime.fromtimestamp(time(), tz)


def today():
    """As date.today(): the server's own zone."""
    return now().date()


class _Here(_dt.tzinfo):
    """This machine's zone, asked at each moment read: a phone's changes as it's carried about, and with its clocks."""
    def utcoffset(self, at):
        return None if at is None else at.replace(tzinfo=None).astimezone().utcoffset()

    def dst(self, at):
        return None

    def tzname(self, at):
        return None if at is None else at.replace(tzinfo=None).astimezone().tzname()

    def fromutc(self, at):
        try:
            there = _dt.datetime.fromtimestamp(at.replace(tzinfo=_dt.timezone.utc).timestamp())   # (with its fold)
        except ValueError:   # before the first year there is, or after the last: said as any zone says it
            raise OverflowError("date value out of range") from None
        return there.replace(microsecond=at.microsecond, tzinfo=self)


HERE = _Here()
