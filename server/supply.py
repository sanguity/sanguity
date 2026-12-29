"""Refill running low (#1667): for each current medication, when the supply its records count ends.

Two counts, from what the records already hold (design §1, §5.1):
- the days basis: each pharmacy fill's days' supply (medications.history's fills), an early refill carrying over what
  was left, capped at the new fill's own days;
- the units basis: a fill's quantity ("60 TAB") against the medication's schedule (med_reminders' lines, #1094) and the
  doses logged (med_log, typed and the phone's), a dose logged beyond the schedule's taking more, a skipped one never
  giving any back.
The earlier end of the two is shown, the other kept beside it, except that a count the person noted on or after the
days basis's latest fill is shown whatever its end: a count is what was left on its day, the fills before it already in
it (#1961). A fill after the count is compared as ever. Wherever the inputs disagree or aren't known, the count errs
early (an earlier end, or no basis), never late.

It states a count from the records, never what to do: every sentence it can give is in WORDS, none says a dose is due,
to take, change or stop one, or to refill. It never reads a clock (today is always an argument, from server/clock.py
through its caller; a stamp is read through clock.shown), stores nothing and logs nothing. estimate() is its one entry
for a profile, feed_events() the calendar feed's (refill 6) and remind_due() the notifications' (refill 7); the rest are
the pure steps they are made of.
"""
import json, math, re
from datetime import date, timedelta, datetime

from . import clock, config, med_log, med_reminders, medications

LEAD = 7            # days before the end that a count is running low: meds.refillLead's default (settings.py)
LEAD_SETTING = "meds.refillLead"   # the profile's days before (refill 3); estimate() reads it
WINDOW = 400        # days: fills older than this before the latest kept one are left out of the chain
MERGE_DAYS = 3      # a dispense and its claim, or two sources' copies of a fill, this many days apart are one fill
ENDED_DAYS = 30     # an end more than this many days ago: the count ended (no fill in the records since)
CAP_DAYS = 400      # a fill's days' supply counted at most this
AMOUNT_MAX = 100000   # as med_reminders.AMOUNT_MAX
UNIT_MAX = 40         # as med_reminders.UNIT_MAX

WORDS = {"no_fill": "No fill in the records",
         "no_amount": "The fills don't give a days' supply or quantity",
         "dose_changed": "The dose changed on {day}, after this fill",
         "units_other": "Some doses logged are in another unit and aren't counted",
         "ended": "Counted to {day}; no fill in the records since",
         "running_low": "Running low"}

_UNITS = {**dict.fromkeys(("tab", "tabs", "tablet", "tablets", "{tbl}", "tbl"), "tablet"),
          **dict.fromkeys(("cap", "caps", "capsule", "capsules", "{cap}"), "capsule"),
          **dict.fromkeys(("ea", "each", "{each}", "unit", "units"), "each"),
          "ml": "ml",
          **dict.fromkeys(("puff", "puffs", "actuation", "{actuat}"), "puff")}
