"""A medication of one's own on the phone: added, changed and removed, and what its page says of that (routes_phone_own.py,
routes_phone_meds.py). It's checked and kept as a server's is (medications.check, routes_meds.py); here is what only the phone has:

- page(): the entry's fields as its form shows them, its version, and either what removing it asks or why it can't be removed.
- A refusal names the field it's about. One changed since it was opened is refused, but for the very fields saved already: sent
  again, its answer lost, it's answered as saved (once.py keeps only what's added).
- Removing it takes its schedule and its supply settings along, so nothing rings for a medication that isn't there, and its links
  to documents, which stay. It's refused where doses of it are logged or a journal entry is linked to it, which would be left on
  nothing. One a file brought is removed as any other: its import's undo passes over what's gone, and the file added again
  brings it again.
- A change that ends its schedule, or starts it again, says so in the answer: "notes", as a correction's (phone_lines.told).
- The journal's entries, linked by name, go along to a new name, but not where another medication has the old one.

What hangs on it but can't be read is passed over: whose it is isn't known.
"""
import json

from fastapi import HTTPException

from . import activity, crypto, db as dbm, doccat, med_log, med_reminders, medications, phone_lines, phone_meds, phone_type, phone_undo, records, routes_meds, settings, stale

FIELDS = tuple(k for k in medications.FIELDS if k != "status")   # its form's (a status comes only from a server's page or a file)
GONE = "No such medication of your own."   # routes_meds'
CHANGED = "This was changed since you opened it. Open it again, then make your change."
DAMAGED = "This medication is damaged and can't be read, so nothing was changed."
DOSED = "Doses of it are logged, so it stays."
IN_JOURNAL = "Your journal has an entry linked to it, so it stays."
END_IT = " To end it, choose Change and give the day it stopped."
PAUSE = " To stop its reminders, pause or remove its schedule."
BROKEN = (crypto.KeyError_, ValueError, TypeError, AttributeError, LookupError)   # what reading a damaged row raises


class Refused(Exception):
    def __init__(self, status, said, field=None):
        super().__init__(said)
        self.status, self.said, self.field = status, said, field


# ---------------------------------------------------------------- what's saved

def _entry(db, pid, eid):
    """(its row, its body) of the profile's own entry eid; 404 for none, 409 for one that can't be read."""
    r = db.execute("SELECT id, body, changed FROM med_entries WHERE id=? AND profile_id=?", (eid, pid)).fetchone()
    try:
        b = json.loads(crypto.dec(r["body"])) if r else {}
        own = b.get("own") and isinstance(b["key"], str)
    except BROKEN:
        raise Refused(409, DAMAGED) from None
    if not own:
        raise Refused(404, GONE)
    return r, b


def _of(db, pid, table, field, value):
    """The ids of the profile's rows in table that hang on a medication: whose field is value. Read from the table itself:
    a wrong index could hide a logged dose."""
    out = []
    for i, body in db.execute(f"SELECT id, body FROM {table} NOT INDEXED WHERE profile_id=? ORDER BY id", (pid,)).fetchall():
        try:
            if json.loads(crypto.dec(body)).get(field) == value:
                out.append(i)
        except BROKEN:
            pass
    return out


def _in_journal(db, pid, b):
    """Whether the journal has an entry linked to b: by its name, where no other medication has that. Asked before anything is written
    (it reads the records served)."""
    return bool(b.get("name") and _of(db, pid, "journal", "med", b["name"]) and b["name"] not in [n for k, n in med_log.medications(db, pid).items() if k != b["key"]])


def _kept(db, pid, uid, b):
    """Why entry b can't be removed, or None."""
    why = DOSED if _of(db, pid, "med_doses", "med", b["key"]) else IN_JOURNAL if _in_journal(db, pid, b) else None
    if why and medications.current(_med(b), settings.local_now(db, uid).date().isoformat()) and not b.get("again"):   # (one started again isn't ended by its stop: PAUSE)
        why += END_IT
    return why


def _med(b):
    """Entry b as the medication it's shown as."""
    m, = medications.with_entries([], [b])[0]
    return m


def _rings(db, uid, r, b):
    """Whether a line of the entry b reminds, now or later."""
    if not r["on"] or r["paused"] or r["asneeded"]:
        return False
    end, why = med_reminders.ends(r, _med(b))
    return why != "stopped" and not (end and end < settings.local_now(db, uid).date().isoformat())


