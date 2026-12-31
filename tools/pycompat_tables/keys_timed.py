"""keys_timed: a function's name, its arguments as a JSON list (each time as ISO 8601 with its offset), then what the
server's own code gives for them as JSON, or ! where it refuses them. A dose's name and key are expressions inside the
receiver's hae_dose, taken from its source by what they say: the receiver reads its settings as it is imported."""
import datetime, hashlib, json, random

from pycompat_tables.keys_source import Source, server, text, value

CRATE = "records"
UNICODE = "15.0.0"

RECEIVER = "../watch/receiver.py"
NAME = '" ".join(str(m.get("displayText") or m.get("nickname") or "").split())[:300]'
KEY = """hashlib.sha256(f"{name.lower()}|{t.isoformat()}|{m.get('scheduledDate') or ''}".encode()).hexdigest()[:24]"""

TIMES = ["2026-01-02T09:30:00+00:00", "2026-01-02T04:30:00-05:00", "2026-01-02T15:00:00+05:30",
         "2026-01-02T09:30:00.000001+00:00", "2026-01-02T09:30:00.999999-04:00", "2026-01-02T09:30:59+01:00",
         "2026-12-31T23:30:00-05:00", "2024-02-28T23:30:00-01:00", "2026-01-02T09:30:00+00:00:30",
         "2026-01-02T09:30:00-00:00:00.5", "2026-01-02T09:30:00+23:59", "0002-01-01T00:00:00+00:00",
         "9998-12-31T23:59:59-12:00", "0001-01-01T00:00:00+01:00", "9999-12-31T23:00:00-05:00"]


def moment(chance):
    offset = datetime.timezone(datetime.timedelta(minutes=chance.choice([0, 1, -300, 330, 345, 840, -720])))
    t = datetime.datetime(2000, 1, 1, tzinfo=offset) + datetime.timedelta(
        seconds=chance.randrange(10**9), microseconds=chance.choice([0, 0, 1, 500000]))
    return t.isoformat()


def rows(chance):
    times = TIMES + [moment(chance) for _ in range(40)]
    kinds = ["HKWorkoutActivityTypeRunning", "HKWorkoutActivityTypeOther", "", "a|b", "\u03b2 \U0001f600"]
    for start in times:
        yield "workout", [start, chance.choice(times), chance.choice(kinds)]
        yield "workout", [start, start, kinds[0]]
        for kind in ("ecg", "rhythm"):
            yield "ecg", [kind, start]
    names = [None, "", " ", "Made Up 10 mg", "  MADE   UP\x1f10 MG ", "\u0130buprofen", "\u0391\u03a3", "x" * 299 + " yz",
             "\U0001f600" * 301, "\u0130" * 300, 0, False, [], {}, 5, 5.0, True, ["a"]]
    scheduled = [None, "", "2026-01-02 08:00:00 -0500", " ", 0, 0.0, False, [], 5, 5.0, True, ["x", "it's"], {"a": 1.5}]
    for name in names:
        yield "app_dose", [name, "Nickname", TIMES[1], None]
        yield "app_dose", [None, name, TIMES[2], None]
    for said in scheduled:
        yield "app_dose", ["Made Up", None, TIMES[0], said]
    for start in times:
        yield "app_dose", ["Made Up", None, start, None]
    for _ in range(120):
        yield "app_dose", [chance.choice([*names, text(chance, 14)]), chance.choice([None, text(chance, 14)]),
                           chance.choice(times), chance.choice([None, value(chance)])]


def lines():
    server()
    from server import ecg
    from server.importers import apple_health
    src, at = Source(), datetime.datetime.fromisoformat

    def app_dose(display, nickname, start, scheduled):
        m = {"displayText": display, "nickname": nickname, "scheduledDate": scheduled}
        name = src(RECEIVER, NAME, m=m, str=str)
        if not name:
            return None
        return src(RECEIVER, KEY, hashlib=hashlib, name=name, t=at(start), m=m)

    functions = {"workout": lambda start, end, kind: apple_health.workout_key(at(start), at(end), kind),
                 "ecg": lambda kind, start: ecg.key(kind, at(start)), "app_dose": app_dose}
    out, seen = [], set()
    for name, args in rows(random.Random(16)):
        said = json.dumps(args)
        if (name, said) in seen:
            continue
        seen.add((name, said))
        try:
            got = json.dumps(functions[name](*json.loads(said)))
        except (ValueError, OverflowError):
            got = "!"
        out.append(f"{name}\t{said}\t{got}")
    return out
