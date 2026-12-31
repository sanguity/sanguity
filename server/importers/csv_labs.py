"""Generic CSV lab importer: the catch-all for lab results from any source no other importer reads.

A spreadsheet with one result per row and columns for date, test, value, unit and reference range (or low and
high limits), plus an optional flag, panel, time and lab column. Headers are matched by common spellings (one whose
note says critical, panic or alert isn't a low, high or range column); a
caller can pass `mapping` to `parse` for files whose headers differ (the column-mapping step of issue #27).
An upload of spreadsheets alone that no importer recognises is refused in their words (refusal, #1383): which of
the date, test and value columns each lacks, the columns it has, and what a lab spreadsheet needs (NEEDS).

Comma, semicolon and tab delimiters, a UTF-8 or UTF-16 byte order mark, quoted fields, decimal commas (where the file
shows it writes them: "1,250" in one that doesn't say, or in a comma-delimited one with "4,5" and no "0,500", is kept as
text; in one that shows decimal commas and no point, "1.250" is 1250 where the values, or the limits, show a comma
themselves, else kept as text), ISO and
common US/European dates and "<5" and ">200" style values are read, and ranges like "13.5 - 17.5", "13,5 - 17,5",
"<200", "=>60" or "< OR = 5" by common.range_text, the one parser of a range as text (#850). Rows that can't be read
are skipped with a warning. Lab names are kept as reported.

The result is the data.json shape that build.py writes: one hidden `labitem` event per test and time, one `lab`
event per day linking to them, and a `labs` series per test.

Every event and series carries a stable source `key`, so a re-import of the same or an extended file matches
instead of duplicating: "csv:h:" + 16 hex characters of a SHA-256 over date-time, test (trimmed, lower case),
value as reported and unit for a labitem; "csv:labday:<YYYY-MM-DD>" for a day; "loinc:<code>" or
"csv:<test lower case>|<unit>" for a series. File names, row numbers and column order are left out.

read_row (one row's result), date_order, timestamp, number, dedupe and build are public: hand entry (routes_manual.py) reads typed rows
with them, so a typed result gets the same keys, names, ranges and flags as the same row in a spreadsheet.
"""
import codecs
import collections
import csv
import difflib
import hashlib
import io
import re
import unicodedata
from datetime import datetime

from .common import column, file_name, is_file, opened, text_results, took
from .common import (BOTH_UNSETTLED, BOUNDS, COMMAS_UNSETTLED, NUMBER, POINTS_UNSETTLED, Check, NotRead, canonical_lab, comparator, flag_known, flag_word, kept_flag, lab_day_sub, lab_day_title,
                     loinc_of, number_text, range_edge, range_part, range_text, report_flag, series_name, specimen_said)

NAME = "csv"
LABEL = "Lab results spreadsheet (CSV)"
ASKS_DATES = True   # (#2032) parse takes dates and prefer and returns "dates", for the review to ask how they read
SOURCE = "CSV"   # source tag on lab points and lab-day events

EXTENSIONS = (".csv", ".tsv", ".txt")
MAX_BYTES = 50 * 1024 * 1024
HEAD_BYTES = 16384   # what's read of a file to recognise it, or to match its columns
HEADER_SCAN = 10   # a title or export note may sit above the header row: rows with anything in them, looked through for it

# field -> header spellings, compared after lower-casing and turning punctuation into spaces
FIELDS = {
    "date": ["date", "collected", "collection date", "collection date time", "collected date", "date collected",
             "specimen date", "sample date", "draw date", "date drawn", "test date", "observation date",
             "result date", "date of service", "service date", "date time", "datetime", "timestamp",
             "effective date", "reported", "date reported", "resulted"],
    "time": ["time", "collection time", "collected time", "time collected", "draw time"],
    "test": ["test", "test name", "tests", "analyte", "analyte name", "component", "component name", "name",
             "lab test", "lab name", "lab test name", "parameter", "item", "observation", "observation name",
             "result name", "measure", "marker", "biomarker", "description", "test description"],
    "value": ["value", "result", "result value", "results", "numeric value", "value numeric", "measurement",
              "reading", "observed value", "observation value", "your value", "your result", "level", "amount"],
    "unit": ["unit", "units", "uom", "unit of measure", "units of measure", "result unit", "result units",
             "measurement unit"],
    "range": ["range", "reference range", "ref range", "reference interval", "ref interval", "normal range",
              "reference", "standard range", "reference values", "reference value", "expected range",
              "normal", "normal values", "ref", "ref ranges", "reference ranges", "target range"],
    "low": ["low", "ref low", "reference low", "range low", "low range", "lower limit", "lower bound", "min",
            "minimum", "normal low", "low limit", "low normal", "lo", "ref range low", "reference range low",
            "lower reference limit", "lower ref"],
    "high": ["high", "ref high", "reference high", "range high", "high range", "upper limit", "upper bound", "max",
             "maximum", "normal high", "high limit", "high normal", "hi", "ref range high",
             "reference range high", "upper reference limit", "upper ref"],
    "flag": ["flag", "flags", "abnormal flag", "abnormal flags", "abnormal", "abn", "h l", "hl", "interpretation",
             "abnormal indicator", "result flag", "out of range", "indicator"],
    "panel": ["panel", "panel name", "order", "order name", "ordered test", "test group", "group", "category",
              "battery", "profile", "test panel"],
    "lab": ["lab", "laboratory", "performing lab", "performing laboratory", "lab name performing", "source",
            "provider", "facility", "performed at", "resulting lab"],
    "loinc": ["loinc", "loinc code", "loinc number", "loinc id", "loinc num"],
}
REQUIRED = ("date", "test", "value")
DESCRIBE = {"date": "the date", "test": "the test name", "value": "the result value"}
PARTS = {**DESCRIBE, "time": "the time", "unit": "the unit", "range": "the reference range", "low": "the low limit",
         "high": "the high limit", "flag": "the flag", "panel": "the panel", "lab": "the lab", "loinc": "the LOINC code"}

# a downloadable starting point for hand-made spreadsheets: GET /api/import/templates/lab-results.csv, offered when a
# spreadsheet is refused (#1383)
TEMPLATE = ("Date,Test,Value,Unit,Reference range,Flag,Panel\r\n"
            "2025-03-14,Hemoglobin,14.2,g/dL,13.5 - 17.5,,CBC\r\n"
            "2025-03-14,LDL Cholesterol,131,mg/dL,<100,H,Lipid panel\r\n")


def _norm(h):
    return " ".join(re.sub(r"[^0-9a-z]+", " ", (h or "").lower().replace("µ", "u")).split())


_LOOKUP = {s: f for f, spellings in FIELDS.items() for s in spellings}


# a header's notes, parenthesised or in brackets ("Value (numeric)", "Result [mg/dL]"); a header cell longer than
# MAX_HEADER names no field (the longest spelling is under 40), and isn't searched for them: the search is quadratic in a
# run of "(" (#1186)
_NOTES = re.compile(r"\([^)]*\)|\[[^\]]*\]")
MAX_HEADER = 200


def bare_header(header):
    """A header without its notes, _norm'ed ("" for one longer than MAX_HEADER); claims_csv and payments_csv's too."""
    h = header or ""
    return _norm(_NOTES.sub(" ", h)) if len(h) <= MAX_HEADER else ""


# the words in a header's note that make its limits something else than the reference range ("Low (critical)")
_NOT_THE_RANGE = {"critical", "crit", "panic", "alert"}


def _other_limits(field, header):
    """Whether a column that would be the low or high limit, or the range, has a note saying its limits are critical, panic
    or alert ones: it's none of them."""
    h = header or ""
    return field in ("low", "high", "range") and len(h) <= MAX_HEADER and \
        any(_NOT_THE_RANGE & set(_norm(note).split()) for note in _NOTES.findall(h))


def _field(header):
    """The field a header names, or None. Parenthesised notes ("Value (numeric)") are tried without; a note saying critical,
    panic or alert leaves a column of limits out (_other_limits)."""
    n = _norm(header)
    f = _LOOKUP.get(n) or _LOOKUP.get(bare_header(header))
    return None if _other_limits(f, header) else f


def _columns(header):
    """{field: column index} for a header row; the first column wins when two name the same field."""
    cols = {}
    for i, h in enumerate(header):
        f = _field(h)
        if f and f not in cols:
            cols[f] = i
    return cols


# ------------------------------------------------------------------ reading text
def _decode(raw, final=True):
    """Decode raw bytes as UTF-16 (when marked) or UTF-8, falling back to cp1252. With final=False (a cut detection
    read), an incomplete trailing UTF-8 or UTF-16 character is left out rather than failing or falling back."""
    enc = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        return codecs.getincrementaldecoder(enc)().decode(raw, final=final)
    except UnicodeDecodeError:
        if enc == "utf-16":
            raise
        return raw.decode("cp1252", errors="replace")


