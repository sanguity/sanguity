#!/usr/bin/env python3
"""Make an anonymised copy of a health-records export, to share as a sample for an importer (#34).

    python3 tools/anonymise.py EXPORT [-o OUTPUT] [--seed TEXT] [--jitter PERCENT]
                               [--keep-notes] [--keep-organisations]

EXPORT is a file, a folder or a zip in the formats Sanguity's importers read, or close to them: C-CDA and other
XML, FHIR JSON bundles, resources and NDJSON, Apple Health's export.xml and clinical-records, lab and claims CSV,
insurers' claims JSON, Epic MyChart and CareSpace exports, bank and card statements in OFX or QFX, and QIF files from
money apps. The copy keeps the folders, file and field names, codes, units, values and reference ranges, so it still
imports, and changes:

  - names of people (patients, relatives, clinicians), consistently: the same name gets the same made-up name;
  - names of clinics, hospitals, labs and insurers, keeping words such as "Clinic" or "Pharmacy" (unless
    --keep-organisations);
  - identifiers (record, member, claim and order numbers, SSN-like numbers, NPIs, resource ids), with made-up
    ones of the same shape, the same everywhere they appear;
  - addresses, phone numbers and email addresses;
  - every date, moved back by one random number of whole weeks (the same for the whole run, so order, gaps and
    weekdays stay as they were); birth dates become 1 January of their (moved) year;
  - notes and messages (free text written about the person) replaced with "Text removed." (unless --keep-notes,
    which keeps them with the names, numbers and dates above cleaned out of them);
  - documents (PDFs, pictures, scans) replaced with placeholders; location tracks (workout routes) left out;
  - with --jitter, lab and vital-sign values (and a C-CDA narrative table's measurements) moved by up to that many percent.

It reports what it changed and what it couldn't be sure of. Automated cleaning misses things, free text above all:
open the copy and look it over before sharing it (docs/anonymising-exports.md says what to check).

--seed makes a run repeatable (the same input and seed give the same copy); keep the seed private, since anyone
with it and a guess at the original can check the guess. Without it every run picks a new random key.

Standard library only, and the input is treated as hostile: zip limits (files, sizes, unpack ratio, nesting), no
paths outside the copy, no symbolic links, no XML entity declarations. Nothing is sent anywhere.
Exit status: 0 done, 2 refused (a format it can't clean, or unsafe input), 1 an unexpected error.
"""
import argparse, base64, collections, csv, hashlib, hmac, io, json, os, random, re, secrets, shutil, stat, struct, time
import sys, tempfile, unicodedata, zipfile, zlib
import xml.parsers.expat
from datetime import date, timedelta

# ------------------------------------------------------------------ limits (as the server's uploads; see server/config.py)
MB, GB = 2 ** 20, 2 ** 30
MAX_FILES = 20000          # files in the whole input, zips unpacked
MAX_FILE = 4 * GB          # one file, unpacked
MAX_TOTAL = 16 * GB        # the whole input, unpacked
MAX_RATIO, RATIO_FROM = 200, MB   # a zip member may unpack to at most 200 times its packed size (beyond 1 MB)
MAX_DEPTH = 3              # zips inside zips
MAX_WHOLE = 512 * MB       # JSON, CSV and text files are read whole; XML is streamed
MACOS_FORKS = "__MACOSX/"

REMOVED = "Text removed."
PLACEHOLDER_TEXT = "Document removed by anonymise.py"


class Refused(Exception):
    """The input can't be cleaned (or isn't safe to read): a plain-language reason, exit status 2."""


class Skip(Exception):
    """One file can't be read: it is left out of the copy, with this reason in the report."""


# ------------------------------------------------------------------ word lists

GIVEN = ["Ari", "Blake", "Cam", "Dana", "Eden", "Finley", "Gray", "Harper", "Indy", "Jesse", "Kai", "Lee", "Mika",
         "Noor", "Oakley", "Parker", "Reese", "Sage", "Tatum", "Uma", "Wren", "Yael", "Zion", "Ashton", "Bellamy",
         "Cary", "Devon", "Emery", "Frankie", "Hollis", "Jules", "Kendall", "Lennox", "Marlow", "Nico", "Peyton",
         "Remy", "Sasha", "Teagan", "Lux", "Rio", "Shay", "Toby", "Vic", "Wynn", "Zuri", "Arlo", "Bo", "Cleo", "Dov"]
FAMILY_A = ["Ash", "Bram", "Cal", "Dun", "El", "Fen", "Gar", "Hal", "Ing", "Kel", "Lar", "Mor", "Nor", "Os", "Pen",
            "Ral", "Sel", "Thorn", "Wex", "Yar"]
FAMILY_B = ["by", "croft", "dale", "field", "ford", "gate", "holm", "ley", "more", "stead", "ton", "well", "wick",
            "worth", "bury", "combe", "den", "hurst", "mere", "shaw"]
PLACE_A = ["Alder", "Birch", "Cedar", "Elm", "Hazel", "Larch", "Linden", "Aspen", "Hawthorn", "Holly", "Ivy",
           "Laurel", "Myrtle", "Oak", "Pine", "Sorrel", "Thistle", "Yew", "Bracken", "Fennel"]
PLACE_B = ["brook", "field", "ford", "gate", "haven", "hill", "mead", "mont", "stone", "wood", "crest", "cliff",
           "bank", "marsh", "moor", "ridge", "wold", "holt", "stead", "dene"]

PREFIXES = {"dr", "mr", "mrs", "ms", "mx", "miss", "prof", "sir", "dame", "rev", "fr", "dear"}
CREDENTIALS = {"md", "do", "rn", "np", "pa", "pa-c", "phd", "dds", "dmd", "mbbs", "fnp", "fnp-bc", "aprn", "cnp", "cnm",
               "lpn", "dpm", "pharmd", "lcsw", "dpt", "crna", "arnp", "msn", "bsn", "facp", "facs", "jr", "sr", "ii",
               "iii", "iv", "esq", "od", "pt", "ot", "slp", "rd", "cna", "ma", "mph", "mba", "frcp", "mrcp"}
# words that are never a person's name to replace (they turn up after "Dear", before "MD" and in labels)
STOP = {"patient", "patients", "doctor", "nurse", "team", "staff", "member", "members", "family", "friend", "sir",
        "madam", "all", "care", "clinic", "health", "office", "lab", "labs", "results", "result", "test", "tests",
        "the", "and", "of", "for", "to", "from", "with", "unknown", "none", "null", "provider", "providers",
        "customer", "colleague", "colleagues", "parent", "guardian", "visit", "new", "primary", "your", "my", "our",
        "his", "her", "their", "a", "an", "on", "in", "at", "by", "or", "not", "no", "yes", "is", "was", "be",
        "please", "thank", "thanks", "hello", "hi", "dear", "regards", "sincerely", "mychart", "portal", "message",
        "messages", "letter", "report", "summary", "note", "notes", "record", "records", "chart", "general",
        "medical", "medicine", "hospital", "center", "centre", "department", "service", "services", "group",
        "plan", "insurance", "pharmacy", "laboratory", "imaging", "radiology", "emergency", "urgent", "internal",
        "attending", "physician", "surgeon", "specialist", "on-call", "oncall", "covering", "resident", "fellow",
        "user", "admin", "system", "support", "sample", "fictional", "test", "name", "names", "export"}
ORG_WORDS = {"hospital", "hospitals", "clinic", "clinics", "center", "centre", "centers", "medical", "medicine",
             "health", "healthcare", "care", "lab", "labs", "laboratory", "laboratories", "diagnostics", "imaging",
             "radiology", "pharmacy", "pharmacies", "drug", "drugs", "group", "associates", "partners", "practice",
             "physicians", "specialists", "services", "service", "system", "systems", "network", "institute",
             "university", "college", "foundation", "department", "dept", "unit", "ward", "wing", "office", "inc",
             "llc", "ltd", "pc", "pllc", "llp", "corp", "company", "plan", "plans", "insurance", "insurer", "mutual",
             "mychart", "portal", "ehr", "therapy", "physical", "surgical", "surgery", "oncology", "cardiology",
             "hematology", "haematology", "dermatology", "pediatrics", "paediatrics", "orthopedics", "orthopaedics",
             "neurology", "urology", "gastroenterology", "pulmonology", "rheumatology", "endocrinology", "obstetrics",
             "gynecology", "psychiatry", "family", "internal", "emergency", "urgent", "general", "regional",
             "community", "memorial", "county", "state", "national", "children's", "childrens", "women's", "womens",
             "infusion", "cancer", "heart", "eye", "dental", "dentistry", "vision", "rehab", "rehabilitation",
             "wellness", "reference", "pathology", "nursing", "home", "hospice", "the", "of", "and", "at", "for",
             "main", "north", "south", "east", "west", "suite", "floor", "building", "campus", "outpatient",
             "inpatient", "ambulatory", "primary", "senior", "behavioral", "mental", "sleep", "spine", "vascular",
             "kidney", "dialysis", "transplant", "maternity", "birth", "blood", "bank", "mri", "ct", "x-ray",
             "xray", "ultrasound", "screening", "testing", "specialty", "medicare", "medicaid", "blue", "cross",
             "shield", "health-system", "healthsystem", "hmo", "ppo", "epo", "pos", "advantage", "part", "supplement",
             "prescription", "rx", "mail", "order", "retail", "outlet", "store", "market", "express", "central", "city",
             "metro", "metropolitan", "saint", "st", "mount", "upper", "lower", "greater", "new", "old", "united",
             "american", "international", "global", "premier", "advanced", "integrated", "comprehensive", "quality",
             "first", "choice", "life", "associated", "affiliated", "statewide", "area", "district", "region",
             "branch", "location", "site", "annex", "pavilion", "tower", "plaza"}
ORG_GLUE = {"the", "of", "and", "at", "for", "main", "north", "south", "east", "west"}   # ORG_WORDS that say no kind
STREET_WORDS = {"st", "street", "ave", "avenue", "rd", "road", "ln", "lane", "dr", "drive", "blvd", "boulevard", "ct",
                "court", "way", "pl", "place", "apt", "apartment", "suite", "ste", "unit", "po", "box", "p.o.", "n",
                "s", "e", "w", "ne", "nw", "se", "sw", "north", "south", "east", "west", "hwy", "highway", "pkwy",
                "parkway", "cir", "circle", "ter", "terrace", "trl", "trail", "sq", "square", "floor", "fl", "bldg",
                "building", "rte", "route", "close", "crescent", "row", "green", "gardens", "mews", "flat"}

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
MON = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|"
       r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
YEAR = r"(?:19|20|21)\d\d"

# ------------------------------------------------------------------ patterns for text

DATES = [   # (group name, pattern): every form moves by the run's offset and keeps its own spelling
    ("D1", rf"(?<!\d)(?<!\d\.)(?P<y1>{YEAR})(?P<s1>[-/._])(?P<m1>0?[1-9]|1[0-2])(?P=s1)(?P<d1>0?[1-9]|[12]\d|3[01])(?!\d)"),
    ("D2", rf"(?<!\d)(?<!\d\.)(?P<y2>{YEAR})(?P<m2>0[1-9]|1[0-2])(?P<d2>0[1-9]|[12]\d|3[01])(?P<t2>(?:\d\d){{0,3}}(?:\.\d+)?)(?!\d|\.\d)"),
    # after a hyphen only when a word or a four-digit year is before it ("My_Chart-11-28-2026", the end of
    # "11/28/2026-12/02/2026"), never a run of numbers ("pg 12-13-14", "1-2-3-2026")
    ("D3", rf"(?:(?<![\d/:-])|(?<=[^\d/:-]-)|(?<=(?:19|20|21)\d\d-)|(?<=[A-Za-z]:)|(?<=/\d\d-))(?<!\d\.)(?P<a3>\d{{1,2}})(?P<s3>[/._-])(?P<b3>\d{{1,2}})(?P=s3)(?P<y3>{YEAR}|(?<=/)\d\d)(?![\d/]|\.\d)"),
    ("D8", rf"(?<![A-Za-z\d])(?P<d8>[0-3]?\d)(?P<n8>(?i:{MON}))(?P<y8>{YEAR})(?!\d)"),   # 28Nov2026
    ("D7", rf"(?<![A-Za-z])(?P<n7>(?i:{MON}))(?P<s7>[-_/.])(?P<d7>[0-3]?\d)(?P=s7)(?P<y7>{YEAR})(?!\d)"),
    ("D9", rf"(?<![\d.])(?P<y9>{YEAR})(?P<s9>[-_/.])(?P<n9>(?i:{MON}))(?P=s9)(?P<d9>[0-3]?\d)(?!\d)"),   # 2026-Nov-28
    ("D4", rf"(?<![A-Za-z])(?P<n4>(?i:{MON}))(?P<p4>\.?\s+|[_-])(?P<y4>{YEAR})(?!\d)(?:(?<!-\d\d\d\d)|(?!-\d{{3}}))"),
    ("D5", rf"(?<![A-Za-z])(?P<n5>(?i:{MON}))(?P<p5>\.?\s+)(?P<d5>[0-3]?\d)(?P<o5>(?i:st|nd|rd|th))?(?!\d)"
           rf"(?:(?P<c5>,?\s+)(?P<y5>{YEAR})(?!\d))?"),
    ("D6", rf"(?<![\d.])(?P<d6>[0-3]?\d)(?P<o6>(?i:st|nd|rd|th))?(?P<s6>[\s_/.-])(?P<n6>(?i:{MON}))(?![A-Za-z])"
           rf"(?:(?P<p6>\.?[\s,_-]+|[./])(?P<y6>{YEAR}|\d\d)(?!\d))?(?(y6)|(?![-_]\d{{3}}))"),   # 28 Nov 2026, 28/Nov/2026, 28th November
]
NAMEWORD = r"[A-Z][a-zA-Z'’]*[a-zA-Z](?:-[A-Z][a-zA-Z'’]*)?"
NAMES = rf"{NAMEWORD}(?:\s+(?:[A-Z]\.|{NAMEWORD})){{0,2}}"
CRED = (r"(?:,\s*(?:DO|D\.O\.|PA)|,?\s+(?:MD|M\.D\.|RN|NP|PA-C|PhD|DDS|DMD|MBBS|FNP(?:-BC)?|APRN|CNP|CNM|LPN|DPM|"
        r"PharmD|LCSW|DPT|CRNA|ARNP))(?![A-Za-z])")
LABELS = (r"(?i:patient(?:\s+name)?|name|member(?:\s+name)?|subscriber(?:\s+name)?|guarantor|guardian|spouse|"
          r"emergency\s+contact|contact|provider|physician|doctor|pcp|attending|ordered\s+by|ordering\s+provider|"
          r"referring\s+provider|(?:electronically\s+)?signed\s+by|author|prepared\s+for|export(?:ed)?(?:\s+for)?)")
ID_LABELS = (r"(?i:mrn|medical\s+record(?:\s+(?:number|no\.?|#))?|member(?:\s+(?:id|number|no\.?|#))?|"
             r"subscriber(?:\s+(?:id|number|#))?|account(?:\s+(?:number|no\.?|#))?|acct\.?(?:\s*#)?|"
             r"policy(?:\s+(?:number|no\.?|#))?|group\s+(?:number|no\.?|#)|claim(?:\s+(?:number|no\.?|#|id))?|"
             r"patient\s+id|id|ssn|npi|auth(?:orization)?(?:\s+(?:number|no\.?|#))?|rx(?:\s*(?:number|no\.?|#))?|"
             r"order\s+(?:number|no\.?|#)|accession(?:\s+(?:number|no\.?|#))?|case\s+(?:number|no\.?|#)|"
             r"ref(?:erence)?\s+(?:number|no\.?|#))")
_KINDS = ["Hospital", "Hospitals", "Clinic", "Clinics", "Medical Center", "Medical Centre", "Health", "Healthcare",
          "Laboratory", "Laboratories", "Lab", "Labs", "Pharmacy", "Imaging", "Radiology", "Center", "Centre",
          "Associates", "Partners", "Group", "Practice", "Infirmary", "Diagnostics", "Physicians", "Specialists",
          "Oncology", "Cardiology", "Hematology", "Haematology", "Dermatology", "Neurology", "Urology", "Orthopedics",
          "Pediatrics", "Surgery", "Surgical", "Therapy", "Rehabilitation", "Dental", "Hospice", "Pathology",
          "Dialysis"]
ORG_KINDS = "(?:" + "|".join(k.replace(" ", r"\s+") for k in sorted(_KINDS + [k.upper() for k in _KINDS], key=len,
                                                                     reverse=True)) + r")(?![A-Za-z])"
