"""fhir_labs: uploads of the FHIR resources that give lab results, reports, documents, weights and home readings, then
what 0.4.2's importers/fhir makes of each. "parse" rows are made-up uploads, "recorded" rows the repository's recorded
FHIR cases with those kinds of resource alone. Fixed rows first, seeded mixtures after."""
import contextlib
import glob
import json
import os
import random
import tempfile

from pycompat_tables._labs import ROOT, line, server
from pycompat_tables.fhir_ground import SHAPE, written

CRATE = "records"
UNICODE = "15.0.0"

LOINC = "http://loinc.org"
SANGUITY_DOC = "https://github.com/sanguity/sanguity/blob/main/docs/fhir-export.md"
MEASURE, GROUP, KIND = SANGUITY_DOC + "#measures", SANGUITY_DOC + "#measure-groups", SANGUITY_DOC + "#record-kinds"
MDC = "urn:oid:2.16.840.1.113883.6.24"
# the kinds of resource read here, and those that are only looked up
KINDS = {"Observation", "DiagnosticReport", "DocumentReference", "Patient", "Practitioner", "PractitionerRole",
         "Organization", "Location", "Medication", "Specimen", "Provenance", "RelatedPerson", "Coverage", "Device",
         "CarePlan", "Goal"}
CASES = ("apple-health", "blue-button", "bundle", "ndjson", "portal-everything", "two-units")


def loc(code, display=None, system=LOINC):
    return {"coding": [{"system": system, "code": code, **({"display": display} if display else {})}]}


# (a concept a result may be of)
CODES = [
    loc("2345-7", "Glucose"), loc("2345-7", "Glucose"), loc("718-7", "Hemoglobin"), loc("718-7", "HGB"),
    loc("20509-6", "Hemoglobin"), loc("2160-0", "Creatinine"), loc("2161-8", "Creatinine"), loc("5792-7", "Glucose"),
    loc("99999-9", "Made Up Marker"), {"text": "Sodium"}, {"text": "Made Up Marker"}, {"text": " made up marker "},
    {"coding": [{"system": "urn:local", "code": "L1", "display": "Glucose"}]},
    {"coding": [{"system": "urn:local", "code": "L2", "display": "Made Up Marker"}]},
    {"coding": [{"code": "L3"}, {"system": LOINC + "/", "code": "2823-3"}], "text": "Potassium"},
    loc("8302-2", "Body height"), loc("8310-5", "Temperature"), loc("29463-7", "Body weight"), loc("3141-9"),
    loc("85354-9", "Blood pressure"), loc("8480-6", "Systolic"), loc("8867-4", "Heart rate"), loc("9843-4"),
    loc("2708-6", "SpO2"), loc("2339-0", "Glucose"), {"text": "Urine protein"}, {"text": "eGFR"},
    {"coding": [{"system": LOINC, "code": "1-1"}]}, {}, {"coding": []},
]
UNITS = ["mg/dL", "mg/dL", "mg/dL", "mmol/L", "MG / DL", "g/dL", "%", "", None, "10*3/uL", "K/uL", "\u00b5g/L"]
VITAL_UNITS = ["cm", "m", "[in_i]", "Cel", "[degF]", "K", "kg", "[lb_av]", "lb", "st", "", "/min", "mm[Hg]", "g"]
NUMBERS = ["\u00a75", "\u00a74.5", "\u00a77.10", "\u00a70.50", "\u00a70", "\u00a7-3", "\u00a7100.00", "\u00a7140",
           "\u00a737.5", "\u00a7180", "\u00a775", "\u00a71e-7", "\u00a71E+2", "\u00a712345678901234567890", "\u00a72.5"]
TEXT_VALUES = ["Negative", "Positive", "trace", "5", "4,5", "<0.5", "> 60", "1,250", "", "  ", "Not detected"]
FLAGS = ["H", "L", "HH", "LL", "A", "AA", "N", "POS", "DET", " det ", "Critical high", "B", "", "normal", "panic"]
RANGE_TEXTS = ["3.5-5.1 mmol/L", "<5", "<=5", ">60 mg/dL", "<130", "70 - 99 mg/dL", "Negative", "3,5 - 5,1",
               "see note", "13.5 to 17.5 g/dL", "Desirable <200", "200 to 239", "Fasting specimen", ">=60", "up to 5",
               "Adults 18 and over"]
DAYS = ["2026-03-02", "2026-03-02", "2026-03-05", "2026-03-05"]
TIMES = ["", "", "T08:30:00Z", "T09:00:00-05:00", "T23:10"]
ODD_DAYS = ["2026-02-30", "2026-13-01", "2026", "2026-03", "", "March", "2026-03-02T25:00"]
PANELS = ["CBC", "Basic metabolic panel", "Urinalysis, Complete", "CSF cell count", "CMP + UA", "Lipids"]
ORGS = ["Maple Grove Clinic", "Harbor Lab", "Caf\u00e9 Lab"]
STATUSES = ["final"] * 8 + ["preliminary", "amended", "corrected", "entered-in-error", "cancelled", "Entered in error",
                            " Cancelled ", ["final"], "", None]


