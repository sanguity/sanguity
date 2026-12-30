"""Epic MyChart importer: the JSON a MyChart export tool saves, plus the C-CDA visit records Epic offers beside it.

An export is a folder laid out like this (the file names carry the portal's name as a prefix, which is ignored):

    test-results/<portal>_test_results_raw.json               results, with their reports and comments
    messages/<portal>_messages.json                            conversations
    messages/<portal>_messages_long_conversations_full.json    optional: the whole of long conversations
    letters/<portal>_letters.json                              letters
    documents/[<folder>/]<YYYY-MM-DD>_<name>[_<n>].<ext>       documents
    visit-records/**/*.xml, *.zip                              C-CDA visit records ("Download my record"): visits,
                                                               body weights, the vital signs taken at each visit,
                                                               medicines, problems, allergies, vaccines and family
                                                               history; the sections not read are named
    admissions.json                                            optional: {"admissions": [{"admit", "discharge", "where"}]}

One upload may hold several exports, each in its own folder (one per health system), as build.py reads a primary
export and any number of others. They're read in folder order into one set of records, so a test measured in other
units at the second system gets its own series, as in build.py.

This was build.py's Epic reader, moved here (#28); build.py now reads every Epic export in sources.json through
parse(files, org=..., tag=...). Compared with the old reader in build.py, its output differs only in these ways:
- lab series take their canonical names from lab-aliases.json for every export (build.py does that only for the
  extra ones), so "Sodium" from one system and "SODIUM" from another share the "Sodium, Blood" chart;
- the organisation comes from the export itself (the C-CDA visit records' custodian), unless the caller names it
  (build.py, from sources.json). An export without visit records has none, so its events carry no organisation and its lab points no source tag, and
  a test it reports in other units is named "<test> (<unit>)" rather than "<test> (<organisation>)";
- C-CDA visit records are read with the C-CDA importer's own functions (ccda.py): their times keep the document's
  UTC offset, and a visit's details have "type": "visit" (build.py overwrote it with the encounter type, so the
  drawer showed nothing) with the C-CDA importer's fields;
- stays are guessed from inpatient results whenever the export has no admissions.json, for every export (build.py
  skipped the guess for an extra export with visit records); corrections.json and the cross-source steps (transfers
  between hospitals, insurer claims) aren't applied here;
- every event and series has a source key, and document links point into the upload.

Standard library only, plus ccda.py from this package.
"""
import collections
import errno
import hashlib
import html
import itertools
import json
import re
import types
import zipfile
from datetime import datetime, timezone

from . import ccda, common
from .common import NotRead, file_size, opened, passed_over, text_results, took, under
from .common import (TooDeep, TooLarge, load_json, canonical_lab, comparator, ext_alias, finite_json, inferred_stays, iso, lab_day_sub, lab_day_title,
                     says_impossible_dates, loinc_of, not_finite_left_out, pounds, range_edge, range_text, read_member, report_flag, resolve_name,
                     series_name, specimen_base, stay, strip_html, unit_split, units_not_known)

NAME = "epic-mychart"
LABEL = "Epic MyChart export"

ROOT = r"^(?P<root>(?:[^/]+/)*?)"
PARTS = {   # what marks an export folder, and where its root is
    "results": re.compile(ROOT + r"test-results/[^/]*test_results_raw\.json$"),
    "messages": re.compile(ROOT + r"messages/[^/]*messages\.json$"),
    "long": re.compile(ROOT + r"messages/[^/]*messages_long_conversations_full\.json$"),
    "letters": re.compile(ROOT + r"letters/[^/]*letters\.json$"),
}
DOC_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})(?:T[\d:Z]+)?_(.+?)(?:_\d+)?\.(\w+)$", re.ASCII)   # 2026-01-10_Visit_Summary_1.pdf
HEAD_BYTES = 4096
MAX_ZIP_MEMBERS = 5000          # C-CDA files read from the zips in visit-records/, at most
MAX_ZIP_BYTES = 512 * 1024 ** 2  # and at most this much of them, unpacked; each by the zip-bomb rule (#1186)
# one visit record (a C-CDA of one visit) larger than this isn't one, loose or in a zip (#1186: a zip inside whose
# member's deflate was padded with empty blocks passed the rule at 1/190 of its XML, from a 1 KB upload)
MAX_VISIT_BYTES = 16 * 1024 ** 2

KIND = {"LAB": "lab", "IMAGING": "imaging", "PROCEDURE": "procedure", "OTHER": "study",
        1: "lab", 2: "imaging", 3: "study", 4: "procedure", "1": "lab", "2": "imaging", "3": "study", "4": "procedure"}


# ------------------------------------------------------------------ finding exports

def _roots(files):
    """{export folder ("" or "path/"): {"results"|"messages"|"long"|"letters": the first file of that kind}}."""
    roots = collections.defaultdict(dict)
    for rel in sorted(files):
        for part, rx in PARTS.items():
            m = rx.match(rel)
            if m:
                roots[m["root"]].setdefault(part, rel)
    return {r: p for r, p in sorted(roots.items()) if set(p) & {"results", "messages", "letters"}}


def _more(files, roots):
    """The files of a kind each export (roots: _roots's) is read for one of, past that one."""
    return [rel for rel in sorted(files) for part, rx in PARTS.items() if (m := rx.match(rel)) and roots.get(m["root"], {}).get(part, rel) != rel]


def exports(files):
    """(importers.unread) {root: files} of each export: its own folders and visit list."""
    held = ("test-results/", "messages/", "letters/", "documents/", "visit-records/", "admissions.json")
    return under(files, set(_roots(files)), lambda _, below: below.startswith(held))


def reads(files):
    """(importers.unread) parse() reads every export in the upload."""
    return set().union(*exports(files).values())


def _looks_json(path):
    try:
        with opened(path) as f:
            head = f.read(HEAD_BYTES)
    except OSError:   # still this export's file: read as one, so that _load_json stops the import
        return True
    return head.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] == b"{"


