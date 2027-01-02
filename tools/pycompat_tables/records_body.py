"""records_body: what 0.4.2's own code gives for made-up watch summaries, cycle records and settings: a function, its
arguments as JSON, then what it gives as JSON.

  merge     two watch summaries laid together (watch_store.merge)
  stack     many laid over one another in turn (watch_store.merge, one after the other)
  load      the summary read from a profile's files and rows, on a server and on a phone (watch_store.load)
  zones     workouts' heart rate zones (hrzones.annotate)
  measures  the sections a profile has something for, and each (measures.offered and blocks)
  cycle     the page's view of the cycle records, an export's and the visit summary's rows (cycle_tracking)
  sections  the sections' names and what they say

No growth tables are used (their numbers stay where they are), so no percentile is in the table."""
import contextlib, datetime, json, os, random, shutil, sqlite3, sys, tempfile
from zoneinfo import ZoneInfo

from pycompat_tables._labs import ROOT, line

CRATE = "records"

ZONES = ["UTC", "America/New_York", "Pacific/Auckland", "Asia/Kolkata"]
APPS = ["Health Connect", "Health Auto Export", "Typed in", "Made App"]
START = datetime.date(2026, 2, 20)


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import (clock, config, cycle_tracking, growth, hrzones, measures, med_log, phone, summary, watch_keys,
                        watch_store)
    return dict(clock=clock, config=config, cycle_tracking=cycle_tracking, growth=growth, hrzones=hrzones,
                measures=measures, med_log=med_log, phone=phone, summary=summary, watch_keys=watch_keys, watch_store=watch_store)


@contextlib.contextmanager
def set_to(*changes):
    """Each (object, name, value) set for the time of the block"""
    held = [(o, n, getattr(o, n)) for o, n, _ in changes]
    try:
        for o, n, v in changes:
            setattr(o, n, v)
        yield
    finally:
        for o, n, v in held:
            setattr(o, n, v)


def day(c, spread=12):
    return (START + datetime.timedelta(days=c.randrange(spread))).isoformat()


def instant(c, spread=12):
    return f"{day(c, spread)}T{c.choice([0, 7, 12, 23]):02d}:{c.choice([0, 1, 30, 59]):02d}:{c.choice([0, 30]):02d}" \
           + c.choice(["Z", "+00:00", "-05:00", "+13:00", ""])


def value(c, low, high):
    return c.choice([c.randrange(low, high), round(c.uniform(low, high), c.randrange(1, 4))])


# ------------------------------------------------------------------------------------------------ watch summaries

METRICS = [("weight", "lb", 100, 200), ("weight", "kg", 40, 90), ("steps", "count", 0, 20000), ("resp", "breaths/min", 10, 25),
           ("vo2max", "mL/min·kg", 20, 60), ("spo2_avg", "%", 85, 100), ("spo2_min", "%", 80, 99), ("skin_temp", "C", -2, 2),
           ("glucose_meter", "mg/dL", 40, 300), ("glucose_avg", "mg/dL", 60, 220), ("glucose_min", "mg/dL", 40, 90),
           ("glucose_max", "mg/dL", 150, 350), ("glucose_n", "", 0, 290), ("glucose_hours", "h", 0, 24),
           ("glucose_lt54", "%", 0, 5), ("glucose_lt70", "%", 0, 12), ("glucose_in", "%", 0, 100), ("glucose_gt180", "%", 0, 50)]


def metric(c, key, unit, low, high):
    days = sorted({day(c) for _ in range(c.randrange(0, 7))})
    if key == "glucose_meter":
        days = sorted({instant(c)[:16] for _ in range(c.randrange(0, 5))})
    pts = [[d, value(c, low, high)] for d in days]
    m = {"key": key, "name": key.title(), "unit": unit, "group": c.choice(["Activity", "Body"]), "pts": pts}
    if days and c.random() < 0.2:
        m["typed"] = sorted(c.sample(days, c.randrange(1, len(days) + 1)))
    return m


def readings(c, values, app_at):
    out = []
    for _ in range(c.randrange(1, 8)):
        row = [instant(c, 4), *(value(c, low, high) for low, high in values)]
        row += [c.choice(["Made Cuff", None]), c.choice(APPS)]
        out.append(row[:app_at + 1])
        if c.random() < 0.4:   # the same again, typed in or a little off
            twin = list(out[-1])
            twin[app_at] = "Typed in"
            if c.random() < 0.4:
                twin[1] = twin[1] + c.choice([0.01, 0.4, 1, -1])
            out.append(twin)
    return out


