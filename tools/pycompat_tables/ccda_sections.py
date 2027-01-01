"""ccda_sections: a function's name, what it is given as a JSON list, then what 0.4.2's importers/ccda gives, as JSON:
what it reads of the fixtures and of made documents that hold visits, medicines, problems, allergies, vaccines and
family history, and what of their lists it takes back or leaves out. Fixed rows first, seeded mixtures after."""
import os
import random

from pycompat_tables._labs import ROOT, line, server
from pycompat_tables.ccda import (HL7, answer, attrs, esc, header, narrative,
                                  result_organizer, section, unknown_section)

CRATE = "records"
UNICODE = "15.0.0"

LOINC = "2.16.840.1.113883.6.1"
SNOMED = "2.16.840.1.113883.6.96"
RXNORM = "2.16.840.1.113883.6.88"
CVX = "2.16.840.1.113883.12.292"
ROLE = "2.16.840.1.113883.5.111"
TEMPLATE = "2.16.840.1.113883.10.20.22."

FIXTURES = [
    ["importers/ccda/harbor-view-ccd/harbor-view-ccd.xml"],
    ["importers/ccda/maple-grove-ccd/maple-grove-ccd.xml"],
    ["importers/ccda/riverbend-visit/riverbend-visit.xml"],
    ["family/family-ccda.xml"],
    ["ccda/maple-grove-ccd.xml", "ccda/riverbend-visit.xml"],
    ["importers/carespace/full/carespace_ccd_full.xml"],
]

NAMES = ["Metformin", "Lisinopril 10 MG", "Insulin glargine", "Penicillin", "Essential hypertension", "Asthma",
         "Influenza vaccine", "\u0130buprofen", "  Aspirin\n 81 ", "Latex", "x" * 180, ""]
DATES = ["20260314", "20260314", "202603140810", "20260402", "202604020810-0500", "2026", "202603", "20260230",
         "20261301", "", "2025"]
STATUSES = ["completed", "active", "aborted", "suspended", "nullified", "cancelled", "held", "", None]
WORDS = ["Take 1 tablet daily", "Metformin, take 2", "METFORMIN", "at bedtime", "resolved", "Entered-in-Error",
         "entered  in error", "active", "Hives", "No known allergies", "Patient reports no known drug allergies", "NKA",
         "None", "Rash as a child", "onset Not Indicated", "see note"]
SYSTEMS = [SNOMED, RXNORM, CVX, LOINC, "2.16.840.1.113883.6.90", "1.2.3.4", "", None]
CODES = ["1", "38341003", "6809", "416098002", "59037007", "414285001", "235719002", "716186003", "160244002", "", None]
WHO = ["Dr Casey Fairweather", "Not In System", "Him Provider", "A him provider", "Lab Rm12", "LAB RM", "Ach Nurse",
       "Bach Nurse", "Unknown", "\u0130n System Not \u0130n \u017fystem", "UN\u212aNOWN", "not in systems", ""]
ENCOUNTERS = [("AMB", None), ("IMP", None), ("ACUTE", "Inpatient"), ("NONAC", None), ("EMER", "Emergency"),
              (None, "Ambulatory"), (None, "Inpatient Encounter"), ("99213", "Office visit"), ("99214", None),
              (None, None), ("", "")]
TYPES = ["allergy to drug", "food allergy", "Problem", "finding", "\u01c6ungle", "\u00df marker", "\u10d0\u10d1",
         "\u1fb3 x", "\u1fb4", "\u0149 y", "\ufb01nding", "mixed Case", "123", "\u2170 roman", "\u00aa b"]


def el(name, inner="", **kw):
    return f"<{name}{attrs(**kw)}>{inner}</{name}>"


def refer(ids, rng):
    return f'<reference value="#{rng.choice(ids)}"/>' if ids else ""


def words(rng, ids, tag="text", often=0.6):
    if rng.random() > often:
        return ""
    if ids and rng.random() < 0.4:
        return f"<{tag}>{refer(ids, rng)}</{tag}>"
    return f"<{tag}>{esc(rng.choice(WORDS))}</{tag}>"