def detect(files):
    """1.0 for a folder with Epic's test-results/*test_results_raw.json; 0.97 for messages and letters without it
    (above the C-CDA importer's score for the visit records an export holds); 0.6 for only one of those. A plain
    C-CDA zip has none of these files and scores 0. Reads the first 4 KB of at most one file per export."""
    best = 0.0
    for root, parts in _roots(files).items():
        if "results" in parts:
            score = 1.0 if _looks_json(files[parts["results"]]) else 0.3
        elif "messages" in parts and "letters" in parts:
            score = 0.97 if _looks_json(files[parts["messages"]]) else 0.3
        else:
            score = 0.6 if _looks_json(files[parts.get("messages") or parts["letters"]]) else 0.0
        best = max(best, score)
    return best


# ------------------------------------------------------------------ records

def _hkey(*fields):
    """Source key for a record without a usable id: a hash of its normalised identifying fields."""
    norm = "\x1f".join(" ".join(str(f if f is not None else "").split()).lower() for f in fields)
    return NAME + ":h:" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


class _Out:
    """The records collected so far. Its add() and seen_visits are what ccda._visit() needs, so the C-CDA importer's
    code reads the visit records straight into these."""

    def __init__(self):
        self.events, self.details, self.eid, self.keys = [], {}, 0, set()
        self.labs, self.panel_votes = {}, collections.defaultdict(collections.Counter)
        self.weights, self.warnings = {}, []
        self.left = common.LeftOut(self.warnings)
        self.seen_visits, self.stay_days = set(), set()
        self.odd_units = set()   # weights in a unit not known, each once however many visit records repeat it
        self.problems, self.family = [], []   # the visit records' (_add_lists), what they're made from (_lists):
        self.lists, self.held, self.shared, self.undated, self.unread = [], {}, set(), set(), collections.Counter()
        self.json_spent = [0]   # what the export's JSON read so far takes, by common.json_cost
        self.not_finite = [0]   # (#1218) numbers no browser can read, left out (common.finite_json)

    def unique(self, key, *fields):
        """`key`, or (when another record already holds it) a content hash; a numbered suffix only for identical content."""
        if key in self.keys:
            key = _hkey(*fields)
        base, n = key, 1
        while key in self.keys:
            n += 1
            key = f"{base}:{n}"
        self.keys.add(key)
        return key

    def add(self, t, kind, title, sub="", detail=None, end=None, key=None, **extra):   # build.py's add(), plus a source key
        if not t:
            return None
        if kind == "stay" and detail and detail.get("discharge"):   # a real stay: one per admit day and hospital, as build.py
            day = (t[:10], title)
            if day in self.stay_days:
                return None
            self.stay_days.add(day)
        self.eid += 1
        e = {"id": self.eid, "t": t, "k": kind, "title": title, "sub": sub}
        if key:
            if key.startswith("ccda:") and kind in ("visit", "stay"):   # from ccda._visit(): the same id, under this importer's name
                key = NAME + key[len("ccda"):]
            e["key"] = self.unique(key, t, kind, title, sub)
        if end:
            e["end"] = end
        e.update({k: v for k, v in extra.items() if v not in (None, "", [])})
        if detail:
            self.details[self.eid] = detail
        self.events.append(e)
        return self.eid


UNREAD = ("file can't be read", "files can't be read")   # (common.LeftOut)
UNREAD_VISIT = ("visit record can't be read", "visit records can't be read")


def _load_json(files, rel, out):
    """A JSON file of the export, or None (with a warning) when what it holds can't be read. One that would take more
    memory than a health record does, with the export's JSON read before it, refuses the upload (common.load_json, #1186).
    One that can't be opened, or a disk that can't read it (OSError), stops the import: a short one would pass for all of it."""
    try:
        doc = load_json(files[rel], rel, out.json_spent, **finite_json(out.not_finite))
    except TooLarge:
        raise
    except TooDeep as e:
        out.left.add(str(e), 1, *UNREAD, names=[rel])
        return None
    except (UnicodeDecodeError, ValueError) as e:
        out.left.add(f"{rel} couldn't be read ({type(e).__name__}: {str(e)[:80]}) and was left out.", 1, *UNREAD, names=[rel])
        return None
    if not isinstance(doc, dict):
        out.left.add(f"{rel} isn't the JSON object an Epic export writes, so it was left out.", 1, *UNREAD, names=[rel])
        return None
    took(rel)
    return doc


# ------------------------------------------------------------------ test results

def _series(out, name, unit, label, specimen, *panels):
    """The series a component goes into: its canonical name (lab-aliases.json) when the units agree with what's
    there, "<name> (<label>)" when they don't. "... (External)" names stay as they are until they're folded into
    their canonical series at the end, as build.py does. specimen, panels: the words of its specimen and its order (common.series_name:
    a urine glucose isn't the blood test's)."""
    if (told := series_name(name, None, *panels, specimen=specimen)) != name and specimen_base(told):
        s = resolve_name(told, unit, label, out.labs)
        out.labs.setdefault(s, {"unit": unit, "pts": [], "txt": [], "code": None, "apart": True})
        return s
    if name in ext_alias() or name.endswith(" (External)"):
        return name
    return resolve_name(name, unit, label, out.labs)