def _read_text(path, limit=None):
    with opened(path) as f:
        raw = f.read(limit if limit else MAX_BYTES + 1)
    if limit is None and len(raw) > MAX_BYTES:
        raise ValueError(f"{file_name(path)} is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    whole = limit is None or len(raw) < limit
    text = _decode(raw, final=whole)
    if not whole and "\n" in text:   # drop a line that the byte limit cut in half
        text = text.rsplit("\n", 1)[0]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _delimiter(line):
    """The delimiter of a header line: the one of tab, semicolon and comma seen most outside quotes."""
    counts, quoted = collections.Counter(), False
    for ch in line:
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch in "\t;,":
            counts[ch] += 1
    if not counts:
        return ","
    return max("\t;,", key=lambda c: (counts[c], c == "\t", c == ";"))


# (#1383) a header row: its line (0-based), the line after it (a quoted cell may hold line breaks), the delimiter, its
# cells, {field: column index} of those recognised, and whether it's only the file's first row, as no row above its
# results holds column names
Header = collections.namedtuple("Header", "line end delim cells cols unnamed")
_SEP_LINE = re.compile(r'\s*+"?sep=([;,\t|])"?[;,\t| ]*+$', re.I)   # Excel's own first line, "sep=;": the file's delimiter
MIN_COLS = 3   # the date, the test and the value: a row of column names nobody recognises has as many


def _sep_line(lines):
    """(its index, the delimiter) of a "sep=;" line, the file's first with anything in it; (None, None) without one."""
    for i, line in enumerate(lines):
        if line.strip():
            m = _SEP_LINE.match(line)
            return (i, m.group(1)) if m else (None, None)
    return None, None


def _record(lines, i, delim=None):
    """The row that starts at a line: (the line after it, its delimiter, its cells). A quoted cell may hold line breaks;
    a quote mark not closed within HEADER_SCAN lines is a stray one, and the row that line alone."""
    n, odd = 1, lines[i].count('"') % 2
    while odd and n < HEADER_SCAN and i + n < len(lines):
        odd ^= lines[i + n].count('"') % 2
        n += 1
    text = lines[i] if odd else "\n".join(lines[i:i + n])
    delim = delim or _delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    try:
        cells = next(reader, [])
    except csv.Error:   # (a cell longer than csv takes)
        return i + 1, delim, []
    return i + max(1, reader.line_num), delim, cells


def _date_at(cells):
    """The first column of a row that holds a date, or None. (A longer cell than any date is a note.)"""
    return next((k for k, c in enumerate(cells) if len(c) <= 80 and _date_parts(c)), None)


def _holds_data(cells):
    """Whether a cell of a row reads as a date or as a number alone, as a result's do and a column's name doesn't."""
    if _date_at(cells) is not None:
        return True
    hits = (_VALUE_RE.match(c.strip()) for c in cells if len(c) <= 80)
    return any(m and not m.group(3) for m in hits)


def _header(lines):
    """The Header of a spreadsheet's lines, or None when they hold nothing. The first row among HEADER_SCAN naming every
    REQUIRED column; else (#1383), of the rows above the first result, never a row that holds a date or a number (_holds_data:
    "low" or "Normal" in a result is a column's name too): the one naming most of them where one names two, else the first
    of at least MIN_COLS names that a row under it is as wide as, a title above it left out; else the file's first row,
    `unnamed` where every row that could be one holds data. What's above it is for the caller to say (_rows)."""
    at, sep = _sep_line(lines)
    i, rows = 0 if at is None else at + 1, []
    while i < len(lines) and len(rows) < HEADER_SCAN:
        if not lines[i].strip():
            i += 1
            continue
        end, d, cells = _record(lines, i, sep)
        if any(_shown(c) for c in cells):
            rows.append(Header(i, end, d, cells, _columns(cells), False))
            if all(f in rows[-1].cols for f in REQUIRED):
                return rows[-1]
        i = end
    if not rows:
        return None
    filled = [sum(bool(_shown(c)) for c in r.cells) for r in rows]
    # the results' rows: those with a date in the column where the last of them has one (a title's "Date of birth" aside)
    dated = [(n, _date_at(r.cells)) for n, r in enumerate(rows) if filled[n] >= MIN_COLS]
    dated = [(n, k) for n, k in dated if k is not None]
    first = next((n for n, k in dated if k == dated[-1][1]), len(rows))
    named = [n for n in range(first) if not _holds_data(rows[n].cells)]

    def required(n):
        return sum(f in rows[n].cols for f in REQUIRED)

    best = max(named, key=lambda n: (required(n), len(rows[n].cols)), default=None)
    if best is not None and required(best) >= 2:
        return rows[best]
    for least in (MIN_COLS, 2):   # (2: a column or more without a name)
        wide = [n for n in named if len(rows[n].cells) >= MIN_COLS and filled[n] >= least]
        for n in wide:
            if any(len(_record(lines, r.line, rows[n].delim)[2]) == len(rows[n].cells) for r in rows[n + 1:]):
                return rows[n]
        if wide:
            return rows[wide[0]]
    if best is not None:
        return rows[best]
    return rows[0]._replace(unnamed=True)


def lookup_headers(cells):
    """(#1383) A header row's cells as a matched layout keeps them: _shown, each at most MAX_HEADER characters."""
    return [_shown(c)[:MAX_HEADER] for c in cells]


def same_headers(kept, headers):
    """(#1383) Whether a remembered layout's header row is exactly this file's (lookup_headers of each): a sign left out by
    even_header may be all that tells two columns apart ("Result %", "Result #"). Not where a name was cut at MAX_HEADER,
    as what follows isn't known."""
    return list(kept) == list(headers) and all(len(h) < MAX_HEADER for h in headers)


def _candidates(files):
    return sorted((rel, p) for rel, p in files.items() if rel.lower().endswith(EXTENSIONS) and is_file(p))


# ------------------------------------------------------------------ detect
def reads(files):
    """(importers.unread) The spreadsheets parse() reads: those whose column names it knows."""
    return {rel for rel, path in _candidates(files) if (h := _header(head_lines(path))) and all(f in h.cols for f in REQUIRED)}


def head_lines(path):
    """The lines detect() looks at; none of a file that can't be read as text, which parse() leaves out."""
    try:
        return _head(path).split("\n")
    except (OSError, UnicodeError):
        return []


def detect(files):
    """How sure we are (0 to 1) that the upload is a lab-results spreadsheet, from header rows only.

    Capped below 1 so a source-specific importer that also recognises the file wins."""
    best = 0.0
    for _, path in _candidates(files):
        try:
            text = _read_text(path, limit=HEAD_BYTES)
        except OSError:
            continue
        h = _header(text.split("\n"))
        if not h:
            continue
        cols = h.cols
        if not all(f in cols for f in REQUIRED):
            score = 0.1 if sum(f in cols for f in REQUIRED) == 2 else 0.0   # close enough to offer the mapper
        else:
            score = 0.5 + 0.1 * ("unit" in cols) + 0.1 * ("range" in cols or "low" in cols or "high" in cols)
            score += 0.05 * ("flag" in cols)
        best = max(best, score)
    return round(best, 2)



def even_header(h):
    """A header evened out for comparing header rows across uploads: letters, marks and digits in any script
    (Unicode categories L, M and N; NFKC, case folded), each run of the rest (spaces, punctuation, symbols,
    underscores) one space."""
    kept = (c if unicodedata.category(c)[0] in "LMN" else " " for c in unicodedata.normalize("NFKC", h or "").casefold())
    return " ".join("".join(kept).split())


def sniff(files):
    """(#1383) Header cells, sample data rows and column guesses for an upload of unrecognised spreadsheets.

    Returns {rel: {"headers": [...], "lookup_headers": [...], "files": {rel: its header row's line, 0-based}, "sample":
    [[...]], "guess": {str(idx): {"field": f, "guessed": bool}}}}, one entry (its first file's) for the files with exactly
    the same header row, when every
    kept file is in EXTENSIONS and has a header row of at least SNIFF_MIN_COLS cells (at most SNIFF_MAX_COLS) and at
    least one data row; else None so refusal() still handles files that can't be a lab spreadsheet. parse is
    given lookup_headers and each file's line back (header_rows), and reads with that row alone. Headers are cut to
    SNIFF_HEADER_CHARS and sample cells to SNIFF_CELL_CHARS, with control and direction characters stripped (_shown)."""
    if not only_spreadsheets(files):
        return None
    cands = _candidates({r: p for r, p in files.items() if _kept(r)})
    if not cands:
        return None
    out, by_row = {}, {}
    for rel, path in cands:
        try:
            text = _head(path)
        except (OSError, UnicodeError):
            return None
        lines = text.split("\n")
        h = _header(lines)
        if not h:
            return None
        raw_cells, delim = h.cells, h.delim
        if h.unnamed or len(raw_cells) < SNIFF_MIN_COLS or len(raw_cells) > SNIFF_MAX_COLS:
            return None   # (unnamed: its first result would be taken for the column names, and lost)
        full = lookup_headers(raw_cells)
        headers = [name[:SNIFF_HEADER_CHARS] for name in full]
        body = "\n".join(lines[h.end:])
        sample = []
        try:
            for cells in csv.reader(io.StringIO(body), delimiter=delim):
                cleaned = [_shown(cells[j])[:SNIFF_CELL_CHARS] if j < len(cells) else "" for j in range(len(headers))]
                if not any(cleaned):
                    continue
                sample.append(cleaned)
                if len(sample) >= SNIFF_SAMPLE_ROWS:
                    break
        except csv.Error:
            return None
        if not sample:
            return None
        one = by_row.get(tuple(full))
        if one:   # matched once, with the first of them
            one["files"][rel] = h.line
            one["sample"] += sample[:SNIFF_SAMPLE_ROWS - len(one["sample"])]
            continue
        guess, used = {}, set()
        for j, cell in enumerate(raw_cells):
            f = _field(cell)
            if f and f not in used:
                guess[str(j)] = {"field": f, "guessed": False}
                used.add(f)
        for j, cell in enumerate(raw_cells):
            if str(j) in guess or len(cell) > MAX_HEADER:
                continue
            n = _norm(cell)
            if not n:
                continue
            hits = difflib.get_close_matches(n, _LOOKUP, n=3, cutoff=SNIFF_FUZZ)
            if not hits:
                b = bare_header(cell)
                if b:
                    hits = difflib.get_close_matches(b, _LOOKUP, n=3, cutoff=SNIFF_FUZZ)
            for match in hits:
                f = _LOOKUP[match]
                if f not in used and not _other_limits(f, cell):
                    guess[str(j)] = {"field": f, "guessed": True}
                    used.add(f)
                    break
        out[rel] = by_row[tuple(full)] = {"headers": headers, "lookup_headers": full, "files": {rel: h.line},
                                          "sample": sample, "guess": guess}
    return out or None


MAX_LAYOUTS = 10   # different header rows matched in one upload


def too_many(n):
    """(#1383) An upload with more different header rows than are matched at once (MAX_LAYOUTS), refused in these words."""
    return (f"These spreadsheets have {n} different rows of column names, and at most {MAX_LAYOUTS} can be matched at a time. "
            f"Upload fewer of them together: spreadsheets with the same column names are matched once.")


def header_rows(sniffed):
    """(#1383) parse's header_rows for every file of what sniff() returned (or of what was matched from it)."""
    return {rel: {"line": line, "headers": x["lookup_headers"]} for x in sniffed.values() for rel, line in x["files"].items()}


# ------------------------------------------------------------------ refused (#1383)
# An upload of spreadsheets alone that no importer recognises is refused as a lab spreadsheet, saying what it lacks,
# not as unknown (importers.read asks an importer's refusal when nothing matches). It reads what detect reads (the first
# 16 KB of each), in the child; what it names is bounded, as it's the job's message.
SNIFF_MIN_COLS, SNIFF_MAX_COLS = MIN_COLS, 500
SNIFF_HEADER_CHARS, SNIFF_CELL_CHARS, SNIFF_SAMPLE_ROWS = 80, 60, 5
SNIFF_FUZZ = 0.85
NEEDS = ("A lab spreadsheet needs a column for the date, the test name and the result value (headers such as “Date”, "
         "“Test” and “Value”), and can have the unit and the reference range too.")
SAID_FILES, SAID_COLUMNS, SAID_CHARS = 3, 12, 40   # at most: spreadsheets named, columns found in one, characters of a name
_LEFT_BESIDE = ("thumbs.db", "desktop.ini")   # (and a name starting with a dot) what a computer leaves beside files
SAID_PATH = 80   # at most, the characters of a file's name said: its last ones, after "…"
_DIRECTION = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"   # server/bidi.py's CONTROLS (#1747)


def _kept(rel):
    name = rel.rsplit("/", 1)[-1]
    return not name.startswith(".") and name.lower() not in _LEFT_BESIDE


def only_spreadsheets(files):
    """Whether an upload is spreadsheets alone (EXTENSIONS), what a computer leaves beside files aside (_kept)."""
    kept = [rel for rel in files if _kept(rel)]
    return bool(kept) and all(rel.lower().endswith(EXTENSIONS) for rel in kept)


def _shown(text):
    """(#1383) A file's or a column's name as the refusal says it: no controls, line separators or direction controls (a
    right-to-left override would turn the words after it round, #1747; ZWJ/ZWNJ kept, as ecard's), spaces collapsed."""
    text = text.replace("\n", " ").replace("\t", " ")   # (a column's name on two lines, #1383)
    return " ".join("".join(c for c in text if c not in _DIRECTION and unicodedata.category(c) not in ("Cc", "Zl", "Zp")).split())


def _file(rel):
    """A file's name as the refusal says it (_shown), at most SAID_PATH characters: its last ones, after "…"."""
    name = _shown(rel)
    return name if len(name) <= SAID_PATH else "…" + name[-SAID_PATH:]


def _head(path, limit=HEAD_BYTES):
    """(#1383) What detect reads of a file (16 KB), decoded as _read_text does."""
    return _read_text(path, limit=limit)


def _either(said):
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + " or " + said[-1]


def _named(cells, as_=str):
    """The columns found, for a person: each name trimmed, at most SAID_CHARS long ("…" where cut), empty ones left out,
    the first SAID_COLUMNS, then how many more. as_: how each is written."""
    names = [n for n in (_shown(c) for c in cells) if n]
    said = [n if len(n) <= SAID_CHARS else n[:SAID_CHARS - 1] + "…" for n in names[:SAID_COLUMNS]]
    more = len(names) - len(said)
    return ", ".join(map(as_, said)) + (f", and {more} more" if more else "")


def refusal(files):
    """(#1383, importers.read) Why an upload of spreadsheets alone that no importer recognises can't be read as lab
    results, in words a person reads; None when it isn't spreadsheets alone (only_spreadsheets). For each of the first
    SAID_FILES spreadsheets (by path), the columns it lacks (REQUIRED, as DESCRIBE says them) and those it has
    (_named), or that it has none; how many more there are; then NEEDS, once; None when it says of no file. Reads what
    detect reads (_head: the first 16 KB), of the spreadsheets it names only."""
    if not only_spreadsheets(files):
        return None
    cands = _candidates({r: p for r, p in files.items() if _kept(r)})
    said, more = [], 0
    for i, (rel, path) in enumerate(cands):
        if len(said) == SAID_FILES:   # the rest counted, not read: none matched either (a big upload, #1383)
            more = len(cands) - i
            break
        try:
            h = _header(_head(path).split("\n"))
        except (OSError, UnicodeError):   # unreadable, or a UTF-16 mark before what isn't UTF-16: no column names
            h = None
        lacks = [DESCRIBE[f] for f in REQUIRED if not h or f not in h.cols]
        if not lacks:   # (detect would have matched it: here only when detect failed on another file)
            continue
        if not h:
            said.append(f"{_file(rel)} has nothing Sanguity could read as column names.")
        elif h.unnamed:   # (#1383) never its first result said as "Columns found"
            said.append(f"{_file(rel)} has no row of column names above its results, so it can't be read as a lab "
                        f"spreadsheet.")
        else:
            said.append(f"{_file(rel)} has no column for {_either(lacks)}, so it can't be read as a lab spreadsheet. "
                        f"Columns found: {_named(h.cells, column)}.")
    if not said:   # (only when detect failed on a file this reads whole: today's words, not NEEDS alone)
        return None
    if more:
        said.append(f"{more} more spreadsheet{'s' if more != 1 else ''} can't be read either.")
    return " ".join(said + [NEEDS])


# ------------------------------------------------------------------ numbers, values and ranges
# a value's number ("1,234.5", "1.234,5", "4,5", "4.5", "1.2E-3": common.NUMBER, its bound common.BOUNDS) is read by
# common.number_text, the one reader of a number (#870), with the file's decimal_comma ("1,200" in a comma-delimited
# file is a thousands separator, "4,5" or "1,25" a decimal comma); a range by common.range_text, the one parser of a
# range as text, with it too (#850)
# (#1186) every pattern a cell meets runs in time linear in the cell: no two runs that can match the same spaces sit side
# by side (a run of spaces is taken whole, \s*+), and no lazy run before a test at the end ("(.*?)\s*$" tries each
# length against the rest of the cell); a 2 KB cell of spaces held the server for seconds, csv's 131,072-character one
# for days. tests/test_importer_redos.py times every pattern in the importers on such text.
_VALUE_RE = re.compile(rf"\s*+({BOUNDS})?\s*+({NUMBER})\s*+(.*)$")   # on the cell stripped: group 3 has no trailing space
_UNIT_RE = re.compile(r"(?=.*[A-Za-z%µμ])[A-Za-zµμ%/^*0-9.\s]+")
_TRAILING_FLAG = re.compile(r"(?<!\S)(HH|LL|H|L|(?i:high|low))\s*+\*?$")   # a flag after the value or unit, searched for


# (_is_unit) what's a unit written alone after its number, in lower case, "u" for a "µ"
_UNITS_ALONE = frozenset("""% g gm gms gram grams mg mcg ug ng pg fg kg lb lbs l dl ml ul mcl nl pl fl mol mmol umol nmol pmol fmol meq mosm iu ui miu
    mui uiu uui kiu u mu uu ku kua units unit sec secs seconds sek s min minutes h hr hrs hours mm cm in mmhg kpa bpm ph ratio index titer copies
    cells hpf lpf cfu feu eu au ru hu lu percent inch inches ai mom gpl mpl apl inr mg% g% gm% vol%""".split()) | {"mm hg", "cu mm", "s/co ratio", "index value", "arb units"}
_POWER = re.compile(r"(?:x ?)?10(?: ?[\^*(e] ?| )\d{1,2}\)?(?!\d)|x ?10\d{0,3}(?!\d)", re.ASCII)   # "x10^3", "10*6", "10 9", "x 10(3)", "x103", "x1000"
_COUNT = re.compile(r"1(?:\.73|0{0,3})(?!\d)|(?:12|24|48|72)(?!\d)", re.ASCII)   # what a unit counts per: "1.73 m2", "24 h", "100 WBC", "1h"
_UNIT_WORD = re.compile(r"[a-z%]{1,14}\.?(?:[\^*]?[23])?", re.ASCII)   # "mg", "tsd.", "mm3", "m^2"
_BEFORE_UNIT = {"log", "log10", "arb", "gpl", "mpl", "cu", "sq", "cells"}   # a word before a unit's own: "log10 copies", "sq m"
_AFTER_UNIT = {"cr", "crea", "creat", "creatinine", "krea", "kreatinin", "hb", "hgb", "hemoglobin", "haemoglobin", "a1c", "hba1c", "feu", "ddu", "prot",
               "protein", "bce", "h2o", "calc", "calculated"}   # and after it: "g creat", "ml feu"
_PERCENT_OF = _AFTER_UNIT | {"of", "total", "normal", "activity", "sat", "saturation", "ngsp", "dcct", "rbc", "wbc", "nrbc", "cells", "inhibition"}
_NO_UNIT = re.compile(r"o|i|or|to|and|see|note|no|not|repeat|repeated|pos|neg|positive|negative|trace|normal|abnormal|high|low|hi|lo")   # words, or a digit's look-alike
_ONE_FOR_ANOTHER = "loisbz"   # letters like a digit, where they touch the number: "1l" (11), "1O" (10), "1S" (15)


def _unit_part(p, first):
    """Whether one part of a unit, between its slashes, is one: a power of ten, a count (never in the first: "9 14 mg/dL" is
    a second value), and a word of letters, with the few that go before or after it."""
    m = _POWER.match(p) or not first and _COUNT.match(p)
    words = p[m.end():].split() if m else p.split()
    if not words:
        return bool(m) and (first or p == "1.73")
    if len(words) > 1 and words[0] in _BEFORE_UNIT:
        words = words[1:]
    return bool(_UNIT_WORD.fullmatch(words[0])) and not _NO_UNIT.fullmatch(words[0]) and all(w in _AFTER_UNIT for w in words[1:]) and len(words) < 4


def _is_unit(s, touching=False):
    """Whether text after a number is a unit and nothing else, by its shape: one written alone, or parts joined by "/"
    ("mg/dL", "x10^3/mcL", "mL/min/1.73 m2"); never "O.2 mmol/L", "or 90", or "x10^3", which is part of the number.
    touching: no space between them, so a letter like a digit starts one only in a unit known ("5IU/L", never "1Og/dL")."""
    s = " ".join(s.lower().replace("µ", "u").replace("μ", "u").replace("e.u.", "eu").split())
    if not s or len(s) > 40 or s in ("n/a", "h/l", "l/h"):
        return False
    start = re.match(r"[a-z]*", s)[0]
    if touching and s[0] in _ONE_FOR_ANOTHER and (start == "l" or start not in _UNITS_ALONE | {"osm", "log", "bil", "billion"}):
        return False
    if s in _UNITS_ALONE or s[0] == "%" and all(w in _PERCENT_OF for w in s[1:].split()):
        return True
    first, *rest = (p.strip() for p in s.split("/"))
    if not first:   # "/hpf", "/100 WBC"; never "/80 mmHg", a second value
        return len(rest) == 1 and _unit_part(rest[0], not re.match(r"100 ?[a-z]", rest[0]))
    return bool(rest) and _unit_part(first, True) and all(_unit_part(p, False) for p in rest)


# (_same_unit) spellings common.unit_norm leaves as they are, in what it's given
_RESPELL = [(re.compile(rx), to) for rx, to in (
    (r"µ|μ", "u"), (r"\be\.u\.", "eu"), (r"mcg", "ug"), (r"mcl", "ul"), (r"\b(?:thousands?|thous|tsd\.?)/", "k/"), (r"\b(?:millions?|mill|mio\.?)/", "m/"),
    (r"\b(?:billions?|bil|mrd\.?|gpt)/", "10^9/"), (r"\b(?:trillions?|tpt|t)/", "10^12/"), (r"\bunits?\b", "u"), (r"\buiu/ml|\buu/ml|\bmiu/l", "mu/l"),
    (r"(\d) ?(?:hours|hrs?)\b", r"\1h"), (r"(?<=/)(?:hours|hrs?)\b", "h"), (r"(/m?m?g) (?:creatinine|creat|crea|krea|cr)$", r"\1"),
    (r"^% ?(?:of )?(?:total )?(?:hgb|hb|hemoglobin|a1c|hba1c)$", "%"))]


def _same_unit(a, b, test):
    """Whether two units are one spelled two ways, for a test (mEq/L is mmol/L for sodium): units.py's rule that a value in
    one is the same number in the other."""
    from .. import units
    if len(a) > 60 or len(b) > 60:
        return False
    a, b = (" ".join(u.lower().split()) for u in (a, b))
    for rx, to in _RESPELL:
        a, b = rx.sub(to, a), rx.sub(to, b)
    return units.exact_factor(canonical_lab(test), a, b) == 1


_PRINTED_FLAG = re.compile(r"[(\[*]*[A-Za-z][A-Za-z -]*[)\]*]*")


def _flag_words(words):
    """The words where they're a flag common.report_flag knows ("H", "(A)", "Critical high"), else None. Plain letters only, as
    flag_word drops the others ("万/μL" isn't "L"). A yes or no is one only in a flag's own column, as HU and LU are, units here."""
    said = " ".join(words)
    w = flag_word(said)
    return said if _PRINTED_FLAG.fullmatch(said) and flag_known(w) and w not in ("y", "yes", "true", "no", "false", "hu", "lu") else None


def _after_number(rest, unit, touching, test=""):
    """(the unit, the flag) of what follows a value's number, "" for none: the row's own unit again or, where it has none, a
    unit (_is_unit), and a flag alone, after it or before it ("mg/dL H", "H mg/dL"). None where it isn't understood whole."""
    def is_unit(u):
        return _same_unit(u, unit, test) if unit else _is_unit(u, touching)
    words = rest.split()
    if len(rest) > 80 or len(words) > 8 or touching and words[0] == "l":   # ("1l": as likely 11)
        return None
    if is_unit(rest) and (unit or rest not in ("H", "L")):   # ("2 l" a volume, "2 L" low, unless L is the row's unit)
        return rest, ""
    for n in range(len(words), 0, -1):   # the longest flag: "Critical High"
        for flag, u in ((words[-n:], words[:-n]), (words[:n], words[n:])):
            if _flag_words(flag) and (not u or (flag != ["l"] or flag == words[-n:]) and is_unit(" ".join(u))):
                return " ".join(u), _flag_words(flag)
    return None


def _value(s, decimal_comma):
    """(number or None, comparator or "", trailing text, unread) for a reported value like "<5", "4,5" or "18.1 H";
    unread: it's printed as a number (with a unit, maybe) that can't be read, as "0,500" can't in a file whose commas
    group thousands (#859), so it's kept as text and said so."""
    m = _VALUE_RE.match((s or "").strip())
    if not m:
        return None, "", "", False
    x = number_text(m.group(2), decimal_comma)
    if x is None:
        return None, "", "", not m.group(3) or bool(_UNIT_RE.fullmatch(m.group(3)))
    return x, comparator(m.group(1)), m.group(3), False


_NUMBERS = re.compile(NUMBER)
_GROUPED = re.compile(r"[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,2}(?:\.\d{3})+", re.ASCII)   # "1,250", "1.250.000": in thousands, or it can be


def _decimal_mark(number):
    """The decimal mark a number as printed shows its file writes, "," or "."; None where it shows none ("140") or can't be
    told ("1,250", "2.345"; "1.2E-3", as a program writes it whatever the rest of the file does)."""
    s = re.sub(r"[-+'\u00a0\u202f]", "", number)
    if "e" in s.lower():
        return None
    marks = [c for c in s if c in ",."]
    if not marks:
        return None
    if len(set(marks)) == 2:   # "1,234.5", "1.234,5"
        return marks[-1]
    grouped = _GROUPED.fullmatch(s)
    if len(marks) > 1:   # "1,250,000": the other one is the decimal mark
        return ("." if marks[0] == "," else ",") if grouped else None
    return None if grouped else marks[0]


def _bare_range(printed):
    """A range without the brackets around all of it: "(0-4)", "[0-4]"."""
    return printed[1:-1].strip() if re.fullmatch(r"\([^()\[\]]*\)|\[[^()\[\]]*\]", printed) else printed


def _printed_numbers(cells, printed, unit="", test=""):
    """The numbers of a row as printed: each of its cells' (its value, its limits), with nothing but a unit or a flag after it
    (a comment that starts with a number isn't one), and its range's."""
    found = [m for m in map(_VALUE_RE.match, cells) if m]
    return [m.group(2) for m in found if not m.group(3) or _after_number(m.group(3), unit, False, test)] + _NUMBERS.findall(range_part(_bare_range(printed))[0])


_POINT_ALONE = re.compile(r"[<>≤≥=]*+\s*+-?\d++\.\d++")


def _marks_read(values, limits, delim):
    """(number_text's decimal_comma for a file's values, and for its ranges and low and high limits), by the numbers each
    shows ([_printed_numbers' arguments] a row). A decimal point anywhere: points are decimal ones. Decimal commas alone:
    "1.250" is in thousands only in the kind that shows a comma itself, else unread. A comma-delimited file whose values
    show no decimal comma, or hold a number alone that shows a decimal point ("4.2"), groups thousands with its commas
    (#859)."""
    numbers = [n for row in values for n in _printed_numbers(*row)]
    in_values = {_decimal_mark(n) for n in numbers} - {None}
    in_limits = {_decimal_mark(n) for row in limits for n in _printed_numbers(*row)} - {None}
    marks = in_values | in_limits
    if delim != ",":
        if marks != {","}:
            return (False, False) if marks == {"."} else (None, None)
        return tuple(True if "," in kind else POINTS_UNSETTLED for kind in (in_values, in_limits))
    bare = (row[0][0] for row in values)
    if "," not in in_values or any(_POINT_ALONE.fullmatch(v) and _decimal_mark(v.lstrip("<>≤≥= ")) == "." for v in bare):
        return False, False
    if "." in marks:
        return None, None
    # only a "0,500" shows the file writes three decimals after a comma: else "250,000" may be in thousands
    three = any(re.fullmatch(r"[-+]?0,\d{3}", n) for n in numbers)
    values_read = True if three else COMMAS_UNSETTLED
    return values_read, values_read if "," in in_limits else POINTS_UNSETTLED if three else BOTH_UNSETTLED


def _fmt(x):
    return "" if x is None else str(x)


# ------------------------------------------------------------------ dates
_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_ISO = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T ]++(.*))?$", re.ASCII)
_COMPACT = re.compile(r"(\d{4})(\d{2})(\d{2})(?:[T ]?(\d{2})(\d{2})(\d{2})?)?$", re.ASCII)
_NUMERIC = re.compile(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{2}|\d{4})(?:[T ,]++(.*))?$", re.ASCII)
_TEXT_DMY = re.compile(r"(\d{1,2})[- ]([A-Za-z]{3,9})\.?[- ,]+(\d{2}|\d{4})(?:[T ,]++(.*))?$", re.ASCII)
_TEXT_MDY = re.compile(r"([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})(?:[T ,]++(.*))?$", re.ASCII)
_TIME = re.compile(r"(\d{1,2})[:.h](\d{2})(?:[:.](\d{2}))?(?:[.,]\d+)?\s*+([AaPp]\.?[Mm]\.?)?\s*+(Z|[+-]\d{2}:?\d{2})?\s*+$", re.ASCII)


