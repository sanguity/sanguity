"""records_presets: the conditions server/presets.py suggests for made-up problem lists against the bundled
condition-presets.json, for the Rust that does the same. One list a line: the problems as JSON, a tab, the suggestions as
JSON."""
import json, os, random, re, sys

CRATE = "records"
SEED, LISTS = 20270104, 400

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

AROUND = ["", "", "", " ", "history of ", "h/o ", "hx ", "status post ", "s/p ", "family history of ", "fam hx ", "FHx ",
          "no family-history, ", "pre", "non-", "x", "2", "(", "é"]
AFTER = ["", "", "", " in remission", ", in full remission", " not in remission", " not yet in remission",
         " without achieving remission", " out of remission", " never went out of remission", " no longer out of remission",
         " remission not yet achieved", " in remission not requiring treatment", " without complications in remission",
         " didn't achieve remission", " hasn’t been in remission", " resolved", " unresolved", "s", "x", ")", " type 2"]
STATUS = ["", "", "active", "Resolved ", "INACTIVE", "entered-in-error", "in remission", "Remission", "ended", None, 5]
SYSTEMS = ["ICD-10-CM", "http://hl7.org/fhir/sid/icd-10-cm/", "urn:oid:2.16.840.1.113883.6.90", "SNOMED CT",
           "http://snomed.info/sct", "LOINC", None]
CODES = ["E11", "E11.9", "E11.A", "E78.01", "I10", "C91.11", "C9111", "C50.911", "Z85.3", "Z80.0", "F32.4", "F17.201",
         "N18.3", "e11 9", "E1", "44054006", "38341003", 44054006, True, "١٢", ""]
# words a negated remission is said with: before it ("not yet in remission") and after it ("remission was not achieved")
NEGATIONS = ["not", "without", "never", "no", "failed", "failed to", "failure to", "unable to",
             *(f"{verb}n{mark}t" for verb in ("did", "does", "has", "have", "had", "is", "was", "were") for mark in ("'", "\u2019"))]
BETWEEN = ["yet", "having", "have", "has", "had", "been", "achieve", "achieved", "achieving", "attain", "attained", "attaining",
           "reach", "reached", "reaching", "in", "a", "complete", "full", "partial", "or", "sustained", "early", "to", "longer",
           "currently", "clinical", "hematologic", "haematologic", "molecular"]
AFTERWARDS = [*(f"{verb} not achieved" for verb in ("was", "has", "had", "is", "been")), "not yet achieved", "not been achieved",
              "never achieved", "not attained", "not reached", "not obtained"]
PAST = ["remission", "history of", "h/o", "hx", "resolved", "status post", "s/p"]
OTHERS = ["family history", "family histories", "family hist", "family hist.", "family hx", "family h/o", "fam history",
          "fam. hx", "fhx", "family-history"]
# ICD-10-CM codes around those whose titles say in remission: one for each of the pattern's ways, and their neighbours
REMISSIONS = ["C81.0A", "C82.9A", "C83.0A", "C84.0A", "C84.6A", "C84.8A", "C84.9A", "C84.AA", "C84.ZA", "C84.7B", "C84.7A", "C85.1A",
              "C86.01", "C87.01", "C88.01", "C89.11", "C90.01", "C91.11", "C95.91", "E11.A", "E11.9", "F10.11", "F11.21", "F16.91",
              "F17.11", "F17.201", "F17.291", "F18.11", "F19.21", "F30.3", "F30.4", "F30.5", "F31.7", "F31.6", "F32.4", "F32.5",
              "F32.3", "F33.4", "F50.014", "F50.024", "F50.25", "F50.814", "F50.89", "F64.A", "F64.8"]


def members(presets, doc):
    """A problem list for each member of the sets server/presets.py reads by"""
    name = next(c for c in doc["conditions"] if "after" not in c)["name"]
    snomed = next(k for c in doc["conditions"] for k in c.get("snomed", []))
    said = lambda text: [{"name": f"{name} {text}"}]
    coded = lambda system, code, name="zz": [{"name": name, "system": system, "code": code}]
    yield from ([{"name": name, "status": status}] for status in sorted(presets.ENDED))
    yield from (coded(system, "E11.9") for system in sorted(presets.ICD10))
    yield from (coded(system, snomed) for system in sorted(presets.SNOMED))
    yield from (coded("ICD-10-CM", f"{code}.99", name) for code in [*presets.ICD_FAMILY, *presets.ICD_PAST])
    yield from (coded("ICD-10-CM", code, name) for code in REMISSIONS)
    # a letter whose capital is ASCII ("ß" is "SS")
    yield from (coded("ICD-10-CM", f"e11{c}") for c in map(chr, range(128, 0x110000)) if c.upper().isascii())
    # (a word the pattern gains must be added here)
    assert all(re.fullmatch(presets._FILL, word) for word in BETWEEN)
    yield from (said(f"{word} remission") for word in NEGATIONS)
    yield from (said(f"{word} out of remission") for word in NEGATIONS)
    yield from (said(f"not {word} remission") for word in BETWEEN)
    yield from (said(f"remission {words}") for words in AFTERWARDS)
    yield from (said(words) for words in PAST)
    yield from ([{"name": f"{words} {name}"}] for words in OTHERS)
    # a name of the most characters read, and of one more
    yield from ([{"name": name.ljust(most)}] for most in (presets.READ, presets.READ + 1))


def lists():
    from server import presets
    r, doc = random.Random(SEED), presets.load()
    words = [w for c in doc["conditions"] for w in [c["name"], *c["synonyms"], *c.get("except", [])]]
    icd = [k for c in doc["conditions"] for k in c.get("icd10", [])]
    snomed = [k for c in doc["conditions"] for k in c.get("snomed", [])]

    def problem():
        name = r.choice(AROUND) + r.choice(words) + r.choice(AFTER)
        if r.random() < 0.15:
            name += " and " + r.choice(words)
        name = r.choice([name, name, name.upper(), name.title()])
        p = {"name": r.choice([name] * 30 + [None, 7, name + " " * 500, ""])}
        if r.random() < 0.5:
            p["status"] = r.choice(STATUS)
        if r.random() < 0.4:
            p["system"] = r.choice(SYSTEMS)
            p["code"] = r.choice([r.choice(CODES), r.choice(icd), r.choice(icd) + "9", r.choice(snomed)])
        if r.random() < 0.05:
            p["type"] = r.choice(["Allergy", "allergy intolerance", "condition", None])
        return p
    for _ in range(LISTS):
        problems = [problem() for _ in range(r.choice([1, 1, 1, 2, 5]))]
        if r.random() < 0.05:
            problems.append(r.choice([None, "text", 3]))
        yield problems, presets.suggestions(doc, problems)
    for problems in members(presets, doc):
        yield problems, presets.suggestions(doc, problems)


def lines():
    return ["\t".join((json.dumps(given), json.dumps(got))) for given, got in lists()]
