"""meds_doses: what server/med_log.py, server/export.py and server/phone_zones.py make of a dose that is logged or
brought back, for crates/actions. Each line is a name, its arguments and what came of them, both JSON:

  check    phone, the key the dose has already or null, the last day, the dose sent:
           the dose as kept, or the words it is refused in
  export   phone, the dose of an export: the dose as kept, or why it can't be loaded
  until    a dose as kept, the person's time, their zone: "as it is", "ahead", or the dose kept beside the schedule, null
           for one that isn't kept
  zone     the schedule's lines, the dose, the person's zone: the zone the dose is kept with"""
import datetime, random
from unittest import mock
from zoneinfo import ZoneInfo

from . import _meds

CRATE = "actions"

KEYS = {"examplol": "Examplol 10 mg", "fictivam": "", "placebrin": "Placebrin " + "x" * 300}
TIMES = ["2026-11-15T08:00", "2026-11-16T00:00", "2026-11-16T23:59", "2026-11-17T00:00", "2026-11-15T23:59",
         "2026-11-15 08:00", "2026-11-15t08:00", "2026-11-15T08:00\n", "2026-11-15T08:00 ", "2026-02-30T08:00",
         "2028-02-29T08:00", "2026-02-29T08:00", "2026-13-01T08:00", "2026-00-10T08:00", "2026-11-00T08:00",
         "2026-11-31T08:00", "2026-11-32T08:00", "0000-01-01T00:00", "0001-01-01T00:00", "9999-12-31T23:59",
         "2026-11-15T24:00", "2026-11-15T23:60", "2026-11-15T08:0", "26-11-15T08:00", "", "2026-11-15T08:00:00",
         "\uff12026-11-15T08:00", "2026-\uff111-15T08:00", "2026-1\uff11-15T08:00", "2026-11-\uff115T08:00",
         "2026-11-1\u0665T08:00", "2026-11-3\uff10T08:00", "2026-11-0\uff15T08:00", "2026-11-15T\uff108:00",
         "2026-11-15T0\uff18:00", "2026-11-15T2\uff11:00", "2026-11-15T08:\uff100", "2026-11-15T08:0\uff15"]
SLOTS = [None, None, None, "08:00", "00:00", "23:59", "24:00", "8:00", "", "08:60", "08:00\n", "0\uff18:0\uff10",
         "2\uff13:00", "\uff108:00", "08:00 ", "19:30", "29:00", "08:\uff100"]
AMOUNTS = [None, None, 1.0, 0.5, 0.0, -1.0, 100000.0, 100000.1, 1e-06, 9e-07, 0.1234567, 0.123456, 1.0000001,
           float("inf"), float("nan"), 2.5e-05, 99999.9999999]
UNITS = [None, None, "tablets", "", "  ml ", "a \u00a0 b\tc", "u" * 40, "u" * 41, "u" * 20 + "   " + "u" * 20, "\u00b5g"]
NOTES = [None, None, "", "  with food  ", "n" * 1000, "n" * 1001, " " + "n" * 1000 + "\u2003", "\U0001f48a" * 1000, "a\x1cb\x1c"]
ZONES = ["UTC", "America/New_York", "Asia/Tokyo", "Asia/Kathmandu", "Pacific/Kiritimati", "Pacific/Niue",
         "Australia/Lord_Howe"]


CHECKED = {"med": ["examplol", "fictivam", "placebrin", "gone", "", "Examplol"], "t": TIMES,
           "status": ["taken", "late", "skipped", "", "Taken", "missed"], "note": NOTES, "slot": SLOTS, "amount": AMOUNTS,
           "unit": UNITS, "asneeded": [True, False]}
# an export's may be of any kind
BROUGHT = {**CHECKED, "med": [None, "", " ", 5, " examplol ", "m" * 300, "m" * 301], "name": [None, "", 0, 5, " ", "n" * 300, "n" * 301],
           "t": TIMES + [None, 5], "status": CHECKED["status"] + [None, ["taken"]], "note": NOTES + [5, 0, [], ["x"]],
           "slot": SLOTS + [0, 800], "amount": [a for a in AMOUNTS if a is None or abs(a) < 1e9] + [0, 2, 100000, 100001, 2 ** 40, 10 ** 30, True, "2", []],
           "unit": UNITS + [5, 0, False], "asneeded": [True, False, None, 1, 0, 0.0, "no", "", [], {}],
           "tz": [None, "", "Asia/Tokyo", "asia/tokyo", "Nowhere/Here", 5, ["UTC"], "UTC", "a b", "x" * 65]}


def drawn(r, base, pools, whole):
    """Each value of each pool in the base once, then as many with up to three drawn as asked"""
    out = [{**base, key: value} for key, pool in pools.items() for value in pool]
    for _ in range(whole):
        out.append({**base, **{key: r.choice(pools[key]) for key in r.sample(list(pools), r.randrange(4))}})
    return out


