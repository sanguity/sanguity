"""meds_lines: what server/med_reminders.py makes of a schedule line, and server/export.py of an export's, for the Rust
that changes them. A line is a name, its arguments as JSON and what comes of them as JSON, tabs between:

  line     [times, amounts, days, from, until, As needed, its usual amount, an export's, a phone's]: the line as kept, or
           the words it is refused in
  after    [the changed line, today, whether a dose of today is logged, [[id, from, until], ...] of the lines keeping
           earlier days]: [the line, [[id, its until now], ...]], or the words
  counted  [the line as it was, whether it was paused, the changed line, today, whether a dose of today is logged]:
           [the days before or null, the line]
  export   [an export's line, a phone's]: as line
  back     [the lines here, an export's lines]: [what was counted, the rows made]; a line here is [what it is of, who
           made it, when, and its body]"""
import contextlib, datetime, json, os, random, sqlite3

from pycompat_tables import _meds

CRATE = "actions"
SEED = 2026

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NOW = 1794744000
TODAY = datetime.date(2026, 11, 15)
WEEK = ["mo", "tu", "we", "th", "fr", "sa", "su"]
TIMES = ["00:00", "08:00", "08:00", "09:30", "12:00", "20:00", "23:59"]
ODD_TIMES = ["8:00", "24:00", "19:60", "23:5", "", "08:00 ", "08:00\n", "0\u0668:00", "\u0660\u0668:00", "29:00", 8, None, True]
NUMBERS = [1, 2, 0.5, 2.25, 100000, 100000.0, 0.000001, 0.00025, 1.1234567, 2.0000001, 12345.678901]
ODD_NUMBERS = [0, -0.0, 0.0, -1, 100000.000001, 100001, 9.9e-7, 1e-7, True, False, "2", [1], {}, 10 ** 30, 1e300]
UNITS = ["tablet", "ml", " of  the\u3000drops ", "", None, "u" * 40, "\u00e9" * 40]
ODD_UNITS = ["u" * 41, "\u00e9" * 41, 5, ["ml"]]
DAYS = ["2026-10-01", "2026-11-01", "2026-11-14", "2026-11-15", "2026-11-16", "2026-11-20", "2026-12-01", "2026-12-31", "1900-01-01",
        "2200-12-31"]
ODD_DAYS = ["2026-02-30", "1899-12-31", "2201-01-01", "0001-01-01", "9999-12-31", "2026-1-1", "20261115", "", "soon", 5,
            "2026-11-15\n", "\u0662\u0660\u0662\u0666-11-15", "0000-01-01", None, [], True]
ZONES = ["UTC", "America/New_York", "", None, "Asia/Tokyo"]

# what else an export's line may say
ODD = [
    {"med": ""}, {"med": " "}, {"med": "m" * 300}, {"med": "m" * 301}, {"med": 5}, {"med": None, "name": "x"}, {"name": "n" * 301}, {"name": 5},
    {"tz": "Made/Up"}, {"tz": "no zone"}, {"tz": "z" * 65}, {"tz": 5}, {"tz": "Z" * 64}, {"at": None}, {"at": 0}, {"at": -1}, {"at": 253370764800},
    {"at": 253370764799}, {"at": True}, {"at": 1.5}, {"at": "1794000000"}, {"changed": "x"}, {"by": 5}, {"by": None}, {"on": 0}, {"on": None}, {"paused": 1},
    {"resumed": "x"}, {"resumed": [["2026-11-01", "2026-11-02"]] * 51}, {"resumed": [["2026-11-01"]]}, {"resumed": [[None, "2026-11-01"]]},
    {"resumed": {}}, {"resumed": [["2026-11-1", None]]}, {"asneeded": 1}, {"answered": {}}, {"answered": []},
    {"answered": {"latest": "2026-09-01", "taken": [], "more": 1}}, {"answered": {"latest": None, "taken": []}},
    {"answered": {"latest": "2026-02-30", "taken": []}}, {"answered": {"latest": "2026-09-01", "taken": {}}},
    {"answered": {"latest": "2026-09-01", "taken": [{"strength": "10mg", "stopped": None}]}},
    {"answered": {"latest": "2026-09-01", "taken": [{"strength": "10mg", "stopped": "May", "end": None}]}},
    {"answered": {"latest": "2026-09-01", "taken": [{"strength": "s" * 61, "stopped": None, "end": None}]}},
    {"answered": {"latest": "2026-09-01", "taken": [{"strength": "a\u202eb", "stopped": None, "end": None}]}},
    {"answered": {"latest": "2026-09-01", "taken": [{"strength": "", "stopped": None, "end": None}] * 21}}]


