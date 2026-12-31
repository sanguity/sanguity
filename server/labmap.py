"""Lab names lab-aliases.json doesn't know, matched to a series during import (#23), so the same test from another
lab lands in the same series on Trends.

Importers name a lab series with common.series_name: lab-aliases.json's name for its LOINC code or spelling, else
the name as reported (the list's lab with the code after it where the list gives a lab of that name another code,
#1954). For each series of an import whose name is neither canonical nor already one of the profile's series, the
preview suggests a series to put it in:

  1. the profile's own series, then lab-aliases.json's names, with the same LOINC code      "same LOINC code"
  2. then the same name once case, punctuation and common abbreviations are evened out      "same name written another way, same unit"
  3. then names alike once evened out                                                      "similar name, same unit"

and only where the units agree (common.unit_for); by name (2 and 3), never a test with another LOINC code or a name
a qualifier tells apart (#1102: HDL and LDL, free and total, direct and calculated: QUALIFIER); a name from lab-aliases.json the profile doesn't chart yet has no
unit to compare, and says so. Only 1 and 2 are "sure", put in the box for the person to confirm; a similar name (3)
is a "Maybe" beside an empty box, chosen only by hand (#546: "Vitamin B6" was filed under "Vitamin B1" as if sure,
for every profile), so names differing by a number or a letter (B6 and B1, Factor 3 and Factor 1, IgG and IgA) are
never matched unasked. (#1954) Nor is a series named for a lab lab-aliases.json gives another LOINC code than the
import's ever sure, by 1 or 2: an import before #1954 filed a urine creatinine named "Creatinine" (2161-8) in the blood
creatinine's series (2160-0), which so holds its code. The person confirms the match, picks another series, or keeps
it as a series of its own; confirm sends {"labs": {"s:<series index>": "<series name>" | null}} and the import is
saved with those names. Only the series' name changes: its source key (LOINC or source based) stays, so duplicates
are still found by it, and the results' own rows (a lab day's details) keep the name as reported.

Each choice is remembered (table labmaps, schema version 16), keyed by the importer and the name, unit and LOINC code
as reported, normalised: "keep as a series of its own" too (target NULL), so the next import doesn't ask again, and those
an import's unit question made (keep_review, needs-a-look 5, #1648). A
review's choice is its profile's (#927, schema version 41: labmaps.profile_id, and its lookup keyed with the profile):
applied to that profile's later imports only, never to another person's, and only a series the review offered or a
test Sanguity's list knows (offered, check_sent: never any text sent). One an admin made before is for every
profile (profile_id NULL), and stays so; a profile's own is used before it. Remembered choices are applied as soon as
an import is parsed, before its duplicates are found, to a pull (sync.py) and to results typed in (routes_manual.py);
the preview shows them as "matched as before", and changing one there changes that import only. A profile's owners and
editors change or remove its own on Settings, and make them there or from Labs, re-filing results already saved
(#1097: set_matches, below; a name Sanguity knows too, once matched); admins, those for every profile
(routes_labmaps.py). Undoing the import whose review made a choice forgets it, unless another import has been saved
with it since or someone has changed it (labmaps.import_id and used, schema version 36; history.undo, #500); and
deleting a profile forgets those its reviews made (forget_profile, #591).

The name, unit and code (source) and the target are health details, so encrypted (crypto.enc); rows are found by
lookup, a keyed hash of the normalised identity (security.pepper_mac), never by decrypting them all.

Before #546 a look-alike (Vitamin B6 for Vitamin B1) could be filled in as sure and remembered on Add. A choice
remembered then (checked NULL, schema version 38) that #546's rule wouldn't make (fits: not the same name, an alias,
the list's LOINC code or the same name written another way) is "to check" (#569): never applied, a review that would
use it shows it as a "Maybe", and Lab name matches lists it first with Keep and Forget. A choice made since,
by hand or by the rule, and one an admin keeps or changes, is checked; so is one an admin had changed before the
upgrade (#575), and a review's choice for a name whose match is to check replaces it. A preview planned before a
match was to check, forgotten or changed doesn't apply it when it's saved, and plans again when it's read (#583:
recheck, and jobs._stamp, which has rev, counting every change to labmaps). A name's specimen (blood,
serum, urine...) is part of it: "Ketones, Blood" isn't "Ketones" written another way (SPECIMEN).
"""
import collections, copy, difflib, json

from . import clock, crypto, db as dbm, kinds, security as sec, units
from .importers import common

SUGGESTIONS = 3            # per series, at most
SIMILAR = 0.82             # difflib ratio of the evened-out names
NAME_MAX = 120             # a target series name, at most

# spellings labs shorten tests to, and words that don't tell two tests apart
ABBREV = {"hgb": "hemoglobin", "hb": "hemoglobin", "hct": "hematocrit", "plt": "platelets", "plts": "platelets",
          "platelet": "platelets", "wbc": "white blood cells", "rbc": "red blood cells", "vit": "vitamin",
          "abs": "absolute", "absol": "absolute", "tot": "total", "chol": "cholesterol", "gluc": "glucose",
          "creat": "creatinine", "crea": "creatinine", "alk": "alkaline", "phos": "phosphatase", "bili": "bilirubin",
          "oh": "hydroxy", "25oh": "25 hydroxy", "ferr": "ferritin", "trig": "triglycerides", "trigs": "triglycerides",
          "mag": "magnesium", "mg": "magnesium", "k": "potassium", "na": "sodium", "cl": "chloride", "ca": "calcium",
          "alb": "albumin", "pct": "%", "percent": "%", "lymph": "lymphocytes", "lymphs": "lymphocytes",
          "mono": "monocytes", "monos": "monocytes", "eos": "eosinophils", "baso": "basophils", "neut": "neutrophils",
          "neuts": "neutrophils", "cnt": "count", "ct": "count"}
FILLER = {"serum", "plasma", "ser", "plas", "bld", "blood", "level", "lvl", "whole", "quant", "quantitative", "result",
          "test", "s", "p", "b", "ext", "external"}
# what a test was done on: left out when names are compared for a "Maybe", but a name with one is the same name
# written another way only as a name with the same (#569: "Ketones, Blood" may be another series than "Ketones")
SPECIMEN = {"serum": "serum", "ser": "serum", "plasma": "plasma", "plas": "plasma", "blood": "blood", "bld": "blood",
            "whole": "blood", "urine": "urine", "ur": "urine", "urn": "urine", "csf": "csf", "spinal": "csf",
            "saliva": "saliva", "stool": "stool", "fecal": "stool", "feces": "stool"}
# words that make another test of a name (#1102: "HDL Cholesterol" was offered as "LDL Cholesterol", a similar name):
# names that differ by one are never offered, "Total" alone aside ("Bilirubin, Total" is "Bilirubin"; not "Bilirubin, Direct")
QUALIFIER = {"hdl", "ldl", "vldl", "non", "free", "total", "direct", "indirect", "calculated", "calc", "measured",
             "ionized", "ionised", "bound", "unbound", "conjugated", "unconjugated", "fasting", "random", "hs", "ultrasensitive"}


# ---------------------------------------------------------------- names and identities

def norm(name):
    """Lower case, punctuation as spaces, runs of spaces as one: how a reported name is remembered."""
    return common.name_norm(name)


def even(name):
    """norm, with common abbreviations spelled out and filler words left out: for comparing names."""
    words = []
    for w in norm(name).replace("_", " ").split():
        words += ABBREV.get(w, w).split()
    kept = [w for w in words if w not in FILLER]
    return " ".join(kept or words)


def series_loinc(s):
    """A series' LOINC code: its own "loinc", else the one its source key names ("loinc:718-7")."""
    code = s.get("loinc")
    if not code and isinstance(s.get("key"), str) and s["key"].startswith("loinc:"):
        code = s["key"][6:]
    return str(code).strip() if code else ""


