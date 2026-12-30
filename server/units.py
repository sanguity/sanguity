"""Units: which values can be shown in another unit, and by exactly what factor (#41). One table for the whole app:
the cross-source match (crossmatch.py, #96) compares values with exact_factor, and the records page shows values in
the person's preferred units with conversions().

Only conversions that are exact or fixed by definition, never an estimate:

  prefix    a change of metric prefix, a power of ten: 121 g/L is 12.1 g/dL, 5.0 mmol/L is 5000 umol/L, 10*9/L is
            10*3/uL. Units are compared after common.unit_for, so "mEq/L" is "mmol/L" only for monovalent ions.
  molar     mass to amount of substance (mg/dL to mmol/L) only for a test named in TESTS with the molar mass of the
            one substance it measures: glucose, creatinine, calcium, magnesium, and urea nitrogen (BUN, measured as
            nitrogen: each urea has two nitrogen atoms, 2 x 14.007 g/mol). Tests whose factor rests on an assumed
            molecule (triglycerides as triolein, bilirubin) or a mix of substances are left out, and stay as reported.
            crossmatch.py never uses these: two sources must agree on the value itself, not on our arithmetic.
  weight    lb and kg: 1 lb is 0.45359237 kg by definition.
  temp      degrees Fahrenheit and Celsius: C = (F - 32) x 5/9. Only for a temperature itself; a change in temperature
            (a watch's "skin temperature change") would need no offset, so it is never converted.
  length    centimetres and inches (#194, a clinic's heights): 1 in is 2.54 cm by definition. The choice "ftin" (feet
            and inches) shows a series in inches; About this person says a single height in feet and inches.

A series that can be shown in another unit carries "conv" in the records the page loads (annotate, from
records._assemble): {choice: [unit, a, b]}, the value in that unit being value x a + b. The choices are the values
of the "units" setting (settings.py): "conventional" (mg/dL, g/dL) or "si" (mmol/L, umol/L, g/L) for lab tests,
"lb" or "kg" for weights, "F" or "C" for temperatures, "cm" or "ftin" for heights. A choice the series is already in,
or has no exact conversion to, is left out. The page keeps the value and unit as reported beside the converted one (www/js/units.js).

A unit with no exact conversion (needs-a-look 4, #1648): a test's series in a unit this table can't convert to its
chart's (its name's first series, as annotate joins) was a second chart of the same name. name_apart, from
records._assemble, names it for its unit ("Vitamin D, 25-OH (nmol/L)": ASKED), so every reader charts it apart, and
Waiting for you asks what it is (look.unit_items). A person's choice is read for it (unitchoices.py): kept apart, still
named; or the same unit written another way (ALIAS, only where may_alias allows: never a unit this table places beside
another it places, two a power of ten apart, nor a percent beside a ratio of units), which annotate joins to the chart by
a factor of 1, the values as reported. An exact factor always wins: a choice is read only where there's none. Its keys
(crossmatch.point_key), drawer rows and Same result follow the test, not the name (test_of). Weights, temperatures and
lengths are never named so: conversions() puts them in the person's unit already. pair and holds are the one rule,
shared with an import's review (unitreview.py, needs-a-look 5).
"""
import functools, math, re, unicodedata
from decimal import Decimal

from .importers import common

# exact prefixes: mass, amount of substance and volume; a unit "<amount>/<volume>" scales by their ratio
_MASS = {"g": 0, "mg": -3, "ug": -6, "mcg": -6, "ng": -9, "pg": -12}
_MOL = {"mol": 0, "mmol": -3, "umol": -6, "nmol": -9, "pmol": -12, "meq": -3, "eq": 0}   # meq kept apart from mmol
_VOL = {"l": 0, "dl": -1, "ml": -3, "ul": -6, "fl": -15}
_COUNTS = {"10*9/l": "k/ul", "x10e9/l": "k/ul", "10^9/l": "k/ul", "giga/l": "k/ul",
           "10*12/l": "m/ul", "x10e12/l": "m/ul", "10^12/l": "m/ul", "tera/l": "m/ul"}
