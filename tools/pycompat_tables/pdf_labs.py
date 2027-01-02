"""pdf_labs: what 0.4.2's importers/pdf_labs reads from the text of lab reports' pages, and how its layouts read one line.
A "read" row is [files, edition], a file [name, its document's key, pages] (a page's text, or null where it couldn't be
read), or [name, key, why] for one that couldn't be read at all; then the data, warnings, files taken and people noted,
or the words it refuses the upload with. A "row" row is [layout, line], and its result; a "known" row a first page's
lines, and the layouts that know them; a "status" row a line, and the status it gives. The reports are made up: the two
labs' shapes first, then lines that each say one thing, then seeded mixtures."""
import random
import re

from pycompat_tables._labs import line, server

CRATE = "records"
UNICODE = "15.0.0"

Q_HEAD = "Test Name                     In Range    Out Of Range    Reference Range          Lab"
L_HEAD = "Tests                         Result     Flag     Units          Reference Interval     Lab"


def modules():
    server()
    from server import config
    from server.importers import common, pdf_labs, pdf_layouts
    return config, common, pdf_labs, {lay.NAME: lay for lay in pdf_layouts.layouts()}


def answer(files, edition="server"):
    """What parse gives of the files, or the words it refuses them with"""
    config, common, pdf_labs, _ = modules()
    of = {rel: (key, pages) for rel, key, pages in files}

    def pages_of(rel, path, read=None, timeout=None):
        pages = of[rel][1]
        if not isinstance(pages, str):
            return pages
        if pages == "TooBig":
            raise pdf_labs._too_big(rel)
        if pages == "TooSlow":
            raise pdf_labs._too_slow(rel, pdf_labs.TIMEOUT)
        if pages == "CantOpen":
            raise pdf_labs._NotRead(f"{rel} couldn't be opened.")
        said = {"Password": {"error": "encrypted"}, "Unreadable": {"error": "unreadable"}}
        return pdf_labs._text_of(rel, said.get(pages) or {"error": "pages", "count": int(pages.split()[1])})

    held = pdf_labs._pages, pdf_labs._is_pdf, pdf_labs._sha16, config.PHONE
    pdf_labs._pages = pages_of
    pdf_labs._is_pdf = lambda rel: of[rel][1] != "NotPdf"
    pdf_labs._sha16 = lambda rel: of[rel][0]
    config.PHONE = edition == "phone"
    try:
        with common.reading_heard() as reading, common.whose_heard() as whose:
            try:
                got = pdf_labs.parse({rel: rel for rel in of})
            except ValueError as e:
                return {"refused": str(e)}
    finally:
        pdf_labs._pages, pdf_labs._is_pdf, pdf_labs._sha16, config.PHONE = held
    warnings = [[type(w).__name__, str(w)] for w in got["warnings"]]
    return {"data": got["data"], "warnings": warnings, "took": sorted(reading.read), "whose": whose}


def row(layout, text):
    _, _, _, layouts = modules()
    return layouts[layout].row(re.split(r"\s{2,}", text.strip()))


def known(lines):
    _, _, pdf_labs, _ = modules()
    return [lay.NAME for lay in pdf_labs._layout_for(lines)]


def status(text):
    _, _, pdf_labs, _ = modules()
    return pdf_labs._status(text)


# ------------------------------------------------------------------ made-up reports
NAMES = ["GLUCOSE", "CREATININE", "Glucose", "POTASSIUM", "Sodium", "UREA NITROGEN (BUN)", "BUN", "EGFR", "TSH",
         "LDL-CHOLESTEROL", "Ldl", "HDL CHOLESTEROL", "CHOLESTEROL", "NON HDL", "HEMOGLOBIN", "Hemoglobin", "WBC",
         "Platelets", "RDW", "PH", "PROTEIN", "Protein, Total", "Vitamin D, 25-OH,", "CHOL/HDLC RATIO", "BUN/",
         "HEPATITIS C ANTIBODY", "COLOR", "SQUAMOUS EPITHELIAL CELLS", "Made-Up Marker 7", "Caf\u00e9 Level",
         "\u0130ron", "ALBUMIN/GLOBULIN RATIO"]
