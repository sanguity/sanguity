"""Out-of-pocket costs (#55): where each amount came from, HSA/FSA tags, payments matched to claims, and nothing
counted twice. records._assemble calls annotate() last, and the Costs tab reads what it adds as data["oop"].

A profile's out-of-pocket amounts arrive four ways:

  typed     payments typed in on the Import page (manual_items.py, kind "payment"), maybe with a receipt (a
            "document" event of the same import) and an HSA/FSA tag
  file      payments from a payments spreadsheet uploaded (importers/payments_csv.py, #1163): their source keys say
            so ("payments-csv:"), loaded back in from a Sanguity export too
  records   payments imported with other records (a Sanguity data.json loaded back in, build.py's payments.json):
            any other outOfPocket.payments entry an import other than hand entry brought
  claim     a claim's patient responsibility (its Costs row's "owe"), as the insurer reported it

Each is said one way wherever it's shown (SRC_LABELS: the Costs tab says the same, costs.js OOP_SRC, and the tax-year
report's CSV). Sanguity connects to no bank, card or HSA account: payments are what was typed in or uploaded (#1163).

The same money can arrive two of those ways, so annotate() works out, for every payment and every claim share:

  dup       a payment that is another one, arrived from another import: the same amount, within DUP_DAYS days, to
            a payee with a word in common (or no payee), and evidence it's the same one (#1193): they came different
            ways (typed, a file, records), or are of the same day, or have the same reference (a memo with a digit,
            from files or records, that only they carry: _refs); paired one to one, the nearest first. The one from the earlier import is counted; this one is listed
            beside it but not counted. A mark {"same": false} says they are two payments; {"same": true} says a
            payment is the one it may be (its "twin") without that evidence: the same copay typed in after each of
            three visits is three payments until a person says otherwise. In an export loaded (one import), payments
            are of another import where the export says so (VIA, stamp) or they were recorded another way (typed, a
            file), so a payment counted once there is counted once here (#1190).
  claim     the claim a payment paid. Typed or marked links first (a mark {"claim": <claim's key>}); then, for
            payments with no link and no mark {"claim": ""} ("no claim"), the claim whose share is the same
            amount, dated from MATCH_BEFORE days before to MATCH_AFTER days after it, with a payee sharing a word
            with the provider: the nearest in time, one payment per claim. Premiums and refunds are never matched.
  counted   a claim share is counted only while no payment is matched to it: once one is, the payments are what
            was paid (a bill can be reduced, or paid in parts), so the share isn't added to them.
  hsa       "HSA", "FSA" or None: a mark, else what was typed, else read from what it was paid with (its
            "account": "HSA", "Health savings", "FSA", "Flexible spending").
  premium   a payment for insurance (its "For" says premium): never matched to a claim, and never out of pocket

Out of pocket is one figure, defined here and nowhere else (#1163): what care cost you, the claims' shares counted
(no payment matched) and what's left of the bills with no claim (#1379), plus the payments for care, each counted
once; premiums are never in it, and are shown on
their own line. costplan.years sums it per plan or calendar year (Costs' Summary) from the flows annotate() works
out; the page adds up the same rows for a period (costs.js oopFigures), and the tax-year report lists premiums apart.

Marks are what a person said about one payment or claim share on the Costs tab, kept in the cost_marks table
(schema version 27): {"hsa": "HSA" | "FSA" | "", "claim": <claim key> | "", "same": false | true}, each field present only
when said ("" is "none"; a field left out is worked out). Like edits (edits.py), a mark belongs to the profile, not
to an import, and finds its payment or claim again by key: a payment's own key ("manual:h:...") or, for an export's
payments, which have none, "pay:h:" and a hash of its date, payee, amount, account and memo; a claim's event key
(edits.key_of). A mark whose payment or claim is gone stays until its record comes back.

data["oop"] (only when the profile has payments, marks, claims or plan years, so records with none are served as
before):
  payments  [{i (place in outOfPocket.payments), key, src, imp, hsa, hsaFrom, premium, claim (event id), match, dup
             (i of the payment counted instead), twin (i of one it may be, for a mark {"same": true}), receipt
             (event id), marked (any mark), noClaim (a person said it paid no claim, a mark {"claim": ""}; #1410: apart
             from its other marks, so a payment only tagged HSA isn't read as paying no claim)}]
  claims    [{id (event id), key, owe, by ([i] matched), paid, counted, hsa, marked}]   claim shares over zero
  plans     the plan years typed in (costplan.plans, #1127)
  bills     the bills typed in, each lined up against a claim (costplan.lined_up, #1128); one with no claim is paid
            by the payments matched to it (_pay_bills, #1193, #1355): each payment's "bill" is its id, the bill's
            "left" what's still not paid
  years     the deductible and out-of-pocket sums per plan year, or calendar year outside them, with the year's
            payments, premiums and what's not yet paid (costplan.years, flows())
Never stored from an import (records.SERVED): an export's data.json has it, worked out again when loaded.
"""
import bisect, hashlib, json, math, re
from datetime import date

