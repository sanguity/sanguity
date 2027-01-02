"""scan_labs: a function's name, what it is given and what 0.4.2 gives, each as JSON, for scanned lab reports:
parse() of a scan's made-up pages (server/importers/scan_labs.py and scan_read.py), rebuild() of what was read with
decisions on it, and whether a value has the shape of what was read (importers._scan_ok)."""
import copy, json, random, re, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"   # lines are split, lowered and stripped by character
SEED = 1672
PAGES, HELD = 110, 130
DOC = "0a1b2c3d4e"


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import importers
    from server.importers import scan_labs
    return importers, scan_labs


QUEST_HEAD = "Test Name                                 In Range        Out Of Range      Reference Range              Lab"
LABCORP_HEAD = "Tests                         Result     Flag     Units          Reference Interval     Lab"
NAMES = ["GLUCOSE", "POTASSIUM", "SODIUM", "CREATININE", "LDL CHOLESTEROL", "Ldl Cholesterol", "UREA NITROGEN (BUN)",
         "25-HYDROXY VITAMIN D", "HEPATITIS C ANTIBODY", "WBC", "Zinnwaldite", "eGFR", "PROTEIN, URINE",
         "17-OH PROGESTERONE", "HEMOGLOBIN"]
PANELS = ["COMPREHENSIVE METABOLIC PANEL", "CBC (INCLUDES DIFF/PLT)", "LIPID PANEL", "URINALYSIS", "Lipid Panel 2",
          "CMP14+eGFR", "HEMOGLOBIN A1c", "Please Note:", "Fasting:", "OTHER TESTS 24-HOUR", "X" * 70, "X" * 210]
VALUES = ["88", "4.3", "43", "430", "0.43", "140", "1,250", "0,500", "4,5", "<0.5", "> OR = 60", "=<5", "5.12345",
          "5", "5.0", "3l", "O.5", "1,2.3", "l", "SS", "NON-REACTIVE", "NEGATIVE", "2+", "1:40", "Yellow", "10-20",
          "1.2E-3", "\u0663", "12" * 101]
RANGES = ["65-99", "3.5-5.3", "3.5 - 5.3", "135-146", "<100", "> OR = 60", ">=40", "<=5.0", "0.50-1.05", "99-65",
          "1,000-2,000", "0,5-1,0", "Negative", "NOT ESTABLISHED", "", "65-99 O", "5-5", "(calc)"]
UNITS = ["mg/dL", "mmol/L", "g/dL", "U/L", "%", "Thousand/uL", "/HPF", "mL/min/1.73m2", "x10E3/uL", "fL", ""]
QFLAGS = ["", "", "", "H", "L", "HH", "LL", "A", "AA"]
LFLAGS = ["", "", "", "High", "Low", "Abnormal", "Critical", "Critical High", "H", "L", "A", "Alert"]
SPECKS = [".", ",", ":", ";", "'", '"', "`", "|", "!", "_", "~", "\u2018", "\u2019", "\u201c", "\u201d", "\u00b7",
          "\u2022", "\u00ab", "\u00bb", "\u00a9", "..", ":;", "...", "|_", "-"]
GAPS = ["  ", "   ", "      ", "             ", "\t\t", " \u00a0", "\u3000 "]


def gap(r):
    return r.choice(GAPS) if r.random() < 0.15 else " " * r.randint(2, 14)


def quest_row(r, name=None):
    value, flag, rng, unit = r.choice(VALUES), r.choice(QFLAGS), r.choice(RANGES), r.choice(UNITS)
    middle = value + (("" if r.random() < 0.15 else " ") + flag if flag else "")
    both = " ".join(x for x in (rng, unit, "(calc)" if r.random() < 0.05 else "") if x)
    cells = [name or r.choice(NAMES), middle] + ([both] if both else []) + [r.choice(["AMD", "EN", "Z99"])]
    return "  " + "".join(c + (gap(r) if k < len(cells) - 1 else "") for k, c in enumerate(cells))


def labcorp_row(r, name=None):
    value, flag, rng, unit = r.choice(VALUES), r.choice(LFLAGS), r.choice(RANGES), r.choice(UNITS)
    if flag and r.random() < 0.15:
        value, flag = value + flag, ""
    cells = [name or r.choice(NAMES), value] + [c for c in (flag, unit, rng) if c] + [r.choice(["01", "02", "BN"])]
    return "  " + "".join(c + (gap(r) if k < len(cells) - 1 else "") for k, c in enumerate(cells))


