"""Out-of-pocket costs (#55): where each amount came from, HSA/FSA tags, payments matched to claims, and nothing
counted twice. records._assemble calls annotate() last, and the Costs tab reads what it adds as data["oop"].

A profile's out-of-pocket amounts arrive these ways:

  typed     payments typed in on the Import page (manual_items.py, kind "payment"), maybe with a receipt (a
            "document" event of the same import) and an HSA/FSA tag
  file      payments from a payments spreadsheet uploaded (importers/payments_csv.py, #1163): their source keys say
            so ("payments-csv:"), loaded back in from a Sanguity export too
  firefly   payments from a Firefly III transactions export uploaded (importers/payments_firefly.py, #1164): keyed
            "payments-firefly:", and loaded back in the same way (FILE_SOURCES: each payments file's format and source)
  ofx       payments from an OFX or QFX download uploaded (importers/payments_ofx.py, #1164): keyed "payments-ofx:",
            loaded back in the same way
  qif       payments from a QIF file uploaded (importers/payments_qif.py, #1164): keyed "payments-qif:", loaded back
            in the same way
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
            with the provider (one that tells it apart, not "pharmacy" or "clinic"; a name with none only the same name:
            words, named; then, where one side says no more than the kind of place, "Pharmacy" for CVS Pharmacy, that kind:
            _rounds): the nearest in time, one payment per claim. Then, for a claim still with none, a payment of the
            amount of the bill lined up with it, or payments to that provider that add up to the share, or the bill,
            exactly (_pay_shares); a sum short of it is left unmatched. Premiums and refunds are never matched.
  counted   a claim share is counted only while no payment is matched to it: once Sanguity matches one, the payments
            are what was paid (a bill can be reduced, or paid in parts), so the share isn't added to them. Payments a
            person linked (match "marked" or "typed") are added up: what they leave of the share is still counted
            (_left), until they reach it, or the amount of the bills lined up with the claim where those ask less (not a
            bill for the balance: _dues); a refund linked is taken off; a
            payment that isn't linked and is exactly what's left, or several that add up to it, is matched to it last
            of all (_pay_rest). One not linked that may have paid part of a share is asked about in Waiting for you
            (look.part_payments); said not to have, it's never matched to that claim here (lookmarks.py). A claim with a negative share (a reversal, sent as a claim of its own) comes off what's
            counted of the same provider's other claims of that day, the one of its amount first, never below 0
            (_reversed: each claim's "back").
  hsa       "HSA", "FSA" or None: a mark, else what was typed, else read from what it was paid with (its
            "account": "HSA", "Health savings", "FSA", "Flexible spending"), else the tag of the claim it paid (hsaFrom
            "claim"): a share tagged before its payment came keeps its place in the HSA's or FSA's total.
  premium   a payment for insurance (its "For" says premium): never matched to a claim, and never out of pocket

Out of pocket is one figure, defined here and nowhere else (#1163): what care cost you, the claims' shares counted
(no payment matched, or what's left of one paid in part) and what's left of the bills with no claim (#1379), plus the payments for care, each counted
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
  claims    [{id (event id), key, owe, by ([i] matched), paid, counted, back (what a reversal took off it), hsa, marked}]
            claim shares over zero; owe less counted and back is what's paid of a share still counted in part
  plans     the plan years typed in (costplan.plans, #1127)
  bills     the bills typed in, each lined up against a claim (costplan.lined_up, #1128); one with no claim is paid
            by the payments matched to it (_pay_bills, #1193, #1355): each payment's "bill" is its id, the bill's
            "left" what's still not paid
  years     the deductible and out-of-pocket sums per plan year, or calendar year outside them, with the year's
            payments, premiums and what's not yet paid (costplan.years, flows())
Never stored from an import (records.SERVED): an export's data.json has it, worked out again when loaded.
"""
import bisect, functools, hashlib, heapq, json, math, re
from datetime import date

from . import costplan, crypto, db as dbm, edits, lookmarks, security as sec
from .importers import common

