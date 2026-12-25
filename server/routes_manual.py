"""Records typed in on the import page (issue #27, hand entry): lab results and every other kind Sanguity imports.

  GET  /api/lab-names                   lab-aliases.json's canonical test names, for the test field's suggestions
  GET  /api/lab-test-pages              "What is this test?" pages by LOINC code and lab name (lab_pages.py, #163)
  GET  /api/explanations               what a lab, panel, unit or word means, in plain words (explanations.py, #1520)
  POST /api/profiles/{pid}/manual       {"rows": [...], "items": [...], "save": false}: read them, say what each became
                                        {"rows": [...], "items": [...], "save": true}: the same, then save them as one import
                                        "keep_duplicates": true also saves what the profile has already

rows are lab results: date, time, test, value, unit, range (or low and high), flag and lab, as text. Each is read by
the CSV importer's own row reader (csv_labs.read_row) and the result is built by its build(), so a typed result is
the same as that result in a spreadsheet: the same source keys, canonical names, ranges and flags. Only the source
tag on the points ("Typed in") differs. A test name matched to a series on an earlier import's preview (labmap.py:
remembered for hand entry, else for a spreadsheet) goes into that series here too, in the readback and when saved.

items are the other kinds: {"kind": "visit" | "stay" | "procedure" | "imaging" | "study" | "med" | "rx" | "problem" |
"immunization" | "claim" | "payment" | "upcoming" | "vitals" | "home" | "home_bp" | "home_glucose" | "home_temp" |
"home_spo2" | "height" | "workout" | "document", <field>: <text>...}; manual_items.py
lists each kind's fields and what it becomes. Both lists are optional (a body with only "rows" works as it always
has), and one save may hold any mix of them. A document's file isn't in the body (the API's bodies stay under nginx's
64 KB cap): the page sends it through the upload routes first (routes_uploads.py: nginx's upload route and its
limits) and names the finished upload and the file in it ("upload", "file"). The file stays where the upload stored
it, sealed, and is indexed as a document of the import. It's checked as a file added on the Documents page is
(doc_add.check): a check (save false) reads only its size and type; a save opens it, and a picture saved without its
metadata is written to a new upload of its own, the one sent losing that file, also when its record is left out as a
duplicate. A file removed while it was being checked refuses the save (409): nothing is saved (_Files).

The readback says, per row and per record: ok, its problems (records also "fields": {field: problem}, for the page to
mark), notes, what it became (a record's "summary", and "summary_parts": that line split at its own dates, the dates
at the odd places, as stored, for the page to write in the person's format, #317), and "duplicate" when the profile
has it already. Duplicates are found by the import preview's own check (preview.find over everything typed, as format
"manual"), and for home measurements and workouts in the profile's watch summary. A typed result already here is
read by that check's one rule, an upload's (#868): left out with its row, a duplicate, or kept with its row, a copy,
its row's "copy" saying what it brings ("range", "flag", or "row": the result here from another report of it), and
saved and counted as typed, with an Undo. A row or record that can't be read,
or that repeats another typed in the same save, is refused with its reason, and nothing is saved until everything
reads. Duplicates are left out of a save, as the preview leaves them out of an upload, unless keep_duplicates; a save
of nothing but duplicates is refused.

A save is one import (records.store, origin "manual", format "manual"), run through importers.check() first, in a
transaction with its documents and its activity log entry ("import", {"importer": "manual", "counts"}, with how many
of each kind were typed in counts["typed"]); the counts are kept on the import too (imports.note), for its history
entry (#517). Home measurements and workouts are saved as that import's own watch data
(watch_store.save_import with its id). So undoing the import (history.py) takes all of it away: the records, the
documents and the uploads holding their files, and the watch data. Owners and editors only; the CSRF check in
main.guard covers the POST like every other change.

Readings typed in at home (#224) are watch data too; one the phone or an earlier save has already is a duplicate, one
typed again for its minute with other values says it replaces it, as does a weight or a step count typed in for a day
the profile has another for (#822: the phone's scale's, an export's, or one typed in before), which it's shown over. A height typed in goes into About this person's
history (routes_person.apply, in the same transaction, logged as that setting's change), not the import: undo leaves
it; a save of heights alone makes no import (import_id None). One dated before the birth date is refused here.
"""
import collections, hashlib, json, os, types
from datetime import timedelta
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import (activity, crypto, db as dbm, doc_add, importers as registry, jobs, labmap, manual_items, oop, person, phone, preview,
               profiles as prof, records, routes_person, unitchoices, unitreview, uploads, watch_store)
from . import clock, lab_pages   # "What is this test?" pages (#163)
from . import explanations   # what records mean, in plain words (#1520)
from .importers import common, csv_labs
from .main import _client_ip, get_db, need, user

router = APIRouter()