def _asks(db, pid, uid, r, b):
    """What removing it asks: what goes with it, and what stays."""
    lines, supply = _of(db, pid, "med_reminders", "med", b["key"]), _of(db, pid, "med_supply", "med", b["key"])
    what = " and ".join([*(["schedule"] if lines else []), *(["supply settings"] if supply else [])])
    rings = lines and any(_rings(db, uid, x, b) for x in med_reminders.listing(db, pid, lines))
    n = len(doccat.links_to(db, pid, {"type": "med", "id": r["id"]}))
    said = ["It goes from your medications."]
    if what:
        said.append(f"Its {what} {'go' if supply else 'goes'} too{', and its reminders stop' if rings else ''}.")
    if n:
        said.append("The document linked to it stays." if n == 1 else f"The {n:,} documents linked to it stay.")
    return " ".join(said)


def page(db, pid, uid, name):
    """The "own" of the page of the medication the phone names (phone_meds.ref), or None where it isn't an entry of one's own."""
    for i, in db.execute("SELECT id FROM med_entries WHERE profile_id=? ORDER BY id", (pid,)).fetchall():
        try:
            r, b = _entry(db, pid, i)
        except Refused:
            continue
        if phone_meds.ref(b["key"]) == name:
            why = _kept(db, pid, uid, b)
            return {"id": i, "fields": {k: b.get(k) or "" for k in FIELDS}, "was": stale.rev(r),
                    "remove": {"asks": None if why else _asks(db, pid, uid, r, b), "refused": why}}
    return None


# ---------------------------------------------------------------- a change

def _read(db, uid, sent, b=None):
    """What was sent as routes_meds takes it, each field checked so a refusal names it. b: the entry it changes."""
    try:
        out = phone_type.own_medication(db, uid, sent, (b or {}).get("start"))
    except phone_type.Refused as e:
        raise Refused(e.status, e.detail, "start" if e.detail in (phone_type.START_OLD, phone_type.START_FAR) else None) from None
    if b and "status" not in out and out.get("stop", "") == (b.get("stop") or ""):
        out["status"] = b.get("status") or ""   # (the form hasn't one: kept, but where the stop it may speak of is another now)
    fields = {k: out[k] for k in medications.FIELDS if k in out}
    for some, own, field in [*(({k: v}, False, k) for k, v in fields.items()), ({"name": fields.get("name", "")}, False, "name"),
                             ({"name": "-", "start": fields.get("start", "")}, True, "start"), (fields, True, "stop")]:
        try:
            medications.check(some, own)
        except medications.EntryError as e:
            raise Refused(400, str(e), field if field in FIELDS else None) from None
    try:
        return routes_meds.MedFields.model_validate(out)
    except ValueError:   # (pydantic's)
        raise Refused(400, phone_type.UNREAD) from None


def _answer(b, eid):
    return {"id": eid, "page": phone_meds.ref(b["key"])}


def add(db, pid, s, request, sent):
    body = _read(db, s["id"], sent)
    try:
        eid = json.loads(routes_meds.add_own(pid, body, request, s, db).body)["id"]
    except HTTPException as e:
        if e.status_code != 400:
            raise
        raise Refused(400, e.detail) from None
    return _answer(_entry(db, pid, eid)[1], eid)


def change(db, pid, s, ip, eid, sent):
    with dbm.transaction(db):
        r, b = _entry(db, pid, eid)
        body = _read(db, s["id"], sent, b)
        fields = medications.check(body.model_dump(include=set(medications.FIELDS)), True)
        if body.was != stale.rev(r):
            if any((b.get(k) or "") != fields.get(k, "") for k in FIELDS):
                raise Refused(409, CHANGED)
            return _answer(b, eid)
        follow, was = fields["name"] != b.get("name") and _in_journal(db, pid, b), phone_undo.hanging(db, pid)
        try:
            medications.change_own(db, pid, s, eid, fields, follow)
        except medications.EntryError as e:   # (each field is right by itself: a stop after it was started again)
            raise Refused(400, str(e) + PAUSE, "stop") from None
        activity.log(db, "medication", s, pid, medications.log_detail("own.change"), ip)
        notes = phone_lines.told(db, pid, was, "own", own=(b["key"],))[0]
    return {**_answer(b, eid), **({"notes": phone_lines.listed(notes)} if notes else {})}


def remove(db, pid, s, ip, eid):
    """The entry gone, with what hangs on it by its key alone; or Refused, and nothing is."""
    with dbm.transaction(db):
        r, b = _entry(db, pid, eid)
        if why := _kept(db, pid, s["id"], b):
            raise Refused(409, why)
        for i in _of(db, pid, "med_reminders", "med", b["key"]):
            med_reminders.remove(db, pid, i)
            activity.log(db, "medication", s, pid, med_reminders.log_detail("reminder.delete"), ip)
        for i in _of(db, pid, "med_supply", "med", b["key"]):
            db.execute("DELETE FROM med_supply WHERE id=? AND profile_id=?", (i, pid))
        medications.remove_own(db, pid, eid)
        activity.log(db, "medication", s, pid, medications.log_detail("own.delete"), ip)
        records._bump(db, pid)
    return {}