DUP_DAYS = 3
MATCH_BEFORE, MATCH_AFTER = 3, 180
# how far the matching looks, far past what one person's records hold, so a crafted file can't make every read slow:
MAX_PARTS = 1000   # the free payments to a payee alike looked at for a bill paid in parts (_pay_bills)
MAX_LOOKS = 200_000   # and in all, for the claims' shares paid in parts (_pay_shares)
MAX_BACK = 12      # the latest links gone back over for a claim settled before them (_pay_rest), and then none of them
MAX_WORDS = 32     # the words of a payee or provider compared (words)
MAX_NAME = 4096    # the characters of a payee or provider those are looked for in (words)
MAX_MONEY = common.MAX_MONEY   # an amount past it is none (_money)
MAX_SAME = 64      # the payments of one amount within DUP_DAYS days looked at after each, for one sent again (_same_payments)
HSA_TAGS = ("HSA", "FSA")
SRC_LABELS = {"typed": "Typed in by you", "file": "From a payments file you uploaded", "firefly": "From a Firefly III file you uploaded",
              "ofx": "From an OFX or QFX file you uploaded", "qif": "From a QIF file you uploaded",
              "records": "Imported with your records"}
FILE_SOURCES = {"payments-csv": "file", "payments-firefly": "firefly", "payments-ofx": "ofx",
                "payments-qif": "qif"}   # a payments file's format (its keys' prefix): its source
PREMIUM = re.compile(r"premium", re.I)
_WORDS_IGNORED = {"the", "and", "inc", "llc", "pllc", "ltd", "corp", "dba", "of", "for", "fictional", "payment", "pmt",
                  "bill", "medical", "health", "center", "services", "group", "associates", "hospital", "clinic", "dr"}
# what kind of care a place gives: two pharmacies aren't alike by the word (words, _same_name)
_KINDS = {"pharmacy", "pharmacies", "drug", "drugs", "store", "physical", "therapy", "imaging", "radiology", "dental", "dentistry",
          "vision", "eye", "optical", "urgent", "care", "laboratory", "laboratories", "lab", "labs", "counseling", "surgery",
          "surgical", "pediatrics", "dermatology"}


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
    """Where a payment came from (SRC_LABELS' key): typed in, a payments file uploaded (FILE_SOURCES: its import's
    format, or its key's prefix when loaded back in from an export), or other records."""
    if fmt == "manual" or str(key).startswith("manual:"):   # typed in here, or loaded back in from an export of it
        return "typed"
    return FILE_SOURCES.get(str(fmt)) or FILE_SOURCES.get(str(key).split(":", 1)[0]) or "records"


def target_hash(key):
    return sec.pepper_mac(b"sanguity cost mark\x00" + key.encode("utf-8")).hex()[:32]


# ---------------------------------------------------------------- marks

class MarkError(ValueError):
    """A mark that can't be made, said in plain language."""


def marks(db, pid):
    """{key: value} of the profile's marks, in the order their payments were linked (set_mark)."""
    return {crypto.dec(r["target_key"]): json.loads(crypto.dec(r["value"]))
            for r in db.execute("SELECT target_key, value FROM cost_marks WHERE profile_id=? ORDER BY id", (pid,))}


def set_mark(db, pid, uid, key, **said):
    """Change the mark on key: each field given is set ("" for none), or with None taken away (worked out again).
    A mark left with nothing is removed. One given another claim goes last (annotate's order of links), else it keeps its
    place. Call inside a transaction. Returns the mark as it is now ({} when none)."""
    th = target_hash(key)
    r = db.execute("SELECT id, value FROM cost_marks WHERE profile_id=? AND target=?", (pid, th)).fetchone()
    value = json.loads(crypto.dec(r["value"])) if r else {}
    was = value.get("claim")
    for f, v in said.items():
        if v is None:
            value.pop(f, None)
        else:
            value[f] = v
    if r and value and value.get("claim") == was:
        db.execute("UPDATE cost_marks SET value=?, created_by=?, at=? WHERE id=?", (crypto.enc(json.dumps(value, separators=(",", ":"))), uid, dbm.now(), r["id"]))
    elif r:
        db.execute("DELETE FROM cost_marks WHERE id=?", (r["id"],))
    if value and not (r and value.get("claim") == was):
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


