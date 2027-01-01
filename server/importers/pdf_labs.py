"""PDF lab reports (Quest, Labcorp): the results printed in a lab's patient report, read from the PDF's text.

Patient portals of the big reference labs give results as PDFs, so for many people a PDF is the only copy they have.
The text of each page is extracted (no OCR: a scanned report with no text layer is refused), and a layout template
(`pdf_layouts/`, one small module per lab) recognises the report and reads each line of its results table: test
name, value, flag, unit and reference range, plus the collection date, ordering provider and specimen number above
the table. A line in the table that the template doesn't read is a warning naming its page and line, never a
guessed value, and a PDF no template recognises is refused.

detect() takes an upload of PDFs only, so a document that came with another export (a C-CDA's or FHIR bundle's
attachment, a portal's documents folder) is left to that export's importer. Where no importer recognises an upload and
one of its PDFs is a report a layout recognises (any_beside), the PDFs are read and the other files left.

PDFs are hostile input: each is read by pypdf in a separate Python process, with a byte and page cap, a time limit,
and (where the system allows) a memory limit. Nothing is rendered and nothing in the file is run. One handed over as a
span of an open file (common.Handed) is read in this process, with the same caps but for memory, which is its reader's to
limit, and its time looked at between pages.

Records: per report, one `document` event with the PDF itself (left out when built for a scanned read, whose lab
details carry `"scan": {"doc": <the document's id>}` instead); one hidden `labitem` per panel (or lone test) with
the panel's rows; one `lab` event per collection day; a `labs` series per test. Keys: "pdf-labs:<layout>:<specimen
number>|<panel lower case>" for a labitem (a hash of layout, collection time and panel when the report shows no
specimen number), "pdf-labs:labday:<YYYY-MM-DD>" for a day, "pdf-labs:file:<16 hex of the file's SHA-256>" for the
document, and "loinc:<code>" or "pdf-labs:<test lower case>|<unit>" for a series.
"""
import collections, hashlib, io, json, logging, os, re, subprocess, sys, time, weakref
from datetime import datetime

from . import pdf_layouts
from .common import (Check, Handed, NotRead, canonical_lab, comparator, kept_flag, lab_day_sub, lab_day_title, loinc_of, opened, range_part, range_text, series_name,
                     took, value_number, whose)

NAME = "pdf-labs"
LABEL = "Lab report PDF (Quest, Labcorp)"

MAX_BYTES = 20 * 1024 * 1024   # a lab report is a few hundred KB
MAX_PAGES = 40                 # ... and a few pages
MAX_PAGE_CHARS = 200_000       # text kept per page
TIMEOUT = 30                   # seconds to read one PDF
DETECT_TIMEOUT = 10            # seconds to read page 1 when detecting
DETECT_PDFS = 3                # ... and how many PDFs are looked at
BESIDE_PDFS = 20               # among other files (any_beside), how many PDFs are looked at for a known report...
BESIDE_SECONDS = 30            # ... and for how long in all
MEMORY = 768 * 1024 * 1024     # address-space limit of the reading process, where the system has one
JUNK = re.compile(r"(?:^|/)(?:__MACOSX/|\.[^/]*$|Thumbs\.db$|desktop\.ini$)", re.I)

# Runs in its own process (python -I -B: no user site, environment or current directory on the path, no .pyc written).
# Prints JSON:
# {"count": pages, "pages": [text or null per page read]} or {"error": "encrypted" | "pages" | "unreadable" | "nopypdf"}.
_READER = r"""
import json, sys
try:
    import ctypes, signal
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG: gone with what started it (#1186), its time limit too
except Exception:
    pass
try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (int(sys.argv[4]), int(sys.argv[4])))
except Exception:
    pass
try:
    import pypdf
except ImportError:
    print(json.dumps({"error": "nopypdf"})); sys.exit(0)
import logging
logging.disable(logging.CRITICAL)
path, max_pages, read, max_chars = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[5])
try:
    r = pypdf.PdfReader(path)
    if r.is_encrypted and not r.decrypt(""):
        print(json.dumps({"error": "encrypted"})); sys.exit(0)
    n = len(r.pages)
    if n > max_pages:
        print(json.dumps({"error": "pages", "count": n})); sys.exit(0)
    pages = []
    for i in range(min(n, read)):
        try:
            pages.append((r.pages[i].extract_text(extraction_mode="layout") or "")[:max_chars])
        except Exception:
            pages.append(None)
    print(json.dumps({"count": n, "pages": pages}))
except Exception:
    print(json.dumps({"error": "unreadable"}))
"""

_cache = collections.OrderedDict()   # (path, size, mtime, pages read) -> pages, so parse doesn't read page 1 twice
_kept = weakref.WeakKeyDictionary()   # the same for one handed over: {Handed: {(pages read, MAX_PAGES): pages}}, gone with it