def speckled(r, text, often):
    """The line with marks between and on its words, as a page read by recognition may have them."""
    if r.random() >= often:
        return text
    for _ in range(r.randint(1, 4)):
        spots = [m.start() for m in re.finditer(r"(?<=\s)|(?=\s)", text)] + [0, len(text)]
        at = r.choice(spots)
        mark = r.choice(SPECKS)
        text = text[:at] + r.choice(["", " ", "  ", "   "]) + mark + r.choice(["", " ", "  "]) + text[at:]
    return text


def collected(r, quest):
    day = f"{r.choice(['03/14', '03/14', '05/02', '02/30', '13/01'])}/{r.choice(['2026', '2026', '2025', '1899'])}"
    time = r.choice(["", " / 08:32 EDT", " / 7:05 PM PST", " / 25:00", " / 13:00 PM"])
    if quest:
        return f"Collected: {day}{time}"
    return f"Date Collected: {day}" + (f"   Time Collected: {time[3:]}" if time else "")


def header(r, quest):
    specimen = r.choice(["ZX918273A", "ZX918273A", "QQ000111", "123-456-7890-0", "123456789012", "ab12", "",
                         "AB" + "7" * 210])
    provider = r.choice(["LIN, AVERY", "OKAFOR, SAM", "", "P" * 230])
    out = ["Quest Diagnostics" + " " * 20 + "Patient Report" if quest else "Labcorp" + " " * 20 + "Patient Report"]
    out += ["FICTIONAL TEST REPORT - made-up patient and values"]
    if r.random() < 0.6:
        out += [r.choice(["100 EXAMPLE WAY", "Glucose seen 4.5 before", "CLIA 12D3456789", "Result 1O.4 mg",
                          "Page 1 of 2", "Values 88 and 99"])]
    if specimen:
        out += [f"{'Specimen' if quest else 'Specimen ID'}: {specimen}"]
    if r.random() < 0.9:
        out += [collected(r, quest)]
    if r.random() < 0.6:
        out += [("Reported: " if quest else "Date Reported: ") + r.choice(["03/15/2026", "05/03/2026", "99/99/2026"])]
    if provider and r.random() < 0.7:
        out += [f"Ordering Physician: {provider}"]
    if r.random() < 0.3:
        out += [r.choice(["Report Status: Final", "FINAL REPORT", "Report Status: Corrected", "Preliminary"])]
    return out


def table(r, quest):
    out = []
    for _ in range(r.randint(1, 9)):
        pick = r.random()
        if pick < 0.14:
            out.append(r.choice(PANELS))
        elif pick < 0.19:
            out.append(r.choice(["GLUCOSE 88", "GLUCOSE 88H", "Na 140/", "see note below", "COMMENT: result 5.1",
                                 "GLUCOSE 1O.4", "Report Status: Final", "Lipid", "Cholesterol/",
                                 "   Note about results", "Range 65-99mg/dL", "TEST" + " 7" * 110]))
        elif pick < 0.22:
            out.append("Performing Site:" if quest else "Performing Labs")
        elif pick < 0.25:
            out.append(r.choice(["Page 2 of 2", "Final Report",
                                 "Patient: TESTPERSON, MARGOT   Specimen: ZX918273A",
                                 "Patient Name: Doe, Jane   Specimen ID: 123456789012"]))
        elif pick < 0.28:
            out.append((quest_row if quest else labcorp_row)(r, r.choice(["N" * 201, "Name " * 50])))
        else:
            out.append((quest_row if quest else labcorp_row)(r))
    return out


def page(r, quest, first, often):
    """One page: a report's header, its table's headings, and lines of the table."""
    lines = header(r, quest) if first or r.random() < 0.4 else []
    if r.random() < 0.9:
        lines.append(QUEST_HEAD if quest else LABCORP_HEAD)
    lines += table(r, quest)
    if r.random() < 0.2:
        lines += ([collected(r, quest), f"{'Specimen' if quest else 'Specimen ID'}: 555-000-111222",
                   QUEST_HEAD if quest else LABCORP_HEAD] + table(r, quest))
    lines = [speckled(r, t, often) for t in lines]
    if r.random() < 0.1:
        lines.insert(r.randrange(len(lines) + 1), r.choice(["", "   ", "\r", "a\nb"]))
    return lines


def marks_of(r, lines):
    """Each line's words as [start, end, confidence], with an entry now and then that isn't one."""
    out = []
    for text in lines:
        got = [[m.start(), m.end(), r.choice([96, 91, 80, 79, 55, 12, 88.5])] for m in re.finditer(r"\S+", text)]
        if r.random() < 0.03:
            got += r.choice([[[0, len(text) + 1, 3]], [[5, 5, 3]], [[-1, 2, 3]], [[0, 1]], [[0, 1, True]], ["x"],
                             [[0, 1.0, 3]], [[True, 1, 3]]])
        out.append(got if r.random() > 0.03 else "none")
    return out