def _lent(name, unit, code):
    """Whether a series' LOINC code is only the one the list gives its name without its last "(…)", as the MyChart
    importer works one out for a key: "Creatinine (Urine)" has the blood creatinine's (2160-0). It says nothing of
    whether the two are one test, so nothing is matched by it (own_code). Not where the bracket is the series' own unit
    ("Creatinine (umol/L)"), nor a name the list knows whole."""
    n = str(name or "").strip()
    i = n.rfind(" (")
    if not code or i < 1 or not n.endswith(")") or _known(n) or common.unit_key(unit) and common.unit_key(n[i + 2:-1]) == common.unit_key(unit):
        return False
    base = common.canonical_lab(n[:i])
    return bool(base) and common.loinc_of(base) == code.split("|")[0]   # ("2160-0|g/L", one code in two units)


def own_code(s):
    """A series' LOINC code (series_loinc) as evidence of what test it is: "" for one its name was lent (_lent), which
    is in its key only (a code its source gave is its "loinc" too)."""
    code = series_loinc(s)
    return "" if not s.get("loinc") and _lent(s.get("name"), s.get("unit"), code) else code


def specimens(name):
    """The specimens a name says it was measured in ("blood" in "Red blood cells" names the cells, not a specimen)."""
    words = norm(name).replace("_", " ").split()
    return {SPECIMEN[w] for i, w in enumerate(words) if w in SPECIMEN and words[i + 1:i + 2] not in (["cells"], ["cell"])}


def name_key(name):
    """What same_name compares of a name: (evened out, its single letters, its specimens). Equal keys, the same name
    written another way; a key groups names that way in one pass (look.same_visits, needs-a-look 3)."""
    return (even(name), frozenset(w for w in norm(name).replace("_", " ").split() if len(w) == 1), frozenset(specimens(name)))


def same_name(a, b):
    """Whether two names are one test written another way (#546): evened out alike, no single letter left out of
    one as a filler word ("Vitamin B" isn't "Vitamin"), and the same specimens (#569)."""
    return name_key(a) == name_key(b)


def told_apart(a, b):
    """Whether a word of QUALIFIER names another test of one name than of the other: HDL and LDL, free and total."""
    q = lambda n: {"calculated" if w == "calc" else "ionized" if w == "ionised" else w for w in even(n).split()} & QUALIFIER  # noqa: E731
    return bool((q(a) ^ q(b)) - {"total"})


def fits(name, loinc, target, unit=""):
    """Whether #546's rule would match name to target unasked, without a profile to look in: kept separate, the same
    name, an alias or the list's LOINC code for it, or the same name written another way. A remembered choice that
    doesn't fit and wasn't checked is "to check" (#569). unit: the series', for a code its name was lent (_lent)."""
    code = str(loinc or "").strip()
    code = "" if _lent(name, unit, code) else code
    return (target is None or norm(name) == norm(target) or common.canonical_lab(name, code) == target
            or bool(code and common.loinc_of(target) == code) or same_name(name, target))


def compatible(target, u1, u2):
    return common.unit_for(target, u1) == common.unit_for(target, u2)


def lookup(importer, name, unit, loinc, pid=None):
    """The keyed hash a remembered choice is found by: a profile's own (#927) keyed with the profile too."""
    ident = [str(importer), norm(name), common.unit_ident(unit), str(loinc or "").strip()] + ([int(pid)] if pid is not None else [])
    return sec.pepper_mac(b"sanguity lab map\x00" + json.dumps(ident, ensure_ascii=False).encode("utf-8")).hex()[:32]


def _known(name):
    return bool(common.lab_alias().get(str(name or "").strip().lower()))


def as_reported(db, pid):
    """(#1337) {importer: [name]}: the names profile pid remembered a choice for (its own, and those for every profile)
    that lab-aliases.json now gives another name or a LOINC code, by a spelling or a code it has gained since, or
    (#1954) that an import would tell apart by their code (common.series_name: a spelling of a lab the list gives
    another code). An import reads them as reported (common.as_reported), so the choice is found and applied as
    before, and the series keeps its source key: never filed in the listed lab unasked."""
    out = collections.defaultdict(set)
    for r in db.execute("SELECT importer, source FROM labmaps WHERE profile_id=? OR profile_id IS NULL", (pid,)):
        try:
            src = json.loads(crypto.dec(r["source"]))
        except (ValueError, TypeError):
            continue
        if not isinstance(src, dict) or not str(src.get("name") or "").strip():
            continue
        name, code = str(src["name"]), str(src.get("loinc") or "").strip()
        canon = common.series_name(name, code)
        # another name, or the list's code where none or another was reported (the key a remembered identity has)
        if canon and (norm(canon) != norm(name) or (common.loinc_of(canon) or code) != code):
            out[str(r["importer"])].add(name)
    return {k: sorted(v) for k, v in out.items()}


# ---------------------------------------------------------------- what's there to match to

JOINED_FROM = "joinedFrom"   # (#1695) a served series charted as its lab by listed: the name it was charted under before
WORKED_OUT = ("same", "apart", "unlisted", "onDraw", "txtFlags", units.SAVED_AS, units.IDENTS, "conv", "uk", JOINED_FROM, units.ASKED, units.ALIAS,
              "uc", "out")   # a series' marks worked out
# each time its profile's records are put together (crossmatch.apply, copies, unlisted and word_flags; units.annotate and, #1648,
# name_apart) or, the last two, by the page (units.js, store.js): never kept from a file
SRC_FMT = "src_fmt"   # (#1549) a loaded export's series: the importer it came from (records.store), for its matches


def series_body(b, left=None):
    """A series' body as stored, as it's read (None when it isn't an object): its worked-out marks dropped, a name,
    unit or reported name that isn't text read as text (kinds.NAME: kept, never left out, so its results are still shown
    and exported), any other field of another kind than kinds.py says left out. A series stored before importers.check
    refused such shapes ("unlisted": ["0"], a name given as a list) made its profile's records page, Visit summary,
    lab-day PDF and share links with Lab results answer 500 (0.3.0 security pass)."""
    if not isinstance(b, dict):
        return None
    b = kinds.read("series", {k: v for k, v in b.items() if k not in WORKED_OUT}, left)
    return b if isinstance(b.get("name"), str) else {**b, "name": kinds.as_text(b.get("name"))}


def profile_series(db, pid):
    """The profile's lab series: {name: {"unit": the unit most of its rows have, "loinc": {codes}}}."""
    units, codes = collections.defaultdict(collections.Counter), collections.defaultdict(set)
    shown = charted(db, pid)   # as the records chart them (#1097: a series re-filed under another test is that test's)
    for r in db.execute("SELECT id, body FROM series WHERE profile_id=?", (pid,)):
        try:
            s = json.loads(crypto.dec(r["body"]))
        except (ValueError, TypeError):
            continue
        s = series_body(s)
        if s is None:
            continue
        name = shown.get(r["id"], s["name"])
        units[name][str(s.get("unit") or "")] += 1
        if code := own_code({**s, "name": name}):
            codes[name].add(code)
    return {n: {"unit": u.most_common(1)[0][0], "loinc": codes[n]} for n, u in units.items()}


def targets(have):
    """Every series a lab can be put in, for the preview's list: the profile's (with their units), then
    lab-aliases.json's names it doesn't chart yet."""
    out = [{"name": n, "unit": v["unit"]} for n, v in sorted(have.items(), key=lambda x: x[0].lower())]
    out += [{"name": n, "unit": ""} for n in sorted(common.lab_defs(), key=str.lower) if n not in have]
    return out


