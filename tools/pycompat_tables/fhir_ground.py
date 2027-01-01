"""fhir_ground: a function's name, its arguments as a JSON list, then what 0.4.2's importers/fhir gives, for made-up
resources and uploads: "value", "key" and "iso" for one resource or date, "detect" for the start of files, and "upload"
for what is loaded from them: each resource's file, source key, server and version, the warnings, and what each
reference in it names. A resource is the JSON text as a file writes it, so its numbers keep their digits. "shape" is
what 0.4.2 can't read and fails on."""
import contextlib, json, random, re, tempfile, os

from pycompat_tables import _labs
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"
SHAPE = (AttributeError, TypeError, KeyError)

# a number kept as the file writes it: "\u00a7" and its digits stand for it until the text is made
NUMBERS = ["§7.10", "§7.1", "§7", "§0.50", "§-0.0", "§100.00", "§1E+2", "§1e-7", "§2.5e3", "§123456.7", "§12345678.0",
           "§5", "§-3", "§0", "§1234567890123456", "§9007199254740993", "§1.0000000000000001", "§1" + "0" * 400, "§1e999",
           "§NaN", "§-Infinity", "§1e999999999999999999999"]
PLAIN = [None, True, False, "", "x", "7.10", "<5", "1,250", "12,5", " 4.5 ", [], {}, "§7.10", "§5", "§0"]
SYSTEMS = ["http://loinc.org", "http://loinc.org/", "http://snomed.info/sct", "", None]
DATES = ["2026", "2026-03", "2026-03-01", "2026-02-30", "2026-13", "2026-03-01T08:30", "2026-03-01T08:30:00Z",
         "2026-03-01T08:30-05:00", "2026-03-01T08:30:00.5+01:00", "2026-02-30T08:30:00Z", " 2026-03-01 \n", "2026-3-1",
         "March", "", "2026-03-01T8:30", "0000-01-01", "2026-03-01T25:00", "2026-03-01T08:30Zx", "2026-03-01T08:30\n",
         "2026-03-01T08:30/T09:10", "\u0662\u0660\u0662\u0666-03-01", "2026-03-01T08:30+T10:11-"]
WHEN = ("effectiveDateTime", "effectiveInstant", "issued", "authoredOn", "dateWritten", "onsetDateTime",
        "recordedDate", "date", "occurrenceDateTime", "performedDateTime", "start", "started")
TYPES = ["Observation"] * 8 + ["Condition", "Patient", "Organization", "Medication", "Practitioner", "Encounter",
                               "DiagnosticReport", "Device", "Basic", "Nothing", "§5", "§7.10", True]
IDS = ["1", "2", "a", "§7.10", "§7.1", "7.10", "§5", True, "", None, {"a": "§1.50"}, ["b", "§2"], " A "]
URLS = ["urn:uuid:a", "urn:uuid:b", "http://one.example/fhir/Patient/1", "https://two.example/fhir/Observation/2/",
        "http://one.example/Observation/1/\n", "https://two.example/r4/Medication/a", "http://x/y", "x", "",
        "Patient/2", "abc123Observation/9", "http://one.example/Observation/1/_history/3", "ftp://x/Patient/1"]
REFS = ["Patient/1", "Patient/2", "Observation/1", "Observation/a", "Observation/7.1", "Medication/a", "Organization/1",
        "urn:uuid:a", "#c1", "#c2", "#", "http://elsewhere.example/Patient/1", "Patient/1/_history/4",
        "http://z/Medication/a/_history/x\ny", "x9Patient/2", "Patient/", "/1", "", "abc", "Patient/1\n",
        "A/b/_history/A/b", "Patient/1/x", "Practitioner/2", "Location/1"]
ODD = [None, "", "x", "§5", "§0", True, False, [], {}, ["x"], [None], {"": "§1"}, [{}], {"reference": "§5"}]


def pick(rng, sane, odd=ODD, one_in=25):
    return rng.choice(odd) if rng.randrange(one_in) == 0 else sane()


