"""records_calendar: what 0.4.2's calendar.py writes of made-up profiles. A line is a name, its arguments as a JSON
list, then JSON.

  feed  [rows, watch, feed, base, the instant, the server's day, the server's zone]; calendar.build's text
  zone  [name, first year, last year]; med_reminders.vtimezone's lines, folded as the feed folds them"""
import random
from datetime import date, datetime, timedelta

from pycompat_tables import _feed, _meds, _schedules

CRATE = "records"
UNICODE = "15.0.0"

CASES = 130
SEED = 71_000
NOWS = ["2026-11-15T12:00:00+00:00", "2026-11-01T05:30:00+00:00", "2026-03-08T06:59:00+00:00",
        "2026-10-25T00:30:00+00:00", "2026-11-15T23:59:59+00:00", "2026-12-31T23:00:00+00:00"]
ZONES = ["UTC", _feed.NY, _feed.NY, "Europe/London", "Asia/Kolkata", "Australia/Lord_Howe", "Pacific/Auckland",
         "Europe/Dublin", "Not/AZone", None, "utc", "GMT", "Etc/UTC"]
WORDS = ["Made-up visit", "Semi; colons, and \\ slashes", "Two\nlines\r\nand\rmore", "Exam\u202eple\u200f \x07bell\ttab",
         "Fictional Clinic, 12 Example Street, suite " + "é" * 60, "診察" * 40, "\U0001f48a" * 30, "  padded  ", "", None]
UPCOMING = ["2026-11-15", "2026-11-15T09:30", "2026-11-14T23:30:00Z", "2026-11-14T23:30:00z",
            "2026-11-16T00:30:00+02:00", "2026-11-16T00:30:00+0200", "2026-11-16T00:30:00+02", "2026-11-16 10:30:00",
            "2026-12-01T10:30:00-05:00", "2026-11-01T01:30", "2027-03-14T02:30", "2026-11-14", "2027-12-20",
            "2027-12-21", "2027-12-20T23:30", "9999-12-31", "9999-12-31T23:30:00Z", "soon", "2026-11-20Tnoon",
            "2026-11-20T10:00+05:00extra", "2026-11-21T24:00", "20261122", "2026-W48-1", None, 20261125]
PANELS = ["CBC panel", "Lipid panel", "Metabolic", "Thyroid; TSH", "A" * 90, None, ""]
GAPS = [20, 21, 30, 45, 76, 91, 182, 365, 400, 401]


def upcoming(r, today):
    out = []
    for _ in range(r.choice([0, 1, 2, 4, 7])):
        near = (today + timedelta(days=r.choice([-1, 0, 1, 10, 399, 400, 401]))).isoformat()
        u = {"t": r.choice(UPCOMING + [near, near + "T08:00"]), "title": r.choice(WORDS), "where": r.choice(WORDS),
             "who": r.choice(WORDS)}
        if r.random() < .3:
            u["key"] = r.choice(["ccda:1", "ccda:2", ""])
        out.append(u)
        if r.random() < .25:
            out.append(dict(u, title=r.choice([u["title"], "Another"])))
    return out