def suggest(s, have):
    """Up to SUGGESTIONS series for s: [{"name", "unit", "reason", "sure"}], best first. sure: the same LOINC code, or
    the same name written another way (same_name), with units that agree, so the preview puts it in the box; a
    similar name is never sure (#546), only offered. (#1954) Nor is a series named for a lab lab-aliases.json gives
    another code than s's (listed_apart): it holds s's code only as a test filed there by its name (an import before
    #1954 charted a urine creatinine, 2161-8, named "Creatinine" as the blood one, 2160-0)."""
    name, unit, code = str(s.get("name") or ""), str(s.get("unit") or ""), own_code(s)
    out, seen = [], set()

    def add(target, t_unit, reason, sure=True):
        if target not in seen and target != name:
            seen.add(target)
            out.append({"name": target, "unit": t_unit, "reason": reason, "sure": sure})

    def listed_apart(n):
        listed = common.loinc_of(common.canonical_lab(n))
        return bool(code and listed and listed != code)

    if code:
        for n, v in sorted(have.items()):
            if code in v["loinc"] and compatible(n, v["unit"], unit):
                if listed_apart(n):
                    add(n, v["unit"], "same LOINC code in its results, though Sanguity's list gives that test another", False)
                else:
                    add(n, v["unit"], "same LOINC code")
        for n, d in common.lab_defs().items():
            if d.get("loinc") == code:
                if n in have:
                    if compatible(n, have[n]["unit"], unit):
                        add(n, have[n]["unit"], "same LOINC code")
                else:
                    add(n, "", "same LOINC code (from Sanguity's list of tests; no unit to compare)")
    # by name, never a test whose LOINC code isn't this one's, nor a name a qualifier tells apart (#1102: HDL as LDL)
    mine = even(name)
    alike = []
    for n, v in have.items():
        if not compatible(n, v["unit"], unit) or code and v["loinc"] and code not in v["loinc"] or told_apart(name, n):
            continue
        if same_name(name, n):
            alike.append((2, 0, n, v["unit"], "same name written another way, same unit"))
        elif (r := difflib.SequenceMatcher(None, mine, even(n)).ratio()) >= SIMILAR:
            alike.append((r, 1, n, v["unit"], "similar name, same unit"))
    for n, d in common.lab_defs().items():
        if n in have or code and d.get("loinc") and d["loinc"] != code:
            continue
        r = max((difflib.SequenceMatcher(None, mine, even(a)).ratio() for a in [n] + d.get("aliases", []) if not told_apart(name, a)), default=0)
        if r >= SIMILAR:
            alike.append((r, 1, n, "", "similar name (from Sanguity's list of tests; no unit to compare)"))
    for _, weak, n, u, why in sorted(alike, key=lambda x: (-x[0], x[1], x[2])):
        add(n, u, why, not weak and not listed_apart(n))
    return out[:SUGGESTIONS]


# ---------------------------------------------------------------- an import's plan

def charted_under(s, have):
    """The profile's series an import's series s goes to before the name its import gave it, or None: none when the
    profile charts that name; else one it charts the same test under, in the same unit, by the series' LOINC code or as
    a name lab-aliases.json gives the test s is named for. So an install charting a test under an older name keeps one
    chart when its importers name the test anew (#1102: FHIR's "Diastolic blood pressure" (8462-4), then a vital by its
    code's name, "Blood pressure, diastolic"; "HDL" (2085-9), then the wider lab-aliases.json's "HDL Cholesterol")."""
    name, unit, code = str(s.get("name") or "").strip(), str(s.get("unit") or ""), own_code(s)
    if not name or name.lower() in {n.lower() for n in have}:
        return None
    canon = common.canonical_lab(name, code)
    for n, v in sorted(have.items(), key=lambda x: x[0].lower()):
        # by name, never a test of another LOINC code (a "direct LDL" chart, 18262-6, isn't calculated LDL's, 13457-7)
        if compatible(n, v["unit"], unit) and (code and code in v["loinc"] or canon and common.canonical_lab(n) == canon
                                               and not (code and v["loinc"] and code not in v["loinc"])):
            return n
    return None


def kept_charted(have, data):
    """{ref: the series charted_under}, for data's lab series that have one and that a review doesn't ask about: a name
    lab-aliases.json knows, or a vital (#1103). Another name is asked about, its series of the same LOINC code offered
    as sure (suggest)."""
    return {f"s:{i}": t for i, s in enumerate(data.get("labs") or [])
            if isinstance(s, dict) and (s.get("panel") == "Vitals" or _known(s.get("name"))) and (t := charted_under(s, have))}


def keep_charted(db, pid, importers, data):
    """data with each lab series that profile pid charts under another name put in that one (charted_under): records
    typed in, outside a review; a series a choice was remembered for (importers', to check too) applied as remembered,
    never filed so (#1102: a vital kept as its own test). -> (data, the remembered choices' ids, marked used once saved)"""
    found = remembered(db, pid, importers, {f"s:{i}": _ident(s) for i, s in enumerate(data.get("labs") or [])
                                            if isinstance(s, dict) and isinstance(s.get("name"), str)}, flagged=True)
    picked = {**{ref: t for ref, t in kept_charted(profile_series(db, pid), data).items() if ref not in found},
              **{ref: f["target"] for ref, f in found.items() if not f["check"]}}
    return apply(data, picked), [f["id"] for f in found.values() if not f["check"]]


def plan(db, pid, importer, data, keep=()):
    """What the preview asks about data's lab series, and what's settled already:

      {"listed": [{"ref", "name", "unit", "loinc", "n", "suggestions", "before": {"target"} | None, ("check": {"target"})}],
       "auto": {ref: target or None}   remembered choices, and a test the profile charts under another name
                                       (charted_under), applied without asking
       "ids": {ref: labmaps id}        theirs, marked used once the import is saved (used, #500)
       "targets": [{"name", "unit"}]   every series one can be put in (only when something is listed)}

    A series is listed when lab-aliases.json doesn't know its name and the profile has no series of that name (or
    when a choice for it was remembered). keep: refs listed even so, a preview read again asking about what it asked
    before (jobs.freshen, #497), so a choice typed in its review isn't lost; such an entry names the series of its
    name ("same") the profile has by now. A remembered choice to check (#569) isn't applied: its entry has "check"
    instead of "before", offered as a "Maybe"."""
    have = profile_series(db, pid)
    lower = {n.lower(): n for n in have}
    candidates = {}
    for i, s in enumerate(data.get("labs") or []):
        # (#1103) a visit's vital signs (blood pressure, heart rate, height, temperature) aren't lab names to match
        if isinstance(s, dict) and isinstance(s.get("name"), str) and s["name"].strip() and s.get("panel") != "Vitals":
            candidates[f"s:{i}"] = s
    every = {f"s:{i}": _ident(s) for i, s in enumerate(data.get("labs") or [])
             if isinstance(s, dict) and isinstance(s.get("name"), str) and s["name"].strip()}
    found_all = remembered(db, pid, [importer], every, flagged=True)   # a vital's too: its Keep as its own test (#1102)
    found = {ref: f for ref, f in found_all.items() if ref in candidates}
    listed, auto, ids = [], {}, {}
    for ref, f in found_all.items():   # a vital's remembered choice, applied as remembered (it isn't asked about, #1103)
        if ref not in candidates and not f["check"]:
            auto[ref], ids[ref] = f["target"], f["id"]
    # a test the profile charts under another name goes there, a vital too, unless a choice for it was remembered (#1102)
    kept = {ref: t for ref, t in kept_charted(have, data).items() if ref not in found_all}
    auto.update(kept)
    for ref, s in candidates.items():
        if ref in kept:
            continue
        before, same = found.get(ref), lower.get(s["name"].strip().lower())
        if before is None and (_known(s["name"]) or same and ref not in keep):   # (#1097: a name Sanguity knows, only once matched)
            continue
        check = before if before and before["check"] else None
        before = None if check else before
        entry = {"ref": ref, "name": s["name"], "unit": str(s.get("unit") or ""), "loinc": series_loinc(s),
                 "n": len(s.get("pts") or []) + len(s.get("txt") or []), "suggestions": suggest(s, have), "before": None}
        if before is None and same:
            entry["same"] = same   # (kept: left as a series of its own, it joins that one)
        if check:
            entry["check"] = {"target": check["target"]}
        if before is not None:
            entry["before"] = {"target": before["target"]}
            auto[ref], ids[ref] = before["target"], before["id"]
        listed.append(entry)
    return {"listed": listed, "auto": auto, "ids": ids, "targets": targets(have) if listed else []}


def _ident(s):
    return (str(s.get("name") or ""), str(s.get("unit") or ""), series_loinc(s))


def choices(lab_plan, sent):
    """The names to save the import's series under: the remembered ones, overridden by what was sent for series the
    preview listed, each one it offered (#927; one it didn't is left out). A series the preview listed but nothing
    was sent for keeps its own name."""
    out = dict((lab_plan or {}).get("auto") or {})
    listed = {e["ref"]: e for e in (lab_plan or {}).get("listed") or []}
    for ref, target in (sent or {}).items():
        if ref in listed:
            ok, target = _chosen(listed[ref], (lab_plan or {}).get("targets"), target)
            if ok:
                out[ref] = target
    return out


