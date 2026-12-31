"""keys_prints: a function's name, its arguments as a JSON list, then what the server's own code gives for them as
JSON, or ! where it refuses them. An export's rows start with the profile's number and when it was made; export_ids
gives the ids of one export in the order asked, after the patient's. The bundle's id is an expression inside a longer
function, taken from the server's source by what it says."""
import json, random, types, uuid

from pycompat_tables.keys_source import NUMBERS, Source, server, text, value

CRATE = "records"
UNICODE = "15.0.0"

CREATED = "2026-01-02T09:30:00+00:00"
# the rules tests/test_milestones.py holds the page's fingerprint to
PAGE = [[], [{"match": "physical therapy", "regex": False, "name": "PT", "minutes": 45}],
        [{"match": "^(pt|ot) \\d+", "regex": True, "name": "Caf\xe9 \u201crehab\u201d \u2713 \U0001f3ca", "minutes": 600},
         {"match": "a\tb\"c\\d\x01\u2028", "regex": False, "name": "x" * 80, "minutes": 1}]]
PAGE += [[{"match": "y" * n, "regex": False, "name": "Z", "minutes": 30}]
         for n in (1, 20, 21, 22, 55, 56, 64, 119, 200)]


def said_of(chance):
    keys = ["key", "ver", "imp", "own", "relation", "name", "conditions", "deceased", "note", "\u03b2", "\U0001f600",
            "\uffff", "Z", "a"]
    return {k: chance.choice([value(chance), chance.choice(NUMBERS), 7])
            for k in chance.sample(keys, chance.randrange(1, 6))}


def rows(chance):
    yield from first_rows(chance)
    yield from stored_rows(random.Random("keys_prints stored"))


def first_rows(chance):
    for key in (None, "", " ", "\x1f", "family:1", " k ", 5, ["k"]):
        yield "family_entry", [{"key": key, "relation": "Mother", "name": "Made Up", "ver": 3, "imp": 2}]
    yield "family_entry", [{}]
    yield "family_entry", [{"ver": 1, "imp": None}]
    for number in (5, 5.0, -0.0, 0, 1e16, 1e-05, float("nan"), float("inf"), 10**30, 1.5):
        yield "family_entry", [{"onset": number, "b": [number], "a": {"z": 1, "a": number}}]
    for _ in range(150):
        yield "family_entry", [said_of(chance)]
    for section in ("conditions", "allergies", "contacts.phone", ""):
        for _ in range(12):
            yield "emergency_item", [section, text(chance, 20)]
    for _ in range(120):
        row = said_of(chance)
        yield "row_print", [row, chance.sample(sorted(row), chance.randrange(len(row) + 1))]
    yield "row_print", [{}, []]
    yield "row_print", [{"id": 1, "b": "\x7f\u00e9\U0001f600", "a": None, "c": 1.5, "d": {"z": [], "a": "\n"}}, ["id"]]
    for rules in PAGE:
        yield "rules_print", [rules]
    for bad in ([{}], [{"match": "a", "regex": False, "name": "b"}], ["a"], [None]):
        yield "rules_print", [bad]
    for _ in range(60):
        yield "rules_print", [[{"minutes": chance.choice(NUMBERS), "name": value(chance), "regex": chance.random() < .5,
                                "match": text(chance, 20), "extra": 1} for _ in range(chance.randrange(3))]]
    texts = ["", " ", "a", " a ", "\x1c\x85a b\u3000\n", "\u200ba", "made-up secret", "\u03b2\U0001f600"]
    texts += [text(chance, 20) for _ in range(30)]
    for said in texts:
        yield "config_print", [said]
        yield "cookie_suffix", [said]
    yield "cookie_suffix", ["/sanguity"]
    for kind in ("s3", "webdav"):
        for bucket in ("", "made-up", "a|b"):
            for prefix in ("", "sanguity/", "\u03b2 |"):
                yield "offsite_target", [kind, "https://storage.invalid", bucket, prefix]
    parts = [None, True, 0, 1, 5.0, 1e16, "", "a", "a|b", "b", "\u03b2\u2082 \U0001f600", ["x", "it's"], {"a": 1.5}]
    for pid in (1, 2, 0):
        yield "export_ids", [pid, CREATED, [["Patient", "patient"], ["Patient", "patient"]]]
        yield "export_ids", [pid, None, [["Condition", "a"]] * 5]
        # two records named so that one's name is the other's numbered one
        yield "export_ids", [pid, CREATED, [["Coverage", "a"], ["Coverage", "a"], ["Coverage", "a|2"],
                                            ["Coverage", "a|2"], ["Coverage", "a"], ["Coverage", "a", "2"]]]
        yield "export_ids", [pid, CREATED, [["Coverage|a", "2"], ["Coverage", "a", "2"], ["Coverage", "a"]]]
        for _ in range(25):
            asked = [["Observation", *(chance.choice(parts) for _ in range(chance.randrange(4)))]
                     for _ in range(chance.randrange(1, 4))]
            yield "export_ids", [pid, CREATED, asked + asked]
    mores = [{}, {"app": "Made Up App"}, {"version": "1.0", "app": "\u03b2 \x7f"}, {"nameless": True, "app": None},
             {"app": "", "nameless": False, "version": 2.0}]
    for name in ("Made Up", "  made\x1f up ", "MADE UP", "\u0130", "\u0391\u03a3", "a|b", "", " ", None, 0, 5, 5.0, ["a"]):
        for more in mores:
            yield "export_party", [1, CREATED, "Device", name, more]
        yield "export_party", [2, None, "Organization", name, {}]
    for when in ("2026-01-02T09:30:00+00:00", "2026-01-02T09:30:00-05:00", ""):
        for pid in (1, 12):
            yield "export_bundle", [pid, CREATED, when]


