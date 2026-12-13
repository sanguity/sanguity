"""Reading a scanned lab report with tolerance (addendum 2026-12-12 §2-3, scanned lab results 1b, #1672).

A recognised scanned page may carry lone specks between words and a flag glued to its value. `unstray` removes whole
stray tokens (each is reported, so it can be marked) and `tolerant` wraps a layout so a glued flag is split into its
own cell. Neither changes a character that was read: a stray token is removed whole and a split inserts one space.
`read` reads a document's pages through both and gives each result its marks (unsure, tenfold, decimals, flag,
glued, stray, in plain words) and every table line it didn't read as a result, so a misread value is never saved
unseen.
Pure: no I/O, no clock; standard library only, so the sandbox child and the tests can both import it.
"""
import re

from . import common, pdf_labs, pdf_layouts

STRAY_CHARS = ".,:;'\"`|!_~‘’“”·•«»©"
STRAY = re.compile(r"(?<!\S)[" + re.escape(STRAY_CHARS) + r"]{1,2}(?!\S)")
GLUED = re.compile(r"([<>]?=?\d[\d.,]*)(HH|LL|H|L|AA|A)")
UNSURE_BELOW = 80   # a line's words (stray tokens apart) below this confidence are marked
CELL_CHARS = 200   # a result cell longer than this is no row (importers._scan_ok keeps none longer): its line is listed not read


def _gap(left, right):
    """How many spaces stay where a speck was taken out, given the spaces on its left and right: the wider side (the
    speck goes with one space of the left), and a gap that was a column gap (two or more) stays one."""
    return max(left - 1, right, 2 if left - 1 + right >= 2 else 1)


def unstray(line):
    """(text, removed, keep): the line without its stray tokens, the tokens removed, and for each character of text its
    index in line (line[keep[i]] == text[i]). A stray token before the line's first real word becomes spaces (the
    indent stays). Any other is deleted with one space of its left gap, the gap that stays being `_gap`'s; a run of
    specks is one gap, counted once. A speck at the end takes the spaces before it."""
    toks = [(m.start(), m.end(), bool(STRAY.fullmatch(m.group()))) for m in re.finditer(r"\S+", line)]
    if not any(t[2] for t in toks):
        return line, [], list(range(len(line)))
    first_real = next((i for i, t in enumerate(toks) if not t[2]), len(toks))
    blank = line.find(" ")
    out, keep, removed, pos, i = [], [], [], 0, 0
    while i < len(toks):
        s, e, stray = toks[i]
        if not stray:
            out.append(line[pos:e])
            keep.extend(range(pos, e))
            pos = e
            i += 1
        elif i < first_real:
            out.append(line[pos:s])
            keep.extend(range(pos, s))
            if blank >= 0:
                out.append(" " * (e - s))
                keep.extend([blank] * (e - s))
            removed.append(line[s:e])
            pos = e
            i += 1
        else:
            cur = list(range(pos, s))
            out.append("")
            while i < len(toks) and toks[i][2]:
                s, e, _ = toks[i]
                nxt = toks[i + 1][0] if i + 1 < len(toks) else len(line)
                last = i + 1 == len(toks)
                right = list(range(e, nxt))
                cur = [] if last else (cur + right)[:_gap(len(cur), len(right))]
                removed.append(line[s:e])
                pos = nxt
                i += 1
            out.append("".join(line[j] for j in cur))   # the gap's own whitespace (a tab, a no-break space)
            keep.extend(cur)
    out.append(line[pos:])
    keep.extend(range(pos, len(line)))
    return "".join(out), removed, keep


class _Tolerant:
    def __init__(self, lay):
        self._lay = lay

    def __getattr__(self, name):
        return getattr(self._lay, name)

    def row(self, cells):
        got = self._lay.row(cells)
        if got is not None:
            return got
        for i in range(1, len(cells) - 1):
            m = GLUED.fullmatch(cells[i])
            if m:
                got = self._lay.row(cells[:i] + [m.group(1) + " " + m.group(2)] + cells[i + 1:])
                if got is not None:
                    got["_glued"] = cells[i]
                    return got
        return None


def tolerant(lay):
    return _Tolerant(lay)