class NotOffered(ValueError):
    """A review's choice of a series it didn't offer (#927)."""


def offered(entry, targets):
    """The names of the series a review offered for a listed series (#927): its own name, the match
    made before or to check, its suggestions, every series in the list (the profile's, then Sanguity's list of tests
    it doesn't chart yet), and any test that list knows."""
    names = [entry.get("name")] + [x.get("target") for x in (entry.get("before"), entry.get("check")) if x]
    names += [x.get("name") for x in entry.get("suggestions") or []] + [entry.get("same")] + [t.get("name") for t in targets or []]
    names += sorted(set(common.lab_alias().values()))
    return [n for n in names if isinstance(n, str) and n.strip()]


def _chosen(entry, targets, target):
    """(whether the review offered it, the name in its own spelling); None (a series of its own) is always offered."""
    target = clean_target(target)
    if target is None:
        return True, None
    names = offered(entry, targets)   # one spelled as sent first: two series may differ in letter case only
    named = target if target in names else next((n for n in names if n.lower() == target.lower()), None)
    return named is not None, named


def check_sent(listed, targets, sent):
    """The choices sent with a confirm, checked against what the review offered (its listed series and its list of
    targets, as the job's summary has them): {ref: name in its own spelling, or None}. Raises NotOffered."""
    by = {e["ref"]: e for e in listed or [] if isinstance(e, dict)}
    out = {}
    for ref, target in (sent or {}).items():
        e = by.get(ref)
        ok, named = _chosen(e, targets, target) if e else (True, clean_target(target))
        if not ok:
            raise NotOffered(f"“{clean_target(target)}” isn't a series this review offered for {e['name']}. Pick one "
                             "from its list, or leave it empty to keep it a series of its own.")
        out[ref] = named
    return out


def clean_target(target):
    if target is None:
        return None
    t = " ".join(str(target).split())[:NAME_MAX]
    return t or None


def apply(data, picked):
    """A copy of data with its lab series renamed as picked ({ref: target}; None keeps the name). Only the series'
    name changes."""
    if not any(picked.values()):
        return data
    out = dict(data)
    labs = []
    for i, s in enumerate(data.get("labs") or []):
        t = picked.get(f"s:{i}")
        # (#1097) the name as reported kept beside it, so the series is found by its match again (covered)
        labs.append({**copy.deepcopy(s), "name": t, "reported": s.get("reported") or s.get("name")}
                    if t and isinstance(s, dict) and t != s.get("name") else s)
    out["labs"] = labs
    return out


def remember(db, pid, importer, lab_plan, sent, data, who, import_id=None):
    """Keep the choices sent for series the preview listed and nothing was remembered for, as profile pid's own
    (#927), each a series the review offered. Inside the import's transaction. A choice the profile remembered
    meanwhile (by another of its imports, or an admin's change of it) wins. A choice for a name whose match of the
    profile's own is to check replaces it (#575: the review says it's used for later imports), unless an admin has
    kept or changed it since; one for every profile to check stays for admins to check. Returns how many were kept.
    Made by hand or by #546's rule, they're checked (#569). import_id: the import saved with them, whose Undo forgets
    them (forget, #500)."""
    listed = {e["ref"]: e for e in (lab_plan or {}).get("listed") or [] if not e.get("before")}
    labs = data.get("labs") or []
    n = 0
    for ref, target in (sent or {}).items():
        e = listed.get(ref)
        if not e or not ref[2:].isdigit() or int(ref[2:]) >= len(labs):
            continue
        ok, target = _chosen(e, lab_plan.get("targets"), target)
        if not ok:
            continue
        name, unit, code = _ident(labs[int(ref[2:])])
        n += db.execute("""INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, import_id,
                                              checked, profile_id)
                           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(lookup) """ + (_REPLACE if e.get("check") else "DO NOTHING"),
                        (lookup(importer, name, unit, code, pid), importer,
                         crypto.enc(json.dumps({"name": name, "unit": unit, "loinc": code}, ensure_ascii=False)),
                         _enc_target(target), who["id"] if who else None,
                         who["username"] if who else "removed account", dbm.now(), import_id, dbm.now(), pid)).rowcount
    if n:
        _changed(db)
    return n


def keep_review(db, pid, importer, data, picked, who, import_id=None):
    """(needs-a-look 5, #1648) Keep the lab name matches an import's unit question made (unitreview.choices' "keep":
    {series ref: target, or None for a test of its own}) as profile pid's own, by each series' name, unit and code as
    reported in data (the import as read), checked (#569), noting import_id for its Undo (forget, #500). Inside the
    import's transaction; one remembered meanwhile wins, as remember's, but for one to check, which this replaces (it
    isn't used, so the question would come back at every import). Returns how many were kept."""
    labs, n = data.get("labs") or [], 0
    for ref, target in (picked or {}).items():
        i = int(ref[2:]) if isinstance(ref, str) and ref[:2] == "s:" and ref[2:].isdigit() else -1
        if not 0 <= i < len(labs) or not isinstance(labs[i], dict):
            continue
        name, unit, code = _ident(labs[i])
        n += db.execute("""INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, import_id,
                                              checked, profile_id)
                           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(lookup) """ + _REPLACE,
                        (lookup(importer, name, unit, code, pid), importer,
                         crypto.enc(json.dumps({"name": name, "unit": unit, "loinc": code}, ensure_ascii=False)),
                         _enc_target(clean_target(target)), who["id"] if who else None,
                         who["username"] if who else "removed account", dbm.now(), import_id, dbm.now(), pid)).rowcount
    if n:
        _changed(db)
    return n


# a review's choice in place of a match to check (#575), not one an admin has kept or changed meanwhile
_REPLACE = """DO UPDATE SET source=excluded.source, target=excluded.target, created_by=excluded.created_by,
              created_name=excluded.created_name, created=excluded.created, import_id=excluded.import_id, used=NULL,
              checked=excluded.checked WHERE labmaps.checked IS NULL"""


def recheck(db, pid, lab_plan):
    """A stored plan (a preview's, planned when it was read) with its remembered choices checked against labmaps as
    they are now: one is applied only while its row is there, isn't to check, goes to the same series (#583) and is
    profile pid's or every profile's (#927: one planned before the upgrade to schema version 41 may be another's). One
    forgotten or changed since (an admin's Forget or Change) is out of auto and ids, so its series keeps its own name
    unless a choice was sent for it, and it isn't marked used; its entry keeps "before", so what's sent for it is for
    this import only, as the review said. One now to check (#569; as after the upgrade to schema version 38) is offered,
    "check" in place of "before", as plan() would have it (#575)."""
    ids = (lab_plan or {}).get("ids") or {}
    if not ids:
        return lab_plan
    rows = {r["id"]: _row(r) for r in db.execute(f"SELECT * FROM labmaps WHERE id IN ({','.join('?' * len(ids))})",
                                                [int(i) for i in ids.values()])}
    auto = lab_plan.get("auto") or {}
    gone = {ref for ref, i in ids.items() if int(i) not in rows or rows[int(i)]["target"] != auto.get(ref)
            or rows[int(i)]["for"] not in (None, pid)}
    flagged = {ref for ref, i in ids.items() if ref not in gone and rows[int(i)]["check"]}
    if not gone and not flagged:
        return lab_plan
    out = copy.deepcopy(lab_plan)
    for ref in gone | flagged:
        out["auto"].pop(ref, None)
        del out["ids"][ref]
    for e in out.get("listed") or []:
        if e["ref"] in flagged and e.get("before"):
            e["check"], e["before"] = e["before"], None
    return out


def applied(lab_plan, sent):
    """The ids of the remembered choices an import is saved with: those not changed for it (choices)."""
    auto, ids, final = (lab_plan or {}).get("auto") or {}, (lab_plan or {}).get("ids") or {}, choices(lab_plan, sent)
    return [ids[ref] for ref in ids if ref in auto and final.get(ref) == auto[ref]]


