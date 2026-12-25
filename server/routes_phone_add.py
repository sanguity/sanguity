"""The phone app's Add, in phone mode only (main.py): what it does is phone_add.py's. The import then goes on through the
routes every import has (routes_jobs.py, routes_imports.py). Let through by route_policy.PHONE.

  POST /api/profiles/{pid}/phone/add   {"names": ["MyChart.zip", …]}: the files the app left in its temporary folder, in that
                                       order, as one import: 202 {"id": its job}. In words otherwise, with nothing left of it.
                                       A backup made on a phone among them: 409 {"detail", "backup": true}, for the app to offer to bring it back.
                                       X-Sanguity-Once: a new key for each, to stop it by
  POST /api/phone/reading/stop         {"job": id}, or {"once": key} of an add that hasn't been answered yet: that import alone
                                       is ended, whether it's being read or waits: {"stopped": true}, or false when there's
                                       nothing of that name to stop (any more): it's read, over, or being saved. 400 for
                                       anything else. A document's page being drawn goes on
  POST /api/profiles/{pid}/phone/scan  {"pages": how many, "title": text or null, "day": "YYYY-MM-DD", the paper's, or null}: the
                                       pages the app left, no more and no fewer, in scan/ of that folder (JPEGs named 0, 1, …) as one document: 201 {"doc", "title",
                                       "import"}, undone by its import's undo. In words otherwise: the pages are still there
  POST /api/phone/scan/done            those pages are given up: {}. Not needed once they're saved
  GET  /api/profiles/{pid}/phone/words {"said": "Reading the words in 3 documents"}, or null while none are read (phone_words.py)

A stopped add is answered 409 "You stopped it." A stopped job is "failed" if it was being read, "discarded" if it wasn't, and
its message is "You stopped it. Nothing was saved." either way. Only a failed one keeps its title, a file's name.
"""
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from . import db as dbm, doc_add, jobs, once, phone_add, phone_words, sandbox
from .main import get_db, need, user

ONCE_MOST = 100   # characters of a key, as once.py takes it
NOT_ONE_SAID = "Say which one to stop."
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


def _body(sent):
    try:
        body = json.loads(sent)
    except (ValueError, RecursionError):
        return {}
    return body if isinstance(body, dict) else {}


def _stopped(db, jid, s, states=("queued", "running")):
    """Whether job jid, in one of these states and not being saved, was ended: nothing of it is saved. Decided holding the
    write lock, so it can't go on to its review meanwhile."""
    with dbm.transaction(db):
        j = db.execute("SELECT profile_id, upload_id, state, stage FROM jobs WHERE id=?", (jid,)).fetchone()
        if not j or j["state"] not in states or j["stage"] == "saving":
            return False
        if j["state"] == "running" and sandbox.stop(("upload", j["upload_id"])):   # being read, or its turn to be: it fails by itself
            return True
        return bool(jobs._cancelled(db, j["profile_id"], jid, s, None, j["state"], f"{sandbox.STOPPED_SAID} Nothing was saved."))


@router.post("/api/profiles/{pid}/phone/add", status_code=202)
def add(pid: int, request: Request, folder=Depends(_taken), sent: bytes = Depends(_sent), s=Depends(user), db=Depends(get_db)):   # folder first
    need(db, s, pid, "editor")
    with sandbox.named(("once", request.headers.get(once.HEADER))) as its:
        try:
            jid = phone_add.add(db, pid, s, _body(sent).get("names"), folder)
        except phone_add.Backup as e:
            return JSONResponse({"detail": str(e), "backup": True}, e.status)
        except phone_add.Refused:
            if its.stopped:   # whatever of it was stopped, and whatever that says
                raise HTTPException(409, sandbox.STOPPED_SAID) from None
            raise
    if its.stopped and _stopped(db, jid, s, ("queued", "running", "preview")):   # after its last reading, so its import was queued
        raise HTTPException(409, sandbox.STOPPED_SAID)
    return {"id": jid}


@router.post("/api/profiles/{pid}/phone/scan", status_code=201)
def scan(pid: int, sent: bytes = Depends(_sent), s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    body = _body(sent)
    title, day = body.get("title"), body.get("day")
    if not isinstance(title, (str, type(None))) or len(title or "") > doc_add.TITLE_MAX:
        raise HTTPException(400, phone_add.TITLE_SAID)
    if not isinstance(day, (str, type(None))):
        raise HTTPException(400, phone_add.DAY_SAID)
    try:
        return phone_add.scan(db, pid, s, body.get("pages"), title, day)
    except phone_add.Refused as e:
        raise HTTPException(e.status, str(e)) from None


@router.post("/api/phone/scan/done")
def scan_done(s=Depends(user)):
    phone_add.scan_done()
    return {}


@router.get("/api/profiles/{pid}/phone/words")
def words(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return {"said": phone_words.said(db, pid)}


@router.post("/api/phone/reading/stop")
def stop_reading(sent: bytes = Depends(_sent), s=Depends(user), db=Depends(get_db)):
    body = _body(sent)
    jid, key = body.get("job"), body.get("once")
    if len(body) == 1 and type(jid) is int and 0 < jid < 2**63:
        if not (j := db.execute("SELECT profile_id FROM jobs WHERE id=?", (jid,)).fetchone()):
            return {"stopped": False}
        need(db, s, j["profile_id"], "editor")
        return {"stopped": _stopped(db, jid, s)}
    if len(body) == 1 and isinstance(key, str) and 0 < len(key) <= ONCE_MOST:
        return {"stopped": sandbox.stop(("once", key)) is not None}
    raise HTTPException(400, NOT_ONE_SAID)
