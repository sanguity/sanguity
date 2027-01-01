"""fhir_clinical: uploads of the FHIR resources that give conditions, allergies, medicines, visits, procedures,
imaging studies, vaccines, family history and messages, then what 0.4.2's importers/fhir makes of each. "parse" rows
are made-up uploads, "recorded" rows the repository's recorded FHIR cases without their claims. Fixed rows first,
seeded mixtures after."""
import glob
import json
import os
import random

from pycompat_tables._labs import ROOT, line, server
from pycompat_tables.fhir_ground import written
from pycompat_tables.fhir_labs import CASES, mutated, parsed

CRATE = "records"
UNICODE = "15.0.0"

LOINC = "http://loinc.org"
SNOMED = "http://snomed.info/sct"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
CVX = "http://hl7.org/fhir/sid/cvx"
ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"
ICD10 = "urn:oid:2.16.840.1.113883.6.3"
ROLE = "http://terminology.hl7.org/CodeSystem/v3-RoleCode"
KIND = "https://github.com/sanguity/sanguity/blob/main/docs/fhir-export.md#record-kinds"


def coding(system, code, display=None):
    return {"system": system, "code": code, **({"display": display} if display else {})}


def concept(*codings, text=None):
    return {**({"coding": list(codings)} if codings else {}), **({"text": text} if text is not None else {})}


def ref(kind, i, **more):
    return {"reference": f"{kind}/{i}", **more}


def n(text):
    """A number as the file writes it"""
    return "\u00a7" + text


DAYS = ["2026-03-02", "2026-03-02", "2026-03-05", "2025-11-30", "2026-04-01"]
TIMES = ["", "", "T08:30:00Z", "T09:00:00-05:00", "T23:10"]
ODD_DAYS = ["2026-02-30", "2026-13-01", "2026", "2026-03", "", "March", "2026-03-02T25:00", "2026-03-02x", "  ",
            "2026-03-02T10:00:00Z "]
NAMES = ["Made Up Asthma", "Made Up Syndrome", "Penicillin", "Peanut", "Made Up Medicine", "caf\u00e9 fever"]
NONE_KNOWN = ["No known allergies", "NKDA", "No Known Drug Allergies", "No known food allergies", "None",
              "Not allergic to anything", "No known allergy to penicillin"]
NOTES = ["Said by the patient.", "Rash as a child.", "Reacted to amoxicillin in 2019.", "No known allergies", "  ",
         "Patient denies", "Hives", "Was told to avoid latex"]


def day(rng):
    if rng.randrange(12) == 0:
        return rng.choice(ODD_DAYS)
    return rng.choice(DAYS) + rng.choice(TIMES)


def maybe(rng, made, key, value, one_in=2):
    if rng.randrange(one_in) == 0:
        made[key] = value


def code(rng, names=NAMES):
    name = rng.choice(names)
    return rng.choice([
        {"text": name}, {"text": name}, concept(coding(SNOMED, "195967001", name)),
        concept(coding(ICD10CM, "J45.909", name), coding(SNOMED, "195967001")),
        concept(coding(SNOMED + "/", "91936005"), coding(ICD10, "J45"), text=name),
        concept(coding(RXNORM, "7980", name)), concept(coding("urn:local", "L1", name)),
        concept(coding(RXNORM, "7980")), concept(coding(SNOMED, "716186003")), {"coding": []}, {}, name,
        concept(coding(ICD10CM, " "), coding(ICD10CM, n("5"))), [{"text": ""}, {"text": name}],
    ])


def status(rng, words):
    word = rng.choice(words)
    return rng.choice([word, concept(coding("urn:made-up", word)), {"text": word}, {"coding": [{"display": word}]}])


def who(rng):
    return rng.choice([ref("Organization", rng.randrange(3)), ref("Practitioner", rng.randrange(3)),
                       {"display": "Dr. Made Up"}, ref("Organization", "none", display="Elsewhere Lab"),
                       ref("Practitioner", "none", display="Dr. Elsewhere"),
                       {"actor": ref("Practitioner", rng.randrange(3))}, {"actor": ref("Organization", rng.randrange(3))},
                       {"agent": ref("Organization", rng.randrange(3))}, ref("Patient", 0), {"reference": "#p"},
                       {"actor": {"display": "Nurse Made Up"}}, {"display": "Display Only Clinic"}])


def patient_of(rng, made):
    maybe(rng, made, rng.choice(["subject", "patient"]), rng.choice([ref("Patient", 0), ref("Patient", 1),
          {"display": "Robin Example"}, {"reference": "Patient/none", "display": "Sam Sample"}]))


def people(rng):
    out = [{"resourceType": "Organization", "id": f"{i}", "name": ["Maple Grove Clinic", "Harbor  Pharmacy", "Caf\u00e9"][i]}
           for i in range(rng.randrange(4))]
    out += [{"resourceType": "Practitioner", "id": f"{i}", "name": [{"family": "Example", "given": ["Ada", "B"][:i + 1]}]}
            for i in range(rng.randrange(3))]
    for i in range(rng.choice([0, 1, 1, 2])):
        out.append({"resourceType": "Patient", "id": f"{i}", "name": [{"family": "Example", "given": ["Robin"]}]})
    for i in range(rng.randrange(3)):
        out.append({"resourceType": "Location", "id": f"{i}", "name": ["North Wing", "Room 4", ""][i]})
    for i in range(rng.randrange(3)):
        out.append({"resourceType": "Medication", "id": f"{i}",
                    "code": concept(coding(RXNORM, str(100 + i), f"Made Up Tablet {i}"))})
    return out


