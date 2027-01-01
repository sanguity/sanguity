"""epic: what 0.4.2's importers/epic_mychart gives for made-up MyChart exports, as JSON: the edition, the organisation
and tag a caller names, and the upload's files, then the answer. Hand-written rows first, each saying one thing, then
seeded mixtures, some with a value of another kind in them."""
import base64
import io
import json
import os
import random
import tempfile
import warnings as _warnings
import zipfile

from pycompat_tables._labs import line, server
from pycompat_tables import ccda as documents
from pycompat_tables import ccda_sections as lists

CRATE = "records"
UNICODE = "15.0.0"

HL7 = documents.HL7
NAMES = ["Sodium", "SODIUM", "Glucose", "Hemoglobin", "Hemoglobin (External)", "Made Up Marker", "TSH",
         "Marker (External)", "Glucose (urine)", "Potassium", "  Caf\u00e9  test ", ""]
UNITS = ["mg/dL", "mmol/L", "mEq/L", "g/dL", "g/L", "%", "", "10*3/uL", "K/uL"]
ORDERS = ["CBC w/ diff", "Basic metabolic panel", "Urinalysis, Complete", "CSF cell count", "XR Chest 2 Views", "",
          None]
TIMES = ["2026-02-14T07:45:00-06:00", "2026-02-14T07:45:00-06:00", "2026-02-14T18:00:00Z", "2026-02-14",
         "2026-02-15T09:00:00", "2026-02-18T09:00:00", "2026-03-01T01:00:00+05:00", "2026-02-30T01:00:00",
         "2026-13-01", "not a date", "", None]
NUMBERS = [1, 5, 5.0, 4.5, 140, 3.14159, 3.141592, -0.0, 0, 12345678901234567890, float("nan"), None, None, None]
LIMITS = [None, None, 3.5, 5, 5.1, 70, 99.0, 0]
RANGES = ["3.5-5.1", "<5", "<=5", ">60 mg/dL", "see note", "1,000-2,000", "3,5 - 5,1", "", None]
SHOWN = ["5", "4.5", "<5", "> 60", "\u2265 3", "Negative", "", None, "<0.5", "> OR = 60"]
ORGS = ["Willow Brook Health", "Harbor  View", "", None, "Caf\u00e9 Lab"]
WHO = ["Dr. Rowan Ellis", "Nurse A", "", None]
JUNK = [None, 0, 1, 7, -1, 1.5, True, False, "", "x", "7", [], ["x"], [1], [None], {}, {"a": 1}, {"name": "x"},
        "2026-02-14"]
LETTERS = ["<p>Dear Alex,</p><p>Your follow up visit is planned for next month at the clinic.</p>",
           "<div>March 5, 2026</div><div>Hello there, this line is long enough to be a title</div>",
           "<p>Authorization: AUTH-1 </p><p>Procedures: 70551 (Custom) - MRI of the head\nAuthorization: 9</p>",
           "<p>Your prior authorization is approved.</p><p>Procedure:   Physical therapy</p>",
           "<p>PRIOR AUTHOR\u0130ZATION</p>", "short", "", "<p>Hi_there this is a very long greeting line here</p>",
           "<p>Hi there this is a very long greeting line here</p>", "A&amp;B &#x80; &notit; <br/> trailing\r\nlines",
           "x" * 120 + " authoriz Procedures:" + "word " * 30, "<p>Authorization:</p>", "<p>Procedure:</p>"]
DOC_NAMES = ["2026-02-14_Lab_Report.pdf", "2026-02-14T10:00:00Z_Visit_Summary_2.HTML", "2026-02-14_a_1_2.txt",
             "2026-02-30_Impossible.pdf", "2026-02-14_data.json", "README.txt", "notes.json", "2026-02-14_.pdf",
             "2026-02-14__1.pdf", "2026-02-14Tx_name.pdf", "2026-02-14_name.p-f", "visit1/2026-03-01_Scan.png",
             "visit1/inner/2026-03-01_Deep.png", "2026-02-14_Caf\u00e9.pdf", "2026-02-14_two\nlines.pdf"]


def dumped(v):
    return json.dumps(v)


def hint(rng, choices, often=0.9):
    return rng.choice(choices) if rng.random() < often else None


def mutate(rng, v, often):
    """v, with a part of it now and then a value of another kind"""
    if rng.random() < often:
        return rng.choice(JUNK)
    if isinstance(v, dict):
        return {k: mutate(rng, x, often) for k, x in v.items()}
    if isinstance(v, list):
        return [mutate(rng, x, often) for x in v]
    return v


