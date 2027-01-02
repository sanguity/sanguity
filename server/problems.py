"""The problem list as one reading (#1373): what the records say about a person's allergies and conditions.

Reads the `problems` of the person's data (the rows the importers keep: type, name, status, date, src, and for an
allergy its substance, reactions, severity, criticality, code). Used by the emergency card's suggestions
(server/emergency.py) and, later, the visit summary. A status is printed as the record words it: no label is
invented and nothing is judged. Malformed rows are skipped, never raised. Standard library only.
"""
import re

from .importers.common import (NKA_CODES, NONE_CODES, WRONG_STATUS as _WRONG, NONE_SAID as _NONE_SAID, all_none as _all_none, allergy_name as _allergy_name, kinds as _kinds,
                               names_something, no_name as _no_name, none_parts as _none_parts, says_more, says_none_known, spelled as _spelled)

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


def _reacted(p):
    """Whether an allergy record gives a reaction, which "None", "No known reactions" and the like aren't."""
    return any(says_more(r) for r in reactions(p))


def _graded(p):
    """(#2140) Whether an allergy record says how bad it is, which one of none known has no reason to: a severity, or a high criticality."""
    severity = plain(_text(p.get("severity"))).replace("-", " ")
    return bool(severity) and not _NO_WORD.match(severity) or high(_text(p.get("criticality")))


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


def listed_though_none_known(p):
    """(#2140) Whether an allergy record that says none is known is listed for something beside its words or code saying so, or though its words
    say so. One only coded so, in words not read here (another language), with nothing beside it, isn't."""
    return says_none_known(p) and not _says_none(p) and bool(_none_parts(_allergy_name(p)) or _reacted(p) or _graded(p) or _noted(p))


def _noted(p):
    """The note of a record that says none is known, where it says more than that: why it's listed; else ""."""
    note = p.get("note")
    return _text(note) if isinstance(note, str) and says_none_known(p) and says_more(note) else ""


def noted(name, note, most):
    """(#2140) "No Known Allergies (noted: Hives with penicillin)": an allergy's name with why it's listed, the note cut to most characters."""
    return f"{name} (noted: {note if len(note) <= most else note[:most - 1].rstrip() + '…'})" if note else name


def marked(rows):
    """The problem list's rows for the page: each allergy's whose words or code say that none is known with "noneKnown", whether
    it says only that (#2140), and one that says more with its note as "noted". Any other has neither, whatever a file gave it."""
    out = []
    for p in rows:
        if isinstance(p, dict) and p.get("type") == "Allergy":
            p = {k: v for k, v in p.items() if k not in ("noneKnown", "noted")}
            none = bool(_says_none(p))
            if not none and (note := _noted(p)):   # (for the Overview's row, cut as it prints it)
                p["noted"] = note if len(note) <= 160 else note[:159].rstrip() + "…"
            if none or says_none_known(p):
                p["noneKnown"] = none
        out.append(p)
    return out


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


def unnamed(data):
    """{"allergies", "conditions"}, as far as a record of each that should be listed has no name to be listed by."""
    out = set()
    for p in (data or {}).get("problems") or []:
        if not isinstance(p, dict) or _WRONG.match(_text(p.get("status"))):
            continue
        if p.get("type") != "Allergy":
            if not _text(p.get("name")):
                out.add("conditions")
        elif not _ENDED.match(_text(p.get("status"))) and not _says_none(p) and not _allergy_name(p):
            out.add("allergies")
    return out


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
        if note := _noted(p):
            a.setdefault("note", {})[note] = None   # (each once, joined below)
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
        if "note" in a:
            a["note"] = "; ".join(a["note"])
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
        if _WRONG.match(_text(p.get("status"))):
            continue
        state = _status(p)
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
