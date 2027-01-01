"""ccda: a function's name, what it is given as a JSON list, then what 0.4.2's importers/ccda gives, as JSON: times,
how sure it is of a file, the organisation a document's header names, and what it reads of made documents that hold
results and vital signs. Fixed rows first, seeded mixtures after."""
import contextlib
import os
import random
import tempfile

from pycompat_tables._labs import ROOT, line, server

CRATE = "records"
UNICODE = "15.0.0"

HL7 = "urn:hl7-org:v3"
RESULTS = "2.16.840.1.113883.10.20.22.2.3.1"
VITALS = "2.16.840.1.113883.10.20.22.2.4.1"
LOINC = "2.16.840.1.113883.6.1"
SNOMED = "2.16.840.1.113883.6.96"

TIMES = ["20260314", "202603141530-0500", "20260230", "2026", "202603", "2026031415", "20260314153059.123+0130",
         "20260314153060", "20260314153061", "20261301", "20260314240000", " 20260314 ", "20260314\n", "2026-03-14",
         "2026031", "202603141530-05", "20260314-0500", "2026031415-0500", "20260314153000.", "00000101", "99991231",
         "\u0662\u0660\u0662\u0666", "", "20260314T10", "202603141530+2599", "2026031415Z", "20240229", "20250229"]

# (code, code system, display name, translations)
CODES = [
    ("2345-7", LOINC, "Glucose", []), ("718-7", LOINC, "Hemoglobin", []), ("718-7", LOINC, "HGB", []),
    ("20509-6", LOINC, "Hemoglobin", []), ("2160-0", LOINC, "Creatinine", []), ("2161-8", LOINC, "Creatinine", []),
    ("5792-7", LOINC, "Glucose", []), ("99999-9", LOINC, "Made Up Marker", []), ("", LOINC, "Sodium", []),
    ("L1", "1.2.3.4", "Creatinine", [("2161-8", LOINC)]), ("L2", "1.2.3.4", "Glucose", [("", LOINC), ("5792-7", LOINC)]),
    ("L3", "1.2.3.4", "Made Up Marker", [("12345-6", LOINC)]), ("L4", "1.2.3.4", "Glucose", []),
    ("L5", "1.2.3.4", "Potassium", [("2823-3", LOINC)]), ("365", SNOMED, "Urine colour", []),
    ("L6", "", "Ketones", []), ("", "", "Nitrite", []), ("2345-7", LOINC, "", []), ("L7", "1.2.3.4", "eGFR", []),
    ("L8", "1.2.3.4", "  Caf\u00e9  test ", []), ("L9", "1.2.3.4", "", []),
]
PANELS = ["CBC", "Basic metabolic panel", "Urinalysis, Complete", "CSF cell count", "CMP + UA", "", "Lipids \u00b7 a"]
UNITS = ["mg/dL", "mmol/L", "MG / DL", "g/dL", "%", "1", "", "10*3/uL", "\u00b5g/L", "mg/dl"]
VALUES = ["5", "4.5", "4,5", "1,250", "0,500", "<0.5", "=<5", "\u2265 60", "> OR = 60", "Negative", "Positive", "",
          " 7.0 ", "1.2E-3", "1e999", "-3", "140", "12345678901234567890", "100.0", "< 1,000", " 1 000", "1'234",
          "trace\n amounts", "> 1.5 ", "<= 3"]
FLAGS = ["H", "L", "HH", "LL", "A", "AA", "N", "POS", "DET", " det ", "Critical", "B", "", None]
STATUSES = ["completed"] * 10 + [ "active", "aborted", "Cancelled", "NULLIFIED", "held", None]
RANGE_TEXTS = ["3.5-5.1 mmol/L", "<5", "<=5", ">60 mg/dL", "<5 mg/L", "70 - 99 mg/dL", "Negative", "3,5 - 5,1",
               "see note", "13.5 to 17.5 g/dL", "0-1,000", "<1,5"]
