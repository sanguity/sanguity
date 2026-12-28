"""The problem list as one reading (#1373): what the records say about a person's allergies and conditions.

Reads the `problems` of the person's data (the rows the importers keep: type, name, status, date, src, and for an
allergy its substance, reactions, severity, criticality, code). Used by the emergency card's suggestions
(server/emergency.py) and, later, the visit summary. A status is printed as the record words it: no label is
invented and nothing is judged. Malformed rows are skipped, never raised. Standard library only.
"""
import re

# SNOMED CT's codes for none known, each in words for a record whose own don't say it (the Overview's ovNoneKnown too)
NKA_CODES = {"716186003": "No known allergies", "409137002": "No known drug allergies", "429625007": "No known food allergies",
             "428607008": "No known environmental allergies"}
_WRONG = re.compile(r"^(refuted|entered[ -]in[ -]error)$", re.I)
_ENDED = re.compile(r"^(resolved|inactive)$", re.I)


def _text(v):
    return " ".join(str(v or "").split())


# how bad an allergy's recorded severity or criticality says it is, by the words it contains: FHIR's, C-CDA's ("Life
# threatening severity"), SNOMED's ("Severe (severity modifier)") and those people use for them
_SEVERITY = ((7, r"fatal|lethal"), (6, r"life[\s-]*threat"), (5, r"severe|serious|high"), (3, r"moderate|medium"), (1, r"mild|minor|low"))
_CRITICALITY = ((2, r"high|crith"), (1, r"low|critl"))
_SEVERE = 5
_NOT = re.compile(r"\b(?:non|not|no|never|without)\b", re.I)
_NO_WORD = re.compile(r"^(?:unknown|unable to (?:assess|determine)|critu|unspecified|undetermined|not (?:known|recorded|specified|assessed|available|applicable)|"
                      r"no information|none|other|n/?a)$", re.I)   # says nothing of how bad
_TAG = re.compile(r"\s*\((?:severity modifier|qualifier value|finding|disorder)\)\s*$", re.I)


def plain(words):
    """A severity's or criticality's words without what the code lists add: "Severe (severity modifier)" and "Severe
    severity" are "Severe", "High criticality" and "CRITH" "High"."""
    w = _text(_TAG.sub("", words))
    w = {"crith": "High", "critl": "Low", "critu": "Unable to assess"}.get(w.casefold(), w)
    return _text(re.sub(r"\b(?:severity|criticality|reaction)\b", "", w, flags=re.I)) or w


def _grade(words, grades):
    """How bad the words say it is; between two ("moderate to severe") just under the worse. 0: they give no grade."""
    w = plain(words)
    got = [] if _NOT.search(w) else [g for g, rx in grades if re.search(rf"\b(?:{rx})", w, re.I)]
    return max(got, default=0) - (0.5 if len(got) > 1 else 0)


def grave(severity):
    """Whether a severity's words say severe or worse."""
    return _grade(severity, _SEVERITY) >= _SEVERE


def high(criticality):
    """Whether a criticality's words say high."""
    return _grade(criticality, _CRITICALITY) >= 2


def unranked(said, words):
    """Whether words, among those records give ([[words, sources]], "said" of allergies), say how bad it is in a way that
    can't be put in order beside the first's."""
    grade = lambda w: _grade(w, _SEVERITY) or _grade(w, _CRITICALITY)   # noqa: E731
    return bool(grade(said[0][0]) and not grade(words) and not _NO_WORD.match(plain(words).replace("-", " ")))


def ended_words(a):
    """"also recorded as resolved (Hospital B)", for an allergy other records say has ended; else ""."""
    return ("also recorded as " + ", ".join(w + (f" ({', '.join(srcs)})" if srcs else "") for w, srcs in a["ended"])) if a.get("ended") else ""


def _worst(said, grades):
    """What records say of one thing [(words, date, source)], as [[words, sources]], the worst first, each once; the
    sources newest first."""
    out = {}
    for words, _, src in sorted(said, key=lambda x: x[1], reverse=True):
        srcs = out.setdefault(plain(words).replace("-", " ").casefold(), [words, []])[1]
        if src and src not in srcs:
            srcs.append(src)
    return sorted(out.values(), key=lambda x: (-_grade(x[0], grades), bool(_NO_WORD.match(plain(x[0]).replace("-", " ")))))