def condition(rng, i):
    made = {"resourceType": "Condition", "id": f"c{i}", "code": code(rng)}
    maybe(rng, made, "verificationStatus", status(rng, ["confirmed", "refuted", "entered-in-error", "Refuted",
                                                        "provisional", "unconfirmed"]), 3)
    maybe(rng, made, "clinicalStatus", status(rng, ["active", "resolved", "inactive", "remission", ""]))
    maybe(rng, made, "onsetDateTime", day(rng))
    maybe(rng, made, "onsetPeriod", {"start": day(rng)}, 4)
    maybe(rng, made, rng.choice(["recordedDate", "dateRecorded", "assertedDate"]), day(rng), 3)
    maybe(rng, made, "abatementDateTime", day(rng), 4)
    maybe(rng, made, "category", rng.choice([[concept(coding("urn:c", "health-concern"))], concept(coding("urn:c", "x")),
                                              [concept(coding("urn:c", "problem-list-item")),
                                               concept(coding("urn:c", "health-concern"))], []]), 3)
    maybe(rng, made, rng.choice(["asserter", "recorder"]), who(rng))
    patient_of(rng, made)
    return made


def reaction(rng):
    made = {}
    maybe(rng, made, "severity", rng.choice(["mild", "moderate", "severe", "Severe", "unknown", ""]))
    if rng.randrange(3):
        made["manifestation"] = rng.choice([
            [{"text": "Hives"}], [concept(coding(SNOMED, "247472004", "Wheezing")), {"text": "Hives"}],
            [{"text": " Hives "}, {"text": "Hives"}, {}], [{"concept": {"text": "Nausea"}}], {"text": "Hives"}, "Rash",
            [concept(coding(SNOMED, "39579001"))]])
    maybe(rng, made, "substance", {"text": rng.choice(NAMES)}, 5)
    maybe(rng, made, "description", rng.choice(NOTES), 5)
    maybe(rng, made, "note", [{"text": rng.choice(NOTES)}], 5)
    return made


def allergy(rng, i):
    made = {"resourceType": "AllergyIntolerance", "id": f"a{i}"}
    none = rng.randrange(3) == 0
    of = code(rng, NONE_KNOWN if none else NAMES) if rng.randrange(8) else concept(coding(SNOMED, "716186003"))
    made[rng.choice(["code", "code", "code", "substance"])] = of
    maybe(rng, made, "verificationStatus", status(rng, ["confirmed", "refuted", "entered-in-error", "unconfirmed"]), 3)
    maybe(rng, made, "status", rng.choice(["active", "inactive", "refuted", "entered-in-error", "resolved", "confirmed"]), 4)
    maybe(rng, made, "clinicalStatus", status(rng, ["active", "inactive", "resolved", ""]))
    maybe(rng, made, "criticality", rng.choice(["low", "high", "unable-to-assess", "CRITH", "CRITL", "CRITU", n("5")]), 2)
    if rng.randrange(2):
        made["reaction"] = [reaction(rng) for _ in range(rng.choice([1, 2, 3]))]
    maybe(rng, made, rng.choice(["onsetDateTime", "onset", "recordedDate", "assertedDate"]), day(rng))
    maybe(rng, made, "note", rng.choice([[{"text": rng.choice(NOTES)}], rng.choice(NOTES),
                                          [{"text": rng.choice(NOTES)}, rng.choice(NOTES)]]), 3)
    maybe(rng, made, "comment", rng.choice(NOTES), 6)
    maybe(rng, made, "onsetString", rng.choice(NOTES), 6)
    maybe(rng, made, rng.choice(["asserter", "recorder"]), who(rng))
    patient_of(rng, made)
    return made


def vaccine(rng, i):
    made = {"resourceType": "Immunization", "vaccineCode": rng.choice([
        concept(coding(CVX, "208")), concept(coding(CVX, "999")), concept(coding(CVX, n("208"))),
        concept(coding("urn:oid:2.16.840.1.113883.12.292", "115")), concept(coding("urn:x", "9"), coding(CVX, "140", "Flu shot")),
        {"text": "Made Up Vaccine"}, concept(coding("urn:x", "9")), {}, concept(coding(CVX, "03"), text="")])}
    if rng.randrange(4):
        made["id"] = f"v{rng.randrange(3)}"
    maybe(rng, made, "status", rng.choice(["completed", "completed", "not-done", "entered-in-error"]))
    maybe(rng, made, "wasNotGiven", rng.choice([True, False]), 8)
    if rng.randrange(8):
        made[rng.choice(["occurrenceDateTime", "date"])] = day(rng)
    maybe(rng, made, rng.choice(["protocolApplied", "vaccinationProtocol"]), rng.choice([
        [{"doseNumberPositiveInt": n("2"), "seriesDosesPositiveInt": n("3")}], [{"doseSequence": n("1")}],
        [None, {"doseNumberString": "booster", "seriesDosesString": "2"}], [{"seriesDoses": n("3")}], []]), 3)
    maybe(rng, made, "doseQuantity", rng.choice([{"value": n("0.50"), "unit": "mL"}, {"value": "0,5", "code": "mL"},
                                                  {"value": n("1")}, {"unit": "mL"}, {"value": "x", "unit": "mL"}]), 3)
    maybe(rng, made, "route", {"text": "Intramuscular"}, 4)
    maybe(rng, made, "site", concept(coding(SNOMED, "368208006", "Left arm")), 4)
    maybe(rng, made, "lotNumber", rng.choice(["AB 12 ", n("5")]), 4)
    maybe(rng, made, "manufacturer", rng.choice([{"display": "Made Up Labs"}, ref("Organization", 1)]), 4)
    if rng.randrange(2):
        made["performer"] = rng.choice([[{"actor": who(rng)}], [who(rng), who(rng)], who(rng)])
    maybe(rng, made, "location", rng.choice([ref("Location", 0), {"display": "Corner Pharmacy"}]), 4)
    maybe(rng, made, "reasonCode", [{"text": "Travel"}, {}, {"text": "Work"}], 6)
    maybe(rng, made, "explanation", {"reason": [{"text": "Season"}]}, 8)
    maybe(rng, made, "note", [{"text": "Arm sore."}, {"text": ""}, {"text": "Again"}], 5)
    patient_of(rng, made)
    return made


