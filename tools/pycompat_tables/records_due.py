"""records_due: what 0.4.2's notify.py finds due of made-up profiles, and the sentences med_log.py and measures.py say of
doses. A line is a name, its arguments as a JSON list, then JSON.

  due        [rows, watch, the instant, the server's day, the server's zone, since];
             [notify._dose_times from since to the instant, notify._open_doses of them, what notify.due_doses and
              due_refills make or queue again, whether notify._still_due of each queued dose]
  medlog     [rows, watch, the instant, the server's day, the server's zone, the watch summary's zone, the person's,
             first day, last day]; [measures.medlog's rows, newest first, and its lines]
  said       [logged, taken, late, skipped]; med_log.said
  scheduled  [scheduled, taken, late, skipped, other]; med_log.said_scheduled"""
import random
from datetime import datetime, timedelta, timezone

from pycompat_tables import _feed, _meds, _schedules

CRATE = "records"
UNICODE = "15.0.0"

CASES = 170
LOGS = 90
SEED = 72_000
NOWS = ["2026-11-15T12:00:00+00:00", "2026-11-01T06:05:00+00:00", "2026-11-01T05:35:00+00:00",
        "2026-03-08T07:05:00+00:00", "2026-11-15T14:05:00+00:00", "2026-11-16T04:55:00+00:00",
        "2026-11-15T23:59:30+00:00", "2026-10-25T01:05:00+00:00"]
STAMP = "%Y-%m-%dT%H:%M"


def local_zone(name):
    return _feed.ZoneInfo(name)


def doses(r, tables, meds, now, local):
    """Doses logged at and about the lines' times, some with their time of the schedule"""
    rid = 1
    for line in tables["med_reminders"]:
        body = line["body"]
        m = next((m for m in meds if m["key"] == body["med"]), None)
        if m is None:
            continue
        for hm in body["times"]:
            if r.random() < .6:
                continue
            day = local.date() - timedelta(days=r.choice([0, 0, 0, 1, 2, 30]))
            at = datetime.combine(day, datetime.strptime(hm, "%H:%M").time()) \
                + timedelta(minutes=r.choice([0, 0, 2, -2, 25, 31, -31, 119, 121, -119, -121, 300]))
            stamp = int(now.timestamp()) - r.choice([0, 60, 900, 3600, 86400 * 3])
            dose = {"med": m["key"], "name": m["name"], "t": at.strftime(STAMP), "note": r.choice(["", "n" * 1200]),
                    "status": r.choice(["taken", "taken", "late", "skipped"]),
                    "slot": r.choice([hm, hm, None, "", "03:00"]), "amount": r.choice([1, None, 0.5]),
                    "unit": r.choice(["tablet", ""]), "asneeded": r.random() < .08,
                    "tz": r.choice(["", body["tz"], _feed.NY, "Asia/Kolkata"])}
            tables["med_doses"].append(_feed.stamped(rid, dose, at=stamp))
            rid += 1
            if r.random() < .2:
                tables["med_doses"].append(_feed.stamped(rid, dict(dose, slot=None), at=stamp))
                rid += 1


def phone_of(r, tables, meds, local):
    """The phone's doses of the lines' medicines, at and about their times"""
    rows = []
    for line in tables["med_reminders"]:
        m = next((m for m in meds if m["key"] == line["body"]["med"]), None)
        for hm in line["body"]["times"]:
            if m is None or r.random() < .65:
                continue
            at = datetime.combine(local.date() - timedelta(days=r.choice([0, 0, 1])),
                                  datetime.strptime(hm, "%H:%M").time()) \
                + timedelta(minutes=r.choice([0, 3, -10, 16, 125, -125]))
            rows.append([at.strftime(STAMP) + ":00" + r.choice(["", "-05:00", "-04:00", "Z"]), m["name"],
                         r.choice(["taken", "taken", "skipped", "snoozed"]), r.choice([1, 2.5, None]), "tablet", "app"])
    if not rows and r.random() < .7:
        return None
    return {"tz": r.choice([_feed.NY, "UTC", None]), "med_doses": rows}