def coded(rng, ids, tag="code", names=NAMES, codes=CODES, systems=SYSTEMS, often=0.95):
    if rng.random() > often:
        return ""
    name, code, system = rng.choice(names), rng.choice(codes), rng.choice(systems)
    inner, display, way = "", name, rng.random()
    if way < 0.15 and ids:
        inner, display = f"<originalText>{refer(ids, rng)}</originalText>", None
    elif way < 0.22:
        inner, display = f"<originalText>{esc(name)}</originalText>", None
    elif way < 0.28:
        inner, display = f"<translation{attrs(displayName=name)}/>", None
    if rng.random() < 0.2:
        inner += "<translation" + attrs(code=rng.choice(CODES), codeSystem=rng.choice(SYSTEMS),
                                        displayName=rng.choice([None, "", name])) + "/>"
    flavor = "NI" if rng.random() < 0.06 else None
    return f"<{tag}{attrs(code=code, codeSystem=system, displayName=display, nullFlavor=flavor)}>{inner}</{tag}>"


def ident(rng):
    if rng.random() < 0.45:
        return ""
    return "<id" + attrs(root=rng.choice(["1.2.3", "1.2.3", " 9.8 ", ""]), extension=rng.choice(["a", "b", None, " c "]),
                         nullFlavor=rng.choice([None] * 6 + ["NI", ""])) + "/>"


def status(rng, often=0.6):
    said = rng.choice(STATUSES)
    return f'<statusCode code="{said}"/>' if said is not None and rng.random() < often else ""


def when(rng, often=0.85):
    r = rng.random()
    if r > often:
        return ""
    if r < often * 0.4:
        return f"<effectiveTime{attrs(value=rng.choice(DATES))}/>"
    ends = "".join(f"<{end}{attrs(value=rng.choice(DATES))}/>" for end in ("low", "high") if rng.random() < 0.7)
    return f"<effectiveTime>{ends}</effectiveTime>"


def negation(rng, often=0.1):
    return ' negationInd="true"' if rng.random() < often else ""


def person(rng, wrap="assignedEntity"):
    name = rng.choice(WHO)
    named = rng.choice([f"<name>{esc(name)}</name>", "<name><given>Casey</given><family>Fairweather</family></name>",
                        f"<name><given>{esc(name)}</given></name>", ""])
    return f"<{wrap}><assignedPerson>{named}</assignedPerson></{wrap}>"


def template(root):
    return f'<templateId root="{TEMPLATE}{root}"/>'


def medicine(rng, ids):
    material = coded(rng, ids, systems=[RXNORM, RXNORM, "", SNOMED])
    if rng.random() < 0.15:
        material += f"<name>{esc(rng.choice(NAMES))}</name>"
    instructions = ""
    for _ in range(rng.choice([0, 0, 1, 2])):
        inside = rng.choice(["", template("4.20")]) + words(rng, ids, often=0.8)
        instructions += f"<entryRelationship><act{attrs(moodCode=rng.choice(['INT', 'EVN', None]))}>{inside}</act></entryRelationship>"
    nested = f"<entryRelationship>{medicine(rng, ids)}</entryRelationship>" if rng.random() < 0.05 else ""
    product = f"<consumable><manufacturedProduct><manufacturedMaterial>{material}</manufacturedMaterial></manufacturedProduct></consumable>"
    return (f"<substanceAdministration{negation(rng)}>" + ident(rng) + status(rng) + when(rng) + words(rng, ids, often=0.4)
            + (product if rng.random() < 0.95 else "") + instructions + nested + "</substanceAdministration>")


def concern(rng, ids, observations):
    comments = ""
    for _ in range(rng.choice([0, 0, 0, 1, 2])):
        comments += comment(rng, ids)
    return "<entry><act>" + ident(rng) + status(rng) + when(rng, 0.6) + "".join(
        f"<entryRelationship>{o}</entryRelationship>" for o in observations) + comments + "</act></entry>"


def comment(rng, ids):
    mark = rng.choice([template("4.64"), '<code code="48767-8"/>', ""])
    return f"<entryRelationship><act>{mark}{words(rng, ids, often=0.9)}</act></entryRelationship>"


