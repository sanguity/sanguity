"""Out-of-pocket costs on the Costs tab (oop.py, #55): what a person says about one payment or one claim's share.
Owners and editors only; the CSRF check in main.guard covers the PUT like every other change, and each change goes
in the profile's activity log (as an "edit" with action "cost": what was said, never an amount or a payee).

  PUT /api/profiles/{pid}/costs/mark   {"payment": key} or {"event": claim event id}, then any of
                                       "hsa": "HSA" | "FSA" | "none" | "auto"
                                       "claim": a claim's event id, 0 for no claim, -1 to match it again (payments)
                                       "same": false (two payments, not one) | true (the same payment) | "auto" (worked
                                       out again) (payments)
                                       -> {"mark": what's said now, "oop": data["oop"] as the records page reads it
                                       after the change}: the page puts it in place (store.js, #405), and its
                                       X-Records-Rev header is the records' revision after it
  POST   /api/profiles/{pid}/costs/plans        a plan year (#1127; costplan.py): {"start": "YYYY-MM-DD",
                                                "deductible", "oop", "familyDeductible"?, "familyOop"?} (amounts)
  PUT    /api/profiles/{pid}/costs/plans/{id}   the same, changed; with "was", its rev as the page read it, refused (409)
                                                when someone saved it since
  DELETE /api/profiles/{pid}/costs/plans/{id}   removed
  POST   /api/profiles/{pid}/costs/bills        a provider's bill (#1128; costplan.py): {"service": "YYYY-MM-DD",
                                                "provider", "amount", "due"?: "YYYY-MM-DD", "claim"?: a claim's event
                                                id, 0 for no claim yet, -1 or left out to work it out, "file_import"?:
                                                the import holding the bill's file, a document typed in just before,
                                                "drop_file"?: true to keep no file}
  PUT    /api/profiles/{pid}/costs/bills/{id}   the same, changed (its file kept unless file_import or drop_file);
                                                with file_import, the reply has the records too ("records"); with
                                                "was": its rev as the page read it (#1563; none: refused)
  DELETE /api/profiles/{pid}/costs/bills/{id}   removed (its file, a document of the records, stays)
  GET    /api/profiles/{pid}/costs/tax-report?year=YYYY[&preview=1]   (#1136; taxreport.py) the tax year starting in
                                                year (the profile's setting costs.taxStart its first month): with
                                                preview, {year, start, label, from, to, total, count, receipts,
                                                missing}; else the zip, streamed (viewers too: it holds nothing they
                                                can't open on Costs), logged as an "export" ({"format": "tax", "year"})
                                       the changes -> {"oop": as the mark's reply}, logged as an "edit" with action "cost"
                                       ("of": "plan" or "bill", "change": "add" | "change" | "remove"; never an
                                       amount or a name)
"""
import json

from typing import Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import activity, costplan, db as dbm, edits, oop, records, settings, stale, taxreport
from .main import _client_ip, get_db, need, page_or_fetch, user

router = APIRouter()


class Mark(BaseModel):
    payment: Optional[str] = None                          # a payment's key, as data["oop"]["payments"][].key
    event: Optional[int] = None                            # or a claim's event id: its share
    hsa: Optional[Literal["HSA", "FSA", "none", "auto"]] = None
    claim: Optional[int] = None
    same: Optional[Union[Literal["auto"], bool]] = None    # "auto": worked out again


