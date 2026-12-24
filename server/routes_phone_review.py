"""The phone app's review of an import, added to the app in phone mode only (main.py): its words are phone_review.py's.

  GET  /api/profiles/{pid}/jobs/{jid}/review   what the file would add, in words, and what's asked first
  POST /api/profiles/{pid}/jobs/{jid}/review   {"answers": {question id: value, or null to take it back}}: kept with the import;
                                               the same answer, 400 for one that isn't offered
  POST /api/profiles/{pid}/jobs/{jid}/add      {"mark": the review's}: saved with the answers, or the file read again with
                                               them; the same answer. 409 with {"detail", "review": that answer as it is now},
                                               and nothing saved, where the mark is missing or another review's, while a
                                               question has to be answered first, or once it isn't waiting any more

For who may change the profile. A body's fields are typed loosely, so a refusal never repeats what was sent.
"""
import contextlib
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from . import jobs, phone_review
from .main import _client_ip, get_db, need, user

router = APIRouter()


@contextlib.contextmanager
def _answered():
    try:
        yield
    except jobs.Refused as e:
        raise HTTPException(e.status, phone_review.plain(str(e))) from None


@router.get("/api/profiles/{pid}/jobs/{jid}/review")
def review(pid: int, jid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with _answered():
        return phone_review.review(db, pid, jid, s["id"])


@router.post("/api/profiles/{pid}/jobs/{jid}/review")
def answer(pid: int, jid: int, body: Any = Body(None), s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with _answered():
        return phone_review.answer(db, pid, jid, s["id"], body.get("answers") if isinstance(body, dict) else None)


@router.post("/api/profiles/{pid}/jobs/{jid}/add")
def add(pid: int, jid: int, request: Request, body: Any = Body(None), s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with _answered():
        try:
            return phone_review.add(db, pid, jid, s, body.get("mark") if isinstance(body, dict) else None, _client_ip(request))
        except phone_review.Look as e:
            return JSONResponse({"detail": phone_review.plain(str(e)), "review": e.review}, e.status)
