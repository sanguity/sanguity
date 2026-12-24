"""The phone app's Medications, added to the app in phone mode only (main.py). What they say and do is phone_meds.py's.
Asked as the built-in person (phone.session), let through by route_policy.PHONE; each asks for their role on the profile.

  GET    /api/profiles/{pid}/phone/medications         {"day", "today": [{id, key, at, at_said, name, amount_said, state,
             logged_at, said, logged_id, what, seen}], "any_time": [{id, key, name, at_said, amount_said, logged: [{id, state,
             logged_at, said}], do_said, seen}], "week_said", "now": [{key, name, under, schedule_said, supply_said, low_said}],
             "ended": [{key, name, under}]}
  GET    /api/profiles/{pid}/phone/medications/{key}   its page: {..., "listings", "changes", "fills", "schedule", "supply",
             "log": {"week_said", "rows", "next", "dose"?}}; ?after=<next>: the next logged doses; 404 for none so named
  POST   /api/profiles/{pid}/phone/doses               {dose, state, at?, seen?}: 201 with "day", "today", "any_time" and
             "week_said" as they are now, "logged_id" and "logged_said"; 409 when nothing was logged, as it's a new day, the
             schedule changed, it's logged already or others came in between ("doses"), with those as they are now
  DELETE /api/profiles/{pid}/phone/doses/{did}         a logged one (logged_id) taken back: as the POST, without logged_id

dose: a row's id; state: "taken", "late" or "skipped"; at: "HH:MM" when the person gives a time, else it's worked out; seen:
the row's own, sent back. Sent twice with one X-Sanguity-Once, a dose is logged once (once.py). A body's fields are typed
loosely, so a refusal never repeats what was sent.
"""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import phone_meds
from .main import _client_ip, get_db, need, user

router = APIRouter()


@router.get("/api/profiles/{pid}/phone/medications")
def medications(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return phone_meds.listing(db, pid, s["id"])


@router.get("/api/profiles/{pid}/phone/medications/{key}")
def medication(pid: int, key: str, after: str = "", s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    out = phone_meds.one(db, pid, s["id"], key, after)
    if out is None:
        raise HTTPException(404, phone_meds.NO_MED)
    return out


class DoseIn(BaseModel):
    dose: Any = None
    state: Any = None
    at: Any = None
    seen: Any = None


def _refused(e):
    return JSONResponse({"detail": e.said, **e.more}, status_code=e.status)


@router.post("/api/profiles/{pid}/phone/doses", status_code=201)
def log_dose(pid: int, body: DoseIn, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        return phone_meds.log(db, pid, s, _client_ip(request), body.dose, body.state, body.at, body.seen)
    except phone_meds.Refused as e:
        return _refused(e)


@router.delete("/api/profiles/{pid}/phone/doses/{did}")
def undo_dose(pid: int, did: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        return phone_meds.undo(db, pid, s, _client_ip(request), did)
    except phone_meds.Refused as e:
        return _refused(e)