def some(rng, made, keys):
    """A dict of some of keys' values, in a shuffled order"""
    keys = [k for k in keys if rng.randrange(3) == 0]
    rng.shuffle(keys)
    for k, f in keys:
        made[k] = f()
    return made


def coding(rng):
    return pick(rng, lambda: some(rng, {}, [
        ("system", lambda: rng.choice(SYSTEMS)), ("code", lambda: rng.choice(["1-1", "2-2", "85354-9", "B", "a", "§5", "§7.10", "", "é"])),
        ("display", lambda: rng.choice(["Glucose", "glucose ", "ÉCOLE", "", "§5"]))]), one_in=40)


def concept(rng):
    def sane():
        return some(rng, {}, [
            ("coding", lambda: pick(rng, lambda: [coding(rng) for _ in range(rng.randrange(4))])),
            ("text", lambda: rng.choice(["Glucose", " Glucose ", "HbA1c", "", "§5", "Σ ΣΣ", "İ", None])),
            ("display", lambda: rng.choice(["Shown", ""])),
            ("reference", lambda: rng.choice(REFS))])
    return pick(rng, lambda: rng.choice([sane(), sane(), sane(), "entered-in-error", "final", [sane(), sane()]]), one_in=20)


def number(rng):
    return rng.choice(NUMBERS + PLAIN) if rng.randrange(4) == 0 else rng.choice(NUMBERS[:12])


def quantity(rng):
    return pick(rng, lambda: some(rng, {"value": number(rng)} if rng.randrange(6) else {}, [
        ("unit", lambda: rng.choice(["mg/dL", "%", "", "§5", None])), ("code", lambda: rng.choice(["mg", "a", ""])),
        ("comparator", lambda: rng.choice(["<", "<=", ">=", ">", "ad", "", None, "§5"]))]))


def valued(rng, made):
    for _ in range(rng.choice([0, 1, 1, 1, 2])):
        k = rng.choice(["valueQuantity"] * 6 + ["valueString", "valueInteger", "valueBoolean", "valueDateTime",
                                                "valueTime", "valueCodeableConcept", "valueRange", "valueRatio"])
        if k == "valueQuantity":
            made[k] = quantity(rng)
        elif k == "valueRange":
            made[k] = pick(rng, lambda: some(rng, {}, [("low", lambda: quantity(rng)), ("high", lambda: quantity(rng))]))
        elif k == "valueRatio":
            made[k] = pick(rng, lambda: some(rng, {}, [("numerator", lambda: quantity(rng)), ("denominator", lambda: quantity(rng))]))
        elif k == "valueCodeableConcept":
            made[k] = concept(rng)
        else:
            made[k] = rng.choice(NUMBERS + PLAIN + ["Positive", "2026-03-01"])
    return made


def reference(rng):
    return pick(rng, lambda: some(rng, {"reference": rng.choice(REFS)} if rng.randrange(8) else {}, [
        ("display", lambda: rng.choice(["Dr. Made Up", "", "§5"])), ("type", lambda: "Patient")]))


def names(rng):
    def one():
        return rng.choice([None, "Made Up", "", "§5", some(rng, {}, [
            ("text", lambda: rng.choice(["Dr. Made Up", "", "§5"])), ("use", lambda: "official"),
            ("prefix", lambda: rng.choice(["Dr", ["Dr", ""]])), ("given", lambda: rng.choice([["Ada", None], "Ada", []])),
            ("family", lambda: rng.choice(["Example", "§5", ["A", "B"]]))])])
    return one() if rng.randrange(2) else [one() for _ in range(rng.randrange(3))]


def meta(rng):
    return pick(rng, lambda: some(rng, {}, [
        ("source", lambda: rng.choice(["http://one.example#r1", "http://one.example#r2", "http://two.example", "#r3",
                                       " http://one.example \u00a0#x", "", "§5", None])),
        ("lastUpdated", lambda: rng.choice(["2026-03-01T08:30:00Z", "2026-03-01T09:30:00+01:00", "2026-03-02T00:00:00Z",
                                            "2026-03-01T08:30:00", "2026-03-01", "2026-03-02T99:00:00Z", "§5", None])),
        ("versionId", lambda: rng.choice(["1", "2", "10", "a", "§3", "9" * 19, "\u0663"]))]), one_in=40)


