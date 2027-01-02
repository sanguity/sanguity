"""What a person does to a profile's list of medications, one thing after another, on made-up records: each step asked of
the routes themselves (routes_meds.py, routes_edits.py), and what it was answered and left in the tables. Random words
are counted, so that another writer's own can be put in their place, and the versions are said as "now"."""
import contextlib, json, os, random, sqlite3, sys, time, types
from datetime import datetime, timedelta, timezone

from ._meds import NAMES, ROOT, STRENGTHS

CRATE = "actions"
TODAY = datetime(2026, 11, 15, tzinfo=timezone.utc)
DAYS = [(TODAY + timedelta(days=n)).date().isoformat() for n in (-400, -120, -75, -74, -45, -30, -16, -15, -14, -5, -3, -2, -1,
                                                                0, 0, 0, 1, 2, 9, 16, 30, 90)]
ODD_DAYS = ["", "soon", "2026-02-30", "2026-11-1", "2201-01-01", "2200-12-31", "1899-12-31", " 2026-11-10 ", "2026-11-10\n",
            "２０２６-11-10", "0000-01-01"]
STATUSES = ["Active", "Active", "Active", "", "", "Completed", "Stopped", "On hold", "Discontinued",
            "Last on a visit's list 2026-10-01", "Ongoing"]
WORDS = ["", "Made-up words", "  spaced   out ", "Dr. Made\u202eUp", "line\nbreak ", "é" * 30]
ZONES = ["America/Los_Angeles", "Asia/Tokyo", "Pacific/Kiritimati", "Pacific/Pago_Pago", "Made/Up", ""]
TABLES = ("med_entries", "med_reminders", "med_doses", "journal", "med_supply", "edits")


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import main   # noqa: F401 - first: the routes are read by it
    from server import atrest, clock, config, crypto, db as dbm, medications, records, routes_edits, routes_meds, settings, stale
    return types.SimpleNamespace(**{k: v for k, v in locals().items()})


# ---------------------------------------------------------------- what is there, and what is done

def day(r, odd=0.06):
    return r.choice(ODD_DAYS) if r.random() < odd else r.choice(DAYS)


def some_title(r, names):
    return " ".join(x for x in (r.choice(names), r.choice(STRENGTHS[:12])) if x)


def drawn_again(r, tidy=True):
    """The times it was started again, in order and apart but where not tidy"""
    days = sorted(r.sample(sorted(set(DAYS)), r.choice((1, 2, 2, 3, 4, 5))))
    out = []
    while days:
        a, b = days.pop(0), days.pop(0) if days else ""
        out.append({"from": a, "to": b, "reason": r.choice(WORDS[:2]) if b else "", **({"anew": True} if r.random() < .2 else {})})
    if not tidy and len(out) > 1:
        out[0], out[1] = ({**out[0], "to": r.choice(("", out[1]["from"], out[-1]["from"]))}, {**out[1], "from": r.choice(DAYS)})
    return out


