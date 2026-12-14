"""The documents' catalogue (documents 3, #1401; doccat.py). The route:

  PUT    /api/profiles/{pid}/documents/{doc}/details    editors and up: a document's Details, any of {title, date, kind,
                                                        keyKind, from, tags, note, kept, filed}. Title and Date are
                                                        corrections of the document's first record (edits.py, logged as
                                                        an edit is); the rest its catalogue row, changed only in the keys
                                                        sent (a key sent as null or "" removes it) and filed; refused in
                                                        words (400; 404 for a document not the profile's), logged as a
                                                        count ({"change": "details", "count": 1}); the reply carries the
                                                        records as the page loads them (#271)

A document's first record is the lowest id of the profile's records linking to its file (doccat.first_event): one
catalogue a document, however many records link to it.
"""
import re
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, constr

from . import activity, db as dbm, doccat, edits
from .main import _client_ip, get_db, need, user
from .routes_edits import with_records

router = APIRouter()
_CLOCK = re.compile(r"T\d{2}:\d{2}(:\d{2})?")


class Details(BaseModel):
    """What a Details save sends: only what it changes (a field left out is kept, lead ruling F9). Each text at most
    twice its cap here, so doccat.clean says the cap in words rather than a 422."""
    kind: Optional[str] = Field(None, max_length=40)
    keyKind: Optional[str] = Field(None, max_length=40)
    from_: Optional[str] = Field(None, alias="from", max_length=doccat.FROM_MOST * 2)
    tags: Optional[List[int]] = Field(None, max_length=100)
    note: Optional[str] = Field(None, max_length=doccat.NOTE_MOST * 2)
    kept: Optional[str] = Field(None, max_length=doccat.KEPT_MOST * 2)
    filed: Optional[Literal[True]] = None
    title: Optional[constr(max_length=300)] = None
    date: Optional[constr(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None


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
    title, date = sent.pop("title", None), sent.pop("date", None)
    if not sent and title is None and date is None:
        raise HTTPException(400, "There's nothing to change.")
    try:
        with dbm.transaction(db):
            e = doccat.first_event(db, pid, doc)
            ip = _client_ip(request)
            if title is not None:
                edits.add(db, pid, s["id"], "rename", e["id"], title=title)
                activity.log(db, "edit", s, pid, {"action": "rename", "title": e.get("title"), "to": title.strip()}, ip)
            if date is not None:
                edits.add(db, pid, s["id"], "date", e["id"], t=date + _clock(db, pid, e))
                activity.log(db, "edit", s, pid, {"action": "date", "title": e.get("title")}, ip)
            doccat.change(db, pid, edits.key_of(e), lambda was: {**sent, "filed": True}, s["id"])
            activity.log(db, "documents", s, pid, {"change": "details", "count": 1}, ip)
    except doccat.CatalogError as x:
        raise HTTPException(404 if str(x) == doccat.NO_SUCH else 400, str(x)) from None
    except edits.EditError as x:
        raise HTTPException(400, str(x)) from None
    return with_records(db, pid, {"doc": doc})