def _year(y):
    y = int(y)
    return y if y >= 100 else (2000 + y if y < 70 else 1900 + y)


def _time(s):
    """(h, m, s, offset) from "08:30", "8:30 PM", "08:30:15+01:00"; None when unreadable, () when empty."""
    s = (s or "").strip()
    if not s:
        return ()
    m = _TIME.match(s)
    if not m:
        return None
    h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    ap = (m.group(4) or "").lower().replace(".", "")
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "pm" else 0)
    if h > 23 or mi > 59 or sec > 59:
        return None
    off = m.group(5) or ""
    if off and off != "Z" and ":" not in off:
        off = off[:3] + ":" + off[3:]
    return h, mi, sec, ("+00:00" if off == "Z" else off)


def _date_parts(s):
    """("ymd", (y, m, d), time) for unambiguous forms; ("dm?", (a, b, y, sep), time) for 03/04/2025; None."""
    s = (s or "").strip()
    m = _ISO.match(s)
    if m:
        return "ymd", (int(m.group(1)), int(m.group(2)), int(m.group(3))), m.group(4)
    m = _COMPACT.match(s)
    if m:
        t = f"{m.group(4)}:{m.group(5)}:{m.group(6) or '00'}" if m.group(4) else None
        return "ymd", (int(m.group(1)), int(m.group(2)), int(m.group(3))), t
    m = _NUMERIC.match(s)
    if m:
        return "dm?", (int(m.group(1)), int(m.group(3)), _year(m.group(4)), m.group(2)), m.group(5)
    m = _TEXT_DMY.match(s)
    if m and m.group(2)[:3].lower() in _MONTHS:
        return "ymd", (_year(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1))), m.group(4)
    m = _TEXT_MDY.match(s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        return "ymd", (int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2))), m.group(4)
    return None