def rows_of(s, r):
    """The tables' rows at the start, as the recorder's rows layer writes them"""
    names = r.sample(NAMES, 3)
    events, n = [], 0
    for name in names:
        for _ in range(r.choice((1, 1, 2, 3))):
            n += 1
            t, kind = r.choice(DAYS[:14]), r.choice(("med", "med", "med", "rx"))
            title = f"{name} {r.choice(STRENGTHS[:12])}".strip() if r.random() < .7 or not events else events[-1]["body"]["title"]
            body = {"t": t + "T09:00:00", "k": kind, "title": title, **({"end": r.choice(DAYS)} if r.random() < .2 else {}),
                    **({"key": f"made:{n}"} if r.random() < .3 else {})}
            detail = {"type": "med", "instructions": r.choice(("One a day", "Two a day")), "status": r.choice(STATUSES)} if kind == "med" else None
            events.append({"id": n, "profile_id": 1, "import_id": r.choice((1, 2)), "body": body, "detail": detail, "cost": None,
                           "cost_seq": None, "key_hash": ""})
    if r.random() < .3:
        n += 1
        events.append({"id": n, "profile_id": 1, "import_id": 1, "body": {"t": "2026-09-09T10:00:00", "k": "document", "title": "A made-up file"},
                       "detail": {"type": "file", "url": "docs/made.pdf"}, "cost": None, "cost_seq": None, "key_hash": ""})
    keys = list(dict.fromkeys(s.medications.med_key(e["body"]["title"]) for e in events if e["body"]["k"] != "document"))
    made = {"created_by": 2, "created_name": "editor", "created": 1794700000, "changed_by": None, "changed_name": None, "changed": None}
    of = lambda i, body, **more: {"id": i, "profile_id": 1, "body": body, **more, **made}   # noqa: E731
    title = lambda key: next(e["body"]["title"] for e in events if s.medications.med_key(e["body"]["title"]) == key)   # noqa: E731
    some = lambda most: [r.choice(keys) for _ in range(r.randrange(most + 1))]   # noqa: E731
    once = lambda chance: [k for k in keys if r.random() < chance]   # noqa: E731
    entries = []
    for key in once(.45):
        body = {"key": key}
        if r.random() < .6:
            body.update(stop=r.choice(DAYS), status="Stopped", **({"reason": "Made-up words"} if r.random() < .5 else {}))
            body["marked"] = {"day": body["stop"], "at": 1794600000}
        if r.random() < .4:
            body["again"] = drawn_again(r, r.random() < .7)
        if r.random() < .3:
            body["dose"] = "As I take it"
        if r.random() < .25 or len(body) == 1:
            body["hidden"] = True
        entries.append(body)
    if r.random() < .7:
        entries.append({"key": "own:00000000000000aa", "own": True, "name": "Homemade", "start": r.choice(DAYS[:12]),
                        **({"stop": "2026-11-10", "status": "Stopped"} if r.random() < .4 else {})})
    return {
        "imports": [{"id": i, "profile_id": 1, "at": 1794700000 + i, "origin": "upload", "format": f, "meta": {}, "synced": None,
                     "connection_id": None, "note": None, "name": None, "created_by": None} for i, f in ((1, "fhir"), (2, "sanguity-data"))],
        "events": events,
        "med_entries": [of(i, b) for i, b in enumerate(entries, 1)],
        "med_reminders": [of(i, {"med": k, "name": title(k), "times": ["08:00"], "amounts": [{"amount": 1.0, "unit": "tablet"}], "days": ["mo"],
                                 "from": "2026-11-01", "until": None, "asneeded": False, "dose": None, "tz": "UTC"}, remind=1, paused=0)
                          for i, k in enumerate(some(3), 1)],
        "med_doses": [of(i, {"med": k, "name": title(k), "t": "2026-11-14T08:00", "status": "taken", "note": "", "slot": None, "amount": None, "unit": ""})
                      for i, k in enumerate(some(4), 1)],
        "journal": [of(i, {"kind": "side_effect", "t": "2026-11-02", "title": "Made-up ache", "severity": None, "note": "",
                           "med": r.choice((title(k), title(k).upper(), "Homemade"))}) for i, k in enumerate(some(3), 1)],
        "med_supply": [of(i, {"med": k, "name": title(k), "usual_days": 30, "usual_qty": None, "counts": [], "lead": None, "remind": False, "off": False})
                       for i, k in enumerate(once(.5), 1)],
        "settings": [{"id": i, "key": "dates.timeZone", "profile_id": None, "user_id": u, "value": z, "sealed": None, "changed": 1794700000,
                      "changed_by": None} for i, (u, z) in enumerate(((u, r.choice(ZONES)) for u in (None, 2) if r.random() < .5), 1)],
    }, names, keys


def fields(r, names, own):
    out = {"name": r.choice((some_title(r, names), some_title(r, names), "Homebrew", " ", "x" * 201)) if r.random() < .95 or own else None,
           "start": day(r) if r.random() < .5 else "2025-10-11", "stop": r.choice(("", "", day(r)))}
    for k, most in (("strength", 100), ("dose", 500), ("route", 100), ("prescriber", 200), ("note", 2000), ("reason", 500)):
        if r.random() < .4:
            out[k] = r.choice(WORDS) if r.random() < .96 else "x" * (most + r.choice((0, 1)))
    if r.random() < .5:
        out["status"] = r.choice(STATUSES + ["s" * 41])
    return {k: v for k, v in out.items() if v is not None}


