"""records_spans: what 0.4.2's medications.py lays out of made-up records. A line is a name, its arguments as a JSON list,
then JSON.

  status   [status]; [says_over as a server, as the phone]
  history  [today, phone, events, details]; medications.history of them"""
import random

from pycompat_tables import _meds

CRATE = "records"
UNICODE = "15.0.0"

TODAY = "2026-11-15"
DAYS = ["2025-06-01", "2026-01-10", "2026-03-01", "2026-03-02", "2026-03-02", "2026-06-15", "2026-10-01", "2026-11-14",
        "2026-11-15", "2026-11-16", "2027-02-01"]
ENDS = [None, None, None, None, "2026-03-02", "2026-06-15", "2026-11-14", "2026-11-15", "2026-11-16", "2027-02-01",
        "2025-01-01", "0001-01-01", "9999-12-31", "2026-04-01T10:00:00", "soon", ""]
SOURCES = [None, "Maple Grove Clinic", "Northfield Lab", "Made-up Pharmacy"]
PHONE_STATUSES = ["on hold", "No longer taking", "Active, never stopped", "past due", "Done", "expired", "Terminated",
                  "until finished", "currently not taking", "superseded"]


def listing(r, eid, names):
    """One made-up record: (event, detail)"""
    name, strength = r.choice(names)
    t = r.choice(DAYS) + r.choice(["", "T08:00:00", "T12:00:00-05:00"])
    e = {"id": eid, "k": "med", "t": t, "title": " ".join(x for x in (name, strength if r.random() < .8 else r.choice(_meds.STRENGTHS)) if x)}
    d = {}
    if r.random() < .9:
        e["imp"] = r.choice([1, 1, 2, 3])
    for key, values in (("instructions", _meds.DOSES), ("status", _meds.STATUSES), ("src", SOURCES),
                        ("prescriber", [None, "Dr. Made Up", "Dr. Sample"]), ("rxnorm", [None, "111", "222"])):
        if r.random() < .75 and (v := r.choice(values)) is not None:
            d[key] = v
    if (end := r.choice(ENDS)) is not None:
        where = r.choice(["end", "end", "stop", "event"])
        (e if where == "event" else d)["end" if where != "stop" else "stop"] = end
    if r.random() < .03:
        e["hidden"] = r.choice([1, 0, True])
    if r.random() < .22:
        e["k"] = "rx"
        d.pop("status", None)
        supply = r.choice([None, 30, 90, 7.9, 0, -1, "30", " 45 ", "²", "99999", True, float("inf")])
        if supply is not None:
            d[r.choice(["daysSupply", "supply"])] = supply
        if r.random() < .3:
            e["sub"] = r.choice(["30-day supply", "Pharmacy · 12345-day supply", "7-day supply, 14-day supply", "x 90-day supply"])
        for key, values in (("provider", ["Made-up Pharmacy", "", None]), ("pharmacy", ["Sample Drug", None]),
                            ("quantity", ["60 TAB", 60, "9" * 60, None]), ("type", ["claim", "claim", "dispense", None]),
                            ("status", ["Paid", "Denied", "DENIED - NOT COVERED", "PROVIDER_REJECTED", "Replaced", None]),
                            ("replacedBy", ["c2", "", None, None, None])):
            if (v := r.choice(values)) is not None:
                d[key] = v
    return e, d


def records(r, n):
    names = [(r.choice(_meds.NAMES), r.choice(_meds.STRENGTHS))]
    for _ in range(r.randrange(3)):
        # often the same medicine in another strength
        names.append((names[0][0] if r.random() < .7 else r.choice(_meds.NAMES), r.choice(_meds.STRENGTHS)))
    events, details = [], {}
    ids = r.sample(range(1, 200), n)
    # some are one list: one day, one source, one strength
    listed = r.random() < .25
    for eid in ids:
        e, d = listing(r, eid, names)
        if listed and e["k"] == "med" and r.random() < .8:
            e["t"], e["title"], e["imp"] = "2026-06-15", " ".join(x for x in names[0] if x), 1
            d["src"], d["instructions"] = "Maple Grove Clinic", r.choice(_meds.DOSES)
            if r.random() < .8:
                d.pop("status", None)
        events.append(e)
        details[str(eid)] = d
    return events, details


def rec(eid, t, title, **d):
    return {"id": eid, "k": "med", "t": t, "title": title, "imp": d.pop("imp", 1)}, d


HAND = [
    [rec(1, "2026-01-01", "Examplol 5 mg", end="2026-11-15")],
    [rec(1, "2026-01-01", "Examplol 5 mg", end="2026-11-16", status="Completed")],
    [rec(1, "2026-01-01", "Examplol 5 mg", end="2026-11-14")],
    [rec(1, "2026-01-01", "Examplol 5 mg"), rec(2, "2026-03-01", "Examplol 10 mg")],
    [rec(1, "2026-01-01", "Examplol 5 mg", status="Active"), rec(2, "2026-03-01", "Examplol 10 mg", status="Stopped", end="2026-04-01")],
    [rec(1, "2026-03-01", "Insulin examplar 100 units/mL", instructions="10 units every morning", src="A"),
     rec(2, "2026-03-01", "Insulin examplar 100 units/mL", instructions="22 units at bedtime", src="A")],
    [rec(1, "2026-03-01", "Examplol 5 mg", status="Last on a visit's list 2026-06-01"),
     rec(2, "2026-06-15", "Examplol 10 mg", status="Active")],
    [rec(1, "2026-01-01", "Examplol 5 mg", end="2026-12-01"), rec(2, "2026-03-01", "Examplol 5 mg", instructions="Two a day")],
]


def lines():
    medications = _meds.server()[0]
    r = random.Random(1201)
    for status in dict.fromkeys(_meds.STATUSES + PHONE_STATUSES + [
            "Not stopped", "Never taken", "not never stopped", "discontinue", "Discontinued by provider", "old", "formerly",
            "active: no", "current = no", "Restarted today after hold, stopped", "x" * 199 + " stopped",
            "stopped" + "." * 300, "No longer being used", "Cancelled", "canceled", "suspended", "ON HOLD",
            "on-hold", "Entered in error", "nullified", "Completed - still taking", "Held", "not taken"]):
        said = []
        for phone in (False, True):
            with _meds.told(TODAY, phone):
                said.append(medications.says_over(status))
        yield _meds.line("status", [status], said)
    cases = [(TODAY, False, [e for e, _ in c], {str(e["id"]): d for e, d in c}) for c in HAND]
    cases += [(day, *case[1:]) for case in cases[:3] for day in ("2026-11-14", "2026-11-16")]
    for i in range(420):
        n = r.choice([1, 2, 2, 3, 3, 4, 5, 6, 9, 14]) if i % 60 else 70
        events, details = records(r, n)
        cases.append((r.choice([TODAY, TODAY, "2026-03-02", "2026-06-15", "2025-12-31"]), i % 7 == 0, events, details))
    for today, phone, events, details in cases:
        with _meds.told(today, phone):
            said = medications.history({"events": events, "details": details})
        yield _meds.line("history", [today, phone, events, details], said)
