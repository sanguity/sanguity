"""Waiting for you (needs-a-look 1, look.py): what on a profile Sanguity can't settle on its own, imports left at
their preview, portals that need you, possibly the same result or payment, and dates that can't be right; and how many.
Owners and editors only, as jobs are (a viewer 403, anyone else 404). Read-only: each item is settled with the routes
that already exist (POST …/same, PUT …/costs/mark, POST …/jobs/{id}/discard).

  GET /api/profiles/{pid}/look         -> {"rev", "imports", "portals", "same", "dates", "counts": {each, "total"}}
  GET /api/profiles/{pid}/look/count   -> {"total", "by": {"imports", "portals", "same", "dates"}}   (Add's count)
"""
from fastapi import APIRouter, Depends

from . import look
from .main import get_db, need, user

router = APIRouter()


@router.get("/api/profiles/{pid}/look")
def listing(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return look.listing(db, pid, s["id"])


@router.get("/api/profiles/{pid}/look/count")
def count(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return look.count(db, pid, s["id"])