def drawn_step(r, names, keys, rows, phone):
    own = ["own:00000000000000aa", "own:0000000000000001", "own:0000000000000002", "own:00000000000000ff", "own:zz"]
    key = lambda: r.choice(keys) if r.random() < .8 else r.choice((*own[:2], own[0], own[0], "nothing"))   # noqa: E731
    events, mine = rows["events"], [row["id"] for row in rows["med_entries"] if row["body"].get("own")]
    entry = lambda: mine[0] if mine and r.random() < .7 else r.randrange(1, 7)   # noqa: E731
    version = lambda: r.choice(("now",) * 9 + ("old", "", None))   # noqa: E731
    what = r.choice(("add", "change", "change", "change", "remove", "listed", "listed", "listed", "hide", "hide", "stop", "stop", "stop", "stop", "start", "start", "start",
                     "start", "back", "back", "undo", "undo", "undo", *(() if phone else ("rename",) * 7 + ("merge",) * 2 + ("separate",) * 6)))
    if what == "add":
        back = r.random() < .4
        return {"do": what, **fields(r, names, True), **({"key": r.choice(own), "again": r.choice((None, drawn_again(r)))} if back else {})}
    if what == "change":
        return {"do": what, "id": entry(), **fields(r, names, True), "was": version()}
    if what == "remove":
        return {"do": what, "id": entry()}
    if what == "listed":
        mine = fields(r, names, False) if r.random() < .6 else "as listed"
        return {"do": what, "key": key(), "fields": mine, "was": version(), **({"again": drawn_again(r)} if r.random() < .3 else {})}
    if what == "hide":
        return {"do": what, "key": key(), "hidden": r.random() < .7}
    if what in ("stop", "start"):
        more = {"reason": r.choice((None, *WORDS, "x" * 500, "x" * 501)), "ahead": r.choice((None, None, True, False))} if what == "stop" else {}
        return {"do": what, "key": key(), "day": day(r), **more}
    if what == "back":
        was = {k: v for k, v in (("stop", day(r)), ("reason", r.choice(WORDS)), ("status", r.choice(STATUSES)),
                                 ("again", drawn_again(r, r.random() < .8))) if r.random() < .6}
        return {"do": what, "key": key(), "was": was}
    if what == "undo":   # the last stop or start taken back, as its page does
        return {"do": what}
    if what == "separate":
        return {"do": what, "id": r.choice((1, 1, 1, 1, 2, 2, 3, 9))}
    e = r.choice([x for x in events if x["body"]["k"] != "document"])
    if what == "merge":
        return {"do": what, "event": e["id"], "other": r.choice((*(x["id"] for x in events), None, 99))}
    title = r.choice((some_title(r, names), some_title(r, names), some_title(r, NAMES), f" {e['body']['title']} 7 mg ", " ", "x" * 300, "x" * 301))
    also = [x["id"] for x in events if x is not e and x["body"]["title"] == e["body"]["title"]] if r.random() < .5 else []
    return {"do": what, "event": r.choice((e["id"],) * 12 + (99,)), "title": title, "also": also + [99] * (r.random() < .05)}


# ---------------------------------------------------------------- one medication, its days close to each other

NEAR = ["2026-09-01", "2026-10-01", "2026-11-05", "2026-11-10", "2026-11-12", "2026-11-14", "2026-11-15", "2026-11-16", "2026-11-17",
        "2026-11-18", "2026-11-20", "2026-12-01"]


def event(n, title, t="2026-09-01", kind="med", imp=1, detail=None, **body):
    body = {"t": t + "T09:00:00", "k": kind, "title": title, **body}
    return {"id": n, "profile_id": 1, "import_id": imp, "body": body, "detail": detail or {"type": "med", "instructions": "One a day", "status": "Active"},
            "cost": None, "cost_seq": None, "key_hash": ""}


def a_profile(events, entries=(), **more):
    """The rows of a profile of two imports; more: a table's bodies, or whole rows"""
    made = {"created_by": 2, "created_name": "editor", "created": 1794700000, "changed_by": None, "changed_name": None, "changed": None}
    of = lambda bodies: [x if "id" in x else {"id": i, "profile_id": 1, "body": x, **made} for i, x in enumerate(bodies, 1)]   # noqa: E731
    return {"imports": [{"id": i, "profile_id": 1, "at": 1794700000 + i, "origin": "upload", "format": f, "meta": {}, "synced": None,
                         "connection_id": None, "note": None, "name": None, "created_by": None} for i, f in ((1, "fhir"), (2, "sanguity-data"))],
            "events": events, "med_entries": of(entries), **{t: of(rows) for t, rows in more.items()}}


