"""The phone app's Documents, added to the app in phone mode only (main.py). What they say is phone_documents.py's. Asked as
the built-in person (phone.session), let through by route_policy.PHONE; each asks for their role on the profile, a viewer's,
and for a document of that profile's list: 404 for any other.

  GET  /api/profiles/{pid}/phone/documents?q=&kind=&after=   a page of them, newest first: {"rows": [{id, title, under, day,
             icon}], "next", "counts": [{kind, said, n}], "none"}; 400 for a kind or an after there isn't
  GET  /api/profiles/{pid}/phone/documents/{doc}             one in words: {title, day, "lines": [{label, said}], "records":
             [{event, title, day}], pages, "show": "pages" | "text" | "no", text, said, "file": {name, size_said, said},
             saves, words_said}
  GET  /api/profiles/{pid}/phone/documents/{doc}/pages       {"pages": n | null}: how many it has, counted now if they weren't,
             in 10 seconds at most once its turn has come, which it waits 5 for; null for one that can't be counted. Asked for
             where the answer above has pages null and show "pages", which never waits for it; 409 in words for a damaged one
             or one with a password, and while a file is being read (busy)
  GET  /api/profiles/{pid}/phone/documents/{doc}/pages/{n}?width=   page n, from 1, as a PNG; 409 in words for one that
             can't be shown, or while a file is being read or another page drawn, or where its reader didn't start or took too
             long (busy, all of these), 507 with too little room
  POST /api/profiles/{pid}/phone/documents/{doc}/copy        {"name"}: its file, plain, in "document" of the temporary
             folder; 409 while one is made or for a damaged file, 507 with too little room
  POST /api/profiles/{pid}/phone/documents/{doc}/copy/done   the copy is deleted, whoever asks, then {}; 404 with no access

busy: such a 409 is {"detail", "busy": true}: the same may work another time, so the app can offer to try again. One without it
most likely gives the same again.
icon: a Lucide icon's name. saves: whether a copy of its file can be made: false for one that's damaged or missing.
words_said: that a search doesn't find it by its words, or only by those of its first pages. Opening one, a page of it or its copy is logged as the web page's
opening is; the list and what's searched for are logged nowhere.
"""
import contextlib

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from . import phone_documents, records
from .main import RANK, _opened, get_db, need, user

router = APIRouter()


@contextlib.contextmanager
def _answered():
    try:
        yield
    except phone_documents.Refused as e:
        raise HTTPException(e.status, e.said) from None


def _refused(e):
    return JSONResponse({"detail": e.said, **({"busy": True} if isinstance(e, phone_documents.Busy) else {})}, status_code=e.status)


def _logged(db, s, pid, doc, request):
    _opened(db, s, pid, doc, {"path": doc}, request)   # (one with no title by its id: never its file's name)


def _json(obj):
    return Response(records._dumps(obj), media_type="application/json")


@router.get("/api/profiles/{pid}/phone/documents")
def documents(pid: int, q: str = "", kind: str = "", after: str = "", s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "viewer")
    try:
        return _json(phone_documents.listing(db, pid, s["id"], kind, q, after, RANK[role] >= RANK["editor"]))
    except phone_documents.BadCursor as e:
        raise HTTPException(400, str(e)) from None
    except KeyError:
        raise HTTPException(400, "There's no such kind of document here.") from None


@router.get("/api/profiles/{pid}/phone/documents/{doc}")
def document(pid: int, doc: str, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    with _answered():
        got = phone_documents.document(db, pid, s["id"], doc)
    _logged(db, s, pid, doc, request)
    return _json(got)


@router.get("/api/profiles/{pid}/phone/documents/{doc}/pages")
def pages(pid: int, doc: str, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    try:
        got = phone_documents.count(db, pid, s["id"], doc)
    except phone_documents.Refused as e:
        return _refused(e)
    _logged(db, s, pid, doc, request)
    return got


@router.get("/api/profiles/{pid}/phone/documents/{doc}/pages/{n}")
def page(pid: int, doc: str, n: int, request: Request, width: int = 1000, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    try:
        got = phone_documents.page(db, pid, s["id"], doc, n, width)
    except phone_documents.Refused as e:
        return _refused(e)
    _logged(db, s, pid, doc, request)
    return Response(got, media_type="image/png")


@router.post("/api/profiles/{pid}/phone/documents/{doc}/copy")
def copy(pid: int, doc: str, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    with _answered():
        got = phone_documents.copy(db, pid, s["id"], doc)
    _logged(db, s, pid, doc, request)
    return got


@router.post("/api/profiles/{pid}/phone/documents/{doc}/copy/done")
def copy_done(pid: int, doc: str, s=Depends(user), db=Depends(get_db)):
    phone_documents.done(pid, doc)   # first: a plain file doesn't stay because the person's access has ended
    need(db, s, pid, "viewer")
    return {}
