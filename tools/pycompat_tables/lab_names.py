"""lab_names: a function's name, its arguments as a JSON list, then what 0.4.2's own code gives for them as JSON.
The names are every lab's and alias of lab-aliases.json; the last argument of canonical, loinc_of and series is the
names read as reported (common.as_reported). A "panel_words" line gives, for each word of one of the server's sets, what
a panel of the prefix and that word is of. An "own" line is a list of one's own, a name and a code, then what
canonical_lab, loinc_of (a code that is false as none, as every caller takes it) and series_name (in a urinalysis) give
with that list."""
import contextlib, json, random

from pycompat_tables import _labs
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

# a word of each way a panel or a specimen says what was measured in
SPECIMEN_WORDS = [
    "blood", "Bld", "SERUM", "plasma", "clearance", "urine", "Urines", "urinary", "urinalysis", "urinalyses", "UA",
    "u/a", "Ur", "microalb", "microalbumin", "CSF", "cerebrospinal", "spinal fluid", "stool", "stools", "feces",
    "faeces", "fecal", "faecal", "saliva", "salivary", "sweat", "body fluid", "pleural fluid", "peritoneal fluid",
    "ascitic fluid", "synovial fluid", "joint fluid", "pericardial fluid", "amniotic fluid",
]
PANELS = [
    "", "CBC", "CMP", "Lipid panel", "Urinalysis", "Urinalysis, Complete w/Reflex to Culture", "CMP + UA",
    "Kidney profile with urine albumin", "Serum and urine", "Urine without microscopic", "UA w/o reflex",
    "Urinalysis with no culture", "Urine no microalbumin", "red blood cells urine", "White Blood Cell count, CSF",
    "occult blood, stool", "Stool Occult Blood", "24 hour urine", "Random Urine", "Timed Urine Collection",
    "Urine Dipstick", "CSF cell count and differential", "Body Fluid Cell Count", "Sweat Chloride", "Saliva Cortisol",
    "Fecal Immunochemical Test (FIT)", "Urine drug screen", "blood gas", "urine2", "2 urine", "urine_x", "urine-x",
    "curine", "urines'", "ur\u0131ne", "UR\u0130NE", "u\u017fe urine", "\u017fweat", "\u017ftool", "C\u017fF",
    "urine \u00b2", "urine x\u00b2", "urine \u00e9t\u00e9", "urine \u0663", "Urine,  microscopic\tonly",
    "urine" + " a" * 247, "urine " + "a " * 247 + "x", "urine" + " " * 495 + "zorb", "urine" + " " * 500,
    "a " * 249 + "urine", "a " * 250 + "urine", "x" * 496 + " ua",
]
# given with a test's name that is no lab's and one that is
TESTS = ["Glucose", "Zorb"]


# lists of one's own, each with what is asked of it: (name, code)
OWN = [
    ({"Zorb": {"loinc": None, "aliases": ["ZB"]}}, [("zb", ""), ("zb", "1-1")]),
    ({"Zorb": {"loinc": 0, "aliases": ["ZB"]}}, [("zb", ""), ("zb", "1-1"), ("zb", "0")]),
    ({"Zorb": {"loinc": [], "aliases": ["ZB"]}}, [("zb", "1-1")]),
    ({"Zorb": {"loinc": {}, "aliases": ["ZB"]}}, [("zb", "1-1")]),
    ({"Zorb": {"aliases": ["Both"]}, "Quux": {"aliases": ["BOTH"]}}, [("both", ""), ("Zorb", "")]),
    ({"Zorb": {"loinc": "1-1"}, "Quux": {"loinc": "1-1"}}, [("Zorb", "1-1")]),
]
# names read as reported, given as no name_norm has made them
UNEVEN = ["  ALT  (SGPT) ", "Sgpt!", "HEMOGLOBIN:", "Glucose,  Blood"]


@contextlib.contextmanager
def own_list(common, labs):
    """Within it, the server's list of lab names is labs"""
    kept = (common.lab_alias, common._by_loinc, common._displays)
    real = common._aliases_file
    common._aliases_file = lambda: {"labs": labs}
    for one in kept:
        one.cache_clear()
    try:
        yield
    finally:
        common._aliases_file = real
        for one in kept:
            one.cache_clear()


def listed(common):
    return list(dict.fromkeys(a for c, d in common.lab_defs().items() for a in [c] + d.get("aliases", [])))


def specimens():
    out = list(SPECIMEN_WORDS) + PANELS
    out += [w.upper() + " panel" for w in SPECIMEN_WORDS]
    out += ["Panel (" + w + ") 2" for w in SPECIMEN_WORDS]
    out += ["x" + w for w in SPECIMEN_WORDS] + [w + "x" for w in SPECIMEN_WORDS]
    return list(dict.fromkeys(out))


def made(chance, words):
    return "".join(chance.choice(words) + chance.choice([" ", " ", ", ", "/", "-", " + ", "\n", "_", ""])
                   for _ in range(chance.randrange(1, 7))).strip()


