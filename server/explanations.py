"""What records mean (#1520): plain-language explanations of a lab, a panel, a unit or a word on the page, from a bundled
file.

explanations.json, beside lab-aliases.json, holds the explanations a contributor writes or adapts from public-domain
pages (sources: MedlinePlus, the National Cancer Institute, the CDC, or Sanguity's own words), each with the pages a
second contributor checked it against. A lab entry says what a test measures and why it's commonly done; a panel,
unit or term entry says what a grouping, a unit or a word on the page is. An entry explains a test or a word, never a
result: it never says what a value, a flag or a change means for anyone. check() holds that line mechanically too: the
wording lint refuses verdict and comparison words, numbers, and anything that speaks to the reader or tells them what
to do; a verdict word passes only where a reviewer signs it, inside a phrase, for the one field it sits in (allow).

Labs are keyed as "What is this test?" links are (lab_keys.py): a LOINC code, else a lab-aliases.json name, so a
series finds both the same way. Nothing is looked up at run time: the server contacts nothing (no outside
connection, #59); the checked addresses are for reviewers and never reach the page. tests/test_explanations.py runs
check() on the file; python3 -m server.explanations [FILE] runs it on a draft. SANGUITY_EXPLANATIONS points elsewhere
(tests only).
"""
import functools, json, os, re, sys, urllib.parse

from . import lab_keys, lab_pages, presets, units
from .importers import common

EXPLANATIONS_FILE = os.environ.get("SANGUITY_EXPLANATIONS") or os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "explanations.json"))

# where an entry's words may come from: public-domain or government text, or Sanguity's own. Another source is a
# reviewed decision (#1520): it joins here, with why, and in the file's sources with its credit and licence.
SOURCES = ("medlineplus", "nci", "cdc", "sanguity")
# the hosts of the pages an entry was checked against (or a subdomain of one: these are government domains, so no
# third party can hold one)
CHECK_HOSTS = ("medlineplus.gov", "cancer.gov", "cdc.gov", "nih.gov", "healthcare.gov", "cms.gov")
MAX_BYTES = 250_000
GROUPS = ("results", "costs", "records")
# the places on the page a term is explained (design #1520 section 5.3)
PLACES = ("lab-results", "labs-legend", "latest", "overview-keylabs", "claim", "costs-claims", "costs-plan",
          "timeline-kinds")

_TOP = {"_about", "_review", "_style", "sources", "labs", "panels", "units", "terms"}
_LAB = {"labs", "aka", "measures", "why", "source", "checked", "reviewed", "allow"}
_PANEL = {"id", "names", "aka", "text", "source", "checked", "page", "reviewed", "allow"}
_UNIT = {"units", "says", "text", "source", "checked", "allow"}
_TERM = {"id", "group", "term", "where", "text", "source", "checked", "allow"}
_PLAIN = re.compile(r"[A-Za-z0-9 .,;:'()/%-]+")
# a term is the page's words: the same plain characters (plus # for "Claim #"), after one of FLAG_SAYS' marks
# (www/js/ranges.js) if it has one
_TERM_PLAIN = re.compile(r"(?:[▲▼◆] )?[A-Za-z0-9 .,;:'()/%#-]+")
_MARKUP = re.compile(r"[<>&\"]|http|www\.", re.I)


# The wording lint. An entry says what a test, a unit or a word is, in the third person; the lint takes away the
# surface a verdict or advice is written with, rather than guarding against each sentence. The lists are a floor, not
# a fence: a reviewer who meets another such word adds it here. All are matched as whole words in any case, so "follow"
# and "highlight" pass.
#
# Words that can read as a verdict on a result (which way it went, what it is worth, what it points to), or a
# comparison with a value. A reviewer may sign one of these in an entry's allow, for the field it sits in, where it is
# part of a name ("Mean corpuscular volume", "high-density lipoprotein").
REFUSED = ("normal", "abnormal", "high", "low", "elevated", "raised", "decreased", "increased", "above", "below",
           "means", "indicates", "sign of", "risk of",
           "normally", "abnormally", "abnormality", "higher", "lower", "highest", "lowest", "increase", "increases",
           "decrease", "decreases", "rise", "rises", "rising", "falls", "indicate", "indicated", "healthy", "unhealthy",
           "dangerous", "worrying", "concerning",
           "sign", "signs", "mean", "meaning", "meant", "suggest", "suggests", "suggested", "suggesting", "point to",
           "points to", "pointing to", "good", "bad", "better", "worse", "best", "worst", "typical", "typically",
           "atypical", "increasing", "decreasing", "falling", "fall", "fell", "fallen", "drop", "drops", "dropped",
           "dropping", "reduced", "reduce", "reduces", "risk", "exceed", "exceeds", "exceeding", "out of range", "within",
           "more than", "less than", "over", "under", "between", "outside", "too", "past", "fewer",
           "fine", "worrisome", "critical", "greater than", "exceeded", "go up", "go down", "went up", "went down",
           "gone up", "gone down", "lowish", "highish", "normalish", "excessive", "excessively")
