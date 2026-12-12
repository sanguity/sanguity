"""Refill running low (#1667): for each current medication, when the supply its records count ends.

Two counts, from what the records already hold (design §1, §5.1):
- the days basis: each pharmacy fill's days' supply (medications.history's fills), an early refill carrying over what
  was left, capped at the new fill's own days;
- the units basis: a fill's quantity ("60 TAB") against the medication's schedule (med_reminders' lines, #1094) and the
  doses logged (med_log, typed and the phone's), a dose logged beyond the schedule's taking more, a skipped one never
  giving any back.
The earlier end of the two is shown, the other kept beside it: wherever the inputs disagree or aren't known, the count
errs early (an earlier end, or no basis), never late.

It states a count from the records, never what to do: every sentence it can give is in WORDS, none says a dose is due,
to take, change or stop one, or to refill. It never reads a clock (today is always an argument, from server/clock.py
through its caller; a stamp is read through clock.shown), stores nothing and logs nothing. estimate() is its one entry
for a profile; the rest are the pure steps it is made of.
"""
import json, math, re
from datetime import date, timedelta, datetime

from . import clock, med_log, medications

LEAD = 7            # days before the end that a count is running low (design §5.4; refill 3's setting overrides)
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
    claim; two sources' copies), on the earlier day, each field the first given. Each {t, supply (whole days, or
    None), quantity (as the records say it), qty ((amount, unit) or None), ids, pharmacies}."""
    out = []
    for f in sorted(fills, key=lambda f: (str(f.get("t")), str(f.get("id")))):
        if _date(f.get("t")) is None:
            continue
        quantity = f.get("quantity") if isinstance(f.get("quantity"), str) and f.get("quantity") else None
        x = {"t": f["t"], "supply": _days(f.get("supply")), "quantity": quantity, "qty": parse_qty(quantity),
             "ids": [f.get("id")], "pharmacies": [f["pharmacy"]] if isinstance(f.get("pharmacy"), str) and f["pharmacy"] else []}
        prev = out[-1] if out else None
        if prev and 0 <= (_date(x["t"]) - _date(prev["t"])).days <= MERGE_DAYS \
                and _agree(prev["supply"], x["supply"]) and _agree(prev["qty"], x["qty"]):
            for k in ("supply", "quantity", "qty"):
                if prev[k] is None:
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
    first = _date(fills[-1]["t"]) - timedelta(days=WINDOW)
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
