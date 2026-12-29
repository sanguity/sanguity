"""The demo profile, added as the app's Add demo data adds it, its records ending on the case's day."""
from datetime import date, datetime, timezone

from record import Case

BASE = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()
END = date(2026, 11, 15)   # the generator runs in a process of its own, which nothing holds: without it, the real day
UID = "de30de30de30de30de30de30de30de30"   # in place of the random one the database gives a new profile


def cases(fixtures):
    return [Case("demo", "UTC", BASE, load)]


def load(run):
    from server import demo
    run.pid = demo.add(run.db, run.uid, END)
    run.db.execute("UPDATE profiles SET uid=? WHERE id=?", (UID, run.pid))
