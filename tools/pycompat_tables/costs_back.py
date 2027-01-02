"""What an export brings back of costs (export.restore): its marks, plan years, bills, insurance cards with their photos
and appeals, loaded into a profile that has some of its own, or refused in words."""
import random

from . import _costs_acts as acts
from ._costs_acts import DAYS, MADE, ODD_PICTURES, PICTURES, a_profile, entry, payment

CRATE = "actions"
GZIP = True

STAMPS = [MADE, MADE + 1, MADE + 2, MADE + 3, MADE + 4, 0, None, -1, 253370764800, 253370764799, "1794700001", True, 1794700001.0]
NAMES = ["editor", "editor", "another", "", None, 5, "n" * 200, "n" * 201]


def stamped(r, body, n=None, odd=0.1):
    """An entry as an export lists it; n: its number there"""
    at = r.choice(STAMPS if r.random() < odd else STAMPS[:5])
    out = {**({} if n is None else {"id": n}), **body, "by": r.choice(NAMES if r.random() < odd else NAMES[:3]), "at": at}
    if r.random() < .5:
        out.update(changed=r.choice(STAMPS[:7]), changed_by=r.choice(NAMES))
    return out


def plan(r):
    start = r.choice(DAYS) if r.random() < .95 else r.choice(("9999-06-01", "0001-01-01", "1800-05-05"))
    return {"start": start, "deductible": r.choice((0, 50, 50.0)), "oop": r.choice((100, 100.0, "100")), **({"familyOop": 200.0} if r.random() < .3 else {}), "end": "x"}


def bill(r):
    return {"service": r.choice(DAYS), "provider": r.choice(("Made Clinic", "Made Lab")), "amount": r.choice((50, 50.0, 30.0)),
            **({"claim": r.choice(("made:1", ""))} if r.random() < .4 else {}), **({"file": "made:letter9"} if r.random() < .3 else {}), **({"due": None} if r.random() < .3 else {})}


def kept_bill(body):
    out = {k: body[k] for k in ("service", "provider", "amount", "claim", "file") if k in body}
    return {**out, "amount": float(out["amount"])}


def kept_plan(body):
    return {k: float(v) if k != "start" else v for k, v in body.items() if k != "end"}


def appeal(r, n):
    dispute = r.random() < .4
    of = {"of": "bill", "bill": r.choice((1, 2, 3, 7, None))} if dispute else {"of": "claim", "claim": r.choice(("made:1", "made:1", "made:2"))}
    body = {**of, "rule": "none" if dispute else "medicare", "level": None, "status": r.choice(("drafting", "withdrawn")), "care": None, "days": None,
            "denied": r.choice((None, "1850-01-01", "2026-10-01")), "prev": r.choice((None, 1, 1, 2, 3, n, 2 ** 70))}
    return {**body, **({"show_for": [{"id": 1, "name": "x"}]} if r.random() < .2 else {})}


def card(r):
    body = {"name": r.choice(("Made Plan", "Second", "Third")), "member": r.choice(("M1", "M2", "")), "kind": "dental"}
    for side in ("front", "back"):
        if r.random() < .5:
            body[side] = r.choice((*PICTURES, *PICTURES, "missing", None, "", 5))
    return body


def mark(r):
    return {"key": r.choice(("manual:made-1", "made:1", "manual:made-2", "gone")), "value": r.choice(({"hsa": "HSA"}, {"hsa": "", "claim": "made:1"}, {"claim": "", "same": True}, {"hsa": None}))}


