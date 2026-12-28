"""What's new since the last import (#1670; whats_new.py): what others' imports brought since each person's own marker
on a profile they can see, viewers too. Another profile's, or one not shared with them, is "No such profile." (need).

  GET /api/profiles/{pid}/news               -> {"since": {"import", "at"} | null, "imports", "imports_more", "counts",
                                                 "range", "flagged", "flagged_more", "dated_ahead"} (nothing before
                                                 they have a marker)
  GET /api/profiles/{pid}/news/import/{iid}  -> the same, without "since", for one import of the profile (the import card,
                                                 Import history's "What it brought"); 404 NO_IMPORT for one not its, or undone
  PUT /api/profiles/{pid}/news/seen          {"import": the newest import id What's new showed}: Done; the marker moves
                                                 there (never back, never past the profile's newest). Not logged.
                                                 Replies as the GET. The X-Sanguity header every change needs (main.guard)
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import summary, whats_new
from .main import get_db, need, user

router = APIRouter()


class Seen(BaseModel):
    import_: int = Field(alias="import", ge=0)


@router.get("/api/profiles/{pid}/news")
def news(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return whats_new.news(db, s["id"], pid, summary.today(db, s["id"]))


@router.get("/api/profiles/{pid}/news/import/{iid}")
def of_import(pid: int, iid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    got = whats_new.of_import(db, s["id"], pid, iid, summary.today(db, s["id"]))
    if got is None:
        raise HTTPException(404, whats_new.NO_IMPORT)
    return got


@router.put("/api/profiles/{pid}/news/seen")
def seen(pid: int, body: Seen, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    whats_new.mark(db, s["id"], pid, body.import_)
    return whats_new.news(db, s["id"], pid, summary.today(db, s["id"]))
