"""The phone app's reminders, added to the app in phone mode only (main.py). What they are is phone_reminders.py's. Asked as
the built-in person (phone.session), let through by route_policy.PHONE, for every profile they're on, so no profile is named.

  GET /api/phone/reminders   [{"id", "at": the moment in UTC, "said"}], in order, at most 64; ?until=YYYY-MM-DD: up to the end
                             of that day on the phone, 60 days ahead at most and without it; 400 for one that's no date
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from . import phone_reminders
from .main import get_db, user

router = APIRouter()


@router.get("/api/phone/reminders")
def reminders(until: Optional[str] = None, s=Depends(user), db=Depends(get_db)):
    try:
        return phone_reminders.coming(db, s["id"], until)
    except phone_reminders.Refused as e:
        raise HTTPException(400, str(e)) from None
