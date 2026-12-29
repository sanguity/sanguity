"""The same lab result arriving from two sources (#96): spotted, flagged, and shown once when the person says so.

Source keys (#89) recognise a record that comes back from the same source. The same result read from a file and
then pulled by a connected source has different keys (or the same series key with the time or value written
differently), so without this rule it would show twice. It applies to lab results (series points) only.

The rule, match(): two results are possibly the same when all of these hold.

  test   the same LOINC code when both series have one; otherwise the same canonical series
         (common.canonical_lab, else the series name, case aside)
  time   the same day, collection times at most WINDOW (15 minutes) apart: as instants when both times carry an offset,
         as written when either doesn't (#1746: two sources stamp one draw minutes apart, by collection, receipt or
         recording time; a second real draw of the same test, the same value, within 15 minutes is rare, and a pair is
         only offered, never merged by the rule, so the person's "Not the same" settles it). A time that is only a date (a bare date, or exactly 00:00:00 or 12:00:00 with no offset, which is how
         importers write a date with no time, common.iso) matches any time that day.
  value  the same value once units are made comparable: common.unit_for spellings, plus exact powers-of-ten changes
         of prefix (121 g/L is 12.1 g/dL; 5.0 mmol/L is 5000 umol/L; 10*9/L is 10*3/uL). Never a conversion that
         needs a molar mass or a factor that isn't exact (units.exact_factor, the table the page's unit preferences
         share). Values compare as decimals, so 12.10 is 12.1, each read by the one reader of a number (_value,
         common.value_number: "4,5" is 4.5, "1.2E-3" 0.0012); a comparator ("<0.5", "=<5" as "<=") must be the same on
         both sides.
  source the two come from different imports (one import's own repeats are the preview's business, preview.py)

A match is never acted on by itself. It is flagged: in the import preview (for_preview, "possibly the same result
as ..." with both sources named) and in the records the page loads ("possible": the drawer says so beside the
result). The person decides: "same result" or "not the same". That decision is stored in the same_results table
(schema version 22, see db.py and docs/database.md), apart from the imports, so it survives re-imports and undo,
like edits.py's corrections.

  same_results   pair       keyed hash of both results' point keys (pair_hash): finds the pair, and is the "ref" the
                            page sends back. Plain, but tells nothing without the pepper.
                 a_key      the two point keys, encrypted. A point key is the series' source key (or, without one,
                 b_key      its name and unit), the time and the value as reported: what identifies a point across
                            re-imports, as preview.py identifies one (the time it was imported with, whatever day a
                            fix of its date has it on, result_key). Where both are the same (two imports
                            giving a series one key, #810), each carries its import too (keys_for).
                 same       1 "same result", 0 "not the same" (the flag goes away and isn't raised again)
                 value      encrypted JSON: what each side was when decided, for the listing when one is gone

apply() runs last when the records are put together (records._assemble). For each "same result" whose both points
are in the records, the point from the older import stays and the other is left out of its series (and the series,
if nothing is left in it), so Trends and the heatmap show it once; the kept point's series lists the other source
under "same" ({point index: [{imp, link}]}). The kept point carries any range and flag the other has where its own
report gives none (ranges.copies, #781: a range in the kept point's unit, by the match's exact factor, and whether its
limit includes its edge, #780), so a copy with no range kept beside one with its report's range and Low isn't shown
with neither. In the drawer, the other source's row is left out of its result (and the result, and its lab day, when
nothing else is left), and the kept row's result lists the other under "same", the kept row given the other's range
and flag in the same way. Three sources linked in pairs show once, with all three named. Removing the link shows
both again; undoing one side's import leaves the link stored but unapplied (found: false), and the other side shows
alone. copies() runs after it, on the copies of a result not linked (#825: the same lab, unit, time and value, from two
imports or twice from one): each is given the one result's range and flag in the same way, and the page shows it once;
two the person said aren't the same stay two results, each with its own (#833).

Visits: only Waiting for you asks, and only in one strict case (look.same_visits, needs-a-look 3, owner decision
2026-12-11): one kind of record among visit, stay, procedure and imaging, from two imports, starting at the same
minute with titles alike (labmap.same_name), offered with Merge… and Not the same, never merged by itself. Anything looser
isn't safe: a visit from a C-CDA and the same visit from a FHIR sync could match on the same organisation, the same
day and the same encounter type, but visits have no shared code (an encounter type is free text in most exports), a
day often holds two real visits at one clinic (a lab draw and an appointment), and organisation names differ between
sources ("Maple Grove Clinic" and "MGC Family Medicine"); a rule built on those would flag far more than it finds.
Claims, later: a claim could match a visit by date of service and provider, but a claim's date of service and billing
provider are not the visit's own; it needs a shared identifier first (an encounter id carried by both sources, or a
claim's link to its encounter, which some insurer APIs give, #92).
"""
import bisect, collections, functools, itertools, json, re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from . import config, crypto, db as dbm, edits, ranges, security as sec, units
from .importers import common

LISTED = 500   # possible matches listed for the page, at most
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WINDOW = timedelta(minutes=15)   # two times of day this far apart, on one day, may be one result (#1746)
_MINUTES = WINDOW // timedelta(minutes=1)

# ---------------------------------------------------------------- the rule

def _code(s):
    """The series' LOINC code: its own "loinc", or the one in a "loinc:<code>" source key."""
    c = str(s.get("loinc") or "").strip()
    if not c and isinstance(s.get("key"), str) and s["key"].startswith("loinc:"):
        c = s["key"][6:].split("|", 1)[0].strip()
    return c or None


def _canon_name(s):
    """The series' canonical name (lab-aliases.json's, by code or name), else its own (its test's: units.test_of, #1648)."""
    name = str(units.test_of(s) or "").strip()
    return common.canonical_lab(name, _code(s)) or name


def _canon(s):
    return _canon_name(s).lower()


def same_test(a, b):
    ca, cb = _code(a), _code(b)
    if ca and cb:
        return ca == cb
    return _canon(a) == _canon(b) != ""


def _when(t):
    """(day as written, datetime or None, whether it is only a date) or None."""
    s = str(t or "").strip()
    if _DATE.match(s):
        return s, None, True
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if not 1 < dt.year < 9999:   # (#1486) with an offset, past the calendar's edge in UTC: no time
        return None
    only_date = dt.tzinfo is None and (dt.hour, dt.minute, dt.second) in ((0, 0, 0), (12, 0, 0))
    return s[:10], dt, only_date


def same_time(a, b):
    wa, wb = _when(a), _when(b)
    if not wa or not wb:
        return False
    if wa[2] or wb[2]:
        return wa[0] == wb[0]   # one has only the date: the same day will do
    da, db_ = wa[1], wb[1]
    if da.tzinfo and db_.tzinfo:
        da, db_ = da.astimezone(timezone.utc), db_.astimezone(timezone.utc)
    else:
        da, db_ = da.replace(tzinfo=None), db_.replace(tzinfo=None)
    da, db_ = da.replace(second=0, microsecond=0), db_.replace(second=0, microsecond=0)
    return da.date() == db_.date() and abs(da - db_) <= WINDOW   # the same day (in UTC, as instants), 15 minutes


# the exact prefix changes are units.py's table, shared with the page's unit preferences (#41); a molar mass is
# never used here
factor = units.exact_factor


def _shown(p):
    """The value as reported (else the number) of a point [time, number, low, high, flag, shown, src]."""
    if len(p) > 5 and p[5] not in (None, ""):
        return str(p[5])
    return "" if len(p) < 2 or p[1] is None else str(p[1])


def _value(p):
    """(comparator, Decimal) of a point's value, or None for one that isn't a number: its number as imported (read with
    its file's decimal mark: "1,250" in a spreadsheet with semicolons is 1.25), else its value as reported (a drawer
    row's), read by the one reader of a number, common.value_number; its comparator by common.comparator. (#874: a
    reader of its own read "4,5", "=<5", "≤ 5" and "1.2E-3" as no number, so a copy printed so was never possibly the
    same result, nor a drawer row printed so found by its result.)"""
    shown = _shown(p)
    x = common.value_number(p[1] if len(p) > 1 and _num(p[1]) is not None else shown)
    return None if x is None else (common.comparator(shown), Decimal(str(x)))


def same_value(sa, pa, sb, pb):
    va, vb = _value(pa), _value(pb)
    if not va or not vb or va[0] != vb[0]:
        return False
    f = factor(_canon_name(sa), sa.get("unit"), sb.get("unit"))
    return f is not None and va[1] * f == vb[1]


