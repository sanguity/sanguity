"""Results and a visit typed in on the phone (phone mode only; its routes are routes_phone_type.py's): what was typed is said
back in words before anything is saved, as it will be kept. routes_manual.py reads it and saves it, as it does for the web
page's Type them in: the same records, ranges and flags. This refuses more than that does, as nobody may see its notes:
a comma in a number that could be for thousands ("1,250"; "11,4" is read as 11.4), a day or time that hasn't come yet, a day not sent as ISO.

  form(db, pid, uid)                  -> {"today", "yours": [{"name", "unit", "hint"}], "labs", "units"}
  typed(db, pid, who, body, ip)       -> (the answer below, whether it was saved). Raises Refused

  {"problems": [{"row", "field", "said"}], "said", "flags", "asks", "already", "button", "can_save", "mark", "import"}

"yours": the labs Labs lists, under the names it has for them, the latest first; "unit" and "hint" as the last report gave
them, with a unit where one did. A name typed as one of them goes in that lab, whatever else it could mean (_Labs.find).
"said": the day first, then a line a result that would be saved, or the visit's. Each is made from what's read of it, never
from what was sent, and by the engine's own rules (series._judged: the person's own range where the report gives none). The
name is the one the records will have it under, worked out as they do, answers remembered from before with it (_Results._names).
"asks": as the review's (phone_review.py), an id made from what's asked and an option's value from what it names, so an answer
never counts for another question or as another answer. One to a question that isn't asked any more, or that isn't among what
it offers now, is passed over, and the question's asked again. A number typed without a unit, of a lab whose latest number with
one had it in %, is asked about ("no-unit:..."): yes, and it's as if it had been typed with it.
"already": which of them are here already. They're left out unless their ask, "already:...", is answered "again".
"mark": what this answer is, sent back to save it.

A time of exactly 12:00 is kept, and so said, as no time: that's how every result with its day alone is kept. Where noon was
typed, the day's line says so.
"""
import collections, datetime, hashlib, json, math, re, unicodedata

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from . import crossmatch, labmap, medications, person, phone_labs, phone_review, plainwords, ranges, records, routes_manual, series, settings, unitchoices, unitreview, units
from .importers import _payments, common, csv_labs

ROWS = 100                 # results at once
MOST = {"test": phone_labs.NAME, "value": 60, "unit": 30, "low": 20, "high": 20, "lab": 120, "title": 300, "who": 300, "where": 300,
        "dx": 4000, "note": 4000}   # characters (routes_manual.Row's, manual_items' SHORT and LONG)
LONGEST = 20000            # characters as sent, marks and white space with them: longer is too long for any field
NEW_NAME = 120             # characters of the name of a lab that isn't here yet (routes_manual.Row's)
FAR = 5                    # times the last result, or a fifth of it: said beside the last one
ROW, VISIT = ("test", "value", "unit", "low", "high"), ("title", "who", "where", "dx", "note")
# units printed on reports, each read by the engine as it's written here (tests/test_phone_type.py)
UNITS = ("mg/dL", "g/dL", "g/L", "mg/L", "µg/dL", "µg/L", "ng/mL", "ng/dL", "pg/mL", "mmol/L", "µmol/L", "nmol/L", "pmol/L", "mEq/L", "U/L", "IU/L",
         "IU/mL", "mIU/L", "µIU/mL", "mIU/mL", "%", "K/µL", "10^3/µL", "10^6/µL", "10^9/L", "10^12/L", "cells/µL", "fL", "pg", "mL/min/1.73 m2", "mg/g", "sec",
         "mm/h", "copies/mL")

UNREAD = "What was typed couldn't be read. Type it again."
TOO_MANY = f"That's more than {ROWS} results. Save the first {ROWS}, then type the rest."
MARKED = "Look at what's marked first. Nothing was saved."
NOTHING = "There's nothing to save yet."
CHANGED = "Your records changed just now, so what would be saved did too. Read it again, then save. Nothing was saved."
UNREAD_YET = "Read what will be saved first, then save. Nothing was saved."
NO_DAY, NOT_A_DAY = "Choose the day.", "Choose the day again."
AHEAD = "This day hasn't come yet. Check the day, the month and the year."
NOT_A_TIME, TIME_AHEAD = "Write the time like 8:30 AM.", "This time hasn't come yet."
NO_TEST, NO_VALUE = "Write the name of the test.", "Write the result."
NOT_A_NUMBER, NO_LIMIT = "This can't be read as a number. Write it like 11.4.", "Write this as a number, like 11.7."
OWN_FIELD = "The unit has its own field."
ALONE = "Write the number alone, like 11.4. What's said about it can go in a visit's note."
SPAN_TURNED, SPAN_LONG = "The first number is above the second. Write the lower one first.", "Write one number, or two like 2-5."
TURNED = "The low end of the range is above its high end."
NO_VISIT = "Write what the visit was for, or who it was with."
NEW_LAB = "A new name: check that it's written right."
NEW_CHART = "It starts another chart of this lab."
IN_WORDS = "given in words, so not judged"
NOT_COMPARED = "kept as words, so not compared with the range"
START_FAR, START_OLD = "That start is more than a year away. Check the year.", "That start is before 1900. Check the year."
FIELD_NAME = {"test": "name", "value": "result", "low": "low end", "high": "high end", "who": "name", "dx": "diagnosis"}


class Refused(Exception):
    """Nothing was saved: the status, why (detail), and the answer as it is now ({} where what was sent can't be read)."""
    def __init__(self, status, detail, answer=None):
        super().__init__(detail)
        self.status, self.detail, self.answer = status, detail, answer or {}


# ---------------------------------------------------------------- what was sent

def _text(sent, field):
    """A field as sent, one plain line (a visit's diagnosis and note keep their lines)."""
    v = sent.get(field)
    if v is not None and not isinstance(v, str):
        raise Refused(400, UNREAD)
    v = v or ""
    if len(v) > LONGEST:   # (too long whatever's in it, so it's never cut short unsaid)
        return "x" * LONGEST
    if field in ("dx", "note", "reason"):
        return "\n".join(_payments.clean(x, len(x)) for x in v.splitlines()).strip()
    v = _payments.clean(v, len(v))
    if field not in ("value", "low", "high"):
        return v
    n = "".join(map(_figure, v))
    return n if "\u066c" in v or len(n) > MOST[field] else _with_point(n)   # (that one's never for decimals: it groups thousands)


def _with_point(v):
    """A value or a limit with a point where its number, or either of a span's, has a comma for the decimals: one comma, no point, and
    after it figures, but not three, which could be thousands, then nothing or its unit and flag. Any other comma stays, for comma_said or a result in words."""
    m = _FIRST.fullmatch(v) if "," in v else None
    if not m:
        return v
    first, to, second, rest = m[2], m[3] or "", m[4] or "", m[5]
    numbers = [n for n in (first, second) if n]
    if any("." in n or "," in n and not _DECIMALS.fullmatch(n) for n in numbers):
        return v
    if rest.strip() and not _measure(rest):   # ("6,11 detected": a list, two types on a paper)
        return v
    return m[1] + to.join(re.sub("^,", "0,", n).replace(",", ".") for n in numbers) + rest


def _measure(rest):
    """Whether what follows a number is its unit and flag and nothing else."""
    return bool(csv_labs._after_number(rest.strip(), "", not rest[0].isspace()))


def _maybe_list(v):
    """What's asked of a value as sent whose number has a comma for the decimals and a flag or a span after it, "16,18 abnormal", "6,11-16", as a
    paper's types may have: for a row where nothing says it's a number (_row_problems). None for any other."""
    v = "".join(map(_figure, _payments.clean(v, len(v))))
    m = _FIRST.fullmatch(v) if _with_point(v) != v else None
    if not m or m[1] or not _LISTED.fullmatch(m[2]) or not (m[3] or m[5].strip()):
        return None
    if m[5].strip() and csv_labs._after_number(m[5].strip(), "", not m[5][0].isspace())[0]:   # (its unit)
        return None
    return _list_said([_with_point(v)], v.replace(",", " and "))


def _short(whole, part):
    """A number with a point, no zeros at its end."""
    return f"{whole}.{part}".rstrip("0").rstrip(".")


def _list_said(numbers, listed=None):
    """numbers: the text as one number, in each way it can be read; listed: as a list, None where its row takes none."""
    return f"Is this a list, or one number? Write {', or '.join(numbers)} for a number{f', or {listed} for a list' if listed else ''}."