def component(rng):
    rr = {}
    if rng.random() < 0.7:
        rr = {"low": rng.choice(LIMITS), "high": rng.choice(LIMITS), "formattedReferenceRange": rng.choice(RANGES)}
    info = {"name": rng.choice(NAMES), "units": rng.choice(UNITS), "componentID": rng.choice([None, "", "C1", 55])}
    return {"componentInfo": info,
            "componentResultInfo": {"numericValue": rng.choice(NUMBERS), "value": rng.choice(SHOWN),
                                    "referenceRange": rr}}


def result(rng):
    study = {}
    for part in ("impression", "narrative", "combinedRTFNarrativeImpression"):
        if rng.random() < 0.15:
            study[part] = {"hasContent": rng.random() < 0.8,
                           "contentAsHtml": rng.choice(["<p>Clear</p>", "a < b &amp; c", "<\u017f>", "<1>", "", None]),
                           "contentAsString": rng.choice(["Clear lungs", "", None])}
    if rng.random() < 0.1:
        study["addenda"] = rng.choice([["note"], [{"a": [1, 2.5, None, True], "b": {}, "c": []}],
                                       [{"t\u00e9": "\u2028\x7f\U0001F600 \"q\" \\"}], "ab"])
    meta = {"prioritizedInstantISO": rng.choice(TIMES), "resultType": rng.choice(["LAB"] * 8 + ["IMAGING", "OTHER", 1,
                                                                                               2.0, True, "4", None]),
            "orderProviderName": rng.choice(WHO), "resultStatus": rng.choice(["Final", "", None]),
            "collectionTimestampsDisplay": rng.choice(["Feb 14, 2026", None]),
            "resultTimestampDisplay": rng.choice(["Feb 14", None]),
            "specimensDisplay": rng.choice(["Blood", "Urine", "Serum and urine", None]),
            "resultingLab": rng.choice([{"name": "Main Lab"}, {}, None]),
            "associatedDiagnoses": rng.choice([[], ["Anemia"], None])}
    return {"name": rng.choice(ORDERS), "orderMetadata": meta,
            "resultComponents": [component(rng) for _ in range(rng.choice([0, 1, 1, 2, 4]))],
            "studyResult": study,
            "providerComments": rng.choice([[], [], [{"text": "<p>Looks &amp; fine</p>"}, "  ", {"x": 1}, 5, "ok"]])}


def test_results(rng):
    keys = [f"r{i}" for i in range(rng.choice([0, 1, 2, 3, 6]))]
    groups = []
    for _ in range(rng.choice([0, 0, 1, 2])):
        groups.append({"resultList": rng.sample(keys, rng.randrange(len(keys) + 1)) if keys else [],
                       "isInpatient": rng.random() < 0.7,
                       "formattedEncounterDate": rng.choice(["Feb 14, 2026", "Feb 1, 2026", "bad", "", None, None]),
                       "contactType": rng.choice(["Office Visit", "", None])})
    details = {k: {"orderName": rng.choice(ORDERS), "results": [result(rng) for _ in range(rng.choice([1, 1, 2]))]}
               for k in keys}
    return {"groups": groups, "details": details}


def message(rng):
    author = rng.choice([{"wprKey": "u1"}, {"empKey": "u2"}, {"userKey": "x", "key": "u1"}, {"displayName": "Alex"},
                         {"key": "nobody", "displayName": "Sam"}, {}, None])
    return {"deliveryInstantISO": rng.choice(TIMES + ["20260215", "2026-02-15T08:00:00-06:00"]), "author": author,
            "body": rng.choice(["Hello", "", None]),
            "attachments": rng.choice([[], [{"name": "a.pdf"}, {}], None])}


USERS = {"u1": {"name": "Dr. Rowan Ellis"}, "u2": {"name": "Nurse B"}, "u3": {"name": ""}, "u4": {}}


def conversations(rng):
    details, listing = {}, {}
    for i in range(rng.choice([0, 1, 2, 3])):
        hid = f"h{i}"
        details[hid] = {"subject": rng.choice(["Question about my labs", "  Refill  ", "   ", "", None]),
                        "messages": [message(rng) for _ in range(rng.choice([0, 1, 2, 3, 5]))],
                        "users": rng.choice([None, {}, {"u1": {"name": "Own Doctor"}}])}
        listing[hid] = {"folders": rng.choice([[], [1], [7], [6], [6, 7], [7.0], None])}
    return {"users": USERS, "list": listing, "details": details}


