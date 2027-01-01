"""Export everything in a profile as one zip, and load such a zip into a profile.

The zip:
  README.txt          what this is and how to load it again
  data.json           the records as they were imported (records.assemble(raw=True), #589): hidden and merged-in ones
                      too, with their own titles and dates, and each document link pointing at the copy in documents/;
                      the corrections made to them in the app as "corrections" (corrections(): the edits, the
                      same-result decisions and the Costs marks, each by the key it finds its record by, so they apply
                      again once loaded and can still be undone; the profile's lab name matches and the labs it charts
                      under another test, #1097, labmap.for_export; Waiting for you's answers, each by the key of what it
                      answers, and the spreadsheet columns matched by hand, #1671); the journal (notes, symptoms, side effects and moods
                      people wrote, journal.py) as its "journal" list, each photo an entry lists naming its file below
                      ("file"); the medication log (#235, med_log.py) as "doses" and medication reminders (#162) as
                      "reminders"; each medication's supply settings (refill 3, #1667, med_supply.py) as "supply"; the
                      insurance plans (#1137, insurance.py) as "insurance", each side's photo naming its file below
                      ("front", "back"); the documents' catalogue (#1401, doccat.for_export) as
                      "docCatalog", each document's Kind, From, tags (by name), note, Kept at and Inbox state by the key
                      of its record, and the profile's tags as "docTags", and its document rules as "docRules"
                      (documents 4, #1402, docrules.for_export: each catalogue row's "ruled" names what a rule set,
                      the rule by its place there, and "suggest" its Inbox's suggestions); the links between documents and records
                      (documents 3b, doccat.links_for_export) as "docLinks", each by its document's key and its record's
                      reference (an event's key, or the id one of the lists above gives the record); every visit prep
                      with its shared items (#1668, visitprep.for_export) as "prep". Loading the export puts all of these
                      back (restore())
  journal/photos/<id>.<jpg|png|webp>  the journal's photos (#161), as kept: their metadata was taken out when sent
  insurance/<id>-<front|back>.<jpg|png|webp>  the photos of the insurance cards (#1137), as kept
  settings.json      the settings set for the profile, shaped like settings.example.json (none: all at their defaults),
                     with the units the person who made the export sees, where they chose any ("_display")
  documents/<id>/...  every document, named by its date and title ("2026-10-26 Letter from Dr. Lin.pdf", #1401), and
                      an HTML record by its own name, with the pictures and stylesheets it shows
  watch/daily.json    the watch and scale summary shown with the profile (if any): its daily measures, home blood
                      pressure and temperature readings, glucose, workouts, ECGs and irregular rhythm notifications
  watch/ecg/<16 hex>.json  each ECG recording's samples (#182), the file the summary's ECG of that key draws (#225):
                      the person's data like the rest; loading the export keeps them beside its daily.json again
  uploads/<id>/...    the files uploaded on the import page, as they were (zips unpacked), one folder per upload
  activity.json       the profile's activity log, only in an owner's export (#589): like GET .../activity, it is for
                      owners only (who opened the profile, from where). Loading an export leaves it out, and an upload
                      of one doesn't keep it (strip_uploads, #918: its files are in every editor's Export everything)
  prep/only-me.json   the exporting account's own Only me visit prep items (#1668): uploaded, they come back for the
                      uploader alone, then leave the upload; the command line leaves them out. One that can't be read
                      never fails the import: left out, its uploader alone told (jobs._prep_own)
  cycle/cycle.json    menstrual cycle records (#183), only when the person exporting ticked them in, each time
                      (cycle_tracking.for_export); loading an export leaves them out, as cycle tracking is per install,
                      and an upload of one keeps them only while cycle tracking is on there (#918)
It's written as it's sent, a piece at a time, so a large profile never sits in memory or on disk.

What doesn't come back from an export (the Sharing page says so): the activity log (history from the other install),
who is shared on it, share links, calendar feeds, connected sources and their sign-ins, the watch receiver's key,
and which import each record came from (they load as one import, "Sanguity data or export").
"""
import collections, contextlib, datetime, gzip, json, os, posixpath, re, secrets, shutil, urllib.parse, zipfile, zlib

from . import (appeals, bidi, calendar, clock, config, costplan, crossmatch, crypto, csvmap, cycle_tracking, db as dbm, doccat, docrules, documents, ecg, edits, family, followups, insurance, journal, keydocs, rec_requests, journal_photos, labmap, lookmarks, med_log, med_reminders, med_supply, medications, nesting, oop,
               profiles as prof, records, settings, unitchoices, uploads, visitprep, watch_store)

DOC_URL = re.compile(r"^api/profiles/\d+/documents/([^/#?]+)")
REF = re.compile(r"""(?:src|href)\s*=\s*["']([^"'#?]+)""", re.I)
STORED = ("pdf", "jpg", "jpeg", "png", "gif", "webp", "zip", "gz")   # already compressed


