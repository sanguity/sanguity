"""Waiting for you (needs-a-look 1, F3): what Sanguity can't settle on its own and waits on a person for, in one list,
each kind found by a small reader of its own. Nothing here changes anything: each item is settled where it always was,
by a route that already exists, and is gone from the list once it is.

  result    possibly the same lab result from two imports: crossmatch's own pairs, the records' "possible" list, each
            by crossmatch's own ref (what POST /api/profiles/{pid}/same takes). Decided there, kept in same_results.
  payment   possibly the same payment from two imports (oop._same_payments): one counted once on evidence ("dup",
            counted_once true), or one with no evidence, counted twice until a person says ("twin"). Answered on Costs,
            a mark {"same": true | false} (PUT .../costs/mark, kept in cost_marks); a mark of another field (an HSA
            tag) is no answer, so the payment stays listed.
  dates     a record or a day of lab results dated where no record can be: ahead of today (after today and a day's
            slack for a time zone ahead, as importers.ahead_of_today), before the person's birth date (a day's slack,
            only with a birth date), or before 1900 (a placeholder like 0001-01-01). 1970-01-01 is never one: it's
            the day a missing time reads as, and a real day too. One item per record and per (import, day) of lab
            results, never per result; corrected with an edit (edits.py) or the import undone.

Those three are read from the records the page loads (records.page, cached per records revision), and what they find
is kept per profile for (the records' revision, the birth date, today): the birth date is a setting, which doesn't
move the revision, and "ahead of today" moves with the day.

Each section lists at most LISTED items; its count is of them all (crossmatch lists its own pairs up to its LISTED).
Each item's ref is a keyed hash (security.pepper_mac) of what identifies it, so it names the item across reads
without saying what it is.
"""
import collections, json, re, threading
from datetime import date, timedelta

from . import edits, oop, person, records, security as sec, settings

LISTED = 500         # items listed per section, at most; the counts are of every one
TOO_EARLY = "1900-01-01"
NEVER = "1970-01-01"   # the day a time of 0 reads as: never an item
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def ref(kind, *parts):
    """The item's ref: a keyed hash of its kind and what identifies it, 32 hex."""
    return sec.pepper_mac(b"sanguity look\x00" + "\x1e".join([kind, *map(str, parts)]).encode("utf-8")).hex()[:32]


def _label(data, imp):
    """What the page calls an import: its own name, else its source's label."""
    x = (data.get("imports") or {}).get(str(imp)) or {}
    return x.get("name") or x.get("label") or ""


# ---------------------------------------------------------------- possibly the same result

def same_results(data):
    """The records' possible matches still undecided (crossmatch.apply's "possible"), one item per pair."""
    def side(x):
        return {"label": _label(data, x.get("imp")), "t": x.get("t"), "value": x.get("value"), "unit": x.get("unit")}
    return [{"ref": p["ref"], "kind": "result", "name": p["a"].get("name"), "a": side(p["a"]), "b": side(p["b"])}
            for p in data.get("possible") or [] if isinstance(p, dict) and isinstance(p.get("a"), dict) and isinstance(p.get("b"), dict)]


# ---------------------------------------------------------------- possibly the same payment

def same_payments(data, said):
    """Each payment that may be another one (its "dup" or "twin", oop.annotate) and that no mark of the profile's
    (said: oop.marks) answers with "same"."""
    pays = (data.get("oop") or {}).get("payments") or []
    rows = (data.get("outOfPocket") or {}).get("payments") if isinstance(data.get("outOfPocket"), dict) else None
    rows = rows if isinstance(rows, list) else []
    by_i = {p.get("i"): p for p in pays if isinstance(p, dict)}

    def row(i):
        return rows[i] if isinstance(i, int) and 0 <= i < len(rows) and isinstance(rows[i], dict) else {}

    out = []
    for p in pays:
        if not isinstance(p, dict):
            continue
        other = p.get("dup") if p.get("dup") is not None else p.get("twin")
        if other is None or "same" in (said.get(p.get("key")) or {}) or other not in by_i:
            continue
        o, r = by_i[other], row(p.get("i"))
        out.append({"ref": ref("payment", p["key"]), "kind": "payment", "key": p["key"], "amount": oop._money(r.get("amount")),
                    "payee": r.get("payee"), "d": r.get("d"), "counted_once": p.get("dup") is not None,
                    "a": {"label": _label(data, p.get("imp")), "src": oop.SRC_LABELS.get(p.get("src"), "")},
                    "b": {"label": _label(data, o.get("imp")), "src": oop.SRC_LABELS.get(o.get("src"), ""), "d": row(other).get("d")}})
    return out


