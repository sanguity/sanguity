"""C-CDA importer: the HL7 "download my record" XML most US patient portals offer.

Reads the header encounter and the Results, Vital Signs, Medications, Problems, Allergies, Immunizations, Encounters and
Family History sections of one or more C-CDA documents (CCD summaries or per-visit records) into the data.json shape build.py writes.
Allergies and immunizations take the shape common.allergy and common.immunization give them, which the FHIR importer
and hand entry share (#179); family history (#1134) common.family_member's, one entry of `familyHistory` per Family
History Organizer: the relative (its RoleCode in plain words, and a name where given), each Family History Observation
with its Age At Onset, and whether they have died (sdtc:deceasedInd, or a Family History Death Observation).

Lab series take their canonical names from lab-aliases.json (by LOINC code, then name or alias), so the same test
from different sources lines up; names it doesn't know stay as reported, for the mapping step (#23).
Vitals use the series names build.py gives them, and body weight goes to clinicWeights as it does there.

Standard library only. Documents that declare a DOCTYPE or ENTITY are refused, by the parser reading their prolog,
before they're read into a tree, so entity expansion (billion laughs) and external entities can't happen.
"""
import collections
import hashlib
import itertools
import io
import re
import xml.etree.ElementTree as ET
from datetime import date

from . import common
from .common import comparator, kept_flag, number_text, range_edge, range_text, series_name, value_number

NAME = "ccda"
LABEL = "C-CDA health summary (XML)"

H = "{urn:hl7-org:v3}"
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"
HEAD_BYTES = 8192            # detect() reads at most this much of each file
# one C-CDA larger than this is not read: a C-CDA is parsed whole at about 22 times its size, and import jobs have no
# memory ceiling (#1218: a 60 MB one, from a 371 KB zip, took 1.3 GB); about 25 MB until imports run in a limited child
MAX_BYTES = 25 * 1024 ** 2
# (#1186) nor one with more tags than this: about 100 MB of C-CDA as portals write it (35 to 50 bytes a tag), and a
# tree of a few hundred MB at most, where 40 MB of "<a/>" (from a 40 KB zip) was a tree of 1 GB
MAX_TAGS = 3_000_000
# (#1186) and none whose tree would take more of the server's memory than this, counted as it's built: an element
# about 100 bytes, its attributes about 300 and 64 more each, and each piece of text or tail the parser hands over
# (a line at a time) 80 and its length (a 20 MB C-CDA as portals write it is a tree of 180 MB, estimated 185: about
# 35 MB of it is read). The tags alone didn't bound it: 3,000,000 with an attribute each were 1.2 GB, from a 1 KB
# upload whose zip inside was padded to pass the zip-bomb rule, nor elements and attributes alone: 32 MB of lines
# of text were 768 MB
MAX_TREE = 320 * 1024 ** 2
HEADER_ELEMENTS = 20_000     # a document's header holds a few hundred elements (header_org) ...
HEADER_TREE = 32 * 1024 ** 2  # ... and a few hundred KB of tree

# section templateIds (C-CDA R1.1 / R2.1 roots; the ".1" "entries required" and the plain variant) and LOINC codes
SECTIONS = {
    "results": ({"2.16.840.1.113883.10.20.22.2.3.1", "2.16.840.1.113883.10.20.22.2.3"}, {"30954-2"}),
    "vitals": ({"2.16.840.1.113883.10.20.22.2.4.1", "2.16.840.1.113883.10.20.22.2.4"}, {"8716-3"}),
    "meds": ({"2.16.840.1.113883.10.20.22.2.1.1", "2.16.840.1.113883.10.20.22.2.1"}, {"10160-0"}),
    "problems": ({"2.16.840.1.113883.10.20.22.2.5.1", "2.16.840.1.113883.10.20.22.2.5"}, {"11450-4"}),
    "allergies": ({"2.16.840.1.113883.10.20.22.2.6.1", "2.16.840.1.113883.10.20.22.2.6"}, {"48765-2"}),
    "encounters": ({"2.16.840.1.113883.10.20.22.2.22.1", "2.16.840.1.113883.10.20.22.2.22"}, {"46240-8"}),
    "immunizations": ({"2.16.840.1.113883.10.20.22.2.2.1", "2.16.840.1.113883.10.20.22.2.2"}, {"11369-6"}),   # #179
    "family": ({"2.16.840.1.113883.10.20.22.2.15"}, {"10157-6"}),   # #1134
}
CODE_SYSTEMS = {"2.16.840.1.113883.6.1": "LOINC", "2.16.840.1.113883.6.96": "SNOMED CT", "2.16.840.1.113883.6.90": "ICD-10-CM",
                "2.16.840.1.113883.6.103": "ICD-9-CM", "2.16.840.1.113883.6.88": "RxNorm", "2.16.840.1.113883.6.12": "CPT",
                "2.16.840.1.113883.12.292": "CVX", "2.16.840.1.113883.6.69": "NDC"}
CVX = "2.16.840.1.113883.12.292"
# allergy entry templates (#179): reaction, severity, criticality and status observations
REACTION, SEVERITY, CRITICALITY, ALLERGY_STATUS = ("2.16.840.1.113883.10.20.22.4.9", "2.16.840.1.113883.10.20.22.4.8",
                                                   "2.16.840.1.113883.10.20.22.4.145", "2.16.840.1.113883.10.20.22.4.28")
# a "no known allergies" statement (negationInd) as its kind of allergy says it (SNOMED CT; #1126)
NO_KNOWN = {"416098002": "No known drug allergies", "59037007": "No known drug allergies",
            "414285001": "No known food allergies", "235719002": "No known food allergies"}

VITALS = common.VITALS   # vitals by LOINC: (series name, unit), every importer's (#1102)
WEIGHT_LOINC = "29463-7"

# encounter types: HL7 ActCode codes and the display names portals use
VISIT_TITLES = {"AMB": "Outpatient visit", "IMP": "Hospital admission", "ACUTE": "Hospital admission", "NONAC": "Hospital admission",
                "EMER": "Emergency visit", "Ambulatory": "Outpatient visit", "Inpatient Encounter": "Hospital admission",
                "Inpatient": "Hospital admission", "Emergency": "Emergency visit"}
NOT_A_PERSON = re.compile(r"not in system|^him provider|lab rm\d*|^ach |unknown", re.I)
PROBLEM_STATUS = {"active": "Active", "completed": "Resolved", "aborted": "Inactive", "suspended": "Inactive"}


# ------------------------------------------------------------------ reading files safely

def _head(path, n=HEAD_BYTES):
    try:
        with common.opened(path) as f:
            return f.read(n)
    except OSError:
        return b""


def _text(b):
    """Bytes to text for sniffing: UTF-16 by its byte-order mark, otherwise UTF-8 (lossy)."""
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16", "ignore")
    return b.decode("utf-8", "ignore").lstrip("﻿")


def _score(head):
    t = _text(head)
    if not re.search(r"<(\w+:)?ClinicalDocument\b", t):
        return 0.0
    if "2.16.840.1.113883.10.20.22.1." in t:     # a C-CDA document-level templateId (CCD, discharge summary...)
        return 0.95
    if "urn:hl7-org:v3" in t:                     # CDA, not (visibly) C-CDA: older HITSP C32 and the like
        return 0.6
    return 0.3


def detect(files):
    """How sure we are (0 to 1) that the upload holds a C-CDA document. Reads only the start of each file."""
    best = 0.0
    for rel, path in files.items():
        if rel.lower().endswith((".xml", ".cda", ".ccd", ".ccda", ".txt")) or "." not in rel.rsplit("/", 1)[-1]:
            best = max(best, _score(_head(path)))
    return best


DECLARED = ("{rel} contains a DOCTYPE or ENTITY declaration. Health summaries never need one, and it can be used to "
            "attack the server, so the file was not read.")


