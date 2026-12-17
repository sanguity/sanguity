"""Visit prep (#1668, design 2026-12-11-visit-prep): questions, notes and references for an
upcoming appointment. The appointment's identity (ident); the tables (schema step PREP-1) read as one person sees them
(preps): shared items and that person's own private ones, never another's, whatever their role (_visible, which every
read of the items uses); each prep's appointment upcoming, past or missing; references read live from the records.

The appointment's identity is its source key, else its date, title and place as the import gave them, untrimmed. The
calendar feed hashes it into each event's UID (calendar._uid), so it must never change by a byte. A prep keeps it,
inside its sealed body.

Nothing here reads a clock: today is the caller's (summary.today in the routes)."""
import json
import re

from . import crypto, db as dbm, records, stale, summary

KINDS = ("question", "note", "journal", "result", "followup")
REFS = ("journal", "result", "followup")   # the kinds that point at a record, read live when shown
STATES = ("open", "asked", "not_asked")
GONE = "No longer in the records"   # a reference whose record is gone, kept so the person can remove it
GONE_JOURNAL = "No longer in the journal"
_ITEM_COLS = "id, prep_id, private_to, position, body, created_by, created_name, created, changed_by, changed_name, changed"
_PREP_COLS = "id, body, created_by, created_name, created, changed_by, changed_name, changed"

TEXT_MAX, ANSWER_MAX, ITEMS_MAX, PREPS_MAX = 1000, 2000, 60, 200
NO_PREP = "That visit prep isn't here any more."
NO_ITEM = "That item isn't in this visit prep any more."
NO_APPT = "That appointment isn't among the upcoming ones in the records."
NO_RECORD = "That record isn't in this profile's records."
SAME_APPT = "There's already a visit prep for that appointment."
OWNER_ONLY = "Only an owner can remove a visit prep that holds someone else's shared items."
WRITER_ONLY = "Only the person who wrote it can make it “Only me”."
PREPS_SAID = f"This profile has {PREPS_MAX} visit preps, the most it keeps: remove one you no longer need first."
ITEMS_SAID = f"This visit prep holds {ITEMS_MAX} items, the most it can: remove one first."
KIND_SAID = "That isn't something a visit prep can hold."
REF_SAID = "That isn't a record a visit prep can point to."
STATE_SAID = "An item can be open, asked or not asked."
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


class PrepError(ValueError):
    """Something that can't be saved, in plain words (the routes' 400)."""


class NotHere(Exception):
    """What the request names isn't there, or isn't this person's to see (the routes' 404)."""


class Taken(Exception):
    """Another visit prep has that appointment (the routes' 409)."""


def ident(u):
    """An upcoming item's identity, as the calendar feed has always made it."""
    return "upcoming|" + (u.get("key") or f"{u.get('t')}|{u.get('title')}|{u.get('where')}")


def _seal(obj):
    """A prep's or an item's body, sealed (atrest.FIELDS lists both)."""
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _open(text):
    return json.loads(crypto.dec(text))


def _visible(uid):
    """The one rule of which items a person sees: the shared ones and their own private ones. Never another's, an
    owner's role neither (access to the profile itself is the routes' need). Every read of visit_prep_items uses it."""
    return "(private_to IS NULL OR private_to = ?)", (uid,)


def _items(db, pid, uid):
    """[(row, body)]: the profile's items this person may see, by position, then id. A body that isn't an object (a
    draft step PREP-2 moves in, read from slice 5 on) is passed over."""
    where, args = _visible(uid)
    out = []
    for r in db.execute(f"SELECT {_ITEM_COLS} FROM visit_prep_items WHERE profile_id=? AND {where} ORDER BY position, id",
                        (pid, *args)).fetchall():
        r = dict(zip(_ITEM_COLS.split(", "), r))
        b = _open(r["body"])
        if isinstance(b, dict):
            out.append((r, b))
    return out


