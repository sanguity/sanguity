"""A medication of their own, on the phone (phone mode only: main.py puts these before routes_meds.py's of the same paths).

  POST /api/profiles/{pid}/medications/own         as a server's, which does it (routes_meds.py): the same fields and refusals
  PUT  /api/profiles/{pid}/medications/own/{eid}     but for the answer: {"id"} alone, as the app asks again for what it shows

What's typed is cleaned as the phone's other forms are (phone_type.own_medication), and a start before 1900 or more than a year
ahead is refused. The body is typed loosely, so a refusal never repeats what was sent. Taking one away is the server's own route.
"""
import json
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from . import phone_type, routes_meds
from .main import get_db, need, user

router = APIRouter()


def _read(db, s, body):
    try:
        return routes_meds.MedFields.model_validate(phone_type.own_medication(db, s["id"], body))
    except ValidationError:
        raise phone_type.Refused(400, phone_type.UNREAD) from None


def _id(r):
    return JSONResponse({"id": json.loads(r.body)["id"]}, status_code=r.status_code, headers={"X-Records-Rev": r.headers["X-Records-Rev"]})


@router.post("/api/profiles/{pid}/medications/own", status_code=201)
def add_own(pid: int, request: Request, body: Any = Body(None), s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        return _id(routes_meds.add_own(pid, _read(db, s, body), request, s, db))
    except phone_type.Refused as e:
        return JSONResponse({"detail": e.detail}, status_code=e.status)


@router.put("/api/profiles/{pid}/medications/own/{eid}")
def change_own(pid: int, eid: int, request: Request, body: Any = Body(None), s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        return _id(routes_meds.change_own(pid, eid, _read(db, s, body), request, s, db))
    except phone_type.Refused as e:
        return JSONResponse({"detail": e.detail}, status_code=e.status)
