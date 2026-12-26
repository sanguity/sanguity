"""Pieces shared by the insurer claims importers (claims_uhc, claims_bcbs, claims_csv).

The amounts, the care categories and the drug names are build.py's claims code, moved here unchanged so that an
import gives the same Costs rows as a build of the same export. build.py reads its claims exports through
claims_uhc and claims_bcbs; `tests/test_importer_claims.py` compares an import with a build.

The leading underscore keeps the registry from taking this module for an importer.

Linking claims to visits: build.py puts a facility bill (revenue-code lines) under "Hospital stay (facility)" when
its date falls inside a hospital stay among the events it has built so far. An import here does the same against
the stays in its own records, which a claims-only upload doesn't have, so such a bill comes out as "Hospital
outpatient (facility)". For a later step that sees the whole profile, every claim's detail carries a `visit` hint:
`{"date": "YYYY-MM-DD", "end": "YYYY-MM-DD" (when the claim spans days), "provider": "...", "facility": true (for a
facility bill)}`. Matching a visit or stay on that date (and provider, where the visit names one) is how the claim
links to it, and a facility bill inside a stay is then re-filed under "Hospital stay (facility)". build.py does
that re-filing against the stays from every source it reads.
"""
import collections
import hashlib
import itertools
import json
import re

from . import common
from .common import Check, NotRead, iso, number_text


def _amount(x):
    """(its number or None, whether it's a text that isn't one) of an amount as money() takes it."""
    v = (x or {}).get("value") if isinstance(x, dict) else x
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v, False
    n = number_text(v)
    if n is None and isinstance(v, str) and v.strip().lower() not in ("", "-", "—", "–", "n/a"):   # "$1,250.00", "($5.00)"
        t = v.strip()
        neg = t.startswith("(") and t.endswith(")")
        try:
            n = common.money_text(t[1:-1] if neg else t)
        except common.MoneyCommas:
            pass
        return (n if n is None or not neg else -n), n is None
    return n, False


def unread(*xs):
    """How many of these amounts are a text that can't be read, which money() takes for 0.0."""
    return sum(_amount(x)[1] for x in xs)


def money(x):
    """A rounded amount from 12.5, "12.50" or {"value": 12.5}, one given as text read by common.number_text (#870), else
    as one typed ("$1,250.00", common.money_text); 0.0
    when there's none; None, left out, past common.MAX_MONEY (sums of such were Infinity; read as 0.0, a claim billed
    1e308 looked fully covered), which Claims.result says."""
    n, _ = _amount(x)
    if n is None or not common.finite(n):   # a 400-digit int: none
        return 0.0
    return None if common.too_much_money(n) else round(float(n), 2)


_CURRENCIES = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}


def currency_cell(text):
    """The currency code a Currency column's cell is, as a code ("eur") or a sign ("€"); None for words ("Euro", "Not set")."""
    t = str(text or "").strip().upper()
    return _CURRENCIES.get(t) or (t if re.fullmatch(r"[A-Z]{3}", t) else None)


def currency_of(text):
    """The currency code an amount as written ("€12.50", "12.50 GBP") names; None for none said."""
    m = re.search(r"US\$|[$€£¥]|\b[A-Z]{3}\b", str(text or "").upper())
    return _CURRENCIES.get(m[0], m[0]) if m else None


def currency_said(codes):
    """The warning for a file whose amounts are in codes, or None where they're dollars or no currency is said."""
    others = sorted(c for c in codes if c != "USD" and re.fullmatch(r"[A-Z]{3}", c or ""))[:5]
    if not others:
        return None
    return Check(f"Some amounts are in {', '.join(others[:-1]) + ' and ' * (len(others) > 1) + others[-1]}. Costs converts no currency: "
                 "it keeps each number as written and shows it in dollars.")


