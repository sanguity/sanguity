"""The phone app's More, added to the app in phone mode only (main.py). What it says is phone_more.py's, its export
phone_export.py's. Asked as the built-in person (phone.session), let through by route_policy.PHONE; each asks for their
role on the profile. A profile is removed by the route every install has, DELETE /api/profiles/{pid} {"confirm_name"}
(main.delete_profile), after what "removing" says here.

  GET    /api/profiles/{pid}/phone/changes?after=   what was changed by hand, newest first, 50 at a time, each with what undoes it,
                                                    and "unread" (phone_more.changes); 400 for an after there isn't
  GET    /api/profiles/{pid}/phone/also             what's kept with no screen in this version, counted, and the
                                                    allergies and conditions by name, an allergy with its reactions
                                                    and how bad it is (phone_more.also)
  GET    /api/profiles/{pid}/phone/profile          {"fields", "removing", "export", "unread"} (phone_more.profile)
  PUT    /api/profiles/{pid}/phone/profile          {"key", "value"}: one of the fields changed; GET's answer, 400 in words for a
                                                    value or a key it doesn't take, and for a name another person on the phone has
                                                    (phone_more.own_name: 409 where POST /api/profiles would make one)
  POST   /api/profiles/{pid}/phone/export           {"path", "name", "said"}: everything in the profile as one zip, at path in the
                                                    temporary folder (phone_export.make); 409 while one is made or once it's
                                                    stopped, 507 with too little room, 500 if it didn't come out right
  DELETE /api/profiles/{pid}/phone/export           done with that file, or stops it being made: it's deleted

"unread" is a sentence where some of the profile can't be read, else null; the rest is there. Of every other route that names a
profile the answer is then 409 {"detail", "damaged": true} (phone_damage.answer, asked by main.guard).
"""
import sqlite3
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response

from . import activity, phone_export, phone_more, records
from .main import get_db, need, user

router = APIRouter()


def _json(obj):
    return Response(records._dumps(obj), media_type="application/json")


@router.get("/api/profiles/{pid}/phone/changes")
def changes(pid: int, after: str = "", s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    try:
        return _json(phone_more.changes(db, pid, s["id"], after))
    except phone_more.BadCursor as e:
        raise HTTPException(400, str(e)) from None


@router.get("/api/profiles/{pid}/phone/also")
def also(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return _json(phone_more.also(db, pid, s["id"]))


@router.get("/api/profiles/{pid}/phone/profile")
def profile(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "owner")
    return _json(phone_more.profile(db, pid, s["id"]))


@router.put("/api/profiles/{pid}/phone/profile")
def set_field(pid: int, request: Request, body: Any = Body(None), s=Depends(user), db=Depends(get_db)):   # no model: its refusal repeats it
    need(db, s, pid, "owner")
    body = body if isinstance(body, dict) else {}
    phone_more.set_field(db, pid, s, request, body.get("key"), body.get("value"))
    return _json(phone_more.profile(db, pid, s["id"]))


@router.post("/api/profiles/{pid}/phone/export")
def make_export(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "owner")
    try:
        got = phone_export.make(db, pid, s)
    except phone_export.Refused as e:
        raise HTTPException(e.status, e.said) from None
    try:
        activity.log(db, "export", s, pid)
    except sqlite3.Error:   # a damaged or full database: the file is there all the same
        pass
    return got


@router.delete("/api/profiles/{pid}/phone/export")
def export_done(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "owner")
    phone_export.done(pid)
    return {"ok": True}