def day(rng):
    if rng.randrange(14) == 0:
        return rng.choice(ODD_DAYS)
    return rng.choice(DAYS) + rng.choice(TIMES)


def ref(rng, kind, n=3):
    return {"reference": f"{kind}/{rng.randrange(n)}"}


def who(rng):
    return rng.choice([ref(rng, "Organization", 4), ref(rng, "Practitioner", 3), {"display": "Dr. Made Up"},
                       {"reference": "Organization/none", "display": "Elsewhere Lab"},
                       {"reference": "Practitioner/none", "display": "Dr. Elsewhere"},
                       {"agent": ref(rng, "Organization")}, {"actor": ref(rng, "Practitioner")},
                       {"onBehalfOf": ref(rng, "Organization")}, ref(rng, "Patient", 2), "text", None])


def number(rng):
    return rng.choice(NUMBERS) if rng.randrange(12) else rng.choice(["5", "x", "1,5", None, True, "\u00a71e999"])


def quantity(rng, units=UNITS):
    q = {"value": number(rng)}
    unit = rng.choice(units)
    if unit is not None:
        q[rng.choice(["unit", "unit", "unit", "code"])] = unit
    if rng.randrange(10) == 0:
        q["comparator"] = rng.choice(["<", "<=", ">", ">=", "ad", ""])
    return q


def reference_range(rng):
    rr = {}
    kind = rng.randrange(4)
    if kind in (0, 2):
        for end in ("low", "high"):
            if rng.randrange(3):
                rr[end] = {"value": rng.choice(NUMBERS + ["\u00a73.5", "\u00a799", "90"])}
    if kind in (1, 2):
        rr["text"] = rng.choice(RANGE_TEXTS)
    if rng.randrange(3) == 0:
        rr[rng.choice(["type", "type", "meaning"])] = rng.choice(
            [{"text": "normal"}, {"text": "Normal range"}, {"coding": [{"code": "recommended"}]}, {"text": "critical low"},
             {"text": "follicular phase"}, {"coding": [{"code": "normal"}]}, {"text": "therapeutic"}, "x"])
    if rng.randrange(3) == 0:
        rr["appliesTo"] = rng.choice([[{"text": "male"}], [{"text": "Female"}], [{"coding": [{"code": "248152002"}]}],
                                      [{"text": "male"}, {"text": "fasting"}], {"text": "women"}, []])
    if rng.randrange(4) == 0:
        rr["age"] = rng.choice([{"low": {"value": "\u00a718", "unit": "a"}}, {"high": {"value": "\u00a717", "code": "a"}},
                                {"low": {"value": "\u00a76", "unit": "mo"}, "high": {"value": "\u00a712", "unit": "years"}},
                                {"low": {"value": "\u00a72", "unit": "wk"}}, {"high": {"value": "\u00a790", "unit": "d"}},
                                {"low": {"value": "\u00a718.5", "unit": "score"}}, {"low": {"value": "\u00a79999999"}}])
    return rr


def interpretation(rng):
    def one():
        code = rng.choice(FLAGS)
        return rng.choice([{"coding": [{"code": code}]}, {"text": code}, code,
                           {"coding": [{"code": code}], "text": rng.choice(FLAGS)}])
    return rng.choice([[one()], [one(), one()], one()])


def valued(rng, made, units=UNITS):
    k = rng.choice(["valueQuantity"] * 10 + ["valueString"] * 3 + ["valueInteger", "valueBoolean",
                   "valueCodeableConcept", "valueRange", "valueRatio", None, None])
    if k is None:
        return made
    if k == "valueQuantity":
        made[k] = quantity(rng, units)
    elif k == "valueString":
        made[k] = rng.choice(TEXT_VALUES)
    elif k == "valueInteger":
        made[k] = rng.choice(["\u00a75", "\u00a70", True, "7", None])
    elif k == "valueBoolean":
        made[k] = rng.choice([True, False])
    elif k == "valueCodeableConcept":
        made[k] = rng.choice([{"text": "Reactive"}, {"coding": [{"display": "Detected"}]}, {}])
    elif k == "valueRange":
        made[k] = {"low": quantity(rng), "high": quantity(rng)}
    else:
        made[k] = {"numerator": quantity(rng), "denominator": quantity(rng)}
    return made


def result(rng, made):
    """The value, range, flag and note of an Observation or a component"""
    valued(rng, made)
    if rng.randrange(2):
        made["referenceRange"] = [reference_range(rng) for _ in range(rng.choice([1, 1, 2, 3]))]
    if rng.randrange(4) == 0:
        made["interpretation"] = interpretation(rng)
    return made


def note(rng, made):
    r = rng.randrange(12)
    if r == 0:
        made["note"] = [{"text": " A note. "}, {"text": ""}, {"text": "Another."}]
    elif r == 1:
        made["comment"] = rng.choice([" Said. ", ""])
    elif r == 2:
        made["comments"] = "Older."


