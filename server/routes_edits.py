"""Corrections made in the app (edits.py): list, add and remove a profile's edits. Owners and editors only (viewers
see what was edited in the records the page loads, under "edits"); the CSRF check in main.guard covers the POST
and DELETE like every other change, and each change goes in the profile's activity log. An edit can change any record
(a merge, a rule, a hospital stay), so each change's reply carries the records as the page loads them, "records"
(records.page_reply, #271): the page draws them in place."""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from . import activity, crossmatch, db as dbm, edits, medications, records, units
from .importers import common
from .main import _client_ip, get_db, need, user

router = APIRouter()


def with_records(db, pid, reply, status=200):
    """The reply with the records as the page loads them (#271)."""
    body, rev = records.page_reply(db, pid, reply)
    return Response(body, status_code=status, media_type="application/json", headers={"X-Records-Rev": rev})


def _is_med(db, pid, ids):
    """Whether any of these events is a medication's listing or fill (#954)."""
    for i in ids:
        r = db.execute("SELECT body FROM events WHERE id=? AND profile_id=?", (i, pid)).fetchone()
        if r and (records._dec(r["body"]) or {}).get("k") in medications.MED_KINDS:
            return True
    return False


class NewEdit(BaseModel):
    event: int                                    # the event's id in the records the page has now
    action: Literal["hide", "rename", "date", "not_stay", "merge", "kind"]
    title: Optional[str] = None                   # rename
    t: Optional[str] = None                       # date: YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS]
    other: Optional[int] = None                   # merge: the event folded into this one
    k: Optional[str] = None                       # kind: the category it moves to (edits.MOVABLE)
    also: Optional[List[int]] = None              # rename, kind: similar entries changed with it (GET .../similar)
    rule: Optional[bool] = None                   # kind: keep doing it for this source's new imports


@router.get("/api/profiles/{pid}/edits")
def list_edits(pid: int, s=Depends(user), db=Depends(get_db)):
    """The profile's edits, oldest first, each with whether it found its event in the current records."""
    need(db, s, pid, "editor")
    return {"edits": edits.listing(db, pid)}


@router.get("/api/profiles/{pid}/edits/similar")
def similar_entries(pid: int, event: int, s=Depends(user), db=Depends(get_db)):
    """The entries that look like this one (the same source, kind and title as the page shows them), offered for a
    rename or a change of category made to them all at once (#237)."""
    need(db, s, pid, "editor")
    try:
        return edits.similar(db, pid, event)
    except edits.EditError as x:
        raise HTTPException(404, str(x))


