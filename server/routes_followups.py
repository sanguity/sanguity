"""Follow-ups from a visit (#1138; followups.py): add, change (its words, date, record, done or not) and remove a
profile's follow-ups. Viewers read them in the records ("followups"); owners and editors write. Each change's reply
carries the records whole (records.page_reply), as an own medication's does, and goes in the profile's activity log
as "followup" (what was done, never what it says).

  POST   /api/profiles/{pid}/followups          {text, due | in_n + in_unit (+ from), about, show, done, links} -> {"id"}
  PUT    /api/profiles/{pid}/followups/{fid}    the same, all of it, with "was": its rev as the page read it (#1563; none: refused)
  PATCH  /api/profiles/{pid}/followups/{fid}    {done}: marked done or not, nothing else sent (#1563)
  DELETE /api/profiles/{pid}/followups/{fid}    -> {"removed": what it was, for an Undo to add again, "links": the
                                                documents linked to it, [{"doc"}], for the Undo's POST to link again (#1897)
"""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import activity, db as dbm, doccat, followups, records, settings, stale
from .main import _client_ip, get_db, need, user
from .routes_doccat import DocBack, relink, relink_plan

router = APIRouter()


class FollowUp(BaseModel):
    text: str
    due: Optional[str] = None                  # YYYY-MM-DD
    in_n: Optional[int] = None                 # or a number of days, weeks or months from the visit
    in_unit: Optional[Literal["days", "weeks", "months"]] = None
    from_: Optional[str] = Field(None, alias="from")   # the day that counts from (the visit's); else its record's, else today
    said: Optional[str] = None                 # "in 3 months" with from: its wording kept with due (an Undo)
    about: Optional[dict] = None               # {id, title, t}: the record it's about
    show: Optional[bool] = None                # its words in the saver's own calendar feed; absent: as it was (#1194)
    show_others: Optional[bool] = None         # an owner's False: no longer in anyone else's feed either
    done: bool = False
    was: Optional[str] = None                  # a change: its version as the page read it (rev, stale.py, #1563)


class NewFollowUp(FollowUp):
    links: Optional[List[DocBack]] = Field(None, max_length=doccat.RELINK_MOST)   # (#1897) a Remove's Undo: its documents


class Done(BaseModel):
    done: bool


def _reply(db, pid, reply, status=200):
    body, rev = records.page_reply(db, pid, reply)
    return Response(body, status_code=status, media_type="application/json", headers={"X-Records-Rev": rev})


def _checked(db, s, fields, was=None):
    fields.pop("links", None)
    try:
        return followups.check(fields, settings.local_now(db, s["id"]).date(), was)
    except followups.FollowUpError as x:
        raise HTTPException(400, str(x))


def _was(db, pid, fid):
    was = followups.get(db, pid, fid)
    if was is None:
        raise HTTPException(404, "No such follow-up.")
    return was


def _change(db, s, pid, fid, f, was, request):
    followups.change(db, pid, s, fid, f)
    what = "done" if f["done"] and not was.get("done") else "undone" if was.get("done") and not f["done"] else "change"
    activity.log(db, "followup", s, pid, followups.log_detail(what), _client_ip(request))


@router.post("/api/profiles/{pid}/followups", status_code=201)
def add(pid: int, body: NewFollowUp, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    f = _checked(db, s, body.model_dump(by_alias=True))
    with dbm.transaction(db):
        plan = relink_plan(db, pid, body.links)   # (#1897) a Remove's Undo: read before the add writes
        fid = followups.add(db, pid, s, f)
        relink(db, s, pid, {"type": "followup", "id": fid}, plan, request)
        activity.log(db, "followup", s, pid, followups.log_detail("add"), _client_ip(request))
    return _reply(db, pid, {"id": fid}, 201)


@router.put("/api/profiles/{pid}/followups/{fid}")
def change(pid: int, fid: int, body: FollowUp, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        was = _was(db, pid, fid)
        stale.check(db, "followups", pid, fid, body.was)   # (#1563) a page read before someone's save: refused
        _change(db, s, pid, fid, _checked(db, s, body.model_dump(by_alias=True), was), was, request)
    return _reply(db, pid, {"id": fid})


@router.patch("/api/profiles/{pid}/followups/{fid}")
def mark(pid: int, fid: int, body: Done, request: Request, s=Depends(user), db=Depends(get_db)):
    """Mark done or not: done alone, so a page read before someone's change ticks it without putting back its words
    and date as that page had them (#1563)"""
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        was = _was(db, pid, fid)
        _change(db, s, pid, fid, _checked(db, s, {**was, "done": body.done}, was), was, request)
    return _reply(db, pid, {"id": fid})


@router.delete("/api/profiles/{pid}/followups/{fid}")
def remove(pid: int, fid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    """The reply's "removed" is what it was, in the fields POST takes, for an Undo to add it again; "links" the
    documents linked to it, for that POST to link again (#1897)."""
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        links = doccat.links_to(db, pid, {"type": "followup", "id": fid})   # (before remove drops them)
        was = followups.remove(db, pid, fid)
        if was is None:
            raise HTTPException(404, "No such follow-up.")
        activity.log(db, "followup", s, pid, followups.log_detail("delete"), _client_ip(request))
    return _reply(db, pid, {"removed": was, "links": links})