TEXT_RULES = [
    ("URI", r"(?i:data):[A-Za-z0-9.+/-]*(?:;[A-Za-z0-9=.+-]+)*,[A-Za-z0-9+/=%._~-]*"),   # an inline picture or file
    ("EM", r"(?:(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+|[A-Za-z0-9._%+-]{1,64})@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"),
    ("KPH", None),   # known addresses and other phrases (pass 2 only)
    ("IP", r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\d|\.\d)"),   # IPv4
    ("SSN", r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])"),
    ("PH", r"(?<![\w+])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![\d-])"
           r"|(?<![\w+])\+\d{1,3}(?:[\s.-]?\(?\d{1,4}\)?){2,5}(?![\d-])"),
    # a hyphenated name that runs into a date of other separators ("Visit-Summary-11.28.2026", "scan-2026.11.28",
    # "lab-results-11-28-2026_2"), which the code rule below would take as a whole; the prefix can't backtrack over the
    # splits of a long run of letters and digits (a hex field), so the rule stays linear
    ("HYD", rf"(?<![A-Za-z0-9_-])(?![0-3]?\d-(?i:{MON})-)(?P<hyd_p>(?=[A-Za-z0-9-]*[A-Za-z])(?:[A-Za-z0-9]+-)+)(?P<hyd_d>"
            rf"[0-3]?\d(?P<hyd_s>[._/])(?:[0-3]?\d|(?i:{MON}))(?P=hyd_s){YEAR}(?!\d)"
            rf"|{YEAR}(?P<hyd_t>[._/])(?:[01]?\d|(?i:{MON}))(?P=hyd_t)[0-3]?\d(?!\d)"
            rf"|[0-3]?\d-[0-3]?\d-{YEAR}(?=_)|{YEAR}-[01]?\d-[0-3]?\d(?=_))"),
] + DATES + [
    ("KID", None),   # known identifiers too short for the shapes below (pass 2 only); after the dates, so a
                     # year that is also an identifier ("2026") never takes the head of 2026-11-28
    ("LID", rf"(?<![A-Za-z])(?P<lid_t>{ID_LABELS})(?P<lid_s>\s*[:#]?\s*)(?P<lid_v>(?=[A-Za-z0-9-]*\d)[A-Za-z0-9][A-Za-z0-9-]{{3,}})"),
    ("HON", rf"(?<![A-Za-z])(?P<hon_t>(?:Dr|Mr|Mrs|Ms|Mx|Miss|Prof|Dear|DR|MR|MRS|MS|MISS|PROF|DEAR)\.?\s+)(?P<hon_n>{NAMES})"),
    ("CRD", rf"(?<![A-Za-z])(?P<crd_n>{NAMEWORD}(?:\s+(?:[A-Z]\.|{NAMEWORD})){{1,2}})(?P<crd_t>{CRED})"),
    ("LAB", rf"(?<![A-Za-z])(?P<lab_t>{LABELS}\s*:\s*)(?P<lab_n>{NAMEWORD}(?:,?\s+(?:[A-Z]\.|{NAMEWORD})){{0,3}})"),
    ("ORG", rf"(?<![A-Za-z])(?P<org_n>(?:{NAMEWORD}\s+){{1,3}})(?P<org_k>{ORG_KINDS})"),
    ("IDT", r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*(?![A-Za-z0-9_-])"),
    ("DIG", r"(?<!\d)(?<!\d[.,])\d{7,}(?!\d|[.,]\d)"),   # a full stop or comma after it ends a sentence
    ("KNM", r"(?<![^\W\d_])[^\W\d_][^\W\d_'’]*(?![^\W\d_])"),   # a word, in any script ("José"): replaced if
                                                                  # it's a known name (pass 2)
]
DATE_RE = re.compile("|".join(f"(?P<{n}>{p})" for n, p in DATES))
DATEISH = re.compile(rf"(?i)^\s*(?:\d|[-/.,:+T ]|Z|AM|PM|UTC|GMT|{MON}(?![a-z])|(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*(?![a-z])|st|nd|rd|th)+\s*$")
HL7_TS = re.compile(r"^(?P<y>(?:19|20|21)\d\d)(?:(?P<m>0[1-9]|1[0-2])(?P<d>0[1-9]|[12]\d|3[01])?)?(?P<rest>(?:\d\d){0,3}(?:\.\d+)?(?:[+-]\d{4})?)$")
UNIT_NUMBER = re.compile(r"^\d+(?:\.\d+)?[A-Za-z%/]{1,6}$")
NUMBER = re.compile(r"^(\s*[<>]=?\s*)?(-?)(\d+)(?:([.,])(\d+))?(\s*)$")
WORD = re.compile(r"[A-Za-z][A-Za-z'’]*")
POSSESSIVE = re.compile(r"(.+?)(['’][sS])")


def name_parts(t):
    """[(start, end)] of a token's runs of letters, split where the case changes from lower to upper ("JoséRamírez1"
    -> José, Ramírez) and before the last capital of a run of them ("DOCRobin" -> DOC, Robin); any script."""
    out, start = [], None
    for i, c in enumerate(t):
        if not c.isalpha():
            if start is not None:
                out.append((start, i))
                start = None
            continue
        if start is None:
            start = i
        elif c.isupper() and (t[i - 1].islower() or (t[i - 1].isupper() and i + 1 < len(t) and t[i + 1].islower())):
            out.append((start, i))
            start = i
    if start is not None:
        out.append((start, len(t)))
    return out


LETTERS = re.compile(r"[^\W\d_]{2,}")   # a word of two letters or more, in any script
MARKUP = re.compile(r"<[A-Za-z/!?]")                      # a tag, a comment or a declaration: HTML or XML
COMMENT = re.compile(r"<!--.*?(?:-->|$)", re.S)
XHTML = "http://www.w3.org/1999/xhtml"

# ------------------------------------------------------------------ JSON keys

KEEP_KEYS = {"resourcetype", "system", "code", "unit", "units", "status", "use", "contenttype", "language", "gender",
             "sex", "currency", "comparator", "mode", "intent", "priority", "k", "kind", "type", "category", "cat",
             "ext", "flag", "abn", "interpretationcode", "version", "profile", "url", "resulttype", "claimtype",
             "claimstatus", "contacttype", "specimensdisplay", "loinc", "cpt", "hcpcs", "icd", "icd10", "snomed",
             "rxnorm", "ndc", "valueset", "codesystem", "codesystemname", "lang", "locale", "timezone", "tz"}
KEEP_SUFFIXES = ("code", "codes", "system", "unit", "units", "status", "type", "kind", "currency", "flag")
ID_KEYS = {"mrn", "ssn", "npi", "mbi", "hicn", "medicareid", "medicaidid", "memberid", "membernumber", "memberno",
           "subscriberid", "subscribernumber", "patientid", "personid", "accountnumber", "accountid", "account",
           "acct", "policynumber", "policyid", "groupnumber", "groupid", "claimid", "claimnumber", "claimno",
           "authorizationnumber", "authnumber", "authorizationid", "authorization", "prescriptionnumber", "rxnumber",
           "ordernumber", "orderid", "accessionnumber", "accession", "encounterid", "encounternumber", "visitid",
           "visitnumber", "caseid", "casenumber", "referralid", "identifier", "externalid", "sourceid", "documentid",
           "cardnumber", "licensenumber", "license", "passport", "driverslicense", "insuranceid", "employeeid",
           "userid", "username", "login", "deviceid", "serialnumber", "udi", "mrnnumber", "chartnumber", "taxid",
           "ein", "dea", "deanumber", "nationalid", "nhsnumber", "healthcardnumber", "insurancenumber"}
USER_KEYS = {"by", "changedby", "createdby", "updatedby", "deletedby", "modifiedby", "actor", "createdname",
             "changedname"}   # the account that wrote or changed it (Sanguity's own export: journal, plans, bills)
ID_IF_DIGIT = {"member", "group", "rxgroup", "subscriber", "policy"}   # "member": "482915", but "group": "Dental"
IP_KEYS = {"ip", "ipaddress", "ipaddr", "remoteaddr", "remoteaddress", "remoteip", "clientip", "clientaddress",
           "xforwardedfor", "forwardedfor", "sourceip"}
ID_SUFFIX = re.compile(r"(?:Id|ID|_id|-id|_ID|Number|_number|Num|_num|No|_no)$")
PHONE_KEY = re.compile(r"(?i)phone|telephone|^tel$|mobile|^cell|fax|pager")
EMAIL_KEY = re.compile(r"(?i)e-?mail")
BIRTH_KEY = re.compile(r"(?i)birth|dob$|^dob|^born")
BIRTH_DAY_KEY = re.compile(r"dob|dateofbirth|birthdate|birthtime|birthday|born|^birth$|birthts|birthepoch|birthms|"
                           r"birthunix|birthstamp")   # a key that names the day
NOT_BIRTH_DAY = re.compile(r"year|age|order|weight|count|place|name|number|no$|id$")
DATE_KEY = re.compile(r"(?i)date|time|instant|^dt$|when|period|start|end|issued|created|updated|recorded|"
                      r"written|authored|onset|abatement|collected|received|exported|built|^d$|^t$|^at$|^ts$|^changed$|"
                      r"admit|discharge")
NOT_TIME_KEY = re.compile(r"(?i)size|bytes|length|count|amount|total|balance|price|cost|charge|paid|steps|distance|"
                          r"energy|duration|calories|value|reading|quantity|zip|postal")
EPOCH = (946684800, 4102444800)   # seconds from 2000 to 2100: a number in this range (or its ms) is taken for a time
STREET_KEY = re.compile(r"(?i)^(?:address|addr|street|streetaddress|address[_ ]?line\d?|line\d?|address\d)$")
CITY_KEY = re.compile(r"(?i)^(?:city|town|district|county|municipality|locality|suburb)$")
POSTAL_KEY = re.compile(r"(?i)^(?:zip|zipcode|zip_code|postal|postalcode|postal_code|postcode)$")
PERSON_NAME_KEYS = {"firstname", "lastname", "middlename", "givenname", "familyname", "surname", "maidenname",
                    "mothersmaidenname", "nickname", "preferredname", "legalname", "holder", "policyholder",
                    "cardholder", "insured"}
PERSON_LISTS = {"familyentries", "familyhistory", "requests"}   # Sanguity's own: a relative's, a records request's
NAME_GLUE = {"maiden", "name", "nee", "née", "born", "formerly", "aka", "known", "as", "also", "previously", "birth",
             "alias", "legal", "preferred", "former"}   # words around a name in a name field, kept
EITHER_KEYS = {"fullname", "patientname", "membername", "subscribername", "providername", "orderprovidername",
               "authorname", "sendername", "recipientname", "doctorname", "physicianname", "prescribername",
               "clinicianname", "nursename", "guarantorname", "who", "doctor", "physician", "provider", "prescriber",
               "orderingprovider", "referringprovider", "attendingprovider", "renderingprovider", "author", "sender",
               "recipient", "pcp", "signedby", "orderedby", "performedby", "enteredby", "prov", "attending",
               "authorizedby", "resultedby", "reviewedby", "contactname", "emergencycontact", "nextofkin", "patient"}
ORG_KEYS = {"where", "location", "facility", "department", "clinic", "hospital", "practice", "pharmacy",
            "laboratory", "insurer", "ins", "payer", "payor", "organization", "organisation", "org", "custodian",
            "site", "facilityname", "locationname", "departmentname", "clinicname", "hospitalname", "practicename",
            "pharmacyname", "laboratoryname", "insurername", "payername", "payorname", "organizationname",
            "organisationname", "orgname", "sitename", "employer", "employername", "vendor", "company",
            "performinglab", "resultinglab", "performinglabname"}
PERSON_HINT = re.compile(r"(?i)^(?:users?|authors?|senders?|recipients?|from|to|providers?|practitioners?|"
                         r"performers?|requester|recorder|asserter|prescriber|participants?|individual|attender|"
                         r"doctors?|physicians?|clinicians?|careteam|patient|subject|beneficiary|subscriber|"
                         r"policyholder|guarantor|contacts?|emergencycontact|guardian|relatedperson|employees?|staff|"
                         r"nurses?|orderingprovider|renderingprovider|referringprovider|attendingprovider|pcp|signer|"
                         r"verifier|enterer|informant|members?|people|persons?|caregivers?|generalpractitioner|"
                         r"emergency)$")
ORG_HINT = re.compile(r"(?i)^(?:departments?|organi[sz]ations?|orgs?|facility|facilities|locations?|sites?|"
                      r"resultinglab|performinglab|laborator(?:y|ies)|clinics?|hospitals?|practices?|pharmac(?:y|ies)|"
                      r"payors?|payers?|insurers?|insurance|custodian|serviceprovider|managingorganization|assigner|"
                      r"vendors?|employer|servicelocation)$")
PERSON_RT = {"Patient", "Practitioner", "RelatedPerson", "Person"}
ORG_RT = {"Organization", "Location", "HealthcareService", "InsurancePlan", "Endpoint", "OrganizationAffiliation"}
NOTE_KEYS = {"body", "bodyhtml", "bodytext", "html", "note", "notes", "comment", "comments", "remark", "remarks",
             "narrative", "impression", "conclusion", "contentasstring", "contentashtml", "findings", "history",
             "message", "messagebody", "messagetext", "letter", "lettertext", "subject", "div", "notetext",
             "clinicalnotes", "progressnote", "freetext", "patientinstruction", "summarytext", "addendum"}
NOTE_CTX = {"note", "notes", "comment", "comments", "providercomments", "addenda", "addendum", "annotation",
            "annotations", "narrative", "impression", "findings", "messages", "remarks",
            "lines"}   # the lines typed on Sanguity's emergency card
VALUE_KEYS = {"value", "numericvalue", "resultvalue", "result", "valuenumeric", "measurement", "reading"}
NOT_VALUE_CTX = re.compile(r"(?i)range|amount|balance|billed|paid|pays|charge|cost|price|responsibility|allowed|"
                           r"deductible|copay|coinsurance|adjudication|total|benefit|owe|liability|limit|low|high")

# ------------------------------------------------------------------ Sanguity's own export: a rule for every field
# What Sanguity writes into data.json and settings.json besides the records (server/export.py), field by field. A
# field named here is cleaned by its rule; one that isn't has no rule, its words are removed and the report names it,
# so a part a later version adds never passes into a shared copy unread. tests/test_anonymise.py fails when the export
# gains a section, a field or a setting that has no rule here.
#
#   keep      as it is: a number, a switch, a choice from a fixed list, a code of a few letters
#   date      a day, a time of day or a Unix time, moved with every other date
#   account   the name of an account on the install: a made-up one, the same everywhere
#   person / org / either   a name, with every word of it replaced (either: a person or an organisation)
#   label     words someone chose for a tag, a group or a rule: each word replaced by one made-up word, the same word
#             the same way everywhere, so what names a tag still names it
#   note      what someone wrote about the person (a question, an answer, a note, where a paper is kept): replaced
#             with "Text removed." (with --keep-notes, kept cleaned of the names, numbers and dates found)
#   term      a name of a medicine, a symptom, a condition or a record: kept, cleaned like any free text
#   ref       a key naming a record or a document: cleaned as the same key is where it comes from
#   id, phone, path   an identifier, a phone number, a file's name in the copy
#   general   the rules for imported records, which these parts are too (corrections)
# A tuple is one rule for each place of a list ([place, value]); ("each", rule) a list of those; ("map", rule) an
# object of any keys.
_WHO = {"id": "keep", "rev": "keep", "by": "account", "at": "date", "changed": "date", "changed_by": "account"}
_AMOUNT = {"amount": "keep", "unit": "term"}
OWN = {
    "journal": {**_WHO, "kind": "keep", "t": "date", "title": "term", "severity": "keep", "note": "note", "med": "term",
                "where": "term", "group": "label", "mood": "keep", "energy": "keep",
                "photos": {"id": "keep", "alt": "note", "type": "keep", "bytes": "keep", "spot": "keep", "file": "path"}},
    "reminders": {**_WHO, "med": "term", "name": "term", "times": "keep", "amounts": _AMOUNT, "days": "keep",
                  "from": "date", "until": "date", "tz": "keep", "on": "keep", "paused": "keep", "asneeded": "keep",
                  "dose": _AMOUNT},
    "doses": {**_WHO, "med": "term", "name": "term", "t": "date", "status": "keep", "note": "note", "slot": "keep",
              "amount": "keep", "unit": "term", "asneeded": "keep"},
    "medEntries": {**_WHO, "key": "ref", "own": "keep", "hidden": "keep", "name": "term", "strength": "term",
                   "dose": "term", "route": "term", "start": "date", "stop": "date", "status": "term",
                   "prescriber": "either", "note": "note", "reason": "note",
                   "again": {"from": "date", "to": "date", "reason": "note"}},
    "supply": {**_WHO, "med": "term", "name": "term", "usual_days": "keep", "usual_qty": _AMOUNT,
               "counts": {"day": "date", **_AMOUNT}, "lead": "keep", "remind": "keep", "off": "keep"},
    "costPlans": {**_WHO, "start": "date", "deductible": "keep", "oop": "keep", "familyDeductible": "keep",
                  "familyOop": "keep"},
    "costBills": {**_WHO, "service": "date", "provider": "org", "amount": "keep", "due": "date", "claim": "ref",
                  "file": "ref"},
    "familyEntries": {**_WHO, "key": "ref", "own": "keep", "hidden": "keep", "relation": "term", "name": "person",
                      "conditions": {"name": "term", "onset": "term"}, "deceased": "keep", "deathAge": "term",
                      "note": "note"},
    "insurance": {**_WHO, "name": "org", "member": "id", "group": "id", "phones": {"label": "term", "number": "phone"},
                  "kind": "keep", "order": "keep", "holder": "person", "relation": "keep", "start": "date",
                  "end": "date", "rxbin": "id", "rxpcn": "id", "rxgroup": "id", "payer": "id", "website": "note",
                  "years": "date", "payers": "org", "card": "keep", "appeals": "keep", "front": "path", "back": "path"},
    "followups": {**_WHO, "text": "note", "about": {"title": "term", "t": "date", "id": "keep"}, "done": "keep",
                  "done_at": "date", "due": "date", "said": "keep", "from": "date",
                  "show_for": {"id": "keep", "name": "account"}},
    "requests": {**_WHO, "to": "either", "rule": "keep", "how": "keep", "format": "keep", "sent": "date",
                 "status": "keep", "extended": "keep", "name": "person", "kinds": "note", "note": "note",
                 "received": "date", "days": "keep", "ext_days": "keep", "from": "date", "until": "date",
                 "due": "date", "due_first": "date", "due_ext": "date", "rule_words": "keep",
                 "show_for": {"id": "keep", "name": "account"}},
    "appeals": {**_WHO, "of": "keep", "claim": "ref", "bill": "keep", "rule": "keep", "level": "keep",
                "status": "keep", "care": "keep", "days": "keep", "outcome": "keep", "denied": "date", "filed": "date",
                "decided": "date", "prev": "keep", "amount": "keep", "ref": "id", "note": "note"},
    "prep": {**_WHO, "appt": {"ident": "ref", "t": "date", "title": "term", "who": "either", "where": "org"},
             "visit": {"t": "date", "title": "term"}, "done": "keep", "done_at": "date",
             "items": {**_WHO, "kind": "keep", "text": "note", "answer": "note", "state": "keep", "followup": "keep",
                       "carried_from": "keep",
                       "ref": {"id": "keep", "name": "term", "unit": "keep", "d": "date"}}},
    "docCatalog": {"key": "ref", "kind": "keep", "keyKind": "keep", "from": "either", "tags": "label", "note": "note",
                   "kept": "note", "filed": "keep",
                   "suggest": {"date": "date", "title": "note", "from": "either"},
                   "ruled": {"kind": ("keep", "keep"), "from": ("keep", "either"), "tags": ("each", ("label", "keep"))}},
    "docTags": {"name": "label", "colour": "keep"},
    "docLinks": {"doc": "ref", "rec": {"type": "keep", "key": "ref", "id": "keep"}, "state": "keep", "gone": "keep"},
    "docRules": {"match": "keep", "field": "keep", "words": "label", "tags": "label", "kind": "keep",
                 "from": "either", "on": "keep"},
    "corrections": {k: "general" for k in ("edits", "same", "marks", "labmaps", "refiled", "look", "columns", "units")},
}
# settings.json (profile settings, nested by their dotted name): each setting's rule. A setting not named has none.
SETTINGS_RULES = {
    "overview.keyLabs": "term", "trends.defaultLabs": "term", "overview.homeTiles": "keep", "summary.ticked": "keep",
    "tabs": "keep", "ranges.overrides": "general", "labNicknames": ("map", "label"), "sources": ("map", "label"),
    "visitWorkouts": {"match": "pattern", "regex": "keep", "name": "label", "minutes": "keep"},
    "milestones": {"date": "date", "label": "label", "primary": "keep"},
    "trends.views": {"name": "label", "labs": "term", "default": "keep"},
    "person.birthDate": "general", "person.sex": "keep", "person.heights": "general", "person.maxHr": "keep",
    "person.dueDate": "general", "person.bloodType": "keep", "person.contacts": "general", "emergency.card": "general",
    "person.targets": "general", "costs.taxStart": "keep", "costs.paymentChoices": ("map", ("map", "label")),
    "journal.groups": {"name": "label", "symptoms": "term"}, "meds.refillLead": "keep",
    "keyDocs": ("map", {"kind": "keep", "kept": "note"}),
    "ranges.birthDate": "general", "ranges.sex": "keep",   # the names an older settings.json gives person.*
    # the units whoever made the export saw, beside the profile's settings: each a choice from a fixed list
    "_display.units.lab": "keep", "_display.units.weight": "keep", "_display.units.temperature": "keep", "_display.units.height": "keep",
}
# What the export writes as files (server/export.py ALLOWED): each by the rule that applies to it
FILE_RULES = {
    "data.json": "records and the profile's own parts: OWN's rules for the parts, the general rules for the records",
    "settings.json": "SETTINGS_RULES",
    "README.txt": "text removed (it names the profile and who exported it)",
    "activity.json": "left out",
    "prep/only-me.json": "left out: one person's own questions and notes",
    "watch/daily.json": "the general rules (a watch's summary)",
    "watch/ecg/*.json": "the general rules (an ECG's samples)",
    "cycle/cycle.json": "the general rules (cycle records)",
    "documents/*": "replaced with placeholders (HTML records: the general rules for text)",
    "uploads/*": "each file by its own kind, as any export",
    "journal/photos/*": "replaced with placeholders",
    "insurance/*": "replaced with placeholders",
}
ONLY_ME = re.compile(r"(?:^|/)prep/only-me\.json$")   # one person's own Only me visit prep, which no copy carries

# ------------------------------------------------------------------ CSV headers

CSV_BIRTH = re.compile(r"(?i)(?<![a-z])dob|dob(?![a-z])|birth|geburt")
CSV_DATE = re.compile(r"(?i)date|datum|fecha|time|when|collected|drawn|reported|resulted|period|service|\bdos\b|"
                      r"admit|discharge|visit|day|issued|received|from|through|thru")
CSV_PHONE = re.compile(r"(?i)phone|\btel\b|mobile|\bcell\b|fax")
CSV_EMAIL = re.compile(r"(?i)e-?mail")
CSV_STREET = re.compile(r"(?i)address|street|\baddr\b")
CSV_CITY = re.compile(r"(?i)\bcity\b|\btown\b|county")
CSV_POSTAL = re.compile(r"(?i)\bzip|postal|postcode")
CSV_ID = re.compile(r"(?i)\bmrn\b|\bssn\b|\bnpi\b|\bid\b|identifier|number|\bno\b\.?|#|account|\bacct\b|^member$|"
                    r"policy|accession|prescription|\brx\b")
CSV_NOT_PERSON = re.compile(r"(?i)test|lab|analyte|component|drug|medication|panel|procedure|service|product|item|"
                            r"code|description|order(?!ed)")
CSV_PERSON = re.compile(r"(?i)patient|provider|doctor|physician|prescriber|ordered by|ordering|clinician|author|"
                        r"attending|referring|nurse|member name|subscriber|guarantor|first name|last name|full name|"
                        r"^name$|staff|signed|performed by|rendering|"
                        # (#1240.1) a card's, a bank's and an insurer's downloads: who paid, who was paid, who for
                        r"card\s*member|card\s*holder|account\s*holder|primary\s*member|family\s*member|paid\s+to|"
                        r"pay\s+to|payee|recipient|sender|seen\s+by|treated\s+by|^\s*for\s*$|dependent|beneficiary|"
                        r"insured|spouse")
CSV_ORG = re.compile(r"(?i)facility|location|clinic|hospital|pharmacy|laboratory|^lab$|performing lab|department|"
                     r"practice|\bsite\b|insurer|payer|payor|plan name|organi[sz]ation")
CSV_VALUE = re.compile(r"(?i)^\s*(?:value|result|results|wert|ergebnis|resultat|valeur|reading|measurement|"
                       r"numeric value|result value|valor)\s*$")
CSV_NOTE = re.compile(r"(?i)comment|note|remark|narrative|message|\btext\b")

# ------------------------------------------------------------------ files

XML_EXT = {".xml", ".cda", ".ccd", ".ccda", ".xsl", ".xslt"}
JSON_EXT = {".json", ".fhir"}
NDJSON_EXT = {".ndjson", ".jsonl"}
CSV_EXT = {".csv", ".tsv", ".tab", ".psv"}
TEXT_EXT = {".txt", ".text", ".md", ".html", ".htm", ".xhtml", ".ics", ".vcf", ".log", ".rst"}
PDF_EXT = {".pdf"}
IMAGE_EXT = {".png": "png", ".gif": "gif", ".jpg": "jpeg", ".jpeg": "jpeg", ".jpe": "jpeg"}
OTHER_DOC_EXT = {".tif", ".tiff", ".heic", ".heif", ".bmp", ".webp", ".doc", ".docx", ".odt", ".rtf", ".xls",
                 ".xlsx", ".ods", ".ppt", ".pptx", ".dcm", ".dicom", ".mp4", ".mov", ".m4a", ".mp3", ".wav", ".avi",
                 ".svg", ".eml", ".msg"}
LOCATION_EXT = {".gpx", ".kml", ".kmz", ".geojson"}
ARCHIVE_EXT = {".tar", ".gz", ".tgz", ".7z", ".rar", ".bz2", ".xz", ".zst"}
RECORDS = {"xml", "json", "ndjson", "csv", "text", "ofx", "qif"}   # kinds that hold records the tool can clean


def _pdf(text=PLACEHOLDER_TEXT):
    """A one-page PDF that says the document was removed."""
    content = b"BT /F1 14 Tf 72 720 Td (" + text.encode("ascii") + b") Tj ET"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def _png():
    """A 1 x 1 grey PNG."""
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xc8")) + chunk(b"IEND", b""))


def _jpeg():
    """An 8 x 8 grey baseline JPEG: one quantisation table, one Huffman code each for DC 0 and end-of-block."""
    seg = lambda marker, body: b"\xff" + marker + struct.pack(">H", len(body) + 2) + body
    return (b"\xff\xd8"
            + seg(b"\xdb", b"\x00" + b"\x01" * 64)
            + seg(b"\xc0", b"\x08\x00\x08\x00\x08\x01\x01\x11\x00")
            + seg(b"\xc4", b"\x00\x01" + b"\x00" * 15 + b"\x00")
            + seg(b"\xc4", b"\x10\x01" + b"\x00" * 15 + b"\x00")
            + seg(b"\xda", b"\x01\x01\x00\x00\x3f\x00")
            + b"\x3f\xff\xd9")


GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00"
       b",\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")
PLACEHOLDERS = {"pdf": _pdf, "png": _png, "jpeg": _jpeg, "gif": lambda: GIF,
                "xml": lambda: f'<?xml version="1.0" encoding="UTF-8"?>\n<removed>{PLACEHOLDER_TEXT}</removed>\n'.encode()}


def media_kind(content_type):
    """"pdf", "png", "jpeg", "gif", "xml", "text" or None for a MIME type. An XML document (a C-CDA, a FHIR resource
    as XML) is replaced as a document: the rules for notes would keep its elements and attributes, and the records in
    them, as they were."""
    ct = content_type.split(";")[0].strip().lower() if isinstance(content_type, str) else ""   # (#1530) only a string
    if ct == "application/pdf":
        return "pdf"
    if ct in ("image/png", "image/jpeg", "image/jpg", "image/gif"):
        return {"image/png": "png", "image/gif": "gif"}.get(ct, "jpeg")
    if ct in ("application/xml", "text/xml") or (ct.endswith("+xml") and ct != "application/xhtml+xml"):
        return "xml"
    if ct.startswith("text/") or ct in ("application/json", "application/xhtml+xml", "application/fhir+json"):
        return "text"
    return None


# ------------------------------------------------------------------ paths and zips

_DRIVE = re.compile(r"^[A-Za-z]:")


def clean_path(path):
    """A relative path inside the export, normalised, or Refused: no absolute paths, "..", drive letters,
    backslashes or control characters (as server/uploads.py's clean_path)."""
    if not isinstance(path, str) or not path.strip():
        raise Refused("A file in the export has no name.")
    if "\\" in path or any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise Refused(f"Not allowed in a file name: a backslash or a control character ({path[:200]!r}).")
    path = unicodedata.normalize("NFC", path)
    if path.startswith("/") or _DRIVE.match(path):
        raise Refused(f"The export holds an absolute path ({path[:200]!r}), which isn't allowed.")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if not parts:
        raise Refused("A file in the export has no name.")
    if ".." in parts:
        raise Refused(f"A path in the export goes up a folder with .. ({path[:200]!r}), which isn't allowed.")
    if len(path) > 1024 or len(parts) > 32 or any(len(p.encode("utf-8")) > 255 for p in parts):
        raise Refused(f"A path in the export is too long ({path[:200]!r}).")
    return "/".join(parts)


class Budget:
    def __init__(self):
        self.files, self.bytes = MAX_FILES, MAX_TOTAL

    def take(self, n_files=0, n_bytes=0):
        self.files -= n_files
        self.bytes -= n_bytes
        if self.files < 0:
            raise Refused(f"The export holds more than {MAX_FILES} files, more than this tool reads.")
        if self.bytes < 0:
            raise Refused(f"The export is more than {MAX_TOTAL // GB} GB unpacked, more than this tool reads.")


