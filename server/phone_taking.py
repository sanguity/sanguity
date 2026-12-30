"""Stopped taking and Started again for a medication that came from a file, on the phone (routes_phone_meds.py): what its page offers, the
two saved, and their undo in Changes (phone_more.py). The rules are the web page's two buttons' (www/js/medmine.js, medications.mark_stopped and
started_again); here is what only the phone has:

- One of their own has none of it: its form has the day it stopped (phone_own.py). Nor has one with pharmacy fills alone, as nothing lists it.
- A refusal names the field it's about, with days as the person's are written. A page that's out of date is refused, but for the very same saved
  already: sent again, its answer lost, it's answered as saved.
- Whatever schedule it has stops, or runs again, with it, and the answer says so (phone_lines.told).
- What was there before each is noted in the entry, as BACK, so its undo gives back that: a stop planned before too. The last alone is listed in
  Changes and undone; then the one before it is. One that an export brought, or a server made, has no such note: a start goes, a stop is taken away.
  A note says which state it's of, and counts for no other. None is in an export.
"""
import datetime, hashlib, json, re

from . import activity, bidi, calendar, crypto, db as dbm, med_reminders, medications, phone_lines, phone_meds, phone_own, phone_type, phone_undo, plainwords, settings, stale

BACK = "back"   # in a change's body: a note for each of the last STEPS, the latest last: {"of": _print of what it had once that was saved, "was": what it had of TAKING
                # before, but for "again", with "marked"; "n": how many of its times started again are as they were, "rest": those after them, as they were}
STEPS = 20
STOP, AGAIN = "stop", "again"
WAYS = {STOP: {"button": "Stopped taking", "label": "The day it stopped", "save": "Mark as stopped"},
        AGAIN: {"button": "Started again", "label": "The day it started again", "save": "Mark as started again"}}
WHY = "Why it stopped (optional)"
NO_DAY, NOT_A_DAY = "Give the day.", "That day doesn't exist."
FAR = "That day is more than a year away. Check the year."
LONG = f"The reason is too long (at most {medications.FIELD_MAX['reason']} characters)."
DAMAGED = "This medication's change is damaged and can't be read, so nothing was changed."
GONE = "This isn't among your changes any more."
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_AT = re.compile(r"([0-9]{1,18})\.([0-9a-f]{20})")


def _refuse(status, said, field=None):
    return phone_meds.Refused(status, said, field=field)


def _real(day):
    try:
        return bool(_DAY.fullmatch(day)) and bool(datetime.date.fromisoformat(day))
    except (TypeError, ValueError):
        return False


def _can(m, today):
    """(STOP or AGAIN, the first day it can be, that day in words before the day itself), or None: what can be said of medication m's taking."""
    spans = m.get("spans") or []
    if medications.is_own(m["key"]) or not spans:
        return None
    last = medications.lead(spans)
    if medications.current(m, today):
        got = STOP, max([last["from"], *(s["from"] for s in spans if s["from"] <= today and medications.runs(s, today))]), "It was taken from"
    else:
        got = AGAIN, m.get("stop") or last.get("to") or last["from"], "It stopped on" if m.get("stop") else "It was last listed on"
    return None if got[1] > calendar.LAST_DAY.isoformat() else got


def _last(first, today):
    """The last day it can be: a year from today, or from the first where that's later."""
    return min(medications._shift(max(first, today), 366), calendar.LAST_DAY.isoformat())


def _ends(b, m, day=None):
    """What a stop does to the schedule medication m runs on: on day, or on whichever is chosen (None), as a line may have an end of its own before that."""
    runs = [(r, x["state"]) for r in b.lines_of(m, paused=True) if (x := phone_meds._line(b, m, r))["state"] != "ended"]
    runs = [(r, state) for r, state in runs if not (day and r.get("until") and r["until"] < day)]
    if not runs:
        return ""
    most = " at the latest" if not day and any(r.get("until") for r, _ in runs) else ""
    return f" Its schedule ends that day{most}{', and its reminders stop' if any(state == 'remind' for _, state in runs) else ''}."


def form(db, pid, b, m):
    """The "taking" of the page of medication m of the book b (phone_meds._Book), or None."""
    can = _can(m, b.iso)
    if can is None:
        return None
    which, first, _ = can
    if which == STOP:
        under = "Its history is kept." + _ends(b, m)
    else:
        by = max(first, b.iso)   # (the day it offers)
        asleep = any(med_reminders.ends(r, m)[1] == "stopped" and (r.get("until") or by) >= by for r in b.lines_of(m))
        under = "The time before is kept." + (" A schedule that ended with it goes on from that day." if asleep else "")
    way = WAYS[which]
    return {"can": which, "button": way["button"], "under": under,
            "day": {"label": way["label"], "first": first if _real(first) and not plainwords.no_day(first) else None, "value": max(first, b.iso), "last": _last(first, b.iso)},
            "why": {"label": WHY, "most": medications.FIELD_MAX["reason"]} if which == STOP else None, "save": way["save"],
            "was": medications.change_rev(db, pid, m["key"])}