# Words that speak to the reader, or tell anyone what to do: entries are in the third person. Never passed by allow.
ADVICE = ("you", "your", "yours", "yourself", "you're", "you've", "you'll", "you'd", "should", "ask", "asks",
          "get care", "seek care", "call a doctor", "consult", "must", "need care", "ought to",
          "recommend", "recommendation", "recommendations", "advise", "advice", "advisable", "inadvisable")
# Numbers: a value, a range or a cut-off is written with one. Never passed by allow. Digits count unless they sit in
# a listed lab name token (NAME_TOKENS: B12, A1c, CD4, T3); units in words ("grams per decilitre") pass, but percent
# never does.
_CARDINALS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
              "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty",
              "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million", "billion",
              "trillion")
_TENS = _CARDINALS[20:28]
_ORDINAL = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
            "twelve": "twelfth"}


def _ordinal(w):
    return _ORDINAL.get(w) or (w[:-1] + "ieth" if w.endswith("y") else w + "th")


def _number_words():
    """Every number word the lint refuses, generated from _CARDINALS: each cardinal, its ordinal and -ish form, the
    plurals (hundreds, twenties, thirds; never seconds, a unit of time), the tens' -something form, multiples
    (double, quadrupled), fractions, and the ways to write a share (percent, percentile)."""
    ords = [_ordinal(w) for w in _CARDINALS[1:]]
    words = list(_CARDINALS) + ords + [w + "ish" for w in _CARDINALS[1:]] + [w + "something" for w in _TENS]
    words += [w + "s" for w in _CARDINALS[28:]] + [w[:-1] + "ies" for w in _TENS] + ["tens", "teens", "dozens"]
    words += [w + "s" for w in ords if w not in ("first", "second")]
    for m in ("double", "triple", "quadruple", "quintuple"):
        words += [m, m + "d", m + "s", m[:-1] + "ing"]
    words += ["half", "halves", "halved", "halving", "quarter", "quarters", "dozen", "once", "twice", "thrice"]
    words += ["percent", "per cent", "percents", "percentage", "percentages", "percentile", "percentiles", "quartile",
              "quartiles", "tertile", "tertiles", "quintile", "quintiles", "decile", "deciles"]
    return tuple(dict.fromkeys(words))


NUMBER_WORDS = _number_words()
_DIGITS = re.compile(r"\d+(?:[.,]\d+)*")
# a word shaped like a lab's name token: a capital letter, or two letters or more, then at most two digits, then
# letters if any (B12, A1c, CD4, T3, HbA1c); a lone lower-case letter before a digit ("x5") isn't one
_NAME = re.compile(r"\b(?:[A-Z]|[A-Za-z]{2,})\d{1,2}[A-Za-z]*\b")
# The lab name tokens whose digits pass, matched whole and case-sensitively: the shape alone passed pH7 and AB99. They
# are the tokens lab-aliases.json, condition-presets.json and lab-test-pages.json use, plus B6, B9, D2, D3 and CD8. A
# reviewer adds a token here, by a reviewed code change, as with REFUSED.
NAME_TOKENS = ("A1c", "A1C", "HbA1c", "HgbA1c", "ABL1", "B1", "B6", "B9", "B12", "B2M", "C3", "C4", "CD4", "CD8", "CO2",
               "D2", "D3", "E2", "FT3", "FT4", "PR3", "T3", "T4")
