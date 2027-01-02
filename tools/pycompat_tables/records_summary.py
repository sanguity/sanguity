"""records_summary: what 0.4.2's own visit summary (summary.build) says of made-up records, lab results above all:
a name, the request with the records and settings as JSON, then the summary as JSON, or its refusal."""
import contextlib, datetime, json, random, sys
from zoneinfo import ZoneInfo

from pycompat_tables._labs import ROOT, line

CRATE = "records"

ZONES = ["UTC", "America/New_York", "Pacific/Auckland"]
NOW = "2026-06-15"
NAMES = ["Hemoglobin", "Hemoglobin (g/L)", "Glucose", "Made screen", "Temperature", "hemoglobin", "Zinc"]
UNITS = ["g/dL", "g/L", "mg/dL", "Cel", "", "10*3/uL"]
DAYS = ["2025-11-30", "2026-01-05", "2026-03-01", "2026-03-02", "2026-06-14", "2026-06-15", "2026-06-16", "2027-01-01"]
SECTIONS = ["allergies", "conditions", "out_of_range", "trends", "appointments"]


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import records, settings, summary
    return records, settings, summary


def when(c):
    day = c.choice(DAYS)
    return c.choice([day, day, day + "T03:00:00Z", day + "T23:30:00+00:00", day + "T08:15", day + "T20:00-05:00",
                     day + "T01:00:00Z", "2026-02-30", "2026-03", ""] if c.random() < 0.6 else [day])


def number(c):
    return c.choice([None, 0, 3, 5, 12, 120, 131, 4.5, 0.699, 0.0041, 99.96, 140.6, -2, 13.5])


def some(c, chance, value, other=None):
    return value if c.random() < chance else other


def point(c):
    text = c.choice(["", "", "", "<5", "> OR = 60", "=<5", "37 Cel", "72 /min", "12", "4,5", "trace", " 7 ", "<37 Cel"])
    return [when(c), number(c) or 7, some(c, 0.5, number(c)), some(c, 0.5, number(c)),
            c.choice(["", "", "", "H", "L", "A", "N", "HH", ">", "Low", "abnormal", "see note", None]),
            some(c, 0.9, text, None), "", c.choice(["", "", "<", ">"])]


def marks(c, n, value):
    return {str(i): value() for i in range(n) if c.random() < 0.25}


def series(c):
    pts = [point(c) for _ in range(c.randrange(0, 6))]
    if pts and c.random() < 0.3:   # the same result again, whole or not
        again = list(pts[0])
        if isinstance(again[1], int):
            again[1] = float(again[1])
        pts.append(again)
    s = {"name": c.choice(NAMES), "unit": c.choice(UNITS), "imp": c.choice([1, 2, 3, 4]), "pts": pts}
    if pts:
        s["same"] = marks(c, len(pts), lambda: [{"imp": c.choice([1, 2, 9])}])
        s["apart"] = marks(c, len(pts), lambda: c.choice([0, 1]))
        s["unlisted"] = marks(c, len(pts), lambda: True)
    if c.random() < 0.2:
        s["join"] = c.choice([["g/dL", 0.1], ["g/L", 10], ["g/dL", 0], ["", 2], ["mg/dL", 18.016], ["g/dL"]])
    if c.random() < 0.4:
        txt = [[when(c), c.choice(["Detected", "  Not   detected ", "No growth", "", "w" * c.choice([199, 200, 201])])]
               for _ in range(c.randrange(1, 6))]
        s["txt"] = txt
        s["txtFlags"] = {str(i): {"flag": c.choice(["", "", "H", "L", "A"]), "range": c.choice(["", "Not detected", "(settings)"]),
                                  "unknown": c.random() < 0.6, "other": c.random() < 0.6, "rangeUnknown": c.random() < 0.2}
                         for i in range(len(txt)) if c.random() < 0.7}
    if c.random() < 0.05:
        s["watch"] = True
    return s


