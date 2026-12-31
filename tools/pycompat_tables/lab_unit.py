"""lab_unit: what may stand after a value's number (csv_labs._is_unit, _same_unit and _after_number of 0.4.2). A
function's name, its arguments as a JSON list, then what Python gives as JSON. "units" lists the units of the server's
tables and tests; a "same_row" is a unit and a test, and gives which of those units are the same as it. A
"unit_words" line gives, for each word of one of the server's sets, whether the prefix, the word and the suffix are a
unit."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

# tests/test_importer_csv.py's units as sheets write them, and what is none
UNITS = ("g/dL|mg/dL|K/uL|K/mcL|M/mcL|x10^3/mcL|x10E3/uL|x 10(3)/uL|10*3/uL|10*6/uL|x10*3/uL|Thousand/uL|Thousands/uL|"
         "Thousand/mcL|Million/uL|Millions/uL|Mill/uL|cells/mcL|cells/uL|/mcL|/uL|10^3 cells/uL|%|fL|pg|mEq/L|U/L|IU/L|"
         "units/L|mcg/dL|ug/dL|ng/mL|pg/mL|uIU/mL|mIU/L|mL/min/1.73m2|mL/min/1.73 m2|mL/min/1.73m^2|mL/min/1.73|mm/hr|"
         "mg/g creat|ug/mg creat|mcg/mg creat|% of total Hgb|% A1c|ng/mL FEU|ug/mL FEU|/HPF|/100 WBC|WBC/hpf|mg/24 h|"
         "mg/24 hours|log10 IU/mL|log10 copies/mL|copies/mL|mOsm/kg|sec|seconds|ratio|mg/dL calc|S/CO|10^9/L|x 10^9/L|"
         "10*9/L|10 9/L|10^12/L|g/L|mmol/L|umol/L|\u00b5mol/L|nmol/L|pmol/L|fmol/L|miu/L|mU/L|kU/L|ml/min/1.73m2|"
         "mg/mmol|mg/mmol Cr|mmol/mol|mmol/mol Hb|ug/L|% HbA1c|% Hb|mm/h|mm/1h|Bil/L|Billion/L|Trillion/L|Tsd/\u00b5l|"
         "Tsd./\u00b5l|Mio/\u00b5l|Mio./\u00b5l|Mrd/l|Gpt/l|Tpt/l|G/l|T/l|Giga/L|Tera/L|mg/dl|\u00b5g/l|ng/ml|\u00b5U/ml|"
         "mU/l|\u00b5kat/l|mval/l|mg/g Krea|l/l|UI/L|mUI/L|\u00b5UI/mL|kIU/L|kUA/L|gm|mg|nmol/min/mL|U/g Hb|lakhs/cumm").split("|")
NOT_UNITS = ("or 90|- 5|to 7|(repeat)|, 4.2|x10^3|x 10(3)|10*6|casts|repeat|nicht auswertbar|see note 2|of 3|fasting|"
             "O.2 mmol/L|l g/dL|O/L|14 mg/dL|/80 mmHg|/10|n/a|H/L|repeat/14|or 90 mg/dL|- 5/hpf|mg/dL 10 mg/dL|"
             "mg/dL see note|mg/dL (repeat)|g/dL or 14|h after a meal/drink").split("|")
# other spellings _same_unit reads
SPELLED = [
    "thousand/uL", "thous/uL", "tsd/uL", "million/uL", "mill/uL", "mio./uL", "billion/L", "mrd./L", "trillion/L",
    "t/L", "unit/L", "uU/mL", "1 hour", "2 hrs", "mm/hours", "mg/hr", "mg/24hours", "mg/g creatinine", "mg/g cr",
    "ug/mg crea", "mg/mg krea", "% of HbA1c", "% total hemoglobin", "%a1c", "hgb", "e.u./dL", "EU/dL", "E.U.",
    "me.u./dL", "xthou/uL", "athous/uL", "aunits", "unitsx", "kuiu/ml", "xmiu/l", "24hrs", "/hr", "/hours", "thr",
    "mg creat", "mmmg/g creat", "/g crea", "meq/l", "secs", "% meq/l", "g/dL ", " G / DL", "MG/DL", "gm/dL", "",
    "/100wbc", "10*3/mm3", "10^3/cumm", "K/cmm", "M/cu.mm", "x10e9/L", "giga/l", "tera/l", "x10e12/l", "eq/L",
]
TESTS = ["", "Sodium", "Potassium", "Glucose, Blood", "MCHC", "CO2"]
# what else stands where a unit might
SHAPES = [
    "", "h", "l", "s", "e.u.", "E.U./dL", "eu", "%", "% of", "% of total Hgb", "% of total Hgb A1c", "% zorb",
    "%total", "% total saturation", "/hpf", "/ hpf", "/100 wbc", "/100wbc", "/100 WBC cells", "/1.73", "/12", "/24 h",
    "mg/dL/1.73", "mg/1.73", "mg/1.73 m2", "mg/1.735", "mg/1.7", "mg/1", "mg/1000", "mg/10000", "mg/100 g", "mg/1h",
    "mg/48h", "mg/72 h", "mg/36 h", "mg/x10", "mg/x103", "mg/x1000", "mg/x10000", "x1000/uL", "x103/uL", "x 103",
    "x10 3/uL", "10 3/uL", "10 33/uL", "10 333/uL", "10(3)/uL", "10(3)4", "10(33)/uL", "10^ 3/uL", "10 ^3/uL",
    "10 ^ 3/uL", "10e3/uL", "10*3", "10 9", "10/uL", "x 10*6/uL", "x10e3/ul", "xx10^3/uL", "log mg", "log10 iu",
    "arb units", "arb u/mL", "cu mm", "sq m", "gpl u/mL", "cells ul", "mg creat", "mg creat calc", "mg creat calc x",
    "g creat calc hb", "mg ml", "mm hg", "s/co ratio", "index value", "o", "i", "or", "no", "hi", "lo", "pos",
    "trace", "see", "note", "a", "abcdefghijklmn", "abcdefghijklmno", "mg.", "mg..", "mm3", "mm^3", "mm*2", "mm4",
    "m^2", "/mm3", "osm", "loz", "lakhs", "bil", "billion", "bil/l", "1og", "og/dl", "sec/l", "iu/l", "ob", "zz",
    "s.", "ssc", "l/h", "h/l", "n/a", "/", "//", "mg/", "/mg/", "mg//dl", "\u00b5", "\u03bcmol/L", "\u00b5mol / L",
    "mg /  dL", "\u043c\u0433/\u043b", "\u4e07/\u03bcL", "m\u0261/dL", "mg\u00a0/dL", "\u0130U/L", "a" * 40, "a" * 41,
    "mg/" + "dl " * 20, "m" * 14 + "/" + "l" * 14, "mg/dl" + " " * 80 + "x",
]
FLAGS = ["H", "L", "h", "l", "HH", "A", "(A)", "[H]", "H*", "*L", "Critical", "Critical High", "critical-high",
         "Panic low", "high", "low", "yes", "y", "no", "HU", "LU", "N", "Normal", "final", "abnormal", "above high normal",
         ">", "<", "a>", "A/H", "off scale low"]
ROW_UNITS = ["", "mg/dL", "g/dL", "mmol/L", "K/uL", "L", "uL", "%", "sec", "mEq/L", "HU", "g/L", "/100 WBC"]


def units_written():
    """Every unit of units.py's tables, the tests' and the spellings"""
    from server import units
    out = [f"{top}/{bottom}" for top in [*units._MASS, *units._MOL] for bottom in ("l", "dl", "ml", "ul")]
    out += ["g/fl", "pg/fl"] + list(units._VOL)
    for table in (units._COUNTS, units._WEIGHT, units._TEMP, units._LENGTH):
        out += [u for pair in table.items() for u in pair]
    out += [u for conventional, si, _ in units.TESTS.values() for u in (conventional, si)]
    return list(dict.fromkeys(out + UNITS + SPELLED))


def spelled(chance, unit):
    return chance.choice([unit, unit, unit.upper(), unit.lower(), unit.replace("/", " / "), unit.replace("u", "\u00b5"),
                          unit.replace("u", "\u03bc"), " " + unit + " ", unit + " creat", unit + " FEU", unit + "s",
                          "x" + unit, unit.replace("/", " per "), unit + " " * 60])


def lines():
    _, csv_labs = _labs.server()
    chance = random.Random("lab_unit")
    units = units_written()
    out = [line("units", [], units)]
    for test in TESTS:
        for a in (units if test == "" else units[::3]):
            out.append(line("same_row", [a, test], [b for b in units if csv_labs._same_unit(a, b, test)]))
    for _ in range(700):
        a = chance.choice(units)
        b = a if chance.randrange(2) else chance.choice(units)
        a, b, test = spelled(chance, a), spelled(chance, b), chance.choice(TESTS + ["Zorb", "Sodium, Urine"])
        out.append(line("same_unit", [a, b, test], csv_labs._same_unit(a, b, test)))
    for a, b in (("u" * 60, "u" * 60), ("u" * 61, "u" * 61), ("u" * 61, "mg"), ("mg", "\u00b5" * 61)):
        out.append(line("same_unit", [a, b, ""], csv_labs._same_unit(a, b, "")))

    def is_unit(s, touching):
        out.append(line("is_unit", [s, touching], csv_labs._is_unit(s, touching)))

    for s in units + SHAPES + NOT_UNITS:
        is_unit(s, False)
        is_unit(s, True)
    pieces = ["mg", "dL", "/", "/", " ", " ", "1", "10", "3", "0", ".", "73", "^", "*", "(", ")", "x", "e", "%", "of",
              "total", "creat", "l", "o", "i", "s", "b", "z", "log", "cells", "u", "\u00b5", "m2", "24", "12", "100"]
    for _ in range(900):
        is_unit("".join(chance.choice(pieces) for _ in range(chance.randrange(1, 8))), chance.randrange(2) == 0)

    def after(rest, unit, touching, test=""):
        got = csv_labs._after_number(rest, unit, touching, test)
        out.append(line("after_number", [rest, unit, touching, test], got and list(got)))

    for unit, rest in (("", "mg/dL"), ("g/dL", "L"), ("mg/dL", "mg/dL H"), ("", "or 90"), ("g/dL", "l g/dL"),
                       ("uL", "x10^3"), ("", "x10^3"), ("", "fasting"), ("", "L"), ("", "H"), ("", "l"), ("L", "L"),
                       ("", "H mg/dL"), ("", "l mg/dL"), ("", "L mg/dL"), ("", "mg/dL l"), ("", "mg/dL Critical High"),
                       ("", "a b c d e f g h"), ("", "a b c d e f g h i"), ("", "H" + " " * 79), ("", "H" + " " * 80)):
        after(rest, unit, False)
        after(rest, unit, True)
    for u in units + NOT_UNITS:
        after(u, "", chance.randrange(3) == 0)
    for _ in range(900):
        unit = chance.choice(ROW_UNITS)
        said = chance.choice([unit or chance.choice(units), chance.choice(units), "", chance.choice(SHAPES)])
        flag = chance.choice(FLAGS + [""] * 8)
        rest = " ".join(x for x in ([said, flag] if chance.randrange(2) else [flag, said]) if x)
        rest = chance.choice([rest, rest, rest.replace(" ", "  "), rest + " x", rest + " " + chance.choice(FLAGS)])
        if rest.split():   # (Python's caller passes no empty rest)
            after(rest.strip(), unit, chance.randrange(4) == 0, chance.choice(TESTS))
    for a, b in (("\u03bcIU/mL", "mIU/L"), ("\u03bcU/mL", "mIU/L")):
        out.append(line("same_unit", [a, b, ""], csv_labs._same_unit(a, b, "")))
    for rest in ("% of of of of of of of", "% of of of of of of of of", "A H"):
        after(rest, "", False)
    for prefix, known, suffix in (("", sorted(csv_labs._UNITS_ALONE), ""), ("% ", sorted(csv_labs._PERCENT_OF), ""),
                                  ("mg/dL ", sorted(csv_labs._AFTER_UNIT), ""),
                                  ("", csv_labs._NO_UNIT.pattern.split("|"), "/L")):
        out.append(line("unit_words", [prefix, known, suffix],
                        [csv_labs._is_unit(prefix + w + suffix) for w in known]))
    return list(dict.fromkeys(out))
