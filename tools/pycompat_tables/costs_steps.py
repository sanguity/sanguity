"""What a person marks and types on Costs, one thing after another, on made-up records: marks, plan years and bills, each
step asked of the routes themselves (routes_costs.py), and what it was answered and left in the tables."""
import random

from . import _costs_acts as acts
from ._costs_acts import AMOUNTS, DAYS, ODD_AMOUNTS, ODD_DAYS, a_profile, claim, document, payment

CRATE = "actions"
GZIP = True


def day(r, odd=0.06):
    return r.choice(ODD_DAYS) if r.random() < odd else r.choice(DAYS)


def amount(r, odd=0.08):
    return r.choice(ODD_AMOUNTS) if r.random() < odd else r.choice(AMOUNTS)


def rows_of(r):
    claims = [claim(n, r.choice(DAYS[2:12]), r.choice((50, 30.0, 12.5, 80, 0.01, 0.009, 0, -50, 0.01)), r.choice(("Made Clinic", "Made Lab", "Fictional Imaging")),
                    r.random() < .8) for n in range(1, r.choice((3, 4, 5)))]
    if r.random() < .3:
        claims[0]["cost"]["owe"] = r.choice((True, "50", None, 1e300))
    if r.random() < .3:   # an event that is no claim
        claims[-1].update(cost=None, cost_seq=None)
    papers = [document(n, r.choice((3, 3, 2)), r.choice(("document", "letter", "document")), r.random() < .8) for n in (8, 9)]
    papers += [{**document(7, 3), "detail": {"type": "med"}, "body": {"t": "2026-10-04T08:00:00", "k": "med", "title": "Examplol"}}]
    pays = [payment(r.choice((f"manual:made-{n}", f"payments-csv:made-{n}", None, "manual:made-1")), r.choice(DAYS[5:10]), r.choice((50, 30, 30.0, 12.5, 80)),
                    r.choice(("Made Clinic", "Made Lab", "Fictional Imaging", "")), **({"memo": "Ref 4471"} if r.random() < .3 else {}),
                    **({"group": "Premium"} if r.random() < .1 else {})) for n in range(1, r.choice((2, 4, 6, 8)))]
    return a_profile(claims + papers, pays)


def plan(r):
    low = r.choice((0, 1, 50, "50", 100)) if r.random() < .8 else amount(r)
    return {"start": day(r), "deductible": low, "oop": r.choice((100, "1,250", 10000000, 3000.005)) if r.random() < .8 else amount(r),
            **({"familyDeductible": amount(r)} if r.random() < .3 else {}), **({"familyOop": amount(r)} if r.random() < .3 else {})}


def bill(r):
    return {"service": day(r), "provider": r.choice(("Made Clinic", " Made   Lab ", "p" * 300)) if r.random() < .95 else r.choice((" ", "p" * 301, "")), "amount": amount(r),
            **({"due": r.choice((day(r), ""))} if r.random() < .4 else {}), **({"claim": r.choice((1, 1, 2, 2, 3, 0, 0, -1, 7, 99))} if r.random() < .6 else {}),
            **({"file_import": r.choice((3, 3, 3, 1, 99))} if r.random() < .25 else {}), **({"drop_file": True} if r.random() < .15 else {})}


def mark(r, keys):
    of = {"payment": r.choice(keys) if keys and r.random() < .95 else "manual:nothing"} if r.random() < .8 else {"event": r.choice((1, 1, 2, 3, 7, 99))}
    more = {"hsa": r.choice(("HSA", "FSA", "none", "auto"))} if r.random() < .5 else {}
    if "payment" in of or r.random() < .1:
        more.update({"claim": r.choice((1, 1, 2, 2, 3, 0, -1, -1, 7, 99))} if r.random() < .6 else {}, **({"same": r.choice((True, False, "auto"))} if r.random() < .3 else {}))
    return {"do": "mark", **of, **more}