def long_conversations(rng, msg):
    out = {}
    for hid in msg["details"]:
        if rng.random() < 0.4:
            out[hid] = {"messages": [message(rng) for _ in range(rng.choice([0, 2, 4]))],
                        "users": rng.choice([None, {"u2": {"name": "Long Nurse"}}])}
    return out


def letters(rng):
    return {"departments": {"d1": {"name": "Hematology"}, "d2": {"name": ""}, "d3": {"name": None}, "d4": {}},
            "letters": [{"dateISO": rng.choice(TIMES), "depId": rng.choice(["d1", "d2", "d3", "d4", "d9", None]),
                         "detail": rng.choice([{"bodyHTML": rng.choice(LETTERS)}] * 8 + [None, {}])}
                        for _ in range(rng.choice([0, 1, 2, 4]))]}


def admissions(rng):
    days = ["2026-02-10", "2026-02-14", "2026-02-14T10:00:00-06:00", "2026-02-20", "bad", "", None]
    return {"admissions": [rng.choice([{"admit": rng.choice(days[:4] * 4 + days), "discharge": rng.choice(
        days[:4] * 4 + days), "where": rng.choice(["General Hospital", "", None])}] * 9 + ["x", 5, None])
        for _ in range(rng.choice([0, 1, 2, 3]))]}


# ------------------------------------------------------------------ visit records

def merged(rng):
    """A C-CDA of one visit: the lists of ccda_sections's documents, the results and vitals of ccda's, and weights"""
    a, b = lists.document(rng), documents.document(rng)
    body = b.split("<structuredBody>", 1)[1].split("</structuredBody>", 1)[0]
    text = a.replace("</structuredBody>", body + "</structuredBody>", 1)
    if rng.random() < 0.3:
        weight = (f'<component><section><code code="x"/><entry><observation><code code="29463-7"/>'
                  f'<effectiveTime value="{rng.choice(lists.DATES)}"/><value xsi:type="PQ" '
                  f'value="{rng.choice(["70", "0.5", "600", "3"])}" unit="{rng.choice(["kg", "[lb_av]", "st"])}"/>'
                  "</observation></entry></section></component>")
        text = text.replace("</structuredBody>", weight + "</structuredBody>", 1)
    return text


def portal_med(name, start="20250110", said="", status="active", ident=None, end=None, undone=False):
    ident = name if ident is None else ident
    low = "" if start is None else f'<low value="{start}"/>'
    high = f'<high value="{end}"/>' if end else ""
    ident = f'<id root="1.2.3" extension="{ident}"/>' if ident else ""
    negated = ' negationInd="true"' if undone else ""
    text = f"<text>{said}</text>" if said else ""
    return (f'<entry><substanceAdministration{negated}>{ident}<statusCode code="{status}"/><effectiveTime>{low}{high}'
            f"</effectiveTime>{text}<consumable><manufacturedProduct><manufacturedMaterial><code displayName=\"{name}\"/>"
            "</manufacturedMaterial></manufacturedProduct></consumable></substanceAdministration></entry>")


def med_section(meds, title="Medications"):
    return f'<component><section><code code="10160-0"/><title>{title}</title>{"".join(meds)}</section></component>'


def visit(day, body="", org="Willow Brook Health", end=None, made=None):
    of = ""
    if day is not None:
        high = f'<high value="{end}"/>' if end else ""
        low = f'<low value="{day}"/>' if day else ""
        of = (f'<componentOf><encompassingEncounter><id root="1.9" extension="{day}{org}"/><effectiveTime>{low}{high}'
              "</effectiveTime></encompassingEncounter></componentOf>")
    custodian = (f"<custodian><assignedCustodian><representedCustodianOrganization><name>{org}</name>"
                 "</representedCustodianOrganization></assignedCustodian></custodian>") if org else ""
    made = made or (day or "20260101")
    return (f'<ClinicalDocument xmlns="{HL7}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<effectiveTime value="{made}"/>{custodian}{of}<component><structuredBody>{body}</structuredBody>'
            "</component></ClinicalDocument>")


