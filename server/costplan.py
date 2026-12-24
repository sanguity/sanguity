"""Plan years and bills on the Costs tab: how much of the deductible and the out-of-pocket maximum the claims have
met (#1127), and a provider's bill lined up against what the plan says you owe (#1128, "bills" below).

A plan year is typed in by the person (Costs → Plan years; routes_costs.py): the day it starts, the plan's deductible
and out-of-pocket maximum for one person, and the family amounts when they want them. It runs a year from its start
(2026-07-01 to 2027-06-30); two plan years may not overlap. Kept in the cost_plans table (schema version 51), one row
each, what it says encrypted, as the profile's own medications are (med_entries): never part of an import, so
undoing one or a later pull leaves it.

The amounts come from the claims already imported, their Costs rows (records' "costs"), as Costs shows them:

  out of pocket      a claim's share ("owe"), every claim's, a negative one (an adjustment) as it is
  toward deductible  the deductible part of that share ("ded"), where the claim gives one (FHIR EOBs' "deductible"
                     adjudication, _fhir_claims.py); a claim with none still counts toward out of pocket

Arithmetic only: the sums and the limits typed, nothing said about them. Claims outside every plan year typed (all of
them, when none is) are summed by calendar year instead, with no limits.

years(data, plans, flows) -> [{start, end, plan (its id, or None for a calendar year), deductible, oop,
familyDeductible, familyOop (the limits typed, None when not), towardDeductible, share (the claims' shares, what the
out-of-pocket max counts), claims ([event ids] that count), noSplit (how many of those give no deductible part),
claimCount, insurancePaid, and the year's money as oop.annotate works it out (#1163): paid (payments for care),
premiums, unpaidShares (claims' shares with no payment matched,
or what's left of one paid in part), unpaidBills (what's left of the bills with no
claim, less the payments matched to them, #1355), notPaid (unpaidShares + unpaidBills), outOfPocket (unpaidShares +
unpaidBills + paid: oop.py's one definition), hsa, fsa}], newest first. Costs' Summary is one of these
years; oop.annotate serves them as data["oop"]["years"] and the plan years themselves as data["oop"]["plans"].
"""
import json, math
from datetime import date, timedelta

from . import calendar, crypto, db as dbm, stale
from .importers import common
from .importers._claims import VOIDED
from .medications import VOID_STATUS

PLAN_FIELDS = ("start", "deductible", "oop", "familyDeductible", "familyOop")
MAX_AMOUNT = 10_000_000
MAX_PLANS = 100


class PlanError(ValueError):
    """A plan year that can't be kept, said in plain language."""


# ---------------------------------------------------------------- the table (one row an entry, its body encrypted)

def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _rows(db, table, pid):
    return [(r, json.loads(crypto.dec(r["body"])))
            for r in db.execute(f"SELECT id, body, created_name, created, changed_name, changed FROM {table} "
                                "WHERE profile_id=? ORDER BY id", (pid,)).fetchall()]


def _listed(r, body):
    return {"id": r["id"], **body, "by": r["created_name"], "at": r["created"], "changed": r["changed"],
            "changed_by": r["changed_name"]}