def scan(r, pages, source, marked):
    got = []
    for lines in pages:
        none = None
        if lines is None:
            none = r.choice(["unreadable", "words", "off", "memory", "no text"])
        got.append({"source": None if lines is None else source, "lines": lines or [],
                    "marks": marks_of(r, lines) if lines is not None and marked else None, "none": none})
    capped = r.choice([None] * 8 + ["pages", "time"])
    return {"pages": got, "count": r.choice([len(got), 30, None]), "capped": capped, "minutes": 5}


def scans():
    """Made-up scans: most of one lab's pages, some of neither or of both."""
    r = random.Random(SEED)
    found = []
    for k in range(PAGES):
        quest = r.random() < 0.65
        often = r.choice([0, 0, 0.1, 0.35])
        pages = [page(r, quest, i == 0, often) for i in range(r.choice([1, 1, 1, 2, 3]))]
        if r.random() < 0.1:
            pages.append(None)
        if r.random() < 0.03:
            pages.insert(0, ["FICTIONAL CLINIC", "A letter about zinnwaldite"])
        if r.random() < 0.03:
            pages[0] = ["Quest Diagnostics  Labcorp", QUEST_HEAD, LABCORP_HEAD] + pages[0]
        source = "layer" if r.random() < 0.12 else "ocr"
        found.append(scan(r, pages, source, r.random() < 0.4))
    found += [scan(r, p, "ocr", False) for p in (
        [], [[]], [[], None], [None, []], [["Quest Diagnostics", QUEST_HEAD]],
        [["Quest Diagnostics", QUEST_HEAD, "COMPREHENSIVE METABOLIC PANEL"]],
        [["Quest Diagnostics ;", "; " + QUEST_HEAD + " :", "Collected: 03/14/2026", quest_row(r, "GLUCOSE")]],
        [["Labcorp", "Date Collected: 03/14/2026", LABCORP_HEAD, "  WBC      7.2      x10E3/uL      3.4-10.8      01:"]],
        # a text longer than a page of results quotes
        [["Quest Diagnostics", "Collected: 03/14/2026", QUEST_HEAD, "word " * 500, "GLUCOSE  " + ". " * 150 + "88"]],
        # a name cut over two lines, its start indented: the section goes on under it
        [["Quest Diagnostics", "Collected: 03/14/2026", QUEST_HEAD, "LIPID PANEL", "      CHOLESTEROL/",
          "HDL      55      mg/dL      AMD", "  LDL      99      mg/dL      AMD"]],
        # and its start at the sections' place: the section ends there
        [["Quest Diagnostics", "Collected: 03/14/2026", QUEST_HEAD, "LIPID PANEL", "CHOLESTEROL/",
          "  HDL      55      mg/dL      AMD", "  LDL      99      mg/dL      AMD"]],
    )]
    return found + exact()


def exact():
    """Scans that each turn on one rule of the reading."""
    head = ["Quest Diagnostics", "Collected: 03/14/2026", QUEST_HEAD]
    glucose = "  GLUCOSE      88      65-99 mg/dL      AMD"

    def one(lines, source="ocr", marks=None):
        page = {"source": source, "lines": head + lines, "marks": marks, "none": None}
        return {"pages": [page], "count": 1, "capped": None, "minutes": 5}
    return [
        # a speck before a cut name leaves its start indented past the sections' place
        one(["LIPID PANEL", ". CHOLESTEROL/", "HDL      55      mg/dL      AMD", "  LDL      99      mg/dL      AMD"]),
        # a heading with a mark stuck to it: one holding a digit keeps it, and one that is a heading with it does too
        one(["Lipid Panel 2|", glucose]),
        one(["LIPID PANEL.", glucose]),
        # lines past the table's end: which hold a number that may be a result, and one the layout passes over
        one([glucose, "Performing Sites:", "note (4.5 seen", "note 88- seen", "note 1l.4 seen", "note 1I.4 seen",
             "Patient: TESTPERSON 1.5   Specimen: ZX918273A"]),
        # one decimal place more than the range's is no doubt
        one(["  POTASSIUM      4.35      3.5-5.3 mmol/L      AMD"]),
        # six stray marks: five are quoted and one counted
        one([";   GLUCOSE   .    88   .    65-99 mg/dL   .  .   AMD   ."]),
        # a range of one number can't be ten times out; a value ten times the range's top is
        one(["  SODIUM      50      5-5 mmol/L      AMD"]),
        one(["  GLUCOSE      990      65-99 mg/dL      AMD"]),
        # a value that the test's name starts with too
        one(["  25-HYDROXY VITAMIN D      25      30-100 ng/mL      AMD"]),
        # a mark of confidence that runs past its line is none
        one([glucose], marks=[[], [], [], [[0, 500, 3]]]),
        # a page of the PDF's own text is read as it is
        one(["LIPID PANEL|", glucose], source="layer"),
        one(["PANEL 2.5", glucose], source="layer"),
    ]