class _NotRead(ValueError):
    """A PDF that couldn't be read at all (scanned, encrypted, too big...): the message says why."""


def _pages(rel, path, read=None, timeout=None):
    """The text of the first `read` pages of a PDF (all of them by default), as a list (None for a page that
    couldn't be read). Raises _NotRead with the reason when the PDF can't be read at all."""
    how = _from_span if isinstance(path, Handed) else _from_path
    return how(rel, path, read or MAX_PAGES, timeout or TIMEOUT)


def _too_big(rel):
    return _NotRead(f"{rel} is larger than {MAX_BYTES // (1024 * 1024)} MB, which is too big for a lab report.")


def _too_slow(rel, timeout):
    return _NotRead(f"{rel} took more than {timeout} seconds to read, so it was left out.")


def _from_path(rel, path, read, timeout):
    try:
        st = os.stat(path)
    except OSError:
        raise _NotRead(f"{rel} couldn't be opened.") from None
    if st.st_size > MAX_BYTES:
        raise _too_big(rel)
    key = (path, st.st_size, st.st_mtime_ns, read, MAX_PAGES)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    try:
        p = subprocess.run([sys.executable, "-I", "-B", "-c", _READER, path, str(MAX_PAGES), str(read), str(MEMORY),
                            str(MAX_PAGE_CHARS)], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = json.loads(p.stdout.decode("utf-8", "replace") or "{}")
    except subprocess.TimeoutExpired:
        raise _too_slow(rel, timeout) from None
    except ValueError:
        out = {"error": "unreadable"}
    pages = _cache[key] = _text_of(rel, out)
    while len(_cache) > 16:
        _cache.popitem(last=False)
    return pages


_spent = time.thread_time   # this thread's work, not the clock: a phone may pause the app halfway through a file


def _from_span(rel, file, read, timeout):
    kept, key = _kept.setdefault(file, {}), (read, MAX_PAGES)
    if key not in kept:
        if file.size > MAX_BYTES:
            raise _too_big(rel)
        with file.open() as f:   # whole, before pypdf, which passes over errors: a file that can't be read isn't a damaged PDF
            raw = f.read()
        kept[key] = _text_of(rel, _read_here(rel, raw, read, timeout))
    return kept[key]


def _read_here(rel, raw, read, timeout):
    """What _READER prints, for a PDF's bytes, read in this process. Raises _NotRead past the time limit."""
    try:
        import pypdf
    except ImportError:
        return {"error": "nopypdf"}
    logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)   # its warnings can quote the file
    end = _spent() + timeout
    try:
        r = pypdf.PdfReader(io.BytesIO(raw))
        if r.is_encrypted and not r.decrypt(""):
            return {"error": "encrypted"}
        n = len(r.pages)
        if n > MAX_PAGES:
            return {"error": "pages", "count": n}
        pages = []
        for i in range(min(n, read)):
            if _spent() > end:
                break
            try:
                pages.append((r.pages[i].extract_text(extraction_mode="layout") or "")[:MAX_PAGE_CHARS])
            except Exception:   # weakened: as in _READER, a page pypdf can't read is said by its number and the others kept
                pages.append(None)
    except Exception:   # weakened: as in _READER, whatever pypdf raises on a damaged or crafted PDF, the file is refused
        return {"error": "unreadable"}
    if _spent() > end:
        raise _too_slow(rel, timeout)
    return {"count": n, "pages": pages}


def _text_of(rel, out):
    """The pages of what _READER or _read_here says of a PDF, or _NotRead with why there are none."""
    err = out.get("error") or ("unreadable" if not isinstance(out.get("pages"), list) else None)
    if err == "nopypdf":
        raise _NotRead("Reading PDFs needs the pypdf package, which isn't installed on this server.")
    if err == "encrypted":
        raise _NotRead(f"{rel} is password-protected. Save a copy without the password and upload that.")
    if err == "pages":
        raise _NotRead(f"{rel} has {out.get('count')} pages; lab reports of more than {MAX_PAGES} pages aren't read.")
    if err:
        raise _NotRead(f"{rel} isn't a PDF that can be read (it may be damaged).")
    return out["pages"]


def _lines(text):
    """The page's non-blank lines, right-trimmed."""
    return [line.rstrip() for line in (text or "").replace("\r", "").split("\n") if line.strip()]


def _pdfs(files):
    """[(rel, path)] of the upload's PDFs, sorted; None when the upload holds anything other than PDFs."""
    out = []
    for rel, path in sorted(files.items()):
        if JUNK.search(rel):
            continue
        if not rel.lower().endswith(".pdf"):
            return None
        out.append((rel, path))
    return out


def alone(files):
    """The PDFs of an upload that may hold other files too: what parse() reads of it. The upload itself where that's all it holds."""
    out = {rel: path for rel, path in files.items() if rel.lower().endswith(".pdf")}
    return files if _pdfs(files) is not None else out