@router.put("/api/profiles/{pid}/costs/mark")
def mark(pid: int, body: Mark, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    if (body.payment is None) == (body.event is None):
        raise HTTPException(400, "Say which payment or which claim this is about.")
    data = records.assemble(db, pid) or {}
    o = data.get("oop") or {}
    events = {e["id"]: e for e in data.get("events") or []}
    claims = {c.get("id") for c in data.get("costs") or []   # claims with a share of their own: what oop.py lists
              if isinstance(c, dict) and isinstance(c.get("owe"), (int, float)) and c["owe"] >= 0.01}
    said = {}
    if body.payment is not None:
        if body.payment not in {p["key"] for p in o.get("payments") or []}:
            raise HTTPException(404, "There's no such payment in this profile's records.")
        key, what = body.payment, "payment"
        if body.claim is not None:
            if body.claim > 0:
                if body.claim not in claims or body.claim not in events:
                    raise HTTPException(400, "Choose one of this profile's claims with a share for you to pay.")
                said["claim"] = edits.event_key(db, pid, body.claim)   # (#1190) as imported
            else:
                said["claim"] = "" if body.claim == 0 else None
        if body.same is not None:
            said["same"] = None if body.same == "auto" else body.same
    else:
        if body.event not in claims or body.event not in events:
            raise HTTPException(404, "There's no such claim in this profile's records.")
        if body.claim is not None or body.same is not None:
            raise HTTPException(400, "A claim's share can only be tagged HSA or FSA.")
        key, what = edits.event_key(db, pid, body.event), "claim"
    if body.hsa is not None:
        said["hsa"] = None if body.hsa == "auto" else "" if body.hsa == "none" else body.hsa
    if not said:
        raise HTTPException(400, "Nothing to change.")
    with dbm.transaction(db):
        now = oop.set_mark(db, pid, s["id"], key, **said)
        if said.get("claim", "") is None:   # matched again: nor by what was said of a copy of it, which it takes (oop.annotate)
            of = {p["i"] for p in o["payments"] if p["key"] == key}
            for p in o["payments"]:
                if p["dup"] in of and p["marked"]:
                    oop.set_mark(db, pid, s["id"], p["key"], claim=None)
        log = {k: (("claim" if v else "none" if v == "" else "auto") if k == "claim" else v) for k, v in said.items()}
        activity.log(db, "edit", s, pid, {"action": "cost", "of": what, **log}, _client_ip(request))
    return {"mark": {k: (v if k != "claim" else bool(v)) for k, v in now.items()}, **_oop(db, pid, response)}


def _oop(db, pid, response):
    """{"oop": data["oop"] as the records page reads it now}, its revision in X-Records-Rev."""
    got = records.page(db, pid)   # worked out once, for the page's next load too
    response.headers["X-Records-Rev"] = got[1] if got else ""
    return {"oop": json.loads(got[0]).get("oop") if got else None}


def _entry(db, s, pid, request, of, change, do):
    """A plan year's or a bill's change (do(db) -> its id, or None when there's no such entry), logged, once the route
    has checked the role itself (need). A refusal (costplan.PlanError) is a 400 saying why."""
    try:
        with dbm.transaction(db):
            if do(db) is None:
                raise HTTPException(404, f"There's no such {'plan year' if of == 'plan' else 'bill'} in this profile.")
            activity.log(db, "edit", s, pid, {"action": "cost", "of": of, "change": change}, _client_ip(request))
    except costplan.PlanError as e:
        raise HTTPException(400, str(e)) from None


class Plan(BaseModel):
    start: str
    deductible: Optional[Union[float, str]] = None
    oop: Optional[Union[float, str]] = None
    familyDeductible: Optional[Union[float, str]] = None
    familyOop: Optional[Union[float, str]] = None
    was: Optional[str] = None      # a change (PUT): its version as the page read it (rev, stale.py)


@router.post("/api/profiles/{pid}/costs/plans", status_code=201)
def add_plan(pid: int, body: Plan, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    _entry(db, s, pid, request, "plan", "add", lambda db: costplan.save_plan(db, pid, s, body.model_dump()))
    return _oop(db, pid, response)


@router.put("/api/profiles/{pid}/costs/plans/{eid}")
def change_plan(pid: int, eid: int, body: Plan, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    def change(db):
        if body.was is not None:   # a page read before someone's save: refused
            stale.check(db, "cost_plans", pid, eid, body.was)
        return costplan.save_plan(db, pid, s, body.model_dump(), eid)
    _entry(db, s, pid, request, "plan", "change", change)
    return _oop(db, pid, response)


@router.delete("/api/profiles/{pid}/costs/plans/{eid}")
def remove_plan(pid: int, eid: int, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    _entry(db, s, pid, request, "plan", "remove", lambda db: costplan.drop_plan(db, pid, eid) or None)
    return _oop(db, pid, response)


class Bill(BaseModel):
    service: str
    provider: str = ""
    amount: Optional[Union[float, str]] = None
    due: Optional[str] = None
    claim: Optional[int] = None
    file_import: Optional[int] = None
    drop_file: bool = False
    was: Optional[str] = None      # a change (PUT): its version as the page read it (rev, stale.py, #1563)


def _bill(db, pid, body, eid=None):
    """The bill as kept, from what was sent: the claim chosen by its key, the file by its document's key."""
    was = costplan.bill(db, pid, eid) if eid is not None else {}
    if was is None:
        return None
    data = records.assemble(db, pid) or {}
    events = {e["id"]: e for e in data.get("events") or []}
    fields = body.model_dump(include={"service", "provider", "amount", "due"})
    if body.claim is not None and body.claim > 0:
        if body.claim not in events or not any(isinstance(c, dict) and c.get("id") == body.claim for c in data.get("costs") or []):
            raise costplan.PlanError("Choose one of this profile's claims.")
        fields["claim"] = edits.event_key(db, pid, body.claim)   # (#1190) as imported
    elif body.claim == 0:
        fields["claim"] = ""
    if body.file_import is not None:
        doc = next((e for e in data.get("events") or [] if e.get("imp") == body.file_import and e.get("k") in ("document", "letter")), None)
        if doc is None:
            raise costplan.PlanError("The bill's file wasn't saved: choose it again.")
        fields["file"] = edits.event_key(db, pid, doc["id"])
    elif was.get("file") and not body.drop_file:
        fields["file"] = was["file"]
    return costplan.check_bill(fields)


def _bill_reply(db, pid, body, response, status=200):
    """{"oop"}; with a file just attached, the records too ("records", as an edit's reply, #271): its document is new
    to the page."""
    if body.file_import is None:
        return _oop(db, pid, response)
    from .routes_edits import with_records
    return with_records(db, pid, {}, status)


@router.post("/api/profiles/{pid}/costs/bills", status_code=201)
def add_bill(pid: int, body: Bill, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    _entry(db, s, pid, request, "bill", "add", lambda db: costplan.save_bill(db, pid, s, _bill(db, pid, body)))
    return _bill_reply(db, pid, body, response, 201)


@router.put("/api/profiles/{pid}/costs/bills/{eid}")
def change_bill(pid: int, eid: int, body: Bill, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    def change(db):
        stale.check(db, "cost_bills", pid, eid, body.was)   # (#1563) a page read before someone's save: refused
        return (b := _bill(db, pid, body, eid)) and costplan.save_bill(db, pid, s, b, eid)
    _entry(db, s, pid, request, "bill", "change", change)
    return _bill_reply(db, pid, body, response)


@router.get("/api/profiles/{pid}/costs/tax-report", dependencies=[Depends(page_or_fetch)])   # (#1484)
def tax_report(pid: int, year: int, request: Request, preview: bool = False, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    if not 1900 <= year <= 2200:
        raise HTTPException(400, "Choose a tax year from 1900 to 2200.")
    start = settings.effective(db, pid, s["id"])["costs.taxStart"][0]
    p = taxreport.plan(db, pid, year, start)
    if preview:
        return taxreport.preview(p)
    activity.log(db, "export", s, pid, {"format": "tax", "year": year}, ip=_client_ip(request))
    return StreamingResponse(taxreport.stream(p, settings.local_now(db, s["id"])), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{taxreport.filename(p)}"'})


@router.delete("/api/profiles/{pid}/costs/bills/{eid}")
def remove_bill(pid: int, eid: int, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    _entry(db, s, pid, request, "bill", "remove", lambda db: costplan.drop_bill(db, pid, eid) or None)
    return _oop(db, pid, response)
