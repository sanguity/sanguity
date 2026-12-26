"""Each medication's supply settings (refill running low, #1667; schema version 70, SUP, db.py): the person's own
numbers supply.py counts with. One row per profile and medication, found by the medication's grouping key inside the
body, as med_reminders' lines are; the body encrypted: {med: the key, name: what it was called when set, usual_days:
the usual days' supply (1 to DAYS_MOST) or None, usual_qty: the usual quantity {amount, unit} or None, counts: the
person's counts of what was left [{day, amount, unit}], oldest first, the latest COUNTS_MOST kept, lead: the days
before the end to say it's running low (1 to LEAD_MOST) or None for the profile's setting meds.refillLead, remind:
Remind me, off: not counted}. Who set it and when are plain, as the journal's are.

The records list them as "supply" (records._assemble); a rename takes a row with its medication's key and undoing it
puts it back (medications._move, back); Export everything carries them, and loading an export puts them back by key
(export.restore). Every sentence a refusal gives is in SAYS, NO_MED and NO_COUNT: none says what to do with a
medication. It logs nothing: the routes that change a row (routes_meds.py, refill 4) log the part changed, from
changes(). Its name and units are kept without direction controls, as a medication's own fields are (bidi.py).
"""
import json, math, re
from datetime import date

from . import bidi, calendar, config, crypto, db as dbm, med_reminders, stale

TEXT_MAX, UNIT_MAX, AMOUNT_MAX = 300, 40, 100000   # as an export's medication names and med_reminders' amounts
DAYS_MOST, LEAD_MOST, COUNTS_MOST = 400, 60, 20
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SAYS = {"object": "it isn't an object",
        "med": "Say which medication it is, in at most 300 characters.",
        "name": "Give the medication's name in at most 300 characters.",
        "usual_days": "Give the usual days' supply as a whole number from 1 to 400.",
        "usual_qty": "Give the usual quantity as a number above 0, at most 100,000.",
        "unit": "Give the unit in words, at most 40 characters: tablets, ml.",
        "lead": "Give the days before a supply ends as a whole number from 1 to 60.",
        "counts": "Give the counts as a list.",
        "count": "Give each count as its day, the amount left and its unit.",
        "day": "Give a count's day as YYYY-MM-DD.",
        "day_none": "That count's day doesn't exist.",
        "day_range": f"Give a count's day {calendar.WITHIN}.",
        "day_later": "A count's day can't be after today.",
        "amount": "Give the amount left as a number from 0 to 100,000."}


class SupplyError(ValueError):
    """A supply setting that can't be kept, said for the person who gave it (SAYS)."""


def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _whole(v, most, say):
    """v as a whole number from 1 to most, or None for none."""
    if v is None:
        return None
    # (refill 4 review I1) an int is compared as it is: math.isfinite() of one no float holds raises OverflowError
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and not math.isfinite(v)) \
            or v != int(v) or not 1 <= v <= most:
        raise SupplyError(SAYS[say])
    return int(v)


def _amount(v, say, zero=False):
    """v as an amount above 0 (zero: or 0), at most AMOUNT_MAX, rounded to 4 decimals: one above 0 still
    above 0 once rounded (review M4: never kept as 0); in phone mode refused as med_reminders.amount does, never rounded."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and not math.isfinite(v)) \
            or v > AMOUNT_MAX or not (v >= 0 if zero else v > 0):   # (review I1) an int as it is: no OverflowError
        raise SupplyError(SAYS[say])
    if med_reminders.over(v):
        raise SupplyError(f"An amount has more decimals than are kept ({med_reminders.KEPT}).")
    kept = round(float(v), med_reminders.KEPT if config.PHONE else 4)
    if not zero and kept <= 0:
        raise SupplyError(SAYS[say])
    return kept


def _shown(v):
    """v as it's shown: no direction controls (#1747, #1818: an override would show it other than as typed), its
    spaces one."""
    return " ".join(bidi.strip(v).split())


def _unit(v):
    u = _shown(v) if isinstance(v, str) else ""
    if not u or len(u) > UNIT_MAX:
        raise SupplyError(SAYS["unit"])
    return u


def _day(v, today):
    if not isinstance(v, str) or not _DAY.match(v):
        raise SupplyError(SAYS["day"])
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise SupplyError(SAYS["day_none"]) from None
    if not calendar.within(d):   # (#1217) any day inside calendar.any_day(), as an export's are checked
        raise SupplyError(SAYS["day_range"])
    if today is not None and d > today:
        raise SupplyError(SAYS["day_later"])
    return d.isoformat()


def clean(x, today=None):
    """The body to keep from x ({med, name, usual_days, usual_qty, counts, lead, remind, off}; anything else left out),
    or SupplyError. today: the person's today, which no count may be after (refill 4's routes); None for an export's."""
    if not isinstance(x, dict):
        raise SupplyError(SAYS["object"])
    med = x.get("med")
    if not isinstance(med, str) or not med.strip() or len(med) > TEXT_MAX:
        raise SupplyError(SAYS["med"])
    name = x.get("name")
    if name is not None and not isinstance(name, str):
        raise SupplyError(SAYS["name"])
    name = _shown(name or "") or _shown(med) or med   # (review M3) none given: the key, as it's shown
    if len(name) > TEXT_MAX:
        raise SupplyError(SAYS["name"])
    qty = x.get("usual_qty")
    if qty is not None:
        if not isinstance(qty, dict):
            raise SupplyError(SAYS["usual_qty"])
        qty = {"amount": _amount(qty.get("amount"), "usual_qty"), "unit": _unit(qty.get("unit"))}
    counts = x.get("counts")
    if counts is not None and not isinstance(counts, list):
        raise SupplyError(SAYS["counts"])
    kept = []
    for c in counts or ():
        if not isinstance(c, dict):
            raise SupplyError(SAYS["count"])
        kept.append({"day": _day(c.get("day"), today), "amount": _amount(c.get("amount"), "amount", zero=True),
                     "unit": _unit(c.get("unit"))})
    kept.sort(key=lambda c: c["day"])
    return {"med": med, "name": name, "usual_days": _whole(x.get("usual_days"), DAYS_MOST, "usual_days"), "usual_qty": qty,
            "counts": kept[-COUNTS_MOST:], "lead": _whole(x.get("lead"), LEAD_MOST, "lead"),
            "remind": x.get("remind") is True, "off": x.get("off") is True}