def plan(db, pid, cycle=False, activity=False, shown=False, reader=None, watch=True):
    """Everything the export needs, gathered now: the stream runs after the request's database connection closes.
    cycle: the cycle records too, ticked in for this export (#183). activity: the activity log too, for an owner's
    export only (#589: an editor can't read it, GET .../activity). shown: the records as the app shows them instead
    (records.served: every correction and same-result link applied, no "corrections" beside them), for the FHIR export
    (#916), which has nowhere to carry the corrections and nothing on the other side to apply them. reader: the exporting
account, whose own private visit prep entries alone go in its log (activity.not_private, #1668), and whose own Only me
visit prep items alone go in prep/only-me.json ("prepOwn", visitprep.for_export: never another's, none without one).
watch: False leaves the watch summary out, where it can't be read (phone_export.py)."""
    p = db.execute("SELECT name, watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    docs = {r["id"]: (prof.document_path(db, pid, r["path"]), r["ext"]) for r in db.execute("SELECT id, path, ext FROM documents WHERE profile_id=?", (pid,))}
    log = None
    if activity:
        from . import activity as act   # (the parameter has the module's name)
        mine, more = act.not_private(reader)
        log = [dict(r) for r in db.execute(f"SELECT at, actor, action, detail, ip FROM activity WHERE profile_id=? AND {mine} ORDER BY id",
                                           (pid, *more))]
        for e in log:
            e["detail"] = json.loads(crypto.dec(e["detail"])) if e["detail"] else {}
            e["detail"].pop("key", None)
    # (visit-prep 8) every prep with its shared items, and the reader's own Only me ones apart; not records, nor FHIR's
    prep, prep_own = ([], []) if shown else visitprep.for_export(db, pid, reader)
    left = []   # each value of the records that can't be read: not in the export, which says how many
    if shown:
        data = json.loads(records.served(db, pid) or b"null")   # a copy of what the page reads, its own to change
    else:
        data = records.assemble(db, pid, raw=True, left=left)   # as imported: what loading the export stores again (#589)
    rules = docrules.for_export(db, pid) if not shown else None   # (documents 4) read once: docRules and the rows' places
    if data is None and not shown:   # nothing imported, but what people wrote or decided still goes (#589)
        own = {k: v for k, v in (("journal", journal.listing(db, pid)), ("reminders", med_reminders.listing(db, pid)),
                                 ("doses", med_log.listing(db, pid)), ("medEntries", medications.listing(db, pid)),
                                 ("supply", med_supply.listing(db, pid)),   # (refill 3)
                                 ("costPlans", costplan.plans(db, pid)), ("costBills", costplan.bills(db, pid)),
                                 ("familyEntries", family.listing(db, pid)),
                                 ("insurance", insurance.for_export(db, pid)),
                                 *zip(("docCatalog", "docTags"), doccat.for_export(db, pid, rules)),   # (#1401)
                                 ("docRules", rules[0]),   # (documents 4, #1402)
                                 ("docLinks", doccat.links_for_export(db, pid)),   # (documents 3b)
                                 ("followups", followups.listing(db, pid)), ("requests", rec_requests.listing(db, pid, raw=True)),   # (#1138, #1133)
                                 ("appeals", appeals.for_export(db, pid)),   # (#1673)
                                 ("prep", prep)) if v}   # (visit-prep 8)
        # (fix round 1, M1) the reader's own Only me items alone make an export too: data.json beside them, so it loads back
        data = {"events": [], "details": {}, "labs": [], "costs": [], **own} if own or prep_own or _has_corrections(db, pid) else None
    if data is not None and not shown and (fixes := corrections(db, pid, data["events"])):
        data["corrections"] = fixes
    if data is not None and not shown and (plans := insurance.for_export(db, pid)):   # (#1137) not records: their own table
        data["insurance"] = plans
    if data is not None and not shown:   # (#1401) the documents' catalogue and tags: their own tables too
        cat, tag_list = doccat.for_export(db, pid, rules)
        data.update({k: v for k, v in (("docCatalog", cat), ("docTags", tag_list), ("docLinks", doccat.links_for_export(db, pid)),
                                        ("docRules", rules[0])) if v})   # (documents 4, #1402)
    if data is not None and not shown and prep:   # (visit-prep 8) their own tables too
        data["prep"] = prep
    from . import jobs   # (jobs imports this module)
    stored, unplaced, jobless = uploads.stored_files(db, pid), 0, 0
    if config.PHONE:   # only what's surely this person's, and what of it stands or waits
        goes, unsure, none = jobs.placed(db, pid)
        unplaced, jobless = sum(u[0] in unsure for u in stored), sum(u[0] in none for u in stored)
        stored = [u for u in stored if u[0] in goes]
    held, unread = jobs.held_back(db, pid), jobs.not_read(db, pid)   # (#1164) files still being read, or a payments file waiting for its choice
    watch = watch_store.load(db, pid, left) if watch else None   # the merged summary (receiver + imports), or None
    waves = {}   # ECG samples (#225): file name -> where they are, for each recording the summary lists
    for e in (watch or {}).get("ecg") or []:
        name = ecg.file_name(e.get("key")) if isinstance(e, dict) else None
        path = watch_store.wave_path(db, pid, name[:-8]) if name else None
        if path:
            waves[name[:-8]] = path
    return {"pid": pid, "name": p["name"], "docs": docs, "names": _doc_names(db, pid, data, docs), "activity": log,
            "data": data, "left": len(left), "uploads": [u for u in stored if u[0] not in held and (u[0], os.path.basename(u[2])) not in unread],
            "unplaced": unplaced, "jobless": jobless,   # (phone mode) added files left out as it can't be told whose they are; as no job has them
            "settings": settings.to_file(db, pid, reader), "watch": watch, "waves": waves,
            "cycle": cycle_tracking.for_export(db, pid) if cycle else None,
            "photos": journal_photos.stored(db, pid),   # #161
            "cards": [] if shown else insurance.stored(db, pid),   # #1137
            "prepOwn": prep_own}   # (visit-prep 8) the reader's own Only me items: prep/only-me.json


def _doc_names(db, pid, data, docs):
    """(#1401, design §5.6) {document id: its file's name in the export, "YYYY-MM-DD title.ext"}: documents.file_name
    of the day and title the page shows (records.document_list, as a download is named), else of the records as
    imported (a document only a hidden record links to), else "Document.<ext>". An HTML record keeps its stored name
    (its pages link to their pictures beside it), and so does a file whose ext file_name can't add. Each document has
    a folder of its own, documents/<id>/, so no two names meet."""
    shown = (records.document_list(db, pid) or (None, {}))[1]
    raw = documents.listed(data) if isinstance(data, dict) else {}
    out = {}
    for doc, (_, ext) in docs.items():
        if ext in prof.HTML_DOCS:
            continue
        x = shown.get(doc) or raw.get(doc) or {}
        name = documents.file_name(x.get("title"), x.get("t"), ext)
        if name.endswith(f".{ext}"):
            out[doc] = name
    return out


def _dec(text):
    return None if text is None else json.loads(crypto.dec(text))


def _has_corrections(db, pid):
    return any(db.execute(f"SELECT 1 FROM {t} WHERE profile_id=? LIMIT 1", (pid,)).fetchone()
               for t in ("edits", "same_results", "cost_marks", "labmaps", "look_marks", "csv_maps", "unit_choices"))


def corrections(db, pid, events):
    """What people decided about the records, as data.json's "corrections" (#589), or None when nothing was:
      edits  [{action, key, other?, value, at, by, moved?}]  edits.py's corrections, by the key of the event each
             finds (key) and, for a merge, of the one merged in (other); a rule for new imports (kind_rule) with the keys
             of the entries it moves now (moved), as those load as an import of their own, with a source of their own
      same   [{a, b, same, value, at, by}]   crossmatch.py's decisions, by both results' point keys
      marks  [{key, value, at, by}]          the Costs tab's marks (oop.py), by the payment's or claim's key
      labmaps, refiled                       the profile's lab name matches and its labs charted under another test
                                             (#1097, labmap.for_export)
      look   [{kind, of, key, other?, value, at, by}]   Waiting for you's answers, each by the key of what it answers
                                             (#1671, lookmarks.for_export)
      columns [{headers, columns, at, by}]   a lab spreadsheet's columns matched by hand (#1671, csvmap.for_export)
      units  [{test, unit, loinc, choice, to_unit, at, by}]   the unit choices (#1648, unitchoices.for_export)
    events: the records as imported (assemble(raw=True)), which a rule's entries are found in."""
    users = {r["id"]: r["username"] for r in db.execute("SELECT id, username FROM users")}
    out = {"edits": [], "same": [], "marks": []}
    rules, ids = {}, []
    for r in db.execute("SELECT id, target_key, action, other_key, value, created_by, at FROM edits WHERE profile_id=? ORDER BY id", (pid,)):
        value = _dec(r["value"]) or {}
        ids.append(r["id"])
        if isinstance(value.get("first"), int):   # (edits._put_result_day) an edit's id, which is another where it's loaded: how many of these it comes after
            value["first"] = sum(i <= value["first"] for i in ids)
        x = {"action": r["action"], "key": crypto.dec(r["target_key"]), "value": value, "at": r["at"],
             "by": users.get(r["created_by"]) or value.get("by")}
        if r["other_key"]:
            x["other"] = crypto.dec(r["other_key"])
        if r["action"] == edits.RULE:
            rules[r["id"]] = x
        out["edits"].append(x)
    if rules:
        shown = json.loads(records.served(db, pid) or b"{}")   # the edits as applied: the entries each rule moved
        keys = {e["id"]: edits.key_of(e) for e in events if isinstance(e, dict) and "id" in e}
        for e in shown.get("edits") or []:
            if e.get("id") in rules:
                rules[e["id"]]["moved"] = [keys[i] for i in e.get("ids") or [] if i in keys]
    for r in db.execute("SELECT a_key, b_key, same, value, created_by, at FROM same_results WHERE profile_id=? ORDER BY id", (pid,)):
        value = _dec(r["value"]) or {}
        out["same"].append({"a": crypto.dec(r["a_key"]), "b": crypto.dec(r["b_key"]), "same": bool(r["same"]), "value": value,
                            "at": r["at"], "by": users.get(r["created_by"]) or value.get("by")})
    for r in db.execute("SELECT target_key, value, created_by, at FROM cost_marks WHERE profile_id=? ORDER BY id", (pid,)):
        value = _dec(r["value"]) or {}
        out["marks"].append({"key": crypto.dec(r["target_key"]), "value": value, "at": r["at"],
                             "by": users.get(r["created_by"]) or value.get("by")})
    out.update(labmap.for_export(db, pid))   # (#1097)
    out.update({k: v for k, v in (("look", lookmarks.for_export(db, pid)), ("columns", csvmap.for_export(db, pid)),   # (#1671)
                                  ("units", unitchoices.for_export(db, pid))) if v})   # (#1648)
    return out if any(out.values()) else None


def filename(name, now=None):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "profile"
    return f"sanguity-{slug}-{(now or clock.now()):%Y%m%d}.zip"


class _Sink:
    """Where the zip is written: collects bytes until the stream hands them on. Not seekable, so zipfile writes
    each entry's sizes after its data (data descriptors) and nothing has to be revisited."""
    def __init__(self):
        self.buf, self.pos = bytearray(), 0

    def write(self, b):
        self.buf += b
        self.pos += len(b)
        return len(b)

    def tell(self):
        return self.pos

    def flush(self):
        pass

    def take(self):
        out = bytes(self.buf)
        self.buf.clear()
        return out


def _parts(path):
    """The pictures and stylesheets an HTML record links to inside its own folder, as paths relative to it."""
    folder, out = os.path.dirname(path), []
    try:
        html = crypto.read_file(path)[:5_000_000].decode("utf-8", "replace")
    except OSError:
        return out
    for ref in dict.fromkeys(REF.findall(html)):
        rel = urllib.parse.unquote(ref.strip())
        if ":" in rel or rel.startswith(("/", "\\")):
            continue
        target = os.path.join(folder, *rel.split("/"))
        ext = os.path.splitext(target)[1].lstrip(".").lower()
        if ext in prof.PART_TYPES and prof._inside(target, folder) and os.path.isfile(target) and prof.gives_part(path, target):
            out.append(os.path.relpath(os.path.realpath(target), os.path.realpath(folder)).replace(os.sep, "/"))
    return list(dict.fromkeys(out))   # "img/a.png" and "./img/a.png": one file, once


def _uploads_cycle_json(stored):
    """(#1205) The (upload id, relpath) of each uploaded export of Sanguity's cycle/cycle.json among stored
    ((upload id, relpath, sealed file), uploads.stored_files): Export everything leaves them out unless its cycle box
    is ticked, as it leaves out its own."""
    return _uploads_part(stored, ("cycle", "cycle.json"))


ONLY_ME = "prep/only-me.json"   # (visit-prep 8) the exporting account's own Only me visit prep items


def _uploads_part(stored, part, unread=False):
    """The (upload id, relpath) of each uploaded export of Sanguity's file part (its path's pieces, as the export
    names it) among stored ((upload id, relpath, sealed file), uploads.stored_files): an export found by its README.txt
    beside a data.json (exports_in). One whose README.txt is missing or can't be read counts as one: it may be. unread: only those whose README.txt is
    listed and can't be read."""
    by = {}
    for up, rel, path in stored:
        by.setdefault(up, {})[rel] = path

    def head(files, rel):
        try:
            return next(crypto.iter_file(files[rel]), b"")[:15]
        except (OSError, ValueError, crypto.KeyError_):
            return b""
    out = set()
    for up, files in by.items():
        for base in {posixpath.dirname(rel) for rel in files if posixpath.basename(rel) == "data.json"}:
            readme = posixpath.join(base, "README.txt")
            said = head(files, readme) if readme in files else b""
            if (readme not in files or said) if unread else said and not said.startswith(SAID):
                continue
            if (cj := posixpath.join(base, *part)) in files:
                out.add((up, cj))
    return out


def stream(p, exported_by, now=None, uid=None):
    """uid: the account exporting, whose uploaded Apple Health exports are read one at a time (cycle_tracking.handed_out), on a
    lock of their own (uploads.account_handouts): a slow download never holds up the account's upload finishes. A phone's
    writes its own README.txt (p["readme"], phone_export.readme)."""
    now = now or clock.now()   # the exporting person's wall-clock time (settings.local_now)
    stamp = now.timetuple()[:6]
    sink = _Sink()
    zf = zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, compresslevel=6)

    def info(name, compress=True):
        i = zipfile.ZipInfo(name, stamp)
        i.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
        i.external_attr = 0o600 << 16
        return i

    def add_bytes(name, data):
        zf.writestr(info(name), data)
        return sink.take()

    def add_file(name, path, compress=True, pieces=None):
        # Sanguity's own copies are decrypted (an export is plaintext on purpose): a stream a chunk at a time, so
        # a large upload never sits in memory whole
        with zf.open(info(name, compress), "w", force_zip64=True) as dst:
            for piece in pieces if pieces is not None else crypto.iter_file(path):
                dst.write(piece)
                yield sink.take()
        yield sink.take()

    # records, with document links pointing into the zip
    missing, included = [], {}
    if p["data"]:
        data = p["data"]
        for d in (data.get("details") or {}).values():
            if not isinstance(d, dict) or d.get("type") != "file" or not d.get("url"):
                continue
            m = DOC_URL.match(d["url"])
            doc = p["docs"].get(m.group(1)) if m else None
            if not doc or not os.path.isfile(doc[0]):
                missing.append(d["url"])
                d["url"] = None
                continue
            frag = d["url"].split("#", 1)[1] if "#" in d["url"] else ""
            name = f"documents/{m.group(1)}/{(p.get('names') or {}).get(m.group(1)) or os.path.basename(doc[0])}"   # (#1401)
            included[m.group(1)] = (name, doc)
            d["url"] = name + ("#" + frag if frag else "")   # a plain path, as build.py writes them
        names = {i: journal_photos.export_name(i, kind) for i, kind, path in p.get("photos") or [] if os.path.isfile(path)}
        for j in data.get("journal") or []:   # #161: each photo names its file in the zip
            for ph in j.get("photos") or []:
                ph["file"] = names.get(ph.get("id"))
        yield add_bytes("data.json", json.dumps(data, separators=(",", ":")).encode())
    # always there, even with nothing set, so loading the export back in (import_dataset) restores the settings exactly
    yield add_bytes("settings.json", json.dumps(p["settings"], indent=1, ensure_ascii=False).encode())
    for doc_id, (name, (path, ext)) in included.items():
        yield from add_file(name, path, ext not in STORED)
        if ext in prof.HTML_DOCS:
            for rel in _parts(path):
                part = os.path.join(os.path.dirname(path), *rel.split("/"))
                if part not in (p.get("without") or ()):   # (a phone's that can't be read, phone_export.py)
                    yield from add_file(f"documents/{doc_id}/{rel}", part, not rel.lower().endswith(STORED))
    if p["watch"]:
        yield add_bytes("watch/daily.json", json.dumps(p["watch"], separators=(",", ":")).encode())
    for name, path in sorted((p.get("waves") or {}).items()):   # each ECG's samples, as plain JSON (#225)
        try:
            raw = gzip.decompress(crypto.read_file(path))
        except (OSError, ValueError, EOFError, crypto.KeyError_) + ((zlib.error,) if config.PHONE else ()):
            continue
        yield add_bytes(f"watch/ecg/{name}.json", raw)
    if p.get("cycle"):   # ticked in for this export (#183)
        yield add_bytes("cycle/cycle.json", json.dumps(p["cycle"], indent=1, ensure_ascii=False).encode())
    if p.get("prepOwn"):   # (visit-prep 8) the exporting account's own Only me items, theirs alone
        yield add_bytes(ONLY_ME, json.dumps(p["prepOwn"], indent=1, ensure_ascii=False).encode())
    unticked = set() if p.get("cycle") else _uploads_cycle_json(p["uploads"])
    # (visit-prep 8) never an uploaded export's prep/only-me.json: its uploader's own, read back for them alone as it's
    # saved (jobs._prep_own), whoever exports, the uploader too
    theirs = _uploads_part(p["uploads"], ONLY_ME.split("/"))
    theirs |= _uploads_part(p["uploads"], ["activity.json"], unread=True)   # (nor its activity log, #918, where
    # strip_uploads couldn't tell; a folder that never had a README.txt keeps the person's own file)
    gone = {"uploaded file(s)": 0, "photo(s)": 0}   # no longer on the server, said in README.txt as the documents' links are
    for upload_id, rel, path in p["uploads"]:   # an Apple Health export's cycle records only when ticked in (#1205)
        if (upload_id, rel) in unticked or (upload_id, rel) in theirs:   # nor an uploaded export of Sanguity's
            continue                                                     # cycle/cycle.json (kept while it's on)
        if os.path.isfile(path):
            yield from add_file(f"uploads/{upload_id}/{rel}", path, not rel.lower().endswith(STORED),
                                cycle_tracking.handed_out(rel, path, bool(p.get("cycle")),
                                                          uploads.account_handouts(uid) if uid is not None else None))
        else:
            gone["uploaded file(s)"] += 1
    for photo_id, kind, path in p.get("photos") or []:   # #161: pictures are compressed already
        if os.path.isfile(path):
            yield from add_file(journal_photos.export_name(photo_id, kind), path, False)
        else:
            gone["photo(s)"] += 1
    for name, path in p.get("cards") or []:   # #1137: the insurance cards' photos
        yield from add_file(name, path, False)
    if p["activity"] is not None:   # an owner's export only (#589)
        yield add_bytes("activity.json", json.dumps(p["activity"], indent=1).encode())
    if p.get("readme"):
        yield add_bytes("README.txt", p["readme"](now, zf.namelist(), len(missing) + sum(gone.values())).encode())
        zf.close()
        yield sink.take()
        return
    got = p["data"] or {}
    fixes = got.get("corrections") or {}
    readme = f"""Sanguity export: {p['name']}
Exported {now:%Y-%m-%d %H:%M} by {exported_by}.

This file holds someone's health records. Keep it somewhere private, ideally encrypted, and delete copies you
no longer need.
{chr(10) + "This export isn't complete. " + p['incomplete'] + chr(10) if p.get('incomplete') else ''}
  data.json          the records as they were imported ({len(included)} documents linked), hidden and merged ones too,
                     with the corrections made to them in Sanguity ("corrections": {len(fixes.get('edits') or [])} edits, {len(fixes.get('same') or [])} same-result
                     decisions, {len(fixes.get('marks') or [])} Costs marks, {lookmarks.answers(fixes.get('look'))} Waiting for you answers, {len(fixes.get('columns') or [])} spreadsheet column matches, {len(fixes.get('units') or [])} unit choices), the journal ("journal": {len(got.get('journal') or [])} entries),
                     the medication log ("doses": {len(got.get('doses') or [])} logged; a phone's are in watch/daily.json) and
                     the medication reminders ("reminders": {len(got.get('reminders') or [])}) and the medications of
                     your own and your changes to those of the records ("medEntries": {len(got.get('medEntries') or [])}),
                     each medication's supply settings ("supply": {len(got.get('supply') or [])}),
                     and the plan years and bills typed in on Costs ("costPlans": {len(got.get('costPlans') or [])},
                     "costBills": {len(got.get('costBills') or [])}; a bill's file is among the documents),
                     the family history of your own and the records' you hid ("familyEntries": {len(got.get('familyEntries') or [])}),
                     the insurance plans ("insurance": {len(got.get('insurance') or [])}),
                     the follow-ups noted ("followups": {len(got.get('followups') or [])}), the records
                     requests ("requests": {len(got.get('requests') or [])}) and the appeals of claims and disputes of bills ("appeals":
                     {len(got.get('appeals') or [])}); data.json also holds the documents'
                     catalogue, tags and rules ("docCatalog": {len(got.get('docCatalog') or [])}, "docTags": {len(got.get('docTags') or [])}, "docRules": {len(got.get('docRules') or [])})
                     and the links between documents and records ("docLinks": {len(got.get('docLinks') or [])}),
                     and the visit preps with their shared questions and notes ("prep": {len(got.get('prep') or [])})
  {ONLY_ME}  your own Only me questions and notes for visits, when you have any (no count here: this file stays
                     in an upload of it, which other editors' Export everything holds)
  settings.json     the profile's settings{'' if p['settings'].keys() - {'_format', '_display'} else ' (none set: all at their defaults)'}
  documents/         the documents, one folder each, each named by its date and title (an HTML record by its own name)
  watch/daily.json   watch and scale summary{'' if p['watch'] else ' (none)'}
{f"  watch/ecg/         each ECG recording's samples, by the key in daily.json: {len(p['waves'])}" + chr(10) if p.get('waves') else ''}{"  cycle/cycle.json   menstrual cycle records from the phone apps, ticked in for this export" + chr(10) if p.get('cycle') else ''}{f"  journal/photos/    the photos attached to journal entries: {len(p['photos'])}" + chr(10) if p.get('photos') else ''}{f"  insurance/         the photos of the insurance cards: {len(p['cards'])}" + chr(10) if p.get('cards') else ''}  uploads/           the files uploaded to import, as they were sent (zips unpacked): {len({u for u, _, _ in p['uploads']})} upload(s){'' if p.get('cycle') else chr(10) + "                     (an Apple Health export among them without its cycle records: they weren't ticked in" + (", nor an uploaded Sanguity export's cycle/cycle.json" if unticked else "") + ")"}
{"  activity.json      who opened, shared or changed this profile, and when" + chr(10) if p['activity'] is not None else ''}{f'''
{len(missing)} document link(s) pointed at files that are no longer on the server and are left out.
''' if missing else ''}{f'''
{" and ".join(f"{n} {what}" for what, n in gone.items() if n)} are no longer on the server and are left out.
''' if any(gone.values()) else ''}{f'''
{p['left']:,} value{'s' if p['left'] != 1 else ''} couldn't be read and {'aren' if p['left'] != 1 else 'isn'}'t in this export.
''' if p.get('left') else ''}
To load it into a Sanguity install (into an empty profile, or replacing one's records):
  python -m server.manage create-profile "Name" USERNAME      (prints the new profile's number)
  python -m server.manage import PROFILE_NUMBER /path/to/this.zip
In Docker, copy this zip to the backups folder first, and give its place in the container:
  docker compose exec app python -m server.manage import PROFILE_NUMBER /backups/THIS.zip
It asks before it replaces the records of a profile that has some.
That brings back the records, the corrections made to them (which can still be undone there), the journal and its
photos, the medication log and reminders, the insurance cards, visit prep's shared items, the settings, documents, watch data and uploads. Uploaded on a profile's
import page instead, the records with their documents, corrections, journal, medication log and reminders are added
to that profile's, visit prep's too (your Only me ones only for you), but not the settings, nor the watch data and home
readings. Neither brings back the activity log, who the profile is shared with, share links, calendar
feeds, connected sources and their sign-ins, the watch receiver's key, or which import each record came from (they
arrive as one import).
"""
    yield add_bytes("README.txt", readme.encode())
    zf.close()
    yield sink.take()