def made(r, now, today):
    """A profile with lines due about now, doses logged, and who turned notifications on"""
    tables = _feed.profile("Fictional")
    meds = _feed.medicines(r, tables, today) if r.random() < .93 else []
    user_zone = r.choice(["", _feed.NY, _feed.NY, "Asia/Tokyo", "Europe/London", "Bad/Zone"])
    line_zone = r.choice([_feed.NY, _feed.NY, "UTC", "Europe/London", ""])
    local = now.astimezone(local_zone(line_zone or (user_zone if user_zone not in ("", "Bad/Zone") else "UTC")))
    local = local.replace(tzinfo=None, second=0, microsecond=0)
    rid = 1
    for m in meds:
        for _ in range(r.choice([0, 1, 1, 2, 2])):
            line = _feed.reminder(r, rid, m, local)
            if r.random() < .75:
                line["body"]["tz"] = line_zone
            if line["body"]["from"] == "0001-01-01":
                line["body"]["from"] = "2026-03-01"
            tables["med_reminders"].append(line)
            rid += 1
    for i, m in enumerate(meds):
        if r.random() < .5:
            row = _feed.supply_row(r, i + 1, m)
            row["body"].update(lead=r.choice([row["body"]["lead"], 60, 400, 400]),
                               remind=r.random() < .95, off=r.random() < .03)
            row["body"]["counts"][0].update(day=r.choice(["2026-11-14", "2026-10-20", "2026-03-01"]),
                                            amount=r.choice([30, 60, 100]), unit="tablet")
            tables["med_supply"].append(row)
            if r.random() < .75:
                tables["med_reminders"] = [x for x in tables["med_reminders"] if x["body"]["med"] != m["key"]]
                tables["med_reminders"].append(_feed.steady_line(r, rid, m))
                rid += 1
    for i, user in enumerate((1, 2)):
        zone = user_zone if user == 1 else r.choice(["", "Asia/Tokyo", _feed.NY])
        if zone:
            tables["settings"].append(_feed.zone_setting(i + 1, user, zone))
    stamp = int(now.timestamp())
    for user in (1, 2, 3):
        for kind in ("doses", "refills"):
            if r.random() < (.85 if user < 3 else .25):
                tables["notify_optins"].append({"user_id": user, "profile_id": 1, "kind": kind,
                                                "created": stamp - r.choice([86400 * 9] * 5 + [600, 60, 0, -60])})
    if r.random() < .12:
        tables["users"][r.choice([0, 1])]["disabled"] = 1
    if r.random() < .12:
        tables["memberships"].pop(r.choice([0, 1]))
    doses(r, tables, meds, now, local)
    return tables, meds, local, user_zone


def sent_rows(r, tables, keys, now):
    """notify_sent: some of what would be made is there already, under today's key or the one of before 0.3.4"""
    stamp = int(now.timestamp())
    rid, seen = 1, set()
    for key, user, kind, hm, day, at in keys:
        what = r.random()
        if what > .35:
            continue
        state, created = "sent", stamp - r.choice([0, 60, 900, 86400, 86400 * 2])
        if kind == "refills":
            state = r.choice(["sent", "queued", "failed", "dropped", "failed"])
        elif what < .12:
            key = f"doses:1:{day}:{hm}:{user}"
            created = at + r.choice([0, 30, -30])
        if key in seen:
            continue
        seen.add(key)
        tables["notify_sent"].append({"id": rid, "key": key, "user_id": user, "profile_id": 1, "kind": kind,
                                      "state": state, "tries": 1, "next_at": created, "created": created, "sent": None})
        rid += 1


def due_case(n):
    r = random.Random(SEED + n)
    now = datetime.fromisoformat(r.choice(NOWS))
    server_zone = r.choice(["UTC", "UTC", _feed.NY, "Asia/Kolkata"])
    today = now.astimezone(local_zone(server_zone)).date().isoformat()
    tables, meds, local, _ = made(r, now, today)
    watch = phone_of(r, tables, meds, local)
    stamp = int(now.timestamp())
    since = stamp - r.choice([900, 900, 3600, 86399, 5 * 86400])

    return due_of(tables, watch, now, today, server_zone, since, r)


