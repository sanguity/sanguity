"""Dashboard presets by condition (#186): Settings → Dashboard → "Start from a condition".

condition-presets.json, beside lab-aliases.json, holds the definitions: for each condition its id, name, body system
(the picker's groups), synonyms (the picker's search, and the problem list's suggestion), one or more published
sources, the labs commonly followed for it by LOINC code, most important first, and the readings taken at home that
go with it. A code lab-aliases.json knows takes its name and spellings from there; the file's own "labs" table names
the others, with spellings to match a series by when it has no code. check() says what's wrong with a file
(tests/test_condition_presets.py runs it); docs/condition-presets.md says how to add a condition.

offer() is what the Settings page gets: each condition with its labs matched to this profile's own series (the
series name a tile uses, or None: no results here), its home readings with the Overview tile and the visit summary
section each fills in, and the conditions the problem list names, for the picker's own group (#1831: by their codes
first, the most specific, a problem in remission or a history of one only a preset for after it; never allergies or a
family history; ticked, but nothing is applied without Fill these in). For a child's profile (under 18 by About this
person's birth date) a lab marked adult is left out, and said. Nothing is changed here: the page fills in the
settings' editors, and the person saves them as any other change, once; a later change to a preset never touches anyone's settings. Not medical advice: a preset only
chooses what's shown, "commonly followed for" a condition by its cited guideline; it never judges or suggests tests.
"""
import functools, json, os, re

from . import person, records, settings
from .importers import common

PRESETS_FILE = os.environ.get("SANGUITY_CONDITION_PRESETS") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "condition-presets.json")

# a preset's home readings: (what the page calls it, the Overview tile (settings.HOME_TILES) or None, the visit
# summary's section (measures.IDS))
HOME = {"bp": ("Blood pressure at home", "bp", "home_bp"), "glucose": ("Blood glucose at home", "glucose", "glucose"),
        "temp": ("Body temperature at home", "temp", "temperature"), "oxygen": ("Blood oxygen at home", None, "oxygen"),
        "weight": ("Weight and BMI", None, "bmi")}
ADULT_AGE = 18
ENDED = {"resolved", "inactive", "entered-in-error", "refuted", "ended", "completed"}   # a problem no longer current
_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_LOINC = re.compile(r"^(\d{1,7})-(\d)$")
_KEYS = {"id", "name", "system", "synonyms", "except", "sources", "labs", "home", "reviewed", "icd10", "snomed", "after"}
_ICD10 = re.compile(r"^[A-TV-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?$")   # (#1831) an ICD-10-CM code or category as published
_SOURCE_KEYS = {"publisher", "title", "year", "url"}
# Verhoeff's tables: a SNOMED CT id's check digit (#1831)
_VD = ((0,1,2,3,4,5,6,7,8,9),(1,2,3,4,0,6,7,8,9,5),(2,3,4,0,1,7,8,9,5,6),(3,4,0,1,2,8,9,5,6,7),(4,0,1,2,3,9,5,6,7,8),
       (5,9,8,7,6,0,4,3,2,1),(6,5,9,8,7,1,0,4,3,2),(7,6,5,9,8,2,1,0,4,3),(8,7,6,5,9,3,2,1,0,4),(9,8,7,6,5,4,3,2,1,0))
_VP = ((0,1,2,3,4,5,6,7,8,9),(1,5,7,6,2,8,3,0,9,4),(5,8,0,3,7,9,6,1,4,2),(8,9,1,6,0,4,3,5,2,7),(9,4,5,3,1,2,6,8,7,0),
       (4,2,8,6,5,7,3,9,0,1),(2,7,9,3,8,0,6,4,1,5),(7,0,4,6,9,1,3,2,5,8))


class PresetError(ValueError):
    pass


def loinc_ok(code):
    """A LOINC code's form and its check digit (mod 10, as LOINC computes it)."""
    m = _LOINC.match(code) if isinstance(code, str) else None
    if not m:
        return False
    total = 0
    for i, ch in enumerate(reversed(m.group(1))):
        n = int(ch) * (2 if i % 2 == 0 else 1)
        total += n - 9 if n > 9 else n
    return (10 - total % 10) % 10 == int(m.group(2))


def sctid_ok(code):
    """(#1831) A SNOMED CT concept id's form (6 to 18 digits, a concept's partition 00 or 10) and its Verhoeff check digit."""
    if not isinstance(code, str) or not re.fullmatch(r"[1-9][0-9]{5,17}", code) or code[-3:-1] not in ("00", "10"):
        return False
    c = 0
    for i, ch in enumerate(reversed(code)):
        c = _VD[c][_VP[i % 8][int(ch)]]
    return c == 0


