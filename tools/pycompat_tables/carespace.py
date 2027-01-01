"""carespace: a function's name, what it is given as a JSON list, then what 0.4.2's importers/carespace gives, as JSON:
what an export reads to, how an upload is told to be one and which files are each export's. The fixtures and changed
copies of them first, then documents and rows that say one thing each, then seeded mixtures.

A row of "parse" is given [files, edition, org, tag], each file [path, text]; one of "find" is given [files]."""
import os
import random
import tempfile

from pycompat_tables._labs import ROOT, line, server
from pycompat_tables.ccda_sections import allergy, concern, relative, told, vaccine

CRATE = "records"
UNICODE = "15.0.0"

HL7 = "urn:hl7-org:v3"
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "importers", "carespace")
RESULTS, PANELS = "api/lab_results.json", "api/lab_panels.json"
CCD, FULL = "carespace_ccd.xml", "carespace_ccd_full.xml"


def answer(files, edition="server", org=None, tag=None):
    """What parse gives of {path: text}, the words it refuses them with, or the type of what else stops it"""
    from server import config
    from server.importers import carespace, common
    with tempfile.TemporaryDirectory() as folder:
        paths = written(folder, files)
        before = config.PHONE
        config.PHONE = edition == "phone"
        try:
            with common.reading_heard() as reading, common.whose_heard() as whose:
                try:
                    got = carespace.parse(paths, org=org, tag=tag)
                except ValueError as e:
                    return {"refused": str(e)}
                except (AttributeError, TypeError, OverflowError) as e:
                    return {"stopped": type(e).__name__}
        finally:
            config.PHONE = before
    warnings = [[type(w).__name__, str(w)] for w in got["warnings"]]
    return {"data": got["data"], "warnings": warnings, "took": sorted(reading.read),
            "passed_over": sorted(reading.own), "whose": whose}


def written(folder, files):
    paths = {}
    for n, (rel, text) in enumerate(files):
        paths[rel] = os.path.join(folder, str(n))
        with open(paths[rel], "wb") as f:
            f.write(text.encode("utf-8"))
    return paths


def found(files):
    """How an upload is told apart: detect, reads and exports"""
    from server.importers import carespace
    with tempfile.TemporaryDirectory() as folder:
        paths = written(folder, files)
        return {"detect": carespace.detect(paths), "reads": sorted(carespace.reads(paths)),
                "exports": {root: sorted(of) for root, of in carespace.exports(paths).items()}}


def fixture(case):
    files = []
    for folder, _, names in os.walk(os.path.join(FIXTURES, case)):
        for name in names:
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, os.path.join(FIXTURES, case)).replace(os.sep, "/")
            text = "%PDF-1.4" if name.endswith(".pdf") else open(path, encoding="utf-8").read()
            files.append([rel, text])
    return sorted(files)


def changed(files, path, old, new):
    out = []
    for rel, text in files:
        if rel == path:
            assert old in text, (path, old)
            text = text.replace(old, new)
        out.append([rel, text])
    return out


def export(results, panels=(), ccd=None, ccd_name=CCD, more=()):
    import json
    files = [[RESULTS, json.dumps({"data": results})], [PANELS, json.dumps({"data": list(panels)})]]
    if ccd is not None:
        files.append([ccd_name, ccd])
    return sorted(files + [list(f) for f in more])


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;").replace("\n", "&#10;")


def table_of(headers, rows):
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def narrated(title, text, code=None, entries=""):
    code = f'<code code="{code}"/>' if code else ""
    return f"<component><section>{code}<title>{esc(title)}</title><text>{text}</text>{entries}</section></component>"


def titled(title, headers, rows):
    return narrated(title, table_of(headers, rows))


def document(sections, org="Maple Grove Clinic", made="20261101", head=""):
    custodian = ""
    if org is not None:
        custodian = ("<custodian><assignedCustodian><representedCustodianOrganization><name>" + esc(org)
                     + "</name></representedCustodianOrganization></assignedCustodian></custodian>")
    made = f'<effectiveTime value="{made}"/>' if made is not None else ""
    return (f'<ClinicalDocument xmlns="{HL7}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">{made}{head}{custodian}'
            f'<component><structuredBody>{"".join(sections)}</structuredBody></component></ClinicalDocument>')


