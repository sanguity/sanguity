"""watch_rows: what watch/receiver.py's database holds after made-up uploads from both phone apps, each scenario's the same
uploads in several drawn orders, some of them sent twice. A line is a name and JSON:

  schema   its tables and indexes, [type, name, table, statement]
  taken    a number, an upload's digest, and the upload as the rows its _ingest writes (crates/store/src/watchdb/tables.rs)
  run      a scenario, whether the profile tracks its cycle, the uploads in the order taken: [number of a taken, the
           moment in microseconds since 1970, what ingest answered], every row after them, and what the daily summary
           was worked out from (figures)
  old      a database as an older receiver kept it, as SQL; the uploads taken into it, as a run's; its tables and indexes
           then, its rows, and the figures"""
import contextlib, datetime as dt, json, os, sqlite3

from pycompat_tables import _watch

CRATE = "store"
GZIP = True
SCENARIOS, ORDERS = 30, 4
PASSED = 10   # more scenarios, with uploads the receiver passes over and sexual activity


def micros(at):
    return (at - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)) // dt.timedelta(microseconds=1)


def figures(rx, store):
    """What Store.summary and cycle.records ask of the database, by what they ask it for, and what is added up of it"""
    made = []

    class Kept(rx.ah._Aggregates):
        def summary(self, *args, **kwargs):
            made.append(([[*k, v] for k, v in self.cum.items()], [[*k, *v] for k, v in self.avg.items()]))
            return super().summary(*args, **kwargs)
    store.db.said.clear()
    before, rx.ah._Aggregates = rx.ah._Aggregates, Kept
    try:
        store.summary()
    finally:
        rx.ah._Aggregates = before
    rx.cycle.records(store.db)
    asked = list(store.db.said)
    out = {"samples": [], "buckets": [], "averages": [], "heart_rate": [], "home": [], "vitals": []}
    for sql, params in asked:
        rows = [list(r) for r in store.db.execute(sql, params)]
        if sql.startswith("SELECT day, SUM(v)"):
            how = next((m for m in ("rmssd", "sdnn") if f"= '{m}'" in sql), None)
            out["samples"].append([params[0], how, rows])
        elif sql.startswith("SELECT day, SUM(avg*n)"):
            out["buckets"].append([params[0], rows])
        elif sql.startswith("SELECT day, AVG(v)"):
            out["averages"].append([params[0] if params else "resting_heart_rate", rows])
        elif sql.startswith("SELECT t, v FROM samples"):
            out["heart_rate"].append([*params, rows])
        elif sql.startswith("SELECT t, day, v, v2, v3, src, app"):
            out["home"].append([params[0], rows])
        elif sql.startswith("SELECT t, day, v, v2, v3, src FROM"):
            out["vitals"].append([params[0], rows])
        for start, name in (("SELECT day, duration, stages", "sleep"), ("SELECT start_t,", "exercise"),
                            ("SELECT src, start, end_, stage", "stages"), ("SELECT meta, wave IS", "ecg"),
                            ("SELECT row FROM hae_doses", "doses"), ("SELECT app, kind, src, day, end_day", "cycle")):
            if sql.startswith(start):
                out[name] = rows
    out["totals"] = [[d, *v] for d, v in sorted(store.day_totals().items())]
    out["point_sums"], out["point_spreads"] = made[-1]
    return out


def scenario(rx, seed, orders, exact=True, tracked=True, passed=False):
    """(every Taken met as [digest, taken], the runs) of one scenario"""
    draw = _watch.Draw(seed, exact, passed)
    uploads = [draw.upload() for _ in range(draw.r.randint(3, 9))]
    met, runs = {}, []
    for _ in range(orders):
        order = draw.r.sample(uploads, len(uploads))
        for again in draw.r.sample(uploads, 2):   # sent twice
            order.insert(draw.r.randint(0, len(order)), again)
        _watch.Clock.at = _watch.START
        store, steps, had = rx.Store(""), [], {}
        for payload in order:
            # some moments on a whole second, which Python writes without its microseconds
            _watch.Clock.at += dt.timedelta(microseconds=draw.r.choice((10, 123456, 1000000)))
            answer, taken = _watch.take(rx, store, payload)
            digest = _watch.digest_of(_watch.body_of(payload))
            if answer == "duplicate":
                key = had[digest]
            else:
                key = had[digest] = json.dumps([digest, taken])
            steps.append([key, micros(_watch.Clock.at), answer])
            met.setdefault(key, None)
        rows = _watch.dump(store.db)
        runs.append([tracked, steps, rows, figures(rx, store)])
        store.db.close()
    return list(met), runs