def observation(rng, i):
    made = {"resourceType": "Observation", "id": f"{i}", "code": rng.choice(CODES)}
    if rng.randrange(12) == 0:
        del made["id"]
    made["status"] = rng.choice(STATUSES)
    if rng.randrange(10):
        made[rng.choice(["effectiveDateTime"] * 5 + ["issued", "effectiveInstant"])] = day(rng)
    elif rng.randrange(2):
        made["effectivePeriod"] = {"start": day(rng)}
    r = rng.randrange(10)
    if r < 3:
        made["category"] = [{"coding": [{"code": "laboratory"}]}]
    elif r == 3:
        made["category"] = rng.choice([{"text": "Vital Signs"}, [{"coding": [{"code": "vital-signs"}]}]])
    elif r == 4:
        made["category"] = [{"coding": [{"code": rng.choice(["social-history", "survey", "exam", "imaging", "lab"])}]}]
    elif r == 5 and rng.randrange(2):
        made["category"] = [{"coding": [{"code": "exam"}]}, {"text": "odd kind"}]
    if rng.randrange(3):
        made["performer"] = [who(rng) for _ in range(rng.choice([1, 2]))]
    if rng.randrange(3):
        made["subject"] = ref(rng, "Patient", 2)
    if rng.randrange(6) == 0:
        made["specimen"] = rng.choice([ref(rng, "Specimen"), {"display": "Urine, random"}, {"reference": "#s"},
                                       {"reference": None, "display": "Serum"}])
        made["contained"] = [{"resourceType": "Specimen", "id": "s", "type": {"text": "Urine"}}]
    result(rng, made)
    note(rng, made)
    if rng.randrange(8) == 0:
        made["component"] = [result(rng, {"code": rng.choice(CODES)}) for _ in range(rng.choice([1, 2, 3]))]
        if rng.randrange(2):
            for k in [k for k in made if k.startswith("value")]:
                del made[k]
    if rng.randrange(15) == 0:
        made[rng.choice(["hasMember", "related"])] = rng.choice([[{"reference": "Observation/1"}],
                                                                 [{"type": "has-member"}]])
    if rng.randrange(6) == 0:
        made["meta"] = rng.choice([{"lastUpdated": "2026-03-06T00:00:00Z"}, {"source": "http://one.example#a"},
                                   {"source": "http://two.example", "lastUpdated": "2026-03-07T00:00:00Z"}])
    return made


def attachment(rng):
    url = rng.choice(["files/report.pdf", "report.pdf", "../files/report.pdf", "file:///files/report.pdf",
                      "files%2Fscan%20one.png", "files\\scan one.png#page=2", "missing.pdf", "twice.txt",
                      "http://x.example/Binary/report.pdf", "urn:uuid:made-up", "http://x.example/Binary/9",
                      "https://x.example/twice.txt/", "a%zz%C3%A9.pdf", "./a/../report.pdf", "//report.pdf", ""])
    made = {}
    if url or rng.randrange(2):
        made["url"] = url
    if rng.randrange(6) == 0:
        made["data"] = "TWFkZSB1cA=="
    if rng.randrange(3) == 0:
        made["contentType"] = rng.choice(["application/pdf", "Text/HTML; charset=utf-8", "image/x-made-up", ""])
    if rng.randrange(4) == 0:
        made["title"] = rng.choice(["Attached report", ""])
    if rng.randrange(6) == 0:
        made["creation"] = day(rng)
    return rng.choice([made] * 12 + [None, "x"])


def report(rng, i, n):
    made = {"resourceType": "DiagnosticReport", "id": f"r{i}", "status": rng.choice(STATUSES)}
    if rng.randrange(8):
        made["code"] = rng.choice([{"text": rng.choice(PANELS)}, {"text": rng.choice(PANELS)}, loc("24323-8", "Panel")])
    if rng.randrange(6):
        made[rng.choice(["effectiveDateTime", "effectiveDateTime", "issued"])] = day(rng)
    if rng.randrange(3) == 0:
        made["issued"] = day(rng)
    made["result"] = [rng.choice([ref(rng, "Observation", n), ref(rng, "Observation", n), ref(rng, "Observation", n),
                                  {"reference": "#c"}, {"reference": "Observation/none"}, None])
                      for _ in range(rng.choice([0, 1, 2, 3, 4]))]
    if rng.randrange(4) == 0:
        made["contained"] = [dict(observation(rng, "c"), id="c")]
    if rng.randrange(4) == 0:
        made["conclusion"] = rng.choice(["Nothing of note.", "", "\u00a77.10"])
    if rng.randrange(4) == 0:
        made["text"] = {"div": rng.choice(["<div><p>Read.</p></div>", ""])}
    if rng.randrange(5) == 0:
        made["category"] = rng.choice([[{"coding": [{"code": "RAD"}]}], {"text": "Imaging"}])
    if rng.randrange(2):
        made["performer"] = [who(rng)]
    if rng.randrange(5) == 0:
        made["presentedForm"] = [attachment(rng) for _ in range(rng.choice([1, 2]))]
    return made