def _allergy_name(p):
    return _text(p.get("substance")) or re.sub(r"^Allergy:\s*", "", _text(p.get("name")))


# words that say only that none is known, of all kinds or of some, each part of them read alone: "NKDA (No known drug
# allergies)", "No known food or drug allergies", "No known allergies to medications". Anything more may name one
_KIND = r"(?:drug|medication|medicine|food|environmental|medicinal|medical|latex|seasonal|contrast|insect)s?"
_KINDS = rf"{_KIND}(?:(?:, {_KIND})*,? (?:or|and|&) {_KIND}|(?: ?/ ?{_KIND})+)?"   # (a comma only in a list that ends in "or": "drug, latex allergy" may be one)
_WHAT = r"(?:allerg(?:y|ies)|intolerances?|sensitivit(?:y|ies)|adverse reactions?)"
_NONE_SAID = re.compile(rf"nk[df]?a(?:(?:, ?| ?/ ?| and )nk[df]?a)*|no(?: known| current| active| reported| recorded| documented){{0,3}}(?: {_KINDS})? {_WHAT}(?:(?: (?:or|and|&) | ?/ ?){_WHAT})?"
                        rf"(?: to (?:any )?{_KINDS})?(?: (?:on file|on record|known|reported|recorded|documented|at this time))?", re.I)
_NKA = re.compile(r"(?:no known|nka\b|nkda\b|no allerg)", re.I)   # how one starts, where _NONE_SAID is of all its parts
_BESIDE = re.compile(r"situation|finding|confirmed|verified", re.I)   # (says nothing by itself)
# (#2140) other words that state none is known: NKFA, "None known", "No drug allergies", those of SNOMED CT's codes, also after a label. Those that say only
# that nobody wrote or said one ("None recorded", "Allergies: no allergies reported", "Denies allergies") are listed: what stood beside them may be lost
_BROAD = r"(?:drug|medication|medicine|food|environmental)s?"
_BROADS = rf"{_BROAD}(?:(?:, {_BROAD})*,? (?:or|and|&) {_BROAD}| ?/ ?{_BROAD})?"
_ALLERGY = r"allerg(?:y|ies)(?:(?: (?:or|and|&) | ?/ ?)intolerances?)?"
_NONE_KNOWN = re.compile(r"none known", re.I)
_STATED = re.compile(rf"nk[df]?a(?:(?:, ?| ?/ ?| and )nk[df]?a)*|no known(?: history of)?(?: (?:{_KINDS}|animal|hevea brasiliensis latex))? {_ALLERGY}(?: to (?:any )?{_BROADS})?"
                     rf"|no(?: {_BROADS})? allerg(?:y|ies)|none known", re.I)
_LABEL = re.compile(rf"(?:known )?(?:{_BROADS} )?{_ALLERGY} ?: ?(?=\S)", re.I)   # "Allergies: none known", "Drug allergies: NKDA"
_LETTERS = re.compile(r"\bn\. ?k\. ?(?:([df])\. ?)?a\b\.?", re.I)   # N.K.D.A.
_PARTS = re.compile(r"[.;:()\[\]–—]| - ")
_NO_NAME = re.compile(r"\W*(?:none(?: known)?|allerg(?:y|ies)|not on file|unknown|n/?a)?\W*", re.I)


def _no_name(words):
    """Whether these words name nothing ("None", "Allergies", ""). Over 200 characters: no, unread, as a long one is slow."""
    return len(words) <= 200 and bool(_NO_NAME.fullmatch(words))


def _spelled(words):
    """Words with N.K.D.A. and the like as NKDA."""
    return _LETTERS.sub(lambda m: f"nk{m[1] or ''}a", words)


def _all_none(words, none):
    """The parts of words that say none is known by the pattern none, [] where any of them says anything else. "Confirmed" and the
    like count only straight after one that does ("NKDA (confirmed)"): first, or after a label, they may be of an allergy."""
    out, said = [], False   # said: the part before does
    for x in (x for part in _PARTS.split(words) if (x := part.strip(" ,"))):
        now = bool(none.fullmatch(x))
        if not now and not (said and _BESIDE.fullmatch(x)):
            return []
        out += [x] if now else []
        said = now
    return out