def _date_order(values):
    """How to read numeric dates like 03/04/2025 in one file: (day_first by separator, ambiguous?).

    A first part over 12 means day first, a second part over 12 means month first. Dots and dashes are
    European (day first) unless the file shows otherwise; slashes with nothing to tell are read as US."""
    seen = collections.defaultdict(lambda: [False, False])   # sep -> [day first seen, month first seen]
    ambiguous = set()
    for v in values:
        p = _date_parts(v)
        if not p or p[0] != "dm?":
            continue
        a, b, _, sep = p[1]
        if a > 12 >= b:
            seen[sep][0] = True
        elif b > 12 >= a:
            seen[sep][1] = True
        elif a != b:
            ambiguous.add(sep)
    order = {}
    for sep in set(seen) | ambiguous:
        dayf, monf = seen[sep]
        if dayf and monf:
            order[sep] = None   # mixed in one file: can't tell
        elif dayf or monf:
            order[sep] = dayf
        else:
            order[sep] = sep != "/"
    guessed = {sep for sep in ambiguous if not any(seen[sep])}
    return order, guessed


MONTH_FIRST, DAY_FIRST = "month first", "day first"   # the two answers to how a file's dates read
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")


def date_items(a, b, y, n):
    """The two readings of a date like a/b/y, each with how many rows its answer reads: month first listed first."""
    return [{"name": MONTH_FIRST, "n": n, "label": f"{b} {MONTHS[a - 1]} {y}, month first"},
            {"name": DAY_FIRST, "n": n, "label": f"{a} {MONTHS[b - 1]} {y}, day first"}]