# ------------------------------------------------------------------ reading a document's pages, with marks
CODES = ("unsure", "tenfold", "decimals", "flag", "norange", "glued", "stray")
WHY = ("not_result", "not_number", "no_table", "panel_digits", "panel_empty", "undated", "outside_table")
_STRAY_TOKEN = re.compile("[" + re.escape(STRAY_CHARS) + "]{1,2}")
_EDGE_SPECK = re.compile(r"(?<!\S)[:;‘'|.]+(?!\S)|(?<!\S)[:;‘'|.]+(?=\S)|(?<=\S)(?<![:;‘'|.])[:;‘'|.]+(?!\S)")
# a run of specks alone, before a word or after one ("...", "‘Reference", "In."), each tried only where its run starts
_LETTERS = re.compile(r"[A-Za-z]{1,2}")
_TIMES = {10: "ten times", 100: "a hundred times"}
_PART = {10: "a tenth", 100: "a hundredth"}
_UNREAD = {"not_result": "This line is in the results table, but it couldn't be read as a result.",
           "no_table": "The results table's headings weren't read on this page, so this line wasn't read as a result.",
           "panel_digits": "This line looks like a section heading but holds numbers: if it is a result, enter it.",
           "panel_empty": "Nothing was read under this heading: check the report for results here.",
           "undated": "We couldn't read when these results were collected: enter the date and the result.",
           "outside_table": "This line is outside the results table, so it wasn't read as a result: if it is a result, enter it."}


def _flat(line):
    """A line as one line of text: a line break inside it (never one the recognition gives) is a space, so the line
    count never changes; every other character is kept, at its place."""
    return line.replace("\r", " ").replace("\n", " ") if isinstance(line, str) else ""


def _decimals(printed, mark):
    """Decimal places of a number as printed (a bound and an exponent aside), its decimal mark as its layout says
    (None, not said: the last point or comma)."""
    t = re.split(r"[eE]", printed.strip(), maxsplit=1)[0]
    m = mark or max(".", ",", key=t.rfind)
    at = t.rfind(m)
    return 0 if at < 0 else sum(1 for c in t[at + 1:] if c.isdigit())


def _not_number(value, lay):
    """slice 2's doubtful values: printed as a number that can't be read ("1,2.3"), or one or two letters alone."""
    v = str(value)
    return bool(pdf_layouts.is_number(v) and common.value_number(v, getattr(lay, "DECIMAL_COMMA", None)) is None
                or _LETTERS.fullmatch(v.strip()))


_DIGITS, _MISREAD, _MARKS = "0123456789", "OolI", ".,-–—"   # a digit; a letter read for one ("1O.4"); a decimal mark or a range's dash
_DASHES = "-–—"


def _holds_value(text, lay):
    """What number a heading line holds, by its whitespace-separated tokens. A token holds one when it starts with a
    digit, after an optional "(" and "<" or ">" ("88", "88mg/dL", "(88)", "5.7%", ">60"); its numeric part runs on over
    digits, decimal marks and range dashes, an O, o, l or I among them taken as a misread digit ("1O.4"), so a misread
    lists the line rather than hiding it. A dash is a range's only when a digit follows it in the numeric part or it
    ends the token ("65-99", "65-O9", "88-"); a dash before a word ends the numeric part, and a whole number before it
    is a word's ("25-HYDROXY", "17-OH", "24-HOUR"). "value" for a decimal mark or a range's dash anywhere in a numeric
    part ("5.1", "88.", "65-99mg/dL", "88-", "2.1E", "1O.4"), which no heading prints; "whole" for whole numbers only
    ("GLUCOSE 88", "GLUCOSE 88H", "Na 140/", "Lipid Panel 2"), which may be either; "" for none (digits inside a word,
    "CMP14+eGFR", "25-HYDROXY VITAMIN D", aren't one). No number is read here, only whether one is there: a value is
    read by common.value_number."""
    whole = False
    for tok in str(text or "").split():
        tok = tok[tok[:1] == "(":]
        tok = tok[tok[:1] in ("<", ">", "≤", "≥"):]
        if not tok or tok[0] not in _DIGITS:
            continue
        part = tok[:next((k for k, c in enumerate(tok) if c not in _DIGITS + _MISREAD + _MARKS), len(tok))]
        last = max(map(part.rfind, _DIGITS))   # no digit after a dash past this
        word = next((k for k, c in enumerate(part) if c in _DASHES and last < k < len(tok) - 1), None)   # a dash before a word: "25-HYDROXY"
        part = part if word is None else part[:word]
        if any(c in _MARKS for c in part):
            return "value"
        whole = whole or word is None
    return "whole" if whole else ""