from . import costplan, crypto, db as dbm, edits, security as sec

DUP_DAYS = 3
MATCH_BEFORE, MATCH_AFTER = 3, 180
HSA_TAGS = ("HSA", "FSA")
SRC_LABELS = {"typed": "Typed in by you", "file": "From a payments file you uploaded", "records": "Imported with your records"}
PREMIUM = re.compile(r"premium", re.I)
_WORDS_IGNORED = {"the", "and", "inc", "llc", "pllc", "ltd", "corp", "dba", "of", "for", "fictional", "payment", "pmt",
                  "bill", "medical", "health", "center", "services", "group", "associates", "hospital", "clinic", "dr"}


# ---------------------------------------------------------------- keys

def _h(*fields):
    return hashlib.sha256("\x1f".join(" ".join(str(f if f is not None else "").split()).lower() for f in fields)
                          .encode("utf-8")).hexdigest()[:16]


def payment_key(p):
    k = p.get("key")
    if isinstance(k, str) and k.strip():
        return k
    amount = p.get("amount")
    if isinstance(amount, (int, float)):
        try:
            amount = f"{amount:.2f}"
        except OverflowError:   # (#1217) an int past the largest float (1e999 as 400 digits), kept before it was refused
            amount = "too large"
    return "pay:h:" + _h(p.get("d"), p.get("payee"), amount, p.get("account"), p.get("memo"))


VIA = "via"   # (#1190) a payment's import, as an export stamps it: "<import id>", after an earlier one "<id>/<earlier>"


def stamp(data, imps):
    """For Export everything (records._assemble raw), in place: each payment of data's outOfPocket.payments with the
    import it came from here (imps[i], payment i's) in VIA, before the one an earlier export gave it, so once the export
    is loaded as one import, payments that came from two imports are still two to compare (annotate's dup), and those
    of one import still never are. Never the payments' other fields, nor their keys."""
    pays = (data.get("outOfPocket") or {}).get("payments") if isinstance(data.get("outOfPocket"), dict) else None
    if not isinstance(pays, list):
        return
    data["outOfPocket"] = {**data["outOfPocket"], "payments": [
        {**p, VIA: "/".join(str(x) for x in (imps[i], p.get(VIA)) if x not in (None, ""))} if isinstance(p, dict) and i < len(imps) else p
        for i, p in enumerate(pays)]}


def _came(p):
    """Where a payment of annotate()'s came from, for the same-payment check: its import, the import an export said it
    came from (VIA), and how it was recorded (typed, a file, other records: an export made before #1190 says no VIA)."""
    return p["imp"], str(p["_p"].get(VIA) or ""), p["src"]


def source(fmt, key):
    """Where a payment came from (SRC_LABELS' key): typed in, a payments file uploaded, or other records."""
    if fmt == "manual" or str(key).startswith("manual:"):   # typed in here, or loaded back in from an export of it
        return "typed"
    return "file" if fmt == "payments-csv" or str(key).startswith("payments-csv:") else "records"