NAME = "manual"            # imports.origin and imports.format, and the activity log's importer
SOURCE = "Typed in"        # source tag on the points, shown on Trends
MATCHED_AS = (NAME, csv_labs.NAME)   # whose remembered lab-name matches apply, in this order: typed rows are built as a CSV's
MAX_ROWS = 200             # the API's bodies stay under nginx's 64 KB cap
MAX_ITEMS = 100
FIELDS = ("date", "time", "test", "value", "unit", "range", "low", "high", "flag", "lab")
WHY = {"with no test name": "needs a test name", "with no date": "needs a date",
       "with a date that couldn't be read": "has a date that couldn't be read", "with no value": "needs a value"}


class Row(BaseModel):
    date: str = Field("", max_length=40)
    time: str = Field("", max_length=20)
    test: str = Field("", max_length=120)
    value: str = Field("", max_length=60)
    unit: str = Field("", max_length=30)
    range: str = Field("", max_length=60)
    low: str = Field("", max_length=20)
    high: str = Field("", max_length=20)
    flag: str = Field("", max_length=60)   # as printed, or as pasted (#835): read by the one rule
    lab: str = Field("", max_length=120)


class UnitPick(BaseModel):
    choice: Literal["apart", "alias", "other", "together"]
    target: Optional[str] = Field(None, max_length=labmap.NAME_MAX)
    key: Optional[str] = Field(None, max_length=64)


class Rows(BaseModel):
    rows: List[Row] = Field(default_factory=list, max_length=MAX_ROWS)
    items: List[Dict[str, Any]] = Field(default_factory=list, max_length=MAX_ITEMS)
    units: Dict[str, UnitPick] = Field(default_factory=dict, max_length=MAX_ROWS)
    save: bool = False
    keep_duplicates: bool = False


@router.get("/api/lab-names")
def lab_names(s=Depends(user)):
    """The canonical names results are charted under (no personal data: the app's own list)."""
    return sorted(common.lab_defs(), key=str.lower)


@router.get("/api/lab-test-pages")
def lab_test_pages(s=Depends(user)):
    """"What is this test?" links (#163): the bundled pages, by code and name (no personal data: the app's own table)."""
    return lab_pages.index()


@router.get("/api/explanations")
def explanations_(s=Depends(user)):
    """What a lab, a panel, a unit or a word on the page means, in plain words (#1520): the bundled text, the same for
    everyone (no personal data: the app's own content). Never what a result means."""
    return explanations.index()


def _display(t):
    return t[:10] if t.endswith("T12:00:00") else t[:16].replace("T", " ")


def read(rows):
    """[(row number, result or None, [problems], [notes])] for the non-empty rows, numbered from 1 as shown."""
    cells = [{f: " ".join((getattr(r, f) or "").split()) for f in FIELDS} for r in rows]
    order, guessed = csv_labs.date_order(c["date"] for c in cells)
    out, seen = [], {}
    for n, c in enumerate(cells, start=1):
        if not any(c.values()):
            continue
        problems, notes = [], []
        if guessed and csv_labs.guessed_date(c["date"], guessed):
            problems.append(f"has a date, {c['date']}, that could be day/month or month/day: write it as YYYY-MM-DD")
            out.append((n, None, problems, notes))
            continue
        r, why = csv_labs.read_row(lambda f: c.get(f, ""), False, order, True)
        if why:
            problems.append(WHY.get(why[0], why[0]) + (f" ({c['date']})" if why[1] else ""))
            out.append((n, None, problems, notes))
            continue
        if r["t"][:10] > (clock.today() + timedelta(days=1)).isoformat():   # a day's slack for a time zone ahead, as a
            problems.append(f"has a date after today ({c['date']})")       # home reading's (manual_items._home_when, #1356)
        ident = csv_labs._identity(r)
        if ident in seen:
            problems.append(f"repeats row {seen[ident]}")
        seen.setdefault(ident, n)
        if r["x"] is None:
            notes.append("not a number: kept as a text result, not charted")
        if (c["range"] or c["low"] or c["high"]) and r["lo"] is None and r["hi"] is None:
            notes.append("the range couldn't be read, so it isn't used for the flag")
        if not common.flag_known(c["flag"]):   # (#835: by the one rule's words, as a spreadsheet's Flag column is read)
            notes.append(f"flag {c['flag']!r} isn't one that's read, so the range alone flags it")
        out.append((n, r, problems, notes))
    return out


def _matched(db, pid, got):
    """{row number: series name} for rows whose test name was matched to a series before, in this profile or for
    every profile (labmap.remembered, #927)."""
    idents = {n: (r["test"], r["unit"], r["loinc"] or "") for n, r, _, _ in got
              if r and not common.canonical_lab(r["test"], r["loinc"])}
    return {n: f["target"] for n, f in labmap.remembered(db, pid, MATCHED_AS, idents).items() if f["target"]}