def _q(text, most):
    """What a check quotes of the page, cut to `most` characters ending in "…" when longer, so a noisy line's words always
    fit what importers._scan_ok allows. Only what is quoted is cut: a value read is never clipped or changed."""
    text = str(text)
    return text if len(text) <= most else text[:most - 1] + "…"


def _checks(r, lay, removed, confs, line):
    """The reading checks of one recognised row (addendum §2), in CODES order. confs: [(start, end, conf)] of the
    line's words, or None when not known."""
    out, mark = [], getattr(lay, "DECIMAL_COMMA", None)
    value, rng, flag = r["value"], r["range"], r["flag"]
    qv, qr, qf = _q(value, 60), _q(rng, 60), _q(flag, 60)   # what the words below quote; the checks read the whole
    say = lambda code, words: out.append({"code": code, "words": words})   # noqa: E731
    words = [(c, line[s:e]) for s, e, c in (confs or []) if not _STRAY_TOKEN.fullmatch(line[s:e])]
    if words:
        c, w = min(words, key=lambda x: x[0])
        if c < UNSURE_BELOW:
            say("unsure", f'Text recognition was unsure of "{_q(w, 60)}" on this line.')
    cmp = common.comparator(value)
    x = common.value_number(value, mark)
    lo, hi, edge = common.range_text(rng, mark, whole=True)
    if x is not None and not cmp and lo is not None and hi is not None and lo < hi and not lo <= x <= hi:
        inside = lambda y: lo <= y <= hi   # noqa: E731
        big = next((f for f in (10, 100) if inside(x / f)), None)
        small = next((f for f in (10, 100) if inside(x * f)), None)
        if big:
            say("tenfold", f'Read as "{qv}", about {_TIMES[big]} the printed range ({qr}). A lost decimal point reads this way.')
        elif small:
            say("tenfold", f'Read as "{qv}", about {_PART[small]} of the printed range ({qr}). '
                           "A missed digit or a misplaced decimal point reads this way.")
    if x is not None and (lo is not None or hi is not None):
        want = max((_decimals(m.group(), mark) for m in re.finditer(common.NUMBER, rng)), default=0)
        got = _decimals(value[len(re.match(rf"\s*(?:{common.BOUNDS})?\s*", value).group()):], mark)
        if got < want or want == 0 < got or got >= want + 2:   # fewer than the range's, any against whole numbers, or two more
            say("decimals", f'Read as "{qv}" with {"no" if got == 0 else got} decimal place{"" if got == 1 else "s"}, '
                            f'where the printed range ({qr}) has {want or "none"}.')
    if x is not None and (lo is not None or hi is not None):
        printed = common._FLAG_WAY.get(common.flag_word(flag)) if flag else None
        way = common.range_flag(x, lo, hi, cmp, edge)
        if printed in ("H", "L") and printed != way:
            say("flag", f'Read with the flag "{qf}", which doesn\'t fit "{qv}" against the printed range ({qr}).')
        elif not flag and way in ("H", "L"):
            say("flag", f'Read with no flag, though "{qv}" is outside the printed range ({qr}).')
    if x is not None and lo is None and hi is None:
        say("norange", "Its range wasn't read, so the value couldn't be checked against it: compare it with the report.")
    if r.get("_glued"):
        say("glued", f'The value and its flag were read run together ("{_q(r["_glued"], 60)}").')
    specks = list(removed) + [m.group() for k in ("name", "value", "flag", "unit", "range")
                              for m in _EDGE_SPECK.finditer(str(r.get(k) or ""))]   # and those glued to a cell's word: "mmol/L:"
    if specks:
        shown = ", ".join(f'"{_q(t, 10)}"' for t in specks[:5]) + (f" and {len(specks) - 5} more" if len(specks) > 5 else "")
        say("stray", f"Stray marks were read on this line ({shown}). Specks on a page can hide a decimal point.")
    return out


def _confs(marks, p, i, length):
    """[(start, end, conf)] of line i of page p from the worker's marks, each a span inside the line; None when the
    page has none. A malformed entry is left out."""
    page = marks[p] if isinstance(marks, (list, tuple)) and p < len(marks) else None
    if not isinstance(page, (list, tuple)):
        return None
    line = page[i] if i < len(page) else None
    if not isinstance(line, (list, tuple)):
        return []
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)   # noqa: E731
    return [(s, e, c) for s, e, c in (w for w in line if isinstance(w, (list, tuple)) and len(w) == 3)
            if isinstance(s, int) and isinstance(e, int) and not isinstance(s, bool) and not isinstance(e, bool)
            and 0 <= s < e <= length and num(c) and c == c]