def document(rng, i):
    made = {"resourceType": "DocumentReference", "id": f"d{i}"}
    if rng.randrange(8) == 0:
        made["status"] = rng.choice(["entered-in-error", "current"])
    r = rng.randrange(8)
    if r < 4:
        made[rng.choice(["date", "created", "indexed"])] = day(rng)
    elif r == 4:
        made["context"] = {"period": {"start": day(rng)}}
    if rng.randrange(3) == 0:
        made["description"] = rng.choice(["Visit summary", ""])
    if rng.randrange(2):
        made["type"] = rng.choice([{"text": "Progress note"}, loc("11506-3", "Progress note"), loc(" 34133-9 "),
                                   loc("x" * 21), {"coding": [{"system": LOINC, "code": ""}]}])
    if rng.randrange(3) == 0:
        made["category"] = [{"coding": [{"system": KIND, "code": rng.choice(["letter", "imaging", "made-up"])}]}]
    if rng.randrange(2):
        made[rng.choice(["author", "custodian"])] = rng.choice([[who(rng)], who(rng)])
    made["content"] = [rng.choice([{"attachment": attachment(rng)}] * 6 + [{}]) for _ in range(rng.choice([0, 1, 1, 2]))]
    return made


def people(rng):
    out = [{"resourceType": "Organization", "id": f"{i}", "name": ORGS[i]} for i in range(rng.randrange(4))]
    out += [{"resourceType": "Practitioner", "id": f"{i}", "name": [{"family": "Example", "given": ["Ada"]}]}
            for i in range(rng.randrange(3))]
    for i in range(rng.choice([0, 1, 1, 2])):
        p = {"resourceType": "Patient", "id": f"{i}"}
        if rng.randrange(4):
            p["name"] = rng.choice([[{"family": "Example", "given": ["Robin"]}],
                                    [{"text": "Old Name", "use": "old"}, {"text": "Robin Example", "use": "official"}],
                                    "Robin", []])
        if rng.randrange(4):
            p["birthDate"] = rng.choice(["1980-05-04", "2015-02-28", "2024-02-29", "1980", "2026-02-30", "2019-07-01"])
        if rng.randrange(3):
            p["gender"] = rng.choice(["male", "female", "unknown", "Female"])
        out.append(p)
    for i in range(rng.randrange(3)):
        out.append({"resourceType": "Specimen", "id": f"{i}",
                    "type": rng.choice([{"text": "Urine"}, {"text": "Serum"}, {"text": "CSF"}, {}])})
    if rng.randrange(6) == 0:
        out.append({"resourceType": rng.choice(["CarePlan", "Goal"]), "id": "p"})
    return out


def upload(rng):
    n = rng.choice([1, 2, 4, 6, 9])
    made = people(rng)
    made += [observation(rng, i) for i in range(n)]
    made += [report(rng, i, n) for i in range(rng.choice([0, 0, 1, 2, 3]))]
    made += [document(rng, i) for i in range(rng.choice([0, 0, 0, 1, 2]))]
    rng.shuffle(made)
    return files_of(rng, made)


def files_of(rng, made):
    entries = [{"resource": r, **({"fullUrl": f"http://h.example/fhir/{r['resourceType']}/{r.get('id')}"}
                                  if rng.randrange(6) == 0 else {})} for r in made]
    bundle = {"resourceType": "Bundle", "entry": entries}
    if rng.randrange(4) == 0:
        bundle["timestamp"] = "2026-03-09T00:00:00Z"
    out = [[rng.choice(["bundle.json", "export/bundle.json"]), written(bundle)]]
    for name in rng.sample(["files/report.pdf", "export/files/report.pdf", "files/scan one.png", "a/twice.txt",
                            "b/twice.txt", "a\u00e9.pdf"], rng.randrange(4)):
        out.append([name, "made up"])
    return out


def home_reading(rng, i):
    made = {"resourceType": "Observation", "id": f"h{i}", "performer": [rng.choice([ref(rng, "Patient", 2)] * 4 + [who(rng)])]}
    code = rng.choice(["85354-9", "55284-4", "8310-5", "2708-6", "59408-5", "2339-0", "41653-7", "15074-8", "14743-9",
                       "2345-7"])
    made["code"] = loc(code)
    if rng.randrange(10):
        made["effectiveDateTime"] = day(rng)
    if code in ("85354-9", "55284-4"):
        made["component"] = [{"code": loc(c), "valueQuantity": quantity(rng, ["mm[Hg]"])}
                             for c in ("8480-6", "8462-4", "8867-4") if rng.randrange(6)]
    else:
        made["valueQuantity"] = quantity(rng, ["Cel", "[degF]", "mg/dL", "mmol/L", "%", ""])
        if rng.randrange(3) == 0:
            made["component"] = [{"code": loc("meal", system=MEASURE),
                                  "valueCodeableConcept": loc(rng.choice(["before", "after"]), system=MEASURE)}]
    if rng.randrange(2):
        made["device"] = rng.choice([ref(rng, "Device", 3), {"display": "Made Up Cuff"}, {}])
    return made