# counts of cells per volume, only to tell which are one unit (may_alias): they're never converted or joined by themselves
_CELLS = {"": 0, "#": 0, "k": 3, "thou": 3, "thousand": 3, "thousands": 3, "tsd": 3, "m": 6, "mil": 6, "mill": 6, "million": 6, "millions": 6, "mio": 6,
          "bil": 9, "billion": 9, "giga": 9, "t": 12, "trillion": 12, "tera": 12}
_CELLS_VOL = {**_VOL, "mcl": -6, "microliter": -6, "microlitre": -6, "mm3": -6, "cmm": -6, "cumm": -6, "nl": -9, "pl": -12}
_TEN = re.compile(r"10(?:[*^e(+]+(\d{1,2})\)?|(0*))")   # a power of ten: "10*3", "10(3)", "10e+3", "1000"
_COUNTISH = re.compile(r"(?:\d[\d*^e.,()+-]*|\W+|(?:th|ts|mil(?!li(?!on))|mio)[a-z]*)\Z")   # an amount that reads as a count, its size not known

# canonical test (lab-aliases.json) -> (conventional unit, SI unit, molar mass in g/mol or None for a prefix change only)
TESTS = {
    "Glucose, Blood": ("mg/dL", "mmol/L", "180.156"),
    "Creatinine": ("mg/dL", "umol/L", "113.12"),
    "BUN": ("mg/dL", "mmol/L", "28.014"),
    "Calcium": ("mg/dL", "mmol/L", "40.078"),
    "Magnesium": ("mg/dL", "mmol/L", "24.305"),
    "Hemoglobin": ("g/dL", "g/L", None),
    "MCHC": ("g/dL", "g/L", None),
    "Albumin": ("g/dL", "g/L", None),
    "Total Protein": ("g/dL", "g/L", None),
}

LB_KG = Decimal("0.45359237")
_WEIGHT = {"lb": "lb", "lbs": "lb", "[lb_av]": "lb", "kg": "kg"}
_TEMP = {"°f": "F", "f": "F", "degf": "F", "[degf]": "F", "°c": "C", "c": "C", "cel": "C", "degc": "C"}
WEIGHT_UNITS, TEMP_UNITS = {"lb": "lb", "kg": "kg"}, {"F": "°F", "C": "°C"}   # choice -> the unit shown
IN_CM = Decimal("2.54")
_LENGTH = {"cm": "cm", "in": "in", "[in_i]": "in", "inch": "in", "inches": "in"}
LENGTH_UNITS = {"cm": "cm", "ftin": "in"}   # #194: a chart of heights in feet and inches is drawn in inches

ASKED = "unitAsk"     # (needs-a-look 4, #1648) on a series name_apart named for its unit: {"test", "to", "code", "chosen"}
ALIAS = "unitAlias"   # (needs-a-look 4) on a series said to be its chart's unit written another way: that unit
SAVED_AS = "savedAs"   # on a series charted under another name than it was saved with: that name, taken out before it's served (records._assemble)
IDENTS = "_idents"   # on a series: [[name as reported, code, unit, importer]] of it as saved, then of any only it shows; taken out as SAVED_AS is
_PREFIX = {"": 0, "k": 3, "d": -1, "c": -2, "m": -3, "u": -6, "n": -9, "p": -12, "f": -15}   # (_apart_by_ten's)


def _unit(canon, u):
    u = common.unit_for(canon, u)
    return _COUNTS.get(u, u)


def _scale(u):
    """(dimension, power of ten) for a "<prefix>/<volume>" unit, or None."""
    top, _, bottom = u.partition("/")
    if bottom not in _VOL:
        return None
    for kind, table in (("mass", _MASS), ("mol", _MOL)):
        if top in table:
            dim = kind + (":eq" if top.endswith("eq") else "")
            return dim, table[top] - _VOL[bottom]
    return None


def _placed(canon, u):
    """Whether this table can place unit u: a prefix per volume (_scale), or a weight, temperature or length."""
    k = _key(u)
    return _scale(_unit(canon, u)) is not None or k in _WEIGHT or k in _TEMP or k in _LENGTH


def _kin(ua, ub):
    """Both weights, both temperatures or both lengths: conversions() puts those in the person's unit (Owner question 9)."""
    a, b = _key(ua), _key(ub)
    return any(a in t and b in t for t in (_WEIGHT, _TEMP, _LENGTH))


