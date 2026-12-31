"""keys_marks: a function's name, its arguments as a JSON list, then what the server's own code gives for them as
JSON, or ! where it refuses them. The hashes are made under PEPPER, a made-up one; the arguments are read back and the
result is made from what was read."""
import json, random

from pycompat_tables.keys_source import NUMBERS, server, text, value

CRATE = "records"
UNICODE = "15.0.0"
PEPPER = bytes(range(32))

UNITS = [None, "", " ", "mg/dL", " MG/DL ", "10\xb3/\u03bcL", "10\xb3/\xb5L", "x10E3/uL", "10*6/uL", "gm/dl", "IU/L",
         "mL/min/1.73m2", "mL/min/1.73m^2", "/100 WBC", "mm[Hg]", "ratio", "/cu.mm", "secs", "%", "\u0130U/L",
         "\x1fg/dL\xa0", "k/\u212a"]
NAMES = ["Made Up Test", "  GLUCOSE,  serum ", "\u03b2\u2082-microglobulin", "e\u0301 A1c %", "\u0130ron", "\u03a3\u0391\u03a3",
         "a_b|c", "\ufb01brin (\xbd)", "Na\u00a0K", "\x1cHGB\x1f", "", "\u1c89x"]
HEADERS = [["Date", "Result %", "Result #"], ["Test\u00a0Name", "\uff36\uff41\uff4c\uff55\uff45", "\u03b2\u2082 (\xb5g)"], [""], [],
           ["Stra\xdfe", "\u0130", "e\u0301", "a__b", "\ufb00 \u2460 \xbd"], ["x" * 199 + "\U0001f600yz", "y" * 200 + "z"],
           ["\u00e9" * 300, "a b" * 100]]
ROW = ["2026-01-02T09:30:00", 5, 1, 9, "H", "5.00", ""]


def read(said):
    return json.loads(said)


def series(chance):
    out = {}
    if chance.randrange(3) == 0:
        out["key"] = chance.choice(["loinc:718-7", "", " \x1f", "csv:made up|g/dL", None, 5, text(chance)])
    if chance.randrange(5):
        out["name"] = chance.choice([*NAMES, None, 0, 0.0, 5.0, False, ["a"], {}])
    if chance.randrange(4) == 0:
        out["unitAsk"] = chance.choice([{"test": "Made Up Asked"}, {"test": ""}, {"test": 5}, {"to": "x"}, "x", None])
    if chance.randrange(4):
        out["unit"] = chance.choice(UNITS)
    return out


def point(chance):
    said = [None, "", "5", "5.0", "<0.5", " 4,5 ", 0, 0.0, False, 5, 5.0, []]
    full = [chance.choice(["2026-01-02", "2026-01-02T09:30:00Z", "", None, 20260102, "\u03a3"]),
            chance.choice([*NUMBERS, "5", None, value(chance)]), 1, 9, "", chance.choice([*said, value(chance)]), "lab"]
    return full[:chance.choice([1, 2, 3, 5, 6, 7, 7, 7])]


def rows(chance):
    yield from first_rows(chance)
    yield from stored_rows(random.Random("keys_marks stored"))


def first_rows(chance):
    keys = ["", " ", "fhir:Observation/1", "csv:h:0123456789abcdef", "a\x1fb", "a\x1eb", "\u03b2\u2082|\U0001f600",
            *(text(chance, 20) for _ in range(30))]
    for key in keys:
        yield "edit_target", [key]
        yield "cost_mark", [key]
    for number in (5, 5.0, -0.0, 0, "5", 1e16, 100000.0, 1.5, 10**30, True, None):
        yield "point_key", [{"name": "Made Up", "unit": "mg/dL"}, ["2026-01-02", number]]
        yield "point_key", [{"name": "Made Up", "unit": "mg/dL"}, ["2026-01-02", 1, 0, 9, "", number]]
    for unit in UNITS:
        yield "point_key", [{"key": "k", "unit": unit}, ROW]
    for name in NAMES:
        yield "point_key", [{"name": name}, ROW]
    for bad in ({"unit": 5}, {"unit": ["g"]}, {"unit": {"a": 1}}, {"unit": True}, {"unit": 0}, {"unit": False},
                {"unit": []}):
        yield "point_key", [bad, ROW]
    yield "point_key", [{}, []]
    yield "point_key", [{}, [None]]
    for _ in range(250):
        yield "point_key", [series(chance), point(chance)]
    pts = ["pt\x1fk\x1fg/dl\x1f2026-01-02\x1f5", "pt\x1fk\x1fg/dl\x1f2026-01-02\x1f5.0", "a", "a\x1fimp\x1f3", "", "\uffff",
           "\U00010000", "\ue000", "Z", "a\x1e", *(text(chance, 12) for _ in range(20))]
    for a in pts:
        yield "pair_hash", [a, chance.choice(pts)]
        yield "pair_hash", [chance.choice(pts), a]
    for n in range(150):
        yield "lab_map", [chance.choice(["fhir", "csv", "pdf-labs", "\u03b2"]), chance.choice([*NAMES, text(chance, 12)]),
                          chance.choice(UNITS) or "", chance.choice(["", " 718-7 ", "\x1f", "1-2", '"\\\x7f']),
                          chance.choice([None, 1, 0, 2**40])]
        yield "unit_choice", [chance.choice([*NAMES, text(chance, 12)]),
                              chance.choice([None, "", " ", " 718-7\x1f", "1-2", text(chance, 5)]),
                              chance.choice(UNITS) or ""]
    for headers in HEADERS:
        yield "csv_map", [headers]
    for _ in range(60):
        yield "csv_map", [[text(chance, 12) for _ in range(chance.randrange(5))]]
    for kind in ("event", "paid", "date", "date-pt", "date-lab", "unit", "payment"):
        yield "look", [kind, []]
        yield "look", [kind, ["fhir:Condition/1"]]
        yield "look", [kind, ["a\x1fb", "c"]]
        for part in (None, 3, 3.0, True, "", ["a", "it's"], {"a": None}):
            yield "look", [kind, [part, "2026-01-02"]]