def _results(out, tr, rel, org, tag, infer_stays):
    """build.py's epic_results(): one event per result, a lab-day event per day, stays guessed from inpatient results."""
    groups, results = tr.get("groups") or [], tr.get("details")
    if not isinstance(results, dict) or not isinstance(groups, list):
        out.left.add(f"{rel} has no \"details\" of test results, so no results were read.", None,
                     "The test results file can't be read, so its results can't be added.")
        return
    group_of = {k: g for g in groups if isinstance(g, dict) for k in g.get("resultList") or []}
    lab_days = collections.defaultdict(lambda: {"n": 0, "abn": 0, "orders": set(), "ids": []})
    admissions, inpatient_ts = collections.defaultdict(list), []
    undated = []
    for rkey, d in results.items():
        g = group_of.get(rkey, {})
        for r in (d or {}).get("results") or []:
            m = r.get("orderMetadata") or {}
            t = iso(m.get("prioritizedInstantISO"))
            if not t:
                undated.append(d.get("orderName") or r.get("name"))
                continue
            kind = KIND.get(m.get("resultType"), "study")
            if g.get("isInpatient"):
                if g.get("formattedEncounterDate"):
                    admissions[g["formattedEncounterDate"]].append(t)
                else:
                    inpatient_ts.append(t)
            abn_here, rows = 0, []
            for c in r.get("resultComponents") or []:
                ci, cr = c.get("componentInfo") or {}, c.get("componentResultInfo") or {}
                name, unit = ci.get("name") or "?", ci.get("units") or ""
                rr = cr.get("referenceRange") or {}
                v = cr.get("numericValue")
                lo, hi = rr.get("low"), rr.get("high")
                if lo is None and hi is None:   # a range only formatted ("<5"): the one parser of a range as text (#836)
                    lo, hi, _ = range_text(rr.get("formattedReferenceRange"))
                edge = range_edge(rr.get("formattedReferenceRange"), lo, hi)   # as formatted: "<5" leaves 5 out (#780)
                # by the one rule (common.report_flag, #817): the export prints no flag of its own, so the range's
                flag = report_flag("", v if isinstance(v, (int, float)) and not isinstance(v, bool) else None, lo, hi,
                                   comparator(cr.get("value")), edge)
                if flag:
                    abn_here += 1
                rows.append([name, cr.get("value"), unit, rr.get("formattedReferenceRange") or "", flag])
                sname = _series(out, name, unit, org or unit, m.get("specimensDisplay"), d.get("orderName"), r.get("name"))
                out.panel_votes[sname][d.get("orderName") or r.get("name") or ""] += 1
                s = out.labs.get(sname)
                if s is None:
                    s = out.labs[sname] = {"unit": unit, "pts": [], "txt": [], "code": ci.get("componentID")}
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    s["pts"].append([t, v, lo, hi, flag, (cr.get("value") or "")] + ([tag or None, edge] if edge else [tag] if tag else []))
                else:
                    s["txt"].append([t, cr.get("value") or ""])
            study = r.get("studyResult") or {}
            report = []
            for part in ("impression", "narrative", "combinedRTFNarrativeImpression"):
                p = study.get(part) or {}
                if p.get("hasContent"):
                    h = p.get("contentAsHtml") or ""
                    if re.search(r"<[a-z][^<>]*>", h, re.I):   # a tag (#1186: never a "<" in one, so it is linear)
                        report.append([part, h, 1])
                    else:
                        report.append([part, p.get("contentAsString") or html.unescape(h), 0])
            for a in study.get("addenda") or []:
                report.append(["addendum", json.dumps(a, indent=1), 0])
            # a comment is its words (#1227: shown as the export's JSON object, braces and "text" key and all)
            texts = (pc.get("text") if isinstance(pc, dict) else pc for pc in r.get("providerComments") or [])
            comments = [c for c in (strip_html(x).strip() for x in texts if isinstance(x, str)) if c]
            sub = " · ".join(x for x in [m.get("orderProviderName"), m.get("resultStatus"), g.get("contactType"), org] if x)
            det = {"type": "result", "order": d.get("orderName"), "name": r.get("name"),
                   "collected": m.get("collectionTimestampsDisplay"), "resulted": m.get("resultTimestampDisplay"),
                   "provider": m.get("orderProviderName"), "status": m.get("resultStatus"),
                   "specimen": m.get("specimensDisplay"), "lab": (m.get("resultingLab") or {}).get("name"),
                   "dx": m.get("associatedDiagnoses") or [], "rows": rows, "report": report, "comments": comments}
            key = _hkey(t, kind, d.get("orderName"), r.get("name"), m.get("orderProviderName"), org)
            if kind == "lab" and not report:
                ld = lab_days[t[:10]]
                ld["n"] += len(rows)
                ld["abn"] += abn_here
                ld["orders"].add(d.get("orderName") or "")
                ld["ids"].append(out.add(t, "labitem", d.get("orderName") or "Lab", sub, det, abn=abn_here, hidden=1, key=key))
            else:
                out.add(t, kind if kind != "lab" else "study", d.get("orderName") or r.get("name") or "Result", sub, det,
                        abn=abn_here or None, key=key)
    if n := len(undated):
        out.left.add(f"{n} result{'s' if n != 1 else ''} in {rel} had no date and "
                     f"{'were' if n != 1 else 'was'} left out.", n, "result has no date", "results have no date", each=undated)
    by_id = {e["id"]: e for e in out.events}
    for day, ld in lab_days.items():   # one visible "lab draw" event per day, linking to that day's results
        first = min((by_id[i] for i in ld["ids"]), key=lambda e: e["t"])
        out.add(first["t"], "lab", lab_day_title(ld["n"], org), lab_day_sub(sorted(o for o in ld["orders"] if o)),
                {"type": "labday", "ids": ld["ids"]},
                abn=ld["abn"] or None, src=tag, key=f"{NAME}:labday:{day}" + (f"|{org}" if org else ""))
    if infer_stays:   # hospital stays guessed from inpatient results, when the export has no admit/discharge dates
        for st in inferred_stays(admissions, inpatient_ts, org):
            out.add(st["t"], "stay", st["title"], st["sub"], st["detail"], end=st["end"],
                    key=_hkey(st["t"], "stay", st["title"], st["detail"].get("admit")))


# ------------------------------------------------------------------ messages, letters, documents