# ---------------------------------------------------------------- dates that can't be right

def _day(t):
    d = str(t or "")[:10]
    return d if _DAY.match(d) else None


def dates(data, birth, today):
    """Each record, and each import's day of lab results, dated where none can be (the module's docstring), oldest
    first. birth: the birth date ("" for none); today: a date."""
    after = (today + timedelta(days=1)).isoformat()
    before = None
    if _day(birth):
        try:
            before = (date.fromisoformat(birth) - timedelta(days=1)).isoformat()
        except ValueError:
            before = None

    def why(d):
        if d == NEVER:
            return None
        if d < TOO_EARLY:
            return "too_early"
        if before and d < before:
            return "before_birth"
        return "ahead" if d > after else None

    def imp_of(imp):
        return {"id": imp, "label": _label(data, imp)}

    out, lab_days = [], {}
    for e in data.get("events") or []:
        if not isinstance(e, dict) or e.get("hidden") or (d := _day(e.get("t"))) is None:
            continue
        if e.get("k") in ("lab", "labitem"):   # their results are the items, per import and day
            if e.get("k") == "lab":
                lab_days.setdefault((e.get("imp"), d), e.get("id"))
            continue
        if (w := why(d)):
            out.append({"ref": ref("date", edits.key_of(e)), "kind": e.get("k"), "title": e.get("title"), "t": d, "n": 1,
                        "why": w, "event": e.get("id"), "imp": imp_of(e.get("imp"))})
    results = collections.Counter()
    for s in data.get("labs") or []:
        if not isinstance(s, dict):
            continue
        for p in (s.get("pts") or []) + (s.get("txt") or []):
            if isinstance(p, list) and p and (d := _day(p[0])) and why(d):
                results[(s.get("imp"), d)] += 1
    for (imp, d), n in results.items():
        out.append({"ref": ref("date-lab", imp, d), "kind": "lab", "title": "Lab results", "t": d, "n": n, "why": why(d),
                    "event": lab_days.get((imp, d)), "imp": imp_of(imp)})
    out.sort(key=lambda x: (x["t"], x["ref"]))
    return out


# ---------------------------------------------------------------- read from the records, kept

_cache, _cache_lock = {}, threading.Lock()   # pid -> {"key", "part"}, at most records.CACHED_PROFILES, as records' own


def records_part(db, pid, uid):
    """{"rev", "same" (results, then payments), "dates", "counts": {"same", "dates"}} of profile pid, read from its
    records; kept per (the records' revision, the birth date, today)."""
    got = records.page(db, pid)
    if got is None:
        return {"rev": "", "same": [], "dates": [], "counts": {"same": 0, "dates": 0}}
    birth = person.of(settings.merged(db, pid, uid))["birthDate"]
    today = date.today()
    key = (got[1], birth, today.isoformat())
    with _cache_lock:
        hit = _cache.get(pid)
        if hit and hit["key"] == key:
            _cache[pid] = _cache.pop(pid)   # most recently used last
            return hit["part"]
    data = json.loads(got[0])
    same = same_results(data) + same_payments(data, oop.marks(db, pid))
    found = dates(data, birth, today)
    part = {"rev": got[1], "same": same[:LISTED], "dates": found[:LISTED], "counts": {"same": len(same), "dates": len(found)}}
    with _cache_lock:
        _cache.pop(pid, None)
        _cache[pid] = {"key": key, "part": part}
        while len(_cache) > records.CACHED_PROFILES:
            _cache.pop(next(iter(_cache)))
    return part
