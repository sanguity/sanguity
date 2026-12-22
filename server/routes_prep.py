"""Visit prep (#1668, visit-prep 3; visitprep.py): a profile's questions, notes and references for an appointment, or
for none ("general"), each shared with the profile or only its writer's. Every member reads every prep, and the items
shared with them and their own; another person's "Only me" item doesn't exist for them (404), an owner's role neither.
A viewer makes an appointment's prep and items only they see; owners and editors write shared items too and move a
prep; removing a prep is an editor's while its shared items are all theirs, else an owner's (design §5.4). Each write
replies with the profile's visit prep as the caller sees it (visitprep.view) and goes in the activity log as "prep"
(what was done to what kind of item, never its words).

  GET    /api/profiles/{pid}/prep                          -> {role, only_me, general, preps}
         ?results=0: "light", a result's reference unread, the records not read (counts only: Up next, a visit's drawer)
  GET    /api/profiles/{pid}/prep/{prep_id}/candidates     -> {since, journal, journal_more, results, followups}: what may be pulled in (visit-prep 6)
  POST   /api/profiles/{pid}/prep                          {appt_ident}: that upcoming appointment's prep, made once -> {id, made, ...}
  GET    /api/profiles/{pid}/prep/{prep_id}/match          -> {offers}: the visits it may have been (visit-prep 7)
  PUT    /api/profiles/{pid}/prep/{prep_id}                {appt_ident} | {done} | {visit: {id} | null} (editor)
  DELETE /api/profiles/{pid}/prep/{prep_id}                (editor; an owner's when it holds others' shared items)
  POST   /api/profiles/{pid}/prep/{prep_id}/carry          {items, to} -> {carried, ...}: not-asked items copied (visit-prep 7)
  POST   /api/profiles/{pid}/prep/{prep_id}/items          {kind, text, ref, private, state, answer, position} -> {id, ...}
  PUT    /api/profiles/{pid}/prep/{prep_id}/items/{iid}    {text, state, answer, private, position, was}
                                                           -> {id: the item's id now (a draft's line gets its own on its first change), ...}
  DELETE /api/profiles/{pid}/prep/{prep_id}/items/{iid}    -> {removed: as POST takes it, for an Undo, ...}
  POST   /api/profiles/{pid}/prep/{prep_id}/items/{iid}/followup  a follow-up's fields -> 201 {id, followup, records, ...}:
                                                           a follow-up made from an item, its id kept on it (editor, visit-prep 7)
{prep_id} is a prep's id or "general" (the item routes and candidates). A questions draft schema step 68 moved in
(visit-prep 5) reads as its lines, each an id below 0, its writer's alone; their first write to the general prep writes
it as items (visitprep.unfold)."""
import contextlib
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import activity, db as dbm, followups, records, settings, stale, summary, visitprep
from .main import _client_ip, get_db, need, user
from .routes_followups import FollowUp

router = APIRouter()
CEIL = 20_000   # a body's outer bound; the limits people meet are visitprep's, in plain words (Ruling 8)


class Appt(BaseModel):
    appt_ident: str = Field(..., max_length=CEIL)


class PrepChange(BaseModel):
    appt_ident: Optional[str] = Field(None, max_length=CEIL)
    done: Optional[bool] = None
    visit: Optional[dict] = None   # {id}: a visit GET …/match offers; null: none (visit-prep 7)


@contextlib.contextmanager
def _said():
    try:
        yield
    except visitprep.PrepError as e:
        raise HTTPException(400, str(e)) from None
    except visitprep.NotHere as e:
        raise HTTPException(404, str(e)) from None
    except visitprep.Taken as e:
        raise HTTPException(409, str(e)) from None
    except PermissionError as e:
        raise HTTPException(403, str(e)) from None


def _log(db, s, pid, request, change, kind, private=None):
    """The activity entry (what was done to what kind of item, never its words); one about a private item marked
    activity.PRIVATE, its writer's alone to read (#1668: it isn't there for anyone else, an owner neither)."""
    activity.log(db, "prep", s, pid, visitprep.log_detail(change, kind, private), _client_ip(request),
                 item=activity.PRIVATE if private else None)