def unzip(zpath, dest, budget, name):
    """Unpack the zip at zpath into dest, refusing symbolic links, password-protected members, unsafe paths,
    clashing names and members that unpack to far more than their size. Returns {rel: abs path}."""
    out, seen, folders = {}, set(), set()
    try:
        zsize = os.path.getsize(zpath)
        with zipfile.ZipFile(zpath) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir() and not i.filename.startswith(MACOS_FORKS)]
            budget.take(n_files=len(infos))
            for i in infos:
                if stat.S_ISLNK(i.external_attr >> 16):
                    raise Refused(f"{name} holds a symbolic link ({i.filename[:200]}), which isn't allowed.")
                if i.flag_bits & 0x1:
                    raise Refused(f"{name} is password-protected. Unzip it yourself, then run this on the folder.")
                try:
                    rel = clean_path(i.filename)
                except Refused as e:
                    raise Refused(f"{name}: {e}") from None
                cf = rel.casefold()
                parents = {cf.rsplit("/", i)[0] for i in range(1, cf.count("/") + 1)}
                if cf in seen or cf in folders or parents & seen:
                    raise Refused(f"{name}: {rel} clashes with another file in it (the same name, or a file named "
                                  "like a folder).")
                seen.add(cf)
                folders |= parents
                path = os.path.join(dest, *rel.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                denom, n = max(min(i.compress_size, zsize), 1), 0
                with zf.open(i) as src, open(path, "xb") as dst:
                    while piece := src.read(MB):
                        n += len(piece)
                        if n > MAX_FILE:
                            raise Refused(f"{name}: {rel} is more than {MAX_FILE // GB} GB unpacked.")
                        if n > RATIO_FROM and n > MAX_RATIO * denom:
                            raise Refused(f"{name} unpacks to far more than its size (at {rel}): it looks like a zip "
                                          "bomb, so it was refused.")
                        budget.take(n_bytes=len(piece))
                        dst.write(piece)
                out[rel] = path
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError, OSError) as e:
        raise Refused(f"{name} can't be unpacked ({e}).") from None
    return out


def walk(root, budget, report):
    """{rel: abs path} for a folder, not following symbolic links (they are left out, and said so)."""
    out = {}
    for d, dirs, names in os.walk(root):
        for x in list(dirs):
            if os.path.islink(os.path.join(d, x)):
                report.leave_out(os.path.relpath(os.path.join(d, x), root).replace(os.sep, "/"), "a symbolic link")
                dirs.remove(x)
        dirs.sort()
        for n in sorted(names):
            p = os.path.join(d, n)
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if os.path.islink(p) or not os.path.isfile(p):
                report.leave_out(rel, "a symbolic link or special file")
                continue
            rel = clean_path(rel)
            budget.take(n_files=1, n_bytes=os.path.getsize(p))
            out[rel] = p
    return out


# ------------------------------------------------------------------ the report

KIND_ORDER = ["people's names", "organisation names", "identifiers", "phone numbers", "email addresses", "addresses",
              "dates", "birth dates", "notes replaced", "tag and rule words", "documents replaced", "values jittered", "file names"]


# What no run can promise to have found, printed after every report (the guide's "What it doesn't catch")
CANT_FIND = (
    "names, places, employers and events it didn't recognise as such, in any text the copy keeps",
    "dates it can't read: \"last Tuesday\", a year on its own, month names in other languages, six digits with no "
    "separators, a two-digit year after a dot or hyphen (02.03.26, 03-02-26), \"mar 2\" in lower case, a day and month in text "
    "written other than \"2 Mar\" or \"2nd May\" (2/Mar, 2-Mar, 2 MAR, 2 May), a date held "
    "as a number under a key that doesn't say it is one, a birth date in seconds within 115 days of 1970 or in milliseconds from 29 Nov 1969 to 21 Jan 1970, "
    "a date right after a number and a hyphen (the end of 3/2-3/9/2026, Labs_v2-03-02-2026), a Unix time in a JSON list that doesn't start with one or "
    "used as a key, a month and year after a slash (Mar/2026); one left beside a moved date shows the shift",
    "web addresses and IPv6 addresses in text, which are kept",
    "rare diagnoses, treatments, exact times or long series of values that could identify you with other facts",
    "anything in a part of a file it couldn't read, and in any file named above",
)


class Report:
    def __init__(self):
        self.changed = collections.Counter()
        self.left_out = []         # (rel, reason)
        self.unknown = []          # rel: read as a format the tool doesn't know, cleaned by the general rules
        self.kept_text = []        # (rel, where): free text kept after cleaning
        self.kept_cells = []       # (rel, where): a spreadsheet's column or line it couldn't classify, kept (#1240.1)
        self.unread_dates = collections.Counter()   # rel -> dates it couldn't read
        self.uncleaned = collections.Counter()      # rel -> values it couldn't clean, written as null
        self.unchecked = []        # (rel, what): kept, but the tool couldn't look at all of it
        self.no_rule = collections.Counter()   # (rel, field): a field of Sanguity's own parts no rule covers, its words removed
        self.notes = []            # other things to say
        self.files = 0
        self.offset_days = 0

    def leave_out(self, rel, reason):
        self.left_out.append((rel, reason))

    def as_dict(self):
        return {"changed": dict(self.changed), "left_out": list(self.left_out), "unknown_format": list(self.unknown),
                "kept_text": list(self.kept_text), "kept_cells": list(self.kept_cells), "unreadable_dates": dict(self.unread_dates),
                "uncleaned": dict(self.uncleaned),
                "no_rule": [f"{r}: {w}" for (r, w) in sorted(self.no_rule)],
                "unchecked": list(self.unchecked),
                "notes": list(self.notes), "files": self.files, "offset_days": self.offset_days}

    def text(self, out_path):
        lines = [f"Anonymised copy written to {out_path} ({self.files} file{'s' if self.files != 1 else ''})."]
        if self.changed:
            lines.append("Changed:")
            for k in KIND_ORDER + sorted(set(self.changed) - set(KIND_ORDER)):
                if self.changed.get(k):
                    lines.append(f"  {k}: {self.changed[k]}")
            if self.changed.get("dates") or self.changed.get("birth dates"):
                lines.append("  (every date it read moved back by the same number of whole weeks: the order, the gaps between "
                             "dates and the weekdays are as they were; birth dates are 1 January of their year. A date "
                             "it missed, left beside a moved one, shows how far they all moved: search the copy for "
                             "the dates you know)")
        if self.left_out:
            lines.append(f"Left out of the copy ({len(self.left_out)}):")
            lines += [f"  {rel}: {why}" for rel, why in self.left_out[:30]]
            if len(self.left_out) > 30:
                lines.append(f"  ... and {len(self.left_out) - 30} more")
        check = []
        if self.unknown:
            check.append(f"{len(self.unknown)} file(s) in a format this tool doesn't know were cleaned by its general "
                         "rules only: " + ", ".join(self.unknown[:5]) + (" ..." if len(self.unknown) > 5 else ""))
        if self.kept_text:
            files = collections.Counter(r for r, _ in self.kept_text)
            check.append(f"{len(self.kept_text)} piece(s) of free text were kept, cleaned of the names, numbers and "
                         "dates the tool recognised. Read them: names it didn't recognise are still there. For example:")
            for rel, where in self.kept_text[:12]:
                check.append(f"    {rel}: {where}")
            if len(files) > 1 or len(self.kept_text) > 12:
                check.append("    (" + ", ".join(f"{r}: {n}" for r, n in files.most_common(8)) + ")")
        if self.kept_cells:
            check.append(f"{len(self.kept_cells)} spreadsheet column(s) and line(s) the tool couldn't tell the kind of "
                         "were kept as written, cleaned only of the names, numbers and dates it recognised elsewhere: "
                         "a name it didn't (a payee, a family member, a note about a payment) is still there. Read "
                         "each one:")
            for rel, where in self.kept_cells[:30]:
                check.append(f"    {rel}: {where}")
            if len(self.kept_cells) > 30:
                check.append(f"    ... and {len(self.kept_cells) - 30} more")
        if self.unchecked:
            what = collections.defaultdict(collections.Counter)
            for rel, w in self.unchecked:
                what[w][rel] += 1
            if what.get("markup"):
                n = what["markup"]
                check.append(f"{sum(n.values())} note(s) kept with --keep-notes hold markup (HTML or XML): their "
                             "comments and inline pictures were dropped, but their tags and attributes were only "
                             "cleaned by the general rules, like free text: " + ", ".join(
                                 f"{r} ({c})" for r, c in n.most_common(8)))
        if self.no_rule:
            check.append(f"{len(self.no_rule)} field(s) of Sanguity's own parts have no rule in this tool (they are "
                         "new, or from a newer version), so their words were removed, not kept. Tell the tool's "
                         "maintainers, and look at the copy: " + ", ".join(f"{r}: {w}" for r, w in sorted(self.no_rule)[:12])
                         + (" ..." if len(self.no_rule) > 12 else ""))
        if self.unread_dates:
            check.append("Dates it couldn't read were left as they are: " +
                         ", ".join(f"{r} ({n})" for r, n in self.unread_dates.most_common(8)))
        if self.uncleaned:
            check.append("Values it couldn't clean were left out (written as null): " +
                         ", ".join(f"{r} ({n})" for r, n in self.uncleaned.most_common(8)))
        check += self.notes
        if check:
            lines.append("Look these over before you share the copy:")
            lines += [f"  - {c}" if not c.startswith("    ") else c for c in check]
        lines.append("It can't find these, wherever they are, so look for them yourself:")
        lines += [f"  - {c}" for c in CANT_FIND]
        lines.append("Automated cleaning misses things. Open the copy and look through it before you share it: search "
                     "it for your surname, your date of birth, your street and your record numbers "
                     "(docs/anonymising-exports.md).")
        return "\n".join(lines)


# ------------------------------------------------------------------ the anonymiser

def _case_like(orig, fake):
    if orig.isupper() and len(orig) > 1:
        return fake.upper()
    if orig.islower():
        return fake.lower()
    if orig[:1].isupper():
        return fake[:1].upper() + fake[1:]
    return fake


def _norm(word):
    return word.replace("’", "'").casefold()


def _words(s):
    return len(WORD.findall(s))