def _text(v):
    return isinstance(v, str) and v.strip() == v and bool(v) and "  " not in v


def lab(doc, code):
    """{"name", "spellings" (lower case), "adult"} for a code, or None when neither file knows it."""
    known = common._by_loinc().get(code)
    own = (doc.get("labs") or {}).get(code) or {}
    if not known and not own.get("name"):
        return None
    name = known or own["name"]
    spell = {name, *own.get("aka", []), *(common.lab_defs().get(known, {}).get("aliases", []) if known else [])}
    return {"name": name, "spellings": {s.lower() for s in spell}, "adult": own.get("adult") is True}


def check(doc):
    """What's wrong with a definitions file, as a list of plain sentences (empty: nothing)."""
    bad = []
    if not isinstance(doc, dict) or not isinstance(doc.get("conditions"), list):
        return ["The file needs a list of conditions."]
    for k in ("_about", "_review"):
        if not _text(doc.get(k)):
            bad.append(f"The file needs its {k} text.")
    systems = doc.get("systems")
    sys_ids = [s.get("id") for s in systems if isinstance(s, dict)] if isinstance(systems, list) else []
    if not sys_ids or any(not _ID.match(str(i)) for i in sys_ids) or len(set(sys_ids)) != len(sys_ids) or \
            any(not _text(s.get("name")) for s in systems):
        bad.append("systems must be a list of {id, name}, each id once.")
    by_code = common._by_loinc()
    for code, d in (doc.get("labs") or {}).items():
        if code == "_about":
            continue
        if not loinc_ok(code):
            bad.append(f"labs: {code} isn't a LOINC code (its form or check digit).")
        if not isinstance(d, dict) or set(d) - {"name", "aka", "adult"} or not _text(d.get("name")):
            bad.append(f"labs: {code} needs a name, and only aka and adult besides.")
            continue
        if code in by_code and d["name"] != by_code[code]:
            bad.append(f"labs: {code} is {by_code[code]} in lab-aliases.json, not {d['name']}.")
        aka = d.get("aka", [])
        if not isinstance(aka, list) or not all(_text(a) for a in aka):
            bad.append(f"labs: {code}'s aka must be a list of names.")
            continue
        low = [a.lower() for a in [d["name"], *aka]]
        if len(set(low)) != len(low):
            bad.append(f"labs: {code} has a spelling twice.")
        for a in [d["name"], *aka]:
            other = common.canonical_lab(a)
            if other and common.loinc_of(other) != code:
                bad.append(f"labs: {code}'s spelling “{a}” is {other} in lab-aliases.json, another test.")
        if "adult" in d and d["adult"] is not True:
            bad.append(f"labs: {code}'s adult is true or left out.")
    spelled = {}   # every spelling of every code in the file: one code each
    seen_ids, seen_words, seen_codes = set(), {}, {}
    for i, c in enumerate(doc["conditions"]):
        where = f"condition {i + 1}"
        if not isinstance(c, dict):
            bad.append(f"{where} isn't an object.")
            continue
        where = c.get("id") or where
        if set(c) - _KEYS:
            bad.append(f"{where}: unknown keys {sorted(set(c) - _KEYS)}.")
        if not isinstance(c.get("id"), str) or not _ID.match(c["id"]):
            bad.append(f"{where}: the id must be lower case words joined by hyphens.")
        elif c["id"] in seen_ids:
            bad.append(f"{where}: the id is used twice.")
        seen_ids.add(c.get("id"))
        if not _text(c.get("name")):
            bad.append(f"{where}: needs a name.")
        if c.get("system") not in sys_ids:
            bad.append(f"{where}: its system must be one of {sys_ids}.")
        words = [c.get("name"), *(c.get("synonyms") or [])]
        if not isinstance(c.get("synonyms"), list) or not all(_text(w) for w in words):
            bad.append(f"{where}: synonyms must be a list of names.")
        else:
            for w in words:
                if w.lower() in seen_words:
                    bad.append(f"{where}: “{w}” is also {seen_words[w.lower()]}'s name or synonym.")
                seen_words[w.lower()] = where
        if "except" in c and (not isinstance(c["except"], list) or not all(_text(w) for w in c["except"])):
            bad.append(f"{where}: except must be a list of names.")
        for key, ok, said in (("icd10", lambda k: isinstance(k, str) and _ICD10.match(k),
                               "icd10 must be a list of ICD-10-CM codes or categories, a dot after the third character (E11, E78.01)."),
                              ("snomed", sctid_ok, "snomed must be a list of SNOMED CT concept ids, each with its check digit.")):
            got = c.get(key, [])
            if not isinstance(got, list) or not all(ok(k) for k in got):
                bad.append(f"{where}: {said}")
                continue
            if len(set(got)) != len(got):
                bad.append(f"{where}: a code is listed twice.")
            for k in got:
                if seen_codes.setdefault(k, where) != where:
                    bad.append(f"{where}: the code {k} is also {seen_codes[k]}'s.")
        src = c.get("sources")
        if not isinstance(src, list) or not src:
            bad.append(f"{where}: needs a source (a published guideline) at least.")
        else:
            for s in src:
                if not isinstance(s, dict) or set(s) != _SOURCE_KEYS or not all(_text(s.get(k)) for k in ("publisher", "title", "url")) \
                        or not isinstance(s.get("year"), int) or not 1990 <= s["year"] <= 2100 or not s["url"].startswith("https://"):
                    bad.append(f"{where}: each source needs its publisher, title, year and an https address.")
        labs = c.get("labs")
        if not isinstance(labs, list) or not labs:
            bad.append(f"{where}: needs its labs, by LOINC code.")
            labs = []
        if len(set(map(str, labs))) != len(labs):
            bad.append(f"{where}: a lab is listed twice.")
        names = {}
        for code in labs:
            d = lab(doc, code) if isinstance(code, str) else None
            if not loinc_ok(code):
                bad.append(f"{where}: {code} isn't a LOINC code (its form or check digit).")
            elif d is None:
                bad.append(f"{where}: lab-aliases.json doesn't know {code}; name it in the file's labs.")
            else:
                if d["name"] in names:
                    bad.append(f"{where}: {code} and {names[d['name']]} are both {d['name']}.")
                names[d["name"]] = code
                for sp in d["spellings"]:
                    if spelled.setdefault(sp, code) != code:
                        bad.append(f"{where}: “{sp}” spells both {code} and {spelled[sp]}.")
        home = c.get("home")
        if not isinstance(home, list) or set(home) - set(HOME) or len(set(home)) != len(home):
            bad.append(f"{where}: home must list some of {sorted(HOME)}, each once.")
        if not isinstance(c.get("reviewed"), bool):
            bad.append(f"{where}: reviewed must be true (a clinician checked it) or false.")
    for c in doc["conditions"]:   # (#1831) the preset a problem in remission, a history of one, resolved or status post gets
        if isinstance(c, dict) and "after" in c and (not isinstance(c["after"], str) or c["after"] not in seen_ids):
            bad.append(f"{c.get('id') or 'a condition'}: after must name a condition in the file.")
    return bad