def problem(c):
    if c.random() < 0.5:
        return {"type": "Allergy", "name": c.choice(["Penicillin", "penicillin", "Latex", "No known allergies"]),
                "status": c.choice(["", "active", "resolved", "entered-in-error"]), "src": c.choice(["", "Clinic A", "Clinic B"]),
                "severity": c.choice(["", "mild", "severe", "odd word"]), "criticality": c.choice(["", "high", "low"]),
                "date": some(c, 0.5, "2020-01-01", ""), "note": some(c, 0.2, "Hives " * c.choice([2, 50]), "")}
    return {"type": "Problem", "name": c.choice(["Made one", "made  one", "Made two"] + ["Made %02d" % i for i in range(70)]),
            "status": c.choice(["", "Active", "Resolved", "Resolved", "Inactive"]), "src": c.choice(["", "Clinic A"]),
            "date": c.choice(["", "2019", "2021-03-04"])}


def scene(c):
    data = {"labs": [series(c) for _ in range(c.randrange(0, 6))],
            "imports": {str(i): {"label": ["", "Made Clinic", "Made Lab", "Made Clinic"][i - 1]} for i in (1, 2, 3, 4)},
            "labNames": c.choice([{}, {"Glucose": "Blood sugar"}]),
            "events": [{"k": c.choice(["visit", "visit", "note"]), "t": when(c), "title": c.choice(["", "Check-up"]),
                        "sub": c.choice(["", "Dr. Made"]), "hidden": c.random() < 0.1} for _ in range(c.randrange(0, 4))],
            "upcoming": [{"t": when(c), "title": c.choice(["", "Scan"]), "who": "Dr. Made", "where": ""}
                         for _ in range(c.randrange(0, 13))] if c.random() < 0.3 else [],
            "problems": [problem(c) for _ in range(c.choice([0, 2, 5, 60]))]}
    rows = [{"lab": c.choice(NAMES), "unit": c.choice(UNITS), "sex": c.choice(["any", "female", "male"]),
             "low": number(c), "high": number(c), "ageFrom": some(c, 0.3, 30), "ageTo": some(c, 0.3, 60)}
            for _ in range(c.choice([0, 0, 4, 20]))]
    cfg = {"ranges": {"overrides": rows}, "person": {"birthDate": c.choice(["", "1980-01-01"]), "sex": c.choice(["", "female"])},
           "labNicknames": c.choice([{}, {"Hemoglobin": "Hb"}, {"Zinc": "Blood sugar"}]),
           "overview": {"keyLabs": c.sample(NAMES, c.randrange(0, 4))}, "dates": {"format": c.choice(["", "dmy", "ymd"])}}
    asked = {"sections": c.sample(SECTIONS, c.randrange(1, len(SECTIONS) + 1)) if c.random() < 0.3 else list(SECTIONS),
             "since": some(c, 0.6, c.choice(["2025-01-01", "2026-03-01", "2026-06-14"])),
             "labs": c.sample(NAMES, c.randrange(0, 5)), "leave_out": some(c, 0.2, ["made one", "Made 03"], []),
             "appointment": some(c, 0.06, 0)}
    return {"data": data, "cfg": cfg, "asked": asked, "zone": c.choice(ZONES), "now": NOW}


@contextlib.contextmanager
def reading(args, records, settings, summary):
    """summary.build's reads given the scene's records, settings, zone and day"""
    zone = ZoneInfo(args["zone"])
    now = datetime.datetime.fromisoformat(args["now"] + "T00:00:00+00:00").astimezone(zone).date()
    held = [(records, "assemble", lambda db, pid: json.loads(json.dumps(args["data"]))),
            (settings, "merged", lambda db, pid, uid: args["cfg"]),
            (summary, "today", lambda db=None, uid=None: now),
            (summary, "time_zone", lambda db, uid: zone),
            (summary, "date_format", lambda db, uid: args["cfg"]["dates"]["format"])]
    was = [(o, n, getattr(o, n)) for o, n, _ in held]
    try:
        for o, n, v in held:
            setattr(o, n, v)
        yield
    finally:
        for o, n, v in was:
            setattr(o, n, v)


def lines():
    records, settings, summary = server()
    c = random.Random(61)
    out = []
    for _ in range(300):
        args = scene(c)
        with reading(args, records, settings, summary):
            try:
                said = summary.build(None, 1, 1, "Made", args["asked"])
            except summary.SummaryError as e:
                said = str(e)
        out.append(line("summary", args, said))
    return out