def inner_observation(rng, ids, kind=None, value=None):
    kind = kind or rng.choice(["4.9", "4.8", "4.145", "4.28", "4.9"])
    value = coded(rng, ids, "value", names=WORDS + [""], often=0.85) if value is None else value
    return (f"<entryRelationship{attrs(typeCode=rng.choice(['MFST', 'SUBJ', None]))}><observation{attrs(classCode=rng.choice(['OBS', 'OBS', None, 'ACT']))}>"
            + template(kind) + value + words(rng, ids, often=0.2) + "</observation></entryRelationship>")


def problem(rng, ids):
    inner = ""
    for _ in range(rng.choice([0, 0, 1, 2])):
        code = rng.choice(["33999-4", "33999-4", "1"])
        inner += ("<entryRelationship><observation>" + f'<code code="{code}"/>'
                  + coded(rng, ids, "value", names=WORDS + [""], often=0.9) + "</observation></entryRelationship>")
    return (f"<observation{negation(rng)}>" + coded(rng, ids, names=TYPES, often=0.7) + status(rng, 0.15) + when(rng)
            + coded(rng, ids, "value", often=0.92) + inner + "</observation>")


def participant(rng, ids):
    entity = coded(rng, ids, often=0.8) + (f"<name>{esc(rng.choice(NAMES + WORDS))}</name>" if rng.random() < 0.4 else "")
    return f"<participant><participantRole><playingEntity>{entity}</playingEntity></participantRole></participant>"


def allergy(rng, ids):
    inner = "".join(inner_observation(rng, ids) for _ in range(rng.choice([0, 1, 1, 2, 3])))
    who = "".join(participant(rng, ids) for _ in range(rng.choice([0, 1, 1, 1, 2])))
    value = coded(rng, ids, "value", often=0.5)
    return (f"<observation{negation(rng, 0.35)}>" + status(rng, 0.15) + when(rng, 0.6) + value + who + inner
            + "".join(comment(rng, ids) for _ in range(rng.choice([0, 0, 1]))) + "</observation>")


def vaccine(rng, ids):
    material = coded(rng, ids, systems=[CVX, CVX, RXNORM, ""])
    material += f"<lotNumberText>{rng.choice(['L 1', ''])}</lotNumberText>" if rng.random() < 0.3 else ""
    maker = "<manufacturerOrganization><name>Made Up Labs</name></manufacturerOrganization>" if rng.random() < 0.3 else ""
    parts = f"<consumable><manufacturedProduct><manufacturedMaterial>{material}</manufacturedMaterial>{maker}</manufacturedProduct></consumable>"
    if rng.random() < 0.4:
        parts += "<doseQuantity" + attrs(value=rng.choice(["0.5", "", None]), unit=rng.choice(["mL", "1", None])) + "/>"
    if rng.random() < 0.3:
        parts += "<repeatNumber" + attrs(value=rng.choice(["2", "", None])) + "/>"
    parts += coded(rng, ids, "routeCode", often=0.2) + coded(rng, ids, "approachSiteCode", often=0.2)
    if rng.random() < 0.4:
        organization = "<representedOrganization><name>Maple Pharmacy</name></representedOrganization>"
        who = person(rng) if rng.random() < 0.7 else f"<assignedEntity>{organization}</assignedEntity>"
        parts += f"<performer>{who.replace('</assignedEntity>', organization + '</assignedEntity>', 1)}</performer>"
    for _ in range(rng.choice([0, 0, 1, 2])):
        parts += (f"<entryRelationship{attrs(typeCode=rng.choice(['RSON', 'SUBJ']))}><observation>"
                  + coded(rng, ids, "value", names=WORDS + [""]) + "</observation></entryRelationship>")
    mood = attrs(moodCode=rng.choice([None, None, "EVN", "EVN", "INT"]))
    return (f"<entry><substanceAdministration{mood}{negation(rng)}>" + ident(rng) + status(rng) + when(rng) + parts
            + "</substanceAdministration></entry>")


