"""shown: a lab series' name as it is shown, and how many results a lab day is said to hold. A function's name, its
arguments as a JSON list, and what 0.4.2's common gives for them; an object is written as its [key, value] pairs, so
their order is held.

  one          [name]: lab_display, tidy_lab_name, panel_name and sanguity_name
  panel        [name]: panel_name, for words of every pair and triple of letters a word may start with
  names        [series, rows, reserved]: lab_names
  chosen       [name, nicknames, shown]: display_name
  renamed      [name, nicknames, shown]: renamed
  day          [body, details of each labitem]: lab_day_counted
  days         [events, details, days]: lab_days_counted, each event as it is left
"""
import copy, json, os, random

from pycompat_tables import _labs
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

VECTORS = os.path.join(_labs.ROOT, "tests", "fixtures", "lab-name-tidy.json")
WORDS = ["HEPATITIS", "C", "ANTIBODY", "IRON", "AND", "TIBC", "PROTEIN", "GLUCOSE", "URIC", "ACID", "SERUM", "PLASMA",
         "URINE", "SPINAL", "FLUID", "BLASTS", "NEUTROPHILS", "NEUT", "LYMPHOCYTES", "EOS", "NRBC", "RETIC", "TPO",
         "ABS", "DAT", "CONTROL", "SPECIMEN", "TYPE", "W/", "W/O", "W/OX", "XW/O", "DIFF", "VITAMIN", "D", "D,",
         "25-HYDROXY", "A1C", "NT-PROBNP", "THYROID", "SCREEN", "PHOSPHORUS", "STRAND", "WRIGHT", "KNOWN", "PSYCH",
         "RHYTHM", "GNOME", "SWELL", "TWIST", "CHLORIDE", "SCHEDULE", "SQUAMOUS", "LENGTH", "BIRTH", "MONTHS", "FIRST",
         "ACETYL", "YEAST", "OSMOLALITY", "EPITHELIAL", "Total", "Uric", "Serum", "Ratio", "pH", "Marker", "zorb", "Abs",
         "A/B", "O&P", "-", "--", ":", "#", "1", "25", "1,25", "(BETA)", "Uric-", "SODIUM", "PLATELET", "COUNT"]
ENDS = ["", "", "", ":", " -", "-", "::", " :", " %", "%", " PERCENT", " Percent", " RELATIVE", " Relative", " relative",
        " ABSOLUTE", " Absolute", " ABS", " UA", " Ua", " CSF", " csf", ", UA", ", CSF", ",%", " ,%", ", Absolute",
        " , Absolute", ",Absolute", ", Relative", ", Auto", " %, Auto", " Absolute, AUTO", "%,auto", " Absolute %",
        " %, CSF", " Auto Control", ", Auto:", " , ,  %", " %:", " Absolute -"]
TAILS = ["", "", "", "", "", " (Northfield Lab)", " (Northfield Clinic (East))", " (External) (Northfield Clinic)",
         " (mg/dL)", "(x)", " ()", " (A) B", " (A", " A)", " (A):", " (A) (B) ", " ((A)", " (LOINC 2888-6)", ") (", " ("]
ODD = ["", " ", "\t:\n", ":", "-", " -", "%", "(x)", "()", "ACTH", "APTT", "a\x1cb", "A\x85B", "A\xa0B %",
       "\u00c9OSINOPHILS %", "GLUCOSE \u00b5", "\u0130ON", "\uff21\uff22", "\u039f\u03a3 RESULT", "\u2460 COUNT",
       "X::", "X (Y):", "X (Y", "Lymphocytes Absolute %", "DAT Auto Control", "TPO Abs", "PROTEIN, UA", "Uric Acid UA",
       "Serum UA", "IRON AND TIBC", "SPECIMEN TYPE:", "Blasts, Absolute", "Blasts Absolute", "Neutrophils %",
       "Neutrophils%", "Neutrophils %, Auto", "Eosinophils %, Auto", "Eosinophils %", "SODIUM", "TEMPERATURE",
       "Temperature", "D-Dimer", "d dimer", "Platelet Count", "Platelets", "PLATELETS", " platelet  count ", "HGB",
       "LDL Cholesterol (Calculated)", "CMV PCR (log)", "CMV PCR (log) (Northfield Clinic)", "Sodium, Blood",
       "Glucose, Blood", "Glucose, Fasting", "Total Bilirubin", "GLUCOSE " * 25, "GLUCOSE " * 26, "x" * 200, "X" * 201,
       "Sodium, Blood (" + "y" * 300 + ")", "Total Bilirubin (" + " (" * 40 + ")", "Platelet Count ()",
       "Platelet Count (LOINC 777-3)", "Bands Absolute (x)", "Bands Absolute (LOINC 1-1)", "SCREENING--25",
       "SCREENING- 25", "ABANDON RELATIVE", "TOMBAND, Relative", "GLUCOSE " * 24 + "PROTEIN1",
       "GLUCOSE " * 24 + "PROTEIN12", "IRON) AND (TIBC)", "CBC W/O_X", "ZORB_ABS, UA", "ZORB_NEUT RELATIVE",
       "ZORB PERCENT %", "GLUCOSE, CSF, CSF", "CSF GLUCOSE, CSF"]