VALUES = ["88", "1.32", "134", "0.01", "<0.01", "> OR = 60", "=<5", "\u2265 60", "1,250", "0,500", "4,5", "1.2E-3",
          "1'234", "\u0661\u0662", "NON-REACTIVE", "Negative", "Yellow", "2+", "1:40", "10-20", "SEE NOTE", "pending",
          "TNP", "5-", "12 mg", "100", "3.9", "47", "-2", ".5", "<5", "Non Reactive", "13.1", "1e999"]
FLAGS = ["", "", "", "H", "L", "HH", "LL", "A", "AA", "High", "Low", "Abnormal", "Critical", "Alert",
         "Critical High", "Panic Low", "h", "N"]
RANGES = ["65-99", "0.50-1.05", "<100", "> OR = 60", "less than or equal to 5", "<=5", "up to 40", "over 10", "5-3",
          "1,000-2,000", "150-400", "Not Estab.", "NOT ESTABLISHED", "NEGATIVE", "NON-REACTIVE", "0.40-4.50", "<5.7",
          "<5 see note", "", "0-5", "3.4 - 10.8", "4 to 6", ">=60", "<200"]
UNITS = ["mg/dL", "g/dL", "x10E3/uL", "x10E6/uL", "%", "fL", "pg", "mL/min/1.73m2", "mmol/L", "/HPF", "/LPF",
         "% of total Hgb", "mg/dL (calc)", "(calc)", "mg/dL(CALC)", "IU/L", "U", "units", "\u00b5g/dL", "ratio", "Index",
         "Thousand/uL", "", "", "see note"]
PANELS = ["COMPREHENSIVE METABOLIC PANEL", "LIPID PANEL", "CBC (INCLUDES DIFF/PLT)", "URINALYSIS, COMPLETE",
          "Lipid Panel", "CBC With Differential/Platelet", "Urinalysis", "TSH", "Comp. Metabolic Panel (14)",
          "FLAGS PANEL (FICTIONAL)", "Please Note:"]
STATUSES = ["Report Status: Final", "Report Status: Corrected", "** PRELIMINARY REPORT **", "PRELIMINARY", "FINAL",
            "CORRECTED REPORT 03/16/2026", "This report has been corrected", "Amended Report", "Status: Partial",
            "This report supersedes any preliminary report", "CORRECTED FINAL", "Final - copy",
            "PRELIMINARY - not all tests complete", "Report Issued: 03/16/2026 10:30 AM EST", "FINAL REPORT   Page 1",
            "Laboratory Report Status  |  Amended"]
PEOPLE = ["Patient: Robin Example   DOB: 04/12/1971", "Patient Name: TESTPERSON, MARGOT   DOB: 11/02/1980",
          "Patient: fasting", "Patient: robin example", "DOB: 02/30/1999", "Patient Information",
          "  TESTPERSON, SAM   Specimen: QQ100001", "Patient: Avery Sample DOB: 01/01/1990", "Patient: Lee Made Up"]
JUNK = ["Please see the comment below.", "VERIFIED BY REPEAT ANALYSIS", "CHOLESTEROL, TOTAL", "NON HDL", "BUN/",
        "Page 1 of 2", "Page \u0662 of 3", "Final Report", "This is a very long note that runs on and on past sixty "
        "characters of one cell", "Value   Without   Enough   Columns   Here   XX", "----------", "NOTE:"]


def dates(r):
    return r.choice(["03/14/2026", "05/02/2026", "03/14/2026", "13/40/2026", "02/29/2026", "03/15/2026", "01/01/0000"])


def clock(r):
    return r.choice(["", " / 08:32", " / 08:32 EDT", " / 7:45 AM CDT", " / 13:05 PM", " / 00:10 AM", " / 12:00 PM PST",
                     " / 25:00", " / 09:61", " / 12:00"])


