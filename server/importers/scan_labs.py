"""Lab results read from one document's pages: a scanned report (or a PDF) read again for a Quest or Labcorp results
table (#1672, design 5.3 "The importer").

It is never picked by `detect` (0.0): the job names it, once an owner or editor asks for a document's results to be
read, and gives it the scan the job made (`ocr.layout`'s pages, as plain strings, `jobs._scan`). Without a scan it
reads a PDF's text as the PDF importer does and refuses a picture. It reads the results with `pdf_labs`'s own reader,
so the records carry the same `pdf-labs:` keys: a report read twice, or once from its PDF and once from its scan, is
a duplicate. There is no `document` event (the document is already stored); each lab detail carries
`"scan": {"doc": <the document's id>}` instead, the id being the file's name without its extension.

The pages are read through `scan_read` (addendum 2026-12-12 §2-4): on a page read by text recognition, stray marks are
read past and a glued flag split, no character changed; each result comes back with its marks in plain words, and
every table line not read as a result is listed. Never a guessed value: a result whose value is printed as a number
that can't be read, or as one or two letters alone, is not a row but such a listed line (`not_number`). parse returns
`{"data", "warnings", "scan": {"rows", "unread", "report": {"layout", "provider", "specimen"}}}`, the data built from
every row as read by `rebuild`, which the server runs again on the scan alone, with the person's decisions (jobs.decide,
scanned lab results 3): the child's own records are never kept. A text-layer page reads exactly as the PDF importer
reads it, its rows unmarked (but a glued flag) and no line listed.

Standard library only, like every importer.
"""
import bisect, collections, datetime, re

from . import pdf_labs, pdf_layouts, scan_read
from .common import took

NAME = "scan-labs"
LABEL = "Lab results read from a scanned report"
READS_SCAN = True
REL = "The report"   # what its warnings call the document
FILE = re.compile(r"^([A-Za-z0-9_-]{1,64})\.(pdf|png|jpg|jpeg|gif|tif|tiff|webp|bmp)$")

NOT_READ = {"missing": "The document's file couldn't be opened, so nothing was read.",
            "too_big": "The document is larger than text recognition reads, so it wasn't read.",
            "unreadable": "The document isn't a PDF or picture that can be read: it may be damaged.",
            "encrypted": "The PDF is password-protected, so it couldn't be read.",
            "nopypdf": "Reading PDFs needs the pypdf package, which isn't installed on this server.",
            "time": "Reading the document took longer than text recognition allows, so it was stopped.",
            "off": "This server has no text recognition, so a scanned picture can't be read."}


def not_read(why):
    return NOT_READ.get(why, "The document couldn't be read.")


def detect(files):
    return 0.0


def _none_warning(n, none):
    if none == "no text":
        return f"Page {n}: no words were found on it."
    if none == "words":
        return f"Page {n} holds more text than is read of one page, so it was left out."
    if none == "off":
        return f"Page {n} is a scanned picture, and this server has no text recognition to read it."
    return f"Page {n} couldn't be read, so it was left out."


def _layouts_for(lines, ocr):
    """The layouts that recognise page 1's lines (pdf_labs._layout_for); on a recognised page each layout is also
    shown the lines as scan_read reads them (stray marks read past, the headings matched through specks), so specks
    on the table's headings don't stop the report being known."""
    hits = pdf_labs._layout_for(pdf_labs._lines("\n".join(lines)))
    if hits or not ocr:
        return hits
    for lay in pdf_layouts.layouts():
        try:
            if lay.recognise(pdf_labs._lines("\n".join(scan_read._heading(scan_read.unstray(scan_read._flat(t))[0], lay)
                                                       for t in lines))):
                hits.append(lay)
        except Exception:   # weakened: a layout that can't read this page isn't a hit; the next one is tried
            continue
    return hits