# other ways to write a number: anything -fold, a percent sign, and a Roman numeral (_roman)
_OTHER_NUMBERS = re.compile(r"\b\w+-?fold\b|%")
# A Roman numeral to C, as a word of its own or after a hyphen (Type-II, the III of II-III; an X-ray's X is joined to
# the word after it): two letters or more in any case (II, iii, Xiv, xl), or a lone V or X. Never the pronoun I, nor a
# lone C or L (Hepatitis C, mmol/L). A numeral in capitals may carry a letter after it (IIA, IVa, IA, Factor Xa), or an
# s when it has two letters or more (IIs); never after a lone C or L (Ca).
_ROMAN = re.compile(r"C|(?:XC|XL|L?X{0,4})(?:IX|IV|V?I{0,3})")   # XXXX too, as some write forty
_WORD = re.compile(r"(?<!\w)[A-Za-z]+(?![\w-])")


def _roman(word):
    """Whether a word is a Roman numeral, as _ROMAN's comment says."""
    if word and _ROMAN.fullmatch(word.upper()):
        return len(word) >= 2 or word in ("V", "X")
    core, end = word[:-1], word[-1:]
    if not core or not core.isupper() or core in ("C", "L") or not _ROMAN.fullmatch(core):
        return False
    if core == "I":
        return end in "ABCDabc"
    return end in "ABCDabcd" or (end == "s" and len(core) >= 2)
# The words FLAG_SAYS (www/js/ranges.js) shows for a flag ("▲ High", "▼ Low", "Above range", "Below range"): a results
# term may say the one its own name shows, and no other word.
FLAG_WORDS = ("high", "low", "above", "below")
# Exact costs UI labels that include "your" as printed on the page (never exempt in text, never any other advice word)
COST_TERM_LABELS = ("Your share",)


# verbs matched in their forms too (shouldn't, asked, needs, goes, lowered, reducing, getting, exceedingly), so a
# contraction, a tense or an adverb can't get a refused verb past the lint
_VERBS = {"should", "must", "ask", "consult", "need", "ought", "mean", "suggest", "point", "indicate", "increase",
          "decrease", "fall", "drop", "reduce", "exceed", "lower", "call", "get", "seek", "go", "recommend", "advise"}
_ENDINGS = r"(?:s|es|ed|d|ing|n['’]?t|['’](?:s|d|ll|ve|re))?"
# one syllable, ending consonant, vowel, consonant (get, drop): its last letter doubles before an ending (getting)
_CVC = re.compile(r"[^aeiou]*[aeiou][^aeiouwxy]")
# verdict adjectives matched with the words made from them too (highly, normalized, abnormalities, critically,
# worsening), so a derived form can't get one past the lint
_ADJECTIVES = {"normal", "abnormal", "high", "low", "critical", "typical", "atypical", "dangerous", "healthy",
               "unhealthy", "worse", "bad"}
# the irregular past forms of the verbs the lint matches
_IRREGULAR = {"get": ("got", "gotten"), "seek": ("sought",), "see": ("saw", "seen"), "speak": ("spoke", "spoken"),
              "tell": ("told",), "go": ("went", "gone"), "fall": ("fell", "fallen"), "mean": ("meant",)}


def _forms(verb):
    """The regex alternatives for a refused verb or adjective. An adjective (_ADJECTIVES): itself, with -ly, -ity,
    -ities, -ness, -ize or -ise and their endings (normalized, normalisation), y as i before -ly or -ness (healthily),
    and an e-ending one with -en and its endings (worsening). A verb: with _ENDINGS, and -ingly or -edly
    (exceedingly, pointedly); a verb ending in e without its e (reducing, reducedly); a one-syllable
    consonant-vowel-consonant verb with its last letter doubled (getting, dropped, dropper), -ly too (droppingly); an
    irregular past form (got, sought, saw)."""
    v = re.escape(verb)
    if verb.lower() in _ADJECTIVES:
        forms = [v + r"(?:ly|ity|ities|ness|i[sz](?:e|es|ed|ing|ation|ations))?"]
        if verb.lower().endswith("y"):
            forms.append(re.escape(verb[:-1]) + r"i(?:ly|ness)")
        if verb.lower().endswith("e"):
            forms.append(v + r"n(?:s|ed|ing)?")
        return forms
    forms = [v + _ENDINGS, v + r"(?:ing|ed)ly"] + list(_IRREGULAR.get(verb.lower(), ()))
    if verb.lower().endswith("e") and not verb.lower().endswith("ee"):
        forms.append(re.escape(verb[:-1]) + r"(?:ing|ingly|ed|edly)")
    if _CVC.fullmatch(verb.lower()):
        forms.append(v + re.escape(verb[-1]) + r"(?:ing|ingly|ed|edly|er|ers)")
    return forms


