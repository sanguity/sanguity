"""The problem list as one reading (#1373): what the records say about a person's allergies and conditions.

Reads the `problems` of the person's data (the rows the importers keep: type, name, status, date, src, and for an
allergy its substance, reactions, severity, criticality, code). Used by the emergency card's suggestions
(server/emergency.py) and, later, the visit summary. A status is printed as the record words it: no label is
invented and nothing is judged. Malformed rows are skipped, never raised. Standard library only.
"""
import re

NKA_CODES = {"716186003", "409137002", "429625007", "428607008"}   # SNOMED CT: no known allergy, drug, food, environmental
_NKA = re.compile(r"^\s*(no known|nka\b|nkda\b|no allerg)", re.I)
_ENDED = re.compile(r"^(resolved|inactive|refuted|entered in error)$", re.I)


def _text(v):
    return " ".join(str(v or "").split())


def allergies(data):
    """(allergies [{name, reactions, severity, criticality, date, src}], the words of a record saying there are none or "",
    that record's source or "").

    One row per substance, its reactions together, the first severity and criticality given, the newest record's date and
    source; resolved and ended ones left out; sorted by name."""
    seen, nka, nka_src = {}, "", ""
    for p in (data or {}).get("problems") or []:
        if not isinstance(p, dict) or p.get("type") != "Allergy" or _ENDED.match(_text(p.get("status"))):
            continue
        name = _text(p.get("substance")) or re.sub(r"^Allergy:\s*", "", _text(p.get("name")))
        src = _text(p.get("src"))
        if str(p.get("code") or "") in NKA_CODES or _NKA.match(name):
            if not nka:
                nka, nka_src = (name if _NKA.match(name) else "No known allergies"), src
            continue
        if not name:
            continue
        a = seen.setdefault(name.lower(), {"name": name, "reactions": [], "severity": "", "criticality": "", "date": "", "src": ""})
        for r in p.get("reactions") or []:
            r = _text(r)
            if r and r.lower() not in (x.lower() for x in a["reactions"]):
                a["reactions"].append(r)
        a["severity"] = a["severity"] or _text(p.get("severity"))
        a["criticality"] = a["criticality"] or _text(p.get("criticality"))
        d = str(p.get("date") or "")[:10]
        if d > a["date"]:
            a["date"], a["src"] = d, src
        a["src"] = a["src"] or src
    return sorted(seen.values(), key=lambda a: a["name"].lower()), nka, nka_src