def match(sa, pa, sb, pb):
    """Whether point pa of series sa and point pb of series sb are possibly the same result (see the docstring).
    Series are the records' lab series ({name, unit, loinc?, key?, imp?}); points their pts entries."""
    if not (isinstance(pa, list) and isinstance(pb, list) and pa and pb):
        return False
    if sa.get("imp") is not None and sa.get("imp") == sb.get("imp"):
        return False
    return same_test(sa, sb) and same_time(pa[0], pb[0]) and same_value(sa, pa, sb, pb)


# ---------------------------------------------------------------- keys

def point_key(s, p):
    """What identifies a result across re-imports: its series' key (else name and unit), unit, time, value. Its name is
    its test's (units.test_of, #1648): the same before and after a series is named for its unit."""
    k = s.get("key")
    ident = k if isinstance(k, str) and k.strip() else "n:" + str(units.test_of(s) or "").strip().lower()
    return "\x1f".join(("pt", ident, common.unit_ident(s.get("unit")), str(p[0]), _shown(p)))   # (kept hashed: unit_ident)


def imported(s, n, field="pts"):
    """Point n of series s (a text result: field "txt") at the time it was imported with, before a fix of its date
    (edits.EDITED_DAY, #1671)."""
    p, marks = s[field][n], s.get(edits.EDITED_DAY)
    ed = marks.get(("" if field == "pts" else "t") + str(n)) if isinstance(marks, dict) else None
    return [ed["t"], *p[1:]] if isinstance(ed, dict) and ed.get("t") else p


def result_key(s, n, field="pts"):
    """point_key() of result n of series s as imported: the same before and after its date is fixed, and once that's
    undone (#1671), so what the person said of it (same_results) holds through either."""
    return point_key(s, imported(s, n, field))


def keys_for(ka, ia, kb, ib):
    """The two point keys a decision on a pair is stored under, given each one's point key and import: the point keys,
    or, where the two are the same, each with its import (#810: two imports give a series the same key, both by LOINC
    or neither with one and the same name, so their copies of a result have one point key). A plain point key follows
    a result across re-imports; one with its import follows it while that import stays."""
    if ka != kb:
        return ka, kb
    return with_imp(ka, ia), with_imp(kb, ib)


def with_imp(k, imp):
    return k + "\x1fimp\x1f" + str(imp)


def pair_keys(sa, na, sb, nb):
    """keys_for() of result na of series sa and result nb of series sb (result_key())."""
    return keys_for(result_key(sa, na), sa.get("imp"), result_key(sb, nb), sb.get("imp"))


def pair_hash(ka, kb):
    """A keyed hash of the pair, the same whichever comes first: the table's lookup, and the page's ref."""
    a, b = sorted((ka, kb))
    return sec.pepper_mac(b"sanguity same result\x00" + a.encode("utf-8") + b"\x1e" + b.encode("utf-8")).hex()[:32]


def _day(t):
    return str(t or "")[:10]


def _days(t):
    """The days a time is looked for on: as written, and its day in UTC where it says its offset and that's another
    (21:30-05:00 is 02:30Z the day after: one draw, written on two days)."""
    w = _when(t)
    utc = w[1].astimezone(timezone.utc).date().isoformat() if w and w[1] and w[1].tzinfo else None
    return list(dict.fromkeys([_day(t), utc or _day(t)]))


def _tests(s):
    return {"n:" + _canon(s)} | ({"c:" + _code(s)} if _code(s) else set())


def _buckets(labs):
    """{(day, test): [(series index, point index)]}, on each of its _days: a point goes in one bucket for its canonical name and one for its
    LOINC code, so two series compare when either agrees (match() then decides)."""
    out = collections.defaultdict(list)
    for i, s in enumerate(labs):
        if not isinstance(s, dict) or s.get("watch"):
            continue
        tests = _tests(s)
        for n, p in enumerate(s.get("pts") or []):
            if isinstance(p, list) and p:
                for d in _days(p[0]):
                    for t in tests:
                        out[(d, t)].append((i, n))
    return out


class _Near:
    """The points of one bucket (one test, one day), found by what match() compares, so each is looked up and never
    compared with every other: a dict of value (its comparator, and its number in its unit's base, units.exact_form) and
    time (its day alone, or its minute) to the points there, by import. A test's rule for its units (units.unit_rule) is
    the first series' of a pair, as in same_value(), so each point is kept under every rule the bucket's series have (and
    rules: those of others looked up here)."""
    def __init__(self, labs, pts, leave=(), rules=()):
        self.labs = labs
        self.rules = {units.unit_rule(_canon_name(labs[i])) for i, _ in pts} | set(rules)
        self.at = collections.defaultdict(lambda: collections.defaultdict(list))
        for i, n in pts:
            s, p = labs[i], labs[i]["pts"][n]
            own = None if (i, n) in leave else self._own(s, p)
            if own is None:
                continue
            value, exact, rule, (day, wall, utc) = own
            times = [("any", day), ("date", day) if wall is None else ("wall" if utc is None else "both", wall)] + ([("utc", utc)] if utc is not None else [])
            group = (_side(s, i), exact, rule, result_key(s, n))
            for ru in self.rules:
                v = _based(ru, s, value)
                for code in (_code(s), 0):   # (0: whatever its code)
                    for t in times:
                        self.at[(v, code, t)][group].append((i, n))

    @staticmethod
    def _own(s, p):
        """(its value, whether that has no more digits than a Decimal product keeps, its test's rule for units, its time:
        (day, minute as written, minute in UTC)) of a point, or None for one that matches nothing."""
        value, w = _value(p), _when(p[0])
        if not value or not w:
            return None
        minute = lambda t: t.toordinal() * 1440 + t.hour * 60 + t.minute   # noqa: E731
        wall = None if w[2] else minute(w[1])
        utc = minute(w[1].astimezone(timezone.utc)) if wall is not None and w[1].tzinfo else None
        return value, +value[1] == value[1], units.unit_rule(_canon_name(s)), (w[0], wall, utc)

    def of(self, s, p, at=(-1, -1), side=None, order=-1, skip=None):
        """The points that match point p of series s (match(), p's series the first of the two by index: at, (-1, -1) for one
        not among them) and come after it in import order (order, then index): [(the list they're in, from, to)]. side:
        its own import's (_side), whose points are left out. skip(key, imp): whether those with that result_key() and import are."""
        own = self._own(s, p)
        if own is None:
            return []
        value, exact, rule, (day, wall, utc) = own
        near = lambda m: range(max(m - m % 1440, m - _MINUTES), min(m - m % 1440 + 1439, m + _MINUTES) + 1)   # noqa: E731 (the same day)
        # a time with an offset is compared with another such in UTC, with any other as written
        times = [("any", day)] if wall is None else [("date", day)] + [("wall", m) for m in near(wall)] + (
            [("both", m) for m in near(wall)] if utc is None else [("utc", m) for m in near(utc)])
        code, out = _code(s), []
        codes = [code] + ([None] if _canon(s) else []) if code else [0] if _canon(s) else []
        for ru in self.rules:
            v = _based(ru, s, value)
            for c in codes:
                for t in times:
                    for (other, ex, theirs, key), pts in (self.at.get((v, c, t)) or {}).items():
                        b = self.labs[pts[0][0]]
                        o = _imp_order(b)
                        if other == side or o < order or (skip and skip(key, b.get("imp"))):
                            continue
                        k = bisect.bisect(pts, at)
                        if o > order and k and ru == theirs and exact:   # (those before it: theirs is the first series)
                            out.append((pts, 0, k))
                        if k < len(pts) and ru == rule and ex:
                            out.append((pts, k, len(pts)))
        return out


def _side(s, i):
    """What a point of series i is never matched with: its import's points, or its own series' where that isn't known."""
    return ("series", i) if s.get("imp") is None else ("import", s["imp"])


def _based(rule, s, value):
    """A value (_value) in its unit's base by a test's rule for units: two are one value (same_value) where these are equal."""
    form, scale = units.exact_form(rule, str(s.get("unit") or ""))
    return rule, value[0], form, value[1] * scale