def _apart_by_ten(ua, ub):
    """(Owner question 6) One base unit a power of ten other than 1 apart: "IU/mL" and "IU/L", "kg" and "g", "cells/uL"
    and "cells/L", and (review I1) over a denominator that isn't a volume, "mg/24h" and "g/24h", "ug/g" and "mg/g"
    ("mIU/L" and "uIU/mL" are one unit; so are "mg/g" and "ug/mg", "ug/g" and "mg/kg"). Each side is read every way its
    prefixes allow (a prefix and its base, or the whole as the base); apart where any reading of the two on one base
    over one base gives powers of ten that differ."""
    def side(x, vol_ok):
        if not x:
            return [(0, "")]
        if vol_ok and x in _VOL:
            return [(_VOL[x], "\x00l")]   # a volume, as _VOL places it
        return [(e, x[len(p):]) for p, e in _PREFIX.items() if x.startswith(p) and x[len(p):]]

    def parts(u):
        u = str(u or "").strip().lower().replace(" ", "").replace("µ", "u").replace("μ", "u").replace("mcg", "ug")
        top, _, bottom = u.partition("/")
        return (side(top, False), side(bottom, True)) if top else None
    a, b = parts(ua), parts(ub)
    if not a or not b:
        return False
    return any(ta[1] == tb[1] and ba[1] == bb[1] and ta[0] - ba[0] != tb[0] - bb[0]
               for ta in a[0] for tb in b[0] for ba in a[1] for bb in b[1])


_SAYS = re.compile(r"\b(?:(log)(?:10)?|(feu|fibrinogen equiv\w*)|(ddu|d-dimer units?))\b", re.I)


def _says(u):
    """What a unit's words say that makes another quantity of it: a logarithm, or a D-dimer in FEU or in DDU."""
    return {m.lastindex for m in _SAYS.finditer(str(u or "")[:200])}


def _count(canon, u):
    """What unit u says as a count of cells per volume: its power of ten per litre, however that's written, "count" for
    one that reads as a count of a size not known, or None for anything else ("copies/mL", "%", "g/L")."""
    if str(u or "")[:100].replace(" ", "") == "G/L":   # giga per litre: "g/L" is grams
        return 9
    top, slash, bottom = _unit(canon, str(u or "")[:100]).replace("per", "/", 1).partition("/")
    if not slash or bottom not in _CELLS_VOL:
        return None
    top = re.sub(r"\(?cells?\)?", "", top)
    top = re.sub(r"^[x×](?=.)", "", re.sub(r"[⁰¹²³⁴-⁹]+", lambda m: "^" + unicodedata.normalize("NFKC", m[0]), top))
    ten = _TEN.fullmatch(top)
    size = None if top == "t" and bottom != "l" else _CELLS.get(top) if ten is None else int(ten[1]) if ten[1] else 1 + len(ten[2])
    return size - _CELLS_VOL[bottom] if size is not None else "count" if _COUNTISH.match(top) else None


def may_alias(canon, ua, ub, said=False):
    """(#1648) Whether a person may say ua and ub are one unit written two ways (joined by a factor of 1): only where
    this table can't place both (_placed: "mg per dL" beside "mg/dL", never "mmol/L" beside "mg/dL"), never two a power of
    ten apart, nor a percent beside a ratio of units (Owner question 6 (b)), nor a "log", FEU or DDU beside a unit without.
    A count of cells per volume: only beside one of a size known to be the same ("cells/uL" beside "/uL"). said: the
    person has said so already, which holds unless both sizes are known and differ."""
    ca, cb = _count(canon, ua), _count(canon, ub)
    if isinstance(ca, int) and isinstance(cb, int):
        return ca == cb
    if not said and (ca is not None or cb is not None):
        return False
    if (_placed(canon, ua) and _placed(canon, ub)) or _apart_by_ten(ua, ub) or _says(ua) != _says(ub):
        return False
    a, b = str(ua or "").strip(), str(ub or "").strip()
    return not ((a == "%" and "/" in b) or (b == "%" and "/" in a))