def stored_rows(chance):
    """Added after the others, at the end, so that no row before them changes"""
    lone = ["a\ud800", "\udc00", "\ud83d\ude00\ud83d", ["a\ud800"], {"b\udfff": "c"}]
    for one in lone:
        yield "family_entry", [{"relation": "Mother", "name": one, "conditions": [{"name": one}]}]
        yield "family_entry", [{"key": one, "relation": "Mother"}]
    yield "family_entry", [{"a\ud800": 1, "a\udc00": 2, "b": 3}]
    entries = [{}, {"key": None}, {"key": ""}, {"key": "fhir:x/1"}, {"key": 5}, {"key": 5.0}, {"key": True},
               {"key": 0}, {"key": []}, {"key": ["k", "it's"]}, {"k": "visit", "t": "2026-01-02", "title": "Made Up"},
               {"k": None, "t": 5, "title": ["a"], "sub": {"b": 1.5}}, {"type": "Allergy", "name": "Made Up"},
               {"type": "Condition", "name": 5.0, "date": "2026-01-02"}, {"t": "2026-01-02", "title": "Made Up"},
               {"relation": "Mother", "name": "\u03b2 \x7f", "n": float("nan"), "z": [1e16, {"y": 2, "a": 1}]}]
    entries += [{"name": one, "title": one, "sub": one} for one in lone]
    entries += [{chance.choice(["key", "k", "t", "title", "sub", "type", "name", "date"]): value(chance)
                 for _ in range(chance.randrange(5))} for _ in range(40)]
    for kind in ("record", "appointment", "problem", "relative"):
        for entry in entries:
            yield "export_named", [kind, entry]
        for bad in (None, "x", [], 5):
            yield "export_named", [kind, bad]
    entries += [{"key": "", "name": "  Made \x1f Up "}, {"name": 0}, {"name": " "}, {"name": 5.0}, {"name": ["a", "b"]},
                {"key": "loinc:718-7", "name": "Made Up"}, {"start": "2026-01-02T09:30:00"}, {"key": "", "start": 5},
                {"key": "ecg:made-up", "start": "2026-01-02"}, {"start": "a\ud800"}]
    for kind in ("series", "ecg"):
        for entry in [*entries, None, "x", [], 5]:
            yield "export_named", [kind, entry]


def lines():
    server()
    from server import config, crypto, emergency, family, fhir_export, offsite_jobs, rowprint, settings
    src = Source()

    def bundle(pid, created):
        return fhir_export.Bundle({"pid": pid, "created": created}, None)

    def export_ids(pid, created, asked):
        b = bundle(pid, created)
        return [b.patient] + [b.rid(*one) for one in asked]

    def export_party(pid, created, rtype, name, more):
        ref = bundle(pid, created).party(rtype, name, **more)
        return ref and ref["reference"].removeprefix("urn:uuid:")

    def export_bundle(pid, created, when):
        return src("fhir_export.py", 'str(uuid.uuid5(NS, f"{b.pid}|bundle|{when}"))', str=str, uuid=uuid,
                   NS=fhir_export.NS, b=bundle(pid, created), when=when)

    named = {"appointment": ("""u.get("key") or f"{u.get('t')}|{u.get('title')}\"""", "u"),
             "problem": ("""p.get("key") or f"{p.get('type')}|{p.get('name')}|{p.get('date')}\"""", "p"),
             "relative": ('x.get("key") or json.dumps(x, sort_keys=True)', "x"),
             "ecg": ('e.get("key") or e["start"]', "e")}

    def export_named(kind, entry):
        entry = crypto.mended(entry)
        if kind == "record":
            said = bundle(1, None).keyed(entry)
        elif kind == "series":
            name = src("fhir_export.py", """_text(s.get("name")) or "Result\"""", s=entry, _text=fhir_export._text)
            said = src("fhir_export.py", 's.get("key") or name', s=entry, name=name)
        else:
            expression, name = named[kind]
            said = src("fhir_export.py", expression, str=str, json=json, **{name: entry})
        return str(said)   # as Bundle.rid writes each part of an id's name

    functions = {
        "export_named": export_named,
        "family_entry": lambda entry: family.entry_key(crypto.mended(entry)),
        "emergency_item": emergency._key, "row_print": rowprint.of,
        "rules_print": settings.rules_print, "config_print": config.fingerprint,
        "cookie_suffix": config.cookie_suffix,
        "offsite_target": lambda kind, endpoint, bucket, prefix: offsite_jobs.target_id(
            types.SimpleNamespace(kind=kind, endpoint=endpoint, bucket=bucket, prefix=prefix)),
        "export_ids": export_ids, "export_party": export_party, "export_bundle": export_bundle,
    }
    out, seen = [], set()
    for name, args in rows(random.Random(16)):
        said = json.dumps(args)
        if (name, said) in seen:
            continue
        seen.add((name, said))
        try:
            got = json.dumps(functions[name](*json.loads(said)))
        except (ValueError, TypeError, AttributeError, KeyError):
            got = "!"
        out.append(f"{name}\t{said}\t{got}")
    return out