def used(db, ids):
    """Mark remembered choices another import was saved with (inside its transaction): the import that made them
    no longer takes them away when it's undone (forget)."""
    ids = sorted({int(i) for i in ids or ()})
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        db.execute(f"UPDATE labmaps SET used=? WHERE id IN ({','.join('?' * len(part))})", (dbm.now(), *part))


# what an import's Undo forgets (#500): the choices its review made, unless another import has been saved with them
# since or an admin has changed them
_OWN = "FROM labmaps WHERE import_id=? AND used IS NULL AND changed IS NULL"


def forgettable(db, import_id):
    """How many remembered choices undoing the import would forget, for its Undo's question."""
    return db.execute("SELECT COUNT(*) " + _OWN, (import_id,)).fetchone()[0]


def forget(db, import_id):
    """Forget them, inside the Undo's transaction, so the next import of those names asks again. Returns how many."""
    n = db.execute("DELETE " + _OWN, (import_id,)).rowcount
    if n:
        _changed(db)
    return n


def forget_profile(db, pid):
    """Forget the choices a profile's reviews made (#591), its own (#927: applied to nobody else, an admin's change of
    one too), inside its delete's transaction, so they're no longer listed on Admin with the name as reported and who
    confirmed it. Returns how many. (The profile's row going would take them too: profile_id cascades.)"""
    n = db.execute("DELETE FROM labmaps WHERE profile_id=?", (pid,)).rowcount
    if n:
        _changed(db)
    return n


# every change to labmaps but used, counted in the meta table (#583): a review waiting since plans again (jobs._stamp)
REV = "labmaps_rev"


def _changed(db):
    db.execute("INSERT INTO meta(k, v) VALUES(?, '1') ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + 1", (REV,))


def rev(db):
    """How many times labmaps has changed: a choice remembered, kept, changed or forgotten."""
    return int(dbm.meta_get(db, REV) or 0)


def _enc_target(t):
    return None if t is None else crypto.enc(t)


def remembered(db, pid, importers, idents, flagged=False):
    """{ref: {"id", "target", "check"}} for the identities ({ref: (name, unit, loinc)}) a choice was remembered for
    in profile pid, under the first of importers that has one: the profile's own (#927), else one for every profile.
    One to check (#569: never checked, and #546's rule wouldn't make it) is left out unless flagged."""
    if not idents:
        return {}
    keys = {(ref, imp, own): lookup(imp, *ident, pid if own else None) for ref, ident in idents.items() for imp in importers
            for own in (True, False)}
    rows = {}
    hashes = sorted(set(keys.values()))
    for i in range(0, len(hashes), 500):
        part = hashes[i:i + 500]
        for r in db.execute(f"SELECT id, lookup, target, checked, profile_id FROM labmaps WHERE lookup IN ({','.join('?' * len(part))})",
                            part):
            if r["profile_id"] in (None, pid):   # (another's never: its lookup is keyed with its profile)
                rows[r["lookup"]] = r
    out = {}
    for ref in idents:
        for imp in importers:
            r = rows.get(keys[(ref, imp, True)]) or rows.get(keys[(ref, imp, False)])
            if r is not None:
                target = crypto.dec(r["target"]) if r["target"] else None
                check = r["checked"] is None and not fits(idents[ref][0], idents[ref][2], target, idents[ref][1])
                if flagged or not check:
                    out[ref] = {"id": r["id"], "target": target, "check": check}
                break
    return out


def remembered_refs(db, pid, importers, data):
    """{ref: labmaps id} for data's lab series a choice was remembered for, kept as a test of its own (target None) too,
    by their names as reported, so after apply as before it (a typed-in save's ids, as a review's plan() has them)."""
    idents = {f"s:{i}": (_reported(s), *_ident(s)[1:]) for i, s in enumerate(data.get("labs") or [])
              if isinstance(s, dict) and isinstance(s.get("name"), str)}
    return {ref: f["id"] for ref, f in remembered(db, pid, importers, idents).items()}


def apply_remembered(db, pid, importers, data):
    """data with profile pid's remembered choices applied to its series (hand entry): (data, {old name: new name},
    [their ids], marked used once it's saved)."""
    idents = {f"s:{i}": _ident(s) for i, s in enumerate(data.get("labs") or [])
              if isinstance(s, dict) and isinstance(s.get("name"), str)}   # (#1097: a known name too, once matched)
    found = remembered(db, pid, importers, idents, flagged=True)   # (one to check isn't applied, nor filed for it: plan's)
    picked = {ref: f["target"] for ref, f in found.items() if not f["check"]}
    picked = {**{ref: t for ref, t in kept_charted(profile_series(db, pid), data).items() if ref not in found}, **picked}   # (#1102)
    found = {ref: f for ref, f in found.items() if not f["check"]}
    renamed = {idents[ref][0]: t for ref, t in picked.items() if t}
    return apply(data, picked), renamed, [f["id"] for f in found.values()]


# ---------------------------------------------------------------- the list, for admins

def _row(r):
    """A labmaps row read; "for": the profile whose own it is, None for every profile (#927)."""
    src = json.loads(crypto.dec(r["source"]))
    target = crypto.dec(r["target"]) if r["target"] else None
    return {"id": r["id"], "importer": r["importer"], "name": src.get("name"), "unit": src.get("unit") or "",
            "loinc": src.get("loinc") or "", "target": target,
            "check": r["checked"] is None and not fits(src.get("name"), src.get("loinc"), target, src.get("unit")),
            "one_profile": r["profile_id"] is not None,   # (#927: which one isn't said)
            "for": r["profile_id"],
            "created": r["created"], "created_by": r["created_name"], "changed": r["changed"], "changed_by": r["changed_name"]}


def _shown(m):
    """A match as admins see it: without which profile is its own."""
    return {k: v for k, v in m.items() if k != "for"}


def listing(db, pid=None):
    """The remembered choices for every profile (pid None: Install's, for admins), else profile pid's own (#1097),
    those to check (#569) first, then last changed first: [{"id", "importer", "name", "unit", "loinc", "target",
    "check", "one_profile", "created", "created_by", "changed", "changed_by"}]."""
    rows = [_shown(_row(r)) for r in db.execute("SELECT * FROM labmaps WHERE profile_id IS ? ORDER BY IFNULL(changed, created) DESC, id DESC",
                                                (pid,))]
    return sorted(rows, key=lambda m: not m["check"])


def get(db, mid, pid=None):
    """A match for every profile (pid None), else profile pid's own (#1097); None if it isn't one."""
    r = db.execute("SELECT * FROM labmaps WHERE id=? AND profile_id IS ?", (mid, pid)).fetchone()
    return _shown(_row(r)) if r else None


SCOPE_OLD = "labmaps_scope"   # meta, set by schema step 41: scope_old hasn't run yet


def scope_old(db):
    """At start-up, once (#927): the choices reviews made before schema version 41, given their import's profile by
    that step, keyed with it, so they're found for that profile only (the lookup needs the pepper, which the step
    hasn't). Returns how many. One that can't be read is left (repair_state), and the mark stays: every start tries it
    again."""
    from . import repairs
    if not dbm.meta_get(db, SCOPE_OLD):
        repairs.tried(db, "labmap.scope")
        return 0
    n, left = 0, []
    with dbm.transaction(db):
        for r in db.execute("SELECT id, lookup, importer, source, profile_id FROM labmaps WHERE profile_id IS NOT NULL").fetchall():
            try:
                src = json.loads(crypto.dec(r["source"]))
                key = lookup(r["importer"], src.get("name"), src.get("unit"), src.get("loinc"), r["profile_id"])
            except (crypto.KeyError_, ValueError, TypeError, AttributeError):
                left.append(f"labmaps {r['id']}")
                continue
            if key != r["lookup"]:
                n += db.execute("UPDATE labmaps SET lookup=? WHERE id=?", (key, r["id"])).rowcount
        if not left:
            db.execute("DELETE FROM meta WHERE k=?", (SCOPE_OLD,))
        if n or not left:
            _changed(db)   # a review waiting since plans again (recheck also leaves another profile's out)
    repairs.tried(db, "labmap.scope", left)
    return n