def summary(c, dense=0.35):
    s = {}
    if c.random() < 0.9:
        s["tz"] = c.choice(ZONES + ["UTC-0700", "Nowhere/Town", ""])
    if c.random() < 0.7:
        s["updated"] = instant(c)
        s["source"] = c.choice(["apple-health", "health-connect"])
    chosen = [m for m in METRICS if c.random() < dense]
    if chosen or c.random() < 0.7:
        s["metrics"] = [metric(c, *m) for m in chosen]
    if chosen and c.random() < 0.3:
        s["metrics"].append({"key": "glucose_dist", "name": "Glucose", "unit": "mg/dL", "group": "Vitals",
                             "pts": [[day(c), [c.randrange(50, 90), *(c.randrange(0, 5) for _ in range(c.randrange(1, 60)))]]
                                     for _ in range(3)]})
    if c.random() < 0.6:
        s["exercise"] = []
        for _ in range(c.randrange(0, 4)):
            x = {"start": c.choice([instant(c, 5), "2026-02-21", "soon"]), "name": c.choice(["Run", "Walk"]),
                 "minutes": value(c, 1, 90)}
            if c.random() < 0.4:
                x["key"] = c.choice(["a", "b", "c"])
            if c.random() < 0.6:
                x["hr"] = {"avg": value(c, 60, 180), "max": value(c, 90, 210),
                           "hist": [[value(c, 40, 220), value(c, 1, 300)] for _ in range(c.randrange(0, 6))]}
            s["exercise"].append(x)
    if c.random() < 0.3:
        s["ecg"] = [{"key": f"{c.choice(['ecg', 'rhythm'])}:{c.randrange(3):016x}", "type": c.choice(["ecg", "irregular_rhythm"]),
                     "start": instant(c), **c.choice([{}, {"classification": "Sinus Rhythm"}]),
                     **c.choice([{}, {"avg_hr": value(c, 40, 120)}, {"avg_hr": 72.0}]),
                     **c.choice([{}, {"device": "Made Watch"}])} for _ in range(c.randrange(1, 4))]
    for key, values, at in (("bp_readings", [(90, 180), (50, 110), (40, 120)], 5), ("temp_readings", [(35, 40)], 3),
                            ("spo2_readings", [(85, 100)], 3), ("glucose_readings", [(40, 300)], 3)):
        if c.random() < 0.3:
            s[key] = readings(c, values, at)
            if key == "glucose_readings":
                for row in s[key]:
                    if c.random() < 0.5:
                        row.append(c.choice(["before", "after", "other", "", None]))
    if c.random() < 0.2:
        s["heights"] = [[day(c), value(c, 90, 190), "Made", "cm"] for _ in range(c.randrange(1, 4))]
    return s


def layer(c):
    """A summary as one of many: often with lists of readings, some of them empty, of few times and values"""
    s = summary(c, 0.15)
    for key, values, at_ in (("bp_readings", [(120, 123), (80, 82), (60, 62)], 5), ("temp_readings", [(36, 38)], 3),
                             ("spo2_readings", [(96, 98)], 3), ("glucose_readings", [(90, 93)], 3)):
        draw = c.random()
        if draw < 0.35:
            rows = readings(c, values, at_)
            if c.random() < 0.15:
                rows.append(c.choice([[instant(c, 2), 121], ["soon", 121, 80, None, None, "Made App"]]))
            s[key] = rows
        elif draw < 0.45:
            s[key] = []
    if c.random() < 0.1:
        s.update(ecg=[], heights=[], exercise=[])
    return s if c.random() < 0.95 else {}


def stack_line(m, c):
    layers = json.loads(json.dumps([layer(c) for _ in range(c.randrange(3, 13))]))
    merged = None
    for one in json.loads(json.dumps(layers)):
        merged = m["watch_store"].merge(merged, one)
    return line("stack", layers, merged or None)


# ------------------------------------------------------------------------------------------------ settings and records

def targets(c):
    out = {}
    said = lambda **t: {**t, **c.choice([{}, {"by": "Dr. Made", "on": "2026-01-05"}])}
    pick = lambda low, high, names: c.choice([{names[0]: low}, {names[1]: high}, {names[0]: low, names[1]: high}])
    if c.random() < 0.5:
        out["bp"] = said(**pick(100, 130, ("sysLow", "sysHigh")), **c.choice([{}, pick(60, 80, ("diaLow", "diaHigh"))]))
    for k, low, high in (("glucose", 80, 130), ("cgm", 70, 160), ("temp", 36.1, 37.4), ("spo2", 92, 99), ("weight", 55.5, 70),
                         ("steps", 4000, 12000)):
        if c.random() < 0.4:
            out[k] = said(**pick(low, high, ("low", "high")))
    return out


def settings(c):
    born = c.choice(["", "1980-04-30", "2019-05-05", "2025-01-10", "2012-03-01", "2008-03-02"])
    heights = [{"date": (START + datetime.timedelta(days=c.randrange(-150, 12))).isoformat(), "cm": value(c, 60, 190), "unit": "cm"}
               for _ in range(c.choice([0, 1, 2, 5]))]
    return {
        "person": {"birthDate": born, "sex": c.choice(["", "male", "female"]), "heights": heights,
                   "dueDate": c.choice(["", "2025-03-01"]), "targets": targets(c)},
        "units": {"lab": c.choice(["reported", "si", "us"]), "weight": c.choice(["reported", "kg", "lb"]),
                  "temperature": c.choice(["reported", "C", "F"]), "height": c.choice(["reported", "ftin", "cm"])},
        "dates": {"timeZone": c.choice([""] + ZONES)},
    }