def _none_parts(words):
    """The parts of words that state that no allergy is known, [] where any of them says more, or none states that. A label's
    kind is its value's too: "Drug allergies: NKFA" isn't one."""
    if len(words) > 200:
        return []
    words = " ".join(words.split())
    if _NKA.match(words) and (out := _all_none(words, _NONE_SAID)):
        return out
    words, of = _spelled(words), None
    if label := _LABEL.match(words):
        words, of = words[label.end():], _kinds(label[0])
    out = _all_none(words, _STATED)
    return [] if of and out and _kinds(out[0]) != of and not _NONE_KNOWN.fullmatch(out[0]) else out


def _reacted(p):
    """Whether an allergy record gives a reaction, which "None" and the like aren't."""
    return any(not _no_name(_text(r)) for r in reactions(p))


def _graded(p):
    """(#2140) Whether an allergy record says how bad it is, which one of none known has no reason to: a severity, or a high criticality."""
    severity = plain(_text(p.get("severity"))).replace("-", " ")
    return bool(severity) and not _NO_WORD.match(severity) or high(_text(p.get("criticality")))


# (#2140) SNOMED CT's other codes for none known (its older one for any, latex, animals, insects): they name no allergy either
_NONE_CODES = {*NKA_CODES, "160244002", "716184000", "1003774007", "716220001", "428197003"}
# the code systems, by name, address or OID, that name drugs, foods, substances or diagnoses; a portal's own ids are in none of them
_NAMING = re.compile(r"snomed|rxnorm|\b(?:ndc|atc|unii|fdb|cvx|air|sct)\b|whocc|fdasis|\bndf-?rt|\bmed-?rt|first ?data ?bank|medi-?span|multum|\bicd|"
                     r"(?<![\d.])2\.16\.840\.1\.113883\.(?:6\.|12\.292\b|4\.9\b|3\.26\.1\b)", re.I)
_SNOMED = re.compile(r"snomed|(?<![\d.])2\.16\.840\.1\.113883\.6\.96\b", re.I)


def names_something(code, system):
    """Whether a code beside a record's words names an allergy: one of a system of drugs, foods or substances that isn't SNOMED CT's for none known."""
    system = _text(system)
    return bool(_text(code) and _NAMING.search(system)) and not (_text(code) in _NONE_CODES and _SNOMED.search(system))


def says_more(words):
    """Whether words beside a record of none known (a note, a reaction) say anything but that, or nothing."""
    return not _no_name(words := _text(words)) and not _none_parts(words)


def _beside(p):
    """Whether an allergy record says more than its substance does: in a note, a reaction not in the list, or a name that isn't the substance's."""
    told = [p.get(k) for k in ("note", "notes", "comment", "comments", "description", "reaction")]
    if not isinstance(p.get("reactions"), (list, str)):
        told.append(p.get("reactions"))
    name = re.sub(r"^Allergy:\s*", "", _text(p.get("name")))
    if rs := ", ".join(_text(r) for r in reactions(p)):
        name = name.removesuffix(f" ({rs})")
    if name.casefold() != _text(p.get("substance")).casefold():
        told.append(name)
    return any(says_more(x) for t in told for x in (t if isinstance(t, list) else [t]))


def _says_none(p):
    """The words of a record that says only that no allergies are known, or "". One whose words say more ("No known drug
    allergies except penicillin"), or that gives a reaction, a severity, a note or the code of a substance, is an
    allergy's, listed in its own words: a line too many is the smaller fault."""
    name, code = _allergy_name(p), NKA_CODES.get(str(p.get("code") or ""), "")
    if _reacted(p) or _graded(p) or names_something(p.get("code"), p.get("system")) or _beside(p):
        return ""
    if code and (_no_name(name) or name.casefold() == "nkfa" and _none_kind(code) == "food"):   # (the letters few know, in words)
        return code
    return name if _none_parts(name) else code if code and len(name) <= 200 and _all_none(name, _NONE_SAID) else ""


def marked(rows):
    """The problem list's rows for the page: each allergy's whose words or code say that none is known with "noneKnown", whether
    it says only that (#2140). Any other has none, whatever a file gave it."""
    out = []
    for p in rows:
        if isinstance(p, dict) and p.get("type") == "Allergy":
            p = {k: v for k, v in p.items() if k != "noneKnown"}
            none = bool(_says_none(p))
            if none or _none_parts(_allergy_name(p)) or str(p.get("code") or "") in NKA_CODES:
                p["noneKnown"] = none
        out.append(p)
    return out


