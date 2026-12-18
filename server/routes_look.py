"""Waiting for you (needs-a-look 1, look.py): what on a profile Sanguity can't settle on its own, imports left at
their preview, portals that need you, possibly the same result, payment or visit, and dates that can't be right; and how many.
Owners and editors only, as jobs are (a viewer 403, anyone else 404). Each item is settled with the routes that already
exist (POST …/same, PUT …/costs/mark, POST …/jobs/{id}/discard), or here, a date that can't be right answered "The date
is right" (needs-a-look 2, #1671: look.say, kept in lookmarks.py), or two visits said not to be the same (needs-a-look
3), and taken back (Ask again, or the toast's Undo).
Each answer goes in the profile's activity log as an edit, its detail sealed; the CSRF check in main.guard covers both
writes like every other change. Neither reply carries the records: an answer changes nothing in them, and the page
reads GET …/look again.

  GET    /api/profiles/{pid}/look              -> {"rev", "imports", "portals", "same", "dates", "counts": {each, "total"},
                                                   "said": {"items": Your answers, "n"}}
  GET    /api/profiles/{pid}/look/count        -> {"total", "by": {"imports", "portals", "same", "dates"}}   (Add's count)
  POST   /api/profiles/{pid}/look/marks        {"ref": a listed item's, "kind": "date_ok" | "not_same_visit"}
                                                -> 201 {"id", "n": rows}
  DELETE /api/profiles/{pid}/look/marks/{mid}  the whole answer row mid is in   -> {"ok", "n": rows removed}
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import activity, db as dbm, look, lookmarks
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
        activity.log(db, "edit", s, pid, {"action": body.kind, "title": title, **({"n": n} if n > 1 else {})}, _client_ip(request))
    return {"id": mid, "n": n}


@router.delete("/api/profiles/{pid}/look/marks/{mid}")
def unmark(pid: int, mid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        gone = lookmarks.remove(db, pid, mid)
        if gone is None:
            raise HTTPException(404, "No such answer.")
        activity.log(db, "edit", s, pid, {"action": gone["kind"], "title": gone["title"], "undone": True,
                                          **({"n": gone["n"]} if gone["n"] > 1 else {})}, _client_ip(request))
    return {"ok": True, "n": gone["n"]}
