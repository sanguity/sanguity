"""resolve_name: the name, the unit, the lab, the series there are as [name, unit] in the order added, and the names
read as reported, as a JSON list; then what 0.4.2's common.resolve_name gives."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

UNLISTED = ["Zorb", "zorb", "ZORB", "Zorb Ratio", "", " ", "Glucose ", "\u0130ron", "i\u0307ron", "\u039f\u03a3",
            "\u03bf\u03c2", "\u03bf\u03c3", "stra\u00dfe", "STRASSE"]
UNITS = ["", "g/dL", "gm/dL", "g/L", "mg/dL", "mmol/L", "mEq/L", "K/uL", "K/cmm", "10^3/mm3", "Tho/cmm", "M/uL", "%",
         "seconds", "sec", "U/L", "IU/L"]
ORGS = ["Northfield Lab", "", "Northfield Clinic (East)"]


def lines():
    common, _ = _labs.server()
    chance = random.Random("resolve_name")
    defs = common.lab_defs()
    some = [*common.MONOVALENT, "MCHC", "Hemoglobin", "Platelet Count", "ALT", "Glucose, Blood", "Calcium"]
    some = sorted(c for c in some if c in defs) + chance.sample(list(defs), 10)
    names = UNLISTED + [a for c in some for a in [c] + defs[c].get("aliases", [])]
    out = []

    def cased(name):
        return chance.choice([name, name, name.upper(), name.lower(), name.title()])

    def resolve(name, unit, org, series, reported=()):
        with common.as_reported(reported):
            got = common.resolve_name(name, unit, org, {n: {"unit": u} for n, u in series})
        out.append(line("resolve", [name, unit, org, series, list(reported)], got))

    for unit in ("", "g/dL", "mmol/L"):
        for held in ("", "g/dL"):
            resolve("Hemoglobin", unit, "Northfield Lab", [["Hemoglobin", held]])
            resolve("HGB", unit, "Northfield Lab", [["Hemoglobin", held]])
    resolve("zorb", "mg", "x", [["Zorb", "g"], ["ZORB", "mg"]])
    resolve("zorb", "mg", "x", [["ZORB", "mg"], ["Zorb", "g"], ["ZORB", "kg"]])
    for _ in range(2400):
        canon = chance.choice(some)
        name = cased(chance.choice(names if chance.randrange(3) else [canon] + defs[canon].get("aliases", [])))
        series = [[cased(chance.choice([canon, canon, name, chance.choice(names)])), chance.choice(UNITS)]
                  for _ in range(chance.randrange(5))]
        reported = [common.name_norm(chance.choice([name, name, chance.choice(names)]))] if chance.randrange(5) == 0 else []
        resolve(name, chance.choice(UNITS), chance.choice(ORGS), series, reported)
    return list(dict.fromkeys(out))