def records(c):
    events, details = [], {}
    for i in range(c.randrange(0, 5)):
        e = {"id": i + 1, "k": c.choice(["immunization", "immunization", "visit"]), "t": c.choice([instant(c), day(c), "2026"]),
             "title": c.choice(["Made vaccine", "Flu shot " * 40, ""])}
        if c.random() < 0.2:
            e["hidden"] = 1
        events.append(e)
        if c.random() < 0.7:
            details[str(e["id"])] = {k: c.choice(["0.5 mL", "Made Clinic " * 30, ""]) for k in ("dose", "where", "performer")
                                     if c.random() < 0.6}
    clinic = [[day(c), value(c, 90, 220), c.choice(["Made Clinic", "", None])] for _ in range(c.randrange(0, 4))]
    return {"events": events, "details": details, "clinicWeights": clinic}


def doses(c):
    """A made-up medication log, oldest first, as the sections are handed it: each dose's time, name, status, note,
    where from and medication's key; the names the records give some of the keys, and what is said of each medication"""
    names = {"rx:1": "Made tablet", "own:a": "another Made " + "long " * 50, "rx:2": "", "rx:3": "ZZ made drops"}
    out = sorted(([instant(c)[:16], c.choice(["made tablet", "Made Syrup", "Äther made", "b made " * 40]),
                   c.choice(["taken", "late", "skipped"]), c.choice(["", "with food"]), c.choice(["Typed in", "Apple Health, 5 mg"]),
                   c.choice(["rx:1", "own:a", "rx:2", "rx:3", "rx:9", None])] for _ in range(c.choice([0, 0, 1, 4, 20]))),
                 key=lambda d: d[0])
    listed = [{"key": k, "name": n} for k, n in names.items() if c.random() < 0.7]
    said = {k or "": f"{c.randrange(9)} taken of {k}" for k in [*names, "rx:9", None]}
    return out, listed, said


# ------------------------------------------------------------------------------------------------ scenes

def measure_line(m, c, phone, tables=False):
    watch, data, cfg = summary(c, 0.5), records(c), settings(c)
    if c.random() < 0.25:   # weights enough for the scale's own test
        days = sorted({(START + datetime.timedelta(days=c.randrange(-200, 40))).isoformat() for _ in range(c.randrange(4, 20))})
        watch["metrics"] = [x for x in watch.get("metrics", []) if x["key"] != "weight"] + \
            [{"key": "weight", "name": "Weight", "unit": "lb", "group": "Body",
              "pts": [[d, c.choice([150, 151, 149.5, 152, 190, 100, 0])] for d in days]}]
    log, data["medications"], said = doses(c)
    here = c.choice(ZONES)
    keep = [day(c, 6), day(c) if c.random() < 0.3 else "2027-12-31"]
    if c.random() < 0.3:
        keep[0] = "2000-01-01"
    history = keep[0] if c.random() < 0.5 else None
    most = c.choice([None, None, 3, 12])
    changes = [(m["config"], "PHONE", phone), (m["clock"], "HERE", ZoneInfo(here))]
    if not tables:
        changes.append((m["growth"], "_T", {"t": None}))
    args = {"watch": watch, "data": data, "cfg": cfg, "phone": phone, "here": here, "keep": keep, "history": history,
            "most": most, "tables": tables, "doses": log, "said": said}
    return measured(m, args, changes)


def measured(m, args, changes):
    watch, data, cfg, keep, history, most, log, said = (args[k] for k in ("watch", "data", "cfg", "keep", "history", "most",
                                                                        "doses", "said"))
    ms, med_log = m["measures"], m["med_log"]
    # the schedules and dose matching behind the medication log aren't the sections' own: their answers are handed in
    changes += [(ms, "_doses", lambda cx: [tuple(d) for d in log]), (ms, "_scheduled", lambda cx, key, keep: {"scheduled": 1, "other": 0, "key": key}),
                (med_log, "said_scheduled", lambda n: said[n["key"] or ""])]
    with set_to(*changes):
        cx = ms.Ctx(watch, data, cfg)
        offered = ms.offered(cx)
        blocks = ms.blocks(cx, ms.IDS, lambda d: keep[0] <= d <= keep[1], most=most,
                           history=None if history is None else (lambda d: d >= history))
    return line("measures", args, {"offered": offered, "blocks": list(blocks.items())})


def zone_line(m, c):
    watch = summary(c, 0.1)
    birth = c.choice(["", "1980-04-30", "2026-02-25", "1700-01-01", "1806-02-22"])
    most = c.choice([None, 0, 180, 185, 100, 230])
    return zoned(m, watch, birth, most)


def zoned(m, watch, birth, most):
    args = [json.loads(json.dumps(watch)), birth, most]
    return line("zones", args, m["hrzones"].annotate(json.loads(json.dumps(watch)), birth, most or 0))