class Anonymiser:
    def __init__(self, seed=None, jitter=0.0, notes="replace", keep_orgs=False):
        self.key = hashlib.sha256(b"sanguity-anonymise\0" + (seed.encode("utf-8") if seed is not None
                                                             else secrets.token_bytes(32))).digest()
        self.jitter = max(0.0, float(jitter or 0)) / 100.0
        self.notes = notes
        self.keep_orgs = keep_orgs
        self.offset = timedelta(days=-7 * self.rng("offset").randint(26, 156))
        self.report = Report()
        self.report.offset_days = self.offset.days
        self.collecting = True
        self.whole_field = False   # date_value is reading a field that holds only a date
        self.person_tokens = {}    # normalised word -> "given" | "family"
        self.org_tokens = set()
        self.place_tokens = set()  # words of addresses and cities
        self.fakes = {}            # normalised word -> made-up word
        self.fakes_used = set()
        self.ids, self.used_ids = {}, set()
        self.known_ids = frozenset()   # the identifiers pass 1 found (finish_collecting)
        self.payee_numbers = {}    # a statement payee's number -> made-up one, kept out of ids (ofx_payee)
        self.phones, self.emails, self.ips = {}, {}, {}
        self.phrases = {}          # casefolded address line or city -> made-up one
        self.births = set()        # (y, m, d) of birth dates
        self.births_open = []      # (y, a, b): a birth date like 06/07/1981 whose order is known after pass 1
        self.dayfirst_votes = [0, 0]
        self.dayfirst = False
        self.rel = ""
        self.cache = {}
        self.text_rx = self._compile(known=False)
        self.date_rx = DATE_RE

    # -------------------------------------------------------------- randomness: the same input and seed, the same copy
    def rng(self, kind, value=""):
        return random.Random(hmac.new(self.key, f"{kind}\0{value}".encode("utf-8"), hashlib.sha256).digest())

    def count(self, kind, n=1):
        if not self.collecting:
            self.report.changed[kind] += n

    # -------------------------------------------------------------- between the passes
    def finish_collecting(self):
        """Pass 1 has seen every file: settle the slash-date order and build the pattern of known names."""
        self.collecting = False
        self.dayfirst = self.dayfirst_votes[0] > self.dayfirst_votes[1]
        self.births.update((y, b, a) if self.dayfirst else (y, a, b) for y, a, b in self.births_open)
        self.known_ids = frozenset(self.ids)
        self.originals = set(self.person_tokens) | self.org_tokens | self.place_tokens
        self.text_rx = self._compile(known=True)
        self.cache = {}

    def _compile(self, known):
        parts = []
        for name, pat in TEXT_RULES:
            if name == "KID":   # the identifiers the shapes below (IDT, DIG) don't catch: few digits, or 4-6 digits only
                short = sorted((i for i in self.ids if len(i) >= 4 and not re.match(r"\d+\.", i) and (
                    sum(c.isdigit() for c in i) < 4 or (i.isdigit() and len(i) < 7))), key=len, reverse=True)[:3000] \
                    if known else []
                if not short:
                    continue
                pat = r"(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, short)) + r")(?![A-Za-z0-9])"
            elif name == "KPH":
                ph = sorted((p for p in self.phrases if len(p) >= 4), key=len, reverse=True)[:3000] if known else []
                if not ph:
                    continue
                pat = r"(?<![A-Za-z0-9])(?i:" + "|".join(map(re.escape, ph)) + r")(?![A-Za-z0-9])"
            elif name == "KNM" and not known:
                continue
            parts.append(f"(?P<{name}>{pat})")
        return re.compile("|".join(parts))

    # -------------------------------------------------------------- made-up words
    def _fake_word(self, w, role):
        """The made-up word for a name word (normalised), the same every time in a run."""
        if w in self.fakes:
            return self.fakes[w]
        r = self.rng(role, w)
        for _ in range(50):
            if role == "given":
                f = r.choice(GIVEN)
            elif role == "family":
                f = r.choice(FAMILY_A) + r.choice(FAMILY_B)
            else:
                f = r.choice(PLACE_A) + r.choice(PLACE_B)
            if f.casefold() != w and f.casefold() not in getattr(self, "originals", ()) and f not in self.fakes_used:
                break
        self.fakes[w] = f
        self.fakes_used.add(f)
        return f

    def _letter(self, c):
        f = self._fake_word("initial:" + c.casefold(), "given")[0]
        return f.upper() if c.isupper() else f.lower()

    # -------------------------------------------------------------- people and organisations
    def _name_words(self, s, role=None, field=False):
        """[(start, end, word, role)] for the words of a person's name that are to be replaced. In a field known to
        hold a name (field) lowercase words are names too."""
        words = list(re.finditer(r"[^\W\d_][^\W\d_'’]*", s))   # any script: "José" whole (#1240.3)
        comma = s.find(",")
        if comma > 0:
            after = WORD.findall(s[comma + 1:])
            if after and after[0].casefold() in CREDENTIALS:
                comma = -1
        named = [m for m in words if m.group().casefold() not in PREFIXES and m.group().casefold() not in CREDENTIALS
                 and _norm(m.group()) not in STOP and (not m.group().islower() if not field else
                                                       _norm(m.group()) not in NAME_GLUE)]
        out = []
        for i, m in enumerate(named):
            if role:
                r = role
            elif comma > 0:
                r = "family" if m.start() < comma else "given"
            else:
                r = "family" if i == len(named) - 1 else "given"
            out.append((m.start(), m.end(), m.group(), r))
        return out

    def person(self, s, count=True, role=None, field=False):
        """A person's name with its words replaced. field: s is a whole field known to hold a name (every word in it
        is one, lowercase ones too); otherwise only its capitalised words."""
        if not isinstance(s, str) or not s.strip():
            return s
        core = s.strip()
        if field and not self.collecting and len(core) >= 4 and core in self.ids:   # an account's name ("tpomfrey")
            return s.replace(core, self.ident(core))
        parts = self._name_words(s, role, field)
        if self.collecting:
            for _, _, w, r in parts:
                if len(w) > 1:
                    self.person_tokens.setdefault(_norm(w), r)
            return s
        if not parts:   # no capitalised words: perhaps an account's name ("tpomfrey") found elsewhere
            core = s.strip()
            return s.replace(core, self.ident(core)) if len(core) >= 4 and core in self.ids else s
        out, at = [], 0
        for a, b, w, r in parts:
            out.append(s[at:a])
            out.append(self._letter(w) if len(w) == 1 else _case_like(w, self._fake_word(_norm(w), r)))
            at = b
        out.append(s[at:])
        if count:
            self.count("people's names")
        return "".join(out)

    def org(self, s, count=True, every=False):
        """An organisation's name with its own words replaced and words such as "Clinic" kept. every: a bank statement's
        payee, with every word of its own replaced, lowercase, short ("WU", "J") or in any script ("Åsa" whole, not "Å"
        and "sa"); a title ("Dr") is kept."""
        if not isinstance(s, str) or not s.strip():
            return s
        if self.keep_orgs:
            return self.text(s, flag=False)
        own = (lambda w: _norm(w) not in PREFIXES) if every else (lambda w: len(w) > 2 and not w.islower())
        words = [m for m in re.finditer(r"[^\W\d_][^\W\d_'’]*" if every else r"[A-Za-z][A-Za-z'’]*", s)
                 if _norm(m.group()) not in ORG_WORDS and _norm(m.group()) not in STOP and own(m.group())]
        if self.collecting:
            for m in words:
                if len(m.group()) > 2:   # a shorter one is replaced where it is, not looked for in every text
                    self.org_tokens.add(_norm(m.group()))
            self.text(s, flag=False)   # a person's name inside ("Dr. Lin's practice")
            return s
        out, at = [], 0
        for m in words:
            out.append(s[at:m.start()])
            w = m.group()
            out.append(self._letter(w) if len(w) == 1 else _case_like(w, self._fake_word(_norm(w), "place")))
            at = m.end()
        out.append(s[at:])
        if words and count:
            self.count("organisation names")
        return self.text("".join(out), flag=False, names=False)

    @staticmethod
    def looks_like_org(s):
        words = WORD.findall(s or "")
        if not words:
            return False
        if any(_norm(w) in ORG_WORDS - ORG_GLUE for w in words):
            return True
        return bool(re.search(r"\d|#|&|@", s)) or len(words) > 4

    def either(self, s):
        if not isinstance(s, str):
            return s
        return self.org(s) if self.looks_like_org(s) else self.person(s)

    def device(self, s):
        """An Apple Health source or device: "Robin's Apple Watch", "Robin Ellis's Apple Watch", "iPhone de Robin" lose
        the owner's name (#1240.3); a device's own numbers (its Bluetooth address, its UDI serial) are replaced as
        identifiers, and the rest is cleaned as free text."""
        if not s:
            return s
        key = ("device", s)
        if key in self.cache:
            return self.cache[key]
        if "HKDevice" in s or re.search(r"(?:^|, )name:", s):   # "<<HKDevice: 0x...>, name:..., localIdentifier:...>"
            out = DEVICE_FIELD.sub(lambda m: m.group(1) + (
                self._device_name(m.group(3)) if m.group(2) == "name" else
                self.ident(m.group(3)) if m.group(2) in DEVICE_IDS and m.group(3).strip() else
                self.text(m.group(3), flag=False)), s)
        else:
            out = self._device_name(s)
        if len(self.cache) < 100000:
            self.cache[key] = out
        return out

    def _device_name(self, s):
        def owner(m):   # its capitalised words, the last ones before 's (or s)
            found = list(re.finditer(r"\S+", m.group(1)))
            while found and not found[0].group()[0].isupper():
                found.pop(0)
            if not found:
                return m.group()
            words = [w.group() for w in found]
            lead = m.group(1)[:found[0].start()]   # by position: the owner's words may have more than one space
            return lead + self.person(" ".join(words), role=None if len(words) > 1 else "given") + m.group(2)

        def after(m):   # its capitalised words, the first ones after "de", "von"...
            found = []
            for w in re.finditer(r"\S+", m.group(2)):
                if not w.group()[0].isupper():
                    break
                found.append(w)
            if not found:
                return m.group()
            words = [w.group() for w in found]
            return (m.group(1) + self.person(" ".join(words), role=None if len(words) > 1 else "given")
                    + m.group(2)[found[-1].end():])
        out = DEVICE_OWNER.sub(owner, s)
        out = DEVICE_GENITIVE.sub(owner, out)
        out = DEVICE_OF.sub(after, out)
        return self.text(out, flag=False)   # a name known from elsewhere, a number

    # -------------------------------------------------------------- identifiers, phones, emails, addresses
    def ident(self, s, kind="id"):
        """A made-up identifier of the same shape, the same for the same original everywhere in the run. Codes too
        short to identify anyone (under four letters and digits) are kept, so keys like "e1" still match up. kind
        "account": a bank's number, whose digits stay digits (never read as hex) and whose mask ("XXXX0921") is kept."""
        if isinstance(s, (int, float)) and not isinstance(s, bool):
            if isinstance(s, float) and not s.is_integer():
                return s
            new = self.ident(str(int(s)), kind)
            return int(new) if new.isdigit() else new
        if not isinstance(s, str):
            return s
        core = s.strip()
        if sum(c.isalnum() for c in core) < 4:
            return s
        if self.collecting:
            self.ids.setdefault(core, None)
            return s
        fake = self.ids.get(core)
        if fake is None:
            r = self.rng("id", core)
            for attempt in range(100):
                fake = self._npi(r) if kind == "npi" and re.fullmatch(r"\d{10}", core) else \
                    self._shape(core, r, attempt, account=kind == "account")
                if fake != core and fake not in self.used_ids and fake not in self.ids:
                    break
            self.ids[core] = fake
            self.used_ids.add(fake)
        self.count("identifiers")
        return s.replace(core, fake)

    @staticmethod
    def _shape(s, r, attempt, account=False):
        if not account and any(c.isdigit() for c in s) and (re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", s, re.I)
                                             or re.fullmatch(r"[0-9a-f]{8,}", s) and sum(c.isalpha() for c in s) >= 2
                                             or re.fullmatch(r"[0-9A-Fa-f]{16}|[0-9A-Fa-f]{24}|[0-9A-Fa-f]{32,}", s)):
            upper = s == s.upper() and any(c.isalpha() for c in s)
            return "".join(c if c == "-" else (r.choice("0123456789ABCDEF") if upper else r.choice("0123456789abcdef"))
                           for c in s)
        runs = re.findall(r"[A-Za-z]+|\d+|[^A-Za-z\d]+", s)
        out = []
        for i, run in enumerate(runs):
            if run.isdigit():
                d = [r.choice("0123456789") for _ in run]
                if run[0] != "0" and d[0] == "0":
                    d[0] = r.choice("123456789")
                out.append("".join(d))
            elif run.isalpha():
                if account and run.upper() == "X" * len(run):
                    out.append(run)   # a card's mask
                elif i == 0 and len(run) <= 4 and len(runs) > 1 and (run.isupper() or run.islower()) and attempt < 50:
                    out.append(run)   # a prefix such as "MRN", "PX" or "BC" says what kind of number it is
                else:
                    out.append("".join(r.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") if c.isupper()
                                       else r.choice("abcdefghjkmnpqrstuvwxyz") for c in run))
            else:
                out.append(run)
        return "".join(out)

    @staticmethod
    def _npi(r):
        """A made-up NPI with a valid check digit (Luhn over 80840 and the first nine digits)."""
        body = r.choice("12") + "".join(r.choice("0123456789") for _ in range(8))
        digits = [int(c) for c in "80840" + body]
        total = 0
        for i, d in enumerate(reversed(digits)):
            if i % 2 == 0:
                d *= 2
                d = d - 9 if d > 9 else d
            total += d
        return body + str((10 - total % 10) % 10)

    def username(self, s):
        """An account's name (who wrote an entry, who opened the profile): a made-up one, the same everywhere, even
        when it is short. Known from pass 1, so the same name in free text is replaced too."""
        if not isinstance(s, str) or not s.strip():
            return s
        if "@" in s:
            return self.email(s)
        core = s.strip()
        if self.collecting:
            if not self.ids.get(core):
                r = self.rng("user", core)
                for _ in range(100):
                    fake = f"{r.choice(GIVEN).lower()}{r.randint(10, 99)}"
                    if fake not in self.used_ids and fake != core:
                        break
                self.ids[core] = fake
                self.used_ids.add(fake)
            return s
        self.count("identifiers")
        return s.replace(core, self.ids.get(core) or core)

    def ip(self, s):
        """An IP address: a made-up one from the ranges kept for documentation (192.0.2.x, 198.51.100.x,
        203.0.113.x, 2001:db8::), the same for the same address. A loopback address says nothing and is kept."""
        if not isinstance(s, str) or not s.strip() or self.collecting:
            return s
        parts = [p.strip() for p in s.split(",")]   # X-Forwarded-For: a list
        out = []
        for p in parts:
            if p in ("127.0.0.1", "::1", "") or not re.fullmatch(r"[0-9A-Fa-f:.]+", p):
                out.append(p)
                continue
            if p not in self.ips:
                r = self.rng("ip", p)
                self.ips[p] = (f"2001:db8::{r.getrandbits(16):x}:{r.getrandbits(16):x}" if ":" in p else
                               f"{r.choice(('192.0.2', '198.51.100', '203.0.113'))}.{r.randint(1, 254)}")
            out.append(self.ips[p])
            self.count("identifiers")
        return ", ".join(out) if len(parts) > 1 else s.replace(parts[0], out[0])

    def phone(self, s):
        if not isinstance(s, str) or not any(c.isdigit() for c in s):
            return self.ident(s) if isinstance(s, (int, float)) else s
        scheme = re.match(r"(?i)^(tel:|fax:|sms:)", s)
        pre, body = (scheme.group(1), s[scheme.end():]) if scheme else ("", s)
        digits = re.sub(r"\D", "", body)
        if len(digits) < 4 or self.collecting:
            return s
        if digits not in self.phones:
            r = self.rng("phone", digits)
            self.phones[digits] = "".join(r.choice("0123456789") for _ in digits)
        i = iter(self.phones[digits])
        self.count("phone numbers")
        return pre + re.sub(r"\d", lambda m: next(i), body)

    def email(self, s):
        if not isinstance(s, str) or "@" not in s or self.collecting:
            return s
        scheme = re.match(r"(?i)^mailto:", s)
        pre, body = (s[:scheme.end()], s[scheme.end():]) if scheme else ("", s)
        k = body.strip().casefold()
        if k not in self.emails:
            r = self.rng("email", k)
            self.emails[k] = f"{r.choice(GIVEN).lower()}.{r.choice(FAMILY_A).lower()}{r.choice(FAMILY_B)}@example.org"
        self.count("email addresses")
        return pre + self.emails[k]

    def contact(self, s):
        """An XML telecom value or a FHIR ContactPoint value: "tel:...", "mailto:..." or a bare number."""
        if not isinstance(s, str):
            return s
        if "@" in s:
            return self.email(s)
        if re.match(r"(?i)^https?:", s):
            return s
        return self.phone(s)

    def street(self, s):
        if not isinstance(s, str) or not s.strip():
            return s
        if self.collecting:
            self.phrases.setdefault(s.strip().casefold(), None)
            for m in WORD.finditer(s):
                if _norm(m.group()) not in STREET_WORDS and len(m.group()) > 2:
                    self.place_tokens.add(_norm(m.group()))
            return s
        k = s.strip().casefold()
        r = self.rng("street", k)

        def word(m):
            w = m.group()
            if w.isdigit():
                return "".join(r.choice("123456789" if i == 0 else "0123456789") for i in range(len(w)))
            if _norm(w) in STREET_WORDS or len(w) <= 2:
                return w
            return _case_like(w, self._fake_word(_norm(w), "place"))
        out = re.sub(r"\d+|[A-Za-z][A-Za-z'’.]*", word, s)
        self.phrases[k] = out.strip()
        self.count("addresses")
        return out

    def city(self, s):
        if not isinstance(s, str) or not s.strip():
            return s
        if self.collecting:
            self.phrases.setdefault(s.strip().casefold(), None)
            for m in WORD.finditer(s):
                if len(m.group()) > 2:
                    self.place_tokens.add(_norm(m.group()))
            return s
        out = re.sub(r"[A-Za-z][A-Za-z'’]*", lambda m: m.group() if len(m.group()) <= 2 else
                     _case_like(m.group(), self._fake_word(_norm(m.group()), "place")), s)
        self.phrases[s.strip().casefold()] = out.strip()
        self.count("addresses")
        return out

    def postal(self, s):
        if isinstance(s, (int, float)):
            return self.ident(s)
        if not isinstance(s, str) or not s.strip() or self.collecting:
            return s
        r = self.rng("postal", s.strip().casefold())
        self.count("addresses")
        return "".join(r.choice("0123456789") if c.isdigit() else (r.choice("ABCDEFGHJKLMNPRSTUVWXY") if c.isalpha()
                       else c) for c in s)

    def address_text(self, s):
        """A whole address in one string ("12 Elm St, Springfield, NE 68104")."""
        if not isinstance(s, str) or not s.strip():
            return s
        parts = s.split(",")
        if len(parts) == 1:
            return self.street(s)
        out = [self.street(parts[0])]
        postcode = r"\d{5}(?:-\d{4})?|\d{4}|[A-Z]\d[A-Z] ?\d[A-Z]\d|[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}"
        for p in parts[1:]:
            # " Springfield", " OR 97477", " Springfield OR 97477", " 97477", " USA"
            m = re.match(rf"^(\s*)(?:(.*?[A-Za-z])(\s+))??([A-Z]{{2}})?(\s*)({postcode})?(\s*)$", p)
            if m and (m.group(4) or m.group(6)) and (m.group(2) is None or m.group(4) or m.group(6)):
                out.append(m.group(1) + (self.city(m.group(2)) + m.group(3) if m.group(2) else "") + (m.group(4) or "")
                           + m.group(5) + (self.postal(m.group(6)) if m.group(6) else "") + m.group(7))
            elif re.fullmatch(r"\s*(?:USA?|United States|UK|United Kingdom|Canada)\s*", p):
                out.append(p)
            else:
                out.append(self.city(p))
        return ",".join(out)

    # -------------------------------------------------------------- dates
    def _move(self, y, m, d):
        """(y, m, d) moved by the offset, or a birth date generalised; None if it isn't a real date."""
        try:
            day = date(y, m, d)
        except ValueError:
            return None
        if (y, m, d) in self.births:
            self.count("birth dates")
            return ((day + self.offset).year, 1, 1)
        self.count("dates")
        new = day + self.offset
        return new.year, new.month, new.day

    @staticmethod
    def _pad(orig, n):
        return str(n).zfill(len(orig)) if len(orig) > 1 else str(n)

    @staticmethod
    def _month(orig, n):
        name = MONTHS[n - 1]
        o = orig.rstrip(".")
        full = o.casefold() in MONTHS
        out = name if full else ("sept" if o.casefold() == "sept" and n == 9 else name[:3])
        return _case_like(o, out.capitalize()) if not o.isupper() else out.upper()

    @staticmethod
    def _ordinal(orig, n):
        if not orig:
            return ""
        suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        return suf.upper() if orig.isupper() else suf

    @staticmethod
    def _month_no(name):
        n = name.rstrip(".").casefold()[:3]
        return [m[:3] for m in MONTHS].index(n) + 1

    def _date_match(self, m, dayfirst=None):
        """The replacement for one date found by DATES; the original when it isn't a real date."""
        g = m.group
        if g("D1") is not None:
            new = self._move(int(g("y1")), int(g("m1")), int(g("d1")))
            if new is None:
                return self._unread(m)
            return f"{new[0]:04d}{g('s1')}{self._pad(g('m1'), new[1])}{g('s1')}{self._pad(g('d1'), new[2])}"
        if g("D2") is not None:
            new = self._move(int(g("y2")), int(g("m2")), int(g("d2")))
            if new is None:
                return self._unread(m)
            return f"{new[0]:04d}{new[1]:02d}{new[2]:02d}{g('t2')}"
        if g("D3") is not None:
            a, b, y = g("a3"), g("b3"), g("y3")
            if self.collecting:
                if int(a) > 12:
                    self.dayfirst_votes[0] += 1
                elif int(b) > 12:
                    self.dayfirst_votes[1] += 1
                return m.group()
            df = int(a) > 12 or (int(b) <= 12 and (g("s3") == "." or (self.dayfirst if dayfirst is None else dayfirst)))
            yy = int(y) if len(y) == 4 else (2000 + int(y) if int(y) < 50 else 1900 + int(y))
            d, mo = (a, b) if df else (b, a)
            new = self._move(yy, int(mo), int(d))
            if new is None:
                return self._unread(m)
            ny = f"{new[0]:04d}" if len(y) == 4 else f"{new[0] % 100:02d}"
            nd, nm = self._pad(d, new[2]), self._pad(mo, new[1])
            return f"{nd}{g('s3')}{nm}{g('s3')}{ny}" if df else f"{nm}{g('s3')}{nd}{g('s3')}{ny}"
        if g("D8") is not None:
            new = self._move(int(g("y8")), self._month_no(g("n8")), int(g("d8")))
            if new is None:
                return self._unread(m)
            return f"{self._pad(g('d8'), new[2])}{self._month(g('n8'), new[1])}{new[0]:04d}"
        if g("D7") is not None:
            new = self._move(int(g("y7")), self._month_no(g("n7")), int(g("d7")))
            if new is None:
                return self._unread(m)
            s = g("s7")
            return f"{self._month(g('n7'), new[1])}{s}{self._pad(g('d7'), new[2])}{s}{new[0]:04d}"
        if g("D9") is not None:
            new = self._move(int(g("y9")), self._month_no(g("n9")), int(g("d9")))
            if new is None:
                return self._unread(m)
            s = g("s9")
            return f"{new[0]:04d}{s}{self._month(g('n9'), new[1])}{s}{self._pad(g('d9'), new[2])}"
        if g("D4") is not None:
            if not self.collecting and m.group() in self.ids:   # an account "april-1990"
                return self.ident(m.group())
            mid = self._move(int(g("y4")), self._month_no(g("n4")), 15)
            if mid is None:
                return m.group()
            return f"{self._month(g('n4'), mid[1])}{g('p4')}{mid[0]:04d}"
        if g("D5") is not None:
            mo, d = self._month_no(g("n5")), int(g("d5"))
            if g("y5") is None:
                if g("n5").islower() or self.collecting:   # "may 5" is probably not a date
                    if not self.collecting and g("n5") in self.ids:   # but "june" may be someone's account name
                        return self.ident(g("n5")) + m.group()[len(g("n5")):]
                    return m.group()
                try:
                    new = date(2000 if (mo, d) == (2, 29) else 2001, mo, d) + self.offset
                except ValueError:
                    return self._unread(m)
                self.count("dates")
                return f"{self._month(g('n5'), new.month)}{g('p5')}{self._pad(g('d5'), new.day)}{self._ordinal(g('o5'), new.day)}"
            new = self._move(int(g("y5")), mo, d)
            if new is None:
                return self._unread(m)
            return (f"{self._month(g('n5'), new[1])}{g('p5')}{self._pad(g('d5'), new[2])}{self._ordinal(g('o5'), new[2])}"
                    f"{g('c5')}{new[0]:04d}")
        if g("D6") is not None:
            y = g("y6")
            if y is None:   # "28 Nov", "28th November": as D5's month and day
                mo, d = self._month_no(g("n6")), int(g("d6"))
                n6 = g("n6").rstrip(".")
                whole = self.whole_field == m.span()   # the field's own text, found once in date_value
                # in text, only with a space between and a month that reads as one: not "2 may", "28/Nov", "3-June",
                # "X 3 MAY CAUSE", "30\nMay refill" (May needs an ordinal), "20/20 OCT" (a capitals abbreviation);
                # a field that holds nothing else (a date column's "28-Nov") is a date
                if self.collecting or not whole and (
                        n6.islower() or g("s6") not in (" ", "\t")
                        or (n6.casefold() == "may" and not g("o6"))
                        or (n6.isupper() and n6.casefold() not in MONTHS)):
                    if not self.collecting and g("n6") in self.ids:   # "dose 5 june": an account named for a month
                        a, b = m.start("n6") - m.start(), m.end("n6") - m.start()
                        return m.group()[:a] + self.ident(g("n6")) + m.group()[b:]
                    return m.group()
                try:
                    new = date(2000 if (mo, d) == (2, 29) else 2001, mo, d) + self.offset
                except ValueError:
                    return self._unread(m)
                self.count("dates")
                return (f"{self._pad(g('d6'), new.day)}{self._ordinal(g('o6'), new.day)}{g('s6')}"
                        f"{self._month(g('n6'), new.month)}")
            yy = int(y) if len(y) == 4 else (2000 + int(y) if int(y) < 50 else 1900 + int(y))
            new = self._move(yy, self._month_no(g("n6")), int(g("d6")))
            if new is None:
                return self._unread(m)
            ny = f"{new[0]:04d}" if len(y) == 4 else f"{new[0] % 100:02d}"
            return (f"{self._pad(g('d6'), new[2])}{self._ordinal(g('o6'), new[2])}{g('s6')}{self._month(g('n6'), new[1])}"
                    f"{g('p6')}{ny}")
        return m.group()

    def _unread(self, m):
        if not self.collecting:
            self.report.unread_dates[self.rel] += 1
        return m.group()

    def dates(self, s, dayfirst=None):
        """s with every date in it moved (and nothing else changed)."""
        if self.collecting:
            self.date_rx.sub(lambda m: self._date_match(m), s)
            return s
        return self.date_rx.sub(lambda m: self._date_match(m, dayfirst), s)

    def date_value(self, s, dayfirst=None, compact=True):
        """A field that holds only a date (and a time): the moved date, or None when it isn't one."""
        if not isinstance(s, str) or not DATEISH.match(s) or not any(c.isdigit() for c in s):
            return None
        if not compact and re.fullmatch(r"\s*\d{8,}\s*", s):
            return None
        if not self.date_rx.search(s):
            return None
        core = s.strip()
        at = s.index(core)
        self.whole_field = (at, at + len(core))
        try:
            return self.dates(s, dayfirst)
        finally:
            self.whole_field = False

    def quick_date(self, s):
        """date_value for the millions of "2024-03-09 10:00:00 -0500" in an Apple Health export, the day cached."""
        if len(s) >= 10 and s[4] == "-" and s[7] == "-" and s[:4].isdigit() and (len(s) == 10 or not s[10].isdigit()):
            key = ("day", s[:10])
            if key not in self.cache:
                self.cache[key] = self.dates(s[:10])   # counts it
            elif not self.collecting:
                self.count("dates")
            return self.cache[key] + s[10:]
        dv = self.date_value(s)
        return s if dv is None else dv

    def birth(self, s, dayfirst=None, where=None):
        """A birth date: remembered in pass 1 (so the same date in free text is generalised too), then written as
        1 January of its moved year, in its own format."""
        if not isinstance(s, str) or not s.strip():
            return s
        m = HL7_TS.match(s.strip())
        if not m and not self.date_rx.search(s):   # birthName, birthPlace: no date, so cleaned as text
            return self.text(s, where, dayfirst=dayfirst)
        found = []
        if m and m.group("d"):
            found.append((int(m.group("y")), int(m.group("m")), int(m.group("d"))))
        else:
            for dm in self.date_rx.finditer(s):
                g = dm.group
                if g("D1"):
                    found.append((int(g("y1")), int(g("m1")), int(g("d1"))))
                elif g("D2"):
                    found.append((int(g("y2")), int(g("m2")), int(g("d2"))))
                elif g("D3"):
                    a, b, y = int(g("a3")), int(g("b3")), g("y3")
                    yy = int(y) if len(y) == 4 else (2000 + int(y) if int(y) < 50 else 1900 + int(y))
                    if dayfirst is None and a <= 12 and b <= 12 and g("s3") != "." and self.collecting:
                        self.births_open.append((yy, a, b))   # the run's order: settled once pass 1 is done
                        continue
                    df = a > 12 or (b <= 12 and (g("s3") == "." or (self.dayfirst if dayfirst is None else dayfirst)))
                    found.append((yy, b, a) if df else (yy, a, b))
                elif g("D7"):
                    found.append((int(g("y7")), self._month_no(g("n7")), int(g("d7"))))
                elif g("D9"):
                    found.append((int(g("y9")), self._month_no(g("n9")), int(g("d9"))))
                elif g("D8"):
                    found.append((int(g("y8")), self._month_no(g("n8")), int(g("d8"))))
                elif g("D5") and g("y5"):
                    found.append((int(g("y5")), self._month_no(g("n5")), int(g("d5"))))
                elif g("D6") and g("y6"):
                    y = g("y6")
                    yy = int(y) if len(y) == 4 else (2000 + int(y) if int(y) < 50 else 1900 + int(y))
                    found.append((yy, self._month_no(g("n6")), int(g("d6"))))
        # words or numbers beside the dates (and a time of day): "DOB 6/23/1978 MRN 00918273 per Dr. X"
        more = not m and re.search(r"[A-Za-z\d]", re.sub(r"[T ]\d\d:\d\d(?::\d\d)?(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)?", "",
                                                         self.date_rx.sub("", s)))
        if self.collecting:
            self.births.update(found)
            if more:
                self.text(s, flag=False, dayfirst=dayfirst)
            return s
        if m:   # an HL7 timestamp, of any precision
            return self.hl7(s, birth=True)
        # cleaned as text, so the words go too; the date is still kept to the year, as pass 1 remembered it
        return self.text(s, where, dayfirst=dayfirst) if more else self.dates(s, dayfirst)

    def hl7(self, s, birth=False):
        """An HL7 timestamp (YYYY[MM[DD[HHMM[SS]]]][+-ZZZZ]) moved, keeping its precision."""
        m = HL7_TS.match(s.strip()) if isinstance(s, str) else None
        if not m:
            return (self.date_value(s) or s) if isinstance(s, str) else s
        if self.collecting:
            if birth and m.group("d"):
                self.births.add((int(m.group("y")), int(m.group("m")), int(m.group("d"))))
            return s
        y, mo, d = int(m.group("y")), m.group("m"), m.group("d")
        try:
            base = date(y, int(mo) if mo else 7, int(d) if d else (15 if mo else 1))
        except ValueError:
            if not self.collecting:
                self.report.unread_dates[self.rel] += 1
            return s
        new = base + self.offset
        if birth:
            self.count("birth dates")
            rest = m.group("rest")
            t = re.match(r"\d*(?:\.\d+)?", rest).group()
            out = f"{new.year:04d}" + ("01" if mo else "") + ("01" if d else "") + re.sub(r"\d", "0", t) + rest[len(t):]
            return s.replace(m.group(0), out, 1)
        self.count("dates")
        out = f"{new.year:04d}" + (f"{new.month:02d}" if mo else "") + (f"{new.day:02d}" if d else "") + m.group("rest")
        return s.replace(m.group(0), out, 1)

    def birth_epoch(self, x):
        """A birth date held as a Unix time: remembered in pass 1, then written as midnight UTC on 1 January of its
        moved year, in the same unit. In seconds a birth date lies between about -2.3e9 (1897) and now, so from 5e9 it
        is milliseconds (10^11, the line for a present-day time, would read 1966 to 1973 in milliseconds as seconds).
        A day outside 1880 to 2100 (.NET's empty date, 0001-01-01) is a placeholder and kept."""
        if x in (-62135596800, -62135596800000):   # 0001-01-01 in seconds would read as 1968 in milliseconds
            return x
        unit = 1 if -2840140800 <= x <= time.time() + 86400 else 1000   # 1880 to today in seconds; else ms
        try:
            day = date(1970, 1, 1) + timedelta(seconds=x / unit)
            new_year = (day + self.offset).year
        except OverflowError:
            return x
        if not 1880 <= day.year <= 2100:
            return x
        if self.collecting:
            self.births.add((day.year, day.month, day.day))
            return x
        self.count("birth dates")
        new = (date(new_year, 1, 1) - date(1970, 1, 1)).days * 86400 * unit
        return type(x)(new)

    def epoch(self, x, keyed=False):
        """A Unix time (seconds or milliseconds, an int, a float or digits) moved by the offset; None when x isn't
        one. Under a key that says it is a time (keyed) any 10- to 14-digit number counts; anywhere else only one
        from 2000 to 2100, as a time left beside a moved date would give the offset away."""
        if isinstance(x, bool):
            return None
        if isinstance(x, str):
            if not re.fullmatch(r"\d{10}(?:\d{3})?(?:\.\d+)?", x.strip()):
                return None
            new = self.epoch(float(x) if "." in x else int(x), keyed)
            return None if new is None else x.replace(x.strip(), str(new))
        if not isinstance(x, (int, float)):
            return None
        ms = abs(x) >= 10 ** 11
        if not (10 ** 9 <= abs(x) < 10 ** 14 if keyed else
                EPOCH[0] * (1000 if ms else 1) <= x < EPOCH[1] * (1000 if ms else 1)):
            return None
        if self.collecting:
            return x
        self.count("dates")
        return x + self.offset.days * 86400 * (1000 if ms else 1)

    def oid(self, v):
        """A made-up OID under 2.25 (UUID-derived OIDs) for one that names a system, a study or a series of its own
        (a DICOM UID often holds the day it was made)."""
        if self.collecting:
            return v
        if not self.ids.get(v):
            self.ids[v] = "2.25." + str(self.rng("oid", v).getrandbits(100))
        self.count("identifiers")
        return self.ids[v]

    # -------------------------------------------------------------- values
    def jitter_value(self, v):
        """A lab or vital-sign value moved by up to --jitter percent, keeping its decimals (and any < or >)."""
        if not self.jitter or self.collecting or isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            f = float(v)
            r = self.rng("jitter", repr(f))
            new = f * (1 + r.uniform(-self.jitter, self.jitter))
            self.count("values jittered")
            if isinstance(v, int):
                return int(round(new))
            decimals = len(repr(v).split(".")[1]) if "." in repr(v) and "e" not in repr(v) else 2
            return round(new, decimals)
        if not isinstance(v, str):
            return v
        m = NUMBER.match(v)
        if not m:
            return v
        cmp_, sign, whole, sep, frac, tail = m.groups()
        f = float(f"{sign}{whole}.{frac}" if frac else f"{sign}{whole}")
        r = self.rng("jitter", repr(f))
        new = f * (1 + r.uniform(-self.jitter, self.jitter))
        self.count("values jittered")
        text = f"{abs(new):.{len(frac) if frac else 0}f}"
        if sep == ",":
            text = text.replace(".", ",")
        return f"{cmp_ or ''}{'-' if new < 0 else ''}{text}{tail}"

    # -------------------------------------------------------------- free text
    def text(self, s, where=None, flag=True, dayfirst=None, names=True):
        """Free text with the names, identifiers, contact details and dates the tool recognises replaced. With
        names=False only the numbers, contact details and dates (for a name that was just made up)."""
        if not isinstance(s, str) or not s.strip():
            return s
        out = self.text_rx.sub(lambda m: self._text_match(m, dayfirst, names), s)
        if flag and where is not None and not self.collecting and _words(out) >= 6:
            self.report.kept_text.append((self.rel, where))
        return out

    def _text_match(self, m, dayfirst=None, names=True):
        kind, t = m.lastgroup, m.group()
        if not names and kind in ("KPH", "HON", "CRD", "LAB", "ORG", "KNM"):
            return t
        if kind == "URI":
            if self.collecting:
                return t
            self.count("documents replaced")
            return t[:t.index(":") + 1] + ","   # an empty data: address
        if kind == "EM":
            return self.email(t)
        if kind == "IP":
            return self.ip(t)
        if kind == "KID":
            return self.ident(t)
        if kind == "HYD":
            return self._code(m.group("hyd_p")[:-1]) + "-" + self.dates(m.group("hyd_d"), dayfirst)
        if kind == "KPH":
            return self.street(t)
        if kind in ("SSN", "DIG"):
            return self.ident(t)
        if kind == "PH":
            return self.phone(t)
        if kind.startswith("D") and kind[1:].isdigit():
            return self._date_match(m, dayfirst)
        if kind == "LID":
            return m.group("lid_t") + m.group("lid_s") + self.ident(m.group("lid_v"))
        if kind == "HON":
            return m.group("hon_t") + self.person(m.group("hon_n"))
        if kind == "CRD":
            return self.person(m.group("crd_n")) + m.group("crd_t")
        if kind == "LAB":
            return m.group("lab_t") + self.either(m.group("lab_n"))
        if kind == "ORG":
            if self.keep_orgs:
                return t
            return self.org(m.group("org_n"), count=False) + m.group("org_k")
        if kind == "IDT":
            return self._code(t)
        if kind == "KNM":
            return self._known(t)
        return t

    def _code(self, t):
        """A token of letters and digits ("PX-26-0001", "Observation-A1B2", "export-20261115"): an identifier as a
        whole if pass 1 found it or it looks like one; a code made of words and dates piece by piece."""
        if not self.collecting and t in self.ids:
            return self.ident(t)
        pieces = self._code_pieces(t)
        words = [p for p in pieces if p.isalpha() and len(p) >= 3]
        if len(pieces) == 1 and (dm := DATE_RE.match(t)) and t[dm.end():].isalpha() and UNIT_NUMBER.match(t):
            # "20261128a" alone
            return self.dates(dm.group()) + t[dm.end():]
        if len(pieces) == 1 or not (words or any(DATE_RE.fullmatch(p) for p in pieces)):
            if sum(c.isdigit() for c in t) >= 4 and not UNIT_NUMBER.match(t):
                return self.ident(t)
            return "-".join(self._known(p) for p in t.split("-"))
        out = []
        for p in pieces:
            dm = DATE_RE.match(p)
            if p == "-":
                out.append(p)
            elif DATE_RE.fullmatch(p):
                out.append(self.dates(p))
            elif dm and p[dm.end():].isalpha() and UNIT_NUMBER.match(p):   # "20261128a", kept whole below
                out.append(self.dates(dm.group()) + p[dm.end():])
            elif re.fullmatch(YEAR, p):   # a year alone (Nov-2026, INV-2026-0042) is no identifier
                out.append(p)
            elif (not self.collecting and p in self.ids) or (sum(c.isdigit() for c in p) >= 4 and not UNIT_NUMBER.match(p)):
                out.append(self.ident(p))
            else:
                out.append(self._known(p))
        return "".join(out)

    @staticmethod
    def _code_pieces(t):
        """A hyphen-joined token's pieces and hyphens, a date spread over three pieces ("results-11-28-2026",
        "Summary-Nov-28-2026", "x-2026-11-28") kept as one piece."""
        parts, out, i = t.split("-"), [], 0
        while i < len(parts):
            j = "-".join(parts[i:i + 3]) if i + 2 < len(parts) else ""
            m = DATE_RE.match(j) if j else None
            if m and m.end() > len(j) - len(parts[i + 2]):   # the date ends in the third piece ("2026-11-28T0930")
                out.append(m.group())
                if j[m.end():]:
                    out.append(j[m.end():])
                i += 3
            elif i + 1 < len(parts) and re.fullmatch(rf"(?i:{MON})", parts[i]) and re.fullmatch(YEAR, parts[i + 1]):
                out.append(parts[i] + "-" + parts[i + 1])   # "statement-Nov-2026"
                i += 2
            else:
                out.append(parts[i])
                i += 1
            if i < len(parts):
                out.append("-")
        return [p for p in out if p]

    def _known(self, t):
        """A word or code replaced if pass 1 found it as a name or an identifier."""
        if self.collecting:
            return t
        if len(t) >= 4 and t in self.ids:
            return self.ident(t)
        w = _norm(t)
        if w in self.person_tokens:
            return _case_like(t, self._fake_word(w, self.person_tokens[w]))
        if w in self.place_tokens or (w in self.org_tokens and not self.keep_orgs):
            return _case_like(t, self._fake_word(w, "place"))
        # (#1240.4) a known name before 's ("Robin's"), or joined to something: a folder named for the first name
        # ("Robin1", Epic's IHE_XDM/), a file for the whole name ("RobinEllis_CCD"). Each part of it that is a person's
        # name (split where the letters change case or meet a digit, three letters or more) is replaced.
        if (m := POSSESSIVE.fullmatch(t)) and (k := self._known(m.group(1))) != m.group(1):
            return k + m.group(2)
        if len(t) > 3:
            out, at = [], 0
            for a, b in name_parts(t):
                w = _norm(t[a:b])
                if b - a >= 3 and w in self.person_tokens:
                    out += [t[at:a], _case_like(t[a:b], self._fake_word(w, self.person_tokens[w]))]
                    at = b
            return "".join(out) + t[at:]
        return t

    def note(self, s, where=None):
        """A note or message: replaced with "Text removed.", or with --keep-notes cleaned. Markup (HTML, XML) keeps
        none of its tags: their attributes, comments and inline pictures hold as much as the text between them. Only
        a note that is one element keeps that element's name (and the XHTML namespace a FHIR narrative needs), so a
        <div> is still a <div>."""
        if not isinstance(s, str) or not s.strip():
            return s
        if not any(c.isalpha() for c in s):   # numbers alone (a phone, an MRN, a date): cleaned, never kept whole
            return self.text(s, flag=False)
        markup = bool(MARKUP.search(s))
        if self.notes != "replace":
            if markup and not self.collecting:
                self.report.unchecked.append((self.rel, "markup"))
            return self.text(COMMENT.sub("", s) if markup else s, where)
        if self.collecting:
            self.text(s)   # names in a note still count as names to find elsewhere
            return s
        self.count("notes replaced")
        lead, trail = s[:len(s) - len(s.lstrip())], s[len(s.rstrip()):]   # "\s*$" searched backtracks on spaces
        one = re.fullmatch(r"<([A-Za-z][\w.-]*)(\s[^<>]*)?>.*</\1\s*>", s.strip(), re.S) if markup else None
        if one:
            ns = f' xmlns="{XHTML}"' if re.search(rf"\sxmlns\s*=\s*[\"']{re.escape(XHTML)}[\"']", one.group(2) or "") else ""
            return f"{lead}<{one.group(1)}{ns}>{REMOVED}</{one.group(1)}>{trail}"
        return lead + REMOVED + trail

    # ============================================================== Sanguity's own parts (OWN, SETTINGS_RULES)
    def label(self, s, pattern=False):
        """Words someone chose (a tag, a group, a rule's words): each word replaced by a made-up one, the same word
        the same way wherever it is, whatever its case; digits by other digits; punctuation and spacing as they were
        (a trailing 's stays: "Ana's" is Ana plus 's). In a pattern, its escapes (\\b, \\d, \\u00e9), flags
        ((?i) and (?i:...)), counts ({1,2}) and sets ([0-9]) are left as they are."""
        if not isinstance(s, str) or not s.strip() or self.collecting:
            return s

        def word(m):
            w, tail = m.group(1), m.group(2) or ""
            fake = self._letter(w) if len(w) == 1 else _case_like(w, self._fake_word(_norm(w), "place"))
            return fake + tail

        def digits(m):
            r = self.rng("label-digits", m.group())
            d = [r.choice("0123456789") for _ in m.group()]
            if m.group()[0] != "0" and d[0] == "0":
                d[0] = r.choice("123456789")
            return "".join(d)
        self.count("tag and rule words")
        syntax = r"\\(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)|\(\?(?:P?<\w+>|[a-zA-Z]+[:)]|[a-zA-Z]*-[a-zA-Z]+:)|\{\d{0,3}(?:,\d{0,3})?\}|" if pattern else ""
        sets, words = r"\[\^?\]?(?:\\.|[^\]\\])*\]|" if pattern else "", r"([^\W\d_]+)((?:['\u2019](?:s|t|re|ll|ve|d|m)(?![^\W\d_]))?)|\d+"

        def said(m):
            g = m.group()
            if g[0] == "[" and re.search(r"[^\W_]{2}", re.sub(r"\\.|[^\W_]-[^\W_]", " ", g)):   # (words in brackets: no set)
                return re.sub(syntax + words, said, g)
            return g if m.lastindex is None and not g.isdigit() else digits(m) if g.isdigit() else word(m)
        return re.sub(syntax + sets + words, said, s)

    def _no_rule(self, path):
        self.report.no_rule[(self.rel, re.sub(r"\[\d+\]", "[]", self._where(path)))] += 1

    def _unruled(self, x, path, top=True):
        """A field that has no rule: its words removed, its numbers kept, and the report names it."""
        if top and not self.collecting:
            self._no_rule(path)
        if isinstance(x, dict):
            return {self.label(k): self._unruled(v, path + (k,), False) for k, v in x.items()}
        if isinstance(x, list):
            return [self._unruled(v, path + (i,), False) for i, v in enumerate(x)]
        if isinstance(x, str) and x.strip():
            return x if self.collecting else REMOVED
        return x

    def _odd(self, x, path):
        """x where its rule expected another shape: numbers and switches stay, anything with words is unruled."""
        return x if x is None or isinstance(x, (bool, int, float)) else self._unruled(x, path)

    def _own_leaf(self, rule, x, path):
        if x is None or isinstance(x, bool):
            return x
        if isinstance(x, list):
            return [self._own_leaf(rule, v, path + (i,)) for i, v in enumerate(x)]
        if isinstance(x, dict):
            return self._unruled(x, path)
        if not isinstance(x, str):
            if rule == "date":
                return self._value("at", x, {}, path, None)
            return self.ident(x) if rule == "id" else x
        if not x.strip() or rule == "keep":
            return x
        where = self._where(path)
        if rule == "date":
            dv = self.date_value(x, compact=True)
            if dv is None:
                dv = self.epoch(x, keyed=True)
            return dv if dv is not None else (x if self.collecting else REMOVED)
        if rule == "account":
            return self.username(x)
        if rule == "person":
            return self.person(x, field=True)
        if rule == "org":
            return self.org(x, every=True)
        if rule == "either":
            return self.org(x, every=True) if self.looks_like_org(x) else self.person(x, field=True)
        if rule == "note":
            return self.note(x, where)
        if rule == "term":
            return self.text(x, where)
        if rule == "label":
            return self.label(x)
        if rule == "pattern":
            return self.label(x, pattern=True)
        if rule == "ref":
            return self.text(x, flag=False)
        if rule == "id":
            return self.ident(x)
        if rule == "phone":
            return self.phone(x)
        if rule == "path":
            return self.path(x)
        raise ValueError(f"no rule called {rule!r}")

    def _own(self, spec, x, path):
        """x cleaned by spec: a rule, an object of rules by field (a list of such objects too), a tuple of rules by
        place, ("each", spec) for a list or ("map", spec) for an object of any keys."""
        if isinstance(spec, str):
            if spec == "general":
                return self._field(next((p for p in reversed(path) if isinstance(p, str)), ""), x, {}, path, None)
            return self._own_leaf(spec, x, path)
        if isinstance(spec, tuple) and spec[0] == "map":
            if not isinstance(x, dict):
                return self._odd(x, path)
            return {self.text(k, flag=False): self._own(spec[1], v, path + (k,)) for k, v in x.items()}
        if isinstance(spec, tuple) and spec[0] == "each":
            if not isinstance(x, list):
                return self._odd(x, path)
            return [self._own(spec[1], v, path + (i,)) for i, v in enumerate(x)]
        if isinstance(spec, tuple):
            if not isinstance(x, list):
                return self._odd(x, path)
            return [self._own(spec[i], v, path + (i,)) if i < len(spec) else self._unruled(v, path + (i,))
                    for i, v in enumerate(x)]
        if isinstance(x, list):
            return [self._own(spec, v, path + (i,)) for i, v in enumerate(x)]
        if not isinstance(x, dict):
            return self._odd(x, path)
        out = {}
        for k, v in x.items():
            try:
                rule = "label" if spec.get(k) == "pattern" and x.get("regex") is False else spec.get(k)   # (plain text: every word)
                out[self._key(k)] = self._own(rule, v, path + (k,)) if k in spec else self._unruled(v, path + (k,))
            except RecursionError:
                raise
            except Exception:   # one odd value never stops the run: it is left out (null) and the report names its file
                if self.collecting:
                    out[k] = v
                else:
                    self.report.uncleaned[self.rel] += 1
                    out[k] = None
        return out

    def own_doc(self, data):
        """data.json of a Sanguity export: each part Sanguity writes by OWN's rules, the records by the general ones."""
        out = {}
        for k, v in data.items():
            out[self._key(k)] = (self._own(OWN[k], v, (k,)) if k in OWN else self._field(k, v, data, (k,), None))
        return out

    def settings_doc(self, data):
        """settings.json of a Sanguity export: each setting by SETTINGS_RULES, the file's own _format kept."""
        def go(d, prefix, path):
            out = {}
            for k, v in d.items():
                name = prefix + k
                if name in SETTINGS_RULES:
                    out[k] = self._own(SETTINGS_RULES[name], v, path + (k,))
                elif isinstance(v, dict) and any(r.startswith(name + ".") for r in SETTINGS_RULES):
                    out[k] = go(v, name + ".", path + (k,))
                elif not prefix and k == "_format":
                    out[k] = v
                else:
                    out[k] = self._unruled(v, path + (k,))
            return out
        return go(data, "", ())

    def path(self, rel):
        """A path in the export with the names, numbers and dates in it changed the same way as in the records."""
        return "/".join(self.text(p, flag=False) for p in rel.split("/"))

    # ============================================================== JSON
    def json_doc(self, data):
        return self._walk(data, (), None, None)

    def _key(self, k):
        if not isinstance(k, str) or self.collecting:
            return k
        if len(k) >= 4 and k in self.ids:
            return self.ident(k)
        dv = self.date_value(k, compact=False)
        return dv if dv is not None else k

    def _walk(self, d, path, rt, key):
        if not isinstance(d, dict):
            return self._field(key, d, {}, path, rt)
        rt = d.get("resourceType") if isinstance(d.get("resourceType"), str) else rt
        try:
            out = self._known_shape(d, path, rt, key)
        except RecursionError:   # "nested too deeply" refuses the file
            raise
        except Exception:   # an odd name, address, contact, attachment or identifier: left out, as an odd value is
            if self.collecting:
                return d
            self.report.uncleaned[self.rel] += 1
            return None
        if out is not None:
            return out
        out = {}
        for k, v in d.items():
            out[self._key(k)] = self._field(k, v, d, path + (k,), rt)
        return out

    def _known_shape(self, d, path, rt, key):
        """A dict of a shape it knows (a name, an address, a contact point, an attachment, an identifier, a FHIR
        text), cleaned as that; None for any other."""
        kl = (key or "").lower() if isinstance(key, str) else ""
        keys = set(d)
        if keys & {"given", "family"} and keys <= {"use", "text", "family", "given", "prefix", "suffix", "period", "id",
                                                   "extension"}:
            return self._human_name(d, path, rt)
        if (kl in ("address", "valueaddress", "addr", "homeaddress", "mailingaddress", "billingaddress")
                or (keys & {"line", "postalCode", "city"} and keys <= {"use", "type", "text", "line", "city",
                                                                      "district", "state", "postalCode", "country",
                                                                      "period", "id", "extension"})):
            return self._address(d, path, rt)
        if isinstance(d.get("system"), str) and d.get("system") in ("phone", "fax", "email", "sms", "pager", "url",
                                                                       "other") and "value" in d:
            out = {}
            for k, v in d.items():
                if k == "value":
                    out[k] = self.email(v) if d["system"] == "email" else (v if d["system"] == "url" else self.phone(v))
                elif k in ("system", "use", "rank"):
                    out[k] = v
                else:
                    out[k] = self._field(k, v, d, path + (k,), rt)
            return out
        if "contentType" in d and ("data" in d or "url" in d):
            return self._attachment(d, path, rt)
        if (kl in ("identifier", "identifiers") or "identifier" in [p for p in path if isinstance(p, str)][-2:]) \
                and "value" in d and not isinstance(d.get("value"), (dict, list)):
            sys_ = str(d.get("system") or "")
            out = {}
            for k, v in d.items():
                if k == "value":
                    if self.keep_orgs and rt in ORG_RT:
                        out[k] = v
                    else:
                        out[k] = self.ident(v, kind="npi" if "npi" in sys_.lower() else "id")
                else:
                    out[self._key(k)] = self._field(k, v, d, path + (k,), rt)
            return out
        if kl == "text" and "div" in d:
            out = dict(d)
            out["div"] = self.note(d["div"], self._where(path + ("div",)))
            return out
        return None

    def _human_name(self, d, path, rt):
        out = {}
        for k, v in d.items():
            if k in ("given", "family"):
                out[k] = ([self.person(x, count=False, role=k) for x in v] if isinstance(v, list)
                          else self.person(v, count=False, role=k))
            elif k == "text":
                out[k] = self.person(v, count=False)
            elif k in ("prefix", "suffix", "use"):
                out[k] = v
            else:
                out[k] = self._field(k, v, d, path + (k,), rt)
        self.count("people's names")
        return out

    def _address(self, d, path, rt):
        out = {}
        for k, v in d.items():
            kl = k.lower()
            if kl in ("line", "streetaddressline"):
                out[k] = [self.street(x) for x in v] if isinstance(v, list) else self.street(v)
            elif kl in ("city", "district", "county"):
                out[k] = self.city(v)
            elif kl in ("postalcode", "zip", "zipcode", "postcode"):
                out[k] = self.postal(v)
            elif kl == "text":
                out[k] = self.address_text(v)
            elif kl in ("state", "country", "use", "type"):
                out[k] = v
            else:
                out[k] = self._field(k, v, d, path + (k,), rt)
        return out

    def _attachment(self, d, path, rt):
        out = {}
        kind = media_kind(d.get("contentType"))
        for k, v in d.items():
            if k == "data" and isinstance(v, str) and v:
                out[k] = self._data(v, kind, path + (k,))
            elif k == "url" and isinstance(v, str) and not re.match(r"(?i)^[a-z][a-z0-9+.-]*:", v):
                out[k] = self._url_path(v)
            elif k == "hash":
                continue   # the content changed
            elif k == "size":
                out[k] = v   # set below when the data changed
            elif k in ("title", "data", "url") and not isinstance(v, str):
                continue   # (#1530) not text: dropped, not written as it was
            elif k == "title":
                out[k] = self.text(v, flag=False)
            elif k == "creation":
                out[k] = self.date_value(v) or v
            else:
                out[k] = self._field(k, v, d, path + (k,), rt)
        if "data" in out and "size" in out and not self.collecting:
            try:
                out["size"] = len(base64.b64decode(out["data"]))
            except (ValueError, TypeError):
                pass
        return out

    def _data(self, b64, kind, path):
        """Inline base64 content (a FHIR attachment, a C-CDA nonXMLBody): text cleaned like a note, a document
        replaced by a placeholder of its type."""
        if self.collecting and kind not in ("text", "xml"):
            return b64
        try:
            raw = base64.b64decode(b64, validate=False)
        except ValueError:
            raw = b""
        if kind == "text":
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("latin-1")
            new = self.note(text, self._where(path))
            return b64 if self.collecting else base64.b64encode(new.encode("utf-8")).decode("ascii")
        if self.collecting:   # an XML document: its names still count as names to find elsewhere
            self.text(raw.decode("utf-8", "replace"))
            return b64
        self.count("documents replaced")
        return base64.b64encode(PLACEHOLDERS[kind]() if kind in PLACEHOLDERS else b"").decode("ascii")

    def _url_path(self, v):
        base, frag = (v.split("#", 1) + [None])[:2]
        new = self.path(base)
        return new + ("#" + frag if frag is not None else "")

    @staticmethod
    def _where(path):
        out = ""
        for p in path:
            out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else str(p))
        return out or "(top)"

    @staticmethod
    def _id_key(k):
        if not isinstance(k, str):
            return False
        kl = k.lower().replace("_", "").replace("-", "")
        if kl in ID_KEYS:
            return True
        if PHONE_KEY.search(k) or k.lower() in ("id", "resourcetype"):
            return False
        return bool(ID_SUFFIX.search(k)) and not k.lower().endswith(("paid", "valid", "void", "grid"))

    @staticmethod
    def _near(path):
        """The lowercased key nearest above a field's own (past list indexes), or None."""
        return next((p.lower() for p in reversed(path[:-1]) if isinstance(p, str)), None)

    def _context(self, path, rt, parent):
        """"person", "org", "either" or None: whose name a "name" or "display" field holds, from the keys above it."""
        if "resourceType" in parent and (rt in PERSON_RT or rt == "FamilyMemberHistory"):
            return "person"
        near = self._near(path)
        if near in PERSON_LISTS or (near == "card" and "emergency" in path):   # a relative's, the card's own
            return "person"
        if "resourceType" in parent and rt in ORG_RT:
            return "org"
        seen = 0
        for p in reversed(path[:-1]):
            if isinstance(p, int) or (len(p) <= 4 and any(c.isdigit() for c in p)) or re.fullmatch(r"[A-Za-z]{0,3}[-_]?\d+", p):
                continue
            if PERSON_HINT.match(p):
                return "either"
            if ORG_HINT.match(p):
                return "org"
            seen += 1
            if seen >= 2:
                break
        return None

    def _times_after(self, x, out):
        """A list whose first item is a Unix time that moved ([start, end, "deep"], a run of sample times): a later
        number of the same unit within about 400 days of it is a time too and moves with it, so end - start can't
        give the shift; a value or a code beside it ([t, 98], [t, 1200000000]) is far from it and stays."""
        if self.collecting or not x or not isinstance(x[0], (int, float)) or isinstance(x[0], bool):
            return out
        ms = abs(x[0]) >= 10 ** 11
        step = self.offset.days * 86400 * (1000 if ms else 1)
        if not step or out[0] != x[0] + step:
            return out
        near = 400 * 86400 * (1000 if ms else 1)
        for i in range(1, len(x)):
            v = x[i]
            if (isinstance(v, (int, float)) and not isinstance(v, bool) and out[i] == v
                    and (abs(v) >= 10 ** 11) == ms and abs(v - x[0]) <= near):
                self.count("dates")
                out[i] = v + step
        return out

    def _field(self, k, x, parent, path, rt):
        if isinstance(x, dict):
            return self._walk(x, path, rt, k)
        if isinstance(x, list):
            out = [self._field(k, v, parent, path + (i,), rt) for i, v in enumerate(x)]
            try:
                return self._times_after(x, out)
            except RecursionError:
                raise
            except Exception:   # a time beside a number too large to compare ([1e999, 10**400]): the list is left out
                if self.collecting:
                    return x
                self.report.uncleaned[self.rel] += 1
                return None
        try:
            return self._value(k, x, parent, path, rt)
        except Exception:   # one odd value never stops the run: it is left out (null) and the report names its file
            if self.collecting:
                return x
            self.report.uncleaned[self.rel] += 1
            return None

    def _value(self, k, x, parent, path, rt):
        if x is None or isinstance(x, bool):
            return x
        kl = k.lower() if isinstance(k, str) else ""
        kn = kl.replace("_", "").replace("-", "").replace(" ", "")
        if isinstance(x, (int, float)):
            if (self._id_key(k) and not (rt and kl == "id")) or kn in ID_IF_DIGIT:
                return self.ident(x)
            if PHONE_KEY.search(kn) and not kn.endswith(("type", "use")):
                return self.phone(x)
            if BIRTH_KEY.search(kn) and (isinstance(x, int) or x.is_integer()) and 19000101 <= x <= 21991231:   # "dob": 19780623
                bv = self.birth(str(int(x)))
                if isinstance(bv, str) and bv.isdigit():
                    return type(x)(int(bv))
            if BIRTH_DAY_KEY.search(kn) and not NOT_BIRTH_DAY.search(kn) and 10 ** 7 <= abs(x) < 10 ** 14:
                return self.birth_epoch(x)   # "dob": 267408000000, a Unix time
            keyed = bool(DATE_KEY.search(kl))
            if keyed and isinstance(x, int) and 19000101 <= x <= 21991231:   # "date": 20261128
                dv = self.date_value(str(x))
                if dv is not None and dv.isdigit():
                    return int(dv)
            # a time under a key that may hold one: not a code, a count or a value, and in a list ([t, value])
            # only its first item
            maybe = not (NOT_TIME_KEY.search(kn) or kl == "id" or kn in KEEP_KEYS or kn.endswith(KEEP_SUFFIXES)
                         or (path and isinstance(path[-1], int) and path[-1] != 0))
            if (keyed or maybe) and (new := self.epoch(x, keyed)) is not None:
                return new
            if self.jitter and kn in VALUE_KEYS and not any(isinstance(p, str) and NOT_VALUE_CTX.search(p) for p in path):
                return self.jitter_value(x)
            return x
        if not isinstance(x, str) or not x.strip():
            return x
        where = self._where(path)
        if BIRTH_KEY.search(kn):
            return self.birth(x, where=where)
        if kl == "id" and rt and "resourceType" in parent:
            return self.ident(x)
        if kl in ("reference", "fullurl"):
            return self._reference(x)
        if kn.endswith("uid") and re.fullmatch(r"(?:urn:oid:)?\d+(?:\.\d+)+", x):   # a DICOM study's or series' UID
            pre = "urn:oid:" if x.startswith("urn:oid:") else ""
            return pre + self.oid(x[len(pre):])
        if kn in USER_KEYS:
            return self.username(x)
        if kn in IP_KEYS:
            return self.ip(x)
        if kn == "ref" and self._near(path) == "appeals":   # (#1673) the plan's reference for an appeal of a claim
            return self.ident(x)
        if kn in ID_IF_DIGIT and any(c.isdigit() for c in x):
            return self.ident(x)
        if kn == "npi" or self._id_key(k):
            if self.keep_orgs and (rt in ORG_RT or self._context(path, rt, parent) == "org"):
                return x
            return self.ident(x, kind="npi" if "npi" in kn else "id")
        if PHONE_KEY.search(kn) and not kn.endswith(("type", "use")):
            return self.phone(x)
        if EMAIL_KEY.search(kn):
            return self.email(x)
        if STREET_KEY.match(kn):
            return self.address_text(x) if kn in ("address", "addr", "streetaddress") else self.street(x)
        if CITY_KEY.match(kn):
            return self.city(x)
        if POSTAL_KEY.match(kn):
            return self.postal(x)
        if kn in KEEP_KEYS or kn.endswith(KEEP_SUFFIXES):
            if re.match(r"(?i)\s*data:", x):   # an inline picture or file (Patient.photo, Attachment.url)
                return self.text(x.strip(), flag=False)
            if kn in ("url",) and not re.match(r"(?i)^[a-z][a-z0-9+.-]*:", x) and "/" in x:
                return self._url_path(x)
            return x
        if kn in PERSON_NAME_KEYS:
            return self.person(x, field=True)
        if kn == "to" and self._near(path) in PERSON_LISTS:   # whom a records request went to
            return self.either(x)
        if kn in EITHER_KEYS:
            return self.either(x)
        if kn in ORG_KEYS:
            return self.org(x)
        if kn in ("name", "display", "displayname", "fullname", "title") or kn.endswith("name"):
            if kn == "display" and ("code" in parent or "system" in parent):
                return self.text(x, flag=False)
            ctx = self._context(path, rt, parent) if kn in ("name", "display", "displayname", "fullname") else None
            if ctx is None and kn.endswith("name") and kn not in ("name", "displayname"):
                stem = kn[:-4]
                if PERSON_HINT.match(stem) or stem in ("patient", "member", "provider", "doctor", "user", "employee"):
                    ctx = "either"
                elif ORG_HINT.match(stem):
                    ctx = "org"
            if ctx == "person":
                return self.person(x, field=True)
            if ctx == "org":
                return self.org(x)
            if ctx == "either":
                return self.either(x)
        dv = self.date_value(x, compact=bool(DATE_KEY.search(kl)))
        if dv is None and DATE_KEY.search(kl):
            dv = self.epoch(x, keyed=True)
        if dv is not None:
            return dv
        if not self.collecting and len(x) >= 4 and x in self.ids:
            return self.ident(x)
        if self.jitter and kn in VALUE_KEYS and NUMBER.match(x) and \
                not any(isinstance(p, str) and NOT_VALUE_CTX.search(p) for p in path):
            return self.jitter_value(x)
        if kn in NOTE_KEYS or (kn in ("text", "value", "content", "html", "string") and any(
                isinstance(p, str) and p.lower() in NOTE_CTX for p in path[-4:-1])):
            return self.note(x, where)
        return self.text(x, where)

    def _reference(self, x):
        """A FHIR reference or fullUrl: the id at its end changed as the resource's own id is."""
        m = re.match(r"^(.*?[/:])([^/:]+?)(/_history/[^/]+)?$", x)
        if not m or x.startswith("#"):
            return x
        return m.group(1) + self.ident(m.group(2)) + (m.group(3) or "")