def relative(rng, ids):
    role = coded(rng, ids, codes=["MTH", "fth", "SIB", "ZZZ", "", None], systems=[ROLE, ROLE, None, SNOMED, ""],
                 names=["mother", "Father", "neighbour", ""], often=0.85)
    subject = ""
    if rng.random() < 0.7:
        named = "<name><given>Riley</given></name>" if rng.random() < 0.5 else ""
        dead = ""
        if rng.random() < 0.4:
            dead = f'<s:deceasedInd xmlns:s="urn:hl7-org:sdtc"{attrs(value=rng.choice(["true", "false", "yes", None]))}/>'
        subject = f"<subject>{named}{dead}</subject>"
    conditions = ""
    for _ in range(rng.choice([0, 1, 1, 2, 3])):
        inner = ""
        if rng.random() < 0.4:
            age = "<value" + attrs(value=rng.choice(["52", " 18 ", " ", "", None]), unit=rng.choice(["a", "mo", "wk", "d", "decade", None])) + "/>"
            inner += f"<entryRelationship><observation>{template('4.31')}{age}</observation></entryRelationship>"
        if rng.random() < 0.15:
            inner += f"<entryRelationship><observation>{template('4.47')}</observation></entryRelationship>"
        conditions += (f"<component><observation{negation(rng)}>" + coded(rng, ids, "value", often=0.9) + inner
                       + "</observation></component>")
    return ("<entry><organizer>" + ident(rng) + status(rng, 0.2)
            + f"<subject><relatedSubject>{role}{subject}</relatedSubject></subject>" + conditions + "</organizer></entry>")


def encounter(rng, ids, tag="encounter"):
    code, display = rng.choice(ENCOUNTERS)
    parts = "" if code is None and display is None else f"<code{attrs(code=code, displayName=display)}/>"
    parts = ident(rng) + parts + when(rng, 0.95)
    if rng.random() < 0.3:
        parts += (f"<location><healthCareFacility><location><name>{rng.choice(['Maple  Ward', ''])}</name></location>"
                  "</healthCareFacility></location>")
    if rng.random() < 0.3:
        parts += (f"<participant{attrs(typeCode=rng.choice(['LOC', 'LOC', 'PRF']))}><participantRole><playingEntity>"
                  "<name>Harbor Room</name></playingEntity></participantRole></participant>")
    if rng.random() < 0.3:
        parts += f"<encounterParticipant>{person(rng)}</encounterParticipant>"
    if rng.random() < 0.4:
        parts += f"<performer>{person(rng)}</performer>"
    for _ in range(rng.choice([0, 0, 1, 2])):
        parts += ("<entryRelationship><observation>" + coded(rng, ids, "value", often=0.9)
                  + "</observation></entryRelationship>")
    return f"<{tag}>{parts}</{tag}>"


def told(rng):
    """A narrative with rows and plain elements to refer to"""
    text, ids = narrative(rng)
    if rng.random() < 0.6:
        extra = [f"c{i}" for i in range(3)]
        body = "".join(f'<content ID="{i}">{esc(rng.choice(WORDS))} <b>{esc(rng.choice(NAMES))}</b> x</content>' for i in extra)
        text += f"<text>{body}</text>"
        ids = ids + extra
    return text, ids


def document(rng):
    body = []

    def add(template_id, code, often, entries):
        if rng.random() < often:
            text, ids = told(rng)
            inside = "".join(entries(ids) for _ in range(rng.choice([1, 1, 2, 4])))
            body.append(section(rng, TEMPLATE + template_id, code, text + inside, "Listed"))

    add("2.1.1", "10160-0", 0.5, lambda ids: f"<entry>{medicine(rng, ids)}</entry>")
    add("2.5.1", "11450-4", 0.5, lambda ids: concern(rng, ids, [problem(rng, ids) for _ in range(rng.choice([1, 1, 2]))]))
    add("2.6.1", "48765-2", 0.5, lambda ids: concern(rng, ids, [allergy(rng, ids) for _ in range(rng.choice([1, 1, 2]))]))
    add("2.2.1", "11369-6", 0.4, lambda ids: vaccine(rng, ids))
    add("2.22.1", "46240-8", 0.4, lambda ids: f"<entry>{encounter(rng, ids)}</entry>")
    add("2.15", "10157-6", 0.4, lambda ids: relative(rng, ids))
    add("2.3.1", "30954-2", 0.15, lambda ids: f"<entry>{result_organizer(rng, ids)}</entry>")
    body += [unknown_section(rng) for _ in range(rng.choice([0, 0, 0, 1]))]
    rng.shuffle(body)
    of = ""
    if rng.random() < 0.4:
        of = f"<componentOf>{encounter(rng, [], 'encompassingEncounter')}</componentOf>"
    made = f"<effectiveTime{attrs(value=rng.choice(DATES))}/>" if rng.random() < 0.6 else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<ClinicalDocument xmlns="{HL7}" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
            f"{made}{header(rng)}{of}<component><structuredBody>{''.join(body)}</structuredBody></component></ClinicalDocument>\n")