def _describe(n, r, problems, notes, matched=None, dup=False, copy=None):
    """A row as the page's check line says it. edge: whether its one-sided range leaves its limit out ("<" for "<5",
    ">" for ">60", "" else: common.range_edge, #780), so the line says "< 5" or "≤ 5" as Labs will (#826). cmp: its
    value's comparator where it's given as a bound ("=<5" is "<=" 5: csv_labs.read_row's, common.comparator), so the line
    says "≤ 5 U/L", not "5 U/L" (#875). copy: what its result, already here, brings, kept with its row (#868: "range",
    "flag" or "row"), which the line says."""
    d = {"row": n, "ok": not problems, "problems": problems, "notes": notes, "duplicate": dup, "copy": copy}
    if r:
        d.update(date=_display(r["t"]), name=(matched or {}).get(n) or common.canonical_lab(r["test"], r["loinc"]) or r["test"],
                 value=r["x"], cmp=r.get("cmp") or "", text=r["reported"] if r["x"] is None else None, unit=r["unit"], low=r["lo"],
                 high=r["hi"], edge=r.get("edge") or "", flag=r["flag"])
    return d


# ---------------------------------------------------------------- the other kinds of record (manual_items.py)

GONE = "has a file that isn't uploaded any more: choose it again"

class _Files:
    """The files one request's typed records name, checked as the Documents page checks one (doc_add.check). A check
    (who None) reads each one's size and type. A save (who: the account saving) opens it, and where what's to be stored
    differs from what was sent (a picture's metadata taken out) writes that to a new upload, receiving. Under the
    save's write lock, gone() says which files were removed since they were checked, and keep() makes the copies the
    save uses ready; close() discards the others."""

    def __init__(self, db, pid, who=None):
        self.db, self.pid, self.who = db, pid, who
        self.stored, self.seen, self.made, self.kept = None, {}, [], set()
        self.sources = {}   # the sealed file a record gets -> (the upload sent, its file there, that file's sealed path)
        self.copies = {}   # new sealed file, of those -> its upload
        self.documents = None   # the sealed files the profile's documents are stored in, read once (_held)
        self.deadline = doc_add._monotonic() + doc_add.CHECK_SECONDS

    def find(self, upload_id, name):
        """((the sealed file a typed record names, its ext), None) or (None, why it can't be used)."""
        if self.stored is None:
            self.stored = {(u, rel): path for u, rel, path in uploads.stored_files(self.db, self.pid)}
        if (upload_id, name) not in self.seen:
            self.seen[upload_id, name] = self._check(upload_id, name)
        return self.seen[upload_id, name]

    def _check(self, upload_id, name):
        gone = None, GONE
        path = self.stored.get((upload_id, name))
        if not path or not os.path.isfile(path):
            r = self.db.execute("SELECT state FROM uploads WHERE id=? AND profile_id=?", (upload_id, self.pid)).fetchone()
            if r and r["state"] == "receiving":
                return None, "has a file that's still being uploaded"
            return gone
        path, sent = os.path.realpath(path), []

        def read():
            if self.who is None:
                return next(crypto.iter_file(path), b"")[:1024]
            sent.append(crypto.read_file(path))
            return sent[0]
        try:
            size = crypto.plain_size(path)
            if size is None:
                return gone
            got = doc_add.check(name, size, read, False, self.deadline, full=self.who is not None,
                                heic=doc_add.HEIC_ATTACHED)
        except doc_add.Refused as e:
            return None, "has a file that was refused: " + str(e).rstrip(".")
        except FileNotFoundError:   # saved from another tab just now
            return gone
        stored = path
        if got.data is not None and got.data != sent[0]:
            up, stored = doc_add.new_upload(self.db, self.pid, self.who, self.made, name, got.data)
            self.copies[stored] = up
        self.sources[stored] = upload_id, name, path
        return (stored, got.ext), None

    def gone(self, used):
        """Of the sealed files the save's documents are stored in (used), those whose upload, the one holding it or the
        one it was copied from, no longer is ready with the file sent: removed while it was being checked."""
        def there(upload_id, name, path):
            where = uploads.folder(self.pid, upload_id)
            return any(e["p"] == name and os.path.realpath(os.path.join(where, e["f"])) == path
                       for e in uploads.ready_entries(self.db, self.pid, upload_id))
        return {f for f in used if f in self.sources and not there(*self.sources[f])}

    def keep(self, used):
        """In the save's transaction: the copies its documents are stored in (used: their sealed files) made ready, and
        every file copied, its record kept or not, taken out of the upload sent, unless that holds it for something
        else."""
        keep = [up for copy, up in self.copies.items() if copy in used]
        dbm.after_commit(self.db, lambda: self.kept.update(keep))
        for up in keep:
            uploads.ready_in(self.db, self.pid, up)
        for copy in self.copies:
            sent, name, path = self.sources[copy]
            if not self._held(sent, path):
                uploads.take_out(self.db, self.pid, sent, {name})

    def _held(self, upload_id, path):
        """Whether the upload's file at path stays: an import has read the upload, a loaded export put it back, or a
        document is stored in that file."""
        if self.db.execute("""SELECT 1 FROM jobs WHERE upload_id=? UNION ALL
                              SELECT 1 FROM uploads WHERE id=? AND put_back != 0""", (upload_id, upload_id)).fetchone():
            return True
        if self.documents is None:
            rows = self.db.execute("SELECT path FROM documents WHERE profile_id=? AND path IS NOT NULL", (self.pid,))
            self.documents = {os.path.realpath(crypto.dec(d["path"])) for d in rows}
        return path in self.documents

    def close(self):
        for up in self.made:
            if up not in self.kept:
                uploads.discard(self.db, self.pid, up)


