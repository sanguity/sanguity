"""The documents of a profile's records, as the Documents page lists them (documents 1, #1399).

A document of the records is a stored file (a row of `documents`) that a record's details link to: details of type
"file" whose url names it (`DOC_URL`), on a record the assembled records still hold (one hidden by an edit isn't
there, so neither is a document only it linked to). One file linked from two records (a letter listed on its own and
attached to the visit it came with) is one document with both records' ids; its title, date and Kind are the first
record's with a title, in the details' order (as the activity log names an opened document, records.document_title).

Its Kind is the catalogue's (documents 3, doccat.py: the "doc" doccat.annotate gives the records holding it, the row
of its first record, the lowest id), else the one worked out from the record its title is (the first record when none
has a title; design §5.2, default_kind): a key document (keydocs) is "key"; a record a bill or a payment's receipt
points at is "bill"; a record found by a lab PDF's key ("pdf-labs:file:...") is "lab"; then the type its source gave
the file (details' "docType", a LOINC code: DOC_TYPES); then by the record's kind: a letter or a message is "letter",
a procedure, visit or contact "report", imaging or a study "imaging"; else "other".

A download is named on the server from the records, never from the request (file_name): the record's day, a space,
its title as shown, every character but letters, digits, spaces and .,()&'- made a space, at most 120 characters,
then the stored file's extension; disposition() makes the Content-Disposition header of it.

listing() is what GET /api/profiles/{pid}/documents answers: the records' part kept with the records' revision
(records.document_list, each document's linked records with it, documents 3b), joined with the documents rows, their text's state and their size (crypto.plain_size, which
reads a file's 19-byte header, never its content).
"""
import re
import unicodedata
import urllib.parse

from . import edits

DOC_URL = re.compile(r"/documents/([^/#?]+)")

KINDS = {"letter": "Letter", "report": "Report", "imaging": "Imaging", "lab": "Lab report", "referral": "Referral",
         "rx": "Prescription", "bill": "Bill or statement", "insurance": "Insurance", "appeal": "Appeal", "form": "Form or consent",
         "key": "Key document", "other": "Other"}

# (design §5.2) the LOINC document types a source's "docType" gives a Kind by; any other type gives none
DOC_TYPES = {"11502-2": "lab", "57133-1": "referral", "57833-6": "rx", "59284-0": "form"}

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_EXT = re.compile(r"[a-z0-9]{1,8}")
_KEPT = set(".,()&'-")
STEM_MAX = 120
STEM_BYTES = 240   # (#1401) and in UTF-8 at most this: a name, its ext too, within the 255 bytes Linux and an upload allow
# (#1401) names Windows keeps for devices, whatever follows a dot: a file can't be called "CON.pdf" there
_DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}


def default_kind(e, bills, doc_type=None):
    """The Kind a document takes from the record that names it (see the module's docstring); bills: the ids of the
    records a bill or a payment's receipt points at. doc_type: the type its source gave it (its details' "docType",
    a LOINC code a FHIR DocumentReference names), whose Kind (DOC_TYPES) comes after a key document's, a bill's and a
    lab PDF's and before the one the record's kind gives. A document imported before its source named a type keeps
    the record's kind's until that source comes again."""
    if e.get("keyDoc"):
        return "key"
    if e.get("id") in bills:
        return "bill"
    if any(isinstance(k, str) and k.startswith("pdf-labs:file:") for k in edits.keys_of(e)):
        return "lab"
    if doc_type in DOC_TYPES:
        return DOC_TYPES[doc_type]
    k = e.get("k")
    if k in ("letter", "message"):
        return "letter"
    if k in ("procedure", "visit", "contact"):
        return "report"
    if k in ("imaging", "study"):
        return "imaging"
    return "other"


def doc_type(data, eid):
    """The "docType" of record eid's file details in the records data, or None."""
    d = (data.get("details") or {}).get(str(eid))
    t = d.get("docType") if isinstance(d, dict) else None
    return t if isinstance(t, str) else None


def details_order(data):
    """{record id: its place in the records data's details}, the order title_record reads: built once a pass
    (doccat.annotate, listed) and handed to it, so a pass over many documents reads the details once."""
    order = {}
    for i, k in enumerate(data.get("details") or {}):
        if str(k).lstrip("-").isdigit():
            order.setdefault(int(k), i)
    return order