def pairs(labs, leave=(), decided=None):
    """Every possible match in one set of records, one at a time, in order: ((i, n), (j, m)), i's import older than j's (or
    i < j). leave: points left out; decided(key, imp, key, imp): whether a pair with those result_key()s and imports is."""
    by = {k: pts for k, pts in _buckets(labs).items() if len({_side(labs[i], i) for i, _ in pts}) > 1}
    near = {}
    if not by:
        return
    for i, s in enumerate(labs):
        if not isinstance(s, dict) or s.get("watch"):
            continue
        tests = _tests(s)
        for n, p in enumerate(s.get("pts") or []):
            if not (isinstance(p, list) and p) or (i, n) in leave:
                continue
            found = set()
            for k in ((d, t) for d in _days(p[0]) for t in tests):
                if k not in by:
                    continue
                if k not in near:
                    near[k] = _Near(labs, by[k], leave)
                skip = decided and functools.partial(decided, result_key(s, n), s.get("imp"))
                for pts, a, b in near[k].of(s, p, (i, n), _side(s, i), _imp_order(s), skip):
                    found.update(pts[a:b])
            for j, m in sorted(found):
                a, b = ((i, n), (j, m)) if i < j else ((j, m), (i, n))
                if match(labs[a[0]], labs[a[0]]["pts"][a[1]], labs[b[0]], labs[b[0]]["pts"][b[1]]):   # (the rule has the last word)
                    yield (i, n), (j, m)


def candidates(labs):
    """Every possible match in one set of records: [((i, n), (j, m))], i's import older than j's (or i < j)."""
    return list(pairs(labs))


def _imp_order(s):
    imp = s.get("imp")
    return imp if isinstance(imp, int) else 1 << 60


# ---------------------------------------------------------------- the drawer's rows

_unit_for = functools.lru_cache(maxsize=4096)(common.unit_for)


class _Rows(collections.defaultdict):
    """_rows()' dict, with each (import, day)'s rows by value (_ByValue), put so when first looked in (they're not changed after)."""
    def by_value(self, at):
        self.__dict__.setdefault("found", {})
        if at not in self.found:
            self.found[at] = _ByValue(self.get(at) or [])
        return self.found[at]


class _ByValue:
    """The drawer rows of one import and day, by value, as printed and as a number, and then by name, or by unit as a rule reads it."""
    def __init__(self, rows):
        self.rows, self.units, self.found = rows, {}, {}   # (units: {rule: _by of them}, of the rules asked for)
        self.names = self._by(0, lambda x: (common.canonical_lab(x.strip()) or x.strip()).lower())

    def _by(self, col, read):
        """{(value, what read makes of the row's col): its place, or a list of them}, each text there read once."""
        at, as_read = {}, {}
        for k, (_, _, row) in enumerate(self.rows):
            if len(row) <= col:
                continue
            said = str(row[col] or "")
            if said not in as_read:
                as_read[said] = read(said)
            for v in {str(row[1]).strip(), _value([None, None, None, None, None, row[1]])} - {None}:
                was = at.setdefault((v, as_read[said]), k)   # (its place alone where it's the only one, as nearly all are: a big file has very many)
                if isinstance(was, list):
                    was.append(k)
                elif was != k:
                    at[(v, as_read[said])] = [was, k]
        return at

    def _in(self, what, rule=None):
        if what == "name":
            return self.names
        if rule not in self.units:
            self.units[rule] = self._by(2, lambda x: _unit_for(rule, x))
        return self.units[rule]

    def of(self, values, *by):
        """[(event id, row index)] of the rows with any of these values and any of these names, or units by their rule, in order."""
        if (values, by) in self.found:
            return self.found[(values, by)]
        at = set()
        for v in values:
            for what, *rule, said in by:
                ks = self._in(what, *rule).get((v, said), ())
                at.update(ks if isinstance(ks, (list, tuple)) else (ks,))
        out = [self.rows[k][:2] for k in sorted(at)]
        if len(out) > 8:   # (worth keeping: each result with this value that day asks for them all)
            self.found[(values, by)] = out
        return out


def _rows(data):
    """{(import, day): [(labitem event id, row index, row)]} for the result rows in the drawer: each in its lab event's
    import and day, or the one's merged into it that it came in (#972: edits.rows_from)."""
    out = _Rows(list)
    details = data.get("details") or {}
    for e in data.get("events") or []:
        if e.get("k") != "labitem":
            continue
        d = details.get(str(e["id"]))
        if isinstance(d, dict) and isinstance(d.get("rows"), list):
            at = edits.rows_from(e, d) if d.get(edits.ROWS_FROM) else None
            own = (e.get("imp"), _day(e.get("t")))
            for r, row in enumerate(d["rows"]):
                if isinstance(row, list) and len(row) >= 2:
                    out[(at[r][0], _day(at[r][1])) if at else own].append((e["id"], r, row))
    return out


def _row_of(rows, s, p):
    """The drawer row (event id, row index) showing point p of series s, or None when it can't be told apart."""
    named, alike = _rows_of(rows, s, p)
    if len(named) == 1:
        return named[0]
    return alike[0] if not named and len(alike) == 1 else None


def _rows_of(rows, s, p):
    """The drawer rows that may show point p of series s: ([(event id, row index)] by its name, [...] by its unit alone,
    only where there's none by its name), each in its import, on its day, with its value."""
    at = (s.get("imp"), _day(p[0]))
    rows = rows.by_value(at) if isinstance(rows, _Rows) else _ByValue(rows.get(at) or [])
    values = (_shown(p).strip(), _value(p) or None)
    canon = _canon_name(s)
    name = str(units.test_of(s) or "").strip().lower()   # (its test's, #1648: as the report named the row)
    base = common.specimen_base(canon)   # ("Glucose (urine)": the urinalysis printed "Glucose")
    named = rows.of(values, ("name", name), ("name", canon.lower()), *([("name", base.lower())] if base else []))
    if named:
        return named, []
    rule = units.unit_rule(canon)
    return [], rows.of(values, ("unit", rule, _unit_for(rule, str(s.get("unit") or ""))))


def _at(rows, s, p):
    """The drawer rows (event id, row index) that show point p of series s: by its name, else the one by its unit
    alone (_rows_of), as lab_faults finds a result's row."""
    named, alike = _rows_of(rows, s, p)
    return named or (alike if len(alike) == 1 else [])


def unlisted(data, hidden):
    """(#950) The results whose rows are all in lab events hidden by hand (edits.apply's, a lab day's hidden with it:
    hidden, {"events", "details"} of them), no other lab event's row showing them: still in Labs, its charts, share
    links and summaries (the drawer's Hide says so), but on no lab day, as no lab day's drawer shows them. Marked in
    their series, "unlisted": {point index: 1}, and "t<index>" for a text result, so the page counts them on no lab
    day's badge (util-app.js labDraws, same.js joinSeries) and lab_faults takes them as having no row. A lab day's badge
    counted them as its import's results that day: 4 against its drawer's 2."""
    gone = _rows(hidden or {})
    if not gone:
        return
    shown, labs = _rows(data), data.get("labs") or []
    for i, s in enumerate(labs):
        if not isinstance(s, dict) or s.get("watch"):
            continue
        marks = {("" if field == "pts" else "t") + str(n): 1 for field in ("pts", "txt") for n, p in enumerate(s.get(field) or [])
                 if isinstance(p, list) and p and ((s.get(edits.ON_DRAW) or {}).get(("" if field == "pts" else "t") + str(n)) == 0
                                                   or _at(gone, s, p) and not _at(shown, s, p))}
        if marks:
            labs[i] = {**s, "unlisted": marks}


# words a report prints where a range would be that expect no result of their own
_NO_EXPECTED = re.compile(r"see\b|not estab|not applicable|none given|n a$|na$")
# the plain negatives are one value, a whole value or a whole listed one alone, never part of a longer phrase
_SAME_WORDS = {**dict.fromkeys(("neg", "not detected", "none detected", "none seen", "none", "absent", "nonreactive",
                               "not reactive", "undetected", "not present"), "negative"),
               "pos": "positive"}
_RANGE_UNIT = re.compile(r" (?:[a-zµμ]{0,6}/(?:[dmµμu]?l|[hl]pf)|%)$", re.I)   # "Negative mg/dL": its unit (spaces folded)
_DASHES = "-\u2010\u2011\u2013\u2014"
_RANGE_LIST = re.compile(rf"[,;/|()\[\]]|\s[{_DASHES}]\s|\b(?:or|to)\b", re.I)
_DASH = re.compile(rf"[{_DASHES}]")
# after "not", "no" or "none ... detected/seen" a dash, spaced or not, is inside one phrase
_PHRASE = re.compile(rf"\b(not?|none(?=\s*[{_DASHES}]\s*(?:detected|seen)\b))\s*[{_DASHES}]\s*(?=\w)", re.I)
# what a range lists either side of a dash with no space ("None-Few", "Colorless-Yellow"), folded: any other such dash is
# inside one phrase ("Not-Detected", "Low-positive")
_ALONE = {"negative", "trace", "rare", "occasional", "few", "moderate", "many", "small", "large", "1+", "2+", "3+", "4+",
          "colorless", "colourless", "straw", "yellow", "light yellow", "pale yellow", "dark yellow", "amber", "orange",
          "red", "brown", "green", "pink", "clear", "cloudy", "hazy", "turbid", "slightly hazy", "slightly cloudy"}