def read_dates(rows, answers=None, prefer=None):
    """(#2032) How one spreadsheet's numeric dates read, rows each a tuple of its row's date texts: (order for
    _timestamp, the separators whose reading is a guess nobody has chosen, the questions for the review or None).

    Asked only where _date_order guessed, each such separator on its own. answers: what was chosen by hand for this
    file, {separator: "month first" or "day first"}. Without one, dotted dates stay day first, and prefer (the
    uploader's date format, as one of those words) reads the others; with neither, _date_order's reading stands. The
    questions: {separator: {"sample" (the file's first such date with it, as written), "items" (both readings' words),
    "n" (rows with such a date), "as" (how they were read), "chosen"}}."""
    order, guessed = _date_order(v for r in rows for v in r)
    unanswered, asked = [], {}
    for sep in sorted(guessed):
        answer = (answers or {}).get(sep)
        chosen = answer in (MONTH_FIRST, DAY_FIRST)
        if chosen:
            order[sep] = answer == DAY_FIRST
        else:
            unanswered.append(sep)
            if sep != "." and prefer in (MONTH_FIRST, DAY_FIRST):
                order[sep] = prefer == DAY_FIRST
        first, n = None, 0
        for r in rows:
            such = [v for v in r if guessed_date(v, (sep,)) and min(_date_parts(v)[1][:2])]   # "0/5/2026" reads no way
            n += bool(such)
            first = first or (such[0].strip() if such else None)
        if first:
            a, b, y, _ = _date_parts(first)[1]
            asked[sep] = {"sample": first[:_NUMERIC.match(first).end(4)],
                          "items": [i["label"] for i in date_items(a, b, y, n)], "n": n,
                          "as": DAY_FIRST if order[sep] else MONTH_FIRST, "chosen": chosen}
    return order, unanswered, asked or None


def either_way(rel, sep, day_first):
    """The review's note where a file's dates were read without anything settling how."""
    how = "day/month" if day_first else "month/day"
    return (f"{rel}: dates like 03{sep}04{sep}2025 could be read either way and nothing in the file "
            f"settles it, so they were read as {how}. Check the dates if that's wrong.")


def _timestamp(date_s, time_s, order):
    """ISO timestamp like build.py's iso(): date-only values get T12:00:00. None when unreadable."""
    p = _date_parts(date_s)
    if not p:
        return None
    kind, parts, t_inline = p
    if kind == "ymd":
        y, mo, d = parts
    else:
        a, b, y, sep = parts
        day_first = order.get(sep)
        if day_first is None and a != b and a <= 12 and b <= 12:
            return None
        if a > 12:
            day_first = True
        elif b > 12:
            day_first = False
        d, mo = (a, b) if day_first else (b, a)
    try:
        datetime(y, mo, d)
    except ValueError:
        return None
    tm = _time(time_s) if (time_s or "").strip() else _time(t_inline)
    if tm is None:
        return None
    if not tm:
        return f"{y:04d}-{mo:02d}-{d:02d}T12:00:00"
    h, mi, sec, off = tm
    return f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{sec:02d}{off}"


# ------------------------------------------------------------------ parse
class _Warnings:
    """Collects warnings, folding repeats of one kind into a count so a big file doesn't drown the list."""
    SHOW = 5

    # a row kept with a part of it that couldn't be read (#859: "0,500" where the file's commas group thousands), said
    # as Type them in's notes say it
    KEPT = {"value": lambda n: f"{n} value{'s' if n != 1 else ''} couldn't be read as a number, so "
                               f"{'they were' if n != 1 else 'it was'} kept as text, not charted",
            "range": lambda n: f"{n} range{'s' if n != 1 else ''} couldn't be read, so {'they aren' if n != 1 else 'it isn'}'t "
                               f"used for the flag",
            # limits from the low and high columns that leave the low above the high, where the printed range reads
            "order": lambda n: f"In {n} row{'s' if n != 1 else ''} the low and high limits contradict each other, so the "
                               f"printed range was used for the flag",
            # a value that isn't a number at all ("Negative", or a typo such as "abc"), as Type them in's note says it
            # (routes_manual.read, #1356: the review counted "abc" as a result and said nothing)
            "text": lambda n: f"{n} value{'s' if n != 1 else ''} {'aren' if n != 1 else 'isn'}'t a number, so "
                              f"{'they were' if n != 1 else 'it was'} kept as a text result, not charted",
            # (#1383) a whole number, digits in the cell after it that a comma without quote marks may have cut off
            "comma": lambda n: f"{n} value{'s' if n != 1 else ''} may go on after the comma, but {'were' if n != 1 else 'was'} "
                               f"read as {'whole numbers' if n != 1 else 'a whole number'}: check {'them' if n != 1 else 'it'}"}

    def __init__(self):
        self.plain, self.kinds, self.unread = [], collections.OrderedDict(), collections.OrderedDict()

    def add(self, text):
        self.plain.append(text)

    def row(self, kind, where):
        self.kinds.setdefault(kind, []).append(where)

    def kept(self, part, where):
        self.unread.setdefault(part, []).append(where)

    def _shown(self, where):
        return ", ".join(where[:self.SHOW]) + (f" and {len(where) - self.SHOW} more" if len(where) > self.SHOW else "")

    def list(self):
        out = list(self.plain)
        for kind, where in self.kinds.items():
            out.append(f"Skipped {len(where)} row{'s' if len(where) != 1 else ''} {kind}: {self._shown(where)}.")
        out += [f"{self.KEPT[part](len(where))}: {self._shown(where)}." for part, where in self.unread.items()]
        return out


def _resolve_mapping(header, mapping):
    """{field: index} from a caller's {field: header text or index}."""
    cols = {}
    for f, h in mapping.items():
        if f not in FIELDS or h in (None, ""):
            continue
        if isinstance(h, int):
            if not 0 <= h < len(header):
                raise ValueError(f"Column {h + 1} for {DESCRIBE.get(f, f)} isn't in the file.")
            cols[f] = h
            continue
        hits = [i for i, c in enumerate(header) if c.strip() == str(h).strip()] or \
               [i for i, c in enumerate(header) if _norm(c) == _norm(str(h))]
        if not hits:
            raise ValueError(f"There's no column called {h!r} in the file.")
        cols[f] = hits[0]
    return cols


def _missing_message(rel, h, cols):
    missing = [f for f in REQUIRED if f not in cols]
    names = " and ".join(DESCRIBE[f] for f in missing)
    examples = "; ".join(f"{DESCRIBE[f]}: " + ", ".join(repr(s.title()) for s in FIELDS[f][:3]) for f in missing)
    found = ", ".join(column(c.strip()) for c in h.cells if c.strip()) or "nothing"
    alone = ", or upload it on its own to choose its columns by hand" if len(h.cells) >= MIN_COLS and not h.unnamed else ""
    return (f"{rel} has no column for {names}. Name the column{'s' if len(missing) > 1 else ''} with a header "
            f"such as {examples}{alone}. Columns found: {found}.")


_END = "\x1eend of the file\x1e"   # a row put after the last: read inside another, a quote mark was never closed


def _rows(rel, path, mapping, exact=False, header_row=None):
    """(cells of each data row with its line number, columns, the Header, lines above it to say, lines read
    inside a quote mark left open) for one file, lines as 1-based numbers. header_row (#1383): {"line", "headers"}, the
    row sniff() found and its lookup_headers: read with that row, and no other; ValueError when the file's isn't it."""
    text = _read_text(path)
    lines = text.split("\n")
    if header_row is not None:
        at, sep = header_row["line"], _sep_line(lines)[1]
        end, delim, cells = _record(lines, at, sep) if at < len(lines) else (at, ",", [])
        if lookup_headers(cells) != header_row["headers"]:
            raise ValueError(f"{rel}'s column names aren't the ones its columns were matched to.")
        h = Header(at, end, delim, cells, _columns(cells), False)
    else:
        h = _header(lines)
    if not h:
        raise ValueError(f"{rel} is empty.")
    cols, delim = h.cols, h.delim
    if mapping:
        mapped = _resolve_mapping(h.cells, mapping)
        cols = mapped if exact else {**cols, **mapped}
    if any(f not in cols for f in REQUIRED):
        raise ValueError(_missing_message(rel, h, cols))
    sep_at = _sep_line(lines)[0]
    # above the header row: every line of a file matched by hand, whose row may be the wrong one; under names known for
    # sure, only one that could be a result, not a title
    above = [i + 1 for i in range(h.line) if i != sep_at and lines[i].strip(" \t;,|") and
             (header_row is not None or sum(bool(c.strip()) for c in _record(lines, i, h.delim)[2]) >= MIN_COLS)]
    out, inside, start = [], [], h.end
    reader = csv.reader(io.StringIO("\n".join(lines[h.end:] + [_END])), delimiter=delim)
    try:
        for cells in reader:
            end = h.end + reader.line_num   # the line after this row
            is_open = end > len(lines) and cells != [_END]
            if end > len(lines) and not is_open:
                break
            if is_open:   # up to the end of the file
                cells[-1] = cells[-1].removesuffix(_END).rstrip("\n")
                inside += [i + 1 for i in range(start + 1, len(lines)) if lines[i].strip()]
            elif end - start > 1:   # line breaks in a cell are a note's, unless what's in them are results
                inside += [i + 1 for i in range(start + 1, end) if _looks_like_a_result(lines[i], delim, cols)]
            out.append((min(end, len(lines)), cells))
            start = end
    except csv.Error as e:
        raise ValueError(f"{rel} couldn't be read as a spreadsheet near line {h.end + reader.line_num}: {e}.") from None
    return out, cols, h, above, inside


def _looks_like_a_result(line, delim, cols):
    """(#1383) Whether a line read inside another row's cell is a result of its own: a date, a test and a value."""
    try:
        cells = next(csv.reader([line], delimiter=delim), [])
    except csv.Error:
        return False
    get = [cells[cols[f]].strip() if cols[f] < len(cells) else "" for f in REQUIRED]
    return bool(all(get) and _date_parts(get[0]))