OLD = [   # the tables before blood pressure's pulse, each phone's own totals and a workout's heart rate; figures kept as sent
    """CREATE TABLE processed(seq INTEGER, digest TEXT PRIMARY KEY, at TEXT);
CREATE TABLE samples(type TEXT, uuid TEXT, t INTEGER, day TEXT, v REAL, v2 REAL, src TEXT, PRIMARY KEY(type, uuid));
CREATE TABLE buckets(type TEXT, start INTEGER, end_ INTEGER, day TEXT, n INTEGER, avg REAL, min REAL, max REAL, total REAL,
    PRIMARY KEY(type, start));
CREATE TABLE exercise(uuid TEXT PRIMARY KEY, start_t INTEGER, end_t INTEGER, day TEXT, type TEXT, name TEXT, title TEXT,
    duration INTEGER, src TEXT);
CREATE TABLE totals(day TEXT PRIMARY KEY, seq INTEGER, steps REAL, distance REAL, active_cal REAL, total_cal REAL);
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
INSERT INTO samples VALUES('heart_rate', 'a', 1772900000, '2026-03-07', 61.5, NULL, 'Fictional Watch');
INSERT INTO samples VALUES('heart_rate', 'b', 1772900100, '2026-03-07', 'a word', NULL, NULL);
INSERT INTO samples VALUES('heart_rate', 'c', 1772900200, NULL, 70, NULL, NULL);
INSERT INTO samples VALUES('heart_rate_variability', 'd', 1772900200, '2026-03-07', 40.25, NULL, NULL);
INSERT INTO samples VALUES('body_temperature', 'e', 1772900200, '2026-03-07', 'warm', NULL, NULL);
INSERT INTO buckets SELECT type, 1772866800 + 3600 * h, 1772870400 + 3600 * h, '2026-03-07', n, avg, low, 90, total FROM
    (SELECT 'heart_rate' AS type UNION SELECT 'oxygen_saturation' UNION SELECT 'steps'),
    (SELECT 0 AS h, 2 AS n, 60.5 AS avg, '_' AS low, NULL AS total UNION ALL SELECT 1, 'two', 61, '5_0', 3 UNION ALL
     SELECT 2, NULL, NULL, 0.5, 0.25);
INSERT INTO buckets VALUES('vo2_max', 1772866800, 1772870400, '2026-03-07', 1, 40, '3_0', '4_5', NULL);
INSERT INTO exercise VALUES('w', 1772900000, 1772901800, '2026-03-07', '79', 'running', NULL, 'half an hour', NULL);
INSERT INTO totals VALUES('2026-03-07', '1_0', 100, NULL, 'some', 1), ('2026-03-08', 'x', 200.5, 1, 2, 3), ('2026-03-09', NULL, 5, 5, 5, 5);
INSERT INTO meta VALUES('tz', 'America/Chicago');""",
    # every table 0.4.2 has but the last it was given, and what its marks say was done
    """CREATE TABLE samples(type TEXT, uuid TEXT, t INTEGER, day TEXT, v REAL, v2 REAL, src TEXT, v3 REAL, app TEXT,
    PRIMARY KEY(type, uuid));
CREATE TABLE totals(day TEXT, sender TEXT NOT NULL, seq INTEGER, steps REAL, distance REAL, active_cal REAL, total_cal REAL,
    PRIMARY KEY(day, sender));
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE hae_points(key TEXT, src TEXT, t INTEGER, day TEXT, v REAL, mn REAL, mx REAL, PRIMARY KEY(key, src, t));
INSERT INTO samples VALUES('heart_rate_variability', 'd', 1772900200, '2026-03-07', 40.25, NULL, NULL, NULL, 'healthkit_ios');
INSERT INTO totals VALUES('2026-03-07', 'healthkit_ios', 3, 100, NULL, 5, 1), ('2026-03-07', 'health_connect', 9, NULL, 7, 'x', 2);
INSERT INTO hae_points VALUES('steps', 'a', 1, '2026-03-07', 9e999, NULL, NULL), ('steps', 'a', 2, '2026-03-07', 0.5, NULL, NULL);
INSERT INTO meta VALUES('glucose', '1'), ('meds', '1'), ('saved', '20260307120000000000');""",
]


def old(rx, script, uploads):
    """A database an older receiver kept, opened by this one, and uploads taken into it"""
    with contextlib.closing(sqlite3.connect(":memory:")) as db:
        db.executescript(script)
        image = db.serialize()
    path = os.path.join(rx.DATA, "watch.db")
    rx.crypto.write_file(path, image)
    _watch.Clock.at = _watch.START
    try:
        store, steps = rx.Store(""), []
    finally:
        os.remove(path)
    for payload in uploads:
        answer, taken = _watch.take(rx, store, payload)
        steps.append([json.dumps([_watch.digest_of(_watch.body_of(payload)), taken]), micros(_watch.Clock.at), answer])
    return [script, steps, _watch.schema(store.db), _watch.dump(store.db), figures(rx, store)]


def lines():
    out, numbers, tracking = [], {}, [True]
    with _watch.receiver(lambda: tracking[0]) as rx:
        out.append("schema\t" + json.dumps(_watch.schema(rx.Store("").db)))
        for seed in range(SCENARIOS + PASSED):
            tracking[0] = seed % 3 != 0
            met, runs = scenario(rx, seed, ORDERS, tracked=tracking[0], passed=seed >= SCENARIOS)
            for key in met:
                if key not in numbers:
                    numbers[key] = len(numbers)
                    out.append(f"taken\t{json.dumps([numbers[key], *json.loads(key)])}")
            for tracked, steps, rows, asked in runs:
                steps = [[numbers[key], at, answer] for key, at, answer in steps]
                out.append("run\t" + json.dumps([seed, tracked, steps, rows, asked]))
        tracking[0] = True
        for seed, script in enumerate(OLD, 1000):
            draw = _watch.Draw(seed)
            script, steps, tables, rows, asked = old(rx, script, [draw.life_dashboard() for _ in range(6)])
            for step in steps:
                numbers[step[0]] = len(numbers)
                out.append(f"taken\t{json.dumps([numbers[step[0]], *json.loads(step[0])])}")
                step[0] = numbers[step[0]]
            out.append("old\t" + json.dumps([script, steps, tables, rows, asked]))
    return out