def from_export(x):
    """A supply setting an export lists (listing()'s), as kept here, or ValueError: checked as one given here, with no
    today (the exporting server's may be ahead of this one's); who set it and when are export.restore's."""
    return clean(x)


def _rows(db, pid, read=None):
    """[(row, its body)]; read: medications._kept, which can pass one over."""
    rows = db.execute("""SELECT id, body, created_by, created_name, created, changed_by, changed_name, changed FROM med_supply
                         WHERE profile_id=? ORDER BY id""", (pid,)).fetchall()
    return read(rows) if read else [(r, json.loads(crypto.dec(r["body"]))) for r in rows]


def listing(db, pid):
    """The profile's supply settings, oldest first: {id, med, name, usual_days, usual_qty, counts, lead, remind, off,
    by, at, changed, changed_by, rev} (the records' "supply", an export's too; rev: stale.rev, #1563)."""
    return [{"id": r["id"], **b, "by": r["created_name"], "at": r["created"], "changed": r["changed"],
             "changed_by": r["changed_name"], "rev": stale.rev(r)} for r, b in _rows(db, pid)]


def find(db, pid, med):
    """(row, body) of the profile's supply settings for the medication of key med, or None."""
    return next(((r, b) for r, b in _rows(db, pid) if b.get("med") == med), None)


def put(db, pid, who, body):
    """Keep body (as clean() gives it) as the settings of its medication: its row changed, or one added. -> its id"""
    from . import records
    have = find(db, pid, body["med"])
    if have:
        rid = have[0]["id"]
        db.execute("UPDATE med_supply SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
                   (_enc(body), who["id"], who["username"], dbm.now(), rid, pid))
    else:
        rid = db.execute("INSERT INTO med_supply(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                         (pid, _enc(body), who["id"], who["username"], dbm.now())).lastrowid
    records._bump(db, pid)
    return rid


# ---------------------------------------------------------------- refill 4's routes (routes_meds.py)

NO_MED = "That isn't one of this profile's current medications."
NO_COUNT = "That count isn't one of this medication's."
SETTINGS = ("usual_days", "usual_qty", "lead", "remind", "off")   # what the PUT sets; counts are the POST's and DELETE's


def with_settings(have, med, name, x):
    """The body to keep when a medication's numbers are set (refill 4's PUT): x's SETTINGS, each one not given none (a
    field left empty clears it), with the counts already kept (have: the row's body, or None for no row), or
    SupplyError."""
    return clean({**{k: x.get(k) for k in SETTINGS}, "med": med, "name": name, "counts": (have or {}).get("counts") or []})


def with_count(have, med, name, count, today):
    """The body to keep with one count more (refill 4's POST): count ({day, amount, unit}) checked against today, added
    to the row's own (have: its body, or None for no row; the latest COUNTS_MOST kept), or SupplyError."""
    new = clean({"med": med, "counts": [count]}, today)["counts"][0]
    return clean({**(have or {}), "med": med, "name": name, "counts": [*((have or {}).get("counts") or []), new]})


def without_count(have, i):
    """(the body without its count i, that count), or None when have (the row's body, or None) has no count i."""
    counts = (have or {}).get("counts") or []
    if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(counts):
        return None
    return {**have, "counts": counts[:i] + counts[i + 1:]}, counts[i]


def changes(was, now):
    """What a PUT changed, for the activity log, in this order: "usual" (the usual days' supply or quantity), "lead",
    "remind.on" or "remind.off", "uncounted" or "counted"; [] when nothing did. was: the row's body before (None: no
    row yet, nothing set), now: the body to keep."""
    w = was or {}
    out = []
    if (w.get("usual_days"), w.get("usual_qty")) != (now["usual_days"], now["usual_qty"]):
        out.append("usual")
    if w.get("lead") != now["lead"]:
        out.append("lead")
    if bool(w.get("remind")) != now["remind"]:
        out.append("remind.on" if now["remind"] else "remind.off")
    if bool(w.get("off")) != now["off"]:
        out.append("uncounted" if now["off"] else "counted")
    return out
