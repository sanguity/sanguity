"""The phone app's own routes, added to the app in phone mode only (main.py): its recovery phrase and its backup file.
What they do is phone_backup.py's. Asked as the built-in person (phone.session), let through by route_policy.PHONE.

  GET  /api/phone/backup                  {"phrase", "saved", "ask"}: a phrase is kept, the day of the last saved backup
                                          or null, whether to ask for one
  POST /api/phone/backup/phrase           {"words": [10], "positions": [2]}: a new phrase, not kept yet; 409 once one is
  POST /api/phone/backup/phrase/confirm   {w1, w2}: the words at those positions; {"ok": true} and it's kept, 400 if they
                                          aren't, 409 with none waiting
  GET  /api/phone/backup/phrase           {"words": [10]}; 404 while none is kept
  POST /api/phone/backup                  {"name"}: the file, in "backup" of the temporary folder; 409 with no phrase or
                                          while one is made, 507 with too little room, 500 if it didn't come out right
  POST /api/phone/backup/done             {name, saved}: the file is deleted; the first route's answer

The words are in the two answers above and nowhere else. A body's fields are typed loosely, so a refusal never repeats
what was typed.
"""
import contextlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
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


@router.post("/api/phone/backup/phrase")
def make_phrase(s=Depends(user), db=Depends(get_db)):
    with _answered():
        return phone_backup.make_phrase(db)


class ConfirmIn(BaseModel):
    w1: Any = None
    w2: Any = None


@router.post("/api/phone/backup/phrase/confirm")
def confirm_phrase(body: ConfirmIn, s=Depends(user), db=Depends(get_db)):
    with _answered():
        return phone_backup.confirm_phrase(db, body.w1, body.w2)


@router.get("/api/phone/backup/phrase")
def phrase(s=Depends(user), db=Depends(get_db)):
    with _answered():
        return phone_backup.phrase(db)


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