def load_line(m, c, phone):
    ws, config = m["watch_store"], m["config"]
    ids = [1, 2, 3, 7]
    imports = [[i, c.choice(["upload", "upload", "manual"])] for i in ids if c.random() < 0.6]
    watch_file = c.choice([None, "own", "receiver", "receiver"])
    broken = lambda s: c.choice(["{", "[1]", '"x"']) if phone and c.random() < 0.12 else json.dumps(s)
    files = {}
    if watch_file == "receiver" and c.random() < 0.9:
        files["receiver"] = broken(summary(c))
    if c.random() < 0.3:
        files["side"] = broken(summary(c))
    merged = None
    if c.random() < 0.5:
        merged = summary(c)
        if phone and c.random() < 0.8:
            merged["made_of"] = c.choice([[i for i, _ in imports], [0, *(i for i, _ in imports)], [1, 2], [9], [], "x", [True]])
    if merged is not None:
        files["own" if watch_file != "receiver" else "side"] = broken(merged)
    if phone:
        for i in ids:
            if c.random() < 0.5:
                files[f"import:{i}"] = broken(summary(c))
        if c.random() < 0.2:
            files["import:legacy"] = broken(summary(c))
        for mark in (".stale-ab", ".saving-2", ".saving-7", ".undoing-unsaved-ab", ".undoing-1-ab"):
            if c.random() < 0.08:
                files["dir:" + mark] = ""
    jobs = [[i, c.choice([{"workouts": 1}, {"watch_days": 0}, {}]), c.choice(["done"] * 5 + ["failed"])] for i in ids
            if c.random() < 0.3]
    undone = [i for i in ids if c.random() < 0.1]
    may_clear = c.random() < 0.6
    args = {"phone": phone, "watch_file": watch_file, "files": files, "imports": imports, "jobs": jobs, "undone": undone,
            "may_clear": may_clear}
    return loaded(m, args)


def loaded(m, args):
    ws, config = m["watch_store"], m["config"]
    phone, watch_file, files, imports, jobs, undone, may_clear = (
        args[k] for k in ("phone", "watch_file", "files", "imports", "jobs", "undone", "may_clear"))
    others = args.get("others", [])
    root = tempfile.mkdtemp(prefix="sanguity-body-")
    try:
        with set_to((config, "DATA_DIR", root), (config, "PHONE", phone), (m["phone"], "may_clear", lambda: may_clear)):
            base = os.path.join(root, "profiles", "1", "watch")
            at = {"own": os.path.join(base, "daily.json"), "side": os.path.join(base, "apple-health.json"),
                  "receiver": os.path.join(root, "receiver", "daily.json")}
            # "side" as the watch file: the profile reads the file the imports' merged one would go to
            for name, content in files.items():
                kind, _, rest = name.partition(":")
                if kind == "import":
                    path = os.path.join(base, "imports", f"{rest}.json")
                elif kind == "dir":
                    path = os.path.join(base, "imports", rest)
                else:
                    path = at[kind]
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
            db = sqlite3.connect(":memory:")
            db.row_factory = sqlite3.Row
            db.executescript("""CREATE TABLE profiles(id INTEGER PRIMARY KEY, watch_file TEXT);
                CREATE TABLE imports(id INTEGER PRIMARY KEY, profile_id INTEGER, origin TEXT);
                CREATE TABLE jobs(id INTEGER PRIMARY KEY, profile_id INTEGER, import_id INTEGER, state TEXT, summary TEXT);
                CREATE TABLE import_undos(profile_id INTEGER, import_id INTEGER);""")
            db.execute("INSERT INTO profiles VALUES(1, ?)", (at.get(watch_file),))
            db.executemany("INSERT INTO imports VALUES(?, 1, ?)", imports)
            db.executemany("INSERT INTO imports VALUES(?, 2, 'upload')", [(i,) for i in others])
            db.executemany("INSERT INTO jobs(profile_id, import_id, state, summary) VALUES(1, ?, ?, ?)",
                           [(i, state, json.dumps({"counts": counts})) for i, counts, state in jobs])
            db.executemany("INSERT INTO import_undos VALUES(1, ?)", [(i,) for i in undone])
            left = []
            got = ws.load(db, 1, left)
            said = {"watch": got, "lacks": bool(phone and ws.lacks(1))}
    finally:
        shutil.rmtree(root)
    return line("load", args, said)


def behind_line(m, c):
    """A phone's merged file that lacks some of the imports, older than its newest among them, and names one whose own
    file is gone: the others are laid under it and over it"""
    ids = list(range(1, c.randrange(4, 10)))
    here = [i for i in ids if c.random() < 0.9]
    gone = 20
    made_of = [i for i in ids if c.random() < 0.3] + [gone, c.choice(ids)]
    files = {f"import:{i}": json.dumps(layer(c)) for i in here}
    files["own"] = json.dumps({**layer(c), "made_of": sorted(set(made_of))})
    imports = [[i, c.choice(["upload", "upload", "manual"])] for i in [*ids, gone]]
    return loaded(m, {"phone": True, "watch_file": "own", "files": files, "imports": imports, "jobs": [], "undone": [],
                      "may_clear": True})