def due_of(tables, watch, now, today, server_zone, since, r=None):
    """What the server finds due of these tables; r: picks rows already sent to put in them"""
    stamp = int(now.timestamp())

    def run(s, db):
        notify = s["notify"]
        notify._refills_seen.clear()
        before = {x["key"]: (x["state"], x["created"]) for x in db.execute("SELECT key, state, created FROM notify_sent")}
        notify.due_doses(db, now.timestamp())
        notify.due_refills(db, now.timestamp())
        after = db.execute("SELECT key, user_id, kind, state, created FROM notify_sent ORDER BY id")
        return [[x["kind"], x["key"], x["user_id"]] for x in after if before.get(x["key"]) != (x["state"], x["created"])]

    if r is not None:
        # what would be made with nothing sent yet, from which the rows already there are picked
        with _feed.reading(tables, now, today, server_zone, watch) as (db, s):
            keys = []
            for kind, key, user in run(s, db):
                parts = key.split(":")
                hm, day, at = "00:00", today, stamp
                if kind == "doses":
                    at = int(parts[2])
                    for row, d, h, when in s["notify"]._dose_times(db, 1, at, at):
                        hm, day = h, d.isoformat()
                keys.append((key, user, kind, hm, day, at))
        sent_rows(r, tables, keys, now)
    with _feed.reading(tables, now, today, server_zone, watch) as (db, s):
        notify = s["notify"]
        due = notify._dose_times(db, 1, since, stamp)
        moments = [[x["id"], day.isoformat(), hm, int(at)] for x, day, hm, at in due]
        still_open = [[x["id"], day.isoformat(), hm, int(at)] for x, day, hm, at in notify._open_doses(db, 1, due)]
        stills = [[key, notify._still_due(db, {"key": key, "profile_id": 1})]
                  for key in [x["key"] for x in tables["notify_sent"] if x["kind"] == "doses"]
                  + [f"doses:1:{m[3]}:1" for m in moments[:4]]]
        new = run(s, db)
    args = [{k: v for k, v in tables.items() if v}, watch, now.isoformat(), today, server_zone, since]
    return args, [moments, still_open, new, stills]


def log_case(n):
    r = random.Random(SEED + 500_000 + n)
    now = datetime.fromisoformat(r.choice(NOWS))
    server_zone = r.choice(["UTC", _feed.NY])
    today = now.astimezone(local_zone(server_zone)).date().isoformat()
    tables, meds, local, _ = made(r, now, today)
    for line in tables["med_reminders"]:
        # a count of every day since the year 1900 is a count of forty thousand: a few months show the same
        if line["body"]["from"] < "2025-06-01":
            line["body"]["from"] = r.choice(["2025-06-01", "2026-10-01"])
        if r.random() < .05:
            line["body"]["from"] = "2026-02-30"
    # some doses of a medicine hidden or deleted, and of one the records never had
    for i, row in enumerate(tables["med_doses"]):
        if r.random() < .06:
            row["body"]["med"] = r.choice(["own:gone", "examplol", ""])
        if r.random() < .03:
            row["body"]["t"] = r.choice(["soon", "2026-11", "2026-11-14", "2026-02-30T08:00"])
        if r.random() < .03:
            row["body"]["status"] = "other"
        if r.random() < .04:
            row["body"]["name"] = ""
    watch = phone_of(r, tables, meds, local)
    if watch and r.random() < .5:
        watch["med_doses"].append([local.strftime(STAMP), r.choice(["Unlisted 5 mg", "Examplol", "Fictivam 1 mg"]),
                                   "taken", 1, "tablet", "app"])
    watch_zone = (watch or {}).get("tz") or "UTC"
    wall = r.choice(["", _feed.NY, "Asia/Tokyo", "Bad/Zone"])
    days = sorted([(local.date() - timedelta(days=r.choice([0, 0, 1, 7, 30, 90, 700]))).isoformat() for _ in range(2)])
    if r.random() < .4:
        days = ["0001-01-01", "9999-12-31"]
    return log_of(tables, watch, now, today, server_zone, watch_zone, wall, days)


