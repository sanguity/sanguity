"""json_files: what is done, its arguments as a JSON list, then what 0.4.2's importers/common gives:

  cost_file  a fixture's path: json_cost of the file (the recorder's own recordings, thousands of files, are left out)
  cost       a text: json_cost_bytes of its UTF-8
  words      a text: str() of what json_loads raises on it, or null where it is read
  finite     a text, "float" or "decimal" for parse_float: with finite_json, [json.dumps of the value, how many numbers
             were left out]

No text has a comma before a closing bracket: 3.13 says that in other words than 3.12."""
import decimal, glob, json, os, random, sys

CRATE = "records"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ATOMS = ["0", "1", "-7", "2.50", "1e400", "-1e400", "NaN", "Infinity", "-Infinity", "true", "false", "null", '""',
         '"a"', '"\\u0041"', '"\\u00ff"', '"\\u0100"', '"\\u1000"', '"\\u0000"', '"\\ud83d\\ude00"', '"\u00e9"',
         '"\u0100"', '"\u4e2d"', '"\U0001f600"', '"\\"u0100"', '"\\\\u0100"']
KEYS = ['"a"', '"b"', '"k1"', '"k2"', '""', '"\u00fc"']
WORDS = [
    "", " ", "\n", "x", "[", "]", "{", "}", "[1, 2, 3 4]", "[1", "[1,", "[1 2]", "[,1]", "[1,,2]", "{1:2}", "{'a':1}",
    '{"a" 1}', '{"a":}', '{"a"}', '{"a":1 "b":2}', '{"a":', '{"a', '{"a":1', "[1}", '{"a":1]', "1 2", "[]]", "{}x",
    '"a', '"', '"a\tb"', '"a\nb"', '"\x00"', '"\x1f"', '"\x20"', '"\\', '"a\\', '"\\a"', '"ab\\x41"', '"\\u12"', '"\\u12g4"', '"\\u"',
    '"\\u123', '"\\u1234', '"\\ud800\\u12', '"\\ud800\\u12g4"', '"\\ud800\\uzzzz" ', '"\u00e9\u00e9\\q"',
    '["\u4e2d\u4e2d", x]', '{\n "a": 1,\n "b": tru\n}', "[\n1,\n2\n3\n]", "\ufeff{}", "\ufeff", "nul", "truex", "-",
    "- 1", "+1", "01", "1.", ".5", "1e", "-NaN", "Infinit", "[-]", '{"\u00e9":1, "b" 2}', "9" * 4301,
    "-" + "9" * 5000, "[" + "9" * 4301 + "]", '{"a":' + "9" * 4300 + "}", "[9" * 2, "[" * 100 + "]" * 100,
    "[" * 101 + "]" * 101, "[" * 101, '{"a":' * 101, "x" + "[" * 101, '["' + "[" * 200 + '"]', '"\\' + '"[[[',
    "[" * 101 + "9" * 5000,
]
FINITE = [
    '{"a":NaN,"a":1}', "NaN", "Infinity", "-Infinity", "[NaN, Infinity, -Infinity, 1]", "1e999", "-1e999", "1e308",
    "1.5", "2.50", "1E+2", "1e-999", "1" * 309, "1" * 310, "-" + "1" * 309, "-" + "1" * 310, "9" * 308, "1" * 311,
    "1" * 5000, "-" + "1" * 5000, "[" + "1" * 5000 + ",2]", str(2 ** 1024 - 2 ** 970), str(2 ** 1024 - 2 ** 970 - 1),
    '{"a":{"b":1e999},"a":2}', '{"x":[1e999,"1e999"]}', "123456789012345678901234567890",
]


def generated(chance, depth=0):
    kind = chance.randrange(4 if depth < 4 else 2)
    if kind < 2:
        return chance.choice(ATOMS)
    gap = chance.choice(["", "", " ", "\n"])
    if kind == 2:
        return "[" + ("," + gap).join(generated(chance, depth + 1) for _ in range(chance.randrange(4))) + "]"
    return "{" + ",".join(gap + chance.choice(KEYS) + ":" + generated(chance, depth + 1)
                          for _ in range(chance.randrange(5))) + "}"


def broken(chance):
    """A made text with one character taken out, put in or changed, none a comma before a closing bracket"""
    while True:
        text = generated(chance)
        at = chance.randrange(len(text))
        put = chance.choice(["", '"', "\\", ":", "[", "]", "{", "}", " ", "0", ".", "e", "-", "u", "x", "\t"])
        text = text[:at] + put + text[at + chance.randrange(2):]
        closed = "".join(text.split())
        if ",]" not in closed and ",}" not in closed:
            return text


def fixtures():
    found = []
    for end in ("json", "ndjson", "jsonl"):
        found += glob.glob(os.path.join(ROOT, "tests", "fixtures", "**", "*." + end), recursive=True)
    found = (os.path.relpath(path, ROOT).replace(os.sep, "/") for path in found if os.path.isfile(path))
    return sorted(path for path in found if not path.startswith("tests/fixtures/recorded/"))


def line(name, args, said):
    return "\t".join((name, json.dumps(args), json.dumps(said)))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.importers import common
    chance = random.Random("json_files")
    out = [line("cost_file", [path], common.json_cost(os.path.join(ROOT, path))) for path in fixtures()]
    for _ in range(200):
        text = "[" + ",".join(generated(chance) for _ in range(chance.randrange(6))) + "]"
        out.append(line("cost", [text], common.json_cost_bytes(text.encode("utf-8"))))
    for text in WORDS + [broken(chance) for _ in range(400)]:
        try:
            common.json_loads(text)
            said = None
        except ValueError as e:
            said = str(e)
        out.append(line("words", [text], said))
    for text in FINITE + [generated(chance) for _ in range(100)]:
        for how, parse_float in (("float", float), ("decimal", decimal.Decimal)):
            left = [0]
            value = json.loads(text, **common.finite_json(left, parse_float))
            out.append(line("finite", [text, how], [json.dumps(value, default=float), left[0]]))
    return out
