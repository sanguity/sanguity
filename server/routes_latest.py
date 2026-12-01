"""What's new on Labs -> Latest (#1259; latest_seen.py): each person's own marker on a profile they can see, viewers
too. Another profile's, or one not shared with them, is "No such profile." (need), so neither can be read or moved.

  GET /api/profiles/{pid}/latest/seen   -> {"seen": {"import", "at"} | null, "new": [import ids]}: which of the profile's
                                           imports brought lab results new to this person (none before they've looked)
  PUT /api/profiles/{pid}/latest/seen   {"import": the newest import id the page had shown}: they left Latest; the
                                           marker moves there (never back), now. Sent with keepalive as the page
                                           closes, with the X-Sanguity header every change needs (main.guard)
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import latest_seen
from .main import get_db, need, user

router = APIRouter()


class Left(BaseModel):
    import_: int = Field(alias="import", ge=0)


@router.get("/api/profiles/{pid}/latest/seen")
def seen(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return latest_seen.state(db, s["id"], pid)


@router.put("/api/profiles/{pid}/latest/seen")
def left(pid: int, body: Left, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return latest_seen.leave(db, s["id"], pid, body.import_)