def _save(db, table, pid, who, body, eid=None):
    from . import records
    if eid is None:
        eid = db.execute(f"INSERT INTO {table}(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                         (pid, _enc(body), who["id"], who["username"], dbm.now())).lastrowid
    elif not db.execute(f"UPDATE {table} SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
                        (_enc(body), who["id"], who["username"], dbm.now(), eid, pid)).rowcount:
        return None
    records._bump(db, pid)
    return eid


def _drop(db, table, pid, eid, kind):
    """The row deleted, and its links to documents with it (doccat.drop_links, documents 3b: kind the type they name it
    by). Returns whether there was one."""
    from . import doccat, records
    gone = db.execute(f"DELETE FROM {table} WHERE id=? AND profile_id=?", (eid, pid)).rowcount
    if gone:
        doccat.drop_links(db, pid, ref={"type": kind, "id": eid})
        records._bump(db, pid)
    return bool(gone)


def _restore(db, table, pid, bodies, who_of, ids=None, left=None):
    """Put back an export's entries (export.restore): one the same as one here is left. Returns (added, here). ids, when
    given, a list each entry's (x, the id of the row written for it or the one here it's the same as) is added to, so a
    document's link to it is put back on that row (documents 3b). A plan year that overlaps one here is left out, as typing
    it in is refused, and added to the list left, when given. PlanError when they'd take the profile past MAX_PLANS
    or MAX_BILLS: refused whole, as the transaction is undone."""
    rows = _rows(db, table, pid)
    have = {}
    for r, b in rows:
        have.setdefault(json.dumps(b, sort_keys=True), r["id"])
    if ids is None:
        ids = []
    cap, what = {"cost_plans": (MAX_PLANS, "plan years"), "cost_bills": (MAX_BILLS, "bills")}[table]
    added, here, held = 0, 0, [b for _, b in rows]
    for x, body in bodies:
        k = json.dumps(body, sort_keys=True)
        if k in have:
            ids.append((x, have[k]))
            here += 1
            continue
        if table == "cost_plans":
            try:
                _overlap(body, held)
            except PlanError:
                if left is not None:
                    left.append(x)
                continue
            held.append(body)
        if len(rows) + added >= cap:   # as typing one in is refused: thousands made every read of the profile slow
            raise PlanError(f"A profile keeps at most {cap:,} {what}, and this export would bring it past that. Remove some "
                            f"{what} here or in the profile it came from, then load it again.")
        by, at, changed, changed_by = who_of(x)
        have[k] = db.execute(f"""INSERT INTO {table}(profile_id, body, created_by, created_name, created, changed_by, changed_name,
                                 changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""", (pid, _enc(body), by, at or dbm.now(), changed_by, changed)).lastrowid
        ids.append((x, have[k]))
        added += 1
    return added, here


# ---------------------------------------------------------------- checking what's typed

def day(v, what):
    s = v if isinstance(v, str) else ""
    try:
        if len(s) != 10:
            raise ValueError(s)
        d = date.fromisoformat(s)
    except ValueError:
        raise PlanError(f"The {what} isn't a date (YYYY-MM-DD).") from None
    if not calendar.within(d):   # (#1217) a plan year from 9999-06-01 ended past the calendar's last day: 500
        raise PlanError(f"The {what} must be {calendar.WITHIN}.")
    return d


def amount(v, what, optional=False, negative=False):
    if v is None or v == "":
        if optional:
            return None
        raise PlanError(f"Type the {what}.")
    if isinstance(v, str):   # as typed on Costs, read here, not by the page (release 0.3.0: "12,50" was saved as 1250)
        try:
            x = common.money_text(v)
        except common.MoneyCommas as e:
            raise PlanError(f"The {what}, {v.strip()[:40]}, can't be read: {e}.") from None
        if x is None:
            raise PlanError(f"The {what} isn't an amount.")
        v = x
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not common.finite(v):   # (1e999 as 400 digits too)
        raise PlanError(f"The {what} isn't an amount.")
    if (v < 0 and not negative) or abs(v) > MAX_AMOUNT:
        raise PlanError(f"The {what} is from $0 to ${MAX_AMOUNT:,}.")
    return round(float(v), 2)


def end_of(start):
    """The last day of the plan year starting on start: the day before the same date a year on (Feb 29 -> Feb 28); the
    calendar's last day for one starting in 9999 (kept before such starts were refused, #1214)."""
    if start.year >= date.max.year:
        return date.max
    try:
        nxt = start.replace(year=start.year + 1)
    except ValueError:
        nxt = date(start.year + 1, 3, 1)
    return nxt - timedelta(days=1)


def check_plan(fields):
    """A plan year as kept, from what was typed (dict of PLAN_FIELDS), or PlanError saying why not."""
    start = day(fields.get("start"), "plan year's start")
    body = {"start": start.isoformat(), "deductible": amount(fields.get("deductible"), "deductible"),
            "oop": amount(fields.get("oop"), "out-of-pocket maximum")}
    if body["oop"] < body["deductible"]:
        raise PlanError("The out-of-pocket maximum is at least the deductible.")
    fd = amount(fields.get("familyDeductible"), "family deductible", optional=True)
    fo = amount(fields.get("familyOop"), "family out-of-pocket maximum", optional=True)
    if fd is not None and fo is not None and fo < fd:
        raise PlanError("The family out-of-pocket maximum is at least the family deductible.")
    if fd is not None:
        body["familyDeductible"] = fd
    if fo is not None:
        body["familyOop"] = fo
    return body


def _overlap(body, others):
    a0 = date.fromisoformat(body["start"])
    a1 = end_of(a0)
    for o in others:
        b0 = date.fromisoformat(o["start"])
        if a0 <= end_of(b0) and b0 <= a1:
            raise PlanError(f"It overlaps the plan year from {b0.isoformat()} to {end_of(b0).isoformat()}: "
                            "plan years can't overlap.")


# ---------------------------------------------------------------- plan years

def any_(db, pid):
    """Whether the profile has a plan year or a bill typed in: records of their own, with nothing imported (#1236)."""
    return any(db.execute(f"SELECT 1 FROM {t} WHERE profile_id=? LIMIT 1", (pid,)).fetchone() for t in ("cost_bills", "cost_plans"))


def plans(db, pid):
    """The profile's plan years, oldest first: {id, start, end, deductible, oop, familyDeductible?, familyOop?, by, at,
    changed, changed_by, rev} (an export's "costPlans", without end; rev: its version, stale.py)."""
    return sorted(({**_listed(r, b), "rev": stale.rev(r), "end": end_of(date.fromisoformat(b["start"])).isoformat()} for r, b in _rows(db, "cost_plans", pid)),
                  key=lambda p: p["start"])


def save_plan(db, pid, who, fields, eid=None):
    """Add a plan year (eid None) or change one. Call inside a transaction. Returns its id, or None when there's no
    such plan year; PlanError when it can't be kept."""
    body = check_plan(fields)
    have = [b for r, b in _rows(db, "cost_plans", pid) if r["id"] != eid]
    if eid is None and len(have) >= MAX_PLANS:
        raise PlanError(f"A profile keeps at most {MAX_PLANS} plan years.")
    _overlap(body, have)
    return _save(db, "cost_plans", pid, who, body, eid)


def drop_plan(db, pid, eid):
    return _drop(db, "cost_plans", pid, eid, "plan")


def _money(x):   # never NaN, Infinity or an int past the largest float (1e999 as 400 digits: OverflowError, #1217)
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return 0.0
    try:
        v = float(x)
    except OverflowError:
        return 0.0
    return round(v, 2) if math.isfinite(v) and abs(v) <= common.MAX_MONEY else 0.0   # (release 0.3.0) sums of more: Infinity


FLOWS = ("paid", "premiums", "notPaid", "unpaidShares", "unpaidBills", "hsa", "fsa")


def years(data, typed, flows=()):
    """The plan years' sums (see the module's docstring), from the assembled records' Costs rows, and the year's
    money oop.annotate worked out: flows, [(ISO day, one of FLOWS, amount)]. A calendar year is listed for every year
    outside the plan years with a claim or a flow in it."""
    events = {e.get("id") for e in data.get("events") or [] if isinstance(e, dict)}
    every = [c for c in data.get("costs") or [] if isinstance(c, dict) and c.get("id") in events
             and isinstance(c.get("d"), str) and len(c["d"]) >= 10]
    out = [{"start": p["start"], "end": p["end"], "plan": p["id"], "deductible": p["deductible"], "oop": p["oop"],
            "familyDeductible": p.get("familyDeductible"), "familyOop": p.get("familyOop"), "_rows": [], "_flows": []} for p in typed]
    cal = {}

    def year_of(d):
        y = next((y for y in out if y["start"] <= d <= y["end"]), None)
        if y is None:
            y = cal.get(d[:4])
            if y is None:
                y = cal[d[:4]] = {"start": d[:4] + "-01-01", "end": d[:4] + "-12-31", "plan": None, "deductible": None, "oop": None,
                                  "familyDeductible": None, "familyOop": None, "_rows": [], "_flows": []}
        return y

    for c in every:
        year_of(c["d"][:10])["_rows"].append(c)
    for d, what, v in flows:
        if isinstance(d, str) and len(d) >= 10 and what in FLOWS:
            year_of(d[:10])["_flows"].append((what, _money(v)))
    for y in out + list(cal.values()):
        alls, fl = y.pop("_rows"), y.pop("_flows")
        rs = [c for c in alls if _money(c.get("owe")) or _money(c.get("ded"))]
        y.update(towardDeductible=round(sum(_money(c.get("ded")) for c in rs), 2), share=round(sum(_money(c.get("owe")) for c in rs), 2),
                 claims=[c["id"] for c in rs], noSplit=sum(1 for c in rs if not isinstance(c.get("ded"), (int, float))),
                 insurancePaid=round(sum(_money(c.get("paid")) for c in alls), 2), claimCount=len(alls),
                 **{k: round(sum(v for w, v in fl if w == k), 2) for k in FLOWS})
        y["outOfPocket"] = round(y["unpaidShares"] + y["unpaidBills"] + y["paid"], 2)   # the one definition (oop.py)
    return sorted(out + list(cal.values()), key=lambda y: y["start"], reverse=True)


# ---------------------------------------------------------------- bills (#1128)
#
# A provider's bill, typed in on Costs: the date of service, the provider, the amount billed, and the due date when
# given. Its file, when there is one, is a document typed in on its own (the page saves it first, as hand entry saves
# a document: manual_items.py), which the bill names by its key; never read for numbers. Kept in cost_bills (schema
# version 52), as plan years are.
#
# A bill is lined up against a claim: the one a person chose (its key in "claim"), none ("claim": "", "no claim yet"),
# else the claim worked out the way payments are matched (oop.py): the provider sharing a word with the claim's, the
# date of service within BILL_DAYS days of the claim's, the amount billed the claim's share or its billed amount first,
# then the nearest in time (not one for over twice what was billed on all that provider's claims in those days: that is
# another visit's); one bill a claim. A claim imported later is offered then, as it's worked out each time.
# Served as data["oop"]["bills"]: [{id, service, provider, amount, due, claim (event id), match ("marked" | "auto" |
# None), none (said to have no claim yet), owe (the claim's share), paid (payments matched to that claim, or with no
# claim to the bill itself, its paidBy "auto": oop._pay_bills, #1193),
# payments ([i]), file (the document's event id), by, at, changed, changed_by, rev (#1563), and with a claim charge (the amount is
# all that was billed on it, or on that provider's claims of those days, and the plan covered some of it: no more than its
# share is asked for) and others (the shares of that provider's other claims in those days, the bill maybe for them too)}],
# newest service first.

BILL_DAYS = 3
MAX_BILLS = 2000
TEXT_MAX = 300


def check_bill(fields):
    """A bill as kept, from what was typed ({service, provider, amount, due}; claim and file kept as given), or
    PlanError saying why not."""
    body = {"service": day(fields.get("service"), "date of service").isoformat()}
    prov = " ".join(fields["provider"].split()) if isinstance(fields.get("provider"), str) else ""
    if not prov:
        raise PlanError("Type who the bill is from.")
    if len(prov) > TEXT_MAX:
        raise PlanError(f"The provider's name is at most {TEXT_MAX} characters.")
    body["provider"] = prov
    body["amount"] = amount(fields.get("amount"), "amount billed")
    if fields.get("due"):
        body["due"] = day(fields.get("due"), "due date").isoformat()
    for k in ("claim", "file"):
        v = fields.get(k)
        if v is not None:
            if not isinstance(v, str) or len(v) > 4000 or (k == "file" and not v):
                raise PlanError(f"The bill's {k} isn't one Sanguity keeps.")
            body[k] = v
    return body


def bills(db, pid):
    """The profile's bills as kept: {id, service, provider, amount, due?, claim?, file?, by, at, changed, changed_by,
    rev} (an export's "costBills"; rev: its version, stale.py, #1563)."""
    return [{**_listed(r, b), "rev": stale.rev(r)} for r, b in _rows(db, "cost_bills", pid)]


def bill(db, pid, eid):
    r = db.execute("SELECT body FROM cost_bills WHERE id=? AND profile_id=?", (eid, pid)).fetchone()
    return json.loads(crypto.dec(r["body"])) if r else None


def save_bill(db, pid, who, body, eid=None):
    """Add a bill (eid None) or change one; body as check_bill gives it. Call inside a transaction. Returns its id, or
    None when there's no such bill."""
    if eid is None and db.execute("SELECT COUNT(*) FROM cost_bills WHERE profile_id=?", (pid,)).fetchone()[0] >= MAX_BILLS:
        raise PlanError(f"A profile keeps at most {MAX_BILLS} bills.")
    return _save(db, "cost_bills", pid, who, body, eid)


def drop_bill(db, pid, eid):
    return _drop(db, "cost_bills", pid, eid, "bill")


def lined_up(data, kept, claim_paid, keys_of):
    """The bills served (see above). kept: bills(); claim_paid: {claim event id: (paid, [payment i])} from oop.py;
    keys_of(event) -> the keys it's found by (edits.marked_keys)."""
    from . import oop
    events = {e.get("id"): e for e in data.get("events") or [] if isinstance(e, dict)}
    by_key = {}
    for e in events.values():
        for k in keys_of(e):
            by_key.setdefault(k, e)
    claims = [c for c in data.get("costs") or [] if isinstance(c, dict) and c.get("id") in events
              and isinstance(c.get("d"), str) and str(c.get("status") or "") != "Replaced"]
    ckey = {}
    for c in claims:
        for k in keys_of(events[c["id"]]):
            ckey.setdefault(k, c)
    out, taken = [], set()
    for b in kept:
        x = {k: b.get(k) for k in ("id", "service", "provider", "amount", "due", "by", "at", "changed", "changed_by", "rev")}
        doc = by_key.get(b.get("file")) if b.get("file") else None
        x.update(claim=None, match=None, none=b.get("claim") == "", owe=None, paid=0.0, payments=[], paidBy=None,
                 file=doc["id"] if doc and doc.get("k") in ("document", "letter") else None)
        c = ckey.get(b.get("claim")) if b.get("claim") else None
        if c is not None:
            x["claim"], x["match"] = c["id"], "marked"
            taken.add(c["id"])
        out.append(x)
    # each bill not chosen for, with a claim BILL_DAYS days of it to a provider alike: one of the same amount (owed or
    # billed) first, then any, the nearest in time first, then by the bill's and the claim's id (oop._nearest: no list of
    # every pair, which with thousands of each took seconds and ran out of memory on every read of the profile)
    # (a bill whose chosen claim is gone isn't worked out instead)
    seekers = [(x["id"], date.fromisoformat(x["service"]).toordinal(), oop._cents(_money(x["amount"])),
                x["provider"], x)
               for x, b in zip(out, kept) if x["claim"] is None and not x["none"] and not b.get("claim")]
    items, asks = [], {}   # asks: a claim's billed amount, or its share where that's more
    for c in claims:
        try:
            d = date.fromisoformat(c["d"][:10]).toordinal()
        except ValueError:
            continue
        asks[c["id"]] = max(0.0, _money(c.get("billed")), _money(c.get("owe")))
        if asks[c["id"]] or not VOIDED.match(str(c.get("status") or "")):   # (a voided one, counted as $0, is no bill's)
            items.append((c["id"], d, {oop._cents(_money(c.get(k))) for k in ("owe", "billed")}, c.get("prov") or c.get("title"), c))
    # the claims of a day under each word of their provider, so a bill is held against all its provider's in a step or two
    alike = {c["id"]: oop.named(name) | oop.kinds(name) for _, _, _, name, c in items}
    on = {c["id"]: d for _, d, _, _, c in items}
    total, most = {}, {}   # (day, word) -> what its claims ask together; its claims, the one that asks most last
    for _, d, _, _, c in items:
        for w in alike[c["id"]]:
            total[d, w] = total.get((d, w), 0.0) + asks[c["id"]]
            most.setdefault((d, w), []).append(c)
    for v in most.values():
        v.sort(key=lambda c: (asks[c["id"]], -c["id"]))

    def shared(x, c):   # the words a bill's provider and a claim's have in common: those that tell them apart, else the kind of place
        return oop.named(x["provider"]) & alike[c["id"]] or oop.kinds(x["provider"]) & alike[c["id"]]

    def days(sums, x, ws, ds=None):   # sums' largest over the words, of the bill's days
        day = date.fromisoformat(x["service"]).toordinal()
        return round(max((sum(sums.get((d, w), 0.0) for d in ds or range(day - BILL_DAYS, day + BILL_DAYS + 1)) for w in ws), default=0.0), 2)

    def link(x, c):
        # a bill for over twice what the claim asks is another's of that provider's that day, where one asks enough, or one
        # for several claims; far more than all of theirs in its days, it's left for a person to choose
        amount, ws = _money(x["amount"]) - 0.005, shared(x, c)
        if 2 * asks[c["id"]] < amount:
            best = c
            for w in ws:
                v = most[on[c["id"]], w]
                while v and v[-1]["id"] in taken:
                    v.pop()
                if v and asks[v[-1]["id"]] > asks[best["id"]]:
                    best = v[-1]
            if 2 * asks[best["id"]] >= amount:
                c = best
            elif asks[c["id"]] and 2 * days(total, x, ws) < amount:
                return
        x["claim"], x["match"] = c["id"], "auto"
        taken.add(c["id"])

    free_bill, free_claim = (lambda x: x["claim"] is None), (lambda c: c["id"] not in taken)
    oop._nearest_named(seekers, items, -BILL_DAYS, BILL_DAYS, free_bill, free_claim, link)
    oop._nearest_named([(i, d, "*", w, x) for i, d, _, w, x in seekers], [(i, d, ("*",), w, c) for i, d, _, w, c in items],
                 -BILL_DAYS, BILL_DAYS, free_bill, free_claim, link)
    # what a bill asks beyond its claim's share (costs.js billsBeyond) leaves out a full charge, and other claims' shares
    billed, owed = {}, {}   # (day, word) -> of the claims no bill is lined up with
    for _, d, _, _, c in items:
        if c["id"] not in taken:
            for w in alike[c["id"]]:
                billed[d, w] = billed.get((d, w), 0.0) + max(0.0, _money(c.get("billed")))
                owed[d, w] = owed.get((d, w), 0.0) + max(0.0, _money(c.get("owe")))
    by_id = {c["id"]: c for c in claims}
    for x in out:
        if x["claim"] is not None:
            c = by_id[x["claim"]]
            x["owe"], own, amount = _money(c.get("owe")), _money(c.get("billed")), _money(x["amount"])
            ws = shared(x, c) if c["id"] in alike else ()
            covered = not VOID_STATUS.search(str(c.get("status") or "").replace("_", " ")) and (x["owe"] > 0 or _money(c.get("paid")) > 0)
            x["charge"] = covered and any(abs(own + more - amount) < 0.005 for more in (
                0.0, *(days(billed, x, [w], ds) for w in ws for ds in ([on[c["id"]]], None))))
            x["others"] = 0.0 if abs(own - amount) < 0.005 else days(owed, x, ws)
            x["paid"], x["payments"] = claim_paid.get(x["claim"], (0.0, []))
    return sorted(out, key=lambda x: (x["service"], x["id"]), reverse=True)