def repair_state(db):
    """scope_old's (repairs.py)."""
    from . import repairs
    return repairs.state(db, {"labmap.scope": lambda: dbm.meta_get(db, SCOPE_OLD)})


def change(db, mid, target, who):
    """An admin's change, or Keep (the same target): checked from now on (#569)."""
    db.execute("UPDATE labmaps SET target=?, changed_by=?, changed_name=?, changed=?, checked=? WHERE id=?",
               (_enc_target(clean_target(target)), who["id"], who["username"], dbm.now(), dbm.now(), mid))
    _changed(db)


def remove(db, mid):
    db.execute("DELETE FROM labmaps WHERE id=?", (mid,))
    _changed(db)


# ---------------------------------------------------------------- a profile's own, on Settings and from Labs (#1097)
# Owners and editors see their profile's own matches (Settings → This person → Labs and ranges), and make, change and
# remove them there, or from a lab's chart (Same test as…). One rule wherever it's made, the same saved match as a
# review's: set_matches() matches the name as a lab reported it (each importer, unit and code it came with) to a test
# of the profile's, or keeps it as a test of its own (target None), for later imports, pulls and results typed in;
# and, asked to (move), re-files the results already saved under it: the series it covers (covered) are charted
# under that test from then on. A re-file is a change of the profile's (labmap_changes, schema version 48) applied
# as the records are put together (charted, records._assemble), never written into them: the records keep the name
# each import gave them, an import's Undo takes its own series away with it, and a change's Undo (undo) puts the
# matches back as they were and stops its re-filing, exactly. Removing a match leaves results where they're charted.

KEEP_FOR = 7 * 86400   # a change that re-filed nothing is kept this long, for its Undo, then forgotten


class Refused(ValueError):
    """A change that can't be made: a target that isn't one of the profile's tests, or an Undo of a match changed since."""


def refiled_as(db, pid):
    """{series id: the name it's charted under} of profile pid's re-filed series: every change's, the latest last."""
    out = {}
    for r in db.execute("SELECT value FROM labmap_changes WHERE profile_id=? AND series>0 ORDER BY id", (pid,)):
        for sid, name in (json.loads(crypto.dec(r["value"])).get("series") or {}).items():
            out[int(sid)] = name
    return out


def charted(db, pid, series=None):
    """{series id: the name it's charted under} of profile pid's series charted under a name other than the one their
    import gave them: those re-filed (refiled_as), and (#1695) those saved under a spelling lab-aliases.json learned
    since, beside the lab charted under another name (listed). series: the profile's saved series, as _series has
    them, when they're read already."""
    out = refiled_as(db, pid)
    out.update(listed(db, pid, out, series))
    return out


def listed(db, pid, shown, series=None):
    """(#1695) {series id: lab-aliases.json's name} for profile pid's lab series charted (as shown, else as saved) under
    a spelling the list learned after they could be saved under it (its "learned": "ALT (SGPT)" was a test of its own
    until #1695), where the profile charts that lab under another name too (ALT from another source): one test
    charted as two. The importers name such a series by the list's lab now; one saved before is charted with it as the
    records are put together, never written into them (what's stored keeps the name each import gave). Not one the
    person kept as a test of its own (a choice remembered for its name as reported, as as_reported keeps it for later
    imports, and any series re-filed under that name), a watch's metric or a visit's Vitals. A series alone under such
    a spelling stays as it is, as one under an older name does (charted_under: later imports of the lab join it,
    #1102), and so does any saved under a spelling the list knew already (a data file's "HGB" beside Hemoglobin: a
    match is the person's to make, Same test as…). series: as _series has them, else read."""
    learned, every, want = common.learned_alias(), common.lab_alias(), {}
    rows = [(sid, fmt, b, str(shown.get(sid, b["name"]))) for sid, _, fmt, b in (_series(db, pid) if series is None else series)
            if not b.get("watch") and b.get("panel") != "Vitals"]
    labs = collections.defaultdict(set)   # each listed lab: the names it's charted under
    for _, _, _, name in rows:
        if (canon := every.get(" ".join(name.split()).lower())):
            labs[canon].add(name)
    for sid, fmt, b, name in rows:
        canon = learned.get(" ".join(name.split()).lower())
        if canon and canon != name and labs[canon] - {name}:
            want[sid] = (fmt, b, name, canon)
    if not want or not db.execute("SELECT 1 FROM labmaps WHERE profile_id=? OR profile_id IS NULL LIMIT 1", (pid,)).fetchone():
        return {sid: canon for sid, (_, _, _, canon) in want.items()}
    by_fmt = collections.defaultdict(dict)
    for sid, (fmt, b, _, _) in want.items():
        by_fmt[fmt][sid] = (_reported(b), str(b.get("unit") or ""), series_loinc(b))
    kept = set()   # the names kept so, and with them any series re-filed under one
    for fmt, idents in by_fmt.items():
        kept |= {norm(want[sid][2]) for sid, m in remembered(db, pid, [fmt], idents).items() if m["target"] is None}
    return {sid: canon for sid, (_, _, name, canon) in want.items() if norm(name) not in kept}


def joined_names(db, pid):
    """(#1695) {a name charted no more: the lab it's charted as} for profile pid's series that listed charts as their
    lab ("ALT (SGPT)": "ALT"), the name with the most results first, for a setting saved under such a name to apply to
    its lab (settings.carried) and a share link's pick (share_links)."""
    series, shown = _series(db, pid), refiled_as(db, pid)
    joined = listed(db, pid, shown, series)
    if not joined:
        return {}
    counts = dict(db.execute("SELECT series_id, COUNT(*) FROM results WHERE profile_id=? GROUP BY series_id", (pid,)).fetchall())
    out, size = {}, collections.Counter()
    for sid, _, _, b in series:
        if sid in joined:
            name = str(shown.get(sid, b["name"]))
            out.setdefault(name, joined[sid])
            size[name] += counts.get(sid, 0) + len(b.get("txt") or [])
    return {n: out[n] for n in sorted(out, key=lambda n: (-size[n], n))}   # (the most results first: two names of one lab)


def follow_rebuild(db, pid, old_imports, iid):
    """(#1190) After a rebuild of the setup build (profiles.import_dataset, origin "build"), inside its transaction,
    before old_imports (the build's before) are dropped: a re-file of one of their series follows to the series of new
    import iid that is the same lab (its importer, its name as reported, its unit and code), as the build's corrections
    follow its events (edits.follow_rebuild), so a lab put under another test stays there and its change's Undo still
    stops it. Returns how many changes moved."""
    olds = set(old_imports or ())
    if not olds:
        return 0
    ident = lambda fmt, b: (fmt, norm(_reported(b)), str(b.get("unit") or ""), series_loinc(b))   # noqa: E731
    new, was = collections.defaultdict(list), {}
    for sid, i, fmt, b in _series(db, pid):
        if i == iid:
            new[ident(fmt, b)].append(sid)
        elif i in olds:
            was[sid] = ident(fmt, b)
    moved = 0
    for r in db.execute("SELECT id, value FROM labmap_changes WHERE profile_id=? AND series>0", (pid,)).fetchall():
        v = json.loads(crypto.dec(r["value"]))
        have, out = v.get("series") or {}, {}
        for sid, name in have.items():
            to = new.get(was.get(int(sid)))
            out.update({str(x): name for x in to} if to else {sid: name})
        if out != have:
            db.execute("UPDATE labmap_changes SET series=?, value=? WHERE id=?",
                       (len(out), crypto.enc(json.dumps({**v, "series": out}, ensure_ascii=False)), r["id"]))
            moved += 1
    return moved


def _series(db, pid):
    """The profile's saved series: [(series id, import id, its importer, its body)]."""
    out = []
    for r in db.execute("""SELECT s.id, s.import_id, s.body, i.format FROM series s JOIN imports i ON i.id = s.import_id
                           WHERE s.profile_id=? ORDER BY s.id""", (pid,)):
        try:
            b = json.loads(crypto.dec(r["body"]))
        except (ValueError, TypeError):
            continue
        if (b := series_body(b)) is not None:   # (#1549) an export's series: the importer it came from (records.store)
            out.append((r["id"], r["import_id"], b.get(SRC_FMT) or r["format"], b))
    return out


