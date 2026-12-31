"""float_text: a string as a JSON string, a tab, float() of it as the float's 16 hex digits, or ! where Python refuses
it. The named strings first, then drawn ones, none twice."""
import json, random, struct

CRATE = "pycompat"
UNICODE = "15.0.0"   # which characters are spaces and digits
COUNT = 300
# every character isspace() takes
SPACES = ("\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008"
          "\u2009\u200a\u2028\u2029\u202f\u205f\u3000")
ZEROS = (0x30, 0x660, 0x6F0, 0x966, 0xE50, 0xFF10, 0x1D7CE, 0x1E950, 0x11F50, 0x1E4F0)   # the last two new in 15.0
NAMED = (
    "0", "-0", "-0.0", "+1", "5", "5.0", "1E2", "1e-05", "1e+16", ".5", "5.", "-.5e-3", "12345678901234567890",
    "0.1000000000000000055511151231257827", "1e400", "-1e400", "1e-400", "-1e-400", "4.9e-324", "2.4e-324",
    "1.7976931348623159e308", "9007199254740993", "0" * 400 + "1", "1" + "0" * 400 + "e-400", "1e0000000000000000001",
    "1e999999999999999999999", "0e999999999999999999999",
    "inf", "-inf", "+Infinity", "INFINITY", "iNf", "nan", "-nan", "+NaN", "infinit", "infinityy", "in_f", "nan(1)",
    "1_000", "1_000.000_1e1_0", "1__0", "_1", "1_", "1_.5", "1._5", "1_e5", "1e_5", "+_1", "-_1", "1_ ", " _1",
    "0_0", "n_an", "1_000_000", "\uff11_\uff10", "1\xa0_0",
    "", " ", ".", "e5", "1e", "1e+", "+", "-", "+-1", "--1", "1 2", "1. 5", "- 1", "0x10", "1,5", "1.5.0", "1d5",
    "1f", "True", "None", "１．５", "\uff49\uff4e\uff46", "\u0131nf", "\u00bd", "\u00b2", "1\u00b2", "\u216b",
    "\u2212" "1", "1\x00", "\x001", "1\x7f", "1\u200b", "\ufeff1", "1\u0301", "\U00011f501", "\u0661.\u0665e\u0661",
)


def parsed(text):
    try:
        return struct.pack(">d", float(text)).hex()
    except ValueError:
        return "!"


def lines():
    rng = random.Random(1)
    texts = list(NAMED)
    # each space before, after and inside a number: float() does not take U+001C to U+001F, unlike strip()
    for space in SPACES:
        texts += [space + "1.5", "1.5" + space, "1" + space + "5"]
    # spaces that are ASCII and not, together
    texts += ["\x1c\xa0" "1", "\xa0\x1c" "1", "\xa0 \t-2.5e1\u3000\n"]
    seen = dict.fromkeys(texts)
    while len(seen) < COUNT:
        zero = rng.choice(ZEROS)

        def digits():
            return "".join(chr(zero + rng.randrange(10)) for _ in range(rng.randrange(1, 9)))

        text = rng.choice(("", "", "-", "+")) + digits()
        if rng.randrange(2):
            text += "." + digits()
        if rng.randrange(3) == 0:
            text += rng.choice("eE") + rng.choice(("", "-", "+")) + digits()[:3]
        if rng.randrange(3) == 0:   # one odd character somewhere
            at = rng.randrange(len(text) + 1)
            text = text[:at] + rng.choice("__ .e+-x" + SPACES) + text[at:]
        seen[text] = None
    return [f"{json.dumps(text)}\t{parsed(text)}" for text in seen]