@functools.lru_cache(maxsize=None)
def _words(phrase):
    """A phrase as whole words in any case, spaces or hyphens between its words ("out-of-range"), a verb or a verdict
    adjective in its forms (_forms), and "to" after a verb as toward or towards too (pointing toward)."""
    words = re.split(r"[\s-]+", phrase.strip())
    parts = ["(?:" + "|".join(_forms(w)) + ")" if w.lower() in _VERBS | _ADJECTIVES
             else r"(?:to|towards?)" if w.lower() == "to" and i and words[i - 1].lower() in _VERBS
             else re.escape(w) for i, w in enumerate(words)]
    return re.compile(r"\b" + r"(?:\s*-\s*|\s+)".join(parts) + r"\b", re.I)


# Advice with words between its verb and what it sends someone to ("seek medical care", "call the doctor", "ought not
# to"): an advice verb in any of its forms, up to two words, then a person or place to turn to. Never passed by allow.
_ADVICE_VERBS = ("ought", "need", "seek", "get", "call", "see", "ask", "talk", "speak", "contact", "consult", "visit",
                 "phone", "tell")
_ADVICE_TO = ("care", "doctor", "doctors", "physician", "physicians", "clinician", "clinicians", "provider",
              "providers", "nurse", "nurses", "team", "911", "GP", "specialist", "specialists", "pharmacist", "help",
              "attention")
_ADVICE_PHRASE = re.compile(
    r"\b(?:" + "|".join(f for v in _ADVICE_VERBS for f in _forms(v)) + r")(?:[\s-]+[\w'’]+){0,2}?[\s-]+(?:"
    + "|".join(_ADVICE_TO) + r")\b"
    r"|\b(?:" + "|".join(f for v in ("ought", "speak", "talk") for f in _forms(v)) + r")(?:[\s-]+[\w'’]+){0,2}?"
    r"[\s-]+(?:to|towards?)\b", re.I)


# the -ingly and -edly adverb of a refused verb that's only refused inside a phrase ("point to": pointedly), on its own;
# a verb refused as a word of its own (exceed) is already matched in all its forms. Never passed by allow.
_ADVERBS = re.compile(r"\b(?:" + "|".join(f"(?:{f})" for v in sorted(_VERBS - {w.lower() for w in REFUSED + ADVICE})
                                           for f in _forms(v)) + r")(?<=ly)\b", re.I)


# (#1520 slice 7) the number words a unit's reading and its one sentence may say, and nothing else may: a count in
# thousands or millions (K/µL, M/µL), percent and its hundred (%), and the fraction a metric prefix names (a millimole
# is a thousandth of a mole). Never a digit, nor any other number word. A reviewer adds a word here by a reviewed change.
UNIT_NUMBER_WORDS = ("thousands", "millions", "percent", "hundred", "thousandth", "millionth", "billionth")


def lint(text, allow=(), exempt=(), numbers=()):
    """What in a text can read as a verdict, a number or advice, each as the end of a sentence (empty: nothing).
    Verdict words are looked for in the whole text; a match is passed only where it lies wholly inside a match of an
    allow phrase, so an allowed phrase passes its own word and nothing round it. exempt words are skipped. No allow
    passes advice or a number; numbers (a unit's, UNIT_NUMBER_WORDS) are number words that pass."""
    found = []
    for p in ADVICE:
        if _words(p).search(text):
            found.append(f"says “{p}”, which speaks to the reader or tells them what to do.")
    for m in _ADVICE_PHRASE.finditer(text):
        found.append(f"says “{m.group(0)}”, which speaks to the reader or tells them what to do.")
    names = [m.span() for m in _NAME.finditer(text) if m.group(0) in NAME_TOKENS]
    for m in _DIGITS.finditer(text):
        if not any(a <= m.start() and m.end() <= b for a, b in names):
            found.append(f"has a number (“{m.group(0)}”), which can read as a value or a cut-off.")
    for m in _OTHER_NUMBERS.finditer(text):
        found.append(f"has a number (“{m.group(0)}”), which can read as a value or a cut-off.")
    for m in _WORD.finditer(text):
        if _roman(m.group(0)):
            found.append(f"has a number (“{m.group(0)}”), which can read as a value or a cut-off.")
    for w in NUMBER_WORDS:
        if w not in numbers and _words(w).search(text):
            found.append(f"has a number (“{w}”), which can read as a value or a cut-off.")
    spans = [m.span() for p in allow for m in _words(p).finditer(text)]
    skip = {w.lower() for w in exempt}
    for w in REFUSED:
        if w not in skip and any(not any(a <= m.start() and m.end() <= b for a, b in spans)
                                 for m in _words(w).finditer(text)):
            found.append(f"says “{w}”, which can read as a verdict on a result.")
    for m in _ADVERBS.finditer(text):
        found.append(f"says “{m.group(0)}”, which can read as a verdict on a result.")
    return found


