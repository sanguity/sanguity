"""The phone app's Overview, added to the app in phone mode only (main.py). What it says is phone_overview.py's. Asked as the
built-in person (phone.session), let through by route_policy.PHONE; it asks for their role on the profile.

  GET /api/profiles/{pid}/phone/overview   {"day": today, "notices": [{id, said}]: what the app has to tell, over the rest: "damaged",
             "settings", "zone" (phone_more.notices); "zone" has "doses_said" too, a second sentence, where a dose logged of late in
             another time zone counts for a time here,
             "headline": the latest draw in a sentence, or what there is in place of one, "under": the day of that draw
             and, where the sentence isn't about it, that it has no results here; what will be here; or null,
             "empty": true where the profile holds nothing at all yet, which the headline says then, else false,
             "outside": [{id, key, name, value, said}]: the labs outside their range, 14 rows at most, among them those
             outside it at their latest result of that draw, though one that was hidden or put on another day stands after it; one with a flagged number and flagged words has a row for each,
             "outside_said": their heading, with how many labs Labs counts as outside, or null; outside_notes says of those not listed here,
             "allergies": {"said": "Allergies: Latex, Penicillin"}, three names at most and how many more, or null where none is recorded,
             "outside_notes": [what the list leaves out or can't judge, and which labs were flagged before a latest result in words,
             a sentence each; one that ends with a colon goes on with those after it],
             "doses": {day, today, any_time, week_said, more, more_said, none_said, damaged}, "new": {said, under, import} or null,
             "next": {said, day, record} or null, "backup": {said, asks}}

value, key and id are Labs' (routes_phone_labs.py). doses' day, today, any_time and week_said are Medications' own
(routes_phone_meds.py): a dose is logged and taken back by the same requests, whose answer has them as they are then. On a day
of very many, only those still open are here: more is how many rows Medications has beside them, more_said that in words.
none_said: why there are none, where there are medications. damaged: Medications' own, the schedule lines that can't be read,
the first 200 of them, or null: only without it does it say, or is it, that there are no doses today.

next's record is for the id by which GET …/phone/records/{event} (routes_phone.py) opens the appointment. It's always null now: the
Timeline has no page for one that's still to come.

new stays until PUT /api/profiles/{pid}/news/seen {"import": new's} (routes_news.py), sent as the person has seen it.
"""
from fastapi import APIRouter, Depends, Response

from . import phone_overview, records
from .main import get_db, need, user

router = APIRouter()


@router.get("/api/profiles/{pid}/phone/overview")
def overview(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return Response(records._dumps(phone_overview.overview(db, pid, s["id"])), media_type="application/json")