def _figure(ch):
    """A character of a number as this keyboard has it: another script's figure or point, a real minus sign."""
    if ch.isascii() or ch in "²³":
        return ch
    n = unicodedata.decimal(ch, None)
    return {"−": "-", "٫": ".", "．": ".", "，": ",", "٬": ","}.get(ch, ch) if n is None else str(n)


def _fields(sent, names):
    return {f: _text(sent, f) for f in names}


def _too_long(values):
    return {f: f"This {FIELD_NAME.get(f, f)} is too long: {MOST[f]:,} characters at most." for f, v in values.items() if len(v) > MOST[f]}


_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_CLOCK = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)", re.ASCII)
_CLOCK_12 = re.compile(r"(0?[1-9]|1[0-2])(?:[:.]([0-5]\d))?\s*([ap])\.?\s?m\.?", re.I | re.ASCII)   # "8:30 AM", "8.30 p.m.", "8 AM"


def _clock(time):
    """A time as typed, "08:30", "8:30 AM" or "8 AM", as "08:30"; None for any other."""
    if m := _CLOCK.fullmatch(time):
        return f"{int(m[1]):02d}:{m[2]}"
    m = _CLOCK_12.fullmatch(time)
    return m and f"{int(m[1]) % 12 + (12 if m[3] in 'pP' else 0):02d}:{m[2] or '00'}"


def _when(day, time, now):
    """(the day and time as ISO, [(field, what's wrong)]). now: the person's own."""
    if not _ISO_DAY.fullmatch(day):
        return None, [("day", NOT_A_DAY if day else NO_DAY)]
    try:
        d = datetime.date.fromisoformat(day)
    except ValueError:
        return None, [("day", NOT_A_DAY)]
    if d > now.date():
        return None, [("day", AHEAD)]
    if d.year < 1900:
        return None, [("day", NOT_A_DAY)]
    at = _clock(time) if time else ""
    if at is None:
        return None, [("time", NOT_A_TIME)]
    if at and d == now.date() and at > now.strftime("%H:%M"):
        return None, [("time", TIME_AHEAD)]
    return (day, at), []


_COMMA = re.compile(r"[-+]?[\d.]*\s*,\s*\d[\d.,]*", re.ASCII)
_MARKED = re.compile(r"\d[;\u060c\u061b\uff1b]\d")   # "11;4", an Arabic comma: never a word, and no telling which number
_GAP = r"[ '’‘ʼ´`]"   # between thousands, as papers with a decimal comma have them (_payments.clean makes every space this one)
_GAPS = re.compile(rf"(.*?)([-+]?)([1-9]\d{{0,2}}(?:{_GAP}\d{{3}})+,(?!\d{{3}}$)\d+)", re.ASCII)   # "1 250,5", and what's before
_ALMOST = re.compile(r"(?=.*\d)[-–+<>=≤≥]*[\dOoIl\s.·٫'’]+", re.ASCII)   # "1O.2", "11 4", "11..4": a number written wrong, never a word
_LETTERS = re.compile(r"[OoIl|]+")            # letters that look like figures, and nothing else
_NUMBER, _TO = r"\d+(?:\.\d+)?", r"\s*(?:[-–—]|\bto\b)\s*"
_STEP = re.compile(r"[1-4]\+|[<>=≤≥]*\s*1\s*:\s*\d+", re.ASCII)   # "2+", "<1:80": a step, a titer
_SPAN = re.compile(rf"({_NUMBER}){_TO}({_NUMBER})(?![\d.:])(.*)", re.ASCII)   # "2-5", "2 to 5 seen"
_LONG = re.compile(rf"{_NUMBER}(?:(?:{_TO}|\s*:\s*){_NUMBER}){{2,}}", re.ASCII)   # "2-5-7"
_SOME = re.compile(rf"[<>=≤≥]*\s*[-+]?{_NUMBER}(\D.*)", re.ASCII)   # a number and what's after it
_WORD = r"[^\W\d_]+(?:[-'’][^\W\d_]+)*"
_PLAIN = re.compile(rf"(?:\s+\(?{_WORD}[.,;:)]*)+")   # words, and nothing like a figure or a unit's sign
_NAMED = re.compile(rf"\D*[^\W\d_]{{2,}}\D*{_NUMBER}")   # "Hb-7.1", "about 7.1"
# The words a number may have by it and still be kept as words. A list of what may pass, never of what may not: a number that a
# laboratory marks as verified or repeated is often a critical one, and kept as words it's never flagged in Labs.
COUNTED = frozenset("seen detected present found observed weeks days".split())   # after it, one at least
JOINING = frozenset("or and a in per of to about not cells copies colonies organisms".split())   # among those: "5 cells seen". "1200 cells" is a count and its unit
_FEW = rf"(?:none|no|rare|few|occasional|trace|negative){_TO}"
_UP_TO = re.compile(rf"{_FEW}{_NUMBER}", re.ASCII | re.I)   # before it: "none to 2"
_DECIMALS = re.compile(r"\d*,(?!\d{3}$)\d+", re.ASCII)   # "11,4", ",5"; never "1,250"
_LISTED = re.compile(r"[1-9]\d*,[1-9]\d*", re.ASCII)   # what may be two of a list: "16,18"; never "1,000"
AS, WITHOUT, POINT = "Write it as", "Write it without the comma:", "Write it with a point, not a comma:"   # and what to write
_FIRST = re.compile(rf"([<>=≤≥]*\s*[-+]?|{_FEW})([\d.,]*\d)(?:({_TO})([\d.,]*\d))?((?![\d.,]).*)", re.ASCII | re.I)   # what's before, a number, a span's other, the rest


def _unit_apart(r):
    """A row's fields r with the unit and flag typed after its number put where they go: "11.4 g/dL H" is 11.4 H, in g/dL."""
    m = csv_labs._VALUE_RE.match(r["value"])
    rest = m[3] if m and len(r["value"]) <= MOST["value"] else ""
    read = rest and csv_labs._after_number(rest, r["unit"], not r["value"][m.start(3) - 1].isspace(), r["test"])
    if not read or not read[0]:
        return r
    return {**r, "value": f"{r['value'][:m.start(3)].strip()} {read[1]}".strip(), "unit": r["unit"] or read[0]}


def _figures_said(r, numbers):
    """What's wrong with a value that wasn't read as a number, or None for one that's words. In a row with a unit or a range, or
    of a lab with numbers here (numbers), one with a figure in it is a number written wrong, but for what papers have in words:
    a span, a titer, a step, a number with some words by it (COUNTED), each with a flag after it or none."""
    v = r["value"]
    if _ALMOST.fullmatch(v):
        return NOT_A_NUMBER
    if _LONG.fullmatch(v):
        return SPAN_LONG
    span = _SPAN.fullmatch(v)
    if span and float(span[1]) > float(span[2]):
        return SPAN_TURNED
    if not (r["unit"] or r["low"] or r["high"] or numbers) or not (any(ch.isdigit() for ch in v) or _LETTERS.fullmatch(v)):
        return None
    v = csv_labs._TRAILING_FLAG.sub("", v).strip()
    if _STEP.fullmatch(v) or _UP_TO.fullmatch(v):
        return None
    span, m = _SPAN.fullmatch(v), _SOME.fullmatch(v)
    rest = span[3] if span else m[1] if m else ""
    said = {w.lower() for w in re.findall(_WORD, rest)} if _PLAIN.fullmatch(rest) else set()
    if span and not rest or said & COUNTED and said <= COUNTED | JOINING:
        return None
    for some in (rest.strip(), *rest.split()[:0 if said & JOINING else 1]):
        read = some and csv_labs._after_number(some, "", not rest[:1].isspace(), r["test"])
        if read and read[0] and not (len(read[0]) == 1 and read[0].isalpha()):   # ("1S": as likely 15)
            return OWN_FIELD
    return ALONE if said or _NAMED.fullmatch(v) else NOT_A_NUMBER


def _joined(before):
    """Whether a dash after this text joins two things ("2-3", "neg-6"), and isn't a minus."""
    return before.rstrip()[-1:].isdigit() or before[-1:].isalpha()


def _worded(before, after):
    """Whether words stand beside a number with a comma, so it may be a list, as papers have types. A span's "to" is none."""
    if re.search(rf"(?:^{_FEW}|\d{_TO})$", before, re.I) or re.match(rf"{_TO}\d", after):
        return False
    return (re.search(r"[^\W\d_]", before) or re.match(r"\s*\(?[^\W\d_]", after) and not _measure(after)) and before[-1:] not in tuple("<>=≤≥")