def _value_span(text, value, keep):
    """The value's characters in the original line, [start, end), from the cleaned line `text` (cells split at gaps
    of two or more spaces, as pdf_labs splits them): the first cell after the name that starts with the value."""
    lead = len(text) - len(text.lstrip())
    cells = [(m.start() + lead, m.end() + lead) for m in re.finditer(r"\S+(?:\s\S+)*", text.strip())]
    for s, e in cells[1:] or cells:
        if text[s:e].startswith(value):
            return [keep[s], keep[s + len(value) - 1] + 1] if value else [keep[s], keep[s]]
    s, e = cells[1] if len(cells) > 1 else (cells[0] if cells else (0, 0))
    return [keep[s], keep[e - 1] + 1] if e > s else [0, 0]


def _after_patient(lines, lay):
    """The first line after page 1's patient block: after the last line where the layout's collection date, ordering
    provider or specimen is read; 0 (the whole page) where none is."""
    rxs = [rx for rx in (getattr(lay, k, None) for k in ("COLLECTED", "PROVIDER", "SPECIMEN")) if rx is not None]
    return max((i + 1 for i, (t, _, _) in enumerate(lines) if any(rx.search(t) for rx in rxs)), default=0)


def _outside_result(text, line, lay):
    """Whether a line outside the results table (cleaned `text`, as given `line`) may be a result: the layout reads it as
    a row, or it holds a decimal or a range (_holds_value). An address or CLIA line, with neither, and a line the
    layout ignores in its table (a page count, the patient banner) may not."""
    if any(rx.search(text) for rx in getattr(lay, "IGNORE", None) or []):
        return False
    return bool(tolerant(lay).row(re.split(r"\s{2,}", text.strip()))) or _holds_value(line, lay) == "value"


def _heading(text, lay):
    """A recognised line as the table's headings or a section heading are matched: without the specks glued to its
    words' edges (":", ";", "‘", "'", "|", "."), when that makes it match the layout's HEADER, or its PANEL as one cell
    with no digit in it; any other line as it is, and a line the layout's END, IGNORE, COLLECTED, PROVIDER or SPECIMEN
    reads as it is. For PANEL a word's trailing ":" is kept, so "Please Note:" or "Fasting:" is no section. A result's
    characters never change: a row is neither, and a section heading changed here holds no digit."""
    bare = _EDGE_SPECK.sub("", text)
    said = [getattr(lay, k, None) for k in ("END", "COLLECTED", "PROVIDER", "SPECIMEN")] + list(getattr(lay, "IGNORE", None) or [])
    if bare == text or any(rx is not None and rx.search(text) for rx in said):
        return text   # a line the layout reads for itself ("Performing Site:", "Collected:") keeps its marks
    if lay.HEADER.match(bare.rstrip()) and not lay.HEADER.match(text.rstrip()):
        return bare
    panel = _EDGE_SPECK.sub(lambda m: m.group() if ":" in m.group() and m.start() and not text[m.start() - 1].isspace() else "",
                            text)   # a word's trailing colon kept: "Please Note:" is no section
    one = panel.strip()
    if one and not any(c in _DIGITS for c in one) and not re.search(r"\s{2,}", one) and lay.PANEL.fullmatch(one) \
            and not lay.PANEL.fullmatch(text.strip()):
        return panel
    return text


def _lab_cell(text, lay):
    """(text, specks): a recognised line with the specks glued to its last cell's edges dropped ("AMD:", "AMD..."), and
    those specks, when that alone makes the layout read it as a row; else the line as it is and none. The last cell
    is each layout's performing-lab code, which no row saves, so no character of a result changes."""
    cells = re.split(r"\s{2,}", text.strip())
    bare = _EDGE_SPECK.sub("", cells[-1])
    if len(cells) < 3 or bare in ("", cells[-1]):
        return text, []
    t = tolerant(lay)
    if t.row(cells) is not None or t.row(cells[:-1] + [bare]) is None:
        return text, []
    at = text.rstrip().rfind(cells[-1])
    return text[:at] + bare + text[at + len(cells[-1]):], _EDGE_SPECK.findall(cells[-1])