@functools.lru_cache(maxsize=None)
def load():
    with open(PRESETS_FILE, encoding="utf-8") as f:
        doc = json.load(f)
    bad = check(doc)
    if bad:
        raise PresetError("condition-presets.json: " + " ".join(bad))
    return doc


# ---------------------------------------------------------------- one profile's view of them

def _code(s):
    """A series' LOINC code: its own, or the one in a "loinc:<code>" source key (as crossmatch.py reads it)."""
    c = str(s.get("loinc") or "").strip()
    if not c and isinstance(s.get("key"), str) and s["key"].startswith("loinc:"):
        c = s["key"][6:].split("|", 1)[0].strip()
    return c or None


def match(series, code, d):
    """The profile's series for a lab (its name), or None: by its code, then lab-aliases.json's name for it, then a
    spelling. The one with the most results when several fit (a second unit's "Name (unit)" series, say)."""
    hits = []
    for s in series:
        name = str(s.get("name") or "")
        sc = _code(s)
        if sc == code or (common.canonical_lab(name, sc) or "") == d["name"] or name.lower() in d["spellings"]:
            hits.append(s)
    return max(hits, key=lambda s: len(s.get("pts") or []))["name"] if hits else None


# ---------------------------------------------------------------- the problem list's conditions (#186, #1831)

ICD10 = {"icd-10-cm", "icd-10", "http://hl7.org/fhir/sid/icd-10-cm", "http://hl7.org/fhir/sid/icd-10", "2.16.840.1.113883.6.90",
         "2.16.840.1.113883.6.3", "urn:oid:2.16.840.1.113883.6.90", "urn:oid:2.16.840.1.113883.6.3"}