def words(name, ignored=_WORDS_IGNORED | _KINDS):
    """The words of a payee or provider that tell it apart ("Lakeside Clinic (fictional)" -> {"lakeside"}): the first
    MAX_WORDS of them in its first MAX_NAME characters, as no name has more, so a crafted name of thousands isn't looked up
    word by word, or read to its end, on every read."""
    out = {}
    for m in re.finditer(r"[a-z0-9]+", str(name or "")[:MAX_NAME].lower()):
        w = m.group()
        if len(w) >= 3 and w not in ignored:
            out[w] = None
            if len(out) >= MAX_WORDS:
                break
    return set(out)


def named(name):
    """A payee's or provider's words() for _nearest, or, for a name with none ("The Medical Center", "Physical Therapy"),
    the whole name as one: alike the same name only, not every other. Empty for no name."""
    return words(name) or ({"=" + n} if (n := " ".join(str(name or "")[:MAX_NAME].lower().split())) else set())


def kinds(name):
    """The words of a payee or provider that say the kind of place, for _rounds: "Pharmacy", "Physical therapy", "Hospital". Not
    care or store alone, which two kinds share."""
    return words(name, _WORDS_IGNORED - {"hospital", "clinic"} | {"care", "store"}) & (_KINDS | {"hospital", "clinic"})


def _rounds():
    """How names are compared, in turn, each for what the ones before left: [(a seeker's name -> its words, an item's)]. By
    named; then, where one of the two has no word that tells it apart ("Pharmacy" typed for CVS Pharmacy), by the kind of
    place both say. Two that each have one (Walgreens, CVS) are never compared by it."""
    plain, telling = (lambda n: set() if words(n) else kinds(n)), (lambda n: kinds(n) if words(n) else set())
    return [tuple(map(_once, how)) for how in ((named, named), (plain, kinds), (telling, plain))]


def _once(f):
    """f(name), each name's worked out once as long as this is kept: thousands of payments may go to one payee."""
    got = functools.lru_cache(maxsize=None)(f)
    return lambda name: got(str(name or "")[:MAX_NAME])   # (all that's read of one)


def _alike(a, b):
    """Whether two payees may be one, for the same payment arriving twice: (words, words with the kinds of care) of each. A
    word that tells them apart in common; where either has none, any word, or a name with none at all."""
    if a[0] and b[0]:
        return bool(a[0] & b[0])
    return not a[1] or not b[1] or bool(a[1] & b[1])


def _cents(x):
    """A sum of money (rounded to cents, as _money gives it) in whole cents: two are within half a cent of each other
    exactly when these are equal. One past what a float holds in cents (1e307 kept by an import) is its own key."""
    v = x * 100
    return round(v) if math.isfinite(v) else ("past", x)


def _toks(w):
    """The keys _nearest files an item under, or looks a seeker up by: every item under "*all"; an
    item with no words under "*none", else under each of its words. A seeker with no words is alike every item; one with
    words, those under its words and "*none"."""
    return list(w) + ["*none"] if w else ["*all"]


def _nearest_named(seekers, items, *how):
    """_nearest by names, in _rounds: seekers and items have their name where _nearest's have its words. One with no name at
    all is alike every other, as _nearest has it, in the first round only."""
    for n, (of, to) in enumerate(_rounds()):
        a = [(*s[:3], w, s[4]) for s in seekers if (w := of(s[3])) or not n]
        b = [(*i[:3], w, i[4]) for i in items if (w := to(i[3])) or not n] if a else []
        if b:
            _nearest(a, b, *how)


