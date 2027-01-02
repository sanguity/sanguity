"""Medication schedules and their reminders (#1094, #162, med_reminders.py): list, set, change, turn Remind me on or off
and remove a profile's schedule lines (still "reminders" in the API and the records). Viewers read them (the records
the page loads list them too, as "reminders"); owners and editors set them. The calendar feed (routes_calendar.py)
lists those with Remind me on. The medication log (#235, med_log.py): list, log, correct and remove doses,
the same way ("doses" in the records). The CSRF check in main.guard covers each change like every other, and each goes
in the profile's activity log as "medication" (what was done, how many times a day or the dose's status, never the
medication or a note). Each change's reply carries what it changed (#271), as the records list it, so the records page
updates in place: "reminders" or "doses", the one added or changed; "removed", the id of one removed. Its X-Records-Rev
header is the records' revision after it (records.stamp, #405). A medication's supply numbers for refill running low
(#1667, med_supply.py) are read and set the same way, in the section at the end."""
import os
from datetime import timedelta
from typing import List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt

from . import activity, config, db as dbm, doccat, med_log, med_reminders as mr, med_supply, medications, records, settings, stale, supply
from .main import _client_ip, get_db, need, user
from .routes_doccat import DocBack, relink, relink_plan

router = APIRouter()


class Amount(BaseModel):
    amount: Optional[float] = None   # above 0; none: no amount
    unit: Optional[str] = None       # "tablets", "ml"


class Reminder(BaseModel):
    """A schedule line (#1094): its times with their amounts, days, from, until, or As needed; on: Remind me."""
    med: str                       # the medication's grouping key (DATA.medications[].key)
    times: List[str] = []          # "HH:MM", 24-hour; one twice for two doses at that time
    amounts: Optional[List[Optional[Amount]]] = None   # one for each time, in the same order; none: no amounts
    days: List[str]                # "mo".."su"; all seven: every day
    start: str                     # YYYY-MM-DD: from
    until: Optional[str] = None    # YYYY-MM-DD, or none
    tz: Optional[str] = None       # an IANA zone; none: the person's own (Settings -> Dates and times), else the server's UTC, or the phone's zone
    asneeded: bool = False         # As needed: no times
    dose: Optional[Amount] = None  # As needed: its usual amount
    on: bool = True                # Remind me: in the calendar feed
    was: Optional[str] = None      # a change (PUT): its version as the page read it (rev, stale.py, #1563; none: refused)


class Switch(BaseModel):
    on: Optional[bool] = None       # Remind me
    paused: Optional[bool] = None   # paused: kept, its doses on no Today and in no count, in no calendar (#1094)


def _zone(db, s, tz):
    if tz:
        return tz
    chosen = settings.effective(db, None, s["id"])["dates.timeZone"][0]
    if chosen or not config.PHONE:
        return chosen or "UTC"
    try:
        return settings.time_zone(os.environ.get("TZ", ""))   # the phone's own, as the app names it
    except settings.SettingError:
        return ""   # times on whatever clock the person has


def _checked(db, pid, s, body, keep_med=None):
    try:
        amounts = None if body.amounts is None else [a.model_dump() if a else None for a in body.amounts]
        return mr.check(db, pid, body.med, body.times, body.days, body.start, body.until, _zone(db, s, body.tz), keep_med,
                        amounts, body.asneeded, body.dose.model_dump() if body.dose else None)
    except mr.ReminderError as x:
        raise HTTPException(400, str(x))


def _today(db, s):
    return settings.local_now(db, s["id"]).date().isoformat()


def _log(db, s, pid, change, request, r=None):
    activity.log(db, "medication", s, pid, mr.log_detail(change, r), _client_ip(request))


