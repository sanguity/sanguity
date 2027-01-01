"""records_units: a function of server/units.py, its arguments as a JSON list, then what 0.4.2's own code gives for them
as JSON. A Decimal is written as format(d, "f"). name_apart's second argument is the choices kept, each
[test, code, unit, choice, to_unit]."""
import copy, random

import sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"

UNITS = [
    "", "%", "mg/dL", "mg / dL", "MG/DL", "mg per dL", "mg/dl (calc)", "g/dL", "gm/dL", "g/L", "G/L", " G / L ",
    "mmol/L", "umol/L", "µmol/L", "μmol/L", "nmol/L", "pmol/L", "mol/L", "meq/L", "mEq/L", "eq/L", "ng/mL", "pg/mL",
    "ug/dL", "mcg/dL", "ug/L", "mg/L", "ng/dL", "pg", "fL", "U/L", "IU/L", "IU/mL", "mIU/L", "uIU/mL", "K/uL",
    "M/uL", "x10E3/uL", "x10^3/uL", "10*3/uL", "10³/µL", "Thou/uL", "thou/mm3", "Tho/cmm", "10*6/uL", "mil/uL",
    "x10⁶/uL", "10*9/L", "x10E9/L", "10^9/L", "giga/L", "10*12/L", "10^12/L", "Tera/L", "cells/uL", "cells/µL",
    "cell/uL", "(cells)/uL", "/uL", "#/uL", "/mm3", "/cumm", "cells/L", "cells per uL", "x1000/uL", "1000/uL",
    "10(3)/uL", "10e+3/uL", "10^/uL", "10/uL", "t/L", "t/uL", "tsd/uL", "k/nL", "mill/nL", "bil/L", "billion/L",
    "×10⁹/L", "10⁹/l", "xthou/uL", "milli/L", "million/uL", "millionen/uL", "ths/uL", "mio/µl", "abc/uL", "*/uL",
    "copies/mL", "log copies/mL", "log10 copies/mL", "ng/mL FEU", "ug/mL FEU", "ng/mL DDU", "ug/L D-dimer units",
    "mg/L fibrinogen equiv units", "catalog/uL", "ug/g", "mg/g", "mg/kg", "ug/mg", "mg/24h", "g/24h", "g/g",
    "kg", "g", "lb", "lbs", "LB", "[lb_av]", "F", "°F", "degF", "[degF]", "C", "°C", "Cel", "degC", "cm", "in",
    "[in_i]", "inch", "inches", "mm[Hg]", "mmHg", "seconds", "sec", "secs", "ratio", "mL/min/1.73m2", "kg/m2",
    "{beats}/min", "[iU]/mL", "U/mL{RBC}", "x 10 ^ 3/uL", "10e-3/L", "m2", "cm3", "m/s", "/hpf", "nm", "dm2",
    "[degC]", "[in_i'H2O]", "um3", "5*u/L", "uU/mL", "ug{FEU}/mL", "10*-2", "x10^12 /L", "um", "u", "uIU", "um/s",
    "a" * 99 + "/uL", "1" * 300 + "/L", "log " * 60, " " * 210 + "ng/mL FEU",
]
CANONS = ["", "Glucose, Blood", "Creatinine", "BUN", "Calcium", "Magnesium", "Hemoglobin", "MCHC", "Albumin",
          "Total Protein", "Sodium, Blood", "CO2", "Anion Gap", "Triglycerides", "ALT (SGPT)"]
MOLAR = ["mg/dL", "g/L", "g/dL", "mg/L", "ug/dL", "mmol/L", "umol/L", "µmol/L", "mol/L", "meq/L", "nmol/L", "%", "U/L"]
PREFS = [None, {}, {"lab": "si", "weight": "kg", "temperature": "C", "height": "ftin"},
         {"lab": "conventional", "weight": "lb", "temperature": "F", "height": "cm"}, {"lab": "reported"},
         {"weight": "si", "lab": "kg"}]
NAMES = ["Vitamin D, 25-OH", "Glucose, Blood", "Creatinine", "Hemoglobin", "Platelet Count", "Zorb", "", "TSH",
         "Weight", "White Blood Cell Count"]
SERIES_UNITS = ["ng/mL", "nmol/L", "NMOL/l", " nmol/L ", "mg/dL", "mg per dL", "mg/dl (calc)", "mmol/L", "g/dL", "g/L",
                "%", "K/uL", "10³/µL", "cells/uL", "/uL", "lb", "kg", "F", "C", "cm", "in", "mIU/L", "uIU/mL", "",
                None]
CODES = [None, None, None, "", "718-7", "2160-0", "2161-8", "1989-3", "2345-7", "99999-9"]


def f(d):
    return None if d is None else format(d, "f")