def count_items(db, pid, uid):
    """How many of the profile's items this person sees (the diagnostic report's count)."""
    where, args = _visible(uid)
    return db.execute(f"SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=? AND {where}", (pid, *args)).fetchone()[0]


def _item(r, b):
    return {"id": r["id"], "kind": b.get("kind"), "text": b.get("text") or "", "ref": b.get("ref"),
            "state": b.get("state") or "open", "answer": b.get("answer") or "", "followup": b.get("followup"),
            "carried_from": b.get("carried_from"), "private": r["private_to"] is not None, "position": r["position"],
            "by": r["created_name"], "at": r["created"], "changed": r["changed"], "changed_by": r["changed_name"],
            "rev": stale.rev(r)}


def _live(data, today):
    """{ident: upcoming entry}: the records' appointments from today on, as the visit summary lists them (_upcoming)."""
    now, live = today.isoformat(), {}
    for u in data.get("upcoming") or []:
        if isinstance(u, dict) and (d := summary._day(u.get("t"))) and d >= now:
            live.setdefault(ident(u), u)
    return live


def _appt(snapshot, live, today):
    """(the appointment as shown, its status): while it's in today's list, as the list has it now (a keyed one moved
    shows its new day); else as the prep kept it, past once its day is before today, missing otherwise."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    u = live.get(snapshot.get("ident")) if isinstance(snapshot.get("ident"), str) else None
    if u:
        return {"ident": snapshot.get("ident"), "t": u.get("t"),
                **{k: str(u.get(k) or "") for k in ("title", "who", "where")}}, "upcoming"
    shown = {k: snapshot.get(k) for k in ("ident", "t", "title", "who", "where")}
    return shown, "past" if (summary._day(shown["t"]) or "9999") < today.isoformat() else "missing"


def _id(ref):
    """A journal entry's or follow-up's id in a reference, or None (only a whole number is one)."""
    v = ref.get("id") if isinstance(ref, dict) else None
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _resolve(db, pid, uid, data, items):
    """Each reference item given its "target", read live from this profile's records ({...}, or None with "gone" said):
    a journal entry's kind, day, title and severity; a follow-up's text, due day and done; a result's value on that
    day (the newest that day), the report's range and its flag, as the visit summary reads them (#752)."""
    from . import followups, journal, ranges, settings   # (here: followups imports calendar, which imports this module)
    refs = [i for i in items if i["kind"] in REFS]
    if not refs:
        return
    jids = sorted({x for i in refs if i["kind"] == "journal" and (x := _id(i["ref"])) is not None})
    entries = {e["id"]: e for e in journal.listing(db, pid, ids=jids)} if jids else {}
    fids = {x for i in refs if i["kind"] == "followup" and (x := _id(i["ref"])) is not None}
    fus = {f["id"]: f for f in followups.listing(db, pid, ids=fids)} if fids else {}
    series = None
    for i in refs:
        ref, target = i["ref"] if isinstance(i["ref"], dict) else {}, None
        if i["kind"] == "journal":
            if (e := entries.get(_id(ref))):
                target = {"kind": e["kind"], "t": e["t"], "title": e["title"], "severity": e["severity"]}
        elif i["kind"] == "followup":
            if (f := fus.get(_id(ref))):
                target = {"text": f.get("text"), "due": f.get("due"), "done": bool(f.get("done"))}
        else:
            if series is None:
                series = list(summary.each(summary._series(data, ranges.config(settings.merged(db, pid, uid)))))
            name, unit, d = ref.get("name"), ref.get("unit"), ref.get("d")
            pt = next((p for s in series if s["name"] == name and s["unit"] == unit for p in reversed(s["pts"]) if p["d"] == d), None)
            if pt is not None and isinstance(d, str):
                target = {"name": name, "unit": unit, "d": d, "value": summary.value_text(pt), "range": summary.range_text(pt),
                          "flag": summary.out_of_range(pt)}
        i["target"] = target
        if target is None:
            i["gone"] = GONE_JOURNAL if i["kind"] == "journal" else GONE