def procedure(rng, i):
    made = {"resourceType": "Procedure", "id": f"p{i}"}
    maybe(rng, made, "code", code(rng, ["Made Up Scope", "Biopsy"]), 1)
    maybe(rng, made, "status", rng.choice(["completed", "not-done", "entered-in-error"]))
    maybe(rng, made, "notPerformed", True, 10)
    if rng.randrange(3):
        made["performedDateTime"] = day(rng)
    maybe(rng, made, "performedPeriod", {"start": day(rng), "end": day(rng)})
    if rng.randrange(2):
        made["performer"] = rng.choice([[{"actor": who(rng)}], [who(rng)], {"display": "Dr. Old Form"},
                                        [None, {}, {"actor": {"display": "Dr. Second"}}]])
    maybe(rng, made, "location", ref("Location", 0), 4)
    maybe(rng, made, rng.choice(["reasonCode", "reason"]), rng.choice([[{"text": "Screening"}, {}], {"text": "Screening"}]), 3)
    maybe(rng, made, "bodySite", rng.choice([{"text": "Colon"}, [{"text": "Skin"}]]), 4)
    maybe(rng, made, "outcome", {"text": "Normal"}, 4)
    maybe(rng, made, rng.choice(["note", "notes"]), [{"text": "Went well."}, {"text": "Home."}], 4)
    patient_of(rng, made)
    return made


def dose(rng):
    made = {}
    maybe(rng, made, "sequence", rng.choice([n("1"), n("2"), n("3"), "2"]))
    maybe(rng, made, "text", rng.choice(["Take one daily", "  ", "Take two"]), 3)
    quantity = rng.choice([{"value": n("2.5"), "unit": "mg"}, {"value": n("10"), "code": "mg"}, {"value": n("1")},
                           {"value": "5", "unit": "mL", "comparator": "<"}, {"value": n("1"), "unit": " "}])
    maybe(rng, made, "doseQuantity", quantity, 3)
    maybe(rng, made, "doseRange", rng.choice([{"low": quantity, "high": quantity}, {"low": quantity}, "x"]), 8)
    maybe(rng, made, "doseAndRate", rng.choice([[{"doseQuantity": quantity}], [{"doseRange": {"low": quantity, "high": quantity}}],
                                                 [{"rateQuantity": quantity}], [{"type": {}, "doseQuantity": quantity}],
                                                 [{}, {}], {"doseQuantity": quantity}]), 5)
    maybe(rng, made, "route", rng.choice([{"text": "by mouth"}, {}, {"text": n("5")}, "x"]), 3)
    if rng.randrange(2):
        repeat = {}
        maybe(rng, repeat, "frequency", rng.choice([n("1"), n("2"), n("3"), n("0"), None, n("1.5")]))
        maybe(rng, repeat, "period", rng.choice([n("1"), n("8"), n("2"), n("0.5"), n("1.0"), n("0")]), 1)
        maybe(rng, repeat, rng.choice(["periodUnit", "periodUnits"]), rng.choice(["h", "d", "wk", "mo", "x"]), 1)
        maybe(rng, repeat, "boundsDuration", rng.choice([{"value": n("10"), "code": "d"}, {"value": n("1"), "unit": "wk"},
                                                          {"value": n("1"), "unit": "d", "comparator": "<"}, "x"]), 4)
        maybe(rng, repeat, "boundsPeriod", rng.choice([{"end": "2026-03-09"}, {"start": "2026-03-01"}]), 8)
        maybe(rng, repeat, "when", ["MORN"], 10)
        made["timing"] = rng.choice([{"repeat": repeat}, {"repeat": repeat}, {"code": concept(coding("urn:t", "BID"))},
                                     {"code": {"text": "at night"}}, {"repeat": {}}, {"event": []}, "x"])
    maybe(rng, made, "asNeededBoolean", rng.choice([True, False]), 5)
    maybe(rng, made, "asNeededCodeableConcept", rng.choice([{"text": "pain"}, {"coding": [{}]}]), 6)
    maybe(rng, made, "patientInstruction", "x", 10)
    return made