def _messages(out, msg, long_full, org):
    """build.py's epic_messages(): one event per conversation, the whole of it in the details."""
    users = msg.get("users") or {}
    listing = msg.get("list") or {}

    def author(a, extra_users):
        if not a:
            return ""
        for k in ("wprKey", "empKey", "userKey", "key"):
            u = (extra_users.get(a.get(k)) or users.get(a.get(k))) if a.get(k) else None
            if u:
                return u.get("name") or ""
        return a.get("displayName") or ""

    undated = []
    for hid, c in (msg.get("details") or {}).items():
        full = long_full.get(hid)
        msgs = (full or c).get("messages") or []
        xu = (full or {}).get("users") or c.get("users") or {}
        msgs = sorted(msgs, key=lambda x: x.get("deliveryInstantISO") or "")
        dated = [(iso(x.get("deliveryInstantISO")), x) for x in msgs]
        undated += [c.get("subject") if isinstance(c, dict) else None for t, x in dated if not t and not common.says_a_date(x.get("deliveryInstantISO"))]   # (one not on the calendar is said apart)
        msgs = [x for t, x in dated if t]   # one with no date or not on the calendar (#1360) is left out, the rest kept
        if not msgs:
            continue
        folders = (listing.get(hid) or {}).get("folders") or []
        kind = "appt_msg" if 7 in folders else "auto_msg" if 6 in folders else "message"
        people = sorted({author(x.get("author"), xu) for x in msgs} - {""})
        det = {"type": "conversation", "subject": c.get("subject"),
               "messages": [{"t": x.get("deliveryInstantISO"), "from": author(x.get("author"), xu) or "You",
                             "body": x.get("body") or "",
                             "att": [a.get("name") for a in x.get("attachments") or []]} for x in msgs]}
        t, subject = iso(msgs[0]["deliveryInstantISO"]), (c.get("subject") or "(no subject)").strip()
        out.add(t, kind, subject,
                f"{len(msgs)} message{'s' if len(msgs) != 1 else ''}" + (f" · {', '.join(people[:3])}" if people else "") + (f" · {org}" if org else ""),
                det, end=iso(msgs[-1].get("deliveryInstantISO")) if len(msgs) > 1 else None,
                key=_hkey(t, "conversation", subject, org))
    if undated:
        out.left.add(None, len(undated), "message has no date", "messages have no date", each=undated)   # (a server says nothing of them)


def _letters(out, let):
    deps = let.get("departments") or {}
    undated = []
    for l in let.get("letters") or []:
        body = (l.get("detail") or {}).get("bodyHTML") or ""
        txt = strip_html(body).strip()
        lines = [" ".join(ln.split()) for ln in txt.splitlines()]
        title = next((ln for ln in lines if len(ln) > 25 and not re.match(r"(Dear|Hello|Hi)\b", ln)
                      and not re.match(r"^[A-Z][a-z]+ \d{1,2}, \d{4}$", ln)), "Letter")[:90]
        if re.search(r"authoriz", txt, re.I):
            proc = re.search(r"Procedures?:\s*(.+?)(?:\n|Authorization|$)", txt, re.S)
            auth = re.search(r"Authorization:\s*([^\n]+)", txt)
            what = " ".join(proc.group(1).split())[:70] if proc else ""
            what = re.sub(r"^\S+\s*\(Custom\)\s*-\s*", "", what)
            title = "Insurance authorization" + (f": {what}" if what else "") + (f" ({auth.group(1).strip()})" if auth else "")
        t, dep = iso(l.get("dateISO")), (deps.get(l.get("depId")) or {}).get("name", "")
        if not t:
            undated.append(title if title != "Letter" else dep or None)
            continue
        out.add(t, "letter", title, dep, {"type": "letter", "html": body},
                key=_hkey(t, "letter", dep, hashlib.sha256(body.encode("utf-8")).hexdigest()))
    if n := len(undated):
        out.left.add(f"{n} letter{'s' if n != 1 else ''} had no date and {'were' if n != 1 else 'was'} left out.",
                     n, "letter has no date", "letters have no date", each=undated)


def _documents(out, files, root, org):
    """documents/<file> and documents/<folder>/<file>, named <date>_<name>[_<n>].<ext>."""
    skipped = []
    pre = root + "documents/"
    for rel in sorted(files):
        if not rel.startswith(pre) or rel[len(pre):].count("/") > 1:
            continue
        mm = DOC_NAME.match(rel.rsplit("/", 1)[-1])
        if not mm or mm.group(3).lower() == "json":
            skipped += [] if rel.lower().endswith(".json") else [rel]
            continue
        if not iso(mm.group(1)):   # a date that isn't on the calendar: left out, said (#1360)
            continue
        date, name, ext = mm.groups()
        out.add(iso(date), "document", name, ext.upper() + (f" · {org}" if org else ""),
                {"type": "file", "url": rel, "ext": ext.lower()}, key=f"{NAME}:document:{rel[len(root):]}")
    if skipped:
        n = len(skipped)
        out.left.add(f"{n} file{'s' if n != 1 else ''} in {pre} {'weren' if n != 1 else 'wasn'}'t named "
                     f"like an Epic export's documents (<date>_<name>.<ext>) and {'were' if n != 1 else 'was'} left out.",
                     n, "document's file name has no date", "documents' file names have no date", names=skipped)


# ------------------------------------------------------------------ C-CDA visit records

def _too_large(out, name):
    mb = MAX_VISIT_BYTES // 1024 ** 2
    out.left.add(f"{name} is larger than {mb} MB, far larger than a visit record, and was left out.",
                 1, f"visit record is larger than {mb} MB", f"visit records are larger than {mb} MB", names=[name])


def _too_many(out, pre):
    out.left.add(f"The zips in {pre} hold more than can be read; the rest was left out.", None,
                 "The visit records hold more than can be read, so the rest can't be added.")