def whole(body):
    return f'<ClinicalDocument xmlns="{HL7}">{body}</ClinicalDocument>'


def listed(code, entries):
    return f'<component><section><code code="{code}"/>{entries}</section></component>'


def vaccinated(status_code, n):
    return (f'<entry><substanceAdministration><statusCode code="{status_code}"/><effectiveTime value="2026"/><consumable>'
            f'<manufacturedProduct><manufacturedMaterial><code displayName="V{n}"/></manufacturedMaterial>'
            "</manufacturedProduct></consumable></substanceAdministration></entry>")


def titled(chars):
    """Every letter whose title case isn't its upper case, as the first of a status"""
    return whole(listed("11369-6", "".join(vaccinated(c + "AB", n) for n, c in enumerate(chars))))


def special():
    return [c for c in map(chr, range(0x110000))
            if c.capitalize() != (c.upper() if len(c.upper()) == 1 else c.upper()[0] + c.upper()[1:].lower())]


def visited(who):
    return (f'<entry><encounter><effectiveTime value="2026"/><code code="{esc(who)}"/><performer>'
            f"<assignedEntity><assignedPerson><name>{esc(who)}</name></assignedPerson></assignedEntity></performer>"
            "</encounter></entry>")


def hand():
    """Documents that say one thing each"""
    taken = ('<entry><substanceAdministration{0}><effectiveTime><low value="2026"/></effectiveTime><consumable>'
             '<manufacturedProduct><manufacturedMaterial><code displayName="Metformin"/></manufacturedMaterial>'
             "</manufacturedProduct></consumable></substanceAdministration></entry>")
    no_start = taken.replace('<effectiveTime><low value="2026"/></effectiveTime>', "")
    long_names = "".join(no_start.replace("Metformin", f"{n} " + "y" * (147 + n)) for n in range(23))
    concern_of = "<entry><act>{0}<entryRelationship><observation{1}>{2}</observation></entryRelationship></act></entry>"
    asthma = '<value displayName="Asthma"/>'
    stated = lambda said: (f'<entryRelationship><observation><code code="33999-4"/><value displayName="{said}"/>'   # noqa: E731
                           "</observation></entryRelationship>")
    none_known = '<participant><participantRole><playingEntity/></participantRole></participant>'
    rows = "".join(f'<tr ID="r{n}"><td>w{n}</td></tr>' for n in range(2))
    noted = "".join(f'<entryRelationship><act><code code="48767-8"/><text>note {n}</text></act></entryRelationship>'
                    for n in range(205))
    deep = "z"
    for n in range(230):
        deep = f"<b>{n} {deep}</b>"
    long_comment = ('<entryRelationship><act><code code="48767-8"/><text><reference value="#d"/></text></act>'
                    "</entryRelationship>")
    coded_agent = ('<participant><participantRole><playingEntity><code code="7980" codeSystem="2.16.840.1.113883.6.88">'
                   + "".join(f'<translation code="{n}" codeSystem="2.16.840.1.113883.6.88"/>' for n in range(60))
                   + "</code></playingEntity></participantRole></participant>")
    out = [
        whole(listed("10160-0", taken.format("") + taken.format(' negationInd="true"') + no_start.format("") * 2)),
        whole(listed("10160-0", long_names.replace("{0}", ""))),
        whole(listed("11450-4", concern_of.format("", "", asthma + stated("Active"))
                     + concern_of.format("", "", asthma + stated("Resolved"))
                     + concern_of.format("", "", asthma + stated("ACTIVE"))
                     + concern_of.format("", ' negationInd="true"', '<effectiveTime value="20260230"/>' + asthma)
                     + concern_of.format('<effectiveTime value="20261301"/>', "", asthma + stated("entered-in-error")))),
        whole(listed("48765-2", concern_of.format("", ' negationInd="true"', "") * 2
                     + concern_of.format("", ' negationInd="true"', none_known)
                     + concern_of.format("", ' negationInd="true"', coded_agent))),
        whole(listed("48765-2", f"<text><table>{rows}</table><content ID=\"d\">{deep}</content></text>"
                     + concern_of.format("", ' negationInd="true"', long_comment + '<text><reference value="#r0"/></text>')
                     + concern_of.format(noted, ' negationInd="true"', ""))),
        whole(listed("48765-2", concern_of.format("", "", coded_agent)
                     + concern_of.format("", ' negationInd="true"', coded_agent.replace('code="7980" codeSystem="2.16.840.1.113883.6.88"', 'displayName="x"')))),
        whole(listed("46240-8", "".join(visited(w) for w in WHO))),
        titled(special()),
    ] + coded_apart()
    return out + edges()