def recurring(rng):
    """A few medicines, problems and relatives seen again over several visits, changed as a portal changes them"""
    out = []
    for _ in range(rng.choice([2, 3, 4])):
        meds = []
        for name in rng.sample(["Warfarin", "Aspirin", "Apixaban", "Insulin", "Metformin"], rng.choice([0, 1, 2, 3])):
            meds.append(portal_med(name, start=rng.choice(["20250110", "20260301", "20260315", None]),
                                   said=rng.choice(["", "1 daily", "2 daily"]),
                                   status=rng.choice(["active", "active", "completed", "nullified", "held"]),
                                   ident=rng.choice([None, name, ""]),
                                   end=rng.choice([None, None, "00010101", "20260310", "20270101"]),
                                   undone=rng.random() < 0.06))
        body = med_section(meds, rng.choice(["Medications"] * 6 + ["Medications Given", "Administered Medications"]))
        if rng.random() < 0.1:
            body = med_section(['<text><table><tbody><tr><td>Aspirin</td></tr></tbody></table></text>'])
        problems = "".join(
            f'<entry><act><id root="2.2" extension="{rng.choice(["p1", "p2"])}"/><statusCode code='
            f'"{rng.choice(["active", "completed", "nullified"])}"/><entryRelationship><observation>'
            f'<effectiveTime value="{rng.choice(["2025", "20250301"])}"/><value displayName='
            f'"{rng.choice(["Asthma", "Gout"])}"/></observation></entryRelationship></act></entry>'
            for _ in range(rng.choice([0, 1, 2])))
        body += f'<component><section><code code="11450-4"/>{problems}</section></component>'
        day = rng.choice(["20260101", "20260314", "202603140900-0500", "202603141000+0200", "20260614", "20260301",
                          "", None])
        end = rng.choice([None, None, "20260308", "20260620", "20300101"]) if day else None
        made = rng.choice([None, "20260614", "20260101", "bad"])
        out.append(visit(day, body, org=rng.choice(["Willow Brook Health"] * 5 + ["Harbor Clinic", ""]), end=end,
                         made=made))
    return out


def zipped(members, damaged=(), locked=(), misnamed=()):
    """A zip of (name, text) members, stored, so that it is the same bytes everywhere. A member named in damaged says it
    is deflated, and isn't; one in locked, that it has a password; one in misnamed has, before the file itself, a name
    that says it is UTF-8 and isn't."""
    out = io.BytesIO()
    with _warnings.catch_warnings():
        _warnings.simplefilter("ignore")   # (a name given twice)
        with zipfile.ZipFile(out, "w") as z:
            for name, text in members:
                info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o644 << 16
                z.writestr(info, text if isinstance(text, bytes) else text.encode("utf-8"))
    raw = bytearray(out.getvalue())
    with zipfile.ZipFile(io.BytesIO(bytes(raw))) as z:
        for info in z.infolist():
            if info.filename in damaged:
                at = raw.index(b"PK\x01\x02")
                while not raw[at + 46:].startswith(info.filename.encode()):
                    at = raw.index(b"PK\x01\x02", at + 4)
                raw[at + 10] = raw[info.header_offset + 8] = 8
                start = info.header_offset + 30 + len(info.filename.encode())
                raw[start:start + 4] = b"\x07\xff\xff\xff"
            if info.filename in locked:
                at = raw.index(b"PK\x01\x02")
                while not raw[at + 46:].startswith(info.filename.encode()):
                    at = raw.index(b"PK\x01\x02", at + 4)
                raw[at + 8] |= 1
                raw[info.header_offset + 6] |= 1
            if info.filename in misnamed:
                raw[info.header_offset + 7] |= 8
                raw[info.header_offset + 30] = 0xFF
    return bytes(raw)


def records(rng):
    """The files under visit-records/"""
    way = rng.random()
    if way < 0.35:
        return {}
    docs = recurring(rng) if way < 0.65 else [merged(rng) for _ in range(rng.choice([1, 1, 2, 3]))]
    out, members = {}, []
    for i, text in enumerate(docs):
        if rng.random() < 0.6:
            members.append((rng.choice(["a/", "", "Z/", "\u00e9/"]) + f"doc{rng.randrange(20)}-{i}.XML", text))
        else:
            out[f"visit{i}.xml"] = text
    if rng.random() < 0.2:
        members.append((rng.choice(["METADATA.XML", "style.xsl", "folder.xml/", "bad.xml"]),
                        rng.choice(["<a/>", "<ClinicalDocument", "<ClinicalDocument/>", ""])))
    if members:
        out[f"{rng.choice(['all', 'z'])}.zip"] = zipped(members)
    if rng.random() < 0.05:
        out["broken.zip"] = rng.choice([b"", b"PK\x03\x04", zipped([("a.xml", "<a/>")])[:-5]])
    return out