def _cda_files(out, files, root):
    """(its file in the upload, name, bytes) of each C-CDA document under visit-records/, loose or inside a zip, one at a time. A zip's are
    held to the zip-bomb rule a zip that was sent is held to (common.read_member, #1186: they weren't, so a 40 KB
    export unpacked 40 MB of XML here), MAX_ZIP_MEMBERS and MAX_ZIP_BYTES, counted by what is unpacked."""
    pre, members, total = root + "visit-records/", 0, 0
    for rel in sorted(k for k in files if k.startswith(pre)):
        low = rel.lower()
        if low.endswith(".xml"):
            with opened(files[rel]) as f:
                raw = f.read(MAX_VISIT_BYTES + 1)
            if len(raw) > MAX_VISIT_BYTES:
                _too_large(out, rel)
                continue
            yield rel, rel, raw
        elif low.endswith(".zip"):
            try:
                with opened(files[rel]) as f, zipfile.ZipFile(f) as z:
                    zsize = file_size(files[rel])
                    for info in sorted(z.infolist(), key=lambda i: i.filename):
                        if info.is_dir() or not info.filename.lower().endswith(".xml"):
                            continue
                        name = f"{rel}!{info.filename}"
                        if info.flag_bits & 0x1:
                            out.left.add(f"{name} is password-protected and was left out.", 1, "visit record has a password",
                                         "visit records have a password", names=[name])
                            continue
                        members += 1
                        if members > MAX_ZIP_MEMBERS or total + info.file_size > MAX_ZIP_BYTES:
                            _too_many(out, pre)
                            return
                        try:
                            raw = read_member(z, info, zsize, min(MAX_VISIT_BYTES, MAX_ZIP_BYTES - total))
                        except ValueError as e:
                            out.left.add(f"{rel}: {e}", 1, *UNREAD_VISIT, names=[name])
                            continue
                        if len(raw) > MAX_VISIT_BYTES:
                            _too_large(out, name)
                            continue
                        total += len(raw)
                        if total > MAX_ZIP_BYTES:
                            _too_many(out, pre)
                            return
                        yield rel, name, raw
            except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, EOFError, OSError, RuntimeError) as e:
                cause = e.__context__ if isinstance(e, zipfile.BadZipFile) else e   # (zipfile says a disk's error at its end so)
                if isinstance(cause, OSError) and cause.errno not in (None, errno.EINVAL):
                    raise cause   # it can't be opened or read (_load_json); those two are how a damaged zip's data and offsets fail
                out.left.add(f"{rel} couldn't be unpacked ({type(e).__name__}) and was left out.", 1, *UNREAD, names=[rel])


def _cda_docs(out, files, root):
    """Each C-CDA visit record as a ccda.Doc, parsed as it's reached and let go once it's been read: an export's visit
    records take the memory of the largest of them, not of them all (#1186: every tree was kept, about 25 times its
    XML)."""
    for rel, name, raw in _cda_files(out, files, root):
        if ccda._score(raw[:ccda.HEAD_BYTES]) == 0:     # not a C-CDA (an XDM METADATA.XML, a stylesheet...): not a record
            continue
        try:
            doc = ccda.Doc(name, ccda.load_bytes(name, raw))
        except ValueError as e:
            out.left.add(str(e), 1, *UNREAD_VISIT, names=[name])
            continue
        del raw
        took(rel)
        yield doc
        del doc   # before the next is parsed


def _cda_orgs(files, root):
    """The health system each visit record names (ccda.header_org: its header alone, parsed up to its body)."""
    sink = types.SimpleNamespace(warnings=[], left=common.LeftOut([]))   # what reading them says is said when they're read for their records
    for _, name, raw in _cda_files(sink, files, root):
        if ccda._score(raw[:ccda.HEAD_BYTES]):
            yield ccda.header_org(raw)


def _weights(out, doc, org):
    """Body weights anywhere in the document (LOINC 29463-7) into clinicWeights, in pounds, as build.py does."""
    for obs in doc.root.iter(ccda.H + "observation"):
        code = ccda._f(obs, "h:code")
        if code is None or code.get("code") != ccda.WEIGHT_LOINC:
            continue
        x, raw, unit = ccda._value(obs)
        lb, t = pounds(x, unit), ccda._when(obs)
        if t and x is not None and lb is None:
            out.odd_units.add(("weight", unit, t, raw))
        elif t and lb is not None and 1 < lb < 600:   # from 1 lb: a baby's weight too (#196)
            out.weights.setdefault(t[:16], [t, round(lb, 1), doc.org or org])


def _vitals(out, doc, tag):
    """The visit record's Vital Signs section (blood pressure, heart rate, temperature, SpO2, respiratory rate,
    height, BMI) as series in the "Vitals" panel, named as the C-CDA importer names them. Each visit record repeats
    the last vitals taken, so the same reading often comes several times: _fold_external keeps it once. Weights are
    _weights()'s."""
    for v in ccda.vital_readings(doc):
        if v.get("weight"):
            continue
        name = canonical_lab(v["name"], v["loinc"]) or v["name"]
        s = out.labs.get(name)
        if s is not None and s["unit"] and unit_split(s["unit"]) != unit_split(v["unit"]):
            name = f"{name} ({v['unit']})"        # a result of the same name in other units: never one axis
            s = out.labs.get(name)
        if s is None:
            s = out.labs[name] = {"unit": v["unit"], "pts": [], "txt": [], "code": None}
        s["vital"], s["loinc"] = True, s.get("loinc") or v["loinc"]
        s["pts"].append([v["t"], v["x"], None, None, "", v["raw"]] + ([tag] if tag else []))
        out.panel_votes[name]["Vitals"] += 1


LISTS = ("vitals", "meds", "problems", "allergies", "immunizations", "family")   # the sections of a visit record read


GIVEN = re.compile(r"\b(?:given|administered)\b", re.I)   # a section of what was given at the visit, not a list of what's taken


def _med_list(doc, day):
    """How many medicines the record's medication list has that are still taken that day; None where it has some that
    can't be read, so it can't say what isn't on it; 0 where it has no list, an empty one, "none known", or only what
    ended."""
    n = 0
    for sec in doc.sections("meds"):
        if GIVEN.search(ccda._txt(ccda._f(sec, "h:title"))):
            continue
        entries = ccda._all(sec, "h:entry")
        if not entries and ccda._rows(sec):
            return None
        for entry in entries:
            sa = ccda._f(entry, "h:substanceAdministration")
            if sa is not None and (sa.get("negationInd") == "true" or ccda._nullified(sa)):
                continue
            if not ccda.med_name(doc, sa):
                return None
            n += not _ended({}, {"status": ccda.med_status(sa), "end": ccda._when(sa, "high")}, day + "T99")
    return n


