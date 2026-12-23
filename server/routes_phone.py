"""The phone app's own routes, added to the app in phone mode only (main.py): its backup file and that file's password.
What they do is phone_backup.py's. Asked as the built-in person (phone.session), let through by route_policy.PHONE.

  GET    /api/phone/backup            {"password", "saved", "ask"}: whether one is set, the day of the last saved backup or
                                      null, whether to ask for one
  GET    /api/phone/backup/password   {"password"}; 404 without one, 409 if it can't be read
  POST   /api/phone/backup/password   {password}: set or changed; the first route's answer, 400 for one that won't do
  DELETE /api/phone/backup/password   turned off, also one that can't be read; the first route's answer
  POST   /api/phone/backup            {"name"}: the file, in "backup" of the temporary folder; 409 while one is made or with
                                      a password that can't be read, 507 with too little room, 500 if it didn't come out right
  POST   /api/phone/backup/done       {name, saved}: the file is deleted; the first route's answer

The password is in that one answer and nowhere else. A body's fields are typed loosely, so a refusal never repeats
what was typed.
"""
import contextlib
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel

from . import phone_backup
from .main import get_db, user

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