VITAL_CODES = [("8302-2", "cm"), ("8302-2", "[in_i]"), ("8310-5", "Cel"), ("8310-5", "[degF]"), ("8310-5", "K"),
               ("29463-7", "kg"), ("29463-7", "[lb_av]"), ("29463-7", "st"), ("29463-7", ""), ("8867-4", "/min"),
               ("8480-6", "mm[Hg]"), ("59408-5", "%"), ("39156-5", "kg/m2"), ("9843-4", "[in_i]"), ("2345-7", "mg/dL"),
               ("", "cm"), (" 8302-2 ", "m")]
VITAL_VALUES = ["70", "70.0", "37.5", "180", "0.5", "600", "1", "272.2", "1,75", "tall", "", "1e20", "-0.0", "81.65"]
ORGS = ["Maple Grove Clinic", "Harbor  View\n Health", "", "Caf\u00e9 Lab"]


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;").replace("\n", "&#10;")


def attrs(**kw):
    return "".join(f' {k}="{esc(v)}"' for k, v in kw.items() if v is not None)


def time(rng):
    if rng.random() < 0.7:
        return f"2026{rng.choice(['03', '04'])}{rng.choice(['02', '05', '30'])}" + rng.choice(["", "0810", "0810-0500"])
    return rng.choice(TIMES)


def effective(rng, often=0.8):
    r = rng.random()
    if r > often:
        return ""
    if r < often * 0.7:
        return f'<effectiveTime{attrs(value=time(rng))}/>'
    if r < often * 0.8:
        return f'<effectiveTime><low{attrs(value=time(rng))}/></effectiveTime>'
    if r < often * 0.9:
        return f'<effectiveTime><high{attrs(value=time(rng))}/></effectiveTime>'
    kind = rng.choice(["PIVL_TS", "x:EIVL_TS"])
    return f'<effectiveTime xsi:type="{kind}"{attrs(value=time(rng))}/><effectiveTime{attrs(value=time(rng))}/>'


def ident(rng):
    if rng.random() < 0.4:
        return ""
    return "<id" + attrs(root=rng.choice(["1.2.3", "1.2.3", " 9.8 ", ""]), extension=rng.choice(["a", "b", None, " c "]),
                         nullFlavor=rng.choice([None] * 6 + ["NI", ""])) + "/>"


def code_element(rng, ids):
    code, system, name, translations = rng.choice(CODES)
    inner = "".join(f"<translation{attrs(code=c, codeSystem=s)}/>" for c, s in translations)
    way = rng.random()
    display = name
    if way < 0.15 and ids:
        inner = f'<originalText><reference value="#{rng.choice(ids)}"/></originalText>' + inner
        display = None
    elif way < 0.25:
        inner = f"<originalText>{esc(name)}</originalText>" + inner
        display = rng.choice([None, ""])
    elif way < 0.3:
        inner += f"<translation{attrs(displayName=name)}/>"
        display = None
    return f"<code{attrs(code=code or None, codeSystem=system or None, displayName=display)}>{inner}</code>"


def value(rng, ids):
    v, unit = rng.choice(VALUES), rng.choice(UNITS)
    kind = rng.choice(["PQ", "PQ", "PQ", "INT", "REAL", "ST", "ED", "IVL_PQ", "CD", "x:CO", None, "none"])
    if kind == "none":
        return ""
    if kind in ("PQ", "INT", "REAL"):
        return f"<value{attrs(**{'xsi:type': kind}, value=v or None, unit=unit or None)}/>"
    if kind == "IVL_PQ":
        low = f"<low{attrs(value=rng.choice([v, None]), unit=unit or None)}/>" if rng.random() < 0.7 else ""
        high = f"<high{attrs(value=rng.choice([v, None]), unit=rng.choice([unit, None]))}/>" if rng.random() < 0.6 else ""
        return f'<value xsi:type="IVL_PQ">{low}{high}</value>'
    if kind in ("CD", "x:CO"):
        inside = f"<originalText>{esc(v)}</originalText>" if rng.random() < 0.5 else ""
        return (f"<value{attrs(**{'xsi:type': kind}, displayName=rng.choice([v, None]), code=rng.choice(['X', None]))}>"
                f"{inside}</value>")
    if kind is None:
        return f"<value{attrs(value=rng.choice([v, None]))}>{esc(rng.choice(VALUES))}</value>"
    if ids and rng.random() < 0.2:
        return f'<value xsi:type="{kind}"><reference value="#{rng.choice(ids)}"/></value>'
    return f'<value xsi:type="{kind}">{esc(v)}</value>'


