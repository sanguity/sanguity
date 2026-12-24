"""The phone app's Add, in phone mode only (main.py): what it does is phone_add.py's. The import then goes on through the
routes every import has (routes_jobs.py, routes_imports.py). Let through by route_policy.PHONE.

  POST /api/profiles/{pid}/phone/add   {"names": ["MyChart.zip", …]}: the files the app left in its temporary folder, in that
                                       order, as one import: 202 {"id": its job}. In words otherwise, with nothing left of it
  POST /api/phone/reading/stop         {"stopped"}: whether an import was being read or waited its turn; it no longer does.
                                       A document's page being drawn goes on
"""
import json

from fastapi import APIRouter, Depends, HTTPException, Request

from . import phone_add, sandbox
from .main import get_db, need, user

router = APIRouter()


def _taken():
    """The files the app left, taken before anything of the request is looked at: whatever then fails, the profile's number,
    the person or the database, they go with the request."""
    try:
        with phone_add.taken() as folder:
            yield folder
    except phone_add.Refused as e:
        raise HTTPException(e.status, str(e)) from None


async def _sent(request: Request):   # not a model: a body that isn't one would be refused before the files are cleared
    return await request.body()


def _names(sent):
    try:
        body = json.loads(sent)
    except (ValueError, RecursionError):
        return None
    return body.get("names") if isinstance(body, dict) else None


@router.post("/api/profiles/{pid}/phone/add", status_code=202)
def add(pid: int, folder=Depends(_taken), sent: bytes = Depends(_sent), s=Depends(user), db=Depends(get_db)):   # folder first
    need(db, s, pid, "editor")
    return {"id": phone_add.add(db, pid, s, _names(sent), folder)}


@router.post("/api/phone/reading/stop")
def stop_reading(s=Depends(user)):
    return {"stopped": sandbox.stop()}
