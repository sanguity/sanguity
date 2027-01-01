"""records_entries: what 0.4.2's medications.py makes of the person's own medications and changes over made-up records, what
it reads of them, and med_log.py's list of doses. A line is a name, its arguments as a JSON list, then JSON. rows are
med_entries (or med_doses) rows, their bodies opened; a row's version is "r" and its number.

  case    [number]; [today, phone, events, details, rows]
  list    [number]; [medications, those hidden], or "refused" where 0.4.2 fails
  reads   [number, day, title, since]; for each medication what is read of it (reads())
  as_on   [number, day, zone]; medications.as_on
  doses   [phone, rows]; med_log.listing
  bare    [name]; medications.bare_name
  hidden  [hidden entries, names]; which of the names medications.hidden_test says"""
import contextlib, json, random
from zoneinfo import ZoneInfo

from pycompat_tables import _meds
from pycompat_tables.records_spans import records

CRATE = "records"
UNICODE = "15.0.0"

TODAY = "2026-11-15"
DAYS = ["2025-06-01", "2026-01-10", "2026-03-01", "2026-03-02", "2026-04-01", "2026-06-15", "2026-10-01", "2026-11-14",
        "2026-11-15", "2026-11-16", "2026-12-20", "2027-02-01"]
STAMPS = [1767225600, 1773000000, 1781524800, 1794528000, 1794700800, 1794715200, 1794744000, 1795000000]
ZONES = ["UTC", "America/New_York", "Pacific/Auckland"]


class Rows(list):
    def fetchall(self):
        return self


class Db:
    """The rows of one table, whatever is asked"""
    def __init__(self, rows):
        self.rows = Rows({**r, "body": json.dumps(r["body"])} for r in rows)

    def execute(self, sql, args=()):
        return self.rows


@contextlib.contextmanager
def opened():
    """The server reading bodies that aren't sealed, and naming a row's version by its number"""
    _meds.server()
    from server import crypto, stale
    was = crypto.dec, stale.rev
    crypto.dec, stale.rev = (lambda s: s), (lambda row, more=(): f"r{row['id']}")
    try:
        yield
    finally:
        crypto.dec, stale.rev = was


def row(rid, body, **more):
    return {"id": rid, "body": body, "created_by": more.get("by_id", 1), "created_name": "sample",
            "created": more.get("created", STAMPS[0]), "changed_name": more.get("changed_name"),
            "changed": more.get("changed")}


def again(r):
    days = sorted(r.sample(DAYS, r.choice([1, 2, 2, 4, 6])))
    out = [{"from": a, "to": b, "reason": r.choice(["", "Made-up reason"])} for a, b in zip(days[::2], days[1::2])]
    if r.random() < .5 or not out:
        out.append({"from": days[-1], "to": "", "reason": ""})
    if r.random() < .3:
        out[-1]["anew"] = True
    if r.random() < .15:
        # as 0.3.7 could keep them, overlapping
        out = [{"from": a, "to": r.choice(["", b]), "reason": "r"} for a, b in (sorted(r.sample(DAYS, 2)) for _ in range(3))]
    return out


def entry(r, rid, key, own):
    body = {"key": key, "own": own}
    wanted = {"name": ["Examplol", "Mine", "Renamed 5 mg"], "strength": ["1 mg", "10 mg", "0.5 mg", ""],
              "dose": ["", "Half a tablet", "Take 1 tablet daily"], "route": ["", "by mouth"], "start": DAYS,
              "stop": DAYS + [""], "status": ["", "Stopped", "On hold", "Completed", "Active", "Paused"],
              "prescriber": ["", "Dr. Made Up"], "note": ["", "A made-up note"], "reason": ["", "Made-up reason"]}
    for field, values in wanted.items():
        if r.random() < (.9 if own and field in ("name", "start") else .22):
            body[field] = r.choice(values)
    if r.random() < .25:
        body["again"] = again(r)
    if not own and r.random() < .1:
        body["hidden"] = True
    if r.random() < .2:
        body["marked"] = {"day": r.choice(DAYS), "at": r.choice(STAMPS), **({"ahead": True} if r.random() < .3 else {})}
    changed = r.choice([None, None, *STAMPS])
    return row(rid, body, created=r.choice(STAMPS), changed=changed, changed_name="sample" if changed else None)


