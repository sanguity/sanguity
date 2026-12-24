"""Waiting for you (needs-a-look 1, look.py): what on a profile Sanguity can't settle on its own, imports left at
their preview, portals that need you, possibly the same result, payment or visit, and dates that can't be right; and how many.
Owners and editors only, as jobs are (a viewer 403, anyone else 404). Each item is settled with the routes that already
exist (POST …/same, PUT …/costs/mark, POST …/jobs/{id}/discard), or here, a date that can't be right answered "The date
is right" (needs-a-look 2, #1671: look.say, kept in lookmarks.py), or two visits said not to be the same (needs-a-look
3), or a payment said not to have paid part of a claim, and taken back (Ask again, or the toast's Undo). Results in a unit Sanguity can't convert (needs-a-look 4, #1648:
look.choose_unit) are kept apart or said to be the chart's unit written another way (kept in unitchoices.py), or charted
as another test (a lab name match, undone with POST …/labmaps/undo/{change}).
Each answer goes in the profile's activity log as an edit, its detail sealed; the CSRF check in main.guard covers every
write like every other change. No reply carries the records: the page reads GET …/look again (a unit choice moves the
records' revision, so the records page reads them again too).

  GET    /api/profiles/{pid}/look              -> {"rev", "imports", "portals", "units", "same", "parts", "dates", "counts": {each,
                                                   "total"}, "said": {"items": Your answers, "n"}}
  GET    /api/profiles/{pid}/look/count        -> {"total", "by": {"imports", "portals", "units", "same", "dates"}}   (Add's count)
  POST   /api/profiles/{pid}/look/marks        {"ref": a listed item's, "kind": "date_ok" | "not_same_visit" (a visit pair's, or a
                                                "part" item's: the payment didn't pay the claim)}
                                                -> 201 {"id", "n": rows}
  DELETE /api/profiles/{pid}/look/marks/{mid}  the whole answer row mid is in   -> {"ok", "n": rows removed}
  POST   /api/profiles/{pid}/look/units        {"ref": a listed unit item's, "choice": "apart" | "alias" | "other",
                                                "target"?: one of its targets, for "other"}
                                                -> 201 {"id", "choice"}, or {"change", "results", "choice"} for "other"
  POST   /api/profiles/{pid}/look/dates        {"ref": a listed lab date item's, "day": "YYYY-MM-DD", "days"?, "mins"?}
                                                -> 201 {"id", "ids", "n"}   (needs-a-look 8: batch result_day edit; "id" null
                                                where every result is back on its own day, no edit left)
  DELETE /api/profiles/{pid}/look/units/{cid}  a unit choice taken back (Ask again, the toast's Undo)   -> {"ok"}
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import activity, db as dbm, edits, labmap, look, lookmarks, records, unitchoices
from .main import _client_ip, get_db, need, user

router = APIRouter()


@router.get("/api/profiles/{pid}/look")
def listing(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return look.listing(db, pid, s["id"])


@router.get("/api/profiles/{pid}/look/count")
def count(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return look.count(db, pid, s["id"])


class Mark(BaseModel):
    ref: str = Field(min_length=1, max_length=64)        # a listed item's ref (GET …/look)
    kind: Literal["date_ok", "not_same_visit"]           # not_same_visit: a listed visit pair's (needs-a-look 3)


@router.post("/api/profiles/{pid}/look/marks", status_code=201)
def mark(pid: int, body: Mark, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        try:
            mid, n, title = look.say(db, pid, s, body.kind, body.ref)
        except look.Gone:
            raise HTTPException(409, look.GONE) from None
        except look.TooMany:
            raise HTTPException(400, look.TOO_MANY) from None
        paid = lookmarks.about_payment(db, mid)
        if paid:   # (in the transaction) Costs' matching heeds it
            records._bump(db, pid)
        activity.log(db, "edit", s, pid, {"action": body.kind, "title": title, **({"of": "payment"} if paid else {}), **({"n": n} if n > 1 else {})}, _client_ip(request))
    return {"id": mid, "n": n}


@router.delete("/api/profiles/{pid}/look/marks/{mid}")
def unmark(pid: int, mid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        gone = lookmarks.remove(db, pid, mid)
        if gone is None:
            raise HTTPException(404, "No such answer.")
        if gone.get("of"):   # of a payment, as above
            records._bump(db, pid)
        activity.log(db, "edit", s, pid, {"action": gone["kind"], "title": gone["title"], **({"of": gone["of"]} if gone.get("of") else {}), "undone": True,
                                          **({"n": gone["n"]} if gone["n"] > 1 else {})}, _client_ip(request))
    return {"ok": True, "n": gone["n"]}


class UnitChoice(BaseModel):
    ref: str = Field(min_length=1, max_length=64)                     # a listed unit item's ref (GET …/look "units")
    choice: Literal["apart", "alias", "other"]
    target: Optional[str] = Field(None, max_length=labmap.NAME_MAX)   # "other": one of the item's targets


@router.post("/api/profiles/{pid}/look/units", status_code=201)
def choose_unit(pid: int, body: UnitChoice, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        try:
            out, x = look.choose_unit(db, pid, s, body.ref, body.choice, body.target)
        except look.Gone:
            raise HTTPException(409, look.GONE) from None
        except look.NotOffered as e:
            raise HTTPException(400, str(e)) from None
        to = body.target if body.choice == "other" else x["to_unit"] if body.choice == "alias" else None
        activity.log(db, "edit", s, pid, {"action": "unit", "choice": body.choice, "title": x["test"], "unit": x["unit"],
                                          **({"to": to} if to else {})}, _client_ip(request))
    return {**out, "choice": body.choice}


class FixDate(BaseModel):
    ref: str = Field(min_length=1, max_length=64)        # a listed lab date item's ref (GET …/look "dates")
    day: str = Field(min_length=1, max_length=16)        # the day the results are to show on
    days: Optional[int] = None                           # how far that is from the item's "at" (look.fix_date)
    mins: Optional[int] = None


@router.post("/api/profiles/{pid}/look/dates", status_code=201)
def fix_date(pid: int, body: FixDate, request: Request, s=Depends(user), db=Depends(get_db)):
    """Fix the day of every result in a Waiting for you lab date item as one batch (needs-a-look 8, #1671)."""
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        try:
            eid, ids, n, day = look.fix_date(db, pid, s, body.ref, body.day, body.days, body.mins)
        except edits.EditError as e:
            raise HTTPException(400, str(e)) from None
        except look.Gone:
            raise HTTPException(409, look.GONE) from None
        except look.TooMany:
            raise HTTPException(400, look.TOO_MANY) from None
        activity.log(db, "edit", s, pid, {"action": "result_day", "day": day, "n": n}, _client_ip(request))
    return {"id": eid, "ids": ids, "n": n}


@router.delete("/api/profiles/{pid}/look/units/{cid}")
def unchoose_unit(pid: int, cid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        gone = unitchoices.remove(db, pid, cid)
        if gone is None:
            raise HTTPException(404, "No such choice.")
        records._bump(db, pid)   # (#1909, in the transaction) named for its unit again, and asked about
        activity.log(db, "edit", s, pid, {"action": "unit", "choice": gone["choice"], "title": gone["test"], "unit": gone["unit"],
                                          "undone": True}, _client_ip(request))
    return {"ok": True}