def _nearest(seekers, items, lo, hi, free_seeker, free_item, link):
    """Pair each seeker with one item, one to one: an item whose day is lo to hi days before the seeker's (the seeker's
    day less the item's, from lo to hi), of the same amount key, alike by words (_toks), nearest in time first, then by the
    seeker's order, then the item's id, each only while both are free (free_seeker, free_item; link(seeker, item) pairs
    them). That is what listing every such pair, sorting them so and taking each whose two are still free did, without
    the list (every pair of thousands each, on every read of a profile, took seconds and ran out of memory).
    seekers: [(order, day, amount key, words, seeker)]; items: [(id, day, amount keys, words, item)]."""
    lists, at, days = {}, {}, {}
    for iid, d, amts, w, it in items:
        if d is None:
            continue
        for a in set(amts):
            days.setdefault(a, set()).add(d)
            for t in ("*all", *(w or ("*none",))):
                lists.setdefault((a, d, t), []).append((iid, it))
    for v in lists.values():
        v.sort(key=lambda t: t[0])
    days = {a: sorted(v) for a, v in days.items()}

    def head(key):   # the free item of lowest id under key; those taken since are passed for good
        v = lists.get(key)
        if not v:
            return None
        k = at.get(key, 0)
        while k < len(v) and not free_item(v[k][1]):
            k += 1
        at[key] = k
        return v[k] if k < len(v) else None

    events = []   # (days apart, seeker's order, seeker's place, the item's day)
    for n, (order, d, a, w, s) in enumerate(seekers):
        ds = days.get(a)
        if d is None or not ds:
            continue
        for day in ds[bisect.bisect_left(ds, d - hi):bisect.bisect_right(ds, d - lo)]:
            events.append((abs(d - day), order, n, day))
    events.sort(key=lambda e: e[:3])
    k = 0
    while k < len(events):
        gap, _, n, _ = events[k]
        j = k
        while j < len(events) and events[j][2] == n and events[j][0] == gap:   # the item days this far before and after
            j += 1
        _, _, a, w, s = seekers[n]
        if free_seeker(s):
            best = None
            for e in events[k:j]:
                for t in _toks(w):
                    h = head((a, e[3], t))
                    if h is not None and (best is None or h[0] < best[0]):
                        best = h
            if best is not None:
                link(s, best[1])
        k = j


_TYPED = re.compile(r"(manual:h:[0-9a-f]+)(?::\d+)?")


