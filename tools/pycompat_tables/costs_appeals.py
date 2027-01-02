"""Appeals of claims and disputes of bills, one thing after another, on made-up records: each step asked of the routes
themselves (routes_appeals.py), and what it was answered and left in the tables."""
import random

from . import _costs_acts as acts
from ._costs_acts import AMOUNTS, DAYS, ODD_AMOUNTS, ODD_DAYS, a_profile, claim, document, entry
from .costs_steps import PAYS, amount, bill, by_another, day, number, rows_of, version

CRATE = "actions"
GZIP = True

RULES = {"aca": ("internal", "internal2", "external"), "medicare": ("redetermination", "reconsideration", "alj", "council", "court"),
         "ma": ("plan", "ire", "alj", "council", "court"), "partd": ("redetermination", "ire", "alj", "council", "court"),
         "other": ("internal", "internal2", "external")}
CARES = {"aca": ("before", "after", "urgent"), "ma": ("before", "after", "drug", "urgent"), "partd": ("before", "after", "urgent")}


def appeal(r, dispute):
    rule = r.choice((None, "none", "other", "other")) if dispute else r.choice((None, *RULES))
    status = r.choice((None, "drafting", "sent", "decided", "decided", "withdrawn"))
    later = sorted(r.sample(DAYS, 3))
    out = {"rule": rule, "status": status, "denied": later[0], "filed": later[1], "decided": later[2]}
    if status == "decided":
        out["outcome"] = r.choice(("approved", "partly", "upheld", "upheld"))
    if not dispute and (rule or "aca") in CARES:
        out["care"] = r.choice(CARES[rule or "aca"])
    if r.random() < .5:
        out["level"] = r.choice(("provider", "independent") if dispute else RULES[rule or "aca"])
    if r.random() < .5:
        out["days"] = r.choice(({"file": 30}, {"file": 1, "decide": 365}, {}, {"decide": None}))
    if r.random() < .5:
        out.update(amount=amount(r), ref=r.choice((" R1 ", "r" * 100, "")), note=r.choice((" Made up\n", "\u00e9" * 2000, "")))
    # one thing amiss, now and then
    if r.random() < .25:
        out.update(r.choice(({"rule": "moon"}, {"level": "alj"}, {"level": "provider"}, {"status": "lost"}, {"care": "drug"}, {"care": None}, {"care": ""}, {"denied": day(r, 1)},
                             {"filed": day(r, 1)}, {"decided": day(r, 1)}, {"filed": None}, {"denied": ""}, {"decided": None}, {"filed": later[0], "denied": later[2]},
                             {"decided": later[0]}, {"outcome": None}, {"outcome": "ignored"}, {"days": {"file": 0}}, {"days": {"decide": 366}}, {"ref": "r" * 101},
                             {"note": "n" * 2001}, {"prev": 0}, {"amount": r.choice(ODD_AMOUNTS)}, {"of": "dream"})))
    return {k: v for k, v in out.items() if v is not None or k not in ("rule", "status")}


def drawn_step(r):
    dispute = r.random() < .35
    if r.random() < .5:
        of = {"of": "bill", "bill": r.choice((1, 1, 1, 2, 99, 0, None))} if dispute else {"claim": r.choice((1, 1, 1, 2, 2, 3, 7, 99, None))}
        return {"do": "appeal.add", **appeal(r, dispute), **of, **({"prev": r.choice((1, 1, 2, 3, 99))} if r.random() < .3 else {}),
                **({"links": [{"doc": acts.doc(r.choice((8, 9, 5)))} for _ in range(r.choice((1, 2)))]} if r.random() < .3 else {}),
                **({"again": r.choice((1, 1, 2, 0, 99))} if r.random() < .3 else {}), **({"show": r.random() < .8} if r.random() < .3 else {})}
    do = r.choice(("change", "change", "change", "remove", "remove", "show", "show", "show", "show", "show"))
    if do == "show":
        return {"do": "appeal.show", "id": number(r), "by": r.choice((1, 1, 2, 2, 3, 3, 4)), "show": r.random() < .7, **({"show_others": r.random() < .2} if r.random() < .5 else {})}
    if do == "remove":
        return by_another(r, {"do": "appeal.remove", "id": number(r)})
    return by_another(r, {"do": "appeal.change", "id": number(r), **appeal(r, dispute), **version(r), **({"prev": r.choice((1, 2, 3))} if r.random() < .3 else {})})