def resource(rng, depth=0):
    made = {"resourceType": rng.choice(TYPES)}
    if rng.randrange(8):
        made["id"] = rng.choice(IDS if rng.randrange(3) == 0 else IDS[:6])
    if rng.randrange(3) == 0:
        made["meta"] = meta(rng)
    some(rng, made, [
        ("status", lambda: pick(rng, lambda: rng.choice(["registered", "preliminary", "final", "amended", "corrected",
                                                        "cancelled", "entered-in-error", "Final", "", "odd"]),
                                [concept(rng), ["final"], "§5", None, {}], one_in=10)),
        ("clinicalStatus", lambda: concept(rng)),
        ("verificationStatus", lambda: rng.choice([concept(rng), ["x"], "§5"])),
        ("identifier", lambda: pick(rng, lambda: [pick(rng, lambda: some(rng, {}, [
            ("system", lambda: rng.choice(["urn:s", "", None, "§5"])), ("value", lambda: rng.choice(["v1", "", "§7.10", True]))]))
            for _ in range(rng.randrange(3))])),
        ("code", lambda: concept(rng)),
        ("subject", lambda: reference(rng)),
        ("patient", lambda: reference(rng)),
    ])
    for _ in range(rng.choice([0, 1, 1, 2])):
        made[rng.choice(WHEN)] = pick(rng, lambda: rng.choice(DATES), [None, "§5", {}], one_in=10)
    if rng.randrange(6) == 0:
        made[rng.choice(["effectivePeriod", "period", "onsetPeriod"])] = pick(
            rng, lambda: some(rng, {}, [("start", lambda: rng.choice(DATES + [None, "§5"]))]))
    if rng.randrange(8) == 0:
        made[rng.choice(["medicationCodeableConcept", "type", "vaccineCode", "procedureCode", "substance"])] = concept(rng)
    if made["resourceType"] == "Observation" or rng.randrange(10) == 0:
        valued(rng, made)
    if made["resourceType"] in ("Organization", "Practitioner", "Patient", "Location", "Medication"):
        if rng.randrange(2):
            made["name"] = names(rng)
    for k in ("performer", "medicationReference", "device"):
        if rng.randrange(8) == 0:
            made[k] = reference(rng)
    if depth < 2 and rng.randrange(8 if depth == 0 else 3) == 0:
        made["contained"] = pick(rng, lambda: [pick(rng, lambda: dict(resource(rng, depth + 1), id=rng.choice(["c1", "c2", "", "§5"])))
                                              for _ in range(rng.randrange(3))])
    if rng.randrange(40) == 0:
        made[rng.choice(["_bundled", "_fullUrl", "_note"])] = rng.choice(URLS + ["2026-03-01", "§5", None])
    return made


def bundle(rng, depth=0):
    def entry():
        res = bundle(rng, depth + 1) if depth < 2 and rng.randrange(12) == 0 else pick(rng, lambda: resource(rng))
        e = {"resource": res}
        if rng.randrange(3) == 0:
            e["fullUrl"] = pick(rng, lambda: rng.choice(URLS), ["§5", None, ["u"], 0], one_in=20)
        return pick(rng, lambda: e, [None, {}, "", "x", "§0"], one_in=60)
    made = {"resourceType": "Bundle"}
    some(rng, made, [("timestamp", lambda: rng.choice(["2026-01-01T00:00:00Z", "2026-02-01", "", "§5"])),
                     ("meta", lambda: meta(rng))])
    made["entry"] = pick(rng, lambda: [entry() for _ in range(rng.randrange(1, 5))], one_in=60)
    return made


def written(value):
    """The JSON text of a made value, its numbers as written"""
    return re.sub(r'"(?:§|\\u00a7)([^"]*)"', r"\1", json.dumps(value, ensure_ascii=True))


