"""Importing an upload into a profile, in the background (jobs.py): start it, poll it until it shows its preview,
then confirm (save) or discard it. Owners and editors only; the CSRF check in main.guard covers the POSTs like every
other change.

  POST /api/profiles/{pid}/uploads/{id}/import   start: {"id": job id}
  GET  /api/profiles/{pid}/jobs[/{id}]           how it goes; in state "preview", what it would add (and a few of
                                                 each, "samples", #282) and the duplicates; the list with
                                                 ?state=preview: every import waiting to be saved or cancelled (#283)
  POST /api/profiles/{pid}/jobs/{id}/confirm     save it, {"keep": [refs of duplicates to save anyway],
                                                 "labs": {series ref: series name, or null to keep its own},
                                                 "units": {question ref: {"choice": "apart" | "alias" | "other" | "together", "target"?}},
                                                 "same": [refs of possible matches that are the same result]} optional
  POST /api/profiles/{pid}/jobs/{id}/discard     throw it away, with its upload unless another job uses it
  POST /api/profiles/{pid}/jobs/{id}/scan        a scanned read's values decided while it waits (#1672):
                                                 {"confirm": [refs], "change": {ref: {value, flag, unit, range}},
                                                 "leave": [refs], "add": {ref: {name, value, flag, unit, range}},
                                                 "undo": [refs]}, each part optional; answers the job
  GET  /api/profiles/{pid}/jobs/{id}/scan/page/{n}  page n's picture, sealed beside the preview, while it waits
"""
import json
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from . import crypto, db as dbm, importers as registry, jobs, labmap, main
from .main import _client_ip, get_db, need, user
from .said import Coded

router = APIRouter()


class StartImport(BaseModel):
    importer: Optional[str] = None   # a NAME, to read the upload as that format instead of detecting it


@router.post("/api/profiles/{pid}/uploads/{upload_id}/import", status_code=202)
def start_import(pid: int, upload_id: str, request: Request, body: Optional[StartImport] = None,
                 s=Depends(user), db=Depends(get_db)):
    """Queue an import of the upload. Returns {"id": job id}; GET .../jobs/{id} says how it goes. Asking again while
    it's queued or running returns the same job; an upload already imported isn't imported twice."""
    need(db, s, pid, "editor")
    if not jobs.upload_exists(db, pid, upload_id):
        raise HTTPException(404, "No such upload.")
    upload_id = int(upload_id)
    name = (body.importer or "").strip() if body else ""
    if name and not registry.get(name):
        raise HTTPException(400, f"There's no importer called {name[:40]!r}.")
    for jid, state in jobs.for_upload(db, pid, upload_id):
        if state in ("queued", "running", "preview"):
            return {"id": jid}
        if state == "done":
            raise HTTPException(409, "This upload has been imported already.")
    with dbm.transaction(db):   # the person's access asked again under the write lock, as for every write
        return {"id": jobs.submit(db, pid, upload_id, s["id"], name or None, _client_ip(request))}


@router.get("/api/profiles/{pid}/jobs")
def list_jobs(pid: int, state: Optional[str] = None, s=Depends(user), db=Depends(get_db)):
    """The profile's recent imports, newest first; with a state, every one in it (Sources' "Waiting for you" asks for
    state=preview: the imports left open to save or cancel, #283)."""
    need(db, s, pid, "editor")
    if state is not None and state not in jobs.STATES:
        raise HTTPException(400, "No such state.")
    return jobs.recent(db, pid, state=state)


@router.get("/api/profiles/{pid}/jobs/{jid}")
def get_job(pid: int, jid: int, s=Depends(user), db=Depends(get_db)):
    """state, stage, importer, counts by kind, the date range, warnings and the message (when it failed)."""
    need(db, s, pid, "editor")
    j = jobs.get(db, pid, jid, s["id"])   # (the cycle records saved, to who saved them: #534)
    if not j:
        raise HTTPException(404, "No such import.")
    return j


class UnitPick(BaseModel):
    choice: Literal["apart", "alias", "other", "together"]
    target: Optional[str] = Field(None, max_length=labmap.NAME_MAX)


class Confirm(BaseModel):
    keep: List[str] = []   # duplicates to save anyway, by the refs the preview lists them with
    labs: Dict[str, Optional[str]] = {}   # lab series the preview listed: the series to put each in (labmap.py)
    units: Dict[str, UnitPick] = {}   # unit questions the preview asked (unitreview.py)
    same: List[str] = []   # possible matches from other sources (crossmatch.py) confirmed as the same result


@router.post("/api/profiles/{pid}/jobs/{jid}/confirm", status_code=202)
def confirm_job(pid: int, jid: int, request: Request, body: Optional[Confirm] = None, s=Depends(user), db=Depends(get_db)):
    """Save a previewed import, skipping the duplicates except those in keep. It saves in the background: poll
    GET .../jobs/{id} until it's done."""
    need(db, s, pid, "editor")
    try:
        jobs.confirm(db, pid, jid, s["id"], body.keep if body else None, _client_ip(request), body.labs if body else None,
                     body.same if body else None,
                     units={k: v.model_dump(exclude_none=True) for k, v in body.units.items()} if body else None)
    except jobs.Refused as e:
        raise HTTPException(e.status, str(e)) from None
    return {"id": jid}


