"""What records mean (#1520): plain-language explanations of a lab, a panel, a unit or a word on the page, from a bundled
file.

explanations.json, beside lab-aliases.json, holds the explanations a contributor writes or adapts from public-domain
pages (sources: MedlinePlus, the National Cancer Institute, the CDC, or Sanguity's own words), each with the pages a
second contributor checked it against. A lab entry says what a test measures and why it's commonly done; a panel,
unit or term entry says what a grouping, a unit or a word on the page is. An entry explains a test or a word, never a
result: it never says what a value, a flag or a change means for anyone. check() holds that line mechanically too: the
wording lint refuses verdict words, ranges, cut-offs and advice, and a verdict word passes only where a reviewer signs
it in the entry's allow.

Labs are keyed as "What is this test?" links are (lab_keys.py): a LOINC code, else a lab-aliases.json name, so a
series finds both the same way. Nothing is looked up at run time: the server contacts nothing (no outside
connection, #59); the checked addresses are for reviewers and never reach the page. tests/test_explanations.py runs
check() on the file; python3 -m server.explanations [FILE] runs it on a draft. SANGUITY_EXPLANATIONS points elsewhere
(tests only).
"""
import json, os, re, sys, urllib.parse

from . import lab_keys, lab_pages

EXPLANATIONS_FILE = os.environ.get("SANGUITY_EXPLANATIONS") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "explanations.json")

# where an entry's words may come from: public-domain or government text, or Sanguity's own. Another source is a
# reviewed decision (#1520): it joins here, with why, and in the file's sources with its credit and licence.
SOURCES = ("medlineplus", "nci", "cdc", "sanguity")
# the hosts of the pages an entry was checked against (or a subdomain of one: these are government domains, so no
# third party can hold one)
CHECK_HOSTS = ("medlineplus.gov", "cancer.gov", "cdc.gov", "nih.gov", "healthcare.gov", "cms.gov")
MAX_BYTES = 250_000

_TOP = {"_about", "_review", "_style", "sources", "labs", "panels", "units", "terms"}
_LAB = {"labs", "aka", "measures", "why", "source", "checked", "reviewed", "allow"}
_PLAIN = re.compile(r"[A-Za-z0-9 .,;:'()/%-]+")
_MARKUP = re.compile(r"[<>&\"]|http|www\.", re.I)


# The wording lint: words that can read as a verdict on a result (which way it went, or what it is worth). The
# design's list, plus the same verdicts in their other forms. It is a floor, not a fence: a reviewer who meets another
# verdict word adds it here. Matched as whole words in any case, so "follow" and "highlight" pass.
REFUSED = ("normal", "abnormal", "high", "low", "elevated", "raised", "decreased", "increased", "above", "below",
           "means", "indicates", "sign of", "risk of",
           "normally", "abnormally", "abnormality", "higher", "lower", "highest", "lowest", "increase", "increases",
           "decrease", "decreases", "rise", "rises", "rising", "falls", "indicate", "indicated", "healthy", "unhealthy",
           "dangerous", "worrying", "concerning")
# words that speak to the reader about their own results or care: never passed by allow
ADVICE = ("you should", "your result", "your results", "if your", "you have", "you need", "you must", "your doctor",
          "your provider")
# numbers that read as a range or a cut-off, or a value with its unit: never passed by allow. Units in words ("grams
# per decilitre") pass.
_NUMBERS = ((re.compile(r"\d(?:[.,]\d+)?\s*(?:-|to)\s*\d", re.I), "has a number range or cut-off"),
            (re.compile(r"[<>]\s*\d"), "has a number range or cut-off"),
            (re.compile(r"\d\s*(?:%|[a-z]+/|(?:mg|g|kg|mcg|ug|ng|pg|mol|mmol|umol|nmol|pmol|meq|iu|u|l|dl|ml|ul|fl|mm|cm"
                        r"|mmhg|bpm)\b)", re.I), "has a number with a unit"))


def _words(phrase):
    """A phrase as whole words in any case, any run of spaces between its words."""
    return re.compile(r"\b" + r"\s+".join(map(re.escape, phrase.split())) + r"\b", re.I)