def amiss(r, data):
    """One thing of an export that isn't as an export writes it"""
    kind = r.choice([k for k in ("costPlans", "costBills", "insurance", "appeals", "marks") if (data["corrections"]["marks"] if k == "marks" else data[k])] or [None])
    if kind is None:
        return
    of = data["corrections"]["marks"] if kind == "marks" else data[kind]
    n = r.randrange(len(of))
    of[n] = r.choice((None, 5, [], {}, *{
        "costPlans": ({**of[n], "start": "soon"}, {**of[n], "start": 5}, {**of[n], "oop": "lots"}, {**of[n], "oop": "1,2,3"}, {**of[n], "deductible": True}),
        "costBills": ({**of[n], "provider": 5}, {**of[n], "claim": 5}, {**of[n], "file": ""}, {**of[n], "file": "f" * 4001}, {**of[n], "due": 5}, {**of[n], "amount": [1]}),
        "insurance": ({**of[n], "name": ""}, {**of[n], "phones": 5}, {**of[n], "phones": [5]}, {**of[n], "member": 5}, {**of[n], "payers": "x"}, {**of[n], "front": "gif"}, {**of[n], "back": "large"},
                      {**of[n], "front": "words"}, {**of[n], "card": "x"}, {**of[n], "years": [5]}),
        "appeals": ({**of[n], "more": 1}, {**of[n], "prev": True}, {**of[n], "prev": 1.0}, {**of[n], "prev": -1}, {**of[n], "prev": -2 ** 70}, {**of[n], "ref": 5}, {**of[n], "rule": "moon"}, {**of[n], "days": 5},
                    {**of[n], "rule": "other", "days": {"more": 1}}, {**of[n], "rule": "other", "days": 5}, {**of[n], "bill": True, "of": "bill"}, {**of[n], "bill": 2 ** 70, "of": "bill", "claim": None}),
        "marks": ({**of[n], "value": {}}, {**of[n], "value": {"hsa": "hsa"}}, {**of[n], "value": {"more": None}}, {**of[n], "value": {"claim": "c" * 4001}}, {**of[n], "value": {"same": "auto"}}, {**of[n], "key": " "},
                  {**of[n], "key": "k" * 4001}, {**of[n], "key": 5}),
    }[kind]))


def rows_of(r, made):
    """A profile that has some of what the export brings"""
    plans = [kept_plan(plan(r))] if r.random() < .5 else []
    bills = [kept_bill(bill(r)) for _ in range(r.choice((0, 1, 2)))]
    full = made.s.appeals.check({"claim": "made:1", "rule": "medicare"})
    marks = [mark(r)] if r.random() < .5 else []
    return a_profile(
        payments=[payment("manual:made-1", "2026-10-08", 50)],
        cost_plans=[entry(i, b) for i, b in enumerate(plans, 1)], cost_bills=[entry(i, b) for i, b in enumerate(bills, 1)],
        claim_appeals=[entry(i, full, created=r.choice(STAMPS[:5])) for i in range(1, r.choice((1, 2, 3)))],
        insurance_plans=[entry(i, made.s.insurance.check({"name": "Made Plan", "member": "M1"})) for i in range(1, r.choice((1, 2)))],
        cost_marks=[{"id": i, "profile_id": 1, "target": made.s.oop.target_hash(m["key"]), "target_key": m["key"], "value": m["value"], "created_by": 2, "at": MADE} for i, m in enumerate(marks, 1)])


PHOTOS = {**PICTURES, **ODD_PICTURES, "large": b"\0" * 1000}


def drawn(made, seed, cases):
    r = random.Random(seed)
    for n in range(cases):
        rows = rows_of(r, made)
        some = lambda of, most: [of(r) for _ in range(r.randrange(most))]   # noqa: E731
        number = lambda i: r.choice((i, i, i, i, i, 1, None, True, "1")) if r.random() < .15 else i   # noqa: E731
        data = {"corrections": {"marks": [stamped(r, m) for m in some(mark, 4)]},
                "costPlans": [stamped(r, b, number(i)) for i, b in enumerate(some(plan, 4), 1)], "costBills": [stamped(r, b, number(i)) for i, b in enumerate(some(bill, 5), 1)],
                "insurance": [stamped(r, b) for b in some(card, 4)], "appeals": [stamped(r, appeal(r, i), number(i)) for i in range(1, r.choice((1, 3, 5, 7)))]}
        if n % 3 == 2:
            amiss(r, data)
        yield made.load(rows, data, {k: v for k, v in PHOTOS.items() if k != "large"})