def target_hash(key):
    return sec.pepper_mac(b"sanguity cost mark\x00" + key.encode("utf-8")).hex()[:32]


# ---------------------------------------------------------------- marks

class MarkError(ValueError):
    """A mark that can't be made, said in plain language."""


def marks(db, pid):
    """{key: value} of the profile's marks."""
    return {crypto.dec(r["target_key"]): json.loads(crypto.dec(r["value"]))
            for r in db.execute("SELECT target_key, value FROM cost_marks WHERE profile_id=?", (pid,))}


def set_mark(db, pid, uid, key, **said):
    """Change the mark on key: each field given is set ("" for none), or with None taken away (worked out again).
    A mark left with nothing is removed. Call inside a transaction. Returns the mark as it is now ({} when none)."""
    th = target_hash(key)
    r = db.execute("SELECT id, value FROM cost_marks WHERE profile_id=? AND target=?", (pid, th)).fetchone()
    value = json.loads(crypto.dec(r["value"])) if r else {}
    for f, v in said.items():
        if v is None:
            value.pop(f, None)
        else:
            value[f] = v
    if r:
        db.execute("DELETE FROM cost_marks WHERE id=?", (r["id"],))
    if value:
        db.execute("INSERT INTO cost_marks(profile_id, target, target_key, value, created_by, at) VALUES(?, ?, ?, ?, ?, ?)",
                   (pid, th, crypto.enc(key), crypto.enc(json.dumps(value, separators=(",", ":"))), uid, dbm.now()))
    from . import records
    records._bump(db, pid)
    return value


# ---------------------------------------------------------------- working it out

def _day(d):
    try:
        return date.fromisoformat(str(d)[:10]).toordinal()
    except (TypeError, ValueError):
        return None


def words(name):
    """The words of a payee or provider that tell it apart ("Lakeside Clinic (fictional)" -> {"lakeside"})."""
    return {w for w in re.findall(r"[a-z0-9]+", str(name or "").lower()) if len(w) >= 3 and w not in _WORDS_IGNORED}


def _alike(a, b):
    wa, wb = words(a), words(b)
    return not wa or not wb or bool(wa & wb)


def _account_tag(account):
    a = str(account or "")
    if re.search(r"\bHSA\b|health\s+savings", a, re.I):
        return "HSA"
    if re.search(r"\bFSA\b|flexible\s+spending", a, re.I):
        return "FSA"
    return None


def _money(x):   # (#1217) never NaN, Infinity or an int past the largest float: as costplan._money
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return 0.0
    try:
        v = float(x)
    except OverflowError:   # 1e999 written as 400 digits
        return 0.0
    return round(v, 2) if math.isfinite(v) else 0.0


def _ref(p):
    """A payment's memo as a reference may be one (it has a digit: "Ref 4471", a check number), else None."""
    memo = " ".join(str(p.get("memo") or "").split()).lower()
    return memo if re.search(r"\d", memo) else None


def _refs(out_p):
    """The memos that tell one payment apart: each carried only by the same payment arriving again (#1193). A memo
    is no reference when it is typed in (a note, "HSA card 1234", typed on each copay), when one import has it twice,
    or when payments of other amounts or more than DUP_DAYS days apart carry it (a card's number on every row of a
    bank's file, "DEBIT CARD 4471")."""
    by = {}
    for p in out_p:
        ref = _ref(p["_p"])
        if ref is not None:
            by.setdefault(ref, []).append(p)
    refs = set()
    for ref, ps in by.items():
        days = [p["_day"] for p in ps]
        if (len(ps) >= 2 and all(p["src"] != "typed" for p in ps) and len({p["imp"] for p in ps}) == len(ps)
                and len({round(p["_amt"], 2) for p in ps}) == 1 and None not in days and max(days) - min(days) <= DUP_DAYS):
            refs.add(ref)
    return refs