def entries(r, meds):
    rows, rid = [], 1
    for m in meds:
        if r.random() < .6:
            rows.append(entry(r, rid, m["key"], False))
            rid += 1
    for i in range(r.choice([0, 0, 0, 1, 1, 2])):
        rows.append(entry(r, rid, f"own:{rid:016x}", True))
        rid += 1
    if r.random() < .05:
        rows.append(entry(r, rid, "a medicine the records haven't", False))
    return rows


# bodies 0.4.2 can't read
BROKEN = [
    lambda key: [1], lambda key: "text", lambda key: {"key": key, "name": 5},
    lambda key: {"key": key, "status": ["Stopped"]}, lambda key: {"key": key, "again": [{"to": "2026-03-01"}]},
    lambda key: {"key": key, "again": ["2026-03-01"]}, lambda key: {"key": "own:00000000", "own": True, "name": ["x"]},
    lambda key: {"key": key, "stop": 20260301},
]


def med(rid, t, title, kind="med", **detail):
    return {"id": rid, "k": kind, "t": t, "title": title}, detail


# profiles written down: records as (event, detail), the entry rows' bodies, and the day asked about
WRITTEN = [
    # one source gives two sets of directions and no strength, another the same day a strength: listed apart
    ([med(1, "2026-01-01", "Examplol", instructions="one daily", src="a"),
      med(2, "2026-01-01", "Examplol", instructions="two daily", src="a"),
      med(3, "2026-01-01", "Examplol 5 mg", instructions="three daily", src="b")], [], "2026-06-15"),
    ([med(1, "2026-01-01", "Examplol 5 mg", instructions="two daily", src="a"),
      med(2, "2026-01-01", "Examplol 5 mg", instructions="three daily", src="a"),
      med(3, "2026-01-01", "Examplol 5 mg", instructions="one daily", src="a"),
      med(4, "2026-01-01", "Examplol", instructions="two daily", src="b")], [], "2026-06-15"),
    # put on hold with a day to come, while another strength has its end planned before that day
    ([med(1, "2026-10-01", "Examplol 5 mg", end="2026-12-01"), med(2, "2026-11-01", "Examplol 10 mg")],
     [{"key": "examplol", "stop": "2026-12-20", "status": "On hold"}], "2026-11-14"),
    # on hold with a day to come, asked about a day before today
    ([med(1, "2026-01-01", "Examplol 5 mg")],
     [{"key": "examplol", "stop": "2026-12-20", "status": "On hold"}], "2026-11-14"),
    # left off a list, with a visit from the same source between then and the day asked about
    ([med(1, "2026-01-01", "Examplol 5 mg", status="Last on a visit's list 2026-01-01", src="a"),
      med(2, "2026-03-01", "Made-up visit", "visit", src="a")], [], "2026-02-01"),
    # another strength stopped on a day after the one asked about
    ([med(1, "2026-01-01", "Examplol 5 mg", status="Active"),
      med(2, "2026-03-01", "Examplol 10 mg", status="Stopped", end="2026-10-01")], [], "2026-06-15"),
]


