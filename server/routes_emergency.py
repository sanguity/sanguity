"""The emergency card (#1126, #1162; ecard.py keeps it, emergency.py says it and writes the PDF, the page draws the
lock-screen image and the QR code).

  GET  /api/profiles/{pid}/emergency           the saved card, as it is (card) and as its files say it (view), and its
                                               version; for owners and editors, what the records suggest and how
                                               many are new
  POST /api/profiles/{pid}/emergency/preview   {card}: a card being edited, as its files would say it (nothing kept)
  PUT  /api/profiles/{pid}/emergency           {card, was}: saves it (owners and editors), the day and the suggestions
                                               there are now with it
  POST /api/profiles/{pid}/emergency/pdf       {paper: letter | a4, form: page | wallet, qr: its rows of "0" and "1",
                                               qrText: the text they encode, was}: the saved card, printable, a PDF
                                               download
  POST /api/profiles/{pid}/emergency/image     {wallet}: the saved card's view again, for the lock-screen image

Everyone a profile is shared with may make its files, viewers included; owners and editors change what's on it. There is
no address that opens it without signing in, and no share link carries it. Each file made and each save is logged on
the profile's activity ("emergency": which file, or "saved", never what's on it). The PDF is made in memory and
streamed, never kept (no-store, as every API answer).

Changed since (#1192, as Settings' "was", #923): a page sends the version it read (was) with a save and a PDF, and is
refused (409, to read the card again) when the card saved is another by then, so a page left open doesn't save over a
newer card. A PDF's QR code is drawn only when the text its rows encode (qrText) is the saved card's QR text: never a
code of a card since changed beside the card as it is.
"""
import re
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from . import activity, config, db as dbm, ecard, emergency, profiles as prof, settings, summary
from .main import _client_ip, get_db, need, user

router = APIRouter()
KEY = "emergency.card"


def _stored(db, pid):
    return ecard.check(settings.stored(db, "profile", pid).get(KEY) or {})


def _name(db, pid):
    r = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()
    return r["name"] if r else ""


def _view(db, s, pid, card):
    return emergency.view(card, _name(db, pid), summary.date_format(db, s["id"]))


def _log(db, s, pid, request, what):
    if config.DEMO:   # (#1176) nothing is logged in the demo
        return
    with dbm.transaction(db):
        need(db, s, pid, "viewer")   # again, inside the write lock: still a member
        activity.log(db, "emergency", s, pid, what, _client_ip(request))


def _clean(card):
    try:
        return ecard.check(card)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@router.get("/api/profiles/{pid}/emergency")
def get_card(pid: int, s=Depends(user), db=Depends(get_db)):
    role = need(db, s, pid, "viewer")
    card = _stored(db, pid)
    out = {"card": card, "view": _view(db, s, pid, card), "version": ecard.version(card), "canEdit": role in ("owner", "editor"),
           "sections": [{"id": i, "heading": h, "nouns": list(n)} for i, h, _, _, n in ecard.SECTIONS],
           "details": [{"id": k, "label": label} for k, label in ecard.DETAILS], "walletNote": emergency.WALLET_NOTE}
    if out["canEdit"]:
        prof.sync_build(db, pid)
        out["suggestions"], out["gone"] = emergency.offered(card, emergency.suggestions(db, pid, s["id"]))
        out["newSince"] = sum(x["new"] for x in out["suggestions"])
    return out


class Card(BaseModel):
    card: dict


class Save(Card):
    was: Optional[str] = None   # (#1192) the version the page read


CHANGED = ("The emergency card was changed since this page read it, in another tab or by someone else. "
           "Load it again to see it as it's saved now.")


def _same(db, pid, was):
    """(#1192) The card saved now, refused (409) when a version was sent and the card saved is another."""
    card = _stored(db, pid)
    if was is not None and was != ecard.version(card):
        raise HTTPException(409, CHANGED)
    return card


@router.post("/api/profiles/{pid}/emergency/preview")
def preview(pid: int, body: Card, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    card = _clean(body.card)
    card["saved"] = _stored(db, pid)["saved"]
    return _view(db, s, pid, card)


@router.put("/api/profiles/{pid}/emergency")
def save(pid: int, body: Save, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    prof.sync_build(db, pid)
    card = _clean(body.card)
    card["seen"] = [x["key"] for x in emergency.suggestions(db, pid, s["id"])]
    card["saved"] = summary.today(db, s["id"]).isoformat()
    with dbm.transaction(db):
        need(db, s, pid, "editor")   # again, inside the write lock: the role may have changed while it was read
        _same(db, pid, body.was)   # (in the save's transaction: nothing saved between the check and the save)
        settings.put(db, KEY, card, "profile", pid, by=s["id"])
    _log(db, s, pid, request, {"saved": True})
    return get_card(pid, s, db)


class Pdf(BaseModel):
    paper: Literal["letter", "a4"] = "letter"
    form: Literal["page", "wallet"] = "page"
    qr: Optional[List[str]] = None   # the QR code of the view's qr text, made on the page (www/js/qr.js)
    qrText: Optional[str] = None     # (#1192) the text it encodes: drawn only when it's the saved card's
    was: Optional[str] = None        # (#1192) the version the page read


def _modules(rows):
    n = len(rows or [])
    if rows is None:
        return None
    if not (21 <= n <= 177 and (n - 17) % 4 == 0 and all(isinstance(r, str) and len(r) == n and re.fullmatch("[01]+", r) for r in rows)):
        raise HTTPException(400, "That isn't a QR code.")
    return rows


@router.post("/api/profiles/{pid}/emergency/pdf")
def make_pdf(pid: int, body: Pdf, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    v = _view(db, s, pid, _same(db, pid, body.was))
    qr = _modules(body.qr)
    if qr is not None and body.qrText != v["qr"]["text"]:   # a code of another card's text: never printed beside this one
        raise HTTPException(409, CHANGED)
    pdf = emergency.render_pdf(v, body.paper, body.form, qr)
    _log(db, s, pid, request, {"file": "pdf", "paper": body.paper, "form": body.form})
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{emergency.filename(v, "pdf", body.form)}"',
        "Cache-Control": "no-store", "Pragma": "no-cache", "Content-Length": str(len(pdf))})


class Image(BaseModel):
    wallet: bool = False   # "I carry the printed card": the image says where the rest is


@router.post("/api/profiles/{pid}/emergency/image")
def make_image(pid: int, body: Image, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    v = _view(db, s, pid, _stored(db, pid))
    _log(db, s, pid, request, {"file": "png", "wallet": body.wallet})
    return {**v, "filename": emergency.filename(v, "png")}