def _again(a, b):
    """Whether two payments typed in are one saved again on purpose (manual_items.own_payment_keys: one key, then ":2"): two
    payments, as the person who saved the second said. One with a receipt and one without are the same payment, typed
    in again to add its paper."""
    ka, kb = _TYPED.fullmatch(str(a["key"])), _TYPED.fullmatch(str(b["key"]))
    return bool(ka and kb) and ka[1] == kb[1] and a["key"] != b["key"] and (a["receipt"] is None) == (b["receipt"] is None)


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
    return round(v, 2) if math.isfinite(v) and abs(v) <= common.MAX_MONEY else 0.0   # (release 0.3.0) sums of more: Infinity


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
    # by amount, in date order: each looks at those of its amount up to DUP_DAYS days after it, at most MAX_SAME, not
    # every other payment (3,000 took seconds on every read of the profile)
    by_amt, payee = {}, _once(lambda name: (words(name), words(name, _WORDS_IGNORED)))
    for a_n, a in enumerate(out_p):
        if a["_m"].get("same") is not False and a["_day"] is not None:
            by_amt.setdefault(_cents(a["_amt"]), []).append((a["_day"], a_n, a, payee(a["_p"].get("payee")), _came(a)))
    for row in by_amt.values():
        row.sort(key=lambda t: t[:2])
        for k, (day, a_n, a, wa, ca) in enumerate(row):
            for day_b, b_n, b, wb, cb in row[k + 1:k + 1 + MAX_SAME]:
                if day_b - day > DUP_DAYS:
                    break
                if cb == ca or not _alike(wa, wb) or _again(a, b) and not (a["_m"].get("same") is True or b["_m"].get("same") is True):
                    continue
                gap = day_b - day
                x, y = (a, b) if a_n < b_n else (b, a)   # the one earlier in the list first, as each pair was listed
                ref = _ref(x["_p"])
                sure = (x["src"] != y["src"] or gap == 0 or (ref in refs and ref == _ref(y["_p"]))
                        or x["_m"].get("same") is True or y["_m"].get("same") is True)
                cands.append((0 if sure else 1, gap, x["i"], y["i"], x, y))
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
    order, by_i = {k: n for n, k in enumerate(said)}, {p["i"]: p for p in counted}
    for p in out_p:   # what a person said the one counted paid, said of a copy of it: taken as its tag and receipt are
        k, one = p["_m"].get("claim", p["_p"].get("claim")), by_i.get(p["dup"])
        if k is not None and one and one["_m"].get("claim") is None and not one["_p"].get("claim"):
            one["_m"], one["noClaim"] = {**one["_m"], "claim": k}, k == ""
            order[one["key"]] = order.get(p["key"], -1)

    # claim shares
    claims, ckeys = [], {}
    for c in data.get("costs") or []:
        if not isinstance(c, dict) or c.get("id") not in events or _money(c.get("owe")) < 0.01:
            continue
        key, keys = edits.key_of(events[c["id"]]), edits.marked_keys(events[c["id"]])   # (#1190) as imported, any edit made
        m = next((said[k] for k in keys if k in said), {})
        x = {"id": c["id"], "key": key, "owe": _money(c.get("owe")), "by": [], "paid": 0.0, "counted": 0.0, "back": 0.0,
             "hsa": (m.get("hsa") or None), "marked": bool(m), "_d": _day(c.get("d")), "_prov": c.get("prov") or c.get("title"),
             "_auto": False, "_links": []}   # settled by a payment matched here; a person's links: (when said, day, a refund, i, amount)
        claims.append(x)
        for k in keys:
            ckeys.setdefault(k, x)

    def link(p, cl, how):
        p["claim"], p["match"] = cl["id"], how
        cl["by"].append(p["i"])
        cl["paid"] = round(cl["paid"] + p["_amt"], 2)
        if how == "auto":
            cl["_auto"] = True
        else:
            cl["_links"].append((order.get(p["key"], -1) if how == "marked" else -1, p["_day"] or 0, p["_amt"] < 0, p["i"], p["_amt"]))
        if p["hsa"] is None and p["hsaFrom"] != "marked" and cl["hsa"]:
            p["hsa"], p["hsaFrom"] = cl["hsa"], "claim"

    no = lookmarks.said(db, pid).get("not_same_visit") if db is not None else None   # (none given: tests, with no answers)

    def refused(p, cl):   # a person said in Waiting for you that this payment didn't pay this claim
        return bool(no) and lookmarks.target("payment", p["key"], cl["key"]) in no

    def auto(p, cl):
        if not refused(p, cl):
            link(p, cl, "auto")

    # linked by a person first, then worked out
    for p in counted:
        k = p["_m"].get("claim") or p["_p"].get("claim")
        if k and k in ckeys:
            link(p, ckeys[k], "marked" if p["_m"].get("claim") else "typed")
    for cl in claims:
        cl["_links"].sort()
    # then each payment of a claim's amount, MATCH_BEFORE days before to MATCH_AFTER after it, to a payee alike: the
    # nearest in time first (_nearest)
    _nearest_named([(p["i"], p["_day"], _cents(p["_amt"]), p["_p"].get("payee"), p) for p in counted
              if p["claim"] is None and p["_m"].get("claim") != "" and named(p["_p"].get("payee")) and p["_day"] is not None and p["_amt"] > 0
              and not p["premium"]],
             [(cl["id"], cl["_d"], (_cents(cl["owe"]),), cl["_prov"], cl) for cl in claims if not cl["by"] and named(cl["_prov"])],
             -MATCH_BEFORE, MATCH_AFTER, lambda p: p["claim"] is None, lambda cl: not cl["by"], auto)
    bills = costplan.lined_up(data, kept, {c["id"]: (c["paid"], c["by"]) for c in claims}, edits.marked_keys)
    _pay_bills(counted, bills)
    _pay_shares(counted, claims, bills, auto, refused)
    asked = {}   # a claim's id: what the bills lined up with it ask together
    for b in bills:
        if b.get("claim") is not None:
            asked[b["claim"]] = round(asked.get(b["claim"], 0.0) + _money(b.get("amount")), 2)
    _pay_rest(counted, claims, bills, asked, auto, refused)
    shares = {cl["id"]: cl for cl in claims}
    for b in bills:   # their claims' payments, those matched since they were lined up too
        if b.get("claim") in shares:
            b["paid"], b["payments"] = shares[b["claim"]]["paid"], shares[b["claim"]]["by"]
    for cl in claims:
        cl["counted"] = _left(cl, asked)
    _reversed([c for c in data.get("costs") or [] if isinstance(c, dict) and c.get("id") in events], claims)
    data["oop"] = {"payments": [{k: v for k, v in p.items() if not k.startswith("_")} for p in out_p],
                   "claims": [{k: v for k, v in c.items() if not k.startswith("_")} for c in claims],
                   "plans": typed, "years": costplan.years(data, typed, flows(data, counted, claims, bills)), "bills": bills}
    return data