def made_upload(rng):
    """[(name, text)]: a few files, most of them FHIR, some broken"""
    out, again = [], []
    for name in rng.sample(["a.json", "b.ndjson", "c/d.JSON", "e.fhir", "f.jsonl", "g.txt", "Z.json", "h.Json"],
                           rng.choice([1, 1, 2, 3])):
        if name.lower().endswith(("ndjson", "jsonl")):
            lines = [written(rng.choice([resource, resource, resource, bundle])(rng)) for _ in range(rng.randrange(1, 5))]
            if again:
                lines.append(written(rng.choice(again)))
            for _ in range(rng.choice([0, 0, 0, 1, 2])):
                lines.insert(rng.randrange(len(lines) + 1),
                             rng.choice(["", "  ", "{", "[1]", "null", "{}", "[" * 101 + "]" * 101,
                                         '{"resourceType": ""}', '{"resourceType": "Bundle"}', "x", "\ufeff{}"]))
            text = rng.choice(["", "\ufeff"]) + rng.choice(["\n", "\r\n", "\r"]).join(lines)
        else:
            made = rng.choice([bundle, bundle, resource])(rng)
            if made.get("resourceType") != "Bundle":
                again.append(made)
            text = rng.choice(["", "", "\ufeff", " \n"]) + written(made)
            if rng.randrange(12) == 0:
                # (none holds a number no browser reads: 0.4.2 counts those of a file it then can't read)
                text = rng.choice(['{"resourceType": "Patient", "id": "1"', '{"resourceType": "Patient"}}',
                                   "[" * 101 + "]" * 101, "[1]", "", '{"a": 1}'])
        out.append((name, text))
    return out


def made_versions(rng):
    """One Bundle or two of a few records, sent again and again with little changed: which of them stay"""
    def sent():
        made = {"resourceType": rng.choice(["Observation", "Condition", "DiagnosticReport", "Patient"]),
                "id": rng.choice(["1", "2", "§1", True])}
        some(rng, made, [
            ("meta", lambda: meta(rng)),
            ("status", lambda: rng.choice(["preliminary", "final", "amended", "entered-in-error", "cancelled", "Final", ["final"], 5])),
            ("code", lambda: rng.choice([{"text": "A"}, {"text": " a "}, {"coding": [{"system": "s", "code": "1"}]},
                                         {"coding": [{"system": "s", "code": "1"}, {"code": "2"}], "text": "A"},
                                         {"coding": [{"code": "2"}]}, {}, "A", [{"text": "B"}]])),
            ("subject", lambda: rng.choice([{"reference": "Patient/1"}, {"reference": "http://x/Patient/1"},
                                            {"reference": "Patient/2"}, {"display": "Made Up"}, {}])),
            ("effectiveDateTime", lambda: rng.choice(["2026-03-01", "2026-03-01T08:30", "2026-03-02", "", None])),
            ("period", lambda: rng.choice([{"start": "2026-03-01"}, {"start": None}, {}])),
            ("valueQuantity", lambda: {"value": rng.choice(["§7.10", "§7.1", "§1", "§1.0", True, "1"])}),
            ("_note", lambda: rng.choice(["a", "b"])),
        ])
        return {"resource": made, "fullUrl": rng.choice(["http://a.example/r/Patient/1", "http://b.example/r/Patient/1",
                                                          "urn:uuid:a", ""])} if rng.randrange(3) == 0 else {"resource": made}
    return [(name, written({"resourceType": "Bundle", "entry": [sent() for _ in range(rng.randrange(2, 7))]}))
            for name in ["a.json", "b.json"][:rng.randrange(1, 3)]]


PIECES = ["http://", "https://", "/", "/", "/", "\n", "a", "Ab", "1", "é", "_history", "/_history/", "#", "x.example",
          "Patient", "urn:uuid:", "?", " "]