SNOMED = {"snomed ct", "snomed", "http://snomed.info/sct", "2.16.840.1.113883.6.96", "urn:oid:2.16.840.1.113883.6.96"}
# someone else's condition, never read: "family history", "family hist", "family hx", "family h/o", "fam hx", "FHx"
FAMILY = re.compile(r"(?<![a-z0-9])(?:fam(?:ily|\.)?[\s-]*(?:history|histories|hist\.?|hx|h/o)|fhx)(?![a-z0-9])")
# a remission negated before the word ("not having achieved remission", "no longer in remission", "didn't achieve
# remission"), after it ("remission not yet achieved"), or "out of remission": the negation reaches remission only
# through remission's own words, never across punctuation, so "without complications in remission", "in remission not
# requiring treatment" and "in remission, not achieved MRD" stay in remission; a negator up to 3 words before "out of
# remission" ("never went out of remission", "no longer out of remission": group "still") is a remission too
_NEG = r"(?:not|without|never|no|failed(?: to)?|failure to|unable to|(?:did|does|has|have|had|is|was|were)n['\u2019]t)"
_FILL = (r"(?:yet|having|have|has|had|been|achieved?|achieving|attain(?:ed|ing)?|reach(?:ed|ing)?|in|a|complete|full|partial|or|sustained|early|to"
         r"|longer|currently|clinical|hematologic|haematologic|molecular)")
NOT_YET = re.compile(rf"(?<![a-z0-9])(?:{_NEG}(?:\s+{_FILL})*\s+remission"
                     r"|remission(?:\s+(?:was|has|had|is|been))*\s+(?:not|never)(?:\s+(?:yet|been))*\s+(?:achieved|attained|reached|obtained)"
                     rf"|(?P<still>{_NEG}(?:\s+[a-z'\u2019]+){{0,3}}\s+)?out\s+of\s+remission)"
                     r"(?![a-z0-9])")


def _not_remission(m):
    """NOT_YET's replacement: a negated remission says nothing; a negated "out of remission" is a remission."""
    return "remission" if m.group("still") else " "


PAST = re.compile(r"(?<![a-z0-9])(?:remission|history of|h/o|hx|resolved|status post|s/p)(?![a-z0-9])")
ICD_FAMILY, ICD_PAST = ("Z80", "Z81", "Z82", "Z83", "Z84"), ("Z85", "Z86", "Z87", "Z92", "Z94", "Z98")
# every ICD-10-CM code whose title says in remission (FY2026 and FY2027, checked against CDC's code files): the
# lymphomas' fifth character A (C84.7's B: its A is a site), C86, C88 and C90-C95's fifth character 1, type 2
# diabetes' E11.A, substance use's .11, .21 and .91 (nicotine's F17.2x1), mood disorders' and eating disorders' and F64.A
_ICD_REMISSION = re.compile(r"^(?:C8[1-35][0-9A-Z]A|C84[0-689A-Z]A|C847B|C8[68][0-9]1|C9[0-5][0-9A-Z]1|E11A|F1[0-689][129]1$|F172[0-9]1"
                            r"|F30[34]$|F317|F32[45]$|F334|F50(?:0[12]4|25|814)|F64A)")
READ = 500   # a problem named by more characters is never offered: a problem list's names are short, and one read in part
             # could lose its status words ("… in remission")


@functools.lru_cache(maxsize=None)
def _word(term):
    """A name, synonym or except word of the file's as a whole word, compiled once (the file's own words only)."""
    return re.compile(r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?![a-z0-9])")


def _said(term, text):
    return _word(term).search(text) is not None


def _problem_code(p, systems):
    """A problem's code in one of these systems (its name, URL or OID, case and a trailing / aside), as a string, or ""."""
    c = p.get("code")
    if not isinstance(c, (str, int)) or isinstance(c, bool):
        return ""
    return str(c).strip() if str(p.get("system") or "").strip().rstrip("/").lower() in systems else ""


def _icd(p):
    c = re.sub(r"[.\s]", "", _problem_code(p, ICD10)).upper()
    return c if re.fullmatch(r"[A-TV-Z][0-9][0-9A-Z][0-9A-Z]{0,4}", c) else ""


def _sct(p):
    c = _problem_code(p, SNOMED)
    return c if c.isascii() and c.isdigit() else ""


def _by_code(doc, icd, sct, text):
    """[the id of the condition a problem's code names]: an ICD-10 code by the longest code or category a condition lists
    (dots aside), a SNOMED CT concept exactly; [] when none does, or its name says one of that condition's except words."""
    hit = None
    if icd:
        hits = [(len(k.replace(".", "")), c) for c in doc["conditions"] for k in c.get("icd10", []) if icd.startswith(k.replace(".", ""))]
        hit = max(hits, key=lambda h: h[0])[1] if hits else None
    elif sct:
        hit = next((c for c in doc["conditions"] if sct in c.get("snomed", [])), None)
    return [hit["id"]] if hit and not any(_said(w, text) for w in hit.get("except", [])) else []