def _names_again(cells, header, cols):
    """(#1383) Whether a row names the columns again: True where each column read has its own name there, or none (a file put
    together from several, or one printed in pages), "moved" where one has another (a second table, its columns in another
    order), else False. A row with a date where the date is read is a result."""
    at = [cells[k] if k < len(cells) else "" for k in (cols[f] for f in REQUIRED)]
    if _date_parts(at[0]):
        return False
    row = {even_header(c) for c in cells if len(c) <= MAX_HEADER} - {""}
    names = [n for n in (even_header(header[cols[f]]) for f in REQUIRED) if n]
    known = _columns(cells)
    if not (len(names) >= 2 and row.issuperset(names)) and not all(f in known for f in REQUIRED):
        return False
    for f, k in cols.items():
        name = even_header(cells[k]) if k < len(cells) else ""
        if name and name != even_header(header[k]) and _field(cells[k]) != f:
            return "moved"
    return True


# a whole number, its thousands apart by a no-break space or an apostrophe too ("1 234"); \s: every space str.strip() takes
_WHOLE = re.compile(rf"\s*+(?:{BOUNDS})?\s*+[-+]?(?:[0-9]{{1,3}}(?:['\u00a0\u202f][0-9]{{3}})++|[0-9]++)\s*+")
# what's left of "4,1", "18,1 H", "4,1 mmol/L", "1,250" or "1,234.5" past its comma (never "2 h after a meal")
_DIGITS_LEFT = r"(?:\d{3}\.\d++|\d{1,4})"
_FLAG_LEFT = r"(?:HH|LL|H|L|(?i:high|low))"
_FLAG_AFTER = rf"(?:\s*+(?:{_FLAG_LEFT}|\(\s*+{_FLAG_LEFT}\s*+\)|\[\s*+{_FLAG_LEFT}\s*+\]))?\s*+\*?"   # "H", "(H)", "[H] *"
_AFTER_COMMA = re.compile(rf"{_DIGITS_LEFT}(?:\s*+%|\s*+[A-Za-zµμ][A-Za-z0-9µμ^.]*+/[A-Za-z0-9µμ^.]++)?{_FLAG_AFTER}", re.ASCII)
# the same with a unit without "/" ("1 g H"), which only _Commas._after takes, and only where it's known (_UNITS_ALONE)
_AFTER_UNIT_ALONE = re.compile(rf"{_DIGITS_LEFT}\s*+((?:[A-Za-zµμ%]++)(?: (?i:hg|mm|ratio|value|units))??){_FLAG_AFTER}")
_UNIT_ALONE = re.compile(r"%|[A-Za-zµμ][A-Za-z0-9µμ^.]*+/[A-Za-z0-9µμ^.]++", re.ASCII)
# "95,0 h" in a file of glucose after a load is 95 at 0 hours: these don't show a split value
_TIMES_AFTER = {"h", "hr", "hrs", "hours", "min", "minutes"}
# (lower case) a cell that says there's nothing, which doesn't show a row moved
_NOTHING = {"-", "--", "---", "–", "—", "n/a", "n.a.", "na", "none", "no", "nil", "null", ".", "?", "*"}


def _plain(cell):
    """A cell with its spaces, a no-break one too, as one ordinary space each, and none at its ends."""
    return " ".join(cell.split())


# (_unread_said) columns that say whether a result stands or whose it is, which nothing here reads
_STATUS = {"status", "result status", "order status", "test status", "report status", "lab status", "observation status", "specimen status"}
_PATIENT = {"patient", "patient name", "patient full name", "patient first name", "patient last name", "first name", "last name", "surname", "given name",
            "family name", "full name", "patient id", "patient number", "patient mrn", "mrn", "medical record number", "dob", "date of birth", "birth date",
            "birthdate", "patient dob", "patient date of birth", "patient birth date", "member name", "member id", "subject", "subject id"}
_NOT_A_RESULT = re.compile(r"(?<!not )\b(?:cancell?ed|withdrawn|entered[ -]in[ -]error)\b", re.I)


def _unread_columns(header, cols, chosen, read):
    """[(column, its name as compared)] of the columns that hold a result's status or whose it is (_STATUS, _PATIENT), with
    anything in them on the rows read (read, as _unread_said's), which aren't read."""
    patient = _PATIENT | ({"name"} if "test" in chosen else set())
    found = [(k, n) for k, h in enumerate(header) if k not in cols.values() for n in (_norm(h), bare_header(h)) if n in _STATUS or n in patient]
    return [(k, n) for k, n in dict(found).items() if any(k < len(c) and c[k].strip() for _, c in read)]


def _others_said(rel, header, cols, chosen, read, name, said):
    """One line naming the other columns with anything in them on the rows read that nothing read (said: those named in a
    line of their own already; one without a name by its number), or None, in words that open the review's notes
    (import-jobs.js SAYS_LEFT_OUT). Not of a file whose columns were matched by hand, nor one that could be a part whose
    column was chosen: they were left out there."""
    if chosen >= set(FIELDS):
        return None
    ks = [k for k in range(len(header)) if k not in cols.values() and k not in said
          and _field(header[k]) not in chosen and any(k < len(c) and c[k].strip() for _, c in read)]
    if not ks:
        return None
    more, many = len(ks) - SAID_COLUMNS, len(ks) > 1
    names = ", ".join(name(k) if _shown(header[k]) else f"{'one ' if many else ''}with no name (column {k + 1})" for k in ks[:SAID_COLUMNS])
    return f"{rel}: the column{'s' if many else ''} {names}{f', and {more} more,' if more > 0 else ''} {'weren' if many else 'wasn'}'t read."


def _unread_said(rel, header, cols, chosen, read, name):
    """What the review says of the columns that hold a result's status or a patient's name, id or birth date (_STATUS, _PATIENT), which
    aren't read, or None: how many of the rows read as results one marks as cancelled, and whether a patient's column has more
    than one value (two people, or one person's two numbers), never which. read: [(line, cells)] of those rows; name: a column as it's said. "Name" is one only where the
    test's column was chosen by hand, as it may be the test's."""
    found = _unread_columns(header, cols, chosen, read)
    if not found:
        return None
    ks = [k for k, _ in found][:SAID_COLUMNS]
    out = f"{rel}: the column{'s' if len(ks) > 1 else ''} {', '.join(map(name, ks))} {'weren' if len(ks) > 1 else 'wasn'}'t read."
    marked = [line for line, c in read if any(n in _STATUS and k < len(c) and _NOT_A_RESULT.search(c[k][:200]) for k, n in found)]
    if marked:
        n, more = len(marked), len(marked) - _Warnings.SHOW
        out += (f" {n} row{'s are' if n > 1 else ' is'} marked cancelled, withdrawn or entered in error there, and "
                f"{'were read as results' if n > 1 else 'was read as a result'} all the same (line{'s' if n > 1 else ''} "
                f"{', '.join(map(str, marked[:_Warnings.SHOW]))}{f' and {more} more' if more > 0 else ''}).")
    for k, n in found:
        if n not in _STATUS and len({" ".join(sorted(even_header(c[k][:200]).split())) for _, c in read if k < len(c) and c[k].strip()}) > 1:
            return out + (f" {name(k) if len(ks) > 1 else 'It'} has more than one value, so check that all of these results are one person's.")
    return out


def _left_columns(header, cols, chosen, rows):
    """[(field, its column read, [the others])] where more than one column's name is a field's (_columns takes the first): those
    with anything in them, but for the fields whose column was chosen by hand."""
    others = collections.defaultdict(list)
    for k, name in enumerate(header):
        f = _field(name)
        if f in cols and f not in chosen and k != cols[f] and k not in cols.values() and any(k < len(c) and c[k].strip() for c in rows):
            others[f].append(k)
    return [(f, cols[f], ks) for f, ks in others.items()]


class _Commas:
    """(#1383) A comma-delimited file's values written with a comma and no quote marks around them, which split them in two
    ("4,1" as 4 and 1), told by what the rest of its rows hold."""

    def __init__(self, rows, header, cols):
        self.cols, self.width, self.next = cols, len(header), cols["value"] + 1
        self.named = next((f for f, k in cols.items() if k == self.next), None)   # the field read from the cell after the value
        rows = [c for c in rows if any(x.strip() for x in c)]
        # a comma ending every row is none of its values'
        self.ends = bool(rows) and all(len(c) > self.width and not c[-1].strip() for c in rows)
        self.sure = any(not self._halves(c) for c in rows)   # (not where each may be a value split in two, its last cell blank)
        rows = [self._cells(c) for c in rows]
        value = [c[self.next - 1] for c in rows if len(c) >= self.next]
        self.points = any(re.fullmatch(r"\s*+[<>≤≥=]*+\s*+-?\d++\.\d++\s*+", v) for v in value)   # it writes 4.1, never 4,1
        self.unnamed, self.digits, self.words = 0, False, set()
        # the column after the value has numbers of its own, on a row whose value isn't split
        self.numbers = self.named not in ("low", "high") and any(
            self.next < len(c) and not self._halves(c) and _NUMBERS.fullmatch(c[self.next].strip()) for c in rows)
        for c in rows:
            after = _plain(c[self.next]) if self.next < len(c) else ""
            if len(c) <= self.width:   # the column after the value holds digits of its own, as a sample's number
                self.digits = self.digits or bool(_AFTER_COMMA.fullmatch(after))
            elif not self._halves(c):   # cells past the last name that no comma made: a column without one
                self.unnamed = max([self.unnamed] + [k + 1 for k in range(self.width, len(c)) if c[k].strip()])
            if after and not _AFTER_COMMA.fullmatch(after):   # what the column after the value holds ("mmol/L")
                self.words.add(after)

    def _cells(self, cells):
        return cells[:-1] if self.ends else cells

    def _halves(self, cells):
        return self.next < len(cells) and bool(_WHOLE.fullmatch(cells[self.next - 1])) and self._after(_plain(cells[self.next]))

    def _after(self, text):
        """Whether text can be what's left of a value past its comma. A known unit without "/" counts only where the value
        is the last column named ("4,1 g" in a file of only the date, test and value)."""
        if _AFTER_COMMA.fullmatch(text):
            return True
        m = self.next >= self.width and _AFTER_UNIT_ALONE.fullmatch(text)
        return bool(m) and m[1].lower().replace("µ", "u").replace("μ", "u") in _UNITS_ALONE - _TIMES_AFTER

    def _fits(self, cells, back=1):
        """Whether the cells after the value, moved back by one as after a split value (or 0), can be what their columns hold."""
        for f, k in self.cols.items():
            s = cells[k + back].strip() if k + back < len(cells) else ""
            if k > self.next - 1 and s and (f in ("low", "high") and number_text(s) is None or f == "date" and not _date_parts(s)
                                            or f == "unit" and not re.search(r"[A-Za-z%µμ]", s)):
                return False
        return True

    def read(self, cells):
        """"split": the row's value is the first half of one; "maybe": it can be, or the digits after it are a column's own;
        None: neither."""
        cells = self._cells(cells)
        if not self._halves(cells):
            return None
        after, longer = cells[self.next].strip(), len(cells) > self.width
        then = _plain(cells[self.next + 1]) if self.next + 1 < len(cells) else ""
        nothing = then.lower() in _NOTHING   # "-" or "n/a" shows a row moved only where it's longer than its columns, too
        moved = then in self.words and (longer or not nothing)
        if self.named == "unit":   # no unit is a number, but "1", a ratio's
            if after != "1" or self._fits(cells) and (longer or moved or _UNIT_ALONE.fullmatch(then)):
                return "split"
            return None if self.points else "maybe"
        if not self._fits(cells):
            return None
        decimals = self.points and not re.match(r"\d{3}(?!\d)", after)   # "4,12" in a file that writes 4.1: two cells, unless
        if not (longer or moved):                                      # the row shows it's split
            if decimals:
                return None
            unsettled = then in self.words and nothing and not self.numbers   # "-" may be the flag's column, moved
            return None if self._fits(cells, 0) and (self.sure or not self.ends) and not unsettled else "maybe"
        if moved and not longer and decimals and self.numbers:   # "31" a column's own, the next cell a word of the one after
            return None
        if moved:
            return "split"
        if len(cells) <= self.unnamed or (self.digits and self.named not in ("low", "high")) or \
                (self.named in ("low", "high") and not any(c.strip() for c in cells[self.width:])):
            return None if decimals else "maybe"
        return "split"


