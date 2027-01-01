"""watch_glucose: a function's name, its arguments as a JSON list, then what 0.4.2's own server/glucose.py gives for
them, written as compact JSON. A summary's rows are [app, source, id, seconds, local time, mg/dL, kind], put into the
server's own table as the server puts them."""
import json, random, sqlite3
from datetime import datetime, timedelta, timezone

from pycompat_tables._labs import line, server

CRATE = "records"
UNICODE = "15.0.0"

UNITS = ["mg/dL", "mgdl", "MG_DL", " mg / dl ", "milligrams_per_deciliter", "mmol/L", "mmol_l", "millimoles_per_liter",
         "mmol<180.1558800000541>/L", "mmol/dl", "g/L", "", "\u3000mg/dl", "mg\t/dl"]
VALUES = [5.5, 100.0, 4.999, 5.0, 1500.0, 1500.001, 0.2775, 0.28, 83.25, 83.3, 0.0, -100.0]


def compact(v):
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def readings(seed):
    """Made-up rows: sensors and meters of several senders over a few days"""
    chance = random.Random(f"watch_glucose {seed}")
    rows = []
    for _ in range(chance.randrange(1, 6)):
        app = chance.choice(["hc", "hae", "healthkit_ios", "other", "another"])
        src = chance.choice(["sensor", "meter", "", "Sensor"])
        step = chance.choice([300, 900, 1200, 1201, 14400])
        kind = chance.choice([None, None, None, "cgm", "meter"])
        t = datetime(2026, 3, chance.randrange(1, 4), chance.randrange(24), chance.randrange(60), tzinfo=timezone.utc)
        for n in range(chance.choice([1, 2, 11, 12, 13, 30])):
            at = t + timedelta(seconds=n * step + chance.choice([0, 0, 0, 30, 5000]))
            v = chance.choice([53.4, 53.5, 54.0, 69.5, 70.3, 180.2, 180.5, 99.125, 100.5,
                               round(chance.uniform(40, 400), 3), chance.uniform(40, 400)])
            rows.append([app, src, chance.choice([f"{app}{len(rows)}", "same"]), int(at.timestamp()),
                         at.strftime("%Y-%m-%dT%H:%M"), v, kind])
    chance.shuffle(rows)
    return rows


def at_the_edges():
    """Rows at each rule's boundary"""
    def row(app, src, rid, second, v, kind=None, wall=None):
        at = datetime(2026, 3, 1, tzinfo=timezone.utc) + timedelta(seconds=second)
        return [app, src, rid, int(at.timestamp()), wall or at.strftime("%Y-%m-%dT%H:%M"), v, kind]

    every = lambda n, step: [row("hc", "s", str(i), i * step, 100.0 + i) for i in range(n)]
    out = [every(11, 300), every(12, 1200), every(12, 1201), every(13, 300)]
    # half the gaps near and no more, then one more than half
    for near in (6, 7):
        times = [0]
        for i in range(12):
            times.append(times[-1] + (300 if i < near else 3600))
        out.append([row("hc", "s", str(i), t, 100.0) for i, t in enumerate(times)])
    # two sources with as many readings of a day
    apps = ["hc", "healthkit_ios", "another", "other"]
    for i, a in enumerate(apps):
        for b in apps[i + 1:]:
            for sa, sb in (("s", "s"), ("s", "t"), ("t", "s")):
                out.append([row(a, sa, "1", 0, 100.0, "cgm"), row(b, sb, "2", 0, 200.0, "cgm")])
                out.append([row(a, sa, "1", 0, 100.2, "meter"), row(b, sb, "2", 0, 99.8, "meter")])
    out.append([row("hc", "s", "1", 0, 100.5, "meter"), row("other", "s", "2", 0, 99.8, "meter")])
    out.append([row("hc", "s", "1", 0, 100.0, "meter"), row("hc", "s", "2", 0, 150.0, "meter")])
    out.append([row("hc", "s", "1", 0, 100.0, "meter"), row("hc", "s", "1", 0, 150.0, "meter")])
    # ids in the opposite order to their times, in one minute
    for kind in ("meter", None, "cgm"):
        out.append([row("hc", "s", "2", 0, 100.2, kind), row("hc", "s", "1", 30, 99.8, kind)])
    return out


def lines():
    server()
    from server import glucose

    out = [line("mmol", [], repr(glucose.MGDL_PER_MMOL))]
    for unit in UNITS:
        for v in VALUES:
            got = glucose.to_mgdl(v, unit)
            out.append(line("to_mgdl", [v, unit], None if got is None else repr(got)))
    chance = random.Random("watch_glucose hours")
    for _ in range(40):
        hours = [[chance.randrange(30, 400) for _ in range(chance.choice([0, 0, 1, 2, 3, 12, 13]))]
                 for _ in range(chance.choice([1, 3, 24]))]
        out.append(line("hourly", [hours], compact(glucose.hourly(hours))))
    for rows in [readings(seed) for seed in range(60)] + at_the_edges():
        con = sqlite3.connect(":memory:")
        con.executescript(glucose.TABLE)
        con.executemany("INSERT OR REPLACE INTO glucose VALUES(?,?,?,?,?,?,?)", rows)
        out.append(line("summary", [rows], compact(glucose.summary(con))))
        con.close()
    return out