def coded_apart():
    """A medicine with two materials or two consumables, the code on the later one, a type in a letter that Python
    3.12 doesn't assign, and a condition named by spaces alone"""
    named = "<manufacturedMaterial><name>Aspirin</name></manufacturedMaterial>"
    coded = (f'<manufacturedMaterial><code code="6809" codeSystem="{RXNORM}" displayName="Metformin"/>'
             "</manufacturedMaterial>")
    consumable = "<consumable><manufacturedProduct>{0}</manufacturedProduct></consumable>"
    taken = '<entry><substanceAdministration><effectiveTime value="2026"/>{0}</substanceAdministration></entry>'
    lettered = ('<entry><act><entryRelationship><observation><code displayName="ab\u1c89"/>'
                '<value displayName="Asthma"/></observation></entryRelationship></act></entry>')
    blank = ('<entry><organizer><component><observation><value displayName="Asthma"/></observation></component>'
             '<component><observation><value code="  "/></observation></component></organizer></entry>')
    # a relative with no id is keyed by the conditions' codes and names as the entry lists them
    spaced = "".join(f"<component><observation><value{attrs(code=code, displayName=name)}/></observation></component>"
                     for code, name in ((" ", "Asthma  attack"), ("  z9 ", "Gout"), ("b1", "Anaemia"), ("c 2", "  ")))
    return [whole(listed(code, body)) for code, body in [
        ("10160-0", taken.format(consumable.format(named + coded))),
        ("10160-0", taken.format(consumable.format(named) + consumable.format(coded))),
        ("11450-4", lettered),
        ("10157-6", blank),
        ("10157-6", f"<entry><organizer>{spaced}</organizer></entry>"),
    ]]


# two summaries and a family history, each under the other's name too
NAMED = [["importers/ccda/maple-grove-ccd/maple-grove-ccd.xml", "importers/ccda/riverbend-visit/riverbend-visit.xml",
          "family/family-ccda.xml"]]
NAMED += [list(reversed(NAMED[0]))]


def named(paths):
    files = []
    for name, path in zip("abc", paths):
        with open(os.path.join(ROOT, "tests", "fixtures", path), "rb") as f:
            files.append([f"{name}.xml", f.read().decode("utf-8")])
    return answer(files)