def measure(rng, i):
    """One of Sanguity's own export's: a daily measure, a meter reading, an ECG, a cycle record"""
    r = rng.randrange(6)
    if r < 3:
        code = rng.choice(["steps", "resting_hr", "glucose_meter", "app", "meal", "cycle_flow"])
        made = {"resourceType": "Observation", "id": f"m{i}", "code": loc(code, rng.choice(["Steps", None]), MEASURE),
                "effectiveDateTime": rng.choice(["2026-03-02T08:15:00", "2026-03-03", "2026-03-03T09:00:00+01:00", ""]),
                "category": [loc("activity", system=GROUP)]}
        if rng.randrange(8):
            made["valueQuantity"] = quantity(rng, ["count", "/min", "mg/dL"])
        return made
    kind = rng.choice(["ecg", "irregular_rhythm", "mdc"])
    code = loc("131328", system=MDC) if kind == "mdc" else loc(kind, system=MEASURE)
    made = {"resourceType": "Observation", "id": f"e{i}", "code": code, "performer": [ref(rng, "Patient", 2)]}
    start = rng.choice(["2026-03-02T08:15:00-05:00", "2026-03-03T10:00:00Z", "2026-03-02T08:15:00", "2026-03-02"])
    if rng.randrange(2):
        made["effectiveDateTime"] = start
    else:
        made["effectivePeriod"] = {"start": start, "end": rng.choice(["2026-03-03T10:00:30Z", "2026-03-01T00:00:00Z", ""])}
    if rng.randrange(2):
        made["device"] = ref(rng, "Device", 3)
    if rng.randrange(2):
        made["valueCodeableConcept"] = {"text": "Sinus rhythm"}
    elif rng.randrange(2):
        made["valueString"] = "Inconclusive"
    if rng.randrange(2):
        made["note"] = [{"text": "Symptoms: none made up"}]
    parts = []
    if rng.randrange(2):
        parts.append({"code": loc("8867-4"), "valueQuantity": quantity(rng, ["/min"])})
    if rng.randrange(3):
        sampled = {"data": rng.choice(["1 2.5 -3 4", "0.0 0 1e3", "1 x 2", "", "10 20"]),
                   "period": rng.choice(["\u00a72", "\u00a71.953125", "\u00a73", "\u00a70", None])}
        parts.append({"code": {"text": "Lead I"} if rng.randrange(2) else {}, "valueSampledData": sampled})
    made["component"] = parts
    return made


def device(rng, i):
    made = {"resourceType": "Device", "id": f"{i}"}
    if rng.randrange(3):
        made["deviceName"] = [{"name": "Made Up Watch", "type": rng.choice(["user-friendly-name", "model-name"])}]
    if rng.randrange(2):
        made["property"] = [{"type": loc("app", system=MEASURE), "valueCode": [{"text": "Made Up App"}]}]
    if rng.randrange(3) == 0:
        made["version"] = [{"value": "1.2"}]
    return made


def home_upload(rng):
    made = [{"resourceType": "Patient", "id": "0"}]
    made += [device(rng, i) for i in range(rng.randrange(3))]
    made += [home_reading(rng, i) if rng.randrange(2) else measure(rng, i) for i in range(rng.choice([1, 3, 6]))]
    return files_of(rng, made)


# what a mutation puts in a part's place
WRONG = [None, "", "x", "\u00a75", "\u00a70", True, False, [], {}, ["x"], [None], {"text": "\u00a75"}, [{}],
         {"reference": "Observation/1"}, "2026-03-02", {"coding": "x"}]