def any_known(files, most=None, seconds=None):
    """Whether a layout recognises the first page of any of the PDFs (of the first `most`, looking for at most
    `seconds` in all), whatever else is among the files."""
    end = None if seconds is None else time.monotonic() + seconds
    for rel, path in (_pdfs(alone(files)) or [])[:most]:
        timeout = DETECT_TIMEOUT if end is None else min(DETECT_TIMEOUT, end - time.monotonic())
        if timeout <= 0:
            break
        try:
            if _is_pdf(path) and len(_layout_for(_lines((_pages(rel, path, read=1, timeout=timeout) or [""])[0] or ""))) == 1:
                return True
        except ValueError:
            continue
    return False


def any_beside(files):
    """(importers.read) Whether to read the PDFs of an upload no importer recognises. A phone looks at all of them. A
    server looks at the first BESIDE_PDFS by name for BESIDE_SECONDS, and not where a spreadsheet is among the files."""
    from .. import config
    if config.PHONE:
        return any_known(files)
    if any(r.lower().endswith((".csv", ".tsv")) and not JUNK.search(r) for r in files):
        return False
    return any_known(files, BESIDE_PDFS, BESIDE_SECONDS)


def _is_pdf(path):
    try:
        with opened(path) as f:
            return b"%PDF-" in f.read(1024)
    except OSError:
        return False


def _layout_for(lines):
    """The layouts that recognise page 1's lines: a report is read only when exactly one does."""
    hits = []
    for lay in pdf_layouts.layouts():
        try:
            if lay.recognise(lines):
                hits.append(lay)
        except Exception:
            continue
    return hits


# ------------------------------------------------------------------ detect
def reads(files):
    """(importers.unread) Every PDF, in an upload of PDFs alone: parse() reads each, or says why not."""
    return {rel for rel, _ in _pdfs(files) or []}


def detect(files):
    """0.9 for an upload of PDFs whose first page a layout recognises; 0.3 for any other upload of PDFs only, so an
    unrecognised or scanned report gets this importer's explanation rather than "nothing matched"; 0 otherwise."""
    pdfs = _pdfs(files)
    if not pdfs or not all(_is_pdf(p) for _, p in pdfs):
        return 0.0
    for rel, path in pdfs[:DETECT_PDFS]:
        try:
            pages = _pages(rel, path, read=1, timeout=DETECT_TIMEOUT)
        except ValueError:
            continue
        if pages and len(_layout_for(_lines(pages[0]))) == 1:
            return 0.9
    return 0.3


# ------------------------------------------------------------------ reading one report
_TZ = {"EST": "-05:00", "EDT": "-04:00", "CST": "-06:00", "CDT": "-05:00", "MST": "-07:00", "MDT": "-06:00",
       "PST": "-08:00", "PDT": "-07:00"}


def _when(m):
    """ISO time from a COLLECTED match: date MM/DD/YYYY, optional time, AM/PM and US time zone; noon for a date."""
    mo, d, y = (int(x) for x in m.group("date").split("/"))
    try:
        datetime(y, mo, d)
    except ValueError:
        return None
    t = m.groupdict().get("time")
    if not t:
        return f"{y:04d}-{mo:02d}-{d:02d}T12:00:00"
    h, mi = (int(x) for x in t.split(":"))
    ap = (m.groupdict().get("ampm") or "").upper()
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "PM" else 0)
    if h > 23 or mi > 59:
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:00" + _TZ.get((m.groupdict().get("tz") or "").upper(), "")


def _superseded(reports):
    """The results a later report of the same specimen gives another value (a corrected report beside the original), as
    {id(result): the result that replaces it}: by when each report says it was reported; where that isn't said, or is
    the same, none is."""
    of = collections.defaultdict(list)
    for rep in reports:
        for r in rep["results"]:
            if r.get("reported") and (r.get("specimen") or rep["meta"]["specimen"]):
                of[(rep["layout"].NAME, r.get("specimen") or rep["meta"]["specimen"], r["t"], r["panel"].lower(), r["name"].lower())].append(r)
    out = {}
    for rs in of.values():
        last = max(rs, key=lambda r: r["reported"])
        out.update({id(r): last for r in rs if r["reported"][:16] < last["reported"][:16] and (r["value"], r["unit"]) != (last["value"], last["unit"])})
    return out


# a report's status, on a line of its own among the results
_STATUS = re.compile(r"(?:Report )?Status:\s*(\w+)|(\w+) Report", re.I)
_STATUSES = {"final": "Final", "preliminary": "Preliminary", "partial": "Partial", "corrected": "Corrected", "amended": "Amended"}
_CHANGED = ("Corrected", "Amended")
_IS = "(?:" + "|".join(_STATUSES) + ")"
_REPORT = r"(?:lab(?:oratory)? )?report"
_DATED = (r"(?: issued| dated?)?:?(?: (?:#|no\.? )?\d{1,4}(?:[/.-]\d{1,4}){0,2}"   # "03/16/2026", "Issued 03/16/2026 10:30 AM EST", "#2"
          r"(?:,? \d\d?:\d\d(?::\d\d)?)?(?: ?[AP]M)?(?: ?[ECMP][SD]T)?)?")