# words that don't make a name: an allow phrase needs a word of three letters or more besides its verdict word, not one
# of these ("of low" and "the high" sign the bare word)
_FILLER = ("the", "and", "its", "for", "are", "was", "has", "had", "but", "not", "any", "all", "can", "may", "this",
           "that", "with", "from", "into", "than", "then", "also", "very", "some", "such", "of", "a", "an", "to", "in",
           "on", "at", "by", "or", "is", "it", "as", "be", "so")

# words that make a phrase about a result rather than a name ("high result", "were low", "seems high"): a phrase with
# one is never signed, whatever else it holds
_RESULT_WORDS = ("result", "results", "value", "values", "level", "levels", "reading", "readings", "number", "numbers",
                 "score", "is", "are", "was", "were", "seems", "seem", "looks", "look", "appears")


def _signs(phrase):
    """Why an allow phrase isn't one a reviewer may sign, or None: it must hold one refused verdict word, a word of
    three letters or more besides it that isn't a filler (_FILLER), and no advice, number, result word or linking verb
    (_RESULT_WORDS)."""
    if any(_words(p).search(phrase) for p in ADVICE + NUMBER_WORDS) or _ADVICE_PHRASE.search(phrase) \
            or re.search(r"\d", phrase):
        return "can't pass advice or a number."
    if any(w.lower() in _RESULT_WORDS for w in re.findall(r"[A-Za-z]+", phrase)):
        return "names a result or says what one is (result, value, level, is, seems…): sign a name, not a sentence."
    hits = [w for w in REFUSED if _words(w).search(phrase)]
    if not hits:
        return "passes no word the lint refuses."
    if len(hits) > 1:
        return "passes more than one verdict word: sign each on its own, in the words round it."
    rest = re.findall(r"[A-Za-z]+", _words(hits[0]).sub(" ", phrase))
    if not any(len(w) >= 3 and w.lower() not in _FILLER for w in rest):
        return "passes no word besides the refused one: sign the words round it too."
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