def _comma(text, m, lists):
    """The number with a comma that m (_COMMA's) found in text: (where it begins, what to write in its place: two where it can be read two ways, first
    without the comma; how that's said; whether it may be a list). None where it's no number."""
    before, after = text[:m.start()], text[m.end():]
    if m[0][0] not in "-+" and re.search(rf"\d{_GAP}$", before) or re.match(rf"{_GAP}\d", after) and not _measure(after):   # (a part of a number is never named for the whole)
        g = _GAPS.fullmatch(text[:m.end()]) if not re.match(rf"{_GAP}\d", after) else None
        if not g or not g[2] and re.search(rf"[\d.,]{_GAP}?$", g[1]):
            return None
        return g.start(3), [re.sub(_GAP, "", g[3]).replace(",", ".")], AS, False
    n = re.sub(r"\s", "", m[0])
    at = m.end() - len(m[0].lstrip())
    if n[0] in "-+":   # (a sign, or what joins two)
        n, at = n[1:], at + 1
    lone = n.count(",") == 1 and "." not in n
    listed = lone and (m[0][0] not in "-+" or _joined(before)) and bool(_LISTED.fullmatch(n)) and _worded(text[:at], after)
    whole, _, part = n.partition(",")
    if re.fullmatch(r"[1-9]\d{0,2}(,\d{3})+(\.\d+)?", n):   # in thousands, or a decimal comma where there's one alone
        return at, [n.replace(",", ""), *([_short(whole, part)] if lone else [])], WITHOUT, listed and bool(lists)
    if lone:
        return at, [f"{whole if re.search('[0-9]', whole) else whole + '0'}.{part}"], POINT, listed and lists is not None
    return None


def comma_said(text, lists=None, why_not=lambda v: None):
    """How to write a text with a number that has a comma in it, or None for one with none: all of it as it was typed, but for the comma. lists: for a
    value, whether its row takes a list. why_not(text): what would be said of it so, None where it's taken; nothing that isn't is ever said to be typed."""
    if _MARKED.search(text):
        return NOT_A_NUMBER
    found = list(_COMMA.finditer(text))
    if not found:
        return None
    ways, listed, at, two, hows, may = ["", ""], "", 0, 0, set(), False
    for m in found:
        got = _comma(text, m, lists)
        if not got or got[0] < at:
            return NOT_A_NUMBER
        start, numbers, how, is_list = got
        between = text[at:start] + (" " if text[start] == "," and text[start - 1:start].isalpha() else "")
        ways = [w + between + n for w, n in zip(ways, (numbers[0], numbers[-1]))]
        listed += between + (" and ".join(x.strip() for x in text[start:m.end()].split(",")) if is_list else numbers[0])
        at, two, may = m.end(), two + (len(numbers) > 1), may or is_list
        hows.add(how)
    ways, listed = [w + text[at:] for w in ways], listed + text[at:]
    taken = [w for w in dict.fromkeys(ways) if not why_not(w)]
    if not taken:
        return why_not(ways[0])
    if may:
        return _list_said(taken, listed if lists else None)
    if len(taken) > 1:
        return f"It can be read two ways. Type {taken[0]}, or {taken[1]}." if two == 1 else f"Its commas can be read two ways. Type {'both' if two == 2 else 'all'} numbers without the comma, or with a point."
    if two and taken[0] == ways[1]:   # (the other way isn't taken: "2-1,250" can't go down to 1.25)
        hows = hows - {WITHOUT} | {POINT}
    return f"{hows.pop() if len(hows) == 1 else AS} {taken[0]}."


def _taken(sent, numbers):
    """comma_said's why_not for the value of a row sent with these fields: what's said of another in its place, None where it's taken."""
    def why_not(v):
        r = _unit_apart({**sent, "value": v})
        (_, got, _, _), = routes_manual.read([routes_manual.Row.model_construct(date="2000-01-01", time="", lab="", **r)])
        return _figures_said(r, numbers) if got and got["x"] is None else None
    return why_not


def _row_problems(r, got, numbers, maybe=None, sent=None):
    """[(field, what's wrong)] of a row's fields r. got: csv_labs.read_row's of it, None where it can't be read. numbers:
    whether its lab here has numbers. maybe: _maybe_list's of its value as sent. sent: its fields before its unit was put apart."""
    bad = _too_long(r)
    for f, why in (("test", NO_TEST), ("value", NO_VALUE)):
        if not r[f]:
            bad[f] = why
    if "value" not in bad:
        lists = not (r["unit"] or r["low"] or r["high"] or numbers)
        why = comma_said((sent or r)["value"], lists, _taken(sent or r, numbers)) or (maybe if lists else None)
        if why is None and got and got["x"] is None:
            why = _figures_said(r, numbers) or (NOT_A_NUMBER if any(part == "value" for part, _ in got["unread"]) else None)
        if why:
            bad["value"] = why
    ends = {f: common.number_text(r[f], False) for f in ("low", "high")}
    for f, x in ends.items():
        if r[f] and f not in bad and (why := comma_said(r[f], None, lambda v: NO_LIMIT if common.number_text(v, False) is None else None) or (NO_LIMIT if x is None else None)):
            bad[f] = why
    if not {"low", "high"} & bad.keys() and None not in ends.values() and ends["low"] > ends["high"]:
        bad["low"] = TURNED
    return [(f, bad[f]) for f in ROW if f in bad]


# ---------------------------------------------------------------- the person's labs

def _fold(name):
    return _payments.clean(str(name), 1000).casefold()


def _by_code(canon, test, code):
    """Whether test is the name an importer gives a result it's told is canon under code, a code the list gives no lab: "Creatinine (LOINC 2161-8)"."""
    return bool(code) and common.canonical_lab(canon, code) is None and common.series_name(canon, code) == test


