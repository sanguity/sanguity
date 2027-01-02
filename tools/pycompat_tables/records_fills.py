"""records_fills: what 0.4.2's supply.py counts of made-up fills, schedules and doses. A line is a name, its arguments
as a JSON list, then JSON.

  merge     [today, fills]; supply.merge_fills of supply.kept_fills
  estimate  [today, phone, the server's zone, events, details, entry rows, lines, dose rows, phone doses' summary, own,
            lead]; [supply.estimate's counts, each one's remind_day]
  counted   the same, of a medication written down"""
import random
from datetime import date, timedelta

from pycompat_tables import _meds, _schedules
from pycompat_tables.records_entries import Db, opened

CRATE = "records"
UNICODE = "15.0.0"

TODAY = "2026-11-15"
FILL_DAYS = ["0001-01-01", "2025-01-10", "2025-10-01", "2026-08-01", "2026-09-01", "2026-10-01", "2026-10-03",
             "2026-10-04", "2026-10-05", "2026-10-20", "2026-11-01", "2026-11-14", "2026-11-15", "2026-11-16",
             "2026-02-30", "soon"]
SUPPLY = [None, 30, 30, 30, 90, 7.9, 0, 0.5, -3, 9999, "30", " 45 ", "12345", "²", True, float("inf"), 10 ** 30]
QUANTITY = [None, "30 TAB", "60 TAB", "60 tablets", "90 CAP", "100 ml", "60", "", "0 TAB", "5 puffs"]


def fill(r, fid):
    return {"t": r.choice(FILL_DAYS), "id": fid, "title": " ".join(x for x in ("Examplol", r.choice(_meds.STRENGTHS)) if x),
            "pharmacy": r.choice([None, "Made-up Pharmacy", "Sample Drug", ""]), "supply": r.choice(SUPPLY),
            "quantity": r.choice(QUANTITY), "void": r.choice([None, None, None, None, "denied", "replaced"])}


def own(r, med):
    out = {"med": med, "name": med}
    if r.random() < .25:
        out["usual_days"] = r.choice([None, 30, 7, 400, "30"])
    if r.random() < .25:
        out["usual_qty"] = r.choice([None, {"amount": 60, "unit": "tablets"}, {"amount": 10, "unit": ""}])
    if r.random() < .35:
        out["counts"] = [{"day": r.choice(FILL_DAYS + _schedules.DAYS), "amount": r.choice([0, 5, 30, 200]),
                          "unit": r.choice(["tablet", "tablets", "ml"])} for _ in range(r.choice([1, 1, 2, 3]))]
    if r.random() < .3:
        out["lead"] = r.choice([None, 1, 30, 60, 0, True])
    out["remind"] = r.random() < .6
    if r.random() < .06:
        out["off"] = True
    return out


def counted(supply, medications, med_log, args):
    today, phone, zone, events, details, rows, lines, logged, watch, owns, lead = args
    day = date.fromisoformat(today)
    with _meds.told(today, phone), _schedules.clock_in(zone):
        meds = medications.history({"events": events, "details": details})
        with opened():
            meds = medications.with_entries(meds, medications.listing(Db(rows), 1))[0]
            typed = med_log.listing(Db(logged), 1)
        got = supply.estimate(None, 1, day, meds=meds, phone_doses=med_log.phone_doses(watch, None),
                              own={o["med"]: o for o in owns}, lead=lead,
                              data={"reminders": lines, "doses": typed}).values()
        due = [supply.remind_day(e, day) for e in got]
        return [list(got), [d and d.isoformat() for d in due]]


def med(rid, t, title, kind="med", **detail):
    return {"id": rid, "k": kind, "t": t, "title": title}, detail