def _kinds(words):
    """The kinds of allergy words name: food, drug, environment."""
    return [k for k, rx in (("food", r"food|nkfa"), ("drug", r"drug|medic|nkda"), ("environment", r"environment")) if re.search(rf"\b(?:{rx})", words, re.I)]


def _none_kind(words):
    """What a record of none known is of, so that two of one kind are one line: food, drug, environment, all; else its words."""
    words = _spelled(words)
    kinds = _kinds(words)
    if len(kinds) == 1:
        return kinds[0]
    return "all" if re.match(r"(?:no known allerg\w*|no allerg\w*|nka)[^a-z]*$", words, re.I) else words.casefold()


_NONE_ALONE = re.compile(r"nka|nkda|nkfa|no(?: known)? (?:(?:drug|medication|medicine|food|environmental) )?allerg(?:y|ies)", re.I)


def none_code(p):
    """The SNOMED CT code (NKA_CODES) for an allergy record whose whole words say none is known, of all kinds or of one;
    None where they say anything else or more ("No known drug allergies except penicillin"), or the record was taken back.
    Of the record alone: has_allergy says whether others disagree."""
    words = _allergy_name(p)
    parts = _says_none(p) and _none_parts(words)
    if not parts or not all(_NONE_ALONE.fullmatch(x) for x in parts) or _WRONG.match(_text(p.get("status"))):
        return None
    return {"all": "716186003", "drug": "409137002", "food": "429625007", "environment": "428607008"}.get(_none_kind(words))


def has_allergy(data):
    """Whether any record that isn't ended or taken back may be of an allergy: an allergy record that doesn't only say none
    is known, or a condition named as one ("Allergy to penicillin")."""
    return any(isinstance(p, dict) and not _WRONG.match(_text(p.get("status"))) and not _ENDED.match(_text(p.get("status")))
               and (p.get("type") == "Allergy" or "allerg" in _text(p.get("name")).lower())
               and not _says_none(p) for p in (data or {}).get("problems") or [])


def none_known(data):
    """What the records say there are no known allergies of, [(words, [sources])]: one for each kind (_none_kind)."""
    out = {}
    for p in (data or {}).get("problems") or []:
        if isinstance(p, dict) and p.get("type") == "Allergy" and not _WRONG.match(_text(p.get("status"))) and not _ENDED.match(_text(p.get("status"))) \
                and (words := _says_none(p)):
            srcs = out.setdefault(_none_kind(words), (words, []))[1]
            if (src := _text(p.get("src"))) and src not in srcs:
                srcs.append(src)
    return list(out.values())


def reactions(p):
    """An allergy's reactions as a list: a text alone, as a file once saved may have it, is one; any other kind, none."""
    told = p.get("reactions")
    return told if isinstance(told, list) else [told] if isinstance(told, str) and told.strip() else []


