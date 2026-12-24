"""(phone mode) A dose logged in another time zone than the phone's present one, read by the moment it was taken.

A schedule's times are the phone's own clock's (phone_meds.py), and a dose keeps the zone it was logged in. After a flight the
two are different clocks: the 8:00 AM of December 11 in Tokyo is 6:00 PM of December 10 in New York, so it isn't New York's
8:00 AM of December 11, whose reminder still comes. read() gives such a dose the day and time its moment has on the phone's
clock, and match() finds the time of the schedule it stands for by the rule of a server's notifications (notify._stands_for): in
doubt none, and the reminder comes. Today, a medication's page, the week's counts, whether a dose is logged today and the reminders
all ask these two, so a row and its reminder never differ.

One logged in the phone's zone, in one with the same clock at that moment, with no zone or with one this phone doesn't know is
read and matched as ever (med_log.match). What's saved is never changed: a phone that's back reads it as before.
"""
import re
from datetime import date, datetime

from . import med_log, med_reminders, notify

_UTC = re.compile(r"(Etc/)?(UTC|UCT|GMT|GMT[+-]?0|Universal|Zulu|Greenwich)")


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
    reads them: one of another clock with its "t" on the phone's, "moment" and "there", its time where it was logged, in words.
    The rest are the same."""
    out = []
    for d in typed:
        if d.get("tz") and d["tz"] != name and (at := _elsewhere(d, zone)):
            h = int(d["t"][11:13])
            d = {**d, "t": f"{_wall(at[0], zone):%Y-%m-%dT%H:%M}", "moment": at[0],
                 "there": f" ({h % 12 or 12}:{d['t'][14:16]}\u00a0{'AM' if h < 12 else 'PM'} {place(d['tz'])})"}
        out.append(d)
    return out


def match(sched, doses, zone):
    """med_log.match for doses read by read(): ([the dose or None for each of sched], [the others]). Those of the phone's own clock
    are matched as ever, and first; then each of another takes a time it stands for that has none yet. One a watch or phone sent as
    near to such a dose as notify.DOSE_TWICE may be the same one, so it stands for no other time."""
    far = [d for d in doses if "moment" in d]
    if not far:
        return med_log.match(sched, doses)
    whens = [t for d in far for t in (d["moment"], d.get("at"), d.get("changed")) if t is not None]
    twice = [d for d in doses if "app" in d and any(abs(_moment(d["t"], zone) - t) <= notify.DOSE_TWICE for t in whens)]
    aside = {id(d) for d in (*far, *twice)}
    got, other = med_log.match(sched, [d for d in doses if id(d) not in aside])
    times = [(_moment(at, zone), at[11:16], date.fromisoformat(at[:10]), zone, "") for at, _ in sched]
    for d in sorted(far, key=lambda d: d["moment"]):
        found = notify._stands_for(d, d["moment"], med_reminders._zone(d["tz"]), times)
        i = next((i for i, t in enumerate(times) if got[i] is None and found is not None and t[0] == found and d.get("slot") in (None, "", t[1])), None)
        if i is None:
            other.append(d)
        else:
            got[i] = d
    return got, sorted([*other, *twice], key=lambda d: d["t"])


def there(dose, now, zone):
    """The phone's wall clock now (YYYY-MM-DDTHH:MM, in zone) on the clock an export's dose was logged by: what the dose's time is
    held against (med_log.ahead, beside)."""
    if not (at := _elsewhere(dose, zone)):
        return now
    y = datetime.fromisoformat(now).replace(tzinfo=zone, fold=1)   # (an hour that comes twice: the later, so none that was taken is left out)
    return f"{_wall(y.timestamp(), at[1]):%Y-%m-%dT%H:%M}"