def medicine(rng, i):
    kind = rng.choice(["MedicationRequest", "MedicationStatement", "MedicationOrder"])
    made = {"resourceType": kind, "id": f"m{i}"}
    if rng.randrange(2):
        made["medicationCodeableConcept"] = code(rng, ["Made Up Medicine", "Made Up Syrup"])
    else:
        made["medicationReference"] = rng.choice([ref("Medication", rng.randrange(3)), {"display": "Made Up Gel"}, {}])
    maybe(rng, made, "status", rng.choice(["active", "stopped", "completed", "entered-in-error", "unknown"]))
    maybe(rng, made, "statusReason", rng.choice([{"text": "Last on a visit's list 2025-03-02"}, {"text": "Other"}]), 5)
    r = rng.randrange(8)
    if r < 3:
        made[rng.choice(["authoredOn", "dateWritten", "effectiveDateTime", "dateAsserted"])] = day(rng)
    elif r == 3:
        made["effectivePeriod"] = {"start": day(rng), "end": day(rng)}
    elif r == 4:
        made["dispenseRequest"] = {"validityPeriod": {"start": day(rng)}}
    elif r == 5:
        made["authoredOn"] = rng.choice(["soon", n("5"), "", "   ", "2026-13-01", "2026-03-02T"])
    maybe(rng, made, "effectivePeriod", {"end": day(rng)}, 4)
    if rng.randrange(2):
        made[rng.choice(["dosageInstruction", "dosageInstruction", "dosage"])] = [dose(rng) for _ in range(rng.choice([1, 1, 2, 3]))]
    maybe(rng, made, rng.choice(["requester", "prescriber", "informationSource"]), who(rng))
    maybe(rng, made, "basedOn", [ref("MedicationRequest", f"m{rng.randrange(6)}")], 3)
    patient_of(rng, made)
    return made


def fill(rng, i):
    made = {"resourceType": "MedicationDispense", "id": f"f{rng.randrange(3)}"}
    if rng.randrange(2):
        made["medicationCodeableConcept"] = concept(coding(RXNORM, "860975", "Made Up Tablet"))
    else:
        made["medicationReference"] = ref("Medication", rng.randrange(3))
    maybe(rng, made, "status", rng.choice(["completed", "cancelled", "in-progress", "preparation", "declined"]), 3)
    if rng.randrange(6):
        made[rng.choice(["whenHandedOver", "whenPrepared"])] = day(rng)
    maybe(rng, made, "performer", [{"actor": who(rng)}, {"actor": ref("Organization", 1)}])
    maybe(rng, made, "location", ref("Location", 0), 3)
    maybe(rng, made, "daysSupply", rng.choice([{"value": n("30")}, {"value": "7.0"}, {"value": n("0")},
                                                {"value": n("2.50")}, {}, "x"]))
    maybe(rng, made, "quantity", rng.choice([{"value": n("60"), "unit": "tab"}, {"value": n("1.50")}, {"unit": "tab"}, {}]))
    maybe(rng, made, "authorizingPrescription", [ref("MedicationRequest", f"m{rng.randrange(4)}"),
                                                  ref("MedicationRequest", f"m{rng.randrange(4)}")])
    maybe(rng, made, "dosageInstruction", [dose(rng)], 3)
    patient_of(rng, made)
    return made


def encounter(rng, i):
    made = {"resourceType": "Encounter", "id": f"e{i}"}
    maybe(rng, made, "status", rng.choice(["finished", "planned", "cancelled", "entered-in-error", "arrived"]))
    maybe(rng, made, "class", rng.choice([
        {"code": "AMB"}, {"code": "IMP"}, {"code": "EMER"}, {"code": "inpatient"}, {"code": "Inpatient Encounter"},
        "outpatient", "ACUTE", [{"code": "VR"}], {"text": "Clinic"}, {"display": "Some class"}, {"code": "zz"}, []]), 1)
    maybe(rng, made, "type", [rng.choice([{"text": "Office visit"}, {}])], 3)
    if rng.randrange(6):
        made["period"] = {"start": day(rng), **({"end": day(rng)} if rng.randrange(2) else {})}
    maybe(rng, made, "participant", [{"individual": who(rng)}, {"actor": who(rng)}])
    maybe(rng, made, "location", [{}, {"location": ref("Location", rng.randrange(3))}], 3)
    maybe(rng, made, "serviceProvider", rng.choice([ref("Organization", 0), {"display": "Harbor Clinic"}]), 3)
    maybe(rng, made, rng.choice(["reasonCode", "reason"]), rng.choice([[{"text": "Cough"}, {"text": "Cough"}], [{}],
                                                                        {"text": "Cough"}, "ab"]), 3)
    maybe(rng, made, "diagnosis", [{"condition": ref("Condition", f"c{rng.randrange(4)}")},
                                   {"condition": {"display": "Written diagnosis"}}, {}], 4)
    maybe(rng, made, "text", {"status": rng.choice(["additional", "additional", "generated"]), "div": rng.choice([
        "<div><p>Seen &amp; well.</p><p>Procedures: Made Up Scope; Biopsy</p></div>", "<p> </p><p>a<br/>b&nbsp;c</p><p>open",
        "<p>Procedures: </p><p>Procedures: x; </p>", "", "no paragraphs"])}, 3)
    patient_of(rng, made)
    return made


def appointment(rng, i):
    made = {"resourceType": "Appointment", "id": f"q{rng.randrange(3)}",
            "status": rng.choice(["booked", "booked", "pending", "fulfilled", "cancelled", "noshow"])}
    if rng.randrange(6):
        made["start"] = day(rng)
    maybe(rng, made, "participant", [{"actor": who(rng)}, {"actor": ref("Location", 0)}, {"actor": who(rng)}, {}])
    maybe(rng, made, "description", "Check-up", 3)
    maybe(rng, made, rng.choice(["serviceType", "appointmentType", "type"]), [{"text": "Follow-up"}], 3)
    maybe(rng, made, rng.choice(["reasonCode", "reason"]), [{"text": "Cough"}, {"text": "Fever"}], 3)
    patient_of(rng, made)
    return made