def log_of(tables, watch, now, today, server_zone, watch_zone, wall, days):
    with _feed.reading(tables, now, today, server_zone, watch) as (db, s):
        from server import measures
        data = _feed.assembled(db, s, 1)
        cfg = {"dates": {"timeZone": wall}} if wall else {}
        c = measures.Ctx(watch, data, cfg)
        block = measures.medlog(c, lambda d: days[0] <= d <= days[1], None)
    args = [{k: v for k, v in tables.items() if v}, watch, now.isoformat(), today, server_zone, watch_zone, wall, *days]
    return args, [block["rows"], block["lead"]]


# ---------------------------------------------------------------- made to the edge of a rule

MIDDAY = "2026-11-15T12:00:00+00:00"   # ten minutes after the line's time
EVERY = ["mo", "tu", "we", "th", "fr", "sa", "su"]


def moment(text):
    return int(datetime.fromisoformat(text + "+00:00").timestamp())


def one_line(rid, times=("11:50",), tz="UTC", med="own:1", remind=1, paused=0, **more):
    body = {"med": med, "name": "Examplol", "times": list(times), "amounts": [{"amount": 1, "unit": "tablet"} for _ in times],
            "days": list(EVERY), "from": "2026-01-01", "until": None, "tz": tz, "asneeded": False, "dose": None, **more}
    return _feed.stamped(rid, body, remind=remind, paused=paused)


def typed(rid, t, logged=MIDDAY[:16], changed=None, **more):
    body = {"med": "own:1", "name": "Examplol", "t": t, "note": "", "status": "taken", "slot": None, "amount": 1,
            "unit": "tablet", "asneeded": False, "tz": "", **more}
    row = _feed.stamped(rid, body, at=moment(logged))
    if changed:
        row.update(changed_by=1, changed_name="sample", changed=moment(changed))
    return row


def examplol(lines=None, doses=(), medicine=None, created=0, kinds=("doses",), settings=()):
    """A profile of one medicine of the person's own, their notifications on"""
    tables = _feed.profile("Made Up")
    body = {"key": "own:1", "own": True, "name": "Examplol 5 mg", "start": "2026-01-01", **(medicine or {})}
    tables["med_entries"] = [_feed.stamped(1, body)]
    tables["med_reminders"] = lines if lines is not None else [one_line(1)]
    tables["med_doses"] = list(doses)
    tables["notify_optins"] = [{"user_id": 1, "profile_id": 1, "kind": k, "created": created} for k in kinds]
    tables["settings"] = list(settings)
    return tables


def phone(*rows):
    return {"tz": "UTC", "med_doses": [[t, name, "taken", 1, "tablet", "app"] for t, name in rows]}


