"""Household (#1669, household.py): today across every profile the signed-in account is a member of, and only those.
Anyone signed in (past the password-change and second-factor gates); no profile in the path, so no need(): the least
role on each profile is the membership itself, read in this request (main._profiles_for), an admin's included. Read-only:
a dose is logged, and a follow-up marked done, with the profile's own routes, which check its role.

  GET /api/household   -> {"day", "zone", "profiles": [{"id", "name", "role", "demo", "doses", "doses_more", "asneeded",
                            "also", "appointments", "followups", "news", "look"} | {"id", "name", "role", "demo", "error": true}],
                           "more", "left": [{"id", "name"}]}
  also: {medication's key: [the day's doses of it on none of the rows listed]}, so the page draws every dose of the day
  that a log from it says it knew of (household._also, routes_meds.Dose).
"""
from fastapi import APIRouter, Depends, Request

from . import household
from .main import _client_ip, _profiles_for, get_db, user

router = APIRouter()


@router.get("/api/household")
def answer(request: Request, s=Depends(user), db=Depends(get_db)):
    return household.build(db, s, _profiles_for(db, s["id"]), _client_ip(request))