@router.get("/api/profiles/{pid}/medications/reminders")
def list_reminders(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return {"reminders": mr.listing(db, pid)}


@router.post("/api/profiles/{pid}/medications/reminders", status_code=201)
def add_reminder(pid: int, body: Reminder, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    r = mr.turned_on(_checked(db, pid, s, body), mr.current(db, pid).get(body.med), None)   # (a new line runs, whatever ended before)
    with dbm.transaction(db):
        rid = mr.add(db, pid, s, r, body.on)
        _log(db, s, pid, "reminder.add", request, r)
    records.stamp(response, db, pid)
    return {"id": rid, "reminder": mr.get(db, pid, rid), "reminders": mr.listing(db, pid, [rid])}


@router.put("/api/profiles/{pid}/medications/reminders/{rid}")
def change_reminder(pid: int, rid: int, body: Reminder, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    was = mr.get(db, pid, rid)
    if was is None:
        raise HTTPException(404, "No such reminder.")
    r = _checked(db, pid, s, body, was.get("med"))
    meds, sent = mr.current(db, pid), med_log.sent(db, pid, mr._zone(was.get("tz")))
    if r["med"] == was.get("med"):
        r.update({k: was[k] for k in mr.KNOWN if was.get(k)})
    r = mr.turned_on(r, meds.get(r["med"]), _today(db, s))
    with dbm.transaction(db):
        stale.check(db, "med_reminders", pid, rid, body.was, mr.REV)   # (#1563) a page read before someone's save: refused
        # the days before keep what the line gave them: a line of their own, listed in the reply after the one changed
        was, today = mr.get(db, pid, rid) or was, mr.today_of(db, s["id"], r["tz"])
        ended = mr.earlier(db, pid, rid, was) if r["med"] == was.get("med") else []   # (#2137) those of changes made before this one
        logged = mr.logged_today(db, pid, was, today, meds, sent, ended)
        try:
            r, sooner = mr.after_kept(r, today, logged, ended)
        except mr.ReminderError as x:
            raise HTTPException(400, str(x))
        later = logged and body.start <= today.isoformat() < r["from"]
        before, r = mr.counted_from(was, r, today, logged)
        tomorrow = bool(later or logged and before and before["until"] == today.isoformat())   # (said by the page: today's dose is logged already)
        on = was["on"] if body.asneeded else body.on   # (As needed is asked for with no Remind me: today's times keep theirs)
        kept = [mr.keep_before(db, pid, rid, s, before, on)] if before else []
        for x, until in sooner:
            if until:
                mr.change(db, pid, x, s, {**mr.body(db, pid, x), "until": until})
            else:
                mr.remove(db, pid, x)
            _log(db, s, pid, "reminder.change" if until else "reminder.delete", request)
        kept += [x for x, until in sooner if until]
        gone = [x for x, until in sooner if not until]
        if mr.change(db, pid, rid, s, r, body.on if r["asneeded"] else on) is None:
            raise HTTPException(404, "No such reminder.")
        _log(db, s, pid, "reminder.change", request, r)
    records.stamp(response, db, pid)
    return {"reminder": mr.get(db, pid, rid), "reminders": mr.listing(db, pid, [rid, *kept]), **({"removed": gone} if gone else {}), **({"tomorrow": True} if tomorrow else {})}


@router.patch("/api/profiles/{pid}/medications/reminders/{rid}")
def switch_reminder(pid: int, rid: int, body: Switch, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    """Turn a line's Remind me on or off, or pause or resume it: paused, it's kept to resume, giving no doses. Turning
    on or resuming one that ended with a listing of its medication has it run again from today (med_reminders.turned_on)."""
    need(db, s, pid, "editor")
    if body.on is None and body.paused is None:
        raise HTTPException(400, "Say on or paused.")
    meds = mr.current(db, pid) if body.on or body.paused is False else {}
    with dbm.transaction(db):
        was = mr.body(db, pid, rid)
        r = mr.turned_on(was, meds.get(was.get("med")), _today(db, s)) if was else None
        if mr.change(db, pid, rid, s, r if r is not was else None, active=body.on, paused=body.paused) is None:
            raise HTTPException(404, "No such reminder.")
        if body.on is not None:
            _log(db, s, pid, "reminder.on" if body.on else "reminder.off", request)
        if body.paused is not None:
            _log(db, s, pid, "reminder.pause" if body.paused else "reminder.resume", request)
    records.stamp(response, db, pid)
    return {"reminder": mr.get(db, pid, rid), "reminders": mr.listing(db, pid, [rid])}


@router.delete("/api/profiles/{pid}/medications/reminders/{rid}")
def remove_reminder(pid: int, rid: int, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        if mr.remove(db, pid, rid) is None:
            raise HTTPException(404, "No such reminder.")
        _log(db, s, pid, "reminder.delete", request)
    records.stamp(response, db, pid)
    return {"ok": True, "removed": [rid]}


# ---------------------------------------------------------------- the medication log (#235)

class Dose(BaseModel):
    med: str                       # the medication's grouping key
    t: str                         # YYYY-MM-DDTHH:MM, the person's own wall-clock time
    status: str                    # taken, late, skipped
    note: Optional[str] = None
    slot: Optional[str] = None     # the scheduled time ("HH:MM") it was logged against, from today's list
    amount: Optional[float] = None   # how much (#1095): from its scheduled time's, or typed
    unit: Optional[str] = None
    asneeded: bool = False         # logged As needed: never one of the schedule's doses
    day: Optional[str] = None      # (#1206) logged from today's list: the day it was drawn for, which t's day must be
    seen: Optional[List[StrictInt]] = Field(None, max_length=1000)   # (#1669) logging one: the ids of the typed doses of med on
                                   # t's day that the page showed, and any of the day before or after it showed
                                   # (#2060); another there is said and nothing added; none sent: not asked
    seen_phone: Optional[List[StrictInt]] = Field(None, max_length=1000)   # with seen: the phone's doses of med that the page
                                   # showed, each by its minute (minutes since 1970); one there that isn't among them is said too
    was: Optional[str] = None      # a correction (PUT): the dose's version as the page read it (rev, stale.py; none sent: not asked)


NEW_DAY = "It's a new day since today's doses were shown: they're shown again, and nothing was logged."


def _dose(db, pid, s, body, keep_med=None, keep_name=None):
    today = settings.local_now(db, s["id"]).date() + timedelta(days=1)   # a day's grace: the browser's zone may be ahead
    if body.day is not None and body.day != body.t[:10]:   # (#1206) a day's list tapped after that day ended
        raise HTTPException(409, NEW_DAY)
    try:
        return med_log.check(db, pid, body.med, body.t, body.status, body.note, body.slot, today, keep_med,
                             {"amount": body.amount, "unit": body.unit}, body.asneeded, keep_name)
    except med_log.DoseError as x:
        raise HTTPException(400, str(x))


@router.get("/api/profiles/{pid}/medications/doses")
def list_doses(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return {"doses": med_log.listing(db, pid)}


@router.post("/api/profiles/{pid}/medications/doses", status_code=201)
def add_dose(pid: int, body: Dose, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    d = _dose(db, pid, s, body)
    zone = med_log.zone_of(db, pid, d, settings.effective(db, None, s["id"])["dates.timeZone"][0] or "")
    if zone:
        d["tz"] = zone
    # the phone's of that day and those beside it, by the person's own clock (not set: not asked, as the page's clock isn't known)
    mine = mr._zone(settings.effective(db, None, s["id"])["dates.timeZone"][0]) if body.seen is not None else None
    known = {*(body.seen or ()), *(-x for x in body.seen_phone or ())}
    sent = med_log.phone_on(db, pid, d["med"], d["t"][:10], mine) if mine else []
    with dbm.transaction(db):
        # (#1669) a dose the page didn't show, another carer's say: "unseen", the ids of those named, tells it from a new
        # day's 409 (_dose), and is what the page knows of when it's pressed again
        if body.seen is not None and (new := med_log.unseen(db, pid, d, known, sent)):
            said, ids = med_log.said_unseen(new, settings.local_now(db, s["id"]).date(), settings.effective(db, None, s["id"])["dates.format"][0] or "")
            return JSONResponse({"detail": said + " If you gave another, log it again.", "said": said, "unseen": ids}, status_code=409)
        did = med_log.add(db, pid, s, d)
        activity.log(db, "medication", s, pid, med_log.log_detail("add", d), _client_ip(request))
    records.stamp(response, db, pid)
    return {"id": did, "doses": med_log.listing(db, pid, [did])}


@router.put("/api/profiles/{pid}/medications/doses/{did}")
def change_dose(pid: int, did: int, body: Dose, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    was = med_log.get(db, pid, did)
    if was is None:
        raise HTTPException(404, "No such dose in the log.")
    d = _dose(db, pid, s, body, was.get("med"), was.get("name"))
    if was.get("tz"):
        d["tz"] = was["tz"]   # (its form gives the time in the zone it was logged in, and says so)
    with dbm.transaction(db):
        if (now := med_log.current_rev(db, pid, did)) is not None:
            stale.same(body.was, now)   # a page read before someone's correction: refused, theirs kept
        if med_log.change(db, pid, did, s, d) is None:
            raise HTTPException(404, "No such dose in the log.")
        activity.log(db, "medication", s, pid, med_log.log_detail("change", d), _client_ip(request))
    records.stamp(response, db, pid)
    return {"ok": True, "doses": med_log.listing(db, pid, [did])}


@router.delete("/api/profiles/{pid}/medications/doses/{did}")
def remove_dose(pid: int, did: int, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        was = med_log.remove(db, pid, did)
        if was is None:
            raise HTTPException(404, "No such dose in the log.")
        activity.log(db, "medication", s, pid, med_log.log_detail("delete", was), _client_ip(request))
    records.stamp(response, db, pid)
    return {"ok": True, "removed": [did]}


# ---------------------------------------------------------------- your own medications, and your changes (#1091)
# medications.py, "your own medications". Viewers read them in the records the page loads (DATA.medications' "own",
# "change" and "listed", DATA.hiddenMeds); owners and editors add, change, remove, hide and show again. A change can
# move a medication anywhere on the page (Current to Past, out of Today), so each reply carries the records whole,
# "records", as an edit's does (records.page_reply, #271), with "key": the medication's. Logged as "medication":
# what was done, never the medication.

class MedFields(BaseModel):
    name: Optional[str] = None
    strength: Optional[str] = None
    dose: Optional[str] = None                 # the dose and instructions: "1 tablet twice a day"
    route: Optional[str] = None
    start: Optional[str] = None                # YYYY-MM-DD
    stop: Optional[str] = None                 # YYYY-MM-DD, or "" for none
    status: Optional[str] = None
    prescriber: Optional[str] = None
    note: Optional[str] = None
    reason: Optional[str] = None               # why it stopped, in the person's words (#1161)
    key: Optional[str] = None                  # an own entry's, its removal undone (POST); the records' (PUT .../listed)
    again: Optional[list] = None               # (#1191) an own entry's times started again, its removal undone (POST); (#1531) a
                                               # change's, Put back as listed undone (PUT .../listed)
    was: Optional[str] = None                  # (#1563) a change (PUT): the version the page read, own.rev or change.rev
                                               # ("" for one of the records not changed yet); none: refused
    links: Optional[List[DocBack]] = Field(None, max_length=doccat.RELINK_MOST)   # (#1897) an own entry's documents, its
                                               # removal undone (POST); read nowhere else


class Taking(BaseModel):
    """(#1161) Stopped taking (day: the day it stopped, reason: the person's words or none, ahead: whether that day is
    still to come where they are, none: by their time zone) or Started again (day)."""
    key: str
    day: str
    reason: Optional[str] = None
    ahead: Optional[StrictBool] = None


class TakingBack(BaseModel):
    """(#1161) Undo of Stopped taking or Started again: "was", the reply's."""
    key: str
    was: dict


class Hidden(BaseModel):
    key: str
    hidden: bool


def _entry_reply(db, pid, reply, status=200):
    """The reply with the records as the page loads them; in phone mode the reply alone (routes_edits.with_records)."""
    if config.PHONE:
        r = Response(records._dumps(reply), status_code=status, media_type="application/json")
        records.stamp(r, db, pid)
        return r
    body, rev = records.page_reply(db, pid, reply)
    return Response(body, status_code=status, media_type="application/json", headers={"X-Records-Rev": rev})


def _fields(body, own):
    try:
        return medications.check(body.model_dump(exclude={"key", "again", "was", "links"}), own)
    except medications.EntryError as x:
        raise HTTPException(400, str(x))


def _listed(db, pid, key):
    was = medications.record_listed(db, pid, key) if isinstance(key, str) and not medications.is_own(key) else None
    if was is None:
        raise HTTPException(404, "No such medication in the records.")
    return was


@router.get("/api/profiles/{pid}/medications/entries")
def list_entries(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return {"entries": medications.listing(db, pid)}


@router.post("/api/profiles/{pid}/medications/own", status_code=201)
def add_own(pid: int, body: MedFields, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    f = _fields(body, True)
    try:
        again = medications.check_again(body.again) if body.key is not None else []   # (#1191) Undo brings them back
        with dbm.transaction(db):
            plan = relink_plan(db, pid, body.links)   # (#1897) a Remove's Undo: read before the add writes
            eid = medications.add_own(db, pid, s, f, body.key, again)
            relink(db, s, pid, {"type": "med", "id": eid}, plan, request)
            activity.log(db, "medication", s, pid, medications.log_detail("own.back" if body.key else "own.add"), _client_ip(request))
    except medications.EntryError as x:
        raise HTTPException(400, str(x))
    return _entry_reply(db, pid, {"id": eid, "key": medications.get(db, pid, eid)["key"]}, 201)


@router.put("/api/profiles/{pid}/medications/own/{eid}")
def change_own(pid: int, eid: int, body: MedFields, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    f = _fields(body, True)
    try:
        with dbm.transaction(db):
            if not (medications.get(db, pid, eid) or {}).get("own"):
                raise HTTPException(404, "No such medication of your own.")
            stale.check(db, "med_entries", pid, eid, body.was)   # (#1563) a page read before someone's save: refused
            was = medications.change_own(db, pid, s, eid, f)
            activity.log(db, "medication", s, pid, medications.log_detail("own.change"), _client_ip(request))
    except medications.EntryError as x:
        raise HTTPException(400, str(x))
    return _entry_reply(db, pid, {"id": eid, "key": was["key"]})


@router.delete("/api/profiles/{pid}/medications/own/{eid}")
def remove_own(pid: int, eid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    """An own entry deleted; the reply says what it was ("removed": its fields and key), for an Undo to add it back,
    and "links" the documents linked to it, [{"doc"}], for that POST to link again (#1897)."""
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        links = doccat.links_to(db, pid, {"type": "med", "id": eid})   # (before remove_own drops them)
        was = medications.remove_own(db, pid, eid)
        if was is None:
            raise HTTPException(404, "No such medication of your own.")
        activity.log(db, "medication", s, pid, medications.log_detail("own.delete"), _client_ip(request))
    return _entry_reply(db, pid, {"removed": {k: v for k, v in was.items() if k != "own"}, "key": was["key"], "links": links})


@router.put("/api/profiles/{pid}/medications/listed")
def change_listed(pid: int, body: MedFields, request: Request, s=Depends(user), db=Depends(get_db)):
    """Your changes to a medication of the records (body.key): every field Edit shows, those as the records say them
    not kept. With none left it's as listed again (Put back as listed). Sent with the change's version its page read
    (body.was, #1563); the reply's "was": the change before, for an Undo."""
    need(db, s, pid, "editor")
    f = _fields(body, False)
    try:
        again = medications.check_again(body.again) if body.again is not None else None   # (#1531) Put back as listed's Undo
        with dbm.transaction(db):
            listed = _listed(db, pid, body.key)
            stale.held(body.was, medications.change_rev(db, pid, body.key))   # (#1563) a page read before someone's save: refused
            before, eid = medications.set_change(db, pid, s, body.key, listed, fields=f, again=again)
            activity.log(db, "medication", s, pid, medications.log_detail("listed.change" if eid else "listed.back"), _client_ip(request))
    except medications.EntryError as x:
        raise HTTPException(400, str(x))
    return _entry_reply(db, pid, {"id": eid, "key": body.key, "was": before})


def _taking(db, pid, s, request, key, what, do):
    try:
        with dbm.transaction(db):
            was = do()
            activity.log(db, "medication", s, pid, medications.log_detail(what), _client_ip(request))
    except LookupError:
        raise HTTPException(404, "No such medication.")
    except medications.EntryError as x:
        raise HTTPException(400, str(x))
    return _entry_reply(db, pid, {"key": key, **({"was": was} if what != "taking.back" else {})})


@router.post("/api/profiles/{pid}/medications/stopped")
def stopped(pid: int, body: Taking, request: Request, s=Depends(user), db=Depends(get_db)):
    """(#1161) Stopped taking: a current medication, your own or the records', marked stopped on body.day with the
    reason given or none; its history kept, its schedule ended there. "was": what Undo puts back."""
    need(db, s, pid, "editor")
    zone = mr._zone(settings.effective(db, None, s["id"])["dates.timeZone"][0])
    return _taking(db, pid, s, request, body.key, "taking.stop",
                   lambda: medications.mark_stopped(db, pid, s, body.key, body.day, body.reason or "", body.ahead, zone))


@router.post("/api/profiles/{pid}/medications/again")
def started_again(pid: int, body: Taking, request: Request, s=Depends(user), db=Depends(get_db)):
    """(#1161) Started again: a stopped medication taken again from body.day, the history before kept."""
    need(db, s, pid, "editor")
    return _taking(db, pid, s, request, body.key, "taking.again", lambda: medications.started_again(db, pid, s, body.key, body.day))


@router.put("/api/profiles/{pid}/medications/taking")
def taking_back(pid: int, body: TakingBack, request: Request, s=Depends(user), db=Depends(get_db)):
    """(#1161) Undo: its stop, reason, status and the times it was started again as they were (body.was)."""
    need(db, s, pid, "editor")
    return _taking(db, pid, s, request, body.key, "taking.back", lambda: medications.put_taking(db, pid, s, body.key, body.was))


@router.put("/api/profiles/{pid}/medications/hidden")
def hide_listed(pid: int, body: Hidden, request: Request, s=Depends(user), db=Depends(get_db)):
    """A medication of the records hidden, its records kept, or shown again (#1093)."""
    need(db, s, pid, "editor")
    with dbm.transaction(db):
        _, eid = medications.set_change(db, pid, s, body.key, _listed(db, pid, body.key), hidden=body.hidden)
        activity.log(db, "medication", s, pid, medications.log_detail("listed.hide" if body.hidden else "listed.show"), _client_ip(request))
    return _entry_reply(db, pid, {"id": eid, "key": body.key})


# ---------------------------------------------------------------- refill running low (#1667, refill 4)
# med_supply.py keeps a medication's own numbers, supply.py counts. Viewers read each current medication's count;
# owners and editors set its numbers and note what's left. The medication is named in the body by its grouping key, as
# every medication write here names it (Reminder.med, Taking.key): never in the path, so no request line carries it.
# Only a current medication's (the records list it, its latest listing open, not hidden): 404 otherwise. Each reply
# carries the medication's row as the records list it ("supply", #271) and its count now ("estimate"), with
# X-Records-Rev (records.stamp, #405). Logged as "medication": which part changed, never the medication, an amount or
# a day.

Number = Optional[Union[StrictInt, StrictFloat]]   # a JSON number as sent, never text or true; its bounds: med_supply


class SupplyQty(BaseModel):
    amount: Number = None           # above 0, at most 100,000
    unit: Optional[str] = None      # "tablets", "ml"


class SupplySet(BaseModel):
    """A medication's own numbers (PUT): each one not given is none, so a field left empty clears it."""
    med: str                        # the medication's grouping key (DATA.medications[].key)
    usual_days: Number = None       # the usual days' supply, 1 to 400
    usual_qty: Optional[SupplyQty] = None   # the usual quantity
    lead: Number = None             # days before the end to say it's running low, 1 to 60; none: the profile's
    remind: StrictBool = False      # Remind me
    off: StrictBool = False         # not counted
    was: Optional[str] = None       # the row's rev as the page read it, "" for none yet (stale.py, #1563; none: refused)


class SupplyCount(BaseModel):
    """What's left of a medication on a day (POST): "I have 12 left"."""
    med: str
    day: str                        # YYYY-MM-DD, no later than today
    amount: Number = None           # 0 to 100,000
    unit: Optional[str] = None      # "tablets", "ml"


class SupplyWas(BaseModel):
    """A count removed (DELETE): its medication and the row's rev as the page read it."""
    med: str
    was: Optional[str] = None


def _supply_med(db, pid, med):
    """The name of the profile's current medication of key med (the kept records' listing, as the count reads it), or
    404."""
    m = mr.current(db, pid).get(med)
    if not m or not m["current"]:
        raise HTTPException(404, med_supply.NO_MED)
    return str(m.get("name") or med)[:med_supply.TEXT_MAX]


def _supply_log(db, s, pid, request, change):
    activity.log(db, "medication", s, pid, {"change": "supply." + change}, _client_ip(request))


def _supply_reply(db, pid, s, med, response, more=None):
    """A write's reply, counted after its commit from the kept records: the medication's row and its count now."""
    records.stamp(response, db, pid)
    today = settings.local_now(db, s["id"]).date()
    return {"supply": [x for x in med_supply.listing(db, pid) if x["med"] == med],
            "estimate": supply.estimate(db, pid, today).get(med), **(more or {})}


@router.get("/api/profiles/{pid}/medications/supply")
def list_supply(pid: int, s=Depends(user), db=Depends(get_db)):
    """Each current medication's count for the person's today (supply.estimate, from the kept records: never put
    together here), the profile's days before (meds.refillLead) and the words a count may show (supply.WORDS).
    Counted on each read: it depends on today and the phone's doses, which don't move the records' revision."""
    need(db, s, pid, "viewer")
    today = settings.local_now(db, s["id"]).date()
    lead = settings.effective(db, pid, None)[supply.LEAD_SETTING][0]
    return {"estimates": list(supply.estimate(db, pid, today, lead=lead).values()), "today": today.isoformat(),
            "lead": lead, "words": supply.WORDS}


@router.put("/api/profiles/{pid}/medications/supply")
def set_supply(pid: int, body: SupplySet, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    """A current medication's own numbers: its usual days' supply and quantity, its days before, Remind me, not
    counted; its counts kept. Logged once for each part that changed; nothing changed, nothing written."""
    need(db, s, pid, "editor")
    name = _supply_med(db, pid, body.med)
    with dbm.transaction(db):
        have = med_supply.find(db, pid, body.med)
        try:
            now = med_supply.with_settings(have and have[1], body.med, name, body.model_dump())
        except med_supply.SupplyError as x:
            raise HTTPException(400, str(x))
        stale.held(body.was, stale.rev(have[0]) if have else stale.NONE)
        done = med_supply.changes(have and have[1], now)
        if done:
            med_supply.put(db, pid, s, now)
        for change in done:
            _supply_log(db, s, pid, request, change)
    return _supply_reply(db, pid, s, body.med, response)


@router.post("/api/profiles/{pid}/medications/supply/counts", status_code=201)
def add_supply_count(pid: int, body: SupplyCount, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    """What's left of a current medication on a day, no later than the person's today (a day's grace: the browser's
    zone may be ahead, as a dose's); the latest 20 kept. Undo of a count removed adds it again the same way."""
    need(db, s, pid, "editor")
    name = _supply_med(db, pid, body.med)
    today = settings.local_now(db, s["id"]).date() + timedelta(days=1)   # a day's grace, as _dose's
    with dbm.transaction(db):
        have = med_supply.find(db, pid, body.med)
        try:
            now = med_supply.with_count(have and have[1], body.med, name, {"day": body.day, "amount": body.amount, "unit": body.unit}, today)
        except med_supply.SupplyError as x:
            raise HTTPException(400, str(x))
        med_supply.put(db, pid, s, now)
        _supply_log(db, s, pid, request, "count.add")
    return _supply_reply(db, pid, s, body.med, response)


@router.delete("/api/profiles/{pid}/medications/supply/counts/{i}")
def remove_supply_count(pid: int, i: int, body: SupplyWas, request: Request, response: Response, s=Depends(user), db=Depends(get_db)):
    """A current medication's count i (its place in the row's counts, oldest first) removed; "removed": the count, for
    Undo."""
    need(db, s, pid, "editor")
    _supply_med(db, pid, body.med)
    with dbm.transaction(db):
        have = med_supply.find(db, pid, body.med)
        if have is None:
            raise HTTPException(404, med_supply.NO_COUNT)
        stale.held(body.was, stale.rev(have[0]))
        out = med_supply.without_count(have[1], i)
        if out is None:
            raise HTTPException(404, med_supply.NO_COUNT)
        med_supply.put(db, pid, s, out[0])
        _supply_log(db, s, pid, request, "count.delete")
    return _supply_reply(db, pid, s, body.med, response, {"removed": out[1]})
