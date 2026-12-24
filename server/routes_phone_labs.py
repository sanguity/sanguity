"""The phone app's Labs, added to the app in phone mode only (main.py). What they say is phone_labs.py's, which also says
what a value is. Asked as the built-in person (phone.session), let through by route_policy.PHONE; each asks for their role on
the profile.

  GET /api/profiles/{pid}/phone/labs?show=all|outside|since   {"counts": {all, outside, since}, "said": how many are outside
             their range, how many came with none and which were flagged before a latest result in words, or null,
             "none_said": why nothing is listed, or null, "looked": the day they last left Labs or null, "newest": the newest import there is,
             "groups": [{"name": its panel, null where there's one alone,
             "labs": [{id, key, name, value, also, change_said, change_since, age_said, old, new, before_said}]}], "next"};
             ?after=<next>: the ones that follow, their first group going on where it has the last one's name.
             outside: those flagged at their latest result, or by the number before one in words. since: those with results
             new since they last left Labs, one
             whose new results are all dated ahead with the latest it has up to today
  GET /api/profiles/{pid}/phone/labs/{key}?span=1y|2y|all     {key, name, recorded_said, code, value, also, from_said,
             change_said, change_since, age_said, old, "beside": {value, also, from_said, change_said, change_since, age_said,
             old} or null, "span": the one drawn, "chart": {said, count, drawn_said, from, to, points: [{t, y, flag, said, day,
             ahead_said}], bands: [{from, to, low, high, said}], low, high, levels: [{y, said}], ticks: [{t, day, by}], marks:
             [{t, day, label}]} or null with no result in numbers, "results": [{value, from_said, new}], newest first, "next",
             "texts": the same of results in words, "texts_next", "about": {said, why, general, source} or null, "page": {url,
             title, site} or null}; ?after=<next>, ?texts_after=<texts_next>: the ones that follow; 404 for a lab that isn't
             here any more, with a sentence

id: a row's own, no other row's in the list. key opens its page; two rows can have one key (series.find).
value: the latest up to today, in numbers or words (phone_labs.py says which of one day). beside: another of that day, the
flagged one where value isn't, else words beside a number and a number beside words, else the next latest, null where it's
in "also"; with nothing else that day, the earlier number beside words; show both. In the list a lab whose latest result is in
words has one row, theirs, with the number before them in before_said ("before it: 6.9 mmol/L ▲ High, Dec 13, 2026", null for
none and in every other row); words at their number's own time that lead have a row beside its own, and so have flagged words
beside a flagged number.
ahead_said: "Dated ahead" for a result dated after today.
also: the other results at the same time as value. change_since: the day of the result that change is from, one of the same
day only where it's known to be before.
count: the results in the span; drawn_said: "Shows 180 of its 700 results." where points has fewer, else null.
span: the one asked for; with none, 2y, or all where 2y doesn't hold the latest number.
from, to, t: ms since 1970, as on the web page's axis. low, high: the ends of the value axis; levels its round numbers.
ticks: by "day", "month" or "year" says how much of day to write. marks: the person's milestones.

What's new stays so until PUT /api/profiles/{pid}/latest/seen {"import": newest}, sent as they leave Labs, not as it opens
(routes_latest.py, as the web page does it: www/js/latest.js ltLeave).
"""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from . import phone_labs, records
from .main import get_db, need, user

router = APIRouter()
From = Annotated[int, Query(ge=0)]


def _answer(make, *args):
    try:
        got = make(*args)
    except phone_labs.Refused as e:
        raise HTTPException(400, str(e)) from None
    if got is None:
        raise HTTPException(404, phone_labs.GONE)
    return Response(records._dumps(got), media_type="application/json")


@router.get("/api/profiles/{pid}/phone/labs")
def labs(pid: int, show: str = "all", after: From = 0, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return _answer(phone_labs.labs, db, pid, s["id"], show, after)


@router.get("/api/profiles/{pid}/phone/labs/{key}")
def lab(pid: int, key: str, span: str = "", after: From = 0, texts_after: From = 0, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return _answer(phone_labs.lab, db, pid, s["id"], key, span, after, texts_after)