def allergies(data):
    """(allergies [{name, reactions, severity, criticality, date, src}], the words of the records saying there are none or
    "" (none_known; "No known food allergies (as recorded by Clinic A); NKDA"), the last one's sources or "").

    One row per substance, its reactions together, the newest record's date, and the worst severity and criticality any
    record gives, with the source that gives them (the newest record's where none gives either). Where records disagree
    on one, "said" has every word given, {"severity" or "criticality": [[words, [sources]]]}, the worst first, so none is
    lost. One whose records are all resolved or inactive is left out; beside one that isn't, theirs count as well, and
    "ended" has what they say, [[status, [sources]]]. Sorted by name."""
    seen = {}
    rows = [p for p in (data or {}).get("problems") or [] if isinstance(p, dict) and p.get("type") == "Allergy" and not _WRONG.match(_text(p.get("status")))]
    ended = lambda p: bool(_ENDED.match(_text(p.get("status"))))   # noqa: E731
    for p in sorted(rows, key=ended):
        if _says_none(p):
            continue
        name, src = _allergy_name(p), _text(p.get("src"))
        if not name or (ended(p) and name.lower() not in seen):
            continue
        a = seen.setdefault(name.lower(), {"name": name, "reactions": [], "severity": "", "criticality": "", "date": "", "src": "", "_said": {"severity": [], "criticality": []}})
        for r in reactions(p):
            r = _text(r)
            if r and r.lower() not in (x.lower() for x in a["reactions"]):
                a["reactions"].append(r)
        d = str(p.get("date") or "")[:10]
        for k, words in a["_said"].items():
            if _text(p.get(k)):
                words.append((_text(p.get(k)), d, src))
        if ended(p):
            status = _text(p.get("status")).lower()
            srcs = a.setdefault("ended", {}).setdefault(status, [status, []])[1]
            if src and src not in srcs:
                srcs.append(src)
            continue
        if d > a["date"]:
            a["date"], a["src"] = d, src or a["src"]
        a["src"] = a["src"] or src
    for a in seen.values():
        if "ended" in a:
            a["ended"] = list(a["ended"].values())
        given = a.pop("_said")
        given = {k: _worst(given[k], g) for k, g in (("severity", _SEVERITY), ("criticality", _CRITICALITY)) if given[k]}
        for k, words in given.items():
            a[k] = words[0][0]
        # (one that can't be ranked beside the worst may be worse: its source is named too)
        a["src"] = ", ".join(dict.fromkeys(srcs[0] for words in given.values() for i, (w, srcs) in enumerate(words)
                                           if srcs and (not i or unranked(words, w)))) or a["src"]
        if several := {k: words for k, words in given.items() if len(words) > 1}:
            a["said"] = several
    # (the last one's source is told apart: summary.allergy_none says it, as with one)
    none = none_known(data)
    nka = "; ".join(w if i == len(none) else w + (f" (as recorded by {', '.join(srcs)})" if srcs else " (as recorded)") for i, (w, srcs) in enumerate(none, 1))
    return sorted(seen.values(), key=lambda a: a["name"].lower()), nka, ", ".join(none[-1][1]) if none else ""


_LEFT_OUT = ("entered in error", "refuted")
_CURRENT = ("active", "recurrence", "relapse", "")


def _status(p):
    """A status compared after normalising: case, hyphens and spaces aside; None, a number or junk never raises."""
    return _text(p.get("status")).replace("-", " ").casefold()


def conditions(data):
    """Every condition the records list [{name, status, since, source, active}], current ones first, then by name.

    Merged by name (case and spacing aside, the first spelling kept). `status` is the records' status as recorded ("" when
    none gave one); where they disagree, each with the sources that give it, the current ones first: "Active (Clinic A),
    Resolved (Clinic B)". None is taken over another: a record's date is when the condition began, not when it was
    recorded, so which is newest can't be told. It's current (`active`) where any record says so, or none gives a status
    (the designer's call); one with no status beside others that give one says nothing. `since` is the earliest date given
    (YYYY, YYYY-MM or YYYY-MM-DD, as recorded), `source` the distinct sources in the order seen, joined ", ". A record
    entered in error or refuted, an allergy and a row with no name are left out. The words are the record's, never a label
    of ours."""
    rows = (data or {}).get("problems") if isinstance(data, dict) else None
    seen = {}

    def add(sources, src):
        if src and src.casefold() not in (s.casefold() for s in sources):
            sources.append(src)
    for p in rows if isinstance(rows, list) else []:
        if not isinstance(p, dict) or p.get("type") == "Allergy" or not _text(p.get("name")):
            continue
        state = _status(p)
        if state in _LEFT_OUT:
            continue
        name, date, src = _text(p.get("name")), str(p.get("date") or "")[:10], _text(p.get("src"))
        c = seen.setdefault(name.casefold(), {"name": name, "since": date, "source": [], "said": {}})
        if date and (not c["since"] or date < c["since"]):
            c["since"] = date
        add(c["source"], src)
        if state:
            add(c["said"].setdefault(state, (_text(p.get("status")), []))[1], src)
    out = []
    for c in seen.values():
        said = sorted(c["said"].items(), key=lambda x: x[0] not in _CURRENT)
        status = ", ".join(words + (f" ({', '.join(srcs)})" if srcs and len(said) > 1 else "") for _, (words, srcs) in said)
        out.append({"name": c["name"], "status": status, "since": c["since"], "source": ", ".join(c["source"]),
                    "active": not said or said[0][0] in _CURRENT})
    return sorted(out, key=lambda c: (not c["active"], c["name"].casefold()))
