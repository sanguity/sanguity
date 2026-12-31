"""lab_range: a function's name, its arguments as a JSON list, then what 0.4.2's own code gives for them as JSON. A
number is "i5" where Python keeps it whole and "f5.0" where it is a float."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import MODES, NUMBERS, line, number

CRATE = "records"
UNICODE = "15.0.0"

NAMED = [
    "3.5 - 5.1", "70\u201399", "70\u201499", "10 to 40", "10TO40", "10to 40", "10 to40", "10 tox", "10 to_", "5to10",
    "5..10", "5...10", "1-5", "1 - -5", "1--5", "5-3", "5-5", "1,000-2,000", "1.000-2.000", "5,0 - 10,0",
    "0,500-1,250", "5.0E3-1.0E4", "<1.0E4", "3.5-5.1 mg/dL", " 65-99mg/dL ", "3.5 -", "- 5", "135 - 145 mmol/L",
    "<=5", "=<5", "\u2264 5", "< OR = 5", "less than or equal to 5", "LESS THAN OR EQUAL TO 5", "up to 5", "upto 5",
    "up  to5", ">=60", "=>60", "\u2265 60", "> OR = 60", "greater than or equal to 60", "more than or equal to 60",
    "<5", "less than 5", "le\u017f\u017f than 5", "lessthan 5", "less than5", "less than or 5", "under 5", "under5",
    "below 5", ">60", "greater than 60", "more than 60", "over 60", "overt 60", "above 60", "<130 mg/dL",
    "> OR = 60 mL/min/1.73m2", "< or 5", "<", ">=", "< x", "<0,500", "<1,250", "<=100", "<100", "up to 100",
    ">= 60", "> 60", "See note", "Negative", "", " ", "adult 0-4", "(0-4)", "[0-4]", "( 0 - 4 )", "(0-4]", "((0-4))",
    "([0-4])", "(a) (b)", "()", "(", ")", "[]", "(\n0-4\n)", "[ <5 ]", "(0-4) g", "1'000 - 2'000", "1\xa0000-2\xa0000",
    "\x1f1-2\x1f", "1-2\u0663", "1\u0663-2", "1.5e3\u0663 - 2", "-5 - -1", "+1-+2", ".5-.9", ",5 to ,9",
    "1E999-2E999", "< 1E999",
]
WORDS = ["<", ">", "=", "or", "OR", "\u2264", "\u2265", "less", "Less", "le\u017fs", "than", "or", "equal", "to", "To",
         "up", "greater", "more", "under", "below", "over", "above", "-", "\u2013", "..", "mg", "(", ")", "[", "]"]
VALUES = ["1", "5", "10", "4,5", "0,500", "1,250", "2.000", "1.234,5", "60", "1e3", "\u0663"]
SPACE = ["", " ", "  ", "\xa0", "\t", "\n", "\u2009"]


def made(chance):
    return "".join(chance.choice(WORDS if chance.randrange(2) else VALUES) + chance.choice(SPACE)
                   for _ in range(chance.randrange(1, 8)))


def shaped(chance):
    """A range, or nearly one"""
    a, b = chance.choice(VALUES), chance.choice(VALUES)
    gap = lambda: chance.choice(SPACE)   # noqa: E731
    if chance.randrange(2):
        return gap() + a + gap() + chance.choice(["-", "\u2013", "\u2014", "..", "to", "TO"]) + gap() + b + gap()
    word = chance.choice(["<", ">", "< =", "> or =", "=<", "=>", "\u2264", "\u2265", "less than", "up to",
                          "greater than or equal to", "more than", "under", "below", "over", "above",
                          "less than or equal to", "more than or equal to", "greater than"])
    if chance.randrange(3) == 0:
        word = word.replace(" ", chance.choice(SPACE))
    return gap() + word + gap() + a + gap() + chance.choice(["", "mg/dL", "x"])


def texts():
    chance = random.Random("lab_range")
    out = list(NAMED)
    out += ["<" + n for n in NUMBERS[:-2]] + [n + "-" + n for n in NUMBERS[:40]]
    out += [shaped(chance) for _ in range(233)]
    out += [made(chance) for _ in range(167)]
    return list(dict.fromkeys(out))


def lines():
    common, csv_labs = _labs.server()
    out = []
    for s in texts():
        out.append(line("bare_range", [s], csv_labs._bare_range(s)))
        # (the same whatever a comma is, which the Rust's test holds it to)
        out.append(line("range_part", [s], list(common.range_part(s))))
        for mode in MODES:
            lo, hi, edge = common.range_text(s, mode)
            out.append(line("range_text", [s, mode], [number(lo), number(hi), edge]))
    # the edge of limits read from the text, or given beside it
    chance = random.Random("lab_range edge")
    for s in texts():
        mode = chance.choice(MODES)
        lo, hi, _ = common.range_text(s, mode)
        other = chance.choice([None, 5, 5.0, 60, 100, 0, -0.0, 4.5])
        for low, high in dict.fromkeys([(lo, hi), (other, None), (None, other), (lo, None), (None, hi)]):
            out.append(line("range_edge", [s, number(low), number(high), mode],
                            common.range_edge(s, low, high, mode)))
    for s, limit in (("<0", -0.0), (">5", 5.0), ("<100", 100), ("<=100", 100), ("<5", 4)):
        out.append(line("range_edge", [s, None, number(limit), None], common.range_edge(s, None, limit)))
        out.append(line("range_edge", [s, number(limit), None, None], common.range_edge(s, limit, None)))
    return out