def pick(r, good, odd, rare=.04):
    return r.choice(odd) if r.random() < rare else r.choice(good)


def amount(r, rare=.04):
    if r.random() < .15:
        return r.choice([None, {}, None])
    out = {"amount": None if r.random() < .15 else pick(r, NUMBERS, ODD_NUMBERS, rare), "unit": pick(r, UNITS, ODD_UNITS, rare)}
    if r.random() < .1:
        out.pop(r.choice(["amount", "unit"]))
    return out


def given(r, rare=.03):
    """(times, amounts, days, from, until, asneeded, dose)"""
    asneeded = r.random() < .2
    times = [pick(r, TIMES, ODD_TIMES, rare) for _ in range(r.choice([0, 1, 1, 2, 2, 3, 5]) if r.random() > rare else r.choice([24, 25]))]
    amounts = [amount(r, rare) for _ in times] if r.random() < .7 else None
    if amounts and r.random() < rare:
        amounts.pop()
    days = WEEK if r.random() < .5 else r.sample(WEEK, r.randrange(1, 6))
    if r.random() < rare:
        days = r.choice([[], ["xx"], ["mo", "xx"], "mo", None, ["mo", "mo", "tu"], [1], {"mo": 1}])
    return [r.choice([None, "08:00", {}, 5]) if r.random() < rare else times,
            r.choice([{}, "1", 5]) if r.random() < rare else amounts, days, pick(r, DAYS[:8], ODD_DAYS + DAYS[8:], rare),
            None if r.random() < .5 else pick(r, DAYS, ODD_DAYS, rare), asneeded,
            amount(r, rare) if asneeded or r.random() < .1 else r.choice([None, None, "2", [], 7])]


def good(r):
    """A line as kept"""
    from server import med_reminders as mr
    while True:
        times, amounts, days, a, b, asneeded, dose = given(r, 0)
        with contextlib.suppress(mr.ReminderError):
            return mr.line(times, amounts, days, a, b, asneeded, dose)


@contextlib.contextmanager
def phone(on):
    from server import config
    was, config.PHONE = config.PHONE, on
    try:
        yield
    finally:
        config.PHONE = was


def line(args):
    from server import calendar, med_reminders as mr
    *what, kept, on_phone = args
    with phone(on_phone), calendar.any_day() if kept else contextlib.nullcontext():
        try:
            return mr.line(*what, kept=kept)
        except mr.ReminderError as x:
            return str(x)


def after(args):
    from server import med_reminders as mr
    new, today, logged, kept = args
    try:
        new, sooner = mr.after_kept(new, datetime.date.fromisoformat(today), logged,
                                    [{"id": i, "from": a, "until": b} for i, a, b in kept])
    except mr.ReminderError as x:
        return str(x)
    return [new, [list(x) for x in sooner]]


def counted(args):
    from server import med_reminders as mr
    was, paused, new, today, logged = args
    return list(mr.counted_from({**was, "on": True, "paused": paused}, new, datetime.date.fromisoformat(today), logged))


def export(args):
    from server import calendar, export as ex
    with phone(args[1]), calendar.any_day():
        try:
            return ex._reminder(args[0])
        except ValueError as x:
            return str(x)


def put_back(table, here, entries):
    """What export.restore counts and puts in table of an export whose part of it is entries, beside the rows here:
    [[its created_by, created_name, created, body], ...]"""
    from server import crypto, db as dbm, export as ex
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    with open(os.path.join(ROOT, "crates", "store", "src", "schema.sql"), encoding="utf-8") as f:
        db.executescript(f.read())
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute("INSERT INTO profiles(id, name, created) VALUES(1, 'Made Up', 0)")
    for by, name, at, body in here:
        db.execute(f"INSERT INTO {table}(profile_id, body, created_by, created_name, created) VALUES(1, ?, ?, ?, ?)",
                   (json.dumps(body), by, name, at))
    was = crypto.enc, crypto.dec, dbm.now
    crypto.enc, crypto.dec, dbm.now = (lambda s: s), (lambda s: s), (lambda: NOW)
    try:
        got = ex.restore(db, 1, {table.removeprefix("med_"): entries}, lambda _: None, [])
    finally:
        crypto.enc, crypto.dec, dbm.now = was
    rows = [{**dict(r), "body": json.loads(r["body"])}
            for r in db.execute(f"SELECT * FROM {table} ORDER BY id LIMIT -1 OFFSET ?", (len(here),))]
    db.close()
    return [{k: n for k, n in got.items() if n}, rows]