def parse(files, scan=None):
    found = [(rel, path) for rel, path in files.items() if FILE.match(rel)]
    if len(files) != 1 or len(found) != 1:
        raise ValueError("A document's results are read from that document alone.")
    rel, path = found[0]
    took(rel)
    m = FILE.match(rel)
    doc, ext = m.group(1), m.group(2).lower()
    warnings, sources, marks = [], [], []
    if scan is None:
        if ext != "pdf":
            raise ValueError("A scanned picture is read by text recognition first.")
        try:
            pages = [pdf_labs._lines(t) for t in pdf_labs._pages(rel, path)]
        except ValueError as e:
            raise ValueError(str(e)) from None
        sources, marks = ["layer"] * len(pages), [None] * len(pages)
    else:
        pages = []
        for n, p in enumerate(scan["pages"], 1):
            sources.append(p.get("source"))
            marks.append(p.get("marks") if p.get("source") == "ocr" else None)
            if p.get("none"):
                warnings.append(_none_warning(n, p["none"]))
                pages.append([])
            else:
                pages.append(list(p["lines"]))
        k = len(pages)
        if scan.get("capped") == "pages":
            count = scan.get("count")
            warnings.append(f"Only the first {k} of its {count} pages were read." if count is not None
                            else f"Only its first {k} pages were read.")
        elif scan.get("capped") == "time":
            warnings.append(f"Reading stopped after {scan.get('minutes')} minutes, with {k} of its pages read.")
    if not any(str(t).strip() for p in pages for t in p):
        if scan is not None and any(p.get("none") == "off" for p in scan["pages"]):
            raise ValueError(NOT_READ["off"])
        raise ValueError("No words were read from it, so it has no results to show.")
    hits = _layouts_for(pages[0], sources[:1] == ["ocr"])
    if not hits:
        raise ValueError(f"It isn't a lab report layout Sanguity knows. It can read reports from {pdf_labs._labels()}.")
    if len(hits) != 1:
        labels = ", ".join(h.LABEL for h in hits)
        raise ValueError(f"It looks like more than one lab's layout ({labels}), so it wasn't read.")
    lay = hits[0]
    got = scan_read.read(pages, sources, marks, lay)
    warnings += pdf_labs._report_warnings(REL, lay, got["problems"], where="the document")
    if not got["rows"] and not got["unread"]:
        raise ValueError(f"It looks like a {lay.LABEL} report, but no results could be read from it.")
    meta = {k: v if len(v) <= scan_read.CELL_CHARS else "" for k, v in got["meta"].items()}   # one longer is none read
    scan = {"rows": got["rows"], "unread": got["unread"],
            "report": {"layout": lay.NAME, "provider": meta["provider"], "specimen": meta["specimen"]}}
    data, built = rebuild({**scan, "doc": doc})   # the server builds it again, the same way, from the scan alone
    return {"data": data, "warnings": warnings + built, "scan": scan}


# ------------------------------------------------------------------ the records, rebuilt from the scan and its decisions
DATE_NEEDED = "Enter the date these results were collected."


def layout(name):
    """The layout module of that NAME (pdf_layouts), or None."""
    return next((lay for lay in pdf_layouts.layouts() if lay.NAME == name), None)


def us_date(text):
    """A date typed as MM/DD/YYYY, as YYYY-MM-DD; None for anything else, or a day before 1900."""
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", text, re.ASCII) if isinstance(text, str) else None
    try:
        return datetime.date(int(m[3]), int(m[1]), int(m[2])).isoformat() if m and int(m[3]) >= 1900 else None
    except ValueError:
        return None