class _Labs:
    """The labs Labs lists (series.ready), with their results as their reports gave them."""

    def __init__(self, db, pid, uid):
        self.today, self.cfg = settings.local_now(db, uid).date(), settings.merged(db, pid, uid)
        self.ready = series.ready(db, pid, self.today, uid)
        self.rcfg, self.nick = ranges.config(self.cfg), self.cfg.get("labNicknames") or {}
        page = records.page(db, pid) if self.ready else None
        self.page = json.loads(page[0]) if page else {}
        self.raw = self.page.get("labs") or []   # (series.copies names them by their places)
        self.zone = series.zone(db, uid)
        self.shown, self.recorded = collections.defaultdict(list), collections.defaultdict(list)
        for s in self.ready:
            self.shown[_fold(phone_labs._cut(s.name, phone_labs.NAME))].append(s)
            self.recorded[s.recorded].append(s)

    def last(self, s):
        """(series s's latest result up to today, as phone_labs has it, its lab in the records, its point there or None for one in words)."""
        now = [p for p in s.points if not phone_labs._ahead(p, self.today)]
        if not now:
            return None, None, None
        p = now[-1]
        i, n = p.copies[0]
        return p, self.raw[i], self.raw[i]["pts"][n]

    def code(self, s):
        """Its test's code: its source's, else the one its name has."""
        return units._code(self.raw[s.labs[0]])

    def coded(self, some):
        """Whether some are charts recorded by one name that are several tests by their codes: a blood and a urine creatinine."""
        return any(len({self.code(s) for s in some if s.recorded == name} - {None}) > 1 for name in {s.recorded for s in some})

    def codes(self, s):
        return {units._loinc(self.raw[i]) for i in s.labs} - {None}

    def own_code(self, s):
        """The code that s's name was told apart by (_by_code), or None: what's typed by that name hasn't one."""
        return next((code for code in self.codes(s) if any(_by_code(canon, self.test(s), code) for canon in common.lab_defs())), None)

    def test(self, s):
        """Its test's name in the records, where s is one named for its unit too."""
        return units.test_of(self.raw[s.labs[0]])

    def told_apart(self, name):
        """{a chart's key: whether it's by its code} of the charts an importer names as the listed lab recorded as name, but for what it adds to tell them
        apart, by its own rules: the code, "Creatinine (LOINC 2161-8)" (common.series_name), or what it was measured in, "Glucose (urine)" (specimen_base)."""
        if not (canon := common.canonical_lab(name)):
            return {}
        out = {}
        for s in self.ready:
            if (test := self.test(s)) == name:
                continue
            if any(_by_code(canon, test, code) for code in self.codes(s)):
                out[s.key] = True
            elif common.specimen_base(test) == canon:
                out[s.key] = False
        return out

    def lands(self, s, unit):
        """Whether a result in unit, with s's code, is on chart s once it's kept: a chart is of a name and a unit, and one is turned into another unit
        only in its name's first."""
        forms = lambda s: {common.unit_key(self.raw[i].get("unit")) for i in s.labs}   # noqa: E731
        key = common.unit_key(unit)
        if key in forms(s):
            return True
        if there := [o for o in self.recorded[s.recorded] if key in forms(o)]:
            return all(self.code(o) == self.code(s) for o in there)
        if not key:
            return True
        return next((i for i, x in enumerate(self.raw) if isinstance(x, dict) and x.get("name") == s.recorded and not x.get("watch") and x.get("pts")), None) in s.labs

    def units(self, recorded, chart=None):
        """[(when its latest number was, the unit as its report has it)] of the test of the lab recorded so, the latest first, each unit once ("" for
        none), then the one Labs shows it in: of every chart of that test, as one in a unit that can't be turned into the others' has its own,
        "Neutrophils (K/uL)". By that name, of that chart alone; and of chart alone, one of several tests of its name (coded)."""
        there = [chart] if chart else self.recorded.get(recorded) or ()
        if there and not chart and units.test_of(self.raw[there[0].labs[0]]) == recorded:
            there = [s for s in self.ready if s.test == there[0].test]
        had = {}
        for s in there:
            for p in s.points:
                for i, _ in () if phone_labs._ahead(p, self.today) else p.copies:
                    unit = str(self.raw[i].get("unit") or "").strip()
                    key = common.unit_key(unit)
                    if key not in had or p.t > had[key][0]:
                        had[key] = p.t, unit
        for s in there if any(u for _, u in had.values()) else ():
            had.setdefault(common.unit_key(s.unit), (-math.inf, s.unit))
        return sorted(had.values(), key=lambda x: (-x[0], not x[1]))

    def on(self, day):
        """[(lab in the records, its result there, whether it's in words)] of the person's day (as series.ready has it), a time kept in
        another zone put in theirs."""
        out, near = [], {(datetime.date.fromisoformat(day) + datetime.timedelta(n)).isoformat() for n in (-1, 0, 1)}
        for x in self.raw:
            if not isinstance(x, dict) or x.get("watch") or not isinstance(x.get("name"), str):
                continue
            for p, words in [(p, False) for p in x.get("pts") or []] + [(p, True) for p in x.get("txt") or []]:
                t = str(p[0])
                if series._TIME.fullmatch(t) and t[:10] not in near or (ms := self.zone.instant(t)) is None or self.zone.day(ms) != day:
                    continue
                if (w := crossmatch._when(t)) and w[1] and w[1].tzinfo:   # (a second past, as noon and midnight are how a day alone is kept)
                    t = (datetime.datetime(1970, 1, 1, 0, 0, 1) + datetime.timedelta(milliseconds=(ms + self.zone.offset(ms)) // 60000 * 60000)).isoformat()
                out.append((x, [t, *p[1:]], words))
        return out

    def numbers(self, recorded):
        """Whether the lab recorded so has a result that's a number."""
        return any(s.points for s in self.recorded.get(recorded) or ())

    def at(self, s):
        """When series s was last measured, to list the latest first."""
        every = [*s.points, *s.texts]
        return max((p.t for p in every if not phone_labs._ahead(p, self.today)), default=min(p.t for p in every) - 10 ** 15)

    def find(self, name):
        """[the series Labs shows under name], those written just so first, else those the records have under it."""
        some = self.shown.get(_fold(name)) or [s for r, ss in self.recorded.items() if _fold(r) == _fold(name) for s in ss]
        return [s for s in some if s.name == name] or some

    def name(self, recorded, new):
        """The name Labs has for the lab recorded so once it's saved. new: those of this save."""
        if recorded in self.recorded:
            return self.recorded[recorded][0].name
        return common.display_name(recorded, self.nick, common.lab_names([*self.recorded, *new]))


def _known():
    """{the name Sanguity shows for a lab it knows, folded: the lab}."""
    return {_fold(common.lab_display(n) or n): n for n in common.lab_defs()}


def _factor(test, unit, to):
    """What turns a value in unit into one in to, None where nothing does; 1 where either isn't said."""
    return units.lab_factor(common.canonical_lab(test) or test, unit, to) if unit.strip() and to.strip() else 1


def _performed(db, pid, labs, lasts, what="lab"):
    """{a series' key: the laboratory its last result says did it, or its "specimen" (what)}. lasts: [(key, its lab in the records, its point)]."""
    days = {(s.get("imp"), str(p[0])[:10]) for _, s, p in lasts}
    events = [e for e in labs.page.get("events") or [] if e.get("k") == "labitem" and (e.get("imp"), str(e.get("t"))[:10]) in days]
    got = records.details(db, pid, [e["id"] for e in events]) if events else None
    details = json.loads(got[0])["details"] if got else {}
    rows, out = crossmatch._rows({"events": events, "details": details}), {}
    for key, s, p in lasts:
        for i, _ in crossmatch._at(rows, s, p):
            if lab := phone_review.line(details[str(i)].get(what), 60):
                out[key] = lab
    return out


def form(db, pid, uid):
    """The answer for a form that's opened, as the module says."""
    labs = _Labs(db, pid, uid)
    order = sorted(labs.ready, key=labs.at, reverse=True)
    lasts = {s.key: labs.last(s) for s in order}
    by = _performed(db, pid, labs, [(k, s, p) for k, (_, s, p) in lasts.items() if p])
    yours, had = [], set()
    for s in order:
        name = phone_labs._cut(s.name, phone_labs.NAME)
        if _fold(name) in had:   # (two labs of one name: which is asked once it's typed)
            continue
        had.add(_fold(name))
        s = next((x for x in order if x.recorded == s.recorded and x.unit), s)   # (its results without a unit are a series of their own)
        _, lab, p = lasts[s.key]
        unit = str((lab or labs.raw[s.labs[0]]).get("unit") or "").strip()
        of = series._range_words(series._judged(lab, p, {})) if p else None
        what = " ".join(x for x in (of, _unit_said(unit)) if x)
        yours.append({"name": name, "unit": plainwords.line(unit), "hint": f"{'Range' if of else 'Unit'} last time: {', '.join(x for x in (what, by.get(s.key)) if x)}" if what else None})
    recorded = {n for n in labs.recorded}
    known = [common.lab_display(n) or n for n in common.lab_defs() if n not in recorded]
    return {"today": labs.today.isoformat(), "yours": yours, "labs": sorted((n for n in known if _fold(n) not in had), key=str.casefold), "units": list(UNITS)}


# ---------------------------------------------------------------- in words

def _day_said(at, today, *more):
    """"Fri, Apr 3, 2026, 8:30 AM, 38 weeks ago", and more; without a time "Apr 3, 2026, …". at: the time as it's kept."""
    kept = routes_manual._display(at)
    said = plainwords.moment_said(kept) if len(kept) > 10 else plainwords.day_said(kept)
    return ", ".join([said, phone_labs._age(kept[:10], today)[0].removeprefix("last taken "), *(x for x in more if x)])


def _birth_said(day, cfg):
    """What's said of a day before the person's birth date, or None."""
    born = person.of(cfg)["birthDate"]
    return f"This is before the birth date, {phone_review._date(born)}." if born and day < born else None


def _value_said(x, p, words=False):
    """A result the records have, its value and unit in words. x: its lab there, p: its point."""
    if words:
        return phone_review.quoted(p[1])
    q = series._judged(x, p, {})
    series._apart(q)
    return " ".join(y for y in (q["text"] or series._short(q["v"]), _unit_said(str(x.get("unit") or ""))) if y)


def _range_said(p):
    """A number's range and flag. p: series._judged's."""
    words = series._range_said(p)
    if words is None:
        return f"flagged {phone_labs.FLAG_SAID[_flag(p)].lower()}, {phone_labs.NO_RANGE}" if _flag(p) in ("low", "high") else \
            f"flagged, {phone_labs.NO_RANGE}" if _flag(p) else phone_labs.NO_RANGE
    both, flag = p["lo"] is not None and p["hi"] is not None, _flag(p)
    if flag == "low" and p["lo"] is not None and p["v"] <= p["lo"]:
        return f"below {words}" if both else f"below its range, {words}"
    if flag == "high" and p["hi"] is not None and p["v"] >= p["hi"]:
        return f"above {words}" if both else f"above its range, {words}"
    if flag:
        return f"flagged{'' if flag == 'flagged' else ' ' + flag}, range {words}"
    return f"within {words}" if both else f"within its range, {words}"


def _flag(p):
    f = str(p["flag"] or "").strip()
    return series.FLAGS.get(f[:1].upper(), "flagged") if f else None


def _unit_said(unit):
    return units.said(phone_review.line(plainwords.line(unit), 40))


def _result(name, r, s, labs):
    """(a result's name and value with its unit, its range and flag, its flag as _flag has it), as it'll be kept. s: the lab it's on, by its test's name, as the person's own
    ranges are, not one name_apart gave it; r: read_row's."""
    if r["x"] is None:
        of = series._range_words({"lo": r["lo"], "hi": r["hi"], "edge": r["edge"]})
        flag = _flag(r)   # (one written after the words, which Labs shows)
        return " ".join(x for x in (name, phone_review.quoted(r["reported"]), _unit_said(s["unit"] or r["unit"])) if x), \
            (f"flagged{'' if flag == 'flagged' else ' ' + flag}, " if flag else "") + (f"{NOT_COMPARED} {of}" if of else IN_WORDS), flag
    p = series._judged(s, [r["t"], r["x"], r["lo"], r["hi"], r["flag"], r["reported"], "", r["edge"]], labs.rcfg)
    series._apart(p)   # ("80 H" is said 80, as Labs does)
    return f"{name} {' '.join(x for x in (p['text'], _unit_said(r['unit'])) if x)}", _range_said(p), _flag(p)


def _beside(recorded, r, labs, known, chart=None):
    """The sentences after a result: that its unit is missing, or that it's far from the last one, or that no lab is called so. chart: the one it's
    on, of several of its name (coded)."""
    there = [chart] if chart else labs.recorded.get(recorded) or []
    if not there:
        return [] if known else [NEW_LAB]
    had = labs.units(recorded, chart)
    for s in sorted(there, key=lambda s: not s.unit) if r["x"] is not None else ():
        last, lab, p = labs.last(s)
        v, unit = (series._num(p[1]), str(lab.get("unit") or "")) if last else (None, "")
        f = _factor(recorded, r["unit"], unit) if last else None
        if v is None or f is None:
            continue
        said = _unit_said(next((u for _, u in had if u), ""))
        words = [f"No unit: {'last time it' if had[0][1] else 'the last one with a unit'} was in {said}."] if said and not r["unit"] else []
        x = float(r["x"]) * float(f)
        if x != v and not (x and v and 1 / FAR < x / v < FAR):
            words.append(f"{'Last time it' if last.t >= had[0][0] else 'An earlier one'} was {_value_said(lab, p)}.")
        return words
    return []


# ---------------------------------------------------------------- what's asked

def _hash(*of):
    return hashlib.sha256(json.dumps(of).encode()).hexdigest()[:16]


def _picked(q, answers):
    """q (phone_review._ask's) with the answer sent for it, where that's one it offers."""
    a, q["shown"] = q["ask"], True
    v = answers.get(a["id"])
    if phone_review._fits(q, v):
        a["picked"] = v
    return q


def _lab_ask(name, some, labs):
    """Which of the labs Labs shows under one name is meant."""
    def said(s):
        last = max((*s.points[-1:], *s.texts[-1:]), key=lambda p: p.t)
        return f"{s.recorded}: {phone_labs._cut(last.said, 40)}{' ' + s.unit if s.unit and not phone_labs._in_words(last) else ''}, {phone_review._date(last.day)}"
    return phone_review._ask("lab:" + _hash(_fold(name)), f"You have more than one lab called {phone_review.quoted(name)}. Which one is it?",
                             [(s.key, said(s)) for s in some], True, kind="lab")


def _chart_ask(name, some, labs, apart, specimens, r, several):
    """Which of several tests recorded by one name (_Labs.coded), or by one the importer told apart (apart: _Labs.told_apart's), result r, as it was typed,
    is of: each with its last value, its day and, where that's known, what it was measured in; a code only where nothing else tells two apart.
    several: whether there are more results of that name in the form."""
    q = _lab_ask(name, some, labs)
    q["ask"]["id"] = "lab:" + _hash(_fold(name), r["value"], r["unit"])
    if several:
        q["ask"]["said"] = q["ask"]["said"].replace("Which one is it?", f"Which one is {' '.join(x for x in (phone_review.line(r['value'], 40), _unit_said(r['unit'])) if x)}?")
    whole = [o["said"] for o in q["ask"]["options"]]
    for o, s in zip(q["ask"]["options"], some):
        if apart.get(s.key):
            o["said"] = some[0].recorded + o["said"].removeprefix(phone_review.line(s.recorded, phone_review.LINE))
        if s.key in specimens:   # (its report's own word: the records give all labs of a name one panel)
            o["said"] += f", {specimens[s.key]}"
    said = collections.Counter(o["said"] for o in q["ask"]["options"])
    for o, w in zip(q["ask"]["options"], whole):
        o["said"] = o["said"] if said[o["said"]] == 1 else w
    return q


def _unit_asks(c):
    """The unit questions of what routes_manual.checked read, in the review's words: here nothing came in a file. Another test's
    value is made from its name and unit, never its place in the list: that has the labs being typed in it."""
    out = phone_review._unit_asks(c.unit_plan["asked"])
    for q, e in zip(out, c.unit_plan["asked"]):
        to = {f"other:{i}": "other:" + _hash(t["name"], common.unit_key(t.get("unit"))) for i, t in enumerate(e["targets"])}
        q["send"] = {to.get(v, v): x for v, x in q["send"].items()}
        for o in q["ask"]["options"]:
            o["value"] = to.get(o["value"], o["value"])
        q["ask"]["id"] = "unit:" + c.unit_keys[q["ref"]]
        q["ask"]["said"] = q["ask"]["said"].replace(". This file has it in ", ". You've typed it in ")
    return out


def _no_unit_ask(recorded, name, offered, latest, value, several):
    """Which unit a number typed without one is in: its test's units (offered, the latest first), or none. latest: whether its last number had the
    first of them. value: as it was typed, so that an answer is for it alone."""
    name, said = phone_review.line(name, 80), [_unit_said(u) for u in offered]
    if len(offered) == 1:
        return phone_review._ask("no-unit:" + _hash(recorded, offered[0], value), f"{f'Last time {name}' if latest else f'The last {name} with a unit'} was in {said[0]}. "
                                 f"Is {value if several else 'this one'} too?", [("yes", f"Yes, in {said[0]}"), ("no", "No unit")], True, kind="no-unit", send={"yes": offered[0]})
    send = {"in:" + _hash(u): u for u in offered}
    have = phone_review._and([f"in {x}" for x in said]) if len(said) < 4 else f"in {len(said)} units"
    return phone_review._ask("no-unit:" + _hash(recorded, offered, value), f"You have {name} {have}. Which unit is {value if several else 'it'} in?",
                             [*((v, f"In {x}") for v, x in zip(send, said)), ("no", "No unit")], True, kind="no-unit", send=send)


def _already_ask(those, one):
    return phone_review._ask("already:" + _hash(sorted(those)), f"Save {'it' if one else 'them'} again?",
                             [("leave", f"No, leave {'it' if one else 'them'} out"), ("again", "Yes, keep both" if one else "Yes, save them again")], False, "leave", kind="already")


def _already_said(those, again):
    if len(those) == 1:
        return f"{those[0]} is already here.{' Both will be kept.' if again else ''}"
    names = ", ".join(those[:3]) + f" and {len(those) - 3} more" if len(those) > 3 else phone_review._and(those)
    return f"{len(those)} of these are already here: {names}.{' Both of each will be kept.' if again else ''}"


# ---------------------------------------------------------------- results

def _same_value(s, p, r, x, q, words):
    """Whether typed result r (as a point, p, of lab s) and result q of lab x say one thing: one number, or the same words in any letter case."""
    if r["x"] is None or words:
        return r["x"] is None and words and _fold(r["reported"]) == _fold(q[1])
    return crossmatch.same_value(s, p, x, q)


def _point(r):
    return [r["t"], r["x"], r["lo"], r["hi"], r["flag"], r["reported"], "", r["edge"]]


def _charts(labs, prefs):
    """The chart each of labs (named by units.name_apart) is on, as Labs puts them together (series._in_units, _joined): its name and the unit it's shown in."""
    units.annotate({"labs": labs})
    chosen, first = [units.choose(s.get("conv"), prefs) for s in labs], {}
    for s, uc in zip(labs, chosen, strict=True):
        if s.get("pts") and not s.get("watch"):
            first.setdefault(s.get("name"), uc)
    in_ = lambda s, uc: uc[0] if uc else s["join"][0] if s.get("join") and not first.get(s.get("name")) else s.get("unit")   # noqa: E731
    return [(s.get("name"), common.unit_key(units.said(in_(s, uc)) or "")) for s, uc in zip(labs, chosen, strict=True)]


def _another_said(chart, named):
    """What to do where two results alike are meant for two tests of one name: the question of which it is (_chart_ask) is one for both. chart: the one picked, if
    any; named: those with a whole name of their own (_Results._chart), which is typed for one of the two."""
    if other := next((s for s in named if s is not chart), None):
        return f" If it's another test, type its whole name, like “{phone_review.line(other.recorded, 80)}”."
    return f" If one of them is another test, pick that one above, and type “{phone_review.line(chart.recorded, 80)}” for the other." if named else ""


def _here(c, on):
    """The numbers of the rows whose result is here already: found as an import's are, or the same value or words of the same
    test at that time from anywhere (crossmatch's rules), which the web page leaves for Labs to ask about. on: _Labs.on's."""
    of, out = {n: c.lab["labs"][i] for i, ns in c.row_series.items() for n in ns}, set()
    for n, r, *_ in c.got:
        s, p = of[n], _point(r)

        def same(x, q, words):
            if s.get("loinc") not in (None, units._code(x)):   # (another test of its name: _Labs.coded)
                return False
            mine = {"name": s["name"], "unit": r["unit"], "key": s.get("key")}
            if x["name"] == s["name"]:   # (one named for its unit is still its test: units.test_of)
                mine.update(name=units.test_of(x), key=x.get("key"), loinc=x.get("loinc"))
            return crossmatch.same_test(mine, x) and crossmatch.same_time(p[0], q[0]) and _same_value(mine, p, r, x, q, words)
        if c.dup_rows.get(n) or n in c.copy_rows or any(same(*x) for x in on):
            out.add(n)
    return out


class _Typed:
    """What a form's fields became. problems, asks (phone_review._ask's), said, flags, already, button: the answer's. body, c: what
    routes_manual.save takes, None with nothing to save."""

    def __init__(self, db, pid, uid, sent, answers):
        self.db, self.pid, self.uid, self.answers = db, pid, uid, answers
        self.now, self.files = settings.local_now(db, uid), routes_manual._Files(db, pid)   # (none is ever named here)
        self.flags = []
        self.settled = []   # the unit questions with one answer, which is a chart that's here: given, and never asked
        self.problems, self.asks, self.said, self.already, self.button, self.body, self.c = [], [], [], None, None, None, None
        self.read(sent, uid)

    def bad(self, row, found):
        self.problems += [{"row": row, "field": f, "said": w} for f, w in found]
        return bool(found)

    def _beside(self, t, time, what):
        """What's said after the day: that it's before the birth date, and that a time typed as noon isn't kept."""
        why = [f"{what} at noon is kept as the day alone." if time and _clock(time) == "12:00" else None, _birth_said(t[:10], settings.merged(self.db, self.pid, self.uid))]
        return "".join(f"{' ' if n else '. '}{w}" for n, w in enumerate(filter(None, why)))

    def left_out(self, those, what):
        """Whether what's here already is left out. those: each in words; what: what tells it from another."""
        q = _picked(_already_ask(what, len(those) == 1), self.answers)
        again = q["ask"]["picked"] == "again"
        self.already, self.body.keep_duplicates = _already_said(those, again), again
        return q, not again

    def picks(self):
        """The unit questions' answers, as routes_manual.save takes them."""
        return {q["ref"]: routes_manual.UnitPick.model_construct(**{"target": None, **q["send"][q["ask"]["picked"]], "key": self.c.unit_keys[q["ref"]]})
                for q in [*self.asks, *self.settled] if q["kind"] == "unit"}


class _Results(_Typed):
    """Results typed in from one paper: one day, one laboratory."""

    def read(self, sent, uid):
        self.labs, self.known, rows = _Labs(self.db, self.pid, uid), _known(), sent.get("rows")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise Refused(400, UNREAD)
        if len(rows) > ROWS:
            raise Refused(400, TOO_MANY)
        head = _fields(sent, ("day", "time", "lab"))
        self.time = head["time"]
        at, found = _when(head["day"], head["time"], self.now)
        stop = self.bad(None, found + list(_too_long({"lab": head["lab"]}).items()))
        self.sent = {n: _fields(r, ROW) for n, r in enumerate(rows)}
        typed_ = [(n, _unit_apart(r)) for n, r in self.sent.items()]
        typed_ = [(n, r) for n, r in typed_ if any(r[f] for f in ROW if f != "unit")]   # (a unit alone is the form's)
        self.maybe = {n: _maybe_list(rows[n]["value"]) for n, r in typed_ if r["value"] and len(r["value"]) <= MOST["value"]}
        good = self._good(typed_, at or (self.now.date().isoformat(), ""), head["lab"])
        if good and not stop:   # (with no day, what's here already can't be told)
            self._look(good)
        elif not good:
            self.asks = self.charts   # (one picked by mistake can be picked again)

    def _chart(self, n, r, several):
        """(whether result n's name is of several tests (_Labs.coded, told_apart), the chart picked for it, or None while that's asked, the question,
        those of them with a whole name of their own, "Glucose (urine)")."""
        some = self.labs.find(r["test"])
        apart = self.labs.told_apart(self.labs.test(some[0])) if some else {}
        some = some + [s for s in self.labs.ready if s.key in apart and s not in some]
        if not apart and not self.labs.coded(some):
            return False, None, None, []
        lasts = [(s.key, self.labs.raw[i], self.labs.raw[i]["pts"][m]) for s in some for p in s.points[-20:] for i, m in p.copies[:1]]   # (the latest to say it: one typed in doesn't)
        q = _picked(_chart_ask(r["test"], some, self.labs, apart, _performed(self.db, self.pid, self.labs, lasts, "specimen"), self.sent[n], several), self.answers)
        return True, next((s for s in some if s.key == q["ask"]["picked"]), None), q, [s for s in some if s.key in apart]

    def _good(self, typed_, at, lab):
        """[(place, routes_manual's row)] of the rows with nothing wrong."""
        out, had, self.no_unit, self.charts, self.chart = [], {}, [], [], {}   # chart: {place: the chart picked, None while it's asked}, of those of several
        names = collections.Counter(_fold(r["test"]) for _, r in typed_)
        bare = collections.Counter(_fold(self._lands(r["test"])) for _, r in typed_ if not r["unit"])

        def read(r):
            row = routes_manual.Row.model_construct(date=at[0], time=at[1], lab=lab, **r)
            (_, got, _, _), = routes_manual.read([row])
            return row, got
        for n, r in typed_:
            row, got = read(r)
            several, chart, q, named = self._chart(n, r, names[_fold(r["test"])] > 1) if got else (False, None, None, [])
            if got and got["x"] is not None and not r["unit"] and (chart or not several) and (unit := self._unit(r, bare, chart)):
                r = {**r, "unit": unit}
                row, got = read(r)
            found = _row_problems(r, got, self.labs.numbers(self._lands(r["test"])), self.maybe.get(n), self.sent[n])
            if not found and got is None:
                found = [("value", UNREAD)]
            if not found and len(r["test"]) > NEW_NAME and not self.labs.find(r["test"]):
                found = [("test", f"This name is too long: {NEW_NAME} characters at most.")]
            if not found:
                same = (chart.key if chart else _fold(self._lands(r["test"])), got["cmp"], _fold(got["reported"]) if got["x"] is None else got["x"], common.unit_key(got["unit"]))
                if same in had:
                    found = [("test", f"This is the same as result {had[same] + 1}." + _another_said(chart, named))]
                had.setdefault(same, n)
            stuck = not found and chart and got["x"] is not None and not self.labs.lands(chart, r["unit"])
            if stuck:
                its, typed_in = (_unit_said(str(u or "")) for u in (self.labs.raw[chart.labs[0]].get("unit"), r["unit"]))
                found = [("unit", f"That {phone_review.line(chart.name, 80)} {f'is in {its}' if its else 'has no unit'} here, and {f'in {typed_in}' if typed_in else 'without a unit'} it would be another lab's. "
                                  + (f"Type it in {its}." if its else "Leave the unit out."))]
            if several and (stuck or not found):
                self.chart[n] = chart
                if q["ask"]["id"] not in {x["ask"]["id"] for x in self.charts}:
                    self.charts.append(q)
            if not self.bad(n, found):
                out.append((n, row))
        return out

    def _unit(self, r, bare, chart=None):
        """The unit of a number typed without one, where it's said to be in one its test has: asked (self.no_unit), once it's known which
        lab it is. bare: how many rows of each lab have no unit. chart: the one picked, of several tests of its name."""
        some = [chart] if chart else self.labs.find(r["test"])
        if len({s.recorded for s in some}) > 1:
            q = _picked(_lab_ask(r["test"], some, self.labs), self.answers)
            some = [s for s in some if s.key == q["ask"]["picked"]]
            if not some:
                return ""
        to = some[0].recorded if some else self._lands(r["test"])
        had = self.labs.units(to, chart)
        offered = [u for _, u in had if _unit_said(u) and len(u) <= MOST["unit"]]
        if not offered or offered[0] != next(u for _, u in had if u):   # (the last one can't be typed, or be seen)
            return ""
        q = _picked(_no_unit_ask(to, self.labs.recorded[to][0].name, offered, bool(had[0][1]), r["value"], bare[_fold(to)] > 1), self.answers)
        if q["ask"]["id"] not in {x["ask"]["id"] for x in self.no_unit}:
            self.no_unit.append(q)
        return q["send"].get(q["ask"]["picked"], "")

    def _lands(self, name):
        some = self.labs.find(name)
        return some[0].recorded if some else common.canonical_lab(name) or self.known.get(_fold(name)) or name

    def _own(self, rows):
        """({row number: the lab it goes in} for those typed by a name Labs has, the rows, that lab's name in place of theirs
        where they'd go elsewhere by it, {row number: (the code, the name) of the chart it goes to},
        {row number: its test} for those whose test has a chart). Asks which where two labs have it, or two charts of one test in one unit,
        where one's records give a code and the other's don't."""
        own, out, asked, codes, charted = {}, [], {}, {}, {}
        here = collections.defaultdict(lambda: collections.defaultdict(list))   # {test: {unit: its labs in the records}}
        for i, s in enumerate(self.labs.raw):
            if isinstance(s, dict) and not s.get("watch"):
                here[units.test_of(s)][common.unit_key(s.get("unit"))].append(i)
        self.unsure = set()   # the rows it's asked of which chart they're for
        for k, (n, row) in enumerate(rows, start=1):
            some, name = [chart] if (chart := self.chart.get(n)) else self.labs.find(row.test), _fold(row.test)
            if len({s.recorded for s in some}) > 1 and n not in self.chart:
                if name not in asked:
                    asked[name] = _picked(_lab_ask(row.test, some, self.labs), self.answers)
                    self.asks.append(asked[name])
                some = [s for s in some if s.key == asked[name]["ask"]["picked"]] or some
            if chart and (code := self.labs.code(chart)):
                codes[k] = code, self.labs.test(chart)
            if some:
                own[k] = self.labs.test(some[0])
            to, unit = own.get(k) or self._lands(row.test), common.unit_key(row.unit)
            if to in here:
                charted[k] = to
            if n not in self.chart and to in here:
                there = here[to].get(unit)
                if there:
                    on = [s for s in self.labs.ready if not {*there}.isdisjoint(s.labs)]
                    if len(on) > 1:
                        q = _lab_ask(to, on, self.labs)
                        q["ask"]["id"] = "lab:" + _hash(_fold(to), unit)
                        q = _picked(q, self.answers)
                        if q["ask"]["id"] not in {x["ask"]["id"] for x in self.asks}:
                            self.asks.append(q)
                        if q["ask"]["picked"] is None:
                            self.unsure.add(k)
                        there = [i for s in on if s.key == q["ask"]["picked"] for i in s.labs if i in there]
                # (the records' code: without it a result is another test's, with a chart of its own)
                its = {units._loinc(self.labs.raw[i]) for i in there or [i for x in here[to].values() for i in x]}
                if None not in its and (there or len(its) == 1):
                    codes[k] = units._loinc(self.labs.raw[there[0]]) if there else next(iter(its)), to
                elif not there and (code := self.labs.own_code(some[0]) if some else None):
                    codes[k] = code, to
            out.append(row if (common.canonical_lab(row.test) or row.test) == to else row.model_copy(update={"test": to}))
        return own, out, codes, charted

    def _check(self, rows):
        """routes_manual.checked's of the rows, as body and c. Whether nothing's wrong with them."""
        self.asks, self.settled, self.places = [*self.charts], [], [n for n, _ in rows]
        own, named, codes, charted = self._own(rows)
        self.asks += self.no_unit
        self.body = routes_manual.Rows.model_construct(rows=named, items=[], units={}, save=True, keep_duplicates=False)
        self.c = routes_manual.checked(self.db, self.pid, self.body, self.files, own, codes, charted)
        self.names = self._names()   # (with nothing asked yet: as what's here already is said)
        # (what's let through here and isn't there: said, never passed over)
        return not any([self.bad(rows[k - 1][0], [("value", f"This result {'; '.join(why)}.")] if why else []) for k, _, why, _ in self.c.got])

    def _look(self, rows):
        if not self._check(rows):
            return
        q, on = None, self.labs.on(rows[0][1].date)
        here = sorted(k for k in _here(self.c, on) if self.chart.get(rows[k - 1][0], True))   # (not before it's known which of several it is)
        if here:
            of = f" on {phone_review._date(rows[0][1].date)}" if len(here) == 1 else ""
            q, out = self.left_out([self._words(k)[0] + of for k in here], [[getattr(rows[k - 1][1], f) for f in ("date", "time", "test", "value", "unit")] for k in here])
            if out:
                rows, here = [r for k, r in enumerate(rows, start=1) if k not in here], []
                if not rows or not self._check(rows):
                    self.asks, self.c = [*self.charts, *self.no_unit, q], None
                    return
        if not phone_review._open(self.asks):   # (which lab it is comes first: its unit is what's asked next)
            for q_, e in zip(_unit_asks(self.c), self.c.unit_plan["asked"], strict=True):
                if len(q_["ask"]["options"]) == 1 and self._charted(e):
                    q_["ask"]["picked"] = q_["ask"]["options"][0]["value"]
                    self.settled.append(q_)
                else:
                    self.asks.append(_picked(q_, self.answers))
        self.names = self._names()
        self.asks += [q] if q else []
        first, had = self.c.got[0][1], {}
        self.flags = [None]   # (the day's)
        self.said = [_day_said(first["t"], self.labs.today, first["lab"] and f"from {first['lab']}") + self._beside(first["t"], self.time, "A result")]
        for k, r, *_ in self.c.got:
            head, tail, more, flag = self._words(k)
            i, p, name = self._at(k), _point(r), self.names[self._at(k)]
            code, asked = self.c.lab["labs"][i].get("loinc"), self.chart.get(rows[k - 1][0], True) is None
            other = next((n for n, r2, p2 in had.get((name, code), ()) if not _same_value(self.c.lab["labs"][i], p, r, {"name": name, "unit": r2["unit"]},
                                                                               p2 if r2["x"] is not None else [r2["t"], r2["reported"]], r2["x"] is None)), None)
            if other is not None:
                more.append(f"Result {other + 1} is the same test at the same time.")
            had.setdefault((name, code), []).append((rows[k - 1][0], r, p))
            there = [(x, q_, w) for x, q_, w in on if x["name"] == name and code in (None, units._code(x)) and crossmatch.same_time(p[0], q_[0])] if k not in here and not asked else []
            if there:   # (another value, or it'd be here already)
                x, q_, w = there[0]
                more.append(f"That {'day' if any(crossmatch._when(t)[2] for t in (p[0], q_[0])) else 'time'} has another already: {_value_said(x, q_, w)}.")
            self.said.append(f"{head}, {tail}" + (". " + " ".join(more) if more else ""))
            self.flags.append(flag and {"flag": flag, "flag_said": phone_labs.FLAG_SAID[flag]})
        self.button = f"Save {phone_review._n(len(rows), 'result', 'results')}"

    def _charted(self, e):
        """Whether results kept as their own chart, the one answer to unit question e, go to one that's here: of that test, in that unit, by no other code."""
        codes = {self.c.lab["labs"][i].get("loinc") for i in e["of"]} - {None}
        return any(isinstance(s, dict) and s.get("name") == e["apart"] and units.test_of(s) == e["test"] and common.unit_key(s.get("unit")) == common.unit_key(e["unit"])
                   and codes <= {units._code(s)} for s in self.labs.raw)

    def _names(self):
        """The name each of c.lab's labs has in the records once it's saved, by the answers given now and those remembered: as
        routes_manual.save names it, then as the records do as they're put together (units.name_apart). The one place a name to
        be said is worked out, and each lab's test (self.tests), which its range is found by. A lab still asked about has its test's name."""
        c, picked = self.c, {q["ref"]: q for q in [*self.asks, *self.settled] if q["kind"] == "unit" and q["ask"]["picked"] is not None}
        picks = unitreview.choices(c.unit_plan, {ref: q["send"][q["ask"]["picked"]] for ref, q in picked.items()})
        new = labmap.apply(c.lab, picks["rename"])["labs"]
        chosen = unitchoices.chosen(self.db, self.pid)
        chosen.update({unitchoices.lookup(test, code, unit): {"choice": choice, "to_unit": to} for test, code, unit, choice, to in picks["unit"]})
        every = [{**s} for s in [*(s for s in self.labs.raw if isinstance(s, dict)), *new]]
        units.name_apart({"labs": every}, lambda *of: chosen.get(unitchoices.lookup(*of)))
        asked = {i for e in c.unit_plan["asked"] if e["ref"] not in picked for i in e["of"]}
        mine = every[len(every) - len(new):]
        self.tests = [units.test_of(s) for s in mine]
        keys = _charts(every, self.labs.cfg.get("units"))
        old, tests = {*keys[:-len(new)]}, {units.test_of(s) for s in every[:-len(new)] if not s.get("watch")}
        told = {i for e in c.unit_plan["asked"] for i in e["of"]}   # (its question says so)
        self.starts = {i for i, key in enumerate(keys[-len(new):]) if key not in old and self.tests[i] in tests and i not in told}
        return [self.tests[i] if i in asked else s["name"] for i, s in enumerate(mine)]

    def _at(self, k):
        """The place in c.lab's labs of row k's."""
        return next(i for i, ns in self.c.row_series.items() if k in ns)

    def _words(self, k):
        """(row k's name and value, its range and flag, [what's said after it], its flag)."""
        r, i = self.c.got[k - 1][1], self._at(k)
        to, unit = self.names[i], self.c.lab["labs"][i]["unit"]
        name = phone_review.line(self.labs.name(to, self.names), phone_labs.NAME)
        head, tail, flag = _result(name, r, {"name": self.tests[i], "unit": unit}, self.labs)
        place = self.places[k - 1]
        chart = self.chart.get(place)
        if place in self.chart and not chart or k in self.unsure:
            return head, tail, [], flag
        starts = [NEW_CHART] if i in self.starts and r["x"] is not None else []
        return head, tail, _beside(to, r, self.labs, bool(common.canonical_lab(r["test"]) or self.labs.find(r["test"])), chart if chart and chart.recorded == to else None) + starts, flag


# ---------------------------------------------------------------- a visit

class _Visit(_Typed):
    def read(self, sent, uid):
        v = _fields(sent, ("day", "time", *VISIT))
        at, found = _when(v["day"], v["time"], self.now)
        self.bad(None, found + list(_too_long({f: v[f] for f in VISIT}).items()))
        if not any(v[f] for f in VISIT):
            if sent.get("save") is True:
                self.bad(None, [("title", NO_VISIT)])
            return
        if self.problems:
            return
        item = {"kind": "visit", "date": at[0], "time": at[1], **{f: v[f] for f in VISIT}}
        self.body = routes_manual.Rows.model_construct(rows=[], items=[item], units={}, save=True, keep_duplicates=False)
        c = routes_manual.checked(self.db, self.pid, self.body, self.files)
        rec, = c.recs
        if self.bad(None, [("day" if f == "date" else f, f"This visit {why}.") for f, why in rec["fields"].items()]):
            return
        made = rec["parts"]["events"][0]
        e, d = made["event"], made["detail"]
        if c.found.get(rec["n"]):
            q, out = self.left_out([f"{e['title']} on {phone_review._date(e['t'][:10])}"], [[*at, e["title"], d["where"], d["who"]]])
            self.asks = [q]
            if out:
                return
        self.c = c
        self.said = [_day_said(e["t"], self.now.date()) + self._beside(e["t"], v["time"], "A visit"), e["title"], *(f"{label}: {phone_review.line(d[f], phone_review.NOTE)}" for f, label in
                     (("who", "With"), ("where", "At"), ("dx", "Diagnosis"), ("note", "Note")) if d[f])]
        self.flags = [None] * len(self.said)
        self.button = "Save this visit"


# ---------------------------------------------------------------- the answer

KINDS = {"labs": _Results, "visit": _Visit}
ASKED = ("lab:", "no-unit:", "unit:", "already:")   # how every question's id starts


def _answer(t):
    out = {"problems": t.problems, "said": t.said, "flags": t.flags, "asks": [q["ask"] for q in t.asks], "already": t.already, "button": t.button,
           "can_save": bool(t.button) and not t.problems and not phone_review._open(t.asks)}
    kept = [[r.model_dump() for r in t.body.rows], t.body.items] if t.body and t.button else []   # (whole: a note is said cut short)
    return {**out, "mark": _hash(out, kept), "import": None}


def typed(db, pid, who, sent, ip=None):
    """The answer for what's in the form (sent: the body), saved with "save": true: (it, whether it was saved). Raises
    Refused with the answer in it: 400 for a problem or nothing to save, 409 while something has to be answered first, for what's
    all here already, and where it isn't what the form was told ("mark"), or it wasn't told, as records came in between."""
    kind = sent.get("kind") if isinstance(sent, dict) else None
    answers = sent.get("answers") or {} if isinstance(sent, dict) else None
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(answers, dict):
        raise Refused(400, UNREAD)
    if not all(k.startswith(ASKED) for k in answers):
        raise Refused(400, phone_review.NOT_ASKED)
    t = KINDS[kind](db, pid, who["id"], sent, answers)
    out = _answer(t)
    if sent.get("save") is not True:
        return out, False
    if t.problems:
        raise Refused(400, MARKED, out)
    if phone_review._open(t.asks):
        raise Refused(409, phone_review.OPEN, out)
    if not t.button:
        raise Refused(409, phone_review.ALL_HERE, out) if t.already else Refused(400, NOTHING, out)
    if sent.get("mark") != out["mark"]:
        raise Refused(409, UNREAD_YET if sent.get("mark") is None else CHANGED, out)
    t.body.units = t.picks()
    try:
        got = routes_manual.save(db, pid, t.body, who, t.c, t.files, ip=ip)
    except HTTPException as e:
        if e.status_code != 409:
            raise
        got = None
    if got is None or isinstance(got, JSONResponse):   # (changed since it was looked at, a moment ago)
        raise Refused(409, CHANGED, _answer(KINDS[kind](db, pid, who["id"], sent, answers)))
    return {**out, "button": None, "can_save": False, "import": got["import_id"]}, True


# ---------------------------------------------------------------- a medication of their own

def own_medication(db, uid, sent, held=None):
    """What's sent of a medication of their own, as a server's own route takes it: its texts as every one typed here is, and a
    start that can't be one refused (Refused), but not as one taken away is put back ("key"), or the one it has (held)."""
    if not isinstance(sent, dict):
        raise Refused(400, UNREAD)
    out = {k: _text(sent, k) if k in medications.FIELDS else v for k, v in sent.items() if k not in medications.FIELDS or v is not None}
    if isinstance(out.get("again"), list):   # (its times started again, as its Remove said them)
        out["again"] = [{**{k: _text(a, k) for k in ("from", "to", "reason")}, **({"anew": True} if a.get("anew") is True else {})} if isinstance(a, dict) else a for a in out["again"]]
    try:
        start = datetime.date.fromisoformat(out.get("start") or "")
    except ValueError:   # (medications.check says it)
        return out
    if out.get("key") is not None or out["start"] == held:
        return out
    if start.year < 1900:
        raise Refused(400, START_OLD)
    if (start - settings.local_now(db, uid).date()).days > 366:
        raise Refused(400, START_FAR)
    return out