def _dues(cl, asked, links):
    """What links (some of cl["_links"], a person's) leave to pay of a claim's share, and of what its bills ask (asked: {claim
    id: amount}; None for no bill to go by). Added up in date order, a refund taken off (one before any payment takes nothing
    off): once they reach either, nothing is left, unless refunds took it all back. A bill that is just what was left of the
    share after one of them is for the balance: only the share settles it then. One for exactly half of the share, half paid,
    is paid, as it is with the payment matched and not linked: the records don't say whether it was for the balance."""
    owe, ask, runs = cl["owe"], asked.get(cl["id"]), []
    for *_, amount in sorted(x[1:] for x in links):
        runs.append(round(max(0.0, runs[-1] if runs else 0.0) + amount, 2))
    net = max(0.0, runs[-1]) if runs else 0.0
    if ask is not None and any(r > 0 and _cents(r) != _cents(ask) and _cents(r + ask) == _cents(owe) for r in runs):
        ask = None
    if net and max(runs) >= (owe if ask is None else min(owe, ask)):
        return 0.0, None
    return round(owe - net, 2), None if ask is None else round(ask - net, 2)


def _left(cl, asked):
    """What's left to pay of a claim's share: all of it with nothing paid (or all of that refunded), none of it once Sanguity
    matched a payment, else what a person's links leave (_dues)."""
    if cl["by"] and cl["paid"] <= 0:
        return cl["owe"]
    if "_due" not in cl:   # (once: asked for at each payment looked at, and a claim may have thousands of links)
        cl["_due"] = _dues(cl, asked, cl["_links"])[0]
    return 0.0 if cl["_auto"] else cl["_due"]


def _reversed(costs, claims):
    """Take each negative share (a claim the insurer reversed, listed as a claim of its own) off what's still counted of the
    same provider's claims of the same day: the one of its amount first, then the others in turn."""
    who = lambda c, d: (d, " ".join(str(c.get("prov") or c.get("title") or "").lower().split()))   # noqa: E731
    back = [(who(c, _day(c.get("d"))), -_money(c.get("owe"))) for c in costs if _money(c.get("owe")) < 0]
    if not back:
        return
    of, same = {}, {}
    for cl in claims:
        if cl["counted"]:
            k = (cl["_d"], " ".join(str(cl["_prov"] or "").lower().split()))
            of.setdefault(k, []).append(cl)
            same.setdefault((k, _cents(cl["owe"])), []).append(cl)
    rest = []

    def take(cl, left):   # -> what of it is still to take off another
        took = min(left, cl["counted"])
        cl["counted"], cl["back"] = round(cl["counted"] - took, 2), round(cl["back"] + took, 2)
        return round(left - took, 2)

    for k, left in back:
        if (whole := same.get((k, _cents(left)))):
            left = take(whole.pop(), left)
        if left >= 0.01:   # (one paid in part: what's paid of it comes off the others)
            rest.append((k, left))
    for k, left in rest:
        open_ = of.get(k) or []
        while open_ and left >= 0.01:   # one with nothing left is passed for good
            left = take(open_[-1], left)
            if open_[-1]["counted"] < 0.01:
                open_.pop()