def preps(db, pid, uid, today):
    """The profile's visit prep as one person (uid) sees it: {"general": {"items"}, "preps": [{id, appt, status, visit,
    done, done_at, by, at, changed, changed_by, rev, items}]}, by the appointment's shown time, then id. Every member sees
    every prep (an appointment's container); items are shared ones and this person's own private ones (_visible).
    today: a date, the caller's."""
    data = records.assemble(db, pid) or {}
    live = _live(data, today)
    out, general = [], []
    by_prep = {}
    for r, b in _items(db, pid, uid):
        (general if r["prep_id"] is None else by_prep.setdefault(r["prep_id"], [])).append(_item(r, b))
    _resolve(db, pid, uid, data, general + [i for its in by_prep.values() for i in its])
    for r in db.execute(f"SELECT {_PREP_COLS} FROM visit_preps WHERE profile_id=?", (pid,)).fetchall():
        r = dict(zip(_PREP_COLS.split(", "), r))
        b = _open(r["body"])
        if not isinstance(b, dict):
            continue
        appt, status = _appt(b.get("appt"), live, today)
        out.append({"id": r["id"], "appt": appt, "status": status, "visit": b.get("visit"), "done": bool(b.get("done")),
                    "done_at": b.get("done_at"), "by": r["created_name"], "at": r["created"], "changed": r["changed"],
                    "changed_by": r["changed_name"], "rev": stale.rev(r), "items": by_prep.get(r["id"], [])})
    out.sort(key=lambda p: (str(p["appt"]["t"]), p["id"]))
    return {"general": {"items": general}, "preps": out}


# ---------------------------------------------------------------- writing (visit-prep 3; routes_prep.py opens the transaction)

def prep_id_of(db, pid, raw, general=True):
    """The path's prep: None for "general" (where general is allowed), else the id of one of this profile's preps
    (slice 2's note: a prep of another profile is not here, NotHere)."""
    if raw == "general" and general:
        return None
    if isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= 18:
        r = db.execute("SELECT id FROM visit_preps WHERE id=? AND profile_id=?", (int(raw), pid)).fetchone()
        if r is not None:
            return r[0]
    raise NotHere(NO_PREP)


def snapshot(ident_, u):
    """An upcoming appointment as a prep keeps it: its identity, its time, title, who and where."""
    return {"ident": ident_, "t": u.get("t"), **{k: str(u.get(k) or "") for k in ("title", "who", "where")}}


def _preps(db, pid):
    """[(row, body)]: every prep of the profile, opened; a body that isn't an object passed over."""
    out = []
    for r in db.execute(f"SELECT {_PREP_COLS} FROM visit_preps WHERE profile_id=?", (pid,)).fetchall():
        r = dict(zip(_PREP_COLS.split(", "), r))
        b = _open(r["body"])
        if isinstance(b, dict):
            out.append((r, b))
    return out


def _refresh(db, pid, prep_id, live):
    """(slice 2's Ruling 3) While a prep's appointment is upcoming, its kept copy as the list has it now. Only the body:
    nobody changed the prep."""
    r = db.execute("SELECT body FROM visit_preps WHERE id=? AND profile_id=?", (prep_id, pid)).fetchone()
    b = _open(r[0]) if r is not None else None
    if not isinstance(b, dict):
        return
    old = b.get("appt") if isinstance(b.get("appt"), dict) else {}
    key = old.get("ident")
    if isinstance(key, str) and key in live and (new := snapshot(key, live[key])) != old:
        db.execute("UPDATE visit_preps SET body=? WHERE id=? AND profile_id=?", (_seal({**b, "appt": new}), prep_id, pid))


