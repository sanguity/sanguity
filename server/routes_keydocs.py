"""Key documents (#1135, keydocs.py): a document marked as an advance directive, a power of attorney, a POLST and the
like, in its drawer. Owners and editors only; everyone the profile is shared with sees the marks in the records
("keyDoc" on the event). Since DOC-2 (documents 3, #1401) a mark is the document's catalogue row of Kind "key"
(doccat.py), its legal kind the row's keyKind: marking files the document and keeps the rest of its row; unmarking
takes the Kind and legal kind off it. Each change is logged as a documents change ({"change": "details", "count": 1},
never the document or where it's kept), and its reply carries the records as the page loads them (records.page_reply,
#271), as an edit's does.

  PUT    /api/profiles/{pid}/keydocs             {"event": id, "kind", "kept"}: mark it, or change its mark
  DELETE /api/profiles/{pid}/keydocs/{event}     unmark it
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import activity, db as dbm, doccat, edits, keydocs, records
from .main import _client_ip, get_db, need, user
from .routes_edits import with_records

router = APIRouter()


class Mark(BaseModel):
    event: int
    kind: Literal["advance_directive", "poa", "polst", "dnr", "organ", "other"]
    kept: Optional[str] = Field("", max_length=keydocs.KEPT_MOST * 2)


def _key(db, pid, eid):
    """The event's key, as its edits find it (from the event as imported); 404 if it isn't this profile's."""
    try:
        e = edits._event(db, pid, eid)
    except edits.EditError:
        raise HTTPException(404, "There's no such document in this profile's records.") from None
    return e, edits.key_of(e)


def _save(db, s, pid, request, key, change):
    """The row of the record key changed (change(body) gives the change, doccat.clean's), in one transaction, logged."""
    with dbm.transaction(db):
        have = doccat.row(db, pid, key)
        was = have["body"] if have else {}
        try:
            body = doccat.clean(change(was), {t["id"] for t in doccat.tags(db, pid)}, was)
        except doccat.CatalogError as x:
            raise HTTPException(400, str(x)) from None
        doccat.put(db, pid, key, body, s["id"])
        activity.log(db, "documents", s, pid, {"change": "details", "count": 1}, _client_ip(request))


@router.put("/api/profiles/{pid}/keydocs")
def mark(pid: int, body: Mark, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    e, key = _key(db, pid, body.event)
    # (#1190) of the kind it's shown as: one moved to Documents by a correction is offered the mark (drawer.js)
    shown = next((x for x in (records.assemble(db, pid) or {}).get("events") or [] if x.get("id") == body.event), e)
    if shown.get("k") not in keydocs.DOC_KINDS:
        raise HTTPException(400, "Only a document, a letter or a report can be a key document.")
    _save(db, s, pid, request, key, lambda was: {"kind": "key", "keyKind": body.kind, "kept": body.kept or "", "filed": True})
    return with_records(db, pid, {"event": body.event})


@router.delete("/api/profiles/{pid}/keydocs/{event}")
def unmark(pid: int, event: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    _, key = _key(db, pid, event)

    def gone(was):
        if was.get("kind") != "key":
            raise HTTPException(404, "That document isn't marked as a key document.")
        return {"kind": None, "keyKind": None}
    _save(db, s, pid, request, key, gone)
    return with_records(db, pid, {"event": event})