# where a header says the report's own status: after "status", or as all a cell (they're parted by "|" here) says before a
# comma, a dash or its end: "CORRECTED REPORT 03/16/2026", "PRELIMINARY - not all tests complete", "This report has been corrected"
_SAYS_STATUS = re.compile(rf"(?:\breport |(?:^|\|)[*\-: ]*)status[ :|-]*({_IS}(?:[ ,/&(-]+{_IS})*)\b"
                          rf"|(?:^|\|)[*\-: ]*(?:(?:this is an? )?({_IS}(?:(?: {_REPORT})?[ ,/&-]+{_IS})*)(?: (?:{_REPORT}|results?|copy){_DATED})?"
                          rf"|(?:this )?{_REPORT}(?: is| has been)?:? ({_IS}){_DATED})[* ]*(?=$|[|(,;:.-])", re.I)


def _status(line):
    """The status a report's header gives the report on a line, or None: "Report Status: Corrected", "** PRELIMINARY
    REPORT **", "PRELIMINARY" alone. The first it gives, but corrected or amended before all ("CORRECTED FINAL"). Never a
    word in a sentence about other reports or results ("This report supersedes any preliminary report")."""
    found = _SAYS_STATUS.findall("|".join(re.split(r"\s{2,}", line.strip())))
    said = [_STATUSES[w] for of in found for w in re.findall(r"\w+", " ".join(of).lower()) if w in _STATUSES]
    return next((s for s in said if s in _CHANGED), said[0] if said else None)


def _name_begun(line, name, lay):
    """Whether a line alone in its row, not read, is the start of the test name printed under it, so the name read is only
    its end: it's cut at a slash, or the two together are a listed lab that the name read isn't ("NON HDL" over
    "CHOLESTEROL"). Any other line may be a comment on the result under it ("VERIFIED BY REPEAT ANALYSIS"), which is kept."""
    if len(line) > 60 or not lay.PANEL.fullmatch(line):
        return False
    return line.endswith("/") or any(canonical_lab(f"{line}{gap}{name}") not in (None, canonical_lab(name)) for gap in (" ", ""))