def pair(s, f):
    """(needs-a-look 5) Whether lab series s, beside f (its test's chart: the first series annotate joins to), may be
    asked about: (its code, lab_factor from its unit to f's, or None) where both units' forms (common.unit_key) are
    something and differ, the two have one code (_code: else two tests) and aren't both weights, temperatures or
    lengths (_kin); else None. name_apart's rule (a factor: annotate joins it), shared with an import's review."""
    uk, fk = common.unit_key(s.get("unit")), common.unit_key(f.get("unit"))
    if uk == fk or not uk or not fk or _kin(s["unit"], f["unit"]):
        return None
    code = _code(s)
    if code != _code(f):
        return None
    return code, lab_factor(_canon(s), s["unit"], f["unit"])


def holds(said, canon, unit, to):
    """(needs-a-look 5) What a person's unit choice (unitchoices.chosen's {"choice", "to_unit"}, or None) says of results
    in unit beside a chart in unit to: "alias" where it was made against to's form and may_alias still holds, "apart",
    else None (asked again)."""
    said = said or {}
    if (said.get("choice") == "alias" and common.unit_key(said.get("to_unit")) == common.unit_key(to)
            and may_alias(canon, unit, to, said=True)):
        return "alias"
    return "apart" if said.get("choice") == "apart" else None


def exact_factor(canon, ua, ub):
    """The exact Decimal that turns a value in unit ua into one in ub by a change of prefix, or None."""
    a, b = _unit(canon, ua), _unit(canon, ub)
    if a == b:
        return Decimal(1)
    sa, sb = _scale(a), _scale(b)
    if sa and sb and sa[0] == sb[0]:
        return Decimal(10) ** (sa[1] - sb[1])
    return None


UNIT_RULES = (None, "MCHC", "CO2")   # the tests a unit is read by a rule of its own for (common.unit_for): CO2 for every monovalent ion


def unit_rule(canon):
    """Which of UNIT_RULES a test's units are read by."""
    return "CO2" if canon in common.MONOVALENT else canon if canon == "MCHC" else None


@functools.lru_cache(maxsize=4096)
def exact_form(rule, u):
    """(base, the Decimal that turns a value in unit u into it): exact_factor() of two units, by a test's unit_rule(), is
    None where their bases differ, else the one's Decimal over the other's. To look values up by."""
    u = _unit(rule, u)
    scale = _scale(u)
    return (scale[0], Decimal(10) ** scale[1]) if scale else (("", u), Decimal(1))


def lab_factor(canon, ua, ub):
    """exact_factor, or for a test in TESTS with a molar mass, mass per volume to amount per volume (and back)."""
    f = exact_factor(canon, ua, ub)
    if f is not None or canon not in TESTS or TESTS[canon][2] is None:
        return f
    sa, sb = _scale(_unit(canon, ua)), _scale(_unit(canon, ub))
    if not sa or not sb or {sa[0], sb[0]} != {"mass", "mol"}:
        return None
    m = Decimal(TESTS[canon][2])
    f = Decimal(10) ** (sa[1] - sb[1])
    return f / m if sa[0] == "mass" else f * m


def _key(u):
    return (u if isinstance(u, str) else "").strip().lower().replace(" ", "")


def _num(d):
    return float(d)


def conversions(canon, unit, change=False):
    """{choice: [unit, a, b]} for a series of this canonical test (or None) in this unit: see the docstring.
    change: the values are differences (a temperature change), so nothing with an offset applies."""
    out = {}
    k = _key(unit)
    if k in _WEIGHT:
        have = _WEIGHT[k]
        for choice, shown in WEIGHT_UNITS.items():
            if choice != have:
                out[choice] = [shown, _num(LB_KG if have == "lb" else 1 / LB_KG), 0]
        return out
    if k in _LENGTH:   # #194
        have = _LENGTH[k]
        for choice, shown in LENGTH_UNITS.items():
            if shown != have:
                out[choice] = [shown, _num(IN_CM if have == "in" else 1 / IN_CM), 0]
        return out
    if k in _TEMP:
        have = _TEMP[k]
        if change:
            return out
        for choice, shown in TEMP_UNITS.items():
            if choice == have:
                continue
            # C = (F - 32) x 5/9 = F x 5/9 - 160/9; F = C x 9/5 + 32
            out[choice] = [shown, 5 / 9, -160 / 9] if have == "F" else [shown, 9 / 5, 32]
        return out
    if canon in TESTS:
        conv, si, _ = TESTS[canon]
        for choice, target in (("conventional", conv), ("si", si)):
            if _unit(canon, unit) == _unit(canon, target):
                continue
            f = lab_factor(canon, unit, target)
            if f is not None:
                out[choice] = [target.replace("umol", "µmol"), _num(f), 0]
    return out