def export(rng, often):
    files = {}
    if rng.random() < 0.8:
        files["test-results/x_test_results_raw.json"] = dumped(mutate(rng, test_results(rng), often))
    if rng.random() < 0.6:
        msg = conversations(rng)
        files["messages/x_messages.json"] = dumped(mutate(rng, msg, often))
        if rng.random() < 0.5:
            files["messages/x_messages_long_conversations_full.json"] = dumped(
                mutate(rng, long_conversations(rng, msg), often))
    if rng.random() < 0.6:
        files["letters/x_letters.json"] = dumped(mutate(rng, letters(rng), often))
    if rng.random() < 0.3:
        files["admissions.json"] = dumped(mutate(rng, admissions(rng), often))
    for name in rng.sample(DOC_NAMES, rng.choice([0, 0, 1, 3])):
        files["documents/" + name] = "made up"
    for name, body in records(rng).items():
        files["visit-records/" + name] = body
    if rng.random() < 0.05:
        files["letters/y_letters.json"] = "{}"
    if rng.random() < 0.03:
        files[rng.choice(["test-results/x_test_results_raw.json", "letters/x_letters.json"])] = rng.choice(
            ["{", "[]", "[" * 101, '{"a": NaN, "a": 1e999}', "\ufeff{}", '{"details": ' + "9" * 400 + "}"])
    return files


def mixtures(seed, count):
    rng = random.Random(seed)
    for _ in range(count):
        often = rng.choice([0, 0, 0, 0.003, 0.02])
        roots = rng.choice([[""], [""], ["portal/"], ["a/", "b/c/"], ["", "other/"]])
        files = {}
        for root in roots:
            files.update({root + rel: body for rel, body in export(rng, often).items()})
        edition = rng.choice(["server", "server", "phone"])
        org = rng.choice(ORGS) if rng.random() < 0.1 else None
        tag = rng.choice(["WB", ""]) if rng.random() < 0.1 else None
        yield edition, org, tag, files


# ------------------------------------------------------------------ hand-written

def results_of(*components, **meta):
    meta = {"prioritizedInstantISO": "2026-02-14T07:45:00-06:00", "resultType": "LAB", **meta}
    parts = [{"componentInfo": {"name": n, "units": u}, "componentResultInfo": {"numericValue": v, "value": str(v)}}
             for n, u, v in components]
    return {"name": "Panel", "orderMetadata": meta, "resultComponents": parts}


