"""records_ranges: a function of server/ranges.py, its arguments as a JSON list, then what 0.4.2's own code gives for
them as JSON. A result's range, flag and edge are as the server holds them."""
import random, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"

LABS = ["Glucose", "  glucose ", "GLUCOSE", "Glucose,  Blood", "LDL", "Stra\u00dfe", "STRASSE", "", "Zorb\u00a0x", 5, None]
UNITS = ["mg/dL", "mg / dL", " mg/dL\u00a0", "mmol/L", "MG/DL", "%", "", None]
SEXES = ["any", "female", "male", "", None, "other", 1]
BOUNDS = [None, None, 0, 3, 3.0, 5, 5.5, 15, 90, -1, 1e6]
FLAGS = ["", "H", "L", "N", "Normal", "A", "AA", "Abnormal", ">", "<", "HH", "High", "low", "Yes", "no", "Critical",
         "critical high", "A/H", "H*", "?", None, 0, "  "]
TEXTS = ["", "<15", "\u2264 5", ">90", "> OR = 60", "=<5", "= > 3", "\u2265 90", "< or = 5", "5", "x<5", None]
VALUES = [None, 0.0, 3.0, 5.0, 5.5, 15.0, 89.9, 90.0, 91.0, -2.0, 201.0]
EDGES = ["", "<", ">", None]
DAYS = ["", "2026-04-29", "2026-04-30", "1990-01-01", "1979-01-01", "2026-04", "2030-12-31T10:00:00Z", "nonsense"]


def override(chance):
    row = {"lab": chance.choice(LABS), "unit": chance.choice(UNITS)}
    if chance.randrange(8):
        row["sex"] = chance.choice(SEXES)
    for key in ("ageFrom", "ageTo"):
        if chance.randrange(2):
            row[key] = chance.choice([None, 0, 18, 45, 46, 65, 130])
    for key in ("low", "high"):
        if chance.randrange(4):
            row[key] = chance.choice(BOUNDS)
    return row


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import ranges
    chance = random.Random("records_ranges")
    out = []

    def say(function, args, said):
        out.append(line(function, args, said))

    for v in LABS + UNITS:
        say("norm", [v], [ranges.norm_name(v), ranges.norm_unit(v)])
    for _ in range(500):
        # a row's high says which row it is: finding one doesn't look at it
        rows = [{**override(chance), "high": 1000 + n} for n in range(chance.randrange(5))]
        cfg = {"birthDate": chance.choice(["", "1980-04-30", "2020-01-01", "1980", None]),
               "sex": chance.choice(["", "female", "male", None]), "overrides": rows}
        lab, unit = chance.choice(LABS[:8]), chance.choice(UNITS[:6])
        if rows and chance.randrange(2):
            lab, unit = rows[-1]["lab"], rows[-1]["unit"]
        day = chance.choice(DAYS)
        found = ranges.find(cfg, lab, unit, day)
        say("find", [cfg, lab, unit, day], None if found is None else found["high"])
    # a row for the person's sex wins over one for anyone, wherever it stands; of two alike, the first
    for sex in ("female", "male"):
        for first, second in (("any", sex), (sex, "any"), (sex, sex), ("any", "any")):
            for ages in ({}, {"ageFrom": 18, "ageTo": 65}):
                rows = [{"lab": "LDL", "unit": "mg/dL", "sex": s, "high": 1000 + n, **ages}
                        for n, s in enumerate((first, second))]
                cfg = {"birthDate": "1980-04-30", "sex": sex, "overrides": rows}
                found = ranges.find(cfg, "LDL", "mg/dL", "2026-04-29")
                say("find", [cfg, "LDL", "mg/dL", "2026-04-29"], found["high"])
    # an edge with both signs: each limit reads its own
    for v in (2.0, 3.0, 4.0, 5.0, 6.0):
        for edge in ("<>", "><"):
            for flag in ("", "A", "N", "H"):
                for text in ("", "<3", ">5"):
                    say("read_flag", [flag, v, 3, 5, text, edge], ranges.read_flag(flag, v, 3, 5, text, edge))
    # both limits the same, and the value on them: the reading as one below is taken
    say("read_flag", ["", 4.0, 4, 4, "", "<>"], ranges.read_flag("", 4.0, 4, 4, "", "<>"))
    say("judge", [201.0, 20, 200, "", "", None, ""], list(ranges.judge(201.0, 20, 200, "", "", None, "")))
    for _ in range(900):
        v, lo, hi = chance.choice(VALUES), chance.choice(BOUNDS), chance.choice(BOUNDS)
        flag, text, edge = chance.choice(FLAGS), chance.choice(TEXTS), chance.choice(EDGES)
        if chance.randrange(2):
            flag = ""
        row = None
        if chance.randrange(3):
            row = {"lab": "x", "unit": "y", "low": chance.choice(BOUNDS), "high": chance.choice(BOUNDS)}
            lo, hi = (None, None) if chance.randrange(3) else (lo, hi)
        say("judge", [v, lo, hi, flag, text, row, edge], list(ranges.judge(v, lo, hi, flag, text, row, edge)))
        say("read_flag", [flag, v, lo, hi, text, edge], ranges.read_flag(flag, v, lo, hi, text, edge))
        say("has_own", [lo, hi, flag], ranges.has_own(lo, hi, flag))
    low, high = [None, None, 3, 3.0, 5], [None, None, 5, 5.0, 9]
    for n in range(500):
        width = 3 if n % 5 == 0 else 4
        def copy():
            c = [chance.choice(low), chance.choice(high), chance.choice(["", "", "H", "L", " A ", None]),
                 chance.choice(["", "<", ">", None])]
            return c[:width]
        a, b = copy(), copy()
        say("copies", [a, b], list(ranges.copies(tuple(a), tuple(b))))
        say("agree", [a, b], ranges.agree(tuple(a), tuple(b)))
    for flags in ([], ["H"], ["L", "High"], ["A"], ["H", "a"], [""], [None], ["  "], ["\u25c6"], ["low", "Flagged"]):
        for form in ranges.FLAGGED_FORMS:
            say("flagged_words", [flags, form], ranges.flagged_words(flags, form))
    for _ in range(300):
        pts, t = [], 0.0
        for _ in range(chance.randrange(7)):
            t += chance.choice([0.0, 1.0, 2.5, 10.0])
            pts.append([t, chance.choice([None, 3, 3.0, 5]), chance.choice([None, 9, 10.5]),
                        chance.choice(["report", "settings"]), chance.choice(["", "", "<"])])
        say("steps", [pts, -1.5, 100.0], ranges.steps([tuple(p) for p in pts], -1.5, 100.0))
    return list(dict.fromkeys(out))