def title_record(data, events, eids, order=None):
    """Of the records eids (ids of events, {id: event}) holding one file, the id of the one its title, date and Kind
    are worked out from: the first with a title in the details' order (as listed), else the lowest id. order: the
    details_order of data, built here when not given (a caller over many documents builds it once and passes it)."""
    if order is None:
        order = details_order(data)
    for eid in sorted(eids, key=lambda x: (order.get(x, len(order)), x)):
        t = events[eid].get("title")
        if isinstance(t, str) and t.strip():
            return eid
    return min(eids)


def _bills(data):
    oop = data.get("oop") if isinstance(data.get("oop"), dict) else {}
    out = {b.get("file") for b in oop.get("bills") or [] if isinstance(b, dict)}
    out |= {p.get("receipt") for p in oop.get("payments") or [] if isinstance(p, dict)}
    out.discard(None)
    return out


def listed(data):
    """{document id: {"events": [the ids of the records linking to it, ascending], "title", "t" (YYYY-MM-DD), "kind"}}
    of the assembled records data (see the module's docstring). kind: the "doc" of its first record (the lowest id), as
    doccat.annotate gave it, else default_kind's of the record its title is (with its "docType"), or of the first
    record when none has a title."""
    events = {e.get("id"): e for e in data.get("events") or [] if isinstance(e, dict)}
    bills = _bills(data)
    order = details_order(data)
    links, first = {}, {}   # first: the first record linking to it in the details' order (an untitled one's date)
    for k, d in (data.get("details") or {}).items():
        if not (isinstance(d, dict) and d.get("type") == "file" and isinstance(d.get("url"), str)):
            continue
        if not str(k).lstrip("-").isdigit() or int(k) not in events:
            continue
        m = DOC_URL.search(d["url"])
        if not m:
            continue
        doc = m.group(1)
        links.setdefault(doc, set()).add(int(k))
        first.setdefault(doc, int(k))
    out = {}
    for doc, ids in links.items():
        tr = title_record(data, events, ids, order)   # the first titled record, else the lowest id
        titled = isinstance(events[tr].get("title"), str) and bool(events[tr]["title"].strip())
        e = events[tr] if titled else events[first[doc]]
        title = e["title"].strip() if titled else None
        t = e.get("t")
        cat = events[min(ids)].get("doc")
        if isinstance(cat, dict) and cat.get("kind") in KINDS:
            kind = cat["kind"]
        else:   # (doccat.annotate always gives one) the Kind of the record the title is, else of the lowest id
            kind = default_kind(events[tr], bills, doc_type(data, tr))
        out[doc] = {"events": sorted(ids), "title": title,
                    "t": t[:10] if isinstance(t, str) and _DAY.match(t[:10]) else None, "kind": kind}
    return out


_ACCENTS = re.compile("[\u0300-\u036f]")


def unaccented(s):
    """s with its letters' accents off, however they're stored (one character, or a letter and its mark), so words match
    with or without them; another script's vowel signs are letters of its words, and stay. As documents.js docFold."""
    return s if s.isascii() else unicodedata.normalize("NFC", _ACCENTS.sub("", unicodedata.normalize("NFD", s)))


def joins_emoji(s, i):
    """Whether s[i] is the invisible joiner (U+200D) between two emoji that makes them one (a family, a heart on fire):
    kept where format characters are removed."""
    return (s[i] == "\u200d" and 0 < i < len(s) - 1 and unicodedata.category(s[i + 1]) == "So"
            and (s[i - 1] == "\ufe0f" or unicodedata.category(s[i - 1]) in ("So", "Sk")))


def _name_part(s):
    """s with every character a file name doesn't keep made a space. A mark (a vowel sign: Hindi, Thai, Tamil, Arabic)
    is kept on the letter it's on, never on its own."""
    out = []
    for c in s:
        cat = unicodedata.category(c)
        on = bool(out) and unicodedata.category(out[-1])[0] in "LM"
        out.append(c if c in _KEPT or cat[0] == "L" or cat == "Nd" or cat in ("Mn", "Mc") and on else " ")
    return "".join(out)