def series(chance):
    s = {"name": chance.choice(NAMES)}
    unit = chance.choice(SERIES_UNITS)
    if unit is not None:
        s["unit"] = unit
    code = chance.choice(CODES)
    if code is not None:
        s["loinc"] = code
    if chance.randrange(6) == 0:
        s["key"] = chance.choice(["loinc:2160-0|mg/dl", "loinc:", "zorb|x", "loinc: 718-7 "])
    if chance.randrange(12) == 0:
        s["watch"] = chance.choice([True, False, 1, ""])
    if chance.randrange(10) == 0:
        s["panel"] = "Vitals"
    got = chance.randrange(8)
    s["pts"] = [] if got < 2 else [["2024-01-02", 5.5, None, None, "", "5.5", "Lab"]]
    if got == 1:
        s["txt"] = [["2024-01-02", "neg"]]
    if chance.randrange(12) == 0:
        s["unitAsk"] = {"test": chance.choice(NAMES), "to": "ng/mL", "code": None, "chosen": None}
        s["name"] = "Renamed (x)"
    if chance.randrange(12) == 0:
        s["unitAlias"] = "ng/mL"
    if chance.randrange(12) == 0:
        s["conv"] = {"si": ["x", 1.0, 0]}
    if chance.randrange(12) == 0:
        s["join"] = ["x", 2.0]
    return s


