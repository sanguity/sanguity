"""The documents' catalogue (documents 3, #1401; doccat.py). The route:

  PUT    /api/profiles/{pid}/documents/{doc}/details    editors and up: a document's Details, any of {title, date, kind,
                                                        keyKind, from, tags, note, kept, filed, suggest}; suggest: false
                                                        (Not these alone: the document's suggestions put away, neither
                                                        filed nor logged; with others, Use these). Title and Date are
                                                        corrections of the document's first record (edits.py, logged as
                                                        an edit is); the rest its catalogue row, changed only in the keys
                                                        sent (a key sent as null or "" removes it) and filed; refused in
                                                        words (400; 404 for a document not the profile's), logged as a
                                                        count ({"change": "details", "count": 1}); the reply carries the
                                                        records as the page loads them (#271). was: what each field
                                                        sent held on the page; one someone changed since is refused
                                                        (409, {detail, now: what those fields hold}), nothing saved
  POST   /api/profiles/{pid}/documents/bulk             editors and up: several documents at once, {docs, add_tags?,
                                                        remove_tags?, kind?, from?, filed?}: each still in the records
                                                        changed in only what's sent, and filed (doccat.bulk); the reply's
                                                        {changed, missing} counts them and names the gone ones; refused
                                                        in words (400: Key document, more than 500, nothing to change, a
                                                        tag not the profile's), logged once as a count ({"change": "bulk",
                                                        "count": n}) when one changed. Its reply's "undo", and that of a
                                                        Details PUT of {filed: true} alone, sent back alone ({undo})
                                                        undoes it (doccat.undo_change): {restored, kept}, those
                                                        changed since left as they are, logged with "undo": true; 400
                                                        for one not given for this profile
  GET    /api/profiles/{pid}/doc-tags                   viewers and up: the profile's tags, each with the number of
                                                        documents holding it ({"tags": [{id, name, colour, count}]})
  POST   /api/profiles/{pid}/doc-tags                   editors and up: a tag made, {name, colour} (201)
  PUT    /api/profiles/{pid}/doc-tags/{tid}             editors and up: a tag renamed or recoloured, {name?, colour?}
  DELETE /api/profiles/{pid}/doc-tags/{tid}             editors and up: a tag deleted, taken off every document; the
                                                        reply's "undo" is what its restore takes
  POST   /api/profiles/{pid}/doc-tags/{tid}/restore     editors and up: a deleted tag back, {undo}, with its id, on the
                                                        documents it was on (201; 409 when its name is taken since, or its id
                                                        by a tag of this profile; 404 for an id another profile holds;
                                                        400 for an undo whose "sig" isn't delete's own, #1880)
                                                        Each tag write is refused in words (400; 404 for a tag not the
                                                        profile's), logged as a count ({"change": "tag", "count": 1})
                                                        and answers with the records
  GET    /api/profiles/{pid}/doc-zip?docs=a,b,c         viewers and up: several documents as one zip (1 to 200 ids, a
                                                        repeat once), streamed a file at a time (doccat.zip_stream), each
                                                        named "YYYY-MM-DD <title>.<ext>" as its own download is
                                                        (doccat.zip_names), an HTML one in a folder with the pictures and
                                                        styles it links (doccat.zip_files, #1881), each logged as opened
                                                        (main._opened, once a session); 400 for more than 200, or more
                                                        than 2000 files with those (doccat.ZIP_FILES_MOST), 404 for an id
                                                        not the profile's (naming none) or a file gone

  POST   /api/profiles/{pid}/documents/{doc}/links      editors and up: the document linked to a record, {rec: {type,
                                                        id}} (an event by its served id; a bill, plan year, follow-up,
                                                        records request, medication of the person's own or journal entry
                                                        by its row's), the profile's only (201; 404 for a document or a
                                                        record not the profile's, 400 for what isn't a record, 409 for a
                                                        link there already); a link from the import a person hid is shown
                                                        again (Unlink's Undo)
  DELETE /api/profiles/{pid}/documents/{doc}/links/{rec_hash}   editors and up: the link to the record of rec_hash (32 hex,
                                                        else 404) taken off: a person's deleted, one Sanguity made hidden
                                                        (worked out here from the records, never from the request);
                                                        404 "That link isn't one of this document's." otherwise
                                                        Both are logged as a count ({"change": "link" | "unlink",
                                                        "count": 1, "import"?: true}), each is the other's Undo, and
                                                        each answers with the records and the document's links after
                                                        ({"links": [...]}, as GET …/documents lists them)

  PUT    /api/profiles/{pid}/doc-views                  anyone the profile is shared with (documents 5, #1402): their own
                                                        saved views of its Documents tab, whole, {value, was} (docviews.py;
                                                        409 when changed since in another tab, 400 in words); the reply
                                                        {"views"}; logged as the account's own settings.user event, its
                                                        label only, never in the profile's log. Another account never
                                                        reads them: GET …/settings gives each its own (settings.of_profile)

A document's first record is the lowest id of the profile's records linking to its file (doccat.first_event, whose
Title and Date are corrected; doccat.row_key, the catalogue's, one hidden or merged away included): one catalogue a document, however many records link to it.
"""
import json
import re
from typing import Any, List, Literal, Optional