def refusal(call):
    try:
        return call()
    except ValueError as e:
        return {"refused": str(e)}


def parsed(module, given):
    out = module.parse({DOC + ".png": "/nowhere/" + DOC + ".png"}, scan=given)
    return {"data": out["data"], "warnings": [str(w) for w in out["warnings"]], "scan": out["scan"]}


def rebuilt(module, held):
    data, warnings = module.rebuild(held)
    return [data, [str(w) for w in warnings]]


def decided(r, read):
    """What was read, with decisions on it as a review makes them."""
    held = copy.deepcopy(read)
    for row in held["rows"]:
        pick = r.random()
        if pick < 0.15:
            row["state"] = "left out"
        elif pick < 0.4:
            row["state"], row["by"] = "changed", r.choice(["avery", None])
            row["typed"] = {"value": r.choice(VALUES[:12]), "flag": r.choice(QFLAGS), "unit": r.choice(UNITS),
                            "range": r.choice(RANGES[:8])}
        elif pick < 0.6:
            row["state"] = r.choice(["confirmed", "to check"])
    one_time = len({row["t"] for row in held["rows"]}) == 1
    for u in held["unread"]:
        if r.random() < 0.4:
            u["state"], u["by"] = "added", "avery"
            u["typed"] = {"name": r.choice(NAMES), "value": r.choice(VALUES[:12]), "flag": r.choice(QFLAGS),
                          "unit": r.choice(UNITS), "range": r.choice(RANGES[:8])}
            if r.random() < (0.3 if one_time else 0.95):
                u["typed"]["date"] = r.choice(["03/14/2026", "04/01/2026", "02/30/2026", "3/1/2026", "01/01/1899"])
        else:
            u["state"] = r.choice(["left out", "to check"])
    rep = held["report"]
    if r.random() < 0.4:
        rep["state"] = "changed"
        days = sorted({row["t"][:10] for row in held["rows"]})
        rep["typed"] = {"provider": r.choice(["", "KIM, LEE"]),
                        "specimen": r.choice(["", "NEW12345", rep["specimen"]]),
                        "dates": {d: r.choice(["04/02/2026", "not a date"]) for d in days if r.random() < 0.6}}
    else:
        rep["state"] = r.choice(["confirmed", "to check"])
    held["doc"] = DOC
    return held


def held_reads(module, reads):
    r = random.Random(SEED + 1)
    found = []
    usable = [x for x in reads if x["rows"] or x["unread"]]
    for _ in range(HELD):
        found.append(decided(r, r.choice(usable)))
    one = {"ref": "r1", "page": 1, "line": 3, "name": "GLUCOSE", "value": "88", "flag": "", "unit": "mg/dL",
           "range": "65-99", "panel": "P", "t": "2026-03-14T08:32:00-04:00", "source": "ocr", "checks": [], "span": [0, 2]}
    typed = {"name": "GLUCOSE", "value": "88", "flag": "", "unit": "mg/dL", "range": "65-99"}
    report = {"layout": "quest", "provider": "", "specimen": "ZX918273A"}
    added = {"ref": "u1", "page": 1, "line": 4, "text": "x", "why": {"code": "not_result", "words": ""},
             "state": "added", "by": "avery", "typed": typed}
    for rows, unread, rep in (
            # the same result typed in twice and read once: each listing of it is noted
            ([one], [added, {**added, "ref": "u2", "line": 5}], report),
            ([{**one, "state": "left out"}], [added], report),
            ([], [added], report),
            ([], [{**added, "typed": {**typed, "date": "03/14/2026"}}], report),
            ([one, {**one, "ref": "r2", "line": 5, "t": "2026-03-20T12:00:00", "value": "90"}], [added], report),
            ([one], [{**added, "page": 2}], {**report, "specimen": ""}),
            ([one], [], {**report, "layout": "other"}),
            ([one], [], {**report, "layout": "labcorp", "state": "changed",
                         "typed": {"provider": "A", "specimen": "", "dates": {"2026-03-14": "04/01/2026"}}}),
            # lines typed in with a day of their own outnumber the rows: the specimen stays the rows' time's
            ([one], [{**added, "ref": f"u{n}", "line": n, "typed": {**typed, "date": "03/20/2026"}} for n in (5, 6)],
             report),
            # a header not changed: what was typed for it is not looked at
            ([one], [], {**report, "state": "confirmed",
                         "typed": {"provider": "KIM, LEE", "specimen": "NEW12345",
                                                      "dates": {"2026-03-14": "04/01/2026"}}}),
            # rows held out of their lines' order, and a line typed in at the place of a row
            ([{**one, "line": 9, "panel": "B"}, {**one, "ref": "r2", "name": "SODIUM", "panel": "A"}],
             [{**added, "line": 10}], report),
            ([{**one, "line": 2, "panel": "A"}, {**one, "ref": "r2", "name": "SODIUM", "panel": "B"}],
             [{**added, "line": 3}], report),
            # a date with more after it is none
            ([one], [{**added, "typed": {**typed, "date": "04/01/2026/1"}}], report)):
        found.append({"rows": rows, "unread": unread, "report": rep, "doc": DOC})
    return found