def at_the_edges():
    """Profiles on the edge of a rule, each as WRITTEN's with what else it says"""
    def change(**fields):
        return {"key": "examplol", **fields}

    def five(rid, t, **detail):
        return med(rid, t, "Examplol 5 mg", **detail)

    def ten(rid, t, **detail):
        return med(rid, t, "Examplol 10 mg", **detail)
    # listed by one source in two sets of directions and by another in a third, beside `others` more strengths
    def joined(others):
        a = len(others) + 1
        return others + [five(a, "2026-01-01", instructions="one daily", src="a"),
                         five(a + 1, "2026-01-01", instructions="two daily", src="a"),
                         five(a + 2, "2026-01-01", instructions="three daily", src="b")]

    def strengths(n, first=1, **detail):
        return [med(first + k, "2026-01-01", f"Examplol {100 + k} mg", **detail) for k in range(n)]
    stopped = [med(2 + k, "2026-02-01", f"Examplol {100 + k} mg", status="Stopped", end="2026-03-01") for k in range(51)]
    return [
        # a change saved at 03:00 UTC, asked about the day before: that day still in New York, the next in UTC
        ([five(1, "2026-01-01"), ten(2, "2026-08-01")], [change(dose="As I take it")], "2026-06-15",
         {"created": 1781578800, "zones": ["America/New_York", "UTC"]}),
        # started anew on the day a listing both starts and ends
        ([five(1, "2026-03-01", end="2026-03-01")],
         [change(again=[{"from": "2026-03-01", "to": "", "reason": "", "anew": True}])], "2026-06-15", {}),
        # stopped on the day another strength's end is planned for
        ([five(1, "2026-01-01", end="2026-06-01"), ten(2, "2026-03-01")],
         [change(stop="2026-06-01", reason="Made-up reason")], "2026-06-15", {}),
        # put on hold while another strength's end is planned for today
        ([five(1, "2026-10-01", end="2026-11-15"), ten(2, "2026-11-01")],
         [change(stop="2026-12-20", status="On hold")], "2026-11-14", {}),
        # the later strength stopped on the day the one it is known by ends
        ([five(1, "2026-01-01", end="2026-10-01"), ten(2, "2026-03-01", status="Stopped", end="2026-10-01")], [],
         "2026-06-15", {}),
        # asked whether it stopped since the very day it did
        ([five(1, "2026-01-01", end="2026-06-01")], [], "2026-06-15", {"since": "2026-06-01"}),
        # 40 and 41 spans current at once, where the listings of one strength are put together or not
        (joined(strengths(37)), [], "2026-06-15", {}),
        (joined(strengths(38)), [], "2026-06-15", {}),
        # more listings current than a schedule line keeps
        (strengths(21), [], "2026-06-15", {}),
        # more stops than are kept beside the one it is known by
        ([five(1, "2026-01-01", end="2027-06-01")] + stopped, [], "2026-06-15", {}),
        # two listings of one strength left off a list on the day that strength ended
        ([five(1, "2025-12-01", end="2026-02-01"),
          five(2, "2026-01-01", status="Last on a visit's list 2026-02-01", instructions="one daily"),
          five(3, "2026-01-01", status="Last on a visit's list 2026-02-01", instructions="two daily")], [], "2026-06-15",
         {}),
    ]


def reads(medications, m, day, title, since):
    spans = m["spans"]
    listed = [s for s in spans if medications.till(s)]
    return {
        "current": medications.current(m, day),
        "periods": medications.periods(m),
        "gaps": medications.gaps(m),
        "restarts": medications.restarts(m),
        "lead": medications.lead(spans)["title"] if spans else None,
        "beside": [spans.index(s) for s in medications.beside(spans)],
        "unsure": medications.unsure(m, listed, day),
        "newest": [spans.index(s) for s in medications.newest_first(listed, spans)],
        "directions": medications.each_directions(spans, day) if spans else [],
        "said": medications.directions(spans, day) if spans else "",
        "typed": medications.typed_strength(m),
        "taken": medications.as_known(m, day),
        "stopped_since": medications.stopped_since(m, title, since, day),
        "strength_current": medications.strength_current(m, title, day),
        "ids": medications.ids_of(m),
    }


def dose(r, rid):
    body = {"med": r.choice(["examplol", "own:abc", None]), "name": r.choice(["Examplol", "", None]),
            "t": r.choice(["2026-11-14T08:00", "2026-11-14T08:00", "2026-03-08T02:30", "2025-12-31T23:59", None]),
            "status": r.choice(["taken", "late", "skipped"]), "note": r.choice(["", "A note", None]),
            "slot": r.choice([None, "08:00"]), "amount": r.choice([None, 1.0, 2, 0.5]),
            "unit": r.choice(["", "tablets", None]), "asneeded": r.choice([True, False, None]),
            "tz": r.choice(["", "America/New_York", None])}
    body = {k: v for k, v in body.items() if r.random() < .85}
    changed = r.choice([None, STAMPS[1]])
    return row(rid, body, by_id=r.choice([1, None]), changed=changed, changed_name="sample" if changed else None)