def hand():
    """(files) that say one thing each"""
    results = "test-results/x_test_results_raw.json"
    one = lambda *r: dumped({"details": {f"k{i}": {"orderName": "CBC", "results": [x]} for i, x in enumerate(r)}})   # noqa: E731,E501
    yield {results: one(results_of(("Sodium", "mEq/L", 140)), results_of(("Sodium (External)", "mmol/L", 140)))}
    yield {results: one(results_of(("Hemoglobin", "g/dL", 13.5)), results_of(("Hemoglobin", "g/L", 135)))}
    yield {results: one(results_of(("Marker (External)", "", 1)), results_of(("Marker", "", 1.00001)),
                        results_of(("Marker", "", 1), prioritizedInstantISO="2026-02-14T09:00:00-06:00"))}
    yield {"a/" + results: one(results_of(("Marker", "a", 1))), "b/" + results: one(results_of(("Marker", "b", 1)))}
    yield {results: one(results_of(("Glucose", "mg/dL", 5), specimensDisplay="Urine"),
                        results_of(("Glucose", "mg/dL", 90)))}
    yield {results: "{}"}
    yield {results: dumped({"details": {}})}
    yield {results: dumped({"details": []})}
    yield {results: dumped({"details": {}, "groups": {"a": 1}})}
    yield {"messages/x_messages.json": "{"}
    yield {"letters/x_letters.json": "[1]", "documents/2026-02-30_a.pdf": "x"}
    yield {"notes.txt": "x"}
    yield {"messages/x_messages.json": dumped({}), "documents/2026-02-30_a.pdf": "x", "documents/x.txt": "x"}
    yield {results: dumped({}), "messages/y_messages.json": dumped({}), "messages/x_messages.json": dumped({}),
           "test-results/" + "y" * 90 + "\u201c_test_results_raw.json": dumped({}),
           "documents/2026-02-14_a.pdf": "x"}
    member = visit("20260314", med_section([portal_med("Aspirin")]))
    later = visit("20260614", med_section([portal_med("Metformin")]))
    empty = dumped({"letters": []})
    letters_rel, records_rel = "letters/x_letters.json", "visit-records/"
    for members in ([("b.xml", later), ("a.xml", member)], [("a.xml", member), ("a.xml", later)]):
        yield {letters_rel: empty, records_rel + "v.zip": zipped(members)}
    for damaged in (("a.xml",), ()):
        yield {letters_rel: empty, records_rel + "v.zip": zipped([("a.xml", member), ("b.xml", later)], damaged),
               records_rel + "w.xml": later}
    yield {letters_rel: empty, records_rel + "a.zip": b"not a zip", records_rel + "b.xml": member,
           records_rel + "c.xml": "<ClinicalDocument"}
    yield {letters_rel: empty, records_rel + "a.zip": zipped([("a.xml", b"<" * 5), ("b.xml", "x")])}
    large = visit("20260314") + " " * (16 * 1024 ** 2)
    yield {"@large": True, letters_rel: empty, records_rel + "big.xml": large}
    # a visit's time is compared in UTC; its day is the one written
    for a, b in (("202603140900-0500", "202603141300+0000"), ("202603142300-0500", "20260315"),
                 ("99991231235900-0500", "20260101"), ("20260314", "202603140000+1400")):
        yield {letters_rel: empty, records_rel + "a.xml": visit(a, med_section([portal_med("Warfarin")])),
               records_rel + "b.xml": visit(b, med_section([portal_med("Aspirin")]))}
    long_names = [portal_med(f"{k} " + "N" * 500, said="s" * 500, ident=f"n{k}") for k in range(30)]
    yield {letters_rel: empty, records_rel + "a.xml": visit("20260314", med_section(long_names)),
           records_rel + "b.xml": visit("20260614", med_section([portal_med("Aspirin")]))}
    stays = {"admissions": [{"admit": "2026-02-10", "discharge": "2026-02-12", "where": "General"}] * 2
             + [{"admit": "2026-02-10", "discharge": "2026-02-12"}, {"admit": "2026-02-11", "discharge": "2026-02-11",
                                                                      "where": None}]}
    yield {letters_rel: empty, "admissions.json": dumped(stays)}
    inpatient = [results_of(("Marker", "", i), prioritizedInstantISO=t) for i, t in enumerate(
        ["2026-02-01T10:00:00", "2026-02-03T09:00:00", "2026-02-07T09:00:00", "2026-02-07"])]
    grouped = {"groups": [{"resultList": ["k0", "k1", "k2", "k3"], "isInpatient": 1}],
               "details": {f"k{i}": {"results": [r]} for i, r in enumerate(inpatient)}}
    yield {results: dumped(grouped)}
    # a letter's title: its first line of over 25 characters that isn't a greeting or a date, cut at 90
    long_month = "<p>Quintilemberuaryes 14, 2026</p>"
    yield {letters_rel: dumped({"letters": [
        {"dateISO": "2026-02-14", "detail": {"bodyHTML": long_month + "\n<p>" + "made up " * 20 + "</p>"}},
        {"dateISO": "2026-02-15", "detail": {"bodyHTML": "<p>" + "w" * 70 + " " + "v" * 40 + "</p>"}}]})}
    # a name a note quotes is cut at 60 characters, a file's at 80
    yield {letters_rel: dumped({"letters": [{"dateISO": "", "detail": {"bodyHTML": "<p>" + "n" * 61 + "</p>"}}]}),
           results: one(results_of(("Marker", "", 1), prioritizedInstantISO=None))}
    yield {letters_rel: empty, "letters/" + "z" * 72 + "_letters.json": empty}
    # "no known allergies" is one statement, however each visit dates it
    allergy = ('<component><section><code code="48765-2"/><entry><act><statusCode code="active"/><entryRelationship>'
               '<observation negationInd="true"><effectiveTime><low value="{}"/></effectiveTime>'
               "</observation></entryRelationship></act></entry></section></component>")
    yield {letters_rel: empty, records_rel + "a.xml": visit("20260314", allergy.format("20200101")),
           records_rel + "b.xml": visit("20260614", allergy.format("20210101"))}
    # one source's same value at two times of a day is two results
    yield {results: one(results_of(("Marker", "", 1)),
                        results_of(("Marker", "", 1), prioritizedInstantISO="2026-02-14T09:00:00-06:00"))}
    # a copy from elsewhere goes, whatever its time that day
    yield {results: one(results_of(("Marker (External)", "", 1)),
                        results_of(("Marker", "", 1), prioritizedInstantISO="2026-02-14T09:00:00-06:00"))}
    # a spreadsheet among an export's files holds records, so it isn't passed over
    yield {letters_rel: empty, "documents/2026-02-14_list.csv": "a,b", "documents/other.tsv": "a",
           "documents/README.txt": "made up"}
    yield {letters_rel: empty, records_rel + "v.zip": zipped([("a.xml", member), ("b.xml", later)], locked=("a.xml",))}
    yield {letters_rel: "\ufeff \r\n\t{}"}
    yield {"a//" + letters_rel: empty, "/b/" + letters_rel: empty}
    yield from ruled(results, one, member, later, empty, letters_rel, records_rel)