def _read_report(rel, pages, lay, at=None, seen=None, heading=None, owns=None):
    """(results, meta, problems) for one report. problems: {"unmatched": ["page 1 line 14", ...], "undated": n,
    "unreadable_pages": [n, ...]}.

    For a scanned read (scan_read): with `at` a list, each result appended also appends its (page, line); with `seen`
    a list, each panel heading taken appends ("panel", page, line), each result left out for want of a date
    ("undated", page, line), each heading `heading(page, text)` refused ("heading", page, line), and each line outside
    the table, other than the headings and an END line: ("above", page, line) before the page's first headings and
    ("outside", page, line) after an END line; and each line not read at the panels' level ("loose", page, line). A
    refused heading names no panel: the rows after it keep the panel before it.

    With `owns` a list (a PDF's own text), each result appended also appends what its own report's header says:
    {"provider", "specimen", "reported", "status"}; a second report's rows never take the first's collection time."""
    results, meta = [], {"provider": "", "specimen": ""}
    unmatched, undated, bad_pages, untabled = [], 0, [], []
    collected, panel = None, ""
    # what the report being read says of itself: a PDF may hold several (meta is the first's)
    own = {**meta, "reported": "", "status": ""}
    for p, text in enumerate(pages, 1):
        if text is None:
            bad_pages.append(p)
            continue
        in_table, header_indent, headed, dated, begun, top = False, 0, False, False, "", {}   # top: what this page's header says
        sure = 0   # how plainly it says its status: corrected or amended, then "Report Status: ...", then a final heading, then any other
        if not any(lay.HEADER.match(line) for line in _lines(text)):   # (True: it may hold results)
            untabled.append((p, not text.strip() or any(lay.row(re.split(r"\s{2,}", line.strip())) for line in _lines(text))))
        for n, line in enumerate(_lines(text), 1):
            stripped = line.strip()
            indent = len(line) - len(line.lstrip())
            if not in_table:
                m = lay.COLLECTED.search(line)
                if m:
                    collected, dated = _when(m) or (None if owns is not None and own["specimen"] != meta["specimen"] else collected), True
                for field, rx in (("provider", getattr(lay, "PROVIDER", None)), ("specimen", getattr(lay, "SPECIMEN", None))):
                    m = rx and rx.search(line)
                    if not m:
                        continue
                    got = m.group(1).strip()
                    if field == "specimen" and own[field] and got != own[field]:   # another report starts: nothing of the one before
                        own.update({"provider": "", "reported": "", "status": "", **top})
                        collected = collected if dated or owns is None else None   # (a scan's number may be a misreading)
                    top[field], meta[field] = got, meta[field] or got
                    own.update(top)
                if said := _status(line):
                    how = 3 if said in _CHANGED else 2 if "status" in line.lower() else 1 if said == "Final" else 0
                    if how >= sure:
                        top["status"], sure = said, how
                m = getattr(lay, "REPORTED", None) and lay.REPORTED.search(line)
                if m:
                    top["reported"] = _when(m) or ""
                own.update(top)
                if lay.HEADER.match(line):
                    in_table, header_indent, headed = True, indent, True
                elif seen is not None:
                    seen.append(("outside" if headed else "above", p, n))
                continue
            end = getattr(lay, "END", None)
            if end and end.search(line):
                in_table = False
                continue
            if lay.HEADER.match(line) or any(rx.search(line) for rx in getattr(lay, "IGNORE", [])):
                continue
            if owns is not None and _status(line) and _STATUS.fullmatch(stripped):
                own["status"] = _status(line)
                continue
            cells = re.split(r"\s{2,}", stripped)
            r, over, begun = lay.row(cells), begun, ""
            if r and over and _name_begun(over, r["name"], lay):
                unmatched.append((p, n, stripped))
                continue
            if r:
                if not collected:
                    undated += 1
                    if seen is not None:
                        seen.append(("undated", p, n))
                    continue
                if indent <= header_indent + 1:   # a lone test, printed at the panels' level: its own order
                    panel = ""
                results.append({**r, "t": collected, "panel": panel})
                if owns is not None:
                    owns.append(dict(own))
                if at is not None:
                    at.append((p, n))
            elif len(cells) == 1 and indent <= header_indent + 1 and lay.PANEL.fullmatch(stripped):
                if heading is not None and not heading(p, stripped):
                    if seen is not None:
                        seen.append(("heading", p, n))
                    continue
                panel = stripped
                if seen is not None:
                    seen.append(("panel", p, n))
            else:
                unmatched.append((p, n, stripped))
                begun = stripped if len(cells) == 1 else ""
                if seen is not None and indent <= header_indent + 1:
                    seen.append(("loose", p, n))
    return results, meta, {"unmatched": unmatched, "undated": undated, "bad_pages": bad_pages, "untabled": untabled}


def _quote(s):
    s = " ".join(s.split())
    return '"' + (s if len(s) <= 60 else s[:57] + "...") + '"'


def _report_warnings(rel, lay, problems, where="the PDF"):
    out = []
    um = problems["unmatched"]
    if um:
        shown = ", ".join(f"page {p} line {n} ({_quote(s)})" for p, n, s in um[:5]) + \
            (f" and {len(um) - 5} more" if len(um) > 5 else "")
        out.append(f"{rel}: {len(um)} line{'s' if len(um) != 1 else ''} in the results table didn't match the "
                   f"{lay.LABEL} layout and {'were' if len(um) != 1 else 'was'} left out: {shown}. Check them in {where}.")
    if problems["undated"]:
        out.append(f"{rel}: {problems['undated']} result{'s' if problems['undated'] != 1 else ''} came before any "
                   f"collection date and {'were' if problems['undated'] != 1 else 'was'} left out.")
    if problems["bad_pages"]:
        out.append(f"{rel}: page{'s' if len(problems['bad_pages']) != 1 else ''} "
                   f"{', '.join(map(str, problems['bad_pages']))} couldn't be read and {'were' if len(problems['bad_pages']) != 1 else 'was'} left out.")
    return out


def _sha16(path):
    h = hashlib.sha256()
    with opened(path) as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _hkey(*fields):
    return NAME + ":h:" + hashlib.sha256("\x1f".join(str(f).strip().lower() for f in fields).encode()).hexdigest()[:16]


def _labels():
    return ", ".join(lay.LABEL for lay in pdf_layouts.layouts())


def _phone():
    config = sys.modules.get("server.config")   # (as common.LeftOut has it)
    return bool(config and config.PHONE)


class _NoReport(str):
    """_refusal's words: the PDF opens and has text or pages, and just isn't a report that's known."""


def _refusal(rel, pages):
    """Why a PDF was refused: no text at all (a scan), or a layout no template knows."""
    if not any((t or "").strip() for t in pages):
        if _phone():
            return f"{rel} has no text in it: it looks like a scan or a photo of a report, and Sanguity reads results only from a PDF with text."
        return (f"{rel} has no text in it: it looks like a scan or a photo of a report. Upload files can't read scanned reports yet: "
                f"add it as a document and choose “Read lab results from this…” in it, download the report from the lab's patient portal "
                f"as a PDF, or type the results in.")
    return (f"{rel} isn't a lab report layout Sanguity knows. It can read reports from {_labels()}. If yours is from "
            f"one of those labs, its layout may have changed: please open an issue with an anonymised sample.")