def study(rng, i):
    made = {"resourceType": "ImagingStudy", "id": f"s{i}"}
    if rng.randrange(8):
        made["started"] = day(rng)
    maybe(rng, made, "status", rng.choice(["available", "cancelled", "entered-in-error"]), 3)
    maybe(rng, made, "series", [{"modality": {"code": rng.choice(["CT", "MR", "XX"])}, "bodySite": {"display": "Chest"}},
                                {"modality": [{"display": "CT"}, {"code": "US"}], "bodySite": {"display": "Chest"}}, "x"])
    maybe(rng, made, "modality", [{"code": rng.choice(["CT", "DX"])}], 3)
    maybe(rng, made, "description", "Made Up Scan", 4)
    maybe(rng, made, "procedureCode", [{"text": "Scan of chest"}], 4)
    maybe(rng, made, "numberOfSeries", n("4"), 4)
    maybe(rng, made, "numberOfInstances", rng.choice([n("120"), n("0")]), 4)
    maybe(rng, made, "referrer", who(rng), 3)
    maybe(rng, made, "location", ref("Location", 1), 4)
    maybe(rng, made, "reasonCode", [{"text": "Pain"}], 4)
    patient_of(rng, made)
    return made


def relative(rng, i):
    made = {"resourceType": "FamilyMemberHistory", "id": f"k{i}"}
    maybe(rng, made, "status", rng.choice(["completed", "entered-in-error", "partial"]), 3)
    maybe(rng, made, "relationship", rng.choice([
        concept(coding(ROLE, "MTH")), concept(coding(ROLE, "fth", "father")), {"text": "great aunt"}, "sister",
        concept(coding("urn:x", "MTH"), text="mum"), concept(coding(ROLE, "ZZZ"), text="step parent"), {}]), 1)
    if rng.randrange(3):
        made["condition"] = [{
            **({"code": code(rng)} if rng.randrange(5) else {}),
            **rng.choice([{}, {"onsetAge": {"value": n("52"), "code": "a"}}, {"onsetAge": {"value": n("18"), "unit": "mo"}},
                          {"onsetRange": {"low": {"value": n("40")}, "high": {"value": n("45")}}},
                          {"onsetString": " in  youth "}]),
            **({"contributedToDeath": rng.choice([True, False, "true"])} if rng.randrange(3) == 0 else {}),
            **({"note": [{"text": " A note "}, {"text": "More"}]} if rng.randrange(4) == 0 else {})}
            for _ in range(rng.choice([1, 2, 3]))]
    maybe(rng, made, "deceasedBoolean", rng.choice([True, False]), 4)
    maybe(rng, made, rng.choice(["deceasedAge", "deceasedRange", "deceasedDate", "deceasedString"]), rng.choice([
        {"value": n("78")}, {"low": {"value": n("70")}}, "2001", n("5")]), 4)
    maybe(rng, made, "name", rng.choice(["Ann", "  ", n("5")]), 4)
    maybe(rng, made, "note", [{"text": "Told by the family."}], 4)
    maybe(rng, made, "date", day(rng))
    maybe(rng, made, "recorder", who(rng), 3)
    patient_of(rng, made)
    return made


def message(rng, i, count):
    made = {"resourceType": "Communication", "id": f"t{i}"}
    maybe(rng, made, "status", rng.choice(["completed", "completed", "not-done", "entered-in-error"]), 3)
    if rng.randrange(8):
        made[rng.choice(["sent", "sent", "received"])] = day(rng)
    maybe(rng, made, "inResponseTo", [ref("Communication", f"t{rng.randrange(count + 1)}")
                                      for _ in range(rng.choice([1, 1, 2]))])
    maybe(rng, made, "sender", rng.choice([ref("Patient", 0), ref("Practitioner", 0), {"display": "Front Desk"}, None]), 1)
    maybe(rng, made, "payload", [{"contentString": "Hello."}, {"contentAttachment": {}}, {"contentString": "Second part"}], 1)
    maybe(rng, made, "topic", {"text": rng.choice(["Results", "Refill"])}, 3)
    maybe(rng, made, "category", [concept(coding(KIND, rng.choice(["appt_msg", "auto_msg", "message", "x"])))], 3)
    return made


def other(rng, i):
    return rng.choice([{"resourceType": k, "id": f"o{i}"} for k in
                       ("CarePlan", "CareTeam", "Goal", "Claim", "ServiceRequest", "Composition", "List", "Binary",
                        "MedicationAdministration", "QuestionnaireResponse", "MadeUpKind", "Coverage", "Provenance")])


KINDS = [condition, condition, allergy, allergy, allergy, vaccine, procedure, medicine, medicine, medicine, fill,
         encounter, encounter, appointment, study, relative, other]


def files_of(rng, made):
    entries = [{"resource": r, **({"fullUrl": f"http://h.example/fhir/{r['resourceType']}/{r.get('id')}"}
                                  if rng.randrange(6) == 0 else {})} for r in made]
    bundle = {"resourceType": "Bundle", "entry": entries}
    if rng.randrange(4) == 0:
        bundle["timestamp"] = "2026-03-09T00:00:00Z"
    return [["bundle.json", written(bundle)]]


def upload(rng, kinds=KINDS):
    made = people(rng)
    made += [rng.choice(kinds)(rng, i) for i in range(rng.choice([1, 2, 4, 6, 9]))]
    if rng.randrange(5) == 0:
        made.append({"resourceType": "DiagnosticReport", "id": "r", "effectiveDateTime": "2026-03-02",
                     "conclusion": "Read.", "imagingStudy": [ref("ImagingStudy", f"s{rng.randrange(4)}")]})
    for r in made:
        if rng.randrange(10) == 0:
            r["meta"] = rng.choice([{"lastUpdated": "2026-03-06T00:00:00Z"}, {"source": "http://one.example#a"},
                                    {"source": "http://two.example", "lastUpdated": "2026-03-07T00:00:00Z"}])
        if r["resourceType"] not in ("Patient", "Practitioner", "Organization") and rng.randrange(12) == 0:
            r["contained"] = [{"resourceType": "Practitioner", "id": "p", "name": "Held Person"}]
            if rng.randrange(8):
                r.pop("id", None)
    rng.shuffle(made)
    return files_of(rng, made)


