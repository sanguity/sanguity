"""lab_build: a function's name, its arguments as a JSON list, then what 0.4.2's own code gives for them, as
`json.dumps` writes it (the keys' order, and whole numbers apart from floats, are part of the answer).

A result is a list: t, test, x, cmp, reported, unit, range, lo, hi, edge, flag, kept, panel, lab, loinc, a number as
"i5" or "f5.0". build takes the results, the source, the subtitle and the names read as reported."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import line, number

CRATE = "records"
UNICODE = "15.0.0"

FIELDS = ("t", "test", "x", "cmp", "reported", "unit", "range", "lo", "hi", "edge", "flag", "kept", "panel", "lab",
          "loinc")

NOON = "2026-01-02T12:00:00"
TIMES = [NOON, NOON, "2026-01-02T08:30:00", "2026-01-02T08:30:00+99:99", "2026-01-02T12:00:00Z",
         "2025-12-31T23:59:59-05:00", "2024-03-01T12:00:00", "2026-01-02T12:00:00.5"]
NAMES = ["Hemoglobin", "HGB", "hemoglobin ", "Glucose", "Glucose, Blood", "Creatinine", "Platelet Count", "Sodium",
         "pH", "Protein", "Zorb", "zorb  ratio", "Zorb Ratio", "Iron", "\u0130ron", "WBC", "eGFR", "Ferritin"]
UNITS = ["", " ", "g/dL", "g/dl ", "g/L", "mg/dL", "mmol/L", "K/uL", "10*3/uL", "x10E3/uL", "X10E3 / \u00b5L",
         "X10E3 / \u03bcL", "\u00b5g/L", "\u03bcg/L", "ug/L", "%"]
PANELS = ["", "", "CBC", "cbc", "CMP", "Urinalysis", "Lipid Panel", "Hemoglobin", "Zorb", "iron studies",
          "\u0130ron Panel"]
LABS = ["", "", "Northfield Lab", "Southfield"]
CODES = ["", "", "", "718-7", " 718-7 ", "2160-0", "2161-8", "9999-9", "5792-7", "2823-3"]
NUMBERS = [None, 5, 5.0, 7, 4.5, 0, -0.0, 0.0, -3, 100.25, 1e16, 10**20, int(1e30), 1e-07]
TEXTS = ["negative", "Positive ", "see note", "1 of 3", "trace", ""]


def result(t=NOON, test="Zorb", x=5, unit="", panel="", lab="", loinc="", reported=None, cmp="", range="", lo=None,
           hi=None, edge="", flag="", kept=None):
    if reported is None:
        reported = "negative" if x is None else str(x)
    return dict(zip(FIELDS, (t, test, x, cmp, reported, unit, range, lo, hi, edge, flag, flag if kept is None else kept,
                             panel, lab, loinc)), unread=[])


def said(r):
    """A result as the table writes it"""
    return [number(r[f]) if f in ("x", "lo", "hi") else r[f] for f in FIELDS]


# the cases that have a test of their own in crates/records/tests/lab_build.rs
def named():
    tests = ["Zorb quantitative assay %02d" % i for i in range(12)]
    yield [result(test=t) for t in tests]                                       # a subtitle cut at 160
    yield [result(test="Protein", panel="Urinalysis"), result(test="pH", panel="Urinalysis")]
    yield [result(x=7), result(x=5)]                                            # two results of one time
    yield [result(t="2026-01-02T08:00:00", loinc="1111-1"), result(loinc="2222-2", reported="6", x=6),
           result(t="2026-01-03T12:00:00", loinc="2222-2")]
    yield [result(unit="\u00b5g/L"), result(unit="\u03bcg/L", t="2026-01-03T12:00:00")]
    yield [result(unit="X10E3 / \u00b5L"), result(unit="X10E3 / \u03bcL", x=6), result(unit="x10e3/ul", x=7)]
    yield [result(unit="10*3/uL"), result(unit="K/uL", x=6)]
    yield [result(test="Hemoglobin", unit="g/dL", x=14), result(test="HGB", unit="g/dL", x=15),
           result(test="Hemoglobin", unit="mmol/L", x=9), result(test="HGB", unit="mmol/L", x=None),
           result(test="Hemoglobin", unit="", x=None)]
    yield [result(test="Zorb", unit="mg", loinc="9999-9"), result(test="Quux", unit="mg", loinc="9999-9"),
           result(test="Frob", unit="g", loinc="9999-9")]
    yield [result(unit="g"), result(unit="mg", x=6)]                            # the first of equals
    yield [result(test="Glucose", x=90, unit="mg/dL", panel="CMP"),             # one name, two specimens
           result(test="Glucose", x=5, unit="mg/dL", panel="Urinalysis")]
    yield [result(test="Zorb", unit="mg", loinc="9999-9"),                      # units as printed, under one code
           result(test="Quux", unit="mg ", loinc="9999-9")]
    yield [result(t="2026-01-%02dT12:00:00" % (i % 28 + 1), x=None, reported="note %02d" % (59 - i))
           for i in range(60)]
    yield [result(t="2026-01-03T12:00:00", x=1), result(x=9), result(x=2), result(x=2.0, reported="2.0")]
    yield [result(x=5, lo=5.0, hi=10, edge=">", cmp=">", flag="L", kept="LL", range=">5"),
           result(x=5.0, reported="5.0", lo=None, hi=5, edge="<", flag="H")]


def sets(chance, n, most=7):
    """n sets of made-up results that collide often: few names, units, times and codes in each"""
    for _ in range(n):
        names, units = chance.sample(NAMES, chance.randrange(1, 5)), chance.sample(UNITS, chance.randrange(1, 4))
        times, codes = chance.sample(TIMES, chance.randrange(1, 4)), chance.sample(CODES, chance.randrange(1, 4))
        rows = []
        for _ in range(chance.randrange(1, most)):
            if rows and chance.randrange(8) == 0:   # a row again, another panel or number beside the same identity
                rows.append(dict(chance.choice(rows), panel=chance.choice(PANELS)))
                continue
            x = chance.choice(NUMBERS)
            rows.append(result(
                t=chance.choice(times), test=chance.choice(names), x=x, unit=chance.choice(units),
                reported=chance.choice(TEXTS) if x is None else chance.choice([str(x), str(x), " %s " % x]),
                panel=chance.choice(PANELS), lab=chance.choice(LABS), loinc=chance.choice(codes),
                cmp="" if x is None else chance.choice(["", "", "<", ">="]),
                range=chance.choice(["", "1 - 5", "<5"]), lo=chance.choice([None, 1, 1.5]),
                hi=chance.choice([None, 5, 5.5]), edge=chance.choice(["", "", "<", ">"]),
                flag=chance.choice(["", "", "H", "L", "A"]), kept=chance.choice(["", "H", "HH"])))
        yield rows


def build_line(common, csv_labs, rows, source="CSV", sub="Imported spreadsheet", reported=()):
    with common.as_reported(reported):
        kept, _ = csv_labs.dedupe(rows)
        got = csv_labs.build(kept, source, sub)
    return line("build", [[said(r) for r in kept], source, sub, list(reported)], got)


def dedupe_line(csv_labs, rows):
    kept, gone = csv_labs.dedupe(rows)
    return line("dedupe", [[said(r) for r in rows]], [[said(r) for r in kept], gone])


def key_line(csv_labs, t, test, reported, unit):
    r = {"t": t, "test": test, "reported": reported, "unit": unit}
    return line("labitem_key", [t, test, reported, unit], csv_labs._key(r))


def orders(chance):
    """A lab day's order names, many about the limit of its subtitle"""
    kind = chance.randrange(4)
    if kind == 0:
        return [chance.choice(NAMES + PANELS) for _ in range(chance.randrange(30))]
    if kind == 1:   # one long name, a space, a comma or nothing where it is cut
        word = chance.choice(["a", "ab ", "abcdefg, ", "\u00e9\u00e9 ", " ", ",", ", "])
        first = (word * 200)[chance.randrange(3):][:chance.randrange(150, 175)]
        return [first] + chance.choice([[], ["b"], ["", "b"]])
    size = chance.randrange(1, 60)
    return ["x" * chance.choice([size, size, chance.randrange(1, 170)]) for _ in range(chance.randrange(1, 12))]