# ------------------------------------------------------------------ XML (streamed with expat)

TIME_ELEMENTS = {"effectiveTime", "low", "high", "center", "time", "birthTime", "deceasedTime", "expectedUseTime",
                 "useablePeriod", "validTime"}
PERSON_PARENTS = {"patient", "assignedPerson", "guardianPerson", "associatedPerson", "relatedPerson", "informant",
                  "person", "subjectPerson", "maintainingPerson", "intendedRecipient"}
ORG_PARENTS = {"representedOrganization", "representedCustodianOrganization", "serviceProviderOrganization",
               "providerOrganization", "scopingOrganization", "wholeOrganization", "organization",
               "manufacturerOrganization", "receivedOrganization", "assignedCustodian", "location",
               "healthCareFacility", "playingDevice"}
XML_KEEP_ATTRS = {"code", "codeSystem", "codeSystemName", "codeSystemVersion", "classCode", "moodCode", "typeCode",
                  "unit", "type", "use", "nullFlavor", "negationInd", "inversionInd", "operator",
                  "institutionSpecified", "representation", "mediaType", "ID", "IDREF", "lang", "contextConductionInd",
                  "determinerCode", "key", "workoutActivityType", "durationUnit", "totalDistanceUnit",
                  "totalEnergyBurnedUnit", "sourceVersion", "locale", "displayable",
                  "contextControlCode", "styleCode", "href", "schemaLocation", "noNamespaceSchemaLocation"}