def apart_cases(units, common, chance):
    """(labs, choices): a chart and other series of its name, and what was said of them"""
    out = []
    pts = [["2024-01-02", 5.5, None, None, "", "5.5", "Lab"]]
    two = lambda name, a, b, **more: [{"name": name, "unit": a, "pts": pts}, {"name": name, "unit": b, "pts": pts, **more}]
    for test, chart, other, choice, made_against in [
            ("Vitamin D, 25-OH", "ng/mL", "nmol/L", None, None),
            ("Vitamin D, 25-OH", "ng/mL", "nmol/L", "apart", "ng/mL"),
            ("Vitamin D, 25-OH", "ng/mL", "nmol/L", "alias", "ng/mL"),
            ("Zorb", "mg/dL", "mg per dL", None, None), ("Zorb", "mg/dL", "mg per dL", "alias", "MG/dL"),
            ("Zorb", "mg/dL", "mg per dL", "alias", "g/L"), ("Zorb", "mg/dL", "mg per dL", "apart", "g/L"),
            ("Zorb", "mg/dL", "mg per dL", "other", "mg/dL"), ("Zorb", "ng/mL", "nmol/L", "alias", "ng/mL"),
            ("Zorb", "%", "g/g", "alias", "%"), ("Hemoglobin", "g/dL", "g/L", None, None),
            ("Zorb", "lb", "kg", None, None), ("Zorb", "F", "C", None, None), ("Zorb", "in", "cm", None, None),
            ("", "ng/mL", "nmol/L", None, None)]:
        out.append((two(test, chart, other), [] if choice is None else [[test, None, other, choice, made_against]]))
    out.append((two("Zorb", "ng/mL", "nmol/L", loinc="1-1"), []))
    out.append((two("Zorb", "ng/mL", " nmol/L ") + two("Zorb", "ng/mL", "NMOL/l")[1:], []))
    for _ in range(200):
        labs = [series(chance) for _ in range(chance.randrange(2, 6))]
        name = labs[0]["name"]
        for s in labs[1:]:
            if chance.randrange(3):
                s["name"] = name
        choices = []
        for s in labs[1:]:
            if s.get("unit") and chance.randrange(2):
                choices.append([s["name"], units._code(s), s["unit"], chance.choice(["alias", "apart", "x"]),
                                chance.choice([labs[0].get("unit"), "ng/mL", "mg/dL"])])
        out.append((labs, choices))
    return out


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import units, unitchoices
    from server.importers import common
    chance = random.Random("records_units")
    out = []

    def say(function, args, said):
        out.append(line(function, args, said))

    factors = [(c, a, b) for c in ("Glucose, Blood", "Creatinine", "BUN", "Calcium", "Magnesium", "Hemoglobin")
               for a in MOLAR for b in MOLAR]
    factors += [(chance.choice(CANONS), chance.choice(UNITS), chance.choice(UNITS)) for _ in range(400)]
    factors += [(chance.choice(CANONS), u, u.upper()) for u in UNITS]
    for c, a, b in factors:
        say("exact_factor", [c, a, b], f(units.exact_factor(c, a, b)))
        say("lab_factor", [c, a, b], f(units.lab_factor(c, a, b)))
    for c in CANONS:
        say("unit_rule", [c], units.unit_rule(c))
    for n, u in enumerate(UNITS):
        rule = units.UNIT_RULES[n % 3]
        base, d = units.exact_form(rule, u)
        say("exact_form", [rule, u], [base, f(d)])
        for canon in ("", CANONS[1 + n % (len(CANONS) - 1)], "Hemoglobin", "Creatinine"):
            for change in (False, True):
                say("conversions", [canon, u, change], units.conversions(canon or None, u, change))
        say("said", [u], units.said(u))
        say("unit_after", ["Zorb (%s)" % UNITS[(n * 7) % len(UNITS)], u], units.unit_after("Zorb (%s)" % UNITS[(n * 7) % len(UNITS)], u))
        say("unit_after", ["Zorb (%s)  " % u.upper(), u], units.unit_after("Zorb (%s)  " % u.upper(), u))
        say("unit_after", ["Zorb", u], units.unit_after("Zorb", u))
    for name, u in [("Band (%)", "%"), ("Band (%) x", "%"), ("Band (µmol / L)", "umol/L"), ("Band %)", "%"),
                    ("Band (%", "%"), ("", " "), ("A (b) (c)", "C")]:
        say("unit_after", [name, u], units.unit_after(name, u))
    pairs = [(a, b) for a in UNITS for b in UNITS]
    for a, b in chance.sample(pairs, 700):
        c = chance.choice(["", "Glucose, Blood", "MCHC"])
        for said in (False, True):
            say("may_alias", [c, a, b, said], units.may_alias(c, a, b, said))
    counts = [u for u in UNITS if units._count("", u) is not None]
    close = ["IU/mL", "IU/L", "mIU/L", "uIU/mL", "mg/24h", "g/24h", "ug/g", "mg/g", "mg/kg", "ug/mg", "kg", "g", "%",
             "g/g", "mg per dL", "mg/dL", "ng/mL FEU", "ng/mL DDU", "ng/mL", "ug/L D-dimer units", "log copies/mL",
             "copies/mL", "mg/dl (calc)", "uU/mL", "U/L", "kg/m2", "g/m2"]
    for group in (counts, close):
        for a, b in chance.sample([(a, b) for a in group for b in group], min(150, len(group) ** 2)):
            for said in (False, True):
                say("may_alias", ["", a, b, said], units.may_alias("", a, b, said))
    for a, b in (("mcg/g", "mg/g"), ("mg/g", "mcg/g"), ("mcg/24h", "mg/24h"), ("mcg/g", "ug/g")):
        for said in (False, True):
            say("may_alias", ["", a, b, said], units.may_alias("", a, b, said))
    texts = ["0.50", "120", "<5", "", None, "abc", "0", "0.000", "1,234.50", "1'234", "-3.5e10", "1E5", "e5", "x 12 y 345",
             "1.2.3", ".5", "007", "> OR = 60", "\u0663\u0664", "\uff11.\uff10", "12\u00b2", "  5.5 mg", "00.00100"]
    for t in texts:
        say("sig", [t], units.sig(t))
    numbers = [0.0, -0.0, 1.0, -1.0, 5.2732, 95 * 10 / 180.156, 1000.0, 999.9999, 0.001, 0.0009999, 1e-5, 1e20, 1e-30,
               123456.789, -0.5, 2.675, 0.125, 100.0, 10.0, 1e15, 1e-120, 5e-324, 1.5e300]
    numbers += [chance.uniform(-1, 1) * 10 ** chance.randrange(-6, 7) for _ in range(150)]
    for n, x in enumerate(numbers):
        for figures in (1, 3, 1 + n % 8, 20):
            say("fmt", [x, figures], units.fmt(x, figures))
    for u in ("lb", "cm", "F", "mg/dL", "g/L"):
        conv = units.conversions("Glucose, Blood", u)
        for prefs in PREFS:
            got = units.choose(conv, prefs)
            say("choose", [conv, prefs], None if got is None else list(got))
    odd = {"si": ["x", 2, 0], "kg": ["y", 1.5], "F": "z"}
    for conv in (odd, [], None, {}):
        got = units.choose(conv, {"lab": "si", "weight": "kg", "temperature": "F"})
        say("choose", [conv, {"lab": "si", "weight": "kg", "temperature": "F"}], None if got is None else list(got))
    metrics = [{"key": k, "unit": u} for k in ("weight", "skin_temp", "glucose_avg", "glucose_meter", "height", "steps")
               for u in ("lb", "kg", "F", "C", "mg/dL", "in", "")]
    for summary in ({"metrics": metrics}, {"metrics": [1, {"key": "weight"}], "glucose_readings": [1]},
                    {"glucose_readings": []}, {"glucose_readings": [["2024-01-01", 90]]}, {}):
        say("annotate_watch", [summary], units.annotate_watch(copy.deepcopy(summary)))
    for labs, choices in apart_cases(units, common, chance):
        kept = {(unitchoices.ident(t, c), common.unit_key(u)): {"choice": ch, "to_unit": to}
                for t, c, u, ch, to in choices}
        data = units.name_apart({"labs": copy.deepcopy(labs)},
                                lambda t, c, u: kept.get((unitchoices.ident(t, c), common.unit_key(u))))
        say("name_apart", [labs, choices], data["labs"])
        done = units.annotate(copy.deepcopy(data))
        say("annotate", [data["labs"]], [done["labs"], done["unitConv"]])
        test, unit = labs[-1]["name"], labs[-1].get("unit") or "mg/dL"
        most, skip = (100, []) if len(out) % 2 else (2, [labs[0]["name"]])
        say("unit_targets", [labs, test, unit, most, skip], units.unit_targets(labs, test, unit, most, skip))
    return list(dict.fromkeys(out))