_TITER = re.compile(r"[<>]?\s*\d+\s*:\s*\d")
# what a titer's range says beside its words: "at", "titer" and its numbers ("<1:40"), with spaces folded
_TITER_REST = re.compile(rf"\b(?:at|titer|titre)\b|[<>=≤≥]? ?{common.NUMBER}(?: ?: ?{common.NUMBER})*", re.I)
_NON = re.compile(rf"\bnon[{_DASHES}\s]+(?=\w)", re.I)   # "Non-Reactive" is one word


def _folded_words(text):
    """Words as compared: case, spacing and punctuation folded ("+" kept: "1+"), a trailing "after 5 days" aside."""
    w = " ".join(re.sub(r"[^\w+]+", " ", _NON.sub("non", str(text)).casefold()).split())
    w = re.sub(r" (?:after|at) \d+ (?:days?|hours?|hrs?|weeks?)$", "", w)
    return _SAME_WORDS.get(w, w)


def _listed(rng):
    """A range in words and each value it lists, folded; a dash with no space divides two only where each side is a
    value by itself (_ALONE)."""
    said = {_folded_words(rng)}
    for part in _RANGE_LIST.split(_PHRASE.sub(r"\1 ", _NON.sub("non", rng))):
        sides = [_folded_words(x) for x in _DASH.split(part)]
        said.update(sides if all(x in _ALONE for x in sides) else [_folded_words(_DASH.sub(" ", part))])
    return said - {""}


def other_words(row):
    """Whether a report's row with a result in words and no flag prints other words as its range: none of the values it
    lists ("Yellow, Straw", "[Negative]", "None-Few") is the result's. A titer ("1:160") beside a range with numbers
    only where its words hold a plain negative ("Negative at 1:40"; not "Titer <1:40"). Not for a range in numbers ("0-5 /HPF", "<1:40"), one that expects nothing ("See note", "Not
    Estab."), or a row its report marks normal ("N", as an older import stored it)."""
    # spaces folded, so each pattern below meets one at a time (never a long run retried from each of its spaces)
    value, rng = str(row[1]).strip(), " ".join(row[3].split()) if len(row) > 3 and isinstance(row[3], str) else ""
    if len(row) > 4 and common.flag_word(row[4]) in ("n", "normal", "no", "false"):
        return False
    unit = " ".join(str(row[2] or "").split()) if len(row) > 2 else ""
    if unit and rng.lower().endswith(" " + unit.lower()):
        rng = rng[:-len(unit)].rstrip()
    rng = re.sub(r"^[^\w<>=≤≥]+", "", _RANGE_UNIT.sub("", rng))   # ("*Not detected", "[Negative]")
    if _TITER.match(value):
        if value.startswith("<") and value.replace(" ", "") in rng.replace(" ", ""):
            return False
        if re.search(r"\d", rng):
            return "negative" in _listed(_TITER_REST.sub(",", rng))
    if not re.match(r"[^\W\d_]", rng) or common.range_text(rng) != (None, None, "") or _NO_EXPECTED.match(_folded_words(rng)):
        return False
    return _folded_words(value) not in _listed(rng)


def word_flags(data, hidden=None):
    """(#1236) The results given in words ("Detected": a series' txt, which has only their time and words) that their own
    report flags, marked in their series: "txtFlags": {index: {"flag": "H", "L" or "A" (ranges.read_flag), "range": its
    report's as printed, and "rangeUnknown": 1 where whose range it is can't be told, "" then}}, or {"unknown": 1} for one
    whose own report's row can't be told, so that no page says it isn't flagged; one its report prints without a flag has no
    mark, unless the range printed beside it is other words than the result's (other_words: "Detected" beside "Not
    detected"): that one is {"unknown": 1, "other": 1}, never judged and never left to read as normal. The rows are those of a lab event (one hidden by hand among them: hidden, as unlisted()'s: its flags still stand
    in summaries, as a number's do), or of a procedure's or a study's own. A result's are those in its import, with its
    words and its test's name, as charted or as saved (units.SAVED_AS).

    Whose row is whose, for a test's results with the same words in one import:
      as many rows as         one result that day: its row. Several: each the row at its time, where the rows' times are
      results, each day       the results', each once; else by what that day's rows all say (agreed): all flagged, none, or
                              it can't be told
      a day with fewer        a report is dated another day than its result, so a row on any day may be another's: every
                              one by what all the test's rows say, where there's one for each; else it can't be told
      more rows than results  a row may be another import's result's, brought again by a report without it (preview.trim), or
                              one's second: every one by what all the test's rows say, as above
    One with no row of its test's name (charted by its code: FHIR's "HEP C AB" is Hepatitis C Virus Antibody) takes the only
    row with its words that day, where no series has that row's name and no other result it could be is there, and only
    where every such result of its import with those words can have a row on its own day."""
    labs = data.get("labs") or []
    if not any(isinstance(s, dict) and s.get("txt") and not s.get("watch") for s in labs):
        return
    fold = lambda v: " ".join(str(v or "").split()).lower()   # noqa: E731
    rows = collections.defaultdict(list)   # (import, the row's words) -> [(its names, its day, its event's time, the row)]
    for d in (data, hidden or {}):
        details = d.get("details") or {}
        evs = [{**e, "k": "labitem"} for e in d.get("events") or [] if isinstance(e, dict) and isinstance(details.get(str(e.get("id"))), dict)
               and e.get("k") != "lab" and details[str(e["id"])].get("rows")]
        when = {e["id"]: str(e.get("t")) for e in evs}
        for (imp, day), rs in _rows({"events": evs, "details": details}).items():
            for eid, _, row in rs:
                name = str(row[0] or "").strip()
                rows[(imp, fold(row[1]))].append(({fold(name), fold(common.canonical_lab(name))} - {""}, day, when[eid], row))
    said = lambda row: ranges.read_flag(row[4] if len(row) > 4 else "", None, None, None, row[1])   # noqa: E731
    called = {i: {fold(x) for x in (units.test_of(s), _canon_name(s), s.get("reported"), s.get(units.SAVED_AS),
                                 common.specimen_base(_canon_name(s)))} - {""}
              for i, s in enumerate(labs) if isinstance(s, dict) and not s.get("watch")}
    known = set().union(*called.values())
    texts = collections.defaultdict(list)   # (import, words) -> [(series index, point index, time)]
    for i in called:
        for n, p in enumerate(labs[i]["txt"] if isinstance(labs[i].get("txt"), list) else ()):
            if isinstance(p, list) and len(p) >= 2 and isinstance(p[1], str) and p[1].strip():
                texts[(labs[i].get("imp"), fold(p[1]))].append((i, n, str(p[0])))
    marks, unknown, count = collections.defaultdict(dict), {"unknown": 1}, collections.Counter
    other = {"unknown": 1, "other": 1}   # its report expects other words

    def range_(row):
        return " ".join(row[3].split())[:200] if len(row) > 3 and isinstance(row[3], str) else ""

    def first(rs):
        """What the first of one result's rows with a flag says of it, else unknown where one expects other words, else None."""
        return next(({"flag": said(r[3]), "range": range_(r[3])} for r in rs if said(r[3])),
                    other if any(other_words(r[3]) for r in rs) else None)

    def agreed(rs):
        """What several results' rows say of each, where whose is whose can't be told."""
        flags, rngs = {said(r[3]) for r in rs}, {range_(r[3]) for r in rs}
        if not all(flags):
            return unknown if any(flags) else other if any(other_words(r[3]) for r in rs) else None
        if len(flags) == len(rngs) == 1:
            return {"flag": min(flags), "range": min(rngs)}
        return {"flag": min(flags) if len(flags) == 1 else "A", "range": "", **({"rangeUnknown": 1} if any(rngs) else {})}
    for at, results in texts.items():
        kin, tests, named, day_rows = _Groups(), collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
        for i, _, _ in results:
            for x in called[i]:
                kin.join(x, i)   # series with a name in common are one test's
        for x in results:
            tests[kin.find(x[0])].append(x)
        for r in rows.get(at) or ():
            day_rows[r[1]].append(r)
            for g in {kin.find(x) for x in r[0] if x in kin.up}:
                named[g].append(r)
        # by day: how many have no row of their name that day; how many aren't told by later ones of their name, and the rows left for them
        late, need, there, left = count(), count(), count({d: len(rs) for d, rs in day_rows.items()}), []
        for g, drawn in tests.items():
            on, of = collections.defaultdict(list), collections.defaultdict(list)   # day -> the test's rows, its results
            for r in named[g]:
                on[r[1]].append(r)
            for x in drawn:
                of[_day(x[2])].append(x)
            need.update({d: len(xs) for d, xs in of.items()})
            away = [x for d, xs in of.items() if d not in on for x in xs]   # those with none on their day
            late.update(_day(x[2]) for x in away)
            if len(named[g]) <= len(drawn) and all(len(on.get(d, ())) >= len(xs) for d, xs in of.items()):
                for d, xs in of.items():
                    by = collections.defaultdict(list)
                    for r in on[d]:
                        by[r[2]].append(r)
                    if len(xs) == 1:
                        told = {xs[0]: first(on[d])}
                    elif len(by) == len(on[d]) == len(xs) and set(by) == {x[2] for x in xs}:
                        told = {x: first(by[x[2]]) for x in xs}
                    else:
                        told = dict.fromkeys(xs, agreed(on[d]))
                    for (i, n, _), m in told.items():
                        marks[i][str(n)] = m
                continue
            m = agreed(named[g]) if len(named[g]) >= len(drawn) else unknown
            rest = [r for r in named[g] if r[1] not in of]
            if "unknown" not in (m or {}) and len(rest) == len(away):
                need.subtract(_day(x[2]) for x in away)
                there.subtract(r[1] for r in rest)
            else:
                left += [(i, n, _day(t), g) for i, n, t in away]
            for i, n, _ in drawn:
                marks[i][str(n)] = m
        # a report dated another day than its result shows as a day with fewer rows than results, or than those left and rows of no known name: then none is told
        sure = all(there[d] >= k for d, k in need.items()) and all(
            sum(not r[0] & known for r in day_rows[d]) >= k for d, k in count(d for _, _, d, _ in left).items())
        for i, n, d, g in left:
            marks[i][str(n)] = first(day_rows[d]) if sure and not named[g] and late[d] == len(day_rows[d]) == 1 else unknown
    marks = {i: {n: m for n, m in ms.items() if m} for i, ms in marks.items()}
    for i, m in marks.items():
        if m:
            labs[i] = {**labs[i], "txtFlags": m}


