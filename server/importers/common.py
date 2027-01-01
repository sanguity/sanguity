"""Helpers shared by build.py and the importers: opening files, dates, numbers, lab names and units, hospital stays.

Standard library only: build.py imports this module and must keep running on a bare Python 3.
Each piece stands on its own, so an importer can use any of them without the others.
"""
import collections, contextlib, contextvars, errno, functools, html, io, json, math, os, re
from datetime import datetime, timezone
from itertools import accumulate

# ------------------------------------------------------------------ opening an upload's files
# A person's file as whatever reads it is given it: a path, or a span of a file that's already open (Handed), for a
# reader that can't open anything by its path (the phone app's). The importers open every file of an upload through
# opened, so they read both alike; the rest of the server has these as server.handed's.
#
# A path is opened as open() does, with open()'s errors. A span that can't be read raises Unreadable, which isn't an
# OSError: an importer passes over some of those (a file it can't open isn't its kind), and a file the phone couldn't read
# must stop the import, never shorten it.

class Unreadable(Exception):
    """A read of a Handed failed, or its file ended before the span did."""

    def __init__(self, message="A file couldn't be read on this phone."):
        super().__init__(message)


class Handed:
    """size bytes from `at` of the open file fd, which stays its owner's to close; name: what the file is called.
    ValueError when it's made with an `at` or a size below 0: a size below 0 would read as an empty file."""

    def __init__(self, fd: int, at: int, size: int, name: str) -> None:
        if at < 0 or size < 0:
            raise ValueError("a span of a file can't start before it or be shorter than nothing")
        self.fd, self.at, self.size, self.name = fd, at, size, name

    def open(self) -> io.BufferedReader:
        return io.BufferedReader(_Span(self))


class _Span(io.RawIOBase):
    """A Handed's bytes, with a position of its own (os.pread never moves the file's, which other readers share)."""

    def __init__(self, of):
        self.of, self.pos = of, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=os.SEEK_SET):
        to = offset + {os.SEEK_SET: 0, os.SEEK_CUR: self.pos, os.SEEK_END: self.of.size}[whence]
        if to < 0:   # as a file says it: zipfile looks for a zip's end this way in one too short to have it
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))
        self.pos = to
        return to

    def tell(self):
        return self.pos

    def readinto(self, into):
        want = min(len(into), self.of.size - self.pos)
        if want <= 0:
            return 0
        try:
            got = os.pread(self.of.fd, want, self.of.at + self.pos)
        except (OSError, OverflowError) as e:
            raise Unreadable() from e
        if not got:   # the file is shorter than was said
            raise Unreadable()
        into[:len(got)] = got
        self.pos += len(got)
        return len(got)


def opened(file, mode="rb", encoding=None):
    """The file open to read: open(file, mode, encoding=encoding) of a path, a Handed's span ("rb" or "r")."""
    if not isinstance(file, Handed):
        return open(file, mode, encoding=encoding)
    if mode not in ("rb", "r") or mode == "rb" and encoding:
        raise ValueError(f"a handed file isn't opened as {mode!r}" + (f" with encoding {encoding!r}" if encoding else ""))
    return file.open() if mode == "rb" else io.TextIOWrapper(file.open(), encoding=encoding)


def file_size(file) -> int:
    return file.size if isinstance(file, Handed) else os.path.getsize(file)


def is_file(file) -> bool:
    return isinstance(file, Handed) or os.path.isfile(file)


def file_name(file) -> str:
    """The file's name without its folders."""
    return os.path.basename(file.name if isinstance(file, Handed) else file)


# ------------------------------------------------------------------ dates, numbers, text