def read_items(db, pid, items, files):
    """[record read (manual_items.read)] for the non-empty items, numbered from 1 as sent; files: a _Files."""
    cleaned = [(n, it, *manual_items.clean(it)) for n, it in enumerate(items, start=1)]
    cleaned = [c for c in cleaned if not manual_items.is_empty(c[2], c[3])]
    order, guessed = csv_labs.date_order([d for c in cleaned for d in manual_items.dates_of(c[3])])
    out, seen = [], {}
    for n, it, *_ in cleaned:
        rec = manual_items.read(n, it, order, guessed, files.find)
        if rec["ok"] and rec.get("ident") is not None:
            if rec["ident"] in seen:
                rec["problems"].append(f"repeats record {seen[rec['ident']]}")
                rec["ok"], rec["parts"] = False, None
            seen.setdefault(rec["ident"], n)
        out.append(rec)
    return out


def _combine(lab, items):
    """The lab rows' data and the records' data as one object."""
    data = {k: list(lab.get(k) or []) for k in ("events", "labs", "costs")}
    data["details"] = {str(k): v for k, v in (lab.get("details") or {}).items()}
    data["events"] += items["events"]
    data["details"].update({str(k): v for k, v in items["details"].items()})
    data["labs"] += items["labs"]
    data["costs"] += items["costs"]
    data.update({k: v for k, v in items.items() if k not in records.ROWS})
    return data


def _duplicates(db, pid, data, lab, got, origin, have_watch):
    """(preview.find's duplicates, {row number: duplicate?}, {record number: "all" | "some"} of its parts, {row number:
    what it brings}). A row's result already here is a duplicate, left out with its row, or kept with it, a copy, and
    what it brings said (#868: preview.find's one rule, an upload's too): "range", "flag", or "row" (its own row, the
    result here from another report of it)."""
    dups = preview.find(db, pid, NAME, data)
    by_key = {e.get("key"): str(e["id"]) for e in lab.get("events") or [] if e.get("k") == "labitem"}
    said = {at[0]: dups["brings"][i][n] for i, ns in dups["at"].items() for n, at in ns.items() if n in dups["brings"].get(i, {})}
    rows = {n: by_key.get(csv_labs._key(r)) in dups["events"] for n, r, p, _ in got if r and not p}
    copies = {n: said[by_key.get(csv_labs._key(r))] for n, r, p, _ in got if r and not p and by_key.get(csv_labs._key(r)) in said}
    offset = len(lab.get("labs") or [])
    index = {k: offset + i for i, s in enumerate(data["labs"][offset:]) for k in (s["name"], s.get("reported")) if k}   # (built's name, #1102)
    parts = collections.defaultdict(list)   # record number -> [is each of its parts a duplicate]
    for eid, n in origin["events"].items():
        parts[n].append(eid in dups["events"])
    for (name, i), n in origin["points"].items():
        parts[n].append(i in dups["points"].get(index[name], ()))
    for (path, i), n in origin["meta"].items():
        parts[n].append(i in dups["meta"].get(path, ()))
    watch_dup = manual_items.watch_duplicates(have_watch, origin["watch"], phone.zone(db))
    for n, _ in origin["watch"]:
        parts[n].append(n in watch_dup)
    found = {n: "all" if all(xs) else "some" for n, xs in parts.items() if any(xs)}
    return dups, rows, found, copies


def _item(rec, dup=None):
    d = {"n": rec["n"], "kind": rec["kind"], "label": rec.get("label") or rec["kind"], "ok": rec["ok"],
         "problems": rec["problems"], "fields": rec.get("fields") or {}, "notes": list(rec.get("notes") or []),
         "summary": rec.get("summary"), "summary_parts": rec.get("summary_parts"), "duplicate": dup == "all"}
    if dup == "some":
        d["notes"].append("part of it is in this profile already, and that part won't be saved again")
    return d


