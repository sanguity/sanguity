"""A medication of their own, on the phone (phone mode only: main.py puts these before routes_meds.py's of the same paths). What
they do and say is phone_own.py's.

  POST   /api/profiles/{pid}/medications/own         a server's fields: 201 {"id", "page": the key its page goes by}
  PUT    /api/profiles/{pid}/medications/own/{eid}     the same with "was", its page's own["was"]: 200, the same; 409 when it was
                                                     changed since, but for the same fields sent again
  DELETE /api/profiles/{pid}/medications/own/{eid}     200 {}, its schedule gone with it; 409 where it can't be removed, in the words its page has

A refusal is {"detail", "field"}: the field it's about, or null. What's typed is cleaned as the phone's other forms are
(phone_type.own_medication), and a start before 1900 or more than a year ahead is refused. The body is typed loosely, so a
refusal never repeats what was sent.
"""
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse

from . import phone_own, records
from .main import _client_ip, get_db, need, user

router = APIRouter()


def _done(db, pid, do, status=200):
    try:
        r = JSONResponse(do(), status_code=status)
        records.stamp(r, db, pid)
        return r
    except phone_own.Refused as e:
        return JSONResponse({"detail": e.said, "field": e.field}, status_code=e.status)


@router.post("/api/profiles/{pid}/medications/own", status_code=201)
def add_own(pid: int, request: Request, body: Any = Body(None), s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return _done(db, pid, lambda: phone_own.add(db, pid, s, request, body), 201)


@router.put("/api/profiles/{pid}/medications/own/{eid}")
def change_own(pid: int, eid: int, request: Request, body: Any = Body(None), s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return _done(db, pid, lambda: phone_own.change(db, pid, s, _client_ip(request), eid, body))


@router.delete("/api/profiles/{pid}/medications/own/{eid}")
def remove_own(pid: int, eid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return _done(db, pid, lambda: phone_own.remove(db, pid, s, _client_ip(request), eid))