def _reported(b):
    """A saved series' name as its lab reported it: kept beside the name a match gave it (apply, #1097)."""
    return str(b.get("reported") or b.get("name") or "")


def covered(db, pid, rows, series=None):
    """{labmaps id: [series id]}: the profile's saved series each of these matches (labmaps rows, profile pid's own)
    is for: those its importer reported with its name, unit and code; and, saved before the name as reported was
    kept beside a matched one, those the match's own import saved under its test."""
    series = _series(db, pid) if series is None else series
    by, legacy = {r["lookup"]: r["id"] for r in rows}, {}
    for r in rows:
        if r["target"] and r["import_id"]:
            src = json.loads(crypto.dec(r["source"]))
            legacy[(r["import_id"], lookup(r["importer"], crypto.dec(r["target"]), src.get("unit"), src.get("loinc"), pid))] = r["id"]
    out = {r["id"]: [] for r in rows}
    for sid, iid, fmt, b in series:
        mid = by.get(lookup(fmt, _reported(b), b.get("unit"), series_loinc(b), pid))
        if mid is None and "reported" not in b and legacy:
            mid = legacy.get((iid, lookup(fmt, b["name"], b.get("unit"), series_loinc(b), pid)))
        if mid is not None:
            out[mid].append(sid)
    return out


def own(db, pid):
    """Profile pid's own matches, listing's, each with how many saved results ("results") from how many imports
    ("imports") it covers."""
    rows = db.execute("SELECT * FROM labmaps WHERE profile_id=?", (pid,)).fetchall()
    series = _series(db, pid)
    cov, of = covered(db, pid, rows, series), {sid: (iid, b) for sid, iid, _, b in series}
    n = {r[0]: r[1] for r in db.execute("SELECT series_id, COUNT(*) FROM results WHERE profile_id=? GROUP BY series_id", (pid,))}
    out = []
    for m in listing(db, pid):
        sids = cov.get(m["id"], [])
        out.append({**m, "results": sum(n.get(s, 0) + len(of[s][1].get("txt") or []) for s in sids),
                    "imports": len({of[s][0] for s in sids})})
    return out


def every_filing(db, pid):
    """(#1114) The ids of the matches for every profile that file profile pid's own saved results: each one its
    importer reported with that match's name, unit and code. All a member who isn't an admin is shown of them, so no
    test name from another profile's records reaches them."""
    keys = {r["lookup"]: r["id"] for r in db.execute("SELECT id, lookup FROM labmaps WHERE profile_id IS NULL")}
    if not keys:
        return set()
    return {keys[k] for k in (lookup(fmt, _reported(b), b.get("unit"), series_loinc(b)) for _, _, fmt, b in _series(db, pid)) if k in keys}


def tests(db, pid):
    """The profile's tests as charted, for a match's picker: [{"name", "unit"}], by name."""
    return [{"name": n, "unit": v["unit"]} for n, v in sorted(profile_series(db, pid).items(), key=lambda x: x[0].lower())]


def charted_as(db, pid, name):
    """The identities (importer, name as reported, unit, code) of the profile's series charted under name."""
    shown, out = charted(db, pid), {}
    name = " ".join(str(name or "").split())
    for sid, _, fmt, b in _series(db, pid):
        if " ".join(shown.get(sid, b["name"]).split()) == name:
            ident = (fmt, _reported(b), str(b.get("unit") or ""), series_loinc(b))
            out.setdefault(lookup(*ident, pid), ident)
    return list(out.values())


