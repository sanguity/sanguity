"""One person's lab series, ready to show: joined, in their units, judged, named and placed in their range. The phone's
Labs, a lab's page and its Overview all read this, so none of them holds a rule.

ready() does to the records what the page does to them as it opens (www/js/store.js storeRecords), in its order, from
the same data (records.page):

1. each result's range and flag: its report's, else the person's own range from Settings (ranges.judge). First, since
   an own range is set in the unit the result was reported in; it's converted with the value after
2. a value reported with a unit of its own ("37 Cel"), as its number (units.js saidApart)
3. the units: this person's choice, then a series in another unit than its test's first in that one's (applyUnits)
4. units as people write them (units.said)
5. one series a test and unit, whichever imports brought it, a result that came twice shown once (same.js joinSeries)

then the names (nice), panels (labGroups) and each result's place in its range (chartkit.js ckPosStrip). The page's rule
holds wherever a Python twin of it differs, so what's rounded or written as a number is written here as JavaScript does.
tests/test_series.py runs the page's own code beside it.

A time with an offset is an instant, and its day the person's; one without is their wall clock, so its day is the one
written, wherever they are (dates.js zParse, isoDay). Their zone is the "dates.timeZone" setting's, else this machine's
(the page falls back to the browser's).
"""
import collections
import datetime
import decimal
import hashlib
import json
import math
import os
import re
import time
from typing import NamedTuple

from . import latest_seen, phone, ranges, records, settings, steady, summary, units
from .importers import common