def cycle_records(c, n):
    out = []
    for _ in range(n):
        kind = c.choice(["period", "flow", "flow", "flow", "ovulation", "mucus", "spotting"])
        r = {"kind": kind, "day": day(c, 20), "app": c.choice(["Health Connect", "Apple Health", "Another app: made"])}
        if kind == "period":
            r["end"] = (datetime.date.fromisoformat(r["day"]) + datetime.timedelta(days=c.randrange(0, 6))).isoformat()
        elif kind != "spotting":
            r["value"] = c.choice({"flow": ["light", "medium", "heavy", "unspecified", "none"],
                                   "ovulation": ["positive", "negative", "high"], "mucus": ["dry", "egg white", ""]}[kind])
            if kind == "mucus" and c.random() < 0.5:
                r["detail"] = c.choice(["light", "heavy"])
            if kind == "flow" and c.random() < 0.2:
                r["detail"] = "start"
        if c.random() < 0.7:
            r["source"] = c.choice(["Made Phone", "Other Phone"])
        if r["app"].startswith("Another"):
            r["via"] = "ldp"
        out.append(r)
    return out


def cycle_line(m, c, phone):
    ct, config = m["cycle_tracking"], m["config"]
    on = c.random() < 0.75
    held = {"on": on, "changed": 1794744000}
    if on:
        held["since"] = 1794000000
    if c.random() < 0.3:
        held.update(purge="p1", purge_at=1794700000)
    sealed = None if c.random() < 0.1 else c.choice([json.dumps(held)] * 12 + ["{", "[1]"])
    doc = None
    if c.random() < 0.7:
        doc = {"on": c.random() < 0.85, "records": cycle_records(c, c.randrange(0, 12)), "updated": "2026-03-04T00:00:00Z"}
        if c.random() < 0.6:
            doc.update(purged=c.choice(["p1", "p0"]), purged_at=1794710000)
    files = {}
    if doc is not None:
        files["cycle"] = c.choice([json.dumps(doc)] * 10 + ["{"])
    imports = [i for i in (1, 2, 3) if c.random() < 0.6]
    for i in (1, 2, 3):
        if c.random() < 0.4:
            files[f"import:{i}"] = c.choice([json.dumps(cycle_records(c, c.randrange(0, 8)))] * 8 + ["{", "{}"])
    owed = c.random() < 0.08
    since = c.choice(["2000-01-01", day(c, 20)])
    args = {"phone": phone, "sealed": sealed, "files": files, "imports": imports, "owed": owed, "since": since}
    return cycled(m, args)


def cycled(m, args):
    ct, config = m["cycle_tracking"], m["config"]
    phone, sealed, files, imports, owed, since = (args[k] for k in ("phone", "sealed", "files", "imports", "owed", "since"))
    root = tempfile.mkdtemp(prefix="sanguity-body-")
    try:
        received = os.path.join(root, "cycle.json")
        with set_to((config, "DATA_DIR", root), (config, "PHONE", phone), (ct, "path", lambda db, pid: received),
                    (ct, "owed", lambda db, pid: owed), (ct, "_unlisted", lambda db, pid: False),
                    (m["watch_keys"], "ready", lambda: False)):
            for name, content in files.items():
                kind, _, rest = name.partition(":")
                path = received if kind == "cycle" else os.path.join(root, "profiles", "1", "watch", "cycle", f"{rest}.json")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
            db = sqlite3.connect(":memory:")
            db.row_factory = sqlite3.Row
            db.executescript("""CREATE TABLE settings(key TEXT, profile_id INTEGER, user_id INTEGER, sealed TEXT);
                CREATE TABLE imports(id INTEGER PRIMARY KEY, profile_id INTEGER);""")
            if sealed is not None:
                db.execute("INSERT INTO settings VALUES('_cycle', 1, NULL, ?)", (sealed,))
            db.executemany("INSERT INTO imports VALUES(?, 1)", [(i,) for i in imports])
            try:
                st = ct.status(db, 1, "owner")
                del st["can_change"], st["ready"]
                if st["deletion"]:
                    del st["deletion"]["unlisted"]
                said = {"status": st, "export": ct.for_export(db, 1), "summary": ct.summary_rows(db, 1, {}, since, None)}
            except ct.Unreadable:
                said = "unreadable"
    finally:
        shutil.rmtree(root)
    return line("cycle", args, said)


# ------------------------------------------------------------------------------------------------ at the edges

def at(n, time=""):
    return (START + datetime.timedelta(days=n)).isoformat() + time


def weights(*days):
    return {"metrics": [{"key": "weight", "name": "Weight", "unit": "lb", "group": "Body", "pts": [[at(d), v] for d, v in days]}]}