def read(pages, sources, marks, lay):
    """The results read from a document's pages with their marks, and the table lines not read (addendum §2-4).

    pages: each page's lines [str] (or []); sources: each page's "ocr" | "layer" | None; marks: per page, per line,
    [[start, end, conf], ...] (None for a page without them). Lines of a recognised ("ocr") page have their stray
    tokens removed (unstray), and the report is read through tolerant(lay); no character read is changed.

    -> {"results", "meta", "problems"} as pdf_labs._read_report gives them (a glued flag's note taken off, the values
    that aren't numbers as printed, and results with a cell over CELL_CHARS, left out), "rows": one per result, {"ref", "page", "line", "name", "value", "flag",
    "unit", "range", "panel", "t" (when it was collected, as read: ISO), "source", "checks": [{"code", "words"}], "span"}, and "unread": [{"ref", "page", "line",
    "text", "why": {"code", "words"}}] in page and line order. line is 1-based in the page's lines; span is the
    value's characters in the line as given."""
    sources = list(sources or [])
    clean, texts = [], []   # per page: [(text, removed, keep)] per line; the text read, its non-blank lines
    for p, lines in enumerate(pages or []):
        ocr = p < len(sources) and sources[p] == "ocr"
        got = []
        for line in lines if isinstance(lines, (list, tuple)) else []:
            line = _flat(line)
            got.append(unstray(line) if ocr else (line, [], list(range(len(line)))))
        clean.append(got)
        texts.append([i for i, (t, _, _) in enumerate(got) if t.strip()])
    ocr = lambda p: sources[p - 1:p] == ["ocr"]   # noqa: E731  page p (1-based) recognised
    fed, lab = [], {}   # the lines _read_report reads: headings matched through specks, a lab code's specks dropped
    for p in range(len(clean)):
        fed.append([])
        for i, (t, _, _) in enumerate(clean[p]):
            if ocr(p + 1):
                t = _heading(t, lay)
                t, lab[(p, i)] = _lab_cell(t, lay)
            fed[p].append(t)
    at, seen = [], []
    results, meta, problems = pdf_labs._read_report("scan", ["\n".join(fed[p][i] for i in texts[p]) for p in range(len(clean))],
                                                    tolerant(lay), at=at, seen=seen,
                                                    heading=lambda p, text: len(text) <= CELL_CHARS and not (ocr(p) and _holds_value(text, lay) == "value"))
    original = lambda p, i: _flat(pages[p][i])   # noqa: E731
    unread = []
    line_of = lambda p, n: texts[p - 1][n - 1]   # noqa: E731  the page's line from _read_report's count of its non-blank lines
    under = [(p, n) for p, n in at] + [(p, n) for kind, p, n in seen if kind == "undated"]   # rows read, dated or not
    heads = [(p, n) for kind, p, n in seen if kind == "panel"]
    headed = [next((i for i in texts[p] if lay.HEADER.match(fed[p][i].rstrip())), None) for p in range(len(clean))]
    clear, events = False, sorted([(p, n, 0, k) for k, (p, n) in enumerate(at)] + [(p, n, 1, kind) for kind, p, n in seen],
                           key=lambda e: e[:3])
    for p, n, is_seen, what in events:   # a line at a heading's place not read ends its section: the rows after it name none
        if is_seen and what == "panel":
            clear = False
        elif is_seen and what == "loose" and ocr(p):
            clear = True
        elif not is_seen and clear:
            results[what]["panel"] = ""
    for kind, p, n in seen:
        if not ocr(p) or kind == "loose":
            continue
        if kind in ("above", "outside"):   # outside the table: after an END line, or above the page's headings
            i = line_of(p, n)
            if headed[p - 1] is None or kind == "above" and p == 1 and i < _after_patient(clean[0][:headed[0]], lay):
                continue   # a page without its headings is listed whole as no_table; page 1's patient block isn't
            if _outside_result(clean[p - 1][i][0], original(p - 1, i), lay):
                unread.append((p, i + 1, original(p - 1, i).strip(), "outside_table", _UNREAD["outside_table"]))
            continue
        if kind == "panel" and _holds_value(original(p - 1, line_of(p, n)), lay):
            kind = "heading"   # a whole number: kept as the panel, and listed, as it may be a result
        if kind == "panel":
            nxt = min((m for q, m in heads if q == p and m > n), default=None)
            if any(q == p and m > n and (nxt is None or m < nxt) for q, m in under):
                continue
            kind = "panel_empty"
        elif kind == "heading":   # longer than a panel's cell (CELL_CHARS): no section, a line not read
            kind = "not_result" if len(fed[p - 1][line_of(p, n)].strip()) > CELL_CHARS else "panel_digits"
        i = line_of(p, n)
        unread.append((p, i + 1, original(p - 1, i).strip(), kind, _UNREAD[kind]))
    for p, n, _ in problems["unmatched"]:
        if sources[p - 1:p] == ["ocr"]:
            i = texts[p - 1][n - 1]
            unread.append((p, i + 1, original(p - 1, i).strip(), "not_result", _UNREAD["not_result"]))
    problems = {**problems, "unmatched": [(p, texts[p - 1][n - 1] + 1, original(p - 1, texts[p - 1][n - 1]).strip())
                                          for p, n, _ in problems["unmatched"]]}
    for p in range(len(clean)):
        if sources[p:p + 1] == ["ocr"] and headed[p] is None:
            for i in range(_after_patient(clean[p], lay) if p == 0 else 0, len(clean[p])):
                if original(p, i).strip():
                    unread.append((p + 1, i + 1, original(p, i).strip(), "no_table", _UNREAD["no_table"]))
    kept, rows = [], []
    for r, (p, n) in zip(results, at):
        glued = r.pop("_glued", None)
        i = texts[p - 1][n - 1]
        text, removed, keep = clean[p - 1][i]
        source = sources[p - 1] if p - 1 < len(sources) else None
        if any(len(str(r.get(k) or "")) > CELL_CHARS for k in ("name", "value", "flag", "unit", "range", "panel")):
            unread.append((p, i + 1, original(p - 1, i).strip(), "not_result", _UNREAD["not_result"]))
            continue   # a cell longer than a row keeps (importers._scan_ok): its line listed to type in, never cut
        if source == "ocr" and _not_number(r["value"], lay):
            unread.append((p, i + 1, original(p - 1, i).strip(), "not_number",
                           f'Its value was read as "{r["value"]}", which isn\'t a number as printed.'))
            continue
        kept.append(r)
        if source == "ocr":
            checks = _checks({**r, "_glued": glued}, lay, removed + lab.get((p - 1, i), []), _confs(marks, p - 1, i, len(original(p - 1, i))), original(p - 1, i))
        else:
            checks = _checks({**r, "_glued": glued}, lay, [], None, text)
            checks = [c for c in checks if c["code"] == "glued"]
        rows.append({"ref": f"r{len(rows) + 1}", "page": p, "line": i + 1, "name": r["name"], "value": r["value"],
                     "flag": r["flag"], "unit": r["unit"], "range": r["range"], "panel": r["panel"], "t": r["t"],
                     "source": source, "checks": checks, "span": _value_span(text, r["value"], keep)})
    unread.sort(key=lambda u: (u[0], u[1]))
    return {"results": kept, "meta": meta, "problems": problems, "rows": rows,
            "unread": [{"ref": f"u{k}", "page": p, "line": n, "text": _q(t, 2_000), "why": {"code": c, "words": w}}
                       for k, (p, n, t, c, w) in enumerate(unread, 1)]}