def code_category(code, desc):
    """Category for one billed line, from its CPT/HCPCS/revenue code (first 5 chars) and description."""
    c, t = (code or "").upper()[:5], (desc or "").lower()
    if "stem cell" in t or c.startswith("0081"):
        return "Stem cell transplant"
    if c == "00891" or "cell therapy" in t or c.startswith(("Q2041", "Q2042", "Q2053", "Q2054", "Q2055", "Q2056")):
        return "CAR-T cell therapy"
    if c.startswith(("963", "964", "965", "J")) or re.search(r"chemo|infusion|injection|transfus|immunotherap|pharmacy charges", t) or c in ("00636", "00250", "00260", "00335"):
        return "Chemo, infusions & drugs"
    if c.startswith("77") or "radiation" in t:
        return "Radiation therapy"
    if c == "OPS" or "outpatient services" in t:
        return "Hospital outpatient (facility)"
    if re.match(r"9922\d|9923\d|9921[89]|9947\d|9929\d", c) or re.search(r"room and board|inpatient|hospital care|intensive care|emergency|observation", t):
        return "Hospital physician care"
    if re.match(r"9920\d|9921[1-5]|9924\d|G2211|9944\d|9942\d", c) or re.search(r"office (o/p|visit)|consult|telehealth|telephone", t):
        return "Doctor visits"
    if c.startswith("97") or re.search(r"therapeutic exercise|physical therap|exercise therapy|gait|neuromuscular", t):
        return "Physical therapy"
    if c.startswith(("8", "36415")) or re.search(r"laborator|patholog|blood (count|sample)|metabolic|panel|culture|assay|cytometry|tissue exam", t):
        return "Lab & pathology"
    if re.match(r"7[0-6]\d\d\d|93\d\d\d|78\d\d\d", c) or re.search(r"radiolog|imaging|x-ray|ct|mri|ultrasound|echocardiog|pet|electrocardiog", t):
        return "Imaging & tests"
    if c.startswith(("S912", "S913", "G029", "G030", "T10")) or "nurse" in t and "home" in t or re.search(r"services of a (registered|licensed) (nurse|practical)", t):
        return "Home health"
    if c.startswith(("E", "K", "A4", "A6", "A7")) or re.search(r"pump|equipment|supplies|wheelchair|walker", t):
        return "Equipment & supplies"
    if re.match(r"[1-6]\d\d\d\d", c) or re.search(r"procedure|biopsy|puncture|catheter|aspiration", t):
        return "Procedures"
    return ""