def cases():
    """(today, phone, events, details, rows) of each made-up profile"""
    medications = _meds.server()[0]
    r = random.Random(1202)
    for i in range(260):
        events, details = records(r, r.choice([0, 1, 2, 3, 3, 4, 5, 7]))
        today = r.choice([TODAY, TODAY, TODAY, "2026-06-15", "2026-03-02"])
        with _meds.told(today, i % 7 == 0):
            meds = medications.history({"events": events, "details": details})
        yield r, i, (today, i % 7 == 0, events, details, entries(r, meds))


def lines():
    medications, med_log, _, _ = _meds.server()

    def listed(events, details, rows):
        meds = medications.history({"events": events, "details": details})
        with opened():
            return medications.with_entries(meds, medications.listing(Db(rows), 1))
    for r, i, (today, phone, events, details, rows) in cases():
        case = [today, phone, events, details, rows]
        with _meds.told(today, phone):
            meds, hidden = listed(events, details, rows)
            yield _meds.line("case", [i], case)
            yield _meds.line("list", [i], [meds, hidden])
            day, title, since = r.choice(DAYS), "Examplol " + r.choice(_meds.STRENGTHS), r.choice(DAYS)
            if meds and r.random() < .8:
                spans = meds[0]["spans"]
                title = r.choice(spans)["title"] if spans else title
            yield _meds.line("reads", [i, day, title, since], [reads(medications, m, day, title, since) for m in meds])
            for _ in range(2):
                day, zone = r.choice(DAYS), r.choice(ZONES)
                data = {"events": events, "details": details, "medications": meds}
                then = medications.as_on(json.loads(json.dumps(data)), day, ZoneInfo(zone))
                yield _meds.line("as_on", [i, day, zone], then)
    record = {"id": 1, "k": "med", "t": "2026-01-01", "title": "Examplol 5 mg"}
    for i, broken in enumerate(BROKEN, 1000):
        case = [TODAY, False, [record], {}, [row(1, broken("examplol"))]]
        with _meds.told(TODAY, False):
            try:
                said = listed([record], {}, case[4])
            except (AttributeError, TypeError, KeyError):
                said = "refused"
        yield _meds.line("case", [i], case)
        yield _meds.line("list", [i], said)
    written = [(pairs, bodies, day, {}) for pairs, bodies, day in WRITTEN] + at_the_edges()
    for i, (pairs, bodies, day, more) in enumerate(written, 2000):
        events = [e for e, _ in pairs]
        details = {str(e["id"]): d for e, d in pairs}
        rows = [row(rid, body, created=more.get("created", STAMPS[0])) for rid, body in enumerate(bodies, 1)]
        with _meds.told(TODAY, False):
            meds, hidden = listed(events, details, rows)
            yield _meds.line("case", [i], [TODAY, False, events, details, rows])
            yield _meds.line("list", [i], [meds, hidden])
            title, since = "Examplol 5 mg", more.get("since", "2026-01-10")
            yield _meds.line("reads", [i, day, title, since], [reads(medications, m, day, title, since) for m in meds])
            data = {"events": events, "details": details, "medications": meds}
            for zone in more.get("zones", ["UTC"]):
                yield _meds.line("as_on", [i, day, zone],
                                 medications.as_on(json.loads(json.dumps(data)), day, ZoneInfo(zone)))
    r = random.Random(1203)
    for i in range(60):
        rows = [dose(r, rid) for rid in sorted(r.sample(range(1, 40), r.choice([1, 3, 6, 9])))]
        with opened(), _meds.told(TODAY, i % 3 == 0):
            yield _meds.line("doses", [i % 3 == 0, rows], med_log.listing(Db(rows), 1))
    names = [_meds.title(r) for _ in range(200)] + ["", " ", "tablet", "(only) 5 mg", "Amlodipine-Benazepril 5-20 mg",
                                                    "VITAMIN B-12 100 MCG", "  Spaced   Name  tab ", "Co-trimoxazole 800 mg"]
    for name in names:
        yield _meds.line("bare", [name], medications.bare_name(name))
    for _ in range(40):
        hidden = [r.choice([{"key": "examplol", "name": "Examplol"}, {"key": "own:1", "name": r.choice(names)},
                            {"key": "", "name": ""}]) for _ in range(r.choice([0, 1, 2]))]
        test = medications.hidden_test({"hiddenMeds": hidden})
        asked = [r.choice(names) for _ in range(8)]
        yield _meds.line("hidden", [hidden, asked], [test(n) for n in asked])