# a number (not one of a longer run of digits, nor one written with an exponent: "1e999") and its unit
_QTY = re.compile(r"^\s*(\d{1,6}(?:\.\d{1,4})?)(?![\d.]|[eE][+-]?\d)\s*(\S.*)$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def norm_unit(u):
    """A unit as the count compares it: lower case, spaces collapsed, the pharmacy's and the schedule's words for one
    thing made one ("TAB", "{tbl}", "tablets": "tablet"). Not text: ""."""
    if not isinstance(u, str):
        return ""
    u = " ".join(u.lower().split())
    return _UNITS.get(u, u)


def parse_qty(text):
    """A fill's quantity ("60 TAB") as (amount, unit), or None: no unit ("60": 60 of what), an amount of 0 or less or
    above AMOUNT_MAX, a unit longer than UNIT_MAX characters, or not text."""
    if not isinstance(text, str):
        return None
    m = _QTY.match(text)
    if not m:
        return None
    a, rest = float(m.group(1)), m.group(2).strip()
    if not 0 < a <= AMOUNT_MAX or not rest or len(rest) > UNIT_MAX:
        return None
    return a, norm_unit(rest)


def _date(t):
    """The day a "YYYY-MM-DD" names, or None for text that names none."""
    if not isinstance(t, str) or not _DAY.match(t):
        return None
    try:
        return date.fromisoformat(t)
    except ValueError:
        return None


def kept_fills(m, today):
    """A medication's fills (medications.history's) the count goes by: none void (a denied or replaced claim, refill
    1), none after today, none whose day isn't a real one."""
    out = []
    for f in m.get("fills") or []:
        if isinstance(f, dict) and not f.get("void") and (d := _date(f.get("t"))) is not None and d <= today:
            out.append(f)
    return out


def _days(v):
    """A days' supply as counted (Ruling 7): whole days, at most CAP_DAYS; None under 1 or not a number."""
    if isinstance(v, str) and (v := v.strip()).isascii() and v.isdigit() and len(v) <= 4:
        v = int(v)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not v < math.inf or not v >= 1:
        return None
    return min(math.floor(v), CAP_DAYS)


def _agree(a, b):
    return a is None or b is None or a == b


def merge_fills(fills):
    """Fills (kept_fills') as the count goes by them, oldest first: a fill within MERGE_DAYS after the one before it
    (as merged), whose days' supply and quantity each agree with it or one is missing, is that fill (a dispense and its
    claim; two sources' copies), on the earlier day, each field the first given. Two fills the same day with the same
    days' supply and different quantities (two strengths, Ruling 6) are one too, with the smaller quantity (none when
    their units differ): the count errs early. Each {t, supply (whole days, or
    None), quantity (as the records say it), qty ((amount, unit) or None), ids, pharmacies}."""
    out = []
    for f in sorted(fills, key=lambda f: (str(f.get("t")), str(f.get("id")))):
        if _date(f.get("t")) is None:
            continue
        quantity = f.get("quantity") if isinstance(f.get("quantity"), str) and f.get("quantity") else None
        x = {"t": f["t"], "supply": _days(f.get("supply")), "quantity": quantity, "qty": parse_qty(quantity),
             "ids": [f.get("id")], "pharmacies": [f["pharmacy"]] if isinstance(f.get("pharmacy"), str) and f["pharmacy"] else []}
        prev = out[-1] if out else None
        gap = (_date(x["t"]) - _date(prev["t"])).days if prev else None
        strengths = gap == 0 and prev["supply"] is not None and prev["supply"] == x["supply"] and not _agree(prev["qty"], x["qty"])
        if prev and 0 <= gap <= MERGE_DAYS and _agree(prev["supply"], x["supply"]) and (strengths or _agree(prev["qty"], x["qty"])):
            if strengths:   # two strengths the same day (Ruling 6): the smaller quantity, none when units differ
                if prev["qty"][1] != x["qty"][1]:
                    prev["quantity"] = prev["qty"] = None
                elif x["qty"][0] < prev["qty"][0]:
                    prev["quantity"], prev["qty"] = x["quantity"], x["qty"]
            for k in ("supply", "quantity", "qty"):
                if prev[k] is None and not strengths:
                    prev[k] = x[k]
            prev["ids"] += x["ids"]
            prev["pharmacies"] += [p for p in x["pharmacies"] if p not in prev["pharmacies"]]
            continue
        out.append(x)
    return out


def _usual_days(v):
    return _days(v) if isinstance(v, (int, float)) else None


def days_basis(fills, usual_days=None):
    """The days basis of merged fills (merge_fills'), oldest first: {end: the day after the last one counted
    ("YYYY-MM-DD"), fill: the latest fill counted, days: its days, carried: the days carried into it}, or None when no
    fill gives days. Fills more than WINDOW days before the latest are left out (Ruling 8); a fill without a days'
    supply counts usual_days (the person's own, refill 3), or is passed over; an early refill carries what was left of
    the one before, at most its own days (Ruling 5)."""
    if not fills:
        return None
    usual = _usual_days(usual_days)
    first = date.fromordinal(max(1, _date(fills[-1]["t"]).toordinal() - WINDOW))   # (a fill dated 0001-01-01, "no date", has no day that long before it)
    end, got = None, None
    for f in fills:
        day = _date(f["t"])
        days = f.get("supply") or usual
        if day < first or not days:
            continue
        carried = min(max(0, (end - day).days), days) if end else 0
        end = day + timedelta(days=carried + days)
        got = {"end": end.isoformat(), "fill": f, "days": days, "carried": carried}
    return got


# ---------------------------------------------------------------- the units basis

def use_on(lines, day, m, unit, gaps=None):
    """The amount a medication's schedule lines give on a day (med_log.scheduled, with its stop, start and gaps), in
    unit (norm_unit's); None when any of that day's doses has no amount or another unit (Ruling 3). gaps:
    medications.gaps(m), when the caller has it already."""
    total = 0.0
    for _, a in med_log.scheduled(lines, day, m.get("stop"), medications.gaps(m) if gaps is None else gaps, m.get("start"), m.get("ended"), m.get("ended_by")):
        n = (a or {}).get("amount")
        if isinstance(n, bool) or not isinstance(n, (int, float)) or not 0 < n < math.inf or norm_unit((a or {}).get("unit")) != unit:
            return None
        total += n
    return total


def _amount(n, zero=False):
    """A number as an amount: above 0 (0 too when zero), at most AMOUNT_MAX; else None."""
    if isinstance(n, bool) or not isinstance(n, (int, float)) or n != n:
        return None
    return float(n) if (0 <= n if zero else 0 < n) and n <= AMOUNT_MAX else None


def logged_by_day(doses, unit, usual=None):
    """({YYYY-MM-DD: the amount logged taken that day, in unit}, whether any dose taken was logged in another unit).
    A dose taken (late too) with no amount counts usual (an As needed line's usual amount, {amount, unit}) when that is
    in unit; a skipped one counts nothing (Ruling 10: one in another unit, the phone's "count", isn't counted)."""
    u = usual if isinstance(usual, dict) else {}
    ua = _amount(u.get("amount")) if norm_unit(u.get("unit")) == unit else None
    out, other = {}, False
    for d in doses:
        if not isinstance(d, dict) or d.get("status") not in ("taken", "late") or _date(str(d.get("t") or "")[:10]) is None:
            continue
        n = _amount(d.get("amount"))
        if n is None:
            n = ua
        elif norm_unit(d.get("unit")) != unit:
            other, n = True, None
        if n is not None:
            out[d["t"][:10]] = out.get(d["t"][:10], 0) + n
    return out, other


def _usual_qty(v):
    v = v if isinstance(v, dict) else {}
    a, u = _amount(v.get("amount")), norm_unit(v.get("unit"))
    return (a, u) if a is not None and u else None


def units_basis(fills, lines, m, doses, today, usual_qty=None, counts=()):
    """The units basis: {end: the first day the balance doesn't cover that day's use ("YYYY-MM-DD"), or None when no
    line gives a dose in the next WINDOW days (As needed, paused); left: the balance at today's start (none below 0);
    unit; from: {t, kind: "fill" | "count"}, what the balance is counted from; other_unit: a dose taken was logged in
    another unit}, or None.

    None with no schedule line at all (Ruling 2), with no fill or count to count from (the latest fill without a
    quantity, nor usual_qty, and no count after it; one in another unit than the latest's breaks the chain too), or
    when a day of the walk has a scheduled dose without an amount or in another unit (Ruling 3). The walk runs from
    the chain's start (its latest count, else its first fill) to today: a fill adds its quantity to what was left, at
    most its own quantity carried (Ruling 5); a count (the person's, refill 3: {day, amount, unit}) is the balance at
    the start of its day (Ruling 1); each day takes the larger of what the schedule gives and what was logged taken.
    A chain that starts more than 2 * WINDOW days before today gives none: the walk stays bounded."""
    if not lines:
        return None
    usual = _usual_qty(usual_qty)
    items = []   # (day, order, kind, (amount, unit) or None)
    if fills:
        first = date.fromordinal(max(1, _date(fills[-1]["t"]).toordinal() - WINDOW))   # (a fill dated 0001-01-01, "no date", has no day that long before it)
        items += [(_date(f["t"]), 0, "fill", f.get("qty") or usual) for f in fills if _date(f["t"]) >= first]
    for c in counts or ():
        day, n = _date((c or {}).get("day")), _amount((c or {}).get("amount"), zero=True)
        if day is not None and day <= today and n is not None and norm_unit(c.get("unit")):
            items.append((day, 1, "count", (n, norm_unit(c.get("unit")))))
    items.sort(key=lambda x: (x[0], x[1]))
    chain = []
    for x in reversed(items):
        if x[3] is None or (chain and x[3][1] != chain[0][3][1]):
            break
        chain.insert(0, x)
    if not chain:
        return None
    for i in range(len(chain) - 1, -1, -1):   # a count sets the balance: what came before it is counted in it
        if chain[i][2] == "count":
            chain = chain[i:]
            break
    if (today - chain[0][0]).days > 2 * WINDOW:
        return None   # counted from more than 800 days ago: the walk stays bounded, and the days basis has long ended
    unit = chain[-1][3][1]
    gaps = medications.gaps(m)
    logged, other = logged_by_day([d for d in doses if isinstance(d, dict) and str(d.get("t") or "")[:10] >= chain[0][0].isoformat()],
                                  unit, next((r.get("dose") for r in lines if r.get("asneeded") and r.get("dose")), None))
    at, balance, end, source, k = chain[0][0], 0.0, None, None, 0
    while at < today:
        while k < len(chain) and chain[k][0] <= at:
            day, _, kind, (n, _) = chain[k]
            balance = n if source is None else min(max(balance, 0), n) + n   # a count is only ever the chain's first
            source, end, k = {"t": day.isoformat(), "kind": kind}, None, k + 1
        if end is not None and k == len(chain):
            break   # ran out, and nothing after: what's left stays 0
        use = use_on(lines, at, m, unit, gaps)
        if use is None:
            return None
        use = max(use, logged.get(at.isoformat(), 0))
        if end is None and use > balance:
            end = at
        balance -= use
        at += timedelta(days=1)
    while k < len(chain):   # today's own fill or count
        day, _, kind, (n, _) = chain[k]
        balance = n if source is None else min(max(balance, 0), n) + n
        source, end, k = {"t": day.isoformat(), "kind": kind}, None, k + 1
    left = max(balance, 0)
    if end is None:
        b, at = balance, today
        for _ in range(WINDOW):
            use = use_on(lines, at, m, unit, gaps)
            if use is None:
                return None
            if at == today:
                use = max(use, logged.get(at.isoformat(), 0))
            if use > b:
                end = at
                break
            b -= use
            at += timedelta(days=1)
    return {"end": end.isoformat() if end else None, "left": left, "unit": unit, "from": source, "other_unit": other}


# ---------------------------------------------------------------- one medication's count

def _fill(f):
    return {k: f[k] for k in ("t", "supply", "quantity", "ids", "pharmacies")} if f else None


def _stamp_day(v):
    """The day of a change's stamp (epoch seconds, db.now()) as a page on this clock reads it, or None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    try:
        return datetime.fromtimestamp(clock.shown(v)).date()
    except (OverflowError, OSError, ValueError):
        return None


def _changed(m, lines, after, today):
    """The notes for a dose change after a fill's day (Ruling 9): the records' (a change in the listing) and the
    schedule's (a line from after it, one ending between it and today, one changed after it), the earliest of each."""
    notes = []
    rec = sorted(c["t"] for c in m.get("changes") or [] if isinstance(c, dict) and (d := _date(c.get("t"))) and after < d <= today)
    if rec:
        notes.append({"code": "dose_changed", "t": rec[0], "by": "records"})
    days = []
    for r in lines:
        frm, until = _date(r.get("from")), _date(r.get("until"))
        if frm and after < frm <= today:
            days.append(frm)
        if until and after <= until < today:
            days.append(until + timedelta(days=1))
        if (d := _stamp_day(r.get("changed"))) and after < d <= today:
            days.append(d)
    if days:
        notes.append({"code": "dose_changed", "t": min(days).isoformat(), "by": "schedule"})
    return notes


def count(m, lines, doses, today, own=None, lead=LEAD):
    """One medication's estimate: {key, name, basis: "days" | "units" | "count" (units counted from a count) | "none",
    end ("YYYY-MM-DD", the first day not covered) and days_left (to it from today), left and unit (from the units
    basis whenever there is one), fill (the shown basis's latest fill), carried (days carried into it from the fill
    before, when the days basis is shown and any carried), low (days_left at most lead), ended (end more than
    ENDED_DAYS ago: the count ended), lead, other (the basis not shown: {basis, end, left, unit}), notes ([{code, t?,
    by?}], their words in WORDS), why_none (WORDS', with no basis), remind, off, waits (true: it rests on a day the records
    have since stopped a listing after, not of a strength still current, as a schedule waits then: remind_day gives nothing, _waits),
    unsure (true: with waits, where the records don't tell whether that strength stopped before or after)}. The earlier end is shown (a count on or after the latest fill, whatever its end);
    an end beats none; a tie goes to the days basis (Ruling 11). m: medications.history()'s; lines: its schedule lines;
    doses: its doses logged ({t, status, amount, unit}, typed and the phone's); own: the person's own numbers for it
    (med_supply's, refill 3: usual_days, usual_qty, counts, lead, remind, off), or {}."""
    own = own if isinstance(own, dict) else {}
    lead = own.get("lead") if isinstance(own.get("lead"), int) and not isinstance(own.get("lead"), bool) and own["lead"] > 0 else lead
    out = {"key": m.get("key"), "name": m.get("name"), "basis": "none", "end": None, "days_left": None, "left": None, "unit": None,
           "fill": None, "low": False, "ended": False, "lead": lead, "other": None, "notes": [], "why_none": None,
           "remind": bool(own.get("remind")), "off": bool(own.get("off"))}
    if out["off"]:
        return out
    fills = merge_fills(kept_fills(m, today))
    d = days_basis(fills, own.get("usual_days"))
    u = units_basis(fills, lines, m, doses, today, own.get("usual_qty"), own.get("counts") or ())
    if d is None and u is None:
        out["why_none"] = WORDS["no_amount"] if fills else WORDS["no_fill"]
        return out
    dd = {"basis": "days", "end": d["end"], "left": None, "unit": None} if d else None
    uu = {"basis": "count" if u["from"]["kind"] == "count" else "units", "end": u["end"], "left": u["left"], "unit": u["unit"]} if u else None
    counted = u is not None and d is not None and u["from"]["kind"] == "count" and _date(u["from"]["t"]) >= _date(d["fill"]["t"])
    if dd is None or counted or (uu is not None and uu["end"] is not None and uu["end"] < dd["end"]):
        shown, other = uu, dd
    else:
        shown, other = dd, uu
    if uu:
        out["left"], out["unit"] = uu["left"], uu["unit"]
    if shown is dd:
        fill = d["fill"]
        if d["carried"]:
            out["carried"] = d["carried"]
    elif u["from"]["kind"] == "fill":
        fill = next(f for f in reversed(fills) if f["t"] == u["from"]["t"])   # the last one the balance took in
    else:
        fill = next((f for f in reversed(fills) if f["t"] <= u["from"]["t"]), None)
    out.update(basis=shown["basis"], end=shown["end"], other=other, fill=_fill(fill))
    if shown["end"]:
        out["days_left"] = (_date(shown["end"]) - today).days
        out["ended"] = out["days_left"] < -ENDED_DAYS
        out["low"] = not out["ended"] and out["days_left"] <= lead
    waits = _waits(m, lines, d["fill"]["t"] if shown is dd else u["from"]["t"], fill, today)
    if waits is not False:
        out.update({"waits": True} if waits else {"waits": True, "unsure": True})
    after = _date(fill["t"]) if fill else _date(u["from"]["t"])
    out["notes"] = _changed(m, lines, after, today)
    if u and u["other_unit"]:
        out["notes"].append({"code": "units_other"})
    return out


def _waits(m, lines, since, fill, today):
    """Whether a count from day since is of a strength stopped after it, or may be: True, None where that can't be told, or
    False. The records stopped the medication's latest listing, an earlier one active still (medications' "ended"), and no
    line of its schedule was turned on or set since (med_reminders.stopped_on); and
    - that was on or after since: True. Not where its fill (merge_fills'; a count's: the latest one by then) is of a strength
      still current; one whose strength can't be told may be of the one stopped;
    - or the fill's own strength stopped on or after since: True; or its records say it stopped and not when: None
      (medications.stopped_since)."""
    ended, day = m.get("ended"), today.isoformat()
    if not ended or ended > day or any(med_reminders.runs_on(r, m) for r in lines):
        return False
    ids = (fill or {}).get("ids") or ()
    titles = list({str(sorted(medications._strengths(t).items())): t for f in m.get("fills") or [] if f.get("id") in ids for t in [str(f.get("title") or "")]}.values())   # each strength once
    if len(titles) > medications._MANY:   # no real fill: can't be told (each is compared with every listing)
        return None
    if any(medications.strength_current(m, t, day) for t in titles):
        return False
    said = [True] if since <= ended else [medications.stopped_since(m, t, since, day) for t in titles]
    return True if True in said else None if None in said else False


# ---------------------------------------------------------------- a profile's

def estimate(db, pid, today, meds=None, phone_doses=None, own=None, lead=None, data=None):
    """{key: count()} for each of the profile's current medications (the served records' medications that are
    current, as med_reminders.current: so none stopped, none hidden), with its schedule lines (the served reminders),
    its doses logged (the served doses, and the phone's from the watch summary, as the records page reads them, by
    their name: med_log.phone_med) and the person's own numbers for it (own: {key: {...}}, else the records' "supply", med_supply,
    refill 3); lead: the days before, else the profile's setting meds.refillLead (a medication's own still wins). Inside
    a transaction the records are put together afresh (records.assemble), as medications.of_records does. meds,
    phone_doses, own, lead and data (the records): given by a caller that has them already. Refill 4's route, refill 6's feed and refill 7's
    notifications call it."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    from . import phone, records, settings, watch_store
    if data is not None:
        pass
    elif db.in_transaction:
        data = records.assemble(db, pid) or {}
    else:
        body = records.served(db, pid)
        data = json.loads(body) if body else {}
    if meds is None:
        meds = data.get("medications") or []
    if phone_doses is None:
        try:
            watch = watch_store.load(db, pid) or {}
            phone_doses = med_log.phone_doses(watch, phone.zone(db) or ZoneInfo(str(watch.get("tz") or "UTC")))
        except (OSError, ValueError, ZoneInfoNotFoundError) + ((OverflowError,) if config.PHONE else ()):   # an unreadable watch file or a zone this server doesn't know; on a phone, an amount past any number too
            phone_doses = []
    if own is None:   # (refill 3) the person's own numbers: the records' "supply", by key
        own = {r["med"]: r for r in data.get("supply") or [] if isinstance(r, dict) and r.get("med")}
    own = own if isinstance(own, dict) else {}
    if lead is None:   # (refill 3) the profile's days before, unless the caller has it
        lead = settings.effective(db, pid, None)[LEAD_SETTING][0]
    lines, doses = data.get("reminders") or [], data.get("doses") or []
    out, of = {}, med_log.phone_med(meds)
    phoned = [(of(d.get("name"), str(d.get("t") or "")[:10] or None), d) for d in phone_doses if isinstance(d, dict)]
    for m in meds:
        if not isinstance(m, dict) or not m.get("key"):
            continue
        if not medications.current(m, today.isoformat()):
            continue
        key = m["key"]
        mine = [d for d in doses if isinstance(d, dict) and d.get("med") == key] \
            + [d for k, d in phoned if k == key]
        out[key] = count(m, [r for r in lines if isinstance(r, dict) and r.get("med") == key], mine, today, own.get(key), lead)
    return out


# ---------------------------------------------------------------- the calendar feed (refill 6)

# A medication's supply with Remind me on, as an all-day event in each calendar feed that lists medication reminders
# (calendar.build): "Sanguity refill" in every feed, its name and the day its count ends only in a feed its own person
# set to Full, as a medication reminder's name (#1570); never a dose, an amount or an instruction
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f]")


def clean_name(text):
    """A medication's name as said outside the page (a Full feed's summary, Say which medication's notification):
    direction controls and control characters left out (a whitespace one becomes a space), spaces one."""
    from . import bidi
    return " ".join(_CONTROL.sub(lambda c: " " if c.group().isspace() else "", bidi.strip(str(text or ""))).split())


FEED = {"generic": "Sanguity refill",
        "full": "Supply: {name}, counted to {day}",
        "desc": "Remind me, set on a medication's supply in Sanguity: its count is running low. Details are in Sanguity."}


def remind_day(e, today):
    """The day a count() is in the calendar feed: lead days before its end, or today once those have begun; None with
    Remind me off, the count turned off, no end (As needed, not counted), an end before today, or a count that waits
    (_waits). today: a date."""
    end = _date(e.get("end")) if e.get("remind") and not e.get("off") and not e.get("waits") else None
    if end is None or end < today:
        return None
    lead = e.get("lead")
    lead = lead if isinstance(lead, int) and not isinstance(lead, bool) and lead >= 0 else LEAD
    return max(end - timedelta(days=lead), today)


def feed_said(e, full):
    """A count()'s event summary: FEED's generic words, or in a Full feed its name (direction controls left out, spaces
    one, as med_supply keeps a name; and control characters, which an imported file's name may hold and an iCalendar
    text may not) and its end day."""
    name = clean_name(e.get("name"))
    return FEED["full"].format(name=name, day=e["end"]) if full and name else FEED["generic"]


def _reminding(db, pid, today):
    """[(key, count(), its remind_day)] for each current medication with Remind me on whose count ends today or later;
    the count worked out only when some row has Remind me on (Remind me read from it, estimate's own rows by key)."""
    from . import med_supply
    rows = med_supply.listing(db, pid)
    if not any(r.get("remind") and not r.get("off") for r in rows):
        return []
    out = []
    for key, e in estimate(db, pid, today, own={r["med"]: r for r in rows}).items():
        day = remind_day(e, today)
        if day is not None:
            out.append((key, e, day))
    return out


def feed_events(db, pid, full, today):
    """What the calendar feed lists for the profile's supplies: [{ident, day (a date), summary}], soonest first: each
    current medication whose settings have Remind me on and whose count ends today or later (remind_day). The count is
    worked out only when some row has Remind me on; Remind me itself is read from it (estimate's own rows, by key)."""
    return sorted(({"ident": "supply|" + k, "day": d, "summary": feed_said(e, full)} for k, e, d in _reminding(db, pid, today)),
                  key=lambda x: (x["day"], x["ident"]))


def remind_due(db, pid, today):
    """(refill 7, notify.due_refills) [{key, name, end}] of the medications whose reminder's day (remind_day) is today:
    from the first of their days before the end to the end itself; soonest end first."""
    return sorted(({"key": k, "name": e.get("name"), "end": e["end"]} for k, e, d in _reminding(db, pid, today) if d == today),
                  key=lambda x: (x["end"], x["key"]))