def _unlisted(s, field, n):
    marks = s.get("unlisted")
    return isinstance(marks, dict) and bool(marks.get(("" if field == "pts" else "t") + str(n)))


# ---------------------------------------------------------------- what every lab day keeps to (#878, #909–#914)

def lab_faults(data, day=None):
    """What's wrong with a set of records' lab days, as the imports, the syncs, Undo, Remove and Put back leave them,
    whatever order they ran in (#878, #909–#914), in words: [] where every lab result, a text result too, has its row in
    exactly one lab day (in a labitem of its own import on its day, as the drawer finds a row's result, drawer.js
    rowPoint; one result in two reports of its day, CareSpace's, a row in each), every row its result and every labitem
    one lab day; every lab day lists events there are, one at least, and is said for them (common.lab_day_counted: its
    title, "5 lab results", and its list of tests); and the results it counts (its badge, util-app.js labDraws: _draws) are
    the ones its rows show (its drawer). A visit's Vitals and the watch's are no lab day's, and a procedure's or a
    study's own results (Epic's bone marrow biopsy, its Cellularity) are in its own rows. data: the records as assembled
    (records.assemble), every record's details with them. day: that day's only (its lab days, labitems and results)."""
    events = {e["id"]: e for e in data.get("events") or [] if isinstance(e, dict) and "id" in e}
    details = {str(k): v for k, v in (data.get("details") or {}).items()}
    on = lambda t: day is None or _day(t) == day   # noqa: E731
    days = [e for e in events.values() if e.get("k") == "lab" and on(e.get("t"))]
    out, listed = [], {}   # listed: event id -> the lab days listing it
    for e in days:
        ids = (details.get(str(e["id"])) or {}).get("ids") or []
        held = [i for i in ids if i in events]
        if len(held) != len(ids):
            out.append(f"lab day {e['id']} lists {[i for i in ids if i not in events]}, not there")
        if not held:
            out.append(f"lab day {e['id']} lists nothing")
        for i in dict.fromkeys(held):
            listed.setdefault(i, []).append(e["id"])
        said = common.lab_day_counted({k: v for k, v in e.items() if k != "id"}, [(events[i], details.get(str(i))) for i in held])
        if (said.get("title"), said.get("sub")) != (e.get("title"), e.get("sub")):
            out.append(f"lab day {e['id']} is said {e.get('title')!r} · {e.get('sub')!r}, holding {said.get('title')!r} · {said.get('sub')!r}")
    for i, e in events.items():
        if e.get("k") == "labitem" and on(e.get("t")) and len(listed.get(i) or []) != 1:
            names = [r[0] for r in (details.get(str(i)) or {}).get("rows") or [] if isinstance(r, list) and r]
            out.append(f"labitem {i} ({names}) is listed by {len(listed.get(i) or [])} lab days")
    rows = _rows({"events": [events[i] for i in listed], "details": details})
    # a procedure's or a study's own results are in its rows, no lab day's
    other = _rows({"events": [{**e, "k": "labitem"} for e in events.values() if e.get("k") not in ("lab", "labitem")], "details": details})
    labs = [(n, s) for n, s in enumerate(data.get("labs") or []) if isinstance(s, dict) and not s.get("watch") and s.get("panel") != "Vitals"]
    of_draw = _of_draw(labs, {e["id"] for e in days})
    shown, found = collections.defaultdict(set), set()   # shown: lab day id -> {(series index, point index)} its rows show
    for n, s in labs:
        for field in ("pts", "txt"):
            for k, p in enumerate(s.get(field) or []):
                if not (isinstance(p, list) and p):
                    continue
                if (s.get(edits.ON_DRAW) or {}).get(("" if field == "pts" else "t") + str(k)) == 0 and _unlisted(s, field, k):
                    continue   # (hidden, beside another draw's of its value that day)
                named, alike = _rows_of(rows, s, p)   # (one result in two reports of its day: CareSpace's, a row in each)
                at = named or (alike if len(alike) == 1 else [])
                if len(at) > 1 and (own := of_draw.get((n, field, k))) is not None:   # of two lab days on its day, its own's
                    at = [x for x in at if own in (listed.get(x[0]) or ())] or at
                if not at:   # (#950: one whose reports were hidden by hand has none, on purpose: unlisted)
                    if on(p[0]) and not any(_rows_of(other, s, p)) and not _unlisted(s, field, k):
                        out.append(f"{s.get('name')} at {p[0]} (import {s.get('imp')}): no row")
                    continue
                found.update(at)
                held = sorted({d for eid, _ in at for d in listed.get(eid) or []})
                if len(held) > 1 and on(p[0]):
                    out.append(f"{s.get('name')} at {p[0]} (import {s.get('imp')}): its row in lab days {held}")
                if field == "pts":
                    for d in held:
                        shown[d].add((n, k))
    out += [f"row {eid}/{r} ({row[0]}): no result" for rs in rows.values() for eid, r, row in rs if (eid, r) not in found]
    drawn = _draws(events, details, days, labs)
    name = lambda pts: sorted(str(data["labs"][n].get("name")) for n, _ in pts)   # noqa: E731
    out += [f"lab day {e['id']}: its badge counts {name(drawn[e['id']])}, its drawer shows {name(shown[e['id']])}"
            for e in days if drawn[e["id"]] != shown[e["id"]]]
    return out


def _folded(e):
    """(#972) Each lab event merged into event e, whose rows it holds (edits.FOLDED, named by records._row_series):
    [(import, day, the series its rows' results are in)]."""
    return [(x[0], _day(x[1]), x[2]) for x in edits.folded(e) if isinstance(x, list) and len(x) == 3 and isinstance(x[2], list)
            and (not config.PHONE or all(isinstance(n, str) for n in x[2]))]


def _of_draw(labs, days):
    """{(series index, field, index): its lab day (an id in days)} of the results marked with it (edits.ON_DRAW)."""
    return {(n, "txt" if k.startswith("t") else "pts", int(k.lstrip("t"))): d
            for n, s in labs for k, d in (s.get(edits.ON_DRAW) or {}).items() if d in days}