def rebuild(scan):
    """(data, warnings): the records of a scanned read built again from its scan alone (scanned lab results 3,
    preflight S3), with each decision applied (jobs.decide): pure, no file, no clock. scan: the held scan, {"rows",
    "unread", "report": {"layout" (NAME), "provider", "specimen"}, "doc"}, each item with its "state" where it has one.

    Every row but one "left out", as read, or with its "typed" value, flag, unit and range when "changed"; every line
    not read that was "added", with its typed name and the rest, collected on its typed "date" (MM/DD/YYYY, at noon)
    or else on the one time the rows were read with (ValueError DATE_NEEDED when that isn't one), in the section of
    the row printed before it on its page. The report's header "changed": its typed provider and specimen, and each
    day read moved to the one typed for it ("dates": {YYYY-MM-DD: MM/DD/YYYY}), the time read kept. Built by
    pdf_labs._build as parse builds it, each lab detail marked {"scan": {"doc"}}; a changed or added row's detail
    gains "fixed": {name: {"by": username, "was": [value, flag, unit, range] as read, or None for a line typed in}}.
    No character of a value is ever made here: each is one read or one typed."""
    rep = scan.get("report") or {}
    lay = layout(rep.get("layout"))
    if lay is None:
        raise ValueError("The report's layout isn't one Sanguity reads.")
    head = rep.get("typed") if rep.get("state") == "changed" and isinstance(rep.get("typed"), dict) else {}
    moved = head.get("dates") or {}

    def when(t):
        day = us_date(moved.get(t[:10]))
        return day + t[10:] if day else t
    meta = {k: head[k] if k in head else rep.get(k) or "" for k in ("provider", "specimen")}
    rows = scan.get("rows") or []
    read_at = sorted({when(r["t"]) for r in rows})
    items, fixed = [], []
    for r in rows:
        state = r.get("state")
        if state == "left out":
            continue
        got = r["typed"] if state == "changed" else r
        res = {"name": r["name"], "value": got["value"], "flag": got["flag"], "unit": got["unit"], "range": got["range"],
               "t": when(r["t"]), "panel": r["panel"]}
        items.append(((r["page"], r["line"]), res))
        if state == "changed":
            fixed.append((res, r.get("by"), [r["value"], r["flag"], r["unit"], r["range"]]))
    on_page = {}   # page -> ([its rows' lines], [their sections]), in line order
    for r in sorted(rows, key=lambda r: (r["page"], r["line"])):
        on_page.setdefault(r["page"], ([], []))[0].append(r["line"])
        on_page[r["page"]][1].append(r["panel"])
    for u in scan.get("unread") or []:
        if u.get("state") != "added":
            continue
        typed = u["typed"]
        day = us_date(typed.get("date"))
        if not day and len(read_at) != 1:
            raise ValueError(DATE_NEEDED)
        lines = on_page.get(u["page"]) or ([], [])
        k = bisect.bisect_left(lines[0], u["line"])   # the row printed before it on its page
        res = {"name": typed["name"], "value": typed["value"], "flag": typed["flag"], "unit": typed["unit"],
               "range": typed["range"], "t": day + "T12:00:00" if day else read_at[0], "panel": lines[1][k - 1] if k else ""}
        items.append(((u["page"], u["line"]), res))
        fixed.append((res, u.get("by"), None))
    items.sort(key=lambda x: x[0])   # in the report's order, a line typed in at its own place
    results = [res for _, res in items]
    # a specimen is one collection: the results of another time (a line typed in with a day of its own, a second date
    # read) are a report without it, keyed by their time (pdf_labs._hkey), never under the specimen's key twice
    read = {id(res) for _, res in items} - {id(res) for res, _, was in fixed if was is None}   # rows, not lines typed in
    times = collections.Counter(res["t"] for res in results if id(res) in read) or collections.Counter(res["t"] for res in results)
    main = min(times, key=lambda t: (-times[t], t)) if times else None
    reports = [{"rel": REL, "layout": lay, "results": [res for res in results if res["t"] == main or not meta["specimen"]],
                "meta": meta}]
    if meta["specimen"] and any(res["t"] != main for res in results):
        reports.append({"rel": REL, "layout": lay, "results": [res for res in results if res["t"] != main],
                        "meta": {**meta, "specimen": ""}})
    warnings = []
    data = pdf_labs._build(reports, warnings, document=False, scan={"doc": scan.get("doc")})
    at = collections.defaultdict(list)   # (order, when shown) -> its lab details
    for d in data["details"].values():
        if d.get("type") == "result":
            at[(d["order"], d["collected"])].append(d)
    for res, by, was in fixed:
        row = [res["name"], res["value"], res["unit"], res["range"], res["flag"]]
        for d in at[(res["panel"] or res["name"], pdf_labs._display(res["t"]))]:
            if row in d["rows"]:
                d.setdefault("fixed", {})[res["name"]] = {"by": by, "was": was}
    return data, warnings