def _loinc(s):
    """A series' LOINC code: its own, else its key's ("loinc:<code>|..."), else None."""
    code = str(s.get("loinc") or "").strip() or None
    if not code and isinstance(s.get("key"), str) and s["key"].startswith("loinc:"):
        code = s["key"][6:].split("|", 1)[0].strip() or None
    return code


def _code(s):
    """(#1540) A series' LOINC code for whether two join: its own, else the one lab-aliases.json gives its name, else None."""
    return _loinc(s) or common.loinc_of(_canon(s))


def _canon(s):
    name = str(test_of(s) or "").strip()
    return common.canonical_lab(name, _loinc(s)) or name


def test_of(s):
    """A lab series' test as the records chart it, before name_apart named it for its unit: its name, else (one named so)
    the name it had. What its results' keys (crossmatch.point_key), its drawer rows and Same result find it by."""
    a = s.get(ASKED)
    return a["test"] if isinstance(a, dict) and isinstance(a.get("test"), str) else s.get("name")


TARGETS_MOST = 100   # tests offered as "another test", at most (look.unit_items', unitreview's)


def unit_targets(labs, test, unit, most, skip=()):
    """(#1648) The tests results of test in unit may be said to be ("They're another test"): the first series of each
    name in labs (not a watch's, a visit's Vitals or one name_apart named) other than test and skip, whose unit has
    unit's form or is a power of ten from it (exact_factor; never a molar mass, which is one substance's: needs-a-look 5,
    review M2), by name, at most most: [{"name", "unit"}]."""
    first = {}
    for s in labs:
        if (isinstance(s, dict) and not s.get("watch") and s.get("panel") != "Vitals" and ASKED not in s
                and isinstance(s.get("name"), str) and isinstance(s.get("unit"), str) and s.get("pts")):
            first.setdefault(s["name"], s)
    uk = common.unit_key(unit)
    return sorted(({"name": n, "unit": f["unit"]} for n, f in first.items() if n != test and n not in skip and (
        common.unit_key(f["unit"]) == uk or exact_factor(_canon(f), unit, f["unit"]) is not None)),
        key=lambda t: t["name"].casefold())[:most]


def name_apart(data, choice_of):
    """(needs-a-look 4, #1648) Name each lab series in a unit with no exact conversion to its name's first series' (the
    one annotate joins to: the first with results and a unit) for its unit, "<test> (<unit>)", the unit spelled as the
    first series of that test and unit's form spells it, so every reader charts it apart. Only where the two units' forms
    (common.unit_key) are both something and differ, the two have one code (_code: else two tests, as annotate), there's
    no exact factor (lab_factor: an exact join always wins), and they aren't both weights, temperatures or lengths (_kin);
    a series with results or text results, never a watch's. choice_of(test, code, unit) gives the person's choice
    ({"choice", "to_unit"}, unitchoices.py) or None, asked only for such a series: "alias" made against the chart's unit
    as it is now, where may_alias still holds, leaves the name and marks it ALIAS (annotate joins it by 1); anything else
    names it and marks it ASKED: {"test", "to": the chart's unit, "code", "chosen": "apart" or None (asked again)}.
    Names it gave before are put back first, so naming again gives the same. Returns data."""
    labs = [s for s in data.get("labs") or [] if isinstance(s, dict)]
    for s in labs:   # (again: the names it gave put back first)
        a = s.pop(ASKED, None)
        if isinstance(a, dict) and isinstance(a.get("test"), str):
            s["name"] = a["test"]
        s.pop(ALIAS, None)
    named = lambda s: not s.get("watch") and isinstance(s.get("name"), str) and isinstance(s.get("unit"), str)   # noqa: E731 (annotate's)
    first = {}
    for s in labs:
        if named(s) and isinstance(s.get("pts"), list) and s["pts"]:
            first.setdefault(s["name"], s)
    spelled = {}   # (test, unit_key) -> the unit as its first series of it spells it
    for s in labs:
        f = first.get(s["name"]) if named(s) else None
        if f is None or f is s or not (s.get("pts") or s.get("txt")):
            continue
        p = pair(s, f)
        if p is None or p[1] is not None:
            continue
        code, test = p[0], s["name"]
        said = holds(choice_of(test, code, s["unit"]), _canon(s), s["unit"], f["unit"])
        if said == "alias":
            s[ALIAS] = f["unit"]
            continue
        s[ASKED] = {"test": test, "to": f["unit"], "code": code, "chosen": said}
        s["name"] = f"{test} ({spelled.setdefault((test, common.unit_key(s['unit'])), s['unit'].strip())})"
    return data