def _draws(events, details, days, labs):
    """util-app.js labDraws over the records, as the page counts a lab day's results (its badge, #905): {lab day id:
    {(series index, point index)}}. A result whose row a lab event merged into another holds (#972: _folded, by its
    import, day and series) is the lab day's that lists that one; else the lab day's (the nearest in time of several)
    that lists a lab event of its import on its day, else one of its import that day, else every lab day of its day; one
    marked with its lab day (edits.ON_DRAW) is that one's; one whose reports were hidden by hand (#950: unlisted) is no lab day's."""
    def when(t):
        try:
            x = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        except ValueError:
            return None
        return (x if x.tzinfo else x.replace(tzinfo=timezone.utc)).timestamp()
    items = {e["id"]: [events[i] for i in edits.listed(details.get(str(e["id"]))) if i in events and when(events[i].get("t")) is not None]
             for e in days}
    by, held, fold = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
    for e in days:
        by[(_day(e.get("t")), e.get("imp"))].append(e)
        by[_day(e.get("t"))].append(e)
        for k in dict.fromkeys((_day(x.get("t")), x.get("imp")) for x in items[e["id"]]):
            held[k].append(e)
        for k in dict.fromkeys((d, imp, name) for x in items[e["id"]] for imp, d, names in _folded(x) for name in names):
            fold[k].append(e)

    def near(e, t):
        return min(abs(a - t) for a in ([when(x.get("t")) for x in items[e["id"]]] or [when(e.get("t")) or 0]))
    out = {e["id"]: set() for e in days}
    of_draw = _of_draw(labs, out)
    for n, s in labs:
        for k, p in enumerate(s.get("pts") or []):
            if not (isinstance(p, list) and p) or _unlisted(s, "pts", k):
                continue
            if (own := of_draw.get((n, "pts", k))) is not None:
                out[own].add((n, k))
                continue
            t, d = when(p[0]) or 0, _day(p[0])
            mine = fold.get((d, s.get("imp"), s.get("name"))) or held.get((d, s.get("imp"))) or by.get((d, s.get("imp")))
            for e in ([min(mine, key=lambda e: near(e, t))] if mine else by.get(d) or []):
                out[e["id"]].add((n, k))
    return out


# ---------------------------------------------------------------- stored decisions

def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _dec(text):
    return None if text is None else json.loads(crypto.dec(text))


def _decided(db, pid):
    return db.execute("""SELECT x.id, x.pair, x.a_key, x.b_key, x.same, x.value, x.at, u.username
                         FROM same_results x LEFT JOIN users u ON u.id = x.created_by
                         WHERE x.profile_id=? ORDER BY x.id""", (pid,)).fetchall()


def describe(s, p):
    """One side of a pair, for the page and the listing."""
    return {"imp": s.get("imp"), "name": s.get("name"), "t": p[0], "value": _shown(p), "unit": s.get("unit") or ""}