def _same_payments(out_p):
    """Mark each payment that is another one arriving again (its "dup"), and each that may be but has no evidence it
    is (its "twin", for a person to say so). Candidates: from other imports, the same amount, within DUP_DAYS days, a
    payee alike, neither marked {"same": false}. They are the same payment only with evidence of it: they came
    different ways (typed, a file, records), or are of the same day, or have the same reference, or a person marked
    one {"same": true}. Paired one to one, the nearest in time first: a payment counted takes at most one from each
    other import, and one that stands in for another is never folded in turn. The earlier import's is counted."""
    cands, refs = [], _refs(out_p)
    for a_n, a in enumerate(out_p):
        if a["_m"].get("same") is False or a["_day"] is None:
            continue
        for b in out_p[a_n + 1:]:
            if b["_m"].get("same") is False or b["_day"] is None or _came(b) == _came(a):
                continue
            gap = abs(a["_day"] - b["_day"])
            if abs(a["_amt"] - b["_amt"]) < 0.005 and gap <= DUP_DAYS and _alike(a["_p"].get("payee"), b["_p"].get("payee")):
                ref = _ref(a["_p"])
                sure = (a["src"] != b["src"] or gap == 0 or (ref in refs and ref == _ref(b["_p"]))
                        or a["_m"].get("same") is True or b["_m"].get("same") is True)
                cands.append((0 if sure else 1, gap, a["i"], b["i"], a, b))
    cands.sort(key=lambda t: t[:4])
    took = {}   # i of a payment counted: where those it has taken one from came from (_came)
    for unsure, _, _, _, a, b in cands:
        first, second = (a, b) if (a["imp"] or 0) <= (b["imp"] or 0) else (b, a)
        if unsure or first["dup"] is not None or second["dup"] is not None or second["i"] in took \
                or _came(second) in took.get(first["i"], ()):
            continue
        second["dup"] = first["i"]
        took.setdefault(first["i"], set()).add(_came(second))
        if first["hsa"] is None and first["hsaFrom"] != "marked" and second["hsa"]:   # what the other one says
            first["hsa"], first["hsaFrom"] = second["hsa"], second["hsaFrom"]          # fills in what this one lacks
        if first["receipt"] is None:
            first["receipt"] = second["receipt"]
    for unsure, _, _, _, a, b in cands:   # the nearest that may be the same, for a person to say so
        if unsure and a["dup"] is None and b["dup"] is None:
            later, other = (b, a) if (a["imp"] or 0) <= (b["imp"] or 0) else (a, b)
            if later["twin"] is None and later["i"] not in took:
                later["twin"] = other["i"]