def one_closely(r, steps):
    """(rows, steps) about one medication: stopped, started again, and that taken back, on days close to each other"""
    events = [event(n, f"Examplol {r.choice(('10 mg', '10 mg', '20 mg', ''))}".strip(), r.choice(NEAR), r.choice(("med", "med", "med", "rx")),
                    detail={"type": "med", "instructions": r.choice(("One a day", "Two a day")),
                            "status": r.choice(("Active", "Active", "Active", "", "Stopped", "On hold", "Completed", "Last on a visit's list 2026-10-01"))},
                    **({"end": r.choice(NEAR)} if r.random() < .3 else {})) for n in range(1, r.choice((2, 2, 3, 4)))]
    days = sorted(r.sample(NEAR, r.choice((1, 2, 3, 4))))
    again = []
    while days:
        again.append({"from": days.pop(0), "to": days.pop(0) if days else "", "reason": "", **({"anew": True} if r.random() < .2 else {})})
    mine = {"key": "examplol", **({"stop": r.choice(NEAR), "status": r.choice(("Stopped", "Stopped", "On hold"))} if r.random() < .5 else {}),
            **({"again": again} if r.random() < .6 else {}), **({"marked": {"day": r.choice(NEAR), "at": 1794600000}} if r.random() < .5 else {})}
    if r.random() < .2:
        mine = {**mine, "key": "own:00000000000000aa", "own": True, "name": "Homemade", "start": r.choice(NEAR[:4])}
    out = []
    for _ in range(steps):
        what, x = r.choice(("stop", "stop", "stop", "start", "start", "start", "undo", "back", "listed")), {"key": mine["key"]}
        if what in ("stop", "start"):
            x["day"] = r.choice(NEAR)
        if what == "stop":
            x.update(reason=r.choice(("", "Made-up words")), ahead=r.choice((None, True, False)))
        if what == "back":
            x["was"] = {k: v for k, v in (("stop", r.choice(NEAR)), ("status", "Stopped"), ("again", again)) if r.random() < .7}
        if what == "listed":
            x = {"key": "examplol", "fields": {"dose": "Two a day", "stop": r.choice(("", *NEAR))}, "was": "now"}
        out.append({"do": what, **({} if what == "undo" else x)})
    settings = [{"id": 1, "key": "dates.timeZone", "profile_id": None, "user_id": r.choice((None, 2)), "value": r.choice(ZONES[:4]), "sealed": None,
                 "changed": 1794700000, "changed_by": None}] if r.random() < .4 else []
    return {**a_profile(events, [mine] if len(mine) > 1 else []), "settings": settings}, out


# ---------------------------------------------------------------- by hand