# the starts of a white-cell word
CELLS = ["neut", "lymph", "mono", "eos", "baso", "band", "blast", "seg", "gran", "myelo", "promyel", "metamyel",
         "nrbc", "retic"]
NICKS = ["Platelets", "Platelet Count", "platelet-count", "PLATELETS!", "Sugar", "sugar ", "", "  ", "\ufeff", "\x1c",
         "\x85", "\u3000", "D-dimer", "d dimer", "Bilirubin, total", "Specimen type", "\u0130ON", "i\u0307on", "-", "()",
         5, None, True, ["x"], {"a": "b"}]


def pairs(value):
    """An object as its [key, value] pairs, in their order"""
    return [[k, v] for k, v in value.items()]


def lines():
    common, _ = _labs.server()
    chance = random.Random("shown")
    defs = common.lab_defs()
    listed = [n for c, d in defs.items() for n in [c, *d.get("aliases", []), d.get("display")] if n]
    with open(VECTORS, encoding="utf-8") as f:
        vectors = json.load(f)
    fixtures = [n for v in vectors["tidy"] for n in [v["name"], v.get("shown"), *v.get("beside", [])] if n]
    fixtures += [n for group in vectors["panel_name"].values() for n in group]

    def made():
        if chance.randrange(5) == 0:
            name = chance.choice(listed)
            name = chance.choice([name, name.upper(), name.lower(), name + " ", "  " + name.replace(" ", "  ")])
        else:
            name = chance.choice([" ", " ", " ", ", ", "  "]).join(
                chance.choice(WORDS) for _ in range(chance.randrange(1, 5)))
        return name + chance.choice(ENDS) + chance.choice(TAILS)

    every = list(dict.fromkeys([*ODD, *listed, *(n.upper() for n in listed), *fixtures,
                                *(f"{n} (Northfield Lab)" for n in listed),
                                *(f"{w} ZQX" for w in sorted(common.LAB_WORDS)), 
                                *(f"{c} RELATIVE" for c in CELLS), *(made() for _ in range(3000))]))
    out = [line("one", [n], [common.lab_display(n), common.tidy_lab_name(n), common.panel_name(n),
                             common.sanguity_name(n)]) for n in every]

    letters, starts = "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "BCDGHKLMNPQRSTW"
    for a in letters:
        words = " ".join(f"{a}{b}{end}" for b in letters for end in ("ANT", "NNA"))
        out.append(line("panel", [words], common.panel_name(words)))
    for a in starts:
        words = " ".join(f"{a}{b}{c}{end}" for b in "CHKPT" for c in "HLRN" for end in ("ANT", "NNA"))
        out.append(line("panel", [words], common.panel_name(words)))

    def like(name):
        """A name that may read as another: its case, spacing or punctuation changed, or Sanguity's name for it"""
        return chance.choice([name, name.upper(), name.lower(), name.replace(" ", ""), name + " %", name.replace("%", " %"),
                              common.sanguity_name(name) or name, name + ":"])

    close = [n for n in ODD if len(n) < 100] + listed

    def some(most):
        picked = [chance.choice(close if chance.randrange(4) else every) for _ in range(chance.randrange(most))]
        return picked + [like(chance.choice(picked)) for _ in range(chance.randrange(3)) if picked]

    for series, rows, reserved in [
            (["Platelet Count", "Platelets"], [], []), (["Platelet Count", " PLATELETS "], [], []),
            (["Hemoglobin", "HGB"], [], []), (["Neutrophils%", "Neutrophils %"], [], []),
            (["Sodium, Blood"], ["SODIUM"], []), (["TEMPERATURE"], [], ["Temperature"]),
            (["TEMPERATURE"], [], ["Temperature", "temperature", "TEMPERATURE"]),
            (["Temperature"], [], ["Temperature"]), (["Blasts, Absolute", "Blasts Absolute"], [], []),
            (["TEMPERATURE"], [], ["TEMPERATURE"]), (["ZORB, UA"], ["ZORB UA"], []),
            (["Eosinophils %", "Eosinophils %, Auto"], [], []), (["", " ", "ALT", "ALT"], ["", "ALT"], [" "])]:
        out.append(line("names", [series, rows, reserved], pairs(common.lab_names(series, rows, reserved))))
    for _ in range(900):
        series, rows, reserved = some(8), some(4), some(3)
        out.append(line("names", [series, rows, reserved], pairs(common.lab_names(series, rows, reserved))))

    labs = ["Platelet Count", "Total Bilirubin", "D-Dimer", "SPECIMEN TYPE:", "Glucose, Blood", "Zorb", "()", "HGB", "-"]
    for _ in range(1400):
        name = chance.choice(labs)
        other = chance.choice([n for n in labs if n != name])
        nicknames = {k: chance.choice(NICKS + [name, name.lower(), common.sanguity_name(name)])
                     for k in (name, other) if chance.randrange(2)}
        nicknames = chance.choice([nicknames, nicknames, nicknames, None, "Sugar", ["Sugar"]])
        shown = {k: chance.choice(NICKS + [common.sanguity_name(k) or k]) for k in (name, other) if chance.randrange(2)}
        shown = chance.choice([shown, shown, shown, None, None, "Sugar", []])
        out.append(line("chosen", [name, nicknames, shown], common.display_name(name, nicknames, shown)))
        out.append(line("renamed", [name, nicknames, shown], common.renamed(name, nicknames, shown)))

    orders = ["ALT", "C-Reactive Protein", "Potassium", "Sodium", "alt", "", "\u00c9", "z" * 80, "y " * 100, 5, 1.5, 0,
              None, ["a"]]
    titles = ["4 lab results", "1 lab result", "12 lab results \u00b7 Northfield Lab", "2 lab results\n",
              "2 lab results\n\n", "2 lab results ", "2 lab results\u00b7 x", "2 lab results \u00b7", "\u0663 lab results", "2 Lab results",
              "Lab draw", "2 lab resultss", " 2 lab results", "lab results", "", None, 7]

    def row():
        flag = chance.choice(["", "H", "L", 0, 1, None, False, [], "x"])
        return chance.choice([["ALT", "5", "U/L", "", flag], ["ALT", "5", "U/L", "", flag, "more"], ["ALT", "5"], None,
                              "row", 3, ["", "", "", "", flag]])

    def detail():
        d = {"type": "lab", "rows": [row() for _ in range(chance.randrange(4))]}
        if chance.randrange(6):
            d["order"] = chance.choice(orders)
        return chance.choice([d, d, d, d, d, {"rows": "no"}, {}, None, "text"])

    def body():
        b = {}
        for key, value in (("k", "labday"), ("t", "2024-03-05"), ("title", chance.choice(titles)),
                           ("abn", chance.choice([0, 3])), ("sub", "ALT, Potassium"), ("imp", 2)):
            if chance.randrange(4):
                b[key] = value
        return b

    for _ in range(600):
        b, items = body(), [detail() for _ in range(chance.randrange(5))]
        out.append(line("day", [b, items], pairs(common.lab_day_counted(b, [({}, d) for d in items]))))

    def lab():
        return {"type": "lab", "order": chance.choice(orders[:5]),
                "rows": [["ALT", "5", "U/L", "", chance.choice(["", "H"])] for _ in range(chance.randrange(1, 4))]}

    for _ in range(250):
        events, details = [], {}
        for i in range(1, 7):
            e = {"id": i, **body()}
            if chance.randrange(6) == 0:
                e = {**body(), "id": i}
            events.append(e)
            ids = [chance.choice([3, 4, 5, 6, "4", 9]) for _ in range(chance.randrange(4))]
            if i < 3:
                d = chance.choice([{"type": "labday", "ids": ids}] * 5 + [{"type": "labday", "ids": "4"},
                                                                          {"type": "lab", "ids": ids}])
            else:
                d = chance.choice([lab(), lab(), lab(), detail()])
            if chance.randrange(10):
                details[str(i)] = d
        days = sorted({str(chance.choice([1, 2, 1, 2, 3, 8])) for _ in range(chance.randrange(1, 4))})
        given = copy.deepcopy(events)
        common.lab_days_counted(events, details, days)
        out.append(line("days", [given, details, days], [pairs(e) for e in events]))
    return list(dict.fromkeys(out))