def _said(text):
    """(#1383) A cell as a warning says it, quoted, at most SAID_PATH characters of it."""
    return repr(text if len(text) <= SAID_PATH else text[:SAID_PATH - 1] + "…")


def parse(files, mapping=None, header_rows=None, dates=None, prefer=None):
    """Lab results from every spreadsheet in the upload, as {"data": data.json shape, "warnings": [...]}.

    mapping: optional {field: header text or column index} for files whose headers aren't recognised, or
    {relative path: {field: header text or column index}} for per-file explicit column maps (fields date, time, test,
    value, unit, range, low, high, flag, panel, lab and loinc). header_rows (#1383): {relative path: {"line", "headers"}},
    the header row sniff() found in each mapped file: it's read with that row or not at all (_rows). Every line of a file
    with anything in it becomes a result or is said in the warnings: above the header row (but for a title over names
    known), the header again, one that can't be read (read_row), one whose value a comma split in two (_Commas), one
    inside a quote mark left open, one after a second table's names (_names_again), one that appeared twice. dates:
    {relative path: {separator: "month first" or "day first"}} chosen by hand in the review, and prefer, the uploader's
    date format as one of those words (read_dates, #2032); "dates" comes back, {relative path: its questions}, where
    any was asked. Raises
    ValueError with a plain-language message when no file can be read."""
    per_file = isinstance(mapping, dict) and bool(mapping) and all(isinstance(v, dict) for v in mapping.values())
    warn = _Warnings()
    found, errors = [], []
    for rel, path in _candidates(files):
        file_map = mapping.get(rel) if per_file else mapping
        try:
            read = _rows(rel, path, file_map, per_file and file_map is not None, (header_rows or {}).get(rel))
        except ValueError as e:
            errors.append((rel, str(e)))
            continue
        took(rel)
        # every column of a file matched by hand was chosen or left out there
        found.append((rel, set(FIELDS) if per_file and file_map else set(file_map or ()), *read))
    if not found:
        if errors:
            raise ValueError(" ".join(e for _, e in errors))
        raise ValueError("The upload has no spreadsheet (.csv, .tsv or .txt file) to read lab results from.")
    for rel, e in errors:
        warn.add(NotRead(f"Not read: {e}", rel, why=True))

    results, asked = [], {}   # dicts per row, across files; the files whose dates the review asks about
    for rel, chosen, rows, cols, header, above, inside in found:
        delim = header.delim
        again = [_names_again(cells, header.cells, cols) for _, cells in rows]
        moved = again.index("moved") if "moved" in again else None
        if moved is not None:   # a second table: its results would be read from the wrong columns
            at, n = rows[moved][0], sum(any(c.strip() for c in cells) for _, cells in rows[moved + 1:])
            warn.add(f"{rel}: line {at} names the columns again in another order, so it and the {n} row{'s' if n != 1 else ''} "
                     f"after it weren't read. Upload them as a file of their own.")
            rows, inside = rows[:moved], [i for i in inside if i < at]
        if above:
            n, more = len(above), len(above) - warn.SHOW
            warn.add(f"{rel}: {n} line{'s' if n != 1 else ''} above the column names {'weren' if n != 1 else 'wasn'}'t read "
                     f"(line{'s' if n != 1 else ''} {', '.join(str(i) for i in above[:warn.SHOW])}{f' and {more} more' if more > 0 else ''}).")
        for line in inside:
            warn.row('inside a quote mark (") left open on an earlier line', f"{rel} line {line}")
        name = lambda i: f"“{_named([header.cells[i]])}” (column {i + 1})"   # noqa: E731
        twice = _left_columns(header.cells, cols, chosen, [c for (_, c), named in zip(rows, again) if not named])
        for f, k, others in twice:
            more = len(others) - SAID_COLUMNS
            warn.add(Check(f"{rel}: more than one column could be {PARTS[f]}: {name(k)} was read, and "
                           f"{', '.join(map(name, others[:SAID_COLUMNS]))}{f', and {more} more' if more > 0 else ''} "
                           f"{'were' if len(others) > 1 else 'was'} left out. If that's the wrong one, take it out of the file and "
                           f"upload it again."))
        get = lambda cells, f: cells[cols[f]].strip() if f in cols and cols[f] < len(cells) else ""   # noqa: E731
        plain = [c for (_, c), named in zip(rows, again) if not named]
        decimal_comma = _marks_read(   # a pair: the values', and the limits'
            [([get(c, "value")], "", get(c, "unit"), get(c, "test")) for c in plain],   # (#859: "0,500")
            [([get(c, "low"), get(c, "high")], get(c, "range"), get(c, "unit"), get(c, "test")) for c in plain], delim)
        order, guessed, questions = read_dates([(get(c, "date"),) for _, c in rows], (dates or {}).get(rel), prefer)
        if questions:
            asked[rel] = questions
        for sep in guessed:
            warn.add(Check(either_way(rel, sep, order[sep])))
        if any(v is None for v in order.values()):
            warn.add(f"{rel}: the file mixes day-first and month-first dates, so dates where both parts are 12 or "
                     f"under were skipped.")
        bounds = "low" in cols or "high" in cols
        as_results = []   # the rows read as results, for what's said of the columns that aren't
        unsure = False   # a number left unread as its comma can be either
        commas = _Commas(plain, header.cells, cols) if delim == "," else None
        for (line, cells), named in zip(rows, again):
            if not any(c.strip() for c in cells):
                continue
            where = f"{rel} line {line}"
            if named:
                warn.row("repeating the column names", where)
                continue
            comma = commas and commas.read(cells)
            printed = f"{where} ({_said(','.join(cells[cols['value']:cols['value'] + 2]))})"
            if comma == "split":
                warn.row('with a comma in the value and no quote marks around it ("4,1")', printed)
                continue
            r, why = read_row(lambda f: get(cells, f), decimal_comma, order, bounds, in_order=True)
            if why:
                warn.row(why[0], where + why[1])
                continue
            if comma:
                warn.kept("comma", printed)
            for part, said in r["unread"]:   # kept, and said (#859)
                warn.kept(part, f"{where} ({_said(said)})")
                unsure = unsure or decimal_comma[0] in (None, COMMAS_UNSETTLED) and any("," in n and _GROUPED.fullmatch(n)
                                                                           for n in _printed_numbers([said], said, r["unit"], r["test"]))
            if r["x"] is None and not any(part == "value" for part, _ in r["unread"]):   # (#1356)
                warn.kept("text", f"{where} ({_said(r['reported'])})")
            results.append({**r, "file": rel})
            as_results.append((line, cells))
        if left := _unread_said(rel, header.cells, cols, chosen, as_results, name):
            warn.add(Check(left))
        said = {k for k, _ in _unread_columns(header.cells, cols, chosen, as_results)} | {k for _, _, ks in twice for k in ks}
        if left := _others_said(rel, header.cells, cols, chosen, as_results, name, said):
            warn.add(left)
        if unsure:
            warn.add(Check(f"{rel}: the file's other numbers don't settle whether the comma in a number like \"1,250\" groups "
                           f"thousands or is a decimal comma, so they weren't read. A value like that is kept as text, not charted."))
    results, dupes = dedupe(results)
    if dupes:
        warn.add(f"Left out {dupes} result{'s' if dupes != 1 else ''} that appeared twice (same test, date and value).")
    if not results:
        msgs = warn.list()
        raise ValueError("No lab results could be read from the spreadsheet." + (" " + " ".join(msgs) if msgs else ""))
    return {"data": build(results), "warnings": warn.list(), **({"dates": asked} if asked else {})}