def plain(watch, person=None, clinic=(), phone=False, doses=()):
    """A measures scene of this watch summary, with nothing of the records but these clinic weights"""
    return {"watch": watch, "data": {"events": [], "details": {}, "clinicWeights": list(clinic), "medications": []},
            "cfg": {"person": {"birthDate": "", "sex": "", "heights": [], "dueDate": "", "targets": {}, **(person or {})},
                    "units": {}, "dates": {"timeZone": ""}},
            "phone": phone, "here": "UTC", "keep": ["2000-01-01", "2027-12-31"], "history": None, "most": None,
            "tables": False, "doses": list(doses), "said": {}}


def tenths(c, low, high):
    """Four to sixty values of one decimal, some of them whole numbers"""
    return [c.randrange(low, high) if c.random() < 0.2 else c.randrange(low * 10, high * 10) / 10
            for _ in range(c.randrange(4, 61))]


def averaged():
    """Measures scenes whose every section says an average of many values"""
    c = random.Random("averages")
    typed = "Typed in"
    time = lambda i: at(i % 12, f"T{i % 24:02d}:{(i * 7) % 60:02d}:00Z")
    daily = lambda key, values: {"key": key, "name": key, "unit": "", "pts": [[at(i), v] for i, v in enumerate(values)]}
    out = []
    for n in range(40):
        fixed = lambda values: [[time(i), *row] for i, row in enumerate(values)]
        watch = {
            "bp_readings": fixed([s, d, None, None, "Made App"] for s, d in zip(tenths(c, 100, 160), tenths(c, 60, 99) * 3)),
            "temp_readings": fixed([v, None, c.choice(["Made App", typed])] for v in tenths(c, 36, 39)),
            "spo2_readings": fixed([v, None, typed] for v in tenths(c, 90, 99)),
            "glucose_readings": fixed([v, None, typed] for v in tenths(c, 70, 200)),
            "metrics": [daily("spo2_avg", tenths(c, 90, 99)), daily("resp", tenths(c, 10, 20)),
                        daily("vo2max", tenths(c, 30, 50)),
                        {"key": "glucose_meter", "unit": "mg/dL",
                         "pts": [[time(i)[:16], v] for i, v in enumerate(tenths(c, 70, 200))]},
                        daily("glucose_avg", tenths(c, 90, 150)), daily("glucose_in", tenths(c, 50, 99)),
                        daily("glucose_lt70", tenths(c, 0, 9)),
                        daily("glucose_n", [c.choice([288, 287, 140]) for _ in range(60)]),
                        {"key": "glucose_dist", "unit": "mg/dL",
                         "pts": [[at(i), [60, *(c.randrange(0, 5) for _ in range(140))]] for i in range(20)]}],
        }
        scene = plain(watch, {"targets": {"cgm": {"low": 70, "high": 150}}})
        scene["cfg"]["units"] = {"temperature": "F" if n % 2 else "C", "lab": "si" if n % 3 == 0 else "us"}
        out.append(scene)
    # lists whose mean, and so what is written of it, turns on what adding them plainly loses
    def close(places, low, high):
        while True:
            values = [c.randrange(low * 10, high * 10) / 10 for _ in range(c.choice([4, 8, 10]))]
            total = 0.0
            for v in values:
                total += v
            if f"{total / len(values):.{places}f}" != f"{sum(values) / len(values):.{places}f}":
                return values

    for _ in range(6):
        average, inside = close(0, 90, 150), close(0, 50, 99)
        days = lambda key, values: daily("glucose_" + key, values)
        metrics = [days("avg", average), days("in", (inside * 3)[:len(average)]), days("n", [1] * len(average)),
                   {"key": "glucose_dist", "unit": "mg/dL", "pts": [[at(0), [100, 5]]]}]
        out.append(plain({"metrics": metrics}, {"targets": {"cgm": {"low": 70, "high": 150}}}))
        metrics = [days("avg", (average * 3)[:len(inside)]), days("in", inside), days("n", [1] * len(inside)),
                   {"key": "glucose_dist", "unit": "mg/dL", "pts": [[at(0), [100, 5]]]}]
        out.append(plain({"metrics": metrics}, {"targets": {"cgm": {"low": 70, "high": 150}}}))
    # an average of nothing but -0
    zero = [[time(0), -0.0, None, "Made App"]]
    out.append(plain({"temp_readings": zero, "spo2_readings": zero, "metrics": [daily("resp", [-0.0, -0.0])]}))
    return out