# ---------------------------------------------------------------- loading an export

ALLOWED = re.compile(r"^(data\.json|settings\.json|README\.txt|activity\.json|watch/daily\.json|watch/ecg/[0-9a-f]{16}\.json|"
                     r"cycle/cycle\.json|prep/only-me\.json|documents/[^/]+/.+|uploads/\d+/.+|journal/photos/\d+\.(?:jpg|png|webp)|"
                     r"insurance/\d+-(?:front|back)\.(?:jpg|png|webp))$")
WAVE = re.compile(r"^watch/ecg/([0-9a-f]{16})\.json$")   # (#225) kept as the app keeps them: gzipped, then sealed
LEFT_OUT = {"cycle/cycle.json",   # cycle records (#183): not loaded into the profile, nor kept in its folder
            "activity.json",     # nor the activity log: history from the other install, its owners' only (#589, #918)
            ONLY_ME}             # nor someone's own Only me visit prep items: the command line has no account (visit-prep 8)
UPLOAD = re.compile(r"^uploads/(\d+)/(.+)$")
ONLY_ME_IN = re.compile(r"(?:^|/)prep/only-me\.json$")   # (visit-prep 8) at any depth of an upload


def shown_upload(db, pid, upload_id, uid=None):
    """(visit-prep 8, re-review B) uploads.info as anyone but the upload's own account sees it (uid: who asks; None: the
    activity log, which owners read): without an export's prep/only-me.json, its uploader's own Only me items, in its
    paths, its count of files or its bytes."""
    by = db.execute("SELECT created_by FROM uploads WHERE id=? AND profile_id=?", (upload_id, pid)).fetchone()
    mine = uid is not None and by is not None and by[0] == uid
    return uploads.info(db, pid, upload_id, hide=None if mine else ONLY_ME_IN.search)
DOC_FILE = re.compile(r"^documents/([^/]+)/([^/]+)$")   # a document's own file, not one of an HTML record's parts
# a zip that unpacks to more than this is refused before anything is written (a damaged or hostile archive could
# otherwise fill the disk); far above any real profile's records
MAX_ENTRIES, MAX_BYTES = 100_000, 16 * 2**30


SAID = b"Sanguity export"   # how an export's README.txt begins


def exports_in(paths, head):
    """(#918) The folders of an upload's files (paths) that are an export of Sanguity's: a README.txt beginning
    "Sanguity export" (head(rel): its first bytes) beside a data.json, at any depth."""
    paths = set(paths)
    out = []
    for rel in sorted(paths):
        base, name = posixpath.split(rel)
        if name == "README.txt" and posixpath.join(base, "data.json") in paths and head(rel).startswith(SAID):
            out.append(base)
    return out


UNREAD = (ValueError, TypeError, KeyError, AttributeError, OSError, uploads.UploadError, crypto.KeyError_)


