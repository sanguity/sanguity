"""Suggestions from a document's text for filing it (documents 4, #1402; design §5.7): a date, who it's from and a
title, offered in its Inbox row and used only when a person chooses Use these. Only ever the document's own words or a
name its records already hold; nothing of what it says is read for anything else. Fixed patterns over at most SCAN
characters.

  date(text, today)          the first full date in the text's first SCAN characters (MM/DD/YYYY, Month D, YYYY,
                             D Month YYYY or ISO), a real one from 1900 to today, never one right after "birth", "dob"
                             or "born"
  provider(text, names)      the longest of the records' names (names_of) the text holds as whole words, at least 4
                             letters
  title(text, names, person) the first line of the text's first SCAN characters that reads as a title: 4 to TITLE_MOST
                             characters, two words or more, at least half of it letters, and not a date, a phone (7
                             digits or more, or starting with the word tel, phone or fax) or an address line, nor one
                             of the records' names alone (a letterhead's: who it's from), nor the person's own name
                             alone (the profile's: an addressee line, _only_person)
  suggest(text, names, today, have, person)   those three, each left out when there's none or it's what the document has
"""
import datetime, re, unicodedata

from . import doccat, docrules

SCAN, TITLE_MOST, NAMES_MOST, NAME_LETTERS, BEFORE = 2000, 80, 200, 4, 24
_BIRTH = ("birth", "dob", "born")
_SUB_KINDS = ("visit", "procedure", "imaging")   # whose sub lists who and where (as the page's docFromNames reads it)
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_MONTHS = {m: n for n, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
# each (pattern, the groups of year, month, day): no nested repeats, so each is linear over what it's given
_ISO = (re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)"), (1, 2, 3))
_US = (re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)"), (3, 1, 2))
_MDY = (re.compile(r"\b" + _MONTH + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)", re.I), (3, 1, 2))
_DMY = (re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+" + _MONTH + r"\.?,?\s+(\d{4})(?!\d)", re.I), (3, 2, 1))
_DATES = (_ISO, _US, _MDY, _DMY)
_LETTER_WORD = re.compile(r"[^\W\d_]+")
_ZIP = re.compile(r"(?<!\d)\d{5}(?:-\d{4})?(?!\d)")
_HOUSE = re.compile(r"^\d+[a-z]?\s", re.I)
_PO_BOX = re.compile(r"\bp\.?\s*o\.?\s*box\b", re.I)
_PHONE = re.compile(r"(?:tel|phone|fax)\b", re.I)   # starting with one of these words (never "Telehealth", "Faxed")
# what may stand before the person's own name on a line, a field that may follow it, and words around it
_PERSON_LABEL = re.compile(
    r"^(?:dear\b|(?:re|regarding|to|attn|attention)\b|name\s+of\s+(?:the\s+)?(?:patient|member|subscriber|insured)\b|"
    r"(?:patient|member|subscriber|insured|guarantor|account\s+holder)(?:['\u2019]s)?\b(?:\s+name\b)?|name\b)\s*(?:\(\s*name\s*\))?\s*[:\-\u2013]?\s*")
_PERSON_FIELD = re.compile(r"\b(?:age|sex|gender|dob|mrn|id)\b\s*(?:[:#]|(?=\d))")
_FIELD_VALUE = re.compile(r"\s*(?:\S*\d\S*|[^\W\d_]{1,6})?\W*")   # a number or one short word, to the line's end
_AROUND = frozenset(("mr", "mrs", "ms", "mx", "miss", "dr", "jr", "sr", "ii", "iii", "iv", "and"))
_IN_BRACKETS = re.compile(r"\([^()]{0,80}\)")
WORDS = "its suggestion isn't one Sanguity makes"


def _day(m, groups):
    y, mo, d = (m.group(g) for g in groups)
    mo = int(mo) if mo.isdigit() else _MONTHS.get(mo[:3].casefold())
    try:
        return datetime.date(int(y), mo, int(d))
    except (TypeError, ValueError):
        return None


def date(text, today):
    """The first full date of the text's first SCAN characters (whitespace folded), ISO "YYYY-MM-DD", that is a real day
    from 1900 to today, with none of "birth", "dob" or "born" in the BEFORE characters before it; else None."""
    if not isinstance(text, str):
        return None
    flat = " ".join(text[:SCAN].split())
    found = sorted(((m.start(), m, groups) for pattern, groups in _DATES for m in pattern.finditer(flat)), key=lambda x: x[0])
    for at, m, groups in found:
        day = _day(m, groups)
        if day is None or day.year < 1900 or day > today:
            continue
        if any(w in flat[max(0, at - BEFORE):at].casefold() for w in _BIRTH):
            continue   # a birth date is never the letter's (Owner question 9)
        return day.isoformat()
    return None


def _joined(s):
    return " " + " ".join(docrules.tokens(s)) + " "


def provider(text, names):
    """The longest (then the first alphabetically) of names, each at most NAMES_MOST characters with at least
    NAME_LETTERS letters and digits, that the text holds as whole words (capitals and spacing ignored); else None."""
    if not isinstance(text, str) or not text:
        return None
    hay = _joined(text)
    seen, found = set(), []
    for n in names or []:
        if not isinstance(n, str) or len(n) > NAMES_MOST or n.casefold() in seen:
            continue
        seen.add(n.casefold())
        if len("".join(docrules.tokens(n))) >= NAME_LETTERS and _joined(n) in hay:
            found.append(n)
    return min(found, key=lambda n: (-len(n), n)) if found else None


def _a_title(line):
    if not 4 <= len(line) <= TITLE_MOST or len(_LETTER_WORD.findall(line)) < 2:
        return False
    if any(p.search(line) for p, _ in _DATES):   # a date line
        return False
    if sum(c.isdigit() for c in line) >= 7 or _PHONE.match(line):   # a phone line
        return False
    if _ZIP.search(line) or _HOUSE.match(line) or _PO_BOX.search(line):   # an address line
        return False
    return sum(c.isalpha() for c in line) * 2 >= len(line)


def _plain(s):
    """s casefolded with its accents taken off, composed or not ("Jos\u00e9" and "Jose" alike)."""
    return "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c))


def _after_labels(line):
    """(what's left of line, plain, once the labels before a name are taken off, whether it had one). After "Dear" no
    more is taken ("Dear patient" isn't a form's label)."""
    rest, labelled = _plain(line), False
    while True:
        m = _PERSON_LABEL.match(rest)
        if not m:
            return rest, labelled
        rest, labelled = rest[m.end():], True
        if m.group().startswith("dear"):
            return rest, labelled


def _only_person(line, person, after_label=False):
    """Whether line is only person's name, or only a label for it. After its labels ("Patient:", "Member name:", "Re:",
    "Dear"…), and with a field such as "Age: 44" taken off (only when the name stands before it, or only its value
    follows), every word is one of the name's (in any order), an initial or an honorific; or it is the first and last
    name around one or two middle names; or "Surname(s), First Middle" (a comma with words after it: one that ends a
    salutation isn't). With a one-word name, a surname is taken only where a label says a name comes (on the line, or
    alone on the one before: after_label)."""
    plain = _plain(person)
    own = [w for w in docrules.tokens(_IN_BRACKETS.sub(" ", plain)) if w not in _AROUND]
    known = set(docrules.tokens(plain)) - _AROUND
    if not own:
        return False
    rest, labelled = _after_labels(line)
    field = _PERSON_FIELD.search(rest)
    if field and (any(len(w) > 1 and w in known for w in docrules.tokens(rest[:field.start()]))
                  or _FIELD_VALUE.fullmatch(rest, field.end())):
        rest = rest[:field.start()]
    words = [w for w in docrules.tokens(rest) if w not in _AROUND]
    if not words:
        return labelled
    if any(len(w) > 1 and w in known for w in words) and all(len(w) == 1 or w in known for w in words):
        return True
    before, _, after = rest.partition(",")
    last = [w for w in docrules.tokens(before) if w not in _AROUND]
    given = [w for w in docrules.tokens(after) if w not in _AROUND]
    named = labelled or after_label
    if len(own) == 1:
        if given:
            return named and len(last) == 1 and given == own
        return named and 2 <= len(words) <= 3 and words[0] == own[0]
    if given:
        return bool(last) and all(w in known for w in last) and given[0] == own[0] and len([w for w in given[1:] if w not in known]) <= 1
    return 3 <= len(words) <= 4 and words[0] == own[0] and words[-1] == own[-1]


def title(text, names=(), person=""):
    """The first line of the text's first SCAN characters (its whitespace folded, control and format characters taken
    out) that reads as a title (_a_title) and isn't one of names alone (capitals and punctuation ignored: a letterhead's
    name is who it's from, not what it is) nor only person's (_only_person); else None."""
    if not isinstance(text, str):
        return None
    named = {_joined(n) for n in names or () if isinstance(n, str)}
    after_label = False   # the line before was a name's label alone
    for line in text[:SCAN].splitlines():
        line = doccat._folded(line) or ""
        if not line:
            continue
        rest, labelled = _after_labels(line)
        if _a_title(line) and _joined(line) not in named and not _only_person(line, person, after_label):
            return line
        after_label = labelled and not docrules.tokens(rest)
    return None


def suggest(text, names, today, have, person=""):
    """{"date"?, "from"?, "title"?} for a document whose text is text: each left out when there's none, or when it's what
    the document has already (have's, capitals ignored). names: the records' (names_of); person: the profile's name."""
    out = {}
    for k, v in (("date", date(text, today)), ("from", provider(text, names)), ("title", title(text, names, person))):
        if v and v.casefold() != str((have or {}).get(k) or "").casefold():
            out[k] = v
    return out


def names_of(data):
    """The names the records give, as the page's docFromNames (doc-details.js) reads them from the records data: each
    record's doc.from, its who, and the parts of a visit's, procedure's or imaging record's sub; each at most NAMES_MOST
    characters, distinct ignoring capitals, at most NAMES_MOST of them."""
    seen = {}

    def add(v):
        v = v.strip() if isinstance(v, str) else ""
        if v and len(v) <= NAMES_MOST and v.casefold() not in seen:
            seen[v.casefold()] = v

    for e in (data or {}).get("events") or []:
        if not isinstance(e, dict):
            continue
        d = e.get("doc")
        add(d.get("from") if isinstance(d, dict) else None)
        add(e.get("who"))
        if e.get("k") in _SUB_KINDS and isinstance(e.get("sub"), str):
            for part in e["sub"].split(" · "):
                add(part)
        if len(seen) >= NAMES_MOST:
            break
    return list(seen.values())[:NAMES_MOST]


def from_export(x):
    """An export's catalogue row's "suggest", checked: false, or {"date"?: an ISO day, "title"?: at most TITLE_MOST
    characters, "from"?: at most doccat.FROM_MOST}, folded; else ValueError(WORDS)."""
    if x is False:
        return False
    if not isinstance(x, dict) or set(x) - {"date", "title", "from"}:
        raise ValueError(WORDS)
    out = {}
    if "date" in x:
        v = x["date"]
        try:
            out["date"] = datetime.date.fromisoformat(v).isoformat() if isinstance(v, str) and len(v) == 10 else None
        except ValueError:
            out["date"] = None
        if out["date"] != v:
            raise ValueError(WORDS)
    for k, most in (("title", TITLE_MOST), ("from", doccat.FROM_MOST)):
        if k in x:
            v = doccat._folded(x[k])
            if not v or len(v) > most:
                raise ValueError(WORDS)
            out[k] = v
    return out
