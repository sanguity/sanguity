"""split_for: a function's name, its arguments as a JSON list, then what 0.4.2's common._split_for gives: every lab of
lab-aliases.json (and the tests with a rule of their own) by units of amount or of count."""
from pycompat_tables import _labs
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

COUNTS = [
    "K/uL", "k/cmm", "K/cumm", "Tho/cmm", "Thou/cmm", "thou/uL", "Mil/cmm", "M/cmm", "M/cu.mm", "10^3/mm3",
    "x10^3/mm^3", "10*6/mm\u00b3", "10^3/cmm", "/mm3", "cells/cumm", "x10E3/uL", "10*3/uL", "10\u00b3/\u00b5L",
    "x10^6/uL", "Thousand/uL", "thous/uL", "tho/uL",
]
AMOUNTS = ["mmol/L", "mEq/L", "MEQ / L", "umol/L", "\u00b5mol/L", "nmol/L", "mg/dL", "gm/dL", "%", "seconds", "secs",
           "mm[Hg]", "iu/l", ""]


def lines():
    common, _ = _labs.server()
    out = []
    for canon in [*common.lab_defs(), "", "Sodium", "mchc"]:
        for unit in COUNTS + AMOUNTS:
            out.append(line("split_for", [canon, unit], common._split_for(canon, unit)))
    return out