def ranges(rng, ids):
    out = []
    for _ in range(rng.choice([0, 1, 1, 1, 2])):
        parts = ""
        if rng.random() < 0.6:
            ends = ""
            for end in ("low", "high"):
                if rng.random() < 0.7:
                    ends += "<" + end + attrs(value=rng.choice(["3.5", "5", "70", "99.0", "0,5", "1,000", "x", None]),
                                             nullFlavor=rng.choice([None] * 8 + ["NI"]),
                                             inclusive=rng.choice([None] * 4 + ["false", "true"])) + "/>"
            parts += f"<value>{ends}</value>"
        if rng.random() < 0.6:
            if ids and rng.random() < 0.2:
                parts += f'<text><reference value="#{rng.choice(ids)}"/></text>'
            else:
                parts += f"<text>{esc(rng.choice(RANGE_TEXTS))}</text>"
        out.append(f"<referenceRange><observationRange>{parts}</observationRange></referenceRange>")
    return "".join(out)


def status(rng):
    said = rng.choice(STATUSES)
    return "" if said is None else f'<statusCode code="{said}"/>'


def observation(rng, ids):
    flags = "".join(f"<interpretationCode{attrs(code=rng.choice(FLAGS))}/>" for _ in range(rng.choice([0, 0, 1, 1, 2])))
    code = code_element(rng, ids) if rng.random() < 0.95 else ""
    return ("<component><observation>" + code + status(rng) + effective(rng, 0.6) + value(rng, ids) + flags
            + ranges(rng, ids) + "</observation></component>")


def performer(rng):
    name = rng.choice(["<given>Casey</given><family>Fairweather</family><suffix>MD</suffix>", "Dr  Riley",
                       "<prefix>Dr.</prefix><given>A</given><given>B</given>", ""])
    return f"<performer><assignedEntity><assignedPerson><name>{name}</name></assignedPerson></assignedEntity></performer>"


def result_organizer(rng, ids):
    code = f"<code{attrs(displayName=rng.choice(PANELS), code=rng.choice(['P1', None, '']))}/>"
    return ("<organizer>" + ident(rng) + code + status(rng) + effective(rng)
            + (performer(rng) if rng.random() < 0.3 else "")
            + "".join(observation(rng, ids) for _ in range(rng.choice([0, 1, 2, 3, 5]))) + "</organizer>")


def vital_observation(rng):
    code, unit = rng.choice(VITAL_CODES)
    return (f"<observation><code{attrs(code=code or None, codeSystem=LOINC)}/>" + effective(rng, 0.6)
            + f"<value{attrs(**{'xsi:type': 'PQ'}, value=rng.choice(VITAL_VALUES), unit=unit or None)}/></observation>")


def section(rng, template, code, body, title=None):
    by = rng.choice(["template", "code", "both"])
    head = f'<templateId root="{template}"/>' if by != "code" else ""
    head += f'<code code="{code}"/>' if by != "template" else ""
    head += f"<title>{title}</title>" if title else ""
    return f"<component><section>{head}{body}</section></component>"