# (#1240.3) an Apple Health source or device's name: its owner's, before 's ("Robin Ellis's Apple Watch") or after the
# device in the phone's language ("iPhone de Robin", "Apple Watch von Robin"); a device's fields, and its own numbers
_W = r"[^\W\d_][^\W\d_'’-]*"   # a word in any script ("Zoë", "Søren", "José"); its case is checked as it's replaced
DEVICE_WORDS = r"(?:iPhone|iPad|iPod|Apple\s+Watch|Watch|MacBook(?:\s+(?:Air|Pro))?|Mac|AirPods(?:\s+Pro)?)"
DEVICE_OWNER = re.compile(rf"(?<![^\W\d_])((?:{_W}\s+){{0,2}}{_W}?[^\W\d_])(['’]s)(?=\s|$)")
# the genitive without an apostrophe, a Scandinavian or German phone's own name: "Robins iPhone", "Jürgens Apple Watch"
DEVICE_GENITIVE = re.compile(rf"(?<![^\W\d_])((?:{_W}\s+){{0,2}}{_W}?[^\W\d_'’-])(s)(?=\s+{DEVICE_WORDS}(?![^\W\d_]))")
DEVICE_OF = re.compile(rf"({DEVICE_WORDS}\s+(?:de|di|da|do|du|von|van|av|för|fra|från|dla|od)\s+)({_W}(?:\s+{_W}){{0,2}})")
DEVICE_FIELD = re.compile(r"((?:^|(?<=, )|(?<=<<))(\w+):)((?:(?!, \w+:)[^>])*)")   # up to the next ", field:", so a comma in a name stays in it
DEVICE_IDS = {"localIdentifier", "UDIDeviceIdentifier"}
MATERIAL = {"MMAT", "MAT", "CHEM", "FOOD"}   # a playingEntity that is a substance (an allergy's): its name is kept
APPLE_DATES = {"startDate", "endDate", "creationDate", "dateComponents", "date"}
APPLE_RECORD = {"Record", "Workout", "Correlation", "ActivitySummary", "WorkoutEvent", "WorkoutStatistics", "MetadataEntry",
                "InstantaneousBeatsPerMinute", "HeartRateVariabilityMetadataList", "WorkoutRoute", "FileReference",
                "ClinicalRecord", "Audiogram", "SensitivityPoint", "VisionPrescription", "Me", "ExportDate"}
# C-CDA, Apple Health, an XDM package's list, an OFX 2 bank or card statement (#1164)
KNOWN_XML = {"ClinicalDocument", "HealthData", "SubmitObjectsRequest", "OFX"}
DOCTYPE = re.compile(r"<!DOCTYPE\s+[A-Za-z_][\w.:-]*(?:\s+(?:SYSTEM|PUBLIC)\s+(?:\"[^\"]*\"|'[^']*')(?:\s+(?:\"[^\"]*\"|'[^']*'))?)?"
                     r"\s*(?:\[(?P<subset>.*?)\]\s*)?>", re.S)


def _local(q):
    return q.rsplit(":", 1)[-1]


