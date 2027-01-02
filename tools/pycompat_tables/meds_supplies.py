"""meds_supplies: what server/med_supply.py keeps of a medication's supply settings, for the Rust that changes them. A
line is a name, its arguments as JSON and what comes of them as JSON, tabs between:

  clean    [what is given, the person's today or null, an export's, a phone's]: the settings as kept, or the words they
           are refused in
  changes  [the settings before or null, those now]: the parts that changed
  back     [the settings here, an export's]: [what was counted, the rows made]; one here is [what it is of, who made it,
           when, and its body]"""
import contextlib, datetime, random

from pycompat_tables import _meds
from pycompat_tables.meds_lines import phone, put_back

CRATE = "actions"
SEED = 2027

NUMBERS = [0, 1, 12, 12.5, 60, 100000, 100000.0, 0.0001, 0.00005, 0.00015, 0.00025, 12.34565, 1.00005, 2.675, 0.1234565]
ODD_NUMBERS = [-1, -0.0, 100000.00001, 100001, 1e-9, True, False, "2", None, [1], 10 ** 30, 1e300, 0.1234567]
UNITS = ["tablets", "ml", " tab\u202e  lets ", "u" * 40, "\u00e9" * 40, "a\u200fb"]
ODD_UNITS = ["", " ", "\u202e", "u" * 41, None, 5, ["ml"]]
DAYS = ["2026-10-01", "2026-11-13", "2026-11-14", "2026-11-15", "2026-11-16", "1900-01-01"]
ODD_DAYS = ["2026-11-17", "2026-02-30", "1899-12-31", "2200-12-31", "2201-01-01", "0001-01-01", "2026-1-1", "", "soon", 5, None, "2026-11-15\n",
            "\u0662\u0660\u0662\u0666-11-15"]
WHOLE = [None, 1, 7, 30, 30.0, 60, 400]
ODD_WHOLE = [0, 61, 401, 2.5, -1, True, "30", 10 ** 30, 1e300, 0.5, [], 60.0000001]


def pick(r, good, odd, rare=.04):
    return r.choice(odd) if r.random() < rare else r.choice(good)


def count(r, rare=.02):
    c = {"day": pick(r, DAYS, ODD_DAYS, rare), "amount": pick(r, NUMBERS, ODD_NUMBERS, rare), "unit": pick(r, UNITS, ODD_UNITS, rare)}
    return r.choice([None, "2026-11-15", 5, {}]) if r.random() < rare / 2 else c


def given(r, rare=.04):
    x = {"med": pick(r, ["fictionol", "madeupine", "m" * 300], ["", " ", "m" * 301, None, 5, "a\u202e"], rare),
         "name": pick(r, ["Fictionol 10 mg tablet", "", None, " Fic\u202e  tionol ", "n" * 300], ["n" * 301, 5, [], "\u202e"], rare),
         "usual_days": pick(r, WHOLE, ODD_WHOLE, rare), "lead": pick(r, WHOLE[:4] + [60], ODD_WHOLE, rare),
         "usual_qty": None if r.random() < .3 else pick(r, [{"amount": pick(r, NUMBERS[1:], ODD_NUMBERS + [0], rare),
                                                             "unit": pick(r, UNITS, ODD_UNITS, rare)}], [5, "60", {}, []], rare),
         "counts": [count(r, rare / 2) for _ in range(r.choice([0, 1, 2, 3] * 4 + [20, 21, 25]))], "remind": pick(r, [True, False], [1, None, "yes"], rare),
         "off": pick(r, [True, False], [1, None, "yes"], rare), "more": 1}
    if r.random() < .15:
        del x[r.choice(list(x))]
    if r.random() < rare:
        x["counts"] = r.choice(["x", {}, None, 5])
    return x


def clean(args):
    from server import calendar, med_supply
    x, today, kept, on_phone = args
    with phone(on_phone), calendar.any_day() if kept else contextlib.nullcontext():
        try:
            return med_supply.clean(x, today and datetime.date.fromisoformat(today))
        except med_supply.SupplyError as e:
            return str(e)


def good(r):
    while True:
        got = clean([given(r, 0), None, False, False])
        if isinstance(got, dict):
            return got


def drawn(r, n):
    """n of each, drawn"""
    _meds.server()
    from server import med_supply
    for _ in range(3 * n):
        x = given(r) if r.random() > .01 else r.choice([None, [], "x"])
        kept = r.random() < .2
        args = [x, "2026-11-16" if not kept and r.random() < .5 else None, kept, r.random() < .2]
        yield "clean", args, clean(args)
    # each limit with one side given, and one past it
    for some in ({"usual_days": 400}, {"usual_days": 401}, {"usual_days": 1}, {"usual_days": 0}, {"lead": 60}, {"lead": 61}, {"lead": 1}, {"lead": 0},
                 *({"usual_qty": {"amount": n, "unit": u}} for n, u in ((100000, "u" * 40), (100000.1, "u" * 40), (100000, "u" * 41), (0.0001, "ml"),
                                                                       (0.00005, "ml"), (0.00006, "ml"), (0.00004, "ml"), (0, "ml"))),
                 {"usual_qty": {"amount": 60}}, {"usual_qty": {"unit": "ml"}}):
        args = [{"med": "fictionol", **some}, None, False, False]
        yield "clean", args, clean(args)
    for _ in range(n):
        was, now = good(r), good(r)
        for k in ("usual_days", "usual_qty", "lead", "remind", "off"):
            if r.random() < .6:
                now[k] = was[k]
        args = [was if r.random() < .8 else None, now]
        yield "changes", args, med_supply.changes(*args)
    for _ in range(n // 4):
        entries = []
        for _ in range(r.choice([1, 2, 3])):
            x = {**good(r), "id": 1, "by": r.choice(["owner", "", "b" * 201]), "at": r.choice([1794000000, 0, None, "x"]),
                 "changed": r.choice([None, 1794000100]), "changed_by": r.choice([None, "", "editor"])}
            entries.append(x)
        here = [[1, "owner", 1793000000, {**good(r), "med": m}] for m in r.sample(["fictionol", "madeupine"], r.randrange(3))]
        yield "back", [here, entries], put_back("med_supply", here, entries)


def lines():
    return [_meds.line(*x) for x in drawn(random.Random(SEED), 160)]