def _view(db, s, pid, role, data=None, **more):
    return {**more, **visitprep.view(db, pid, s["id"], role, summary.today(db, s["id"]), data=data)}


@router.get("/api/profiles/{pid}/prep")
def read(pid: int, results: bool = True, s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "viewer")
    return visitprep.view(db, pid, s["id"], role, summary.today(db, s["id"]), results=results)


@router.get("/api/profiles/{pid}/prep/{prep_id}/candidates")
def candidates(pid: int, prep_id: str, s=Depends(user), db=Depends(get_db)):
    """(visit-prep 6) What may be pulled into this prep since the last visit (visitprep.candidates): a member's read,
    on demand only (the list opened), writing nothing."""
    need(db, s, pid, "viewer")
    with _said():
        return visitprep.candidates(db, pid, s["id"], visitprep.prep_id_of(db, pid, prep_id), summary.today(db, s["id"]))


@router.get("/api/profiles/{pid}/prep/{prep_id}/match")
def match(pid: int, prep_id: str, s=Depends(user), db=Depends(get_db)):
    """(visit-prep 7) The visits in the records a past appointment may have been (visitprep.offers): a member's read,
    on demand (the after view opened), from the kept records, writing nothing."""
    need(db, s, pid, "viewer")
    with _said():
        p = visitprep.prep_id_of(db, pid, prep_id, general=False)
        return {"offers": visitprep.offers(db, pid, p, summary.today(db, s["id"]), s["id"])}


@router.post("/api/profiles/{pid}/prep")
def make(pid: int, body: Appt, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "viewer")   # a viewer may make one: an appointment's container (overview §3)
    with _said(), dbm.transaction(db):
        prep_id, made = visitprep.make(db, pid, s, body.appt_ident, summary.today(db, s["id"]),
                                       refresh=role != "viewer")   # a viewer's ask changes nothing others see
        if made:
            _log(db, s, pid, request, "add", "prep")
    response.status_code = 201 if made else 200
    return _view(db, s, pid, role, id=prep_id, made=made)


@router.put("/api/profiles/{pid}/prep/{prep_id}")
def change_prep(pid: int, prep_id: str, body: PrepChange, request: Request, s=Depends(user), db=Depends(get_db)):
    """Moved to another upcoming appointment, marked done or not, or matched to a visit in the records (visit-prep 7):
    an editor's. Each logged only when it changed something (its own appointment again: nothing to log)."""
    role = need(db, s, pid, "editor")
    data = visitprep.kept_records(db, pid) if body.visit else None   # (read before the write: never put together in it)
    with _said(), dbm.transaction(db):
        p, today = visitprep.prep_id_of(db, pid, prep_id, general=False), summary.today(db, s["id"])
        if body.appt_ident is not None and visitprep.move(db, pid, s, p, body.appt_ident, today):
            _log(db, s, pid, request, "change", "prep")
        if "visit" in body.model_fields_set and visitprep.set_visit(db, pid, s, p, body.visit, data, today):
            _log(db, s, pid, request, "visit", "prep")
        if body.done is not None and visitprep.set_done(db, pid, s, p, body.done):
            _log(db, s, pid, request, "done" if body.done else "undone", "prep")
    return _view(db, s, pid, role)


@router.delete("/api/profiles/{pid}/prep/{prep_id}")
def remove(pid: int, prep_id: str, request: Request, s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "editor")
    with _said(), dbm.transaction(db):
        p = visitprep.prep_id_of(db, pid, prep_id, general=False)
        visitprep.remove_prep(db, pid, s["id"], role, p)
        _log(db, s, pid, request, "remove", "prep")
    return _view(db, s, pid, role)


class Carry(BaseModel):
    items: List[int] = Field(..., min_length=1, max_length=visitprep.ITEMS_MAX)
    to: str = Field(..., max_length=32)