def result(name="HGB", value="5", unit="g/dL", date="2026-03-02T08:30:00-06:00", panel="p1", **more):
    out = {"name": name, "value": {"value": value, "unit": unit}, "observationDateTz": date, "labPanelRecordId": panel}
    out.update(more)
    return out


PANEL = [{"id": "p1", "testName": "CBC"}, {"id": "p2", "testName": "cbc "}, {"id": 3, "testName": "Urinalysis, Complete"},
         {"id": None, "testName": "Unnumbered"}, {"id": "p4", "testName": ""}, {"id": "p5"},
         {"id": "p6", "testName": "A very long panel name that goes past the room a day's subtitle has for it in all"}]
PANEL_IDS = ["p1", "p1", "p2", 3, 3.0, None, "p4", "p5", "p6", "gone"]
NAMES = ["HGB", "Hemoglobin", "WBC", "Glucose", "Glucose, Blood", "Creatinine", "CRP", "eGFR", "Urine color", "Height",
         "Weight", "Temperature", "Serum Amyloid A", "  Made   Up  ", "Potassium", "Sodium", "BMI"]
UNITS = ["g/dL", "mg/dL", "mmol/L", "MG / DL", "K/uL", "x10E3/uL", "Tho/cmm", "", None, "cm", "kg"]
VALUES = ["5", "4.5", "4,5", "1,250", "0,500", "<0.5", "> OR = 60", "Negative", "", " 7.0 ", "1.2E-3", "1e999", "-3",
          "12345678901234567890", "100.0", 0, 5, 5.0, 4.12345, 4.12346, -0.0, True, False, None, [1], {"a": 1}, 10 ** 30,
          float("nan"), float("inf")]
FLAGS = ["H", "L", "HH", "LL", "A", "AA", "N", "Critical", "B", "", None, None, None, ["x", "LL"], ["A"], [], 5, {"H": 1}]
DATES = ["2026-03-02T08:30:00-06:00", "2026-03-02T08:30:00-06:00", "2026-03-02T19:00:00Z", "2026-03-02", "2026-04-01T07:45:00",
         "20260401", "2026-02-30T08:30:00", "2026-13-01", "2026-04-01T25:00:00", "04/01/2026", "", None, 20260101,
         "  2026-05-01 ", "2026-05-01 08:00", "\u0662\u0660\u0662\u0666-03-02"]
DISPLAYS = ["12.0-16.0", "<5", "<=5", ">60", "less than 16.0", "See note", "", None, "0-1,000", "3,5 - 5,1", 5, ["<5"],
            "<1", ">0 g/dL"]
LIMITS = [None, None, 4, 12.5, 16, 0, 1, True]


def lab(rng):
    out = {}
    if rng.random() < 0.97:
        out["name"] = rng.choice(NAMES + ["", None, 0])
    value = rng.choice(VALUES)
    shape = rng.random()
    if shape < 0.85:
        inside = {"value": value}
        unit = rng.choice(UNITS)
        if unit is not None:
            inside["unit"] = unit
        out["value"] = inside
    elif shape < 0.92:
        out["value"] = value
    date = rng.choice(DATES + DATES[:6] * 3)
    out[rng.choice(["observationDateTz"] * 4 + ["observationDate"])] = date
    if rng.random() < 0.7:
        limits = {}
        for name in ("lowerLimit", "upperLimit"):
            if rng.random() < 0.6:
                limits[name] = rng.choice(LIMITS)
        if rng.random() < 0.3:
            limits["unit"] = rng.choice(UNITS)
        out["referenceRange"] = limits if rng.random() < 0.95 else rng.choice([0, "", []])
    if rng.random() < 0.7:
        out["referenceRangeDisplay"] = rng.choice(DISPLAYS)
    if rng.random() < 0.6:
        out["interpretationCode"] = rng.choice(FLAGS)
    if rng.random() < 0.95:
        out["labPanelRecordId"] = rng.choice(PANEL_IDS)
    return out


CELL_DATES = ["2026-03-02", "2026-03-02 08:15", "2026-03-05", "20260316", "2036-12-05", "2026-02-30", "", "Unknown",
              "2026-11-01", "2026-11-02", "03/02/2026"]