def entry(r, rare=.03):
    """An export's line"""
    times, amounts, days, a, b, asneeded, dose = given(r, rare)
    x = {"id": r.randrange(1, 9), "med": r.choice(["fictionol", "madeupine"]), "name": r.choice(["Fictionol 10 mg tablet", "", None, "n" * 300]),
         "times": times, "amounts": amounts, "days": days, "from": a, "until": b, "tz": r.choice(ZONES), "asneeded": asneeded, "dose": dose,
         "on": r.random() < .7, "paused": r.random() < .2, "by": r.choice(["owner", "editor", "", "b" * 201]),
         "at": r.choice([1794000000, 1794000001, 1794000002, 1794000001, 0, None]), "changed": r.choice([None, 1794000100]),
         "changed_by": r.choice([None, "editor", "", "c" * 201])}
    if r.random() < .2:
        x["resumed"] = [[r.choice(DAYS[:8]), r.choice(DAYS[:8] + [None])] for _ in range(r.choice([0, 1, 2, 2, 2, 50]))]
    if r.random() < .3:
        x["answered"] = {"latest": "2026-09-01", "taken": [{"strength": r.choice(["10mg", "", "s" * 60]), "stopped": r.choice([None, "2026-08-01", "2031-02-30"]),
                                                            "end": None} for _ in range(r.choice([0, 1, 20]))]}
    if r.random() < .15:
        del x["paused"]
    if r.random() < rare * 4:
        x.update(r.choice(ODD))
    if r.random() < .05:
        del x[r.choice(list(x))]
    return x


def span(r):
    a, b = sorted(r.randrange(-40, 3) for _ in range(2))
    return [str(TODAY + datetime.timedelta(days=n)) for n in (a, b)]


def drawn(r, n):
    """n of each, drawn"""
    _meds.server()
    from server import med_reminders as mr
    for _ in range(3 * n):
        kept = r.random() < .25
        args = [*given(r), kept, r.random() < .2]
        yield "line", args, line(args)
    for _ in range(n):
        args = [{"from": r.choice(DAYS[:8]), "until": r.choice([None, None, *DAYS[:8]])}, r.choice(DAYS[:8]), r.random() < .5,
                [[i + 1, *span(r)] for i in range(r.choice([0, 1, 1, 2, 3]))]]
        yield "after", args, after(args)
    for _ in range(3 * n):
        was, new = good(r), good(r)
        if r.random() < .25:
            new.update({k: was[k] for k in ("times", "amounts", "days", "asneeded", "dose")})
        if r.random() < .1:   # one from before lines had amounts
            was.pop("amounts")
        args = [was, r.random() < .15, new, r.choice(["2026-11-15", "2026-11-15", "2026-11-14", "2026-12-01"]), r.random() < .4]
        yield "counted", args, counted(args)
    for _ in range(2 * n):
        args = [entry(r) if r.random() > .01 else r.choice([None, [], "x"]), r.random() < .2]
        yield "export", args, export(args)
    plain = {"med": "fictionol", "name": "Fictionol 10 mg tablet", "times": ["08:00"], "amounts": None, "days": WEEK, "from": "2026-11-01",
             "until": None, "tz": "UTC", "on": True, "paused": False, "by": "owner", "at": 1794000000, "changed": None, "changed_by": None}
    for odd in ODD:   # each once by itself
        args = [{**plain, **odd}, False]
        yield "export", args, export(args)
    every = [{**plain, "by": str(i), **odd} for i, odd in enumerate(ODD) if isinstance(export([{**plain, **odd}, False]), dict)]
    yield "back", [[], every], put_back("med_reminders", [], every)
    for _ in range(n // 4):
        entries = []
        while len(entries) < 2 or r.random() < .5:
            x = entry(r, 0)
            if isinstance(export([x, False]), dict):
                entries.append(x)
        here = []
        for x in r.sample(entries, r.randrange(len(entries) + 1)):
            here += [[r.choice([1, None]), x.get("by") or "", x.get("at") or 0, {**good(r), "med": x.get("med"), "name": "x", "tz": ""}]] * r.choice([1, 1, 2])
        yield "back", [here, entries], put_back("med_reminders", here, entries)


def lines():
    return [_meds.line(*x) for x in drawn(random.Random(SEED), 160)]