def read_row(get, decimal_comma=False, order=None, bounds=True, in_order=False):
    """One result from one row: (result, None), or (None, (why, note)) when it can't be read.

    get(field) is the row's trimmed text for a field of FIELDS ("" when it has none). decimal_comma: as common.number_text
    takes it (None: not known), or a pair of those: the value's, and the range's and low and high's (_marks_read).
    order: numeric date order from date_order() over the rows read together. bounds: low and high are read
    (a spreadsheet only when it has those columns). in_order (a spreadsheet's rows): limits from the low and high columns
    that leave the low above the high aren't used, the printed range is where it reads, and they're said in "unread" as
    "order" (as "range" where no printed range reads); without it (hand entry) they're kept as typed. why is a phrase after "Skipped N rows", like "with no date";
    note is "" or the unreadable text, as " ('31/31/2025')". A result's "cmp" is its value's comparator where it's
    given as a bound ("<", "<=", ">", ">=": "=<5" is "<=" 5, common.comparator), as its flag is worked out (#875); its
    "unread" lists [(part, as printed)] of what's printed as a number but couldn't be read, kept as printed and said
    ("value", "range": "0,500" where the file's commas group thousands, #859), or a range with a number that isn't read as one. Hand entry (routes_manual.py) reads rows with this too, so a typed result and the
    same result in a spreadsheet are one and the same."""
    decimal_comma, limit_comma = decimal_comma if isinstance(decimal_comma, tuple) else (decimal_comma, decimal_comma)
    test, raw_date, reported = get("test"), get("date"), get("value")
    if not test:
        return None, ("with no test name", "")
    if not raw_date:
        return None, ("with no date", "")
    t = _timestamp(raw_date, get("time"), order or {})
    if not t:
        return None, ("with a date that couldn't be read", f" ({_said(raw_date)})")
    if not reported:
        return None, ("with no value", "")
    unit = get("unit")
    x, cmp, rest, gone = _value(reported, decimal_comma)
    unread = [("value", reported)] if gone else []   # printed as numbers but unread, each kept and said (#859)
    flag_text = get("flag")
    if x is not None and rest:
        read = _after_number(rest, unit, not reported[_VALUE_RE.match(reported).start(3) - 1].isspace(), test)
        if read:   # "5.2 mg/dL", "18.1 H", "18.1 g/dL H"
            unit, flag_text = unit or read[0], flag_text or read[1]
        else:   # "1 of 3", "2+ casts", "1O.2", "9 or 90": text, never its first number
            x, fm = None, _TRAILING_FLAG.search(rest)
            flag_text = flag_text or (fm.group(1) if fm else "")
    printed = get("range")   # kept as reported in the result row, even when unreadable
    # by the one parser of a range as text (common.range_text, #850: "=>60" was read as a high, "< OR = 5" and "less than
    # or equal to 5" not at all), with the file's decimal commas
    bare = _bare_range(printed)
    lo, hi, _ = range_text(bare, limit_comma)
    if lo is None and hi is None and range_part(bare, limit_comma)[0]:
        unread.append(("range", printed))   # printed as a range, its numbers unread: "<0,500" in thousands
    if bounds:
        as_printed = lo, hi
        lo2 = number_text(get("low"), limit_comma)
        hi2 = number_text(get("high"), limit_comma)
        unread += [("range", get(f)) for f, v in (("low", lo2), ("high", hi2)) if v is None and re.search(r"\d", get(f))]
        lo, hi = (lo2 if lo2 is not None else lo), (hi2 if hi2 is not None else hi)
        if in_order and lo is not None and hi is not None and lo > hi:   # only a column's end can: range_text's are in order
            said = " - ".join(get(f) for f, v in (("low", lo2), ("high", hi2)) if v is not None)
            lo, hi = as_printed   # never swapped: which end is wrong can't be told
            unread.append(("range" if lo is None and hi is None else "order", said))
        if not printed:
            bare = printed = (f"{_fmt(lo)} - {_fmt(hi)}" if lo is not None and hi is not None else
                              f">={_fmt(lo)}" if lo is not None else f"<={_fmt(hi)}" if hi is not None else "")
    if lo is None and hi is None and re.search(r"\d", printed) and not any(part == "range" for part, _ in unread):
        unread.append(("range", printed))   # "adult 0-4", "see note 2"
    edge = range_edge(bare, lo, hi, limit_comma)   # "<" for "<5": 5 is outside it (#780)
    flag = report_flag(flag_text, x, lo, hi, cmp, edge)   # the one rule (#817): "A" in range kept, "Abnormal" past it placed
    return {"t": t, "test": test, "x": x, "cmp": cmp if x is not None else "", "reported": reported, "unit": unit, "range": printed,
            "lo": lo, "hi": hi, "edge": edge, "flag": flag, "kept": kept_flag(flag_text, x, lo, hi, cmp, edge), "panel": get("panel"), "lab": get("lab"), "loinc": get("loinc"),
            "unread": unread}, None


def date_order(values):
    """How numeric dates like 03/04/2025 read among these values: (order for read_row, separators only guessed)."""
    return _date_order(values)


def timestamp(date_s, time_s="", order=None):
    """A date (and optional time) as read_row reads them: an ISO timestamp, noon for a date alone; None when unreadable.
    Hand entry reads the dates of every kind of typed record with this, so they take the same formats."""
    return _timestamp(date_s, time_s, order or {})


def number(s):
    """A number as a spreadsheet cell reads ("1,234.5", "4.5"); None when it isn't one."""
    return number_text(s, False)


def guessed_date(s, guessed):
    """True for a date like 03/04/2025 whose day and month could swap, among values that left its separator guessed."""
    p = _date_parts(s)
    return bool(p and p[0] == "dm?" and p[1][3] in guessed and p[1][0] != p[1][1] and max(p[1][:2]) <= 12)


def _identity(r):
    """The fields that identify a result, normalised so a re-exported or reordered file gives the same ones."""
    return r["t"], " ".join(r["test"].split()).lower(), r["reported"].strip(), r["unit"].strip()


def _key(r):
    """Stable source key of a result's labitem: no file name, row number or column order in it."""
    return "csv:h:" + hashlib.sha256("\x1f".join(_identity(r)).encode("utf-8")).hexdigest()[:16]


def dedupe(results):
    """The results with repeats (same identity) left out, and how many were."""
    seen, keep = set(), []
    for r in results:
        k = _identity(r)
        if k in seen:
            continue
        seen.add(k)
        keep.append(r)
    return keep, len(results) - len(keep)


def _base_name(r):
    """The series a test belongs to: its canonical name when lab-aliases.json knows it (by its LOINC code when it has
    one, else by name or alias), else the name as reported; a name the list gives a lab of another code is that lab's,
    told apart by the code (common.series_name, #1954). Names nobody knows are mapped later (#23)."""
    return series_name(r["test"], r["loinc"], r["panel"])


def _test(r):
    """(#1954) A row's test as its series is found: its name and its LOINC code, as one name may be two tests (a urine
    creatinine beside the blood one), and what its panel says it was measured in."""
    return r["test"], str(r["loinc"] or "").strip(), specimen_said(r["test"], r["panel"])


def _series_names(results):
    """Series name per (*_test, unit): the base name, with the unit added when one series comes in two units. Units
    are counted per series, so two spellings of one test ("HGB", "Hemoglobin") never mix units."""
    base = {_test(r): _base_name(r) for r in results}
    units = collections.defaultdict(collections.Counter)
    for r in results:
        if r["x"] is not None:
            units[base[_test(r)]][_unit_key(r["unit"])] += 1
    names = {}
    for test, b in base.items():
        c = units.get(b)
        if not c:
            continue
        main = c.most_common(1)[0][0]
        for u in c:
            names[(*test, u)] = b if u == main else f"{b} ({u or 'no unit'})"
    return names


def _unit_key(u):
    return (u or "").strip().lower().replace(" ", "").replace("µ", "u").replace("μ", "u")


def build(results, source=SOURCE, sub="Imported spreadsheet"):
    """The data.json shape for read_row's results (deduplicated). source tags points and lab days; sub is a result's
    subtitle when it has no panel or lab."""
    events, details = [], {}

    def add(t, kind, title, sub, detail, **extra):
        e = {"id": len(events) + 1, "t": t, "k": kind, "title": title, "sub": sub}
        e.update({k: v for k, v in extra.items() if v not in (None, "", [], 0)})
        details[e["id"]] = detail
        events.append(e)
        return e["id"]

    # one hidden labitem per test and time, so each has a stable key; one visible lab event per day
    days = collections.OrderedDict()
    for r in sorted(results, key=lambda r: (r["t"], (r["panel"] or r["test"]).lower(), r["test"].lower())):
        days.setdefault(r["t"][:10], []).append(r)
    for day, rs in days.items():
        ids = []
        for r in rs:
            order = r["panel"] or r["test"]
            det = {"type": "result", "order": order, "name": r["test"], "collected": _display(r["t"]),
                   "lab": r["lab"] or None, "dx": [], "rows": [[r["test"], r["reported"], r["unit"], r["range"], r["kept"]]],
                   "report": [], "comments": [], "src": source}
            line = " · ".join(x for x in [r["panel"] if r["panel"] != r["test"] else "", r["lab"]] if x) or sub
            ids.append(add(r["t"], "labitem", r["test"], line, det, key=_key(r), abn=int(bool(r["flag"])), hidden=1))
        orders = sorted({r["panel"] or r["test"] for r in rs})
        add(rs[0]["t"], "lab", lab_day_title(len(rs)), lab_day_sub(orders),
            {"type": "labday", "ids": ids}, key=f"csv:labday:{day}", abn=sum(1 for r in rs if r["flag"]), src=source)

    names = _series_names(results)
    series, panels = {}, collections.defaultdict(collections.Counter)
    for r in results:
        if r["x"] is None:
            continue
        name = names[(*_test(r), _unit_key(r["unit"]))]
        s = series.setdefault(name, {"unit": r["unit"], "pts": [], "txt": []})
        s["pts"].append([r["t"], r["x"], r["lo"], r["hi"], r["kept"], r["reported"], source] + ([r["edge"]] if r.get("edge") else []))
        panels[name][r["panel"]] += 1
    for r in results:   # text results go with the test's main series, or one of their own
        if r["x"] is not None:
            continue
        name = names.get((*_test(r), _unit_key(r["unit"])), _base_name(r))
        s = series.setdefault(name, {"unit": r["unit"], "pts": [], "txt": []})
        s["txt"].append([r["t"], r["reported"]])
        panels[name][r["panel"]] += 1
    loinc = collections.defaultdict(collections.Counter)
    for r in results:
        if r["loinc"]:
            loinc[names.get((*_test(r), _unit_key(r["unit"])), _base_name(r))][r["loinc"]] += 1
    for name in series:   # a canonical series without a code in the file takes lab-aliases.json's
        if not loinc[name] and loinc_of(name):
            loinc[name][loinc_of(name)] += 1
    labs = [{"name": name, "key": f"loinc:{loinc[name].most_common(1)[0][0]}" if loinc[name] else
             f"csv:{' '.join(name.split()).lower()}|{s['unit'].strip()}",
             "unit": s["unit"], "panel": panels[name].most_common(1)[0][0] if panels[name] else "",
             "n": len(s["pts"]), "pts": sorted(s["pts"], key=lambda p: (p[0], p[1])), "txt": text_results(s["txt"])}
            for name, s in series.items()]
    # (#1954) keys are unique within a file, as the FHIR and C-CDA importers make them: one code in several units adds
    # "|<unit as reported>" to each series of it (loinc:718-7|g/dL, ...|mmol/L); still shared (two reported names, one
    # code and unit), "|<name>": a name is one series', so that ends it. Two series of one key are refused (importers.check)
    shared = collections.defaultdict(list)
    for s in labs:
        shared[s["key"]].append(s)
    for group in shared.values():
        if len(group) > 1 and len({s["unit"] for s in group}) > 1:
            for s in group:
                s["key"] += f"|{s['unit']}"
    seen = collections.Counter(s["key"] for s in labs)
    for s in labs:
        if seen[s["key"]] > 1:
            s["key"] += f"|{s['name']}"
    labs.sort(key=lambda s: (-s["n"], s["name"]))
    events.sort(key=lambda e: e["t"])
    return {"events": events, "details": details, "labs": labs, "costs": []}


def _display(t):
    return t[:10] if t[10:19] == "T12:00:00" and len(t) == 19 else t[:16].replace("T", " ")