PROCEDURES = ["MD Visit Est 25min", "RN Visit follow-up", "PT Eval", "Lab draw, venous", "Infusion, chemo 1st hr",
              "Chart Check, patient results", "Cancel by patient", "No Show", "CALL OUT TO PATIENT", "Inj B12",
              "PCM RN 30min", "RN Lab Fax", "", "PTA", "Eval, new"]
ENCOUNTERS = ["99214 Office visit", "99223 Initial hospital care", "99231 Follow-up", "Chart activity", "",
              "Inpatient HOSPITAL CARE"]
PLACES = ["", "Maple - Main", "Occupational Therapy", "Infusion"]
PEOPLE = ["", "Dr. Avery Quill", "Jordan Pike, RN", "0"]
DIAGNOSES = ["", "C50.911 Breast; C50.911 Breast", "R50.9 Fever ; Z09 Follow-up;;", ";"]
MEDICINES = ["Ondansetron 8 mg tablet", "Dexamethasone 4 mg tablet", "Placebex", "", "X" * 160]
STATUSES = ["Active", "Completed", "Entered in error", "entered-in-error", "", "Resolved"]
OBSERVATIONS = ["Body weight", "Body height", "Body temperature", "Heart rate", "Systolic blood pressure",
                "Diastolic blood pressure", "Intravascular systolic Arterial system Pres Pt Qn",
                "Intravascular diastolic x", "Oxygen saturation", "Respiratory rate", "BODY MASS INDEX", "Pain score", ""]
READINGS = ["150 lb", "150", "67.5 kg", "68 kgs", "2400 oz", "165 cm", "65 in", "72 bpm", "98,6 F", "37.2 C", "37.2 °C",
            "98.6 deg F", "-40 C", "-40", "9 firkins", "310 K", "1,000", "", "tall", "  5", "150 [lb_av]",
            "150 lb.", "98.6 °F (oral)", "165 CM", "150 lb2", "68 kg; dressed", "68 kg\u0663", "37 degrees C", "37 degreesC", "37degC", "1'234 g", "68.0kg", "0 lb", "<5",
            "5\u0663 kg", "1.2E2 lb", "12 mm[Hg]"]


def rows_of(rng, headers, cells, most=5):
    """A table of these columns: sometimes shuffled, one left out or written twice, rows cut short"""
    order = list(range(len(headers)))
    if rng.random() < 0.3:
        rng.shuffle(order)
    if rng.random() < 0.15:
        order.pop()
    if rng.random() < 0.1:
        order.append(rng.choice(order))
    rows = []
    for _ in range(rng.choice([0, 1, 2, most, most])):
        row = [rng.choice(cells[i]) for i in order]
        if rng.random() < 0.08:
            row = row[:rng.randrange(len(row) + 1)]
        rows.append(row)
    if rows and rng.random() < 0.2:
        rows.append(rng.choice(rows))
    return [headers[i] for i in order], rows


def weight(rng):
    code = rng.choice(["29463-7"] * 5 + ["8302-2"])
    when = rng.choice(["202603020845", "20260302", "2026030208", "20260230", "202604011200-0500", "2026", "", "20260302123456"])
    time = rng.choice([f'<effectiveTime value="{when}"/>', f'<effectiveTime><low value="{when}"/></effectiveTime>', ""])
    number = rng.choice(["68.1", "150", "0.4", "600", "1", "2", "272.2", "tall", "1,5", "150"])
    unit = rng.choice(["kg", "[lb_av]", "lb", "g", "st", "", "oz"])
    value = rng.choice([f'<value xsi:type="PQ" value="{number}" unit="{unit}"/>'] * 6 + [f'<value value="{number}"/>', ""])
    return f'<entry><observation><code code="{code}"/>{time}{value}</observation></entry>'