def labs(r, tables, today):
    rid = 1
    for sid in range(1, r.choice([1, 2, 4, 6])):
        panel, name = r.choice(PANELS), r.choice(["Glucose", "LDL", "ALT", "TSH", "  Sodium  "])
        body = {"name": name, "unit": "mg/dL", "panel": panel}
        if r.random() < .08:
            body["watch"] = True
        tables["series"].append({"id": sid, "profile_id": 1, "import_id": 1, "key_hash": None, "body": body})
        gap = r.choice(GAPS)
        last = today - timedelta(days=r.choice([0, 1, gap // 2, gap // 2 + 1, gap, gap + gap // 2, gap * 2, -5]))
        days = [last]
        for _ in range(r.choice([2, 3, 3, 4, 6])):
            days.append(days[-1] - timedelta(days=max(1, gap + r.choice([0, 0, 1, -2, gap // 4, gap // 4 + 1, -gap // 3]))))
        if r.random() < .2:
            last2 = date(2200, 12, 20)
            days = [last2 - timedelta(days=30 * i) for i in range(5)]
        for d in days:
            t = d.isoformat() + r.choice(["", "T08:10:00-05:00", "T23:00:00Z"])
            point = [t, 1.5, None, None, "", "1.5", "x"] if r.random() < .9 else r.choice(
                [{"t": t, "v": 1}, [], {"v": 2}, ["undated"], [None, 2], "text"])
            tables["results"].append({"id": rid, "profile_id": 1, "import_id": 1, "series_id": sid, "body": point})
            rid += 1


def people(r, uid):
    return r.choice([[], [{"id": uid, "name": "one"}], [{"id": 1, "name": "one"}, {"id": 2, "name": "two"}],
                     [{"id": 3, "name": "three"}]])


def dates(r, tables, today):
    day = lambda: r.choice([(today + timedelta(days=r.choice([-400, -1, 0, 1, 30]))).isoformat(), "1900-01-01",
                            "2200-12-31", "9999-12-31", "9999-12-30"])
    for i in range(1, r.choice([1, 2, 4])):
        body = {"text": r.choice(["Ask about it; soon", "Book, then call", "é" * 80]), "done": r.random() < .2,
                "due": r.choice([day(), day(), ""])}
        if r.random() < .7:
            body["show_for"] = people(r, 1)
        elif r.random() < .6:
            body.update(r.choice([{"show": True}, {"show": False}, {"show": True, "show_by": 2, "show_name": "two"}]))
        tables["followups"].append(_feed.stamped(i, body, by=r.choice([1, 2, None]), changed_by=r.choice([None, None, 1, 2])))
    for i in range(1, r.choice([1, 2, 3])):
        rule = r.choice(["hipaa", "gdpr", "other"])
        body = {"to": r.choice(["Made Clinic", "Sample, Lab"]), "rule": rule, "status": r.choice(
            ["waiting", "extended", "received", "waiting"]), "sent": r.choice(
            ["2026-11-01", "2026-01-31", "2025-12-31", "9999-12-01", "9998-12-31"]),
            "extended": r.random() < .4, "show_for": people(r, 1)}
        if rule == "other":
            body["days"], body["ext_days"] = r.choice([1, 45, 365]), r.choice([None, 0, 30])
        tables["records_requests"].append(_feed.stamped(i, body, import_id=None))
    bills = r.choice([0, 1, 2])
    for i in range(1, bills + 1):
        tables["cost_bills"].append(_feed.stamped(i, {"day": "2026-10-01", "provider": r.choice(["Made Hospital", "", "  Lab; Co  "]),
                                                      "amount": 12.5, "what": "made-up"}))
    for i in range(1, r.choice([1, 2, 4])):
        body = {"of": "bill", "bill": r.choice([1, 2, 7]), "rule": "none", "level": "provider",
                "status": r.choice(["drafting", "sent", "decided"]), "care": None, "days": None, "outcome": None,
                "denied": "2026-11-02", "filed": None, "decided": None, "prev": None, "show_for": people(r, 1)}
        if r.random() < .6:
            rule, level = r.choice([("aca", "internal"), ("medicare", "redetermination"), ("ma", "plan"), ("other", "internal")])
            body.update({"of": None, "claim": "none:such", "rule": rule, "level": level, "care": "before"})
            if rule == "other":
                body["days"] = {"file": 30, "decide": 20}
            if body["status"] != "drafting":
                body["filed"] = r.choice(["2026-11-05", "9999-12-30", "2026-01-31"])
            if body["status"] == "decided":
                body.update({"decided": "2026-11-10", "outcome": r.choice(["upheld", "partly", "overturned"])})
        elif body["status"] != "drafting":
            body.update({"rule": "other", "days": {"file": 30, "decide": 20}, "filed": "2026-11-05"})
        else:
            body.update({"rule": "other", "days": {"file": 30}})
        if i > 1 and r.random() < .4:
            body["prev"] = i - 1
        tables["claim_appeals"].append(_feed.stamped(i, body))


def case(n):
    """One made-up feed: the line's arguments and what the server writes, or None where it fails"""
    r = random.Random(SEED + n)
    now = datetime.fromisoformat(r.choice(NOWS))
    server_zone = r.choice(["UTC", "UTC", _feed.NY, "Asia/Kolkata"])
    today = now.astimezone(_feed.ZoneInfo(server_zone)).date()
    tables = _feed.profile(r.choice(["Fictional", "Sam; O\u2019Example, jr", "N" * 80]))
    meds = _feed.medicines(r, tables, today.isoformat()) if r.random() < .85 else []
    tables["imports"][0]["meta"] = {"upcoming": upcoming(r, today)}
    tables["imports"][0].update(r.choice([{"origin": "upload", "format": "fhir"}, {"origin": "manual", "format": "sanguity"},
                                          {"origin": "upload", "format": "unknown-one"}]))
    if len(tables["imports"]) > 1 and r.random() < .5:
        tables["imports"][1]["meta"] = {"upcoming": upcoming(r, today)}
    labs(r, tables, today)
    local = now.astimezone(_feed.ZoneInfo(_feed.NY)).replace(tzinfo=None)
    rid = 1
    for m in meds:
        for _ in range(r.choice([0, 1, 1, 2])):
            line = _feed.reminder(r, rid, m, local if r.random() < .3 else None)
            if line["body"]["from"] == "0001-01-01":
                line["body"]["from"] = "1899-12-31"
            elif line["body"]["from"] == "2026-02-30":
                line["body"]["from"] = "2026-03-01"
            tables["med_reminders"].append(line)
            rid += 1
    for i, m in enumerate(meds):
        if r.random() < .6:
            tables["med_supply"].append(_feed.supply_row(r, i + 1, m))
            if r.random() < .75:
                tables["med_reminders"] = [x for x in tables["med_reminders"] if x["body"]["med"] != m["key"]]
                tables["med_reminders"].append(_feed.steady_line(r, rid, m))
                rid += 1
    dates(r, tables, today)
    setting = r.choice([None, "", _feed.NY, "Pacific/Auckland", "Bad/Zone", "utc", "Asia/Kolkata"])
    user = r.choice([1, 1, 1, 2, 3])
    if setting is not None:
        tables["settings"].append(_feed.zone_setting(1, user, setting))
    feed = {"profile_id": 1, "profile_name": tables["profiles"][0]["name"], "user_id": user,
            "details": r.choice(["full", "full", "minimal"]), "labs": r.random() < .85, "meds": r.random() < .9,
            "tz": r.choice(ZONES)}
    base = r.choice([None, "http://sanguity.example", "https://example.test/sanguity/", ""])
    watch = _feed.watch_of(r, meds, local)
    args = [{k: v for k, v in tables.items() if v}, watch, feed, base, now.isoformat(), today.isoformat(), server_zone]
    try:
        with _feed.reading(tables, now, today.isoformat(), server_zone, watch) as (db, s):
            said = s["calendar"].build(db, feed, base, now=now)
    except Exception:   # what the server fails on has no text to write down
        return None
    return args, said


# ---------------------------------------------------------------- made to the edge of a rule

MIDDAY = "2026-11-15T12:00:00+00:00"
EVERY = list(_schedules.WEEK)
ZONE_YEARS = [("UTC", 2020, 2030), ("America/New_York", 1966, 1976), ("America/New_York", 2005, 2009),
              ("Europe/Dublin", 1968, 1975), ("Africa/Casablanca", 2008, 2022), ("Africa/Monrovia", 1915, 1975),
              ("America/Sao_Paulo", 2015, 2030), ("Asia/Gaza", 2000, 2016), ("Europe/Moscow", 1990, 2016),
              ("America/Havana", 1960, 1980), ("Australia/Lord_Howe", 1985, 1995), ("Asia/Tehran", 2018, 2026),
              ("Pacific/Apia", 2009, 2023), ("America/Santiago", 2010, 2024), ("Asia/Kolkata", 1900, 1950),
              ("Europe/London", 1939, 1950)]


def line(rid, times=("08:00",), tz=_feed.NY, amounts=None, **more):
    body = {"med": "own:1", "name": "Examplol", "times": list(times),
            "amounts": amounts or [{"amount": 1, "unit": "tablet"} for _ in times], "days": list(EVERY),
            "from": "2026-01-01", "until": None, "tz": tz, "asneeded": False, "dose": None, **more}
    return _feed.stamped(rid, body, remind=1, paused=0)


def examplol(lines=(), medicine=None, **tables):
    """A profile of one medicine of the person's own"""
    out = _feed.profile("Made Up")
    body = {"key": "own:1", "own": True, "name": "Examplol 5 mg", "start": "1890-01-01", **(medicine or {})}
    out["med_entries"] = [_feed.stamped(1, body)]
    out["med_reminders"] = list(lines)
    for table, rows in tables.items():
        out[table] = rows
    return out


def listed(*listings, **change):
    """A profile whose medicine "examplol" the records list: (day, detail) for each listing; change: the person's"""
    out = _feed.profile("Made Up")
    for i, (day, detail) in enumerate(listings):
        body = {"k": "med", "t": day, "title": "Examplol 5 mg"}
        out["events"].append({"id": i + 1, "profile_id": 1, "import_id": 1, "cost_seq": None, "key_hash": None,
                              "body": body, "detail": detail, "cost": None})
    if change:
        out["med_entries"] = [_feed.stamped(1, {"key": "examplol", **change})]
    return out


def panel(rid, name, gap, last="2026-11-01", draws=4, **body):
    series = {"id": rid, "profile_id": 1, "import_id": 1, "key_hash": None,
              "body": {"name": name, "unit": "U/L", **body}}
    end = date.fromisoformat(last)
    results = [{"id": rid * 100 + i, "profile_id": 1, "import_id": 1, "series_id": rid,
                "body": [(end - timedelta(days=gap * i)).isoformat(), 1.0]} for i in range(draws)]
    return series, results


def labs_of(*panels):
    return {"series": [s for s, _ in panels], "results": [x for _, rows in panels for x in rows]}


def edges():
    """Each: (tables, the feed's settings, the instant)"""
    every = [line(1, ("08:00",)), line(2, ("09:00", "09:00"), amounts=[{"amount": None, "unit": ""}] * 2)]
    yield examplol(every, medicine={"name": "Exam  plol\x0bforte\x85x"}), {}, MIDDAY
    yield examplol(every, medicine={"name": "\u202e"}), {}, MIDDAY
    yield examplol([line(1, days=EVERY[:5]), line(2, days=EVERY[1:7])]), {}, MIDDAY
    for until in ("2027-01-00", "2026-12-32", "2027-13-05", "2027-02-30", "2027-00-00"):
        yield examplol([line(1, until=until)]), {}, MIDDAY
    yield examplol([line(1, **{"from": "1899-12-31"})]), {}, MIDDAY
    yield examplol([line(1, **{"from": "2201-01-01"})]), {}, MIDDAY
    for now in ("2005-11-15T12:00:00+00:00", "2004-11-15T12:00:00+00:00"):
        yield examplol([line(1, **{"from": "2004-01-01"}, until="2009-06-01")]), {}, now
        yield examplol([line(1, **{"from": "2004-01-01"})]), {}, now
        # one zone for two lines: from the earliest start to the latest end
        yield examplol([line(1, **{"from": "2004-06-01"}, until="2005-12-01"),
                        line(2, **{"from": "2001-01-01"}, until="2009-06-01"),
                        line(3, **{"from": "2004-01-01"}, until="2004-12-01")]), {}, now
    yield examplol([line(1, **{"from": "1850-01-01"})], medicine={"start": "1850-01-01"}), {}, MIDDAY
    # taken twice: turned on again during the second time
    twice = listed(("2026-01-01", {"end": "2026-02-01", "status": "Stopped"}),
                   ("2026-06-15", {"status": "Active", "instructions": "One\u202e a day\x07"}))
    twice["med_reminders"] = [line(1, med="examplol", resumed=[["2026-07-01", "2026-08-01"]])]
    yield twice, {}, MIDDAY
    yield twice, {"details": "minimal"}, MIDDAY
    for tz in ("gmt", "Etc/Utc", "etc/utc"):
        yield examplol([line(1)]), {"tz": tz}, MIDDAY
    for gap in (56, 59, 60, 63):
        yield examplol(**labs_of(panel(1, "ALT", gap, panel="Liver"))), {}, MIDDAY
    yield examplol(**labs_of(panel(1, "Steps", 30, panel="Watch", watch=True), panel(2, "ALT", 30))), {}, MIDDAY
    # a spelling learned since, charted with the lab of the other name
    yield examplol(**labs_of(panel(1, "ALT", 45, last="2026-06-01", draws=1), panel(2, "ALT (SGPT)", 30))), {}, MIDDAY
    for setting in (30, 1):
        row = {"id": 1, "key": "meds.refillLead", "profile_id": 1, "user_id": None, "value": setting, "sealed": None,
               "changed": 1, "changed_by": None}
        supply = _feed.stamped(1, {"med": "own:1", "name": "Examplol", "remind": True, "off": False,
                                   "counts": [{"day": "2026-11-14", "amount": 60, "unit": "tablet"}]})
        yield examplol([line(1)], med_supply=[supply], settings=[row]), {}, MIDDAY
    rows = [_feed.stamped(i + 1, {"text": text, "done": False, "due": "2026-11-20", "show_for": [{"id": uid, "name": "one"}]})
            for i, (text, uid) in enumerate([("Said", True), ("Said too", 1.0), ("", 1), ("Not this", 2.0)])]
    yield examplol(followups=rows), {}, MIDDAY
    # Stopped taking pressed: read on the line's clock, where it is a day on, and in the very minute of a time
    for at, tz in (("2026-11-19T20:00:00", "Pacific/Auckland"), ("2026-11-20T08:00:30", "UTC"),
                   ("2026-11-19T20:00:30", "UTC")):
        marked = {"day": "2026-11-20", "at": int(datetime.fromisoformat(at + "+00:00").timestamp())}
        yield examplol([line(1, ("08:00", "20:00"), tz=tz)],
                       medicine={"stop": "2026-11-20", "marked": marked}), {}, MIDDAY
    # turned on again before its medicine starts
    yield examplol([line(1, resumed=[["2026-01-05", "2026-02-01"]])], medicine={"start": "2027-01-01"}), {}, MIDDAY
    bill = _feed.stamped(1, {"day": "2026-10-01", "provider": "Made Hospital", "amount": 5, "what": "made-up"})
    decided = {"bill": 1, "claim": "none:such", "status": "decided", "outcome": "upheld", "care": "before",
               "denied": "2026-09-01", "filed": "2026-10-01", "decided": "2026-11-01", "prev": None,
               "show_for": [{"id": 1, "name": "one"}]}
    appeals = [_feed.stamped(1, {**decided, "of": "bill", "rule": "other", "level": "provider",
                                 "days": {"file": 30, "decide": 20}}),
               _feed.stamped(2, {**decided, "of": None, "rule": "aca", "level": "internal", "days": None})]
    yield examplol(cost_bills=[bill], claim_appeals=appeals), {}, MIDDAY


def edge_case(tables, settings, at):
    now = datetime.fromisoformat(at)
    today = now.date().isoformat()
    feed = {"profile_id": 1, "profile_name": "Made Up", "user_id": 1, "details": "full", "labs": True, "meds": True,
            "tz": "UTC", **settings}
    args = [{k: v for k, v in tables.items() if v}, None, feed, None, now.isoformat(), today, "UTC"]
    with _feed.reading(tables, now, today, "UTC", None) as (db, s):
        return args, s["calendar"].build(db, feed, None, now=now)


def lines():
    for name, y0, y1 in ZONE_YEARS:
        reminders = _feed.server()["med_reminders"]
        folded = "".join(_feed.server()["calendar"].fold(x) for x in reminders.vtimezone(name, y0, y1))
        yield _meds.line("zone", [name, y0, y1], folded)
    for made in edges():
        yield _meds.line("feed", *edge_case(*made))
    for n in range(CASES):
        made = case(n)
        if made:
            yield _meds.line("feed", *made)