def _lists(out, doc, org):
    """The visit record's medicines, problems, allergies, vaccines and family history, as the C-CDA importer reads
    them, into out.lists for _add_lists: with whose they are, the visit's day and time (_visit_time), and what its
    medication list has."""
    got = ccda._Out()
    undated = ccda._meds(doc, got)
    out.undated.update(undated)
    for read in (ccda._problems, ccda._allergies, ccda._immunizations, ccda._family):
        read(doc, got)
    items = []
    for kind, xs in (("events", got.events), ("problems", got.problems), ("family", got.family)):
        for x in xs:
            det = got.details.get(x["id"]) if kind == "events" else None
            if ":h:" not in x["key"] and doc.org:   # (#968) named by its own id: whose it is
                x["ver"] = {"source": doc.org}
            x.pop("id", None)
            # every visit record repeats its lists: one copy of each record kept in memory, however many visits
            items.append(out.held.setdefault(json.dumps([kind, x, det], sort_keys=True), (kind, x, det)))
    whose = doc.org or org
    out.shared |= {(whose, k) for k in got.shared}
    visit, began, at = _visit_time(doc)
    # those without a start date aren't read, but they're on it: by name and by id
    named = {("title", _line(n)) for n in undated} | {("id", (whose, ccda._idkey(sa))) for sec in (doc.sections("meds") if undated else ())
                                                      for sa in sec.iter(ccda.H + "substanceAdministration") if not ccda._when(sa)}
    out.lists.append({"visit": visit, "at": _instant(at), "day": at[:10], "began": began, "org": whose, "items": items,
                      "withdrawn": got.withdrawn, "meds": _med_list(doc, at[:10]), "undated": named})


def _visit_time(doc):
    """(whether the record is of a visit, when that began, when its lists are from): a visit's by its end, as a stay's say what was begun
    during it, or its start where it gives no end, or one after the record itself was made; "" where it gives neither (the
    file's date says when it was made, not when the visit was). A summary of no visit is from the day it was made."""
    enc, made = ccda._f(doc.root, "h:componentOf/h:encompassingEncounter"), ccda._when(doc.root) or ""
    if enc is None:
        return False, made, made
    start, end = ccda._when(enc) or "", ccda._when(enc, "high") or ""
    return True, start or end, start if made and _instant(end)[:10] > _instant(made)[:10] else max(start, end, key=_instant)


def _before(v, last):
    """Whether a record's lists are known to be from before a visit: it was over when the visit began (one during a stay
    or a series of visits isn't). By the day where either gives no time, which ccda.cda_time reads as noon."""
    if "T12:00:00" in (v["at"][10:], last["began"][10:]):
        return "" < v["day"] < last["began"][:10]
    return "" < v["at"] < _instant(last["began"])


def _instant(t):
    """A visit's time to compare with another's: in UTC where it gives its offset (one no clock has: as written)."""
    try:
        x = datetime.fromisoformat(t)
        return x.astimezone(timezone.utc).replace(tzinfo=None).isoformat() if x.tzinfo else t
    except (ValueError, OverflowError):
        return t[:19]


def _line(v):
    return " ".join(str(v or "").lower().split())


def _names(out, org, kind, x, det):
    """What tells a record of a visit's lists from the others: (its id or None, all it says of itself, its kind and name
    and day), each with whose it is: two health systems can use one id. An id several entries of one visit record share names none of them."""
    rid = (org, x["key"])
    if ":h:" in x["key"] or rid in out.shared:
        rid = None
    if kind == "family":
        rel = ("family", org, _line(x.get("relation")))
        return rid, (*rel, _line(x.get("name")), *sorted(_line(c.get("name")) for c in x.get("conditions") or [])), rel
    if kind == "events":
        name = (x["k"], org, _line(x["title"]), x["t"][:10])
        return rid, (*name, _line((det or {}).get("instructions"))), name
    allergy = x.get("type") == "Allergy"
    said = _line(x.get("substance") if allergy else x.get("name"))
    # "no known allergies" is one statement, however each visit dates it
    name = ("allergy" if allergy else "problem", org, said, "" if allergy and said.startswith("no known") else str(x.get("date") or "")[:10])
    if allergy and x.get("note"):   # (#2140) one that says more than that none is known isn't one that says only that
        name += (_line(x["note"]),)
    return rid, name, name


class _Seen:
    """What the visits read so far have, newest first: whether another visit had a record already, or withdrew it."""

    def __init__(self):
        self.of = {}   # what names a record -> the one visit that has it, None where several do

    def add(self, visit, *names):
        for n in names:
            self.of[n] = visit if self.of.get(n, visit) == visit else None

    def had(self, visit, name):
        return name in self.of and self.of[name] != visit


def _ended(x, det, by="9999"):
    """Whether the record itself says it's over: by its status, or an end date (by a day), but for one in the year 1: none (#2138)."""
    end = str((det or {}).get("end") or "")
    return _line((det or x).get("status")) not in ("", "active") or "" < end <= by and not end.startswith("0001-")


def _same(x, det):
    """What a renewal, a new entry with an id and a day of its own, has the same as the one before."""
    return "same", _line(x["title"]), _line(det.get("instructions"))


def _newest_meds(out):
    """{organisation: (its newest visit whose list names a medicine still taken, what is on that list or on one that may
    be as new: the names _names gives, and for the note its ("same", title, directions) and ("title still", title))}: a medicine on neither isn't on the newest list. Without an organisation where
    one of those lists can't be read, so it can't be told."""
    lists, newest = collections.defaultdict(list), {}
    for v in out.lists:
        lists[v["org"]].append(v)
    for org, vs in lists.items():
        last = max((v for v in vs if v["visit"] and v["at"] and v["meds"] != 0), key=lambda v: v["at"], default=None)
        since = [v for v in vs if last and not _before(v, last)]   # a summary made since, a visit of no known day
        if last and all(v["meds"] is not None for v in since):
            on = set().union(*(v["undated"] for v in since))
            for kind, x, det in (i for v in since for i in v["items"]):
                if kind != "events" or x["k"] != "med":
                    continue
                on.add(_same(x, det))
                if not _ended(x, det, last["day"] + "T99"):
                    on.add(("title still", _line(x["title"])))
                if not _ended(x, det):
                    rid, whole, _ = _names(out, org, kind, x, det)
                    on |= {("id", rid), ("whole", whole)}
            newest[org] = last, on - {("id", None)}
    return newest