# ------------------------------------------------------------------ a specimen number as a layout prints one
def _first_group(pattern):
    """The text of a pattern's first capturing group ("[A-Z0-9-]{4,}" of "Specimen:\\s*([A-Z0-9-]{4,})"), or None:
    escapes and character classes read past, groups that capture nothing ("(?:", "(?=") skipped."""
    i, depth, start, cls = 0, 0, None, False
    while i < len(pattern):
        c = pattern[i]
        if c == "\\":
            i += 2
            continue
        if cls:
            cls = c != "]"
        elif c == "[":
            cls = True
        elif c == "(" and start is None:
            if pattern.startswith("(?P<", i):   # a named group: its text after the name
                start, depth = pattern.index(">", i) + 1, 1
            elif not pattern.startswith("(?", i):
                start, depth = i + 1, 1
        elif c == "(":
            depth += 1
        elif c == ")" and start is not None:
            depth -= 1
            if not depth:
                return pattern[start:i]
        i += 1
    return None


def specimen_ok(lay, text):
    """Whether text is a specimen number as the layout's SPECIMEN reads one (its first group, whole): a typed one
    (jobs.decide) and the child's (importers._scan_ok) alike. "" always is (none read); a layout without SPECIMEN
    takes no other."""
    if text == "":
        return True
    rx = getattr(lay, "SPECIMEN", None)
    group = _first_group(rx.pattern) if rx is not None else None
    return bool(group) and isinstance(text, str) and re.fullmatch(group, text, rx.flags) is not None