def by_hand():
    """(rows, steps): one rule each, which drawn ones meet seldom"""
    one = [event(1, "Examplol 10 mg")]
    two = [*one, event(2, "Fictivam 5 mg", "2026-09-02")]
    start = {"name": "Homemade", "start": "2026-10-01"}
    times = lambda *days: [{"from": a, "to": b, "reason": ""} for a, b in days]   # noqa: E731
    own = {"key": "own:00000000000000aa", "own": True, **start}
    back = lambda **was: {"do": "back", "key": "examplol", "was": was}   # noqa: E731
    dose = lambda med: {"med": med, "name": "", "t": "2026-11-14T08:00", "status": "taken", "note": "", "slot": None, "amount": None, "unit": ""}   # noqa: E731
    # the lengths are counted in characters, and the days' last is one
    for field, most in (("name", 200), ("strength", 100), ("dose", 500), ("route", 100), ("status", 40), ("prescriber", 200), ("note", 2000), ("reason", 500)):
        yield a_profile(one), [{"do": "add", **start, field: "\u00e9" * n} for n in (most, most + 1)]
    yield a_profile(one), [{"do": "add", **start, "stop": day} for day in ("2200-12-31", "2201-01-01", "9999-12-31")]
    yield a_profile(one), [{"do": "add", "name": "x", "start": day} for day in ("\uff12026-10-01", "2026-10-01\n", "2026-13-01", "2026-1-01", "")]
    yield a_profile(one), [{"do": "stop", "key": "examplol", "day": day} for day in ("\uff12026-11-10", "2026-11-10\n", "2026-11-10\n\n", "2026-11-10 ", "2200-12-31")]
    # the times it was started again, and the stop they are after
    for again in (times(("2026-11-13", "2026-11-11")), times(("2026-11-11", "2026-11-13"), ("2026-11-13", "2026-11-14")),
                  times(("2026-11-11", "2026-11-13"), ("2026-11-12", "")), times(("2026-11-11", ""), ("2026-11-12", "")),
                  [{"from": "2026-11-11", "to": "", "reason": "Made-up words", "anew": 1, "more": 2}], [{"from": " 2026-11-10 ", "to": None}],
                  [{"from": 20261110}], [{}], [5], 5, "", [{"from": "2026-11-11", "to": "2026-11-12", "reason": 5.5}]):
        yield a_profile(one), [back(stop="2026-11-10", again=again), back(stop="2026-11-11", again=again), back(stop="", again=again), back(again=again)]
    last = [event(1, "Examplol 10 mg", detail={"type": "med", "instructions": "", "status": "Last on a visit's list 2026-10-01"})]
    yield a_profile(last), [back(again=times(("2026-09-30", ""))), back(again=times(("2026-10-01", ""))), {"do": "start", "key": "examplol", "day": "2026-10-02"}]
    for day in ("2026-09-30", "2026-10-01"):
        yield a_profile(last), [{"do": "start", "key": "examplol", "day": day}]
    mine = {"key": "examplol", "stop": "2026-11-10", "status": "Stopped", "again": times(("2026-11-05", "2026-11-12"))}
    yield a_profile(one, [mine]), [{"do": "listed", "key": "examplol", "was": "now", "fields": x} for x in (
        {"stop": "2026-11-10", "status": "Stopped", "dose": "As I take it"}, {"stop": "2026-11-11", "status": "Stopped"}, {"start": "", "dose": "x"},
        {"name": "Examplol 10 mg", "start": "2026-09-01", "dose": "One a day"})]
    yield a_profile(one), [{"do": "listed", "key": "examplol", "was": was, "fields": x} for was, x in (("", {"start": "", "dose": "x"}), ("now", {"start": ""}))]
    # what ends where it's stopped: the strengths it's taken in, and the time since the stop before
    planned = event(2, "Examplol 20 mg", "2026-10-01", end="2026-12-01")
    yield a_profile([*one, planned]), [{"do": "stop", "key": "examplol", "day": day} for day in ("2026-09-15", "2026-10-01")]
    says = lambda status, dose="One a day": {"type": "med", "instructions": dose, "status": status}   # noqa: E731
    stopped = lambda day, *days: {"key": "examplol", "stop": day, "status": "Stopped", **({"again": times(*days)} if days else {})}   # noqa: E731
    anew = [event(1, "Examplol 10 mg", "2026-11-16")]
    yield a_profile(anew, [stopped("2026-11-05", ("2026-10-01", "2026-11-15"))]), [{"do": "stop", "key": "examplol", "day": "2026-11-16", "ahead": False}, {"do": "undo"}]
    yield a_profile([event(1, "Examplol 10 mg", "2026-11-15", end="2026-11-16", detail=says("Active", "Two a day")), event(2, "Examplol", "2026-11-16"),
                     event(3, "Examplol", "2026-11-10", "rx")], [stopped("2026-11-15")]), [{"do": "stop", "key": "examplol", "day": "2026-11-20"}, {"do": "undo"}]
    mixed = {**own, "stop": "2026-11-17", "status": "Stopped", "again": times(("2026-09-01", "2026-11-05")), "start": "2026-11-10"}
    yield a_profile(one, [mixed]), [{"do": "stop", "key": own["key"], "day": "2026-11-16"}]
    # a start to come gives way to one before it, and a time over by the records' own end is given it
    mixed = {**own, "stop": "2026-11-05", "status": "Stopped", "again": times(("2026-11-10", "")), "start": "2026-11-10"}
    yield a_profile(one, [mixed]), [{"do": "start", "key": own["key"], "day": "2026-11-05"}]
    yield a_profile([event(1, "Examplol 20 mg", "2026-11-05", detail=says("Completed")), event(2, "Examplol", "2026-11-12", end="2026-11-10", detail=says("Stopped", "Two a day"))],
                    [{"key": "examplol", "again": times(("2026-11-12", "2026-11-17"))}]), [{"do": "start", "key": "examplol", "day": "2026-11-12"}]
    for ahead in (False, None, True):
        yield a_profile(one), [x for d in ("2026-11-15", "2026-11-16", "2026-11-17") for x in ({"do": "stop", "key": "examplol", "day": d, "ahead": ahead}, {"do": "undo"})]
    # started again, and over since by the records' own end
    ended = [event(1, "Examplol 10 mg", end="2026-09-20"), event(2, "Examplol 10 mg", "2026-11-05", end="2026-11-10")]
    for d in ("2026-11-10", "2026-11-12"):
        yield a_profile(ended, [{"key": "examplol", "again": times(("2026-11-05", ""))}]), [{"do": "start", "key": "examplol", "day": d}, {"do": "undo"}]
    # an entry of one's own: its stop's mark, and its times, where the stop is or isn't another
    marked = {"marked": {"day": "2026-11-10", "at": 1794600000}}
    for stop in ("2026-11-10", "2026-11-09", "2026-11-12", ""):
        again = {"again": times(("2026-11-05", "2026-11-12"))} if stop != "2026-11-09" else {}
        yield a_profile(one, [{**own, "stop": "2026-11-10", "status": "Stopped", **again, **marked}]), [{"do": "change", "id": 1, **start, "stop": stop, "was": "now"}]
    yield a_profile(one, [{"key": own["key"], "own": True}]), [{"do": "back", "key": own["key"], "was": {}}]
    yield a_profile(one), [{"do": "add", **start, "key": "own:" + "a" * n + end} for n in (7, 8, 32, 33) for end in ("", "\n")]
    yield a_profile(one), [{"do": "add", **start, "key": key} for key in ("", "own:AAAAAAAA", "examplol", "own:aaaaaaaag")]
    # two entries of one key, as a file brought in can leave: the first is changed
    yield a_profile(one, [{"key": "examplol", "dose": "a"}, {"key": "examplol", "dose": "b"}]), [{"do": "stop", "key": "examplol", "day": "2026-11-10"},
                                                                                          {"do": "hide", "key": "examplol", "hidden": True}]
    # a record's title, and those like it
    alike = [event(1, "Examplol 10 mg"), event(2, " EXAMPLOL 10 MG "), event(3, "Examplol 20 mg"), event(4, "Examplol 10 mg", imp=2),
             event(5, "Examplol 10 mg", kind="rx"), event(6, "Examplol 10 mg", "2026-09-03", _keys=["made"], folded=[1], keyDoc=True)]
    yield a_profile(alike), [{"do": "rename", "event": 1, "title": "Fictivam", "also": also} for also in ([3], [4], [5], [1, 2, 2, 6])] + [{"do": "separate", "id": 2}]
    # what one of them had moved before goes back with them all; what is another's own stays
    yield a_profile(two, med_doses=[dose("examplol"), dose("fictivam")]), [
        {"do": "rename", "event": 2, "title": "Placebrin"}, {"do": "rename", "event": 2, "title": "Examplol 10 mg"}, {"do": "rename", "event": 2, "title": "Omega-3"},
        {"do": "separate", "id": 3}]
    yield a_profile(two, med_doses=[dose("examplol"), dose("fictivam")]), [
        {"do": "rename", "event": 1, "title": "Fictivam 5 mg"}, {"do": "separate", "id": 1}, {"do": "rename", "event": 2, "title": "Examplol"}, {"do": "separate", "id": 2}]
    pair = [event(1, "Examplol 10 mg"), event(2, "Examplol 10 mg", "2026-09-02")]
    yield a_profile(pair, med_doses=[dose("examplol")]), [
        {"do": "rename", "event": 2, "title": "Omega-3"}, {"do": "separate", "id": 1}, {"do": "rename", "event": 2, "title": "Omega-3"},
        {"do": "rename", "event": 2, "title": "Examplol 10 mg"}, {"do": "rename", "event": 1, "title": "Fictivam", "also": [2]}, {"do": "separate", "id": 4}]
    yield a_profile([event(1, "Fictivam 5 mg"), event(2, "Examplol 10 mg", "2026-09-02")], med_doses=[dose("examplol"), dose("fictivam")]), [
        {"do": "rename", "event": 2, "title": "Fictivam 5 mg"}, {"do": "rename", "event": 1, "title": "Omega-3", "also": [2]}, {"do": "separate", "id": 2}]
    # records joined: each with another, one key, a lab's, and the files they hold
    yield a_profile([*two, event(3, "Omega-3"), event(4, "Examplol 10 mg")]), [{"do": "merge", "event": 1, "other": o} for o in (2, 3, 2, 4, 1)]
    yield a_profile([*one, event(2, "Made up", kind="labitem", detail={"type": "labitem", "rows": []}), event(3, "Made up", kind="lab", detail={"type": "labday", "ids": [2]})]), [
        {"do": "merge", "event": 1, "other": o} for o in (2, 3)]
    doc = lambda n: str(n) * 32   # noqa: E731
    holds = lambda n, url: event(n, f"Examplol {n} mg", f"2026-09-0{n}", detail={"type": "file", "url": url} if url else {"type": "file"})   # noqa: E731
    documents = [{"id": doc(n), "profile_id": 1, "path": f"/made/up/{n}.pdf", "ext": "pdf", "import_id": 1, "sha": sha, "rules_run": 0}
                 for n, sha in ((1, "a" * 64), (2, "a" * 64), (3, "b" * 64))]
    files = [holds(n, f"/api/profiles/1/documents/{doc(n)}") for n in (1, 2, 3)]
    files += [holds(4, None), holds(5, "made/up.pdf"), holds(6, "made/other.pdf"), event(7, "Omega-3", "2026-09-08")]
    yield a_profile(files, documents=documents), [{"do": "merge", "event": a, "other": b} for a, b in ((1, 2), (1, 3), (4, 3), (7, 1), (1, 7), (5, 6), (1, 4))]
    yield a_profile([holds(1, "made/up.pdf"), holds(2, "made/up.pdf")]), [{"do": "merge", "event": 1, "other": 2}]