def narrative(rng):
    ids = [f"n{i}" for i in range(rng.choice([0, 0, 3]))]
    rows = "".join(f'<tr ID="{i}"><td>{esc(rng.choice(VALUES + RANGE_TEXTS + PANELS))}</td>\n <td>x</td></tr>'
                   for i in ids)
    return (f"<text><table><thead><tr><th>h</th></tr></thead><tbody>{rows}</tbody></table></text>" if ids else ""), ids


def unknown_section(rng):
    title = rng.choice(["Notes", "Procedures", "  Plan of\n care ", "x" * 70, None])
    code = rng.choice(['<code code="1-1" displayName="Social history"/>', ""])
    rows = "<tr><td>a</td></tr>" * rng.choice([0, 0, 2])
    text = rng.choice(["<text>words</text>", "<text/>", f"<text><table><tbody>{rows}</tbody></table></text>", ""])
    entries = "<entry/>" * rng.choice([0, 0, 1, 3])
    flavor = ' nullFlavor="NI"' if rng.random() < 0.15 else ""
    head = f"<title>{title}</title>" if title else ""
    return f"<component><section{flavor}>{code}{head}{text}{entries}</section></component>"


def header(rng):
    org = rng.choice(ORGS)
    custodian = (f"<custodian><assignedCustodian><representedCustodianOrganization><name>{esc(org)}</name>"
                 "</representedCustodianOrganization></assignedCustodian></custodian>")
    author = ("<author><assignedAuthor><representedOrganization><name>Riverbend</name></representedOrganization>"
              "</assignedAuthor></author>")
    patient = ("<recordTarget><patientRole><patient><name><given>Alex</given><family>"
               f"{rng.choice(['Example', 'Sample'])}</family></name>"
               f"<birthTime{attrs(value=rng.choice(['19800102', '1980', None]))}/></patient></patientRole></recordTarget>")
    return "".join(p for p, often in ((patient, 0.8), (author, 0.5), (custodian, 0.8)) if rng.random() < often)


def document(rng):
    body = []
    for _ in range(rng.choice([0, 1, 1, 2])):
        text, ids = narrative(rng)
        entries = "".join(f"<entry>{result_organizer(rng, ids)}</entry>" for _ in range(rng.choice([1, 1, 2, 4])))
        body.append(section(rng, RESULTS, "30954-2", text + entries, "Results"))
    for _ in range(rng.choice([0, 1, 1])):
        entries = ""
        for _ in range(rng.choice([1, 2])):
            inside = "".join(f"<component>{vital_observation(rng)}</component>" for _ in range(rng.choice([1, 3])))
            entries += f"<entry><organizer>{effective(rng)}{inside}</organizer></entry>"
        entries += "".join(f"<entry>{vital_observation(rng)}</entry>" for _ in range(rng.choice([0, 1])))
        body.append(section(rng, VITALS, "8716-3", entries, "Vital signs"))
    body += [unknown_section(rng) for _ in range(rng.choice([0, 0, 1, 2]))]
    rng.shuffle(body)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<ClinicalDocument xmlns="{HL7}" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
            f"{header(rng)}<component><structuredBody>{''.join(body)}</structuredBody></component></ClinicalDocument>\n")


# documents that are refused, or hold nothing
HAND = [
    "", "<a/>", "<ClinicalDocument/>", f'<ClinicalDocument xmlns="{HL7}"/>', f'<ClinicalDocument xmlns="{HL7}">',
    f'<!DOCTYPE ClinicalDocument><ClinicalDocument xmlns="{HL7}"/>',
    f'<?xml version="1.0" encoding="no-such"?><ClinicalDocument xmlns="{HL7}"/>',
    f'<?xml version="1.0" encoding="rot13"?><ClinicalDocument xmlns="{HL7}"/>',
    f'<?xml version="1.0" encoding="utf-32"?><ClinicalDocument xmlns="{HL7}"/>',
    f'<?xml version="1.0" encoding="utf-16"?><ClinicalDocument xmlns="{HL7}"/>',
    f'<ClinicalDocument xmlns="{HL7}"><a>&nbsp;</a></ClinicalDocument>',
    f'<ClinicalDocument xmlns="{HL7}"/><x/>', "<ClinicalDocument>" + "<" * 5,
]