def file_name(title, day, ext):
    """A download's file name: "YYYY-MM-DD <title>.<ext>" (Global Constraints of documents 1), safe in any file system
    and in a header: letters with their marks, digits, spaces and .,()&'- only; no leading dot; at most 120 characters before the ext,
    and 240 bytes in UTF-8 (#1401); never a name Windows keeps for a device ("CON.pdf" is "Document CON.pdf")."""
    t = unicodedata.normalize("NFC", title if isinstance(title, str) else "")
    t = _name_part(t)
    t = " ".join(t.split()).lstrip(". ")
    if not t:
        t = "Document"
    stem = (day + " " + t) if isinstance(day, str) and _DAY.fullmatch(day) else t
    if stem.split(".", 1)[0].rstrip(" ").upper() in _DEVICES:   # (#1401) only an undated one can be
        stem = "Document " + stem
    whole, n = stem, min(len(stem), STEM_MAX)
    while len(whole[:n].encode("utf-8")) > STEM_BYTES:   # (#1401) a character at a time: never half of one
        n -= 1
    while 0 < n < len(whole) and unicodedata.category(whole[n])[0] == "M":   # nor a letter without its sign
        n -= 1
    stem = whole[:n]
    stem = stem.rstrip(". ") or "Document"
    return stem + "." + ext if isinstance(ext, str) and _EXT.fullmatch(ext) else stem


def disposition(name):
    """The Content-Disposition header downloading a file as name (RFC 6266: an ASCII fallback, then the UTF-8 name)."""
    plain = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name)   # file_name makes none of
    # the quote, backslash or control characters, but a header can't be split by a name made some other way
    return 'attachment; filename="' + plain + "\"; filename*=UTF-8''" + urllib.parse.quote(name, safe="")


def listing(db, pid):
    """{"rev": the records' revision, "docs": [{"doc", "events", "kind", "cat", "ext", "pages", "text", "size", "delete",
    "links", "reading"}]}, newest first (then by id): GET /api/profiles/{pid}/documents. delete: whether it can be deleted on its
    own, "ok", or why not ("import", "bill"; doc_add.why_not, documents 2). links: its linked records (documents 3b,
    #1766; doccat._links and settle_links: [{"h", "type", "id"?, "from"?, "gone"?, "hidden"?}]), kept with the records. reading: its background read or the Document rules after it are still to run
    (documents.rules_run; the page asks again while any is). One query for the rows and their text's state, and a file's
    first 19 bytes for its size: no file is read (1,000 documents answer at once). A document the records link to that
    has no row (removed by hand) isn't listed; a row whose file is gone is, with no size (its download is a 404)."""
    from . import crypto, doc_add, ocr, profiles as prof, records
    got = records.document_list(db, pid)
    if got is None:
        return {"rev": None, "docs": []}
    rev, doc_list = got
    rows = {}
    if doc_list:
        for r in db.execute("""SELECT d.id, d.ext, d.path, d.rules_run, t.state, t.tries, t.pages FROM documents d
                               LEFT JOIN document_text t ON t.doc_id = d.id WHERE d.profile_id=?""", (pid,)):
            rows[r["id"]] = r
    out, why, ask = [], doc_add.why_not(db, pid, doc_list), prof.one_look()
    for doc, x in doc_list.items():
        r = rows.get(doc)
        if r is None:
            continue
        path = prof.document_path(db, pid, r["path"], ask)
        text = ocr.text_state(r["ext"], r["state"], r["tries"])
        out.append({"doc": doc, "events": x["events"], "kind": x["kind"], "cat": x["cat"], "ext": r["ext"],
                    "pages": r["pages"], "text": text,
                    "size": crypto.plain_size(path) if path else None, "delete": why.get(doc, "import"),
                    "links": [dict(link) for link in x.get("links") or []], "reading": r["rules_run"] < 2, "_t": x["t"] or ""})
    out.sort(key=lambda d: d["doc"])
    out.sort(key=lambda d: d["_t"], reverse=True)
    for d in out:
        del d["_t"]
    return {"rev": rev, "docs": out}