def _without_watch_dups(watch, origin, found, keep):
    """The watch summary less the points, workouts and readings of records whose watch data the profile has already."""
    if not watch or keep:
        return watch
    drop = {part[:3] if part[0] in "mr" else part[:2] for n, part in origin if found.get(n)}
    metrics = [{**m, "pts": [p for p in m["pts"] if ("m", m["key"], p[0]) not in drop]} for m in watch["metrics"]]
    metrics = [m for m in metrics if m["pts"]]
    exercise = [w for w in watch["exercise"] if ("w", w["key"]) not in drop]
    readings = {lst: [r for r in watch[lst] if ("r", lst, r[0]) not in drop] for lst in manual_items.APP_AT if watch.get(lst)}   # #224
    readings = {lst: rows for lst, rows in readings.items() if rows}
    return {"metrics": metrics, "exercise": exercise, **readings} if metrics or exercise or readings else None


# ---- heights typed in (#224): into About this person's history (person.py), apart from the import

def _heights(db, pid, recs):
    """{record number: "all"} for the heights typed that the history has already, from the history as stored
    (routes_person). One dated before the birth date is refused (its record marked, as person.check_together would
    refuse it); one replacing that day's says so in its notes."""
    typed = [r for r in recs if r["ok"] and r["kind"] == "height"]
    if not typed:
        return {}
    have = routes_person._values(db, pid)
    by_day, dup = {h["date"]: h for h in have["heights"]}, {}
    for r in typed:
        h = r["parts"]["heights"][0]
        old = by_day.get(h["date"])
        if have["birthDate"] and h["date"] < have["birthDate"]:
            why = f"has a date before the birth date in About this person ({have['birthDate']})"
            r.update(ok=False, parts=None, problems=[why], fields={"date": why})
        elif old and abs(old["cm"] - h["cm"]) < 0.05:
            dup[r["n"]] = "all"
        elif old:
            r["notes"].append(f"replaces the height of that day in About this person ({person.text(old['cm'], old['unit'])})")
    return dup


def _have_labs(db, pid):
    """The profile's charted lab series from the cached records page (no reassembly per keystroke)."""
    got = records.page(db, pid)
    return (json.loads(got[0]).get("labs") or []) if got else []


def _row_series(got, raw_lab, results):
    """{series index in raw_lab['labs']: [1-based typed row numbers]} for the valid lab rows."""
    if not results:
        return {}
    series_names = csv_labs._series_names(results)
    idx_by_name = {s["name"]: i for i, s in enumerate(raw_lab.get("labs") or []) if isinstance(s, dict)}
    out = {}
    for n, r, p, _ in got:
        if not r or p:
            continue
        key = (*csv_labs._test(r), csv_labs._unit_key(r["unit"]))
        sname = series_names.get(key) if r["x"] is not None else series_names.get(key, csv_labs._base_name(r))
        if sname in idx_by_name:
            out.setdefault(idx_by_name[sname], []).append(n)
    return out


def _rows_label(ns):
    if len(ns) == 1:
        return f"Row {ns[0]}"
    if len(ns) == 2:
        return f"Rows {ns[0]} and {ns[1]}"
    return "Rows " + ", ".join(str(n) for n in ns[:-1]) + f" and {ns[-1]}"


def _unit_missing_msg(e, ns):
    verb = "needs" if len(ns) == 1 else "need"
    if e.get("exact") and (e.get("same") == "profile" or e["kind"] == "chart"):
        return f"{_rows_label(ns)} {verb} a unit choice: this profile charts {e['test']} in {e['to_unit']}."
    if e.get("exact"):
        return f"{_rows_label(ns)} {verb} a unit choice: {e['test']} is in {e['unit']} and {e['to_unit']}."
    if e.get("kind") == "split":
        return f"{_rows_label(ns)} {verb} a unit choice: {e['test']} is in {e['unit']} and {e['to_unit']}, and Sanguity can't convert between them."
    return f"{_rows_label(ns)} {verb} a unit choice: Sanguity can't convert {e['unit']} to this test's {e['to_unit']}."