HELD = [None, "", " ", "\x1f", "k1", " k ", 5, ["k"], "Stra\xdfe", "\u0130ron  A", "\ufb01b\x1fGLUCOSE",
        "\u0391\u03a3\u0391\u03a3", "\u1e9e", "\u1c89x", "a\ud800"]


def stored_rows(chance):
    """Added after the others, at the end, so that no row before them changes"""
    for point in ([], ["t"], ["t", None], ["t", 5], ["t", 5.0, 0, 9, "", None], ["t", 5.0, 0, 9, "", ""],
                  ["t", 5.0, 0, 9, "", 0], ["t", 5.0, 0, 9, "", "<0.5"], ["t", "a\ud800"]):
        yield "shown", [point]
    for bad in (None, 5, "x", [], {}, {"rows": None}, {"rows": "x"}, {"rows": {}}):
        yield "rows_held", [bad]
    for name in HELD:
        yield "rows_held", [{"rows": [[name]]}]
        yield "rows_held", [{"rows": [["Made Up"], ["Other", 5]], "keys": [name]}]
    yield "rows_held", [{"rows": [[], None, "x", {}, [5]], "keys": "no list"}]
    yield "rows_held", [{"rows": [["A  b"], ["a B"], ["c"]], "keys": ["k"]}]
    for _ in range(80):
        yield "rows_held", [{"rows": [[chance.choice([*NAMES, *HELD, text(chance, 12)])]
                                      for _ in range(chance.randrange(4))],
                             "keys": chance.choice([None, [], [chance.choice(HELD), chance.choice(HELD)]])}]
    yield "point_key", [{"name": "Made \ud800", "unit": "g\udc00/dL"}, ["2026-01-02\ud800", "5\udfff"]]
    yield "point_key", [{"key": "k\ud800"}, ["2026-01-02", 1, 0, 9, "", ["\ud83d", "\ud83d\ude00"]]]


def lines():
    m = server()
    from server import crossmatch, crypto, csvmap, labmap, lookmarks, security, unitchoices
    functions = {
        "edit_target": m["edits"].target_hash, "cost_mark": m["oop"].target_hash,
        # records read from a file are mended before they are stored (jobs.py, export.py)
        "point_key": lambda series, point: crossmatch.point_key(crypto.mended(series), crypto.mended(point)),
        "shown": lambda point: crossmatch._shown(crypto.mended(point)),
        "rows_held": lambda detail: sorted(m["edits"]._rows_held(crypto.mended(detail))),
        "pair_hash": crossmatch.pair_hash, "lab_map": labmap.lookup,
        "unit_choice": unitchoices.lookup, "csv_map": csvmap.lookup,
        "look": lambda kind, parts: lookmarks.ref(kind, *parts),
    }
    out, seen, held = [], set(), security._pepper
    try:
        security.set_pepper(PEPPER)
        for name, args in rows(random.Random(16)):
            said = json.dumps(args)
            if (name, said) in seen:
                continue
            seen.add((name, said))
            try:
                got = json.dumps(functions[name](*read(said)))
            except (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError):
                got = "!"
            out.append(f"{name}\t{said}\t{got}")
    finally:
        security.set_pepper(held)
    return out