def _add_lists(out):
    """What _lists held, into the records, each once: as the newest visit that has it says, by its id, or without one
    by its name and day. What a visit withdraws goes from the visits before it too. Of two whose order isn't known (a
    visit without a date, two at one time), the one that says it ended. A medicine a list had and the newest visit's
    list since hasn't is neither stopped nor current as far as the records say: its status says when it was last
    listed (common.LAST_LISTED). Where that isn't sure it stays current: to leave out one still taken is the worse error."""
    newest, seen, gone, other = _newest_meds(out), _Seen(), {}, {}
    order = sorted(range(len(out.lists)), key=lambda n: out.lists[n]["at"], reverse=True)
    for _, same in itertools.groupby(order, key=lambda n: out.lists[n]["at"]):
        same = sorted(same)
        for n in same:
            v = out.lists[n]
            for kind, key, name, day in v["withdrawn"]:
                rid = (v["org"], key) if key and (v["org"], key) not in out.shared else None
                by_name = (kind, v["org"], name) if day is None else ("bare", (kind, v["org"], name, day))
                seen.add(n, *([("id", rid)] if rid else []), *([by_name] if name and (day is None or not rid) else []))
        found = [(n, kind, x, det) for n in same for kind, x, det in out.lists[n]["items"]]
        for n, kind, x, det in sorted(found, key=lambda f: (not _ended(f[2], f[3]), not f[2].get("note"))):   # (#2140: a noted one first)
            v = out.lists[n]
            rid, whole, name = _names(out, v["org"], kind, x, det)
            taken = seen.had(n, ("id", rid)) or seen.had(n, ("whole", whole)) or seen.had(n, ("bare", name)) or seen.had(n, name[:3]) \
                or not rid and seen.had(n, ("name", name))
            seen.add(n, ("whole", whole), ("name", name), *([("id", rid)] if rid else [("bare", name)]))
            if taken:
                continue
            last, on = newest.get(v["org"]) or (None, ())
            if last and kind == "events" and x["k"] == "med" and _before(v, last) and x["t"][:10] <= last["day"] \
                    and not _ended(x, det, last["day"] + "T99") and on.isdisjoint({("id", rid), ("whole", whole), ("title", _line(x["title"]))}):
                det = {**det, "status": common.LAST_LISTED + v["day"]}
                x = {**x, "sub": " · ".join(s for s in (det.get("instructions"), det["status"]) if s)}
                what = ", ".join(s for s in (x["title"], det.get("instructions")) if s)
                what = what if len(what) <= 150 else what[:149] + "…"
                if _same(x, det) not in on:   # (one renewed is on the list, so the note doesn't name it)
                    note = other if ("title still", _line(x["title"])) in on else gone
                    note.setdefault(last["day"], set()).add(f"{what} (last on {v['day']})")
                if ":h:" in x["key"]:   # a key of what it says, so not the listing's own: that's new if it's listed again
                    x["key"] += ":last"
            if kind == "events":
                out.add(x["t"], x["k"], x["title"], x["sub"], det, key=x["key"], ver=x.get("ver"))
            else:
                key = out.unique(x["key"], kind, *whole, x.get("status"))
                (out.problems if kind == "problems" else out.family).append({**x, "key": key})
    some = lambda meds: "; ".join(sorted(meds)[:20]) + (f"; and {len(meds) - 20} more" if len(meds) > 20 else "")   # noqa: E731
    said = []
    for day, meds in sorted(gone.items()):
        one = len(meds) == 1
        said.append(f"Left out of the current medicines, as the newest visit's list ({day}) doesn't have {'it' if one else 'them'}: "
                    f"{some(meds)}. "
                    f"The records don't say whether {'it was' if one else 'they were'} stopped. "
                    f"If {'it' if one else 'one'}'s still taken, add it under Medications.")
    said += [f"Listed with other directions on the newest visit's list ({day}): {some(meds)}." for day, meds in sorted(other.items())]
    undated = sorted(out.undated - {x["title"] for v in out.lists for kind, x, _ in v["items"] if kind == "events"})
    if undated:
        said.append(ccda.undated_said("The visit records", undated))
    if out.unread:
        said.append(f"The visit records' sections Sanguity doesn't read were left out: {ccda.sections_said(out.unread)}.")
    out.warnings[:0] = said


# ------------------------------------------------------------------ the importer

def _export(out, files, root, parts, org=None, tag=None):
    mark, named = len(out.warnings), org is not None   # the visit records' warnings go here, first, as they always have
    if org is None:
        orgs = collections.Counter(o for o in _cda_orgs(files, root) if o)
        org = orgs.most_common(1)[0][0] if orgs else ""   # the health system, as its own visit records name it
    tag = (org or None) if tag is None else (tag or None)
    adm_rel = root + "admissions.json"
    if parts.get("results"):
        tr = _load_json(files, parts["results"], out)
        if tr is not None:
            _results(out, tr, parts["results"], org, tag, infer_stays=adm_rel not in files)
    if adm_rel in files:
        adm = _load_json(files, adm_rel, out) or {}
        for x in adm.get("admissions") or []:
            if isinstance(x, dict) and x.get("admit") and x.get("discharge"):
                st = stay(x["admit"], x["discharge"], x.get("where", ""), org, "Visit list")
                out.add(st["t"], "stay", st["title"], st["sub"], st["detail"], end=st["end"],
                        key=_hkey(x["admit"][:10], "stay", x.get("where", ""), org))
    if parts.get("messages"):
        msg = _load_json(files, parts["messages"], out)
        long_full = (_load_json(files, parts["long"], out) or {}) if parts.get("long") else {}
        if msg is not None:
            _messages(out, msg, long_full, org)
    if parts.get("letters"):
        let = _load_json(files, parts["letters"], out)
        if let is not None:
            _letters(out, let)
    _documents(out, files, root, org)
    cda = types.SimpleNamespace(warnings=[])
    cda.left = common.LeftOut(cda.warnings, out.left.kinds)
    read = LISTS + (("results",) if parts.get("results") else ())   # its results are the export's own
    for doc in _cda_docs(cda, files, root):   # one at a time (#1186)
        if named:   # named by the caller (build.py, from sources.json): the visit records' stays and visits use it too
            doc.org = org
            doc.src = org or doc.src
        ccda.whose(doc.root)
        _lists(out, doc, org or root)   # (its folder, where no record of the export names a health system)
        out.unread.update(ccda.unread_sections(doc, read))
        _weights(out, doc, org)
        _vitals(out, doc, tag)
        ee = ccda._f(doc.root, "h:componentOf/h:encompassingEncounter")
        if ee is not None:
            ccda._visit(doc, out, ee)
        del doc, ee
    out.warnings[mark:mark] = cda.warnings