def talk(rng):
    made = people(rng)
    count = rng.choice([1, 3, 5, 8])
    made += [message(rng, i, count) for i in range(count)]
    rng.shuffle(made)
    return files_of(rng, made)


def bundle(*made):
    return [["b.json", written({"resourceType": "Bundle", "entry": [{"resource": r} for r in made]})]]


def fixed():
    """One upload for each rule that a mixture may miss"""
    def allergic(i="1", name="Penicillin", **more):
        return {"resourceType": "AllergyIntolerance", "id": i, "code": {"text": name}, **more}

    def has(i="1", **more):
        return {"resourceType": "Condition", "id": i, "code": {"text": "Made Up Asthma"}, **more}

    def takes(i="1", **more):
        return {"resourceType": "MedicationRequest", "id": i,
                "medicationCodeableConcept": {"text": "Made Up Medicine"}, "authoredOn": "2026-03-02", **more}

    def sent(i, day, up=None, **more):
        return {"resourceType": "Communication", "id": i, "sent": day, "payload": [{"contentString": i}],
                **({"inResponseTo": [ref("Communication", up)]} if up else {}), **more}

    verified = [concept(coding("urn:v", w)) for w in ("refuted", "entered-in-error", "confirmed")] + ["refuted", "Refuted"]
    out = [
        # what says an allergy or a condition is none, over or taken back
        *(bundle(allergic(verificationStatus=v)) for v in verified),
        *(bundle(has(verificationStatus=v)) for v in verified),
        *(bundle(allergic(status=s), allergic("2", "Peanut")) for s in ("refuted", "entered-in-error", "inactive", "resolved")),
        bundle(allergic(clinicalStatus=concept(coding("urn:s", "inactive")), status="active")),
        bundle(has(abatementDateTime="2025-01-01")),
        bundle(has(abatementDateTime="2025-01-01", clinicalStatus=concept(coding("urn:s", "active")))),
        bundle(has(clinicalStatus="remission")),
        bundle(allergic(name="No known allergies")),
        bundle(allergic(name="No known allergies", note=[{"text": "Reacted to amoxicillin."}])),
        bundle({"resourceType": "AllergyIntolerance", "id": "1", "code": concept(coding(SNOMED, "716186003")),
                "reaction": [{"description": "Swelling after latex", "manifestation": [{"text": "Hives"}],
                              "severity": "mild"}]}),
        bundle({"resourceType": "AllergyIntolerance", "id": "1"}),
        # of several severities the worst, the first of those alike
        bundle(allergic(reaction=[{"severity": "mild"}, {"severity": "Severe"}, {"severity": "severe"}])),
        bundle(allergic(reaction=[{"severity": "odd"}, {"severity": "other"}])),
        # a manifestation not in a list
        bundle(allergic(reaction=[{"manifestation": {"text": "Hives"}}])),
        bundle(allergic(reaction=[{"manifestation": "Rash"}])),
        # conditions in order of day and name, appointments of time
        bundle(has("1", code={"text": "Zed"}), has("2", code={"text": "Abc"}),
               has("3", onsetDateTime="2020-01-01"), has("4", code={"text": n("5")}, onsetDateTime="2021"),
               has("5", code={"text": n("4")}, onsetDateTime="2021")),
        bundle(*({"resourceType": "Appointment", "id": f"{i}", "status": "booked", "start": d}
                 for i, d in enumerate(("2026-05-02", "2026-04-02")))),
        # the same record twice over, with no id
        bundle(*[{"resourceType": "Immunization", "occurrenceDateTime": "2026-03-02",
                  "vaccineCode": concept(coding(CVX, "208"))}] * 2),
        # a date that can't be read, and none at all; one named by another record of it isn't said
        bundle(takes(authoredOn="soon"), takes("2", authoredOn="", medicationCodeableConcept={"text": "Other Medicine"})),
        bundle(takes("1", authoredOn=None), takes("2")),
        bundle(takes(authoredOn="2026-02-30")),
        bundle(takes("1", authoredOn=None, medicationCodeableConcept={"text": "A" * 200}), has(),
               *(takes(f"{i}", authoredOn=None, medicationCodeableConcept={"text": f"Medicine {i}"}) for i in range(2, 24))),
        # a dose with a part that isn't read is counted, and only its words are given
        bundle(takes(dosageInstruction=[{"sequence": n("2"), "text": "then one"}, {"sequence": n("1"), "maxDosePerDay": 1}])),
        bundle(takes(dosageInstruction=[{"sequence": n("2"), "doseQuantity": {"value": n("1"), "unit": "mg"}},
                                        {"sequence": n("1"), "doseQuantity": {"value": n("2"), "unit": "mg"}}])),
        # a hospital stay with no end, and across a month
        bundle({"resourceType": "Encounter", "id": "1", "class": {"code": "IMP"}, "period": {"start": "2026-02-27T10:00:00Z"}}),
        bundle({"resourceType": "Encounter", "id": "1", "class": {"code": "IMP"},
                "period": {"start": "2026-02-27", "end": "2026-03-01"}}),
        # conversations: answers under their first, a circle, one taken back in the middle, one with no time
        bundle(sent("c", "2026-03-04", "b"), sent("b", "2026-03-03", "a"), sent("a", "2026-03-02"),
               sent("d", "2026-03-01")),
        bundle(sent("a", "2026-03-02", "b"), sent("b", "2026-03-03", "c"), sent("c", "2026-03-04", "a"),
               sent("d", "2026-03-05", "a"), sent("e", "2026-03-06", "d")),
        bundle(sent("a", "2026-03-02"), sent("b", "2026-03-03", "a", status="entered-in-error"), sent("c", "2026-03-04", "b")),
        bundle(sent("a", None), sent("b", None, "a"), has()),
        # only what is taken back, or of a kind not imported
        bundle(has(verificationStatus="entered-in-error")),
        bundle({"resourceType": "CarePlan", "id": "1"}, {"resourceType": "Goal", "id": "2"}, has()),
        bundle({"resourceType": "FamilyMemberHistory", "id": "1", "relationship": {"text": "mother"}}),
        bundle({"resourceType": "FamilyMemberHistory", "id": "1", "relationship": concept(coding(ROLE, "MTH")),
                "deceasedBoolean": False, "deceasedAge": {"value": n("60")}}),
    ]
    # a vaccine's concept that isn't one says nothing
    out += [bundle({"resourceType": "Immunization", "id": "1", "occurrenceDateTime": "2026-03-02", "vaccineCode": v})
            for v in ("Made Up Vaccine", True, [True], n("5"))]
    out += [
        # a medicine's title that no set holds, beside one with no date
        bundle(takes("1", medicationCodeableConcept=None, medicationReference={"display": [True]}),
               takes("2", authoredOn=None)),
        bundle(takes("1", medicationCodeableConcept=None, medicationReference={"display": n("5")}),
               takes("2", authoredOn=None)),
    ]

    def dosed(timing):
        return bundle(takes(dosageInstruction=[{"doseQuantity": {"value": n("1"), "unit": "mg"}, "timing": timing}]))

    def every(frequency, period, unit, **more):
        return {"repeat": {"frequency": n(frequency), "period": n(period), "periodUnit": unit, **more}}
    out += [
        # a Timing's code by itself, and one of each rule of a repeat
        *(dosed({"code": concept(coding("urn:t", c))}) for c in ("QD", "BID", "TID", "QID")),
        *(dosed(every(f, p, u)) for f, p, u in (("0.5", "1", "d"), ("1", "1", "h"), ("3", "1", "h"), ("1", "1", "d"))),
        dosed(every("1", "1", "d", boundsDuration={"value": n("10"), "code": "d", "comparator": "<"})),
        dosed(every("1", "1", "d", boundsPeriod={"end": "2026-03-09"})),
        # every vaccine that only its code names
        bundle(*({"resourceType": "Immunization", "id": c, "occurrenceDateTime": "2026-03-02",
                  "vaccineCode": concept(coding(CVX, c))}
                 for c in ("207", "208", "210", "211", "212", "213", "88", "140", "141", "150", "158", "161", "171", "185",
                           "186", "197", "115", "187", "33", "133", "215", "216", "43", "08", "52", "83", "03", "21",
                           "165", "7"))),
        # a fill in every state
        bundle(*({"resourceType": "MedicationDispense", "id": s, "status": s, "whenHandedOver": "2026-03-02"}
                 for s in ("completed", "entered-in-error", "cancelled", "declined", "stopped", "preparation",
                           "in-progress", "on-hold", "unknown"))),
        # when an allergy began, before when it was recorded
        bundle(allergic(onset="2019-01-01", recordedDate="2020-01-01", assertedDate="2021-01-01")),
        bundle(allergic(recordedDate="2020-01-01", assertedDate="2021-01-01")),
        # conditions of one day whose names can't be put in order
        bundle(has("1"), has("2", code={"text": n("5")})),
        bundle(has("1", code={"text": n("4")}), has("2", code={"text": n("5")}), has("3", onsetDateTime="2020")),
    ]
    return out + precedence(takes, dosed, every)


