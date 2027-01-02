"""Insurance cards and their photos, one thing after another: each step asked of the routes themselves
(routes_insurance.py), and what it was answered and left in the tables and in the folder."""
import base64, random

from . import _costs_acts as acts
from ._costs_acts import ODD_DAYS, ODD_PICTURES, PICTURES, a_profile
from .costs_steps import by_another, day, number, version

CRATE = "actions"
GZIP = True

WEBSITES = ["www.example.com", "example.com/plan?a=b#c", "http://example.com", "HTTPS://Example.com", "localhost", "a b.example.com", "me@example.com", "@example.com", ":@example.com",
            "me:word@example.com", "https://[::1]/", "https://[1.2.3.4]/", "https://[v1.a]/", "https://[::ffff:1.2.3.4]/", "ftp://example.com", "example.com:99999", "https://", "https:///a.b", "//a.b",
            "https://ex\u2100mple.com", "https://ex\u00e4mple.com", "http\u017f://a.b", "." * 3, "https://a.b\\@c", "a.b" + "c" * 190, "a.b" + "c" * 198]
SPACED = ["", "Made-up words", "  spaced   out ", "line\nbreak ", "\u00e9" * 20, "\u2003M1\u2003", "\u00df", "M1", "m1"]


def card(r):
    out = {"name": r.choice(("Made Plan", "Second  plan ", "n" * 120)) if r.random() < .95 else r.choice((" ", "n" * 121))}
    for key, most in (("member", 60), ("group", 60), ("holder", 120), ("rxbin", 60), ("rxpcn", 60), ("rxgroup", 60), ("payer", 60)):
        if r.random() < .4:
            out[key] = r.choice((*SPACED, None)) if r.random() < .95 else "\u00e9" * (most + r.choice((0, 1)))
    if r.random() < .5:
        out["phones"] = [{"label": r.choice(("", "Help", None, " Member  services ")), "number": r.choice(("1-800-555-0100", "555 0100 ext. 2", "(555) +1/2*#"))}
                         for _ in range(r.choice((0, 1, 2, 4)))]
        if r.random() < .15:
            out["phones"].append(r.choice(({"label": "Help"}, {"number": "call me!"}, {}, {"number": "1" * 41}, {"label": "l" * 41, "number": "1"}, {"number": "1"}, {"number": "\u0661"})))
    for key, words in (("kind", ("medical", "dental", "vision", "pharmacy")), ("order", ("primary", "secondary")), ("relation", ("self", "spouse", "child", "other")),
                       ("appeals", ("aca", "medicare", "ma", "partd"))):
        if r.random() < .4:
            out[key] = r.choice((*words, "", None)) if r.random() < .95 else "other kind"
    if r.random() < .4:
        out["start"], out["end"] = r.choice((day(r), "", None)), r.choice((day(r), "", None))
    if r.random() < .4:
        out["website"] = r.choice(WEBSITES)
    if r.random() < .4:
        out["years"] = [day(r, .03) for _ in range(r.choice((0, 1, 2, 3)))]
    if r.random() < .4:
        out["payers"] = [r.choice(("Made Insurer", "MADE insurer", " Second  ", "", "\u0130nsurer", "i\u0307nsurer")) for _ in range(r.choice((1, 2, 3, 4, 20, 21)))]
    if r.random() < .4:
        out["card"] = [r.choice(("phones", "kind", "holder", "rx", "payer", "nothing")) for _ in range(r.choice((0, 1, 3, 5)))]
    return out


def drawn_step(r):
    do = r.choice(("add", "add", "add", "change", "change", "change", "remove", "photo", "photo", "photo", "photo.off", "photo.off"))
    x = {"do": f"card.{do}", **({"id": number(r)} if do != "add" else {})}
    if do in ("add", "change"):
        x.update(card(r), **(version(r) if do == "change" else {}))
    if do.startswith("photo"):
        x["side"] = r.choice(("front", "front", "back"))
    if do == "photo":
        x["data"] = base64.b64encode(r.choice(list((PICTURES if r.random() < .8 else ODD_PICTURES).values()))).decode("ascii")
    return by_another(r, x)


# ---------------------------------------------------------------- by hand

def by_hand():
    """(rows, steps): one rule each, which drawn ones meet seldom"""
    here = a_profile()
    yield here, [{"do": "card.add", "name": "Made Plan", "website": w} for w in WEBSITES[:9]]
    yield here, [{"do": "card.add", "name": "Made Plan", "website": w} for w in WEBSITES[9:18]]
    yield here, [{"do": "card.add", "name": "Made Plan", "website": w} for w in WEBSITES[18:]]
    yield here, [{"do": "card.add", "name": "Made Plan", "start": d} for d in ODD_DAYS] + [{"do": "card.add", "name": "Made Plan", "years": [d]} for d in ODD_DAYS[:5]]
    yield here, [{"do": "card.add", "name": "Made Plan", "appeals": "aca", "member": "M1"}, {"do": "card.change", "id": 1, "name": "Made Plan", "was": "now"},
                 {"do": "card.change", "id": 1, "name": "Made Plan", "appeals": None, "was": "now"}, {"do": "card.change", "id": 1, "name": "Made Plan", "appeals": "ma"},
                 {"do": "card.change", "id": 9, "name": "Made Plan"}, {"do": "card.change", "id": 1, "name": " ", "was": "old"}]
    photo = lambda data, side="front", eid=1: {"do": "card.photo", "id": eid, "side": side, "data": base64.b64encode(data).decode("ascii")}   # noqa: E731
    off = lambda side, eid=1: {"do": "card.photo.off", "id": eid, "side": side}   # noqa: E731
    yield here, [{"do": "card.add", "name": "Made Plan"}, *(photo(p) for p in (*PICTURES.values(), *ODD_PICTURES.values())), photo(PICTURES["png"], "back"), photo(PICTURES["png"], eid=9), off("front"), off("front"),
                 off("back", 9), photo(PICTURES["jpeg"]), {"do": "card.remove", "id": 1}, off("back"), {"do": "card.add", "name": "Another"}]
    yield here, [{"do": "card.add", "name": f"Made Plan {n}"} for n in range(11)]
    yield here, [{"do": "card.add", "name": "Made Plan"}, {"do": "card.add", "name": "Another"}, photo(PICTURES["png"]), photo(PICTURES["webp"], "back"), photo(PICTURES["jpeg"], eid=2), photo(PICTURES["jpeg"], "back"),
                 off("front"), photo(PICTURES["png"], "back", 2), {"do": "card.remove", "id": 1}]


def drawn(made, seed, cases, steps=8):
    """Every fifth a phone's"""
    r = random.Random(seed)
    for n in range(cases):
        yield made.case(a_profile(), [{"do": "card.add", "name": "Made Plan"}, *(drawn_step(r) for _ in range(steps))], n % 5 == 4)


def lines():
    made = acts.Made()
    for rows, steps in by_hand():
        yield made.case(rows, steps)
    yield from drawn(made, 1137, 70)