import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, StrictInt, constr

from . import activity, clock, crypto, db as dbm, doccat, docviews, documents, edits, profiles as prof, records, settings
from .main import _client_ip, _opened, get_db, need, user
from .routes_edits import with_records

router = APIRouter()
_CLOCK = re.compile(r"T\d{2}:\d{2}(:\d{2})?")


class Was(BaseModel):
    """What each field a Details save changes held on the page (Details.was): None, nothing."""
    title: Optional[str] = None   # (no cap: an imported title can be longer than one typed may be)
    date: Optional[str] = Field(None, max_length=40)
    kind: Optional[str] = Field(None, max_length=40)
    keyKind: Optional[str] = Field(None, max_length=40)
    from_: Optional[str] = Field(None, alias="from", max_length=doccat.FROM_MOST * 2)
    note: Optional[str] = Field(None, max_length=doccat.NOTE_MOST * 2)
    kept: Optional[str] = Field(None, max_length=doccat.KEPT_MOST * 2)


class Details(BaseModel):
    """What a Details save sends: only what it changes (a field left out is kept, lead ruling F9). Each text at most
    twice its cap here, so doccat.clean says the cap in words rather than a 422."""
    kind: Optional[str] = Field(None, max_length=40)
    keyKind: Optional[str] = Field(None, max_length=40)
    from_: Optional[str] = Field(None, alias="from", max_length=doccat.FROM_MOST * 2)
    tags: Optional[List[int]] = Field(None, max_length=1000)   # (as F8) doccat.clean says its 50 in words; the whole list, from an older page
    add_tags: Optional[List[StrictInt]] = Field(None, max_length=doccat.TAGS_MOST * 2)   # (#1398) ticked, and unticked: applied to the row as it is
    remove_tags: Optional[List[StrictInt]] = Field(None, max_length=doccat.TAGS_MOST * 2)
    note: Optional[str] = Field(None, max_length=doccat.NOTE_MOST * 2)
    kept: Optional[str] = Field(None, max_length=doccat.KEPT_MOST * 2)
    filed: Optional[Literal[True]] = None
    title: Optional[constr(max_length=300)] = None
    date: Optional[constr(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None
    suggest: Optional[Literal[False]] = None   # (documents 4) the suggestions from its text put away: Use these, Not these
    was: Optional[Was] = None   # (left out: nothing is compared)


def _alike(k, v):
    """What the field k holds or is sent, as it's compared: as it would be kept (a note's own indentation is part of it), so
    spaces, line breaks and characters that aren't kept are never someone's change."""
    return (doccat._note(v) if k == "note" else doccat._folded(v) if k in ("title", "from", "kept") else v) or ""


def _changed_since(db, pid, eid, key, sent, was):
    """{field: what it holds now} of the fields sent that someone changed since the page read them (was), to something
    other than what's sent, each compared as _alike says. The Kind only once it's picked, and Title and Date as the record
    eid is shown (a Title without the spaces at its ends, as the page sends it)."""
    have = doccat.row(db, pid, key)
    now = {k: v for k, v in (have["body"] if have else {}).items() if k in was}
    if "title" in was or "date" in was:
        e = next((e for e in json.loads(records.served(db, pid) or b"{}").get("events") or [] if e.get("id") == eid), {})
        now.update({k: v for k, v in (("title", str(e.get("title") or "").strip()), ("date", str(e.get("t") or "")[:10])) if k in was})
    out = {k: now.get(k) for k in was if k in sent and (k != "kind" or now.get(k))
           and _alike(k, now.get(k)) not in (_alike(k, was[k]), _alike(k, sent[k]))}
    if "keyKind" in out and not out["keyKind"]:   # no key document any more: its Kind is said too, so Save again sends both
        out["kind"] = have["body"].get("kind") if have else None
    return out


def _clock(db, pid, e):
    """The time of day the record is shown at ("THH:MM[:SS]", or ""): a Date set in Details keeps it. That of its
    date correction when it has one, else its own as imported (without its zone: a correction's time is the day's)."""
    r = db.execute("SELECT value FROM edits WHERE profile_id=? AND target=? AND action='date'",
                   (pid, edits.target_hash(edits.key_of(e)))).fetchone()
    t = ((edits._dec(r["value"]) or {}).get("t") if r else None) or e.get("t")
    m = _CLOCK.match(t[10:]) if isinstance(t, str) else None
    return m.group(0) if m else ""


@router.put("/api/profiles/{pid}/documents/{doc}/details")
def details(pid: int, doc: str, body: Details, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    sent = body.model_dump(exclude_unset=True, by_alias=True)   # (lead ruling F9) what's left out is kept
    was, asked = sent.pop("was", None) or {}, dict(sent)
    title, date = sent.pop("title", None), sent.pop("date", None)
    if not sent and title is None and date is None:
        raise HTTPException(400, "There's nothing to change.")
    quiet = sent == {"suggest": False} and title is None and date is None   # (documents 4) Not these: neither filed nor logged
    try:
        with dbm.transaction(db):
            need(db, s, pid, "editor")   # again, inside the write lock: the role may have changed since the first look
            e, key = doccat.first_event(db, pid, doc), doccat.row_key(db, pid, doc)
            if now := _changed_since(db, pid, e["id"], key, asked, was):   # refused before anything is written
                return JSONResponse({"detail": "Someone changed this document since you opened it.", "now": now}, 409)
            ip = _client_ip(request)
            if title is not None:
                edits.add(db, pid, s["id"], "rename", e["id"], title=title)
                activity.log(db, "edit", s, pid, {"action": "rename", "title": e.get("title"), "to": title.strip()}, ip)
            if date is not None:
                edits.add(db, pid, s["id"], "date", e["id"], t=date + _clock(db, pid, e))
                activity.log(db, "edit", s, pid, {"action": "date", "title": e.get("title")}, ip)
            had = doccat.row(db, pid, key) if asked == {"filed": True} else None
            body = doccat.change(db, pid, key, (lambda was: sent) if quiet else (lambda was: {**sent, "filed": True}), s["id"])
            undo = doccat.change_undo(db, pid, [(doccat.key_hash(db, key), had["body"] if had else {}, body)]) if asked == {"filed": True} else None
            if not quiet:
                activity.log(db, "documents", s, pid, {"change": "details", "count": 1}, ip)
    except doccat.CatalogError as x:
        raise HTTPException(404 if isinstance(x, doccat.NotFound) else 400, str(x)) from None
    except edits.EditError as x:
        raise HTTPException(400, str(x)) from None
    return with_records(db, pid, {"doc": doc, **({"undo": undo} if undo else {})})


class Bulk(BaseModel):
    """What the bulk bar sends: the documents and only what it changes (a field left out is kept, as Details). The
    500 cap is doccat.bulk's to say in words (lead ruling F8); a generous outer bound only here."""
    docs: List[constr(max_length=64)] = Field([], max_length=doccat.BULK_MOST * 2)
    add_tags: Optional[List[StrictInt]] = Field(None, max_length=doccat.TAGS_MOST * 2)
    remove_tags: Optional[List[StrictInt]] = Field(None, max_length=doccat.TAGS_MOST * 2)
    kind: Optional[str] = Field(None, max_length=40)
    from_: Optional[str] = Field(None, alias="from", max_length=doccat.FROM_MOST * 2)
    filed: Optional[Literal[True]] = None
    undo: Optional[str] = Field(None, max_length=doccat.CHANGE_UNDO_MOST)   # alone: a change's own (its reply's), undone


@router.post("/api/profiles/{pid}/documents/bulk")
def bulk(pid: int, body: Bulk, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    sent = body.model_dump(exclude_unset=True, by_alias=True)   # (lead ruling F9) what's left out is kept
    docs = sent.pop("docs", [])
    if "undo" in sent and (docs or len(sent) > 1):
        raise HTTPException(400, "There's nothing to change.")
    try:
        with dbm.transaction(db):
            need(db, s, pid, "editor")   # again, inside the write lock
            back = "undo" in sent
            got = doccat.undo_change(db, pid, sent["undo"]) if back else doccat.bulk(db, pid, docs, sent, s["id"])
            if n := got["restored" if back else "changed"]:
                activity.log(db, "documents", s, pid, {"change": "bulk", "count": n, **({"undo": True} if back else {})}, _client_ip(request))
    except doccat.CatalogError as x:
        raise HTTPException(400, str(x)) from None
    return with_records(db, pid, got)


class NewTag(BaseModel):
    """A tag made. The name's length and the colour's range are doccat's to say, in words (lead ruling F19): a
    generous outer bound only here."""
    name: str = Field(max_length=doccat.NAME_MOST * 10)
    colour: StrictInt


class TagChange(BaseModel):
    name: Optional[str] = Field(None, max_length=doccat.NAME_MOST * 10)
    colour: Optional[StrictInt] = None


class TagUndo(BaseModel):
    id: StrictInt
    name: str = Field(max_length=doccat.NAME_MOST * 10)
    colour: StrictInt
    docs: List[StrictInt] = Field(max_length=200_000)   # the catalogue rows that held it (delete's reply)
    sig: Optional[str] = Field(None, max_length=4_000_000)   # (#1880) delete's signature, checked by doccat.restore_tag


class TagRestore(BaseModel):
    undo: TagUndo


def _tag_write(db, s, pid, request, do):
    """do() in a transaction, logged as a tag change; doccat's refusals in words (404 for a tag not the profile's,
    409 for one that can't come back)."""
    try:
        with dbm.transaction(db):
            need(db, s, pid, "editor")   # again, inside the write lock
            got = do()
            activity.log(db, "documents", s, pid, {"change": "tag", "count": 1}, _client_ip(request))
    except doccat.TagConflict as x:
        raise HTTPException(409, str(x)) from None
    except doccat.CatalogError as x:
        raise HTTPException(404 if str(x) == doccat.NO_TAG else 400, str(x)) from None
    return got


@router.get("/api/profiles/{pid}/doc-tags")
def doc_tags(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return {"tags": doccat.tags(db, pid, counts=True)}


@router.post("/api/profiles/{pid}/doc-tags", status_code=201)
def make_doc_tag(pid: int, body: NewTag, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    tag = _tag_write(db, s, pid, request, lambda: doccat.make_tag(db, pid, body.name, body.colour))
    return with_records(db, pid, {"tag": tag}, 201)


@router.put("/api/profiles/{pid}/doc-tags/{tid}")
def change_doc_tag(pid: int, tid: int, body: TagChange, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    tag = _tag_write(db, s, pid, request, lambda: doccat.change_tag(db, pid, tid, body.name, body.colour))
    return with_records(db, pid, {"tag": tag})


@router.delete("/api/profiles/{pid}/doc-tags/{tid}")
def delete_doc_tag(pid: int, tid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    got = _tag_write(db, s, pid, request, lambda: doccat.delete_tag(db, pid, tid))
    return with_records(db, pid, got)


@router.post("/api/profiles/{pid}/doc-tags/{tid}/restore", status_code=201)
def restore_doc_tag(pid: int, tid: int, body: TagRestore, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    if body.undo.id != tid:   # (lead ruling F19) the tag the address names is the one coming back
        raise HTTPException(400, doccat.NO_TAG)
    tag = _tag_write(db, s, pid, request, lambda: doccat.restore_tag(db, pid, body.undo.model_dump()))
    return with_records(db, pid, {"tag": tag}, 201)


class DocViews(BaseModel):
    """(documents 5, #1402) the account's saved views of this profile's documents, whole, with the views they were made
    from ("was", #923): a change made since in another tab is never lost under it"""
    value: Any
    was: Any = None


@router.put("/api/profiles/{pid}/doc-views")
def doc_views(pid: int, body: DocViews, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    try:
        with dbm.transaction(db):
            need(db, s, pid, "viewer")   # again, inside the write lock: still a member
            views, changed = docviews.save(db, pid, s["id"], body.value, body.was, "was" in body.model_fields_set)
            if changed:   # the account's own, as any of its own settings (routes_settings._log): the label alone
                activity.log(db, "settings.user", s, None, {"setting": docviews.KEY, "label": docviews.LABEL}, _client_ip(request))
    except docviews.Changed as x:
        raise HTTPException(409, str(x)) from None
    except (docviews.ViewError, settings.SettingError) as x:   # (SettingError: the whole map's check, settings.put)
        raise HTTPException(400, str(x)) from None
    return {"views": views}


class RecRef(BaseModel):
    """A record as the page names it: its type and its id (an event's served id). What isn't one is doccat.ref_of's to
    say in words (400); only the shape is checked here."""
    type: constr(max_length=20)
    id: StrictInt


class LinkBody(BaseModel):
    rec: RecRef


class DocBack(BaseModel):
    """(#1897) A document a Remove's reply named (doccat.links_to), sent back by its Undo's POST as "links": its id
    only; a "from" with it isn't read (whether a link is the import's is the server's to work out)."""
    doc: constr(max_length=64)


def relink_plan(db, pid, links):
    """(#1897) A Remove's Undo, in its POST's transaction before the add writes anything: doccat.relink_plan of the
    documents of links (DocBack's, at most doccat.RELINK_MOST), or [] for none sent."""
    return doccat.relink_plan(db, pid, [x.doc for x in links]) if links else []


def relink(db, s, pid, ref, plan, request):
    """(#1897) relink_plan's documents linked to the add's new row of ref (doccat.relink, no records read), logged as
    Link is. Past the caps: HTTPException in words (doccat.status_of), so the transaction adds nothing."""
    if not plan:
        return
    try:
        n = doccat.relink(db, pid, ref, plan, s["id"])
    except doccat.CatalogError as x:
        raise HTTPException(doccat.status_of(x), str(x)) from None
    if n:
        activity.log(db, "documents", s, pid, {"change": "link", "count": n}, _client_ip(request))


def _doc_links(db, pid, doc):
    """The document's links as the listing gives them (records.document_list, kept with the records), or []."""
    got = records.document_list(db, pid)
    return [dict(x) for x in ((got[1] if got else {}).get(doc) or {}).get("links") or []]


def _made_hashes(db, pid, doc):
    """The rec_hashes of the document's links Sanguity makes, the ones a person hid included (records.document_list)."""
    got = records.document_list(db, pid)
    return ((got[1] if got else {}).get(doc) or {}).get("made") or frozenset()


def _made(db, pid, doc, h):
    """The link Sanguity made of the document to the record of rec_hash h, as unlink takes it ({"h", "rec"}), worked
    out from the records alone: the listing's link from the import of that h, its reference rebuilt from the record it
    names (an event's key as stored, edits.event_key; a bill's id) and its hash checked again. None when there's none."""
    x = next((x for x in _doc_links(db, pid, doc) if x["h"] == h and x.get("from") == "import" and "id" in x), None)
    if x is None:
        return None
    try:
        ref = {"type": "event", "key": edits.event_key(db, pid, x["id"])} if x["type"] == "event" else \
              {"type": x["type"], "id": x["id"]} if x["type"] == "bill" else None
    except edits.EditError:
        return None
    return {"h": h, "rec": ref} if ref is not None and doccat.rec_hash(db, ref) == h else None


@router.post("/api/profiles/{pid}/documents/{doc}/links", status_code=201)
def link_doc(pid: int, doc: str, body: LinkBody, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        with dbm.transaction(db):
            need(db, s, pid, "editor")   # again, inside the write lock
            key = doccat.row_key(db, pid, doc)
            ref = doccat.ref_of(db, pid, body.rec.model_dump())
            h = doccat.rec_hash(db, ref)
            made = h in _made_hashes(db, pid, doc)   # (review of Tasks 4-5) hidden or not: the listing drops a hidden one
            got = doccat.link_or_show(db, pid, key, ref, s["id"], made)
            if got == "here":
                raise doccat.LinkConflict(doccat.LINKED_ALREADY)
            activity.log(db, "documents", s, pid, {"change": "link", "count": 1, **({"import": True} if got == "shown" else {})},
                         _client_ip(request))   # "shown": the import's link shown again (Unlink's Undo)
    except doccat.CatalogError as x:
        raise HTTPException(doccat.status_of(x), str(x)) from None
    return with_records(db, pid, {"links": _doc_links(db, pid, doc)}, 201)


@router.delete("/api/profiles/{pid}/documents/{doc}/links/{rec_hash}")
def unlink_doc(pid: int, doc: str, rec_hash: str, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        doccat.check_rec_hash(rec_hash)   # (before the document's looked up: NO_LINK, as unlink says it)
        with dbm.transaction(db):
            need(db, s, pid, "editor")   # again, inside the write lock
            key = doccat.row_key(db, pid, doc)
            hid = doccat.unlink(db, pid, key, rec_hash, _made(db, pid, doc, rec_hash), s["id"])
            activity.log(db, "documents", s, pid, {"change": "unlink", "count": 1, **({"import": True} if hid else {})},
                         _client_ip(request))
    except doccat.CatalogError as x:
        raise HTTPException(doccat.status_of(x), str(x)) from None
    return with_records(db, pid, {"links": _doc_links(db, pid, doc)})


@router.get("/api/profiles/{pid}/doc-zip")
def doc_zip(pid: int, request: Request, docs: str = "", s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    asked = list(dict.fromkeys(d.strip()[:64] for d in docs.split(",") if d.strip()))
    if len(asked) > doccat.ZIP_MOST:
        raise HTTPException(400, f"Choose at most {doccat.ZIP_MOST} documents to download at once.")
    listed = (records.document_list(db, pid) or (None, {}))[1]
    if not asked or any(d not in listed for d in asked):   # (naming none: which ids are another profile's isn't told)
        raise HTTPException(404, doccat.NO_SUCH)
    marks = ",".join("?" * len(asked))
    rows = {r["id"]: r for r in db.execute(f"SELECT id, path, ext FROM documents WHERE profile_id=? AND id IN ({marks})", (pid, *asked))}
    found = {}
    for d in asked:   # every check before the first byte: once the zip starts, its status is said
        r = rows.get(d)
        path = prof.document_path(db, pid, r["path"]) if r else None
        if not path or not os.path.isfile(path):
            raise HTTPException(404, "Document not found.")
        found[d] = {"path": path, "ext": r["ext"]}
    names = doccat.zip_names(listed, asked, {d: x["ext"] for d, x in found.items()})
    files = doccat.zip_files(names, found)   # an HTML record with the pictures and styles it links (#1881)
    if len(files) > doccat.ZIP_FILES_MOST:
        raise HTTPException(400, f"These documents hold more than {doccat.ZIP_FILES_MOST} files with their pictures and "
                                 "styles. Choose fewer to download at once.")
    for d in asked:
        _opened(db, s, pid, d, found[d], request)
    return StreamingResponse(doccat.zip_stream(files), media_type="application/zip",
                             headers={"Content-Disposition": documents.disposition("Documents " + clock.today().isoformat() + ".zip"),
                                      "X-Content-Type-Options": "nosniff"})