def shapes(importers, reads):
    """Values of the shape of what was read, and values that are out of it in one part."""
    r = random.Random(SEED + 2)
    full = [x for x in reads if x["rows"] and x["unread"] and x["rows"][0]["checks"]]
    good = {"rows": [full[0]["rows"][0]], "unread": [full[0]["unread"][0]], "report": full[0]["report"]}
    found = [good, None, [], "x", {}, {**good, "more": 1}, {"rows": [], "unread": []}]
    wrong = [None, True, 1, 1.5, "x", [], {}, "w" * 201, "w" * 301, "w" * 2001, [1], [1, "2"], [1, 2, 3]]
    for part in ("rows", "unread"):
        for key in list(good[part][0]) + ["more"]:
            for value in r.sample(wrong, 6):
                found.append({**good, part: [{**good[part][0], key: value}]})
        found.append({**good, part: [{k: v for k, v in good[part][0].items() if k != "ref"}]})
    for key in ("ref", "name", "value", "flag", "unit", "range", "panel"):
        found += [{**good, "rows": [{**good["rows"][0], key: "w" * n}]} for n in (200, 201)]
    found += [{**good, "unread": [{**good["unread"][0], "text": "w" * n}]} for n in (2000, 2001)]
    check = {"code": "stray", "words": ""}
    for checks in ([check] * 6, [check] * 7, [{**check, "code": "sure"}], [{**check, "words": "w" * 300}],
                   [{**check, "words": "w" * 301}], [{**check, "more": 1}], [{"code": "stray"}]):
        found.append({**good, "rows": [{**good["rows"][0], "checks": checks}]})
    for why in ("not_result", "not_number", "no_table", "panel_digits", "panel_empty", "undated", "outside_table", "guess"):
        found.append({**good, "unread": [{**good["unread"][0], "why": {"code": why, "words": ""}}]})
    for t in ("2026-01-01T00:00:00", "2026-01-01T23:59:59+23:59", "2026-01-01T00:00:00+24:00", "2026-01-01T24:00:00",
              "2026-01-01T00:60:00", "2026-01-01T00:00:60", "0000-01-01T00:00:00", "2026-02-30T00:00:00",
              "2026-01-01T00:00:00+05:99", "2026-01-01T00:00:00+23:60", "2026-01-01T00:00:00-00:00", "2026-01-01 00:00:00",
              "2026-01-01T00:00", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00.5", "\u0662026-01-01T00:00:00"):
        found.append({**good, "rows": [{**good["rows"][0], "t": t}]})
    for layout in ("quest", "labcorp", "other", 1):
        for specimen in ("", "AB12", "A-B", "abcd", "123456", "12345", "-123456", "1-2-3-4", "ZX918273A", "x" * 201,
                         "A" * 200, "A" * 201):
            found.append({**good, "report": {"layout": layout, "provider": "", "specimen": specimen}})
    for provider in ("P" * 200, "P" * 201, None):
        found.append({**good, "report": {**good["report"], "provider": provider}})
    for source in ("layer", "picture", None):
        found.append({**good, "rows": [{**good["rows"][0], "source": source}]})
    return found


def lines():
    importers, module = server()
    out, reads = [], []
    for given in scans():
        said = refusal(lambda: parsed(module, given))
        out.append(line("parse", given, said))
        if "scan" in said:
            reads.append(said["scan"])
    for held in held_reads(module, reads):
        out.append(line("rebuild", held, refusal(lambda: rebuilt(module, held))))
    for value in shapes(importers, reads):
        out.append(line("ok", value, bool(importers._scan_ok(value))))
    return out
