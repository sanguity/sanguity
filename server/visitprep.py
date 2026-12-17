"""Visit prep (#1668, design 2026-12-11-visit-prep): questions, notes and references for an
upcoming appointment. The appointment's identity (ident); the tables (schema step PREP-1) read as one person sees them
(preps): shared items and that person's own private ones, never another's, whatever their role (_visible, which every
read of the items uses); each prep's appointment upcoming, past or missing; references read live from the records.

The appointment's identity is its source key, else its date, title and place as the import gave them, untrimmed. The
calendar feed hashes it into each event's UID (calendar._uid), so it must never change by a byte. A prep keeps it,
inside its sealed body.

Nothing here reads a clock: today is the caller's (summary.today in the routes)."""
import json

from . import crypto, records, stale, summary

KINDS = ("question", "note", "journal", "result", "followup")
REFS = ("journal", "result", "followup")   # the kinds that point at a record, read live when shown
STATES = ("open", "asked", "not_asked")
_ITEM_COLS = "id, prep_id, private_to, position, body, created_by, created_name, created, changed_by, changed_name, changed"
_PREP_COLS = "id, body, created_by, created_name, created, changed_by, changed_name, changed"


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
    u = live.get(snapshot.get("ident"))
    if u:
        return {"ident": snapshot.get("ident"), "t": u.get("t"),
                **{k: str(u.get(k) or "") for k in ("title", "who", "where")}}, "upcoming"
    shown = {k: snapshot.get(k) for k in ("ident", "t", "title", "who", "where")}
    return shown, "past" if (summary._day(shown["t"]) or "9999") < today.isoformat() else "missing"


def preps(db, pid, uid, today):
    """The profile's visit prep as one person (uid) sees it: {"general": {"items"}, "preps": [{id, appt, status, visit,
    done, done_at, by, at, changed, changed_by, rev, items}]}, by the appointment's shown time, then id. Every member sees
    every prep (an appointment's container); items are shared ones and this person's own private ones (_visible).
    today: a date, the caller's."""
    live = _live(records.assemble(db, pid) or {}, today)
    out, general = [], []
    by_prep = {}
    for r, b in _items(db, pid, uid):
        (general if r["prep_id"] is None else by_prep.setdefault(r["prep_id"], [])).append(_item(r, b))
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
