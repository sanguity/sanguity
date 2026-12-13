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
`{"data", "warnings", "scan": {"rows", "unread"}}`, the data built from every row as read. A text-layer page reads
exactly as the PDF importer reads it, its rows unmarked (but a glued flag) and no line listed.

Standard library only, like every importer.
"""
import re

from . import pdf_labs, pdf_layouts, scan_read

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
    report = {"rel": REL, "layout": lay, "results": got["results"], "meta": got["meta"],
              "digest": pdf_labs._sha16(path)}
    data = pdf_labs._build([report], warnings, document=False, scan={"doc": doc})
    return {"data": data, "warnings": warnings, "scan": {"rows": got["rows"], "unread": got["unread"]}}
