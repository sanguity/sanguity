"""Helpers shared by build.py and the importers: dates, numbers, lab names and units, hospital stays.

Standard library only: build.py imports this module and must keep running on a bare Python 3.
Everything here is a plain function of its arguments, so an importer can use any piece of it on its own.
"""
import contextlib, contextvars, functools, html, json, math, os, re
from datetime import datetime

# ------------------------------------------------------------------ dates, numbers, text

def iso(s):
    """Normalise to an ISO string with offset (local -05/-06 kept when present); a bare date becomes noon."""
    if not s:
        return None
    s = s.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s + "T12:00:00"
    return s.replace("Z", "+00:00")


def ymd(s):
    """YYYY-MM-DD from the start of "2026-03-01...", "20260301..." and the like; None when there's no date."""
    m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})", (s or "").strip())
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


# a number as printed, for a reader that finds one inside text (a value with its unit or flag after it, a range, a
# vital sign, a medicine's amount): "4.5", "1,234.5", "1.234,5", "4,5", "1'234", ".5", "1.2E-3", "5.0E3". It runs to its
# end ("1,000" and "3,5" are never 1 and 3), and what it matches is read by number_text, the one reader of a number
# (#870): nothing else in the importers or the FHIR export turns printed text into a number
NUMBER = (r"[-+]?(?:\d{1,3}(?:['\u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][-+]?\d+)?"
          r"(?![.,'\u00a0\u202f]?\d)")
# a value given as a bound, as reports print one (comparator): "<0.5", "=<5", "≥ 60", Quest's "> OR = 60" (#870)
BOUNDS = r"<\s*(?:(?i:or)\s*)?=|>\s*(?:(?i:or)\s*)?=|=\s*<|=\s*>|<|>|≤|≥"
_BOUND = re.compile(rf"\s*({BOUNDS})")
_CMP = {"=<": "<=", "≤": "<=", "=>": ">=", "≥": ">="}


def comparator(text):
    """A value given as a bound ("<15", "≤ 0.5", ">90", "> OR = 60"): its comparator, "<", "<=", ">" or ">=", else ""
    (#718). www/js/ranges.js rangeCmp is the same."""
    m = _BOUND.match(str(text or ""))
    c = re.sub(r"(?i)\s|or", "", m.group(1)) if m else ""
    return _CMP.get(c, c)


