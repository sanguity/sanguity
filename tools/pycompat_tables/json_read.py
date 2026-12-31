"""json_read: 400 texts, each a JSON string, then what json.loads makes of it: `!` where it raises, else four more
cells. The first is a JSON string holding json.dumps() of the value, every lone surrogate in it made U+FFFD (as a Rust
string must have it); the second 1 where one was, else 0; the third a JSON array of the floats' texts left in the
value, in order, as parse_float was given them (NaN and Infinity are no parse_float's); the fourth 1 where
object_pairs_hook was given an object's key twice, the keys made U+FFFD as above first, else 0."""
import json, random, re

CRATE = "pycompat"
ROWS = 400
SURROGATE = re.compile("[\ud800-\udfff]")

GOOD_AND_BAD = [
    # whole numbers and floats
    "0", "-0", "-0.0", "0.0", "5", "5.0", "-1", "1E2", "1E5", "1e2", "1e+2", "1e-2", "1.5e300", "1e400", "-1e400",
    "1e-400", "-1e-400", "0e999999999999999999999", "1e999999999999999999999", "2.0", "2.50", "100.000", "1E+05",
    "0.1", "1e16", "1e-5", "12345678901234567890", "-12345678901234567890", "123456789012345678.9",
    "9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809",
    "9007199254740993", "9007199254740993.0", "2.2250738585072011e-308", "4.9e-324", "1.7976931348623159e308",
    "9" * 4300, "-" + "9" * 4300, "1" * 4301, "-" + "1" * 4301, "[" + "1" * 4301 + "]",
    "1." + "0" * 5000, "1" * 4301 + ".0", "1" * 4301 + "e0",
    "01", "00", "-01", "1.", ".5", "-.5", "+1", "1e", "1e+", "1.e5", "1.5.5", "--1", "-", "- 1", "0x1", "1_000",
    "1,5", "\u0661", "1\u0661", "1.\u0661", "Infinity", "-Infinity", "NaN", "-NaN", "+Infinity", "infinity", "inf",
    "nan", "NAN", "Inf", "-Inf", "Infinit", "NaNa", "[NaN, Infinity, -Infinity]", '{"a": NaN}',
    # words
    "true", "false", "null", "True", "None", "tru", "nul", "truex", "true false", "undefined",
    # objects and arrays
    "[]", "{}", "[ ]", "{ }", "[1]", "[1,2]", "[1, [2, [3]]]", '{"a":1}', '{"a" : 1 , "b" : [ ] }',
    '{"a":1,"a":2}', '{"a":1,"b":2,"a":3}', '{"a":1.5,"b":2.0,"a":3}', '{"a":1,"b":2,"a":3.50}',
    '{"b":1,"a":{"b":1,"b":2}}', '{"":0,"":1}', '{"a":"x","A":"y"}', '{"\\u0061":1,"a":2}',
    "[1,]", "[,1]", "[1,,2]", "[,]", '{"a":1,}', "{,}", '{,"a":1}', "[1 2]", '{"a" 1}', '{"a":}', '{"a"}', "{a:1}",
    "{1:2}", "{null:1}", "{'a':1}", "['a']", "[1}", '{"a":1]', "[", "{", "]", "}", '{"a":', '{"a', "[1", "[1,",
    "[]]", "{}}", "[][]", "{} {}", "1 2", ":", ",", '"a":1',
    # nothing, and what may stand around a value
    "", " ", "\n", " 1 ", "\t\n\r 1 \t\n\r", " \t[ \r\n1 \t, \n2 ]\r ", '{\n\t"a"\r:\n1\n}',
    "\x0b1", "1\x0b", "\x0c1", "1\x0c", "\xa01", "1\xa0", "[\xa01]", "\x1c1", "1\x1f", "\x851", "\u20281", "1\u3000",
    "1\x00", "\x001", "\ufeff", "\ufeff1", "\ufeff{}", "1\ufeff", " \ufeff1", "[\ufeff]", "// a\n1", "/* a */1",
    "1 # a",
    # strings
    '""', '"a"', '"a b"', '"\\"\\\\\\/\\b\\f\\n\\r\\t"', '"\\a"', '"\\x41"', '"\\v"', '"\\0"', '"\\\'"', '"\\U0041"',
    '"\\u0041"', '"\\u00e9"', '"\\u00E9"', '"\\uFfFf"', '"\\u0000"', '"\\u001f"', '"\\u007f"', '"\\u12"', '"\\u123"',
    '"\\u123g"', '"\\u+123"', '"\\u 123"', '"\\u1_23"', '"\\u-123"', '"\\uzzzz"', '"\\u\u0661\u0662\u0663\u0664"',
    '"\\u00412"', '"\\', '"\\"', '"a', "'a'", '"a"b', '"a" "b"', '"\t"', '"a\tb"', '"\n"', '"\r"', '"\x00"',
    '"\x1f"', '"\x20"', '"\x7f"', '"\x85"', '"\u2028\u2029"', '"\xe9\u4e2d\U0001f600"', '"\ufeff"', '"\ufffd"',
    '{"a\tb":1}',
    # pairs and lone surrogates
    '"\\ud83d\\ude00"', '"\\uD800\\uDC00"', '"\\udbff\\udfff"', '"\\ud800"', '"\\udc00"', '"\\udfff"',
    '"\\ud800x"', '"x\\ud800"', '"\\ud800\\ud800"', '"\\udc00\\ud800"', '"\\ud800\\ud800\\udc00"',
    '"\\ud800\\udc00\\udc00"', '"\\ud800\\u0041"', '"\\ud800\\n"', '"\\ud800 \\udc00"', '"\\ud800\\\\udc00"',
    '"\\ud800\\u"', '"\\ud800\\udc0"', '"\\ud800\\uzzzz"', '"\\ud800\\U dc00"', '["\\ud800", "a"]',
    '{"\\ud800":1}', '{"\\ud800":1,"b":2,"\\udc00":3}', '{"\\ud800":1,"\\ufffd":2}', '{"a":"\\ud800","a":1}',
    '{"a":["\\udc00"],"a":[]}', '{"a":{"b":["\\udc00"]}}',
    # a key twice, deep among others that aren't
    '[1,[{"x":[{"k":1,"k":1}]}],{"k":2}]',
]