# ---------------------------------------------------------------- saved

def _said(dates, called, which, day):
    return f"Marked {bidi.quoted(called)} as {'stopped' if which == STOP else 'started again'} on {dates.on(day)}"


def _print(body):
    """What tells one state of a change's TAKING from another."""
    return hashlib.sha256(json.dumps(medications._taking(body), sort_keys=True).encode()).hexdigest()[:20]


def _is(body, which, day, why):
    """Whether that is what was saved last."""
    last = (body.get("again") or [None])[-1]
    if which == AGAIN:
        return bool(last) and (last["from"], last["to"]) == (day, "")
    return ((last["to"], last["reason"]) if last else (body.get("stop"), body.get("reason") or "")) == (day, why)


def _sent(sent):
    """(which, the day, why, the page's version) of what was sent, each what it says it is."""
    sent = sent if isinstance(sent, dict) else {}
    which, day, was = (sent.get(k) if isinstance(sent.get(k), str) else "" for k in ("can", "day", "was"))
    if which not in WAYS or not isinstance(sent.get("was"), str):
        raise _refuse(400, phone_type.UNREAD)
    try:
        why = phone_type._text({"reason": sent.get("why")}, "reason") if which == STOP else ""
    except phone_type.Refused as e:
        raise _refuse(400, e.detail, "why") from None
    if not _DAY.fullmatch(day):
        raise _refuse(400, NO_DAY, "day")
    if not _real(day):
        raise _refuse(400, NOT_A_DAY, "day")
    if len(why) > medications.FIELD_MAX["reason"]:
        raise _refuse(400, LONG, "why")
    return which, day, why, was


def _now(db, pid, name):
    """The medication the phone names (phone_meds.ref) as the records have it in this transaction; Refused for none, or one of their own."""
    m = next((x for x in medications.of_records(db, pid, hidden=False) if x.get("key") and phone_meds.ref(x["key"]) == name), None)
    if m is None or medications.is_own(m["key"]):
        raise _refuse(404, phone_meds.NO_MED)
    return m


def save(db, pid, s, ip, name, sent):
    """The medication of a file that the phone names, marked as stopped or as started again: the answer, or Refused and nothing is changed."""
    which, day, why, was = _sent(sent)
    b, notes = phone_meds._Book(db, pid, s["id"]), []
    with dbm.transaction(db):
        m = _now(db, pid, name)
        (_, body), rev = medications.of_key(db, pid, m["key"]), medications.change_rev(db, pid, m["key"])
        can = _can(m, b.iso)
        if rev != was or can is None or can[0] != which:
            if not _is(body or {}, which, day, why):
                raise _refuse(409, phone_own.CHANGED)
        else:
            if day < can[1]:
                raise _refuse(400, f"{can[2]} {b.dates.on(can[1])}: give that day or a later one.", "day")
            if day < calendar.FIRST_DAY.isoformat():
                raise _refuse(400, phone_type.NOT_A_DAY, "day")
            if day > _last(can[1], b.iso):
                raise _refuse(400, FAR, "day")
            before, had = phone_undo.hanging(db, pid), body or {}
            try:
                if which == STOP:
                    medications.mark_stopped(db, pid, s, m["key"], day, why, zone=b.dates.zone)
                else:
                    medications.started_again(db, pid, s, m["key"], day)
            except medications.EntryError as e:   # (its days are written as they're kept: one that this machine's day alone refuses)
                raise _refuse(409, phone_own.CHANGED) if re.search(r"\d{4}-", str(e)) or "already" in str(e) else _refuse(400, str(e)) from None
            eid, body = medications.of_key(db, pid, m["key"])
            again, now = had.get("again") or [], body.get("again") or []
            n = next((i for i, (x, y) in enumerate(zip(again, now)) if x != y), min(len(again), len(now)))
            note = {"of": _print(body), "was": {k: had[k] for k in ("stop", "reason", "status", "marked") if k in had}, "n": n, "rest": again[n:]}
            medications._save(db, pid, s, {**body, BACK: [*_notes(had), note][-STEPS:]}, eid)
            activity.log(db, "medication", s, pid, medications.log_detail(f"taking.{which}"), ip)
            notes = phone_lines.told(db, pid, before, "own", own=(m["key"],))[0]
    said = _said(b.dates, phone_meds.called(m), which, day) + "."
    if which == STOP and day > b.iso:
        said += _ends(b, m, day)
    b = phone_meds._Book(db, pid, s["id"])
    if which == AGAIN and (m := b.med(name)) and any(phone_meds.asleep(b, m, r) and not (r["paused"] and any(n for n, _ in notes)) for r in b.lines_of(m, paused=True)):   # (what's paused by this, the notes say)
        said += " Its schedule stays off until you turn it on."
    return {"page": name, "done_said": said, **({"notes": phone_lines.listed(notes)} if notes else {}), **phone_meds._today(b)}