def unit_key(u):
    """The key a unit is compared by: units.py's spelling of it, for no lab in particular (mEq/L stays its own), as the
    page shows it (units.said, www/js/util-app.js unitSaid: "10*3/uL" is 10³/µL, "Cel" °C, "kg/m2" kg/m²), so the page
    finds it from the unit it shows (explain-data.js explainUnitKey, #1520 slice 7). "" for what isn't a unit."""
    return common.unit_for("", units.said(u)) if isinstance(u, str) else ""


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

    def signed(e, field):
        """The allow phrases signed for this field (a malformed allow is reported by allowed())."""
        allow = e.get("allow", {})
        got = allow.get(field, []) if isinstance(allow, dict) else []
        return [p for p in got if isinstance(p, str)] if isinstance(got, list) else []

    def text(e, where, field, most_sentences, most_chars, exempt=(), numbers=(), **kw):
        v = e.get(field)
        fault = _text_fault(v, most_sentences, most_chars, **kw)
        if fault:
            bad.append(f"{where}: {field} {fault}")
        if isinstance(v, str):
            bad.extend(f"{where}: {field} {x}" for x in lint(v, signed(e, field), exempt, numbers))

    def allowed(e, where, fields):
        """allow: {field: [phrases]}, each phrase signed for the one field it sits in."""
        allow = e.get("allow", {})
        if not isinstance(allow, dict) or set(allow) - set(fields) or not all(
                isinstance(v, list) and v and all(lab_pages._text(p) for p in v) for v in allow.values()):
            bad.append(f"{where}: allow must map a field ({', '.join(fields)}) to the phrases signed for it.")
            return
        for field, phrases in allow.items():
            said = e.get(field) if isinstance(e.get(field), str) else ""
            for p in phrases:
                fault = _signs(p) or (None if _words(p).search(said) else f"isn't in its {field}.")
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
    def entries(kind):
        for i, e in enumerate(doc.get(kind) if isinstance(doc.get(kind), list) else []):
            if not isinstance(e, dict):
                bad.append(f"{kind[:-1]} {i + 1} isn't an object.")
                continue
            yield e

    def ident(e, where, seen):
        v = e.get("id")
        if not isinstance(v, str) or not presets._ID.match(v):
            bad.append(f"{where}: id must be lower-case words joined by hyphens.")
        elif v in seen:
            bad.append(f"{where}: id {v} is listed twice.")
        seen.add(v if isinstance(v, str) else None)

    def unknown(e, where, known):
        if set(e) - known:
            bad.append(f"{where}: unknown keys {sorted(set(e) - known)}.")

    panels = list(common._aliases_file()["panels"])
    seen, spelt = set(), {}
    for e in entries("panels"):
        where = f"panel {e.get('id')}"
        unknown(e, where, _PANEL)
        ident(e, where, seen)
        names, aka = e.get("names"), e.get("aka", [])
        if not isinstance(names, list) or not names or not all(isinstance(x, str) and x in panels for x in names):
            bad.append(f"{where}: names must be lab-aliases.json panels ({', '.join(panels)}).")
            names = [x for x in names if isinstance(x, str)] if isinstance(names, list) else []
        if not isinstance(aka, list) or not all(lab_pages._text(a) for a in aka):
            bad.append(f"{where}: aka must be a list of the panel's spellings on reports.")
            aka = []
        for x in {common.panel_name(x).lower() for x in names + aka}:
            if spelt.setdefault(x, where) != where:
                bad.append(f"{where}: “{x}” is also on {spelt[x]}.")
        text(e, where, "text", 3, 350)
        allowed(e, where, ("text",))
        source(e, where)
        bad += _checked(e, where, need=True)
        if "page" in e and not lab_pages.url_ok(e["page"]):
            bad.append(f"{where}: page must be https on {' or '.join(lab_pages.HOSTS)}, with no query, fragment or port.")
        if not isinstance(e.get("reviewed"), bool):
            bad.append(f"{where}: reviewed must be true or false.")

    keyed = {}
    for e in entries("units"):
        us = e.get("units")
        where = f"unit {us[0] if isinstance(us, list) and us and isinstance(us[0], str) else '?'}"
        unknown(e, where, _UNIT)
        if not isinstance(us, list) or not us or not all(isinstance(u, str) for u in us):
            bad.append(f"{where}: units must be a list of the unit's spellings.")
            us = []
        for u in us:
            k = unit_key(u)
            if not k:
                bad.append(f"{where}: “{u}” isn't a unit Sanguity reads.")
            elif keyed.setdefault(k, where) != where:
                bad.append(f"{where}: “{u}” is the same unit as on {keyed[k]}.")
        says = e.get("says")
        if not isinstance(says, str) or not lab_pages._text(says) or _MARKUP.search(says) or not _PLAIN.fullmatch(says) \
                or not says[0].islower() or says.endswith(".") or len(says) > 60:
            bad.append(f"{where}: says is how the unit is read aloud: plain lower-case words, no full stop, at most 60 "
                       f"characters.")
        if isinstance(says, str):
            bad.extend(f"{where}: says {x}" for x in lint(says, signed(e, "says"), numbers=UNIT_NUMBER_WORDS))
        text(e, where, "text", 1, 160, numbers=UNIT_NUMBER_WORDS)
        allowed(e, where, ("text", "says"))
        source(e, where)
        bad += _checked(e, where, need=False)

    seen = set()
    for e in entries("terms"):
        where = f"term {e.get('id')}"
        unknown(e, where, _TERM)
        ident(e, where, seen)
        if e.get("group") not in GROUPS:
            bad.append(f"{where}: group must be one of {', '.join(GROUPS)}.")
        term = e.get("term")
        if not isinstance(term, str) or not lab_pages._text(term) or not _TERM_PLAIN.fullmatch(term) or len(term) > 60:
            bad.append(f"{where}: term must be the words the page shows: plain letters and punctuation (including #) after a "
                       f"flag's mark (▲, ▼ or ◆) if any, no doubled or outer spaces, at most 60 characters.")
            term = ""
        places = e.get("where")
        if not isinstance(places, list) or not places or not all(isinstance(p, str) and p in PLACES for p in places) \
                or len(set(places)) != len(places):
            bad.append(f"{where}: where must name places from {', '.join(PLACES)}, each once.")
        # a results term (a flag) may say the FLAG_SAYS word its own name shows, and no other; a costs term may match
        # the exact page label in COST_TERM_LABELS (never exempt in text, never any other advice word)
        own = [w for w in FLAG_WORDS if _words(w).search(term)] if e.get("group") == "results" else []
        if not (e.get("group") == "costs" and term in COST_TERM_LABELS):
            bad.extend(f"{where}: term {x}" for x in lint(term, signed(e, "term"), own))
        text(e, where, "text", 3, 350, exempt=own)
        allowed(e, where, ("term", "text"))
        source(e, where)
        bad += _checked(e, where, need=False)

    if size is None:
        size = len(json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8"))
    if size >= MAX_BYTES:
        bad.append(f"The file is {size} bytes: it must stay under {MAX_BYTES} bytes.")
    return bad


@functools.lru_cache(maxsize=None)
def load():
    """The checked file (EXPLANATIONS_FILE, read at the call), or ExplanationsError saying what's wrong. A failure is
    never kept: the cache holds only a file that passed, so a fixed file is read again at the next call."""
    with open(EXPLANATIONS_FILE, encoding="utf-8") as f:
        doc = json.load(f)
    bad = check(doc, os.path.getsize(EXPLANATIONS_FILE))
    if bad:
        raise ExplanationsError("explanations.json: " + " ".join(bad))
    return doc


def _lab_name(e):
    """The name the app gives a lab entry's test: its first lab's display or name in lab-aliases.json, else its name in
    condition-presets.json, else the entry's first aka (a clinic's vital sign, which neither file names)."""
    name = (lab_keys.spellings(e["labs"][0]) or (None,))[0] if e["labs"] else None
    return common.lab_defs().get(name, {}).get("display") or name or (e.get("aka") or e["labs"])[0]


def _unit_spellings(e):
    """A unit entry's spellings as the page writes them, each once (10³/µL, µIU/mL; never a key); not a report's code for
    a degree, "degF", beside °F."""
    return [u for u in dict.fromkeys(map(units.said, e["units"])) if not u.startswith("deg")]


@functools.lru_cache(maxsize=None)
def index():
    """What the page reads (GET /api/explanations): each entry's text and credit, and the codes, spellings, panel
    names, units and places that find it. Nothing else: no checked address, allow or house rules. The spellings are
    lower-case, but for an entry's first: its lab's name as the app shows it (_lab_name), which Words in your records
    lists it by (www/js/words.js)."""
    doc = load()
    credit = {k: v["credit"] for k, v in doc["sources"].items()}
    labs, codes, names = [], {}, {}
    for n, e in enumerate(doc["labs"]):
        labs.append({"measures": e["measures"], "why": e["why"], "credit": credit[e["source"]], "reviewed": e["reviewed"]})
        names.setdefault(_lab_name(e), n)
        for lab in e["labs"]:
            if presets.loinc_ok(lab):
                codes[lab] = n
            for sp in lab_keys.spellings(lab)[1]:
                names[sp] = n
        for a in e.get("aka", []):
            names[a.lower()] = n
    panels, panel_names = [], {}
    for n, e in enumerate(doc["panels"]):
        panels.append({"text": e["text"], "credit": credit[e["source"]], "reviewed": e["reviewed"], "page": e.get("page")})
        for x in e["names"] + e.get("aka", []):
            panel_names[common.panel_name(x).lower()] = n
    units_ = {unit_key(u): {"says": e["says"], "text": e["text"], "said": _unit_spellings(e)} for e in doc["units"] for u in e["units"]}
    terms, places = {}, {}
    for e in doc["terms"]:
        terms[e["id"]] = {"group": e["group"], "term": e["term"], "text": e["text"], "credit": credit[e["source"]],
                          "where": list(e["where"])}
        for p in e["where"]:
            places.setdefault(p, []).append(e["id"])
    return {"labs": labs, "codes": codes, "names": names, "panels": panels, "panelNames": panel_names, "units": units_,
            "terms": terms, "places": places}


def main(argv):
    """python3 -m server.explanations [FILE]: the checks and the wording lint on FILE (the shipped file if none), so a
    reviewer runs on a draft what tests/test_explanations.py runs."""
    path = argv[0] if argv else EXPLANATIONS_FILE
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except OSError:
        print(f"{path}: can't be read.")
        return 1
    except ValueError:
        print(f"{path}: isn't JSON (python3 -m json.tool {path} says where).")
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