def edges():
    """Documents at the edges of what is read of a list"""
    def allergy_of(act="", obs="", negated=True):
        not_ = ' negationInd="true"' if negated else ""
        return f"<entry><act><entryRelationship><observation{not_}>{obs}</observation></entryRelationship>{act}</act></entry>"

    def comment_of(text):
        return f'<entryRelationship><act><code code="48767-8"/><text>{text}</text></act></entryRelationship>'

    def narrative_of(inside):
        return (f'<text><content ID="d">{inside}</content></text>'
                + allergy_of(comment_of('<reference value="#d"/>')))

    def agent_of(inner, extra=""):
        return f"<participant><participantRole><playingEntity><code{extra}>{inner}</code></playingEntity></participantRole></participant>"

    def medicine_of(name, said=None, translations=""):
        text = f"<text>{said}</text>" if said else ""
        return ('<entry><substanceAdministration><effectiveTime><low value="2026"/></effectiveTime>' + text +
                f'<consumable><manufacturedProduct><manufacturedMaterial><code displayName="{name}">{translations}</code>'
                "</manufacturedMaterial></manufacturedProduct></consumable></substanceAdministration></entry>")

    coded = ('<entry><substanceAdministration><effectiveTime value="2026"/><consumable><manufacturedProduct>'
             f'<manufacturedMaterial><code code="1" codeSystem="{RXNORM}" displayName="Flu"><translation code="88" '
             f'codeSystem="{CVX}"/></code></manufacturedMaterial></manufacturedProduct></consumable>'
             "</substanceAdministration></entry>")
    unnamed = ("<entry><organizer><subject><relatedSubject><subject><assignedPerson><name>Riley</name></assignedPerson>"
               '</subject></relatedSubject></subject><component><observation><value displayName="Asthma"/></observation>'
               "</component></organizer></entry>")
    translations = f'<translation code="716186003" codeSystem="{SNOMED}"/>' * 50 + '<translation displayName="Rash"/>'
    return [whole(listed(code, body)) for code, body in [
        # taken without instructions after it was taken with them
        ("10160-0", medicine_of("Aspirin", "daily") + medicine_of("Aspirin") + medicine_of("Aspirin", "nightly")),
        ("10160-0", medicine_of("\u0130bupro" + "\u00df" * 6, "\u0130bupro" + "\u00df" * 6 + ", one a day")),
        ("48765-2", narrative_of(("<i>" + "<b/>" * 49 + "</i>") * 3 + "<i>" + "<b/>" * 47 + "<b>Rash</b></i>")),
        ("48765-2", narrative_of(("<i>" + "<b/>" * 49 + "</i>") * 3 + "<i>" + "<b/>" * 48 + "<b>Rash</b></i>")),
        ("48765-2", narrative_of("<b/>" * 49 + "<b>Rash</b>")),
        ("48765-2", narrative_of("<b/>" * 50 + "<b>Rash</b>")),
        ("48765-2", allergy_of("<entryRelationship><act/></entryRelationship>" * 199 + comment_of("Rash"))),
        ("48765-2", allergy_of("<entryRelationship><act/></entryRelationship>" * 200 + comment_of("Rash"))),
        ("48765-2", allergy_of(comment_of("NKA") * 20 + comment_of("Rash"))),
        ("48765-2", allergy_of(obs=agent_of(translations, ' displayName="x"'))),
        ("48765-2", allergy_of(comment_of("Rash"), agent_of("", ' displayName="NKA"'), negated=False)),
        ("11369-6", coded),
        ("10157-6", unnamed),
    ]]


def lists(text):
    """What of one document's lists is taken back, left out for having no start date, or shares an id"""
    from server.importers import ccda, common
    with common.reading_heard():
        doc = ccda.Doc("a.xml", ccda.load_bytes("a.xml", text.encode("utf-8")))
        out = ccda._Out()
        undated = ccda._meds(doc, out)
        for read in (ccda._problems, ccda._allergies, ccda._immunizations, ccda._family):
            read(doc, out)
    return {"withdrawn": [list(w) for w in out.withdrawn], "undated": list(dict.fromkeys(undated)), "shared": sorted(out.shared)}


def fixture(paths, edition):
    files = []
    for path in paths:
        with open(os.path.join(ROOT, "tests", "fixtures", path), "rb") as f:
            files.append([os.path.basename(path), f.read().decode("utf-8")])
    return answer(files, edition)


def mixtures(seed, count):
    """Made uploads of one to three documents"""
    rng = random.Random(seed)
    for _ in range(count):
        files = [[f"{name}.xml", document(rng)] for name in "abc"[:rng.choice([1, 1, 1, 2, 3])]]
        if len(files) > 1 and rng.random() < 0.3:
            files[1][1] = files[0][1]
        yield files, rng.choice(["server", "server", "phone"])


def lines():
    server()
    out = []
    for paths in FIXTURES:
        for edition in ("server", "phone"):
            out.append(line("fixture", [paths, edition], fixture(paths, edition)))
    for paths in NAMED:
        out.append(line("named", [paths, "server"], named(paths)))
    for text in hand():
        files = [["a.xml", text]]
        out.append(line("parse", [files, "server"], answer(files)))
        out.append(line("lists", [text], lists(text)))
    for files, edition in mixtures(1, 150):
        out.append(line("parse", [files, edition], answer(files, edition)))
    for files, _ in mixtures(2, 30):
        out.append(line("lists", [files[0][1]], lists(files[0][1])))
    return out