def edges():
    """Each: (tables, watch, the instant)"""
    day = "2026-11-15T"
    for t in ("09:49", "09:50", "09:51", "11:19", "11:20", "13:49", "13:50", "13:51"):
        yield examplol(doses=[typed(1, day + t, logged=day + "14:00")]), None, MIDDAY
    yield examplol(doses=[typed(1, day + "11:40", status="late")]), None, MIDDAY
    for logged in ("11:44", "11:45"):
        yield examplol(doses=[typed(1, day + "11:50", logged=day + logged)]), None, MIDDAY
    yield examplol(doses=[typed(1, day + "11:50", logged=day + "11:00", changed=day + "11:50")]), None, MIDDAY
    yield examplol(doses=[typed(1, day + "11:50", asneeded=True)]), None, MIDDAY
    # logged for a time of the schedule, on another clock
    for status, clock in (("taken", "10:49"), ("taken", "09:49"), ("taken", "09:51"), ("late", "11:45"), ("late", "11:55")):
        t = datetime.fromisoformat(day + clock) + timedelta(hours=5, minutes=30)
        yield examplol(doses=[typed(1, t.strftime(STAMP), slot="11:50", status=status, tz="Asia/Kolkata")]), None, MIDDAY
    two = lambda: [one_line(1), one_line(2, tz="Europe/Paris")]
    for tz, t in (("UTC", "11:45"), ("Europe/Paris", "11:45"), ("", "11:45")):
        yield examplol(two(), doses=[typed(1, day + t, slot="11:50", tz=tz)]), None, MIDDAY
    yield examplol(two(), doses=[typed(1, day + "11:45", slot="11:50", tz="Europe/Paris")]), None, \
        "2026-11-15T11:00:00+00:00"
    # a typed dose for another time, logged when the phone says one was taken
    lines = [one_line(1, ("08:00", "11:50"))]
    for at in ("11:30", "11:34", "11:35", "11:52"):
        yield examplol(lines, doses=[typed(1, day + "08:00", logged=day + at)]), \
            phone((day + "11:50", "Examplol")), MIDDAY
    for name in ("Examplol", "Examplol 5 mg", "Examplol 10 mg"):
        yield examplol(), phone((day + "11:50", name)), MIDDAY
    for near in ("2026-11-13", "2026-11-14", "2026-11-17"):
        yield examplol(), phone((near + "T11:50", "Examplol")), MIDDAY
    yield examplol(medicine={"stop": "2026-11-14"}), None, MIDDAY
    yield examplol(medicine={"stop": "2026-11-15"}), None, MIDDAY
    yield examplol(medicine={"start": "2026-11-16"}), None, MIDDAY
    # a day between the times the records say it was taken
    for again in ("2026-11-10", "2026-11-20"):
        tables = examplol([one_line(1, med="examplol")])
        tables["med_entries"] = []
        tables["events"] = [{"id": i + 1, "profile_id": 1, "import_id": 1, "cost_seq": None, "key_hash": None,
                             "body": {"k": "med", "t": day_, "title": "Examplol 5 mg"}, "detail": detail, "cost": None}
                            for i, (day_, detail) in enumerate((("2026-01-01", {"end": "2026-02-01", "status": "Stopped"}),
                                                                (again, {"status": "Active"})))]
        yield tables, None, MIDDAY
    # a phone's dose of the evening before
    for t in ("2026-11-14T23:55", "2026-11-14T22:00"):
        yield examplol([one_line(1, ("00:05",))]), phone((t, "Examplol")), "2026-11-15T00:10:00+00:00"
    yield examplol([one_line(1, paused=1), one_line(2, asneeded=True), one_line(3, remind=0)]), None, MIDDAY
    # the window, by the fraction of a second the look is at
    for now in ("12:05:00", "12:05:00.500000", "12:04:59.500000", "11:50:00"):
        yield examplol(), None, day + now + "+00:00"
    for created in ("11:49", "11:50", "11:51"):
        yield examplol(created=moment(day + created)), None, MIDDAY
    supply = _feed.stamped(1, {"med": "own:1", "name": "Examplol", "remind": True, "off": False, "lead": 60,
                               "counts": [{"day": "2026-11-14", "amount": 30, "unit": "tablet"}]})
    # a phone's dose with an offset that puts it on the line's day from the day before
    yield examplol([one_line(1, ("00:05",))]), phone(("2026-11-14T19:05:00-05:00", "Examplol")), \
        "2026-11-15T00:10:00+00:00"
    # a phone's dose sent with no hyphens in its day
    yield examplol(), phone(("20261115T1150", "Examplol")), MIDDAY
    # Stopped taking pressed in the very second of the dose, and one before it
    for before in (0, 1):
        marked = {"day": "2026-11-15", "at": moment(day + "11:50") - before}
        yield examplol(medicine={"stop": "2026-11-15", "marked": marked}), None, MIDDAY
    # put right before it was logged
    yield examplol(doses=[typed(1, day + "11:50", logged=day + "11:50", changed=day + "11:00")]), None, MIDDAY
    # two who asked in the same second: the first of them to be put in, whose zone the line's times are
    tables = examplol([one_line(1, ("07:00",), tz="")], settings=[
        _feed.zone_setting(1, 1, "Asia/Tokyo"), _feed.zone_setting(2, 2, _feed.NY)])
    tables["notify_optins"] = [{"user_id": u, "profile_id": 1, "kind": "doses", "created": 0} for u in (2, 1)]
    yield tables, None, MIDDAY
    # a supply counted on the day it is where the person is
    for lead in range(24, 34):
        row = {"id": 1, "key": "meds.refillLead", "profile_id": 1, "user_id": None, "value": lead, "sealed": None,
               "changed": 1, "changed_by": None}
        tables = examplol(kinds=("refills",), settings=[_feed.zone_setting(2, 1, "Pacific/Auckland"), row])
        tables["med_supply"] = [_feed.stamped(1, {"med": "own:1", "name": "Examplol", "remind": True, "off": False,
                                                  "counts": [{"day": "2026-11-14", "amount": 30, "unit": "tablet"}]})]
        yield tables, None, "2026-11-15T20:00:00+00:00"
    for now in ("08:59:59", "09:00:00"):
        tables = examplol(kinds=("refills",))
        tables["med_supply"] = [supply]
        yield tables, None, day + now + "+00:00"