def value_number(value, decimal_comma=None):
    """The number of a result's value as its report gives it: a number given as one (a JSON number) as it is; a value
    printed ("4.2", "4,5", "0,500", "1.2E-3", a bound's "<0.5", "=<5", "≥ 60", its comparator() aside) read by
    number_text, decimal_comma as it takes it; None for anything else ("Negative", "1,250" where decimal commas aren't
    known, "> OR = 60"). Every importer's reader of a value (the PDF reports', C-CDA's, CareSpace's) and the FHIR
    export's, which writes it as a Quantity with its comparator (#870: they had readers of their own, which read "4,5",
    "=<5" and "1.2E-3" as no number and "0,500" in a PDF report as 500)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value if math.isfinite(value) else None
    s = str(value if value is not None else "")
    m = _BOUND.match(s)
    return number_text(s[m.end():] if m else s, decimal_comma)


def range_flag(v, lo, hi, cmp="", edge=""):
    """The one rule for a flag worked out from a range (#752; server/ranges.py flag is this, kept here for build.py):
    "H" above the high, "L" below the low, whatever value a bound (cmp, comparator()) stands for, else "": "<15"
    against a low of 15 is low (every value under 15 is), ">90" against a high of 90 high; "<15" against a low of 10 is
    neither (it may be 12 or 9). edge (range_edge()) holds "<" where the high leaves its edge out, ">" where the low does
    (#780): 5 against "<5" is high, 60 against ">60" low, as ">=5" against "<5" is; against "<=5" and ">=60" neither.
    The importers' (a report's range and no flag), a range from settings (#44), the visit summary and share links all
    use it; www/js/ranges.js rangeFlag is the same."""
    if v is None:
        return ""
    edge = str(edge or "")
    if hi is not None and not cmp.startswith("<") and (v >= hi if cmp == ">" or "<" in edge else v > hi):
        return "H"
    if lo is not None and not cmp.startswith(">") and (v <= lo if cmp == "<" or ">" in edge else v < lo):
        return "L"
    return ""


def number_text(s, decimal_comma=None):
    """A number as printed: "4.5", "1,234.5", "1.234,5", "4,5", "1'234", "1.2E-3"; None when it isn't one number. The one
    reader of a number as printed (#870): every importer's (a value by value_number, a range by range_text, a number in
    other text by NUMBER) and the FHIR export's. decimal_comma
    says whether the file writes decimal commas, where that's known: True where it does (a spreadsheet with semicolons
    or tabs, or with "4,5" among its values, csv_labs: "1,250" is 1.25), False where it doesn't (a comma-delimited
    spreadsheet's, a row typed in: "1,250" is 1250), None where it isn't known (a C-CDA document, FHIR, CareSpace,
    MyChart, a PDF report): a comma that can't be a thousands separator is a decimal one ("3,5" is 3.5), one that can
    ("1,250") leaves the number unread, never a guess (#850). No thousands follow a leading 0 (#859): "0,500" is 0.5
    where the file's commas can be decimal (True, None), and unread where a comma before three digits groups thousands
    (False), as is any grouping that can't be one ("1234,500", "12,34.5"). Scientific notation is read in every mode:
    "1.2E-3" is 0.0012, "5,0E3" 5000 where commas can be decimal."""
    s = str(s or "").strip().replace("\u00a0", "").replace("\u202f", "").replace("'", "")
    if not s or not re.fullmatch(r"[-+]?[\d.,]*\d(?:[eE][-+]?\d+)?|[-+]?[\d.,]*[.,]\d+", s):
        return None
    thousands = lambda sep: re.fullmatch(rf"[-+]?[1-9]\d{{0,2}}(\{sep}\d{{3}})+", s)   # noqa: E731  "1,250", never "0,500"
    if "," in s and "." in s:   # the last one the decimal mark, the other in thousands: "1,234.5", "1.234,5"
        point, sep = (".", ",") if s.rfind(".") > s.rfind(",") else (",", ".")
        s, frac = s[:s.rfind(point)], s[s.rfind(point) + 1:]
        if not thousands(sep):
            return None
        s = s.replace(sep, "") + "." + frac
    elif "," in s:
        grouped = thousands(",")   # "1,250": in thousands, or 1.25 with a decimal comma
        if decimal_comma is not None and not decimal_comma and (grouped or re.fullmatch(r"[-+]?\d+,\d{3}", s)):
            if not grouped:
                return None   # "0,500" where a comma before three digits groups thousands: it can't (#859)
            s = s.replace(",", "")
        elif grouped and decimal_comma is None:
            return None
        elif s.count(",") == 1:
            s = s.replace(",", ".")
        else:
            return None
    elif s.count(".") > 1:
        if decimal_comma and thousands("."):
            s = s.replace(".", "")
        else:
            return None
    try:
        x = float(s)
    except ValueError:
        return None
    if not math.isfinite(x):   # "1E999"
        return None
    return int(x) if x.is_integer() and "." not in s and "e" not in s.lower() else x


# a reference range as text (range_text): "3.5 - 5.1", "70–99", "10 to 40", "5,0 - 10,0"; a one-sided limit that keeps
# its edge in the range, "<=5", "=<5", "≤ 5", "< OR = 5", "less than or equal to 5", "up to 5", ">=60", "=>60", "≥ 60",
# "> OR = 60", "greater than or equal to 60"; one that leaves it out (#780), "<5", "less than 5", "under 5", "below 5",
# ">60", "greater than 60", "more than 60", "over 60", "above 60"; a unit or words may follow ("<130 mg/dL"). Its numbers
# are NUMBER's, read by number_text: "1,000" and "3,5" are never 1 and 3, "5.0E3-1.0E4" is 5000 to 10000 (#870: it read
# no scientific notation, so "<1.0E4" was a high of 1)
_RNUM = rf"({NUMBER})"
_RSPAN = re.compile(rf"\s*{_RNUM}\s*(?:-|–|—|\.\.|to\b)\s*{_RNUM}", re.I)
_RBOUND = re.compile(r"\s*(?:(<\s*(?:or\s*)?=|=\s*<|≤|less\s+than\s+or\s+equal\s+to|up\s+to)"   # a high, its edge in it
                     r"|(>\s*(?:or\s*)?=|=\s*>|≥|(?:greater|more)\s+than\s+or\s+equal\s+to)"   # a low, its edge in it
                     r"|(<|less\s+than|under|below)|(>|greater\s+than|more\s+than|over|above))"   # a high, a low, left out
                     rf"\s*{_RNUM}", re.I)


def _range_at(text, decimal_comma):
    """(low, high, edge, end) of the range text starts with, end where it ends (0 for none); low and high None where
    it's printed as a range but its numbers can't be read ("5-3", "1,000-2,000" where decimal commas aren't known)."""
    t = str(text or "")
    m = _RSPAN.match(t)
    if m:
        lo, hi = number_text(m.group(1), decimal_comma), number_text(m.group(2), decimal_comma)
        return (lo, hi, "", m.end()) if lo is not None and hi is not None and lo <= hi else (None, None, "", m.end())
    m = _RBOUND.match(t)
    if not m:
        return None, None, "", 0
    x, high = number_text(m.group(5), decimal_comma), m.group(1) or m.group(3)
    if x is None:
        return None, None, "", m.end()
    return ((None, x) if high else (x, None)) + ("<" if m.group(3) else ">" if m.group(4) else "", m.end())


def range_text(text, decimal_comma=None, whole=False):
    """The one parser of a reference range given as text (#827, #836, #850): every importer's (CSV and Type them in, PDF,
    C-CDA, FHIR, CareSpace, MyChart, where a source gives no low and high of its own) and the FHIR export's. (low, high,
    edge): edge "<" where a one-sided high leaves its edge out ("<5": 5 is above it), ">" where a low does (">60"), ""
    else (#780); (None, None, "") for text it can't read ("See note", "Negative", "1,000-2,000" where decimal commas
    aren't known), never a guess. decimal_comma as number_text takes it; whole: the text is the range and nothing else
    (a PDF report's cell: "<5 see note" isn't read), else words may follow it ("<130 mg/dL")."""
    t = str(text or "")
    lo, hi, edge, end = _range_at(t, decimal_comma)
    return (None, None, "") if whole and t[end:].strip() else (lo, hi, edge)


def range_part(text, decimal_comma=None):
    """(the range text starts with, as printed; what follows it): ("65-99", "mg/dL") from "65-99 mg/dL", ("> OR = 60",
    "mL/min/1.73m2"); ("", text) where it starts with none. By range_text's reading, for a PDF layout's cell that holds a
    range and a unit (pdf_layouts.range_and_unit, is_range)."""
    t = str(text or "").strip()
    end = _range_at(t, decimal_comma)[3]
    return t[:end].strip(), t[end:].strip()


def range_edge(text, lo, hi, decimal_comma=None):
    """Whether a one-sided reference range, as printed (text), leaves its limit's edge out (#780): "<" for "<5" (5 is
    above it), ">" for ">60" (60 is below it), "" for one that includes it ("<=5", "≤ 5", "< OR = 5", "up to 5", ">=60")
    and for a range with a low and a high. lo and hi are the range's numbers as read (from the text, or from a source's
    own low and high beside it): the edge is said only where the text's number is the one limit there is. The text is
    read by range_text (#850). Kept with the range on each point (pts[7], docs/importers.md), the flag rule
    (range_flag) and its words honour it."""
    if (lo is None) == (hi is None):
        return ""
    tlo, thi, edge = range_text(text, decimal_comma)
    return edge if (edge == "<" and thi == hi) or (edge == ">" and tlo == lo) else ""


# a flag as reports print it (flag_word(): lower case, punctuation as spaces): one that says which way, as Quest, Labcorp,
# a spreadsheet's Flag column, C-CDA and FHIR interpretation codes (HL7's ObservationInterpretation) and CareSpace give
# it ("A>" and "A<" as the visit summary read them, #839); one that marks a result abnormal without saying which way
# (#817), a yes in an "Abnormal" or "Out of range" column among them (#835); one that says neither, a no in such a column
# too; and which of them say it's critical, for its HL7 code (flag_code). The first two are www/js/ranges.js FLAG_WAY and
# FLAG_NO_WAY too, for the page's reading of a stored flag (#839, server/ranges.py read_flag)
_FLAG_WAY = {**dict.fromkeys(("h", "hh", "hu", ">", "hi", "high", "a h", "a>", "above", "above high normal", "critical high",
                              "panic high", "significantly high", "off scale high"), "H"),
             **dict.fromkeys(("l", "ll", "lu", "<", "lo", "low", "a<", "below", "below low normal", "critical low", "panic low",
                              "significantly low", "off scale low"), "L")}
_FLAG_NO_WAY = {"a", "aa", "abn", "abnormal", "critical", "critical abnormal", "panic", "alert", "y", "yes", "true"}
_FLAG_NEITHER = {"", "n", "normal", "no", "false"}
_FLAG_CRITICAL = {"hh", "critical high", "panic high", "ll", "critical low", "panic low", "aa", "critical", "critical abnormal",
                  "panic"}


def flag_word(text):
    """A printed flag as _FLAG_WAY and _FLAG_NO_WAY spell it: "H*" as "h", "Critical-High" as "critical high", "A/H" as
    "a h"."""
    return " ".join(re.sub(r"[^0-9a-z<>]+", " ", str(text or "").lower()).split())


def report_flag(printed, v, lo, hi, cmp="", edge=""):
    """The one rule for a result's flag from its report (#817), every importer's (docs/importers.md): "H" or "L" where
    the flag it prints says which way ("H", "HH", "High", "Critical high", ">"); where it prints one that marks the
    result abnormal without a direction ("A", "AA", "Abnormal", "Critical", "Alert"), the way its range places it
    (range_flag: "A" on a value above it is "H"), else "A", a report's own flag first: a value it flags inside its
    printed range, or with none printed, is kept flagged (◆ on Labs, the heatmap, the summary and share links), never
    dropped; where it prints none, or one that says neither ("N", "Normal"), by the range alone. A yes ("Y", "Yes",
    "True") in a flag column says it's abnormal, a no ("No", "False") neither (#835). printed: the flag as
    printed, or several (a C-CDA's or a FHIR resource's interpretation codes and words; the first that says which way
    wins). v: the value as a number, or None (text); cmp and edge as for range_flag."""
    words = [flag_word(p) for p in (printed if isinstance(printed, (list, tuple)) else [printed])]
    way = next((_FLAG_WAY[w] for w in words if w in _FLAG_WAY), "")
    return way or range_flag(v, lo, hi, cmp, edge) or ("A" if any(w in _FLAG_NO_WAY for w in words) else "")


def flag_code(printed):
    """A printed flag as HL7's ObservationInterpretation code, by the same words as report_flag (#835: the FHIR export's,
    which the FHIR importer reads back to the same flag): "H" or "L" where it says which way, "HH" or "LL" where it says
    so critically ("Critical high", "Panic low"); "A" where it says no way, "AA" critically ("Critical", "Panic"); ""
    for none, one that says neither, or one the rule doesn't read."""
    w = flag_word(printed)
    code = _FLAG_WAY.get(w) or ("A" if w in _FLAG_NO_WAY else "")
    return code * 2 if code and w in _FLAG_CRITICAL else code


def flag_known(printed):
    """Whether report_flag reads a flag as printed: one that says which way, no way or neither (none printed too); a
    flag it doesn't ("Final", "see note") leaves the range alone to say it, which Type them in notes (#835)."""
    w = flag_word(printed)
    return w in _FLAG_WAY or w in _FLAG_NO_WAY or w in _FLAG_NEITHER


def stable_source(src):
    """(#1022) The part of a FHIR meta.source that names its server for good: what's before any "#", which a server
    may stamp per write (HAPI FHIR's "<base>#<request id>", or "#<request id>" alone); "" where that's all it says."""
    return src.split("#", 1)[0].strip() if isinstance(src, str) else ""


# a tag; one never holds a "<" (#1186: "<[^>]+>" looked for the end of one from every "<", which 1 MB of them made
# minutes, and took in what followed a stray "<" up to the next tag's end)
TAG_RE = re.compile(r"<[^<>]+>")


def strip_html(h):
    return html.unescape(TAG_RE.sub(" ", h or "")).replace("\xa0", " ")


# ------------------------------------------------------------------ zips (#1186)
# The zip-bomb rule, one for every zip: a file unpacked from a zip may be at most the server's UPLOAD_MAX_ZIP_RATIO
# times its packed size (the zip's own size where that's smaller), once it's bigger than RATIO_FROM, counting what is
# actually unpacked, not what its header says. uploads._unzip holds a zip that was sent to it; an importer that opens a
# zip inside one (MyChart's visit-records/*.zip) to it too, through read_member: a 40 KB export whose inner zip held
# 40 MB of "<a/>" deflated 1000:1 took 1 GB of the server's memory.
RATIO_FROM = 1 << 20
ZIP_RATIO = 200   # UPLOAD_MAX_ZIP_RATIO's default, where the server's settings aren't loaded (build.py)


def zip_ratio():
    """The ratio in force: the server's UPLOAD_MAX_ZIP_RATIO where its settings are loaded, else ZIP_RATIO. Looked up,
    not imported, so build.py keeps to the standard library."""
    import sys
    config = sys.modules.get("server.config")
    return config.setting("UPLOAD_MAX_ZIP_RATIO") if config else ZIP_RATIO


def unpacks_too_far(n, info, zip_size, ratio=None):
    """Whether n bytes unpacked so far from zip entry `info`, in a zip of zip_size bytes, break the zip-bomb rule."""
    return n > RATIO_FROM and n > (ratio or zip_ratio()) * max(min(info.compress_size, zip_size), 1)


def read_member(zf, info, zip_size, limit):
    """Up to limit + 1 bytes of zip entry `info` (more than limit: too large, for the caller to say), read a piece at a
    time; ValueError, in words, when it unpacks to more than the zip-bomb rule allows."""
    out, n, ratio = [], 0, zip_ratio()
    with zf.open(info) as f:
        while n <= limit and (piece := f.read(min(1 << 20, limit + 1 - n))):
            n += len(piece)
            if unpacks_too_far(n, info, zip_size, ratio):
                raise ValueError(f"{info.filename[:200]} unpacks to far more than its size: it looks like a zip bomb, "
                                 "so it was left out.")
            out.append(piece)
    return b"".join(out)


# ------------------------------------------------------------------ JSON read whole (#1186)
# What an importer's JSON may take of the server's memory once loaded, by json_cost's estimate: a file is read into
# Python objects whole, and 16 MB of "[]," (an 82 KB zip within the zip-bomb rule) took 437 MB. json_cost counts
# what makes an object (a value after a "," or ":", a list or an object) at the most one takes, a Decimal's: it's
# within a few percent for a file of numbers, and twice what FHIR as portals write it takes (30 MB of Observations
# were 205 MB), so this is about 70 MB of FHIR. And the text: json.load holds the file as one string, then its
# strings, each at 1, 2 or 4 bytes a character by the widest in it (one emoji in 64 MB of letters took 532 MB),
# written as it is or escaped (\u0100 on, and a surrogate's \ud800 for one past U+FFFF).
JSON_MEMORY = 512 * 1024 ** 2
_WIDE = re.compile(rb"[\xc4-\xef]|\\u(?:0[1-9a-fA-F]|[1-9a-fA-F])")   # a character past U+00FF: 2 bytes a character
_WIDEST = re.compile(rb"[\xf0-\xf4]|\\u[dD][89abAB]")   # ... past U+FFFF: 4


def json_cost(path):
    """An estimate of the memory json.load takes for the file at path, in bytes, at least what it takes; for an NDJSON
    file, its lines together. The file is read a piece at a time."""
    n, size, width = 0, 0, 1
    with open(path, "rb") as f:
        tail = b""   # an escape cut in two by a piece's end
        while piece := f.read(1 << 20):
            seen, tail = tail + piece, piece[-5:]
            n += 128 * (piece.count(b",") + piece.count(b":")) + 64 * (piece.count(b"[") + piece.count(b"{"))
            size += len(piece)
            if width < 4 and _WIDEST.search(seen):
                width = 4
            elif width < 2 and _WIDE.search(seen):
                width = 2
    return n + 2 * width * size   # the file as one string, and the strings it holds


class TooLarge(ValueError):
    """A file refused before it's read, for the memory reading it would take (#1186): the whole upload's refusal."""


def json_too_large(rel):
    return TooLarge(f"{rel} would take more of the server's memory to read than a health record does (with the "
                      f"JSON before it, over {JSON_MEMORY // 1024 ** 2} MB), so the upload was not read.")


def load_json(path, rel, spent=None, **kw):
    """The JSON file at path read whole (json.load, keyword arguments passed on), refused before it's read with
    json_too_large when json_cost puts it over JSON_MEMORY: with spent (a list of one number, the estimate of what the
    same parse read before), this file and those together. Every importer that reads a JSON file whole reads it here."""
    cost = json_cost(path) + (spent[0] if spent else 0)
    if cost > JSON_MEMORY:
        raise json_too_large(rel)
    if spent is not None:
        spent[:] = [cost]
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f, **kw)


# ------------------------------------------------------------------ lab names

LAB_ALIASES_FILE = os.environ.get("SANGUITY_LAB_ALIASES") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "lab-aliases.json")


@functools.lru_cache(maxsize=None)
def _aliases_file():
    with open(LAB_ALIASES_FILE, encoding="utf-8") as f:
        return json.load(f)


def lab_defs():
    """lab-aliases.json's "labs": {canonical name: {"loinc": ..., "aliases": [...]}}."""
    return _aliases_file()["labs"]


@functools.lru_cache(maxsize=None)
def _panels():
    """{lower-case canonical name: its panel}, from lab-aliases.json's "panels" ({panel: [canonical names]})."""
    return {n.lower(): p for p, names in (_aliases_file().get("panels") or {}).items() for n in names}


def text_results(txt, key=None):
    """A lab series' text results ([time, value as reported]), oldest first: every one of them. (#1190) Each importer
    kept only the latest 50, so older ones were left out of Labs with no word of it and counted as new on the next
    upload of them."""
    return sorted(txt or [], key=key)


def lab_panel(name):
    """The panel lab-aliases.json's "panels" puts a lab in (#994), by its name or the canonical name it's a spelling
    of; "" for none."""
    if not isinstance(name, str) or not name.strip():
        return ""
    return _panels().get(name.strip().lower()) or _panels().get((canonical_lab(name) or "").lower(), "")


@functools.lru_cache(maxsize=None)
def lab_alias():
    """{lower-case canonical name or alias: canonical name}."""
    return {a.lower(): c for c, d in lab_defs().items() for a in [c] + d.get("aliases", [])}


@functools.lru_cache(maxsize=None)
def ext_alias():
    """{"... (External)" alias: canonical name}: the spellings Epic gives results copied in from elsewhere."""
    return {a: c for c, d in lab_defs().items() for a in d.get("aliases", []) if a.endswith(" (External)")}


@functools.lru_cache(maxsize=None)
def _by_loinc():
    return {d["loinc"]: c for c, d in lab_defs().items() if d.get("loinc")}


def name_norm(name):
    """Lower case, punctuation as spaces, runs of spaces as one: how a reported lab name is remembered (labmap.norm)."""
    return " ".join(re.sub(r"[^\w%]+", " ", str(name or "").lower()).split())


# (#1337) names an import reads as reported, never renamed by lab-aliases.json: those a profile remembered a choice for
# (labmap.as_reported) that the list has since made a spelling of a listed lab or given a LOINC code, so the choice is
# still found and applied
_AS_REPORTED = contextvars.ContextVar("sanguity_as_reported", default=frozenset())


@contextlib.contextmanager
def as_reported(names):
    """Within it, canonical_lab, loinc_of and resolve_name leave these names (name_norm's form) as reported."""
    token = _AS_REPORTED.set(frozenset(name_norm(n) for n in names or ()))
    try:
        yield
    finally:
        _AS_REPORTED.reset(token)


def _unlisted(name):
    return bool(name) and name_norm(name) in _AS_REPORTED.get()


def canonical_lab(name=None, loinc=None):
    """The canonical series name for a lab, by LOINC code first, then by name or alias (case-insensitive).
    None when lab-aliases.json doesn't know it: keep the source's own name then. None too for a name read as reported
    (as_reported, #1337)."""
    if _unlisted(name):
        return None
    return (loinc and _by_loinc().get(str(loinc).strip())) or (name and lab_alias().get(name.strip().lower())) or None


# vital signs by LOINC code: (series name, unit), the one table every importer names a vital by (#1102: FHIR's
# "Diastolic blood pressure" and C-CDA's "Blood pressure, diastolic", both 8462-4, were two charts)
VITALS = {"8302-2": ("Height", "in"), "8306-3": ("Height", "in"), "8310-5": ("Temperature", "°F"),
          "8867-4": ("Heart rate (clinic)", "bpm"), "8480-6": ("Blood pressure, systolic", "mmHg"),
          "8462-4": ("Blood pressure, diastolic", "mmHg"), "59408-5": ("SpO2 (clinic)", "%"), "2708-6": ("SpO2 (clinic)", "%"),
          "9279-1": ("Respiratory rate (clinic)", "/min"), "39156-5": ("BMI", "kg/m²"),
          "9843-4": ("Head circumference", "cm"), "8287-5": ("Head circumference", "cm")}   # head circumference: #196


def vital(loinc, x, unit):
    """A vital sign by its LOINC code: (series name, x in its unit, unit), x converted from the unit reported where
    that's another (a height in cm or m, a head circumference in inches, a temperature in °C); None for a code VITALS
    doesn't know."""
    if str(loinc or "").strip() not in VITALS:
        return None
    name, out = VITALS[str(loinc).strip()]
    u = str(unit or "").strip().lower()
    if x is not None:
        if name == "Height" and u == "cm":
            x = round(x / 2.54, 1)
        elif name == "Height" and u == "m":
            x = round(x / 0.0254, 1)
        elif name == "Head circumference" and u in ("in", "[in_i]"):   # #196
            x = round(x * 2.54, 1)
        elif name == "Temperature" and u in ("cel", "c", "°c"):
            x = round(x * 9 / 5 + 32, 1)
    return name, x, out


def loinc_of(canon):
    """lab-aliases.json's LOINC code for a lab of its, by its name; None for a name read as reported (as_reported)."""
    return None if _unlisted(canon) else lab_defs().get(canon, {}).get("loinc")


# ------------------------------------------------------------------ units

# a count in thousands or millions, however it's written ("10³/µL", "10^3/uL", "x10E3/uL", "10*3/uL", "Thou/uL" are
# "K/uL"), per cubic millimetre as per microlitre (1 mm³ is 1 µL: "Tho/cmm", "K/cumm" and "10^3/mm3" are "K/uL"), and
# mm[Hg] as mmHg: one unit, one chart (#1102: a FHIR file's "10³/µL" platelets beside a CSV's "K/µL"; a "Tho/cmm"
# basophil count beside a "x10E3/uL" one was two charts of one test)
_COUNTS = ((re.compile(r"(?:x?10(?:[*^e]|\*\*)?3|x?10³|tho(?:u(?:s(?:and)?)?)?)/"), "k/"),
           (re.compile(r"(?:x?10(?:[*^e]|\*\*)?6|x?10⁶|mil)/"), "m/"),
           (re.compile(r"/(?:c(?:u\.?)?mm|mm(?:\^?3|³))$"), "/ul"),
           (re.compile(r"^mm\[hg\]$"), "mmhg"))

# _COUNTS as it was before per cubic millimetre joined it, for unit_split and resolve_name only. An importer keeps a
# test's results in two units apart with them, and a series it splits is kept under its own key ("loinc:704-7|<unit>")
# or name ("<test> (<lab>)"): with the wider rule, a file imported before would give one series under another key on
# a re-upload, and its results would be added again. Never widen it (a change needs a schema step re-keying series).
_COUNTS_SPLIT = ((re.compile(r"(?:x?10(?:[*^e]|\*\*)?3|x?10³|thou)/"), "k/"),
                 (re.compile(r"(?:x?10(?:[*^e]|\*\*)?6|x?10⁶|mil)/"), "m/"), (re.compile(r"^mm\[hg\]$"), "mmhg"))
_CMM_SPLIT = (("tho/cmm", "k/ul"), ("thou/cmm", "k/ul"), ("k/cmm", "k/ul"), ("mil/cmm", "m/ul"), ("m/cmm", "m/ul"))


def _counts(u, rules=_COUNTS):
    u = (u or "").strip().lower().replace(" ", "").replace("µ", "u").replace("μ", "u")
    for rx, to in rules:
        u = rx.sub(to, u)
    return u


_NORM = (("gm/dl", "g/dl"), ("x10e3/ul", "k/ul"), ("10*3/ul", "k/ul"), ("x10e6/ul", "m/ul"), ("10*6/ul", "m/ul"),
         ("iu/l", "u/l"), ("ml/min/1.73m2", "ml/min"), ("/100wbc", ""))


def unit_ident(u):
    """A unit's form in what's kept by a hash of it (labmap.lookup: a remembered lab-name match or Keep separate;
    crossmatch.point_key: a same / not-the-same decision). Frozen as it was before #1102 widened unit_norm, so what an
    install has kept is still found by it: never change it (a change needs a schema step rehashing those rows)."""
    u = (u or "").strip().lower().replace(" ", "").replace("µ", "u")
    for a, c in _NORM:
        u = u.replace(a, c)
    return u


def _norm(u, rules):
    u = _counts(u, rules)
    for a, c in _NORM:
        u = u.replace(a, c)
    return u


def unit_norm(u):
    """A unit reduced to a comparable form: "x10E3/uL", "10*3/uL" and "10³/µL" all become "k/ul". For comparing only;
    a hash that's kept uses unit_ident."""
    return _norm(u, _COUNTS)


MONOVALENT = {"Sodium, Blood", "Potassium, Blood", "Chloride, Blood", "Anion Gap", "CO2"}   # mEq/L == mmol/L


def _for(canon, u, also=()):
    for a, c in also + (("seconds", "sec"), ("secs", "sec")):
        u = u.replace(a, c)
    if canon in MONOVALENT:
        u = u.replace("meq/l", "mmol/l")
    if canon == "MCHC":
        u = u.replace("%", "g/dl")
    return u


def unit_for(canon, u):
    """unit_norm plus spellings that mean the same for this series (seconds, mEq/L for monovalent ions). Cells per cmm
    are per µL in unit_norm itself, so Labs (unit_key) charts together what this calls one unit."""
    return _for(canon, unit_norm(u))


_KEY = (("x10e3/ul", "k/ul"), ("10*3/ul", "k/ul"), ("thou/ul", "k/ul"), ("x10e6/ul", "m/ul"), ("10*6/ul", "m/ul"),
        ("mil/ul", "m/ul"), ("iu/l", "u/l"), ("ml/min/1.73m2", "ml/min"), ("ml/min/1.73m^2", "ml/min"), ("ratio", ""))


def _key(u, rules):
    u = _counts(u, rules)
    for a, b in _KEY:
        u = u.replace(a, b)
    return u


def unit_key(u):
    """A looser comparable form than unit_norm, for deciding whether two sources' series can share a chart (Labs)."""
    return _key(u, _COUNTS)


def unit_split(u):
    """unit_key as it was before per cubic millimetre joined _COUNTS: whether an importer keeps a test's results in two
    units apart. Frozen (see _COUNTS_SPLIT), so a re-upload gives the series and keys it gave before; Labs then
    charts the two together by unit_key."""
    return _key(u, _COUNTS_SPLIT)


def _split_for(canon, u):
    """unit_for as it was before per cubic millimetre joined _COUNTS, for resolve_name's "<test> (<lab>)": frozen."""
    return _for(canon, _norm(u, _COUNTS_SPLIT), _CMM_SPLIT)


def resolve_name(name, unit, org, labs):
    """Map a component name onto an existing series in `labs` ({name: {"unit": ...}}) when the units agree; a known
    lab measured in other units becomes "<canonical> (<org>)" so the two don't share an axis."""
    lower = {k.lower(): k for k in labs}
    canon = (None if _unlisted(name) else lab_alias().get(name.lower())) or lower.get(name.lower())
    if not canon:
        return name
    if canon in labs and labs[canon]["unit"] and unit and _split_for(canon, labs[canon]["unit"]) != _split_for(canon, unit):
        return f"{canon} ({org})"
    return canon


# ------------------------------------------------------------------ lab days
# The one visible "lab" event per day that links the day's results (#458): its title counts the values, as the
# drawer's Results fact does, and its sub names the day's orders, cut at a whole name.

LAB_DAY_SUB = 160


def lab_day_title(n, org=""):
    """'12 lab results', or '1 lab result · Northfield Lab': n is the day's values (result rows), not its reports."""
    return f"{n} lab result{'s' if n != 1 else ''}" + (f" · {org}" if org else "")


def lab_day_sub(orders, limit=LAB_DAY_SUB):
    """The orders joined with ', ', the most that fit in limit characters as whole names, then '…' for the rest; a
    first name longer than that is cut at a word, and one that fits but leaves no room for ', …' is followed by '…'."""
    out, size = [], 0
    names = [o for o in orders if o]
    for i, o in enumerate(names):
        more = i < len(names) - 1
        if size + len(o) + (len(", …") if more else 0) > limit:
            if not out:
                cut = o[:limit - 1] if len(o) < limit or o[limit - 1] == " " else o[:limit - 1].rsplit(" ", 1)[0]   # (#464: o[limit - 1] past its end)
                out.append((cut.rstrip(" ,") or o[:limit - 1]) + "…")
            else:
                out.append("…")
            break
        out.append(o)
        size += len(o) + 2
    return ", ".join(out)


LAB_DAY_COUNTED = re.compile(r"^\d+ lab results?(?= · |$)")   # a lab day's title as lab_day_title words it


def lab_day_counted(body, items):
    """A lab day's body (an event without its id) said for what it holds now (#889), wherever its list changes (an
    import's duplicates left out, preview.trim; a pull's rows joined or an import undone, sync._labday_body; an event
    hidden or a lab day merged in, edits.apply): items, [(body, details)] of each labitem it lists. Titled as the
    importers title one, "2 lab results" for their rows, and its sub their orders (lab_day_sub), where its title is of
    that form (one of another form, a build's "Lab draw", is kept, its sub with it); its abn their flagged rows. A
    trimmed day said "4 lab results · ALT, C-Reactive Protein, Potassium, Sodium" over the 2 it held. Unchanged where
    none of them has a row. A new dict."""
    rows = [r for _, d in items if isinstance(d, dict) and isinstance(d.get("rows"), list) for r in d["rows"] if r is not None]
    if not rows:
        return dict(body)
    out = {k: v for k, v in body.items() if k != "abn"}
    abn = sum(1 for r in rows if isinstance(r, list) and len(r) > 4 and r[4])
    if isinstance(out.get("title"), str) and LAB_DAY_COUNTED.match(out["title"]):
        out["title"] = LAB_DAY_COUNTED.sub(lab_day_title(len(rows)), out["title"])
        if all(isinstance(d, dict) and "order" in d for _, d in items):   # (each saying its order, as an importer's do)
            out["sub"] = lab_day_sub(sorted({str(d["order"]) for _, d in items if d.get("order")}))
    return {**out, **({"abn": abn} if abn else {})}


def lab_days_counted(events, details, days):
    """lab_day_counted for the lab days days (their ids) of a set of records (events: [event with its id], details:
    {event id as text: its details}): each said, in place, for the labitems its details list now."""
    by = {str(e.get("id")): e for e in events if isinstance(e, dict)}
    for k in days:
        e, d = by.get(str(k)), details.get(str(k))
        if e is None or not (isinstance(d, dict) and d.get("type") == "labday" and isinstance(d.get("ids"), list)):
            continue
        said = lab_day_counted({f: v for f, v in e.items() if f != "id"}, [(by.get(str(i)) or {}, details.get(str(i))) for i in d["ids"]])
        eid = e["id"]
        e.clear()
        e.update({"id": eid, **said})


# ------------------------------------------------------------------ hospital stays
# Each returns event fields for a "stay" event: {"t", "title", "sub", "detail", "end"} (add "id" and "k": "stay").

def _stay_title(org):
    return "Hospital stay" + (f" · {org}" if org else "")


def stay(admit, discharge, where, org, how, exact=None):
    """A stay with real admit and discharge dates. `exact` = (start, end) times when known; otherwise the stay runs
    from the start of the admit day to the end of the discharge day. `how` says where the dates came from."""
    a = exact[0] if exact else admit[:10] + "T00:00:00"
    d = exact[1] if exact else discharge[:10] + "T23:59:00"
    nights = (datetime.fromisoformat(discharge[:10]) - datetime.fromisoformat(admit[:10])).days
    return {"t": a, "title": _stay_title(org),
            "sub": f"{where} · {nights} night{'s' if nights != 1 else ''}" if nights else f"{where} · same day",
            "detail": {"type": "stay", "admit": admit, "discharge": discharge, "where": where, "how": how}, "end": d}


def inferred_stays(admissions, inpatient_ts, org=""):
    """Hospital stays guessed from inpatient lab results, for sources with no admit/discharge data.

    admissions: {"Mar 02, 2026": [result times]} for results that name their admission date; inpatient_ts: times of
    inpatient results that don't, grouped into one stay wherever results are at most two days apart."""
    out = []
    for adm, ts in admissions.items():
        try:
            start = datetime.strptime(adm, "%b %d, %Y").strftime("%Y-%m-%dT00:00:00")
        except ValueError:
            continue
        out.append({"t": start, "title": _stay_title(org), "sub": f"Admitted {adm} · last inpatient result {max(ts)[:10]}",
                    "detail": {"type": "stay", "admit": adm, "lastResult": max(ts), "results": len(ts)},
                    "end": max(ts)[:10] + "T23:59:00"})
    clusters = []
    for t in sorted(inpatient_ts):
        if clusters and (datetime.fromisoformat(t[:19]) - datetime.fromisoformat(clusters[-1][-1][:19])).days <= 2:
            clusters[-1].append(t)
        else:
            clusters.append([t])
    for c in clusters:
        out.append({"t": c[0][:10] + "T00:00:00", "title": _stay_title(org), "sub": f"Inpatient results {c[0][:10]} – {c[-1][:10]}",
                    "detail": {"type": "stay", "admit": c[0][:10], "lastResult": c[-1], "results": len(c)},
                    "end": c[-1][:10] + "T23:59:00"})
    return out


# ---- immunizations and allergies (#179): one shape, whichever importer reads them (or hand entry types them)
IMMUNIZATION_FIELDS = ("code", "system", "dose", "amount", "route", "site", "lot", "manufacturer", "performer", "where",
                       "status", "reason", "note")


def _line(v):
    return " ".join(str(v).split()) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""


def immunization(vaccine, src, **fields):
    """An immunization as (title, sub, detail) for an "immunization" event (docs/importers.md): the detail is
    {"type": "immunization", "vaccine", "src"} and those of IMMUNIZATION_FIELDS the record gives, as text: "dose" is
    the dose number as recorded ("2", or "2 of 3" with the series' doses), "amount" the dose given ("0.5 mL"),
    "performer" who gave it, "where" the clinic or pharmacy. The sub line is the dose, who and where."""
    vaccine = _line(vaccine) or "Vaccine"
    det = {"type": "immunization", "vaccine": vaccine}
    det.update({k: _line(fields[k]) for k in IMMUNIZATION_FIELDS if _line(fields.get(k))})
    det["src"] = _line(src)
    sub = " · ".join(x for x in [f"Dose {det['dose']}" if det.get("dose") else "", det.get("performer"), det.get("where")] if x)
    return vaccine, sub, det


def dose_text(number, of=None):
    """The dose number as recorded, with the series' number of doses when given: "2", "2 of 3"."""
    n, m = _line(number), _line(of)
    return f"{n} of {m}" if n and m else n


def allergy(substance, reactions=(), severity="", criticality="", status="", date=None, src="", code=None, system=None):
    """An entry of `problems` for an allergy or intolerance, as the C-CDA and FHIR importers both write it: name
    "Allergy: <substance> (<reactions>)", type "Allergy", and the parts as recorded: substance, reactions (a list),
    severity of the reaction ("Mild", "Moderate", "Severe"), criticality (the risk the record gives: "High", "Low"),
    the substance's code and its system."""
    substance = _line(substance) or "Allergy"
    reactions = list(dict.fromkeys(r for r in (_line(x) for x in reactions or ()) if r))
    p = {"name": f"Allergy: {substance}" + (f" ({', '.join(reactions)})" if reactions else ""), "type": "Allergy",
         "date": date or None, "status": _line(status), "src": _line(src), "substance": substance}
    if reactions:
        p["reactions"] = reactions
    for k, v in (("severity", severity), ("criticality", criticality)):
        v = _line(v).replace("-", " ")
        if v:
            p[k] = v[:1].upper() + v[1:]
    if _line(code):
        p["code"], p["system"] = _line(code), _line(system) or None
    return p


# ---- family history (#1134): who in the family had what, as the records say it. HL7 v3 RoleCode's family codes
# (FHIR's FamilyMemberHistory.relationship, a C-CDA Family History Organizer's relatedSubject code) in plain words
RELATIONS = {"FAMMEMB": "Family member", "CHILD": "Child", "CHLDADOPT": "Adopted child", "DAUADOPT": "Adopted daughter",
             "SONADOPT": "Adopted son", "CHLDFOST": "Foster child", "DAUFOST": "Foster daughter", "SONFOST": "Foster son",
             "DAUC": "Daughter", "DAU": "Daughter", "NCHILD": "Child", "SONC": "Son", "SON": "Son", "STPCHLD": "Stepchild",
             "STPDAU": "Stepdaughter", "STPSON": "Stepson", "EXT": "Extended family member", "AUNT": "Aunt",
             "MAUNT": "Maternal aunt", "PAUNT": "Paternal aunt", "COUSN": "Cousin", "MCOUSN": "Maternal cousin",
             "PCOUSN": "Paternal cousin", "GGRPRN": "Great-grandparent", "GGRFTH": "Great-grandfather",
             "MGGRFTH": "Maternal great-grandfather", "PGGRFTH": "Paternal great-grandfather", "GGRMTH": "Great-grandmother",
             "MGGRMTH": "Maternal great-grandmother", "PGGRMTH": "Paternal great-grandmother",
             "MGGRPRN": "Maternal great-grandparent", "PGGRPRN": "Paternal great-grandparent", "GRNDCHILD": "Grandchild",
             "GRNDDAU": "Granddaughter", "GRNDSON": "Grandson", "GRPRN": "Grandparent", "GRFTH": "Grandfather",
             "MGRFTH": "Maternal grandfather", "PGRFTH": "Paternal grandfather", "GRMTH": "Grandmother",
             "MGRMTH": "Maternal grandmother", "PGRMTH": "Paternal grandmother", "MGRPRN": "Maternal grandparent",
             "PGRPRN": "Paternal grandparent", "NIENEPH": "Niece or nephew", "NEPHEW": "Nephew", "NIECE": "Niece",
             "UNCLE": "Uncle", "MUNCLE": "Maternal uncle", "PUNCLE": "Paternal uncle", "PRN": "Parent", "FTH": "Father",
             "NFTH": "Father", "NPRN": "Parent", "MTH": "Mother", "NMTH": "Mother", "ADOPTF": "Adoptive father",
             "ADOPTM": "Adoptive mother", "STPFTH": "Stepfather", "STPMTH": "Stepmother", "SIB": "Sibling", "BRO": "Brother",
             "NBRO": "Brother", "SIS": "Sister", "NSIS": "Sister", "HSIB": "Half-sibling", "HBRO": "Half-brother",
             "HSIS": "Half-sister", "TWIN": "Twin", "TWINBRO": "Twin brother", "TWINSIS": "Twin sister",
             "FTWIN": "Fraternal twin", "ITWIN": "Identical twin", "STPSIB": "Stepsibling", "STPBRO": "Stepbrother",
             "STPSIS": "Stepsister", "SPS": "Spouse", "HUSB": "Husband", "WIFE": "Wife"}
RELATION_CODE = {}   # a relation in plain words, lower case -> its code (the first above that says it)
for _c, _w in RELATIONS.items():
    RELATION_CODE.setdefault(_w.lower(), _c)
ROLE_CODE = "http://terminology.hl7.org/CodeSystem/v3-RoleCode"
ROLE_OID = "2.16.840.1.113883.5.111"


def relation_word(code, said=""):
    """What a relative is to the person, in plain words: the RoleCode's word, else what the record says."""
    w = RELATIONS.get(_line(code).upper()) or _line(said)
    return (w[:1].upper() + w[1:]) if w else "Relative"


def family_member(relation, conditions=(), name="", deceased=None, death_age="", note="", date=None, src="", code=None):
    """An entry of `familyHistory` (#1134), as the FHIR and C-CDA importers write it: one relative and what the records
    say they had. {"relation": "Mother", "code": its RoleCode (when given), "name", "conditions": [{"name", "code",
    "system", "onset": the age it began at, as text ("52", "18 months"), "death": it contributed to their death,
    "note"}], "deceased": True (they have died) or False (living; absent: not said), "deathAge", "note", "date": when it
    was recorded, "src"}. Facts as recorded, nothing worked out from them."""
    out = {"relation": _line(relation) or "Relative"}
    if _line(code):
        out["code"] = _line(code).upper()
    if _line(name):
        out["name"] = _line(name)
    conds = []
    for c in conditions or ():
        if not isinstance(c, dict) or not _line(c.get("name")):
            continue
        x = {"name": _line(c["name"])}
        for k in ("code", "system", "onset"):
            if _line(c.get(k)):
                x[k] = _line(c[k])
        if str(c.get("note") or "").strip():
            x["note"] = str(c["note"]).strip()
        if c.get("death"):
            x["death"] = True
        conds.append(x)
    out["conditions"] = conds
    if deceased is not None:
        out["deceased"] = bool(deceased)
    if _line(death_age):
        out["deceased"], out["deathAge"] = True, _line(death_age)
    if str(note or "").strip():
        out["note"] = str(note).strip()
    out.update({k: v for k, v in (("date", date), ("src", _line(src))) if v})
    return out


def age_text(value, unit=""):
    """An age as the records give it, as text: in years bare ("52"), in any other unit with it ("18 months")."""
    if value is None or isinstance(value, bool) or str(value).strip() == "":
        return ""
    v = f"{value:g}" if isinstance(value, float) else str(value).strip()
    u = _line(unit).lower()
    if u in ("", "a", "yr", "yrs", "year", "years", "y", "ann"):
        return v
    word = {"mo": "months", "month": "months", "wk": "weeks", "week": "weeks", "d": "days", "day": "days"}.get(u, u)
    return f"{v} {word}"