# dates a file gives that aren't on the calendar ("2026-02-30", "2026-13-01", "T25:00"), noted by real() while a parse
# that says_impossible_dates runs (#1360: an impossible date was kept as written and the browser moved it to Mar 2)
_IMPOSSIBLE = contextvars.ContextVar("impossible_dates", default=None)
_ISO_START = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})(?:T([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?)?")


class Check(str):
    """A warning the import's review shows open, before Add, not among its other notes: something to look at in what
    was read (#1383: dates that could be read either way)."""


class NotRead(str):
    """A warning that an importer didn't read one of the upload's files. file: its path; why: it says what the file lacks
    (the columns to name), so it's worth keeping when the file is named as not read too (importers._notes)."""

    def __new__(cls, text, file, why=False):
        self = super().__new__(cls, text)
        self.file, self.why = file, why
        return self


def instant(s):
    """An instant with its time (ISO), as a time in UTC to compare; None for a date alone or what isn't one."""
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00")) if isinstance(s, str) and len(s) > 10 else None
        return t and (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


_whose = contextvars.ContextVar("whose", default=None)   # the list the people a parse meets are noted in, or None


@contextlib.contextmanager
def whose_heard():
    """While an upload is parsed: the [(name, birth date)] its importer notes (whose)."""
    out = []
    at = _whose.set(out)
    try:
        yield out
    finally:
        _whose.reset(at)


def whose(name="", born=""):
    """An importer's note of whose records a file says it holds, as the file writes them: for the import's review alone
    (_people.py), so it's in neither the records nor the warnings."""
    out = _whose.get()
    if out is not None and (name or born):
        out.append((name, born))


# What an importer says of an upload's files as parse() reads them: which it took something from, which its notes say it
# couldn't read, and the rest of what it knows. The phone app names the files that weren't read, and leaves pictures and
# papers among them out of an export, by this alone (importers._left_by), never by looking at the files again.

class Reading:
    """read: the files something was taken from, or whose place in the upload was; told: {a file its notes say wasn't read:
    those words, or None where they say it of several}; own: the files around one that was read which it knows and needs none of, so there's
    nothing to say of them; unsure: those that may be one a record names, or not."""

    def __init__(self):
        self.read, self.told, self.own, self.unsure = set(), {}, set(), set()


_reading = contextvars.ContextVar("reading", default=None)   # the Reading of the parse that runs, or None: nobody asks


@contextlib.contextmanager
def reading_heard():
    """While an upload is parsed: the Reading its importer notes (took, told, passed_over, unsure)."""
    out = Reading()
    at = _reading.set(out)
    try:
        yield out
    finally:
        _reading.reset(at)


def took(*rels):
    """An importer's note that it read these files of the upload (Reading.read)."""
    if (of := _reading.get()) is not None:
        of.read.update(rels)


def told(rel, words=None):
    """An importer's note that words, one of its warnings, say why it didn't read this file (Reading.told). -> words. A
    common.NotRead with why says the same by itself."""
    if (of := _reading.get()) is not None:
        of.told[rel] = words
    return words


def passed_over(*rels):
    """An importer's note that these files are around the ones it read, and hold nothing it reads (Reading.own)."""
    if (of := _reading.get()) is not None:
        of.own.update(rels)


def unsure(*rels):
    """An importer's note that one of these files may be the one a record names (Reading.unsure)."""
    if (of := _reading.get()) is not None:
        of.unsure.update(rels)


def withdrawn_said(results, reports=0):
    """The note on the results, and the reports with none, that a file marks cancelled or entered in error: [] or [one]."""
    parts = [f"{n} {what}{'s' if n != 1 else ''}" for n, what in ((results, "result"), (reports, "report")) if n]
    return [Check(f"Left out {' and '.join(parts)} marked as cancelled, withdrawn or entered in error by the source.")] if parts else []


def under(files, roots, held):
    """{root: its files} for the exports in an upload (importers.unread): each file with the nearest of roots ("" or
    "x/y/") it sits under, where held(its path below it). One pass over the files."""
    out = {}
    for rel in files:
        at = len(rel)
        while True:
            at = rel.rfind("/", 0, at)
            root = rel[:at + 1]
            if root in roots:
                if held(root, rel[at + 1:]):
                    out.setdefault(root, set()).add(rel)
                break
            if at < 0:
                break
    return out


def real(s):
    """s, an ISO date or time ("2026-03-01", "2026-03-01T08:30:00-05:00"), when its date and time are on the calendar
    and the clock; None, noted for the parse's warning (says_impossible_dates), when they aren't: never another day
    in its place (#1360). Text that doesn't start with an ISO date is given back as it is, for its reader to judge."""
    if isinstance(s, str) and re.match(r"\d{4}-?\d{2}", s) and not s.isascii() and re.search(r"[^\x00-\x7f]", s) and any(re.fullmatch(r"\d", c) for c in s if not c.isascii()):
        seen = _IMPOSSIBLE.get()   # a date in another script's digits (#1866): refused, not stored as written
        if seen is not None:
            seen.append(s[:10])
        return None
    m = _ISO_START.match(s) if isinstance(s, str) else None
    if not m:
        return s
    y, mo, d, hh, mi, ss = (int(x) if x is not None else 0 for x in m.groups())
    try:
        datetime(y, mo, d)
        ok = hh <= 23 and mi <= 59 and ss <= 60   # 60: a leap second, as FHIR's dateTime allows
    except ValueError:
        ok = False
    if ok:
        return s
    seen = _IMPOSSIBLE.get()
    if seen is not None:
        seen.append(m.group(0))
    return None


def says_impossible_dates(parse):
    """A parse() that adds one warning for the dates real() refused while it ran (#1360), as the records they dated
    were left out (or dated by another date the file gives) rather than moved to another day. Nested parses say it
    once, the outermost."""
    @functools.wraps(parse)
    def wrapped(*args, **kwargs):
        if _IMPOSSIBLE.get() is not None:
            return parse(*args, **kwargs)
        seen = []
        token = _IMPOSSIBLE.set(seen)
        said = lambda: (f"{n} date{'s' if n != 1 else ''} in the upload {'don' if n != 1 else 'doesn'}'t exist on the "   # noqa: E731
                        f"calendar (like {sorted(set(seen))[0]}). Sanguity didn't move {'them' if n != 1 else 'it'} to "
                        f"another day: what only {'they' if n != 1 else 'it'} dated was left out.")
        try:
            out = parse(*args, **kwargs)
        except ValueError as e:   # nothing left to show: the refusal says why, when these dates are part of it
            if not seen or type(e) is not ValueError:
                raise
            n = len(seen)
            raise ValueError(f"{e} {said()}") from e
        finally:
            _IMPOSSIBLE.reset(token)
        if seen and isinstance(out, dict):
            n = len(seen)
            out.setdefault("warnings", []).append(said())
        return out
    return wrapped


@contextlib.contextmanager
def dates_unnoted():
    """Within it, real() notes nothing: a date only looked at to choose another by (a report's date from its first
    member's) is said once, where what it dates is read, not twice (#1360)."""
    token = _IMPOSSIBLE.set(None)
    try:
        yield
    finally:
        _IMPOSSIBLE.reset(token)


def iso(s):
    """Normalise to an ISO string with offset (local -05/-06 kept when present); a bare date becomes noon. None for a
    date that isn't on the calendar (real)."""
    if not s:
        return None
    s = s.strip()
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        return real(s + "T12:00:00")
    return real(s.replace("Z", "+00:00"))


def says_a_date(s):
    """True when s starts with a date written as one ("2026-03-01...", "20260301..."), on the calendar or not: told from
    no date at all, so a warning for an impossible one (says_impossible_dates) isn't said again as "had no date"."""
    return bool(re.match(r"[0-9]{4}-?[0-9]{2}-?[0-9]{2}", (s or "").strip())) if isinstance(s, str) else False


def ymd(s):
    """YYYY-MM-DD from the start of "2026-03-01...", "20260301..." and the like; None when there's no date, or one that
    isn't on the calendar (real)."""
    m = re.match(r"([0-9]{4})-?([0-9]{2})-?([0-9]{2})", (s or "").strip())
    return real(f"{m.group(1)}-{m.group(2)}-{m.group(3)}") if m else None


# a number as printed, for a reader that finds one inside text (a value with its unit or flag after it, a range, a
# vital sign, a medicine's amount): "4.5", "1,234.5", "1.234,5", "4,5", "1'234", ".5", "1.2E-3", "5.0E3". It runs to its
# end ("1,000" and "3,5" are never 1 and 3), and what it matches is read by number_text, the one reader of a number
# (#870): nothing else in the importers or the FHIR export turns printed text into a number
NUMBER = (r"(?a:[-+]?(?:\d{1,3}(?:['\u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][-+]?\d+)?)"
          r"(?![.,'\u00a0\u202f]?\d)")   # the guard is outside the ASCII group: a value in mixed digits is refused whole
# a value given as a bound, as reports print one (comparator): "<0.5", "=<5", "≥ 60", Quest's "> OR = 60" (#870)
BOUNDS = r"<\s*(?:(?i:or)\s*)?=|>\s*(?:(?i:or)\s*)?=|=\s*<|=\s*>|<|>|≤|≥"
BOUND = re.compile(rf"\s*({BOUNDS})")
_CMP = {"=<": "<=", "≤": "<=", "=>": ">=", "≥": ">="}


def comparator(text):
    """A value given as a bound ("<15", "≤ 0.5", ">90", "> OR = 60"): its comparator, "<", "<=", ">" or ">=", else ""
    (#718). www/js/ranges.js rangeCmp is the same."""
    m = BOUND.match(str(text or ""))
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
    m = BOUND.match(s)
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


# (number_text's decimal_comma) readings for a file that writes decimal commas where something isn't settled (csv_labs)
COMMAS_UNSETTLED = "decimal commas, three decimals not shown"   # "1,250" is unread
POINTS_UNSETTLED = "decimal commas, none in these cells"   # "1.250" is unread
BOTH_UNSETTLED = "decimal commas, neither shown"   # "1,250" and "1.250" are unread


def number_text(s, decimal_comma=None):
    """A number as printed: "4.5", "1,234.5", "1.234,5", "4,5", "1'234", "1.2E-3"; None when it isn't one number. The one
    reader of a number as printed (#870): every importer's (a value by value_number, a range by range_text, a number in
    other text by NUMBER) and the FHIR export's. decimal_comma
    says whether the file writes decimal commas, where that's known: True where it does (a spreadsheet with "4,5"
    among its values, csv_labs: "1,250" is 1.25), False where it doesn't (a comma-delimited
    spreadsheet's, a row typed in: "1,250" is 1250), None where it isn't known (a spreadsheet with
    semicolons or tabs whose numbers don't show it, a C-CDA document, FHIR, CareSpace,
    MyChart, a PDF report): a comma that can't be a thousands separator is a decimal one ("3,5" is 3.5), one that can
    ("1,250") leaves the number unread, never a guess (#850). No thousands follow a leading 0 (#859): "0,500" is 0.5
    where the file's commas can be decimal (True, None), and unread where a comma before three digits groups thousands
    (False), as is any grouping that can't be one ("1234,500", "12,34.5"). Where it's True, a point before three digits
    groups thousands ("1.250" is 1250, as "1.250.000" is), and one that can't ("0.500", "1234.500") leaves the number
    unread. COMMAS_UNSETTLED, POINTS_UNSETTLED and BOTH_UNSETTLED (csv_labs) read as True does, except that
    COMMAS_UNSETTLED leaves a comma that could group thousands unread ("1,250", "250,000"), POINTS_UNSETTLED a single
    point before three digits ("1.250"; its "1,250" is 1.25), and BOTH_UNSETTLED both. Scientific notation is read in
    every mode: "1.2E-3" is 0.0012, "5,0E3" 5000 where commas can be decimal."""
    s = str(s or "").strip().replace("\u00a0", "").replace("\u202f", "").replace("'", "")
    if not s or not re.fullmatch(r"[-+]?[\d.,]*\d(?:[eE][-+]?\d+)?|[-+]?[\d.,]*[.,]\d+", s, re.ASCII):
        return None
    thousands = lambda sep: re.fullmatch(rf"[-+]?[1-9]\d{{0,2}}(\{sep}\d{{3}})+", s, re.ASCII)   # noqa: E731  "1,250", never "0,500"
    if "," in s and "." in s:   # the last one the decimal mark, the other in thousands: "1,234.5", "1.234,5"
        point, sep = (".", ",") if s.rfind(".") > s.rfind(",") else (",", ".")
        s, frac = s[:s.rfind(point)], s[s.rfind(point) + 1:]
        if not thousands(sep):
            return None
        s = s.replace(sep, "") + "." + frac
    elif "," in s:
        grouped = thousands(",")   # "1,250": in thousands, or 1.25 with a decimal comma
        if decimal_comma is not None and not decimal_comma and (grouped or re.fullmatch(r"[-+]?\d+,\d{3}", s, re.ASCII)):
            if not grouped:
                return None   # "0,500" where a comma before three digits groups thousands: it can't (#859)
            s = s.replace(",", "")
        elif grouped and decimal_comma in (None, COMMAS_UNSETTLED, BOTH_UNSETTLED):
            return None
        elif s.count(",") == 1:
            s = s.replace(",", ".")
        else:
            return None
    elif decimal_comma and thousands("."):   # "1.250" beside decimal commas
        if s.count(".") == 1 and decimal_comma in (POINTS_UNSETTLED, BOTH_UNSETTLED):
            return None
        s = s.replace(".", "")
    elif s.count(".") > 1:
        return None
    elif decimal_comma and "." in s:
        whole, _, last = s.partition(".")
        if len(last) == 3 and last.isdigit() and whole[-1:].isdigit():   # "0.500": three digits that can't be a group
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


def kept_flag(printed, v, lo, hi, cmp="", edge=""):
    """report_flag's flag as every importer stores it: twice ("HH", "LL", "AA") where the report itself says critical
    ("HH", "Critical high", "Panic low"; "AA" or "Critical", which way by its range where that places it), so the lab's
    own word isn't lost; else as report_flag gives it. Every reading of a stored flag goes through report_flag, to which
    "HH" is "H" and "AA" is "A" (ranges.read_flag), so a result saved before without the word is the same result."""
    return still_critical(report_flag(printed, v, lo, hi, cmp, edge), *(printed if isinstance(printed, (list, tuple)) else [printed]))


def still_critical(flag, *printed):
    """flag ("H", "L", "A" or "") as kept beside what was printed of it: doubled where one of those says critical and
    no other way than flag ("A" says none)."""
    return flag * 2 if flag and ({flag * 2, "AA"} if flag != "A" else {"HH", "LL", "AA"}) & {flag_code(p) for p in printed} else flag


_INTERPRETATION_TEXT = {"pos": "Positive", "det": "Detected"}   # HL7 ObservationInterpretation codes (#842)


def interpretation_text(codes):
    """(#842) What HL7's interpretation codes POS (positive) and DET (detected) say, as a result's text: "Positive" or
    "Detected" (the first of them among codes), else "". For a result with no value of its own, whose text they are
    (a C-CDA's interpretationCode, a FHIR Observation's interpretation). Never a flag: a positive pregnancy test isn't
    abnormal, so only the report's own H, L or A flag sets one (report_flag)."""
    for c in codes if isinstance(codes, (list, tuple)) else [codes]:
        t = _INTERPRETATION_TEXT.get(c.strip().lower()) if isinstance(c, str) else None
        if t:
            return t
    return ""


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


# ------------------------------------------------------------------ what can't be added, and why

class LeftOut:
    """An importer's notes, in `warnings`, of what it leaves out. A server says each where it's met, in the words given. In
    the phone app they're said once for each kind, by say() when all is read: how many, why, and the files' names without
    their folders. kinds: another LeftOut's, to be counted with it."""

    def __init__(self, warnings, kinds=None):
        self.warnings, self.kinds = warnings, {} if kinds is None else kinds

    def add(self, said, n, one, many="", names=(), so=("it can't be added", "they can't be added"), each=()):
        """said: a server's note, None where it says nothing. n things, of which the phone says `one` ("letter has no date") or `many`; with n None
        `one` is its whole note. each: what each of the n is called, in the file: up to NAMED of them are said by it, "“Potassium” has no date"."""
        import sys
        config = sys.modules.get("server.config")   # (as zip_ratio has it)
        if not (config and config.PHONE):
            self.warnings += [said] if said else []
            return
        if each := [x if isinstance(x, str) else "" for x in each]:
            names = [" ".join(re.sub("[“”]", '"', x).split()) for x in each]
        kind = self.kinds.setdefault((one, many, so), [0, [], bool(each), []])   # (whether the names are the things' own; the files')
        kind[0] += n or 0
        kind[3].extend(() if each else names)
        kind[1].extend(names if each else (re.sub("[“”]", '"', x.rsplit("/", 1)[-1]) for x in names))

    def say(self):
        for (one, many, so), (n, names, called, files) in self.kinds.items():
            if not n:
                self.warnings.append(one)
                continue
            if called and not all(names):   # (some have no name: only counted)
                names = []
            if called and names and n == len(names) <= NAMED:   # "result has no date": of which only what's lacking is said
                some = [f"“{x if len(x) <= 60 else x[:59] + '…'}”" for x in names]
                self.warnings.append(" and ".join(x for x in (", ".join(some[:-1]), some[-1]) if x) + f" {'has' if n == 1 else 'have'}{(one if n == 1 else many).split('has' if n == 1 else 'have', 1)[1]}, so {so[n != 1]}.")
                continue
            for x in files[:3]:
                told(x)
            named = [f"“{x if len(x) <= 60 else x[:59] + '…'}”" for x in names[:3]] + ([f"{len(names) - 3:,} more"] if len(names) > 3 else [])
            self.warnings.append(f"{n:,} {one if n == 1 else many}, so {so[n != 1]}"
                                 + (": " + " and ".join(x for x in (", ".join(named[:-1]), named[-1]) if x) if named else "."))
        self.kinds.clear()


NAMED = 3   # of what can't be added, at most: more are counted, with these
_EACH = re.compile(r"((?:\0|“[^”]*”)(?:(?:, | and )(?:\0|“[^”]*”))*) (?:has|have) no [a-z ]+, so (?:it|they) can't be added\.")
_CANT_ADD = re.compile(r"([^\s,]\S{0,11}) [^“]*, so (?:it|they) can't be added\b")


def cant_add(note):
    """How many things a note of LeftOut.say's says can't be added; None for any other note."""
    if m := _EACH.fullmatch(note):   # (each by its name)
        return len(re.findall("\0|“[^”]*”", m[1]))
    m = _CANT_ADD.match(note)
    n = m[1].replace(",", "") if m else ""
    return int(n) if n.isdecimal() else None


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


def _cost(pieces):
    """json_cost's estimate over pieces of a JSON text, as bytes, one after another."""
    n, size, width = 0, 0, 1
    tail = b""   # an escape cut in two by a piece's end
    for piece in pieces:
        seen, tail = tail + piece, piece[-5:]
        n += 128 * (piece.count(b",") + piece.count(b":")) + 64 * (piece.count(b"[") + piece.count(b"{"))
        size += len(piece)
        if width < 4 and _WIDEST.search(seen):
            width = 4
        elif width < 2 and _WIDE.search(seen):
            width = 2
    return n + 2 * width * size   # the file as one string, and the strings it holds


def json_cost(path):
    """An estimate of the memory json.load takes for the file at path, in bytes, at least what it takes; for an NDJSON
    file, its lines together. The file is read a piece at a time."""
    with opened(path) as f:
        return _cost(iter(lambda: f.read(1 << 20), b""))


def json_cost_bytes(data):
    """The same estimate for a JSON text already in memory (a phone's upload), before anything parses it."""
    return _cost(bytes(data[i:i + (1 << 20)]) for i in range(0, len(data), 1 << 20))


class TooLarge(ValueError):
    """A file refused before it's read, for the memory reading it would take (#1186): the whole upload's refusal."""


def more_memory():
    """What a file that's refused so would take, in words; on a phone there's no server whose memory it is."""
    import sys
    config = sys.modules.get("server.config")   # (as zip_ratio has it)
    return "more memory" if config and config.PHONE else "more of the server's memory"


def json_too_large(rel):
    return TooLarge(f"{rel} would take {more_memory()} to read than a health record does (with the "
                      f"JSON before it, over {JSON_MEMORY // 1024 ** 2} MB), so the upload was not read.")


# ------------------------------------------------------------------ how deep JSON nests
# Counted before anything parses it. The server's own readers use these through server/nesting.py; they are here since
# build.py, which may load no other module of the server, reads files with them.
MAX_DEPTH = 100   # lists and objects inside each other: several times what a FHIR record or a portal's export nests
# a string (its brackets aren't levels: written unrolled, it's read about twice as fast), or what holds no bracket
_NOT_A_BRACKET = re.compile(r'"[^"\\]*+(?:\\.[^"\\]*+)*+"?|[^][{}"]++', re.DOTALL)
_LEVEL = {"[": 1, "{": 1, "]": -1, "}": -1}


class TooDeep(ValueError):
    """JSON nested past MAX_DEPTH: nothing of it was parsed."""


def json_depth(text):
    """How many arrays and objects lie inside each other in a JSON text, counted before it's parsed, without recursion
    (summed by accumulate: 32 MB of brackets in half a second)."""
    return max(accumulate(map(_LEVEL.__getitem__, _NOT_A_BRACKET.sub("", text))), default=0)


def refuse_too_deep(text, what="This"):
    if json_depth(text) > MAX_DEPTH:
        raise TooDeep(f"{what} is nested more than {MAX_DEPTH} levels deep, so it wasn't read.")


def _json_text(data):
    """data as json.loads decodes it (bytes: UTF-8, UTF-16 or UTF-32)."""
    return data.decode(json.detect_encoding(data), "surrogatepass") if isinstance(data, (bytes, bytearray)) else data


def json_loads(data, what="This", **kw):
    """json.loads for JSON that came from outside: TooDeep, a ValueError in words, past MAX_DEPTH."""
    text = _json_text(data)
    refuse_too_deep(text, what)
    return json.loads(text, **kw)


def json_too_deep(data):
    """Whether bytes are JSON nested past MAX_DEPTH; False for bytes that aren't text, which the parser refuses."""
    try:
        return json_depth(_json_text(data)) > MAX_DEPTH
    except UnicodeDecodeError:
        return False


class _Root(Exception):
    """refuse_xml_decls' stop: the root element was reached, and nothing is declared after it."""


class _Declared(Exception):
    """refuse_xml_decls' refusal, told apart from the ValueError expat raises for an encoding it can't read."""


def refuse_xml_decls(raw, said):
    """ValueError(said) when the XML document in raw declares a DOCTYPE or an entity (#1535, #1164), found by expat
    itself as ElementTree's parser will read the document: in its own encoding (UTF-16 with or without a byte-order
    mark too), and in the prolog alone, so it stops at the root element. A document it can't read is the caller's
    parser's to say so: one not well-formed, and one whose declared encoding expat can't read (unknown, not a text
    encoding, multi-byte, a codec that fails), which stops it at the XML declaration, before anything is declared, and
    the caller's parser there just the same (#1164 review M2). C-CDA's reader and OFX 2's use it."""
    from xml.parsers import expat

    def declared(*_):
        raise _Declared

    def root(*_):
        raise _Root

    p = expat.ParserCreate()
    p.StartDoctypeDeclHandler = p.EntityDeclHandler = declared
    p.StartElementHandler = root
    try:
        p.Parse(raw, True)
    except _Declared:
        raise ValueError(said) from None
    except (_Root, expat.ExpatError, LookupError, UnicodeError, ValueError):
        pass


# (#1217, #1218) a number no browser's JSON.parse reads: NaN and Infinity written bare, and 1e999, which Python reads
# as infinity. Kept, it was written back as bare NaN or Infinity, and the profile's records then couldn't be opened.
NOT_FINITE = "a number too large to keep or not a number at all (such as Infinity or NaN)"


# The largest amount of money a record holds: far past any medical bill, and low enough that adding up millions of
# them can't overflow a float to Infinity, which the data's reply would hold and no browser reads. One past it is read
# as no amount (oop/costplan/taxreport _money) and refused in words where amounts are typed or imported.
MAX_MONEY = 1e12


def too_much_money(x):
    """Whether the number x is past MAX_MONEY either way (an int too large for a float too)."""
    try:
        return abs(x) > MAX_MONEY
    except OverflowError:
        return True


MONEY_COMMAS = "write commas only between thousands and a point before the cents, such as 1,250.00 or 12.50"


class MoneyCommas(ValueError):
    """An amount typed with a comma that's neither in thousands nor a decimal comma ("1,2,3", "12,5000")."""


def money_text(s):
    """An amount of money as typed (a bill or a plan year on Costs, a payment or a claim typed in on Type records in),
    once "$" and the spaces at its ends are gone: a space inside only between groups of three digits ("1 250"); a comma before groups of three digits is in thousands ("1,250", "12,500.00"), one
    before one or two digits at the end a decimal comma ("12,50" and "12,5" are 12.5). Any other comma ("1,2,3",
    "12,5000", "1.234,50"), and any other space ("12 50", "1, 250"), raises MoneyCommas, never a guess: the page took every comma out, so "12,50" was 1250
    (release 0.3.0). None for what isn't an amount; a leading "-" kept for the caller to refuse. The page's own check
    is ranges.js moneyRead, the same reading."""
    t = str(s or "").replace("$", "").strip()
    neg = t.startswith("-")
    t = t[1:].lstrip() if neg else t
    digits = lambda x: x.isascii() and x.isdigit()   # noqa: E731  (ASCII only: "١٢" isn't an amount here)
    if "," in t or any(c.isspace() for c in t):   # split, not a pattern (test_importer_redos)
        whole, point, cents = t.partition(".")
        head, comma, tail = t.partition(",")
        if comma and digits(head) and digits(tail) and len(tail) <= 2:   # "12,50", "12,5": a decimal comma
            t = head + "." + tail
        else:   # in thousands: "1,250", "12,500.00", "1 250"; never "0,500", "12 50", "1, 250" or "1.234,50"
            groups = whole.split("," if "," in whole else " ")
            if not (len(groups) > 1 and digits(groups[0]) and len(groups[0]) <= 3 and groups[0][0] != "0"
                    and all(digits(g) and len(g) == 3 for g in groups[1:]) and (not cents or digits(cents))):
                raise MoneyCommas(MONEY_COMMAS)
            t = "".join(groups) + point + cents
    whole, point, cents = t.partition(".")
    if not (whole or cents) or (whole and not digits(whole)) or (cents and not digits(cents)):
        return None
    x = number_text(whole + ("." + cents if cents else ""), False)   # the one reader (#870); None past a float
    return None if x is None else -x if neg else x


def not_finite_left_out(n):
    """The warning for n such numbers an importer left out."""
    return f"Left out {n} number{'s' if n != 1 else ''} too large to keep or not a number at all (such as Infinity or NaN)."


def finite(x):
    """Whether the number x (int or float) is one a float holds, finite: not NaN or Infinity, nor an int past the
    largest float (1e999 written as 400 digits, which math.isfinite can't even convert)."""
    try:
        return math.isfinite(x)
    except OverflowError:
        return False


def finite_json(left, parse_float=float):
    """json.load's hooks that leave out (as None) a number no browser can read, counting each in left[0]; parse_float
    reads the others. An integer of more digits than the largest float has (309) is never converted (Python refuses
    a string of over 4,300 digits, with a message of its own)."""
    def number(s):
        v = parse_float(s)
        if math.isfinite(v):
            return v
        left[0] += 1
        return None

    def integer(s):
        v = int(s) if len(s) <= 310 else None
        if v is not None and finite(v):
            return v
        left[0] += 1
        return None

    def constant(s):
        left[0] += 1
        return None
    return {"parse_float": number, "parse_int": integer, "parse_constant": constant}


def load_json(path, rel, spent=None, **kw):
    """The JSON file at path read whole (json.load, keyword arguments passed on), refused before it's read with
    json_too_large when json_cost puts it over JSON_MEMORY: with spent (a list of one number, the estimate of what the
    same parse read before), this file and those together. Every importer that reads a JSON file whole reads it here."""
    cost = json_cost(path) + (spent[0] if spent else 0)
    if cost > JSON_MEMORY:
        raise json_too_large(rel)
    if spent is not None:
        spent[:] = [cost]
    with opened(path, "r", "utf-8-sig") as f:
        refuse_too_deep(f.read(), rel)
        f.seek(0)
        return json.load(f, **kw)


# ------------------------------------------------------------------ lab names

LAB_ALIASES_FILE = os.environ.get("SANGUITY_LAB_ALIASES") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "lab-aliases.json")


@functools.lru_cache(maxsize=None)
def _aliases_file():
    try:
        with open(LAB_ALIASES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except OSError:   # no path to open where the engine is inside a zip, as in the phone app: what loaded this module has it
        try:
            raw = __spec__.loader.get_data(os.path.normpath(LAB_ALIASES_FILE))
        except OSError:
            raw = None
        if raw is None:
            raise
    return json.loads(raw.decode("utf-8"))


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
def learned_alias():
    """(#1695) {lower-case spelling: canonical name} for the aliases lab-aliases.json's "learned" names: added after
    imports could have saved a series under them (labmap.listed charts such a series with its lab)."""
    return {a.lower(): c for c, d in lab_defs().items() for a in d.get("learned", [])
            if a.lower() in {x.lower() for x in d.get("aliases", [])}}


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


_QUOTED = contextvars.ContextVar("sanguity_columns_quoted", default=False)


@contextlib.contextmanager
def columns_quoted():
    """In the phone app's reader: the column names a refusal lists are in quotes, told from its own words."""
    was = _QUOTED.set(True)
    try:
        yield
    finally:
        _QUOTED.reset(was)


def column(name):
    """A column's name in a refusal's list."""
    if not _QUOTED.get():
        return name
    from .. import bidi
    return bidi.quoted(name)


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


def _code_of(loinc):
    """A LOINC code as a source gave it, as the list is looked up by it: as text, the white space at its ends off."""
    return str(loinc).strip() if loinc else ""


def canonical_lab(name=None, loinc=None):
    """The canonical series name for a lab, by LOINC code first, then by name or alias (case-insensitive). None when
    lab-aliases.json doesn't know it: keep the source's own name then (series_name). None too for a name read as
    reported (as_reported, #1337).
    (#1954) A lab whose code the list doesn't list is never found by a name the list gives another code: that code may
    be another test of the name (a 24-hour urine potassium, 2829-0, named "Potassium", is not Potassium, Blood's
    2823-3; a urine creatinine, 2161-8, named "Creatinine", not the blood one's 2160-0), and Sanguity has no LOINC table
    to tell a urine code from a blood one. A lab the list gives no code is found by its name, whatever the code: its
    name is all the list knows it by."""
    if _unlisted(name):
        return None
    code = _code_of(loinc)
    if code and code in _by_loinc():
        return _by_loinc()[code]
    canon = (name and lab_alias().get(name.strip().lower())) or None
    return None if code and canon and lab_defs()[canon].get("loinc") else canon


CODE_SHOWN = 20   # (#1954) a source's code in a series' name, at most (series_name): a LOINC code is 10 characters at most


# what a panel's or a specimen's words say a result was measured in, where that isn't blood
_SPECIMENS = tuple((said, re.compile(rf"\b(?:{words})\b", re.I)) for said, words in (
    ("blood", r"blood|bld|serum|plasma|clearance"),   # (a creatinine clearance has a blood and a urine creatinine)
    ("urine", r"urines?|urinary|urinalys[ie]s|ua|u/a|ur|microalb\w*"),
    ("CSF", r"csf|cerebrospinal|spinal fluid"),
    ("stool", r"stools?|fa?eces|fa?ecal"),
    ("saliva", r"saliva|salivary"),
    ("sweat", r"sweat"),
    ("body fluid", r"(?:body|pleural|peritoneal|ascitic|synovial|joint|pericardial|amniotic) fluid")))
# the other words of a panel of that specimen alone ("Urinalysis, Complete w/Reflex to Culture"); any more, and it may hold
# blood tests too ("CMP + UA", "Kidney profile with urine albumin")
_OF_ANY = """a and analysis automated by clean catch collection complete culture exam examination for hour hours hr hrs if in indicated
    manual microscopic microscopy of only panel poc poct random randm reflex reflexed rflx routine sample screen specimen spot
    stain studies study test tests timed to void w with"""
_OF_ONE = {said: frozenset(f"{_OF_ANY} {words}".split()) for said, words in (
    ("urine", "alb albumin creat creatinine dip dipstick gross m macroscopic micro midstream prot protein ratio sediment stick total"),
    ("CSF", "cell cells count counts diff differential fluid glucose gram protein total"),
    ("stool", "fat fit immunochemical occult ova parasite parasites"), ("saliva", "cortisol"), ("sweat", "chloride"),
    ("body fluid", "cell cells count counts diff differential glucose gram protein total"))}
_WITHOUT = re.compile(r"\b(?:without|w/o|no) (?:micro\w*|reflex|culture)\b", re.I)
# of a blood sample whatever the panel
_BLOOD_ALONE = {"CKD-EPI eGFR"}
_NOT_A_SPECIMEN = re.compile(r"\b(?:occult blood|(?:red|white) blood cells?)\b", re.I)   # looked for, not measured in


@functools.lru_cache(maxsize=4096)
def _measured_in(text):
    text = _NOT_A_SPECIMEN.sub(" ", " ".join(text[:500].split()))
    return frozenset(said for said, rx in _SPECIMENS if rx.search(text))


@functools.lru_cache(maxsize=4096)
def _panel_of(text):
    """The one specimen a panel's words name ("blood", "urine"...), or "": none, two, or one beside words that may be
    blood tests' ("CMP + UA")."""
    said = _measured_in(text)
    if len(said) != 1 or "blood" in said:
        return "".join(said) if len(said) == 1 else ""
    if len(text) > 500:   # (more than _measured_in reads)
        return ""
    (one,), rest = said, _WITHOUT.sub(" ", _NOT_A_SPECIMEN.sub(" ", " ".join(text.split())))
    words = re.findall(r"[^\W\d_]+", dict(_SPECIMENS)[one].sub(" ", rest).lower())
    return one if _OF_ONE[one].issuperset(words) else ""


def specimen_said(name, *panels, specimen=None):
    """What a result named name was measured in, where that isn't blood ("urine", "CSF"...): by the words of its specimen
    where they name one alone, else the first of panels that is of one specimen and nothing else (_panel_of). "" where
    none is ("Serum and urine", "CBC", "CMP + UA"), where it's blood, or where the name says it for itself ("Sodium,
    Random Urine")."""
    if not isinstance(name, str) or _measured_in(name):
        return ""
    said = _measured_in(specimen) if isinstance(specimen, str) else ()
    one = next(iter(said)) if len(said) == 1 else next((p for t in panels if isinstance(t, str) and (p := _panel_of(t))), "")
    return "" if one == "blood" else one


RECORDS = "records"   # the source records whose results a series told apart by its specimen has, for the check of what's here (preview.py): never saved


def specimen_base(name):
    """The listed lab whose name series_name told apart by its specimen ("Glucose (urine)": Glucose, Blood), or None."""
    m = re.fullmatch(r"(.{1,200}) \(([A-Za-z ]{1,20})\)", name) if isinstance(name, str) else None
    if not m or m[2] not in {said for said, _ in _SPECIMENS[1:]} or name.lower() in lab_alias():
        return None
    return next((c for c in lab_defs() if (_displays().get(c) or c) == m[1]), None)


def series_name(name, loinc=None, *panels, specimen=None):
    """(#1954) The name an importer gives a lab's series from the name and LOINC code its source gives it: the list's
    (canonical_lab) when it knows the lab; else the name as reported, but for a name the list gives a lab of another
    code: that lab's name (its display, else its canonical name) told apart by the code, "Creatinine (LOINC 2161-8)",
    "Glucose (LOINC 5792-7)". As reported, such a name would read as the list's lab: charted with it (the page joins
    series by name) and found as it by its name (a condition's labs, a panel), while its code says it may be another
    test (a urine creatinine beside the blood one). It is one name for every spelling and letter case of the lab
    ("HGB" and "Hemoglobin" under 20509-6 are one series), as an import keys a series by its code: two names of one
    code would be two series of one key. A name read as reported (as_reported, #1337) stays as it is.
    panels, specimen: the words of its panel and its specimen. The list's labs are blood tests, so with no code, one of
    its names in a urinalysis (or spinal fluid, stool...) is told apart by that, "Glucose (urine)", not charted as the
    blood test; in a panel that may hold blood tests too, it stays the list's (specimen_said)."""
    canon = canonical_lab(name, loinc)
    if canon and canon not in _BLOOD_ALONE and not _code_of(loinc) and (said := specimen_said(name, *panels, specimen=specimen)):
        return f"{_displays().get(canon) or canon} ({said})"
    if canon or not isinstance(name, str) or _unlisted(name):
        return canon or name
    code = _code_of(loinc)
    listed = lab_alias().get(name.strip().lower())
    if code and listed:   # (a lab the list gives a code: canonical_lab named any other)
        return f"{_displays().get(listed) or listed} (LOINC {' '.join(code.split())[:CODE_SHOWN]})"
    return name


# ---- Sanguity's names for labs (#1332): lab-aliases.json's "display", what people read and never a key, a match, an
# export code or a calendar UID. The order of choice is one everywhere (the page's util-app.js labNameShown, the visit summary,
# a lab day's PDF, share links): a name the user gave the lab (Settings → Names, labNicknames), then Sanguity's name for
# it, then the name in the records.

@functools.lru_cache(maxsize=None)
def _displays():
    """{canonical name: its display}, for the labs lab-aliases.json gives one."""
    return {c: d["display"].strip() for c, d in lab_defs().items()
            if isinstance(d.get("display"), str) and d["display"].strip()}


_LONGEST = {}


def _longest(key, labs):
    """The length of labs' longest name, for each of the two lab tables _suffixed reads (both cached for the process)."""
    if key not in _LONGEST or _LONGEST[key][0] is not labs:
        _LONGEST[key] = (labs, max(map(len, labs), default=0))
    return _LONGEST[key][1]


def _suffixed(name, labs):
    """(lab, org) for a name "<lab> (<org>)" as resolve_name names a lab of labs in a second unit, or None. The org's
    own brackets are allowed ("TSH (Northfield Clinic (East))"), and the longest lab is read first ("CMV PCR (log)
    (Northfield Clinic)" is CMV PCR (log)'s). (#1954) Never a name series_name told apart by its code ("Total Protein
    (LOINC 2888-6)"): that's another test than the list's of its name, so it isn't shown or known as the list's."""
    if not name.endswith(")") or " (LOINC " in name:
        return None
    # only a prefix as long as a lab's name can be one: a row name of 1 MiB of " (" copied and looked up each prefix
    # ending at one, quadratic, on every read of the profile
    i = min(len(name), _longest(id(labs), labs) + 2)
    while (i := name.rfind(" (", 0, i)) > 0:
        if name[:i] in labs and i + 2 < len(name) - 1:
            return name[:i], name[i + 2:-1]
    return None


def lab_display(name):
    """Sanguity's name for a lab series named name, or None: the display of the lab whose canonical name is exactly
    name (letter case too); or, for "<that name> (<org or unit>)" as resolve_name names a lab in a second unit, that
    display with the same brackets ("Sodium (Northfield Lab)"). Never through an alias: a series named by one ("HGB",
    "Platelets") is one the importers or a lab name match kept as it was, so it isn't shown as the list's lab; nor is
    a spelling that reads as "<lab> (...)" ("LDL Cholesterol (Calculated)", LDL Cholesterol's), and a name the list
    knows whole is never read by its base ("CMV PCR (log)" is a lab of its own)."""
    if not isinstance(name, str):
        return None
    if name in _displays():
        return _displays()[name]
    m = _suffixed(name, _displays())
    if m and name.strip().lower() not in lab_alias():
        return f"{_displays()[m[0]]} ({m[1]})"
    return None


def _spaced(s):
    return " ".join(s.split())


# ---- (#1334) A name the list doesn't know, tidied: shown in place of a report's "HEPATITIS C ANTIBODY", "Specimen
# Type:" or "Blasts, Absolute" by the few rules below, which keep what it means. On the server only (records._assemble
# sends the result as labNames), never in JavaScript, so there's one copy of them. Every pattern is ASCII-only and
# anchored with \Z (Python's $ also matches before a final newline), and nothing calls capitalize() or title().

_A = re.ASCII
# util-app.js LAB_WORDS, labWordy, panelPart, panelWord and panelName, ported (#451, #458): a name in capitals in sentence
# case, its abbreviations kept. tests/fixtures/lab-name-tidy.json's "panel_name" vectors run through both, so the two
# never drift: change one, change the other.
LAB_WORDS = frozenset((
    "AND OR OF WITH W/ W/O TO FOR IN ON BY NO PLUS ONLY SED RATE TIME IRON UREA FREE CELL RED GAS "
    "ACID URIC DIFF QUAL TEST BODY MASS ZINC LEAD BONE SWAB REACTIVE HYDROXY SPECIFIC TYPE DRUG GAP AUTO MONO GRAM HIGH LOW "
    "COMP HEP VIT MAG PHOS FLU PREG BETA PAP TOX LOAD CORD BASE FAST HOUR SITE SKIN BILE STOOL").split(" "))
_WORDY = re.compile(r"(?:[^AEIOUY]|[BCDFGKPT][LR]|[CPTW]H[LR]?|S[CKPT]?[LRH]?|S[MNQW]|[DST]W|WR|[GKP]N|P[ST]|RH)?[AEIOUY]", _A)
_HARD_END = re.compile(r"[^AEIOUYHLRST]{3}\Z", _A)
_UPPER_RUN = re.compile(r"[A-Z]+", _A)
_PANEL_WORD = re.compile(r"W/O\b|[A-Z0-9]+(?:-[A-Z0-9]+)*/?", _A)
_HAS_LOWER = re.compile(r"[a-z]", _A)
_FIRST_LOWER = re.compile(r"\A([^A-Za-z0-9]*)([a-z])", _A)
_DIGIT = re.compile(r"[0-9]", _A)


def _panel_part(m):
    w = m.group(0)
    return w.lower() if w in LAB_WORDS or (len(w) > 4 and _WORDY.match(w) and not _HARD_END.search(w)) else w


def _panel_word(m):
    t = m.group(0)
    w = t[:-1] if t.endswith("/") else t
    if t in LAB_WORDS or w in LAB_WORDS:
        out = w.lower()
    elif _DIGIT.search(w):
        out = _UPPER_RUN.sub(lambda x: x.group(0).lower() if x.group(0) in LAB_WORDS else x.group(0), w)
    else:
        out = _UPPER_RUN.sub(_panel_part, w)
    return out + t[len(w):]


def panel_name(p):
    """A name in capitals as the page reads a panel's (util-app.js panelName, #451, #458): "IRON AND TIBC" -> "Iron and
    TIBC", "VITAMIN D, 25-HYDROXY" -> "Vitamin D, 25-hydroxy", "ACTH" kept; one with a lower-case letter as it is."""
    if _HAS_LOWER.search(p):
        return p
    return _FIRST_LOWER.sub(lambda m: m.group(1) + m.group(2).upper(), _PANEL_WORD.sub(_panel_word, p), count=1)


TIDY_LENGTH = 200   # tidy_lab_name's longest name
# each pattern starting at the end of a name starts only where a run of spaces does (or at its comma): the same match
# a search finds, without trying every space of a long run again (test_importer_redos)
_ALNUM = re.compile(r"[A-Za-z0-9]", _A)
_AUTO = re.compile(r"(%|\babsolute),\s*auto\Z", _A | re.I)        # ", Auto" after a "%" or "Absolute" only
_CELL = re.compile(r"\b(?:neut|lymph|mono|eos|baso|band|blast|seg|gran|myelo|promyel|metamyel|nrbc|retic)", _A | re.I)
# (pattern at the end of the base, its words in brackets, whether it needs a white-cell word): one is peeled at most
_AT = r"(?:,|(?<![\s,]))"                                          # a comma, or the start of a run of spaces
_QUALIFIERS = ((re.compile(_AT + r"\s*%\Z", _A), "%", False),           # each after a comma too ("Blasts, Relative")
               (re.compile(_AT + r"\s+percent\Z", _A | re.I), "%", False),
               (re.compile(_AT + r"\s+relative\Z", _A | re.I), "%", True),
               (re.compile(_AT + r"\s+absolute\Z", _A | re.I), "absolute", False),
               (re.compile(_AT + r"\s+UA\Z", _A), "urine", False),      # UA and CSF: in capitals only
               (re.compile(_AT + r"\s+CSF\Z", _A), "CSF", False))
_NOT_URINE = re.compile(r"urin|uric|serum|plasma", _A | re.I)      # "Uric Acid UA", "Serum UA": UA is uric acid there
_NOT_CSF = re.compile(r"csf|spinal", _A | re.I)
_STILL = re.compile(r"(?:%|\b(?:percent|relative|absolute|abs|UA|CSF))\Z", _A | re.I)


def _peel(base):
    """(base without its last qualifier, the qualifier's words) or (base, None): never when what's left has no letter
    or digit, or still ends in one ("Lymphocytes Absolute %", "Neutrophils %, CSF" mean two things at once)."""
    for rx, q, cell in _QUALIFIERS:
        m = rx.search(base)
        if not m:
            continue
        rest = base[:m.start()].rstrip(" ,")   # "Blasts , Absolute": no space or comma left before the bracket
        if (not _ALNUM.search(rest) or (cell and not _CELL.search(rest)) or _STILL.search(rest)
                or (q == "urine" and _NOT_URINE.search(rest)) or (q == "CSF" and _NOT_CSF.search(rest))):
            return base, None
        return rest, q
    return base, None


def _split_tail(s):
    """(base, tail): tail the brackets that end the name, with the space before them, never changed: one "(...)" or
    more, each with brackets of its own allowed ("(Northfield Clinic (East))", "(External) (Northfield Clinic)"); "" when
    the name has none. None, so the name is left as it is, when a bracket is anywhere else, they don't pair up, or
    nothing comes before them ("X (Y) Z", "X (Y", "X (Y):")."""
    i = s.find("(")
    if i < 0:
        return None if ")" in s else (s, "")
    if ")" in s[:i] or not s[:i].strip():
        return None
    depth = 0
    for ch in s[i:]:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0 and not ch.isspace():
            return None
    if depth:
        return None
    j = len(s[:i].rstrip())
    return s[:j], s[j:]


def _trail(s):
    """s without one ":" or " -" at its end, nor the spaces before it (#1622: a string step, not a pattern)."""
    t = s.rstrip()
    if t.endswith(":") or (t.endswith("-") and t[:-1] != t[:-1].rstrip()):
        return t[:-1].rstrip()
    return s


def _tidy_once(s):
    split = _split_tail(s)
    if split is None:
        return s
    base, tail = split
    caps = not _HAS_LOWER.search(base)
    b = _trail(base)
    if not _ALNUM.search(b):
        b = base
    b = _AUTO.sub(r"\1", b, count=1)
    b, q = _peel(b)
    if caps:
        b = panel_name(b)
    return b + (f" ({q})" if q else "") + tail


def tidy_lab_name(name):
    """(#1334) A lab name the list doesn't know, as it's shown: its spacing collapsed; a trailing ":" or " -" dropped;
    ", Auto" dropped after "%" or "Absolute"; one trailing qualifier put in brackets ("%" or " percent" -> "(%)",
    " Absolute" -> "(absolute)", " Relative" -> "(%)" after a white-cell word, ", UA" -> "(urine)" unless it says urine
    or uric acid or serum already, ", CSF" -> "(CSF)"), none where two are stacked ("Lymphocytes Absolute %"); a name in
    capitals in sentence case as panel_name has it ("SPECIMEN TYPE:" -> "Specimen type", "PROTEIN, UA" -> "Protein
    (urine)"). A trailing "(...)" (an org, a unit, "(External)", "(a source)"; brackets in it too, "(Northfield Clinic
    (East))") is never changed, nor is a name with a character outside ASCII or a bracket anywhere else or unpaired
    ("X (Y):", "X (Y"), spacing aside. "Abs" is never expanded (it's antibodies in "TPO Abs"), and only ", Auto"
    goes ("DAT Auto Control" keeps it). A name the rules would tidy again differently ("X::") is left as it is (spacing
    aside), so the result is always its own tidy name. Display text only, never a key or a match; lab_names decides
    whether it's shown. A name over TIDY_LENGTH characters keeps its spacing collapse alone (#1622: lab names are
    short, and the rules' patterns needn't see a long one). tests/fixtures/lab-name-tidy.json pins the rules."""
    s = " ".join(str(name).split())
    if not s or not s.isascii() or len(s) > TIDY_LENGTH:
        return s
    t = _tidy_once(s)
    return t if _tidy_once(t) == t else s


def _known(name):
    """Whether lab-aliases.json knows a series name: a lab's name or spelling, or "<a lab's name> (<org or unit>)" as
    resolve_name names a second unit's. The tidy rules leave those to the list."""
    k = name.strip().lower()
    if k in lab_alias():
        return True
    return _suffixed(name, lab_defs()) is not None


@functools.lru_cache(maxsize=None)
def _listed():
    """(#1334) Every name and spelling in lab-aliases.json, and every display, as _loose has them: a tidied name that
    reads as one would say the series is charted as that lab, so it's never shown."""
    return frozenset(_loose(n) for n in [*lab_alias(), *_displays().values()])


def lab_names(names, rows=(), reserved=()):
    """{name: Sanguity's name for it} for each of names (the profile's charted lab series) and rows (names its results
    were reported under, a drawer row's own, which aren't tests of their own) whose Sanguity name differs from the name
    beyond its spacing, letter case included ("D-Dimer" is shown as "D-dimer"): what the records the page reads carry
    as "labNames" (records._assemble, #1332). A pure function of the names and lab-aliases.json, the same for everyone
    who reads the profile (a user's names are applied over it: display_name, util-app.js labNameShown).
    A Sanguity name that would read as another series' name or another series' Sanguity name (letter case, spacing and
    punctuation aside, as _loose has them) is dropped, so two series kept apart never look like one test: beside a
    series "Platelets", "Platelet Count" stays "Platelet Count", and beside "Neutrophils%", "Neutrophils %" stays as it
    is. A row's name is never one a series' is dropped for: a report's "SODIUM" row is a result of the series "Sodium,
    Blood", not another test; a row's own Sanguity name is dropped when it reads as a series' name or a series'
    Sanguity name.
    (#1334) A name the list doesn't know (_known) has the tidy rules' name (tidy_lab_name: "HEPATITIS C ANTIBODY" ->
    "Hepatitis C antibody") under the same rule, and one more: it's dropped when it reads as any name, spelling or
    display in lab-aliases.json (_listed), so a tidied "Neutrophils (absolute)" never passes for the list's lab, and,
    never shown, it takes no other name away ("Eosinophils %" is "Eosinophils (%)" beside "Eosinophils %, Auto"). Every
    name of a clash keeps its own ("Blasts, Absolute" and "Blasts Absolute" both), whichever came first.
    reserved: the names of series charted beside the labs that aren't labs (a visit's Vitals, a watch's metrics:
    records._lab_names), which have no Sanguity name of their own but take one away as a series' name does: a lab
    "TEMPERATURE" (a blood gas's) beside a visit's "Temperature" stays "TEMPERATURE"."""
    series = list(dict.fromkeys(n for n in names if isinstance(n, str) and n.strip()))
    charted = set(series)
    every = list(dict.fromkeys([*series, *(n for n in rows if isinstance(n, str) and n.strip())]))
    taken = collections.Counter(_loose(n) for n in series)
    reserved = {n for n in reserved if isinstance(n, str) and n.strip()} - charted   # (one a lab's own name too: counted once)
    taken.update({_loose(n) for n in reserved})
    shown = {}
    for n in every:
        built = lab_display(n)
        if built is None and not _known(n):
            built = tidy_lab_name(n)   # (#1334)
            if _loose(built) in _listed():
                continue   # (#1334) it would say it's charted as the list's lab: never shown, so it takes no name away
        if built and _spaced(built) != _spaced(n):
            shown[n] = built
    alike = collections.Counter(_loose(s) for n, s in shown.items() if n in charted)   # the series' only: rows aren't tests
    out = {}
    for n, s in shown.items():
        k, own = _loose(s), n in charted
        if taken[k] - (own and k == _loose(n)) or alike[k] - own:
            continue   # it reads as another series' name, or as another's Sanguity name: each as in the records
        out[n] = s
    return out


# (#1335) the white space JavaScript's String.prototype.trim takes off (ECMAScript's WhiteSpace and LineTerminator:
# Unicode's Zs, tab, the line ends, U+FEFF), for the one test of a blank name both sides make (util-app.js ownText): str.strip
# alone also takes U+001C-U+001F and U+0085 off and leaves U+FEFF, so a name the page showed nothing for was a rename here
_JS_SPACE = ("\t\n\v\f\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
             "\u2028\u2029\u202f\u205f\u3000\ufeff")


def _name_text(v):
    """v when it's text that isn't blank as the page has it (util-app.js ownText: String.trim), else None."""
    return v if isinstance(v, str) and v.strip(_JS_SPACE) else None


def _nickname(nicknames, name):
    return _name_text(nicknames.get(name) if isinstance(nicknames, dict) else None)


def _loose(s):
    """A name for telling two apart as people read them: letter case and everything but letters and digits aside
    (util-app.js looseSame)."""
    return "".join(c for c in str(s).lower() if c.isalnum())


def display_name(name, nicknames=None, shown=None):
    """The name a lab series is shown by (#1332), as the page's util-app.js labNameShown gives it: the name the user gave it
    (nicknames: Settings → Names, labNicknames; a blank or non-text one is no name, and one equal to name means the
    name in the records), else Sanguity's name for it (shown: the records' "labNames", lab_names), unless that reads as
    a name the user gave another lab, else the name itself."""
    if (own := _nickname(nicknames, name)) is not None:
        return own
    s = _name_text(shown.get(name) if isinstance(shown, dict) else None)
    if s is not None:
        others = (v for k, v in nicknames.items() if k != name) if isinstance(nicknames, dict) else ()
        if not any(_name_text(v) is not None and _loose(v) == _loose(s) for v in others):
            return s
    return name


def renamed(name, nicknames=None, shown=None):
    """Whether the user gave the lab series named name a name of its own, other than the name in the records or
    Sanguity's name for it: one that reads as either, letter case and punctuation aside (_loose, as the page's
    labRenamed has it), is no rename, so the six default names ("Platelet Count": "Platelets") say nothing of the
    name in the records for a profile that never touched Names. Sanguity's name is shown's (the records' "labNames",
    which the page has too: lab_names' guard may have left it out there) or, with no records at hand (shown None),
    sanguity_name's."""
    own = _nickname(nicknames, name)
    if own is None or _loose(own) == _loose(name):
        return False
    built = _name_text(shown.get(name)) if isinstance(shown, dict) else sanguity_name(name) if shown is None else None
    return built is None or _loose(own) != _loose(built)


def sanguity_name(name):
    """(#1333) Sanguity's name for a lab series named name whatever else a profile charts (lab_names' guard aside), or
    None when it has none other than the name itself, spacing aside: whether renaming it to the name in the records
    (settings.rename) keeps that as a name of the user's ({name: name}), so it stays so whatever the profile charts
    later, rather than taking the entry away. (#1334) For a name the list doesn't know, the tidy rules' name, as
    lab_names has it (its guard aside: "Specimen Type:" has "Specimen Type")."""
    if not isinstance(name, str):
        return None
    built = lab_display(name)
    if built is None and name.strip() and not _known(name):
        built = tidy_lab_name(name)
    return built if built and _spaced(built) != _spaced(name) else None


# vital signs by LOINC code: (series name, unit), the one table every importer names a vital by (#1102: FHIR's
# "Diastolic blood pressure" and C-CDA's "Blood pressure, diastolic", both 8462-4, were two charts)
VITALS = {"8302-2": ("Height", "in"), "8306-3": ("Height", "in"), "8310-5": ("Temperature", "°F"),
          "8867-4": ("Heart rate (clinic)", "bpm"), "8480-6": ("Blood pressure, systolic", "mmHg"),
          "8462-4": ("Blood pressure, diastolic", "mmHg"), "59408-5": ("SpO2 (clinic)", "%"), "2708-6": ("SpO2 (clinic)", "%"),
          "9279-1": ("Respiratory rate (clinic)", "/min"), "39156-5": ("BMI", "kg/m²"),
          "9843-4": ("Head circumference", "cm"), "8287-5": ("Head circumference", "cm")}   # head circumference: #196


POUNDS = {"lb": 1.0, "lbs": 1.0, "[lb_av]": 1.0, "pound": 1.0, "pounds": 1.0, "kg": 2.20462, "kgs": 2.20462, "kilogram": 2.20462,
          "kilograms": 2.20462, "g": 0.00220462, "gm": 0.00220462, "gram": 0.00220462, "grams": 0.00220462, "oz": 0.0625,
          "[oz_av]": 0.0625, "ounce": 0.0625, "ounces": 0.0625}
_DEGREES = {**dict.fromkeys(("", "f", "fahrenheit"), "F"), **dict.fromkeys(("c", "cel", "celsius"), "C")}


# a medicine that an earlier visit's list has and the newest one hasn't (the MyChart importer's status, with the day of
# the last visit that listed it): not said to be stopped, nor counted as current (medications.py)
LAST_LISTED = "Last on a visit's list "


_LAST_LISTED = re.compile(re.escape(LAST_LISTED) + r"([0-9]{4}-[0-9]{2}-[0-9]{2})", re.I)


def last_listed(status):
    """The day a listing with that status was last on a visit's list (LAST_LISTED); None for any other status."""
    m = _LAST_LISTED.match(str(status or ""))
    return m[1] if m else None


def pounds(x, unit):
    """A body weight in pounds; None in a unit POUNDS doesn't know (none given among them): never taken for pounds."""
    f = POUNDS.get(str(unit or "").strip().lower().rstrip("."))
    return None if f is None or x is None else x * f


def fahrenheit(x, unit):
    """A temperature in °F, from °F (as it is; no unit given is °F) or °C, however written ("Cel", "[degF]", "deg C");
    None in another unit."""
    scale = _DEGREES.get(re.sub(r"^deg(?:rees?)?", "", re.sub(r"[^a-z]", "", str(unit or "").lower())))
    return None if scale is None or x is None else x if scale == "F" else round(x * 9 / 5 + 32, 1)


def units_not_known(readings):
    """The note for readings left out as their unit isn't known: {(what was measured, its unit, ...)}, each once."""
    n, kinds = len(readings), sorted({f"{r[0]} ({str(r[1]).strip()[:20] or 'no unit'})" for r in readings})
    return (f"{n} reading{'s' if n != 1 else ''} in a unit Sanguity doesn't know {'were' if n != 1 else 'was'} left out: "
            f"{', '.join(kinds[:10])}{f' and {len(kinds) - 10} more' if len(kinds) > 10 else ''}.")


def vital(loinc, x, unit):
    """A vital sign by its LOINC code: (series name, x in its unit, unit), x converted from the unit reported where
    that's another (a height in cm or m, a head circumference in inches, a temperature in °C); a temperature in a unit
    not known stays in its own, so on a chart of its own; None for a code VITALS doesn't know."""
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
        elif name == "Temperature":
            f = fahrenheit(x, unit)
            x, out = (x, str(unit).strip()) if f is None else (f, out)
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


def partly(written):
    """A date a file gives without its day ("2010", "201003" or "2010-03"), as "2010" or "2010-03"; None for any other."""
    m = re.fullmatch(r"(\d{4})(?:-?(0[1-9]|1[0-2]))?", written.strip(), re.ASCII) if isinstance(written, str) else None
    return m and "-".join(filter(None, m.groups()))


def dated(date, written):
    """{"dated": "2010"}, for the phone app: what's kept beside a problem's date whose file gives no day (written, its date as the file
    has it), so that no day is said that the file doesn't have. {} for any other, and on a server."""
    import sys
    config = sys.modules.get("server.config")   # (as LeftOut has it)
    part = partly(written) if config and config.PHONE and date else None
    return {"dated": part} if part else {}


def allergy(substance, reactions=(), severity="", criticality="", status="", date=None, src="", code=None, system=None, written=None):
    """An entry of `problems` for an allergy or intolerance, as the C-CDA and FHIR importers both write it: name
    "Allergy: <substance> (<reactions>)", type "Allergy", and the parts as recorded: substance, reactions (a list),
    severity of the reaction ("Mild", "Moderate", "Severe"), criticality (the risk the record gives: "High", "Low"),
    the substance's code and its system. written: its date as the file has it; one without a day is kept beside date by
    the phone app (dated)."""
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
    return {**p, **dated(date, written)}


# a status, in words, that says its record was ruled out or entered by mistake: whatever joins them ("entered_in_error", "EnteredInError"),
# and with more after them ("Refuted by test"); never "Not refuted", nor where what follows says otherwise ("Refuted, then confirmed")
WRONG_STATUS = re.compile(r"^\s*(?:refuted|entered[\s_-]*in[\s_-]*error)(?-i:(?![a-z]))"
                          r"(?!.*(?<![a-z])(?:confirmed|active|not|no[\s_-]*longer)(?![a-z]))", re.I | re.S)


def ruled_out(status):
    """"refuted" or "entered-in-error" where a status in words says so (WRONG_STATUS), else ""."""
    m = WRONG_STATUS.match(status)
    return "" if not m else "entered-in-error" if m[0].lstrip()[0] in "eE" else "refuted"


# ---- allergies that say none is known (#2140): the words and codes, for server/problems.py, which reads the records, and for
# the importers, which keep what an entry says beside them. Here as build.py's importers load nothing but the standard library and this

# SNOMED CT's codes for none known, each in words for a record whose own don't say it (the Overview's ovNoneKnown too)
NKA_CODES = {"716186003": "No known allergies", "409137002": "No known drug allergies", "429625007": "No known food allergies",
             "428607008": "No known environmental allergies"}

def _said_text(v):
    return " ".join(str(v or "").split())


# words that say only that none is known, of all kinds or of some, each part of them read alone: "NKDA (No known drug
# allergies)", "No known food or drug allergies", "No known allergies to medications". Anything more may name one
_KIND = r"(?:drug|medication|medicine|food|environmental|medicinal|medical|latex|seasonal|contrast|insect)s?"
_KINDS = rf"{_KIND}(?:(?:, {_KIND})*,? (?:or|and|&) {_KIND}|(?: ?/ ?{_KIND})+)?"   # (a comma only in a list that ends in "or": "drug, latex allergy" may be one)
_WHAT = r"(?:allerg(?:y|ies)|intolerances?|sensitivit(?:y|ies)|adverse reactions?)"
NONE_SAID = re.compile(rf"nk[df]?a(?:(?:, ?| ?/ ?| and )nk[df]?a)*|no(?: known| current| active| reported| recorded| documented){{0,3}}(?: {_KINDS})? {_WHAT}(?:(?: (?:or|and|&) | ?/ ?){_WHAT})?"
                        rf"(?: to (?:any )?{_KINDS})?(?: (?:on file|on record|known|reported|recorded|documented|at this time))?", re.I)
_NKA = re.compile(r"(?:no known|nka\b|nkda\b|no allerg)", re.I)   # how one starts, where NONE_SAID is of all its parts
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
_NO_NAME = re.compile(r"\W*(?:(?:none(?: known)?|allerg(?:y|ies)|not on file|unknown|n/?a)\W*)?", re.I)


def no_name(words):
    """Whether these words name nothing ("None", "Allergies", ""). Over 200 characters: no, unread, as a long one is slow."""
    return len(words) <= 200 and bool(_NO_NAME.fullmatch(words))


def spelled(words):
    """Words with N.K.D.A. and the like as NKDA."""
    return _LETTERS.sub(lambda m: f"nk{m[1] or ''}a", words)


def all_none(words, none):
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


def none_parts(words):
    """The parts of words that state that no allergy is known, [] where any of them says more, or none states that. A label's
    kind is its value's too: "Drug allergies: NKFA" isn't one."""
    if len(words) > 200:
        return []
    words = " ".join(words.split())
    if _NKA.match(words) and (out := all_none(words, NONE_SAID)):
        return out
    words, of = spelled(words), None
    if label := _LABEL.match(words):
        words, of = words[label.end():], kinds(label[0])
    out = all_none(words, _STATED)
    return [] if of and out and kinds(out[0]) != of and not _NONE_KNOWN.fullmatch(out[0]) else out


def kinds(words):
    """The kinds of allergy words name: food, drug, environment."""
    return [k for k, rx in (("food", r"food|nkfa"), ("drug", r"drug|medic|nkda"), ("environment", r"environment")) if re.search(rf"\b(?:{rx})", words, re.I)]


# (#2140) SNOMED CT's other codes for none known (its older one for any, latex, animals, insects): they name no allergy either
NONE_CODES = {*NKA_CODES, "160244002", "716184000", "1003774007", "716220001", "428197003"}
# the code systems, by name, address or OID, that name drugs, foods, substances or diagnoses; a portal's own ids are in none of them
_NAMING = re.compile(r"snomed|rxnorm|\b(?:ndc|atc|unii|fdb|cvx|air|sct)\b|whocc|fdasis|\bndf-?rt|\bmed-?rt|first ?data ?bank|medi-?span|multum|\bicd|"
                     r"(?<!\d)(?<!\.)2\.16\.840\.1\.113883\.(?:6\.|12\.292\b|4\.9\b|3\.26\.1\b)", re.I)
_SNOMED = re.compile(r"snomed|(?<!\d)(?<!\.)2\.16\.840\.1\.113883\.6\.96\b", re.I)


def names_something(code, system):
    """Whether a code beside a record's words names an allergy: one of a system of drugs, foods or substances that isn't SNOMED CT's for none known."""
    system = _said_text(system)
    return bool(_said_text(code) and _NAMING.search(system)) and not (_said_text(code) in NONE_CODES and _SNOMED.search(system))


# says nothing beside a record of none known (in a record's own words these are read as ever): also words that only name a kind
_SILENT = re.compile(r"\W*(?:not specified|no(?: known)? reactions?|nkma|no active allergies|(?:drug|medication|medicine|food|environmental)(?: allerg(?:y|ies))?|other)\W*", re.I)
_REPORTS = re.compile(r"^patient report(?:s|ed) ", re.I)


def says_more(words):
    """Whether words beside a record of none known (a note, a reaction) say anything but that, or nothing."""
    words = _REPORTS.sub("", _said_text(words))
    return not no_name(words) and not (len(words) <= 200 and _SILENT.fullmatch(words)) and not none_parts(words) \
        and not none_parts(words.replace("-", " - "))   # ("NKA-NO KNOWN ALLERGIES")


def allergy_name(p):
    """An allergy record's substance, else its name without "Allergy:"."""
    return _said_text(p.get("substance")) or re.sub(r"^Allergy:\s*", "", _said_text(p.get("name")))


def says_none_known(p):
    """Whether an allergy record's words or code say that none is known, whatever else it says."""
    return bool(none_parts(allergy_name(p))) or str(p.get("code") or "") in NKA_CODES


# the code systems a code with no words of its own is named by, never a bare OID
_KNOWN_SYSTEMS = {**{x: x for x in ("RxNorm", "SNOMED CT", "NDC", "ATC", "AIR")}, **dict.fromkeys(("ICD-10-CM", "http://hl7.org/fhir/sid/icd-10-cm",
                 "urn:oid:2.16.840.1.113883.6.90", "2.16.840.1.113883.6.90", "ICD-10", "http://hl7.org/fhir/sid/icd-10", "urn:oid:2.16.840.1.113883.6.3",
                 "2.16.840.1.113883.6.3"), "ICD-10"), "http://fdasis.nlm.nih.gov": "UNII", "urn:oid:2.16.840.1.113883.4.9": "UNII",
                 "2.16.840.1.113883.4.9": "UNII", "urn:oid:2.16.840.1.113883.3.26.1.5": "NDF-RT", "2.16.840.1.113883.3.26.1.5": "NDF-RT"}


def second_code(shown, code, system):
    """What a coding beside a record's words says: its display, whatever its system, else "Coded as RxNorm 7980" for a system known by name; ""
    for a none-known code (its display is that code's in other words) and for one with neither."""
    system, code = _said_text(system), _said_text(code)
    if code in NONE_CODES and (not system or _SNOMED.search(system)):
        return ""
    if _said_text(shown):
        return shown
    return f"Coded as {_KNOWN_SYSTEMS[system]} {code}" if system in _KNOWN_SYSTEMS and names_something(code, system) else ""


def with_note(p, said):
    """An allergy as an importer read it. Where its words or code say that none is known, the words its entry holds beside them (said, read only
    as far as needed) that say more (says_more) are its note, each once, at most 500 characters, so it's listed and says why. What's already
    its substance or a reaction isn't said again. Any other allergy, or one with nothing more, is as it was."""
    if not says_none_known(p):
        return p
    out, size = {}, 0
    had = {_said_text(x).casefold() for x in (p.get("substance"), *(p.get("reactions") or []))}
    for x in said:
        t = _said_text(x[:2000])[:500] if isinstance(x, str) else ""
        if (k := t.casefold()) not in out and k not in had and says_more(t):
            out[k], size = t, size + len(t) + 2
            if size > 500:
                break
    return {**p, "note": "; ".join(out.values())[:500]} if out else p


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