def header(r, lab):
    out = []
    specimen = r.choice(["ZX918273A", "QQ100001", "126-418-2290-0", "9", ""])
    provider = r.choice(["LIN, AVERY", "P SALAZAR", "", "O'Made, Up"])
    if lab == "quest":
        out.append(r.choice(["Quest Diagnostics", "QUEST DIAGNOSTICS INCORPORATED"]))
        first = f"Specimen: {specimen}   Ordering Physician: {provider}"
        when = f"Collected: {dates(r)}{clock(r)}"
        said = f"Reported: {dates(r)}{clock(r)}"
    else:
        out.append(r.choice(["Labcorp", "Laboratory Corporation of America Holdings", "LABCORP"]))
        first = f"Specimen ID: {specimen}   Ordering Physician: {provider}"
        time = clock(r).replace(" / ", "   Time Collected: ")
        when = f"Date Collected: {dates(r)}{time}"
        said = f"Date Reported: {dates(r)}"
    for text in (first, when, said):
        if r.random() < 0.85:
            out.append("   " + text)
    if r.random() < 0.5:
        out.insert(r.randrange(len(out) + 1), r.choice(STATUSES))
    for _ in range(r.randrange(3)):
        out.insert(r.randrange(len(out) + 1), r.choice(PEOPLE))
    return out


def table_line(r, lab):
    pad = r.choice(["  ", "  ", "     ", "", " "])
    name = r.choice(NAMES)
    value = r.choice(VALUES)
    flag = r.choice(FLAGS)
    rng, unit = r.choice(RANGES), r.choice(UNITS)
    gap = lambda: " " * r.choice([2, 3, 4, 10, 2, 8])   # noqa: E731
    if lab == "quest":
        if flag:
            value += r.choice([" ", "  ", ""]) + flag
        cells = [name, value, " ".join(x for x in (rng, unit) if x), r.choice(["AMD", "AMD", "Z4", "TP"])]
        if r.random() < 0.08:
            del cells[2]
    else:
        cells = [name, value, flag, unit, rng, r.choice(["01", "01", "02", "AB"])]
    return pad + gap().join(c for c in cells if c)


def page(r, lab, first):
    out = header(r, lab) if first or r.random() < 0.6 else []
    head = Q_HEAD if lab == "quest" else L_HEAD
    if r.random() < 0.92:
        out.append(head)
    for _ in range(r.randrange(2, 14)):
        pick = r.random()
        if pick < 0.6:
            out.append(table_line(r, lab))
        elif pick < 0.72:
            out.append(r.choice(PANELS))
        elif pick < 0.82:
            out.append("  " * r.randrange(3) + r.choice(JUNK))
        elif pick < 0.86:
            out.append(r.choice(STATUSES))
        elif pick < 0.89:
            out.extend(header(r, lab))
        elif pick < 0.92:
            out.append(head)
        elif pick < 0.95:
            out.append(r.choice(["Performing Sites:", "Performing Labs", "  Lab  Performing Laboratory"]))
        else:
            out.append(r.choice(["", "   ", "Patient: Robin Example   Specimen: ZX918273A",
                                 "Patient Name: Robin Example   Specimen ID: 126-418-2290-0"]))
    return mangled(r, out)


def mangled(r, lines):
    """Lines cut, joined, reordered, and characters dropped or doubled"""
    out = list(lines)
    while out and r.random() < 0.3:
        at = r.randrange(len(out))
        how = r.randrange(6)
        if how == 0:
            cut = r.randrange(len(out[at]) + 1)
            out[at:at + 1] = [out[at][:cut], out[at][cut:]]
        elif how == 1 and at + 1 < len(out):
            out[at:at + 2] = [out[at] + r.choice([" ", "   ", ""]) + out[at + 1]]
        elif how == 2:
            other = r.randrange(len(out))
            out[at], out[other] = out[other], out[at]
        elif how == 3 and out[at]:
            cut = r.randrange(len(out[at]))
            out[at] = out[at][:cut] + out[at][cut + 1:]
        elif how == 4 and out[at]:
            cut = r.randrange(len(out[at]))
            odd = r.choice([" ", "\t", "\r", "\u00a0", "\u2003", "\u017f", "\u212a", "|", "*", ":", "  ", "-", "H"])
            out[at] = out[at][:cut] + odd + out[at][cut:]
        else:
            out.insert(at, out[at])
    return "\n".join(out) + r.choice(["", "\n", "\n\n"])