def _unit_key(e):
    """Deterministic identity for a unit question, independent of its positional u:<i> ref."""
    raw = json.dumps([e["kind"], e["test"], common.unit_key(e["unit"]), common.unit_key(e["to_unit"])],
                     ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _unit_plan(db, pid, lab):
    if not lab.get("labs"):
        return {"asked": [], "ids": []}
    # (no lab names are asked about here; an answer remembered, kept as its own chart too, isn't asked for again)
    lab_plan = {"auto": {}, "listed": [], "ids": labmap.remembered_refs(db, pid, MATCHED_AS, lab), "targets": []}
    return unitreview.plan(db, pid, NAME, lab, lab_plan, have=_have_labs(db, pid), one_choice=True)[1]


@router.post("/api/profiles/{pid}/manual")
def manual(pid: int, body: Rows, request: Request, s=Depends(user), db=Depends(get_db)):
    """Check typed results and records, and with save, store them. A refusal (400) says which and why, and saves
    nothing."""
    need(db, s, pid, "editor")
    attached = _Files(db, pid, s["id"] if body.save else None)
    try:
        return _manual(pid, body, request, s, db, attached)
    except uploads.UploadError as e:
        raise HTTPException(e.status, str(e)) from None
    finally:
        attached.close()


def _manual(pid, body, request, s, db, attached):
    c = checked(db, pid, body, attached)
    return save(db, pid, body, s, c, attached, request, _client_ip(request)) if body.save else c.answer


def checked(db, pid, body, attached, own=None, codes=None, charted=None):
    """What body's rows and items became, as save() takes it, "answer" the readback; nothing is saved. own: {row number: the
    series its results go in whatever the list or a remembered match says of its test's name, which is that series' own}.
    codes: {row number: (that series' code, its name)} where it's one of several of its name, told apart by their codes.
    charted: {row number: its test's name} where the test has a chart in its unit already, whatever other unit is typed beside it."""
    own = own or {}
    records.typed(body.model_dump())   # (#1561, #1892) a lone surrogate typed: 400, never stored as U+FFFD
    if any(len(k) > 20 for k in body.units):
        raise HTTPException(400, "Invalid unit choice reference.")
    got = read(body.rows)
    kept = labmap.as_reported(db, pid)   # (#1337) names typed as a choice remembered for them, never renamed by the list
    kept = [n for imp in MATCHED_AS for n in kept.get(imp, [])] + sorted({n for n in own.values() if common.canonical_lab(n) not in (None, n)})
    with common.as_reported(kept):
        matched = _matched(db, pid, got)
        results = [r for _, r, p, _ in got if r and not p]
        raw_lab = csv_labs.build(results, source=SOURCE, sub=SOURCE) if results else {}
        lab, _, matches = labmap.apply_remembered(db, pid, MATCHED_AS, raw_lab) if results else ({}, {}, [])
        row_series = _row_series(got, raw_lab, results)
        lab = _as_own(lab, raw_lab, row_series, own)
        if charted:   # (under its test's name the records put it on that chart; by its unit's too, "Neutrophils (k/ul)", it'd have another)
            lab = labmap.apply(lab, {f"s:{i}": charted[ns[0]] for i, ns in row_series.items() if len({charted.get(n) for n in ns}) == 1 and ns[0] in charted})
        if codes:
            lab = _with_codes(lab, row_series, codes)
    unit_plan = _unit_plan(db, pid, lab)
    unit_rows = {e["ref"]: sorted({n for i in e["of"] for n in row_series.get(i, ())}) for e in unit_plan["asked"]}
    unit_keys = {e["ref"]: _unit_key(e) for e in unit_plan["asked"]}
    recs = read_items(db, pid, body.items, attached)
    base = max([e["id"] for e in lab.get("events") or []], default=0)
    found_heights = _heights(db, pid, recs)   # #224, before building: one refused isn't built
    built, origin = manual_items.build([r for r in recs if r["ok"]], base_id=base)
    vitals, more = labmap.keep_charted(db, pid, MATCHED_AS, built["data"])   # a vital charted under another name goes there (#1102)
    matches = matches + more
    data = _combine(lab, vitals)
    have_watch = watch_store.load(db, pid) if origin["watch"] else None
    dups, dup_rows, found, copy_rows = _duplicates(db, pid, data, lab, got, origin, have_watch)
    seen = (dups, dict(found))   # asked again under the write lock before saving (#592)
    found.update(found_heights)
    for n, notes in manual_items.watch_replaces(have_watch, origin["watch"], phone.zone(db)).items():   # typed again, other values (#224);
        next(r for r in recs if r["n"] == n)["notes"].extend(notes)   # a weight or steps for a day there's one (#822)

    with common.as_reported(kept):
        shown = [_describe(*x, matched, dup_rows.get(x[0], False), copy_rows.get(x[0])) for x in got]
    items = [_item(r, found.get(r["n"])) for r in recs]
    public_units = [{**unitreview.public(e), "rows": unit_rows[e["ref"]], "key": unit_keys[e["ref"]]} for e in unit_plan["asked"]]
    bad = [f"Row {n} {'; '.join(p)}." for n, _, p, _ in got if p]
    bad += [f"Record {r['n']} ({(r.get('label') or 'record').lower()}) {'; '.join(r['problems'])}." for r in recs if r["problems"]]
    n_dups = sum(1 for d in dup_rows.values() if d) + sum(1 for d in found.values() if d == "all")
    answer = {"rows": shown, "items": items, "units": public_units, "problems": bad, "duplicates": n_dups}
    return types.SimpleNamespace(answer=answer, got=got, recs=recs, shown=shown, items=items, bad=bad, n_dups=n_dups, results=results, raw_lab=raw_lab, lab=lab,
                                 matches=matches, row_series=row_series, unit_plan=unit_plan, unit_rows=unit_rows, unit_keys=unit_keys, built=built,
                                 origin=origin, data=data, dups=dups, dup_rows=dup_rows, copy_rows=copy_rows, found=found, seen=seen)


def _as_own(lab, raw_lab, row_series, own):
    """lab with the series a remembered match named, all of whose rows are own's (checked), under the name they came with."""
    back = {f"s:{i}": raw_lab["labs"][i]["name"] for i, ns in row_series.items() if all(n in own for n in ns)}
    return labmap.apply(lab, {ref: name for ref, name in back.items() if lab["labs"][int(ref[2:])]["name"] != name})


def _with_codes(lab, row_series, codes):
    """lab with the series whose rows all go in one series of codes (checked) under its name and with its code, not the one its name was lent."""
    labs = list(lab["labs"])
    for i, ns in row_series.items():
        of = {codes.get(n) for n in ns}
        if len(of) == 1 and (one := next(iter(of))):
            labs[i] = {**labs[i], "name": one[1], "loinc": one[0], "key": f"loinc:{one[0]}|{labs[i]['unit']}"}
    return {**lab, "labs": labs}


def save(db, pid, body, s, c, attached, request=None, ip=None):
    """Save what checked() read of body (c) as one import, for the account s: the answer, or a JSONResponse saying why
    nothing was saved. request: for a height's entry in the activity log alone, so none where there's no height."""
    got, recs, shown, items, bad, results, lab, unit_plan = c.got, c.recs, c.shown, c.items, c.bad, c.results, c.lab, c.unit_plan
    unit_rows, unit_keys, built, origin, data, dups, dup_rows, found = c.unit_rows, c.unit_keys, c.built, c.origin, c.data, c.dups, c.dup_rows, c.found
    answer, n_dups, raw_lab, matches, seen = c.answer, c.n_dups, c.raw_lab, c.matches, c.seen
    if not got and not recs:
        return JSONResponse({"detail": "There's nothing to save: type a result first.", **answer}, status_code=400)
    if bad:
        msg = " ".join(bad[:5]) + (f" And {len(bad) - 5} more." if len(bad) > 5 else "") + " Nothing was saved."
        return JSONResponse({"detail": msg, **answer}, status_code=400)
    active_rows = {e["ref"]: [n for n in unit_rows[e["ref"]] if body.keep_duplicates or not dup_rows.get(n)]
                   for e in unit_plan["asked"]}
    active_asked = [e for e in unit_plan["asked"] if active_rows[e["ref"]]]
    # Reject stale positional u:<i> refs when the caller provides the question's identity key.
    for ref, pick in body.units.items():
        if pick.key is not None and unit_keys.get(ref) != pick.key:
            return JSONResponse({"detail": "Some unit choices changed while you were editing. Nothing was saved: "
                                           "check them again, then save.", **answer}, status_code=409)
    sent_units = {k: v.model_dump(exclude_none=True, exclude={"key"}) for k, v in body.units.items()}
    try:
        checked_units = unitreview.check_sent(active_asked, sent_units)
    except unitreview.NotOffered as e:
        return JSONResponse({"detail": str(e), **answer}, status_code=400)
    missing_units = [_unit_missing_msg(e, active_rows[e["ref"]]) for e in active_asked if e["ref"] not in checked_units]
    if missing_units:
        msg = " ".join(missing_units[:5]) + (f" And {len(missing_units) - 5} more." if len(missing_units) > 5 else "") + " Nothing was saved."
        return JSONResponse({"detail": msg, **answer}, status_code=400)
    active_plan = {"asked": active_asked, "ids": unit_plan["ids"]}
    picks = unitreview.choices(active_plan, checked_units)
    # _duplicates matched by event/series keys, which labmap.apply never modifies; rename applies cleanly before trim.
    renamed = labmap.apply(data, picks["rename"]) if picks["rename"] else data
    new = renamed if body.keep_duplicates else preview.trim(renamed, dups)
    watch = _without_watch_dups(built["watch"], origin["watch"], found, body.keep_duplicates)
    heights = [h for n, h in origin["heights"] if body.keep_duplicates or n not in found]   # #224
    if not preview.adds_anything(new) and not watch and not heights:
        return JSONResponse({"detail": "Everything here is in this profile already, so nothing was saved. To save it "
                                       "again anyway, tick “Save again what's already there”.", **answer}, status_code=400)
    if registry.check({"data": new, "warnings": []}):   # a bug, not the typist's doing
        raise HTTPException(500, "The typed records came out in a shape Sanguity can't load. Nothing was saved.")
    summary = jobs.summarise(new)
    counts = summary["counts"]
    skipped = 0 if body.keep_duplicates else n_dups
    saved_rows = sum(1 for n, r, p, _ in got if r and not p and (body.keep_duplicates or not dup_rows.get(n)))
    kinds = ["labs"] * saved_rows + [r["kind"] for r in recs if body.keep_duplicates or found.get(r["n"]) != "all"]
    counts["typed"] = dict(sorted(collections.Counter(kinds).items()))
    files, iid = built["files"], None
    with dbm.transaction(db):
        # the files the documents are stored in, still there now that no upload can be removed; asked before anything
        # is written, so the answer can be returned from here
        used = set()
        if preview.adds_anything(new) or watch:
            used = {files.get(d.get("url")) for d in new["details"].values() if d.get("type") == "file"}
        if removed := attached.gone(used):
            for r, item in zip(recs, items):
                if removed & set(((r["parts"] or {}).get("files") or {}).values()):
                    item.update(ok=False, problems=[GONE], fields={"upload": GONE})
            why = " ".join(f"Record {i['n']} ({i['label'].lower()}) {GONE}." for i in items if i["fields"].get("upload") == GONE)
            return JSONResponse({"detail": why + " Nothing was saved.", **answer}, status_code=409)
        # the duplicates found again, now that nothing else can save (#592): the same records sent twice at once (two
        # tabs, a double click) were both checked before either was saved, and both saved. Found different, what was
        # shown is no longer what would be saved, so nothing is: the person checks again
        if not body.keep_duplicates:
            again = _duplicates(db, pid, data, lab, got, origin, watch_store.load(db, pid) if origin["watch"] else None)
            if (again[0], again[2]) != seen:
                raise HTTPException(409, "Some of these records were saved in this profile just now, from another tab or "
                                         "by someone else. Nothing was saved: check them again, then save.")
        if results and _unit_plan(db, pid, lab) != unit_plan:
            raise HTTPException(409, "This profile's units or unit choices changed just now, from another tab or "
                                     "by someone else. Nothing was saved: check them again, then save.")
        if heights:   # About this person's history, not the import's (manual_items.py, HEIGHT): first, so a refusal saves nothing
            days = {h["date"] for h in heights}
            routes_person.apply(db, s, pid, lambda have: {"heights": [h for h in have["heights"] if h["date"] not in days] + heights},
                                request, {"change": "add", "typed": True})
            counts["heights_set"] = len(heights)   # put in About this person; "heights" is an export's offered ones (#223)
        if body.keep_duplicates and (new.get("outOfPocket") or {}).get("payments"):
            now = (records.assemble(db, pid) or {}).get("outOfPocket") or {}
            manual_items.own_payment_keys(new, [oop.payment_key(p) for p in now.get("payments") or [] if isinstance(p, dict)])
        attached.keep(used)   # also with no import: a photo whose record was left out goes from the upload sent
        if preview.adds_anything(new) or watch:   # heights alone aren't an import: nothing for undo to take away
            keepdocs, counts["documents"] = prof.index_documents(db, pid, new["details"], lambda url: files.get(url))
            iid = records.store(db, pid, new, NAME, fmt=NAME, by=s["id"])   # who typed it in, for the history (#325)
            prof.link_documents(db, iid, keepdocs)
            labmap.used(db, matches)   # the lab-name matches it's saved with (#500)
            labmap.keep_review(db, pid, NAME, raw_lab, picks["keep"], s, import_id=iid)   # (needs-a-look 6, #1648)
            for test, code, unit, choice, to in picks["unit"]:
                unitchoices.write(db, pid, s, test, code, unit, choice, to, import_id=iid)
            if picks["unit"]:
                records._bump(db, pid)
            unitchoices.used(db, unit_plan["ids"])
            if watch:   # last: its file is written once everything else is in the transaction
                w = watch_store.save_import(db, pid, watch, import_id=iid)
                counts.update(watch_days=w["days"], workouts=w["workouts"], **({"readings": w["readings"]} if w.get("readings") else {}))
            # what was typed, for Import history and the Undo's question (history.py, #517): the rows can't say it (a
            # problem is in the profile's lists, a vitals entry is charted as results, a weight is watch data)
            db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({"counts": counts}), iid))
            activity.log(db, "import", s, pid, {"importer": NAME, "counts": counts,
                                                **({"skipped": skipped} if skipped else {}),
                                                **({"units": picks["n"]} if picks["n"] else {})},
                         ip=ip)
            from . import notify   # (#1670, whats-new 4) new records: a heads-up for everyone who wants it, not to whoever typed it
            notify.imported(db, pid, iid)
    return {"import_id": iid, "counts": counts, "range": summary["range"], "rows": shown, "items": items,
            "skipped": skipped, "series": [x["name"] for x in new["labs"]],
            **({"unit_choices": picks["n"]} if picks["n"] else {})}