def precedence(takes, dosed, every):
    """One upload for each rule of which of two things is read, with both given and different"""
    def has(i="1", **more):
        return {"resourceType": "Condition", "id": i, "code": {"text": "Made Up Asthma"}, **more}

    def kin(**more):
        return {"resourceType": "FamilyMemberHistory", "id": "k", "relationship": {"text": "mother"}, **more}

    def jab(**more):
        return {"resourceType": "Immunization", "id": "v", "occurrenceDateTime": "2026-03-02",
                "vaccineCode": {"text": "Made Up Vaccine"}, **more}

    def filled(i="f", **more):
        return {"resourceType": "MedicationDispense", "id": i, "whenHandedOver": "2026-03-02", **more}

    def person(i, name):
        return {"resourceType": "Practitioner", "id": i, "name": name}

    def group(i, name):
        return {"resourceType": "Organization", "id": i, "name": name}

    def dated_takes(i, **more):
        return {k: v for k, v in takes(i, **more).items() if k != "authoredOn" or "authoredOn" in more}

    people_ = [person("p", "First Person"), person("q", "Second Person"), group("o", "First Clinic"),
               group("u", "Second Clinic")]
    one, two = ref("Practitioner", "p"), ref("Practitioner", "q")

    def study(**more):
        return {"resourceType": "ImagingStudy", "id": "s", "started": "2026-03-02", **more}

    def undated(count, length=0):
        return [takes(f"{i}", authoredOn=None, medicationCodeableConcept={"text": f"Medicine {i}".ljust(length, "x")})
                for i in range(count)]

    return [
        # of two dates
        bundle(filled(whenPrepared="2026-03-01")),
        bundle(takes("1", dateWritten="2026-03-01")),
        bundle(jab(date="2026-03-01")),
        bundle(has(recordedDate="2026-03-02", dateRecorded="2026-03-01")),
        # doses: a period or a length that is no time; the first of the fields that number a dose; a unit before a code
        dosed(every("1", "-1", "d")),
        dosed(every("1", "1", "d", boundsDuration={"value": n("0"), "code": "d"})),
        dosed({"repeat": {"frequency": n("2"), "period": n("1"), "periodUnit": "d", "periodUnits": "wk",
                          "boundsDuration": {"value": n("3"), "code": "d", "unit": "wk"}}}),
        bundle(takes(dosageInstruction=[{"doseQuantity": {"value": n("1"), "unit": "mg", "code": "g"}}])),
        bundle(jab(protocolApplied=[{"doseNumberPositiveInt": n("1"), "doseNumberString": "two", "doseSequence": n("3"),
                                     "seriesDosesPositiveInt": n("4"), "seriesDosesString": "five",
                                     "seriesDoses": n("6")}],
                   vaccinationProtocol=[{"doseSequence": n("9")}])),
        bundle(jab(protocolApplied=[{"doseNumberString": "two", "doseSequence": n("3"), "seriesDosesString": "five",
                                     "seriesDoses": n("6")}])),
        bundle(jab(doseQuantity={"value": n("1"), "unit": "mL", "code": "L"})),
        # steps numbered alike stay in the file's order
        bundle(takes(dosageInstruction=[{"sequence": n("0.0"), "text": "first"},
                                        {"sequence": n("-0.0"), "text": "second"}])),
        # a relative's death
        bundle(kin(deceasedBoolean=None, deceasedAge={"value": n("60")})),
        bundle(kin(deceasedBoolean=None, deceasedDate="2001")),
        *(bundle(kin(deceasedBoolean=said, deceasedDate="2001", note=[{"text": "Told."}])) for said in ("false", "true")),
        # who and where: the organization before the person; of two parts of one reference the first
        bundle(*people_, has(asserter=one, recorder=ref("Organization", "o"))),
        bundle(*people_, has(performer=[{"agent": ref("Organization", "o"), "onBehalfOf": ref("Organization", "u")}])),
        bundle(*people_, takes(requester={"actor": one, "agent": two})),
        bundle(takes(prescriber={"display": "Dr. First"}, requester={"display": "Dr. Second"})),
        # a statement's prescriber: past a request that names none, and only from a request
        bundle(*people_, dated_takes("a", authoredOn="2026-03-02"),
               {"resourceType": "MedicationDispense", "id": "d", "performer": [{"actor": one}]},
               dated_takes("b", authoredOn="2026-03-02", requester=two),
               {"resourceType": "MedicationStatement", "id": "s", "effectiveDateTime": "2026-03-02",
                "medicationCodeableConcept": {"text": "Made Up Medicine"},
                "basedOn": [ref("MedicationRequest", "a"), ref("MedicationDispense", "d"), ref("MedicationRequest", "b")]}),
        # a fill's prescriber is that of the first record it names, of whatever kind
        bundle(*people_, {"resourceType": "Procedure", "id": "x", "performer": [{"actor": one}]},
               takes("r", requester=two), filled(authorizingPrescription=[ref("Procedure", "x"),
                                                                           ref("MedicationRequest", "r")])),
        # a performer's shown name, only where it refers to nothing
        bundle({"resourceType": "Procedure", "id": "x", "performedDateTime": "2026-03-02",
                "performer": [{"actor": {"display": "Referred Person", "reference": "Device/none"}},
                              {"actor": {"display": "Shown Person"}}]}),
        bundle({"resourceType": "Appointment", "id": "q", "status": "booked", "start": "2026-03-02",
                "participant": [{"actor": {"reference": "HealthcareService/1", "display": "Made Up Service"}}]}),
        bundle(*people_, study(custodian=ref("Organization", "o"))),
        # codes and their systems
        bundle(has(code=concept(coding(SNOMED + "/", "195967001", "Made Up Asthma")))),
        bundle({"resourceType": "AllergyIntolerance", "id": "a",
                "code": concept(coding("urn:oid:1.2.36.1.2001.1005.17", "1", "Made Up Substance"))}),
        bundle(study(series=[{"modality": {"display": "CT", "code": "MR"}}])),
        # the names of undated medicines: cut past 150 letters, and past 20 of them
        *(bundle(has(), *undated(count, length)) for count, length in ((1, 150), (1, 151), (20, 0), (21, 0))),
    ]


def of_claims(text):
    """A file's text without its claims, a line each where it was lines"""
    def kept(r):
        if isinstance(r, dict) and r.get("resourceType") == "Bundle":
            return dict(r, entry=[e for e in r.get("entry") or [] if kept(e.get("resource")) is not None]
                        if r.get("entry") else [])
        return r if not isinstance(r, dict) or r.get("resourceType") != "ExplanationOfBenefit" else None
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
                files.append([name, of_claims(f.read())])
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
    rng = random.Random(12)
    made = fixed()
    made += [upload(rng) for _ in range(260)]
    made += [upload(rng, [allergy, condition]) for _ in range(90)]
    made += [upload(rng, [medicine, fill]) for _ in range(90)]
    made += [talk(rng) for _ in range(40)]
    made += [mutated(rng, rng.choice([upload, upload, talk])(rng)) for _ in range(220)]
    for files in made:
        out.append(line("parse", [files], parsed(common, fhir, _people, files)))
    return out