def written():
    """Medications written down: records as (event, detail), and what else estimate is given"""
    base = med(1, "2026-01-01", "Examplol 5 mg")

    def rx(rid, t, days, **detail):
        return med(rid, t, "Examplol 5 mg", "rx", daysSupply=days, **detail)
    daily = [{"id": 1, "med": "examplol", "name": "Examplol", "times": ["08:00"], "days": _schedules.WEEK,
              "amounts": [{"amount": 1, "unit": "tablet"}], "from": "2026-01-01", "until": None, "on": True}]
    remind = [{"med": "examplol", "remind": True, "lead": 60}]
    yield [base, rx(2, "2026-11-16", 30)], "2026-11-16", [], []
    yield [base, rx(2, "2026-10-20", 30), rx(3, "2026-11-15", 30)], TODAY, [], []
    yield [base, rx(2, "2026-10-01", 30), rx(3, "2026-10-04", 30)], TODAY, [], []
    yield [base, rx(2, "2026-10-01", 30), rx(3, "2026-10-05", 30)], TODAY, [], []
    for days in (7.9, 9999, 0):
        yield [base, rx(2, "2026-11-01", days)], TODAY, [], []
    yield [base, rx(2, "0001-01-01", 30, quantity="30 TAB"), rx(3, "2026-11-01", 30)], TODAY, [], []
    yield [base, rx(2, "0001-01-01", 30, quantity="30 TAB")], TODAY, daily, remind
    # New York's clocks go back during the count, and forward
    yield [base, rx(2, "2026-10-25", 30, quantity="30 TAB")], "2026-11-01", daily, remind
    yield [base, rx(2, "2026-03-01", 30, quantity="30 TAB")], "2026-03-08", daily, remind
    # runs out today, tomorrow; more than 800 days of walking
    yield [base, rx(2, "2026-11-01", None, quantity="14 TAB")], TODAY, daily, remind
    yield [base, rx(2, "2026-11-01", None, quantity="15 TAB")], TODAY, daily, remind
    for counted_on in ("2024-09-05", "2024-09-06"):
        yield [base], TODAY, daily, [{"med": "examplol", "counts": [{"day": counted_on, "amount": 900, "unit": "tablet"}]}]


def stopped():
    """A strength that stopped while an earlier one is active still, with fills of each and a schedule"""
    def listing(rid, t, mg, **detail):
        return med(rid, t, f"Examplol {mg} mg", **detail)

    def rx(rid, t, mg):
        return med(rid, t, f"Examplol {mg} mg", "rx", daysSupply=30, quantity="30 TAB")
    base = [listing(1, "2026-01-01", 5, status="Active")]
    line = {"id": 1, "med": "examplol", "name": "Examplol", "times": ["08:00"], "days": _schedules.WEEK,
            "amounts": [{"amount": 1, "unit": "tablet"}], "from": "2026-01-01", "until": None, "on": True}
    answered = {"latest": "2026-11-14", "taken": [{"strength": "10mg", "stopped": None, "end": None}]}
    known = {"latest": "2026-03-01", "taken": [{"strength": "10mg", "stopped": None, "end": "2026-09-01"}]}
    ten = listing(2, "2026-03-01", 10, status="Stopped", end="2026-09-01")
    undated = listing(2, "2026-03-01", 10, status="Stopped")
    for later in (ten, undated):
        for mg, filled in ((10, "2026-08-15"), (10, "2026-10-01"), (10, "2026-11-01"), (5, "2026-08-15"), (20, "2026-08-15")):
            for held in ({}, {"answered": answered}, {"answered": known}):
                yield base + [later, rx(3, filled, mg)], [{**line, **held}]
    # filled on the day it stopped, and stopped today
    yield base + [undated, rx(3, "2026-03-01", 10)], [line]
    yield base + [listing(2, "2026-11-15", 10, status="Stopped"), rx(3, "2026-11-01", 10)], [line]