def held_records():
    """Uploads whose records hold others, looked up by "#id" from the holder and from one held, in an upload from two
    servers known from the full URLs alone"""
    def held(i, **more):
        return {"resourceType": "Medication", "id": i, "code": {"text": "held " + i}, **more}
    holder = {"resourceType": "DiagnosticReport", "id": "r", "result": [{"reference": "#o"}, {"reference": "Observation/9"}],
              "contained": [{"resourceType": "Observation", "id": "o", "device": {"reference": "#inner"},
                             "specimen": {"reference": "#outer"}, "meta": {"source": "http://held.example"},
                             "contained": [held("inner")]},
                            held("outer"), held("", x={"reference": "#"})]}
    member = {"resourceType": "Observation", "id": "9", "subject": {"reference": "#"}}
    entries = [{"fullUrl": "http://one.example/fhir/DiagnosticReport/r", "resource": holder},
               {"fullUrl": "http://two.example/fhir/Observation/9", "resource": member}]
    return [[("a.json", written({"resourceType": "Bundle", "entry": entries}))]]


# what "codes", "cap" and "status_of" are asked of
TEXTS = ["", "final", "entered-in-error", "a-b-c", "-x", "\u00e9cole", "\u00df", "\ufb01n", "\u01c6", "i\u0307", "1st", " x", "\U0001d41a"]


def made_concept(rng):
    return rng.choice([concept, concept, concept, lambda r: r.choice(ODD + TEXTS + NUMBERS[:6] + [["a"], {"text": ["x"]}, {"text": 5},
                                                                     {"text": True}, {"display": {"a": 1}}])])(rng)


def made_links(rng):
    """One Bundle whose entries' full URLs and references are put together from the parts of one"""
    def link():
        return "".join(rng.choice(PIECES) for _ in range(rng.randrange(1, 9))).replace("\\n", "\n")
    urls = [link() for _ in range(3)] + ["http://h.example/f/Patient/1", "Patient/1"]
    refs = urls + [link() for _ in range(4)] + [u + rng.choice(["", "/_history/2", "\n", "/", "x"]) for u in urls]
    entries = [{"fullUrl": u, "resource": {"resourceType": rng.choice(["Patient", "Basic"]), "id": str(i),
                                          "link": [{"reference": rng.choice(refs)} for _ in range(3)]}}
               for i, u in enumerate(urls)]
    return [("a.json", written({"resourceType": "Bundle", "entry": entries}))]


def sent_twice():
    """Pairs of one record's versions, each telling one rule of which stays"""
    def observation(**more):
        return {"resourceType": "Observation", "id": "1", "code": {"text": "A"}, "effectiveDateTime": "2026-03-01", **more}

    def condition(**more):
        return {"resourceType": "Condition", "id": "1", "code": {"text": "A"}, **more}
    pairs = [
        (observation(_valueString="a"), observation(_valueString="b")),
        (observation(status="preliminary"), observation(status="final", effectiveDateTime="2026-03-02")),
        (observation(subject={"reference": "Patient/1"}, status="preliminary"), observation(subject={"reference": "Patient/2"}, status="final")),
        (observation(status="final"), observation(status="amended")),
        (observation(status="amended"), observation(status="final")),
        (observation(status="preliminary"), observation(status="final")),
        (condition(), condition(verificationStatus="x", status="entered-in-error")),
        (condition(status="entered-in-error"), condition(status="active")),
        (observation(meta={"versionId": "2"}, valueString="a"), observation(meta={"versionId": "1"}, valueString="b")),
        (observation(meta={"versionId": "1"}, valueString="a"), observation(meta={"versionId": "2"}, valueString="b")),
        (observation(meta={"versionId": "1" * 19}, valueString="a"), observation(meta={"versionId": "2" * 19}, valueString="b")),
        (observation(valueString="§-0.0"), observation(valueString="§0")),
        (observation(valueString="§1"), observation(valueString=True)),
        (observation(valueString="§7.10"), observation(valueString="§7.1")),
    ]
    return [[("a.json", written({"resourceType": "Bundle", "entry": [{"resource": a}, {"resource": b}]}))] for a, b in pairs]


def odd_places():
    """Uploads that tell what a Bundle's date and a full URL give"""
    def one(resource, **entry):
        return [("a.json", written({"resourceType": "Bundle", "timestamp": "2026-03-01",
                                    "entry": [{**entry, "resource": resource}]}))]
    patient = {"resourceType": "Patient", "id": "1"}
    return [one(dict(patient, _bundled="§5")), one(dict(patient, _bundled="")), one(dict(patient, _fullUrl="http://a.example/Patient/1")),
            one(patient, fullUrl="http://a\nb/Patient/1"), one(patient, fullUrl="http://a.example/Patient/1/\n")]