def coded(rng):
    """Sections with entries, and sections that aren't read"""
    out = []
    for title, code, entries in (("ALLERGIES", "48765-2", lambda ids: concern(rng, ids, [allergy(rng, ids)])),
                                 ("Vaccines", "11369-6", lambda ids: vaccine(rng, ids)),
                                 ("Family", "10157-6", lambda ids: relative(rng, ids))):
        if rng.random() < 0.35:
            text, ids = told(rng)
            inside = "".join(entries(ids) for _ in range(rng.choice([1, 2, 3])))
            if rng.random() < 0.2:
                inside = ""
            out.append(f'<component><section><code code="{code}"/><title>{title}</title>{text}{inside}</section></component>')
    if rng.random() < 0.3:
        title = rng.choice(["Notes", "Social History", "Results", "Vital Signs", "n" * 70, ""])
        entries = rng.choice(["", "<entry/>", "<entry/><entry/>", weight(rng),
                              "<entry><organizer><component><observation><code code='29463-7'/></observation></component></organizer></entry>"])
        out.append(narrated(title, rng.choice(["", "text", "<table><tr><td>a</td></tr></table>"]), entries=entries))
    return out


def chart(rng):
    sections = []

    def add(title, headers, cells, often=0.7, most=5):
        if rng.random() < often:
            sections.append(titled(rng.choice([title, title.title(), f" {title} "]), *rows_of(rng, headers, cells, most)))

    add("ENCOUNTERS", ["Encounter", "Performer", "Location", "Encounter date", "Diagnosis"],
        [ENCOUNTERS, PEOPLE, PLACES, CELL_DATES, DIAGNOSES])
    add("PROCEDURES", ["Description", "Date and Time (Range)"], [PROCEDURES, CELL_DATES])
    add("MEDICATIONS", ["Medications", "Instructions", "Date", "Status"],
        [MEDICINES, ["", "Apply twice daily", "Take 1"], CELL_DATES, STATUSES])
    add("PROBLEMS", ["Problem", "Problem Type", "Date Observed", "Status"],
        [["Anemia", "Asthma", ""], ["Diagnosis", ""], CELL_DATES, STATUSES])
    add("VITAL SIGNS", ["Observation", "Value", "Date Recorded"], [OBSERVATIONS, READINGS, CELL_DATES], most=8)
    sections += coded(rng)
    if rng.random() < 0.6:
        sections.append(narrated("Weights", "", entries="".join(weight(rng) for _ in range(rng.choice([1, 2, 4])))))
    rng.shuffle(sections)
    org = rng.choice(["Maple Grove Clinic", "Harbor  View\n Health", "", None])
    author = ""
    if rng.random() < 0.3:
        author = ("<author><assignedAuthor><representedOrganization><name>Pine Author</name></representedOrganization>"
                  "</assignedAuthor></author>")
    patient = ""
    if rng.random() < 0.4:
        patient = ("<recordTarget><patientRole><patient><name><given>Robin</given><family>Example</family></name>"
                   '<birthTime value="19800101"/></patient></patientRole></recordTarget>')
    return document(sections, org, rng.choice(["20261101", "20261101090000-0500", "20260230", "", None]), patient + author)


DOCUMENTS = ["2026-03-02_Pathology_Core biopsy report.pdf", "2026-04-10_Discharge_Hospital summary_2.pdf",
             "2026-02-30_Lab_x.pdf", "2026-01-01_T_2.pdf", "2026-01-01_T__5.pdf", "2026-01-01_T_5_.pdf",
             "2026-01-01__x.pdf", "2026-01-01_a.pdf", "2026-01-01_a_b_c_12.pdf", "2026-01-01_a_.pdf",
             "2026-01-01_a_b.PDF", "2026-01-01_a_b.pdf\n", "2026-01-01_a_b\n.pdf", "2026-01-01_a\n_b.pdf",
             "2026.01.01_a_b.pdf", "20260101xx_a_b.pdf", "2026-01-01_a_b_c.pdf", "2026-01-01_a_2b.pdf", "x2026-01-01_a_b.pdf", "2026-01-01_a/b_c.pdf", "2026-01-01_a_b.pdf.txt", "notes.txt", "deeper/2026-01-01_a_b.pdf",
             "\u0662026-01-01_a_b.pdf"]


