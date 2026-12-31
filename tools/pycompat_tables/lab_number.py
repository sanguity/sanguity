"""lab_number: a function's name, its arguments as a JSON list, then what 0.4.2's own code gives for them as JSON. A
number is "i5" where Python keeps it whole and "f5.0" where it is a float."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import MODES, NUMBERS, line, number

CRATE = "records"
UNICODE = "15.0.0"

BOUNDS = ["", "<", ">", "<=", ">=", "=<", "=>", "\u2264", "\u2265", "< =", "> OR = ", "< or =", "<Or=", "> or ", "< o",
          "= <", "=\xa0>", "=", "==", "<<", "~", "\u2264 =", " < ", "\x1f<", "\n>"]
BEFORE = ["", " ", "\t", "\xa0", "\u2028", "\x1c ", "\n", "x", "("]
AFTER = ["", " ", "mg/dL", " mg/dL", " H", "H", " of 3", "+ casts", " or 90", " x10^3", "\n", " \n", " a\nb", "\nmg",
         " mg\n", " mg\n\n", "\xa0g/L", "%", ".", ",", "'", ".x", "\u0663", ".\u0663", "e", "e3 g", " 5", "-5", "..5",
         "\r\nH"]
PIECES = ["1", "2", "0", "34", "567", ".", ",", "'", "\xa0", "\u202f", " ", "e", "E", "+", "-", "\u0663", "x", "<", "=",
          "or"]


def made(chance, most=10):
    return "".join(chance.choice(PIECES) for _ in range(chance.randrange(most)))


def cells():
    chance = random.Random("lab_number")
    out = list(NUMBERS)
    out += [b + n for b in BOUNDS for n in ("15", "0,500", " 4,5 ")]
    out += [a + "5" + z for a in BEFORE for z in ("", " g/L")]
    out += [chance.choice(["", "<", "> "]) + n + z for n in ("5", "4,5", "1.5e3", "1\xa0234") for z in AFTER]
    out += [chance.choice(BOUNDS) + chance.choice(NUMBERS[:-2]) + chance.choice(AFTER) for _ in range(200)]
    out += [made(chance) for _ in range(300)]
    return list(dict.fromkeys(out))


def lines():
    common, csv_labs = _labs.server()
    out = []
    for s in cells():
        for mode in MODES:
            out.append(line("number_text", [s, mode], number(common.number_text(s, mode))))
        out.append(line("comparator", [s], common.comparator(s)))
        m = csv_labs._VALUE_RE.match(s)
        parts = None if not m else [m.group(1) or "", m.group(2), m.group(3), m.start(3) == m.end(2)]
        out.append(line("value_parts", [s], parts))
        out.append(line("decimal_mark", [s], csv_labs._decimal_mark(s)))
        out.append(line("grouped", [s], bool(csv_labs._GROUPED.fullmatch(s))))
        out.append(line("numbers", [s], csv_labs._NUMBERS.findall(s)))
    return out