ATOMS = ["0", "-0", "-0.0", "1", "5.0", "1E2", "-7", "1e400", "NaN", "-Infinity", "true", "false", "null",
         "123456789012345678901", "0.000001", "3.140", '""', '"a"', '"\\u00e9"', '"\xe9\u4e2d"', '"\\ud800"',
         '"\\ud83d\\ude00"', '"\\n"', '"\x7f"']
KEYS = ['"a"', '"b"', '"c"', '""', '"\\u0061"', '"\\udc00"', '"\ufffd"', '"10"', '"9"', '"\U0001f600"', '"\uffff"']
BREAKERS = ['"', "\\", ",", ":", "[", "]", "{", "}", " ", "0", "1", ".", "e", "-", "+", "u", "d", "N", "\t", "\x0b"]


def generated(chance, depth=0):
    space = lambda: chance.choice(["", "", "", " ", "\n", "\t", "\r "])
    kind = chance.randrange(4 if depth < 4 else 2)
    if kind < 2:
        return space() + chance.choice(ATOMS) + space()
    if kind == 2:
        return "[" + ",".join(generated(chance, depth + 1) for _ in range(chance.randrange(4))) + space() + "]"
    return "{" + ",".join(space() + chance.choice(KEYS) + space() + ":" + generated(chance, depth + 1)
                          for _ in range(chance.randrange(5))) + space() + "}"


def texts():
    chance = random.Random("json_read")
    found = dict.fromkeys(GOOD_AND_BAD)
    while len(found) < ROWS:
        text = generated(chance)
        if chance.randrange(3) == 0:   # one character taken out, put in or changed
            at = chance.randrange(len(text))
            what = chance.randrange(3)
            text = text[:at] + ("" if what == 0 else chance.choice(BREAKERS)) + text[at + (what != 1):]
        found[text] = None
    return list(found)


class Written(float):
    def __new__(cls, text):
        value = super().__new__(cls, text)
        value.text = text
        return value


def floats(value):
    if isinstance(value, Written):
        return [value.text]
    if isinstance(value, dict):
        value = list(value.values())
    return [text for part in value for text in floats(part)] if isinstance(value, list) else []


def mended(text):
    """(json.dumps of what loads makes of text, whether a lone surrogate was in it, its floats' texts, whether an
    object held a key twice)"""
    found = []
    repeated = []

    def mend(value):
        if isinstance(value, str):
            value, count = SURROGATE.subn("\ufffd", value)
            found.extend([True] * count)
        elif isinstance(value, list):
            value = [mend(part) for part in value]
        return value

    # the hook sees every object's pairs, those a later one of the same key replaces too
    def pairs(items):
        out = {mend(key): mend(value) for key, value in items}
        if len(out) != len(items):
            repeated.append(True)
        return out

    value = mend(json.loads(text, object_pairs_hook=pairs, parse_float=Written))
    return json.dumps(value), bool(found), floats(value), bool(repeated)


def line(text):
    try:
        written, lone, decimals, repeated = mended(text)
    except ValueError:
        return json.dumps(text) + "\t!"
    return "\t".join([json.dumps(text), json.dumps(written), "01"[lone], json.dumps(decimals), "01"[repeated]])


def lines():
    return [line(text) for text in texts()]