def lines():
    common, _ = _labs.server()
    chance = random.Random("lab_names")
    names = listed(common)
    loincs = [d["loinc"] for d in common.lab_defs().values() if d.get("loinc")]
    out = []

    def say(function, args, call, reported=()):
        with common.as_reported(reported):
            out.append(line(function, args, call()))

    def canonical(name, loinc, reported=()):
        say("canonical", [name, loinc, list(reported)], lambda: common.canonical_lab(name, loinc), reported)

    def loinc_of(name, reported=()):
        say("loinc_of", [name, list(reported)], lambda: common.loinc_of(name), reported)

    def series(name, loinc, panels, specimen, reported=()):
        say("series", [name, loinc, panels, specimen, list(reported)],
            lambda: common.series_name(name, loinc, *panels, specimen=specimen), reported)

    def specimen_said(name, panels, specimen):
        say("specimen_said", [name, panels, specimen],
            lambda: common.specimen_said(name, *panels, specimen=specimen))

    odd = ["99999-9", "  ", "2161-8", "  99999-9\t x " + "9" * 30, "\x1f"]
    for n, name in enumerate(names):
        own = common.lab_defs().get(common.lab_alias()[name.lower()], {}).get("loinc", "")
        other = loincs[n % len(loincs)]
        canonical(name, "")
        canonical([name.upper(), name.lower(), f"  {name}\t"][n % 3], own)
        canonical(name, [other, f" {own}\x1f", odd[n % len(odd)]][n % 3])
        loinc_of(name)
        word = SPECIMEN_WORDS[n % len(SPECIMEN_WORDS)]
        panel = PANELS[n % len(PANELS)] if len(PANELS[n % len(PANELS)]) < 60 else "Urinalysis"
        series(name, "", [], None)
        series(name, "", ["Urinalysis"], None)
        series(name, "", ["CMP", panel], None)
        series(name, "", [], word)
        series(name, [own, "99999-9", odd[n % len(odd)]][n % 3], ["Urinalysis"], word)
        if n % 6 == 0:
            reported = [common.name_norm(name)]
            canonical(name, own, reported)
            series(name, "99999-9", ["Urinalysis"], None, reported)
            loinc_of(name, reported)
            canonical(name.upper() + ".", "", reported)
    for name in ["", " ", "Zorb", "zorb (urine)", "Glucose (urine)", "CKD-EPI eGFR", "Glucose, Urine", "Sodium, Random Urine",
                 "HEMOGLOBIN\n", "\u0130NR", "ma\u017f", "Glucose" + " " * 500 + "urine", "urine " * 100]:
        for loinc in ("", "2345-7", "99999-9"):
            canonical(name, loinc)
            series(name, loinc, ["Urinalysis"], None)
        loinc_of(name)
    for n, text in enumerate(specimens()):
        specimen_said(TESTS[n % 2], [text], None)
        specimen_said(TESTS[n % 2], ["CBC"], text)
        specimen_said(text, ["Urinalysis"], None)
    for one in PANELS[:20]:
        for two in ("", "Urinalysis", "blood gas", "CSF"):
            specimen_said("Glucose", [one, two], None)
        for specimen in ("", "urine and serum", "plasma", "stool"):
            series("Glucose", "", [one], specimen)
    words = SPECIMEN_WORDS + common._OF_ANY.split() + ["without", "w/o", "no", "micro", "culture", "occult", "red",
                                                        "white", "cells", "serum", "CMP", "+", "fluid", "body"]
    for _ in range(500):
        specimen_said(chance.choice(TESTS), [made(chance, words) for _ in range(chance.randrange(3))],
                      made(chance, words) if chance.randrange(4) == 0 else None)
    # the limit of a panel, a blood panel before another, and the cut before spaces are joined
    long = "urine " + "a " * 300
    for n in (500, 501):
        specimen_said("Glucose", [long[:n]], None)
    specimen_said("Glucose", ["blood gas", "Urinalysis"], None)
    for n in (495, 500):
        specimen_said("Glucose", [], " " * n + "urine")
    sets = [("urine ", common._OF_ANY.split())]
    for one, known in common._OF_ONE.items():
        prefix = next(w for w in SPECIMEN_WORDS if common._measured_in(w) == {one}) + " "
        sets.append((prefix, sorted(known - set(common._OF_ANY.split()))))
    for prefix, known in sets:
        out.append(line("panel_words", [prefix, known],
                        [common.specimen_said("Zorb", prefix + w) for w in known]))
    for name in UNEVEN:
        for asked in ("ALT (SGPT)", "sgpt", "Hemoglobin", "Glucose, Blood"):
            canonical(asked, "", [name])
            loinc_of(asked, [name])
    for labs, asked in OWN:
        text = json.dumps({"labs": labs})
        with own_list(common, labs):
            for name, loinc in asked:
                out.append(line("own", [text, name, loinc], [
                    common.canonical_lab(name, loinc), common.loinc_of(name) or None,
                    common.series_name(name, loinc, "Urinalysis")]))
    return list(dict.fromkeys(out))