@router.post("/api/profiles/{pid}/prep/{prep_id}/carry")
def carry(pid: int, prep_id: str, body: Carry, request: Request, s=Depends(user), db=Depends(get_db)):
    """(visit-prep 7) Not-asked items copied to another prep ("to": its id or "general"): each as its change is,
    one's own Only me ones, shared ones an owner's or editor's; another's private item isn't there (404)."""
    role = need(db, s, pid, "viewer")
    with _said(), dbm.transaction(db):
        p, to = visitprep.prep_id_of(db, pid, prep_id), visitprep.prep_id_of(db, pid, body.to)
        if to == p:
            raise visitprep.PrepError(visitprep.CARRY_SAME)
        if p is None or to is None:
            visitprep.unfold(db, pid, s)   # (visit-prep 5) a moved draft written as items first
        rows = []
        for iid in dict.fromkeys(body.items):
            got = visitprep.get_item(db, pid, s["id"], p, iid)
            if got is None:
                raise HTTPException(404, visitprep.NO_ITEM)
            if got[0]["private_to"] is None:
                need(db, s, pid, "editor")
            rows.append(got)
        done = visitprep.carry(db, pid, s, rows, to, summary.today(db, s["id"]))
        for kind, private in done:
            _log(db, s, pid, request, "carry", kind, private)
    return _view(db, s, pid, role, carried=len(done))


class NewItem(BaseModel):
    kind: str = Field(..., max_length=20)
    text: str = Field("", max_length=CEIL)
    ref: Optional[dict] = None
    private: Optional[bool] = None     # absent: the person's own default (visitprep.only_me, decision 11)
    state: str = Field("open", max_length=20)
    answer: str = Field("", max_length=CEIL)
    position: Optional[int] = Field(None, ge=0, le=10_000)   # an Undo's place in the person's list
    followup: Optional[int] = Field(None, ge=1, le=2 ** 63 - 1)       # an Undo's links (visit-prep 7)
    carried_from: Optional[int] = Field(None, ge=1, le=2 ** 63 - 1)


@router.post("/api/profiles/{pid}/prep/{prep_id}/items", status_code=201)
def add_item(pid: int, prep_id: str, body: NewItem, request: Request, s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "viewer")
    # (visit-prep 6 review) a result's reference checked against the kept records, read once before the write: never put
    # together inside it, the write lock held, once per result Add ticked sends
    data = visitprep.kept_records(db, pid) if body.kind == "result" else None
    with _said(), dbm.transaction(db):
        p = visitprep.prep_id_of(db, pid, prep_id)
        if p is None:
            visitprep.unfold(db, pid, s)   # (visit-prep 5) their moved draft written as items first: places count them
        private = visitprep.only_me(db, pid, s["id"], role) if body.private is None else body.private
        if not private:
            need(db, s, pid, "editor")   # a shared item is an owner's or editor's to write
        b = visitprep.check_item(db, pid, s["id"], body.model_dump(), data=data)
        iid = visitprep.add_item(db, pid, s, p, b, private, at=body.position,
                                 today=None if private else summary.today(db, s["id"]))   # (a private one refreshes nothing others see)
        _log(db, s, pid, request, "add", b["kind"], private)
    return _view(db, s, pid, role, data=data, id=iid)


class ItemChange(BaseModel):
    text: Optional[str] = Field(None, max_length=CEIL)
    state: Optional[str] = Field(None, max_length=20)
    answer: Optional[str] = Field(None, max_length=CEIL)
    private: Optional[bool] = None
    position: Optional[int] = Field(None, ge=0, le=10_000)
    was: Optional[str] = Field(None, max_length=64)   # its rev as the page read it: needed with text or answer (#1563)


def _writable(db, s, pid, prep_id, iid, was=None, checked=None):
    """(prep id, item id, row, body) of an item this person may see, else 404 (another's private item included: it
    isn't there for them); a shared one needs an owner or editor, checked by the route. A write to the general prep
    first writes the person's moved draft as items (visitprep.unfold): an id below 0 is one of its lines, theirs alone
    (anyone else's reads as not there), mapped to its item's id; with checked (a list: words sent), its was checked
    against the draft before anything is written, and the line's id put in checked: a line of theirs written out as
    items since (another of their pages) is 409, as changed since, so the page keeps the words typed."""
    p = visitprep.prep_id_of(db, pid, prep_id)
    if iid < 0:
        if p is not None:
            raise HTTPException(404, visitprep.NO_ITEM)
        if checked is not None:   # (#1563) its words as this page read them, checked before anything is written
            rev = visitprep.draft_rev(db, pid, s["id"], iid)
            if rev is None and visitprep.was_draft(db, pid, s["id"], iid):   # (their words sent after another of their
                raise HTTPException(409, stale.CHANGED)                      # pages wrote it out: kept, Load it again)
            if rev is None:
                raise HTTPException(404, visitprep.NO_ITEM)
            stale.held(was, rev)
            checked.append(iid)
        iid = visitprep.unfold(db, pid, s).get(iid)
        if iid is None:
            raise HTTPException(404, visitprep.NO_ITEM)
    elif p is None:
        visitprep.unfold(db, pid, s)
    got = visitprep.get_item(db, pid, s["id"], p, iid)
    if got is None:
        raise HTTPException(404, visitprep.NO_ITEM)
    return (p, iid, *got)


