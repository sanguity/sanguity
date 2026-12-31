"""Appeals of claims (#1673, appeals.py): add, change and remove a profile's appeals of its claims, and (claim appeals
3) disputes of its bills. Viewers read them (in the records, as "appeals", and here); owners and editors write. Each
change's reply carries the records whole (records.page_reply) and goes in the activity log as an edit on Costs
({"action": "cost", "of": "appeal", "change"}; a dispute of a bill: "of": "dispute"), never a provider, amount,
reference, date, note or bill id.

  GET    /api/profiles/{pid}/appeals          {"appeals": [...]}, as the records list them
  POST   /api/profiles/{pid}/appeals          {claim: its event id | of: "bill", bill: its id (appeals.bill_here), rule,
                                               level, status, care, days, ..., links} -> 201 {"id"}
  PUT    /api/profiles/{pid}/appeals/{aid}    the same but the claim or bill (kept), all of it, with "was": its rev as read (#1563)
  DELETE /api/profiles/{pid}/appeals/{aid}    -> {"removed": what it was but its claim (a dispute's bill kept), "links": its
                                               documents, for an Undo}
  PUT    /api/profiles/{pid}/appeals/{aid}/show  {show, show_others}: the caller's own choice for their own calendar feed (#1194), any member
"""
from typing import List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictBool, StrictInt

from . import activity, appeals, db as dbm, doccat, records, stale
from .main import _client_ip, get_db, need, user
from .routes_doccat import DocBack, relink, relink_plan
from .said import Coded

router = APIRouter()


class Days(BaseModel):
    file: Optional[StrictInt] = None
    decide: Optional[StrictInt] = None

    model_config = {"extra": "forbid"}


class Appeal(BaseModel):
    of: str = Field("claim", max_length=10)
    rule: Optional[str] = Field(None, max_length=20)   # (claim appeals 3) none sent: aca for a claim, none for a bill (appeals.check)
    level: Optional[str] = Field(None, max_length=30)
    status: str = Field("drafting", max_length=20)
    care: Optional[str] = Field(None, max_length=20)
    days: Optional[Days] = None
    outcome: Optional[str] = Field(None, max_length=20)
    denied: Optional[str] = Field(None, max_length=20)
    filed: Optional[str] = Field(None, max_length=20)
    decided: Optional[str] = Field(None, max_length=20)
    prev: Optional[StrictInt] = None
    amount: Union[float, str, None] = Field(None)
    ref: Optional[str] = Field(None, max_length=appeals.REF_MAX * 2)
    note: Optional[str] = Field(None, max_length=appeals.NOTE_MAX * 2)
    was: Optional[str] = None                  # a change: its version as the page read it (rev, stale.py, #1563)

    model_config = {"extra": "forbid"}


class NewAppeal(Appeal):
    claim: Optional[StrictInt] = None          # the claim's event id; kept as its key (appeals.claim_key)
    bill: Optional[StrictInt] = None           # (claim appeals 3) a dispute's bill: its id (appeals.bill_here)
    links: Optional[List[DocBack]] = Field(None, max_length=doccat.RELINK_MOST)   # (#1897) a Remove's Undo: its documents
    again: Optional[StrictInt] = None          # a Remove's Undo: the id it had, for the level after it (appeals.rejoin)
    show: Optional[StrictBool] = None   # (claim appeals 2) a Remove's Undo: the caller's own feed choice, put back


def _reply(db, pid, reply, status=200):
    body, rev = records.page_reply(db, pid, reply)
    return Response(body, status_code=status, media_type="application/json", headers={"X-Records-Rev": rev})


def _said(fn, *args):
    try:
        return fn(*args)
    except appeals.NotHere as x:
        raise HTTPException(404, str(x)) from None
    except appeals.AppealError as x:
        if x.field:
            raise Coded(400, str(x), "appeal_field", x.field) from None
        raise HTTPException(400, str(x)) from None


def _log(db, s, pid, change, request, of="appeal", **more):
    activity.log(db, "edit", s, pid, {"action": "cost", "of": of, "change": change, **more}, _client_ip(request))


_what = lambda b: "dispute" if (b or {}).get("of") == "bill" else "appeal"   # noqa: E731  (claim appeals 3) the log's kind


def _an_id(aid):
    return 0 < aid < 2 ** 63   # (a larger one would be SQLite's OverflowError: a 500)