def edges():
    """Medications on the edge of a rule, each as written()'s, with its entry rows and doses"""
    base = med(1, "2025-01-01", "Examplol 5 mg")

    def rx(rid, t, days, **detail):
        return med(rid, t, "Examplol 5 mg", "rx", daysSupply=days, **detail)

    def line(**more):
        return {"id": 1, "med": "examplol", "name": "Examplol", "times": ["08:00"], "days": _schedules.WEEK,
                "amounts": [{"amount": 1, "unit": "tablet"}], "from": "2025-01-01", "until": None, "on": True, **more}

    def noted(day, amount):
        return [{"med": "examplol", "remind": True, "counts": [{"day": day, "amount": amount, "unit": "tablet"}]}]

    def taken(t, amount=None, slot=None):
        body = {"med": "examplol", "t": t, "status": "taken", "slot": slot, "amount": amount, "unit": "tablet"}
        return {"id": 1, "body": body, "created_by": 1, "created_name": "sample", "created": 1767225600,
                "changed_name": None, "changed": None}
    latest = date(2026, 11, 1)
    # a fill 400 days before the latest is counted, 401 not
    for before in (400, 401):
        days = (latest - timedelta(days=before)).isoformat()
        yield [base, rx(2, days, 400), rx(3, "2026-01-05", 400), rx(4, latest.isoformat(), 400)], [], [], [], []
    # a count on the day of the latest fill; one whose end is the later
    for amount in (10, 300):
        yield [base, rx(2, "2026-11-01", 30, quantity="30 TAB")], [line()], noted("2026-11-01", amount), [], []
    yield [base, rx(2, "2026-11-01", None)], [line()], noted("2026-11-01", 30), [], []
    # a line that ended on the day of the fill
    yield [base, rx(2, "2026-11-01", 30)], [line(until="2026-11-01")], [], [], []
    # more than the schedule's logged today, and what is left no longer covers it
    yield [base, rx(2, "2026-11-01", None, quantity="20 TAB")], [line()], [], [taken("2026-11-15T09:00", 30)], []
    # a dose taken with no amount, of a line as needed and of a timed one that has a usual amount
    for asneeded in (True, False):
        usual = line(id=2, times=[] if asneeded else ["20:00"], amounts=[] if asneeded else [{"amount": 1, "unit": "tablet"}],
                     asneeded=asneeded, dose={"amount": 4, "unit": "tablet"})
        yield [base, rx(2, "2026-11-01", None, quantity="60 TAB")], [line(), usual], [], [taken("2026-11-10T12:00")], []
    # ran out, then filled again
    yield [base, rx(2, "2026-10-01", None, quantity="5 TAB"), rx(3, "2026-11-10", None, quantity="30 TAB")], [line()], [], [], []
    # two of one key: the person's own under the records' key
    own = {"id": 9, "body": {"key": "examplol", "own": True, "name": "Examplol", "start": "2026-01-01"}, "created_by": 1,
           "created_name": "sample", "created": 1767225600, "changed_name": None, "changed": None}
    yield [base, rx(2, "2026-11-01", 30)], [], [], [], [own]
    # ended 30 days ago, and 31
    for filled in ("2026-09-16", "2026-09-15"):
        yield [base, rx(2, filled, 30)], [], [], [], []
    # a fill 400 days before the latest is in the chain of quantities, 401 not
    for before in (400, 401):
        days = (latest - timedelta(days=before)).isoformat()
        yield [base, rx(2, days, None, quantity="500 TAB"), rx(3, latest.isoformat(), None, quantity="30 TAB")], [line()], [], [], []
    # a count of a week's date isn't one
    yield [base, rx(2, "2026-11-01", None, quantity="30 TAB")], [line()], noted("2026-W45-1", 500), [], []
    # a usual amount in another unit; a scheduled amount of 0, and one that is no number beside one that is
    yield ([base, rx(2, "2026-11-01", None, quantity="60 TAB")], [line(id=2, times=[], amounts=[], asneeded=True,
                                                                    dose={"amount": 4, "unit": "ml"}), line()], [],
           [taken("2026-11-10T12:00")], [])
    for amount in (0, None, True):
        two = line(times=["08:00", "20:00"], amounts=[{"amount": 1, "unit": "tablet"}, {"amount": amount, "unit": "tablet"}])
        yield [base, rx(2, "2026-11-01", None, quantity="60 TAB")], [two], [], [], []
    # a usual days' supply past any number of days
    yield [base, rx(2, "2026-11-01", None)], [], [{"med": "examplol", "usual_days": 10 ** 400}], [], []
    # the phone's dose is of the medicine taken on its day
    mine = {"id": 9, "body": {"key": "own:0000000000000009", "own": True, "name": "Examplol", "start": "2026-11-10"},
            "created_by": 1, "created_name": "sample", "created": 1767225600, "changed_name": None, "changed": None}
    its = line(med="own:0000000000000009", **{"from": "2026-11-10"})
    counted_ = [{"med": "own:0000000000000009", "counts": [{"day": "2026-11-01", "amount": 30, "unit": "tablet"}]}]
    gone = med(1, "2026-01-01", "Examplol 5 mg", status="Stopped", end="2026-11-05")
    yield [gone], [its], counted_, [], [mine], {"med_doses": [["2026-11-03T08:00:00", "Examplol", "taken", 5, "tablet"]]}