def allergy_of(day, said="", none=False, substance=""):
    """An allergy section of one entry: of a substance, of none known, or (none and a substance) of not that one"""
    negated = ' negationInd="true"' if none else ""
    text = f'<entryRelationship><act><code code="48767-8"/><text>{said}</text></act></entryRelationship>' if said else ""
    agent = (f'<participant><participantRole><playingEntity><code code="1" displayName="{substance}"/></playingEntity>'
             "</participantRole></participant>") if substance else ""
    return ('<component><section><code code="48765-2"/><entry><act><statusCode code="active"/><entryRelationship>'
            f'<observation{negated}><effectiveTime><low value="{day}"/></effectiveTime>{agent}{text}</observation>'
            "</entryRelationship></act></entry></section></component>")


def measured(code, when, value, unit):
    return (f'<component><section><code code="8716-3"/><entry><organizer><component><observation><code code="{code}"/>'
            f'<effectiveTime value="{when}"/><value xsi:type="PQ" value="{value}" unit="{unit}"/></observation>'
            "</component></organizer></entry></section></component>")


def ruled(results, one, member, later, empty, letters_rel, records_rel):
    """(files) that one rule each decides"""
    # a member whose own name is at fault is left out, and the zip's others are read
    yield {letters_rel: empty, records_rel + "v.zip": zipped([("a.xml", member), ("b.xml", later)], misnamed=("a.xml",))}
    messages_rel = "messages/x_messages.json"
    long_rel = "messages/x_messages_long_conversations_full.json"
    for written in ("2026-02-14T07:00:00", ""):
        full = {"h0": {"messages": [{"deliveryInstantISO": written}], "users": {"u1": {"name": "Long Nurse"}}}}
        yield {messages_rel: dumped({"details": {"h0": "x"}}), long_rel: dumped(full), letters_rel: empty}
    yield {messages_rel: "[NaN]", letters_rel: empty}
    # an allergy that isn't one to a substance takes it from an older list, whatever its date
    yield {letters_rel: empty,
           records_rel + "a.xml": visit("20260314", allergy_of("20200101", substance="Penicillin")),
           records_rel + "b.xml": visit("20260614", allergy_of("20260614", none=True, substance="Penicillin"))}
    # none known with more said of it isn't the same statement
    yield {letters_rel: empty, records_rel + "a.xml": visit("20260314", allergy_of("20200101", none=True)),
           records_rel + "b.xml": visit("20260614", allergy_of("20200101", "Unsure about latex", none=True))}
    # a summary of no visit says nothing of what is taken now
    yield {letters_rel: empty, records_rel + "a.xml": visit("20260314", med_section([portal_med("Warfarin")])),
           records_rel + "b.xml": visit(None, med_section([portal_med("Aspirin")]), made="20260614")}
    # of two visits as new as each other the first says when the newest list began
    old = visit("20260401", med_section([portal_med("Warfarin")]))
    stay = visit("20260301", med_section([portal_med("Aspirin")]), end="20260614", made="20260614")
    day = visit("20260614", med_section([portal_med("Metformin")]))
    for first, second in ((stay, day), (day, stay)):
        yield {letters_rel: empty, records_rel + "a.xml": first, records_rel + "b.xml": second,
               records_rel + "c.xml": old}
    # the first weight of a minute
    weights = measured("29463-7", "202603140900", 70, "kg") + measured("29463-7", "202603140900", 80, "kg")
    yield {letters_rel: empty, records_rel + "a.xml": visit("20260314", weights)}
    # a medicine left off the newest list is named in at most 150 characters
    long_said = [portal_med(c * 70, said="s" * n, ident=c) for c, n in (("A", 78), ("B", 79))]
    yield {letters_rel: empty, records_rel + "a.xml": visit("20260314", med_section(long_said)),
           records_rel + "b.xml": visit("20260614", med_section([portal_med("Aspirin")]))}
    # vital signs are one a minute, not one a day
    pulses = {}
    for root, org, when in (("a/", "Willow Brook Health", "202603140900"), ("b/", "Harbor Clinic", "202603141000")):
        pulses[root + letters_rel] = empty
        pulses[root + records_rel + "a.xml"] = visit("20260314", measured("8867-4", when, 70, "/min"), org=org)
    yield pulses
    # the values of a day are told apart to four decimals
    yield {results: one(results_of(("Marker (External)", "", 1.0001)), results_of(("Marker", "", 1)),
                        results_of(("Marker (External)", "", 2.00004)), results_of(("Marker", "", 2)))}
    # one's own result is kept, not the copy from elsewhere, whatever the source is called
    yield {"@tag": "Willow Brook", results: one(results_of(("Marker (External)", "", 1)),
                                                results_of(("Marker", "", 1)))}
    # at most three of a conversation's people are named, each by the first key that finds one
    said = [{"deliveryInstantISO": f"2026-02-1{i}", "author": {"displayName": name}}
            for i, name in enumerate(["Dara", "Cole", "Bea", "Abel"])]
    yield {messages_rel: dumped({"details": {"h0": {"messages": said}}}), letters_rel: empty}
    keyed = {"users": USERS, "details": {"h0": {"messages": [
        {"deliveryInstantISO": "2026-02-14", "author": {"empKey": "u2", "wprKey": "u1", "key": "u3"}}]}}}
    yield {messages_rel: dumped(keyed), letters_rel: empty}
    body = "<p>Your prior authorization is approved.</p><p>Procedure: 70551(Custom) - MRI of the head</p>"
    yield {letters_rel: dumped({"letters": [{"dateISO": "2026-02-14", "detail": {"bodyHTML": body}}]})}
    yield {messages_rel: "x", letters_rel: "{}"}