# ---------------------------------------------------------------- by hand

def by_hand(made):
    """(rows, steps): one rule each, which drawn ones meet seldom"""
    here = a_profile(payments=PAYS)
    one = {"service": "2026-10-01", "provider": "Made Clinic", "amount": 50}
    long = a_profile([claim(1, "2026-10-01", 50), claim(2, "2026-10-01", 50)])
    for e, n in zip(long["events"], (4000, 4001)):
        e["body"]["key"] = "k" * n
    yield long, [{"do": "appeal.add", "care": "after", "claim": n} for n in (1, 2)]
    # appeals: every rule at every level, and what each field is refused for
    for rule, levels in RULES.items():
        for status in ("drafting", "sent", "decided"):
            said = {"rule": rule, "status": status, "denied": "2026-01-01", "filed": "2026-01-01", "decided": "2026-01-01", "outcome": "partly", "days": {"file": 365, "decide": 1}}
            yield here, [{"do": "appeal.add", "claim": 1, **said, "level": level, **({"care": care} if care else {})} for level in (*levels, "provider") for care in CARES.get(rule, (None,))]
    yield here, [{"do": "bill.add", **one}] + [{"do": "appeal.add", "of": "bill", "bill": 1, "rule": rule, "level": level} for rule in ("none", "other", None, "") for level in ("provider", "independent", "internal", None, "")]
    yield here, [{"do": "bill.add", **one}] + [{"do": "appeal.add", "of": "bill", "bill": 1, "care": care} for care in ("", "after", None)] + [{"do": "appeal.add", "claim": 1, "rule": "medicare", "care": care} for care in ("", "after", None)]
    sent = {"care": "after", "status": "decided", "filed": "2026-10-20", "decided": "2026-11-01", "outcome": "upheld"}
    for key in ("denied", "filed", "decided"):
        yield here, [{"do": "appeal.add", "claim": 1, **sent, key: d} for d in [*ODD_DAYS, "2026-10-21", "2026-10-20", "\uff12\uff10\uff12\uff16-\uff10\uff11-\uff10\uff11", "2026-10-20\n\n"]]
    yield here, [{"do": "appeal.add", "claim": 1, **sent, **x} for x in ({"amount": a} for a in [*AMOUNTS, *ODD_AMOUNTS])]
    yield here, [{"do": "appeal.add", "claim": 1, "rule": "other", "days": d} for d in ({"file": 1}, {"file": 365}, {"file": 366}, {"file": 0}, {"decide": -1}, {}, None)] + [
        {"do": "appeal.add", "claim": 1, "care": "after", "days": {"file": 400}}, {"do": "appeal.add", "claim": 1, "care": "after", "rule": "moon"}]
    yield here, [{"do": "appeal.add", "claim": 1, **sent, **x} for x in ({"ref": " " + "r" * 100 + "\n"}, {"ref": "r" * 101}, {"note": "\u00e9" * 2000}, {"note": "\u00e9" * 2001}, {"ref": " ", "note": "\n"})]
    # the level before: of this claim, here, and not itself; and one removed put back
    yield here, [{"do": "bill.add", **one}, {"do": "appeal.add", "claim": 1, **sent}, {"do": "appeal.add", "claim": 1, "care": "after", "level": "external", "prev": 1},
                 {"do": "appeal.add", "claim": 2, "care": "after", "prev": 1}, {"do": "appeal.add", "of": "bill", "bill": 1, "prev": 1}, {"do": "appeal.add", "claim": 1, "care": "after", "prev": 99},
                 {"do": "appeal.add", "claim": 1, "care": "after", "prev": 2 ** 62}, {"do": "appeal.change", "id": 1, **sent, "prev": 1, "was": "now"}, {"do": "appeal.change", "id": 1, **sent, "prev": 2, "was": "now"},
                 {"do": "appeal.remove", "id": 1}, {"do": "appeal.add", "claim": 2, **sent, "again": 1}, {"do": "appeal.add", "claim": 1, **sent, "again": 1, "links": [{"doc": acts.doc(9)}] * 2},
                 {"do": "appeal.add", "claim": 1, **sent, "again": 1}, {"do": "appeal.remove", "id": 4}, {"do": "appeal.remove", "id": 4}, {"do": "appeal.add", "of": "bill", "bill": 1, "status": "withdrawn"},
                 {"do": "bill.remove", "id": 1}, {"do": "appeal.change", "id": 6, "rule": "other", "note": "x", "was": "now"}, {"do": "appeal.remove", "id": 6}]
    # a document it is linked to is filed as an Appeal, where it had no Kind of a person's
    letter = made.s.records.key_hashes(made.db, ["made:letter9"])["made:letter9"]
    for body in ({"kind": "other", "note": "Made up"}, {"kind": "bill"}, {"keyKind": "other", "note": "Made up"}, {"kind": None, "filed": True}):
        catalogue = [{"id": 1, "profile_id": 1, "key_hash": letter, "key": "made:letter9", "body": body, "created_by": 1, "created": acts.MADE, "changed_by": None, "changed": None}]
        yield {**here, "doc_catalog": catalogue}, [{"do": "appeal.add", "claim": 1, "care": "after", "links": [{"doc": acts.doc(9)}]}] * 2
    # two documents alike, which no source names, are kept under one key and linked once
    alike = a_profile([claim(1, "2026-10-01", 50), document(8, 3, key=False), document(9, 3, key=False)])
    yield alike, [{"do": "appeal.add", "claim": 1, "care": "after", "links": [{"doc": acts.doc(n)} for n in (8, 9)]}]
    # the links to one that goes go with it, and no other
    linked = [made.link(i, key, type="appeal", id=eid) for i, (key, eid) in enumerate((("made:letter9", 1), ("made:letter9", 2), ("made:gone", 1)), 1)]
    yield {**here, "doc_links": linked}, [{"do": "appeal.add", "claim": 1, "care": "after"}, {"do": "appeal.remove", "id": 1}]
    # whose feed shows its words: each person's own choice, an owner's end of the others', and who can't see the profile any more
    chosen = [{"id": u, "name": n} for u, n in ((4, "elsewhere"), (5, "asleep"), (3, "viewer"), (2, "editor"))]
    kept = {"of": "claim", "claim": "made:1", "rule": "medicare", "level": "alj", "status": "drafting", "care": None, "days": None, "outcome": None, "denied": None, "filed": None, "decided": None,
            "prev": None, "amount": None, "ref": None, "note": None, "show_for": chosen}
    show = lambda by, on=True, **more: {"do": "appeal.show", "id": 1, "by": by, "show": on, **more}   # noqa: E731
    for steps in ([show(1), show(1), show(1, False)], [show(2), show(2, False), show(2, False)], [show(3, False), show(3, show_others=False)], [show(2, show_others=False)],
                  [show(1, show_others=False), show(3), show(1, False, show_others=True), show(1, False, show_others=False), show(1, show_others=False)], [show(1, False, show_others=False), show(1, False, show_others=False)],
                  [{"do": "appeal.change", "id": 1, "rule": "medicare", "was": "now"}, {"do": "appeal.remove", "id": 1}], [{"do": "appeal.remove", "id": 1, "by": 1}], [show(4), show(3)]):
        yield {**here, "claim_appeals": [entry(1, kept)]}, steps
    yield here, [{"do": "appeal.add", "claim": 1, "care": "after", "show": True}, show(3), show(1, show_others=False), show(2), {"do": "appeal.remove", "id": 1}]


def drawn(made, seed, cases, steps=8):
    """Every fifth a phone's"""
    r = random.Random(seed)
    for n in range(cases):
        first = {"do": "bill.add", "service": "2026-10-01", "provider": "Made Clinic", "amount": 50}
        more = [{"do": "bill.add", **bill(r)}] if r.random() < .2 else []
        yield made.case(rows_of(r), [first, *more, *(drawn_step(r) for _ in range(steps))], n % 5 == 4)


def lines():
    made = acts.Made()
    for rows, steps in by_hand(made):
        yield made.case(rows, steps)
    yield from drawn(made, 1673, 70)