def annotate(data):
    """Add "conv" to each lab series that can be shown in another unit, "uk" to each, its unit's comparable form
    (common.unit_key: the page charts a test's series in one unit spelled two ways together, www/js/same.js joinSeries;
    #1102: "10³/µL" and "K/µL" platelets were two), "join" to each in another unit than its name's first series (the
    first imported with results and a unit) has, where it converts to that one exactly (lab_factor), and "unitConv" for
    the units the page assumes itself (clinic weights, in lb). Returns data.
    join is [the first series' unit, a], the value in it being value x a (#1540: 131 g/L of hemoglobin typed in for a
    profile with it in g/dL was a second Hemoglobin chart); only between two whose LOINC codes are the same or that have
    none (a series without one taking the code lab-aliases.json gives its name: _code), as two codes are two tests of
    one name (a urine creatinine in mmol/L beside a serum one in µmol/L): the page shows such a series in the first's
    unit, so it's one chart, unless the person's own unit choice (conv) puts them in one already (www/js/units.js
    applyUnits). The values stay as reported; a unit with no exact conversion is a series of its own, named for its unit
    (name_apart); and (#1648) join [to, 1.0] for a series said to be in the first's unit written another way (ALIAS,
    name_apart), with the first's conv."""
    labs = [s for s in data.get("labs") or [] if isinstance(s, dict)]
    for s in labs:
        s["uk"] = common.unit_key(s.get("unit"))
        c = conversions(_canon(s), s.get("unit"))
        if c:
            s["conv"] = c
        else:
            s.pop("conv", None)
        s.pop("join", None)
    named = lambda s: not s.get("watch") and isinstance(s.get("name"), str) and isinstance(s.get("unit"), str)
    first = {}   # name -> its first series with results' (unit, LOINC code)
    for s in labs:
        if named(s) and isinstance(s.get("pts"), list) and s["pts"]:
            first.setdefault(s["name"], (s["unit"], _code(s)))
    for s in labs:
        to, code = first.get(s["name"], (None, None)) if named(s) else (None, None)
        if to is None or s["uk"] == common.unit_key(to):
            continue
        if code != _code(s):   # another test of one name (a urine creatinine beside a serum one)
            continue
        f = lab_factor(_canon(s), s["unit"], to)
        if f is not None:
            s["join"] = [to, _num(f)]
        elif s.get(ALIAS) and common.unit_key(s[ALIAS]) == common.unit_key(to) and may_alias(_canon(s), s["unit"], to, said=True):
            s["join"] = [to, 1.0]   # (#1648) the person's word: one unit, the values as reported
            c = conversions(_canon(s), to)   # in the person's units as the chart's first is
            if c:
                s["conv"] = c
            else:
                s.pop("conv", None)
    data["unitConv"] = {"lb": conversions(None, "lb")}
    return data


# ---------------------------------------------------------------- a series in this person's units, on the server (#1258)

PART = {"conventional": "lab", "si": "lab", "lb": "weight", "kg": "weight", "F": "temperature", "C": "temperature",
        "cm": "height", "ftin": "height"}   # (units.js UNIT_PART)


def choose(conv, prefs):
    """The conversion this person chose (prefs: the "units" setting) of a series' conv (annotate): (unit, a, b), the
    value in that unit being value x a + b; None where it stays as reported (www/js/units.js ucChoose)."""
    for choice, c in (conv or {}).items() if isinstance(conv, dict) else ():
        if (prefs or {}).get(PART.get(choice)) == choice and isinstance(c, (list, tuple)) and len(c) == 3:
            return c[0], float(c[1]), float(c[2])
    return None