def lint(text, allow=(), exempt=()):
    """What in a text can read as a verdict, a range, a cut-off or advice, each as the end of a sentence (empty:
    nothing). allow phrases (whole words) are taken out before the verdict words are looked for; exempt words are
    skipped. Advice and numbers are looked for in the whole text: no allow passes them."""
    found = []
    for p in ADVICE:
        if _words(p).search(text):
            found.append(f"says “{p}”, which speaks to the reader with advice.")
    for rx, what in _NUMBERS:
        for m in rx.finditer(text):
            found.append(f"{what} (“{m.group(0)}”).")
    rest = text
    for p in allow:
        rest = _words(p).sub(" ", rest)
    skip = {w.lower() for w in exempt}
    for w in REFUSED:
        if w not in skip and _words(w).search(rest):
            found.append(f"says “{w}”, which can read as a verdict on a result.")
    return found


def _signs(phrase):
    """Whether an allow phrase is one a reviewer may sign: it holds a refused verdict word, and no advice or number."""
    if any(_words(p).search(phrase) for p in ADVICE) or re.search(r"\d", phrase):
        return "can't pass advice or a number."
    if not any(_words(w).search(phrase) for w in REFUSED):
        return "passes no word the lint refuses."
    return None


class ExplanationsError(ValueError):
    pass


def checked_ok(url):
    """An https address on a CHECK_HOSTS host or a subdomain of one, with a path and nothing else: no query, fragment,
    port or user name."""
    if not isinstance(url, str) or not url.isascii() or any(c.isspace() for c in url):
        return False
    u = urllib.parse.urlsplit(url)
    h = u.hostname or ""
    return (u.scheme == "https" and any(h == x or h.endswith("." + x) for x in CHECK_HOSTS) and u.netloc == h
            and u.path.startswith("/") and not u.query and not u.fragment and "?" not in url and "#" not in url)


def sentences(text):
    return len(re.findall(r"[.!?](?=\s|\Z)", text))


def _text_fault(v, most_sentences, most_chars, sentence_case=True):
    """The first thing wrong with an explanation's text, as the end of a sentence, or None."""
    if not isinstance(v, str) or not v:
        return "is missing."
    if _MARKUP.search(v):
        return "must have no markup or web address (no <, >, &, quotation marks, http or www.)."
    if not lab_pages._text(v):
        return "must have no doubled or outer spaces."
    if not _PLAIN.fullmatch(v):
        return "must use plain letters and punctuation only (letters, digits, spaces and . , ; : ' ( ) / % -)."
    if sentence_case and not (v[0].isupper() and v.endswith(".")):
        return "must start with a capital and end with a full stop."
    if sentences(v) > most_sentences:
        return f"has more than {most_sentences} sentence{'s' if most_sentences > 1 else ''}."
    if len(v) > most_chars:
        return f"is over {most_chars} characters."
    return None


def _checked(e, where, need):
    c = e.get("checked", [] if not need else None)
    if not isinstance(c, list) or not (1 if need else 0) <= len(c) <= 3 or not all(checked_ok(u) for u in c):
        return [f"{where}: checked must be {1 if need else 0} to 3 https addresses on {', '.join(CHECK_HOSTS)} or a "
                f"subdomain of one, with no query, fragment, port or user name."]
    return []