def check(r, n):
    from server import med_log
    base = {"med": "examplol", "t": TIMES[0], "status": "taken", "note": None, "slot": None, "amount": None, "unit": None, "asneeded": False}
    out = []
    for sent in drawn(r, base, CHECKED, n):
        phone, keep = r.random() < 0.4, r.choice([None, "gone"])
        with _meds.told(phone=phone), mock.patch.object(med_log, "medications", lambda db, pid: {k: n or k for k, n in KEYS.items()}):
            try:
                said = med_log.check(None, 1, sent["med"], sent["t"], sent["status"], sent["note"], sent["slot"],
                                     datetime.date(2026, 11, 16), keep, {"amount": sent["amount"], "unit": sent["unit"]}, sent["asneeded"])
            except med_log.DoseError as e:
                said = str(e)
        out.append(_meds.line("check", [phone, keep, "2026-11-16", sent], said))
    return out


def export(r, n):
    from server import export
    base = {"id": 7, "med": "examplol", "name": "Examplol 10 mg", "t": TIMES[0], "status": "late", "note": "", "slot": None,
            "amount": 2, "unit": "tablets", "asneeded": False, "tz": "America/New_York"}
    made = drawn(r, base, BROUGHT, n) + [{k: v for k, v in base.items() if k != key} for key in base] + [None, [], "x", 5]
    out = []
    for x in made:
        phone = r.random() < 0.4
        with _meds.told(phone=phone):
            try:
                said = export._dose(x)
            except ValueError as e:
                said = str(e)
        out.append(_meds.line("export", [phone, x], said))
    return out


def against(dose, now, zone):
    from server import med_log, phone_zones
    there = phone_zones.there(dose, now, ZoneInfo(zone))
    if med_log.ahead(dose["t"], there):
        said = "ahead"
    else:
        held = med_log.beside(dose, there)
        said = "as it is" if held is dose else held
    return _meds.line("until", [dose, now, zone], said)


def twice():
    """New York's 01:30 that comes twice, 05:30 and 06:30 by UTC: the later is now, so none taken is left out"""
    return [against({"med": "examplol", "t": t, "status": "taken", "slot": None, "tz": "UTC"}, "2026-11-01T01:30", "America/New_York")
            for t in ("2026-11-01T05:30", "2026-11-01T06:30", "2026-11-01T06:31")]


def until(r):
    zone = r.choice(ZONES)
    now = datetime.datetime(2026, *r.choice([(11, 1), (3, 8), (11, 15), (4, 5), (10, 4), (12, 31)]), r.randrange(24), r.choice([0, 15, 30, 59]))
    t = now + datetime.timedelta(minutes=r.choice([0, 1, -1, 30, 119, 120, 121, -120, 720, -720, r.randrange(-2000, 2000)]))
    slot = r.choice([None, "x", "x", "08:00", "23:59", "00:00"])
    if slot == "x":
        slot = f"{now + datetime.timedelta(minutes=r.choice([119, 120, 121, 0, 300, -300])):%H:%M}"
    dose = {"med": "examplol", "t": f"{t:%Y-%m-%dT%H:%M}", "status": r.choice(["taken", "late", "skipped"]), "slot": slot}
    if slot is None and r.random() < 0.5:
        dose["asneeded"] = True
    if r.random() < 0.7:
        dose["tz"] = r.choice(ZONES)
    return against(dose, f"{now:%Y-%m-%dT%H:%M}", zone)


def zone(r):
    from server import med_log, med_reminders
    lines = [{"med": r.choice(["examplol", "examplol", "fictivam"]), "times": r.choice([["08:00"], ["08:00", "20:00"], ["09:00"], []]),
              "from": r.choice(["2026-11-01", "2026-11-15", "2026-11-16", None, ""]), "until": r.choice([None, None, "", "2026-11-14", "2026-11-15"]),
              "tz": r.choice(["", "Asia/Tokyo", "Asia/Tokyo", "America/New_York"])} for _ in range(r.randrange(4))]
    dose = {"med": "examplol", "t": r.choice(["2026-11-15T08:00", "2026-11-15T08:01"]), "slot": r.choice([None, "08:00", "08:00", "08:00"])}
    own = r.choice(["", "Europe/Paris"])
    with mock.patch.object(med_reminders, "listing", lambda db, pid: lines):
        return _meds.line("zone", [lines, dose, own], med_log.zone_of(None, 1, dose, own))


def lines(seed="meds_doses", times=1):
    _meds.server()
    r = random.Random(seed)
    return check(r, 120 * times) + export(r, 120 * times) + twice() + [make(r) for make, n in ((until, 250), (zone, 80)) for _ in range(n * times)]