def sig(text):
    """The significant figures a number is written with ("0.50" 2, "120" 3, "<5" 1; 3 where it isn't one), as
    www/js/ranges.js valueRead counts them."""
    m = re.search(r"\d[\d.,']*", re.split(r"[eE]", str(text if text is not None else ""))[0])
    return max(1, len(re.sub(r"\D", "", m.group()).lstrip("0"))) if m else 3


def fmt(x, figures):
    """A converted number to as many significant figures as it was reported with, at least 3 (www/js/units.js ucFmt)."""
    if x == 0:
        return "0"
    return f"{x:.{max(0, min(100, max(3, figures) - 1 - math.floor(math.log10(abs(x)))))}f}"


CHANGES = {"skin_temp"}   # watch metrics that are differences, not values (watch/receiver.py)


GLUCOSE = {"glucose_meter", "glucose_avg", "glucose_min", "glucose_max"}   # in mg/dL, shown in mmol/L by choice (#181)


def annotate_watch(summary):
    """Add "conv" to each watch metric that can be shown in another unit (weights in lb; never a change; blood
    glucose by the lab choice, as lab glucose is)."""
    for m in (summary or {}).get("metrics") or []:
        if isinstance(m, dict):
            canon = "Glucose, Blood" if m.get("key") in GLUCOSE else None
            c = conversions(canon, m.get("unit"), change=m.get("key") in CHANGES)
            if c:
                m["conv"] = c
    if (summary or {}).get("glucose_readings"):   # typed in at home, mg/dL (#224): shown in this person's lab unit too
        summary["glucose_conv"] = conversions("Glucose, Blood", "mg/dL")
    return summary


# ---------------------------------------------------------------- a unit as people write it (#1103)

_SUP = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
_A = re.ASCII   # (\b and the classes as JavaScript reads them)


def _unit_norm(u):
    return re.sub(r"\s+", "", str(u).lower().replace("µ", "u").replace("μ", "u"))


def unit_after(name, unit):
    """(#1695) " (unit)" to follow a lab's name where the server writes it with its unit (the visit summary's PDF), or
    "" where it has no unit or its name ends with that unit in brackets already ("Band neutrophils (%)" in %: said
    once), letter case, spacing and µ/u aside: www/js/util-app.js unitAfter's rule, step for step (tests/fixtures/
    unit-after.json holds the two alike)."""
    u = unit.strip() if isinstance(unit, str) else ""
    n = str(name if name is not None else "").rstrip()
    i = n.rfind("(")
    return f" ({unit})" if u and not (n.endswith(")") and i >= 0 and _unit_norm(n[i + 1:-1]) == _unit_norm(u)) else ""


def said(u):
    """A unit as people write it, the rule www/js/util-app.js unitSaid is for the page, step for step (tests/test_units.py
    holds them to the same answers): the codes reports carry (UCUM) said as on a lab printout, "10*3/uL" and "x10E3/uL"
    as 10³/µL, "mm[Hg]" mmHg, "[in_i]" in, "Cel" °C, "{beats}/min" beats/min, "kg/m2" kg/m², "umol/L" µmol/L; "U/L"
    (enzyme units) kept. Only how it's written: for what the server writes out itself (the visit summary's PDF, a share
    link's measures), never for what's stored or compared."""
    if not isinstance(u, str) or not u:
        return u
    if re.fullmatch(r"cel", u.strip(), re.I | _A):
        return "°C"
    u = re.sub(r"\[deg([FC])\]", lambda m: "°" + m.group(1).upper(), u, flags=re.I | _A)
    u = re.sub(r"\[([^\[\]_]+)(?:_[^\[\]]*)?\]", r"\1", u)   # (#1186) none of them holds an opening one:
    u = re.sub(r"\{([^{}]*)\}", lambda m: m.group(1).replace("_", " "), u)   # linear in a run of "[" or "{"
    u = re.sub(r"(?<![A-Za-z\d.])(?:x\s*)?10\s*(?:\*|\^|e)\s*(-?\d+)", lambda m: "10" + m.group(1).translate(_SUP), u, flags=re.I | _A)
    u = re.sub(r"(?<![A-Za-z])u(?=(?:g|mol|L|l|IU|U|eq|m)\b)", "µ", u, flags=_A)
    return re.sub(r"(?<![A-Za-z])([cm]?m)([23])(?!\d)", lambda m: m.group(1) + m.group(2).translate(_SUP), u, flags=_A)