def places(value, out):
    if isinstance(value, dict):
        for k, v in value.items():
            out.append((value, k))
            places(v, out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            out.append((value, i))
            places(v, out)


def mutated(rng, files):
    """The same upload with a part or two of its Bundle replaced or taken out"""
    bundle = json.loads(files[0][1], parse_float=lambda s: "\u00a7" + s, parse_int=lambda s: "\u00a7" + s)
    for _ in range(rng.choice([1, 1, 2])):
        found = []
        places(bundle["entry"], found)
        if not found:
            break
        at, k = rng.choice(found)
        if k in ("resource", "resourceType"):
            continue
        if rng.randrange(3) == 0:
            del at[k]
        else:
            at[k] = rng.choice(WRONG)
    return [[files[0][0], written(bundle)]] + files[1:]


def fixed():
    """One upload for each rule that a mixture may miss"""
    def bundle(*made):
        return [["b.json", written({"resourceType": "Bundle", "entry": [{"resource": r} for r in made]})]]

    def lab(i, **more):
        return {"resourceType": "Observation", "id": i, "code": {"text": "Made Up Marker"},
                "category": [{"coding": [{"code": "laboratory"}]}], "effectiveDateTime": "2026-03-02T08:00:00Z",
                "valueQuantity": {"value": "\u00a75", "unit": "mg/dL"}, **more}

    def patient(**more):
        return {"resourceType": "Patient", "id": "0", **more}
    sixty = [lab(f"t{i}", valueString=f"text {i}", effectiveDateTime=f"2026-03-{1 + i % 28:02d}T{i % 24:02d}:00:00Z",
                 valueQuantity={}) for i in range(60)]
    out = [
        bundle(*sixty),
        bundle(lab("1", status="preliminary"), lab("1", status="corrected", valueQuantity={"value": "\u00a76"})),
        bundle(lab("1", status="entered-in-error"), lab("2")),
        bundle(lab("1", status="entered-in-error")),
        bundle(lab("1", status="cancelled"), {"resourceType": "DiagnosticReport", "id": "r", "status": "entered-in-error",
                                              "code": {"text": "Panel"}}),
        bundle(lab("1"), lab("2", valueQuantity={"value": "\u00a70.3", "unit": "mmol/L"})),
        bundle(lab("1", category=[{"coding": [{"code": "social-history"}]}])),
        bundle(patient(birthDate="2026-02-30"), lab("1", referenceRange=[{"low": {"value": "\u00a71"}, "age": {
            "low": {"value": "\u00a71"}}}, {"high": {"value": "\u00a72"}, "age": {"low": {"value": "\u00a72"}}}],
            component=[{"code": {"text": "a"}, "valueString": "x"}, {"code": {"text": "b"}, "valueString": "y"}],
            valueQuantity={})),
        bundle(lab("1", effectiveDateTime="2026-02-30")),
        bundle({"resourceType": "CarePlan", "id": "1"}),
        bundle(lab("1", code={"text": "\u00a75"})),
        bundle(lab("1", code={"coding": [{"system": LOINC, "code": "2345-7"}], "text": "\u00a75"})),
        bundle({"resourceType": "Observation", "id": "w", "category": [{"coding": [{"code": "vital-signs"}]}],
                "code": loc("29463-7"), "effectiveDateTime": "2026-03-02", "valueQuantity": {"value": "\u00a7180"}},
               {"resourceType": "Observation", "id": "v", "category": [{"coding": [{"code": "vital-signs"}]}],
                "code": loc("29463-7"), "effectiveDateTime": "2026-03-02", "valueQuantity": {"value": "\u00a780", "unit": "kg"}},
               {"resourceType": "Observation", "id": "u", "category": [{"coding": [{"code": "vital-signs"}]}],
                "code": loc("29463-7"), "effectiveDateTime": "2026-03-02", "valueQuantity": {"value": "\u00a78", "unit": "st"}}),
        # nothing to show, from a Bundle that says its date, where a key with no id is made of a date and a code
        *([["b.json", written({"resourceType": "Bundle", "timestamp": "2026-03-09T00:00:00Z",
                               "entry": [{"resource": r}]})]]
          for r in ({"resourceType": "Observation", "effectiveDateTime": "2026-13-01"},
                    {"resourceType": "Observation", "code": {"text": {"coding": "x"}}},
                    {"resourceType": "Observation", "code": {"coding": ["\u00a70"]}})),
        # a report's one result with a note, whose concept isn't written as one
        bundle({"resourceType": "Observation", "id": "1", "code": {"coding": {"text": "\u00a75"}}, "comment": " Said. ",
                "component": [{}]},
               {"resourceType": "DiagnosticReport", "issued": "2026-03-05", "result": [{"reference": "Observation/1"}]}),
    ]

    def vital(i, code, value, day="2026-03-02", unit=None, **more):
        return {"resourceType": "Observation", "id": i, "code": loc(code), "effectiveDateTime": day,
                "category": [{"coding": [{"code": "vital-signs"}]}],
                "valueQuantity": {"value": "\u00a7" + value, **({"unit": unit} if unit else {})}, **more}

    def ranged(born, *ranges):
        return bundle(patient(birthDate=born), lab("1", referenceRange=list(ranges)))

    def aged(end, n, low):
        return {"low": {"value": "\u00a7" + low}, "age": {end: {"value": "\u00a7" + n}}}

    glucose = loc("2345-7")
    mine = {"performer": [{"reference": "Patient/0"}]}
    out += [
        # weights: the other body weight code, and days out of order
        bundle(vital("a", "3141-9", "181", "2026-03-05"), vital("b", "29463-7", "180", "2026-03-02")),
        # one code in two units, and under two names in one of them
        bundle(lab("1", code={**glucose, "text": "Sugar A"}), lab("2", code={**glucose, "text": "Sugar B"}),
               lab("3", code={**glucose, "text": "Sugar A"}, valueQuantity={"value": "\u00a75", "unit": "mmol/L"})),
        # a vital sign converted has no range
        bundle(vital("t", "8310-5", "37", unit="Cel", referenceRange=[{"low": {"value": "\u00a736"},
                                                                          "high": {"value": "\u00a738"}}])),
        # an age's high end holds through its year, to the day
        ranged("2008-09-02", aged("high", "17", "1"), aged("low", "18", "2")),
        ranged("2008-03-02", aged("high", "17", "1"), aged("low", "18", "2")),
        # a file in a folder, its name written encoded, where another folder has one too
        bundle({"resourceType": "DocumentReference", "id": "d", "date": "2026-03-02",
                "content": [{"attachment": {"url": "a/two%20words.txt"}}]}) + [["a/two words.txt", "made up"],
                                                                              ["b/two words.txt", "made up"]],
        # a reading whose codes are a text and a number
        bundle(patient(), {"resourceType": "Observation", "id": "h", "effectiveDateTime": "2026-03-02", **mine,
                           "code": {"coding": [{"system": LOINC, "code": "8310-5"}, {"system": LOINC, "code": "\u00a75"}]},
                           "valueQuantity": {"value": "\u00a737"}}),
        # a reading someone else took
        bundle(patient(), vital("h", "8310-5", "37", performer=[{"reference": "Practitioner/0"}])),
        # one code and unit under two names of its own
        bundle(lab("1", code={**loc("99999-9"), "text": "Marker A"}), lab("2", code={**loc("99999-9"), "text": "Marker B"})),
        # a recording by a device's code that the Patient didn't take
        bundle(patient(), {**vital("e", "131328", "1", performer=[{"reference": "Practitioner/0"}]),
                           "code": {"coding": [{"system": MDC, "code": "131328"}]}}),
        # a former name, and one with no use said
        bundle(patient(name=[{"text": "Former Name", "use": "old"}, {"text": "Robin Example"}]), lab("1")),
        # a care plan called off is not taken back
        bundle({"resourceType": "CarePlan", "id": "c", "status": "cancelled"}, lab("1")),
        # one day's results from two bundles, the later first
        [[f"{day}.json", written({"resourceType": "Bundle", "timestamp": f"2026-03-{day}T00:00:00Z",
                                  "entry": [{"resource": lab(day)}]})] for day in ("05", "04")],
        # a result with no subject, where there are two Patients
        bundle(patient(birthDate="1990-01-01"), {"resourceType": "Patient", "id": "1", "birthDate": "2020-01-01"},
               lab("1", referenceRange=[aged("high", "17", "1"), aged("low", "18", "2")])),
    ]

    def reading(i, code, value, unit):
        return {"resourceType": "Observation", "id": i, "code": loc(code), "effectiveDateTime": "2026-03-02",
                "valueQuantity": {"value": "\u00a7" + value, "unit": unit}, **mine}

    def noted(i, day, **more):
        return lab(i, effectiveDateTime=day, note=[{"text": f"Note {i}"}], **more)

    def listing(*ids, **more):
        return {"resourceType": "DiagnosticReport", "id": "r", "code": {"text": "Panel"},
                "result": [{"reference": f"Observation/{i}"} for i in ids], **more}

    def pressure(value, code):
        return {"code": loc(code), "valueQuantity": {"value": "\u00a7" + value, "unit": "mm[Hg]"}}

    half = [{"low": {"value": "\u00a71"}, "age": {"high": {"value": "\u00a717.5"}}},
            {"low": {"value": "\u00a72"}, "age": {"low": {"value": "\u00a717.5"}}}]
    sides = {"low": {"value": "\u00a71"}, "high": {"value": "\u00a79"}}
    out += [
        # a weight in pounds, as a whole number past what a float holds exactly
        bundle(vital("w", "29463-7", "9007199254740993", unit="[lb_av]")),
        bundle(patient(), reading("g", "2339-0", "5.5", "mmol/L{glucose}")),
        bundle(patient(), reading("a", "8310-5", "99.5", "degF")),
        bundle(patient(), reading("a", "8310-5", "99.5", "\u00b0F")),
        # a cuff reading that gives its systolic pressure twice
        bundle(patient(), {"resourceType": "Observation", "id": "b", "code": loc("85354-9"),
                           "effectiveDateTime": "2026-03-02", **mine,
                           "component": [pressure("120", "8480-6"), pressure("80", "8462-4"), pressure("130", "8480-6")]}),
        # half a year of age, for someone born on the 31st, to a month that is shorter
        *(bundle(patient(birthDate="2008-08-31"),
                 lab("1", effectiveDateTime=day, referenceRange=half)) for day in ("2026-02-27", "2026-02-28")),
        # a range of the grave kind, and of two ranges alike the one that says it in words
        bundle(lab("1", referenceRange=[{**sides, "type": {"text": "panic"}}, {"high": {"value": "\u00a75"}}])),
        bundle(lab("1", referenceRange=[sides, {**sides, "text": "one to nine"}])),
        # a noted result whose date isn't on the calendar, beside one that is
        bundle(noted("1", "2026-02-30"), noted("2", "2026-03-02"), listing("1", "2", issued="2026-03-03")),
        # a report with no date, over results whose dates aren't on the calendar
        bundle(noted("1", "2026-02-30"), noted("2", "2026-04-31"), listing("1", "2")),
        # two spellings of a name told apart by what it was measured in, under one code
        bundle(*(lab(str(i), code={"coding": [{"system": "urn:made-up", "code": "g"}], "text": name},
                     specimen={"display": "Urine"}, effectiveDateTime=f"2026-03-0{i}")
                 for i, name in enumerate(("Glucose", "GLUCOSE"), 1))),
        # one day's results from two bundles, the later last
        [[f"{day}.json", written({"resourceType": "Bundle", "timestamp": f"2026-03-{day}T00:00:00Z",
                                  "entry": [{"resource": lab(day)}]})] for day in ("04", "05")],
        # what follows a "?" is no part of a file's extension
        bundle({"resourceType": "DocumentReference", "id": "d", "date": "2026-03-02",
                "content": [{"attachment": {"url": "http://h.example/made-up.pdf?as=a.txt"}}]}),
        # a path that goes up and down again, and above where it starts
        *(bundle({"resourceType": "DocumentReference", "id": "d", "date": "2026-03-02",
                  "content": [{"attachment": {"url": url}}]}) + [["a/made up.txt", "made up"], ["made up.txt", "made up"]]
          for url in ("b/../a/./made%20up.txt", "../a/made up.txt", "b/c/../../a//made up.txt", "../../made up.txt",
                      "a/b/../../../made up.txt", "..", ".")),
        # an organization that is no text, on a document with no date
        bundle({"resourceType": "Organization", "id": "o", "name": "\u00a75"},
               {"resourceType": "DocumentReference", "id": "d", "custodian": {"reference": "Organization/o"},
                "content": [{"attachment": {"url": "made-up.pdf"}}]}),
    ]
    return out


def dumped(value):
    return json.loads(json.dumps(value))


def parsed(common, fhir, people_of, files):
    with tempfile.TemporaryDirectory() as folder:
        paths = {}
        for i, (name, text) in enumerate(files):
            paths[name] = os.path.join(folder, str(i))
            with open(paths[name], "w", encoding="utf-8", newline="") as f:
                f.write(text)
        try:
            with common.reading_heard() as read, common.whose_heard() as whose:
                out = fhir.parse(paths)
        except SHAPE:
            return "shape"
        except ValueError as e:
            return {"error": str(e)}
    data = out["data"]
    waves = data.get("watch", {}).pop("ecg_waves", {})
    said = [people_of.person(name, born) for name, born in whose]
    return dumped({"data": data, "warnings": out["warnings"], "withdrawn": out.get("withdrawn", []),
                   "waves": list(waves.values()), "took": sorted(read.read), "unsure": sorted(read.unsure),
                   "whose": [[p["name"], p["born"]] for p in said if p["name"] or p["born"]]})


def of_kinds(text):
    """A file's text with the resources of the kinds read here alone, a line each where it was lines"""
    def kept(r):
        if isinstance(r, dict) and r.get("resourceType") == "Bundle":
            return dict(r, entry=[e for e in r.get("entry") or [] if kept(e.get("resource")) is not None]
                        if r.get("entry") else [])
        return r if not isinstance(r, dict) or r.get("resourceType") in KINDS else None
    hooks = {"parse_float": lambda s: "\u00a7" + s, "parse_int": lambda s: "\u00a7" + s}
    try:
        whole = kept(json.loads(text.lstrip("\ufeff"), **hooks))
        return "" if whole is None else written(whole)
    except ValueError:
        lines = []
        for one in text.lstrip("\ufeff").splitlines():
            try:
                r = kept(json.loads(one, **hooks))
            except ValueError:
                lines.append(one)
                continue
            if r is not None:
                lines.append(written(r))
        return "\n".join(lines) + "\n"


def recorded(case):
    folder = os.path.join(ROOT, "tests", "fixtures", "importers", "fhir", case)
    files = []
    for path in sorted(glob.glob(os.path.join(folder, "**", "*"), recursive=True)):
        if not os.path.isfile(path):
            continue
        name = os.path.relpath(path, folder).replace(os.sep, "/")
        if name.lower().endswith((".json", ".ndjson", ".jsonl", ".fhir")):
            with open(path, encoding="utf-8") as f:
                files.append([name, of_kinds(f.read())])
        else:
            files.append([name, "made up"])
    return files


def lines():
    server()
    from server.importers import _people, common, fhir
    out = []
    for case in CASES:
        files = recorded(case)
        out.append(line("recorded", [case, files], parsed(common, fhir, _people, files)))
    rng = random.Random(11)
    made = fixed()
    made += [upload(rng) for _ in range(220)]
    made += [home_upload(rng) for _ in range(90)]
    made += [mutated(rng, rng.choice([upload, upload, home_upload])(rng)) for _ in range(170)]
    for files in made:
        out.append(line("parse", [files], parsed(common, fhir, _people, files)))
    return out