def _esc_text(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\r", "&#13;")


def _esc_attr(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
            .replace("\t", "&#9;").replace("\n", "&#10;").replace("\r", "&#13;"))


class XmlFile:
    """One XML file: every element, attribute and piece of text re-written in order, with the rules for C-CDA
    (names, addresses, telecoms, ids, HL7 timestamps, narrative), Apple Health (dates, sources, the owner's birth
    date) and anything else (dates, free text). Comments are left out; a DOCTYPE is kept only without entities."""

    def __init__(self, an, src, dst):
        self.an, self.src, self.dst = an, src, dst
        self.stack, self.buf, self.pending = [], [], None
        self.out = None
        self.root = None

    def run(self):
        with open(self.src, "rb") as f:
            head = f.read(MB)
        text_head = self._decode_head(head)
        doctype = None
        m = DOCTYPE.search(text_head)
        if re.search(r"<!\s*ENTITY", text_head, re.I):
            raise Skip("it declares XML entities, which can be used to attack the reader, so it wasn't read")
        if m:
            doctype = m.group(0)
        p = xml.parsers.expat.ParserCreate()
        p.ordered_attributes = True
        p.specified_attributes = True   # only what the file says, not a DTD's defaults
        p.buffer_text = True
        p.buffer_size = 1 << 16
        p.SetParamEntityParsing(xml.parsers.expat.XML_PARAM_ENTITY_PARSING_NEVER)
        p.StartElementHandler = self.start
        p.EndElementHandler = self.end
        p.CharacterDataHandler = self.chars
        p.ProcessingInstructionHandler = self.pi
        p.XmlDeclHandler = self.decl
        p.StartDoctypeDeclHandler = lambda *a: self.write((doctype + "\n") if doctype else "")
        p.EntityDeclHandler = self._refuse_entity
        p.UnparsedEntityDeclHandler = self._refuse_entity
        p.ExternalEntityRefHandler = self._refuse_entity
        self.out = None if self.an.collecting else open(self.dst, "w", encoding="utf-8", newline="")
        try:
            with open(self.src, "rb") as f:
                while piece := f.read(MB):
                    p.Parse(piece, False)
                p.Parse(b"", True)
        except xml.parsers.expat.ExpatError as e:
            raise Skip(f"it isn't well-formed XML ({e})") from None
        finally:
            if self.out:
                self.out.close()
        return self.root

    @staticmethod
    def _decode_head(head):
        if head.startswith((b"\xff\xfe", b"\xfe\xff")):
            return head.decode("utf-16", "replace")
        return head.decode("utf-8", "replace")

    def _refuse_entity(self, *a):
        raise Skip("it declares XML entities, which can be used to attack the reader, so it wasn't read")

    def write(self, s):
        if self.out and s:
            self.out.write(s)

    def decl(self, version, encoding, standalone):
        self.write('<?xml version="%s" encoding="UTF-8"%s?>\n' % (version or "1.0",
                                                                  ' standalone="yes"' if standalone == 1 else ""))

    def pi(self, target, data):
        self.flush()
        self._close_pending()
        data = self.an.text(data, flag=False)   # <?generator date="..."?>: its dates and names too
        self.write(f"<?{target} {data}?>" + ("" if self.stack else "\n"))

    def _close_pending(self):
        if self.pending is not None:
            self.write(self.pending + ">")
            self.pending = None

    def chars(self, data):
        self.buf.append(data)

    def flush(self):
        if not self.buf:
            return
        run = "".join(self.buf)
        self.buf = []
        if run.strip():
            run = self.text_run(run)
        self._close_pending()
        self.write(_esc_text(run))

    def start(self, name, attrs):
        self.flush()
        self._close_pending()
        local = _local(name)
        if self.root is None:
            self.root = local
        pairs = list(zip(attrs[::2], attrs[1::2]))
        ad = {_local(k): v for k, v in pairs}
        entry = {"q": name, "l": local, "a": ad, "id": "ID" in ad or bool(self.stack and self.stack[-1]["id"])}
        if local == "tr":   # (#1240.2) a narrative table's cells, by column, to read each under its heading
            entry["col"] = 0
        elif local in ("td", "th"):
            tr = next((x for x in reversed(self.stack) if x["l"] == "tr"), None)
            if tr is not None:
                entry["col"] = tr["col"]
                tr["col"] += 1
        self.stack.append(entry)
        new = [(k, self.attr(entry, _local(k), k, v)) for k, v in pairs]
        if self.out:
            self.pending = "<" + name + "".join(f' {k}="{_esc_attr(v)}"' for k, v in new)

    def end(self, name):
        self.flush()
        if self.pending is not None:
            self.write(self.pending + "/>")
            self.pending = None
        else:
            self.write(f"</{name}>")
        self.stack.pop()

    # -------------------------------------------------------------- classification
    def _has(self, *names):
        return any(e["l"] in names for e in self.stack)

    def _parent(self, n=1):
        return self.stack[-1 - n]["l"] if len(self.stack) > n else ""

    def _name_kind(self):
        """For a <name> element: "person", "org", "place" or None (a drug or device name: kept)."""
        parent = self._parent(1)
        if parent in PERSON_PARENTS:
            return "person"
        if parent == "playingEntity":   # (#1240.2) a place's, an organisation's, a substance's, or else a person's
            cls = self.stack[-2]["a"].get("classCode")   # (a policy holder, a healthcare agent)
            if cls in ("PLC", "ORG"):
                return "org"
            if cls in MATERIAL or (len(self.stack) > 2 and self.stack[-3]["a"].get("classCode") == "MANU"):
                return None
            return "person"
        if parent in ORG_PARENTS or parent.endswith("Organization"):
            return "org"
        if parent == "place":
            return "place"
        return None

    def attr(self, e, kl, k, v):
        an, l, a = self.an, e["l"], e["a"]
        if k.startswith("xmlns") or not v:
            return v
        if l == "telecom" and kl == "value":
            return an.contact(v)
        if kl == "assigningAuthorityName":   # (#1240.2) the health system, or the insurer, that gave the number
            return an.org(v)
        if l in ("id", "setId"):
            if kl == "extension":
                org = self._has(*ORG_PARENTS) or self._parent(1).endswith("Organization")
                if an.keep_orgs and org:
                    return v
                return an.ident(v, kind="npi" if a.get("root") == "2.16.840.1.113883.4.6" else "id")
            if kl == "root":
                if v.startswith("2.16.840.1.113883.") or (an.keep_orgs and self._has(*ORG_PARENTS)):
                    return v
                if re.fullmatch(r"[\d.]+", v):
                    return an.oid(v)
                return an.ident(v)
        if kl == "value" and BIRTH_KEY.search(l.replace("_", "").replace("-", "")):   # FHIR XML <birthDate value>
            return an.birth(v)
        if kl == "value" and "unit" not in a and (l in TIME_ELEMENTS or str(a.get("type", "")).endswith("TS")):
            if HL7_TS.match(v.strip()):
                return an.birth(v) if l == "birthTime" else an.hl7(v)
        if kl == "value" and l == "value" and a.get("type") == "PQ" and not self._has("referenceRange"):
            return an.jitter_value(v)
        if (l == "Me" and "DateOfBirth" in kl) or BIRTH_KEY.search(kl.replace("_", "").replace("-", "")):
            return an.birth(v)
        if kl in APPLE_DATES or (l == "ExportDate" and kl == "value"):
            return an.quick_date(v)
        if l == "ClinicalRecord" and kl == "sourceName":   # a Health Records entry: the health system it came from
            return an.org(v)
        if l == "ClinicalRecord" and kl == "sourceURL" and not an.keep_orgs:   # that health system's own server
            return re.sub(r"(?i)^(https?://)[^/]+", r"\1fhir.example.org", v)
        if kl in ("sourceName", "device"):
            return an.device(v)
        if l == "Record" and kl == "value":
            return an.jitter_value(v)
        if kl == "path" and l == "FileReference":
            return an.path(v)
        if kl == "href" and not v.startswith("#"):   # a link out: mailto:, ?mrn=..., a data: address
            return an.text(v, flag=False)
        if kl in XML_KEEP_ATTRS or kl in ("root", "extension", "type"):
            return v
        if kl == "value" and l in APPLE_RECORD:
            dv = an.date_value(v)
            return dv if dv is not None else an.text(v, flag=False)
        dv = an.date_value(v, compact=False)
        if dv is not None:
            return dv
        return an.text(v, flag=False)

    def text_run(self, run):
        an, e = self.an, self.stack[-1] if self.stack else None
        if e is None:
            return run
        l = e["l"]
        lead, core, trail = re.match(r"^(\s*)(.*?)(\s*)$", run, re.S).groups()
        cell, table = self._cell()
        if cell is not None and cell["l"] == "th" and "col" in cell:
            heads = table.setdefault("heads", {})
            heads[cell["col"]] = heads.get(cell["col"], "") + " " + core
        head = (table or {}).get("heads", {}).get(cell.get("col")) if cell is not None and cell["l"] == "td" else None
        head_all = (table or {}).get("heads", {}).get(cell.get("col")) if cell is not None else None
        if self.root == "OFX":   # (#1164) a bank or card statement: each leaf by its tag, as in OFX 1
            new = ofx_leaf(an, l, core, self.where())
        elif l in ("given", "family", "prefix", "suffix") and self._parent(1) == "name":
            new = core if l in ("prefix", "suffix") else an.person(core, role=l)
        elif l == "name":
            kind = self._name_kind()
            new = {"person": an.person, "org": an.org, "place": an.city}.get(kind, lambda s: an.text(s, flag=False))(core)
        elif self._has("addr"):
            new = {"streetAddressLine": an.street, "city": an.city, "county": an.city, "postalCode": an.postal,
                   "state": lambda s: s, "country": lambda s: s, "addr": an.address_text,
                   "houseNumber": an.ident}.get(l, an.street)(core)
        elif head and CSV_ID.search(head) and not re.search(r"(?i)code|phone|type|status", head) and re.search(r"\d", core):
            new = an.ident(core)   # (#1240.2) a cell under "Member ID", "Policy number": an identifier, however short
        elif self.an.jitter and cell is not None and not NOT_VALUE_CTX.search(
                (head_all or "") + " " + str(cell["a"].get("ID", "")).replace("rng", "range")) \
                and (nv := self._cell_values(core)) is not None:
            new = nv   # (#1594) a narrative table's measurements move as the entries' coded values do
        elif l == "text" and e["a"].get("representation") == "B64":
            new = an._data(core, media_kind(e["a"].get("mediaType")), (self.where(),))
        elif self._has("text") and self._has("section", "nonXMLBody", "act", "observation", "substanceAdministration",
                                               "encounter", "procedure", "supply", "organizer"):
            in_table = self._has("td", "th", "item", "caption") or e["id"]
            if an.notes == "replace" and not in_table and _words(core) >= 6 and self._has("section", "nonXMLBody"):
                new = an.note(core, self.where())
            else:
                new = an.text(core, self.where() if _words(core) >= 6 else None)
        elif self.root == "HealthData":
            new = an.text(core, flag=False)
        elif BIRTH_KEY.search(l.replace("_", "").replace("-", "")):   # <dob>, <DateOfBirth> in an XML of its own
            new = an.birth(core, where=self.where())
        else:
            new = an.date_value(core) or an.text(core, self.where())
        return lead + new + trail

    _MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
    NARRATIVE_TOKEN = re.compile(
        r"(?i)(?P<date>\d{1,4}\s*[-/.]\s*\d{1,2}\s*[-/.]\s*\d{1,4}"
        r"|\d{1,2}(?:st|nd|rd|th)?\s+" + _MON + r"(?:,?\s+\d{4})?"
        r"|\b" + _MON + r"\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\b" + _MON + r"\s+\d{4})"
        r"|(?P<num>(?<![\w.,-])[<>]?=?\d+(?:[.,]\d+)?(?![\w-]|[.,]\d))")

    def _cell_values(self, core):
        """A narrative cell's text with its dates moved, every other number jittered and the rest cleaned as text, or
        None when it has no number outside a date. (#1594)"""
        if not any(m.group("num") for m in self.NARRATIVE_TOKEN.finditer(core)):
            return None   # no number outside a date
        cleaned = self.an.text(core, flag=False)   # the dates move first; their text is then left alone
        return self.NARRATIVE_TOKEN.sub(lambda m: m.group() if m.group("date") else self.an.jitter_value(m.group()), cleaned)

    def where(self):
        return "/".join(e["l"] for e in self.stack[-4:])

    def _cell(self):
        """(the td or th the text is in, its table), or (None, None)."""
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["l"] in ("td", "th"):
                return self.stack[i], next((x for x in reversed(self.stack[:i]) if x["l"] == "table"), None)
            if self.stack[i]["l"] in ("table", "section"):
                break
        return None, None


# ------------------------------------------------------------------ CSV and text

def read_text(path):
    """(text, encoding, bom, newline) for a text file: UTF-8 (with or without BOM), UTF-16, or Windows-1252."""
    if os.path.getsize(path) > MAX_WHOLE:
        raise Skip(f"it is larger than {MAX_WHOLE // MB} MB, more than this tool reads as text")
    with open(path, "rb") as f:
        raw = f.read()
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if raw.startswith(bom):
            text = raw[len(bom):].decode(enc, "replace")
            break
    else:
        bom = b""
        try:
            text, enc = raw.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            text, enc = raw.decode("cp1252", "replace"), "cp1252"
    newline = "\r\n" if "\r\n" in text[:65536] else "\n"
    return text, enc, bom, newline


def write_text(path, text, enc, bom):
    with open(path, "wb") as f:
        f.write(bom + text.encode(enc, "replace"))


def sniff_delimiter(text):
    """The delimiter of a table (",", tab, ";" or "|"), or None if the text isn't one."""
    lines = [ln for ln in text.splitlines()[:40] if ln.strip()]
    if len(lines) < 2:
        return None
    best, best_score = None, 0
    for d in ("\t", ",", ";", "|"):
        counts = [ln.count(d) for ln in lines]
        common = collections.Counter(c for c in counts if c).most_common(1)
        if not common:
            continue
        n, hits = common[0]
        if n >= 1 and hits >= max(2, len(lines) * 0.6) and hits * n > best_score:
            best, best_score = d, hits * n
    return best


def text_is_table(text, delim):
    """Whether a .txt that sniff_delimiter read as a table is one (#1528): its lines have a consistent column count
    (most within one of the first line's) and short cells (none over six words or ending in a full stop), and, with
    a comma, its first line is a header of three or more columns. Anything else, a letter, is removed."""
    if not delim:
        return False
    lines = [ln for ln in text.splitlines()[:40] if ln.strip()]
    rows = [[c.strip().strip('"') for c in ln.split(delim)] for ln in lines]
    if not rows or any(len(c.split()) > 6 or c.endswith(".") for r in rows for c in r):
        return False
    if sum(abs(len(r) - len(rows[0])) <= 1 for r in rows) * 2 <= len(rows):
        return False
    if delim == ",":
        return len(rows[0]) >= 3 and all(c and len(c) <= 40 and len(c.split()) <= 4 and not re.search(r"[!?:]$", c)
                                         for c in rows[0])
    return True


def csv_columns(header):
    kinds = []
    for h in header:
        h = (h or "").strip()
        if CSV_BIRTH.search(h):
            k = "birth"
        elif CSV_PHONE.search(h):
            k = "phone"
        elif CSV_EMAIL.search(h):
            k = "email"
        elif CSV_POSTAL.search(h):
            k = "postal"
        elif CSV_CITY.search(h):
            k = "city"
        elif CSV_STREET.search(h):
            k = "street"
        elif CSV_PERSON.search(h) and not CSV_NOT_PERSON.search(h):
            k = "either"
        elif CSV_ORG.search(h) and not CSV_NOT_PERSON.search(h):
            k = "org"
        elif CSV_ID.search(h) and not re.search(r"(?i)code|phone|type|status", h):
            k = "id"
        elif CSV_DATE.search(h) and not re.search(r"(?i)\bunit|\bcode", h):
            k = "date"
        elif CSV_VALUE.search(h):
            k = "value"
        elif CSV_NOTE.search(h):
            k = "note"
        else:
            k = "text"
        kinds.append(k)
    return kinds


def dayfirst_of(values):
    """True, False or None (can't tell) for a column of slash or dot dates."""
    first = second = 0
    for v in values:
        m = re.match(r"^\s*(\d{1,2})([/.-])(\d{1,2})\2\d{2,4}", v or "")
        if not m:
            continue
        if m.group(2) == ".":
            return True
        if int(m.group(1)) > 12:
            first += 1
        elif int(m.group(3)) > 12:
            second += 1
    return True if first > second else (False if second > first else None)


def apple_ecg_rows(an, rows):
    """An Apple Health export's ECG file (#182, electrocardiograms/*.csv): ten "key,value" lines in Apple's order (Name,
    Date of Birth, Recorded Date, Classification, Symptoms, Software Version, Device, Sample Rate, Lead, Unit; named
    in the export's language), a blank line, then one sample a line. The rows cleaned, or None when it isn't one."""
    if len(rows) < 12 or not all(len(r) == 2 for r in rows[:10]) or any(c.strip() for c in rows[10]):
        return None
    if not all(len(r) == 1 and re.fullmatch(r"\s*-?\d+(?:[.,]\d+)?\s*", r[0]) for r in rows[11:200] if r):
        return None
    out = [list(r) for r in rows]
    out[0][1] = an.person(rows[0][1])
    out[1][1] = an.birth(rows[1][1])
    out[2][1] = an.date_value(rows[2][1]) or an.text(rows[2][1], flag=False)
    return out   # the symptoms are Apple's own list's words; classification, device and the rest are the watch's


def csv_file(an, dst, text, enc, bom, newline, delim):
    csv.field_size_limit(MAX_WHOLE)
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
    if (ecg := apple_ecg_rows(an, rows)) is not None:   # (#182)
        if not an.collecting:
            buf = io.StringIO(newline="")
            csv.writer(buf, delimiter=delim, lineterminator=newline, quoting=csv.QUOTE_MINIMAL).writerows(ecg)
            write_text(dst, buf.getvalue(), enc, bom)
        return
    lengths = collections.Counter(len(r) for r in rows if len(r) >= 2)
    width = lengths.most_common(1)[0][0] if lengths else 0
    hi = next((i for i, r in enumerate(rows) if len(r) == width), None)
    out = []
    kinds = csv_columns(rows[hi]) if hi is not None else []
    header = rows[hi] if hi is not None else []
    dfirst = {}
    for c, k in enumerate(kinds):
        if k in ("date", "birth"):
            dfirst[c] = dayfirst_of(r[c] for r in rows[hi + 1:] if len(r) > c)
    kept = set()   # (#1240.1) the columns it couldn't classify that kept words: named in the report
    for i, row in enumerate(rows):
        if hi is None or i < hi:   # above the header ("Claims for <name>"): named in the report, whatever its length
            out.append([an.text(c, flag=False) for c in row])
            if not an.collecting and any(LETTERS.search(c) for c in out[-1]):
                where = f"line {i + 1}" if hi is not None else "every line (it found no header)"
                if (an.rel, where) not in an.report.kept_cells[-1:]:
                    an.report.kept_cells.append((an.rel, where))
            continue
        if i == hi:
            out.append([an.text(c, flag=False) for c in row])
            continue
        new = []
        for c, cell in enumerate(row):
            k = kinds[c] if c < len(kinds) else "text"
            where = f"line {i + 1}, column {header[c].strip() if c < len(header) else c + 1}"
            if not cell.strip():
                new.append(cell)
            elif k == "birth":
                new.append(an.birth(cell, dfirst.get(c), where))
            elif k == "date":
                seen = an.report.unread_dates[an.rel] if not an.collecting else 0
                dv = an.date_value(cell, dfirst.get(c))   # unchanged (the shift is never 0) is unread, counted once
                if (dv is None or dv == cell and an.report.unread_dates[an.rel] == seen) and not an.collecting and re.search(r"\d", cell) and not re.fullmatch(
                        r"\s*\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp]\.?[Mm]\.?)?\s*", cell):
                    an.report.unread_dates[an.rel] += 1
                new.append(dv if dv is not None else an.text(cell, flag=False, dayfirst=dfirst.get(c)))
            elif k == "phone":
                new.append(an.phone(cell))
            elif k == "email":
                new.append(an.email(cell))
            elif k == "street":
                new.append(an.address_text(cell))
            elif k == "city":
                new.append(an.city(cell))
            elif k == "postal":
                new.append(an.postal(cell))
            elif k == "either":
                new.append(an.either(cell))
            elif k == "org":
                new.append(an.org(cell))
            elif k == "id":
                new.append(an.ident(cell))
            elif k == "value":
                new.append(an.jitter_value(cell))
            elif k == "note":
                new.append(an.note(cell, where))
            else:
                new.append(an.text(cell, flag=False))
                if not an.collecting and LETTERS.search(new[-1]):
                    kept.add(c)
        out.append(new)
    if an.collecting:
        return
    for c in sorted(kept):   # by the header's name as the copy has it
        name = out[hi][c].strip() if hi is not None and c < len(out[hi]) and out[hi][c].strip() else str(c + 1)
        an.report.kept_cells.append((an.rel, f'column "{name}"'))
    buf = io.StringIO(newline="")
    w = csv.writer(buf, delimiter=delim, lineterminator=newline, quoting=csv.QUOTE_MINIMAL)
    for r in out:
        w.writerow(r)
    result = buf.getvalue()
    if not text.endswith(("\n", "\r")) and result.endswith(newline):
        result = result[:-len(newline)]
    write_text(dst, result, enc, bom)


def text_file(an, dst, text, enc, bom):
    new = an.note(text, "the whole file")   # replaced, or with --keep-notes cleaned (markup without its comments)
    if not an.collecting:
        write_text(dst, new, enc, bom)


# ------------------------------------------------------------------ OFX and QFX bank and card statements (#1164)
# OFX 1 is SGML (a header of NAME:VALUE lines, then leaves never closed: <TRNAMT>-40.00) and is cleaned here; OFX 2 is
# XML, read by XmlFile, whose leaves go through ofx_leaf too. Each leaf is cleaned by its tag's name.

OFX_EXT = {".ofx", ".qfx", ".qbo"}
OFX_PAYEES = {"NAME", "PAYEE", "EXTDNAME"}   # a business or a person
# What says a payee is a business: a care or business word that is no one's name, not a word a bank's line uses for how
# the money moved ("POS DEBIT JANE DOE", "BANK TRANSFER TO KIM PARK", "MONEY ORDER"), nor a digit, "#", "&" or the
# number of words, which a check, transfer or Zelle line has whoever is paid (#1164 review I1). Not a word that is also
# a given name or a surname ("RITA CROSS", "AMY WING", "JO SENIOR", "THE NGUYEN FAMILY", "MARY ST JOHN", "FLOOR
# JANSEN", "ANA PLAZA") or a person's initials ("PC", "CT"), which would keep that person whole with
# --keep-organisations (review round 2); "FAMILY DENTAL" and "FAMILY PRACTICE" still have a care word.
OFX_BUSINESS = ORG_WORDS - ORG_GLUE - {"pos", "bank", "branch", "order", "express"} - {
    "ward", "wing", "cross", "blue", "senior", "st", "saint", "mount", "tower", "city", "new", "old", "first", "life",
    "choice", "family", "home", "floor", "plaza", "pc", "ct"}
# The words a bank's line starts with to say how the money moved, kept only there: in the payee's leading run of these
# words, digits, "TO" and "*" ("POS DEBIT", "ONLINE TRANSFER TO", "CHECK 1042 TO"). After it each is a word of the
# payee's name like any other ("ZELLE TO MICHELLE BRANCH", "EDDIE MONEY", "JOHN BANK"), replaced and sought in every
# text (review round 2). A service's name, Zelle or Venmo, is replaced as the payee's other words are.
OFX_LINE = {"pos", "debit", "credit", "check", "cheque", "transfer", "xfer", "online", "payment", "pmt", "bank",
            "branch", "ach", "atm", "withdrawal", "deposit", "purchase", "recurring", "mobile", "web", "conf", "ref",
            "money", "order", "express"}
OFX_RUN = OFX_LINE | {"to"}
OFX_WORD = re.compile(r"[^\W\d_][^\W\d_'’]*")
# Where a business's line names the person paid: "ZELLE TO", "PAYMENT TO", "VENMO *" (and "SQ *": a person, to be safe)
OFX_TO = re.compile(r"\*|(?<![^\W\d_])(?i:to)(?![^\W\d_])")
OFX_DIGITS = re.compile(r"\d{4,}")   # in any script
OFX_MASKS = ((0xE000, 0xF900), (0xF0000, 0xFFFFE))   # private-use characters, no rule's word, digit or separator
OFX_NOTES = {"MEMO", "MESSAGE", "DESC", "MKTGINFO"}
OFX_IDS = {"ACCTID", "BANKID", "BRANCHID", "FITID", "CORRECTFITID", "SRVRTID", "CHECKNUM", "REFNUM", "PAYEEID",
           "PAYEELSTID", "FID", "TRNUID", "USERID", "ACCTKEY", "CLTCOOKIE", "SESSCOOKIE", "INTU.BID", "INTU.USERID"}
OFX_ADDRESS = {"ADDR1": "street", "ADDR2": "street", "ADDR3": "street", "CITY": "city", "POSTALCODE": "postal",
               "PHONE": "phone"}
OFX_KEEP = {"TRNTYPE", "CURDEF", "CURSYM", "CURRATE", "ACCTTYPE", "SIC", "CODE", "SEVERITY", "LANGUAGE", "STATE",
            "COUNTRY"}   # and every amount (a tag ending AMT)
OFX_TAG = re.compile(r"/?[A-Za-z][A-Za-z0-9._]{0,31}")   # as the importer's: any other "<...>" is no tag
OFX_HEADER = re.compile(r"(\s*)([A-Z]+)(:)([^\s<]*)(\s*)")
OFX_ENTITY = re.compile(r"&(#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|amp|lt|gt|quot|apos);")
OFX_DT = re.compile(r"([0-9]{8}(?:[0-9]{2}){0,3}(?:\.[0-9]+)?)(.*)", re.S)
_OFX_NAMED = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}


def _ofx_entity(m):
    name = m[1]
    if name in _OFX_NAMED:
        return _OFX_NAMED[name]
    n = int(name[2:], 16) if name[1] in "xX" else int(name[1:])
    return chr(n) if 0 < n <= 0x10FFFF and not 0xD800 <= n <= 0xDFFF else ""


def _ofx_person(an, s):
    return an.text(an.person(s, field=True), flag=False, names=False) if s.strip() else s


def _ofx_people(an, s):
    """Each word of s that names a person elsewhere in the export (pass 1 found it) replaced as it is there: "MARY
    SMITH DENTAL", "MARY'S DENTAL" kept with --keep-organisations, but not Mary Smith (review round 3)."""
    def one(m):
        w, tail = m.group(), ""
        if (p := POSSESSIVE.fullmatch(w)) and _norm(p[1]) in an.person_tokens:
            w, tail = p[1], p[2]
        k = _norm(w)
        return _case_like(w, an._fake_word(k, an.person_tokens[k])) + tail if k in an.person_tokens else m.group()
    return OFX_WORD.sub(one, s)


def _ofx_words(an, s):
    """A payee's words cleaned (ofx_payee), its long numbers already masked."""
    at = next((m.start() for m in OFX_WORD.finditer(s) if _norm(m.group()) not in OFX_RUN), len(s))
    head, rest = s[:at], s[at:]
    if not any(_norm(w) in OFX_BUSINESS for w in OFX_WORD.findall(rest)):
        return head + _ofx_person(an, rest)
    to = OFX_TO.search(s)
    cut = len(s) if to is None else max(to.start(), at)
    own = s[at:cut]
    if an.keep_orgs and not an.collecting:
        own = _ofx_people(an, own)
    return head + an.org(own, every=True) + _ofx_person(an, s[cut:])


def _ofx_number(an, d):
    """A payee's number made up: as the identifier it is, if pass 1 found it as one (a check's CHECKNUM), or else in the
    payee only, kept out of the identifiers so that the same number elsewhere (an amount, a year) is kept, in a file
    read before the statement or after it (review round 4)."""
    if d in an.known_ids:
        return an.ident(d, kind="account")
    fake = an.payee_numbers.get(d)
    if fake is None:
        r = an.rng("payee number", d)
        for attempt in range(100):
            fake = an._shape(d, r, attempt, account=True)
            if fake != d and fake not in an.used_ids and fake not in an.ids:
                break
        an.payee_numbers[d] = fake
        an.used_ids.add(fake)
    an.count("identifiers")
    return fake


def ofx_payee(an, s):
    """A payee (NAME, PAYEE, EXTDNAME), its name cleaned as a person's (every word, however short, in any script, with
    --keep-organisations too), unless it has a care or business word (OFX_BUSINESS) after its leading run, when it is
    cleaned as a business's: its own words replaced, however short, and with --keep-organisations it's kept but for
    a word that names a person elsewhere in the export, and its words after "TO" or "*" still cleaned as a person's
    ("PAYMENT TO IRIS CLINIC"). Its leading run of words that say how the money moved ("CHECK 1042 TO") is kept. Every
    run of four digits or more in it is replaced as an identifier, there and only there (a store number, a ZIP code;
    the importer reads none of them), but one that is an identifier elsewhere too as that is: a check number as its
    CHECKNUM. A shorter one is kept ("#42"). Its numbers stand masked while its words are cleaned, so that no rule for
    free text reads them, and are kept out of the identifiers sought in every file (_ofx_number; review rounds 3, 4)."""
    numbers = OFX_DIGITS.findall(s)
    if not numbers:
        return _ofx_words(an, s)
    if an.collecting:
        an.used_ids.update(numbers)   # so that no made-up number is one of them
    have = set(s)
    mask = next((chr(c) for a, b in OFX_MASKS for c in range(a, b) if chr(c) not in have), None)
    if mask is not None:
        out = _ofx_words(an, OFX_DIGITS.sub(mask, s))
        if an.collecting:
            return s
        parts = out.split(mask)
        if len(parts) == len(numbers) + 1:
            return parts[0] + "".join(_ofx_number(an, d) + part for d, part in zip(numbers, parts[1:]))
    # a payee with every private-use character in it, or one whose mask a rule took: its numbers made up first
    return _ofx_words(an, s if an.collecting else OFX_DIGITS.sub(lambda d: _ofx_number(an, d.group()), s))


def ofx_leaf(an, tag, s, where=None):
    """One OFX leaf's text cleaned by its tag: a payee's name as ofx_payee says; the bank's own name (ORG) as an
    organisation's; a memo or message as a note; account, bank, transaction, check and user numbers as
    identifiers (the same original, the same made-up one, so a transaction listed twice still is); a payee's address
    and phone; each date (DT...: 20260302, 20260302120000.000[-5:EST]) moved by the run's weeks, its time and zone
    kept; types, codes, currencies and amounts kept; anything else as free text."""
    tag = tag.upper()
    if tag in OFX_PAYEES:
        return ofx_payee(an, s)
    if tag == "ORG":
        return an.org(s)
    if tag in OFX_NOTES:
        return an.note(s, where)
    if tag in OFX_IDS:
        return an.ident(s, kind="account")
    if tag in OFX_ADDRESS:
        return getattr(an, OFX_ADDRESS[tag])(s)
    if tag.startswith("DT"):
        m = OFX_DT.fullmatch(s.strip())
        if m and HL7_TS.match(m[1]):
            return s.replace(m[0], an.hl7(m[1]) + an.text(m[2], flag=False), 1)
    elif tag in OFX_KEEP or tag.endswith("AMT"):
        return s
    return an.date_value(s) or an.text(s, where)


def _ofx_text(an, tag, run):
    """The text after a tag, up to the next "<": a leaf's (tag), unescaped, cleaned and escaped again, or written as it
    was when nothing in it changed; after an end tag or a declaration, which nothing reads, cleaned as a note."""
    if not run.strip():
        return run
    end = len(run.rstrip())   # (not a pattern: one backtracks over a long run of spaces inside the text)
    lead, core, trail = run[:len(run) - len(run.lstrip())], run[len(run) - len(run.lstrip()):end], run[end:]
    if tag is None:
        return lead + an.note(core) + trail
    plain = OFX_ENTITY.sub(_ofx_entity, core) if "&" in core else core
    new = ofx_leaf(an, tag, plain, tag)
    if new == plain:
        return run
    return lead + new.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") + trail


def _ofx_uncommented(text):
    """text with its comments left out, in one pass; from a "<!--" never closed on, it is kept (the importer reads on)."""
    out, at = [], 0
    while (a := text.find("<!--", at)) >= 0 and (b := text.find("-->", a + 4)) >= 0:
        out.append(text[at:a])
        at = b + 3
    out.append(text[at:])
    return "".join(out)


def ofx_file(an, dst, text, enc, bom):
    """An OFX 1 (SGML) statement, read as the importer reads it: from each "<" the next ">" ends a tag, and a leaf's
    text runs to the next "<". The header's lines are kept (a file id cleaned as an identifier) and any other line
    above the first tag cleaned as a note; comments are left out; a "<...>" that is no tag is cleaned as free text."""
    text = _ofx_uncommented(text)
    out, n, i = [], len(text), text.find("<")
    for line in (text if i < 0 else text[:i]).splitlines(keepends=True):
        m = OFX_HEADER.fullmatch(line)
        if m is None:
            out.append(_ofx_text(an, None, line))
        elif m[2].endswith("UID") and m[4].upper() != "NONE":
            out.append(m[1] + m[2] + m[3] + an.ident(m[4]) + m[5])
        else:
            out.append(line)
    while i >= 0:
        j = text.find(">", i + 1)
        if j < 0:
            out.append(_ofx_text(an, None, text[i:]))
            break
        k = text.find("<", j + 1)
        body, run = text[i + 1:j], text[j + 1:n if k < 0 else k]
        if OFX_TAG.fullmatch(body):
            out.append(text[i:j + 1])
            out.append(_ofx_text(an, None if body.startswith("/") else body, run))
        else:
            out.append("<" + an.text(body, flag=False) + ">")
            out.append(_ofx_text(an, None, run))
        i = k
    if not an.collecting:
        write_text(dst, "".join(out), enc, bom)


# ------------------------------------------------------------------ QIF files (#1164)
# Quicken Interchange Format: lines of a field's letter and its value, records ended by "^", sections started by
# header lines ("!Type:Bank", "!Account"). Each line is cleaned by its letter and its section, as the importer reads it
# (server/importers/payments_qif.py); headers, record ends and blank lines are kept as written.

# words of an account's name that say what kind it is, kept; its other words are replaced and its numbers made up
QIF_KINDS = {"checking", "chequing", "savings", "saving", "card", "credit", "debit", "cash", "hsa", "fsa", "hra", "visa",
             "mastercard", "amex", "discover", "joint", "personal", "account", "wallet", "money", "market",
             "brokerage", "loan", "mortgage", "line", "current", "giro", "cd"}
QIF_TRANSACTIONS = {"bank", "cash", "ccard", "otha", "othl", "invst", "memorized"}   # the rest are lists
QIF_DATE = re.compile(r"(\s*)([0-9]{1,2})([/.-])(\s*)([0-9]{1,2})(\s*)(['/.-])(\s*)([0-9]{1,4})(\s*)")
# a number (in any script, 4 digits or more, up to 3 other marks between them) or a word of an account's name
QIF_PIECE = re.compile(r"\d(?:[\W_]{0,3}\d){3,}|[^\W\d_][^\W\d_'’]*")
QIF_AMOUNT = re.compile(r"[-+$0-9.,' ]*")
QIF_CHECK = re.compile(r"[A-Za-z]{0,12}")   # a check number's word for what it is (ATM, EFT, Print, Buy)