def version(r):
    return {"was": r.choice(("now",) * 9 + ("old", "", None))}


def number(r):
    """Of a row: most often one that is there"""
    return r.choice((1, 1, 1, 1, 2, 2, 2, 3, 3, 4, 9, 0))


def by_another(r, x):
    """Now and then a step is someone else's: the owner's, a viewer's or of one who is no member"""
    return {**x, "by": r.choice((1, 3, 4))} if r.random() < .03 else x


def drawn_step(r, keys, about):
    what = r.choice(about)
    if what == "mark":
        return mark(r, keys)
    typed = plan if what == "plan" else bill
    do = r.choice(("add", "add", "add", "change", "change", "remove"))
    x = {"do": f"{what}.{do}", **({"id": number(r)} if do != "add" else {}), **(typed(r) if do != "remove" else {}), **(version(r) if do == "change" else {})}
    return by_another(r, x)


# ---------------------------------------------------------------- by hand

PAYS = [payment("manual:made-1", "2026-10-08", 50), payment("payments-csv:made-2", "2026-10-09", 30, "Made Lab"), payment("manual:made-3", "2026-10-09", 30, "Made Lab"),
        payment("payments-csv:made-4", "2026-10-09", 50), payment(None, "2026-11-01", 12.5)]


def by_hand(made):
    """(rows, steps): one rule each, which drawn ones meet seldom"""
    here = a_profile(payments=PAYS)
    bare = {"start": "2026-01-01", "deductible": 1, "oop": 2}
    # a plan year's days: a leap year's, a day in common at either end, and its own when it is changed
    yield here, [{"do": "plan.add", **bare, "start": d} for d in ("2024-02-29", "2025-02-28", "2025-03-01", "2025-02-27", "2023-03-01", "2023-02-28", "2200-12-31", "2026-02-28")]
    yield here, [{"do": "plan.add", **bare}, {"do": "plan.add", **bare, "start": "2027-01-01"}, *({"do": "plan.change", "id": 1, **bare, "start": d, "was": w}
                 for d, w in (("2026-01-02", "now"), ("2025-12-31", "now"), ("2026-01-01", None), ("2026-01-01", ""), ("2026-01-01", "old"), ("soon", "old"), ("soon", "now"))),
                 {"do": "plan.change", "id": 9, **bare, "was": "old"}, {"do": "plan.change", "id": 9, **bare, "start": "2030-01-01", "was": "old"}]
    for what in ("deductible", "oop", "familyDeductible", "familyOop"):
        high = {"start": "2026-01-01", "deductible": 0, "oop": 10000000}
        yield here, [x for v in [*AMOUNTS, *ODD_AMOUNTS, -0.0, 1e300, 10000000.004, 10000000.005] for x in ({"do": "plan.add", **high, what: v}, {"do": "plan.remove", "id": 1})][:34]
        yield here, [{"do": "plan.add", **high, "start": f"{1900 + 2 * n}-01-01", what: v} for n, v in enumerate([*AMOUNTS, *ODD_AMOUNTS, -0.0, 1e300, 10000000.004])]
    yield here, [{"do": "plan.add", **bare, "start": d} for d in ODD_DAYS]
    one = {"service": "2026-10-01", "provider": "Made Clinic", "amount": 50}
    yield here, [{"do": "bill.add", **one, **more} for more in ({"claim": 1, "file_import": 3}, {"claim": 2}, {"claim": 9}, {"file_import": 1}, {"claim": 99, "service": "soon"}, {"claim": 0})] + [
        {"do": "bill.change", "id": 1, **one, "was": "now"}, {"do": "bill.change", "id": 1, **one, "was": "now", "file_import": 3, "drop_file": True},
        {"do": "bill.change", "id": 1, **one, "was": "now", "drop_file": True}, {"do": "bill.change", "id": 1, **one, "was": "now"}, {"do": "bill.change", "id": 1, **one},
        {"do": "bill.change", "id": 99, **one}]
    yield here, [{"do": "bill.add", **one, "due": d} for d in ODD_DAYS] + [{"do": "bill.add", **one, "service": d} for d in ODD_DAYS] + [
        {"do": "bill.add", **one, "provider": "\u00e9" * n} for n in (300, 301)]
    long = a_profile([claim(1, "2026-10-01", 50), claim(2, "2026-10-01", 50)])
    for e, n in zip(long["events"], (4000, 4001)):
        e["body"]["key"] = "k" * n
    yield long, [{"do": what, **more, of: n} for n in (1, 2) for what, more, of in (("bill.add", one, "claim"), ("mark", {"hsa": "HSA"}, "event"))]
    # a mark that is given another claim is the last linked; one matched again takes what was said of its copy
    say = lambda key, **more: {"do": "mark", "payment": key, **more}   # noqa: E731
    yield here, [say("manual:made-3", claim=1), say("manual:made-1", claim=1), say("manual:made-3", hsa="HSA"), say("manual:made-3", claim=2), say("manual:made-3", claim=2, same=False),
                 say("manual:made-3", claim=-1, same="auto"), say("manual:made-3", hsa="auto"), say("manual:made-3", hsa="auto")]
    yield here, [say("payments-csv:made-2", claim=1), say("manual:made-3", claim=1), say("manual:made-3", claim=-1), say("payments-csv:made-2", claim=-1), say("payments-csv:made-2", hsa="none", claim=0),
                 say("manual:made-3", claim=0), say("manual:made-3", claim=-1, hsa="FSA"), say("payments-csv:made-2", claim=-1, hsa="FSA")]
    again = [claim(1, "2026-10-01", 50, key=False), claim(2, "2026-10-01", 30)]
    yield a_profile(again, PAYS), [{"do": "mark", "event": 1, "hsa": h} for h in ("HSA", "none", "auto", "auto", "FSA")] + [
        {"do": "mark", "event": 1, "payment": "manual:made-1", "hsa": "HSA"}, {"do": "mark", "hsa": "HSA"}, {"do": "mark", "event": 1, "claim": 2}, {"do": "mark", "event": 1, "same": True},
        {"do": "mark", "event": 1}, {"do": "mark", "payment": "manual:made-1"}]
    # what is a claim's share to pay, whatever an import wrote for it
    owed = (0.01, 0.009, True, False, "50", None, 0, -5, 10**400, -10**400, 1)
    yield a_profile([claim(n, "2026-10-01", owe) for n, owe in enumerate(owed, 1)]), [{"do": "mark", "event": n, "hsa": "HSA"} for n in range(1, len(owed) + 1)]
    # the links to what goes go with it, and no other
    linked = [made.link(i, "made:letter9", type=kind, id=eid) for i, (kind, eid) in enumerate(((k, n) for k in ("plan", "bill") for n in (1, 2)), 1)]
    yield {**here, "doc_links": linked}, [{"do": "plan.add", **bare}, {"do": "bill.add", **one}, {"do": "plan.remove", "id": 1}, {"do": "bill.remove", "id": 1}]


def drawn(made, seed, cases, steps=8):
    """Each about all of them or one kind alone, every fifth a phone's"""
    r = random.Random(seed)
    alone = (("mark",), ("mark", "mark", "bill"), ("plan",), ("bill", "bill", "mark"))
    for n in range(cases):
        rows = rows_of(r)
        keys = [made.s.oop.payment_key(p) for i in rows["imports"] for p in i["meta"].get("outOfPocket", {}).get("payments", ())]
        yield made.case(rows, [drawn_step(r, keys, alone[n % len(alone)]) for _ in range(steps)], n % 5 == 4)


def lines():
    made = acts.Made()
    for rows, steps in by_hand(made):
        yield made.case(rows, steps)
    yield from drawn(made, 1127, 100)
