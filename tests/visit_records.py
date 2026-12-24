"""Fictional C-CDA visit records for the tests (test_importer_epic_mychart.py, test_preview.py): a visit of a day with its
lists. Ids are the entries' own, so one entry in two visits has the same; None gives it none."""


def _id(root, i):
    return f'<id root="1.2.{root}" extension="{i}"/>' if i else ""


def _low(day):
    return f'<low value="{day}"/>' if day else '<low nullFlavor="UNK"/>'


def visit(day, *sections, org="Willowbrook Health System", made="202612201000", end=None):
    """day: the visit's own (None: the document is of no visit; "": of one it gives no day), end: the day it ended. made:
    when the file was, the same for all by default."""
    high = f'<high value="{end}"/>' if end else ""
    enc = f'<componentOf><encompassingEncounter><id root="1.2.9" extension="{day}"/><effectiveTime>{_low(day)}{high}</effectiveTime></encompassingEncounter></componentOf>' if day is not None else ""
    return ('<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><templateId root="2.16.840.1.113883.10.20.22.1.1"/>'
            f'<effectiveTime value="{made}"/><custodian><assignedCustodian><representedCustodianOrganization><name>{org}</name>'
            f'</representedCustodianOrganization></assignedCustodian></custodian>{enc}<component><structuredBody>{"".join(sections)}</structuredBody></component></ClinicalDocument>')


def _section(code, title, entries):
    return f'<component><section><code code="{code}" codeSystem="2.16.840.1.113883.6.1"/><title>{title}</title>{"".join(entries)}</section></component>'


def meds(*x, title="Medications"):
    return _section("10160-0", title, x)


def problems(*x):
    return _section("11450-4", "Problems", x)


def allergies(*x):
    return _section("48765-2", "Allergies", x)


def vaccines(*x):
    return _section("11369-6", "Immunizations", x)


def family(*x):
    return _section("10157-6", "Family History", x)


def _never(never):
    return ' negationInd="true"' if never else ""


def _given(root, i, never, sig, st, when, name):
    code = f'<code displayName="{name}"/>' if name else '<code nullFlavor="UNK"/>'
    return (f'<entry><substanceAdministration classCode="SBADM" moodCode="EVN"{_never(never)}>{_id(root, i)}<text>{sig}</text><statusCode code="{st}"/>{when}'
            f'<consumable><manufacturedProduct><manufacturedMaterial>{code}</manufacturedMaterial></manufacturedProduct></consumable></substanceAdministration></entry>')


def med(name, day, sig="", st="active", i=None, never=False, end=None):
    high = f'<high value="{end}"/>' if end else ""
    return _given(3, i, never, sig, st, f'<effectiveTime xsi:type="IVL_TS">{_low(day)}{high}</effectiveTime>', name)


def vaccine(name, day, st="completed", i=None):
    return _given(5, i, False, "", "completed" if st == "active" else st, f'<effectiveTime value="{day}"/>', name)


def _concern(i, st, obs):
    return f'<entry><act classCode="ACT" moodCode="EVN">{_id(4, i)}<statusCode code="{st}"/><entryRelationship typeCode="SUBJ">{obs}</entryRelationship></act></entry>'


def problem(name, day, st="active", i=None, never=False, status=None):
    said = f'<entryRelationship><observation><code code="33999-4"/><value displayName="{status}"/></observation></entryRelationship>' if status else ""
    return _concern(i, st, f'<observation{_never(never)}><effectiveTime>{_low(day)}</effectiveTime><value xsi:type="CD" code="1" displayName="{name}"/>{said}</observation>')


def allergy(name, day, st="active", i=None, never=False):
    """name None, with never: no known allergies."""
    agent = f'<code code="7980" displayName="{name}"/>' if name else '<code nullFlavor="NA"/>'
    return _concern(i and "a" + i, st, f'<observation{_never(never)}><effectiveTime>{_low(day)}</effectiveTime><participant typeCode="CSM"><participantRole><playingEntity>{agent}'
                                       '</playingEntity></participantRole></participant></observation>')


def relative(role, conditions, i=None):
    had = "".join(f'<component><observation><value code="{c}" displayName="{c}"/></observation></component>' for c in conditions)
    return f'<entry><organizer classCode="CLUSTER" moodCode="EVN">{_id(7, i)}<subject><relatedSubject><code code="{role}"/></relatedSubject></subject>{had}</organizer></entry>'