def set_matches(db, pid, idents, target, who, move=True, kept=False):
    """The one way a profile's match is made or changed outside a review (Add, Change, Keep as its own test, and Same
    test as… on Labs), inside a transaction: each identity (importer, name as reported, unit, code) matched to target,
    one of the profile's tests, or kept as a test of its own (None; so is a name matched to itself), checked (#569),
    for later imports. move: its saved results re-filed under it too. -> {"change", "matches": [ids], "series",
    "results"}. Raises Refused for a target that isn't one of the profile's tests (unless kept: Keep, a match to
    check kept as it is)."""
    target = clean_target(target)
    if target is not None and not kept and target not in {t["name"] for t in tests(db, pid)}:
        raise Refused(f"“{target}” isn't one of this profile's tests. Pick one from the list.")
    now, before, ids, seen = dbm.now(), [], [], set()
    probe = []   # each match as it was (or will be), for the series it covers: before its target changes (covered's legacy)
    for imp, name, unit, code in idents:
        key = lookup(imp, name, unit, code, pid)
        if key in seen:
            continue
        seen.add(key)
        to = None if target is None or target == " ".join(str(name).split()) else target
        r = db.execute("SELECT * FROM labmaps WHERE lookup=?", (key,)).fetchone()
        before.append(_snap(r) if r else {"lookup": key})
        probe.append({"id": key, "lookup": key, "importer": imp, "target": r["target"] if r else None,
                      "import_id": r["import_id"] if r else None, "source": r["source"] if r else None, "name": name, "to": to})
        if r:
            db.execute("UPDATE labmaps SET target=?, changed_by=?, changed_name=?, changed=?, checked=? WHERE id=?",
                       (_enc_target(to), who["id"], who["username"], now, now, r["id"]))
            ids.append(r["id"])
        else:
            ids.append(db.execute("""INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, checked, profile_id)
                                     VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                  (key, imp, crypto.enc(json.dumps({"name": name, "unit": unit, "loinc": code}, ensure_ascii=False)),
                                   _enc_target(to), who["id"], who["username"], now, now, pid)).lastrowid)
    moved, results = {}, 0
    if move and probe:
        series = _series(db, pid)
        body, cov = {sid: b for sid, _, _, b in series}, covered(db, pid, probe, series)
        for p in probe:
            for sid in cov[p["id"]]:   # kept as its own: the name as reported (the match's, for one saved before it was kept)
                own_name = _reported(body[sid]) if norm(_reported(body[sid])) == norm(p["name"]) else p["name"]
                moved[sid] = p["to"] or own_name
        if moved:
            marks = ",".join("?" * len(moved))
            results = db.execute(f"SELECT COUNT(*) FROM results WHERE profile_id=? AND series_id IN ({marks})", (pid, *moved)).fetchone()[0]
            results += sum(len(body[s].get("txt") or []) for s in moved)
    cid = _record(db, pid, who, before, moved)
    return {"change": cid, "matches": ids, "series": len(moved), "results": results}


def remove_own(db, pid, mid, who):
    """Forget profile pid's own match mid, inside a transaction: the next import with that name asks again, and its
    saved results stay where they're charted. -> the change, for its Undo; None if there's no such match."""
    r = db.execute("SELECT * FROM labmaps WHERE id=? AND profile_id=?", (mid, pid)).fetchone()
    if r is None:
        return None
    db.execute("DELETE FROM labmaps WHERE id=?", (mid,))
    return _record(db, pid, who, [_snap(r)], {})


def ident(b):
    """(source key or None, name, unit) of a series' body as saved: what an export's re-filed lab is found by."""
    return b.get("key") if isinstance(b.get("key"), str) else None, b["name"], str(b.get("unit") or "")


def for_export(db, pid):
    """Profile pid's own matches and its re-filed series, for Export everything's "corrections" (export.corrections):
    ({"labmaps": [{importer, name, unit, loinc, target, checked, at, by}], "refiled": [{key, name, unit, as}]}): each
    series charted under another test found by its source key and the name and unit it's saved with, as an export loaded
    elsewhere saves them again (the series' ids are this install's)."""
    out = {"labmaps": [], "refiled": []}
    for r in db.execute("SELECT * FROM labmaps WHERE profile_id=? ORDER BY id", (pid,)):
        m = _row(r)
        out["labmaps"].append({"importer": m["importer"], "name": m["name"], "unit": m["unit"], "loinc": m["loinc"],
                               "target": m["target"], "checked": r["checked"] is not None, "at": m["created"], "by": m["created_by"]})
    shown, seen = refiled_as(db, pid), set()   # (the person's re-files: the list's names are worked out where the export is loaded, #1695)
    for sid, _, _, b in _series(db, pid) if shown else ():
        x = (b.get("key") if isinstance(b.get("key"), str) else None, b["name"], str(b.get("unit") or ""), shown.get(sid))
        if x[3] is not None and x[3] != b["name"] and x not in seen:
            seen.add(x)
            out["refiled"].append(dict(zip(("key", "name", "unit", "as"), x)))
    return {k: v for k, v in out.items() if v}


def check_export(data):
    """An export's matches and re-files (for_export's), checked: ([(importer, name, unit, loinc, target, checked, at,
    by)], [(key, name, unit, as)]). Raises ValueError for one that can't be loaded."""
    fix = (data.get("corrections") or {}) if isinstance(data, dict) else {}
    text = lambda v, n=4000, empty=False: v if isinstance(v, str) and (empty or v.strip()) and len(v) <= n else _bad()  # noqa: E731
    maps, refiled = [], []
    for n, x in enumerate(fix.get("labmaps") or [] if isinstance(fix, dict) else []):
        try:
            if not isinstance(x, dict):
                _bad()
            maps.append((text(x.get("importer"), 80), text(x.get("name")), text(x.get("unit") or "", 200, True),
                         text(x.get("loinc") or "", 80, True), None if x.get("target") is None else text(x["target"], NAME_MAX),
                         bool(x.get("checked")), clock.stamp(x.get("at")),
                         x["by"][:200] if isinstance(x.get("by"), str) and x["by"].strip() else None))
        except ValueError:
            raise ValueError(f"The export's lab name match {n + 1} can't be loaded: it isn't one Sanguity writes.") from None
    for n, x in enumerate(fix.get("refiled") or [] if isinstance(fix, dict) else []):
        try:
            if not isinstance(x, dict):
                _bad()
            refiled.append((None if x.get("key") is None else text(x["key"]), text(x.get("name")), text(x.get("unit") or "", 200, True),
                            text(x.get("as"), NAME_MAX)))
        except ValueError:
            raise ValueError(f"The export's re-filed lab {n + 1} can't be loaded: it isn't one Sanguity writes.") from None
    return maps, refiled


def _bad():
    raise ValueError


def from_export(db, pid, data):
    """An export's matches and re-files put back in profile pid (export.restore, and again once its records are saved,
    jobs.py: a series re-filed is found among them), inside the transaction that loads it. The profile's own are left
    as they are: a match of the same name, unit, code and source, and a series it charts already under another test.
    Returns how many matches were added."""
    maps, refiled = check_export(data)
    n = 0
    for imp, name, unit, code, target, checked, at, by in maps:
        n += db.execute("""INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, checked, profile_id)
                           VALUES(?, ?, ?, ?, NULL, ?, ?, ?, ?) ON CONFLICT(lookup) DO NOTHING""",
                        (lookup(imp, name, unit, code, pid), imp, crypto.enc(json.dumps({"name": name, "unit": unit, "loinc": code}, ensure_ascii=False)),
                         _enc_target(target), by or "export", at or dbm.now(), dbm.now() if checked else None, pid)).rowcount
    want = {(key, name, unit): to for key, name, unit, to in refiled}
    if want:
        shown, moved = refiled_as(db, pid), {}
        for sid, _, _, b in _series(db, pid):
            to = want.get(ident(b))
            if to is not None and sid not in shown:
                moved[sid] = to
        if moved:
            _record(db, pid, None, [], moved)
    if n:
        _changed(db)
    return n


_LOOSE = ("used",)   # what may change after a change without its Undo being refused: marked used by an import since


def _snap(r):
    """A labmaps row as kept in a change: its name and target opened (sealed again with the change's value, so a
    rotation of the data key, which seals labmaps' anew, leaves an Undo able to put it back)."""
    out = dict(r)
    out["source"], out["target"] = crypto.dec(r["source"]), crypto.dec(r["target"]) if r["target"] else None
    return out


def _state(r):
    return None if r is None else {k: v for k, v in _snap(r).items() if k not in _LOOSE}


def _record(db, pid, who, before, moved):
    after = [_state(db.execute("SELECT * FROM labmaps WHERE lookup=?", (b["lookup"],)).fetchone()) or {"lookup": b["lookup"], "gone": True}
             for b in before]
    now = dbm.now()
    cid = db.execute("INSERT INTO labmap_changes(profile_id, series, value, created_by, at) VALUES(?, ?, ?, ?, ?)",
                     (pid, len(moved), crypto.enc(json.dumps({"series": {str(k): v for k, v in moved.items()}, "before": before,
                                                              "after": after}, ensure_ascii=False)),
                      who["id"] if who else None, now)).lastrowid
    db.execute("DELETE FROM labmap_changes WHERE profile_id=? AND series=0 AND at<?", (pid, now - KEEP_FOR))
    _settled(db, pid)
    return cid


def every_before(db, mid):
    """(#1114) A match for every profile as it is, for every_record, before an admin changes or removes it."""
    return [_state(db.execute("SELECT * FROM labmaps WHERE id=? AND profile_id IS NULL", (mid,)).fetchone())]


def every_record(db, pid, who, before):
    """(#1114) An admin's change to a match for every profile, made from profile pid's card: kept with pid's changes
    for that card's Undo, marked every (so neither Undo takes the other's: undo). Returns its id."""
    after = [_state(db.execute("SELECT * FROM labmaps WHERE lookup=?", (b["lookup"],)).fetchone()) or {"lookup": b["lookup"], "gone": True}
             for b in before]
    now = dbm.now()
    cid = db.execute("INSERT INTO labmap_changes(profile_id, series, value, created_by, at) VALUES(?, 0, ?, ?, ?)",
                     (pid, crypto.enc(json.dumps({"series": {}, "before": before, "after": after, "every": True}, ensure_ascii=False)),
                      who["id"], now)).lastrowid
    db.execute("DELETE FROM labmap_changes WHERE profile_id=? AND series=0 AND at<?", (pid, now - KEEP_FOR))
    return cid


def _settled(db, pid):
    from . import records
    _changed(db)             # a review waiting since plans again (#583)
    records._bump(db, pid)   # the records as charted changed


def undo(db, pid, cid, every=False):
    """Undo profile pid's change cid, inside a transaction: its matches as they were before it, its results charted
    where they were. Raises LookupError if there's no such change, Refused if a match it left has been changed since
    (by another change, an import's review or its Undo). every: an admin's change to a match for every profile, made
    from pid's card (every_record, #1114), the only kind it undoes then and never without it; for those it returns
    the match as it was put back, {"name", "importer", "target"}."""
    r = db.execute("SELECT value FROM labmap_changes WHERE id=? AND profile_id=?", (cid, pid)).fetchone()
    if r is None:
        raise LookupError(cid)
    v = json.loads(crypto.dec(r["value"]))
    if bool(v.get("every")) != every:
        raise LookupError(cid)
    for a in v["after"]:
        now = _state(db.execute("SELECT * FROM labmaps WHERE lookup=?", (a["lookup"],)).fetchone())
        if (now is None) != bool(a.get("gone")) or (now is not None and now != a):
            raise Refused("Not undone: this match was changed since. Look at it again.")
    for b in v["before"]:
        db.execute("DELETE FROM labmaps WHERE lookup=?", (b["lookup"],))
        if "id" in b:
            if db.execute("SELECT 1 FROM labmaps WHERE id=?", (b["id"],)).fetchone():
                b = {k: x for k, x in b.items() if k != "id"}
            if b.get("import_id") and not db.execute("SELECT 1 FROM imports WHERE id=?", (b["import_id"],)).fetchone():
                b = {**b, "import_id": None}   # (its import undone since)
            b = {**b, "source": crypto.enc(b["source"]), "target": _enc_target(b["target"])}
            cols = list(b)
            db.execute(f"INSERT INTO labmaps({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", [b[c] for c in cols])
    db.execute("DELETE FROM labmap_changes WHERE id=?", (cid,))
    _settled(db, pid)
    if every:
        b = v["before"][0]
        return {"name": json.loads(b["source"]).get("name"), "importer": b["importer"], "target": b["target"]}
