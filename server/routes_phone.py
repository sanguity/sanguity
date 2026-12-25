"""The phone app's own routes, added to the app in phone mode only (main.py): its backup file and that file's password
(phone_backup.py), and what its screens show (phone_timeline.py). Asked as the built-in person (phone.session), let through by route_policy.PHONE.

  GET    /api/phone/backup            {"password", "saved", "ask", "lacks_said"}: whether one is set, the day of the last saved
                                      backup or null, whether to ask for one, what that last one lacks in words or null
  GET    /api/phone/backup/password   {"password"}; 404 without one, 409 if it can't be read
  POST   /api/phone/backup/password   {password}: set or changed; the first route's answer, 400 for one that won't do
  DELETE /api/phone/backup/password   turned off, also one that can't be read; the first route's answer
  POST   /api/phone/backup            {"name"}: the file, in "backup" of the temporary folder, and "said" where files are missing
                                      or damaged here, so it lacks them: to show before it's saved; 409 while one is made or with
                                      a password that can't be read, 507 with too little room, 500 if it didn't come out right
  POST   /api/phone/backup/done       {name, saved}: the file is deleted; the first route's answer
  GET    /api/profiles/{pid}/phone/timeline?kind=&q=&after=   a page of the records, newest first, their months and counts;
                                      400 for a kind or an after there isn't
  GET    /api/profiles/{pid}/phone/records/{event}            one of them in words; 404 for one that isn't listed

The password is in that one answer and nowhere else. A body's fields are typed loosely, so a refusal never repeats
what was typed.
"""
import contextlib
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Response
from pydantic import BaseModel

from . import phone_backup, phone_timeline, records
from .main import get_db, need, user

router = APIRouter()


@contextlib.contextmanager
def _answered():
    try:
        yield
    except phone_backup.Refused as e:
        raise HTTPException(e.status, e.said) from None


@router.get("/api/phone/backup")
def backup_status(s=Depends(user), db=Depends(get_db)):
    return phone_backup.status(db)


@router.get("/api/phone/backup/password")
def password(s=Depends(user), db=Depends(get_db)):
    with _answered():
        return phone_backup.password(db)


@router.post("/api/phone/backup/password")
def set_password(body: Any = Body(None), s=Depends(user), db=Depends(get_db)):   # no model: its refusal of a body repeats it
    with _answered():
        return phone_backup.set_password(db, body.get("password") if isinstance(body, dict) else None)


@router.delete("/api/phone/backup/password")
def drop_password(s=Depends(user), db=Depends(get_db)):
    return phone_backup.drop_password(db)


@router.post("/api/phone/backup")
def make_backup(s=Depends(user), db=Depends(get_db)):
    with _answered():
        return phone_backup.make(db)


class DoneIn(BaseModel):
    name: Any = None
    saved: Any = None


@router.post("/api/phone/backup/done")
def backup_done(body: DoneIn, s=Depends(user), db=Depends(get_db)):
    return phone_backup.done(db, body.name, body.saved)


def _json(obj):
    return Response(records._dumps(obj), media_type="application/json")


@router.get("/api/profiles/{pid}/phone/timeline")
def timeline(pid: int, kind: str = "", q: str = "", after: str = "", s=Depends(user), db=Depends(get_db)):
    """What's searched for is logged nowhere."""
    need(db, s, pid, "viewer")
    try:
        return _json(phone_timeline.timeline(db, pid, s["id"], kind, q, after))
    except phone_timeline.BadCursor as e:
        raise HTTPException(400, str(e)) from None
    except KeyError:
        raise HTTPException(400, "There's no such kind of record here.") from None


@router.get("/api/profiles/{pid}/phone/records/{event}")
def record(pid: int, event: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    got = phone_timeline.record(db, pid, s["id"], event)
    if got is None:
        raise HTTPException(404, "That record isn't here any more.")
    return _json(got)