def annotate(db, pid, data, imps=()):
    """Add data["oop"] (see the module's docstring) to the assembled records; imps[i] is the import payment i came
    from. Returns data."""
    data.pop("oop", None)   # never one an import brought along
    pays = ((data.get("outOfPocket") or {}).get("payments")) if isinstance(data.get("outOfPocket"), dict) else None
    pays = pays if isinstance(pays, list) else []
    said = marks(db, pid)
    typed, kept = costplan.plans(db, pid), costplan.bills(db, pid)
    if not pays and not said and not typed and not kept and not any(isinstance(c, dict) for c in data.get("costs") or []):
        return data
    imports = data.get("imports") or {}
    events = {e.get("id"): e for e in data.get("events") or [] if isinstance(e, dict)}
    by_key = {}
    for e in events.values():
        for k in edits.marked_keys(e):
            by_key.setdefault(k, e)
    out_p = []
    for i, p in enumerate(pays):
        if not isinstance(p, dict):
            continue
        key = payment_key(p)
        imp = imps[i] if i < len(imps) else None
        fmt = (imports.get(str(imp)) or {}).get("format")
        m = said.get(key) or {}
        if m.get("hsa") is not None:
            hsa, src_tag = (m["hsa"] or None), "marked"
        elif p.get("hsa") in HSA_TAGS:
            hsa, src_tag = p["hsa"], "typed"
        else:
            hsa = _account_tag(p.get("account"))
            src_tag = "account" if hsa else None
        receipt = by_key.get(p.get("receipt")) if p.get("receipt") else None
        out_p.append({"i": i, "key": key, "src": source(fmt, key), "imp": imp,
                      "hsa": hsa, "hsaFrom": src_tag, "premium": bool(PREMIUM.search(str(p.get("group") or ""))),
                      "claim": None, "match": None, "dup": None, "twin": None, "bill": None,
                      "receipt": receipt["id"] if receipt else None, "marked": bool(m), "noClaim": m.get("claim") == "",
                      "_p": p, "_m": m, "_day": _day(p.get("d")), "_amt": _money(p.get("amount"))})

    _same_payments(out_p)
    counted = [p for p in out_p if p["dup"] is None]

    # claim shares
    claims, ckeys = [], {}
    for c in data.get("costs") or []:
        if not isinstance(c, dict) or c.get("id") not in events or _money(c.get("owe")) < 0.01:
            continue
        key, keys = edits.key_of(events[c["id"]]), edits.marked_keys(events[c["id"]])   # (#1190) as imported, any edit made
        m = next((said[k] for k in keys if k in said), {})
        x = {"id": c["id"], "key": key, "owe": _money(c.get("owe")), "by": [], "paid": 0.0, "counted": 0.0,
             "hsa": (m.get("hsa") or None), "marked": bool(m), "_d": _day(c.get("d")), "_prov": c.get("prov") or c.get("title")}
        claims.append(x)
        for k in keys:
            ckeys.setdefault(k, x)

    def link(p, cl, how):
        p["claim"], p["match"] = cl["id"], how
        cl["by"].append(p["i"])
        cl["paid"] = round(cl["paid"] + p["_amt"], 2)

    # linked by a person first, then worked out
    for p in counted:
        k = p["_m"].get("claim") or p["_p"].get("claim")
        if k and k in ckeys:
            link(p, ckeys[k], "marked" if p["_m"].get("claim") else "typed")
    pairs = []
    for p in counted:
        if p["claim"] is not None or p["_m"].get("claim") == "" or p["_day"] is None or p["_amt"] <= 0:
            continue
        if p["premium"]:
            continue
        for cl in claims:
            if cl["by"] or cl["_d"] is None or abs(cl["owe"] - p["_amt"]) >= 0.005:
                continue
            gap = p["_day"] - cl["_d"]
            if -MATCH_BEFORE <= gap <= MATCH_AFTER and _alike(p["_p"].get("payee"), cl["_prov"]):
                pairs.append((abs(gap), p["i"], cl["id"], p, cl))
    pairs.sort(key=lambda t: t[:3])
    for _, _, _, p, cl in pairs:
        if p["claim"] is None and not cl["by"]:
            link(p, cl, "auto")
    for cl in claims:
        cl["counted"] = 0.0 if cl["by"] else cl["owe"]

    bills = costplan.lined_up(data, kept, {c["id"]: (c["paid"], c["by"]) for c in claims}, edits.marked_keys)
    _pay_bills(counted, bills)
    data["oop"] = {"payments": [{k: v for k, v in p.items() if not k.startswith("_")} for p in out_p],
                   "claims": [{k: v for k, v in c.items() if not k.startswith("_")} for c in claims],
                   "plans": typed, "years": costplan.years(data, typed, flows(data, counted, claims, bills)), "bills": bills}
    return data