FIXED_VALUES = [
    {"valueRange": {"low": {"value": "§1", "unit": "a"}, "high": {"value": "§2", "unit": "b"}}},
    {"valueRange": {"low": {"value": "§1"}, "high": {"unit": "b"}}},
]
FIXED_KEYED = [
    {"resourceType": "Observation", "code": {"coding": [{"code": "b"}, {"system": "z", "code": "a"}, {"system": "a", "code": "c"}]}},
]


def x_said(x):
    """A result's number, or what stands for one"""
    if x is None:
        return None
    if isinstance(x, bool):
        return ["bool", x]
    if isinstance(x, int):
        return "past 2^53" if abs(x) >= 2 ** 53 else f"i{x}"   # past what a float holds to the digit
    if isinstance(x, float):
        return f"f{float(x)!r}"
    return ["other", str(x)]


def value_said(fhir, r):
    v, rep, unit = fhir._value(r)
    return [x_said(v), str(rep), str(unit)]


def attempt(f):
    try:
        return f()
    except SHAPE:
        return "shape"


def referred(value, found):
    """Every object with a "reference" in a resource, by its keys' order"""
    if isinstance(value, dict):
        if "reference" in value:
            found.append(value)
        for k in sorted(value):
            referred(value[k], found)
    elif isinstance(value, list):
        for x in value:
            referred(x, found)


def named_inside(idx, ref, owner):
    hit = idx.get(ref, owner)
    return [None if hit is None else [str(hit.get("resourceType")), str(hit.get("id"))], str(idx.name(ref, owner))]


def loaded(common, fhir, files):
    """parse as far as the index, then what each resource and each of its references give"""
    warnings = []
    seen = []
    token = common._IMPOSSIBLE.set(seen)
    try:
        with common.reading_heard() as read:
            resources = fhir._load(files, warnings)
        if not resources:
            return {"error": "none"}
        resources = [(fhir._statuses(r), rel) for r, rel in resources]
        mixed = len({fhir._server(r) for r, _ in resources} - {""}) > 1
        resources = fhir._latest(resources, mixed)
        idx = fhir.Index(resources)
        out = []
        for r, rel in resources:
            refs, found = [], []
            referred(r, found)
            for ref in found:
                def named(ref=ref, r=r):
                    hit = idx.get(ref, r)
                    said = [None if hit is None else [str(hit.get("resourceType")), str(hit.get("id"))],
                            str(idx.name(ref, r))]
                    if hit is not None:   # the found record's key, and what "#id" names from inside it
                        inside = []
                        referred(hit, inside)
                        said.append(attempt(lambda: fhir.resource_key(hit, mixed)))
                        said.append([attempt(lambda x=x, hit=hit: named_inside(idx, x, hit)) for x in inside
                                     if isinstance(x["reference"], str) and x["reference"].startswith("#")])
                    return said
                refs.append(attempt(named))
            out.append([rel, attempt(lambda: fhir.resource_key(r, mixed)), fhir._server(r), fhir._ver(r),
                        str(r.get("status")), attempt(lambda: value_said(fhir, r)), refs])
        return {"resources": out, "mixed": mixed, "warnings": warnings, "took": sorted(read.read),
                "told": sorted([k, v] for k, v in read.told.items()), "impossible": sorted(set(seen))}
    except SHAPE:
        return "shape"
    except ValueError as e:
        return {"error": str(e)}
    finally:
        common._IMPOSSIBLE.reset(token)


@contextlib.contextmanager
def on_disk(files):
    with tempfile.TemporaryDirectory() as folder:
        out = {}
        for i, (name, text) in enumerate(files):
            out[name] = os.path.join(folder, str(i))
            with open(out[name], "w", encoding="utf-8", newline="") as f:
                f.write(text)
        yield out


