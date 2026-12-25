"""The phone app's Medications, added to the app in phone mode only (main.py). What they say and do is phone_meds.py's.
Asked as the built-in person (phone.session), let through by route_policy.PHONE; each asks for their role on the profile.

  GET    /api/profiles/{pid}/phone/medications         {"day", "today": [{id, key, at, at_said, name, amount_said, state,
             logged_at, said, logged_id, before_said, what, seen}], "any_time": [{id, key, name, at_said, amount_said, logged: [{id, state,
             logged_at, said}], do_said, seen}], "week_said", "now": [{key, name, under, schedule_said, supply_said, low_said,
             paused_said (what a paused schedule does to it, or null)}], "now_next", "ended": [{key, name, under}], "ended_next", "ended_n" (all of them), "unsure_said": [sentence, with the names of one or two medications it's of, or how many], "damaged"};
             ?now=<now_next>, ?ended=<ended_next>: the ones that follow. An any_time row whose schedule gives no dose today has
             "Not today" or "Paused" as its at_said and null as its do_said: nothing to press, and a dose sent for it is a 409
  GET    /api/profiles/{pid}/phone/medications/{key}   its page: {..., "found" and "since_said" (null where the other says that day), "unsure_said" (what the records don't say of
             the strengths or directions "dose_said" lists, or null), "listings", "changes", "fills" (each {"rows",
             "next"}), "schedule", "supply", "log": {"week_said", "rows", "next", "dose"?: {day, id, seen}, "yesterday"?: {day, id,
             seen, "open": [{id, at, at_said, amount_said, what, seen, before_said}]}}, "own": null, or for one of their own {"id", "fields",
             "was", "remove": {"asks", "refused"}} (phone_own.py), "damaged"}; a line of the schedule and a logged dose have
             "from_said": "From a file" or "From a file, by “…”" where an import brought it, else null, or for a dose what else is
             said of where it's from; ?after=<log's next>, ?listings=, ?changes= and
             ?fills=<its next>: the ones that follow; 404 for none so named
  POST   /api/profiles/{pid}/phone/doses               {dose, state, at?, seen?}: 201 with "day", "today", "any_time" and
             "week_said" as they are now, "logged_id" and "logged_said"; 409 when nothing was logged, as it's a new day (also
             for the page's "dose" of the day before, whatever time is given), the schedule changed or gives no dose today, it's logged already or
             others came in between ("doses"), with those as they are now
  DELETE /api/profiles/{pid}/phone/doses/{did}         a logged one (logged_id) taken back: as the POST, without logged_id

logged_at and a logged dose's day are the phone's present clock's; one logged in another time zone says its time there in "said"
too: "Taken · 6:00 PM (8:00 AM Tokyo time)", and counts for the nearest time here (phone_zones.py). before_said: what an open row says
of one logged elsewhere since the time before it, or after it (then no reminder is brought for the row, though it's open), "You logged one at 6:00 PM (8:00 AM Tokyo time).", or null.

dose: a row's id, or a medication's page's (its "dose", its "yesterday" or one of those "open"), which holds its day; state:
"taken", "late" or "skipped"; at: "HH:MM" on that day when the person gives a time, never one still to come (400), else it's
worked out, but for yesterday's with no time of its own or taken late, which need it (400). A time given for taken late is
never before the dose's own (400): yesterday's 23:30 taken at 00:10 is logged as today's, by the page's "dose". A time given
is said in "logged_said" with its day. seen: the row's own, sent back.

X-Sanguity-Once: a new key for each different request, the same one only to send that request again. A key stands for the
path, not the body: another dose sent under a key already answered 201 gets that first answer (X-Sanguity-Repeat: 1), and
isn't logged (once.py). A refused one is tried again as sent. Only a 201 is kept, so a key does nothing for a route that
answers 200, as POST /api/profiles does.

damaged: null, or {"said", "lines": [{"id", "key"}]}, the schedule lines that can't be read; key: the medication's, or null where
that isn't known. Each is removed as any line, one with no key under any medication's name.

Its schedule (phone_schedule.py), under /api/profiles/{pid}/phone/medications/{key}/schedule:

  GET            {"lines": [{"id", "said", "state", "state_said", "from_said", "can", "times": [{"at", "amount", "unit"}], "days", "from",
                 "until", "asneeded", "usual": {"amount", "unit"} | null, "on", "paused", "was"}], "new": the form's fields as a
                 new line starts, or null where none can be set, "units", "days": [{"id", "said"}]}. can: which of "edit",
                 "remind", "pause" and "remove" the line has; on: Remind me; usual: an As needed line's usual amount. One with the state
                 "damaged" can't be read, and can only be removed
  POST           a line's fields as the form has them: 201
  PUT /{rid}     the same with the line's "was"; 409 when it was changed since, but for the same line sent
                 again, answered as saved
  PATCH /{rid}   {"on"} or {"paused"}: true or false
  DELETE /{rid}  the line removed; the doses logged stay

Each change answers as the GET with "done_said" and "day", "today", "any_time" and "week_said" as they are now; so does a 404
or 409, without "done_said". A refused one is {"detail", "field": "times" | "amount" | "days" | "from" | "until" | null}. An
amount is a number or the text typed, "1,5".

A body's fields are typed loosely, so a refusal never repeats what was sent, but for the number of an amount whose comma is in the way.
"""
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import phone_meds, phone_own, phone_schedule
from .main import _client_ip, get_db, need, user