class _Free:
    """Places 0..n-1 of a list, each free until taken: next(j) is the first free one from j (n for none), each taken one
    passed in about one step however many are taken (the places point past them)."""

    def __init__(self, n):
        self.up = list(range(n + 1))

    def next(self, j):
        root = j
        while self.up[root] != root:
            root = self.up[root]
        while self.up[j] != root:
            self.up[j], j = root, self.up[j]
        return root

    def take(self, j):
        self.up[j] = j + 1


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

    # each payment's and bill's words worked out once, and no list of every (payment, bill) pair: thousands of each, of
    # one day, took seconds to minutes and ran out of memory on every read of the profile
    pays = sorted((p for p in counted if free(p) and p["_day"] is not None and p["_amt"] > 0), key=lambda p: (p["_day"], p["i"]))
    _nearest_named([(p["i"], p["_day"], _cents(p["_amt"]), p["_p"].get("payee"), p) for p in pays],
             [(b["id"], _day(b.get("service")), (_cents(_money(b.get("amount"))),), b.get("provider"), b) for b in open_.values()],
             -MATCH_BEFORE, MATCH_AFTER, lambda p: p["bill"] is None, lambda b: not b["payments"],
             lambda p, b: link(p, b, "auto"))
    # parts, the oldest bill first
    _parts([p for p in pays if p["bill"] is None],
           [(_money(b.get("amount")), _day(b.get("service")), b.get("provider"), b)
            for b in sorted(open_.values(), key=lambda b: (str(b.get("service") or ""), b["id"])) if not b["payments"]],
           lambda b: bool(b["payments"]), lambda p, b: link(p, b, "auto"))


def _parts(pays, items, done, link, looks=math.inf, refused=lambda p, it: False):
    """Pair with each item (amount, day, name, item) in turn, unless done(item), the payments of pays (in date order) that
    add up to it exactly: dated in its days (as _pay_bills says), to a payee sharing a name's word, each less than it,
    taken while their sum stays within it. link(payment, item) pairs them. looks: the payments looked at in all, at most, in
    each of _rounds. refused(payment, item): said not to be the item's."""
    for of, to in _rounds():
        a = [p for p in pays if p["claim"] is None and p["bill"] is None and of(p["_p"].get("payee"))]
        b = [(amt, d, w, it) for amt, d, n, it in items if not done(it) and (w := to(n))] if a else []
        if b:
            _parts_round(a, b, of, done, link, looks, refused)


def _parts_round(pays, items, of, done, link, looks, refused):
    """_parts, the names compared one way: of(payee) its words, each item's worked out."""
    # only a payment still free whose payee shares a word can be one, so each item looks through those of its words, in
    # date order, those taken since passed for good (_Free)
    payee = [of(p["_p"].get("payee")) for p in pays]
    by_word = {}
    for k in range(len(pays)):
        for w in payee[k]:
            by_word.setdefault(w, []).append(k)
    left = {w: _Free(len(v)) for w, v in by_word.items()}
    at = {w: {k: j for j, k in enumerate(v)} for w, v in by_word.items()}
    on = {w: [pays[k]["_day"] for k in v] for w, v in by_word.items()}

    def near(names, d):   # the free payments (their place in pays) in the item's days to a payee sharing a word, in date order
        def of(w):
            v, f = by_word[w], left[w]
            j, end = bisect.bisect_left(on[w], d - MATCH_BEFORE), bisect.bisect_right(on[w], d + MATCH_AFTER)
            while (j := f.next(j)) < end:
                yield v[j]
                j += 1
        last = None
        for k in heapq.merge(*(of(w) for w in names if w in by_word)):
            if k != last:
                yield k
            last = k

    for amount, d, names, it in items:
        if amount <= 0 or not names or d is None or done(it):
            continue
        if looks <= 0:
            return
        took, total, seen = [], 0.0, 0
        for k in near(names, d):
            if amount + 0.005 - total < 0.01 or seen >= MAX_PARTS:   # nothing more fits (cents), or looked far enough
                break
            seen += 1
            p = pays[k]
            if p["_amt"] < amount - 0.005 and total + p["_amt"] <= amount + 0.005 and not refused(p, it):
                took.append(k)
                total = round(total + p["_amt"], 2)
        looks -= seen
        if len(took) > 1 and abs(total - amount) < 0.005:
            for k in took:
                link(pays[k], it)
                for w in payee[k]:
                    left[w].take(at[w][k])