def one_resource(common, fhir, name, text, mixed=False):
    """What "value" or "key" gives for a resource's text, its numbers read as _load reads them"""
    r = json.loads(text, **common.finite_json([0], fhir.Decimal))
    if name == "value":
        return attempt(lambda: value_said(fhir, r))
    seen = []
    token = common._IMPOSSIBLE.set(seen)
    try:
        return [attempt(lambda: fhir.resource_key(r, mixed)), seen]
    finally:
        common._IMPOSSIBLE.reset(token)


HEADS = [b'{"resourceType": "Bundle"}', b'{"resourceType":"Patient"}', b'\xef\xbb\xbf\r\n {"a":[{"resourceType":"Bundle"}],"resourceType" : "Observation"}',
         b'{"resourceType":"Bundle2"}', b'{"resourceType":"Unlisted"}', b'[{"resourceType":"Bundle"}]', b'{"a":"\\"resourceType\\":\\"Bundle\\""}',
         b'{"events": [], "labs": []}', b'{"x":"{", "resourceType": "Bundle"}', b'{"resourceType"\x0b:\x0c"Condition"}', b'', b'{',
         b'{"a":"b\\', b'{}{"resourceType":"Bundle"}', b'{"a":1}\n{"resourceType":"Bundle"}', b'{"q":{"resourceType":"Bundle"}}',
         b'}{{"resourceType":"Bundle"}', b'{"resourceType": 5, "b": {"resourceType": "Patient"}}', b'\xbb\xef{"resourceType":"List"}',
         b'{"v": "resourceType", "resourceType":"Goal"}']
NAMES = ["a.json", "b.ndjson", "c.jsonl", "d.fhir", "E.JSON", "f.NDJSON", "g.txt", "h.json", "i/j.json", "k.xml"]


def lines():
    _labs.server()
    from server.importers import common, fhir
    rng = random.Random(1)
    out = []
    for s in DATES + [None, 5, ""]:
        seen = []
        token = common._IMPOSSIBLE.set(seen)
        try:
            out.append(line("iso", [s], [fhir.iso(s), seen]))
        finally:
            common._IMPOSSIBLE.reset(token)
    for made in [dict(v, resourceType="Observation") for v in FIXED_VALUES] + [None] * 700:
        text = written(made or valued(rng, {"resourceType": "Observation"}))
        out.append(line("value", [text], one_resource(common, fhir, "value", text)))
    for _ in range(900):
        made = resource(rng)
        if rng.randrange(2):
            made.pop("id", None)
        if rng.randrange(2):
            made.pop("identifier", None)
        text, mixed = written(made), rng.randrange(4) == 0
        out.append(line("key", [text, mixed], one_resource(common, fhir, "key", text, mixed)))
    for _ in range(200):
        files = [(name, rng.choice(HEADS).decode("latin-1"))
                 for name in rng.sample(NAMES, rng.choice([1, 2, 3, 5]))]
        with tempfile.TemporaryDirectory() as folder:
            paths = {}
            for i, (name, head) in enumerate(files):
                paths[name] = os.path.join(folder, str(i))
                with open(paths[name], "wb") as f:
                    f.write(head.encode("latin-1"))
            out.append(line("detect", [files], fhir.detect(paths)))
    for made in FIXED_KEYED:
        text = written(made)
        out.append(line("key", [text, False], one_resource(common, fhir, "key", text)))
    for s in TEXTS:
        out.append(line("cap", [s], fhir.cap(s)))
    for _ in range(300):
        text, system = written(made_concept(rng)), rng.choice([None, "http://loinc.org", "http://snomed.info/sct", ""])
        cc = json.loads(text, **common.finite_json([0], fhir.Decimal))
        out.append(line("codes", [text, system], attempt(lambda: [str(c) for c in fhir.codes(cc, system)])))
        out.append(line("status_of", [text], attempt(lambda: fhir.status_of(cc))))
    makers = [made_upload] * 500 + [made_versions] * 150 + [made_links] * 150
    for made in sent_twice() + odd_places() + held_records() + makers:
        files = made if isinstance(made, list) else made(rng)
        with on_disk(files) as paths:
            out.append(line("upload", [files], loaded(common, fhir, paths)))
    return out