router = APIRouter()
From = Annotated[int, Query(ge=0)]


@router.get("/api/profiles/{pid}/phone/medications")
def medications(pid: int, now: From = 0, ended: From = 0, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return phone_meds.listing(db, pid, s["id"], now, ended)


@router.get("/api/profiles/{pid}/phone/medications/{key}")
def medication(pid: int, key: str, after: str = "", listings: From = 0, changes: From = 0, fills: From = 0,
               s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    out = phone_meds.one(db, pid, s["id"], key, after, listings, changes, fills)
    if out is None:
        raise HTTPException(404, phone_meds.NO_MED)
    return {**out, "own": phone_own.page(db, pid, s["id"], key)}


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


# ---------------------------------------------------------------- a medication's schedule (phone_schedule.py)

SCHEDULE = "/api/profiles/{pid}/phone/medications/{key}/schedule"


class LineIn(BaseModel):
    times: Any = None
    days: Any = None
    start: Any = Field(None, alias="from")
    until: Any = None
    asneeded: Any = None
    usual: Any = None
    on: Any = None
    was: Any = None


class SwitchIn(BaseModel):
    on: Any = None
    paused: Any = None


@router.get(SCHEDULE)
def schedule(pid: int, key: str, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    try:
        return phone_schedule.lines(db, pid, s["id"], key)
    except phone_meds.Refused as e:
        return _refused(e)


@router.post(SCHEDULE, status_code=201)
def add_line(pid: int, key: str, body: LineIn, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        return phone_schedule.add(db, pid, s, _client_ip(request), key, body)
    except phone_meds.Refused as e:
        return _refused(e)


@router.put(SCHEDULE + "/{rid}")
def change_line(pid: int, key: str, rid: int, body: LineIn, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        return phone_schedule.change(db, pid, s, _client_ip(request), key, rid, body)
    except phone_meds.Refused as e:
        return _refused(e)


@router.patch(SCHEDULE + "/{rid}")
def switch_line(pid: int, key: str, rid: int, body: SwitchIn, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        return phone_schedule.switch(db, pid, s, _client_ip(request), key, rid, body.on, body.paused)
    except phone_meds.Refused as e:
        return _refused(e)


@router.delete(SCHEDULE + "/{rid}")
def remove_line(pid: int, key: str, rid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        return phone_schedule.remove(db, pid, s, _client_ip(request), key, rid)
    except phone_meds.Refused as e:
        return _refused(e)