def _pay_bills(counted, bills):
    """A bill with no claim (self-pay, "no claim yet", or its claim's import undone) is paid by the payments matched
    to it (#1193, #1355), each payment one bill's at most, and only one counted for care and paying no claim:
      one       the bill's amount, dated from MATCH_BEFORE days before to MATCH_AFTER days after its date of service,
                a payee sharing a word with its provider (or none): the nearest in time
      parts     for a bill still with none, oldest first: the payments in those days to a payee sharing a word with
                its provider, each less than the bill, taken in date order while their sum stays within it, and
                matched only when they add up to it exactly (two $150 payments for a $300 bill); a sum short of it
                is left unmatched, never guessed to be this bill's (the person changes the bill's amount)
    Sets the bill's paid (the sum), payments, paidBy ("auto") and left (what's still not
    paid: the amount less what was paid, never below 0; None for a bill with a claim, whose share is counted instead),
    and the payment's bill and match ("auto")."""
    open_ = {b["id"]: b for b in bills if b.get("claim") is None}
    for b in bills:
        b["left"] = None if b.get("claim") is not None else _money(b.get("amount"))

    def link(p, b, how):
        p["bill"], p["match"] = b["id"], how
        b["payments"].append(p["i"])
        b["paid"] = round(b["paid"] + p["_amt"], 2)
        b["paidBy"] = how
        b["left"] = round(max(0.0, _money(b.get("amount")) - b["paid"]), 2)

    def free(p):
        return p["claim"] is None and not p["premium"] and p["bill"] is None

    # each payment's and bill's day and words worked out once, and each bill looking only at the payments in its days
    # (sorted by date): every bill looking through every (payment, bill) pair took minutes on every read of a profile
    # with thousands of each
    named = {b["id"]: words(b.get("provider")) for b in open_.values()}
    pays = sorted((p for p in counted if free(p) and p["_day"] is not None and p["_amt"] > 0), key=lambda p: (p["_day"], p["i"]))
    on, payee = [p["_day"] for p in pays], [words(p["_p"].get("payee")) for p in pays]

    def near(b):   # (index in pays, days apart) of the payments in the bill's days to a payee alike its provider
        d, w = _day(b.get("service")), named[b["id"]]
        if d is None:
            return
        for k in range(bisect.bisect_left(on, d - MATCH_BEFORE), bisect.bisect_right(on, d + MATCH_AFTER)):
            if not (payee[k] and w) or payee[k] & w:
                yield k, abs(on[k] - d)

    one = [(gap, pays[k]["i"], b["id"], pays[k], b) for b in open_.values() for amount in (_money(b.get("amount")),)
           for k, gap in near(b) if abs(amount - pays[k]["_amt"]) < 0.005]
    one.sort(key=lambda t: t[:3])
    for _, _, _, p, b in one:
        if p["bill"] is None and not b["payments"]:
            link(p, b, "auto")
    for b in sorted(open_.values(), key=lambda b: (str(b.get("service") or ""), b["id"])):
        amount = _money(b.get("amount"))
        if b["payments"] or amount <= 0 or not named[b["id"]]:
            continue
        took, total = [], 0.0
        for k, _ in near(b):   # in date order
            p = pays[k]
            if p["bill"] is None and p["_amt"] < amount - 0.005 and payee[k] & named[b["id"]] and total + p["_amt"] <= amount + 0.005:
                took.append(p)
                total = round(total + p["_amt"], 2)
        if len(took) > 1 and abs(total - amount) < 0.005:
            for p in took:
                link(p, b, "auto")


def flows(data, counted, claims, bills):
    """The money of each day, for costplan.years: [(ISO day, what, amount)], what one of costplan.FLOWS. A payment
    counted is paid (for care) or premiums; a claim's share counted is unpaidShares and notPaid; what's left of a bill
    with no claim (its "left", _pay_bills) is unpaidBills and notPaid; an HSA or FSA tag adds it to hsa or fsa too."""
    days = {c.get("id"): str(c.get("d") or "")[:10] for c in data.get("costs") or [] if isinstance(c, dict)}
    out = []
    for p in counted:
        d = str(p["_p"].get("d") or "")[:10]
        out.append((d, "premiums" if p["premium"] else "paid", p["_amt"]))
        if p["hsa"]:
            out.append((d, p["hsa"].lower(), p["_amt"]))
    for cl in claims:
        if cl["counted"]:
            d = days.get(cl["id"], "")
            out += [(d, "unpaidShares", cl["counted"]), (d, "notPaid", cl["counted"])]
            if cl["hsa"]:
                out.append((d, cl["hsa"].lower(), cl["counted"]))
    for b in bills:
        if b.get("claim") is None and b.get("left") and b.get("service"):
            out += [(b["service"], "unpaidBills", b["left"]), (b["service"], "notPaid", b["left"])]
    return out