_PATIENT = re.compile(r"^[ \t]*Patient(?: Name)?:[ \t]*(\S.*?)(?:\s{2,}|\s*\bDOB:|$)", re.I | re.M)
_PATIENT_UNDER = re.compile(r"^[ \t]*Patient Information\b[^\n]*\n[ \t]*(\S[^\n]*?)(?:\s{2,}|$)", re.I | re.M)   # Quest's first page
_DOB = re.compile(r"\bDOB:\s*(\d{2})/(\d{2})/(\d{4})", re.I | re.ASCII)


def _whose(pages):
    """Notes whose reports it says they are (common.whose): each name printed as the patient's, with the birth date nearest
    after it (before it, where the file names one alone). A name isn't one word nor starts small ("Patient: fasting")."""
    text = "\n".join("\n".join(_lines(p)) for p in pages if p)
    name = lambda m: len(m[1].split()) > 1 and not m[1][0].islower()   # noqa: E731
    found = [m for m in _PATIENT.finditer(text) if name(m)] or [m for m in _PATIENT_UNDER.finditer(text) if name(m)]
    births = list(_DOB.finditer(text))
    date = lambda b: f"{b[3]}-{b[1]}-{b[2]}" if b else ""   # noqa: E731
    if not found:
        whose("", date(births[0]) if births else "")
    for m, then in zip(found, [*found[1:], None]):
        born = next((b for b in births if b.start() >= m.end(1) and (then is None or b.start() < then.start())), None)
        whose(m[1], date(born or (births[0] if births and len(found) == 1 else None)))


# ------------------------------------------------------------------ parse
def parse(files):
    """Results from every lab report PDF in the upload. Raises ValueError when none can be read."""
    pdfs = _pdfs(files)
    if pdfs is None:
        raise ValueError("Lab report PDFs are read on their own: upload the PDFs without the other files.")
    if not pdfs:
        raise ValueError("The upload has no PDF in it.")
    warnings, refused, reports, seen = [], [], [], {}
    for rel, path in pdfs:
        try:
            if not _is_pdf(path):
                raise _NotRead(f"{rel} isn't a PDF, whatever its name says.")
            pages = _pages(rel, path)
        except ValueError as e:
            refused.append((rel, str(e)))
            continue
        hits = _layout_for(_lines(pages[0] if pages else ""))
        if len(hits) != 1:
            refused.append((rel, _NoReport(_refusal(rel, pages)) if not hits else
                            f"{rel} looks like more than one lab's layout ({', '.join(h.LABEL for h in hits)}), so it wasn't read."))
            continue
        lay = hits[0]
        digest = _sha16(path)
        if digest in seen:
            warnings.append(f"{rel} is the same file as {seen[digest]} and was read once.")
            took(rel)
            continue
        seen[digest] = rel
        owns = []
        results, meta, problems = _read_report(rel, pages, lay, owns=owns)
        results = [{**r, **own} for r, own in zip(results, owns)]
        warnings += _report_warnings(rel, lay, problems)
        for may in (True, False) if results else ():
            ps = [str(p) for p, m in problems["untabled"] if m == may]
            if ps:
                many = len(ps) != 1
                said = (f"{rel}: page{'s' if many else ''} {', '.join(ps[:-1]) + ' and ' if many else ''}{ps[-1]}: no results table was read on "
                        f"{'them' if many else 'it'}")
                warnings.append(Check(f"{said}, so any results there were left out. Check {'them' if many else 'it'} in the PDF.") if may else said + ".")
        if not results:
            refused.append((rel, f"{rel} looks like a {lay.LABEL} report, but no results could be read from it."
                            + ("" if problems["unmatched"] or problems["undated"] else " It has no collection date or results table.")))
            continue
        _whose(pages)
        reports.append({"rel": rel, "layout": lay, "results": results, "meta": meta, "digest": digest})
        took(rel)
    if not reports:
        raise ValueError(" ".join(r for _, r in refused))
    # (on a phone one that just holds no results is told what can be done with it instead: importers.left_over)
    warnings = [NotRead(f"Not read: {r}", rel, why=not isinstance(r, _NoReport)) if _phone() else f"Not read: {r}" for rel, r in refused] + warnings
    return {"data": _build(reports, warnings), "warnings": warnings}


def _display(t):
    return t[:10] if t[10:19] == "T12:00:00" and len(t) == 19 else t[:16].replace("T", " ")


def _unit_key(u):
    return (u or "").strip().lower().replace(" ", "").replace("µ", "u").replace("μ", "u")