def by_hand(made):
    """(rows, data, photos): the most a profile keeps, and one more"""
    here = a_profile()
    one = lambda n: {"service": "2026-10-01", "provider": f"Made Clinic {n}", "amount": 50.0}   # noqa: E731
    year = lambda n: {"start": f"{1900 + n}-01-01", "deductible": 0.0, "oop": 1.0}   # noqa: E731
    of = lambda n: {"id": n, "claim": "made:1", "rule": "medicare", "by": "another", "at": MADE + n}   # noqa: E731
    name = lambda n: {"name": f"Made Plan {n}", "member": "M1"}   # noqa: E731
    yield {**here, "cost_plans": [entry(1, year(150))]}, {"costPlans": [year(n) for n in range(99)]}
    yield {**here, "cost_plans": [entry(1, year(150))]}, {"costPlans": [year(n) for n in range(100)]}
    yield {**here, "cost_plans": [entry(1, year(99))]}, {"costPlans": [year(n) for n in range(100)]}   # one is the same
    yield {**here, "cost_plans": [entry(1, {**year(99), "oop": 2.0})]}, {"costPlans": [year(n) for n in range(100)]}   # one overlaps
    yield here, {"costPlans": [year(n) for n in range(101)], "costBills": [{"service": "soon"}]}
    yield here, {"costPlans": [year(n) for n in range(101)]}
    yield here, {"appeals": [of(n) for n in range(1, 501)]}
    yield here, {"appeals": [of(n) for n in range(1, 502)]}
    full = made.s.appeals.check({"claim": "made:1", "rule": "medicare"})
    yield {**here, "claim_appeals": [entry(1, full, created_name="another")]}, {"appeals": [of(n) for n in range(1, 501)]}   # one is the same
    yield {**here, "claim_appeals": [entry(1, full)]}, {"appeals": [of(n) for n in range(1, 501)]}
    yield here, {"insurance": [name(n) for n in range(10)]}
    yield here, {"insurance": [name(n) for n in range(11)]}
    yield {**here, "insurance_plans": [entry(1, made.s.insurance.check(name(1)))]}, {"insurance": [name(n) for n in range(10)]}
    yield {**here, "insurance_plans": [entry(i, made.s.insurance.check(name(20))) for i in (1, 2)]}, {"insurance": [name(n) for n in range(9)]}   # two of one name are one
    yield here, {"costBills": [one(n) for n in range(5)], "appeals": [{**of(1), "claim": None, "of": "bill", "rule": "none", "bill": 9, "prev": 2}, {**of(2), "claim": None, "of": "bill", "rule": "none", "bill": 9}]}
    # one is the same whatever the order its fields were kept in
    turned = lambda body: dict(reversed(body.items()))   # noqa: E731
    yield {**here, "cost_plans": [entry(1, turned(year(1)))], "cost_bills": [entry(1, turned(one(1)))]}, {"costPlans": [year(1)], "costBills": [one(1), one(2)]}
    yield here, {"costBills": [{**one(1), "claim": "", "file": "made:letter9"}, {**one(2), "file": ""}]}
    for n in (-2 ** 70, 2 ** 70, 0):
        yield here, {"appeals": [{**of(1), "prev": n}]}
    # a level before that is one here, and one that is listed after
    yield {**here, "claim_appeals": [entry(1, full, created_name="another")]}, {"appeals": [{**of(2), "prev": 1}, {**of(3), "prev": 4}, of(1), {**of(4), "prev": 4}]}
    yield here, {"insurance": [{"name": "Made Plan", "front": "png", "back": "jpeg"}, {"name": "Second", "front": "missing", "back": "webp"}]}
    for photo in ("gif", "heic", "cut", "words", "none"):
        yield here, {"insurance": [{"name": "Made Plan", "front": "png"}, {"name": "Second", "back": photo}]}


def lines():
    made = acts.Made()
    for rows, data in by_hand(made):
        yield made.load(rows, data, PHOTOS)
    yield from drawn(made, 1128, 180)
