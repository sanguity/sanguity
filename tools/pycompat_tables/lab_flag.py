"""lab_flag: a function's name, its arguments as a JSON list, then what 0.4.2's own code gives for them as JSON. A
number is "i5" where Python keeps it whole and "f5.0" where it is a float."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import line, number

CRATE = "records"
UNICODE = "15.0.0"

# (the words of 0.4.2's sets are added from the sets themselves)
SAID = ["", " ", "H", "h", "H*", "*H", "(A)", "[L]", "(H", "H)", "((HH))*", "Critical-High", "Critical  High", "A/H",
        "A/L", "A>", "A<", ">", "<", ">>", "Abnormal!", "HU", "LU", "Y", "Yes", "No", "True", "False", "N", "Final",
        "see note", "2 H", "H 2", "\u4e07/\u03bcL", "\u03bcL", "L\u0130", "\u0130", "H\u0130", "\u212a", "H\xa0",
        "H\n", "\tH", "\u2028L", "- H", "H -", "a_b", "(*)", "*", "low.", "High:", "LOW", "h\u00e9", "mg/dL"]
WORDS = ["H", "L", "HH", "A", "critical", "High", "low", "panic", "off", "scale", "above", "normal", "below", "(", ")",
         "[A]", "*", "-", "/", "mg/dL", "yes", "hu", "abn", "\u03bcL", "significantly", "A/H", "Critical-Low"]
CMPS = ["", "<", "<=", ">", ">="]
NUMBERS = [None, 4, 5, 6, 5.0, 4.999, 5.001, 10, 60, 100, 0, -0.0]


def lines():
    common, csv_labs = _labs.server()
    chance = random.Random("lab_flag")
    known = sorted(set(common._FLAG_WAY) | common._FLAG_NO_WAY | common._FLAG_NEITHER | common._FLAG_CRITICAL)
    said = list(dict.fromkeys(SAID + known + [k.upper() for k in known] + [k.title().replace(" ", "-") for k in known]
                              + [f"({k})*" for k in known]))
    out = []
    for s in said:
        out.append(line("flag_word", [s], common.flag_word(s)))
        out.append(line("flag_known", [s], common.flag_known(s)))
        out.append(line("flag_words", [s.split()], csv_labs._flag_words(s.split())))
    for _ in range(133):
        words = [chance.choice(WORDS) for _ in range(chance.randrange(4))]
        out.append(line("flag_words", [words], csv_labs._flag_words(words)))

    def flags(s, v, lo, hi, cmp, edge):
        args = [s, number(v), number(lo), number(hi), cmp, edge]
        for rule in (common.report_flag, common.kept_flag):
            out.append(line(rule.__name__, args, rule(s, v, lo, hi, cmp, edge)))

    # the one rule at each side of each limit
    for lo, hi, edge in ((None, 5, ""), (None, 5, "<"), (5, None, ""), (5, None, ">"), (5, 10, ""), (5, 5, ""),
                         (None, None, "")):
        for v in (None, 4, 5, 5.0, 6, 10, 11):
            for cmp in CMPS:
                flags("", v, lo, hi, cmp, edge)
    # each printed flag, with a value above, inside and without a range
    for s in said:
        for v, lo, hi in ((11, 5, 10), (7, 5, 10), (4, 5, 10), (None, None, None)):
            flags(s, v, lo, hi, "", "")
    for _ in range(200):
        flags(chance.choice(said), chance.choice(NUMBERS), chance.choice(NUMBERS), chance.choice(NUMBERS),
              chance.choice(CMPS), chance.choice(["", "<", ">"]))
    return out