def qif_head(line):
    """Whether a line is a QIF header, as the importer reads one: lower-cased, its whitespace out, it starts "!type",
    "!option:" or "!clear:", or is "!account"."""
    h = re.sub(r"\s+", "", line.lower())
    return h.startswith(("!type", "!option:", "!clear:")) or h == "!account"


def _qif_section(line, kind):
    """The section a header line starts: a "!Type:" kind ("bank", "cat"...), "account", or the one it was in."""
    h = re.sub(r"\s+", "", line.lower())
    if h.startswith("!type"):
        return h[5:].lstrip(":")
    return "account" if h == "!account" else kind


def qif_account(an, s):
    """An account's name: its words that say its kind (QIF_KINDS: Checking, Savings, Card, Visa, HSA...) kept, every
    other word replaced as a place's, and every number of 4 digits or more, in groups or not ("12.34.56.789"), made up
    as a statement payee's number is (_ofx_number), the same in an "!Account" record and in a transfer's "[account]"."""
    if an.collecting:
        for m in QIF_PIECE.finditer(s):
            w = m.group()
            if w[0].isdigit():
                an.used_ids.add(w)   # so that no made-up number is one of them
            elif _norm(w) not in QIF_KINDS and len(w) > 2:
                an.place_tokens.add(_norm(w))   # sought in every text, as an address's words are
        return s

    def one(m):
        w = m.group()
        if w[0].isdigit():
            return _ofx_number(an, w)
        return w if _norm(w) in QIF_KINDS else _case_like(w, an._fake_word(_norm(w), "place"))
    return QIF_PIECE.sub(one, s)


def qif_category(an, s):
    """A category: a transfer's "[account]" as an account's name (and a class after it as free text); otherwise each
    level between ":" and the class after "/" as free text, so a name found elsewhere in the run is replaced."""
    lead = s[:len(s) - len(s.lstrip())]
    core = s[len(lead):]
    if core.startswith("["):
        inner, close, rest = core[1:].partition("]")
        if not close:
            return lead + "[" + qif_account(an, inner)
        head, slash, cls = rest.partition("/")
        return lead + "[" + qif_account(an, inner) + "]" + an.text(head, flag=False) + slash + an.text(cls, flag=False)
    head, slash, cls = core.partition("/")
    return lead + ":".join(an.text(x, flag=False) for x in head.split(":")) + slash + an.text(cls, flag=False)


def _qif_number(an, spaces, digits, n):
    """A date's number written as it was: with the spaces before it, in their combined width ("1/ 2'26"); else padded
    with zeros as it was (an._pad)."""
    return str(n).rjust(len(spaces) + len(digits)) if spaces else an._pad(digits, n)


def _qif_year(ysep, y):
    """A QIF date's year: after an apostrophe, one or two digits in the 2000s, or four as written; after a slash, dot
    or dash, four as written or two by the importers' pivot (00-69 in the 2000s); else None."""
    if len(y) == 4:
        return int(y)
    if ysep == "'" and len(y) <= 2:
        return 2000 + int(y)
    if len(y) == 2:
        return 2000 + int(y) if int(y) < 70 else 1900 + int(y)
    return None


def qif_date(an, s, dayfirst):
    """A QIF date ("1/ 2'26", "12/21' 7", "02.03.2026", "04/01/2026") moved by the run's weeks and written the way it
    was: its numbers in their places (the day where the file writes the day: a number over 12 says which, else
    `dayfirst`), their padding, its separators and apostrophe, and its year's digits; a moved apostrophe year before
    2000 is written as Quicken writes the 1900s, "/" and two digits. Anything else as a date or as free text."""
    m = QIF_DATE.fullmatch(s)
    year = _qif_year(m[7], m[9]) if m else None
    if year is not None:
        lead, a, sep, sp_b, b, mid, ysep, sp_y, y, trail = m.groups()
        ai, bi = int(a), int(b)
        first = ai > 12 or (bi <= 12 and bool(dayfirst))   # the first number is the day
        new = an._move(year, bi if first else ai, ai if first else bi)
        if new is not None:
            ny, nmo, nd = new
            x, z = (nd, nmo) if first else (nmo, nd)
            if ysep == "'" and len(y) <= 2 and ny < 2000:
                ysep, ytext = "/", f"{ny % 100:02d}".rjust(len(sp_y) + len(y))
            elif len(y) == 4:
                ytext = sp_y + f"{ny:04d}"
            else:
                ytext = _qif_number(an, sp_y, y, ny % 100) if sp_y or len(y) == 1 else f"{ny % 100:02d}"
            return _qif_number(an, lead, a, x) + sep + _qif_number(an, sp_b, b, z) + mid + ysep + ytext + trail
    return an.date_value(s) or an.text(s, flag=False)


def _qif_dayfirst(an, lines):
    """Whether the file's transaction dates are written day first: by its dates (dayfirst_of), else the run's."""
    kind, values = None, []
    for line in lines:
        core = line.strip()
        if core.startswith("!"):
            kind = _qif_section(core, kind)
        elif kind in QIF_TRANSACTIONS and core[:1] == "D" and (m := QIF_DATE.fullmatch(core[1:])):
            values.append(f"{m[2]}{m[3]}{m[5]}{m[3]}{m[9]}")
    found = dayfirst_of(values)
    return an.dayfirst if found is None else found


def _qif_value(an, kind, code, v, dayfirst):
    """One field's value cleaned by its letter and its section."""
    if kind == "account":
        if code == "N":
            return qif_account(an, v)
        if code == "D":
            return an.note(v, "a QIF account's description")
        if code == "/":
            return qif_date(an, v, dayfirst)
        return v if code in "TL$" else an.text(v, flag=False)   # its type, credit limit and balance
    if kind not in QIF_TRANSACTIONS:   # a list: categories, classes, tags, securities...
        if code == "N":
            return an.text(v, flag=False)
        return an.note(v, "a QIF list's description") if code == "D" else v
    if code == "D":
        return qif_date(an, v, dayfirst)
    if code == "P":
        return ofx_payee(an, v)
    if code in "ME":
        return an.note(v, "a QIF memo")
    if code == "A":
        return an.address_text(v)
    if code == "N":   # a check's number, or what kind of payment it was
        if re.search(r"\d{4}", v):
            return an.ident(v, kind="account")
        return v if QIF_CHECK.fullmatch(v.strip()) else an.text(v, flag=False)
    if code in "LS":
        return qif_category(an, v)
    if code in "TU$%QIO":
        return v if QIF_AMOUNT.fullmatch(v) else an.text(v, flag=False)
    return v if code == "C" else an.text(v, flag=False)


def qif_file(an, dst, text, enc, bom):
    """A QIF file, a line at a time: header lines ("!..."), record ends ("^") and blank lines kept as written; a line
    above the first header cleaned as a note; each field by its letter and section (_qif_value): payees as in OFX,
    memos as notes, an address, account names, check numbers, categories, and dates moved and written the way they
    were (in the order the file's dates show, else the run's); amounts and cleared marks kept."""
    lines = text.splitlines(keepends=True)
    dayfirst, kind, out = _qif_dayfirst(an, lines), None, []
    for line in lines:
        body = line.rstrip("\r\n")
        end = line[len(body):]
        core = body.lstrip()
        lead = body[:len(body) - len(core)]
        if not core.strip() or core[0] == "^":
            out.append(line)
        elif core[0] == "!":
            kind = _qif_section(core, kind)
            out.append(line)
        elif kind is None:
            out.append(lead + an.note(core, "a line above a QIF file's first header") + end)
        else:
            out.append(lead + core[0] + _qif_value(an, kind, core[0].upper(), core[1:], dayfirst) + end)
    if not an.collecting:
        write_text(dst, "".join(out), enc, bom)


# ------------------------------------------------------------------ files and folders

def file_kind(rel, path):
    ext = os.path.splitext(rel)[1].lower()
    base = rel.rsplit("/", 1)[-1]
    if base in (".DS_Store", "Thumbs.db", "desktop.ini"):
        return "junk"
    if ext == ".zip":
        return "zip" if zipfile.is_zipfile(path) else "unknown"
    if ext == ".qif":
        return "qif"
    if ext in XML_EXT:
        return "xml"
    if ext in JSON_EXT:
        return "json"
    if ext in NDJSON_EXT:
        return "ndjson"
    if ext in CSV_EXT:
        return "csv"
    if ext in PDF_EXT:
        return "pdf"
    if ext in IMAGE_EXT:
        return "image"
    if ext in OTHER_DOC_EXT:
        return "doc"
    if ext in LOCATION_EXT:
        return "location"
    if ext in ARCHIVE_EXT:
        return "archive"
    with open(path, "rb") as f:
        head = f.read(4096)
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        head = head.decode("utf-16", "replace").encode("utf-8")
    if b"\0" in head:
        return "unknown"
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if qif_head(stripped.split(b"\n", 1)[0].decode("utf-8", "replace")):
        return "qif"   # a QIF file of payments, whatever its name (#1164)
    ofx = ext in OFX_EXT or stripped.startswith((b"OFXHEADER:", b"<OFX>"))
    if ofx and not stripped.startswith((b"<?xml", b"<?OFX")):
        return "ofx"   # an OFX 1 (SGML) bank or card statement; OFX 2 is XML
    html = ext in (".html", ".htm", ".xhtml") or stripped[:15].lower().startswith((b"<!doctype html", b"<html"))
    if stripped.startswith(b"<?xml") or (stripped.startswith(b"<") and not html):
        return "xml"
    if stripped.startswith((b"{", b"[")) and ext not in TEXT_EXT:
        return "json"
    return "text"


class Tree:
    """The files of the export: {rel: path}, and the trees of the zips inside it, unpacked."""

    def __init__(self, files):
        self.files, self.zips = files, {}
        self.skipped = {}             # rel -> why it is left out
        self.unknown, self.not_json = set(), set()


class Run:
    def __init__(self, an):
        self.an = an
        self.report = an.report
        self.budget = Budget()
        self.work = tempfile.mkdtemp(prefix="anonymise-")
        self.n = 0

    def close(self):
        shutil.rmtree(self.work, ignore_errors=True)

    def _space(self):
        self.n += 1
        d = os.path.join(self.work, str(self.n))
        os.makedirs(d)
        return d

    def load(self, files, depth, prefix=""):
        tree = Tree(files)
        for rel, path in files.items():
            if file_kind(rel, path) == "zip":
                if depth >= MAX_DEPTH:
                    raise Refused(f"{prefix + rel} holds zips inside zips more than {MAX_DEPTH} deep.")
                tree.zips[rel] = self.load(unzip(path, self._space(), self.budget, prefix + rel), depth + 1,
                                           prefix + rel + "/")
        return tree

    def kinds(self, tree):
        out = collections.Counter()
        for rel, path in tree.files.items():
            out[file_kind(rel, path)] += 1
        for sub in tree.zips.values():
            out += self.kinds(sub)
        return out

    def process(self, tree, out_dir, prefix=""):
        """Pass 1 (collecting) reads every file; pass 2 writes the copy into out_dir. The report names files by their
        new names (prefix is the new path of the zip they are in), since the old ones may hold a name."""
        an = self.an
        written = set()
        for rel in sorted(tree.files):
            path = tree.files[rel]
            kind = file_kind(rel, path)
            if an.collecting:
                an.rel = prefix + rel
                try:
                    self.one(tree, rel, path, kind, None, prefix + rel)
                except Skip as e:
                    tree.skipped[rel] = str(e)
                continue
            new_rel = an.path(rel)
            if new_rel != rel:
                an.count("file names")
            base, ext = os.path.splitext(new_rel)
            n = 2
            while new_rel.casefold() in written:
                new_rel, n = f"{base}-{n}{ext}", n + 1
            written.add(new_rel.casefold())
            shown = an.rel = prefix + new_rel
            if rel in tree.skipped:
                self.report.leave_out(shown, tree.skipped[rel])
                continue
            if rel in tree.unknown:
                self.report.unknown.append(shown)
            if rel in tree.not_json:
                self.report.notes.append(f"{shown} isn't valid JSON: it was cleaned as plain text only.")
            dst = os.path.join(out_dir, *new_rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            try:
                self.one(tree, rel, path, kind, dst, shown)
            except Skip as e:
                if os.path.exists(dst):
                    os.remove(dst)
                self.report.leave_out(shown, str(e))
                continue
            if kind != "zip" and os.path.exists(dst):
                self.report.files += 1

    def one(self, tree, rel, path, kind, dst, shown):
        """Read (pass 1) or write (pass 2) one file. Reading problems leave the file out (Skip)."""
        try:
            self._one(tree, rel, path, kind, dst, shown)
        except RecursionError:
            raise Skip("it is nested too deeply to read") from None
        except csv.Error as e:
            raise Skip(f"it isn't a table this tool can read ({e})") from None
        except OSError as e:
            if not self.an.collecting:
                raise
            raise Skip(f"it couldn't be read ({e.strerror or e})") from None

    def _one(self, tree, rel, path, kind, dst, shown):
        an = self.an
        if kind == "zip":
            sub = tree.zips[rel]
            if an.collecting:
                self.process(sub, None, shown + "/")
                return
            tmp = self._space()
            self.process(sub, tmp, shown + "/")
            write_zip(tmp, dst)
        elif kind == "xml":
            root = XmlFile(an, path, dst).run()
            if an.collecting and root not in KNOWN_XML:
                tree.unknown.add(rel)
        elif kind in ("json", "ndjson"):
            self._json(tree, rel, path, kind, dst)
        elif kind == "ofx":
            text, enc, bom, _ = read_text(path)
            ofx_file(an, dst, text, enc, bom)
        elif kind == "qif":
            text, enc, bom, _ = read_text(path)
            qif_file(an, dst, text, enc, bom)
        elif kind in ("csv", "text"):
            text, enc, bom, newline = read_text(path)
            delim = "\t" if rel.lower().endswith((".tsv", ".tab")) else sniff_delimiter(text)
            if kind == "csv" or (delim and not rel.lower().endswith((".html", ".htm", ".xhtml", ".md"))
                                 and text_is_table(text, delim)):
                csv_file(an, dst, text, enc, bom, newline, delim or ",")
            else:
                text_file(an, dst, text, enc, bom)
        elif kind == "pdf" or kind == "image" or kind == "doc":
            if an.collecting:
                return
            ext = os.path.splitext(rel)[1].lower()
            data = _pdf() if kind == "pdf" else (PLACEHOLDERS[IMAGE_EXT[ext]]() if kind == "image" else b"")
            with open(dst, "wb") as f:
                f.write(data)
            an.count("documents replaced")
        elif kind == "location":
            raise Skip("a location track (where you went), which isn't needed to write an importer")
        elif kind == "archive":
            raise Skip("an archive this tool can't open (only zip): unpack it and run this on the folder")
        elif kind == "junk":
            raise Skip("a file the operating system adds, not records")
        else:
            raise Skip("a binary file this tool can't read or clean")

    def _json(self, tree, rel, path, kind, dst):
        an = self.an
        if ONLY_ME.search(rel):
            raise Skip("one person's own Only me questions and notes for visits, which no shared copy carries")
        text, enc, bom, _ = read_text(path)
        if kind == "ndjson":
            out_lines = []
            for i, line in enumerate(text.splitlines(keepends=True)):
                body = line.rstrip("\r\n")
                if not body.strip():
                    out_lines.append(line)
                    continue
                try:
                    obj = json.loads(body)
                except ValueError:
                    raise Skip(f"line {i + 1} isn't JSON") from None
                new = an.json_doc(obj)
                out_lines.append(json.dumps(new, ensure_ascii=False, separators=(",", ":")) + line[len(body):])
            if not an.collecting:
                write_text(dst, "".join(out_lines), enc, bom)
            return
        try:
            obj = json.loads(text)
        except ValueError:
            if an.collecting:
                tree.not_json.add(rel)
            text_file(an, dst, text, enc, bom)
            return
        if self._activity_log(obj):
            raise Skip("Sanguity's activity log (who opened the profile, when and from where), which isn't needed to "
                       "write an importer")
        if an.collecting and not self._known_json(obj):
            tree.unknown.add(rel)
        if isinstance(obj, dict) and str(obj.get("_format", "")).startswith("sanguity-settings"):
            new = an.settings_doc(obj)
        elif isinstance(obj, dict) and any(isinstance(obj.get(k), list) for k in OWN):   # Sanguity's own parts: a rule each
            new = an.own_doc(obj)
        else:
            new = an.json_doc(obj)
        if an.collecting:
            return
        indent = None
        m = re.search(r"\n([ \t]+)\S", text[:4096])
        if m:
            indent = "\t" if m.group(1).startswith("\t") else len(m.group(1))
        elif "\n" in text.strip():
            indent = 0
        body = json.dumps(new, ensure_ascii=False, indent=indent,
                          separators=(",", ": ") if indent is not None else (",", ":"))
        write_text(dst, body + ("\n" if text.endswith("\n") else ""), enc, bom)

    @staticmethod
    def _activity_log(obj):
        """Sanguity's activity.json (an owner's Export everything): [{at, actor, action, detail, ip}]."""
        return (isinstance(obj, list) and bool(obj) and
                all(isinstance(e, dict) and {"at", "actor", "action"} <= set(e) for e in obj))

    @staticmethod
    def _known_json(obj):
        """A format whose fields the tool knows; any other is cleaned by the general rules, and the report says so."""
        if isinstance(obj, dict):
            keys = set(obj)
            return bool(keys & {"resourceType", "events", "groups", "details", "letters", "users", "list", "data",
                                "admissions", "departments"}) or any(isinstance(v, dict) and "messages" in v
                                                                     for v in obj.values()) \
                or str(obj.get("_format", "")).startswith("sanguity-settings")
        return isinstance(obj, list) and bool(obj) and all(isinstance(e, dict) and "resourceType" in e for e in obj)


def write_zip(src_dir, dst):
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
        for d, dirs, names in os.walk(src_dir):
            dirs.sort()
            for n in sorted(names):
                p = os.path.join(d, n)
                rel = os.path.relpath(p, src_dir).replace(os.sep, "/")
                info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
                info.external_attr = 0o644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(p, "rb") as f, zf.open(info, "w") as out:
                    shutil.copyfileobj(f, out, MB)


# ------------------------------------------------------------------ the whole run

CANT = ("anonymise.py reads C-CDA and other XML, FHIR JSON and NDJSON, Apple Health exports, CSV and other "
        "text files, and zips of them.")


def anonymise(src, dst=None, *, seed=None, jitter=0.0, notes="replace", keep_orgs=False):
    """Write an anonymised copy of the export at src (a file, folder or zip) to dst, and return the report as a
    dict (Report.as_dict(), plus "output"). dst defaults to "<name>-anonymised" beside src. Raises Refused."""
    src = os.path.abspath(src)
    if not os.path.exists(src):
        raise Refused(f"There's nothing at {src}.")
    an = Anonymiser(seed=seed, jitter=jitter, notes=notes, keep_orgs=keep_orgs)
    run = Run(an)
    try:
        is_zip = os.path.isfile(src) and src.lower().endswith(".zip") and zipfile.is_zipfile(src)
        if os.path.isdir(src):
            files = walk(src, run.budget, an.report)
        elif is_zip:
            files = unzip(src, run._space(), run.budget, os.path.basename(src))
        elif os.path.isfile(src):
            run.budget.take(1, os.path.getsize(src))
            files = {os.path.basename(src): src}
        else:
            raise Refused(f"{src} isn't a file or a folder.")
        if not files:
            raise Refused("The export is empty.")
        tree = run.load(files, 1)
        kinds = run.kinds(tree)
        if not any(kinds.get(k) for k in RECORDS):
            if kinds.get("pdf") and sum(kinds.values()) == kinds["pdf"]:
                raise Refused("This is a PDF. anonymise.py can't clean PDFs: their text can't be changed reliably, "
                              "and a scan is a picture. Describe the report in the issue instead (the lab, the layout, "
                              "the column headings), or type a few made-up rows in the same layout. " + CANT)
            if kinds.get("doc") or kinds.get("image"):
                raise Refused("These are documents or pictures (a spreadsheet, a scan, a Word file...), which "
                              "anonymise.py can't clean. Save a spreadsheet as CSV and run this on that. " + CANT)
            raise Refused("Nothing here is in a format anonymise.py can read. " + CANT)
        run.process(tree, None)            # pass 1: find the names, identifiers and birth dates
        an.finish_collecting()
        base = os.path.basename(src.rstrip(os.sep))
        if dst is None:
            stem, ext = (os.path.splitext(base) if os.path.isfile(src) else (base, ""))
            dst = os.path.join(os.path.dirname(src), an.path(stem) + "-anonymised" + ext)
        dst = os.path.abspath(dst)
        if os.path.exists(dst):
            raise Refused(f"{dst} already exists: choose another name with -o, or remove it first.")
        if os.path.isdir(src) and (dst + os.sep).startswith(src + os.sep):
            raise Refused("The copy can't be written inside the export itself: choose another place with -o.")
        stage = tempfile.mkdtemp(prefix=".anonymise-", dir=os.path.dirname(dst) or ".")
        try:
            out_dir = os.path.join(stage, "out")
            os.makedirs(out_dir)
            run.process(tree, out_dir)     # pass 2: write the copy
            if os.path.isdir(src):
                os.rename(out_dir, dst)
            elif is_zip:
                write_zip(out_dir, dst)
            else:
                (only,) = [os.path.join(d, n) for d, _, ns in os.walk(out_dir) for n in ns] or [None]
                if only is None:
                    raise Refused("Nothing could be written: " + "; ".join(f"{r}: {w}" for r, w in an.report.left_out))
                os.rename(only, dst)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
    finally:
        run.close()
    out = an.report.as_dict()
    out["output"] = dst
    out["_report"] = an.report
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Make an anonymised copy of a health-records export to share as a sample. Read "
                    "docs/anonymising-exports.md first, and look over the copy before you share it.")
    ap.add_argument("export", help="the export: a file, a folder or a zip")
    ap.add_argument("-o", "--output", help="where to write the copy (default: beside the export, named ...-anonymised)")
    ap.add_argument("--seed", help="make the run repeatable: the same export and seed give the same copy (keep it private)")
    ap.add_argument("--jitter", type=float, default=0.0, metavar="PERCENT",
                    help="also move lab and vital-sign values by up to this many percent (ranges are kept)")
    ap.add_argument("--keep-notes", action="store_true",
                    help="keep notes and messages, cleaned of the names, numbers and dates found, instead of "
                         "replacing them (read them yourself before sharing)")
    ap.add_argument("--keep-organisations", "--keep-organizations", action="store_true", dest="keep_orgs",
                    help="keep the names (and identifiers) of clinics, hospitals, labs and insurers")
    args = ap.parse_args(argv)
    if args.jitter < 0 or args.jitter > 50:
        print("anonymise.py: --jitter is a percentage between 0 and 50.", file=sys.stderr)
        return 2
    try:
        res = anonymise(args.export, args.output, seed=args.seed, jitter=args.jitter,
                        notes="scrub" if args.keep_notes else "replace", keep_orgs=args.keep_orgs)
    except Refused as e:
        print(f"anonymise.py: refused: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"anonymise.py: the copy couldn't be written: {e}", file=sys.stderr)
        return 1
    print(res["_report"].text(res["output"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