def _named(doc, text):
    """The ids of the conditions a problem's words name (a name or synonym as a whole word, not an except word), the
    most specific only: one whose every match lies inside another's longer match is left out ("chronic lymphocytic
    leukemia" is CLL, not also cancer's "leukemia"). In the file's order."""
    spans = {}
    for c in doc["conditions"]:
        if any(_said(w, text) for w in c.get("except", [])):
            continue
        ss = [m.span() for w in [c["name"], *c["synonyms"]] for m in _word(w).finditer(text)]
        if ss:
            spans[c["id"]] = ss

    def inside(s, i):
        return any(j != i and a <= s[0] and s[1] <= b and b - a > s[1] - s[0] for j, ts in spans.items() for a, b in ts)
    return [i for i, ss in spans.items() if not all(inside(s, i) for s in ss)]


def suggestions(doc, problems):
    """[{"id", "problem"}]: the conditions current problems name, each once, with the first such problem's name, in the
    file's order (#1831). A problem's ICD-10 or SNOMED CT code first (_by_code), else its words (_named). One that's
    past (in remission, a history of one, resolved or status post: its words, its status's "remission", or its code)
    gets its condition's "after" preset, else nothing, never "during treatment". Allergies (type "Allergy", #179),
    problems resolved or inactive by their status, a family history, and a name longer than READ are never read."""
    by_id, want = {c["id"]: c for c in doc["conditions"]}, {}
    for p in problems or []:
        if (not isinstance(p, dict) or not isinstance(p.get("name"), str) or len(p["name"]) > READ
                or str(p.get("type") or "").lower().startswith("allerg")):
            continue
        state, text, icd, sct = str(p.get("status") or "").strip().lower(), p["name"].lower(), _icd(p), _sct(p)
        if state in ENDED or common.WRONG_STATUS.match(str(p.get("status") or "")) or FAMILY.search(text) or icd.startswith(ICD_FAMILY):
            continue
        past = "remission" in state or bool(PAST.search(NOT_YET.sub(_not_remission, text))) or icd.startswith(ICD_PAST) or bool(_ICD_REMISSION.match(icd))
        for i in _by_code(doc, icd, sct, text) or _named(doc, text):
            i = by_id[i].get("after") if past else i
            if i:
                want.setdefault(i, p["name"])
    return [{"id": c["id"], "problem": want[c["id"]]} for c in doc["conditions"] if c["id"] in want]


def offer(db, pid, uid):
    """What Settings → Dashboard's "Start from a condition" shows for this profile (see the module's doc)."""
    doc = load()
    body = records.served(db, pid)
    data = json.loads(body) if body else {}
    series = [s for s in data.get("labs") or [] if isinstance(s, dict) and not s.get("watch") and s.get("pts")]
    cfg = settings.merged(db, pid, uid)
    age = person.age_on(person.of(cfg)["birthDate"], settings.local_now(db, uid).date().isoformat())
    child = age is not None and age < ADULT_AGE
    out = []
    for c in doc["conditions"]:
        labs, left = [], []
        for code in c["labs"]:
            d = lab(doc, code)
            if child and d["adult"]:
                left.append(d["name"])
            else:
                labs.append({"code": code, "name": d["name"], "series": match(series, code, d)})
        out.append({"id": c["id"], "name": c["name"], "system": c["system"], "synonyms": c["synonyms"],
                    "sources": c["sources"], "reviewed": c["reviewed"], "labs": labs, "adultOnly": left,
                    "home": [{"id": h, "label": HOME[h][0], "tile": HOME[h][1], "section": HOME[h][2]} for h in c["home"]]})
    # (#1332) Sanguity's names for the labs this profile has no results for (a lab with results is named by its series,
    # as the records' labNames have it): worked out as the records' rows are, so none reads as one of its series, for
    # presets.js to name them as it names the rest (labNameShown: a user's name for one still first)
    none = sorted({x["name"] for c in out for x in c["labs"] if x["series"] is None} | {n for c in out for n in c["adultOnly"]})
    built = records._lab_names(data, none) if none else {}
    return {"about": doc["_about"], "review": doc["_review"], "systems": doc["systems"], "child": child,
            "conditions": out, "suggest": suggestions(doc, data.get("problems")),
            "labNames": {n: built[n] for n in none if n in built}}