@router.get("/api/profiles/{pid}/appeals")
def listing(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return {"appeals": records.appeal_list(db, pid)}


@router.post("/api/profiles/{pid}/appeals", status_code=201)
def add(pid: int, body: NewAppeal, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    if body.of == "bill":   # (claim appeals 3) a dispute of one of the profile's bills
        if body.claim is not None:
            raise HTTPException(400, appeals.BILL_NO_CLAIM)
        if body.bill is None:
            raise HTTPException(400, appeals.SAY_BILL)
        fields = body.model_dump(exclude={"claim", "links", "was", "show", "again"})
    else:
        if body.bill is not None:
            raise HTTPException(400, appeals.CLAIM_NO_BILL)
        if body.claim is None:
            raise HTTPException(400, appeals.SAY_CLAIM)
        fields = {**body.model_dump(exclude={"claim", "links", "was", "show", "again", "bill"}), "claim": _said(appeals.claim_key, db, pid, body.claim)}
    b = _said(appeals.check, fields)
    with dbm.transaction(db):
        if body.of == "bill":
            _said(appeals.bill_here, db, pid, body.bill)
        plan = relink_plan(db, pid, body.links)   # (#1897) a Remove's Undo: read before the add writes
        _said(appeals.check_prev, db, pid, b, None)
        if body.show:   # (#1194) only the caller's own choice comes back with it, never another's
            b = appeals.with_choice(db, pid, s, b, True)
        aid = _said(appeals.add, db, pid, s, b)
        if body.again is not None:
            appeals.rejoin(db, pid, body.again, aid, b)
        relink(db, s, pid, {"type": "appeal", "id": aid}, plan, request)
        _log(db, s, pid, "add", request, _what(b))
    return _reply(db, pid, {"id": aid}, 201)


@router.put("/api/profiles/{pid}/appeals/{aid}")
def change(pid: int, aid: int, body: Appeal, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        was = appeals.get(db, pid, aid) if _an_id(aid) else None
        if was is None:
            raise HTTPException(404, appeals.NO_APPEAL)
        b = _said(appeals.check, {**body.model_dump(exclude={"was"}), "of": was.get("of") or "claim", "claim": was.get("claim"),
                                  **({"bill": was.get("bill")} if was.get("of") == "bill" else {})})   # its claim or bill stays
        stale.check(db, "claim_appeals", pid, aid, body.was)   # (#1563) a page read before someone's save: refused
        _said(appeals.check_prev, db, pid, b, aid)
        appeals.change(db, pid, s, aid, b)
        _log(db, s, pid, "change", request, _what(was))
    return _reply(db, pid, {"id": aid})


@router.delete("/api/profiles/{pid}/appeals/{aid}")
def remove(pid: int, aid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        if not _an_id(aid) or appeals.get(db, pid, aid) is None:
            raise HTTPException(404, appeals.NO_APPEAL)
        links = doccat.links_to(db, pid, {"type": "appeal", "id": aid})   # (#1897, before remove drops them) for its Undo
        was = appeals.remove(db, pid, aid)
        _log(db, s, pid, "remove", request, _what(was))
    mine = any(p.get("id") == s["id"] for p in was.get("show_for") or [])   # (#1194) its Undo puts back the remover's own choice alone
    return _reply(db, pid, {"removed": {**{k: v for k, v in was.items() if k not in ("claim", "show_for")}, **({"show": True} if mine else {})},
                            "links": links})


class Show(BaseModel):
    show: StrictBool                               # the caller's own feed (#1194)
    show_others: Optional[StrictBool] = None       # an owner's False: no longer in anyone else's feed either

    model_config = {"extra": "forbid"}


@router.put("/api/profiles/{pid}/appeals/{aid}/show")
def show(pid: int, aid: int, body: Show, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")   # each person's own choice for their own feed: any member (#1194)
    with dbm.transaction(db):
        if not _an_id(aid):
            raise HTTPException(404, appeals.NO_APPEAL)
        kind = _what(appeals.get(db, pid, aid))   # (claim appeals 3) a dispute's choice logged as one
        got = _said(appeals.set_show, db, pid, s, aid, body.show, body.show_others)
        if got:   # (only when it changed anything; never what the appeal says; "others" when an owner ended someone else's choice)
            _log(db, s, pid, "show", request, kind, **({"others": True} if got == "others" else {}))
    return _reply(db, pid, {"id": aid})