def log_edges():
    """Each: (tables, watch)"""
    day = "2026-11-14T"
    doses = [typed(i + 1, t) for i, t in enumerate((day + "08:00", "2026-11-1", "2026-11-14", "2026-1-14T08:00", "soon"))]
    doses += [typed(9, day + "09:00", status="missed"), typed(10, day + "09:01", med="own:gone"),
              typed(11, day + "09:02", note="n" * 1200)]
    yield examplol(doses=doses), None
    # with no schedule, what was taken late was taken
    yield examplol([], doses=[typed(1, day + "08:00", status="late"), typed(2, day + "09:00"),
                              typed(3, day + "10:00", status="skipped")]), None
    tables = examplol()
    tables["med_entries"].append(_feed.stamped(2, {"key": "own:2", "own": True, "name": "Samplor",
                                                   "start": "2026-01-01"}))
    watch = phone((day + "08:00", "Samplor"), (day + "08:05", "Unlisted"), (day + "07:00", "Examplol 5 mg"))
    yield tables, watch
    # a phone's dose of a medicine the records list, hidden by hand
    tables = examplol()
    tables["events"] = [{"id": 1, "profile_id": 1, "import_id": 1, "cost_seq": None, "key_hash": None,
                         "body": {"k": "med", "t": "2026-01-01", "title": "Fictivam 1 mg"}, "detail": {}, "cost": None}]
    tables["med_entries"].append(_feed.stamped(2, {"key": "fictivam", "hidden": True}))
    yield tables, phone((day + "08:00", "Fictivam"), (day + "08:05", "Unlisted"))


def edge_lines():
    now = datetime.fromisoformat(MIDDAY)
    for tables, watch, at in edges():
        at = datetime.fromisoformat(at)
        yield _meds.line("due", *due_of(tables, watch, at, "2026-11-15", "UTC", int(at.timestamp()) - 86400))
    for tables, watch in log_edges():
        yield _meds.line("medlog", *log_of(tables, watch, now, "2026-11-15", "UTC", "UTC", "", ["2026-01-01", "2026-12-31"]))


def sentences():
    med_log = _meds.server()[1]
    for logged in (0, 1, 2, 14):
        for taken in (0, 1, 12):
            for late in (0, 1):
                for skipped in (0, 2):
                    c = {"logged": logged, "taken": taken, "late": late, "skipped": skipped}
                    yield _meds.line("said", list(c.values()), med_log.said(c))
    for scheduled in (0, 1, 2, 14):
        for taken in (0, 9):
            for late in (0, 1):
                for skipped in (0, 2):
                    for other in (0, 1, 3):
                        c = {"scheduled": scheduled, "taken": taken, "late": late, "skipped": skipped, "other": other}
                        yield _meds.line("scheduled", list(c.values()), med_log.said_scheduled(c))


def lines():
    yield from sentences()
    yield from edge_lines()
    for name, case, count in (("due", due_case, CASES), ("medlog", log_case, LOGS)):
        for n in range(count):
            try:
                made_ = case(n)
            except (ValueError, TypeError, KeyError, AttributeError):
                continue   # what the server fails on has nothing to write down
            yield _meds.line(name, *made_)