def calls(common, csv_labs, chance, builds, others):
    for rows in named():
        yield dedupe_line(csv_labs, rows)
        yield build_line(common, csv_labs, rows)
    for rows in sets(chance, builds):
        yield dedupe_line(csv_labs, rows)
        reported = [common.name_norm(chance.choice(rows)["test"])] if chance.randrange(6) == 0 else []
        yield build_line(common, csv_labs, rows, chance.choice(["CSV", "CSV", "Other", ""]),
                         chance.choice(["Imported spreadsheet", "Typed in", ""]), reported)
    for n in [0, 1, 2, 3, 11, 12, 100, 101, 1000000]:
        yield line("day_title", [n], common.lab_day_title(n))
    for names in ([], [""], ["", ""], ["x" * 160], ["x" * 161], ["x" * 157, "y"], ["x" * 158, "y"], ["x" * 159, "y"],
                  ["x" * 78, "y" * 80], ["x" * 78, "y" * 79, "z"], ["x " * 100], ["," * 200], [" " * 200]):
        yield line("day_sub", [names], common.lab_day_sub(names))
    for _ in range(others):
        names = orders(chance)
        yield line("day_sub", [names], common.lab_day_sub(names))
        yield key_line(csv_labs, chance.choice(TIMES), chance.choice(NAMES + ["\u039f\u03a3 \xa0 A", " a\u2028b "]),
                       chance.choice(TEXTS + ["5", " 5 ", "\x1f5\xa0"]), chance.choice(UNITS))


def lines():
    common, csv_labs = _labs.server()
    return list(dict.fromkeys(calls(common, csv_labs, random.Random("lab_build"), 110, 150)))