def decide(db, pid, uid, ka, kb, same, sides):
    """Store "same result" (same=True) or "not the same" for the pair of point keys; a second decision on the same
    pair replaces the first. sides: [describe(a), describe(b)]. Call inside a transaction. Returns the row's id."""
    if ka == kb:
        raise ValueError("A result can't be the same as itself.")
    h = pair_hash(ka, kb)
    db.execute("DELETE FROM same_results WHERE profile_id=? AND pair=?", (pid, h))
    rid = db.execute("""INSERT INTO same_results(profile_id, pair, a_key, b_key, same, value, created_by, at)
                        VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                     (pid, h, crypto.enc(ka), crypto.enc(kb), 1 if same else 0, _enc({"sides": sides}), uid, dbm.now())).lastrowid
    _bump(db, pid)
    return rid


def remove(db, pid, rid):
    """Undo a decision. Returns what it was ({"same", "sides"}), or None if there's no such one."""
    r = db.execute("SELECT same, value FROM same_results WHERE id=? AND profile_id=?", (rid, pid)).fetchone()
    if not r:
        return None
    db.execute("DELETE FROM same_results WHERE id=?", (rid,))
    _bump(db, pid)
    sides = (_dec(r["value"]) or {}).get("sides")
    if config.PHONE:
        sides = [x for x in sides if isinstance(x, dict)] if isinstance(sides, list) else []
    return {"same": bool(r["same"]), "sides": sides or []}


def _bump(db, pid):
    from . import records
    records._bump(db, pid)


# ---------------------------------------------------------------- applying

class _Groups:
    """Union-find over (series index, point index)."""
    def __init__(self):
        self.up = {}

    def find(self, x):
        self.up.setdefault(x, x)
        while self.up[x] != x:
            self.up[x] = self.up[self.up[x]]
            x = self.up[x]
        return x

    def join(self, a, b):
        self.up[self.find(a)] = self.find(b)


def apply(db, pid, data):
    """Apply the profile's "same result" links to its assembled records and list the possible matches still
    undecided. Adds "same" (the decisions: [{id, same, found, sides, by, at}]) and "possible" ([{ref, a, b}], each
    side {imp, name, t, value, unit, row: [event id, row index] | null}) only when there are any, so records with
    neither are served exactly as before."""
    data.pop("same", None)
    data.pop("possible", None)   # never ones an import brought along (an export's data.json)
    labs = data.get("labs") or []
    if not any(isinstance(s, dict) for s in labs):
        return data
    rows = _decided(db, pid)
    imps = {s.get("imp") for s in labs if isinstance(s, dict) and s.get("pts")}
    if not rows and len(imps) < 2:
        return data

    where = {}
    for i, s in enumerate(labs):
        if isinstance(s, dict) and not s.get("watch"):
            for n, p in enumerate(s.get("pts") or []):
                if isinstance(p, list) and p:
                    k = result_key(s, n)   # (a result whose date was fixed too: its link holds, #1671)
                    where.setdefault(k, (i, n))
                    where.setdefault(with_imp(k, s.get("imp")), (i, n))   # (#810) keys_for's, for a pair with one key
    groups, links, listed, decided = _Groups(), collections.defaultdict(list), [], set()
    for r in rows:
        ka, kb = crypto.dec(r["a_key"]), crypto.dec(r["b_key"])
        a, b = where.get(ka), where.get(kb)
        decided.add(r["pair"])
        found = bool(a and b and a != b)
        value = _dec(r["value"]) or {}
        listed.append({"id": r["id"], "same": bool(r["same"]), "found": found, "sides": value.get("sides") or [],
                       "by": r["username"] or value.get("by"), "at": r["at"]})   # by: an export's, by name (#589)
        if found and r["same"]:
            groups.join(a, b)
            links[a].append(r["id"])
            links[b].append(r["id"])

    drawer, folded = _rows(data), set()
    members = collections.defaultdict(list)
    for x in list(groups.up):
        members[groups.find(x)].append(x)
    into = collections.defaultdict(set)   # a series with hidden points -> those they show in
    hidden, same = set(), collections.defaultdict(list)   # same: kept point -> [{imp, link}] of the others
    merged = {}   # kept point -> it, with any range and flag the others have (#781)
    for pts in members.values():
        if len(pts) < 2:
            continue
        pts.sort(key=lambda q: (_imp_order(labs[q[0]]), q))
        keep, rest = pts[0], pts[1:]
        ks, kp = labs[keep[0]], labs[keep[0]]["pts"][keep[1]]
        krow = _row_of(drawer, ks, kp)
        for q in rest:
            s, p = labs[q[0]], labs[q[0]]["pts"][q[1]]
            hidden.add(q)
            into[q[0]].add(keep[0])
            link = next((l for l in links[q] if l in links[keep]), links[q][0])
            same[keep].append({"imp": s.get("imp"), "link": link})
            merged[keep] = _carry(merged.get(keep, kp), ks, p, s)
            row = _row_of(drawer, s, p)
            if row and krow and _fold_row(data, row, krow, s.get("imp"), link):
                folded.add(row[0])

    _tidy(data, folded)
    drawer = _rows(data)   # again: folded rows are gone, so the rest may sit at other indexes
    # the possible matches still undecided, between points still shown
    possible = []
    said_of = functools.lru_cache(None)(lambda *q: pair_hash(*keys_for(*q)) in decided)   # (one answer for every copy of the two)
    for (a, b) in pairs(labs, hidden, said_of if decided else None):
        sa, pa, sb, pb = labs[a[0]], labs[a[0]]["pts"][a[1]], labs[b[0]], labs[b[0]]["pts"][b[1]]
        h = pair_hash(*pair_keys(sa, a[1], sb, b[1]))
        if groups.find(a) == groups.find(b):
            continue
        ra, rb = _row_of(drawer, sa, pa), _row_of(drawer, sb, pb)
        possible.append({"ref": h, "a": {**describe(sa, pa), "row": list(ra) if ra else None},
                         "b": {**describe(sb, pb), "row": list(rb) if rb else None}})
        if len(possible) >= LISTED:
            break

    if hidden or same:
        for i, to in into.items() if config.PHONE else ():   # a series left out below: those that show its results are found by its names too
            if not labs[i].get("txt") and all((i, n) in hidden for n in range(len(labs[i]["pts"]))):
                for k in to:
                    labs[k] = {**labs[k], units.IDENTS: [*(labs[k].get(units.IDENTS) or []), *(labs[i].get(units.IDENTS) or [])]}
        out = []
        for i, s in enumerate(labs):
            if not isinstance(s, dict) or not any((i, n) in hidden or (i, n) in same for n in range(len(s.get("pts") or []))):
                out.append(s)
                continue
            pts, marks = [], {}
            # EDITED_DAY's indexes follow the points left once a linked one before them is left out
            old_ed = s.get(edits.EDITED_DAY) if isinstance(s.get(edits.EDITED_DAY), dict) else None
            new_ed = {k: v for k, v in old_ed.items() if k.startswith("t")} if old_ed else None
            draw = s.get(edits.ON_DRAW)   # and ON_DRAW's
            new_draw = {k: v for k, v in draw.items() if k.startswith("t")} if draw else None
            for n, p in enumerate(s.get("pts") or []):
                if (i, n) in hidden:
                    continue
                if old_ed and str(n) in old_ed:
                    new_ed[str(len(pts))] = old_ed[str(n)]
                if draw and str(n) in draw:
                    new_draw[str(len(pts))] = draw[str(n)]
                if (i, n) in same:
                    marks[str(len(pts))] = same[(i, n)]
                pts.append(merged.get((i, n), p))
            if not pts and not s.get("txt"):
                continue   # every result in it shows in another series
            s = {**s, "pts": pts, "n": len(pts)}
            if marks:
                s["same"] = marks
            if draw:
                s[edits.ON_DRAW] = new_draw
            if new_ed is not None:
                if new_ed:
                    s[edits.EDITED_DAY] = new_ed
                else:
                    s.pop(edits.EDITED_DAY, None)
            out.append(s)
        data["labs"] = out
    if listed:
        data["same"] = listed
    if possible:
        data["possible"] = possible
    return data


def _fold_row(data, row, keep_row, imp, link):
    """The drawer: row (event id, index) leaves its result, and keep_row's result lists its source instead."""
    details, eid = data["details"], row[0]
    d = details.get(str(eid))
    k = details.get(str(keep_row[0]))
    if not isinstance(d, dict) or not isinstance(k, dict) or eid == keep_row[0]:
        return False
    rows = list(d.get("rows") or [])
    if row[1] >= len(rows) or rows[row[1]] is None:
        return False
    taken = rows[row[1]]
    rows[row[1]] = None   # kept as a gap until every link is folded, so later indexes still hold
    d = details[str(eid)] = {**d, "rows": rows}
    krows = list(k.get("rows") or [])   # the kept row: with the range and flag of the one folded into it (#781)
    if keep_row[1] < len(krows) and isinstance(krows[keep_row[1]], list):
        krows[keep_row[1]] = _carry_row(krows[keep_row[1]], taken)
    k = details[str(keep_row[0])] = {**k, "rows": krows, "same": (k.get("same") or []) + [{"row": keep_row[1], "imp": imp, "link": link,
                                                                                            "name": taken[0]}]}
    return True


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _carry(kp, ks, p, s):
    """The kept point kp (of series ks), with what point p (of series s), the same result, says of its range and flag
    where kp says nothing (ranges.copies, #781: a copy with no range kept beside one with its report's 3.5–5.1 and Low
    showed 3.2 with neither everywhere): p's range in kp's unit, by the exact change of prefix the match allows, and its
    edge with it (pts[7], #780: a report's "<5" mg/L is "<0.5" mg/dL, 0.5 left out of it). A new list; the records' own
    are left as they are."""
    kp, p = list(kp), list(p) + [None] * (8 - len(p))
    lo, hi = _num(p[2]), _num(p[3])
    pf = ranges.read_flag(p[4], _num(p[1]), lo, hi, p[5], p[7])   # each flag as stored read as its report's (#839)
    if lo is not None or hi is not None:
        f = factor(_canon_name(s), s.get("unit"), ks.get("unit"))
        if f is None:   # (a chain of links: no exact factor between these two) nothing of p's is carried
            return kp
        if f != 1:
            lo, hi = (None if x is None else float(Decimal(str(x)) * f) for x in (lo, hi))
    have = (kp + [None] * 8)[1:8]
    was = (_num(have[1]), _num(have[2]), ranges.read_flag(have[3], _num(have[0]), _num(have[1]), _num(have[2]), have[4], have[6]),
           str(have[6] or ""))
    got = ranges.copies(was, (lo, hi, pf, p[7]))
    flag = common.still_critical(got[2], have[3], p[4])   # (either's report says critical: said of the one kept)
    if got == was and flag in (got[2], have[3]):
        return kp
    kp += [None] * (5 - len(kp))
    kp[2:5] = *got[:2], flag
    if got[3] or len(kp) > 7:   # its edge after the source tag (null in its place where there's none)
        kp += [None] * (8 - len(kp))
        kp[7] = got[3] or None
    return kp


def _carry_row(kept, taken):
    """The kept drawer row [name, value, unit, range, flag], with the range and flag of the row folded into it where it
    says none (#781, as _carry): a range in another unit said with its unit."""
    k, t = list(kept) + [""] * (5 - len(kept)), list(taken) + [""] * (5 - len(taken))
    rng = str(t[3] or "").strip()
    if rng and common.unit_norm(t[2]) != common.unit_norm(k[2]):
        rng = f"{rng} {t[2]}".strip()
    r, f = str(k[3] or "").strip() or None, str(k[4] or "").strip()
    got = ranges.copies((r, None, f), (rng or None, None, t[4]))
    if (got[0], got[2]) == (r, f):
        return kept
    k[3], k[4] = got[0] or "", got[2]
    return k


def _tidy(data, folded):
    """Close the gaps folded rows left, and leave out a result with nothing left in it (and a lab day whose results
    are all gone)."""
    if not folded:
        return
    details, gone = data["details"], set()
    for eid in folded:
        d = details.get(str(eid))
        if not isinstance(d, dict):
            continue
        old = d.get("rows") or []
        at = {n: len([r for r in old[:n] if r is not None]) for n, r in enumerate(old) if r is not None}
        rows = [r for r in old if r is not None]
        # its lists of one item a row with them: each row's record, and where it came in (#972, edits.ROWS_FROM)
        d = details[str(eid)] = {**d, "rows": rows, **{f: [x for n, x in enumerate(d[f]) if n in at] for f in ("keys", edits.ROWS_FROM)
                                                       if isinstance(d.get(f), list) and len(d[f]) == len(old)}}
        if d.get("same"):   # its own rows linked to others' (three sources): where they are now
            d["same"] = [{**x, "row": at[x["row"]]} for x in d["same"] if x.get("row") in at]
        if not rows and not d.get("report"):
            gone.add(eid)
    days = set()   # (#889) the lab days that lose a row: said for what they list now
    for k, d in list(details.items()):
        if isinstance(d, dict) and d.get("type") == "labday" and isinstance(d.get("ids"), list) and set(folded) & set(d["ids"]):
            days.add(k)
        if isinstance(d, dict) and d.get("type") == "labday" and isinstance(d.get("ids"), list) and gone & set(d["ids"]):
            ids = [i for i in d["ids"] if i not in gone]
            details[k] = {**d, "ids": ids}
            if not ids:
                gone.add(int(k) if str(k).isdigit() else k)
    common.lab_days_counted(data["events"], details, days)
    if gone:
        data["events"] = [e for e in data["events"] if e["id"] not in gone]
        for i in gone:
            details.pop(str(i), None)


# ---------------------------------------------------------------- one result twice, not linked (#825)

def not_same(db, pid):
    """The pairs of results the person said aren't the same result (#833): their pair hashes (pair_hash), for copies()."""
    return {r["pair"] for r in db.execute("SELECT pair FROM same_results WHERE profile_id=? AND same=0", (pid,))}


def linked(db, pid):
    """The point keys (a_key, b_key) of the results the person said are the same as another."""
    return {crypto.dec(r[k]) for r in db.execute("SELECT a_key, b_key FROM same_results WHERE profile_id=? AND same=1", (pid,)) for k in ("a_key", "b_key")}


def said(p):
    """What a copy of a result says of its range and flag, as ranges.copies takes it: (low, high, flag, edge), its flag
    as stored read as its report's (#839: an older import's "N" is none, so it keeps no other copy's flag from it, as
    the summary and the page read it). copies() puts a result's copies together by it, and the import's preview finds
    a result already here by it (preview.find, #846)."""
    p = list(p) + [None] * (8 - len(p))
    return _num(p[2]), _num(p[3]), ranges.read_flag(p[4], _num(p[1]), _num(p[2]), _num(p[3]), p[5], p[7]), str(p[7] or "")


def copies(data, apart=()):
    """Two copies of one result still shown apart (#825: from two imports not linked as the same result, or twice from
    one): the same lab and unit, time, value and value as given, as summary._series finds them. Each copy is given the
    range and flag of the one result by ranges.copies (#781), as the summary gives its one row: the first copy's own (in
    import order), what it lacks from the others', the range's edge with it (#780). So whichever copy is read, the
    later or the earlier, it's judged the same (a Potassium 5.2 with no range beside its copy with its report's 3.5–5.1
    is High in both): Labs and the Overview, which show it once (same.js joinSeries), and each import's lab day, its
    drawer row and its Timeline badge. The copies stay in their imports' series; the points changed are new lists.

    Copies are one result only where their own ranges agree or one has none (ranges.agree, #847): two whose reports
    print different ranges ("<5" and "<=5", 13.5–17.5 and 12–16) are two results, each with its own range and flag (the
    C-CDA's "<=5" copy was given the spreadsheet's "<5" and its High, and its drawer row said "<=5 ▲ High"; the eGFR
    whose own report made it Low showed nowhere). And two the person said aren't the same result (#833; apart:
    not_same(), their pair hashes) are two results. Each copy joins the first result (in import order) whose every copy
    its range agrees with and none of which it was said not to be, and the copies of each are one, so each keeps its
    own range and flag. Where a time's copies are more than one result, each point's series says which it's in
    ("apart": {point index: 0, 1, ...}), so the page (same.js joinSeries) and the summary (summary._series) show each
    once and none in another.

    A copy whose own report gave no range, given its other copy's, says whose it is (#834: "rangeFrom": {point index:
    the import whose copy's report gave it}), so the drawer's row of its lab day names that range and where it came from
    beside the flag worked out against it."""
    labs, at = data.get("labs") or [], collections.defaultdict(list)
    for i, s in enumerate(labs):
        if isinstance(s, dict) and not s.get("watch"):
            for n, p in enumerate(s.get("pts") or []):
                if isinstance(p, list) and p:
                    q = p + [None] * (6 - len(p))
                    at[(s.get("name"), s.get("unit") or "", str(q[0]), _num(q[1]), str(q[5] or "").strip())].append((i, n))
    touched = set()

    def mine(i):   # series i as a new dict with its own list of points, the records' own left as they are
        if i not in touched:
            labs[i] = {**labs[i], "pts": list(labs[i]["pts"])}
            touched.add(i)
        return labs[i]

    def say(i, field, n, v):   # in series i's dict of this name, its own too: what v point n has
        s = mine(i)
        if (i, field) not in touched:
            s[field] = dict(s.get(field) or {})
            touched.add((i, field))
        s[field][str(n)] = v

    for group in at.values():
        if len(group) < 2:
            continue
        # the results these copies are: by their own ranges (#847), and by what the person said (#833)
        own = {m: said(labs[m[0]]["pts"][m[1]]) for m in group}
        who = {(i, n): (result_key(labs[i], n), labs[i].get("imp")) for i, n in group} if apart else {}
        foes = collections.defaultdict(set)   # a copy's key and import -> those it was said not to be the same result as
        for a, b in itertools.combinations(dict.fromkeys(who.values()), 2):
            if pair_hash(*keys_for(*a, *b)) in apart:
                foes[a].add(b)
                foes[b].add(a)
        # each result's copies, who they are, and the results by the range their copies give (ranges.agree: None, none yet)
        results, has, ranged = [], [], collections.defaultdict(list)
        for m in group:
            lo, hi, _, edge = own[m]
            rng = None if lo is None and hi is None else (lo, hi, edge)
            foe = foes.get(who.get(m), ())
            k = next((k for k in (range(len(results)) if rng is None else sorted(ranged[rng] + ranged[None]))
                      if not foe or foe.isdisjoint(has[k])), None)
            if k is None:
                k = len(results)
                results.append([])
                has.append(set())
                ranged[rng].append(k)
            elif rng is not None and k in ranged[None]:
                ranged[None].remove(k)
                ranged[rng].append(k)
            results[k].append(m)
            has[k].add(who.get(m))
        if len(results) > 1:
            for k, r in enumerate(results):
                for i, n in r:
                    say(i, "apart", n, k)
        for result in results:
            if len(result) < 2:
                continue
            pts = [labs[i]["pts"][n] + [None] * (8 - len(labs[i]["pts"][n])) for i, n in result]
            got = said(pts[0])
            for p in pts[1:]:
                got = ranges.copies(got, said(p))
            # (#834) the import whose copy's report gave the range, for a copy whose own gave none
            src = next((labs[i].get("imp") for (i, _), p in zip(result, pts) if said(p)[:2] != (None, None)), None)
            for (i, n), p in zip(result, pts):
                if said(p)[:2] == (None, None) and got[:2] != (None, None):
                    say(i, "rangeFrom", n, src)
                if said(p) == got:
                    continue
                kp = list(labs[i]["pts"][n])
                kp += [None] * (5 - len(kp))
                kp[2:5] = *got[:2], common.still_critical(got[2], kp[4])
                if got[3] or len(kp) > 7:   # its edge after the source tag (null in its place where there's none)
                    kp += [None] * (8 - len(kp))
                    kp[7] = got[3] or None
                mine(i)["pts"][n] = kp
    return data


# ---------------------------------------------------------------- the import preview

def for_preview(db, pid, data, dups):
    """The results in an import being previewed (data, less dups as preview.find found them) that are possibly the
    same as one already in the profile from another import: [{ref: "m:<series index>:<point index>", name, t, value,
    unit, other: {imp, label, name, t, value, unit}, key, other_key}]. key and other_key are for jobs._save; the page
    gets the list without them (public()). Not a result already here that's added with its own report of it (#846,
    dups' "copies"): the review says those apart, and the page reads each as one with its copy here (copies()); nor one
    its source sends again, updated in place (#869, dups' "updates")."""
    from . import records
    have = records.assemble(db, pid)
    if not have:
        return []
    old = [s for s in have.get("labs") or [] if isinstance(s, dict) and not s.get("watch")]
    if not old:
        return []
    sources = have.get("imports") or {}
    by, near = _buckets(old), {}

    def first_match(s, p):
        rule = units.unit_rule(_canon_name(s))
        for k in ((d, t) for d in _days(p[0]) for t in _tests(s)):
            if k not in by:
                continue
            if (k, rule) not in near:
                near[(k, rule)] = _Near(old, by[k], rules=[rule])
            for j, m in sorted(pts[a] for pts, a, _ in near[(k, rule)].of(s, p)):
                if match({**s, "imp": None}, p, old[j], old[j]["pts"][m]):
                    return old[j], m
        return None

    out = []
    for i, s in enumerate(data.get("labs") or []):
        if not isinstance(s, dict) or i in dups.get("series", ()):
            continue
        drop = dups.get("points", {}).get(i, set()) | dups.get("copies", {}).get(i, set()) | set(dups.get("updates", {}).get(i, ()))
        for n, p in enumerate(s.get("pts") or []):
            if n in drop or not isinstance(p, list) or not p:
                continue
            hit = first_match(s, p)
            if hit:
                o, m = hit
                q = o["pts"][m]
                src = sources.get(str(o.get("imp"))) or {}
                out.append({"ref": f"m:{i}:{n}", **describe(s, p), "imp": None,
                            "other": {**describe(o, q), "label": src.get("label") or "", "at": src.get("at")},
                            "key": point_key(s, p), "other_key": result_key(o, m)})
    return out


def public(items):
    """for_preview's list as the page sees it (no point keys)."""
    return [{k: v for k, v in x.items() if k not in ("key", "other_key")} for x in items[:LISTED]]