def _prolog(rel, raw):
    """Refuse a DOCTYPE or entity declaration (#1535), found by the parser itself as ElementTree's will read the
    document (common.refuse_xml_decls, which OFX 2's reader shares, #1164). A document it can't read is load_bytes's
    to say so."""
    common.refuse_xml_decls(raw, DECLARED.format(rel=rel))


def _refuse(rel, raw):
    """ValueError, in plain language, for what load_bytes won't parse: too large, a DOCTYPE or entity declaration."""
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{rel} is larger than {MAX_BYTES // 1024 ** 2} MB, too large for a health summary.")
    _prolog(rel, raw)
    if raw.count(b"<") > MAX_TAGS:
        raise ValueError(f"{rel} holds more than {MAX_TAGS:,} tags, far more than a health summary does, so it was not "
                         "read.")


def _load(rel, path):
    """Parse one file, refusing anything that declares a DOCTYPE or entities. Raises ValueError in plain language."""
    with common.opened(path) as f:
        raw = f.read(MAX_BYTES + 1)
    return load_bytes(rel, raw)


def _cost(attrs):
    """MAX_TREE's estimate of what an element with these attributes takes."""
    return 100 + (300 + 64 * len(attrs) if attrs else 0)


def _text_cost(text):
    """... and a piece of its text or tail, as the parser hands it over (a line at a time): its string, at 1 or up to
    4 bytes a character."""
    return 80 + len(text) * (1 if text.isascii() else 4)


class _Budget(ET.TreeBuilder):
    """ElementTree's tree builder, refusing a tree that would take more than MAX_TREE bytes, by MAX_TREE's estimate:
    its elements, their attributes and their text."""

    def __init__(self, rel):
        super().__init__()
        self.rel, self.left = rel, MAX_TREE

    def _spend(self, n):
        self.left -= n
        if self.left < 0:
            raise ValueError(f"{self.rel} would take {common.more_memory()} to read than a health summary does "
                             f"(over {MAX_TREE // 1024 ** 2} MB), so it was not read.")

    def start(self, tag, attrs):
        self._spend(_cost(attrs))
        return super().start(tag, attrs)

    def data(self, text):
        self._spend(_text_cost(text))
        return super().data(text)


class _Header(_Budget):
    """_Budget for a document's header alone (header_org): stops at its body's first component, or after
    HEADER_ELEMENTS elements, which no header holds, keeping what it read in .root; held to HEADER_TREE."""

    class Stop(Exception):
        pass

    def __init__(self):
        super().__init__("")
        self.root, self.depth, self.n, self.left = None, 0, 0, HEADER_TREE

    def start(self, tag, attrs):
        self.depth, self.n = self.depth + 1, self.n + 1
        if self.n > HEADER_ELEMENTS or (self.depth == 2 and tag == H + "component"):
            raise self.Stop
        el = super().start(tag, attrs)
        self.root = el if self.root is None else self.root
        return el

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def load_bytes(rel, raw):
    """_load for a document already read into memory (a member of a zip, say): the same refusals, in the same words.
    `rel` names it in messages; pass at most MAX_BYTES + 1 bytes."""
    _refuse(rel, raw)
    try:
        parser = ET.XMLParser(target=_Budget(rel))
        parser.feed(raw)
        root = parser.close()
    except ET.ParseError as e:
        raise ValueError(f"{rel} is not well-formed XML ({e}). The file may be cut short or damaged; "
                         "try downloading it from the portal again.") from None
    except LookupError:   # (as _ofx.read_xml: an encoding nothing here knows)
        raise ValueError(f"{rel} can't be read: it says it's written in a text encoding Sanguity doesn't know.") from None
    if root.tag != H + "ClinicalDocument":
        raise ValueError(f"{rel} is XML but not an HL7 C-CDA ClinicalDocument.")
    return root


def header_org(raw):
    """The organisation a document says it's from (Doc.org), read from its header alone: parsed only up to its body's
    first component, and at most HEADER_ELEMENTS elements of it, held to HEADER_TREE (its text too), so a large
    document costs little memory for it (#1186). "" when it names none or can't be read."""
    try:
        _refuse("", raw)
        target = _Header()
        parser = ET.XMLParser(target=target)
        try:
            for i in range(0, len(raw), 1 << 16):
                parser.feed(raw[i:i + (1 << 16)])
            parser.close()
        except _Header.Stop:
            pass
        root = target.root
        return org_of(root) if root is not None and root.tag == H + "ClinicalDocument" else ""
    except (ValueError, LookupError, ET.ParseError):
        return ""


# ------------------------------------------------------------------ small helpers

def _f(el, path):
    return el.find(path.replace("h:", H)) if el is not None else None


def _all(el, path):
    return el.findall(path.replace("h:", H)) if el is not None else []


def _txt(el):
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def cda_time(v):
    """HL7 TS (YYYYMMDDHHMMSS±ZZZZ, any precision past the year) to an ISO string, as build.py writes them."""
    m = re.match(r"(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(?:\.\d+)?([+-]\d{4})?$", (v or "").strip(), re.ASCII)
    if not m:
        return None
    y, mo, d, hh, mi, ss, tz = m.groups()
    s = f"{y}-{mo or '01'}-{d or '01'}T{hh or '12'}:{mi or '00'}:{ss or '00'}"
    return common.real(s + (f"{tz[:3]}:{tz[3:]}" if tz and hh else ""))   # None for 20260230: not another day (#1360)


def _written(el, which="low"):
    """An element's effectiveTime as the document has it: its value, or its low (or high) bound."""
    for et in _all(el, "h:effectiveTime"):
        if et.get(XSI_TYPE, "").endswith(("PIVL_TS", "EIVL_TS")):   # a dosing frequency, not a date
            continue
        if et.get("value"):
            return et.get("value")
        b = _f(et, "h:" + which)
        if b is not None and b.get("value"):
            return b.get("value")
    return None


def _when(el, which="low"):
    """Time of an element's effectiveTime."""
    return cda_time(_written(el, which))


def _own_time(el, t_org):
    """An observation's time, or its organizer's when it has no date of its own. One whose own date isn't on the
    calendar (20260230) gives None, never the organizer's day: it's left out with the warning (#1360)."""
    t = _when(el)
    if t:
        return t
    for et in _all(el, "h:effectiveTime"):
        if et.get(XSI_TYPE, "").endswith(("PIVL_TS", "EIVL_TS")):
            continue
        if et.get("value") or any(b.get("value") for b in _all(et, "h:low") + _all(et, "h:high")):
            return None   # dated, but not a real day
    return t_org


def _idkey(el):
    """Source key from an entry's first usable <id>: "ccda:<root>^<extension>" (or "ccda:<root>"); None without one."""
    for i in _all(el, "h:id"):
        root, ext = (i.get("root") or "").strip(), (i.get("extension") or "").strip()
        if root and not i.get("nullFlavor"):
            return f"ccda:{root}^{ext}" if ext else f"ccda:{root}"
    return None


def _hkey(*fields):
    """Source key for an entry without an id: a hash of its normalised identifying fields (never of input order)."""
    norm = "\x1f".join(" ".join(str(f if f is not None else "").split()).lower() for f in fields)
    return "ccda:h:" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _clean(x):
    return int(x) if isinstance(x, float) and x.is_integer() and abs(x) < 1e15 else x


def org_of(root):
    """The organisation a document is from: its custodian, else its author's."""
    org = _f(root, "h:custodian/h:assignedCustodian/h:representedCustodianOrganization/h:name")
    if org is None:
        org = _f(root, "h:author/h:assignedAuthor/h:representedOrganization/h:name")
    return _txt(org)


class Doc:
    """One parsed C-CDA: its narrative ID index (for <reference value="#id"/>) and where it came from."""

    def __init__(self, rel, root):
        self.rel, self.root = rel, root
        self.ids = {el.get("ID"): el for el in root.iter() if el.get("ID")}
        self.rows_read, self.act_comments = {}, {}   # (_beside_words)
        self.org = org_of(root)
        self.src = self.org or "C-CDA"

    def ref(self, el):
        """Text of an originalText/text element, following a reference into the narrative when there is one."""
        if el is None:
            return ""
        r = _f(el, "h:reference")
        if r is not None and (r.get("value") or "").startswith("#"):
            target = self.ids.get(r.get("value")[1:])
            if target is not None:
                return _txt(target)
        return _txt(el)

    def name(self, code):
        """Display name of a coded element: displayName, original text, or a translation's displayName."""
        if code is None:
            return ""
        if code.get("displayName"):
            return code.get("displayName").strip()
        ot = self.ref(_f(code, "h:originalText"))
        if ot:
            return ot
        for tr in _all(code, "h:translation"):
            if tr.get("displayName"):
                return tr.get("displayName").strip()
        return ""

    def sections(self, kind):
        roots, codes = SECTIONS[kind]
        for sec in self.root.iter(H + "section"):
            if any(t.get("root") in roots for t in _all(sec, "h:templateId")) or \
                    (_f(sec, "h:code") is not None and _f(sec, "h:code").get("code") in codes):
                yield sec


def _rows(sec):
    """The rows of a section's table, its heading's aside: how many it lists where it has no entries."""
    return sum(1 for tr in sec.iterfind("h:text//h:tr".replace("h:", H)) if _f(tr, "h:td") is not None)


def unread_sections(doc, read=SECTIONS):
    """Counter {title: entries} of the document's sections of kinds other than `read` (SECTIONS' names): what its
    importer leaves out, to be said (sections_said). One with text alone counts 0; one with nothing in it, or that says
    it has no information, isn't listed, nor one with neither a title nor a name for its code."""
    known, n = {id(s) for kind in read for s in doc.sections(kind)}, collections.Counter()
    for sec in doc.root.iter(H + "section"):
        entries, title = len(_all(sec, "h:entry")) or _rows(sec), _txt(_f(sec, "h:title")) or doc.name(_f(sec, "h:code"))
        if id(sec) not in known and title and not sec.get("nullFlavor") and (entries or _txt(_f(sec, "h:text"))):
            n[title[:60]] += entries
    return n


def sections_said(n):
    """Those sections in words: "Notes, Procedures (2 entries)"."""
    names = sorted(n)
    said = [t + (f" ({n[t]} entr{'ies' if n[t] != 1 else 'y'})" if n[t] else "") for t in names[:20]]
    return ", ".join(said) + (f" and {len(names) - 20} more" if len(names) > 20 else "")


def _person(el):
    """A person's name from assignedPerson/name, or the name element itself."""
    n = _f(el, ".//h:assignedPerson/h:name")
    if n is None:
        n = _f(el, ".//h:name")
    if n is None:
        return ""
    parts = [_txt(_f(n, "h:prefix")), *[_txt(g) for g in _all(n, "h:given")], _txt(_f(n, "h:family")), _txt(_f(n, "h:suffix"))]
    return " ".join(p for p in parts if p) or _txt(n)


def whose(root):
    """Notes whose records a document says it holds (common.whose): its recordTarget's name and birth date."""
    p = _f(root, "h:recordTarget/h:patientRole/h:patient")
    born = _f(p, "h:birthTime") if p is not None else None
    common.whose(_person(p) if p is not None else "", born.get("value") if born is not None else "")


# ------------------------------------------------------------------ the importer

class _Out:
    def __init__(self):
        self.events, self.details, self.eid = [], {}, 0
        self.labs, self.panel_votes = {}, collections.defaultdict(collections.Counter)
        self.problems, self.weights, self.warnings = [], {}, []
        self.seen_visits, self.seen_meds, self.seen_problems, self.seen_results = set(), set(), set(), {}
        self.seen_immunizations, self.seen_family, self.family = set(), set(), []
        self.shared, self.withdrawn = set(), []   # ids more than one entry has; entries withdrawn: _withdraw's
        self.keys, self.odd_units = set(), set()   # (what was measured, its unit, when, its value) of those in a unit not known
        self.left_out = 0   # results its lab never made, or took back: counted

    def unique(self, key, *fields):
        """`key`, or (when another record already holds it) a content hash; a numbered suffix only for identical content."""
        if key in self.keys:
            self.shared.add(key)
            key = _hkey(*fields)
        base, n = key, 1
        while key in self.keys:
            n += 1
            key = f"{base}:{n}"
        self.keys.add(key)
        return key

    def add(self, t, kind, title, sub="", detail=None, end=None, key=None, **extra):   # build.py's add(), plus a source key
        if not t:
            return None
        self.eid += 1
        e = {"id": self.eid, "t": t, "k": kind, "title": title, "sub": sub}
        if key:
            e["key"] = self.unique(key, t, kind, title, sub)
        if end:
            e["end"] = end
        e.update({k: v for k, v in extra.items() if v not in (None, "", [])})
        if detail:
            self.details[self.eid] = detail
        self.events.append(e)
        return self.eid

    def series(self, name, unit, loinc=None, code=None, panel=""):
        """The series for a test; `code` is (code system OID, code) when the code isn't LOINC. Named canonically
        when lab-aliases.json knows the test (by LOINC code, then name: common.series_name, #1954), so labs from other
        sources line up."""
        said, name = common.specimen_said(name, panel), series_name(name, loinc, panel)
        apart = said if common.specimen_base(name) else ""   # (in its key: a blood test's of the same code keeps its own)
        s = self.labs.get(name)
        if s is not None and unit and s["unit"] and s["unit"].replace(" ", "").lower() != unit.replace(" ", "").lower():
            name = f"{name} ({unit})"        # same test reported in another unit: its own series, never mixed
            s = self.labs.get(name)
        if s is None:
            s = self.labs[name] = {"unit": unit or "", "pts": [], "txt": [], "loinc": loinc, "code": code, "apart": apart}
        if loinc and not s["loinc"]:
            s["loinc"] = loinc
        if code and not s["code"]:
            s["code"] = code
        return name, s

    @staticmethod
    def series_key(s):
        """"loinc:<code>", else "ccda:<code system>|<code>" (made unique across series in parse())."""
        return f"loinc:{s['loinc']}" if s["loinc"] else f"ccda:{s['code'][0]}|{s['code'][1]}" + (f"|{s['apart']}" if s["apart"] else "") if s["code"] else None


def _value(obs):
    """(number or None, as reported, unit) of an observation's value."""
    v = _f(obs, "h:value")
    if v is None:
        return None, "", ""
    typ = v.get(XSI_TYPE, "").split(":")[-1]
    if typ in ("PQ", "INT", "REAL") or (not typ and v.get("value") is not None):
        raw = v.get("value") or ""
        x = value_number(raw)   # "4.5", "1.2E-3", by the one reader of a number (#870)
        unit = v.get("unit") or ""
        return x, raw, "" if unit == "1" else unit
    if typ == "IVL_PQ":
        lo, hi = _f(v, "h:low"), _f(v, "h:high")
        raw = "".join(s for s in [(">=" + lo.get("value")) if lo is not None and lo.get("value") and (hi is None or not hi.get("value")) else "",
                                   ("<=" + hi.get("value")) if hi is not None and hi.get("value") and (lo is None or not lo.get("value")) else ""])
        unit = (lo if lo is not None else hi).get("unit", "") if (lo is not None or hi is not None) else ""
        return None, raw, unit
    if typ in ("CD", "CE", "CO", "CV"):
        return None, (v.get("displayName") or _txt(_f(v, "h:originalText")) or v.get("code") or ""), ""
    raw = _txt(v)           # ST, ED and anything else: the text as written ("<0.5", "=<5", "4,5", "Negative")
    return value_number(raw), raw, ""


def _range(doc, obs):
    """(low, high, as displayed, edge) from an observation's referenceRange. edge: "<" where a one-sided range leaves
    its limit's edge out (#780), as a high with inclusive="false" does, or a range displayed "<5" beside a high of 5;
    ">" the same for a low (common.range_edge). With no IVL, its text alone ("<5", "<=5", ">60", "3.5-5.1 mmol/L") read
    by common.range_text, the one parser of a range as text (#827)."""
    for rr in _all(obs, "h:referenceRange/h:observationRange"):
        v = _f(rr, "h:value")
        if v is not None:
            lo_el, hi_el = _f(v, "h:low"), _f(v, "h:high")
            lo_s = lo_el.get("value") if lo_el is not None and lo_el.get("nullFlavor") is None else None
            hi_s = hi_el.get("value") if hi_el is not None and hi_el.get("nullFlavor") is None else None
            lo, hi = number_text(lo_s), number_text(hi_s)
            if lo is not None or hi is not None:
                out = (lo_el if lo is not None else hi_el).get("inclusive") == "false" and (lo is None or hi is None)
                op = (">" if lo is not None else "<") + ("" if out else "=")
                txt = f"{lo_s} - {hi_s}" if lo is not None and hi is not None else f"{op}{lo_s if lo is not None else hi_s}"
                shown = doc.ref(_f(rr, "h:text")) or txt
                return lo, hi, shown, range_edge(txt if out else shown, lo, hi)
        txt = doc.ref(_f(rr, "h:text"))
        if txt:   # a range given as its text alone: through the one parser, its edge kept (#827: only "a - b" was read)
            lo, hi, edge = range_text(txt)
            return lo, hi, txt, edge
    return None, None, "", ""


def _flag(obs, x, lo, hi, raw="", edge=""):
    """The result's flag from its interpretation codes by the one rule (common.kept_flag, #817): H or L as the lab
    flagged it ("HH" or "LL" critically); "A" or "AA" (abnormal, no way) by the range, else kept so; unflagged, against the range ("<0.5"
    against a low of 0.5 is low, #752; 5 against "<5" high, #780)."""
    return kept_flag([ic.get("code") for ic in _all(obs, "h:interpretationCode")], x, lo, hi, comparator(raw), edge)


def _told_apart(name, code):
    """(#1954) The LOINC code in a <translation> of a result's own code (not LOINC) that tells its name apart: a name
    lab-aliases.json knows, which that code names otherwise (a urine creatinine, 2161-8, named "Creatinine"), as a
    LOINC code of its own would (common.series_name). Else None, and the result is read by its name and keyed by its
    own code as before: a key that changed would add a document's results again when it's read again, and a match
    remembered for a name is found by the code it was imported with (labmap.lookup). Of several, one the list knows,
    else the first."""
    if code is None or not common.lab_alias().get(name.strip().lower()):
        return None
    codes = [t.get("code").strip() for t in _all(code, "h:translation")
             if t.get("codeSystem") == "2.16.840.1.113883.6.1" and (t.get("code") or "").strip()]
    tr = next((c for c in codes if common.canonical_lab(loinc=c)), codes[0] if codes else None)
    return tr if tr and series_name(name, tr) != series_name(name) else None


_PRINTED_NUMBER = re.compile(rf"(?:{common.BOUNDS})?\s*{common.NUMBER}")
WITHDRAWN = {"aborted", "cancelled", "nullified"}   # an organizer's or a result's statusCode


def _results(doc, out):
    unread = []   # numbers kept as text ("1,250": the document doesn't say what its comma is)
    days = collections.defaultdict(lambda: {"ids": [], "abn": 0, "orders": set(), "n": 0})
    for sec in doc.sections("results"):
        for org in sec.iter(H + "organizer"):
            panel = doc.name(_f(org, "h:code")) or "Lab result"
            obs_list = [o for o in _all(org, "h:component/h:observation")]
            t_org = _when(org)
            rows, abn, t_first = [], 0, None
            for obs in obs_list:
                if WITHDRAWN & {str(st.get("code") or "").lower() for st in (_f(org, "h:statusCode"), _f(obs, "h:statusCode")) if st is not None}:
                    out.left_out += 1   # never made, or taken back: left out, counted
                    continue
                code = _f(obs, "h:code")
                name = doc.name(code) or "?"
                loinc = code.get("code") if code is not None and code.get("codeSystem") == "2.16.840.1.113883.6.1" else None
                loinc = loinc or _told_apart(name, code)
                other = (code.get("codeSystem"), code.get("code")) if code is not None and not loinc \
                    and code.get("codeSystem") and code.get("code") else None
                t = _own_time(obs, t_org)
                x, raw, unit = _value(obs)
                if x is None and not raw:   # (#842) no value of its own: HL7's POS or DET is its text, never a flag
                    raw = common.interpretation_text([ic.get("code") for ic in _all(obs, "h:interpretationCode")])
                lo, hi, rng, edge = _range(doc, obs)
                if not unit and x is not None:      # a string value: the unit may only be written in the range
                    shown, rest = common.range_part(rng)   # "3.5-5.1 mmol/L", "<5 mg/L": by the one parser (#850, #870)
                    unit = rest if shown and re.fullmatch(r"\S+", rest) else ""
                flag = _flag(obs, x, lo, hi, raw, edge)
                if not t:
                    out.warnings.append(f"{doc.rel}: skipped result {name!r} with no date.")
                    continue
                kept = out.seen_results.setdefault((t[:16], name, raw), [])
                # the same result in two documents of one upload: never another test's of its name, by its code or unit
                if any((not a or not b or a == b) and (not u or not unit or u == unit) for a, u in kept for b in [loinc or other]):
                    continue
                kept.append((loinc or other, unit))
                t_first = min(t_first or t, t)
                abn += bool(flag)
                rows.append([name, raw, unit, rng, flag])
                sname, s = out.series(name, unit, loinc, other, panel)
                out.panel_votes[sname][panel] += 1
                if x is not None:
                    s["pts"].append([t, _clean(x), _clean(lo), _clean(hi), flag, raw, doc.src]   # "A" too (#817)
                                    + ([edge] if edge else []))
                elif raw:
                    s["txt"].append([t, raw])
                    if _PRINTED_NUMBER.fullmatch(raw):
                        unread.append(f"{name[:80]} ({raw[:40]!r})")
            if not rows:
                continue
            status = _f(org, "h:statusCode")
            status = {"completed": "Final", "active": "Preliminary"}.get(status.get("code") if status is not None else "", "")
            performer = _person(_f(org, "h:performer")) if _f(org, "h:performer") is not None else ""
            det = {"type": "result", "order": panel, "name": panel, "collected": t_first[:16].replace("T", " "),
                   "resulted": None, "provider": performer or None, "status": status or None, "specimen": None,
                   "lab": doc.org or None, "dx": [], "rows": rows, "report": [], "comments": []}
            sub = " · ".join(x for x in [performer, status, doc.org] if x)
            day = days[t_first[:10]]
            # the organizer is the labitem here (one event per panel), so its id is the key
            pcode = _f(org, "h:code")
            key = _idkey(org) or _hkey(t_first, "labitem", (pcode.get("code") if pcode is not None else None) or panel,
                                       *("|".join(r[:3]) for r in rows))
            day["ids"].append(out.add(t_first, "labitem", panel, sub, det, key=key, abn=abn or None, hidden=1))
            day["abn"] += abn
            day["n"] += len(rows)
            day["orders"].add(panel)
    if unread:
        n, many = len(unread), len(unread) > 1
        out.warnings.append(f"{doc.rel}: {n} value{'s' if many else ''} couldn't be read as a number, so {'they were' if many else 'it was'} "
                            f"kept as text, not charted: {', '.join(unread[:5])}{f' and {n - 5} more' if n > 5 else ''}.")
    for d, day in days.items():     # one visible "lab draw" event per day, linking to that day's results
        first = min((e for e in out.events if e["id"] in day["ids"]), key=lambda e: e["t"])
        out.add(first["t"], "lab", common.lab_day_title(day["n"], doc.org), common.lab_day_sub(sorted(day["orders"])),
                {"type": "labday", "ids": day["ids"]}, abn=day["abn"] or None, src=doc.src,
                key=_hkey(d, "lab", doc.src, *sorted(e["key"] for e in out.events if e["id"] in day["ids"])))


def vital_readings(doc):
    """Each reading in a document's Vital Signs sections, as a dict: "t", "x" (in the series' unit), and either
    "weight": True (x in pounds; None in a unit not known, "unit") or "name", "unit", "loinc" and "raw" (the value as reported, with its unit).
    Readings without a time or a number, and codes VITALS doesn't know, are left out. epic_mychart.py reads its
    visit records (C-CDA) with this too."""
    for sec in doc.sections("vitals"):
        pairs = []      # (observation, its organizer's time): organizers usually carry the time, observations sometimes don't
        for entry in _all(sec, "h:entry"):
            for org in _all(entry, "h:organizer"):
                pairs += [(o, _when(org)) for o in _all(org, "h:component/h:observation")]
            pairs += [(o, None) for o in _all(entry, "h:observation")]
        for obs, t_org in pairs:
            code = _f(obs, "h:code")
            c = code.get("code") if code is not None else None
            t = _own_time(obs, t_org)
            x, raw, unit = _value(obs)
            if not t or x is None:
                continue
            if c == WEIGHT_LOINC:
                lb = common.pounds(x, unit)
                if lb is None:
                    yield {"t": t, "x": None, "weight": True, "unit": unit, "raw": raw}
                elif 1 < lb < 600:   # from 1 lb: a baby's weight too (#196)
                    yield {"t": t, "x": round(lb, 1), "weight": True}
                continue
            v = common.vital(c, x, unit)
            if v is None:
                continue
            name, x, unit_out = v
            yield {"t": t, "x": _clean(x), "name": name, "unit": unit_out, "loinc": c,
                   "raw": raw + (f" {unit}" if unit else "")}


def _vitals(doc, out):
    for v in vital_readings(doc):
        if v.get("weight") and v["x"] is None:
            out.odd_units.add(("weight", v["unit"], v["t"], v["raw"]))
            continue
        if v.get("weight"):
            out.weights.setdefault(v["t"][:16], [v["t"], v["x"], doc.src])
            continue
        sname, s = out.series(v["name"], v["unit"], v["loinc"])
        s["pts"].append([v["t"], v["x"], None, None, "", v["raw"], doc.src])
        out.panel_votes[sname]["Vitals"] += 1


def _withdraw(out, kind, key, name, day, never=False):
    """An entry its record withdraws (nullified, entered in error, or negated: never, said of its name whatever the
    date), so left out: kept in out.withdrawn for a reader of several visits' records, whose older copy goes too."""
    out.withdrawn.append((kind, key, " ".join((name or "").lower().split()), None if never else (day or "")[:10]))


def _nullified(*els):
    return any(_f(el, "h:statusCode") is not None and _f(el, "h:statusCode").get("code") == "nullified" for el in els)


def _in_error(status):
    return " ".join((status or "").replace("-", " ").lower().split()) == "entered in error"


def med_name(doc, sa):
    mat = _f(sa, "h:consumable/h:manufacturedProduct/h:manufacturedMaterial")
    return doc.name(_f(mat, "h:code")) or _txt(_f(mat, "h:name"))


def med_status(sa):
    st = _f(sa, "h:statusCode")
    return {"active": "Active", "completed": "Completed", "aborted": "Discontinued", "suspended": "On hold"}.get(st.get("code") if st is not None else "", "")


def _meds(doc, out):
    """Medications into out; the names of those left out, having no start date (undated_said)."""
    skipped = []   # (#1432) named in the note, so the review says which
    for sec in doc.sections("meds"):
        for sa in sec.iter(H + "substanceAdministration"):
            if sa.get("negationInd") == "true" or _nullified(sa):
                _withdraw(out, "med", _idkey(sa), med_name(doc, sa), _when(sa, "low"))
                continue
            mat = _f(sa, "h:consumable/h:manufacturedProduct/h:manufacturedMaterial")
            code = _f(mat, "h:code")
            name = med_name(doc, sa)
            if not name or (code is not None and code.get("nullFlavor") and not name):
                continue
            t, end = _when(sa, "low"), _when(sa, "high")
            if not t:
                skipped.append(name)
                continue
            instr = doc.ref(_f(sa, "h:text"))
            if not instr:
                for er in _all(sa, "h:entryRelationship/h:act"):
                    if er.get("moodCode") == "INT" or any(x.get("root") == "2.16.840.1.113883.10.20.22.4.20" for x in _all(er, "h:templateId")):
                        instr = doc.ref(_f(er, "h:text"))
                        break
            if instr and instr.lower().startswith(name.lower()):   # some portals start the sig with the drug name
                instr = instr[len(name):].lstrip(" ,;:-") or instr
            status = med_status(sa)
            key = (t[:10], name.lower())   # with its instructions: insulin in the morning and at bedtime are two schedules
            if (*key, instr.lower()) in out.seen_meds or not instr and key in out.seen_meds:
                continue
            out.seen_meds |= {key, (*key, instr.lower())}
            det = {"type": "med", "instructions": instr or None, "status": status or None, "src": doc.src}
            if end and end > t:
                det["end"] = end
            if code is not None and code.get("codeSystem") == "2.16.840.1.113883.6.88" and code.get("code"):
                det["rxnorm"] = code.get("code")
            out.add(t, "med", name, " · ".join(x for x in [instr, status] if x), det,
                    key=_idkey(sa) or _hkey(t, "med", det.get("rxnorm") or name, instr))
    return skipped


def undated_said(where, skipped, unread=False):   # (#1432) named, with what to do ("left out": the review shows such a note open, import-jobs.js)
    """The note of the medicines left out for having no start date (unread: one Sanguity can't read): each name once, the first 20."""
    names = list(dict.fromkeys(skipped))
    one = len(names) == 1
    said = ", ".join(n if len(n) <= 150 else n[:149] + "…" for n in names[:20]) + (f" and {len(names) - 20} more" if len(names) > 20 else "")
    return (f"{where}: left out {said}: {'it has' if one else 'they have'} no start date{' Sanguity can read' if unread else ''}. "
            f"Add {'it' if one else 'them'} under Medications, with the date {'it was' if one else 'each was'} started, to keep {'it' if one else 'them'}.")


def _problem_rows(doc, kind):
    """(observation, concern act) pairs from the Problems or Allergies section."""
    for sec in doc.sections(kind):
        for act in _all(sec, "h:entry/h:act"):
            for obs in _all(act, "h:entryRelationship/h:observation"):
                yield obs, act


def _problems(doc, out):
    for obs, act in _problem_rows(doc, "problems"):
        v = _f(obs, "h:value")
        if obs.get("negationInd") == "true" or _nullified(obs, act):        # "no known problems", or withdrawn
            _withdraw(out, "problem", _idkey(act), doc.name(v), _when(obs) or _when(act), obs.get("negationInd") == "true")
            continue
        if v is None or (v.get("nullFlavor") and not doc.name(v)):
            continue
        name = doc.name(v) or v.get("code") or ""
        if not name:
            continue
        typ = doc.name(_f(obs, "h:code")) or "Problem"
        status = None
        for so in _all(obs, "h:entryRelationship/h:observation"):   # Problem Status observation, where sent
            if _f(so, "h:code") is not None and _f(so, "h:code").get("code") in ("33999-4",):
                status = doc.name(_f(so, "h:value")) or None
        if status is None:
            st = _f(act, "h:statusCode")
            status = PROBLEM_STATUS.get(st.get("code") if st is not None else "", None)
            if status == "Active" and _when(obs, "high"):          # an active concern with a resolved date
                status = "Resolved"
        if _in_error(status):
            _withdraw(out, "problem", _idkey(act), name, _when(obs) or _when(act))
        own = _when(obs)   # (once: each read of an impossible date counts it in the warning)
        p = {"name": name, "type": typ.capitalize() if typ.islower() else typ,
             "date": (own or _when(act) or "")[:10] or None, "status": status, "src": doc.src}
        p.update(common.dated(p["date"], _written(obs if own else act)))
        if v.get("code"):
            p["code"] = v.get("code")
            p["system"] = CODE_SYSTEMS.get(v.get("codeSystem"), v.get("codeSystem"))
        key = (name.lower(), p["date"], (status or "").lower())   # (#1373) two documents may give two statuses: both kept
        if key not in out.seen_problems:
            out.seen_problems.add(key)
            p["key"] = out.unique(_idkey(act) or _hkey(p["date"], "problem", p.get("code") or name),
                                  p["date"], "problem", p.get("code") or name, status)
            out.problems.append(p)


def _has_template(el, root):
    return any(x.get("root") == root for x in _all(el, "h:templateId"))


COMMENT = "2.16.840.1.113883.10.20.22.4.64"   # a comment on an entry (LOINC 48767-8)


def _start(el, most=600):
    """The first `most` characters of an element's words, reading at most 200 elements: a row of the narrative may be any size."""
    out, size, left, todo = [], 0, 200, [(el, False)] if el is not None else []
    while todo and left and size <= most:
        x, after = todo.pop()
        words = (x.tail if after else x.text) or ""
        out.append(words[:most])
        size += len(words)
        if not after:
            left -= 1
            for child in reversed(x[:50]):
                todo += [(child, True), (child, False)]
    return " ".join(" ".join(out).split())[:most]   # (cells and elements apart)


def _words_at(doc, el):
    """The words of a text or originalText element: of the narrative element it refers to (each read once), else its own. Not of a whole table row,
    whose other cells (an onset "Not Indicated") aren't what the entry says."""
    r = _f(el, "h:reference")
    ref = (r.get("value") or "") if r is not None else ""
    if ref.startswith("#") and ref[1:] in doc.ids and doc.ids[ref[1:]].tag != H + "tr":
        if ref not in doc.rows_read:
            doc.rows_read[ref] = _start(doc.ids[ref[1:]])
        return doc.rows_read[ref]
    return _start(el)


def _is_comment(a):
    return _has_template(a, COMMENT) or any(c.get("code") == "48767-8" for c in _all(a, "h:code"))


def _beside_words(doc, obs, act):
    """(#2140) The words an allergy entry holds beside its own, in the places a portal puts them: comments on it or on its concern, its
    reactions' names and text, a further participant's name, and its substance's translations."""
    if act not in doc.act_comments:   # (read once, however many observations the concern holds; enough of them for a note)
        found = (_words_at(doc, _f(a, "h:text")) for a in itertools.islice(act.iterfind(H + "entryRelationship/" + H + "act"), 200) if _is_comment(a))
        doc.act_comments[act] = list(itertools.islice((w for w in found if common.says_more(w)), 20))
    yield from doc.act_comments[act]
    for a in obs.iter(H + "act"):
        if _is_comment(a):
            yield _words_at(doc, _f(a, "h:text"))
    for rel in obs.iter(H + "entryRelationship"):
        for r in _all(rel, "h:observation"):
            if rel.get("typeCode") == "MFST" or _has_template(r, REACTION):
                v = _f(r, "h:value")
                if v is not None:
                    yield v.get("displayName")
                    yield _words_at(doc, _f(v, "h:originalText"))
                yield _words_at(doc, _f(r, "h:text"))
    agent = None
    for n, p in enumerate(_all(obs, "h:participant")):
        entity = _f(p, "h:participantRole/h:playingEntity")
        code = _f(entity, "h:code")
        if not n:
            agent = code
        else:
            yield _start(_f(entity, "h:name"))
            if code is not None:
                yield code.get("displayName")
                yield _words_at(doc, _f(code, "h:originalText"))
    if agent is not None:   # its translations, and its own code where that has no name
        for t in (*([] if agent.get("displayName") else [agent]), *itertools.islice(agent.iter(H + "translation"), 50)):
            yield common.second_code(t.get("displayName"), t.get("code"), CODE_SYSTEMS.get(t.get("codeSystem"), t.get("codeSystem")))


# A negated allergy entry that codes no substance is none known only where each of its words, matched whole, says that or names only a
# class of substance (_CLASS_ONLY): by common.says_more's reading, or one of _NONE_KNOWN's sentences
_ONE_CLASS = (r"(?:substances?|drugs?(?: or medicaments?)?|medications?|medicines?|medicaments?|meds|foods?|medicinal(?: products?)?|medical|pharmaceutical ?/ ?biologic(?:al)? products?|"
              r"environmental(?: agents?)?|seasonal|allergens?)(?: \((?:substance|disorder|finding|situation|product)\))?")
_CLASS = rf"{_ONE_CLASS}(?:(?:, (?:or |and )?| or | and | ?/ ?){_ONE_CLASS}){{0,5}}"
_ALLERGY_WORD = r"(?:allerg(?:y|ies)|intolerances?)"
_TAG = r"(?: \((?:substance|disorder|finding|situation)\))?"
_CLASS_ONLY = re.compile(rf"(?:(?:(?:propensity to )?adverse reactions?|{_ALLERGY_WORD}|allergic disposition)(?: to (?:any )?{_CLASS})?"
                         rf"|{_CLASS}(?: (?:allerg(?:y|ies|ens?)|intolerances?))?){_TAG}", re.I)
_TO = r"(?: to (?:our|my) knowledge| to (?:report|date)| on (?:file|record)| known| reported| recorded| documented| at this time)?"
_NONE_KNOWN = re.compile(
    rf"(?:(?:no|nil|(?:patient )?denies(?: any)?)(?: known| current| active| reported| recorded| documented){{0,3}}(?: {_CLASS})? {_ALLERGY_WORD}"
    rf"(?: to (?:any )?(?:known )?{_CLASS})?{_TO}|nil(?: known)?|not allergic to (?:anything|(?:any )?{_CLASS})|(?:allerg(?:y|ies) )?nk[dfm]?a(?: per (?:the )?patient)?)"
    rf"{_TAG}(?: onset: not (?:indicated|recorded|specified))?", re.I)


def _says_none_known(words):
    """Whether the whole of these words says no more than that none is known."""
    if not common.says_more(words):
        return True
    said = " ".join(common.spelled(words).split()).strip(" .") if len(words) <= 200 else ""
    return bool(_CLASS_ONLY.fullmatch(said) or _NONE_KNOWN.fullmatch(said))


def _negated_words(doc, obs, agent):
    """What a negated allergy entry without a substance code says in its own words: (all of them, each once, bare classes aside; whether
    any says more than that none is known). Its substance's code's and entity's, the observation's value and its text."""
    entity = _f(_f(obs, "h:participant"), "h:participantRole/h:playingEntity")
    v = _f(obs, "h:value")
    found = [agent.get("displayName"), doc.ref(_f(agent, "h:originalText"))] if agent is not None else []
    found += [_txt(_f(entity, "h:name")), _txt(_f(entity, "h:desc"))]
    found += [v.get("displayName"), doc.ref(_f(v, "h:originalText"))] if v is not None else []
    found.append(_words_at(doc, _f(obs, "h:text")))
    words, more = {}, False
    for w in (" ".join((w or "").split()) for w in found):
        if w and not (len(w) <= 200 and _CLASS_ONLY.fullmatch(w.strip(" ."))):
            more = more or not _says_none_known(w)
            words.setdefault(w.casefold(), w[:500])
    return list(words.values()), more


def _allergies(doc, out):
    for obs, act in _problem_rows(doc, "allergies"):
        agent = _f(obs, "h:participant/h:participantRole/h:playingEntity/h:code")
        name = doc.name(agent) or _txt(_f(obs, "h:participant/h:participantRole/h:playingEntity/h:name"))
        if _nullified(obs, act):
            _withdraw(out, "allergy", _idkey(act), name, _when(obs) or _when(act))
            continue
        if obs.get("negationInd") == "true":
            # "no known allergies" (#1126): kept, as the FHIR importer keeps one, when it names no substance (one that
            # does says it isn't an allergy to that substance: neither an allergy nor "none known")
            if agent is not None and agent.get("code") and not agent.get("nullFlavor"):
                _withdraw(out, "allergy", _idkey(act), name, None, True)
                continue
            kind = _f(obs, "h:value")
            said = NO_KNOWN.get(kind.get("code") if kind is not None else "", "No known allergies")
            p = common.allergy(said, status="Active", date=(_when(obs) or _when(act) or "")[:10] or None, src=doc.src)
            p = common.with_note(p, _beside_words(doc, obs, act))
            words, more = _negated_words(doc, obs, agent)
            if more:   # what it means can't be told, so nothing is withdrawn: listed, with all it says before what stands beside
                own = "; ".join(words)[:500]
                p["note"] = own if p.get("note", "") in own else f"{own}; {p['note']}"
            if (key := (said.lower(), p["date"], p.get("note"))) not in out.seen_problems:   # (#2140) one that says more isn't dropped
                out.seen_problems.add(key)
                if more:   # takes no entry's id: what an older one of that id says stays beside it, as in several visits' files read together
                    p["key"] = out.unique(_hkey(p["date"], "allergy", said, p["note"]), p["date"], "allergy", said, said, p["note"])
                else:
                    p["key"] = out.unique(_idkey(act) or _hkey(p["date"], "allergy", said), p["date"], "allergy", said, said)
                out.problems.append(p)
            continue
        if not name:
            continue
        inner = [r for r in obs.iter(H + "observation") if r is not obs and r.get("classCode", "OBS") == "OBS"]
        reactions = [doc.name(_f(r, "h:value")) for r in _all(obs, "h:entryRelationship/h:observation")
                     if r.get("classCode") == "OBS" and _f(r, "h:value") is not None and _has_template(r, REACTION)]

        def said(root):   # #179: the severity, criticality or status observation's value, as recorded
            return next((doc.name(_f(r, "h:value")) for r in inner if _has_template(r, root) and doc.name(_f(r, "h:value"))), "")
        st = _f(act, "h:statusCode")
        status = said(ALLERGY_STATUS) or PROBLEM_STATUS.get(st.get("code") if st is not None else "", "Active")
        agent_code = agent.get("code") if agent is not None and not agent.get("nullFlavor") else None
        own = _when(obs)   # (once, as in _problems)
        p = common.allergy(name, reactions, severity=said(SEVERITY), criticality=said(CRITICALITY), status=status,
                           date=(own or _when(act) or "")[:10] or None, src=doc.src, code=agent_code,
                           system=CODE_SYSTEMS.get(agent.get("codeSystem"), agent.get("codeSystem")) if agent_code else None,
                           written=_written(obs if own else act))
        p = common.with_note(p, _beside_words(doc, obs, act))
        key = (p["name"].lower(), p["date"], p.get("note"))
        if key not in out.seen_problems:
            out.seen_problems.add(key)
            p["key"] = out.unique(_idkey(act) or _hkey(p["date"], "allergy", agent_code or name),
                                  p["date"], "allergy", agent_code or name, p["name"])
            out.problems.append(p)


def _immunizations(doc, out):
    """#179: each immunization given (not refused, not planned) as an "immunization" event (common.immunization)."""
    for sec in doc.sections("immunizations"):
        for sa in _all(sec, "h:entry/h:substanceAdministration"):
            st = _f(sa, "h:statusCode")
            if sa.get("negationInd") == "true" or sa.get("moodCode", "EVN") != "EVN" or \
                    (st is not None and st.get("code") in ("nullified", "cancelled", "aborted")):
                if _nullified(sa) or sa.get("negationInd") == "true":
                    _withdraw(out, "immunization", _idkey(sa), med_name(doc, sa), _when(sa))
                continue
            t = _when(sa)
            prod = _f(sa, "h:consumable/h:manufacturedProduct")
            mat = _f(prod, "h:manufacturedMaterial")
            code = _f(mat, "h:code")
            name = doc.name(code) or _txt(_f(mat, "h:name"))
            if not t or not name:
                continue
            coded = [c for c in ([code] if code is not None else []) + _all(code, "h:translation") if c.get("code")]
            cvx = next((c for c in coded if c.get("codeSystem") == CVX), coded[0] if coded else None)
            if (t[:10], name.lower()) in out.seen_immunizations:   # the same history in two documents
                continue
            out.seen_immunizations.add((t[:10], name.lower()))
            perf = _f(sa, "h:performer")
            dq = _f(sa, "h:doseQuantity")
            reason = [doc.name(_f(o, "h:value")) for o in _all(sa, "h:entryRelationship[@typeCode='RSON']/h:observation")]
            rep = _f(sa, "h:repeatNumber")
            title, sub, det = common.immunization(
                name, doc.src, code=cvx.get("code") if cvx is not None else None,
                system=CODE_SYSTEMS.get(cvx.get("codeSystem"), cvx.get("codeSystem")) if cvx is not None else None,
                dose=rep.get("value") if rep is not None else None,
                amount=" ".join(x for x in [dq.get("value"), dq.get("unit") if dq.get("unit") != "1" else ""] if x) if dq is not None else "",
                route=doc.name(_f(sa, "h:routeCode")), site=doc.name(_f(sa, "h:approachSiteCode")),
                lot=_txt(_f(mat, "h:lotNumberText")), manufacturer=_txt(_f(prod, "h:manufacturerOrganization/h:name")),
                performer=_person(perf) if _f(perf, ".//h:assignedPerson") is not None else "",
                where=_txt(_f(perf, "h:assignedEntity/h:representedOrganization/h:name")),
                status=(st.get("code") or "").capitalize() if st is not None else "", reason="; ".join(x for x in reason if x))
            out.add(t, "immunization", title, sub, det,
                    key=_idkey(sa) or _hkey(t[:10], "immunization", (cvx.get("code") if cvx is not None else None) or name))


SDTC = "{urn:hl7-org:sdtc}"
FAMILY_DEATH, AGE_OBS = "2.16.840.1.113883.10.20.22.4.47", "2.16.840.1.113883.10.20.22.4.31"


def _family(doc, out):
    """#1134: each Family History Organizer (one relative) as an entry of `familyHistory` (common.family_member)."""
    for sec in doc.sections("family"):
        for org in _all(sec, "h:entry/h:organizer"):
            rs = _f(org, "h:subject/h:relatedSubject")
            rc = _f(rs, "h:code")
            if _nullified(org):
                _withdraw(out, "family", _idkey(org), "", None)
                continue
            code = rc.get("code") or "" if rc is not None and rc.get("codeSystem") in (None, common.ROLE_OID) else ""
            person = _f(rs, "h:subject")
            dead = person.find(SDTC + "deceasedInd") if person is not None else None
            deceased = {"true": True, "false": False}.get((dead.get("value") or "") if dead is not None else "")
            conds = []
            for obs in _all(org, "h:component/h:observation"):
                if obs.get("negationInd") == "true":
                    continue
                v = _f(obs, "h:value")
                name = (doc.name(v) or v.get("code") or "") if v is not None else ""
                if not name:
                    continue
                inner = _all(obs, "h:entryRelationship/h:observation")
                age = next((common.age_text(a.get("value"), a.get("unit") or "") for o in inner if _has_template(o, AGE_OBS)
                            for a in [_f(o, "h:value")] if a is not None and a.get("value")), "")
                died = any(_has_template(o, FAMILY_DEATH) for o in inner)
                deceased = True if died else deceased
                conds.append({"name": name, "onset": age, "death": died, "code": v.get("code"),
                              "system": CODE_SYSTEMS.get(v.get("codeSystem"), v.get("codeSystem"))})
            if not conds and deceased is None:
                continue
            rel = common.relation_word(code, doc.name(rc))
            f = common.family_member(rel, conds, name=_person(person) if _f(person, "h:name") is not None else "",
                                     deceased=deceased, src=doc.src, code=code)
            key = _idkey(org) or _hkey("family", code or rel, *sorted(c.get("code") or c["name"] for c in f["conditions"]))
            if key in out.seen_family:   # the same relative's history in two documents
                continue
            out.seen_family.add(key)
            out.family.append({**f, "key": out.unique(key, "family", code or rel)})


def _visit(doc, out, enc):
    """One visit (and, for an admission, a hospital stay) from an encompassingEncounter or an encounter entry."""
    t, end = _when(enc, "low"), _when(enc, "high")
    if not t:
        return
    code = _f(enc, "h:code")
    raw_type = doc.name(code) or ""
    vtype = VISIT_TITLES.get(code.get("code") if code is not None else "", None) or VISIT_TITLES.get(raw_type, raw_type) or "Visit"
    loc = _f(enc, ".//h:healthCareFacility//h:name")
    if loc is None:
        loc = _f(enc, "h:participant[@typeCode='LOC']/h:participantRole/h:playingEntity/h:name")
    where = _txt(loc)
    prov = _f(enc, ".//h:encounterParticipant")
    if prov is None:
        prov = _f(enc, "h:performer")
    who = _person(prov) if prov is not None else ""
    who = "" if NOT_A_PERSON.search(who) else who
    dx = "; ".join(dict.fromkeys(n for n in (doc.name(_f(o, "h:value")) for o in enc.iter(H + "observation")
                                               if _f(o, "h:value") is not None and _f(o, "h:value").get("codeSystem") in CODE_SYSTEMS) if n))
    key = (t[:16], vtype)
    if key in out.seen_visits:
        return
    out.seen_visits.add(key)
    end = end if end and end > t else None
    key = _idkey(enc) or _hkey(t, "visit", (code.get("code") if code is not None else None) or vtype, where)
    if vtype == "Hospital admission":
        nights = (date.fromisoformat(end[:10]) - date.fromisoformat(t[:10])).days if end else 0
        out.add(t, "stay", "Hospital stay" + (f" · {doc.org}" if doc.org else ""),
                f"{where} · {nights} night{'s' if nights != 1 else ''}" if nights else f"{where} · same day",
                {"type": "stay", "admit": t, "discharge": end or t, "where": where, "how": "C-CDA encounter"},
                end=end or t[:10] + "T23:59:00", key=key + ":stay")     # the stay comes from the same encounter
    det = {"type": "visit", "who": who, "where": where, "dx": dx, "src": doc.src, "procs": []}
    if raw_type and raw_type != vtype and raw_type not in VISIT_TITLES:
        det["note"] = f"Recorded as: {raw_type}"
    out.add(t, "visit", vtype, " · ".join(x for x in [who, where, doc.org] if x), det, end=end, key=key)


def _visits(doc, out):
    ee = _f(doc.root, "h:componentOf/h:encompassingEncounter")
    if ee is not None:
        _visit(doc, out, ee)
    for sec in doc.sections("encounters"):
        for enc in _all(sec, "h:entry/h:encounter"):
            _visit(doc, out, enc)


@common.says_impossible_dates
def parse(files):
    """Turn the C-CDA documents in an upload into data.json-shaped records: {"data": {...}, "warnings": [...]}."""
    picked = [(rel, path) for rel, path in sorted(files.items()) if _score(_head(path)) > 0]
    if not picked:
        raise ValueError("No C-CDA document was found. Upload the XML health summary from your patient portal "
                         "(often called \"Download my record\" or a CCD).")
    out, read, errors, unread = _Out(), 0, [], collections.Counter()

    def docs():   # each parsed as it's reached and let go once it's been read (#1186: every tree was kept)
        nonlocal read
        for rel, path in picked:
            try:
                doc = Doc(rel, _load(rel, path))
            except ValueError as e:
                if len(picked) == 1:
                    raise
                errors.append(common.told(rel, str(e)))
                continue
            read += 1
            common.took(rel)
            yield doc
            del doc

    for doc in docs():
        whose(doc.root)
        had = (len(out.events), len(out.problems))
        _visits(doc, out)
        _results(doc, out)
        _vitals(doc, out)
        if undated := _meds(doc, out):
            out.warnings.append(undated_said(doc.rel, undated))
        _problems(doc, out)
        _allergies(doc, out)
        _immunizations(doc, out)
        unread.update(unread_sections(doc))
        fam = len(out.family)
        _family(doc, out)
        # (#968) each record named by its own id says whose it is, where the document says it: its custodian (else its
        # author's organisation), so another clinic's with the same id is told apart (server/preview.py _own_keys), a
        # lab event (an organizer) among them (#970: preview._same_records)
        for x in out.events[had[0]:] + out.problems[had[1]:] + out.family[fam:]:
            if doc.org and x.get("k") != "lab" and str(x.get("key") or "").startswith("ccda:") and ":h:" not in x["key"]:
                x["ver"] = {"source": doc.org}
        if made := _when(doc.root):   # (#2140) the document's own date, as the version of an allergy that says none is known (preview._changed)
            for x in out.problems[had[1]:]:
                if x.get("type") == "Allergy" and common.says_none_known(x):
                    x["ver"] = {**x.get("ver", {}), "at": made}
        del doc   # before the next is parsed
    if not read:
        raise ValueError("None of the C-CDA documents could be read. " + " ".join(errors))
    out.warnings[:0] = errors
    out.warnings += common.withdrawn_said(out.left_out)
    if out.odd_units:
        out.warnings.append(common.units_not_known(out.odd_units))
    if unread:
        out.warnings.append(f"Skipped sections Sanguity doesn't import yet: {sections_said(unread)}.")
    series = []
    for name, s in out.labs.items():
        pts = sorted(s["pts"], key=lambda p: p[0])
        votes = out.panel_votes[name]
        series.append({"name": name, "unit": s["unit"], "panel": votes.most_common(1)[0][0] if votes else "",
                       **({"loinc": s["loinc"]} if s["loinc"] else {}),
                       **({"key": _Out.series_key(s)} if _Out.series_key(s) else {}), "n": len(pts), "pts": pts,
                       "txt": common.text_results(s["txt"])})
    # one code in several units: every one of those series adds "|<unit as reported>" (loinc:2345-7|mg/dL, ...|mmol/L)
    groups = collections.defaultdict(list)
    for s in series:
        if s.get("key"):
            groups[s["key"]].append(s)
    for group in groups.values():
        if len(group) > 1 and len({g["unit"] for g in group}) > 1:
            for g in group:
                g["key"] += f"|{g['unit']}"
    # still shared: two reported names, one code and one unit ("Hemoglobin" and "HGB", both g/dL); each adds "|<name>"
    shared = collections.Counter(s.get("key") for s in series)
    for s in series:
        if s.get("key") and shared[s["key"]] > 1:
            s["key"] += f"|{s['name']}"
    series.sort(key=lambda s: (-s["n"], s["name"]))
    out.events.sort(key=lambda e: e["t"])
    if not (out.events or series or out.problems or out.weights or out.family):
        out.warnings.append("The C-CDA document was read but held no visits, results, vitals, medications, problems, "
                            "immunizations or family history.")
    data = {"events": out.events, "details": out.details, "labs": series, "costs": [], "problems": out.problems,
            "clinicWeights": sorted(out.weights.values())}
    if out.family:
        data["familyHistory"] = out.family
    return {"data": data, "warnings": out.warnings}