def strip_uploads(db, pid, upload_id=None, cycle=None, upto=None, left=None):
    """An export of Sanguity's uploaded to a profile keeps only what that profile imports from it (#918): every file of
    its zip was kept as the upload's, which is in every editor's Export everything and in backups, so its activity log
    (owners only where it came from, #589: who opened it, from where) reached the new profile's editors, and its cycle
    records stayed whatever cycle tracking was there. Each export among a profile's ready uploads (or upload_id's
    alone), found by its README.txt ("Sanguity export: ...") beside a data.json at any depth, loses its activity.json,
    and its cycle/cycle.json while cycle tracking is off there (as an upload holds cycle records only while it's on,
    #555; an export's are never loaded, LEFT_OUT). Called as an upload is finished (routes_uploads.py), on the uploads a
    loaded export brings back (import_archive), and once tracking is turned off or its data deleted
    (cycle_tracking.drop_imported, with cycle False: the cycle records go whether it's on or not). Returns how many
    files went. upto: only uploads up to that id (a deletion's retry, cycle_tracking.drop_imported, #1205).
    left: a list each upload that can't be read (its list of files, a file's head) is added to by id, the others done;
    without it, that is raised."""
    keep_cycle = (cycle_tracking.unreadable(db, pid) or cycle_tracking.is_on(db, pid)) if cycle is None else cycle
    q = "SELECT id FROM uploads WHERE profile_id=? AND state='ready'" + (" AND id=?" if upload_id is not None else "") + \
        (" AND id<=?" if upto is not None else "") + " ORDER BY id"
    args = (pid,) + ((upload_id,) if upload_id is not None else ()) + ((upto,) if upto is not None else ())
    n = 0
    for (up,) in db.execute(q, args).fetchall():
        try:
            paths, drop = set(uploads.manifest(db, pid, up)), []
            for base in exports_in(paths, lambda rel: uploads.head(db, pid, up, rel, 15)):
                gone = [posixpath.join(base, "activity.json")] + ([] if keep_cycle else [posixpath.join(base, "cycle", "cycle.json")])
                drop += [x for x in gone if x in paths]
            n += uploads.drop_files(db, pid, up, drop)
        except UNREAD:
            if left is None:
                raise
            left.append(up)
    return n


def strip_all(db):
    """strip_uploads over every profile's uploads, at start-up (main.py): exports an older version kept whole (#918),
    or a backup restored from then brought back. Returns how many files went. An upload that can't be read, or whose
    profile's cycle tracking setting can't (whether it keeps its cycle records isn't known), is left as it is
    (repair_state), and every start tries it again."""
    from . import repairs
    n, left = 0, []
    for (pid,) in db.execute("SELECT DISTINCT profile_id FROM uploads WHERE state='ready'").fetchall():
        n += strip_uploads(db, pid, left=left)
        if cycle_tracking.unreadable(db, pid):   # (its activity logs are gone all the same)
            left.append(f"profile {pid}")
    repairs.tried(db, "export.strip", left)
    if left:
        from . import phone
        phone.passed_over("an upload left as it was")
    return n


def repair_state(db):
    """strip_all's (repairs.py): it has no mark, every start does it."""
    from . import repairs
    return repairs.state(db, {"export.strip": lambda: bool(
        db.execute("SELECT 1 FROM uploads WHERE state='ready' LIMIT 1").fetchone())})


PARTS = ("journal", "doses", "reminders", "medEntries", "supply", "costPlans", "costBills", "familyEntries", "followups", "requests",
         "appeals", "prep", "docCatalog", "docTags", "docLinks", "docRules")   # what people wrote, beside the records and their corrections
KEY_MAX, BY_MAX = 4000, 200


def _fail(what, n, why):
    raise ValueError(f"The export's {what} {n + 1} can't be loaded: {why}")


def _list(data, *path):
    v = data
    for k in path:
        v = v.get(k) if isinstance(v, dict) else None
    if v is None:
        return []
    if not isinstance(v, list):
        raise ValueError(f"The export's {'.'.join(path)} isn't a list, so it can't be loaded.")
    return v


def _str(v, limit, what, empty=False):
    if not isinstance(v, str) or (not empty and not v.strip()) or len(v) > limit:
        raise ValueError(f"its {what} isn't text of at most {limit} characters")
    return v


def _who(x):
    """(the username it was by, when it was made, when changed and by whom) from a listed entry, as kept."""
    by = x.get("by") if isinstance(x.get("by"), str) else ""
    changed_by = x.get("changed_by") if isinstance(x.get("changed_by"), str) else None
    return by[:BY_MAX], clock.stamp(x.get("at")), clock.stamp(x.get("changed")), changed_by[:BY_MAX] if changed_by else None


def _edit(x):
    """A correction as the edits table keeps it: (action, key, other key, value), or ValueError saying why not."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    action = x.get("action")
    if action not in edits.ACTIONS + (edits.RULE,):
        raise ValueError("it isn't a kind of correction Sanguity makes")
    key = _str(x.get("key"), KEY_MAX, "key")
    value = x.get("value") if isinstance(x.get("value"), dict) else None
    if value is None:
        raise ValueError("it says nothing of what was changed")
    value = {k: v for k, v in value.items() if k != "moved"}   # (what a rename took along: rows of the install it was made on)
    other = _str(x.get("other"), KEY_MAX, "other key") if action == "merge" else None
    if other == key:
        raise ValueError("it merges a record into itself")
    if action == "rename":
        _str(value.get("title"), edits.TITLE_MAX, "title")
    elif action == "date" and not (isinstance(value.get("t"), str) and edits._TIME.match(value["t"]) and edits._parse(value["t"])):
        raise ValueError("its date isn't one")
    elif action == "result_day":
        by, was = edits.result_shift(value), value.get("was")
        try:
            edits.shifted(was["t"], *by)
        except (TypeError, KeyError, ValueError, OverflowError):
            raise ValueError("it doesn't say when the result was") from None
    elif action in ("kind", edits.RULE) and value.get("k") not in edits.MOVABLE:
        raise ValueError("it moves the record to a category Sanguity doesn't have")
    if value.get("was") is not None and not isinstance(value["was"], dict):
        raise ValueError("what it changed can't be read")
    if action == edits.RULE:
        _str(value.get("source"), KEY_MAX, "source")
        _str(value.get("title"), edits.TITLE_MAX, "title", empty=True)
        if value.get("from") not in edits.MOVABLE:
            raise ValueError("it moves records from a category Sanguity doesn't have")
    moved = [_str(k, KEY_MAX, "entry's key") for k in _list(x, "moved")] if action == edits.RULE else []
    return action, key, other, value, moved


# what each field of a Costs mark holds (oop.set_mark, routes_costs.mark); none is a field not said
MARK = {"hsa": lambda v: v is None or isinstance(v, str) and v in ("", *oop.HSA_TAGS),
        "claim": lambda v: v is None or isinstance(v, str) and len(v) <= KEY_MAX,
        "same": lambda v: v is None or isinstance(v, bool)}


def _entry(e):
    """A journal entry's body as journal.check stores it, without its photos, or JournalError/ValueError."""
    if not isinstance(e, dict):
        raise ValueError("it isn't an object")
    kind = e.get("kind")
    if kind not in journal.KINDS:
        raise ValueError("it isn't a note, a symptom, a side effect or a mood")
    t = journal._when(e.get("t"), kind == "mood")
    note = journal._text(e.get("note"), journal.NOTE_MAX, "note")
    if kind == "mood":
        mood, energy = journal._scale(e.get("mood"), "Mood"), journal._scale(e.get("energy"), "Energy")
        if mood is None and energy is None:
            raise ValueError("a mood entry with no mood or energy level")
        return {"kind": kind, "t": t, "mood": mood, "energy": energy, "note": note}
    title = journal._text(e.get("title"), journal.TITLE_MAX, "title")
    if kind == "note":
        if not note:
            raise ValueError("a note with nothing written in it")
        return {"kind": kind, "t": t, "title": title, "note": note}
    if not title:
        raise ValueError("it doesn't say what the symptom or side effect was")
    severity = e.get("severity")
    if severity is not None and (isinstance(severity, bool) or not isinstance(severity, int) or not 0 <= severity <= 10):
        raise ValueError("its severity isn't a whole number from 0 to 10")
    body = {"kind": kind, "t": t, "title": title, "severity": severity, "note": note,
            "med": journal._text(e.get("med"), journal.MED_MAX, "medication") or None}
    if (where := journal._where(e.get("where"))):
        body["where"] = where
    if (group := " ".join(journal._text(e.get("group"), journal.GROUP_MAX, "group's name").split())):
        body["group"] = group
    return body