def edges(m):
    """Lines at the limits of the rules, which made-up scenes seldom reach"""
    out = []
    pair = lambda low, high: line("merge", [low, high], m["watch_store"].merge(*json.loads(json.dumps([low, high]))))
    bp = lambda time, sys, app="Made App": [at(0, time), sys, 80, None, None, app]
    out.append(pair({"bp_readings": [bp("T08:00:00Z", 120)]}, {"bp_readings": [bp("T08:00:30Z", 130)]}))

    def stack(*layers):
        merged = None
        for one in json.loads(json.dumps(layers)):
            merged = m["watch_store"].merge(merged, one)
        return line("stack", list(layers), merged)

    # of two readings alike in a minute, a list said out of order keeps the one said first, and lists laid together the
    # earlier one
    late, early = bp("T08:00:30Z", 120), bp("T08:00:10Z", 120, "Other App")
    out.append(pair({"bp_readings": [late, early]}, {"bp_readings": []}))
    out.append(stack({"bp_readings": [late]}, {"bp_readings": [early]}, {"bp_readings": []}))
    # of lists with nothing in them, what the upper one says stays
    out.append(pair({"heights": [], "ecg": None}, {"heights": None, "ecg": []}))

    height = {"date": at(0), "cm": 170, "unit": "cm"}
    for args in averaged():
        changes = [(m["config"], "PHONE", False), (m["clock"], "HERE", ZoneInfo("UTC")), (m["growth"], "_T", {"t": None})]
        out.append(measured(m, args, changes))
    scenes_ = [
        # a weight exactly 90 days from another is no neighbor of it
        plain(weights((0, 190), (1, 150), (2, 150), (90, 150))),
        # a clinic's weight that isn't above 0 is none
        plain(weights((0, 150)), {"heights": [height]}, clinic=[[at(3), 0, "Made Clinic"], [at(4), -5, ""]]),
        # two heights of one day: the first
        plain(weights((5, 150)), {"heights": [height, {**height, "cm": 150}]}),
    ]
    # typed in a minute before or after what the phone sent, and with no zone against one with one
    for sent, typed in (("T08:01:00Z", "T08:00:00Z"), ("T08:00:00Z", "T08:01:00Z")):
        scenes_.append(plain({"bp_readings": [bp(sent, 120), bp(typed, 120, "Typed in")]}))
    scenes_.append(plain({"tz": "Pacific/Auckland", "bp_readings": [bp("T08:00:00+13:00", 120), bp("T08:00:00", 120, "Typed in")]}))
    # in mmol/L two meter readings are the same within a wider step than in mg/dL
    mmol = plain({"metrics": [{"key": "glucose_meter", "unit": "mg/dL", "pts": [[at(0, "T08:00"), 100]]}],
                  "glucose_readings": [[at(0, "T08:00"), 100.7, None, "Typed in"]]})
    mmol["cfg"]["units"] = {"lab": "si"}
    scenes_.append(mmol)
    # readings of the same minutes whose values lie by the step that tells two apart
    c = random.Random("near")
    near = lambda app: [at(0, f"T08:0{c.randrange(3)}:00Z"), c.choice([120, 120.04, 120.05, 120.06, 119.96, 121]),
                        c.choice([80, 80.04, 80.06, 79.95, 81]), None, None, app]
    for _ in range(12):
        scenes_.append(plain({"bp_readings": [near(c.choice(["Made App", "Typed in"])) for _ in range(14)]}))
    # a step of exactly what tells two apart, and one of two sent readings with one second value leaving the step
    reading = lambda value, app: [at(0, "T08:00:00Z"), value, None, app]
    scenes_.append(plain({"glucose_readings": [reading(100, "Made Meter"), reading(100.5, "Typed in"),
                                               reading(99.5, "Typed in")]}))
    sent, typed = [120, 120.04], [120.01, 120.06]
    scenes_.append(plain({"bp_readings": [[at(0, "T08:00:00Z"), v, 80, None, None, app]
                                          for values, app in ((sent, "Made App"), (typed, "Typed in")) for v in values]}))
    for args in scenes_:
        changes = [(m["config"], "PHONE", args["phone"]), (m["clock"], "HERE", ZoneInfo(args["here"])),
                   (m["growth"], "_T", {"t": None})]
        out.append(measured(m, args, changes))

    workout = lambda start, *hist: {"tz": "UTC", "exercise": [{"start": start, "hr": {"avg": 100, "hist": [list(p) for p in hist]}}]}
    out.append(zoned(m, workout(at(0), (99, 1), (100, 2), (120, 4), (180, 8)), "", 200))
    # the workout's day in the summary's zone is the birthday, as written the day before it
    out.append(zoned(m, workout("2026-02-28T23:30:00-05:00", (120, 60)), "1980-03-01", None))
    out.append(zoned(m, workout(at(0), (120, 60)), "1980-03-01", True))
    # a reading whose seconds are no number isn't one
    out.append(zoned(m, workout(at(0), (40, "text")), "", 200))

    text = lambda steps, **more: json.dumps({"metrics": [{"key": "steps", "pts": [[at(0), steps]]}], **more})
    load = lambda files, watch_file="own", imports=(), phone=True, jobs=(), undone=(), may_clear=True: loaded(m, {
        "phone": phone, "watch_file": watch_file, "files": files, "imports": [[i, "upload"] for i in imports],
        "jobs": list(jobs), "undone": list(undone), "may_clear": may_clear})
    # a file that starts with a byte order mark
    out.append(load({"own": "\ufeff" + text(1)}, phone=False))
    # a merged file of an import that was undone, its row gone
    out.append(load({"own": text(2, made_of=[1, 9]), "import:1": text(1)}, imports=[1], undone=[9], may_clear=False))
    # only a save that is done has brought something
    for state in ("running", "done"):
        out.append(load({"import:1": text(1)}, imports=[1, 2], jobs=[[2, {"workouts": 1}, state]]))
    # an import's own file with the merged file's list of what it's made of
    out.append(load({"import:1": text(1, made_of=[7]), "import:2": text(2)}, imports=[1, 2]))
    # a merged file that names another profile's import, on a phone that may have lost one of its own
    for others in ([9], []):
        out.append(loaded(m, {"phone": True, "watch_file": "own", "files": {"own": text(2, made_of=[1, 9]), "import:1": text(1)},
                              "imports": [[1, "upload"]], "jobs": [], "undone": [], "may_clear": False, "others": others}))
    # an import that holds nothing changes nothing of a merged file, whose readings stay as they are
    unsorted_bp = [[at(1, "T08:00:00Z"), 120, 80, None, None, "Made App"], [at(0, "T08:00:00Z"), 121, 80, None, None, "Made App"]]
    out.append(load({"own": json.dumps({"bp_readings": unsorted_bp, "made_of": [1]}), "import:2": "{}"}, imports=[1, 2]))
    # an import typed in that holds nothing adds nothing of its own
    out.append(loaded(m, {"phone": True, "watch_file": "own", "files": {"import:1": json.dumps({"tz": "UTC"}), "import:2": "{}"},
                          "imports": [[1, "upload"], [2, "manual"]], "jobs": [], "undone": [], "may_clear": True}))
    # a reading taken out as another's twin holds none off that is laid under afterwards
    home = lambda *rows: json.dumps({"bp_readings": list(rows)})
    twins = {"bp_readings": [bp("T08:00:00Z", 120), bp("T08:00:30Z", 120, "Other App")], "made_of": [20]}
    other = home(bp("T08:00:45Z", 140, "Other App"))
    apart = home(bp("T09:00:00Z", 110))
    for second, third in ((home(), other), (other, home())):
        files = {"own": json.dumps(twins), "import:1": apart, "import:2": second, "import:3": third}
        out.append(load(files, imports=[1, 2, 3, 20]))
    # nothing of it can be read
    out.append(load({"own": "{", "import:1": "{"}, imports=[1]))
    # the profile reads the imports' merged file itself, which is then read once
    unsorted = json.dumps({"metrics": [{"key": "steps", "pts": [[at(1), 1], [at(0), 2]]}]})
    out.append(load({"side": unsorted}, watch_file="side", phone=False))

    cycle = lambda files, imports=(), owed=False, since="2000-01-01", **held: cycled(m, {
        "phone": False, "sealed": json.dumps({"on": True, "since": 1794000000, **held}), "files": files,
        "imports": list(imports), "owed": owed, "since": since})
    flow = lambda value, day=at(0): {"kind": "flow", "day": day, "app": "Made App", "source": "Made Phone", "value": value}
    received = lambda records, **more: {"cycle": json.dumps({"on": True, "records": records, **more})}
    # a deletion the receiver has done and the app still owes
    out.append(cycle(received([flow("light")], purged="p1"), owed=True, purge="p1"))
    # imports by number, not by name
    out.append(cycle({f"import:{i}": json.dumps([flow(v)]) for i, v in ((10, "heavy"), (2, "light"))}, imports=[2, 10]))
    # a file that starts with a byte order mark
    out.append(cycle({"cycle": "\ufeff" + json.dumps({"on": True, "records": [flow("light")]})}))
    # nothing of the day the summary starts on
    period = {"kind": "period", "day": at(0), "end": at(3), "app": "Made App"}
    out.append(cycle(received([period, {"kind": "spotting", "day": at(3), "app": "Made App"}]), since=at(3)))
    return out


def scenes(seed, merges, loads, zones, measures, cycles, tables=False, stacks=None, behind=None):
    """That many lines of each kind, made from `seed`"""
    m = server()
    c = random.Random(seed)
    out = []
    for _ in range(merges):
        low, high = summary(c), summary(c)
        args = json.loads(json.dumps([low if c.random() < 0.95 else None, high if c.random() < 0.95 else {}]))
        out.append(line("merge", args, m["watch_store"].merge(*args)))
    out += [stack_line(m, c) for _ in range(merges if stacks is None else stacks)]
    out += [load_line(m, c, i % 2 == 1) for i in range(loads)]
    out += [behind_line(m, c) for _ in range(loads // 4 if behind is None else behind)]
    out += [zone_line(m, c) for _ in range(zones)]
    out += [measure_line(m, c, i % 2 == 1, tables) for i in range(measures)]
    out += [cycle_line(m, c, i % 2 == 1) for i in range(cycles)]
    out += edges(m)
    ms = m["measures"]
    out.append(line("sections", [], [[i, label, share, ms.SHORT[i]] for i, label, share in ms.SECTIONS]))
    return out


def lines():
    return scenes("records_body", merges=50, loads=120, zones=40, measures=80, cycles=80)