# ---------------------------------------------------------------- what 0.4.2 makes of it

class Made:
    def __init__(self):
        s = self.s = server()
        s.crypto.keyring.hand_over([bytes(range(32, 64))])
        db = self.db = sqlite3.connect(":memory:", isolation_level=None, factory=s.dbm.Connection)
        db.row_factory = sqlite3.Row
        s.dbm.upgrade(db)
        db.execute("PRAGMA foreign_keys=OFF")
        import base64
        s.dbm.meta_set(db, "pepper", s.crypto.enc(base64.b64encode(bytes(range(32, 64))).decode()))
        s.atrest.load_pepper(db)
        db.execute("INSERT INTO users(id, username, pw_hash, created) VALUES (2, 'editor', 'made-up', 1794700000)")

    @contextlib.contextmanager
    def held(self, at, phone):
        """The clock, the random words, the edition, and the answers without the records, which take long to write"""
        s, self.at, self.n = self.s, at, 0
        import secrets
        zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()

        def counted(nbytes=None):
            self.n += 1
            return f"{self.n:0{2 * nbytes}x}"
        plain = lambda db, pid, reply, status=200: reply   # noqa: E731
        new = ((s.clock, "today", lambda: datetime.fromtimestamp(self.at, timezone.utc).date()), (s.dbm, "now", lambda: self.at),
               (s.clock, "shown", lambda t: t), (secrets, "token_hex", counted), (s.config, "PHONE", phone),
               (s.routes_meds, "_entry_reply", plain), (s.routes_edits, "with_records", plain))
        old = [(m, k, getattr(m, k)) for m, k, _ in new]
        for m, k, v in new:
            setattr(m, k, v)
        try:
            yield
        finally:
            for m, k, v in old:
                setattr(m, k, v)
            os.environ.pop("TZ")
            if zone is not None:
                os.environ["TZ"] = zone
            time.tzset()

    def put(self, rows):
        s, db = self.s, self.db
        s.records.forget()
        for t in ("profiles", "memberships", "activity", "doc_links", "documents", "settings", *rows, *TABLES):
            db.execute(f"DELETE FROM {t}")
        db.execute("DELETE FROM sqlite_sequence")
        db.execute("INSERT INTO profiles(id, name, created, records_rev) VALUES (1, 'Made up', 1794700000, 1)")
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES (2, 1, 'editor')")
        for table, all_of in rows.items():
            for row in all_of:
                row = {k: s.crypto.enc(v) if k == "path" else s.records._enc(v) if k in ("body", "detail", "meta") and v is not None else json.dumps(v) if table == "settings" and k == "value" else v
                       for k, v in row.items()}
                db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def tables(self):
        """{table: [[id, what it holds]]}: of what hangs on a medication, what it is kept by"""
        out = {}
        for t in TABLES:
            more = ", action, target_key, other_key" if t == "edits" else ""
            rows = self.db.execute(f"SELECT id, {'value' if t == 'edits' else 'body'} AS held{more} FROM {t} ORDER BY id").fetchall()
            opened = [(r, json.loads(self.s.crypto.dec(r["held"]))) for r in rows]
            key = lambda text: text and self.s.crypto.dec(text)   # noqa: E731
            out[t] = [[r["id"], r["action"], key(r["target_key"]), key(r["other_key"]), b] if t == "edits" else [r["id"], b if t == "med_entries" else b.get("med")] for r, b in opened]
        return out

    def step(self, x):
        s, db = self.s, self.db
        m, e = s.routes_meds, s.routes_edits
        who = {"id": 2, "username": "editor", "is_admin": 0}
        request = types.SimpleNamespace(client=types.SimpleNamespace(host="127.0.0.1"))
        x = dict(x)
        do, was = x.pop("do"), x.pop("was", None)

        def version(now):
            return now if was == "now" else "0" * 20 if was == "old" else was
        if do == "add":
            return m.add_own(1, m.MedFields(**x), request, who, db)
        if do == "change":
            eid = x.pop("id")
            row = db.execute("SELECT body, changed FROM med_entries WHERE id=?", (eid,)).fetchone()
            return m.change_own(1, eid, m.MedFields(**x, was=version(s.stale.rev(row) if row else "")), request, who, db)
        if do == "remove":
            return m.remove_own(1, x["id"], request, who, db)
        if do == "listed":
            given = x["fields"]
            if given == "as listed":
                given = s.medications.record_listed(db, 1, x["key"]) or {}
            rev = version(s.medications.change_rev(db, 1, x["key"]))
            return m.change_listed(1, m.MedFields(**given, key=x["key"], again=x.get("again"), was=rev), request, who, db)
        if do == "hide":
            return m.hide_listed(1, m.Hidden(**x), request, who, db)
        if do == "stop":
            self.last = (x["key"], m.stopped(1, m.Taking(**x), request, who, db))
            return self.last[1]
        if do == "start":
            self.last = (x["key"], m.started_again(1, m.Taking(**x), request, who, db))
            return self.last[1]
        if do == "back":
            return m.taking_back(1, m.TakingBack(key=x["key"], was=was), request, who, db)
        if do == "undo":
            key, had = self.last
            return m.taking_back(1, m.TakingBack(key=key, was=had.get("was") or {}), request, who, db)
        if do == "separate":
            return e.remove_edit(1, x["id"], request, who, db)
        return e.add_edit(1, e.NewEdit(event=x["event"], action=do, title=x.get("title"), other=x.get("other"), also=x.get("also") or None), request, who, db)

    def case(self, rows, steps, at=12 * 3600, phone=False):
        from fastapi import HTTPException
        at += int(TODAY.timestamp())
        given = {"at": at, "phone": phone, "rows": rows, "steps": steps}
        said, self.last = [], ("nothing", {})
        with self.held(at, phone):
            self.put(rows)
            before = self.tables()
            for x in steps:
                self.at += 60
                try:
                    answer = self.step(x)
                except HTTPException as error:
                    answer = [error.status_code, error.detail]
                now = self.tables()
                line = self.db.execute("SELECT COUNT(*), MAX(id) FROM activity").fetchone()
                detail = self.db.execute("SELECT detail FROM activity WHERE id=?", (line[1],)).fetchone()
                rev = self.db.execute("SELECT records_rev FROM profiles").fetchone()[0]
                changed = {t: v for t, v in now.items() if json.dumps(v) != json.dumps(before[t])}
                said.append([answer, changed, line[0], detail and json.loads(self.s.crypto.dec(detail[0])), rev])
                before = now
        return json.dumps([given, said], separators=(",", ":"))


def drawn(made, seed, cases, steps=6):
    """Every other about one medication alone, every fifth a phone's, which has the records' corrections elsewhere"""
    r = random.Random(seed)
    for n in range(cases):
        phone, at = n % 5 == 4, r.choice((3 * 3600, 12 * 3600, 23 * 3600 + 1800))
        if n % 2:
            yield made.case(*one_closely(r, steps), at, phone)
        else:
            rows, names, keys = rows_of(made.s, r)
            yield made.case(rows, [drawn_step(r, names, keys, rows, phone) for _ in range(steps)], at, phone)


def lines():
    made = Made()
    for rows, steps in by_hand():
        yield made.case(rows, steps)
    yield from drawn(made, 1161, 110)
