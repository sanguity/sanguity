"""The phone app's reminders, added to the app in phone mode only (main.py). What they are is phone_reminders.py's. Asked as
the built-in person (phone.session), let through by route_policy.PHONE, for every profile they're on, so no profile is named.

  GET /api/phone/reminders   {"reminders": [{"id", "at": the moment in UTC, "said", "profile": whose dose it is, null for a
                             backup}], in order, at most 64, "due": [those that came in the last 12 hours and still stand, told
                             the same way: the phone may not have had one, as after a flight; none for a time that had passed
                             when a dose logged in another time zone was taken, though its row on Today is open], "notices": [what couldn't be
                             worked out, in words, one for each such profile], "unsure": [those profiles' numbers: due doesn't
                             have all of theirs, so the phone keeps those that came]}

A 500 says nothing of the reminders: the phone keeps those it has set.
"""
from fastapi import APIRouter, Depends

from . import phone_reminders
from .main import get_db, user

router = APIRouter()


@router.get("/api/phone/reminders")
def reminders(s=Depends(user), db=Depends(get_db)):
    return phone_reminders.coming(db, s["id"])