def _fold_external(out):
    """build.py's last steps on the series: "... (External)" series fold into their canonical one (same units only),
    and a source's copy of another's result that day goes (the export's own wins: it sorts first). One source's same
    value at two times of a day is two results."""
    for ext, canon in list(ext_alias().items()) + [(n, n[:-len(" (External)")]) for n in list(out.labs)
                                                   if n.endswith(" (External)") and n not in ext_alias()]:
        if ext in out.labs and canon in out.labs:
            a, b = out.labs[ext], out.labs[canon]
            if not a["unit"] or not b["unit"] or unit_split(a["unit"]) == unit_split(b["unit"]):
                b["pts"] += [p[:6] + ["EXT"] + p[7:] for p in a["pts"]]
                b["txt"] += a["txt"]
                out.panel_votes[canon].update(out.panel_votes[ext])
                del out.labs[ext]
    for s in out.labs.values():
        when = 16 if s.get("vital") else 10   # vitals: the same reading at the same minute (two the same day are two)
        seen, keep = {}, []   # {(day, value): (whose it is, {its times})}
        src = lambda p: (p[6] if len(p) > 6 else "") or ""   # noqa: E731
        for p in sorted(s["pts"], key=lambda p: (p[0][:when], src(p) == "EXT", src(p))):
            whose, times = seen.setdefault((p[0][:when], round(p[1], 4)), (src(p), set()))
            if not times or whose == src(p) != "EXT" and p[0][:16] not in times:
                times.add(p[0][:16])
                keep.append(p)
        s["pts"] = keep


def _series_list(out):
    series = []
    for name, s in out.labs.items():
        pts = sorted(s["pts"], key=lambda p: (p[0], p[1]))
        votes = out.panel_votes[name]
        base = re.sub(r" \([^()]*\)$", "", name)          # "Hemoglobin (g/L)" is still hemoglobin, for its key
        canon = None if s.get("apart") else canonical_lab(name) or canonical_lab(base)   # (never the blood test's code)
        loinc = (loinc_of(canon) if canon else None) or s.get("loinc")   # vitals carry their own LOINC code
        key = (f"loinc:{loinc}" if loinc else f"{NAME}:component|{s['code']}" if s.get("code")
               else f"{NAME}:name|{name.strip().lower()}")
        series.append({"name": name, "unit": s["unit"], "panel": votes.most_common(1)[0][0] if votes else "",
                       "n": len(pts), **({"loinc": loinc_of(name)} if loinc_of(name) else {}),
                       "key": key, "pts": pts, "txt": text_results(s["txt"])})
    groups = collections.defaultdict(list)   # one code in several units: each adds "|<unit as reported>"
    for s in series:
        groups[s["key"]].append(s)
    for group in groups.values():
        if len(group) > 1 and len({g["unit"] for g in group}) > 1:
            for g in group:
                g["key"] += f"|{g['unit']}"
    shared = collections.Counter(s["key"] for s in series)   # still shared: two names, one code, one unit
    for s in series:
        if shared[s["key"]] > 1:
            s["key"] += f"|{s['name'].strip().lower()}"
    series.sort(key=lambda s: (-s["n"], s["name"]))
    return series


@says_impossible_dates
def parse(files, org=None, tag=None):
    """Turn the Epic MyChart exports in an upload into data.json-shaped records: {"data": {...}, "warnings": [...]}.

    `org` names the health system instead of the visit records' custodian ("" for none), and `tag` is the source tag
    on lab points and lab days instead of the organisation's name ("" for none): build.py takes both from sources.json."""
    roots = _roots(files)
    if not roots:
        raise ValueError("This doesn't look like an Epic MyChart export: there's no test-results/, messages/ or "
                         "letters/ folder with the JSON files the export tool writes.")
    out = _Out()
    more = _more(files, roots)
    passed_over(*(r for r in reads(files) if r not in more and not r.lower().endswith((".csv", ".tsv"))))   # (those hold records)
    for rel in more:
        name = re.sub("[“”]", '"', rel if len(roots) > 1 else rel.rsplit("/", 1)[-1])
        out.left.add(None, None, NotRead(f"Not read in this import: “{name if len(name) <= 80 else '…' + name[-79:]}”. Sanguity reads one file of this kind from an export.", rel, why=True))
    for root, parts in roots.items():
        _export(out, files, root, parts, org, tag)
    out.left.say()
    _add_lists(out)
    _fold_external(out)
    if out.odd_units:
        out.warnings.append(units_not_known(out.odd_units))
    if out.not_finite[0]:
        out.warnings.append(not_finite_left_out(out.not_finite[0]))
    series = _series_list(out)
    out.events.sort(key=lambda e: e["t"])
    if not (out.events or series or out.problems or out.family):
        if out.warnings:
            raise ValueError("Nothing in the Epic MyChart export could be read. " + " ".join(out.warnings[:3]))
        out.warnings.append("The Epic MyChart export was read but held no results, messages, letters, documents or visits.")
    data = {"events": out.events, "details": out.details, "labs": series, "costs": [], "upcoming": [], "problems": out.problems,
            "clinicWeights": sorted(out.weights.values())}
    if out.family:
        data["familyHistory"] = out.family
    return {"data": data, "warnings": out.warnings}