def upload(r, n):
    files = []
    for i in range(r.choice([1, 1, 1, 2, 3, 4])):
        lab = r.choice(["quest", "labcorp"])
        rel = r.choice(["a.pdf", "b.PDF", "c/d.pdf", "r.pdf"]) if i else "q.pdf"
        rel = f"{i}{rel}" if i else rel
        pages = [page(r, lab, p == 0) for p in range(r.choice([1, 1, 2, 3, 5]))]
        if r.random() < 0.1:
            pages[r.randrange(len(pages))] = None
        if r.random() < 0.06:
            pages = r.choice([["", " \n "], ["A made-up letter."], [None], []])
        if r.random() < 0.06:
            pages = r.choice(["NotPdf", "CantOpen", "TooBig", "TooSlow", "Password", "Pages 41", "Unreadable"])
        key = r.choice(["0123456789abcdef", f"{n:012x}{i:04x}", f"{i:016x}", f"{i:016x}"])
        files.append([rel, key, pages])
    return files


def report(lab, rows, specimen="ZX918273A", date="03/14/2026", extra=(), panel="LIPID PANEL"):
    """One page of a report of these table lines"""
    if lab == "quest":
        head = ["Quest Diagnostics", f"   Specimen: {specimen}   Ordering Physician: LIN, AVERY",
                f"   Collected: {date} / 08:32 EDT", *extra, Q_HEAD, panel]
    else:
        head = ["Labcorp", f"   Specimen ID: {specimen}   Ordering Physician: P SALAZAR",
                f"   Date Collected: {date}   Time Collected: 07:45 CDT", *extra, L_HEAD, panel]
    return "\n".join(head + list(rows)) + "\n"


def q(name, value, rng="65-99 mg/dL"):
    return f"  {name}   {value}   {rng}   AMD"


def cases():
    one = lambda *pages, rel="a.pdf": [[rel, "00000000000000aa", list(pages)]]   # noqa: E731
    rows = [q("NON HDL", "x"), "NON HDL", q("CHOLESTEROL", "134 H", "<200 mg/dL"), "VERIFIED BY REPEAT ANALYSIS",
            q("GLUCOSE", "88"), "BUN/", q("CREATININE RATIO", "12", "6-22"), "some words   more words"]
    yield one(report("quest", rows))
    yield one(report("quest", [q("GLUCOSE", "1,250", "0,500 mg/dL"), q("TSH", "0,500", "1,000-2,000"),
                               q("WBC", "5.0", "5-3"), q("PH", "<5", "<5 see note")]))
    # a corrected report beside the original, and the same result twice
    first = report("quest", [q("GLUCOSE", "88")], extra=["   Reported: 03/14/2026 / 10:00 AM"])
    later = report("quest", [q("GLUCOSE", "89")], extra=["   Reported: 03/15/2026 / 10:00 AM", "Report Status: Corrected"])
    yield [["a.pdf", "1111111111111111", [first]], ["b.pdf", "2222222222222222", [later]]]
    yield one(first, later)
    yield [["a.pdf", "1111111111111111", [first]], ["b.pdf", "3333333333333333", [first]]]
    yield [["a.pdf", "1111111111111111", [first]], ["b.pdf", "1111111111111111", [first]]]
    # results before any date, no table, no date at all
    yield one(report("quest", [q("GLUCOSE", "88")], date="13/40/2026"))
    yield one(report("quest", []))
    yield one(report("quest", [q("GLUCOSE", "88")]), "Quest Diagnostics\nA note", "", None,
              "  GLUCOSE   88   65-99 mg/dL   AMD")
    # a test in two units, a urinalysis beside the blood panel, two spellings of one unknown name
    yield one(report("quest", [q("GLUCOSE", "88"), q("GLUCOSE", "4.9", "3.9-5.5 mmol/L"), q("Made Marker", "1", "mg/dL"),
                               q("MADE MARKER", "2", "mg/dL"), "URINALYSIS", q("GLUCOSE", "NEGATIVE", "NEGATIVE"),
                               q("PROTEIN", "15", "mg/dL")]))
    # one specimen number at two times, and two reports in one file
    yield one(report("quest", [q("GLUCOSE", "88")]) + report("quest", [q("GLUCOSE", "90")], date="03/15/2026"))
    yield one(report("quest", [q("GLUCOSE", "88")]), report("quest", [q("GLUCOSE", "90")], specimen="QQ100001"))
    yield one(report("quest", [q("GLUCOSE", "88")], specimen=""))
    # names of panels long enough that a day's line is cut
    many = [x for i in range(20) for x in (f"MADE UP PANEL NUMBER {i:02d}", q(f"Marker {i}", "1", "mg/dL"))]
    yield one(report("labcorp", []), report("quest", many))
    yield one(report("quest", [q("A" * 70, "1"), "unread " + "x" * 80] + [f"unread line {i}" for i in range(7)]))
    for why in ("NotPdf", "CantOpen", "TooBig", "TooSlow", "Password", "Pages 41", "Unreadable"):
        yield [["a.pdf", "0000000000000001", why]]
        yield [["a.pdf", "0000000000000001", why], ["b.pdf", "0000000000000002", [first]]]
    for pages in ([], [None], [""], ["  \n"], ["A made-up letter."],
                  [report("quest", []).replace(Q_HEAD, "") + "\nLabcorp\n" + L_HEAD]):
        yield one(*pages)
    yield one(report("quest", []) + "Labcorp\n" + L_HEAD)
    # who the reports say they are of
    for people in (PEOPLE[:1], PEOPLE[5:7] + PEOPLE[:1], ["DOB: 04/12/1971"], PEOPLE[2:5],
                   [PEOPLE[8], PEOPLE[7], "DOB: 03/03/1970"], [PEOPLE[8], PEOPLE[8].replace("Lee", "Kim"),
                                                               "DOB: 03/03/1970"]):
        yield one(report("quest", [q("GLUCOSE", "88")], extra=people))
    yield [["a.pdf", "1111111111111111", [first]], ["notes.txt", "", []]]
    yield [["__MACOSX/a.pdf", "", []], [".hidden", "", []], ["d/Thumbs.db", "", []], ["x/a.pdf", "1" * 16, [first]]]
    yield [["desktop.ini", "", []]]