TEST = 20   # the figures of a key that say its test, code and unit; the rest say its importer
OTHER = "Other"   # the panel of a lab with none, or alone in its own (util-app.js LAB_OTHER)
FROM_SETTINGS = " (range from settings)"
MONTHS = {m: n for n, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
FLAGS = {"H": "high", "L": "low"}   # any other flag a report gives: "flagged"
DAY_MS = 86400000


class Point(NamedTuple):
    t: int                    # the instant, in ms since 1970
    day: str                  # the person's day of it
    value: float | None       # in the series' unit
    said: str                 # the value as shown, its bound with it ("<0.5"), without its unit
    low: float | None
    high: float | None
    range_said: str | None    # "11.7–15.5", "≤ 5", "5–20 (range from settings)"
    flag: str | None          # "low", "high", "flagged" (its report flags it and says neither way)
    place: float | None       # 0 to 1 on a strip whose middle half is the range; None without a low and a high
    source: str               # the imports that brought it
    new: bool                 # it came since the person last left Latest
    decimals: int             # the places it's printed to, for a change from it or to it
    reported: str | None      # what its report gave, where that's shown in another unit: "6.2 mmol/L, ref 3.9–5.5"
    hidden: bool = False      # by hand, with the draw it's from: on this chart all the same, but no draw's (crossmatch.unlisted)
    moved: str | None = None  # the day its draw was put on by hand, where that's another than its own
    critical: bool = False    # its report's flag says so ("HH", "Panic low")
    copies: tuple = ()        # the results it stands for, (place in the records' "labs", place in its "pts"): the engine's own, in no answer


class Text(NamedTuple):
    """A result given in words ("Negative"): never judged here, only as its report flags it."""
    t: int
    day: str
    said: str
    flag: str | None
    range_said: str | None    # what its report expects, as printed
    unknown: bool             # it can't be told whether its report flags it
    other: bool               # its report expects other words
    source: str
    new: bool
    hidden: bool = False      # as Point's
    moved: str | None = None


class Series(NamedTuple):
    key: str                  # one of keys: what find() finds it by; letters and digits only
    name: str
    panel: str
    unit: str
    points: tuple[Point, ...]   # oldest first; of two at one time from two imports, a flagged one last
    texts: tuple[Text, ...]
    keys: tuple[str, ...]     # of every lab, as its import holds it, whose results are on it, sorted (_key)
    recorded: str             # its name in the records, whatever it's shown by
    code: str                 # its first lab's code as its source gave it (a LOINC code, mostly), "" with none
    labs: tuple = ()          # the records' "labs" on it, by their places there, the first first: the engine's own, in no answer
    test: str = ""            # the test it's of, the same for each of its units (units.test_of): the engine's own too


def ready(db, pid, today, uid=None):
    """Profile pid's lab series as person uid sees them (None: the phone's one person), in the order the page lists its
    series; [] with no records. Whether uid may see pid is the caller's to check (main.need). today is the caller's
    day: nothing here asks the clock, and nothing here depends on it yet. A result dated after it is kept, as on the
    page; what shows a latest result decides about it."""
    if uid is None:
        uid = phone.person_id(db)
        if uid is None:
            raise ValueError("Say whose units, names and time zone to use.")
    cfg = settings.merged(db, pid, uid)
    new = frozenset(latest_seen.state(db, uid, pid)["new"])
    tz = summary.time_zone(db, uid)
    # all that the answer depends on but the records, which it's kept with
    uses = [cfg.get(k) for k in ("units", "labNicknames", "ranges", "person")] + [str(tz), sorted(new)]
    return list(made(db, pid, ("series", uid), uses, lambda page, ids: _make(steady.loads(page), cfg, new, _Zone(tz), ids)) or ())


class _Carried(Exception):
    """The machine's zone changed while something was read by it."""


def made(db, pid, what, uses, make):
    """records.made for what reads times: the machine's zone is one more of the things it uses (though they've set one: a typed
    time with AM or PM is read by it). A phone told of another zone meanwhile makes it again, so all that's kept is one
    zone's."""
    while True:
        here = _machine()

        def whole(page, ids):
            out = make(page, ids)
            if _machine() != here:
                raise _Carried
            return out
        try:
            return records.made(db, pid, what, json.dumps([*uses, here], sort_keys=True), whole)
        except _Carried:
            pass


def zone(db, uid):
    """The clock ready() read person uid's days by: its day(ms), and from_wall()."""
    return _Zone(summary.time_zone(db, uid))


def find(ready, key):
    """The series of ready's list that key opens, or None: the one whose own key it is, else the first that holds it, else
    the first with that test, code and unit from another importer (once the import key was made from is removed). So a
    key handed out once opens the chart its results are on for as long as they're there, however they're joined,
    converted or named meanwhile, but for a tie.

    A tie: two series hold one key, when nothing in the records that lasts tells them apart: one importer's same test,
    code and unit, put in another test as one import was added and not as the next was; and a lab on no chart of its
    own, as each of its results was said to be the same as one of two others' (crossmatch.apply). The key then opens the
    one that has it as its own, and the first where neither or both do. So an import added later can move a key handed
    out before to the other of the two, though its results are still where they were."""
    return next((s for s in ready if s.key == key), None) or next((s for s in ready if key in s.keys), None) or \
        next((s for s in ready if any(k[:TEST] == key[:TEST] for k in s.keys)), None)


def _machine():
    """What tells this machine's zone from another it's carried to: its variable, and its clock twice a month since 1950
    (a zone's letters don't: Costa Rica and Shanghai are both CST)."""
    zone = _Zone(None)
    return (os.environ.get("TZ"), *(zone.offset((datetime.date(y, m, d).toordinal() - _EPOCH) * DAY_MS)
                                    for y in range(1950, 2051) for m in range(1, 13) for d in (1, 15)))


# ---------------------------------------------------------------- numbers as the page writes them

_WIDE = decimal.Context(prec=500, rounding=decimal.ROUND_HALF_UP)


def _js(v):
    """A number as JavaScript writes it: 5.0 is "5", 1e-07 "1e-7"."""
    v = float(v)
    if not math.isfinite(v):
        return "NaN" if v != v else "Infinity" if v > 0 else "-Infinity"
    if v == 0:
        return "0"
    r = repr(v)
    if 1e-6 <= abs(v) < 1e21:
        r = f"{decimal.Decimal(r):f}"
        return r[:-2] if r.endswith(".0") else r
    return re.sub(r"e([+-])0*", r"e\1", r)


def _fixed(v, places):
    """toFixed: a tie goes away from zero (112.5 is "113"), where Python's format goes to the even digit ("112")."""
    if not math.isfinite(v) or abs(v) >= 1e21:
        return _js(v)
    return f"{_WIDE.quantize(decimal.Decimal(v or 0), decimal.Decimal(1).scaleb(-places)):f}"


def _short(v):
    """util-app.js fmtNum: whole from 100, one place from 10, else two."""
    a = abs(v)
    return _fixed(v, 0) if a >= 100 else _js(float(_fixed(v, 1 if a >= 10 else 2)))


def _figures(x, sig):
    """units.js ucFmt: a converted number to as many figures as it was reported with, at least 3."""
    if not math.isfinite(x):
        return ""
    if x == 0:
        return "0"
    return _fixed(x, max(0, min(100, max(3, sig) - 1 - math.floor(math.log10(abs(x))))))


def _read(text):
    """ranges.js valueRead: (its bound as printed, its number, its figures), or None for what isn't a number."""
    x = common.value_number(text)
    if x is None:
        return None
    m = common.BOUND.match(text)
    rest = text[m.end():] if m else text
    digits = re.sub(r"[^0-9]", "", re.split("[eE]", rest)[0]).lstrip("0")
    return (m.group(1) + rest[:len(rest) - len(rest.lstrip())] if m else ""), float(x), max(1, len(digits))


def _decimals(text):
    """ranges.js numberRead's dec: the places a value is printed to ("4,5" 1, "0.50" 2, "1.2E-3" 4), None for no number."""
    if common.value_number(text) is None:
        return None
    m = common.BOUND.match(text)
    whole, _, exp = (text[m.end():] if m else text).lower().partition("e")
    frac = re.split("[.,]", whole)[1:]   # (more than one mark: the last is the decimal one, or it isn't read)
    return int(min(100, max(0, len(re.sub("[^0-9]", "", frac[-1] if frac else "")) - float(exp or 0))))   # (toFixed's most: 100)


_SHAPED = re.compile(r"[-+]?(?:[\d.,]*\d(?:e[-+]?\d+)?|[\d.,]*[.,]\d+)", re.ASCII | re.I)


def _shaped(text):
    """ranges.js numberShaped: whether it's printed as a number, though it may not be read ("1,250")."""
    m = common.BOUND.match(text)
    return bool(_SHAPED.fullmatch(re.sub("[\u00a0\u202f']", "", (text[m.end():] if m else text).strip())))


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and common.finite(v) else None


# ---------------------------------------------------------------- times and days

_TIME = re.compile(r"(\d{4})(?:-(\d\d)(?:-(\d\d)(?:[T ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?)?)?)?(?:(Z)|([+-])(\d\d):?(\d\d))?",
                   re.ASCII | re.I)
# a date typed by hand, as the browser reads it: "2026-1-5", "1/5/2026" (the month first), "Jan 5, 2026", "5 January 2026"
_TYPED = re.compile(r"\s*(?:(\d{4})[-/.](\d\d?)[-/.](\d\d?)|(\d\d?)/(\d\d?)/(\d{4}|\d\d)|([a-z]{3})[a-z]*\s+(\d\d?),?\s+(\d{4})"
                    r"|(\d\d?)\s+([a-z]{3})[a-z]*\s+(\d{4}))(?:,?\s+(\d\d?):(\d\d)(?::(\d\d))?(?:\s*([ap])m)?)?\s*", re.ASCII | re.I)
_EPOCH = datetime.date(1970, 1, 1).toordinal()


def _wall(y, mo, d, h, mi, s):
    """A wall clock's time as ms, as if UTC, or None where there's none such. A 30 February is 2 March, as to a browser."""
    if not (y and 1 <= mo <= 12 and 1 <= d <= 31) or mi > 59 or s > 59 or (h, mi, s) > (24, 0, 0):
        return None
    return (datetime.date(y, mo, 1).toordinal() + d - 1 - _EPOCH) * DAY_MS + (h * 3600 + mi * 60 + s) * 1000


class _Zone:
    """dates.js's reading of times in one person's zone."""
    def __init__(self, tz):
        self.tz, self.kept = tz, {}

    def offset(self, ms):
        """zOffset: what to add to an instant for the wall clock; one answer a quarter hour, as offsets change on one."""
        k = ms // 900000
        if k not in self.kept:
            try:
                at = datetime.datetime.fromtimestamp(k * 900, datetime.timezone.utc).astimezone(self.tz)
                self.kept[k] = int(at.utcoffset().total_seconds() * 1000)
            except (OverflowError, ValueError, OSError):   # the first or last day there is
                self.kept[k] = 0
        return self.kept[k]

    def instant(self, t):
        """zParse: a time's instant in ms, or None for one the page can't read, whose result it shows nowhere. The
        importers write ISO times, but an export's data.json is kept as it came, so typed() reads a date written by hand.
        Left out though a browser makes something of it: other text with a number in it ("sample 5" is a day in 2001 to
        one), a hand-written date with dashes round a month's name, its year last after dashes, or an offset, and a year of
        two figures but after a month and a day in figures ("1/5/26" is read; "29 JUL 95" and "88/07/25" aren't)."""
        m = _TIME.fullmatch(t) if isinstance(t, str) else None
        if not m:
            return self.typed(t) if isinstance(t, str) else None
        y, mo, d, h, mi, s = (int(x) if x else None for x in m.groups()[:6])
        if m[9] and (h is None or int(m[10]) > 23 or int(m[11]) > 59):
            return None
        noon = d and h is None and not m[8]   # a day alone is its noon
        ms = _wall(y, mo or 1, d or 1, *((12, 0, 0) if noon else (h or 0, mi or 0, s or 0)))
        if ms is None:
            return None
        ms += int(((m[7] or "") + "000")[:3])
        if m[8]:
            return ms
        if m[9]:
            return ms - (1 if m[9] == "+" else -1) * (int(m[10]) * 60 + int(m[11])) * 60000
        return self.from_wall(ms)

    def from_wall(self, ms):
        """zFromWall: the instant their wall clock says ms (as if UTC)."""
        return ms - self.offset(ms - self.offset(ms))

    def typed(self, t):
        m = _TYPED.fullmatch(t)
        if not m:
            return None
        y, mo, d = (m[1], m[2], m[3]) if m[1] else (m[6], m[4], m[5]) if m[4] else \
            (m[9], MONTHS.get(m[7].lower()), m[8]) if m[7] else (m[12], MONTHS.get(m[11].lower()), m[10])
        y, h = int(y) + (0 if len(y) == 4 else 2000 if int(y) < 50 else 1900), int(m[13] or 0)
        if m[16]:
            if not 1 <= h <= 12:
                return None
            h = h % 12 + (12 if m[16].lower() == "p" else 0)
        ms = _wall(y, int(mo or 0), int(d), h, int(m[14] or 0), int(m[15] or 0))
        # (one with AM or PM the browser reads by its own machine's zone, whatever theirs is)
        return None if ms is None else (_Zone(None) if m[16] else self).from_wall(ms)

    def day(self, ms):
        """isoDay"""
        n = (ms + self.offset(ms)) // DAY_MS + _EPOCH
        return datetime.date.fromordinal(max(1, min(n, datetime.date.max.toordinal()))).isoformat()


# ---------------------------------------------------------------- the page's steps

def _judged(s, p, rcfg):
    """A stored result [time, value, low, high, flag, text, source, edge] with its range and flag (applyRangeOverrides).
    rs: "settings" where its range is the person's own."""
    p = [*p, *[None] * (8 - len(p))]
    v, lo, hi, text = _num(p[1]), _num(p[2]), _num(p[3]), "" if p[5] is None else str(p[5])
    own = None if v is None or ranges.has_own(lo, hi, ranges.read_flag(p[4], v, lo, hi, text, p[7])) else \
        ranges.find(rcfg, units.test_of(s), s.get("unit"), str(p[0] or "")[:10])
    lo, hi, flag, rs = ranges.judge(v, lo, hi, p[4], text, own, p[7])
    return {"at": p[0], "v": v, "lo": _num(lo), "hi": _num(hi), "flag": flag, "text": text, "rs": rs, "crit": common.flag_code(p[4]) in ("HH", "LL", "AA"),
            "edge": str(p[7] or "") if rs == ranges.REPORT else "", "was": None, "orig": None}


def _apart(p):
    """units.js saidApart: "37 Cel" is said 37, or as its number in the series' unit where that's another."""
    m = summary.OWN_UNIT.fullmatch(p["text"].strip())
    r = _read(m.group(1)) if m and p["v"] is not None and common.value_number(p["text"]) is None else None
    if r:
        if r[1] != p["v"]:
            p["was"] = f"{m.group(1)} {units.said(m.group(2))}"
        p["text"] = m.group(1) if r[1] == p["v"] else r[0] + _short(p["v"]) if r[0] else ""


def _convert(s, to, a, b):
    """units.js ucSeries: a series put in another unit, in place, the value in it being value x a + b."""
    as_is = bool(s["alias"]) and a == 1 and not b   # the person said it's that unit written another way
    came, alias = units.said(s["unit"]) or "", f"; you said it's the same unit as {s['alias']}" if s["alias"] else ""
    s.update(unit=to, uk=None, converted=True)
    for p in s["pts"]:
        shown = p["text"] or ("" if p["v"] is None else _short(p["v"]))
        r = _read(shown) if p["text"] else None
        # (ucOrig: one with a unit of its own, or that's no number, is said without the series' unit after it)
        own = p["was"] or p["text"] and not r and not (p["v"] is not None and _shaped(shown))
        ref = _range_words(p) if p["rs"] != ranges.SOURCE else None
        p["orig"] = (p["was"] or shown) + ("" if own else f" {came}") + (f", ref {ref}" if ref else "") + alias
        if p["v"] is not None:
            p["v"] = p["v"] * a + b
        for k in ("lo", "hi"):
            if p[k] is not None:
                n = _figures(p[k] * a + b, _read(_js(p[k]))[2])
                p[k] = float(n) if n else None   # (past the largest number: no limit, rather than one of 0)
        if not p["text"] or as_is:
            continue
        if p["v"] is not None:
            m = common.BOUND.match(shown)
            p["text"] = (r[0] if r else m.group(1) if m else "") + _figures(p["v"], r[2] if r else 3)
        elif r:
            p["text"] = r[0] + _figures(r[1] * a + b, r[2])


def _in_units(labs, prefs):
    """units.js applyUnits: the person's choice of unit, then each series left in another unit than its test's first."""
    for s in labs:
        uc = units.choose(s["conv"], prefs)
        if uc:
            _convert(s, *uc)
    first = {}
    for s in labs:
        if s["pts"] and isinstance(s["unit"], str):
            first.setdefault(s["test"], s)
    for s in labs:
        to, join = first.get(s["test"]), s["join"]
        if s["converted"] or not isinstance(join, list) or to is None or to is s or to["converted"]:
            continue
        if to["unit"] == join[0] and common.finite(join[1]) and join[1] > 0:
            _convert(s, to["unit"], float(join[1]), 0.0)


def _standing(copies):
    """Whether a result that came twice is hidden, or its draw put on another day: only where that's so of every copy."""
    p = min(copies, key=lambda p: (p["hidden"], p["moved"] is not None))
    return {"hidden": p["hidden"], "moved": p["moved"]}


def _joined(labs):
    """same.js joinSeries: the series of one test and unit put together, a result that came twice shown once. The first
    of each keeps its panel."""
    form = {s["unit"]: s["uk"] for s in labs if s["uk"] is not None}
    by = {}
    for s in labs:
        k = (s["test"], s["uk"] if s["uk"] is not None else form.get(s["unit"], s["unit"]))
        have = by.get(k)
        if have is None:
            by[k] = {**s, "imports": 1}
            continue
        have["pts"], have["txt"], have["imports"] = have["pts"] + s["pts"], have["txt"] + s["txt"], have["imports"] + 1
        have["own"], have["more"], have["labs"] = have["own"] + s["own"], have["more"] + s["more"], have["labs"] + s["labs"]
    for s in by.values():
        # (of two at one time a flagged one last, one import's too)
        s["pts"].sort(key=lambda p: (p["t"], bool(p["flag"])))
        s["txt"].sort(key=lambda p: p["t"])
        kept = {}
        for p in s["pts"]:   # (isCopy)
            k = (p["at"], p["v"], p["text"].strip(), p["lo"], p["hi"], p["flag"], p["edge"], p["rs"], p["apart"])
            if k in kept:
                kept[k]["also"].append(p["imp"])
                kept[k].update(_standing([kept[k], p]), crit=kept[k]["crit"] or p["crit"])
                kept[k]["of"] += p["of"]
            else:
                kept[k] = p
        s["pts"] = list(kept.values())
    return list(by.values())


def _words(labs):
    """A result in words that came twice: where one copy's report flags it, none is unknown; else where one's expects
    other words, each does (joinSeries; summary.words reads copies the same)."""
    copies = {}
    for s in labs:
        for p in s["txt"]:
            copies.setdefault((s["test"], p["at"], " ".join(p["said"].split())), []).append(p)
    for ps in copies.values():
        stands = _standing(ps)
        for p in ps:
            p.update(stands)
        other = not any(p["flag"] for p in ps) and any(p["other"] for p in ps)
        if other or any(p["flag"] for p in ps):
            for p in ps:
                p["unknown"] = p["other"] = other


def _put_elsewhere(data, zone):
    """what(import, a series' name, an instant): the day the draw of that result was put on by hand (an edit of its date, or a
    merge into another day's), None where that's the result's own day or nobody did. A draw's results keep their day; which
    are its is told as a lab day's badge tells it (util-app.js labDraws): by the lab events it lists."""
    edited = {i for e in data.get("edits") or [] if e.get("found") and e.get("action") in ("date", "merge") for i in e.get("ids") or []}
    events, details = {e.get("id"): e for e in data.get("events") or [] if isinstance(e, dict)}, data.get("details") or {}
    at, put = {}, False   # at: {(import, day): [(a lab event's instant, the series known to be in it, its lab day's day)]}
    for e in (events.values() if edited else ()):
        ids, on = (details.get(str(e.get("id"))) or {}).get("ids"), zone.instant(e.get("t"))
        if e.get("k") != "lab" or on is None or not isinstance(ids, list):
            continue
        on = zone.day(on)
        for x in (events[i] for i in ids if isinstance(i, int) and i in events):
            folded = [f for f in x.get("folded") or [] if isinstance(f, list) and len(f) == 3 and isinstance(f[2], list)]
            for imp, t, names in [(x.get("imp"), x.get("t"), []), *folded]:
                if (t := zone.instant(t)) is not None:
                    day = zone.day(t)
                    at.setdefault((imp, day), []).append((t, names, on))
                    put = put or on != day and e["id"] in edited

    def what(imp, name, t):
        day = zone.day(t)
        have = at.get((imp, day)) or []
        have = [x for x in have if name in x[1]] or have
        on = min(have, key=lambda x: (abs(x[0] - t), x[2] != day))[2] if have else day
        return on if on != day else None
    return what if put else lambda *_: None


def _prepared(data, rcfg, zone, ids):
    """The records' lab series as steps 1 and 2 leave them, each result with its instant and import. ids: records.LAB_IDS'
    list, what each series' labs were saved as."""
    marks = lambda s, k: s[k] if isinstance(s.get(k), dict) else {}   # noqa: E731
    text = lambda s, k: s[k] if isinstance(s.get(k), str) else None   # noqa: E731

    def code(s):
        m = re.match(r"loinc:([\w-]+)", text(s, "key") or "", re.ASCII)
        return str(s.get("loinc") or (m[1] if m else "")).strip()
    out, elsewhere = [], _put_elsewhere(data, zone)
    for i, s in enumerate(data.get("labs") or []):
        if not isinstance(s, dict) or s.get("watch") or not isinstance(s.get("name"), str):
            continue
        same, apart, flags, imp = marks(s, "same"), marks(s, "apart"), marks(s, "txtFlags"), s.get("imp")
        hidden = marks(s, "unlisted")
        pts, txt = [], []
        for n, p in enumerate(s.get("pts") or []):
            t = zone.instant(p[0]) if isinstance(p, list) and p else None
            if t is not None:
                q = _judged(s, p, rcfg)
                _apart(q)
                pts.append({**q, "t": t, "imp": imp, "also": [], "of": [(i, n)], "same": same.get(str(n)) or [], "apart": apart.get(str(n)),
                            "hidden": bool(hidden.get(str(n))), "moved": elsewhere(imp, s["name"], t)})
        for n, p in enumerate(s.get("txt") or []):
            t = zone.instant(p[0]) if isinstance(p, list) and len(p) > 1 else None
            said = str(p[1]).strip() if t is not None and p[1] is not None else ""
            if said:
                f = marks(flags, str(n))
                txt.append({"at": p[0], "t": t, "said": said, "flag": str(f.get("flag") or ""), "range": str(f.get("range") or ""),
                            "unknown": bool(f.get("unknown")), "other": bool(f.get("other")), "imp": imp, "hidden": bool(hidden.get(f"t{n}")),
                            "moved": elsewhere(imp, s["name"], t)})
        keys = [_key(*x) for x in ids[i]]
        out.append({"labs": [i], "test": s["name"], "of": units.test_of(s), "code": code(s), "unit": text(s, "unit"), "uk": text(s, "uk"), "panel": text(s, "panel"),
                    "own": keys[:1], "more": keys[1:], "conv": s.get("conv"), "join": s.get("join"), "alias": s.get(units.ALIAS), "converted": False,
                    "pts": pts, "txt": txt})
    return out


def _range_words(p):
    """ranges.js rangeWords: a limit that leaves its edge out as printed, "< 5"."""
    lo, hi, edge = p["lo"], p["hi"], p["edge"]
    if lo is None and hi is None:
        return None
    return f"{_js(lo)}–{_js(hi)}" if lo is not None and hi is not None else \
        f"{'<' if '<' in edge else '≤'} {_js(hi)}" if hi is not None else f"{'>' if '>' in edge else '≥'} {_js(lo)}"


def _range_said(p):
    """ranges.js refWords"""
    w = _range_words(p)
    return w and w + (FROM_SETTINGS if p["rs"] == ranges.SOURCE else "")


def _place(p):
    """chartkit.js ckPosStrip: the range is the strip's middle half; past it, at the end beyond half a range again."""
    v, lo, hi = p["v"], p["lo"], p["hi"]
    if v is None or lo is None or hi is None or hi <= lo:
        return None
    return .25 + max(-.5, min(1.5, (v - lo) / (hi - lo))) / 2


def _panels(series):
    """util-app.js labGroups: {test: the panel it's listed under}."""
    of = {}
    for s in series:
        of.setdefault(s["test"], s["panel"] or "")
    size = {}
    for p in of.values():
        size[p] = size.get(p, 0) + 1
    return {t: common.panel_name(p) if p and size[p] > 1 else OTHER for t, p in of.items()}


def _key(test, code, unit, importer):
    """The key of a lab as an import holds it: made from its test by the name its importer saved it under (a CSV's "HGB"
    and "Hemoglobin" are both saved as "Hemoglobin"), its code, its unit and its importer alone, so never from what the
    person chooses (a name, a unit, the test it's filed under) nor from what else is there or came first. Hashed only to
    be short and safe in a path: a lab's name can be found from it by trying names."""
    def said(*of):
        return hashlib.sha256(json.dumps(of).encode()).hexdigest()
    return said(test, code, common.unit_key(unit))[:TEST] + said(importer)[:8]


def _own_keys(series):
    """Each series' own key: the first of its labs' that no other shown one holds, else the first."""
    held = collections.Counter(k for s in series for k in {*s["own"], *s["more"]})
    return [next((k for k in sorted(s["own"]) if held[k] == 1), min(s["own"])) for s in series]


def _make(data, cfg, new, zone, ids):
    labs = _prepared(data, ranges.config(cfg), zone, ids)
    _in_units(labs, cfg.get("units") or {})
    for s in labs:
        s["unit"] = units.said(s["unit"]) or ""
    _words(labs)
    series = _joined(labs)
    nick, shown, panels = cfg.get("labNicknames") or {}, data.get("labNames"), _panels(series)
    series = [s for s in series if s["pts"] or s["txt"]]   # (one with no time that can be read is on no page)
    imports = data.get("imports") or {}

    def named(imp):   # sources.js sourceText, without its days
        x = imports.get(str(imp)) or {}
        return f"{x['name']} ({x.get('label') or ''})" if x.get("name") else x.get("label") or ""

    def source(p):    # same.js pointSources
        linked = [f"{n} (same result)" for x in p["same"] if (n := named(x.get("imp")))]
        return "; ".join(dict.fromkeys(x for x in [named(p["imp"]), *map(named, p["also"]), *linked] if x))

    def flag(f):
        return FLAGS.get(f[:1].upper(), "flagged") if f.strip() else None

    def places(p):    # lab-ledger.js labDec
        n = _decimals(p["text"])
        return n if n is not None else 0 if p["v"] is None else _decimals(_js(p["v"])) or 0
    out = []
    for s, key in zip(series, _own_keys(series)):
        out.append(Series(key, common.display_name(s["test"], nick, shown), panels[s["test"]], s["unit"], tuple(
            Point(p["t"], zone.day(p["t"]), p["v"], p["text"] or ("" if p["v"] is None else _short(p["v"])), p["lo"], p["hi"],
                  _range_said(p), flag(p["flag"]), _place(p), source(p), p["imp"] in new, places(p), p["orig"] or p["was"], p["hidden"], p["moved"], p["crit"], tuple(p["of"]))
            for p in s["pts"]), tuple(
            Text(p["t"], zone.day(p["t"]), p["said"], flag(p["flag"]), p["range"] or None, p["unknown"], p["other"],
                 named(p["imp"]), p["imp"] in new, p["hidden"], p["moved"]) for p in s["txt"]), tuple(sorted({*s["own"], *s["more"]})), s["test"], s["code"], tuple(s["labs"]), s["of"]))
    return tuple(out)