def check(doc, size=None):
    """What's wrong with an explanations file, as a list of plain sentences (empty: nothing)."""
    if not isinstance(doc, dict):
        return ["The file must be an object."]
    bad = []
    if set(doc) - _TOP:
        bad.append(f"The file has unknown keys {sorted(set(doc) - _TOP)}.")
    for k in ("_about", "_review", "_style"):
        if not lab_pages._text(doc.get(k)):
            bad.append(f"The file needs its {k} text.")
    sources = doc.get("sources")
    if not isinstance(sources, dict) or set(sources) - set(SOURCES) or not all(
            isinstance(v, dict) and set(v) == {"credit", "licence"} and all(lab_pages._text(x) for x in v.values())
            for v in sources.values()):
        bad.append(f"sources must be among {list(SOURCES)}, each with its credit and licence and nothing else.")
        sources = {}
    if not all(isinstance(doc.get(k), list) for k in ("panels", "units", "terms")):
        bad.append("The file's panels, units and terms must each be a list (empty for none).")
    labs = doc.get("labs")
    if not isinstance(labs, list) or not labs:
        return bad + ["The file needs a list of labs."]

    def source(e, where):
        if not isinstance(e.get("source"), str) or e["source"] not in sources:
            bad.append(f"{where}: source must name one of sources ({', '.join(sources) or 'none given'}).")

    def text(e, where, field, most_sentences, most_chars, exempt=(), **kw):
        v = e.get(field)
        fault = _text_fault(v, most_sentences, most_chars, **kw)
        if fault:
            bad.append(f"{where}: {field} {fault}")
        if isinstance(v, str):
            allow = e.get("allow") if isinstance(e.get("allow"), list) else []
            bad.extend(f"{where}: {field} {x}" for x in lint(v, [p for p in allow if isinstance(p, str)], exempt))

    def allowed(e, where, fields):
        allow = e.get("allow", [])
        if not isinstance(allow, list) or not all(lab_pages._text(p) for p in allow):
            bad.append(f"{where}: allow must be a list of phrases.")
            return
        said = " ".join(e[f] for f in fields if isinstance(e.get(f), str))
        for p in allow:
            fault = _signs(p) or (None if _words(p).search(said) else "isn't in its text.")
            if fault:
                bad.append(f"{where}: allow “{p}” {fault}")

    keys = lab_keys.Keys()
    for i, e in enumerate(labs):
        if not isinstance(e, dict):
            bad.append(f"lab entry {i + 1} isn't an object.")
            continue
        ls = e.get("labs")
        where = f"lab entry {i + 1} ({ls[0] if isinstance(ls, list) and ls and isinstance(ls[0], str) else '?'})"
        if set(e) - _LAB:
            bad.append(f"{where}: unknown keys {sorted(set(e) - _LAB)}.")
        aka = e.get("aka", [])
        if not isinstance(ls, list) or not all(isinstance(x, str) for x in ls) or not isinstance(aka, list) \
                or not all(lab_pages._text(a) for a in aka) or not (ls or aka):
            bad.append(f"{where}: labs must be a list of LOINC codes or lab-aliases.json's names, aka a list of names.")
        else:
            bad += keys.add(where, ls, aka)
        text(e, where, "measures", 3, 350)
        text(e, where, "why", 2, 250)
        allowed(e, where, ("measures", "why"))
        source(e, where)
        bad += _checked(e, where, need=True)
        if not isinstance(e.get("reviewed"), bool):
            bad.append(f"{where}: reviewed must be true or false.")
    for i, e in enumerate(doc.get("panels") if isinstance(doc.get("panels"), list) else []):
        if isinstance(e, dict):
            where = f"panel {e.get('id')}"
            text(e, where, "text", 3, 350)
            allowed(e, where, ("text",))
    for i, e in enumerate(doc.get("units") if isinstance(doc.get("units"), list) else []):
        if isinstance(e, dict):
            us = e.get("units")
            where = f"unit {us[0] if isinstance(us, list) and us else '?'}"
            text(e, where, "text", 1, 160)
            v = e.get("says")
            if isinstance(v, str):
                bad.extend(f"{where}: says {x}" for x in lint(v, [p for p in e.get("allow", []) if isinstance(p, str)]))
            allowed(e, where, ("text", "says"))
    for i, e in enumerate(doc.get("terms") if isinstance(doc.get("terms"), list) else []):
        if isinstance(e, dict):
            where = f"term {e.get('id')}"
            own = [w for w in REFUSED if isinstance(e.get("term"), str) and _words(w).search(e["term"])] \
                if e.get("group") == "results" else []
            text(e, where, "text", 3, 350, exempt=own)
            allowed(e, where, ("text",))
    return bad


def main(argv):
    """python3 -m server.explanations [FILE]: the checks and the wording lint on FILE (the shipped file if none), so a
    reviewer runs on a draft what tests/test_explanations.py runs."""
    path = argv[0] if argv else EXPLANATIONS_FILE
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        print(f"{path}: can't be read as JSON ({e}).")
        return 1
    bad = check(doc, os.path.getsize(path))
    for b in bad:
        print(b)
    if bad:
        return 1
    print(f"{path}: {len(doc['labs'])} labs, {len(doc['panels'])} panels, {len(doc['units'])} units, "
          f"{len(doc['terms'])} terms; no problems.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