# ---------------------------------------------------------------- in Changes, and undone

def _last_one(body):
    """(STOP or AGAIN, its day, why it stopped) of the last that a change's body has, or None."""
    if not isinstance(body, dict) or body.get("own") or not isinstance(body.get("key"), str):
        return None
    again = body.get("again")
    if again:
        last = again[-1] if isinstance(again, list) and isinstance(again[-1], dict) else {}
        got = (STOP, last.get("to"), last.get("reason")) if last.get("to") else (AGAIN, last.get("from"), "")
    else:
        got = STOP, body.get("stop"), body.get("reason")
    return got if _real(got[1]) else None


def _notes(body):
    """body's BACK, where its last is of the state it has; else none of it."""
    notes = body.get(BACK)
    return notes if isinstance(notes, list) and notes and isinstance(notes[-1], dict) and notes[-1].get("of") == _print(body) and isinstance(notes[-1].get("rest"), list) else []


def _back(body):
    """body as it was before its last (_last_one's): by the last of its _notes, else what's left without it."""
    out, notes, again = {k: v for k, v in body.items() if k not in (*medications.TAKING, "marked", BACK)}, _notes(body), body.get("again") or []
    if notes:
        note = notes[-1]
        some = [*again[:note["n"]], *note["rest"]]
        return {**out, **note["was"], **({"again": some} if some else {}), **({BACK: notes[:-1]} if notes[1:] else {})}
    if not again:
        return out
    some = [*again[:-1], {**again[-1], "to": "", "reason": ""}] if again[-1].get("to") else again[:-1]
    return {**out, **{k: body[k] for k in ("stop", "reason", "status") if k in body}, **({"again": some} if some else {})}


def changed(db, pid):
    """[(when, the entry's id, its row)] of the changes to a file's medications that are such a one; for rows()."""
    out = []
    for r in db.execute("SELECT id, body, created_by, created, changed_by, changed FROM med_entries WHERE profile_id=? ORDER BY id", (pid,)).fetchall():
        try:
            body = json.loads(crypto.dec(r["body"]))
        except phone_own.BROKEN:   # (told by phone_more._seen)
            continue
        at = r["changed"] or r["created"]
        if _last_one(body) and isinstance(at, int):
            out.append((at, r["id"], (r, body)))
    return out


def row(names, dates, today, entry, came):
    """One of changed()'s as Changes lists it, but for its "day". names: {a medication's key: it}; came: what's said of one an export brought."""
    r, body = entry
    (which, day, why), m = _last_one(body), names.get(body["key"])
    called = phone_meds.called(m) if m else plainwords.line(body.get("name") if isinstance(body.get("name"), str) else "") or plainwords.line(body["key"])
    was = _last_one(_back(body))
    if m is None:
        again = "Undo takes this off the list."
    elif which == AGAIN:
        again = "Undo lists it as stopped again."
    elif was and was[0] == STOP and was[1] > today:
        again = f"Undo puts back the day it was to stop, {dates.on(was[1])}."
    elif day <= today and medications.current(m, today):   # (a file lists it since)
        again = "Undo takes that stop away."
    else:
        again = "Undo takes that day away, so it's taken on." if day > today else "Undo lists it as taken again."
    under = ["Medication", why and isinstance(why, str) and f"Why it stopped: {plainwords.line(why)}", came if (r["changed_by"] if r["changed"] else r["created_by"]) is None else None,
             None if m else "It isn't among your medications now", "The medication is hidden" if m and m.get("hidden") else None]
    return {"id": f"taking-{r['id']}", "said": _said(dates, called, which, day),
            "under": " · ".join(filter(None, under)), "undo": {"kind": "taking", "id": f"{r['id']}.{stale.rev(r)}"}, "again": again}


def undo(db, pid, s, ip, which):
    """The last stop or start of the entry that Changes named taken back: {"ok", "notes"?}, or Refused and nothing is changed."""
    at = _AT.fullmatch(which)
    if not at:
        raise _refuse(404, GONE)
    with dbm.transaction(db):
        r = db.execute("SELECT id, body, changed FROM med_entries WHERE id=? AND profile_id=?", (int(at[1]), pid)).fetchone()
        try:
            body = json.loads(crypto.dec(r["body"])) if r else None
        except phone_own.BROKEN:
            raise _refuse(409, DAMAGED) from None
        if not _last_one(body):
            raise _refuse(404, GONE)
        if stale.rev(r) != at[2]:
            raise _refuse(409, phone_own.CHANGED)
        before = phone_undo.hanging(db, pid)
        medications._keep(db, pid, s, body["key"], r["id"], _back(body))
        activity.log(db, "medication", s, pid, medications.log_detail("taking.back"), ip)
        notes = phone_lines.told(db, pid, before, "own", own=(body["key"],))[0]
    return {"ok": True, **({"notes": phone_lines.listed(notes)} if notes else {})}
