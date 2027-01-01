"""clinical: a function's name, its arguments as a JSON list, then what 0.4.2's importers/common gives, as JSON: values,
vital signs, hospital stays and the other words importers share. The fixed arguments first, those the fixtures hold,
and seeded mixtures after."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import MODES, NUMBERS, line, number
from pycompat_tables.days import harvest

CRATE = "records"
UNICODE = "15.0.0"

BOUNDS = ["", "<", ">", "<=", ">=", "=<", "=>", "\u2264", "\u2265", "< =", "<or=", "> OR =", "> Or", "=", "<<", "~", " <"]
UNITS = [
    "", " ", "lb", "lbs", "LB", "lb.", "lb..", " Kg ", "kg", "kgs", "KILOGRAM", "kilograms", "g", "gm", "gram", "grams",
    "oz", "[oz_av]", "[lb_av]", "ounce", "ounces", "pound", "pounds", "st", "mg", "[kg_av]", "cm", "CM", "m", "in",
    "[in_i]", "[in_us]", "ft", "mm", "f", "F", "c", "C", "Cel", "cel", "celsius", "Celsius", "fahrenheit", "degF",
    "deg F", "[degF]", "degC", "deg C", "\u00b0F", "\u00b0C", "\u2103", "\u2109", "degree c", "degrees Fahrenheit",
    "degr c", "deg", "degs c", "K", "\u212a", "mmHg", "bpm", "%", "/min", "kg/m2", "None", "x" * 30, "\u00e9" * 25,
]
CODES = ["8302-2", "8306-3", "8310-5", "8867-4", "8480-6", "8462-4", "59408-5", "2708-6", "9279-1", "39156-5",
         "9843-4", "8287-5", " 8302-2 ", "29463-7", "", "8302", "2345-7"]
VALUES = [0, 1, 37, 100, 180, -4, 0.0, 36.6, 37.05, 81.65, 98.6, 100.4, 12.25, 2.675, 1e9, 1.78, 10**20, 123456789]
ORGS = ["", "Northfield Lab", "Maple Grove \u00b7 West"]
MONTHS = ["Jan", "feb", "MAR", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Sept", "March", "\u017fep", ""]
DATES = ["2026-03-01", "2026-03-02", "2026-03-04", "2026-03-07", "2026-02-28", "2024-12-31", "2025-01-02",
         "20260305", "2026-03-01T23:00:00", "2026-03-04T01:00:00", "2026-03-04T01:00:00-05:00", "2026-03-06T00:00:00Z",
         "2026-03-06T12", "2026-03", "2026-13-01", "unknown", ""]
PARTLY = ["", "2010", "2010-03", "201003", " 2010 ", "2010-13", "2010-00", "2010-3", "2010-03-01", "20100301", "10",
          "\u0662\u0660\u0661\u0660", "2010-", "2010/03", "201012", "2010-12\n", "abcd", "2010-1x"]
ADMITTED = ["Mar 02, 2026", "Mar 2, 2026", "mar  2,  2026", "MAR 02,\n2026", "Feb 30, 2026", "Feb 29, 2024", "Mar 02 2026",
            "Mar02, 2026", "Mar 02,2026", "Mar 02, 26", "Mar 02, 0005", "Mar 02, 0000", " Mar 02, 2026", "Mar 02, 2026 ",
            "Mar 32, 2026", "Mar 00, 2026", "Mar 31, 2026", "Mar 1\u0663, 2026", "Mar \u0663, 2026",
            "Mar 02, \u0662\u0660\u0662\u0666", "Mar  5 , 2026", "March 02, 2026", "Sept 02, 2026",
            "\u017fep 02, 2026", "2026-03-02", "", "Mar"]


def values():
    for bound in BOUNDS:
        for printed in NUMBERS:
            yield bound + printed
        yield bound + " 60"
        yield bound + "0,5"
    yield from (None, True, False, 0, 5, -7, 10**20, 0.5, -0.0, 5.0, [], ["5"], {}, {"value": 5})


def lines():
    _labs.server()
    from server.importers import common
    rng = random.Random(1)
    out = []

    def said(name, args, gave):
        out.append(line(name, args, gave))

    for v in ("=<5", "\u2265 60", "1,250", "> OR = 60"):
        said("value_number", [v, None], number(common.value_number(v)))
    for i, v in enumerate(values()):
        mode = MODES[i % 3]
        said("value_number", [v, mode], number(common.value_number(v, mode)))
    for _ in range(3000):
        v = rng.choice(["", " "]) + rng.choice(BOUNDS) + rng.choice(["", " ", "\t", "\xa0"]) + rng.choice(NUMBERS)
        mode = rng.choice(MODES)
        said("value_number", [v, mode], number(common.value_number(v, mode)))
    units = UNITS + harvest(r'"unit"\s*:\s*"([^"\\]{1,20})"', 100) + harvest(r' unit="([^"&]{1,20})"', 100)
    for unit in units:
        for x in (None, 81.65, rng.choice(VALUES)):
            said("pounds", [x, unit], number(common.pounds(x, unit)))
            said("fahrenheit", [x, unit], number(common.fahrenheit(x, unit)))
        for code in ("8302-2", "8310-5", "9843-4", rng.choice(CODES)):
            x = rng.choice([None, *VALUES])
            got = common.vital(code, x, unit)
            said("vital", [code, x, unit], got and [got[0], number(got[1]), got[2]])
    for code in CODES:
        got = common.vital(code, 5, "cm")
        said("vital", [code, 5, "cm"], got and [got[0], number(got[1]), got[2]])
    for _ in range(1000):
        x, unit = rng.choice([rng.randrange(-100, 3000), rng.randrange(0, 100000) / 100]), rng.choice(units)
        said("pounds", [x, unit], number(common.pounds(x, unit)))
        said("fahrenheit", [x, unit], number(common.fahrenheit(x, unit)))
    for size in [1, 2, 9, 10, 11, 12, 30] + [rng.randrange(1, 15) for _ in range(100)]:
        readings = [["Weight" if size % 2 else rng.choice(["Weight", "Height", "weight"]), rng.choice(units)]
                    for _ in range(size)]
        said("units_not_known", [readings], common.units_not_known([tuple(r) for r in readings]))
    for status in ["", "Active", "Last on a visit's list 2026-03-01", "last ON A VISIT'S LIST 2026-03-01 more",
                   "La\u017ft on a v\u0130sit's list 2026-02-30", "Last on a visit's list 2026-3-1",
                   " Last on a visit's list 2026-03-01", "Last on a visit's list \u0662\u0660\u0662\u0666-03-01",
                   "Last on a visit's list", "Last on a visit's list 2026-03-0", "Last on a visit's list 2026/03/01"]:
        said("last_listed", [status], common.last_listed(status))
    for n in (0, 1, 2, 12):
        for org in ORGS:
            said("lab_day_title", [n, org], common.lab_day_title(n, org))
    for _ in range(600):
        args = [rng.choice(DATES[:8]), rng.choice(DATES[:8]), rng.choice(["Inpatient", "ICU", ""]), rng.choice(ORGS),
                rng.choice(["Visit list", "Results"]),
                rng.choice([None, ["2026-03-01T08:00:00-05:00", "2026-03-04T11:00:00"]])]
        said("stay", args, common.stay(*args[:5], exact=args[5] and tuple(args[5])))
    # the first ten characters can be a time too, and nights are whole days between them; or no day at all
    for admit, discharge in (("2026W09 12", "2026W10 06"), ("2026W09 06", "2026W10 12"), ("2026W10 12", "2026W09 06"),
                             ("2026-03-01", "2026W10 23"), ("2026-13-01", "2026-03-04"), ("2026-03-01", "unknown"),
                             ("", "")):
        args = [admit, discharge, "ICU", "", "Visit list", None]
        try:
            got = common.stay(*args[:5])
        except ValueError:
            got = None
        said("stay", args, got)
    for adm in ADMITTED:
        admissions = [[adm, ["2026-03-04T08:00:00", "2026-03-03T09:00:00"]]]
        said("inferred_stays", [admissions, [], "Northfield"], common.inferred_stays(dict(admissions), [], "Northfield"))
    for _ in range(600):
        times = [rng.choice(DATES[:12]) for _ in range(rng.randrange(0, 7))]
        if rng.randrange(3) == 0:
            times = [f"2026-03-{rng.randrange(1, 29):02}T{rng.randrange(24):02}:{rng.randrange(60):02}:00"
                     for _ in range(rng.randrange(1, 9))]
        admissions = [[a, [rng.choice(DATES[:8]) for _ in range(rng.randrange(1, 4))]]
                      for a in rng.sample(ADMITTED[:6], rng.randrange(0, 3))]
        org = rng.choice(ORGS)
        try:
            got = common.inferred_stays(dict(admissions), times, org)
        except (ValueError, TypeError):
            got = None
        said("inferred_stays", [admissions, times, org], got)
    # times that keep an offset once cut to 19 characters: two that say one, and one of each kind
    for times in (["2026-03-01T23:00+14", "2026-03-04T01:00-12"], ["2026-03-01T01:00-12", "2026-03-04T23:00+14"],
                  ["2026-03-01T10:00Z", "2026-03-02T10:00:00"], ["2026-03-01T10:00:00", "2026-03-02T10:00Z"]):
        try:
            got = common.inferred_stays({}, times, "")
        except (ValueError, TypeError):
            got = None
        said("inferred_stays", [[], times, ""], got)
    for written in PARTLY + [rng.choice(["2010", "1999", "20x0"]) + rng.choice(["", "-", "-0", "0", "1"])
                             + rng.choice(["", "1", "2", "3", "13"]) for _ in range(200)]:
        said("partly", [written], common.partly(written))
    words_lines(rng, out)
    # every character upper() changes, for the capitals the words take
    out += [line("upper", [chr(point)], chr(point).upper()) for point in range(0x110000)
            if not 0xD800 <= point <= 0xDFFF and chr(point).upper() != chr(point)]
    return out


# what an allergy record's words are made of: what says none is known, and what may name one
SAID = ["NKA", "NKDA", "NKFA", "nka", "N.K.D.A.", "N.K.A", "n.k.f.a.", "N. K. D. A.", "NK", "NKMA", "no known", "no",
        "none", "known", "none known", "drug", "drugs", "medication", "food", "latex", "environmental", "insect", "animal",
        "hevea brasiliensis latex", "penicillin", "peanut", "sulfa", "allergy", "allergies", "allergic", "intolerance",
        "intolerances", "sensitivities", "adverse reactions", "reaction", "history of", "to", "any", "or", "and", "&", "/",
        ",", ";", ".", ":", "(", ")", "[", "]", " - ", "-", "\u2013", "\u2014", "except", "but", "on file", "on record",
        "at this time", "reported", "recorded", "documented", "current", "active", "confirmed", "verified", "situation",
        "finding", "patient reports", "Patient reported", "Allergies:", "Drug allergies:", "Food allergies:",
        "Known medication allergies :", "denies", "not on file", "not specified", "unknown", "n/a", "NA", "other", "?", "!",
        "\u017f", "\u212a", "\u0130", "\u0131", "\u00e9", "\u00df", "7", "x"]
PHRASES = [
    "", "NKDA", "No known drug allergies", "N.K.D.A.", "N. K. D. A.", "n.k.d.a", "NKDA.", "Penicillin", "NKA", "NKA, NKDA",
    "NKDA/NKFA", "No known allergies (NKA)", "NKDA (No Known Drug Allergies)", "NKDA - No known drug allergies",
    "No known food or drug allergies", "No known food, drug, or environmental allergies", "No known latex allergy",
    "No known allergies to medications", "No known allergies to any food or drug", "No known allergies on file",
    "No Known Medication Allergies", "No known allergy (situation)", "No Known Allergies [NKA]",
    "No known drug allergies \u2014 NKDA", "NKFA (no known food allergies)", "NKFA", "N.K.A.", "none known",
    "Allergies: none known", "Allergies: NKDA", "NO KNOWN ALLERGIES", "  No  known allergies ", "NKDA; NKFA",
    "Drug allergies: NKDA", "Food allergies: NKFA", "Drug allergies: NKFA", "Medication allergies: no known drug allergies",
    "Drug allergies: none known; NKFA", "Allergies: no known allergies (confirmed)", "NKDA; verified", "No drug allergy",
    "No food or drug allergies", "No drug allergies (NKDA)", "No known history of drug allergy (situation)",
    "No known drug allergies except penicillin", "NKDA; latex", "None reported for food, peanuts cause hives",
    "Denies allergies to penicillin but reports rash with sulfa", "NKDA, latex", "NKDA. Latex allergy",
    "No known drug, latex allergy", "No allergies apart from penicillin", "No known allergies. Bee stings",
    "No known allergies?", "NKDAlin", "None", "Unknown", "Not on file", "Allergies", "Confirmed", "NKA-NO KNOWN ALLERGIES",
    "Patient reports no known drug allergies", "patient reported no reactions", "No reactions", "Drug allergy", "Other",
    "Confirmed. NKDA", "NKDA. Penicillin. Confirmed", "Allergies: confirmed", "(verified) NKA",
    "NKDA; confirmed; verified", "Allergies: no known allergies to latex",
    "No known Hevea brasiliensis latex allergy (situation)", "No known animal allergy (situation)",
    "No known active allergies", "No known reported allergies", "No known recorded allergies",
    "No known documented allergies", "No known insect allergies", "No known seasonal allergies",
    "No known medical allergies", "No known medicinal allergies", "No known allergy to contrast",
    "No known sensitivities", "No known adverse reactions", "No known allergies on record",
    "No known allergies at this time", "NKDA (finding)", "Known allergies: none known", "Food/drug allergies: none known",
    "None known " + "x" * 200, "NKDA" + " " * 196, "NKDA" + " " * 197, "nk\u017fa", "no \u212anown allergie\u017f",
    "n.\u212a.a.", "xn.k.a.", "n.k.a.x", "n.k.a..n.k.a.", "n.k.a.n.k.a.", "n.k.a n.k.a", "NKA", "N.K.D.A. N.K.F.A.", "n.k. a", "n .k.a.",
]
SYSTEMS = [
    "", " ", "SNOMED CT", "snomed", "http://snomed.info/sct", "2.16.840.1.113883.6.96", "urn:oid:2.16.840.1.113883.6.96",
    "12.16.840.1.113883.6.96", ".2.16.840.1.113883.6.96", "2.16.840.1.113883.6.961", "\u06632.16.840.1.113883.6.88",
    "RxNorm", "http://www.nlm.nih.gov/research/umls/rxnorm", "2.16.840.1.113883.6.88", "NDC", "ATC", "AIR", "UNII",
    "unii", "fdb", "CVX", "sct", "a sct b", "asct", "sctx", "air_", "whocc", "http://www.whocc.no/atc",
    "http://fdasis.nlm.nih.gov", "NDF-RT", "ndfrt", "xndfrt", "ndfrtx", "MED-RT", "medrt", "First DataBank", "firstdatabank",
    "first  data bank", "Medi-Span", "medispan", "Multum", "ICD-10-CM", "ICD-10", "icd9", "xicd", "SNOMED",
    "http://hl7.org/fhir/sid/icd-10-cm", "http://hl7.org/fhir/sid/icd-10", "urn:oid:2.16.840.1.113883.6.90",
    "2.16.840.1.113883.6.90", "urn:oid:2.16.840.1.113883.6.3", "2.16.840.1.113883.6.3", "urn:oid:2.16.840.1.113883.4.9",
    "2.16.840.1.113883.4.9", "2.16.840.1.113883.4.91", "urn:oid:2.16.840.1.113883.3.26.1.5", "2.16.840.1.113883.3.26.1.5",
    "2.16.840.1.113883.3.26.1.50", "2.16.840.1.113883.12.292", "2.16.840.1.113883.12.2920", "urn:epic:portal",
    "1.2.840.114350", "snom\u0130d", "\u017fnomed", "rxnor\u212a", "\u0130CD",
]
CODES_SAID = ["", " ", "7980", "716186003", "409137002", "429625007", "428607008", "160244002", "716184000",
              "1003774007", "716220001", "428197003", " 716186003 ", "Z88.0"]
RELATION_SAID = ["", " ", "mother", "Mother of the bride", "\u00e4ldre bror", "\u00dfis", "\u01c6 aunt", "\ufb01ancee",
                 "  two   words ", "7th cousin", "\u0149ephew", "\u0264 kin", "\u019b kin"]


def words_lines(rng, out):
    common = _labs.server()[0]

    def said(name, args, gave):
        out.append(line(name, args, gave))

    def make(most):
        glue = rng.choice([" ", " ", " ", ""])
        return glue.join(rng.choice(SAID) for _ in range(rng.randrange(1, most)))

    xml = harvest(r'displayName="([^"&]{2,80})"', 150) + harvest(r'"(?:text|display)"\s*:\s*"([^"\\]{2,80})"', 150)
    texts = PHRASES + xml + [make(7) for _ in range(3000)]
    for words in texts:
        said("none_parts", [words], common.none_parts(words))
        said("says_more", [words], common.says_more(words))
    for words in PHRASES + [make(6) for _ in range(500)]:
        said("no_name", [words], common.no_name(words))
        said("spelled", [words], common.spelled(words))
        said("only_none_said", [words], common.all_none(words, common.NONE_SAID))
        p = {"name": "Allergy: " + words}
        if rng.randrange(2):
            p = {"substance": words}
        if rng.randrange(6) == 0:
            p["code"] = rng.choice(CODES_SAID)
        said("allergy_name", [p], common.allergy_name(p))
        said("says_none_known", [p], common.says_none_known(p))
    for p in ({}, {"substance": 0, "name": ["a"]}, {"name": 5}, {"name": "Allergy:NKDA"}, {"name": "Allergy:  Latex"},
              {"name": "allergy: NKDA"}, {"substance": "", "code": 716186003}, {"code": None}):
        said("allergy_name", [p], common.allergy_name(p))
        said("says_none_known", [p], common.says_none_known(p))
    for system in SYSTEMS:
        for code in ("7980", "716186003", ""):
            said("names_something", [code, system], common.names_something(code, system))
            said("second_code", ["", code, system], common.second_code("", code, system))
    for code in sorted(common.NONE_CODES):
        said("second_code", ["Recorded words", code, ""], common.second_code("Recorded words", code, ""))
    for value in (7, -12, 10**20, 7.5, 7.0, 1e16, True, False, None, "  two \n words ", [], {}):
        said("line", [value], common._line(value))
    for words in ("food", "NKFA", "drug and food", "medicines", "nkda environmental", "seafood", "latex", ""):
        said("kinds", [words], common.kinds(words))
    for _ in range(800):
        args = [rng.choice(["", " ", "Penicillin  V"]), rng.choice(CODES_SAID), rng.choice(SYSTEMS)]
        said("second_code", args, common.second_code(*args))
    for _ in range(700):
        substance = rng.choice(["", "Penicillin", "  Sulfa \n drugs ", "NKDA", "No known allergies"])
        reactions = [rng.choice(["", "Hives", "hives", " Rash ", "Hives", "Anaphylaxis"]) for _ in range(rng.randrange(4))]
        kw = {"severity": rng.choice(["", "mild", "Moderate", "severe", "life-threatening", "\u00e9lev\u00e9e", "-"]),
              "criticality": rng.choice(["", "high", "Low", "unable-to-assess", "\u00dfx"]),
              "status": rng.choice(["", " Active ", "Resolved"]), "date": rng.choice([None, "", "2010-01-15"]),
              "src": rng.choice(["", "Northfield  Lab"]), "code": rng.choice(CODES_SAID),
              "system": rng.choice(["", "RxNorm", "SNOMED CT"]),
              "written": rng.choice(["", "2010", "2010-01", "2010-01-15"])}
        for phone in (False, True):
            common_dated = common.dated
            if phone:
                common.dated = lambda date, written: ({"dated": common.partly(written)}
                                                      if date and common.partly(written) else {})
            try:
                p = common.allergy(substance, reactions, **kw)
            finally:
                common.dated = common_dated
            args = [substance, reactions, *(kw[k] for k in ("severity", "criticality", "status", "date", "src", "code",
                                                            "system", "written")), phone]
            said("allergy", args, p)
        beside = [rng.choice([make(6), "Hives", "NKDA", "none", "Penicillin rash", "PENICILLIN RASH", "x" * 600,
                              "Sulfa drugs", "no reactions"]) for _ in range(rng.randrange(5))]
        said("with_note", [p, beside], common.with_note(dict(p), beside))
    long = ["word %03d " % i * 12 for i in range(9)]
    said("with_note", [{"substance": "NKDA"}, long], common.with_note({"substance": "NKDA"}, long))
    codes = ["", *common.RELATIONS, "mth", " FTH ", "ZZZ", "\u00dfx", "m\u00fcm"]
    for code in codes:
        words = rng.choice(RELATION_SAID)
        said("relation_word", [code, words], common.relation_word(code, words))
    for words in RELATION_SAID:
        said("relation_word", ["", words], common.relation_word("", words))
    for word in [*common.RELATIONS.values(), "MOTHER", "relative", "", "Uncle "]:
        said("relation_code", [word], common.RELATION_CODE.get(word.lower()))
    for value in (None, True, False, 0, 52, 18, -1, 10**20, 52.0, 1.5, 1e20, 1e-7, 100000.0, 1234567.0, "", "  ", " 52 ",
                  "52", "about 50", [], {}, ["a"]):
        for unit in ("", "a", "A", "yr", "Yrs", "year", "years", "y", "ann", "mo", "month", "wk", "week", "d", "day",
                     "Day ", "decades", " months ", "\u00c5"):
            said("age_text", [value, unit], common.age_text(value, unit))
    for number_said in ("", "2", " 2 ", "3"):
        for of in ("", "3", " of  ", "2"):
            said("dose_text", [number_said, of], common.dose_text(number_said, of))
    names = ["", " ", "Influenza", "  Tdap \n booster "]
    for _ in range(400):
        fields = {k: rng.choice(["", " ", "2 of 3", "Left  arm", "Northfield"])
                  for k in rng.sample(common.IMMUNIZATION_FIELDS, rng.randrange(len(common.IMMUNIZATION_FIELDS)))}
        args = [rng.choice(names), rng.choice(names)]
        said("immunization", [*args, list(fields.items())], common.immunization(*args, **fields))
    texts_of = ["", " ", "Asthma", " Heart \n attack ", "52", "18 months", "line\nline "]
    for _ in range(600):
        conditions = [{k: rng.choice(texts_of) for k in ("name", "code", "system", "onset", "note")}
                      for _ in range(rng.randrange(3))]
        for c in conditions:
            c["death"] = rng.randrange(4) == 0
        who = {"relation": rng.choice(texts_of), "name": rng.choice(texts_of),
               "deceased": rng.choice([None, True, False]), "death_age": rng.choice(["", "", " ", "61"]),
               "note": rng.choice(texts_of), "date": rng.choice([None, "", "2026-03-01"]), "src": rng.choice(texts_of),
               "code": rng.choice(["", "mth", " FTH ", "\u00dfx"])}
        got = common.family_member(who["relation"], conditions, **{k: v for k, v in who.items() if k != "relation"})
        said("family_member", [who, conditions], got)
