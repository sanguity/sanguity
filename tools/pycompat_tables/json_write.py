"""json_write: a value, as a JSON string holding the JSON it is read from, then json.dumps() of it under each of the
eight mixes of ensure_ascii, sort_keys and compact separators, each output as a JSON string. The mixes are counted
0 to 7: ascii is off in 4 to 7, sort_keys on in the odd ones, compact on in 2, 3, 6 and 7."""
import json, random, struct

CRATE = "pycompat"
ROWS = 200
STYLES = [dict(ensure_ascii=not n & 4, sort_keys=bool(n & 1), separators=(",", ":") if n & 2 else None)
          for n in range(8)]

# every character that is written another way somewhere, and keys whose order differs by UTF-16 units
CHARS = ([chr(point) for point in range(0x20)] +
         ['"', "\\", "/", " ", "'", "a", "b", "A", "0", "~", "\x7f", "\x80", "\x85", "\xa0", "\xe9", "\u0301",
          "\u200b", "\u2028", "\u2029", "\u0378", "\ud7ff", "\ue000", "\ufeff", "\ufffd", "\uffff", "\U00010000",
          "\U0001f600", "\U0010ffff"])

FIXED = [
    None, True, False, 0, -1, 5, 2**63 - 1, -2**63, 2**63, -2**63 - 1, 10**30, int("9" * 4300),
    0.0, -0.0, 5.0, 0.1, 1e16, 1e-05, 1e300, 5e-324, float("inf"), float("-inf"), float("nan"), "",
    "".join(CHARS), [], {}, [[]], [{}], {"": []}, {"a": {}}, [1, [2.5, ["x", None]], {"k": [True, False]}],
    {"b": 1, "a": 2, "B": 3, "aa": 4, "": 5, "10": 6, "9": 7},
    {"\U00010000": 1, "\uffff": 2, "\ue000": 3, "\xe9": 4, "z": 5, "e\u0301": 6},
    {"x": {"b": [{"d": 1, "c": 2}], "a": 1.0}, "a": "\x7f\u2028"},
    {char: index for index, char in enumerate(reversed(CHARS))},
]


def text(chance):
    return "".join(chance.choice(CHARS) for _ in range(chance.choice([0, 1, 1, 2, 3, 6])))


def value(chance, depth=0):
    kind = chance.randrange(9 if depth < 3 else 6)
    if kind == 0:
        return chance.choice([None, True, False])
    if kind == 1:
        return chance.randrange(-10**6, 10**6) if chance.randrange(3) else chance.randrange(-10**25, 10**25)
    if kind == 2:
        return struct.unpack(">d", struct.pack(">Q", chance.getrandbits(64)))[0]
    if kind == 3:
        return round(chance.uniform(-1000, 1000), chance.randrange(5))
    if kind in (4, 5):
        return text(chance)
    if kind == 6:
        return [value(chance, depth + 1) for _ in range(chance.randrange(4))]
    return {text(chance): value(chance, depth + 1) for _ in range(chance.randrange(6))}


def values():
    chance = random.Random("json_write")
    return FIXED + [value(chance) for _ in range(ROWS - len(FIXED))]


def lines():
    return ["\t".join(json.dumps(part) for part in [json.dumps(v)] + [json.dumps(v, **style) for style in STYLES])
            for v in values()]