# ------------------------------------------------------------------ the answers

def answer(edition, org, tag, files):
    """What 0.4.2 gives of {name: text or bytes}: the words it refuses them with, that it fails otherwise, or that what
    it reads holds a value of a kind the records don't take"""
    from server import config, kinds
    from server.importers import common, epic_mychart
    with tempfile.TemporaryDirectory() as folder:
        paths = {}
        for n, (rel, body) in enumerate(files.items()):
            paths[rel] = os.path.join(folder, str(n))
            with open(paths[rel], "wb") as f:
                f.write(body if isinstance(body, bytes) else body.encode("utf-8"))
        before = config.PHONE
        config.PHONE = edition == "phone"
        try:
            said = {"detect": epic_mychart.detect(paths), "reads": sorted(epic_mychart.reads(paths)),
                    "exports": {root: sorted(of) for root, of in epic_mychart.exports(paths).items()}}
            with common.reading_heard() as reading, common.whose_heard() as whose:
                try:
                    got = epic_mychart.parse(paths, org=org, tag=tag)
                except ValueError as e:
                    return {**said, "refused": str(e)}
                except Exception:   # it fails without words of its own
                    return {**said, "failed": True}
            unfit = [s for s in kinds.wrong(got["data"]) if "date" not in s.rsplit(" must be ", 1)[-1]]
            if unfit:   # (a time of another form is refused later, whoever read it)
                return {**said, "refused": "unfit: " + unfit[0]}
        finally:
            config.PHONE = before
    warned = [[type(w).__name__, str(w)] for w in got["warnings"]]
    return {**said, "data": got["data"], "warnings": warned, "took": sorted(reading.read),
            "told": sorted(reading.told), "passed_over": sorted(reading.own), "whose": whose}


def row(name, edition, org, tag, files):
    """A row of the table. A file over 1 MiB is written as its start and how many spaces follow."""
    org, tag = files.get("@org", org), files.get("@tag", tag)
    files = {rel: body for rel, body in files.items() if not rel.startswith("@")}
    written = []
    for rel, body in files.items():
        if isinstance(body, bytes):
            written.append([rel, {"b64": base64.b64encode(body).decode("ascii")}])
        elif len(body) > 1 << 20:
            start = body.rstrip(" ")
            written.append([rel, {"start": start, "spaces": len(body) - len(start)}])
        else:
            written.append([rel, body])
    return line(name, [edition, org, tag, written], answer(edition, org, tag, files))


def lines():
    server()
    out = []
    for files in hand():
        for edition in ("server", "phone"):
            if edition == "phone" and "@large" in files:
                continue
            out.append(row("hand", edition, None, None, files))
    for edition, org, tag, files in mixtures(1, 170):
        out.append(row("made", edition, org, tag, files))
    return out