class Reread(BaseModel):
    money_out: Dict[str, str] = {}   # a payments spreadsheet's files its review listed: "negative" or "positive" (#1199)
    choose: Any = None   # (#1164) a payments file chosen from, read again with what's chosen (checked against what it offered)
    columns: Any = None   # (#1383) a lab spreadsheet's {file: {index: field}} (checked via csvmap.check_columns)
    match_again: bool = False   # (#1383) re-enter column matching with previous choices preselected
    dates: Dict[str, Dict[str, str]] = {}   # (#2032) {file: {separator: "month first" or "day first"}}, as its review asked


@router.post("/api/profiles/{pid}/jobs/{jid}/reread", status_code=202)
def reread_job(pid: int, jid: int, request: Request, body: Reread, s=Depends(user), db=Depends(get_db)):
    """Read a previewed spreadsheet again with how its dates read, as its review asked; a payments spreadsheet with the sign for money paid out its review offered to flip, or a
    payments file chosen from, with the categories, accounts and words chosen, or an unrecognised lab spreadsheet with
    matched columns (400 for any its review didn't offer).
    It's read in the background: poll GET .../jobs/{id} until it's waiting in preview again."""
    need(db, s, pid, "editor")
    try:
        jobs.reread(db, pid, jid, body.money_out, _client_ip(request), body.choose, s, body.columns, body.match_again, body.dates)
    except jobs.Refused as e:
        raise HTTPException(e.status, str(e)) from None
    return {"id": jid}


@router.post("/api/profiles/{pid}/jobs/{jid}/discard")
def discard_job(pid: int, jid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    """Cancel a previewed import: nothing is saved, and the preview and the upload are removed."""
    need(db, s, pid, "editor")
    try:
        jobs.discard(db, pid, jid, s, _client_ip(request))
    except jobs.Refused as e:
        raise HTTPException(e.status, str(e)) from None
    return {"ok": True}


REFS = 2 * registry.MAX_SCAN_ITEMS   # (ruling P5) refs in one decision, all parts together
Ref = Annotated[str, StringConstraints(max_length=40)]
Typed = Annotated[str, StringConstraints(max_length=2000)]   # a typed field (jobs._typed checks each by its kind)
Fields = Dict[Ref, Union[Typed, Annotated[Dict[Ref, Typed], Field(max_length=50)]]]   # (a header's dates are one more level)


class ScanDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: List[Ref] = Field([], max_length=REFS)
    change: Dict[Ref, Annotated[Fields, Field(max_length=10)]] = Field({}, max_length=REFS)
    leave: List[Ref] = Field([], max_length=REFS)
    add: Dict[Ref, Annotated[Fields, Field(max_length=10)]] = Field({}, max_length=REFS)
    undo: List[Ref] = Field([], max_length=REFS)

    @model_validator(mode="after")
    def _in_all(self):
        if len(self.confirm) + len(self.change) + len(self.leave) + len(self.add) + len(self.undo) > REFS:
            raise ValueError("Too many values decided at once.")
        return self


@router.post("/api/profiles/{pid}/jobs/{jid}/scan")
def decide_scan(pid: int, jid: int, body: ScanDecision, s=Depends(user), db=Depends(get_db)):
    """(#1672) Decisions on a scanned read's values (confirm, change, leave, add, undo; the header is "h1") applied
    while it waits in its review (jobs.decide); answers the job. Refused with the reason's own status, 400 for a
    decision it doesn't take, 409 unless it waits in its review and is a scanned read's; with a code where the page acts on it (said.CODES)."""
    need(db, s, pid, "editor")
    try:
        return jobs.decide(db, pid, jid, s["id"], body.model_dump())
    except jobs.Refused as e:
        if e.code:
            raise Coded(e.status, str(e), e.code, e.field) from None
        raise HTTPException(e.status, str(e)) from None


def _picture_type(data):
    """A page picture's media type, from its own bytes (ruling P3): PNG or JPEG, else None."""
    return "image/png" if data.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg" if data.startswith(b"\xff\xd8") else None


@router.get("/api/profiles/{pid}/jobs/{jid}/scan/page/{n}")
def scan_page(pid: int, jid: int, n: int, s=Depends(user), db=Depends(get_db)):
    """(#1672) Page n's picture of a scanned read, unsealed here and never kept by a browser, while the read waits in
    its review. 404 for no such job here or a page it holds no picture of, 409 unless it waits in its review and is
    a scanned read's."""
    need(db, s, pid, "editor")
    r = db.execute("SELECT importer, state, summary FROM jobs WHERE id=? AND profile_id=?", (jid, pid)).fetchone()
    if not r:
        raise HTTPException(404, "No such import.")
    if r["state"] != "preview":
        raise HTTPException(409, "This import isn't waiting to be checked.")
    mod = registry.get(r["importer"]) if r["importer"] else None
    if not getattr(mod, "READS_SCAN", False):
        raise HTTPException(409, jobs.NOT_A_SCAN)
    scan = (json.loads(crypto.dec(r["summary"])) if r["summary"] else {}).get("scan")
    pages = scan.get("pages") if isinstance(scan, dict) else None
    if not any(isinstance(p, dict) and p.get("n") == n and p.get("picture") is True for p in pages or ()):
        raise HTTPException(404, "No picture of this page.")
    try:
        data = crypto.read_file(jobs.page_path(pid, jid, n))
    except FileNotFoundError:
        raise HTTPException(404, "No picture of this page.") from None
    kind = _picture_type(data)
    if not kind:
        raise HTTPException(404, "No picture of this page.")
    return Response(data, media_type=kind, headers={"Cache-Control": "no-store", "Content-Security-Policy": main.DOC_CSP,
                                                    "X-Content-Type-Options": "nosniff"})