@router.post("/api/profiles/{pid}/edits", status_code=201)
def add_edit(pid: int, body: NewEdit, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        with dbm.transaction(db):
            # (#954) a medication renamed: what hangs on it by its key follows it (medications.follow)
            meds = medications.of_records(db, pid) if body.action == "rename" and _is_med(db, pid, [body.event, *(body.also or ())]) else None
            if body.action in ("rename", "kind") and (body.also or body.rule):
                ids, e, rule = edits.add_batch(db, pid, s["id"], body.action, body.event, also=body.also or (),
                                               title=body.title, k=body.k, rule=bool(body.rule))
            else:
                ids, rule = None, None
                eid, e = edits.add(db, pid, s["id"], body.action, body.event, title=body.title, t=body.t,
                                   other_id=body.other, k=body.k)
            if meds is not None:
                edits.moved(db, pid, ids[0] if ids else eid, medications.follow(db, pid, meds))
            activity.log(db, "edit", s, pid, {"action": body.action, "title": e.get("title"),
                                              **({"to": body.title.strip()} if body.action == "rename" else {}),
                                              **({"to": body.k} if body.action == "kind" else {}),
                                              **({"similar": len(ids) - 1} if ids else {}),
                                              **({"rule": True} if rule else {})},
                         _client_ip(request))
    except edits.EditError as x:
        raise HTTPException(400, str(x))
    return with_records(db, pid, {"id": ids[0], "ids": ids, "rule": rule} if ids else {"id": eid}, 201)


class NewResultDay(BaseModel):
    day: str
    imp: Optional[int] = None
    test: Optional[str] = None
    unit: Optional[str] = None
    t: Optional[str] = None
    value: Optional[str] = None
    edit: Optional[int] = None


def _result_matches(p, value):
    shown = crossmatch._shown(p).strip()
    want = str(value if value is not None else "").strip()
    if shown == want:
        return True
    vp, vw = crossmatch._value(p), crossmatch._value([None, None, None, None, None, want])
    return bool(vp and vw and vp == vw)


@router.post("/api/profiles/{pid}/edits/result-day", status_code=201)
def add_result_day(pid: int, body: NewResultDay, request: Request, s=Depends(user), db=Depends(get_db)):
    """Fix the day of a single lab result (needs-a-look 8, #1671), keeping its time of day."""
    need(db, s, pid, "editor")
    try:
        day = edits.valid_day(body.day)
        with dbm.transaction(db):
            if body.edit is not None:
                r = db.execute("SELECT target_key, value FROM edits WHERE id=? AND profile_id=? AND action='result_day'",
                               (body.edit, pid)).fetchone()
                if not r:
                    raise HTTPException(404, "No such edit.")
                from . import crypto
                cur = edits._dec(r["value"]) or {}
                if cur.get("day") == day:
                    raise edits.EditError("That result is already on that date.")
                key = crypto.dec(r["target_key"])
                was = cur.get("was")
            else:
                if body.imp is None or not body.test or not body.t or body.value is None:
                    raise edits.EditError("Say which result's date to change.")
                data = records.assemble(db, pid) or {}
                want_unit = common.unit_key(body.unit) if body.unit is not None else None
                hit = None
                for se in data.get("labs") or []:
                    if not isinstance(se, dict) or se.get("watch") or se.get("imp") != body.imp:
                        continue
                    if body.test not in (se.get("name"), units.test_of(se)):
                        continue
                    if want_unit is not None and common.unit_key(se.get("unit")) != want_unit:
                        continue
                    ed_map = se.get(edits.EDITED_DAY) if isinstance(se.get(edits.EDITED_DAY), dict) else {}
                    for field in ("pts", "txt"):
                        prefix = "" if field == "pts" else "t"
                        for idx, p in enumerate(se.get(field) or []):
                            if isinstance(p, list) and p and str(p[0]) == body.t and _result_matches(p, body.value):
                                ed = ed_map.get(prefix + str(idx))
                                orig_t = ed["t"] if isinstance(ed, dict) and ed.get("t") else p[0]
                                hit = (se, p, str(orig_t))
                                break
                        if hit:
                            break
                    if hit:
                        break
                if hit is None:
                    raise HTTPException(409, "That result isn't in these records any more. Reload the page.")
                se, p, orig_t = hit
                if day == str(p[0])[:10]:
                    raise edits.EditError("That result is already on that date.")
                key = crossmatch.point_key(se, [orig_t, *p[1:]])
                was = {"name": units.test_of(se), "t": orig_t, "value": crossmatch._shown(p),
                       "unit": se.get("unit") or "", "imp": se.get("imp")}
            eid = edits.add_result_day(db, pid, s["id"], key, day, was)
            activity.log(db, "edit", s, pid, {"action": "result_day", "day": day, "n": 1}, _client_ip(request))
    except edits.EditError as x:
        raise HTTPException(400, str(x))
    return with_records(db, pid, {"id": eid}, 201)


@router.delete("/api/profiles/{pid}/edits/{edit_id}")
def remove_edit(pid: int, edit_id: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        r = db.execute("SELECT action FROM edits WHERE id=? AND profile_id=?", (edit_id, pid)).fetchone()
        meds = medications.of_records(db, pid) if r and r["action"] == "rename" else None
        gone = edits.remove(db, pid, edit_id)
        if gone is None:
            raise HTTPException(404, "No such edit.")
        if meds is not None:   # (#954) what the rename moved goes back; what hangs on a medication gone with it follows
            medications.back(db, pid, gone["moved"])
            medications.follow(db, pid, meds, gone_only=True)
        if gone["action"] == "result_day":
            activity.log(db, "edit", s, pid, {"action": "result_day", "undone": True, "n": gone["n"]}, _client_ip(request))
        else:
            activity.log(db, "edit", s, pid, {"action": gone["action"], "title": (gone["was"] or {}).get("title"), "undone": True,
                                              **({"with": gone["n"] - 1} if gone["n"] > 1 else {})}, _client_ip(request))
    return with_records(db, pid, {"ok": True, "n": gone["n"]})