def mixture(rng):
    results = [lab(rng) for _ in range(rng.choice([0, 1, 3, 6, 10]))]
    if results and rng.random() < 0.3:
        results += [dict(rng.choice(results)) for _ in range(2)]
    ccd = chart(rng) if rng.random() < 0.85 else None
    more = [[f"documents/{name}", "%PDF"] for name in rng.sample(DOCUMENTS, rng.choice([0, 0, 2, 4]))]
    root = rng.choice(["", "", "export/"])
    files = export(results, PANEL, ccd, rng.choice([CCD, FULL]), more)
    return [[root + rel, text] for rel, text in files]


def hand():
    """(files, edition, org, tag) that say one thing each"""
    def labs(results, panels=PANEL, **kw):
        return export(results, panels, **kw), "server", None, None

    def of(*sections, org="Maple Grove Clinic", made="20261101", results=(), edition="server", head=""):
        return export(list(results), PANEL, document(sections, org, made, head)), edition, None, None

    out = [
        # what the results of one name, panel and day become
        labs([result(), result(panel="p2", value="6"), result(panel="p4"), result(panel="p5"), result(panel=None),
              result(panel="gone"), result(panel=3.0, name="Glucose"), result(panel=3, name="Glucose", value="Negative")]),
        labs([result(), result(unit="mmol/L", value="6"), result(unit="mmol/L", value="Negative"),
              result(unit="", value="trace"), result(unit="mg/dL", value="pos"), result(unit="G/DL ", value="7")]),
        labs([result(value="5"), result(value=5.0), result(value=5.00001), result(value=5.0001),
              result(value="5", date="2026-03-02T08:30:59"), result(value="5", date="2026-03-02T19:00:00")]),
        labs([result(name="Made", value="x", date="2026-03-02T09:00:00"), result(name="Made", value="b", date="2026-03-02"),
              result(name="Made", value="2", date="2026-03-02T09:00:00"), result(name="Made", value="1",
                                                                                date="2026-03-02T09:00:00")]),
        labs([result(date=None, observationDate="2026-01-01"), result(date="2026-02-30", observationDate="2026-01-01"),
              result(date="", observationDate="2026-01-02"), result(name="", date=""), result(name=None)]),
        # what stops a read
        labs([result(name=5)]), labs([result(unit=5)]), labs([result(unit=5), result(unit=5)]),
        labs([result(unit="x"), result(unit=5)]), labs([result(unit=0), result(unit=[])]),
        labs([result(referenceRange="x")]), labs([result(referenceRange={"lowerLimit": "1"})]),
        labs([result(referenceRange={"upperLimit": "9"})]), labs([result(referenceRange={"upperLimit": [1]})]),
        labs([result(referenceRange={"upperLimit": "9"}, interpretationCode="H")]),
        labs([result(referenceRange={"lowerLimit": "9", "upperLimit": 1})]),
        labs([result(referenceRange={"lowerLimit": 9, "upperLimit": "1"}, value="1")]),
        labs([result(value="<5", referenceRange={"upperLimit": "9"})]),
        labs([result(value=">5", referenceRange={"upperLimit": "9"})]),
        labs([result(value="<5", referenceRange={"lowerLimit": "9"})]),
        labs([result(value=">5", referenceRange={"lowerLimit": "9"})]),
        labs([result(value="neg", referenceRange={"upperLimit": "9"})]),
        labs([result(value=10 ** 400)]), labs([result(referenceRange={"upperLimit": 10 ** 400, "lowerLimit": -10 ** 400})]),
        labs([result(referenceRange={"upperLimit": True}, referenceRangeDisplay="<1")]),
        labs([result(panel=[1])]), labs([result(panel={})]), labs([result()], [{"id": [1]}]),
        labs([result()], [{"id": "p1", "testName": 5}]), labs([result()], [{"id": "p1", "testName": 0}]),
        labs([result()], [{"id": 1, "testName": "One"}, {"id": True, "testName": "True"}]),
        # the ids of panels, by what they are worth
        labs([result(panel=1), result(panel=2.5, name="WBC")], [{"id": 1.0, "testName": "One"},
                                                               {"id": 2.5, "testName": "Half"}]),
    ]
    for edition in ("server", "phone"):
        for undated in ([result(date="")], [result(name="A", date=""), result(name='B “x”  y', date="")],
                        [result(date=""), result(name=None, date="")], [result(name=f"n{i}", date="") for i in range(3)],
                        [result(name=f"n{i}", date="") for i in range(4)],
                        [result(name="y" * 70, date="")], [result(name="", date="") for _ in range(1001)]):
            out.append((export(undated + [result(name="")] * (len(undated) % 3), PANEL), edition, None, None))
    encounters = ["Encounter", "Performer", "Location", "Encounter date", "Diagnosis"]
    procedures = ["Description", "Date and Time (Range)"]
    seen = ["99214", "Dr. Q", "Main", "2026-03-02", "a; a ;b"]
    for what in PROCEDURES:
        out.append(of(titled("PROCEDURES", procedures, [["", "2026-03-02"], ["Lab draw", "2026-03-02"], [what, "2026-03-02"],
                                                        [what, "2026-03-02"], [what, "2026-03-03"]]),
                      titled("ENCOUNTERS", encounters, [seen, ["x", "", "", "2026-03-02", ""],
                                                        ["x", "", "", "2026-03-03", ""]])))
    # a file of each name in the folder of documents, and beside the export's own
    more = [[f"documents/{name}", "%PDF"] for name in DOCUMENTS]
    more += [[name, "a,b"] for name in ("api/x.csv", "documents/x.tsv", "api/Y.CSV", "api/notes.txt")]
    out.append((export([result()], PANEL, more=more), "server", None, None))
    # both C-CDAs: the fuller one is read
    both = export([], PANEL, document([titled("PROBLEMS", ["Problem"], [["Short"]])]),
                  more=[[FULL, document([titled("PROBLEMS", ["Problem"], [["Full"]])])]])
    out.append((both, "server", None, None))
    # ids that are worth the same number
    out.append(labs([result(panel=1), result(panel=True, name="WBC")], [{"id": 1, "testName": "One"}]))
    out += [
        of(titled("ENCOUNTERS", encounters, [["99221 a", "", "", "2026-03-02", ""], ["99232 b", "", "", "2026-03-03", ""]])),
        of(titled("MEDICATIONS", ["Medications", "Date", "Status"],
                  [["a", "2026-03-02", "- entered in error"], ["b", "2026-03-02", "Entered--in error"],
                   ["c", "\u00a0 \u200b", ""]])),
        of(titled("VITAL SIGNS", ["Observation", "Value", "Date Recorded"],
                  [["Body weight", "0.0 q", "2026-03-02"], ["Body weight", "-0.0 q", "2026-03-02"],
                   ["Body weight", "5 q", "2026-03-02"], ["Body weight", "6 q", "2026-03-02"]])),
        of(titled("ENCOUNTERS", encounters, [seen, seen, ["99214", "0", "Main", "2026-03-02", ""],
                                             ["99214", "", "Main", "2026-03-02", ""], ["e", "p", "", "2036-01-01", ""],
                                             ["e", "p", "", "2036-01-01", ""], ["E", "P", "", "2036-01-01", ""],
                                             ["e", "q", "w", "2026-11-01", ""], ["e", "q", "w", "2026-11-02", ""]])),
        of(titled("ENCOUNTERS", encounters, [["e", "p", "", "2036-01-01", ""]]), made=None),
        of(titled("ENCOUNTERS", ["Encounter date"], [["2026-03-02"], ["2026-02-30"]])),
        of(titled("PROCEDURES", procedures, [["MD x", "2026-02-30"]]), titled("ENCOUNTERS", encounters, [seen])),
        of(titled("MEDICATIONS", ["Medications", "Date"], [["", "2026-03-02"], ["", "2026-03-02"], ["a", ""], ["a", ""],
                                                           ["b", "Unknown"], ["c", "2026-02-30"]])),
        of(titled("MEDICATIONS", ["Instructions", "Date"], [["x", "2026-03-02"], ["take", ""], ["", ""]])),
        of(titled("MEDICATIONS", ["Date"], [["2026-03-02"]])),
        of(titled("PROBLEMS", ["Problem", "Status"], [["A", ""], ["A", ""], ["a ", ""], ["B", "Entered  In-Error"]])),
        of(titled("PROBLEMS", ["Date Observed"], [["2026-02-30"], ["2026-02-30"]])),
    ]
    for reading in READINGS:
        out.append(of(titled("VITAL SIGNS", ["Observation", "Value", "Date Recorded"],
                             [[what, reading, "2026-03-02"] for what in ("Body weight", "Body height", "Body temperature",
                                                                        "Heart rate")])))
    out += [
        of(titled("VITAL SIGNS", ["Observation", "Value", "Date Recorded"],
                  [["Body weight", "150 lb", "2026-03-02"], ["Body weight", "151 lb", "2026-03-02"],
                   ["Body height", "9 firkins", "2026-03-02"], ["Body temperature", "9 K", "2026-03-02"],
                   ["Body temperature", "9 K", "2026-03-02"], ["Body temperature", "9.0 K", "2026-03-02"],
                   ["Body temperature", "9 K", "2026-03-03"]]),
           narrated("W", "", entries='<entry><observation><code code="29463-7"/><effectiveTime value="202603021200"/>'
                                     '<value value="80" unit="kg"/></observation></entry>'
                                     '<entry><observation><code code="29463-7"/><effectiveTime value="20260303"/>'
                                     '<value value="9" unit="K"/></observation></entry>')),
        # a lab named as a vital sign is one series with it
        of(titled("VITAL SIGNS", ["Observation", "Value", "Date Recorded"], [["Body height", "60", "2026-03-02"]]),
           results=[result(name="Height", value="61", unit="in"), result(name="Height", value="tall", unit="in")]),
        # the table of a section
        of(narrated("ENCOUNTERS", ""), titled("ENCOUNTERS", encounters, [seen])),
        of(narrated("Other", table_of(encounters, [seen])), titled("encounters", encounters, [seen])),
        of(narrated("ENCOUNTERS", "<content><paragraph>" + table_of(encounters, [seen]) + "</paragraph></content>"
                    + table_of(encounters, [["e", "", "", "2026-04-04", ""]]))),
        of(narrated("PROBLEMS", table_of(["Problem", "Problem"], [["first", "<b>"], ["one"],
                                                                  ["x", table_of(["y"], [["z"]])]]))),
        # who the export says it is from
        of(titled("PROBLEMS", ["Problem"], [["A"]]), org=None),
        of(titled("PROBLEMS", ["Problem"], [["A"]]), org="", head="<author><assignedAuthor><representedOrganization>"
           "<name>Pine  Author</name></representedOrganization></assignedAuthor></author>"),
    ]
    entry = ('<entry><act classCode="ACT" moodCode="EVN"><id root="1.2.4" extension="a1"/><statusCode code="active"/>'
             '<entryRelationship typeCode="SUBJ"><observation><effectiveTime><low value="20200101"/></effectiveTime>'
             '<participant typeCode="CSM"><participantRole><playingEntity><code code="7980" displayName="Penicillin G"/>'
             "</playingEntity></participantRole></participant></observation></entryRelationship></act></entry>")
    for org in ("Maple Grove Clinic", None):
        for made in (entry, entry.replace('<id root="1.2.4" extension="a1"/>', "")):
            out.append(of(narrated("ALLERGIES", "", "48765-2", made + made), org=org))
    files = export([result()], PANEL, document([titled("PROBLEMS", ["Problem"], [["A"]])]))
    out += [(files, "server", "Named Clinic", None), (files, "server", "", ""), (files, "server", None, "tagged"),
            (files, "phone", "Named Clinic", "tagged")]
    # a weight of 600 lb, and results kept in a section under another name
    weights = "".join(f'<entry><observation><code code="29463-7"/><effectiveTime value="2026030{day}1200"/>'
                      f'<value value="{lb}" unit="lb"/></observation></entry>' for day, lb in ((1, "600"), (2, "599.94")))
    out.append(of(narrated("W", "", entries=weights)))
    out.append(of(narrated("Other lab", "text", "30954-2", "<entry/>"), narrated("Other", "text", entries="<entry/>")))
    # whole numbers that one float stands for, at one time
    big = 2 ** 53
    for values in ([big + 1, big], [-big, -big - 1], [big + 1, float(big)], [10 ** 30 + 1, 10 ** 30],
                   [-big - 1, big + 1]):
        out.append(labs([result(value=v) for v in values]))
    # the files themselves
    for path, text in ((RESULTS, "{not json"), (RESULTS, "[]"), (RESULTS, '{"rows": []}'), (RESULTS, '{"data": {}}'),
                       (PANELS, '{"data": null}'), (PANELS, "{"), (RESULTS, "\ufeff" + '{"data": [1, "a", [], null]}'),
                       (RESULTS, "[" * 101 + "]" * 101), (CCD, "<ClinicalDocument"), (CCD, "<x/>"),
                       (CCD, '<!DOCTYPE x [<!ENTITY a "b">]><x/>'), (RESULTS, '{"data": [' + "9" * 5000 + "]}")):
        out.append((sorted([f for f in files if f[0] != path] + [[path, text]]), "server", None, None))
    out.append((sorted(f for f in files if f[0] != PANELS), "server", None, None))
    out.append((export([result(referenceRange="x")], [{"id": [1]}], "<x/>"), "server", None, None))
    return out