def _build(reports, warnings, document=True, scan=None):
    """document=False leaves out each report's `document` event; scan, a dict, is copied into each lab detail."""
    events, details = [], {}

    def add(t, kind, title, sub, detail, **extra):
        e = {"id": len(events) + 1, "t": t, "k": kind, "title": title, "sub": sub}
        e.update({k: v for k, v in extra.items() if v not in (None, "", [], 0)})
        if detail is not None:
            details[e["id"]] = detail
        events.append(e)
        return e["id"]

    # results across reports, each once: the same result in two reports of one specimen (a corrected copy) is one
    rows, dupes, seen = [], 0, set()
    late = _superseded(reports)
    if late:
        said = [f"{r['name']} {r['value']} ({late[id(r)]['value']} in the report of {late[id(r)]['reported'][:10]})"
                for rep in reports for r in rep["results"] if id(r) in late]
        warnings.append(Check(f"Left out {len(said)} result{'s' if len(said) != 1 else ''} that a later report of the same specimen gives another value: "
                              + ", ".join(said[:5]) + (f" and {len(said) - 5} more" if len(said) > 5 else "") + "."))
    for rep in reports:
        for r in rep["results"]:
            if id(r) in late:
                continue
            ident = (rep["layout"].NAME, r["t"], r["panel"].lower(), r["name"].lower(), r["value"], r["unit"])
            if ident in seen:
                dupes += 1
                continue
            seen.add(ident)
            # its value by the one reader of a number and its range cell by the one parser of a range as text (#850),
            # each with the decimal mark its layout says its lab writes (Quest's and Labcorp's points: "1,250" is 1250,
            # "0,500" isn't read), else as a report that doesn't say (#870: _number, its own, read "0,500" as 500)
            mark = getattr(rep["layout"], "DECIMAL_COMMA", None)
            x = value_number(r["value"], mark)
            lo, hi, edge = range_text(r["range"], mark, whole=True)
            # the point's flag by the one rule (common.report_flag, #817): H or L as printed; a printed "A", "Abnormal"
            # or "Critical" by the range, else kept "A"; none printed, the range's. The row keeps the flag as printed
            rows.append({**rep["meta"], **r, "rep": rep, "x": x, "lo": lo, "hi": hi, "edge": edge,
                         "dir": kept_flag(r["flag"], x, lo, hi, comparator(r["value"]), edge)})
    if dupes:
        warnings.append(f"Left out {dupes} result{'s' if dupes != 1 else ''} that appeared twice (same test, time and value).")
    kept = {"value": lambda n: f"{n} value{'s' if n != 1 else ''} couldn't be read as a number, so {'they were' if n != 1 else 'it was'} "
                               "kept as text, not charted",
            "range": lambda n: f"{n} range{'s' if n != 1 else ''} couldn't be read, so {'they aren' if n != 1 else 'it isn'}'t used for the flag"}
    for rep in reports:   # a value or a range printed with numbers that can't be read ("0,500" from a lab that writes
        # decimal points, "1,250" where that isn't known), as a spreadsheet's warnings say it (#859, #870)
        for part, unread in (("value", [(r["name"], r["value"]) for r in rows if r["rep"] is rep and r["x"] is None and pdf_layouts.is_number(r["value"])]),
                             ("range", [(r["name"], r["range"]) for r in rows if r["rep"] is rep and r["lo"] is None and r["hi"] is None
                                        and range_part(r["range"])[0]])):
            if unread:
                warnings.append(f"{rep['rel']}: {kept[part](len(unread))}: " + ", ".join(f"{n} ({v!r})" for n, v in unread[:5])
                                + (f" and {len(unread) - 5} more" if len(unread) > 5 else "") + ".")

    for rep in (reports if document else []):   # the report itself, to open beside its results
        ts = sorted(r["t"] for r in rows if r["rep"] is rep)
        lay = rep["layout"]
        add(ts[0] if ts else rep["results"][0]["t"], "document", f"{lay.LABEL} lab report", rep["meta"]["provider"] or lay.LABEL,
            {"type": "file", "url": rep["rel"], "ext": "pdf"}, key=f"{NAME}:file:{rep['digest']}", src=lay.SOURCE)

    groups = collections.OrderedDict()   # (layout, specimen, time, panel) -> rows: one labitem each
    for r in sorted(rows, key=lambda r: (r["t"], r["rep"]["layout"].NAME, (r["panel"] or r["name"]).lower())):
        rep = r["rep"]
        groups.setdefault((rep["layout"].NAME, r["specimen"], r["t"], r["panel"] or r["name"]), []).append(r)
    days, used, own = collections.OrderedDict(), set(), {(g[0], g[1], g[3].lower()) for g in groups}
    for (lay_name, specimen, t, order), rs in groups.items():
        rep = rs[0]["rep"]
        lay, provider = rep["layout"], next((r["provider"] for r in rs if r["provider"]), "")
        # a second report's panel in one PDF keeps the key it had when all were taken for the first's, so a file added before
        # is found as here; its own specimen's where the first report has that panel too
        first = rep["meta"]["specimen"]
        keyed = specimen if (lay_name, first, order.lower()) in own or f"{NAME}:{lay_name}:{first}|{order.lower()}" in used else first
        key = f"{NAME}:{lay_name}:{keyed}|{order.lower()}" if specimen else _hkey(lay_name, t, order)
        if key in used:   # one specimen number at two times
            key = f"{key}|{t}|{order}"
        used.add(key)
        det = {"type": "result", "order": order, "name": order, "collected": _display(t), "provider": provider or None,
               "lab": lay.LABEL, "specimen": specimen or None, "status": next((r["status"] for r in rs if r.get("status") not in (None, "", "Final")), "Final"), "dx": [],
               "rows": [[r["name"], r["value"], r["unit"], r["range"], r["flag"]] for r in rs],
               "report": [], "comments": [], "src": lay.SOURCE}
        if scan is not None:
            det["scan"] = dict(scan)
        sub = " · ".join(x for x in (lay.LABEL, provider) if x)
        eid = add(t, "labitem", order, sub, det, key=key, abn=sum(1 for r in rs if r["flag"]), hidden=1, src=lay.SOURCE)
        days.setdefault(t[:10], []).append((eid, rs))
    for day, items in days.items():
        ids = [eid for eid, _ in items]
        rs = [r for _, group in items for r in group]
        orders = sorted({ev["title"] for ev in events if ev["id"] in ids})
        tags = sorted({r["rep"]["layout"].SOURCE for r in rs})
        add(min(r["t"] for r in rs), "lab", lab_day_title(len(rs)), lab_day_sub(orders),
            {"type": "labday", "ids": ids, **({"scan": dict(scan)} if scan is not None else {})}, key=f"{NAME}:labday:{day}", abn=sum(1 for r in rs if r["flag"]),
            src=tags[0] if len(tags) == 1 else None)

    # series: the canonical name when lab-aliases.json knows the test, else the name as printed; a test reported in
    # two units gets a second series named with its unit
    spelling = {}   # a name lab-aliases.json doesn't know, in any letter case, is one series ("LDL" and "Ldl")
    for r in sorted(rows, key=lambda r: (r["t"], r["name"])):
        spelling.setdefault(r["name"].lower(), r["name"])
    # (a listed lab's name in a urinalysis, or another panel of what isn't blood, is told apart: common.series_name)
    base = {(r["name"], r["panel"]): series_name(r["name"], None, r["panel"]) if canonical_lab(r["name"]) else spelling[r["name"].lower()] for r in rows}
    units = collections.defaultdict(collections.Counter)
    for r in rows:
        if r["x"] is not None:
            units[base[(r["name"], r["panel"])]][_unit_key(r["unit"])] += 1
    series = collections.OrderedDict()
    for r in sorted(rows, key=lambda r: (r["t"], r["name"].lower())):
        b = base[(r["name"], r["panel"])]
        c = units.get(b)
        main = c.most_common(1)[0][0] if c else _unit_key(r["unit"])
        u = _unit_key(r["unit"])
        split = bool(c) and len(c) > 1
        name = b if r["x"] is None or u == main else f"{b} ({r['unit'] or 'no unit'})"
        s = series.setdefault(name, {"base": b, "unit": r["unit"] if r["x"] is not None else "", "unitk": u, "split": split,
                                     "pts": [], "txt": [], "panels": collections.Counter()})
        if r["x"] is not None:
            if not s["unit"]:
                s["unit"], s["unitk"] = r["unit"], u
            s["pts"].append([r["t"], r["x"], r["lo"], r["hi"], r["dir"], r["value"], r["rep"]["layout"].SOURCE] + ([r["edge"]] if r["edge"] else []))
        else:
            s["txt"].append([r["t"], r["value"]])
        s["panels"][r["panel"]] += 1
    labs = []
    for name, s in series.items():
        code = loinc_of(s["base"]) if canonical_lab(s["base"]) else None
        if code:
            key = f"loinc:{code}" + (f"|{s['unit'].strip()}" if s["split"] else "")
        else:
            key = f"{NAME}:{' '.join(name.split()).lower()}|{s['unit'].strip()}"
        lab = {"name": name, "key": key, "unit": s["unit"], "panel": s["panels"].most_common(1)[0][0],
               "n": len(s["pts"]), "pts": sorted(s["pts"], key=lambda p: (p[0], p[1])), "txt": sorted(s["txt"])}
        if code:
            lab["loinc"] = code
        labs.append(lab)
    labs.sort(key=lambda s: (-s["n"], s["name"]))
    events.sort(key=lambda e: (e["t"], e["id"]))
    return {"events": events, "details": details, "labs": labs, "costs": []}
