"""py_str: a value, as a JSON string holding the JSON it is read from, then str() of it, as a JSON string."""
import json, random, struct, unicodedata

CRATE = "pycompat"
UNICODE = "15.0.0"
ROWS = 600

# what repr() writes another way, or could: controls, quotes, spaces, what prints nothing, what Unicode 15.0 lacks
# (and a later one has), and the edges of \x, \u and \U
CHARS = ([chr(point) for point in range(0x21)] +
         ["'", '"', "\\", "a", "Z", "~", "\x7f", "\x80", "\x85", "\x9f", "\xa0", "\xa1", "\xad", "\xe9", "\xff",
          "\u0100", "\u0301", "\u0378", "\u1680", "\u200b", "\u200d", "\u2028", "\u2029", "\u202f", "\u2ffc",
          "\u3000", "\u1c89", "\ue000", "\ufeff", "\ufffd", "\uffff", "\U00010000", "\U0001f600", "\U0001f6dc",
          "\U0002ebf0", "\U000e0001", "\U000f0000", "\U0010ffff"])

FIXED = [
    None, True, False, 0, -1, 10**30, -2**63, 0.0, -0.0, 5.0, 1.5, 1e16, 1e-05, float("inf"), float("-inf"),
    float("nan"), "", "a", "it's", 'say "x"', "'\"", "\\", "\n", "\x7f", "\u200b", "\u0378", [], {}, [""], [None],
    [True, False, 1, 1.0, -0.0, "1"], ["x", "it's"], ['say "x"'], ["both '\""], {"a": 1.5},
    {"it's": 'say "x"', "'\"": "\\'"}, [[1, [2, []]], {"a": {}, "b": [{}]}], {"b": None, "a": [float("nan")]},
    ["\x7f", "\u200b", "\u0378", "\xa0", "\xad", "\u1c89", "\U0001f600", "\U000e0001"], {"\x00\t": "\r\n\x1f"},
    "".join(CHARS), ["".join(CHARS)], ["".join(c for c in CHARS if c != "'")], {"".join(CHARS): 0},
] + [[char] for char in CHARS]


def text(chance):
    def char():
        if chance.randrange(4):
            return chance.choice(CHARS)
        point = chance.randrange(0x110000 - 0x800)   # any character but a surrogate
        return chr(point if point < 0xD800 else point + 0x800)
    return "".join(char() for _ in range(chance.choice([0, 1, 1, 2, 3, 8, 40])))


def value(chance, depth=0):
    kind = chance.randrange(9 if depth < 3 else 6)
    if kind == 0:
        return chance.choice([None, True, False])
    if kind == 1:
        return chance.randrange(-10**20, 10**20)
    if kind == 2:
        return struct.unpack(">d", struct.pack(">Q", chance.getrandbits(64)))[0]
    if kind in (3, 4, 5):
        return text(chance)
    if kind == 6:
        return [value(chance, depth + 1) for _ in range(chance.randrange(5))]
    return {text(chance): value(chance, depth + 1) for _ in range(chance.randrange(5))}


def values():
    if unicodedata.unidata_version != UNICODE:
        raise RuntimeError(f"py_str needs the Python with Unicode {UNICODE}")
    chance = random.Random("py_str")
    return FIXED + [value(chance) for _ in range(ROWS - len(FIXED))]


def lines():
    return [json.dumps(json.dumps(v)) + "\t" + json.dumps(str(v)) for v in values()]