def finds():
    """Uploads told apart, by their files' names and the results' start"""
    data = '{"data": []}'
    names = [
        [RESULTS, PANELS], [RESULTS], [PANELS, CCD], [RESULTS, PANELS, CCD], [RESULTS, PANELS, FULL, "documents/a.pdf"],
        ["b/" + RESULTS, "b/" + PANELS, "a/b/" + RESULTS, "a/b/" + PANELS, "c/" + RESULTS, "c/" + PANELS, "c/" + CCD],
        [RESULTS, PANELS, "x/" + RESULTS, "x/" + PANELS, "x/documents/a.pdf", "x/notes.txt", "x/api/other.csv",
         "x/y/" + CCD, "y/" + CCD, "documents/b.pdf", "api", "api/x"],
        ["x" + RESULTS, "x" + PANELS], ["x/" + RESULTS, PANELS], ["x/" + RESULTS, RESULTS, "x/" + PANELS],
    ]
    out = [[[n, data] for n in of] for of in names]
    for start in ("", "  \n {", "\ufeff{", "[", "x{", "\u00a0\u3000{", " " * 4095 + "{", " " * 4096 + "{"):
        out.append([[RESULTS, start], [PANELS, data]])
    return out


def changes():
    """The fixtures, and copies of them that say something else"""
    full, unnamed = fixture("full"), fixture("unnamed")
    for files in (full, unnamed):
        for edition in ("server", "phone"):
            yield files, edition, None, None
    yield full, "server", "Maple Clinic", "maple"
    yield [f for f in full if not f[0].endswith(".xml")], "server", None, None
    cream = "<td>Fictional undated cream</td><td>Apply twice daily</td><td></td><td>Active</td>"

    def row(name, date, status="Active"):
        return f"<td>{name}</td><td>Apply twice daily</td><td>{date}</td><td>{status}</td>"

    for rows in ((row("Placebex", ""), row("Fictorin", "Unknown"), row("Examplo", "", "Entered in error"), row("", "")),
                 tuple(row(f"Placebex {n}" + "x" * 200 * (n == 1), "") for n in range(30)),
                 (row("Placebex", "2026-02-30"),)):
        yield changed(full, FULL, cream, "</tr><tr>".join(rows)), "server", None, None
    for weight_said, temperature in (("68 kgs", "37.2 C"), ("2400 oz", "37.2 °C"), ("9 firkins", "310 K")):
        files = changed(full, FULL, "<td>150 lb</td>", f"<td>{weight_said}</td>")
        yield changed(files, FULL, "<td>98.6 F</td>", f"<td>{temperature}</td>"), "server", None, None
    problem = "<tr><td>Iron deficiency anemia</td><td>Diagnosis</td><td>2026-03-02</td><td>Active</td></tr>"
    for edition in ("server", "phone"):
        yield changed(full, FULL, problem, problem * 3), edition, None, None


def lines():
    server()
    for files, edition, org, tag in list(changes()) + hand():
        args = [files, edition, org, tag]
        yield line("parse", args, answer(files, edition, org, tag))
    for files in finds():
        yield line("find", [files], found(files))
    rng = random.Random(1383)
    for _ in range(110):
        files, edition = mixture(rng), rng.choice(["server", "server", "phone"])
        yield line("parse", [files, edition, None, None], answer(files, edition))
        if rng.random() < 0.1:
            yield line("find", [files], found(files))