def page_of(lab, head, rows):
    """A page with these lines over the table's headings"""
    first = "Quest Diagnostics" if lab == "quest" else "Labcorp"
    return "\n".join([first, *head, Q_HEAD if lab == "quest" else L_HEAD, *rows]) + "\n"


def q_head(specimen="ZX918273A", collected="03/14/2026", reported=""):
    return [f"   Specimen: {specimen}", f"   Collected: {collected}", *([f"   Reported: {reported}"] if reported else [])]


def l_head(specimen="126-418-2290-0", collected="03/14/2026", reported=""):
    return [f"   Specimen ID: {specimen}", f"   Date Collected: {collected}", *([reported] if reported else [])]


def rules():
    """Reports that each turn on one thing the reading does"""
    def files(*pages):
        """A file for each page, of its own key"""
        return [[f"{i}.pdf", f"{i:016x}", [page]] for i, page in enumerate(pages)]

    one = lambda *pages: [["a.pdf", "00000000000000bb", list(pages)]]   # noqa: E731
    glucose = lambda value: [q("GLUCOSE", value)]   # noqa: E731
    # which of two reports of one specimen is the later, by the time each says it was reported
    for first, later in (("03/14/2026 / 11:00 AM", "03/14/2026 / 1:00 PM"),
                         ("03/14/2026 / 9:00", "03/14/2026 / 10:00")):
        yield files(page_of("quest", q_head(reported=first), glucose("88")),
                    page_of("quest", q_head(reported=later), glucose("89")))
    # a result above its file's only specimen number takes it; a panel is one in any letter case
    early = ["   Collected: 03/14/2026", "   Reported: 03/14/2026"]
    numbered = page_of("quest", q_head(), [q("SODIUM", "140", "135-146 mmol/L")])
    later = page_of("quest", q_head(reported="03/15/2026"), glucose("89"))
    yield [["a.pdf", "1" * 16, [page_of("quest", early, glucose("88")), numbered]], ["b.pdf", "2" * 16, [later]]]
    yield files(page_of("quest", q_head(reported="03/14/2026"), ["LIPID PANEL", "    GLUCOSE   88   65-99 mg/dL   AMD"]),
                page_of("quest", q_head(reported="03/15/2026"), ["Lipid Panel", "    GLUCOSE   89   65-99 mg/dL   AMD"]))
    # each time zone, and what may stand between a date and its time
    zones = ["EST", "EDT", "CST", "CDT", "MST", "MDT", "PST", "PDT"]
    for lab in ("quest", "labcorp"):
        pages = []
        for i, zone in enumerate(zones):
            if lab == "quest":
                head, row = q_head(collected=f"03/{i + 1:02d}/2026 / 08:32 {zone}"), q("GLUCOSE", "88")
            else:
                head = l_head(collected=f"03/{i + 1:02d}/2026   Time Collected: 08:32 {zone}")
                row = "  GLUCOSE   88   mg/dL   65-99   01"
            pages.append(page_of(lab, head, [row]))
        yield one(*pages)
    yield one(page_of("labcorp", l_head(collected="03/14/2026   Received: today   Time Collected: 07:45 CDT"),
                      ["  GLUCOSE   88   mg/dL   65-99   01"]))
    for when in ("03/14/2026 08:32 EDT", "03/14/2026 / 08:60", "03/14/2026 / 24:00", "03/14/2026 / 08:59"):
        yield one(page_of("quest", q_head(collected=when), glucose("88")))
    # one result of two labs is two; of one lab, a panel in another letter case is one
    yield files(page_of("quest", q_head(), glucose("88")),
                page_of("labcorp", l_head(), ["  GLUCOSE   88   mg/dL   65-99   01"]))
    yield files(page_of("quest", q_head(), ["LIPID PANEL", "    GLUCOSE   88   65-99 mg/dL   AMD"]),
                page_of("quest", q_head(), ["Lipid Panel", "    GLUCOSE   88   65-99 mg/dL   AMD"]))
    # three reports in one file, the later two with a panel the first has not
    yield one(*[page_of("quest", q_head(specimen=number), [panel, f"    {name}   {value}   mg/dL   AMD"])
                for number, panel, name, value in (("AAAA1111", "LIPID PANEL", "CHOLESTEROL", "180"),
                                                   ("BBBB2222", "METABOLIC PANEL", "GLUCOSE", "88"),
                                                   ("CCCC3333", "METABOLIC PANEL", "GLUCOSE", "90"))])
    # whose report it says it is
    for people in (["Patient: Robin Example DOB:04/12/1971"], ["Patient: Robin Example DOB:\t04/12/1971"],
                   ["Patient: Robin Example   ADOB: 04/12/1971"], ["Patient: Kim SampleADOB: 01/01/1990"],
                   ["   Patient Information", "   Robin Example"], ["Patient: Robin Example  Age: 55"],
                   ["Patient Information", "Robin Example  Age: 55"]):
        yield one(page_of("quest", people + q_head(), glucose("88")))
    # a status said in capitals outranks a final heading under it
    yield one(page_of("quest", q_head() + ["REPORT STATUS: PRELIMINARY", "FINAL"], glucose("88")))
    # panel names, and what ends a table
    for lab, row in (("quest", "    {}   88   mg/dL   AMD"), ("labcorp", "    {}   88   mg/dL   65-99   01")):
        rows = []
        for i, panel in enumerate(("25-OH VITAMIN PANEL", "A & B PANEL", "HIV 1+2 PANEL", "SAT % PANEL")):
            rows += [panel, row.format(f"MARKER {i}")]
        yield one(page_of(lab, q_head() if lab == "quest" else l_head(), rows))
    yield one(page_of("labcorp", l_head(), ["  GLUCOSE   88   mg/dL   65-99   01", "Performing Lab",
                                            "  SODIUM   140   mmol/L   135-146   01"]))
    # Labcorp's report date is said as "Date Reported"
    yield files(*[page_of("labcorp", l_head(reported=f"   Reported: {day}"), [f"  GLUCOSE   {value}   mg/dL   65-99   01"])
                  for day, value in (("03/14/2026", "88"), ("03/15/2026", "89"))])
    # specimen numbers of each length about the shortest taken
    for lab, numbers in (("quest", ("123", "1234", "12345")), ("labcorp", ("12345", "123456", "1234567"))):
        head = q_head if lab == "quest" else l_head
        row = "  GLUCOSE   88   mg/dL   AMD" if lab == "quest" else "  GLUCOSE   88   mg/dL   65-99   01"
        yield files(*[page_of(lab, head(specimen=n, collected=f"03/{i + 1:02d}/2026"), [row])
                      for i, n in enumerate(numbers)])
    for lab, head, row in (("quest", q_head(), q("GLUCOSE", "88")),
                           ("labcorp", l_head(), "  GLUCOSE   88   mg/dL   65-99   01")):
        yield one(page_of(lab, ["   Ordering Physician: LIN, AVERY  NPI 1"] + head, [row]))
    # two names of one test at one time: the order of the names settles the series' panel
    yield one(page_of("quest", q_head(), ["FIRST PANEL", "    HGB   13.1   g/dL   AMD",
                                          "SECOND PANEL", "    Hemoglobin   13.2   g/dL   AMD"]))