def _pay_shares(counted, claims, bills, link, refused):
    """The claims still with no payment, after _pay_bills, by the payments still free (none said to pay no claim): one of the
    amount of the bill lined up with the claim (which may ask more or less than its share); else, oldest claim first, those
    that add up to its share, then to its bill, as a bill's parts do. A bill whose claim lists no share (a denied one) takes
    its payments itself. link(payment, claim) pairs a claim's."""
    shares = {cl["id"]: cl for cl in claims}

    def pay(p, x):
        cl = x if "_prov" in x else shares.get(x["claim"])   # (a claim, or a bill and its claim)
        if cl is not None:
            return link(p, cl)
        p["bill"], p["match"] = x["id"], "auto"
        x["payments"], x["paid"], x["paidBy"] = [*x["payments"], p["i"]], round(x["paid"] + p["_amt"], 2), "auto"

    def paid(x):
        cl = x if "_prov" in x else shares.get(x["claim"])
        return bool(cl["by"] if cl is not None else x["payments"])

    def no(p, x):
        cl = x if "_prov" in x else shares.get(x["claim"])
        return cl is not None and refused(p, cl)

    def free(p):
        return p["claim"] is None and p["bill"] is None

    billed = [b for b in bills if b.get("claim") is not None and not paid(b)]
    pays = _free_pays(counted)
    if not pays:
        return
    _nearest_named([(p["i"], p["_day"], _cents(p["_amt"]), p["_p"].get("payee"), p) for p in pays],
             [(b["id"], _day(b.get("service")), (_cents(_money(b.get("amount"))),), b.get("provider"), b) for b in billed],
             -MATCH_BEFORE, MATCH_AFTER, free, lambda b: not paid(b), pay)
    items = [(cl["_d"] or 0, 0, cl["id"], (cl["owe"], cl["_d"], cl["_prov"], cl)) for cl in claims if not cl["by"]] + \
            [(_day(b.get("service")) or 0, 1, b["id"], (_money(b.get("amount")), _day(b.get("service")), b.get("provider"), b)) for b in billed]
    _parts([p for p in pays if free(p)], [x[3] for x in sorted(items, key=lambda x: x[:3])], paid, pay, MAX_LOOKS, no)


def _free_pays(counted):
    """The payments a claim's share may still be matched to, in date order: for care, of no claim or bill, and not said to
    pay no claim."""
    return sorted((p for p in counted if p["claim"] is None and p["bill"] is None and not p["premium"] and p["_m"].get("claim") != ""
                   and p["_day"] is not None and p["_amt"] > 0 and named(p["_p"].get("payee"))), key=lambda p: (p["_day"], p["i"]))


def _pay_rest(counted, claims, bills, asked, link, refused):
    """The claims a person linked payments to that leave some of the share (_left), last of all, so a link never moves another
    claim's match: a payment still free that is exactly what's left of the share, or of what its bills ask; else, oldest
    first, those that add up to either; then the same for what was left before the latest links, back to none of them, so one
    more payment linked to a claim already settled never opens it again. link(payment, claim) pairs them, and settles the
    claim."""
    still = lambda cl: _left(cl, asked) >= 0.01   # noqa: E731
    open_ = {cl["id"]: cl for cl in claims if cl["by"] and still(cl)}
    pays = _free_pays(counted) if open_ else []
    if not pays:
        return
    billed = {}
    for b in bills:
        if b.get("claim") in open_:
            billed.setdefault(b["claim"], []).append((_day(b.get("service")), b.get("provider")))
    for earlier in (False, True):
        items = []
        for cl in open_.values():
            links = cl["_links"]
            for n in [*range(1, min(len(links), MAX_BACK) + 1), len(links)] if earlier else [0]:   # without the last n linked
                share, bill = _dues(cl, asked, links[:len(links) - n])
                items += [(d or 0, k, cl["id"], n, (due, d, name, cl)) for k, due, on in ((0, share, [(cl["_d"], cl["_prov"])]), (1, bill, billed.get(cl["id"], ())))
                          if due and due >= 0.01 for d, name in on]
        items = [x[4] for x in sorted(items, key=lambda x: x[:4])]
        _nearest_named([(p["i"], p["_day"], _cents(p["_amt"]), p["_p"].get("payee"), p) for p in pays],
                 [(n, d, (_cents(due),), name, cl) for n, (due, d, name, cl) in enumerate(items)],
                 -MATCH_BEFORE, MATCH_AFTER, lambda p: p["claim"] is None, still, link)
        _parts(pays, items, lambda cl: not still(cl), link, MAX_LOOKS, refused)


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