@router.put("/api/profiles/{pid}/prep/{prep_id}/items/{iid}")
def change_item(pid: int, prep_id: str, iid: int, body: ItemChange, request: Request, s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "viewer")
    with _said(), dbm.transaction(db):
        checked = [] if (body.text is not None or body.answer is not None) else None
        p, iid, row, b = _writable(db, s, pid, prep_id, iid, body.was, checked)
        mine = row["private_to"] is not None   # every private item one sees is one's own
        if not mine:
            need(db, s, pid, "editor")   # a shared item: an owner's or editor's
            if body.private is True and row["created_by"] != s["id"]:
                raise HTTPException(403, visitprep.WRITER_ONLY)
        elif body.private is False:
            need(db, s, pid, "editor")   # shared with everyone: an owner's or editor's
        if checked == []:   # (a draft's line: its was checked against the draft in _writable)
            stale.check(db, "visit_prep_items", pid, iid, body.was)
        fields = body.model_dump(exclude_none=True)
        fields.pop("was", None)
        what = visitprep.change_item(db, pid, s, p, iid, row, b, fields)
        if what:
            private = body.private if body.private is not None else mine
            _log(db, s, pid, request, what, b["kind"], private)
    return _view(db, s, pid, role, id=iid)


@router.delete("/api/profiles/{pid}/prep/{prep_id}/items/{iid}")
def remove_item(pid: int, prep_id: str, iid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "viewer")
    with _said(), dbm.transaction(db):
        p, iid, row, b = _writable(db, s, pid, prep_id, iid)
        if row["private_to"] is None:
            need(db, s, pid, "editor")
        removed = visitprep.remove_item(db, pid, s["id"], p, iid, row, b)
        _log(db, s, pid, request, "remove", b["kind"], removed["private"])
    return _view(db, s, pid, role, removed=removed)


@router.post("/api/profiles/{pid}/prep/{prep_id}/items/{iid}/followup", status_code=201)
def make_followup(pid: int, prep_id: str, iid: int, body: FollowUp, request: Request, s=Depends(user), db=Depends(get_db)):
    """(visit-prep 7) A follow-up made from an item (followups.add, an editor's), about the visit matched (else the
    appointment), its id kept on the item. The reply: the visit prep and the records whole, as a follow-up's is."""
    role = need(db, s, pid, "editor")
    with _said(), dbm.transaction(db):
        p, iid, row, b = _writable(db, s, pid, prep_id, iid)
        if b.get("kind") != "question" or (b.get("state") or "open") != "asked":
            raise visitprep.PrepError(visitprep.FU_ASKED)
        if b.get("followup") and followups.get(db, pid, b["followup"]):
            raise visitprep.Taken(visitprep.HAS_FOLLOWUP)
        f = {**body.model_dump(by_alias=True), "about": visitprep.followup_about(db, pid, p, s["id"]), "done": False}
        f.pop("was", None)
        try:
            f = followups.check(f, settings.local_now(db, s["id"]).date())
        except followups.FollowUpError as x:
            raise HTTPException(400, str(x)) from None
        fid = followups.add(db, pid, s, f)
        visitprep.set_followup(db, pid, s, iid, b, fid)
        activity.log(db, "followup", s, pid, followups.log_detail("add"), _client_ip(request))
        _log(db, s, pid, request, "followup", b["kind"], row["private_to"] is not None)
    reply, rev = records.page_reply(db, pid, _view(db, s, pid, role, id=iid, followup=fid))
    return Response(reply, status_code=201, media_type="application/json", headers={"X-Records-Rev": rev})