def rule_rows():
    """Table lines that each turn on one thing a layout does"""
    for word in ("see note", "see below", "see comment", "tnp", "dnr", "qns", "cancelled", "CANCELED", "pending",
                 "not performed", "test not performed", "comment", "note", "not reported", "test not reported",
                 "duplicate", "duplicate order", "specimen hemolyzed", "sample hemolyzed", "12+", "2:40", "A" * 40,
                 "A" * 41, "Non/Reactive", "Few, seen", "Can't tell"):
        yield "quest", f"GLUCOSE   {word}   65-99 mg/dL   AMD"
    for unit in ("sec", "seconds", "ratio", "index", "unit", "units", "copies", "mm", "cm", "kg", "lb", "lbs", "titer",
                 "cells", "mosm", "mIU", "IU", "U", "fl", "pg", "\u00d710^3/uL", "10^3/uL", "\u00d710E3/uL", "10/uL",
                 "x10*3/uL", "mm^3/h"):
        yield "labcorp", f"MARKER   5   {unit}   1-2   01"   # beside a range, so only a unit will do
    for unit, value in (("/HPF", "100-200"), ("/LPF", "10 - 20")):
        yield "quest", f"CASTS   {value}   {unit}   AMD"
    for text in ("A" * 40, "A" * 41, "Neg, seen", "Can't tell", "Non-React", "65-99 mg/dL <5", "65-99 mg/dL >",
                 "<5 see note", "not established"):
        yield "quest", f"MARKER   5   {text}   AMD"
    for code in ("A", "AB", "ABCD", "ABCDE"):
        yield "quest", f"MARKER   5   65-99 mg/dL   {code}"
    for code in ("1", "01", "123", "ABC", "AB"):
        yield "labcorp", f"MARKER   5   mg/dL   {code}"