# values that start with a space, or not, before a bound or a number that stays text
SPACED = [" <1,000", "<1,000", " 1,250", " < 1,000"]


def spaced(value):
    return (f'<ClinicalDocument xmlns="{HL7}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><component>'
            '<section><code code="30954-2"/><entry><organizer><component><observation><code displayName="Marker"/>'
            f'<effectiveTime value="2026"/><value xsi:type="PQ"{attrs(value=value)}/></observation></component>'
            '</organizer></entry></section></component></ClinicalDocument>')


def answer(files, edition="server"):
    """What parse gives of {name: text}, or the words it refuses them with"""
    from server import config
    from server.importers import ccda, common
    with tempfile.TemporaryDirectory() as folder:
        paths = {}
        for n, (rel, text) in enumerate(files):
            paths[rel] = os.path.join(folder, str(n))
            with open(paths[rel], "wb") as f:
                f.write(text.encode("utf-8"))
        before = config.PHONE
        config.PHONE = edition == "phone"
        try:
            with common.reading_heard() as reading, common.whose_heard() as whose:
                try:
                    got = ccda.parse(paths)
                except ValueError as e:
                    return {"refused": str(e)}
        finally:
            config.PHONE = before
    warnings = [[type(w).__name__, str(w)] for w in got["warnings"]]
    return {"data": got["data"], "warnings": warnings, "took": sorted(reading.read), "told": sorted(reading.told),
            "whose": whose}


def mixtures(seed, count):
    """Made uploads of one to three documents"""
    rng = random.Random(seed)
    for _ in range(count):
        files = [[f"{name}.xml", document(rng)] for name in "abc"[:rng.choice([1, 1, 1, 2, 3])]]
        if len(files) > 1 and rng.random() < 0.3:
            files[1][1] = files[0][1]
        if rng.random() < 0.05:
            files[-1][1] = rng.choice(HAND[5:])
        yield files, rng.choice(["server", "server", "phone"])


def lines():
    server()
    from server.importers import ccda
    out = []
    for v in TIMES:
        out.append(line("time", [v], ccda.cda_time(v)))
    heads = [d[:400] for d, _ in ((document(random.Random(n)), n) for n in range(3))]
    heads += ["<ClinicalDocument>", "<x:ClinicalDocument xmlns:x='urn:hl7-org:v3'>", "<ClinicalDocuments>",
              "< ClinicalDocument>", "<:ClinicalDocument>", "<a.b:ClinicalDocument>", "\ufeff<ClinicalDocument ",
              "<\u00e9:ClinicalDocument/>", "ClinicalDocument", "<ClinicalDocument\u00e9>", "<ClinicalDocument_>",
              "<ClinicalDocument 2.16.840.1.113883.10.20.22.1.1 urn:hl7-org:v3", "<x:y:ClinicalDocument>"]
    for head in heads:
        for encoding in ("utf-8", "utf-16"):
            out.append(line("score", [head, encoding], ccda._score(head.encode(encoding))))
    rng = random.Random(2)
    for text in HAND + [document(rng) for _ in range(40)]:
        out.append(line("org", [text], ccda.header_org(text.encode("utf-8"))))
        cut = text[:rng.randrange(len(text) + 1)]
        out.append(line("org", [cut], ccda.header_org(cut.encode("utf-8"))))
    for text in HAND:
        for files in ([["a.xml", text]], [["a.xml", text], ["b.xml", text]]):
            out.append(line("parse", [files, "server"], answer(files)))
    for files, edition in mixtures(1, 160):
        out.append(line("parse", [files, edition], answer(files, edition)))
    for value in SPACED:
        files = [["a.xml", spaced(value)]]
        out.append(line("parse", [files, "server"], answer(files)))
    return out