def _dose(d):
    if not isinstance(d, dict):
        raise ValueError("it isn't an object")
    t = d.get("t")
    if not (isinstance(t, str) and med_log._TIME.match(t)):
        raise ValueError("its time isn't YYYY-MM-DDTHH:MM")
    try:
        datetime.datetime.strptime(t, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise ValueError("its time doesn't exist") from None
    if d.get("status") not in med_log.STATUSES:
        raise ValueError("it isn't taken, taken late or skipped")
    slot = d.get("slot")
    if slot is not None and not (isinstance(slot, str) and med_log._SLOT.match(slot)):
        raise ValueError("its scheduled time isn't HH:MM")
    try:
        amount = med_reminders.amount(d, kept=True)   # (#1095)
    except med_reminders.ReminderError as x:
        raise ValueError(f"its amount can't be kept: {x}") from None
    try:
        tz = settings.time_zone(d.get("tz") or "")
    except settings.SettingError:
        tz = ""   # (only said beside its time: one this server doesn't know is left out)
    return {"med": _str(d.get("med"), 300, "medication"), "name": _str(d.get("name") or d["med"], 300, "medication's name"),
            "t": t, "status": d["status"], "note": _str(d.get("note") or "", med_log.NOTE_MAX, "note", empty=True).strip(),
            "slot": slot or None, **amount, **({"asneeded": True} if d.get("asneeded") and not slot else {}),
            **({"tz": tz} if tz else {})}


def _reminder(r):
    """A schedule line (#1094), or a reminder from before it (its times with no amounts)."""
    if not isinstance(r, dict):
        raise ValueError("it isn't an object")
    try:
        ln = med_reminders.line(r.get("times"), r.get("amounts"), r.get("days"), r.get("from"), r.get("until"),
                                bool(r.get("asneeded")), r.get("dose"), kept=True)
    except med_reminders.ReminderError as x:
        raise ValueError(f"its schedule can't be kept: {x}") from None
    tz = r.get("tz") or ""
    if tz:
        settings.time_zone(_str(tz, 64, "time zone"))   # SettingError (a ValueError) for one this server doesn't know
    return {"med": _str(r.get("med"), 300, "medication"), "name": _str(r.get("name") or r["med"], 300, "medication's name"),
            **ln, "tz": tz, **_resumed(r.get("resumed")), **_answered(r.get("answered"))}


def _answered(v):
    """What the records said when a line was last set or turned on (medications.as_known), as kept: {} with none. Its days are
    only compared as text, so one a record gives that isn't on the calendar (2031-02-30) is kept."""
    if v is None:
        return {}
    day = lambda d: isinstance(d, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", d)   # noqa: E731
    if not isinstance(v, dict) or v.keys() != {"latest", "taken"} or not day(v["latest"]) or not isinstance(v["taken"], list) \
            or len(v["taken"]) > medications.TAKEN_MAX or not all(
                isinstance(t, dict) and t.keys() == {"strength", "stopped", "end"}
                and all(t[k] is None or day(t[k]) for k in ("stopped", "end"))
                and isinstance(t["strength"], str) and len(t["strength"]) <= medications.STRENGTH_MAX and t["strength"].isprintable() for t in v["taken"]):
        raise ValueError("what it was turned on for can't be read")
    return {"answered": v}


def _resumed(v):
    """When a line that had ended was turned on again (med_reminders.turned_on), as kept: {} with none."""
    if v is None:
        return {}
    day = lambda d: isinstance(d, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", d) and datetime.date.fromisoformat(d)   # noqa: E731
    if not isinstance(v, list) or len(v) > med_reminders.RESUMED_MAX or not all(isinstance(x, list) and len(x) == 2 and day(x[0]) and (x[1] is None or day(x[1])) for x in v):
        raise ValueError("when it was turned on again can't be read")
    return {"resumed": v} if v else {}


def _med_entry(x):
    """(#1091) an own medication or a change to one of the records', as med_entries keeps it."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    own, key = bool(x.get("own")), _str(x.get("key"), 300, "medication")
    if own and not medications._OWN_KEY.match(key):
        raise ValueError("its key isn't one of an entry of your own")
    body = {"key": key, "own": own, **medications.check({k: x[k] for k in medications.FIELDS if k in x}, own)}
    if not own and x.get("hidden"):
        body["hidden"] = True
    if x.get("again"):   # (#1161) the times it was started again
        body["again"] = medications.check_again(medications.in_order(x["again"]))   # (0.3.7 could write them overlapping)
    if not own and len(body) == 2:
        raise ValueError("it changes nothing")
    return body


def _cost_plan(x):
    """(#1127) a plan year typed in on Costs, as cost_plans keeps it."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    return costplan.check_plan({k: x.get(k) for k in costplan.PLAN_FIELDS})


def _cost_bill(x):
    """(#1128) a bill typed in on Costs, as cost_bills keeps it."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    return costplan.check_bill({k: x.get(k) for k in ("service", "provider", "amount", "due", "claim", "file")})


def check_parts(data):
    """What an export's data.json brings besides its records, as _checked_parts gives it. A date outside 1900 to 2200 in
    them, typed before such dates were refused (#1217), is loaded, not refused whole: every reader of one is guarded
    (calendar.any_day)."""
    with calendar.any_day():
        return _checked_parts(data)


def _checked_parts(data):
    """What an export's data.json brings besides its records, checked (#589): {"edits", "same", "marks", "journal",
    "doses", "reminders", …, "look", "columns" (#1671), "units" (#1648)}, each a list of what its table keeps, or ValueError saying which one can't be loaded and
    why (an export Sanguity wrote always loads; a damaged or hand-made one is refused whole, before anything is
    kept). Needs no database: the importer checks an upload with it before its review (importers/sanguity.py)."""
    out = {k: [] for k in ("edits", "same", "marks", "journal", "doses", "reminders", "medEntries", "supply", "costPlans", "costBills", "familyEntries", "insurance", "followups",
                           "requests", "appeals", "prep", "docCatalog", "docTags", "docLinks", "docRules")}
    checks = (("edits", ("corrections", "edits"), "correction", _edit),
              ("same", ("corrections", "same"), "same-result decision", None),
              ("marks", ("corrections", "marks"), "Costs mark", None),
              ("journal", ("journal",), "journal entry", _entry),
              ("doses", ("doses",), "logged dose", _dose),
              ("reminders", ("reminders",), "medication reminder", _reminder),
              ("medEntries", ("medEntries",), "medication of your own or change", _med_entry),
              ("supply", ("supply",), "medication supply setting", med_supply.from_export),   # (refill 3, #1667)
              ("costPlans", ("costPlans",), "plan year", _cost_plan),
              ("costBills", ("costBills",), "bill", _cost_bill),
              ("familyEntries", ("familyEntries",), "family history entry", family.restore_body),   # (#1134)
              ("insurance", ("insurance",), "insurance plan", insurance.check),   # (#1137)
              ("followups", ("followups",), "follow-up", followups.from_export),   # (#1138)
              ("requests", ("requests",), "records request", rec_requests.from_export),   # (#1133)
              ("appeals", ("appeals",), "appeal", appeals.from_export),   # (#1673)
              ("prep", ("prep",), "visit prep", visitprep.from_export),   # (visit-prep 8)
              ("docCatalog", ("docCatalog",), "document catalogue entry", doccat.from_export),   # (#1401)
              ("docTags", ("docTags",), "document tag", doccat.tag_from_export),
              ("docLinks", ("docLinks",), "document link", doccat.link_from_export),   # (documents 3b)
              ("docRules", ("docRules",), "document rule", docrules.from_export))   # (documents 4, #1402)
    for name, path, what, check in checks:
        for n, x in enumerate(_list(data, *path)):
            try:
                if name == "same":
                    if not isinstance(x, dict) or not isinstance(x.get("same"), bool) or not isinstance(x.get("value") or {}, dict):
                        raise ValueError("it doesn't say whether the two are the same")
                    a, b = _str(x.get("a"), KEY_MAX, "first result's key"), _str(x.get("b"), KEY_MAX, "second result's key")
                    if a == b:
                        raise ValueError("it links a result to itself")
                    out[name].append((x, (a, b, x["same"], x.get("value") or {})))
                elif name == "marks":
                    value = x.get("value") if isinstance(x, dict) else None
                    if not isinstance(value, dict) or not value or not all(k in MARK and MARK[k](v) for k, v in value.items()):
                        raise ValueError("it isn't a mark the Costs tab makes")
                    out[name].append((x, (_str(x.get("key"), KEY_MAX, "key"), value)))
                else:
                    if name == "journal" and x is not None:
                        _list(x, "photos")
                        if len(x.get("photos") or []) > journal_photos.MAX_PER_ENTRY:
                            raise ValueError(f"it has more than {journal_photos.MAX_PER_ENTRY} photos")
                    out[name].append((x, check(x)))
            except ValueError as e:   # JournalError, ReminderError and SettingError among them
                _fail(what, n, str(e).rstrip(".") + ".")
    for name, cap, what in (("costPlans", costplan.MAX_PLANS, "plan years"), ("costBills", costplan.MAX_BILLS, "bills"),
                            ("appeals", appeals.MOST, "appeals")):   # (#1673)
        if len(out[name]) > cap:   # as typing one more in is refused: thousands made every read of the profile slow
            raise ValueError(f"The export has {len(out[name]):,} {what}, and a profile keeps at most {cap:,} {what}. "
                             f"Remove some {what} in the profile it came from, then export it again.")
    # (visit-prep 8) the appointments' preps, as making one more is refused (review M4: never the general prep's entry)
    if (k := sum(1 for _, b in out["prep"] if b["appt"] is not None)) > visitprep.PREPS_MAX:
        raise ValueError(visitprep.EXPORT_PREPS.format(n=k))
    # (re-review N1) past the items a profile keeps (visitprep.ALL_ITEMS_MOST), the rest left out, counted ("prepLeft"),
    # not refused: the general prep has no fixed limit in the app, so an export Sanguity wrote could hold more
    out["prepLeft"], room = 0, visitprep.ALL_ITEMS_MOST
    for k, (x, b) in enumerate(out["prep"]):
        if len(b["items"]) > room:
            out["prepLeft"] += len(b["items"]) - room
            out["prep"][k] = (x, {**b, "items": b["items"][:room]})
        room -= len(out["prep"][k][1]["items"])
    # (#1401) as making one more is refused; with the profile's own, doccat.restore refuses past them too
    for n, cap, what in (
            (sum(c["body"].get("kind") == "key" for _, c in out["docCatalog"]), keydocs.MOST, "key documents"),
            (len({c["name"].casefold() for _, c in out["docTags"]} | {n.casefold() for _, c in out["docCatalog"] for n in c["tags"]}
                 | {n.casefold() for _, r in out["docRules"] for n in r["tags"]}),
             doccat.MAX_TAGS, "document tags"),   # (a tag a row or a rule names that docTags hasn't is made too)
            (len(out["docLinks"]), doccat.PROFILE_LINKS_MOST, "document links"),   # (documents 3b) restore_links: with the profile's
            (len(out["docRules"]), docrules.MOST, "document rules")):   # (documents 4) docrules.restore: with the profile's
        if n > cap:
            raise ValueError(f"The export has {n:,} {what}, and a profile keeps at most {cap:,} {what}. "
                             f"Remove some in the profile it came from, then export it again.")
    out["labmaps"], out["refiled"] = labmap.check_export(data)   # (#1097)
    out["look"], out["columns"] = lookmarks.check_export(data), csvmap.check_export(data)   # (#1671) pure: no database, no pepper
    out["units"] = unitchoices.check_export(data)   # (#1648) pure
    return out


def brings(data):
    """What an export's data.json brings besides the records, counted: {"corrections", "journal", "photos", "doses",
    "reminders"} with those it has (each the number in the file: what the profile has already is left as it is)."""
    got = check_parts(data)
    out = {"corrections": len(got["edits"]) + len(got["same"]) + len(got["marks"]) + len(got["labmaps"]) + len(got["refiled"])
                          + len(got["look"]) + len(got["columns"]) + len(got["units"]),
           "journal": len(got["journal"]),
           "photos": sum(len(x.get("photos") or []) for x, _ in got["journal"]), "doses": len(got["doses"]),
           "reminders": len(got["reminders"]), "medEntries": len(got["medEntries"]), "supply": len(got["supply"]),
           "costPlans": len(got["costPlans"]),
           "costBills": len(got["costBills"]), "familyEntries": len(got["familyEntries"]), "insurance": len(got["insurance"]),
           "followups": len(got["followups"]), "requests": len(got["requests"]), "appeals": len(got["appeals"]),
           "prep": sum(len(b["items"]) for _, b in got["prep"]),   # (visit-prep 8) items, not preps (Ruling 6)
           "prepLeft": got["prepLeft"],   # (re-review N1) past what a profile keeps: left out
           "docCatalog": len(got["docCatalog"]), "docTags": len(got["docTags"]), "docLinks": len(got["docLinks"]),
           "docRules": len(got["docRules"])}
    return {k: n for k, n in out.items() if n}


def med_changes(db, pid, data):
    """How many of an export's medication entries and supply settings are of medications other than the person's own it
    brings to profile pid (one there already isn't brought): those its import's Undo takes back (brought.py)."""
    got = check_parts(data)
    own = {b["key"] for _, b in got["medEntries"] if b.get("own")} - {b.get("key") for _, b in medications._rows(db, pid)}
    return sum(b["key"] not in own for _, b in got["medEntries"]) + sum(b["med"] not in own for _, b in got["supply"])


def edits_here(db, pid):
    """Whether profile pid has a correction of a kind already: a function asked of each (action, key, other, value)."""
    # (#937, #2041) two imports' lab events can share a key, each with its own correction, told apart by what each held:
    # one here is another record's where they held nothing in common
    have = {}   # (target, action, other) -> [whether one doesn't say what its record held, all that the others' did]
    for r in db.execute("SELECT target, action, other, value FROM edits WHERE profile_id=?", (pid,)):
        kept, held = have.setdefault((r["target"], r["action"], r["other"]), [False, set()]), edits._held(_dec(r["value"]))
        kept[0] |= not held
        kept[1] |= held or set()

    def here(action, key, other, value):
        kept, held = have.get((edits.target_hash(key), action, edits.target_hash(other) if other else None)), edits._held(value)
        return kept is not None and (not held or kept[0] or not held.isdisjoint(kept[1]))
    return here


def edits_new(db, pid):
    """Which of an export's corrections restore() adds to profile pid's: a function asked of each in turn (action, key,
    other, value), False for one of a kind the record has here already, or that the export has twice."""
    here, sent = edits_here(db, pid), set()

    def new(action, key, other, value):
        held = edits._held(value)
        same = (key, action, other or None, None if held is None else frozenset(held))
        if same in sent or here(action, key, other, value):
            return False
        sent.add(same)
        return True
    return new


def rekey(db, pid, data, got, rows=None):
    """(#1191) An export from before medications were grouped as now: what it keeps by a medication's key (in got, its
    check_parts), keyed as the medication its records have is now: their titles as corrected (its renames, among the
    profile's edits by now, or in rows, edits.apply's, before they're saved), as its marks were kept."""
    marked = got["doses"] or got["reminders"] or got["medEntries"] or got["supply"]
    old = medications.rekeyed(edits.apply(db, pid, json.loads(json.dumps(data)), rows)) if marked else {}
    for field, part in (("med", "doses"), ("med", "reminders"), ("key", "medEntries"), ("med", "supply")):
        for _, body in got[part]:
            if not body.get("own") and body.get(field) in old:
                body[field] = old[body[field]]


def restore(db, pid, data, photo, written, own=None, owner=None, until=None):
    """Put back what an export's data.json brings besides the records (#589): its corrections, same-result decisions and
    Costs marks (which find their records by key, so they apply to the records loaded with them, and can be undone
    like any made here), the journal with its photos, the medication log and reminders. Call inside the transaction
    that loads the records. photo(file): the bytes of a photo the zip names ("journal/photos/<id>.jpg"), or None (in
    phone mode a journal_photos.Taken);
    written: a list the photos' file names are added to as they're written, so a caller whose transaction fails
    removes them (photo_files). Each keeps who made it and when, by name: their accounts are on the other install.

    Nothing of the profile's own is changed: a correction of the same record (the same kind of edit), a decision on
    the same pair, a mark on the same payment, or the same entry (written by the same person at the same moment) is
    left as the profile has it, and counted as "here". On a phone what hangs on a medication that a correction renames goes with it
    (_follow). Returns {"corrections", "journal", "photos", "doses",
    "reminders", "supply", "here", "photos_missing"}: what was put back.

    (#1673) Appeals of claims and disputes of bills, after the records requests, their prev and bills through idmap.

    (visit-prep 8) Visit prep, after the follow-ups and records requests (its references found through them):
    data.json's "prep", shared; own (an uploaded export's prep/only-me.json, read by jobs._prep_own) only for owner,
    the account that uploaded it, as theirs alone ("prepOwn": never in what others are shown); with no owner, none.

    until (phone mode): the person's wall-clock time, YYYY-MM-DDTHH:MM: a dose later than that is left out, as none can be
    logged there before it's taken (med_log.ahead), and counted ("dosesAhead"); and one for a time hours ahead comes beside the
    schedule or not at all (med_log.beside), counted ("dosesFar"; those that come: "dosesBeside")."""
    data = crypto.mended(data)   # (#1892) a lone surrogate in a hand-edited data.json: U+FFFD, the parts' own _enc can't write it
    got = check_parts(data)
    n = dict.fromkeys(("corrections", "journal", "photos", "doses", "reminders", "medEntries", "supply", "costPlans", "costBills", "familyEntries", "insurance",
                       "followups", "requests", "appeals", "prep", "prepOwn", "prepOwn_left", "prepOwn_room", "prepLeft", "costPlansLeft", "docCatalog", "docTags", "docLinks", "docLinks_dropped", "docRules", "here", "photos_missing",
                       *(("dosesAhead", "dosesFar", "dosesBeside") if until else ())), 0)
    # (documents 3b) each own record's id in the export -> the id of the row written for it, or found here: what a link
    # names it by (restore_links)
    idmap = {}

    def mapped(kind, x, rid):
        if isinstance(x, dict) and doccat._an_id(x.get("id")) and rid:
            idmap.setdefault((kind, x["id"]), rid)

    # corrections, by the keys of the records they change
    is_new, events = edits_new(db, pid), {}
    for e in data.get("events") or []:
        if isinstance(e, dict):
            events.setdefault(edits.key_of(e), e)

    def add_edit(action, key, other, value, at):
        if not is_new(action, key, other, value):
            n["here"] += 1
            return False
        edits._insert(db, pid, None, action, key, value, other, at or dbm.now())
        n["corrections"] += 1
        return True

    # on a phone, as a person's rename of a medication does (#954): what hangs on it by its key follows it
    meds = medications.whole(db, pid)[0] if config.PHONE and any(e[0] == "rename" for _, e in got["edits"]) else None
    last = db.execute("SELECT IFNULL(MAX(id), 0) FROM edits").fetchone()[0]
    newest = []   # the newest edit's id before each of them is added
    for x, (action, key, other, value, moved) in got["edits"]:
        newest.append(db.execute("SELECT MAX(id) FROM edits").fetchone()[0] or -1)
        if "first" in value:   # (corrections())
            value = {**value, "first": newest[min(clock.stamp(value["first"]) or 0, len(newest) - 1)]}
        value = {**value, **({"by": x["by"][:BY_MAX]} if isinstance(x.get("by"), str) and x["by"] else {})}
        if action == edits.RULE:
            value.setdefault("batch", secrets.token_hex(8))   # undoing the rule undoes the entries it moved with it
        if not add_edit(action, key, other, value, clock.stamp(x.get("at"))) or action != edits.RULE:
            continue
        # the entries the rule moved come back from another source than the rule's, so each is moved on its own
        for k in moved:
            e = events.get(k)
            if e is not None:
                if add_edit("kind", k, None, {"was": edits._was(e), "k": value["k"], "batch": value["batch"],
                                              **({"by": value["by"]} if value.get("by") else {})}, clock.stamp(x.get("at"))):
                    n["corrections"] -= 1   # counted with its rule
    if meds:
        _follow(db, pid, meds, last)
    pairs = {r[0] for r in db.execute("SELECT pair FROM same_results WHERE profile_id=?", (pid,))}
    for x, (a, b, same, value) in got["same"]:
        pair = crossmatch.pair_hash(a, b)
        if pair in pairs:
            n["here"] += 1
            continue
        pairs.add(pair)
        value = {**value, **({"by": x["by"][:BY_MAX]} if isinstance(x.get("by"), str) and x["by"] else {})}
        db.execute("""INSERT INTO same_results(profile_id, pair, a_key, b_key, same, value, created_by, at)
                      VALUES(?, ?, ?, ?, ?, ?, NULL, ?)""",
                   (pid, pair, crypto.enc(a), crypto.enc(b), int(same), _enc(value), clock.stamp(x.get("at")) or dbm.now()))
        n["corrections"] += 1
    # (#1097) lab name matches, and the labs charted under another test (found once the records are saved: jobs.py
    # puts these back again after them)
    added = labmap.from_export(db, pid, data)
    n["corrections"] += added
    n["here"] += len(got["labmaps"]) - added
    # (#1671) Waiting for you's answers and the spreadsheet columns matched: by their keys and header rows, hashed here;
    # (#1648) the unit choices, by test and unit
    for added, here in (lookmarks.restore(db, pid, got["look"]), csvmap.restore(db, pid, got["columns"]),
                        unitchoices.restore(db, pid, got["units"])):
        n["corrections"] += added
        n["here"] += here
    marked = {r[0] for r in db.execute("SELECT target FROM cost_marks WHERE profile_id=?", (pid,))}
    for x, (key, value) in got["marks"]:
        th = oop.target_hash(key)
        if th in marked:
            n["here"] += 1
            continue
        marked.add(th)
        db.execute("INSERT INTO cost_marks(profile_id, target, target_key, value, created_by, at) VALUES(?, ?, ?, ?, NULL, ?)",
                   (pid, th, crypto.enc(key), _enc(value), clock.stamp(x.get("at")) or dbm.now()))
        n["corrections"] += 1

    # what people wrote: an entry made by the same person at the same moment is here already, as the profile has it
    # (#1214: matched by its body, one changed here since came back beside it), nor is a second mood for a day added
    entries, spots = _made(db, "journal", pid), None   # spots: the profile's (#1139), read once a photo names one
    moods = {b.get("t"): r[1] for r, b in ((r, _dec(r[0]) or {}) for r in db.execute("SELECT body, id FROM journal WHERE profile_id=? ORDER BY id", (pid,)))
             if b.get("kind") == "mood"}
    for x, body in got["journal"]:
        by, at, changed, changed_by = _who(x)
        found = _here(entries, at, by) or (moods.get(body["t"]) if body["kind"] == "mood" else None)
        if found:
            mapped("journal", x, found)
            n["here"] += 1
            continue
        jid = db.execute("""INSERT INTO journal(profile_id, body, created_by, created_name, created, changed_by, changed_name, changed)
                            VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""", (pid, _enc(body), by, at or dbm.now(), changed_by, changed)).lastrowid
        if body["kind"] == "mood":
            moods[body["t"]] = jid
        mapped("journal", x, jid)
        n["journal"] += 1
        pics = []
        for ph in (x.get("photos") or []) if body["kind"] != "mood" else []:
            raw = photo(ph.get("file")) if isinstance(ph, dict) and isinstance(ph.get("file"), str) else None
            if raw is None:
                n["photos_missing"] += 1
                continue
            clean, kind = journal_photos.from_export(raw, f"A photo in the export's journal ({ph['file']})")   # its metadata out (again)
            alt = " ".join(bidi.strip(ph["alt"]).split())[:journal_photos.ALT_MAX] if isinstance(ph.get("alt"), str) else ""   # (#1818)
            os.makedirs(journal_photos.folder(pid), mode=0o700, exist_ok=True)
            file = secrets.token_hex(16) + ".img"
            written.append(file)
            crypto.write_file(os.path.join(journal_photos.folder(pid), file), clean)
            spot = ph["spot"].get("name") if isinstance(ph.get("spot"), dict) else ph.get("spot")   # (#1139) by its name
            spot = " ".join(bidi.strip(spot).split())[:journal_photos.SPOT_MAX] if isinstance(spot, str) else ""   # (#1818)
            spots = journal_photos.spots(db, pid) if spot and spots is None else spots
            ph_id = db.execute("""INSERT INTO journal_photos(profile_id, entry_id, file, type, bytes, created, created_by, spot_id)
                                  VALUES(?, ?, ?, ?, ?, ?, NULL, ?)""", (pid, jid, file, kind, len(clean), at or dbm.now(),
                                                                       journal_photos.spot_named(db, pid, spot, None, spots) if spot else None)).lastrowid
            pics.append({"id": ph_id, "alt": alt})
            n["photos"] += 1
        if pics:
            db.execute("UPDATE journal SET body=? WHERE id=?", (_enc({**body, "photos": pics}), jid))
    rekey(db, pid, data, got)   # (its renames are put back above)
    if until:
        from . import phone, phone_zones, summary
        zone = summary.time_zone(db, phone.person_id(db))
    for table, name in (("med_doses", "doses"), ("med_reminders", "reminders")):
        kept = _made(db, table, pid)
        # a line edited keeps its earlier days as one more of its medication, made when it was: here with it
        lines = {(r["at"], r["by"] or "", r["med"]) for r in med_reminders.listing(db, pid)} if table == "med_reminders" else ()
        for x, body in got[name]:
            by, at, changed, changed_by = _who(x)
            if _here(kept, at, by) or at is not None and (at, by or "", body["med"]) in lines:
                n["here"] += 1
                continue
            then = until and table == "med_doses" and phone_zones.there(body, until, zone)   # (on the clock the dose was logged by)
            if then and med_log.ahead(body["t"], then):
                n["dosesAhead"] += 1
                continue
            if then and (held := med_log.beside(body, then)) is not body:
                n["dosesFar"] += 1
                if held is None:
                    continue
                n["dosesBeside"] += 1
                body = held
            if table == "med_reminders":   # one turned off in an export from before #1094 (no "paused") is paused
                old = "paused" not in x and x.get("on") is False
                db.execute("""INSERT INTO med_reminders(profile_id, body, remind, paused, created_by, created_name, created,
                              changed_by, changed_name, changed) VALUES(?, ?, ?, ?, NULL, ?, ?, NULL, ?, ?)""",
                           (pid, _enc(body), 0 if x.get("on") is False and not old else 1, int(old or x.get("paused") is True),
                            by, at or dbm.now(), changed_by, changed))
            else:
                db.execute("""INSERT INTO med_doses(profile_id, body, created_by, created_name, created, changed_by, changed_name,
                              changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""", (pid, _enc(body), by, at or dbm.now(), changed_by, changed))
            n[name] += 1
    # (#1091) the medications of the profile's own (one with the same key is here already) and its changes to the
    # records' (one to the same medication is here already: the profile's kept)
    keys = {}
    for r, b in medications._rows(db, pid):
        keys.setdefault(b.get("key"), r["id"] if b.get("own") else None)
    for x, body in got["medEntries"]:
        if body["key"] in keys:
            if body.get("own"):   # a link names a medication of the person's own only (doccat.ref_of)
                mapped("med", x, keys[body["key"]])
            n["here"] += 1
            continue
        by, at, changed, changed_by = _who(x)
        mid = db.execute("""INSERT INTO med_entries(profile_id, body, created_by, created_name, created, changed_by, changed_name,
                            changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""", (pid, _enc(body), by, at or dbm.now(), changed_by, changed)).lastrowid
        keys[body["key"]] = mid if body.get("own") else None
        if body.get("own"):
            mapped("med", x, mid)
        n["medEntries"] += 1
    # (refill 3, #1667) each medication's supply settings: one for a medication that has its own here already is
    # left as the profile has it
    keys = {b.get("med") for _, b in med_supply._rows(db, pid)}
    for x, body in got["supply"]:
        if body["med"] in keys:
            n["here"] += 1
            continue
        keys.add(body["med"])
        by, at, changed, changed_by = _who(x)
        db.execute("""INSERT INTO med_supply(profile_id, body, created_by, created_name, created, changed_by, changed_name,
                      changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""",
                   (pid, med_supply._enc(body), by, at or dbm.now(), changed_by, changed))
        n["supply"] += 1
    # (#1127, #1128) the plan years and bills typed in on Costs: one the same as one here is left
    for part, table, kind in (("costPlans", "cost_plans", "plan"), ("costBills", "cost_bills", "bill")):
        ids, left = [], []
        added, here = costplan._restore(db, table, pid, got[part], _who, ids, left)
        n["costPlansLeft"] += len(left)   # plan years that overlap one here
        for x, rid in ids:
            mapped(kind, x, rid)
        n[part] += added
        n["here"] += here
    # (#1134) the family history of the profile's own and its hidings of the records' (one with the same key is here)
    keys = {b.get("key") for _, b in family._rows(db, pid)}
    for x, body in got["familyEntries"]:
        if body["key"] in keys:
            n["here"] += 1
            continue
        keys.add(body["key"])
        by, at, changed, changed_by = _who(x)
        db.execute("""INSERT INTO family_entries(profile_id, body, created_by, created_name, created, changed_by, changed_name,
                      changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""", (pid, _enc(body), by, at or dbm.now(), changed_by, changed))
        n["familyEntries"] += 1
    # (#1137) the insurance plans (one of the same name and member ID is here already), each card's photos by their files
    for k, v in insurance.restore(db, pid, got["insurance"], photo, written, _who).items():
        n[k] += v
    # (#1138) follow-ups: one added by the same person at the same moment is here already, its words changed or not
    have = _made(db, "followups", pid)
    for x, body in got["followups"]:
        by, at, changed, changed_by = _who(x)
        if found := _here(have, at, by):
            mapped("followup", x, found)
            n["here"] += 1
            continue
        mapped("followup", x, db.execute("""INSERT INTO followups(profile_id, body, created_by, created_name, created, changed_by, changed_name,
                      changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""", (pid, _enc(body), by, at or dbm.now(), changed_by, changed)).lastrowid)
        n["followups"] += 1
    # (#1133) records requests: one added by the same person at the same moment is here already, as the profile has it
    have = _made(db, "records_requests", pid)
    for x, body in got["requests"]:
        by, at, changed, changed_by = _who(x)
        if found := _here(have, at, by):
            mapped("request", x, found)
            n["here"] += 1
            continue
        mapped("request", x, db.execute("""INSERT INTO records_requests(profile_id, body, created_by, created_name, created, changed_by, changed_name,
                      changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""", (pid, _enc(body), by, at or dbm.now(), changed_by, changed)).lastrowid)
        n["requests"] += 1
    # (#1673) appeals of claims, each claim by its key: one added by the same person at the same moment is here already;
    # each one's prev (the level before) mapped once all are in, to the row written or found for it when that's another
    # appeal of the same claim, as the routes hold it (appeals.check_prev), else dropped; (claim appeals 3) a dispute's
    # bill through idmap (the bills are restored above), none when the export didn't bring it. Past what a profile keeps
    # (appeals.MOST, with its own): refused whole, as the transaction is undone
    have, later, room = _made(db, "claim_appeals", pid), [], appeals.MOST - appeals.count(db, pid)
    for x, body in got["appeals"]:
        by, at, changed, changed_by = _who(x)
        if found := _here(have, at, by):
            mapped("appeal", x, found)
            n["here"] += 1
            continue
        if n["appeals"] >= room:
            raise appeals.AppealError(appeals.LOAD_PAST)
        if body["of"] == "bill":   # (claim appeals 3) its bill: the row written or found for the export's (costBills, above), else none
            body = {**body, "bill": idmap.get(("bill", body["bill"])) if body["bill"] is not None else None}
        aid = db.execute("""INSERT INTO claim_appeals(profile_id, body, created_by, created_name, created, changed_by, changed_name,
                            changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""",
                         (pid, _enc({**body, "prev": None}), by, at or dbm.now(), changed_by, changed)).lastrowid
        mapped("appeal", x, aid)
        if body["prev"] is not None:
            later.append((aid, body))
        n["appeals"] += 1
    for aid, body in later:
        to = idmap.get(("appeal", body["prev"]))
        if to is not None and (to == aid or appeals.subject(appeals.get(db, pid, to) or {}) != appeals.subject(body)
                               or appeals.subject(body)[1] is None):   # (claim appeals 3: a bill not brought holds no level before)
            to = None
        if to is not None:
            db.execute("UPDATE claim_appeals SET body=? WHERE id=? AND profile_id=?", (_enc({**body, "prev": to}), aid, pid))
    # (visit-prep 8) visit prep, its references to the journal and follow-ups through idmap; Only me items only for owner.
    # (fix round 1, I2) one person's own file never fails the import: a group that can't be loaded is left out and
    # counted ("prepOwn_left"), for its owner alone to be told (jobs._save)
    mine = []
    if owner and own is not None:
        mine, n["prepOwn_left"] = visitprep.own_groups(own)
    n["prepLeft"] += got["prepLeft"]
    if got["prep"] or mine:
        for k, v in visitprep.restore(db, pid, [b for _, b in got["prep"]], mine, owner, idmap).items():
            n[k] += v
    # (#1401) the documents' catalogue: tags first (by name, made where missing), then rows (by key; one here already is
    # "here", as the profile has it); then a key document an older export kept in its settings.json (stored before this,
    # import_dataset) is the catalogue's, as settings.put moves it
    if got["docCatalog"] or got["docTags"] or got["docRules"]:
        before = len(doccat.tags(db, pid))
        places = {}   # (documents 4, #1402) the rules first, a rule here already "here": each row's ruled names them by place
        if got["docRules"]:
            places, added, here = docrules.restore(db, pid, [r for _, r in got["docRules"]], [t for _, t in got["docTags"]])
            n["docRules"] += added
            n["here"] += here
        added, here = doccat.restore(db, pid, [c for _, c in got["docCatalog"]], [t for _, t in got["docTags"]], places)
        n["docCatalog"] += added
        n["docTags"] += len(doccat.tags(db, pid)) - before
        n["here"] += here
    # (documents 3b) the links between documents and records, each own record's by the row written for it or found here;
    # one whose record the export doesn't bring is dropped and counted
    if got["docLinks"]:
        added, here, dropped = doccat.restore_links(db, pid, [x for _, x in got["docLinks"]], idmap)
        n["docLinks"] += added
        n["docLinks_dropped"] += dropped
        n["here"] += here
    doccat.move_profile(db, pid)
    if any(n[k] for k in ("corrections", "journal", "doses", "reminders", "medEntries", "supply", "costPlans", "costBills", "familyEntries", "insurance", "followups",
                          "requests", "appeals", "docLinks")):
        records._bump(db, pid)
    return n


def _follow(db, pid, meds, last):
    """(phone mode) What hung on the medications that corrections put back since (ids after last) rename (meds: medications.whole's before
    them, the hidden ones too) follows each (medications.follow), kept with its own correction (edits.moved), as a person's rename keeps it: undone, it
    takes back what it took along. Each goes by what it was set on, where the notes of the imports here say (phone_undo.parted)."""
    from . import phone_undo
    after, fixes, _ = medications.whole(db, pid)
    moved, took = phone_undo.parted(db, pid, meds, after, fixes, last, medications.follow(db, pid, meds, after=after))
    if not moved:
        return
    by = {i: x["id"] for x in fixes if x["action"] == "rename" and x["id"] > last for i in x["ids"]}
    for m in meds:
        eid = by.get(medications._newest(m))
        own = {k: [x for x in xs if (medications.med_key(x[1]) if k == "journal" else x[1]) == m["key"]] for k, xs in moved.items()}
        apart = {}   # {the correction that took it: what}, where another of the medication's records' did
        for k, xs in own.items() if took else ():
            for x in xs:
                if (its := by.get(took.get((phone_undo.MOVED[k], x[0])), eid)) != eid:
                    apart.setdefault(its, {}).setdefault(k, []).append(x)
        for its, went in apart.items():
            edits.moved(db, pid, its, went)
            own = {k: [x for x in xs if x not in went.get(k, ())] for k, xs in own.items()}
        if eid is not None:
            edits.moved(db, pid, eid, {k: xs for k, xs in own.items() if xs})


class _Undone(Exception):
    """A try of restore() is over (tried)."""


@contextlib.contextmanager
def undone(db):
    """A transaction whose writes are there for what's inside to read, and undone after it, whatever happens."""
    with contextlib.suppress(_Undone), dbm.transaction(db):
        yield
        raise _Undone


@contextlib.contextmanager
def tried(db, pid, data, photo, own=None, owner=None, until=None):
    """(phone mode) What restore() would write now, there for what's inside to read and undone after it, whatever happens,
    so a review says what an export changes by its rows and never by a second reading of its rules. Yields restore()'s
    counts. photo(file) gives None for each, so no picture is written. No one else can write meanwhile: only fetch inside, and try
    what the save itself would write next (phone_try.py)."""
    with undone(db):
        yield restore(db, pid, data, photo, [], own=own, owner=owner, until=until)


def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _made(db, table, pid):
    """The ids of the profile's entries in table each person made at each moment, oldest first: {(created, created_name):
    [id, ...]}."""
    out = collections.defaultdict(list)
    for r in db.execute(f"SELECT created, created_name, id FROM {table} WHERE profile_id=? ORDER BY id", (pid,)):
        out[(r[0], r[1] or "")].append(r[2])
    return out


def _here(made, at, by):
    """Whether an export's entry, made by `by` at `at`, is one of the profile's (#1214): one it made then, not yet
    matched (_made's, taken off), whatever was changed in either since; its id (documents 3b: what a link to the entry
    is put back on), else None. One with no moment is never here."""
    if at is None or not made.get((at, by or "")):
        return None
    return made[(at, by or "")].pop(0)


def photos_named(data):
    """The files an export's data.json names as photos restore() puts back, the journal's and then the cards', each once."""
    def of(key, names):
        for x in data.get(key) if isinstance(data.get(key), list) else ():
            if isinstance(x, dict):
                yield from (n for n in names(x) if isinstance(n, str))
    found = [*of("journal", lambda x: [p.get("file") for p in x.get("photos") or [] if isinstance(p, dict)] if isinstance(x.get("photos"), list) else []),
             *of("insurance", lambda x: [x.get(s) for s in insurance.SIDES])]
    return list(dict.fromkeys(found))


@contextlib.contextmanager
def photo_files(pid):
    """The list restore() adds the journal photos it writes to; removed again if what's inside fails (the transaction
    that would have kept their rows was rolled back)."""
    written = []
    try:
        yield written
    except BaseException:
        for f in written:   # (#1137: an insurance card's photo, "insurance/<file>")
            if f.startswith("insurance/"):
                insurance._unlink(pid, f[len("insurance/"):])
            else:
                journal_photos._unlink(pid, f)
        raise


def _kept_names(data, names):
    """(#1401) {a linked document's path in the export: where it's kept in the profile's folder instead}. Each file a
    record links to at documents/<id>/<name>, named by its title (since #1401) or by the stored file's name (before),
    is kept as documents/<id>/<crypto.keyed_name of that path>.<ext>: no title is on disk in clear, and the same file
    of the same export lands at the same place again (with the same data key, and from this version on;
    prof.import_dataset finds its document id by it). An HTML record keeps its name: its pages link to their pictures
    beside it. names: the zip's entries."""
    out = {}
    for d in (data.get("details") or {}).values():
        if not isinstance(d, dict) or d.get("type") != "file" or not isinstance(d.get("url"), str):
            continue
        rel = d["url"].split("#", 1)[0]
        m = DOC_FILE.match(rel)
        if not m or rel not in names or rel in out:
            continue
        ext = posixpath.splitext(m.group(2))[1].lstrip(".").lower()
        if ext in prof.HTML_DOCS:
            continue
        out[rel] = f"documents/{m.group(1)}/{crypto.keyed_name(rel)}" + (f".{ext}" if re.fullmatch(r"[a-z0-9]{1,10}", ext) else "")
    return out


def _relinked(data, moved):
    """data (an export's data.json) with each document link moved (_kept_names) pointing at its new place."""
    for d in (data.get("details") or {}).values():
        if isinstance(d, dict) and d.get("type") == "file" and isinstance(d.get("url"), str):
            rel, sep, frag = d["url"].partition("#")
            if rel in moved:
                d["url"] = moved[rel] + sep + frag
    return data


def import_archive(db, pid, archive):
    """Unpack an export into the profile's own folder (so its documents stay) and load it: the records, and what
    restore() puts back with them, in one transaction. Returns the number of documents. It's unpacked into a folder
    of its import's own, imported/<import id>/ (#945: prof.import_dataset's unpacked), so what an earlier import was
    loaded from stays until this one is saved, and then goes. Its uploads become the profile's uploads again, ready,
    as they were. The activity log in the zip is history from the other install and isn't merged in."""
    base = prof.imported_dir(pid)
    os.makedirs(base, mode=0o700, exist_ok=True)
    new = os.path.join(base, prof.UNPACKING + secrets.token_hex(4))
    try:
        return _import_archive(db, pid, archive, new)
    finally:
        shutil.rmtree(new, ignore_errors=True)   # (where the import wasn't saved: what it unpacked)


def _import_archive(db, pid, archive, new):
    with zipfile.ZipFile(archive) as zf:
        files = [i for i in zf.infolist() if not i.is_dir()]
        if "data.json" not in [i.filename for i in files]:
            raise ValueError("this zip has no data.json: it isn't a Sanguity export")
        if len(files) > MAX_ENTRIES or sum(i.file_size for i in files) > MAX_BYTES:
            raise ValueError(f"this zip holds more than {MAX_ENTRIES} files or {MAX_BYTES // 2**30} GB unpacked: "
                             "too big to be a Sanguity export")
        try:
            data = nesting.loads(zf.read("data.json"), "this zip's data.json")
            check_parts(data)   # refused before anything is unpacked (#589)
            moved = _kept_names(data, {i.filename for i in files})   # (#1401) no title on disk
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            raise ValueError("this zip's data.json isn't readable Sanguity data") from None
        sent = {}   # upload id in the zip -> its entries
        for i in files:
            parts = i.filename.split("/")
            if not ALLOWED.match(i.filename) or ".." in parts or "" in parts:
                raise ValueError(f"unexpected entry in the zip: {i.filename}")
            if (m := UPLOAD.match(i.filename)):
                if ONLY_ME_IN.search(m.group(2)):   # (visit-prep 8) someone's own Only me items: never put back with an upload
                    continue
                sent.setdefault(int(m.group(1)), []).append((m.group(2), i))
                continue
            if i.filename in LEFT_OUT or i.filename.startswith(("journal/", "insurance/")):   # a photo: restore() keeps it (#589, #1137)
                continue
            target = os.path.join(new, *moved.get(i.filename, i.filename).split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if i.filename == "data.json" and moved:   # its links pointing at where the documents are kept (#1401)
                crypto.write_file(target, json.dumps(_relinked(data, moved), separators=(",", ":")).encode())
                continue
            if (w := WAVE.match(i.filename)):   # an ECG's samples, beside the daily.json that lists it (watch_store.wave)
                try:
                    wave = ecg.unpack(ecg.pack(nesting.loads(zf.read(i))))
                except (ValueError, TypeError, AttributeError):
                    wave = None
                if wave:
                    crypto.write_file(target + ".gz", ecg.pack(wave))
                continue
            crypto.write_file(target, zf.read(i))   # kept encrypted in the profile's folder
        for sid, entries in sorted(sent.items()):   # (#1056) every upload fits here, before any record is replaced
            try:
                uploads.fits([(rel, i.file_size) for rel, i in entries])
            except uploads.UploadError as e:
                raise ValueError(f"upload {sid} in the zip can't be kept on this server ({e}): nothing was imported") from None
        photos = {i.filename: i for i in files if i.filename.startswith(("journal/photos/", "insurance/"))}

        def then(db, data, folder):   # what people wrote and decided, with the records (#589); the phone's summary
            restore(db, pid, data, lambda name: zf.read(photos[name]) if name in photos else None, written)
            watch = os.path.join(folder, "watch", "daily.json")
            if os.path.isfile(watch):
                db.execute("UPDATE profiles SET watch_file=? WHERE id=? AND (watch_file IS NULL OR watch_file LIKE ?)",
                           (watch, pid, os.path.join(prof.profile_dir(pid), "%")))
        with photo_files(pid) as written:
            n = prof.import_dataset(db, pid, new, then=then, unpacked=True)
        kept = 0
        for sid, entries in sorted(sent.items()):
            upload_id = uploads.create(db, pid, None, put_back=uploads.LOADED)   # kept though no job reads it (#944)
            try:
                for rel, i in entries:
                    with zf.open(i) as src:
                        uploads.add_file(db, pid, upload_id, rel, src)
                uploads.finish(db, pid, upload_id, unzip=False)   # unpacked already: zips left in it stay zips
                cycle_tracking.strip_finished(db, pid, upload_id)   # (#555)
                strip_uploads(db, pid, upload_id)   # an export uploaded there once keeps only what this profile imports (#918)
            except Exception as e:   # (#1056) the records are replaced by now: said so, and not undone
                with contextlib.suppress(Exception):
                    uploads.discard(db, pid, upload_id)
                why = str(e) if isinstance(e, uploads.UploadError) else type(e).__name__
                raise PartlyImported(f"its records were imported ({n} documents), and {kept} of its {len(sent)} uploads, "
                                     f"but upload {sid} can't be kept: {why}", n) from None
            kept += 1
    return n


class PartlyImported(ValueError):
    """(#1056) An export's records were imported, then one of its uploads couldn't be kept: the profile holds the
    records now (documents: how many), the uploads before it, not that one or those after it."""
    def __init__(self, message, documents):
        super().__init__(message)
        self.documents = documents