RULE_STATUSES = ["Report Status: Corrected, Amended", "Report Status: Amended, Corrected", "STATUS: PRELIMINARY",
                 "CORRECTED REPORT 03/16/2026 10:30 AM EST", "CORRECTED REPORT 03/16/2026 10:30 PM CST",
                 "Status: Final (Corrected)", "Status | Final", "Report Status   Corrected", "final/corrected",
                 "Report: Final", "This report has been amended: see below",
                 "Status | Final today", "Status: final/corrected"]


def lines(seed="pdf_labs", mixtures=160, singles=500):
    out = []

    def say(name, args, said):
        out.append(line(name, args, said))

    for files in cases():
        for edition in ("server", "phone"):
            say("read", [files, edition], answer(files, edition))
    for files in rules():
        say("read", [files, "server"], answer(files))
    for lab, text in rule_rows():
        say("row", [lab, text], row(lab, text))
    for text in RULE_STATUSES:
        say("status", [text], status(text))
    r = random.Random(seed)
    for n in range(mixtures):
        files = upload(r, n)
        edition = r.choice(["server", "server", "phone"])
        say("read", [files, edition], answer(files, edition))
    for _ in range(singles):
        lab = r.choice(["quest", "labcorp"])
        text = mangled(r, [table_line(r, lab)]).replace("\n", " ").rstrip()
        if text.strip():
            say("row", [lab, text], row(lab, text))
    for text in STATUSES + [mangled(r, [r.choice(STATUSES)]).replace("\n", " ") for _ in range(singles // 2)]:
        say("status", [text], status(text))
    heads = ["Quest Diagnostics", "quest diagnostics", "Labcorp", "Xlabcorp", "labcorp.com", Q_HEAD, L_HEAD,
             " " + Q_HEAD + " ", "Laboratory Corporation of America", "Test Name   In Range", "Quest\u017f",
             "QUE\u017fT DIAGNOSTICS", "Ted Labcorps", "te\u017fts Result Flag Units Reference Interval Lab"]
    for _ in range(singles // 4):
        page_lines = [r.choice(heads) for _ in range(r.randrange(4))]
        say("known", [page_lines], known(page_lines))
    return list(dict.fromkeys(out))