def make(db, pid, who, appt_ident, today):
    """(prep id, made): the prep of one of the records' upcoming appointments, made once (the one there, refreshed)."""
    live = _live(records.assemble(db, pid) or {}, today)
    if not isinstance(appt_ident, str) or appt_ident not in live:
        raise NotHere(NO_APPT)
    for r, b in _preps(db, pid):
        if isinstance(b.get("appt"), dict) and b["appt"].get("ident") == appt_ident:
            _refresh(db, pid, r["id"], live)
            return r["id"], False
    if db.execute("SELECT COUNT(*) FROM visit_preps WHERE profile_id=?", (pid,)).fetchone()[0] >= PREPS_MAX:
        raise PrepError(PREPS_SAID)
    body = _seal({"appt": snapshot(appt_ident, live[appt_ident]), "visit": None, "done": False})
    return db.execute("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                      (pid, body, who["id"], who["username"], dbm.now())).lastrowid, True


def move(db, pid, who, prep_id, appt_ident, today):
    """A prep moved to another of the upcoming appointments (one no other prep has)."""
    live = _live(records.assemble(db, pid) or {}, today)
    if not isinstance(appt_ident, str) or appt_ident not in live:
        raise NotHere(NO_APPT)
    mine = None
    for r, b in _preps(db, pid):
        if r["id"] == prep_id:
            mine = b
        elif isinstance(b.get("appt"), dict) and b["appt"].get("ident") == appt_ident:
            raise Taken(SAME_APPT)
    if mine is None:
        raise NotHere(NO_PREP)
    db.execute("UPDATE visit_preps SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
               (_seal({**mine, "appt": snapshot(appt_ident, live[appt_ident])}), who["id"], who["username"], dbm.now(), prep_id, pid))


def _next_position(db, pid, prep_id):
    return db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM visit_prep_items WHERE profile_id=? AND prep_id IS ?",
                      (pid, prep_id)).fetchone()[0]


def remove_prep(db, pid, uid, role, prep_id):
    """A prep removed with its shared items and the remover's own (Ruling 6): anyone else's private items in it move
    to the general prep, theirs still. An editor can't while it holds a shared item someone else wrote (Ruling 2)."""
    if role != "owner" and db.execute("""SELECT 1 FROM visit_prep_items WHERE profile_id=? AND prep_id=? AND private_to IS NULL
                                         AND created_by IS NOT ? LIMIT 1""", (pid, prep_id, uid)).fetchone():
        raise PermissionError(OWNER_ONLY)
    theirs = [r[0] for r in db.execute("""SELECT id FROM visit_prep_items WHERE profile_id=? AND prep_id=? AND private_to IS NOT NULL
                                          AND private_to != ? ORDER BY position, id""", (pid, prep_id, uid))]
    start = _next_position(db, pid, None)
    for n, x in enumerate(theirs):   # (Ruling 6) another person's private items stay theirs, in the general prep
        db.execute("UPDATE visit_prep_items SET prep_id=NULL, position=? WHERE id=?", (start + n, x))
    db.execute("DELETE FROM visit_preps WHERE id=? AND profile_id=?", (prep_id, pid))   # its shared items and the remover's own go with it


def only_me(db, pid, uid, role):
    """(Ruling 3, decision 11) Whether a new item of this person's is "Only me" unless they say: always a viewer's;
    an owner's or editor's as their newest item on this profile is, shared with none yet."""
    if role == "viewer":
        return True
    where, args = _visible(uid)
    r = db.execute(f"SELECT private_to FROM visit_prep_items WHERE profile_id=? AND created_by=? AND {where} ORDER BY id DESC LIMIT 1",
                   (pid, uid, *args)).fetchone()
    return r is not None and r[0] is not None


def log_detail(change, kind, private=None):
    """An activity entry's detail: what was done to what kind of item, and whether it is private; never its words."""
    return {"change": change, "kind": kind, **({"private": bool(private)} if private is not None else {})}


def view(db, pid, uid, role, today):
    """What every route replies: the caller's role, their default visibility and the visit prep as they see it."""
    return {"role": role, "only_me": only_me(db, pid, uid, role), **preps(db, pid, uid, today)}