def is_facility(lines):
    """True for a facility bill: at least half its lines carry revenue codes (00xxx)."""
    codes = [(l.get("code") or "").upper() for l in lines or []]
    return bool(codes) and sum(bool(re.fullmatch(r"00\d{3}", c)) for c in codes) >= max(1, len(codes) // 2)


def care_category(kind, title, lines, prov, date=None, events=()):
    """Category for a claim. Facility bills (revenue-code lines) are grouped as hospital facility charges,
    except CAR-T and stem cell transplant; otherwise the category of the most expensive line wins.
    `events` are the records the claim is imported with: a facility bill inside one of their stays is a stay's."""
    if kind == "pharmacy":
        return "Pharmacy"
    codes = [(l.get("code") or "").upper() for l in lines or []]
    if is_facility(lines):
        if any(c == "00891" for c in codes):
            return "CAR-T cell therapy"
        if any(c.startswith(("0081", "00362")) for c in codes):
            return "Stem cell transplant"
        in_stay = date and any(e["k"] == "stay" and e["t"][:10] <= date[:10] <= e.get("end", e["t"])[:10] for e in events)
        return "Hospital stay (facility)" if in_stay else "Hospital outpatient (facility)"
    best, amt = "", -1
    for l in lines or []:
        cat = code_category(l.get("code"), l.get("desc"))
        if cat and (l.get("billed") or 0) > amt:
            best, amt = cat, l.get("billed") or 0
    return best or code_category("", f"{title} {prov}") or "Other medical"


def nice_drug(n):
    """ "OXYCODONE HCL TAB 5MG" -> "Oxycodone Hcl 5mg tablet"."""
    n = " ".join((n or "").split())
    m = re.match(r"^([A-Z0-9/\-]+(?: [A-Z][A-Z/\-]+)?)\s+(TAB|CAP|SOL|INJ|SUSP|CRE|OIN|PAK|KIT|POW|SYR|PEN)\b\s*(.*)$", n)
    if m:
        name, form, dose = m.groups()
        return f"{name.title()} {dose.lower()} {dict(TAB='tablet', CAP='capsule', SOL='solution', INJ='injection', SUSP='suspension').get(form, form.lower())}".replace("  ", " ").strip()
    return n.title()


def hkey(name, *fields):
    """A source key for a record without an id of its own (docs/importers.md, Source keys)."""
    return name + ":h:" + hashlib.sha256("\x1f".join(str(f).strip().lower() for f in fields).encode()).hexdigest()[:16]


def claim_keys(name, pairs):
    """A function (claim number, date) -> source key, from every (claim number, service date) in the file, so that
    keys don't depend on the order claims come in: "<name>:<number>", with "|<date>" added when the number appears on
    more than one date, and None (the caller falls back to the record's own id) when it appears twice on one date."""
    seen = collections.Counter((cid, date) for cid, date in pairs if cid and date)
    dates = collections.Counter(cid for cid, _ in seen)

    def key(cid, date):
        if not cid or seen[(cid, date)] > 1:
            return None
        return f"{name}:{cid}|{date}" if dates[cid] > 1 else f"{name}:{cid}"
    return key


VOIDED = re.compile(r"\W*(?:void(?:ed)?|cancell?ed)\b", re.I)
PENDING = re.compile(r"\W*(?:pend(?:ing|ed)?|processing|in[ -]?(?:process|progress|review)|under review|received|submitted|open|not (?:yet )?processed)\b", re.I)
DENIED = re.compile(r"denied|rejected|not covered", re.I)


def stage(status):
    """How far a claim's status says it is: 0 pending, 1 decided (or not said), 2 voided or cancelled. An insurer's word of a
    later stage is its later word, whatever the files that say so are called."""
    s = str(status or "").replace("_", " ")
    return 2 if VOIDED.match(s) else 0 if PENDING.match(s) else 1


def voided(status, day, billed, owe, taken_back):
    """Whether a claim's (or a row's) status says the insurer voided or cancelled it, so its amounts aren't owed. Not one whose
    amounts the file takes back itself: taken_back, the (day, billed, owe) of its negative rows, their signs turned."""
    return stage(status) == 2 and (billed or 0) >= 0 and (owe or 0) >= 0 and (day, billed, owe) not in taken_back


def negatives(rows):
    """voided()'s taken_back, from every (day, billed, owe) of the file."""
    return {(d, -(b or 0), -(o or 0)) for d, b, o in rows if (b or 0) < 0 or (o or 0) < 0}


def voided_as_zero(n):
    """A voided claim is kept with its status and amounts of $0, so one saved before it was voided is put right."""
    return f"{n} claim{'s' if n != 1 else ''} the insurer marked voided or cancelled {'are' if n != 1 else 'is'} counted as $0."


class Claims:
    """Collects claim and pharmacy events, their details and Costs rows the way build.py's add() and cost_row() do."""

    def __init__(self, name, unit=("entry", "entries")):
        self.name, self.unit = name, unit   # unit: what one of a claim number's is called, one and more
        self.events, self.details, self.costs, self.warnings = [], {}, [], []
        self._keys = set()
        self.repeated = self.voided = self.unread = 0   # unread: the amounts a text that can't be read (unread())
        self.back, self.newest = set(), {}   # over()'s: the amounts the upload takes back, and each file's latest day
        self.again = self.pending = self.partial = 0   # the rows settled() left out
        self.differ = self.mixed = 0   # the claim numbers whose files don't agree

    def over(self, rows):
        """Every (file, row) of the upload, before settled() is asked of its claim numbers one by one."""
        self.back = negatives((r["t"][:10], r["billed"], r["owe"]) for _, r in rows)
        for rel, r in rows:
            self.newest[rel] = max(self.newest.get(rel, ""), r["t"])

    def dead(self, r):
        """Whether a row counts as $0: voided(), of a row."""
        return voided(r["status"], r["t"][:10], r["billed"], r["owe"], self.back)

    def settled(self, came, whole=False):
        """The rows that count of one claim number, from every file of an upload: came, [(file, row)], a row a dict with t,
        status, billed, paid, owe, desc and code (and denied, where the file says it apart). No file's name nor the order of rows
        matters:
        1. A line that several files give at one stage counts once, as when the files are uploaded one after the other: the rows
           of one file, chosen by what no row voids (first one that has it voided and live again), then by how many times it has
           the line, how late its claims go, and the higher share. A line is a day, service, code and amount billed; with whole,
           a row is a whole claim, told by its day.
        2. The insurer's latest word counts: a voided row takes out the one another file has it as before (the same line, each
           amount the same or now 0; one for one), and a pending row gives way to its line's decided or voided one. But a file
           with a row voided and live too has it sent again after the void: what it has live stays, and no void takes it.
        3. A voided row beside others that count is left out. With no others, voided rows are what's given back, for the caller to
           count as $0 (dead())."""
        said = [f for f in ("desc", "code") if all(r[f] for _, r in came)]   # what tells its lines apart, besides the day
        line = lambda r: (r["t"], *(" ".join(r[f].split()).lower() for f in said))   # noqa: E731
        at = lambda r: (line(r), 0 if whole else r["billed"])   # noqa: E731
        owed = lambda r: (r["billed"] or 0) >= 0 and (r["owe"] or 0) >= 0   # noqa: E731
        amounts = lambda rows: collections.Counter((r["billed"], r["paid"], r["owe"], bool(r.get("denied") or DENIED.search(str(r["status"])))) for r in rows)   # noqa: E731
        by_void = lambda r: ((line(r), b, o) for b, o in itertools.product((r["billed"], 0), (r["owe"], 0)))   # noqa: E731
        # what a voided row is found by: its line and amounts, or for a pending row, whose share isn't known yet, its line and
        # amount billed (0 for one with none yet)
        voids = lambda v: [(line(v), v["billed"], v["owe"]), at(v), (line(v), 0)]   # noqa: E731
        taken_by = lambda r: [*by_void(r)] + [at(r)] * (not stage(r["status"])) if owed(r) and stage(r["status"]) < 2 else []   # noqa: E731
        gone = {(rel, k) for rel, r in came if stage(r["status"]) == 2 for k in voids(r)}
        every = {k for _, k in gone}
        resent = {k for rel, r in came if any((rel, k) in gone for k in taken_by(r)) for k in taken_by(r)}   # live again in the file that voids it

        def stands(rel, rows):   # 2: voided and live again in this file; 1: voided by no file; 0: voided by another
            keys = [k for r in rows for k in taken_by(r)]
            return 2 if any((rel, k) in gone for k in keys) else int(not any(k in every for k in keys))

        given, differ = {}, False
        for rel, r in came:
            given.setdefault((stage(r["status"]), at(r)), {}).setdefault(rel, []).append(r)
        kept = []   # (stage, the files that have its line, row)
        for (how, _), by in given.items():
            best = max(by, key=lambda f: (stands(f, by[f]), len(by[f]), self.newest[f], sum(r["owe"] or 0 for r in by[f]),
                                          sorted(str(list(r.values())) for r in by[f])))   # (the last so that no file's name decides)
            for rel, rows in by.items():
                if rel != best and amounts(rows) <= amounts(by[best]):
                    self.again += len(rows)
                elif rel != best:
                    differ = differ or how < 2 and bool(stands(rel, rows))
            kept += [(how, by.keys(), r) for r in by[best]]
        voided_rows = [r for how, _, r in kept if how == 2 and not any(k in resent for k in voids(r))]
        takes = collections.Counter((line(r), r["billed"], r["owe"]) for r in voided_rows)
        later = {k for r in voided_rows for k in voids(r)} | {(line(r), b) for how, _, r in kept if how == 1 and owed(r) for b in (at(r)[1], 0)}
        rest = []
        for how, by, r in kept:
            void = next((k for k in by_void(r) if takes[k] > 0), None) if how == 1 and owed(r) else None
            if void:
                takes[void] -= 1
            elif not how and any(k in later for k in taken_by(r)):
                self.pending += 1
            else:
                rest.append((how, by, r))
        kept = rest
        live = [x for x in kept if not self.dead(x[2])]
        if live:
            self.partial += len(kept) - len(live)
            kept = live
        self.differ += differ
        self.mixed += not set(kept[0][1]).intersection(*(by for _, by, _ in kept[1:]))
        of = {id(r) for _, _, r in kept}
        return [r for _, r in came if id(r) in of]

    def latest(self, came):
        """The claims that count of an insurer's own files: came, [(file, the claim's number or id, its row for settled(), the
        claim)], given back as [claim] in the order they came in."""
        rows, groups = [(rel, {"desc": "", "code": "", **r}) for rel, _, r, _ in came], {}
        self.over(rows)
        for (_, cid, _, _), x in zip(came, rows):
            groups.setdefault((str(cid), x[1]["t"]), []).append(x)
        of = {id(r) for x in groups.values() for r in self.settled(x, whole=True)}
        return [claim for (_, _, _, claim), (_, r) in zip(came, rows) if id(r) in of]

    def key(self, *candidates):
        """The first candidate key not used yet; None (and the claim is left out) when every one is taken."""
        for k in candidates:
            if k and k not in self._keys:
                self._keys.add(k)
                return k
        self.repeated += 1
        return None

    def add(self, t, kind, title, sub, detail, key, end=None, **extra):
        i = len(self.events) + 1
        e = {"id": i, "t": t, "k": kind, "title": title, "sub": sub}
        if end:
            e["end"] = end
        e.update({k: v for k, v in extra.items() if v not in (None, "", [])})
        e["key"] = key
        hint = {"date": t[:10]}
        if detail.get("end") and str(detail["end"])[:10] != t[:10]:
            hint["end"] = str(detail["end"])[:10]
        if detail.get("provider"):
            hint["provider"] = detail["provider"]
        if kind == "claim" and is_facility(detail.get("lines")):
            hint["facility"] = True
        detail["visit"] = hint
        self.details[i] = detail
        self.events.append(e)
        return i

    def cost(self, eid, date, insurer, billed, paid, owe, status, kind, cat, prov, title, ded=None):
        """A Costs row; ded, the part of the share toward the deductible, only where the file gives one (#1163), as the
        FHIR claims' (_fhir_claims.py): costplan.py counts it, and a claim without says nothing of the deductible."""
        self.costs.append({"id": eid, "d": date[:10], "ins": insurer, "billed": billed, "paid": paid, "owe": owe,
                           "status": status, "kind": kind, "cat": cat, "prov": (prov or "").strip().title(), "title": title,
                           **({"ded": ded} if ded is not None else {})})

    def category(self, title, lines, prov, date):
        return care_category("medical", title, lines, prov, date, self.events)

    def left_out(self):
        """What settled() left out or couldn't settle, and the claims counted as $0, as warnings."""
        out, rows = [], lambda n: f"{n} {{}}{self.unit[n != 1]}"
        if self.voided:
            out.append(voided_as_zero(self.voided))
        if self.partial:
            out.append(Check(f"Left out {rows(self.partial).format('voided ')} of {'a claim that has' if self.partial == 1 else 'claims that have'} others: "
                             f"check {'its' if self.partial == 1 else 'their'} amounts."))
        if self.pending:
            out.append(f"Left out {rows(self.pending).format('pending ')} that this upload also has as processed or voided.")
        if self.again:
            out.append(f"Left out {rows(self.again).format('')} that another file of this upload has too.")
        if self.mixed:
            out.append(Check(f"{self.mixed} claim number{'s have' if self.mixed != 1 else ' has'} different rows in two files of this upload, and "
                             "they were added up as lines of one claim. Check the amounts if one file corrects the other."))
        if self.differ:
            out.append(Check(f"{self.differ} claim number{'s have' if self.differ != 1 else ' has'} other amounts in another file of this upload. "
                             "Those kept are from the file with the latest claims, or the higher share where the files don't tell. Check them."))
        return out

    def result(self, skipped_no_date=0):
        if (big := sum(c.get(k) is None for c in self.costs for k in ("billed", "paid", "owe"))):
            self.warnings.append(too_large_left_out(big))
        if self.unread:
            self.warnings.append(Check(f"{self.unread} amount{'s' if self.unread != 1 else ''} in the file couldn't be read, so "
                                       f"{'they count' if self.unread != 1 else 'it counts'} as $0."))
        self.warnings += self.left_out()
        if skipped_no_date:
            self.warnings.append(f"{skipped_no_date} claim{'s' if skipped_no_date != 1 else ''} had no service date and "
                                 f"{'were' if skipped_no_date != 1 else 'was'} left out.")
        if self.repeated:
            self.warnings.append(f"{self.repeated} claim{'s' if self.repeated != 1 else ''} appeared twice "
                                 f"(same claim number and date) and {'were' if self.repeated != 1 else 'was'} left out.")
        order = sorted(range(len(self.events)), key=lambda n: self.events[n]["t"])   # build.py sorts by time, stably
        return {"data": {"events": [self.events[n] for n in order], "details": self.details, "labs": [],
                         "costs": self.costs},
                "warnings": self.warnings}


def too_large_left_out(n):
    """The warning for n amounts money() left out."""
    return (f"Left out {n} amount{'s' if n != 1 else ''} too large to be one (over ${common.MAX_MONEY:,.0f}): "
            f"{'they are' if n != 1 else 'it is'} shown as not given.")


def deductible(*places, keys=("deductible", "deductibleAmount", "appliedToDeductible", "amountAppliedToDeductible",
                               "memberDeductible", "memberDeductibleAmount", "deductibleApplied")):
    """The part toward the deductible a claim's JSON gives (#1163: UHC's and BCBS's, where their files carry it): the
    first of keys in the first of places (dicts) that has one, as money() reads it; None when none does."""
    for d in places:
        if isinstance(d, dict):
            for k in keys:
                if d.get(k) not in (None, ""):
                    return money(d[k])
    return None


def load_json(files, rel, spent=None):
    try:
        return common.load_json(files[rel], rel, spent)   # refused before it's read if it would take too much memory (#1186)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{rel} isn't readable JSON ({e.__class__.__name__}).") from None


def load_all(files, rels, right, wrong):
    """([(file, its JSON)], notes of those not read) for an insurer's files of one upload, right(JSON) saying whether one is an
    export of its. Raises ValueError, saying wrong of the file, when none can be read."""
    out, errors, spent = [], [], [0]
    for rel in rels:
        try:
            raw = load_json(files, rel, spent)
            if not right(raw):
                raise ValueError(f"{rel} {wrong}")
            out.append((rel, raw))
            common.took(rel)
        except common.TooLarge:   # the whole upload's refusal
            raise
        except ValueError as e:
            errors.append((rel, e))
    if errors and not out:
        raise errors[0][1]
    return out, [NotRead(f"Not read: {e}", rel, why=True) for rel, e in errors]


def json_candidates(files, preferred="claims.json"):
    """JSON files at the top of the upload or one folder down, claims.json first."""
    hits = [p for p in files if p.lower().endswith(".json") and p.count("/") <= 1]
    return sorted(hits, key=lambda p: (p.rsplit("/", 1)[-1].lower() != preferred, p.count("/"), p))


def head(path, n=64 * 1024):
    with common.opened(path) as f:
        return f.read(n).decode("utf-8", "replace")


__all__ = ["money", "unread", "currency_cell", "currency_of", "currency_said", "deductible", "code_category", "care_category", "nice_drug", "hkey", "claim_keys", "Claims", "iso", "voided", "negatives", "stage", "is_facility"]
