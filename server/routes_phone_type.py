"""Results and a visit typed in on the phone, added to the app in phone mode only (main.py): what they say is phone_type.py's.

  GET  /api/profiles/{pid}/phone/type   {"today", "yours": [{"name", "unit", "hint": "Range last time: 11.7–15.5 g/dL, Quest" | null}],
             "labs": [names], "units": [units]}. yours: the labs Labs lists, the latest first, "hint" the range last
             time, "Unit last time: µg/dL" where its report gave none; labs: the others Sanguity knows
  POST /api/profiles/{pid}/phone/type   {"kind": "labs", "day", "time", "lab", "rows": [{"test", "value", "unit", "low", "high"}],
             "answers", "save", "mark"} or {"kind": "visit", "day", "time", "title", "who", "where", "dx", "note", "answers", "save",
             "mark"}: 200 with {"problems": [{"row", "field", "said"}], "said": [lines], "flags", "asks", "already", "button", "can_save",
             "mark", "import": null}; saved, 201 with the same, "import" its import's id, for its undo; 400 or 409 when it wasn't,
             with that and "detail"

Every field is text, as typed, or left out; day: "2026-04-03", never one to come; time: "8:30 AM", "08:30" or none; at most 100 rows.
row: its place in rows, from 0, null for the form's own fields. said: the day, then a line a result.
flags: beside each of said, {"flag", "flag_said"} of a result out of its range or flagged, else null. asks: as the review's
(routes_phone_review.py); answers: {ask's id: value}, sent each time. One that doesn't fit what's asked now counts as none. A number
without a unit, of a test that had one last time, has to be answered first: "Yes, in %" is as if it had been typed with it, "No unit" as it is.
mark: the answer's own, sent back with "save", so nothing else than what was read is saved: 409 where it would be, or without it.

X-Sanguity-Once: as for the doses (routes_phone_meds.py), a new key for each thing saved, the same one to send it again.
A body's fields are typed loosely, so a refusal never repeats what was sent.
"""
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse

from . import phone_type
from .main import _client_ip, get_db, need, user

router = APIRouter()


@router.get("/api/profiles/{pid}/phone/type")
def form(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return phone_type.form(db, pid, s["id"])


@router.post("/api/profiles/{pid}/phone/type")
def typed(pid: int, request: Request, body: Any = Body(None), s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        out, saved = phone_type.typed(db, pid, s, body, _client_ip(request))
    except phone_type.Refused as e:
        return JSONResponse({"detail": e.detail, **e.answer}, status_code=e.status)
    return JSONResponse(out, status_code=201 if saved else 200)