def lines():
    medications, med_log, _, _ = _meds.server()
    from server import supply
    r = random.Random(1702)
    for i in range(200):
        today = r.choice([TODAY, TODAY, "2026-11-01", "2026-03-08"])
        fills = [fill(r, fid) for fid in r.sample(range(1, 40), r.choice([1, 2, 3, 4, 6, 10]))]
        with _meds.told(today, False):
            said = supply.merge_fills(supply.kept_fills({"fills": fills}, date.fromisoformat(today)))
        yield _meds.line("merge", [today, fills], said)
    for i, (pairs, today, its, owns) in enumerate(written()):
        events = [e for e, _ in pairs]
        details = {str(e["id"]): d for e, d in pairs}
        args = [today, False, "America/New_York", events, details, [], its, [], {}, owns, 7]
        yield _meds.line("counted", args, counted(supply, medications, med_log, args))
    for pairs, its, owns, logged, rows, *watch in edges():
        events = [e for e, _ in pairs]
        details = {str(e["id"]): d for e, d in pairs}
        args = [TODAY, False, "UTC", events, details, rows, its, logged, watch[0] if watch else {}, owns, 7]
        yield _meds.line("counted", args, counted(supply, medications, med_log, args))
    for pairs, its in stopped():
        events = [e for e, _ in pairs]
        details = {str(e["id"]): d for e, d in pairs}
        args = [TODAY, False, "UTC", events, details, [], its, [], {}, [{"med": "examplol", "remind": True}], 7]
        yield _meds.line("counted", args, counted(supply, medications, med_log, args))
    for i in range(200):
        today = r.choice([TODAY, TODAY, TODAY, "2026-11-01", "2026-03-08", "2026-06-15"])
        phone = i % 7 == 0
        events, details, rows, meds = _schedules.profile(r, today, phone)
        # pharmacy fills of the medicines listed
        for m in meds:
            if not m["spans"]:
                continue
            day = date.fromisoformat(today)
            for _ in range(r.choice([0, 1, 1, 2, 3])):
                eid = 300 + len(events)
                day -= timedelta(days=r.choice([0, 1, 3, 4, 10, 28, 30, 31]))
                e, d = med(eid, r.choice([day.isoformat()] * 4 + FILL_DAYS), r.choice(m["spans"])["title"], "rx")
                for key, value in (("daysSupply", r.choice([30, 30, 30, 90, 7.9, None, "30"])),
                                   ("quantity", r.choice(["30 TAB", "60 TAB", "90 tablets", "14 TAB", "100 ml", None]))):
                    if value is not None:
                        d[key] = value
                events.append(e)
                details[str(eid)] = d
        with _meds.told(today, phone):
            meds = medications.history({"events": events, "details": details})
            with opened():
                meds = medications.with_entries(meds, medications.listing(Db(rows), 1))[0]
        # more often than not a schedule that gives an amount on every day, in the fills' unit
        its = _schedules.lines(r, meds)
        if r.random() < .6:
            for x in its:
                x["amounts"] = [{"amount": r.choice([1, 2, 0.5]), "unit": "tablets"} for _ in x["times"]]
        logged = _schedules.doses(r, meds, r.choice([0, 3, 8, 20]))
        watch = {"med_doses": _schedules.sent(r, meds, r.choice([0, 0, 4, 10]))}
        owns = [own(r, m["key"]) for m in meds if r.random() < .7]
        args = [today, phone, r.choice(_schedules.ZONES), events, details, rows, its, logged, watch, owns,
                r.choice([7, 7, 1, 30])]
        yield _meds.line("estimate", args, counted(supply, medications, med_log, args))
