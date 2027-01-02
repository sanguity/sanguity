"""The visit summary (#48): one or two printed pages to bring to an appointment, made from a profile's records.

build() reads the records the page reads (records.assemble: corrections, matched lab names and every import put
together) and the profile's settings (the Overview's key labs, lab nicknames), and returns the summary as a plain
object, each lab by the name the page shows it by (a name the user gave it, else Sanguity's, the records' labNames,
else the records' own: importers.common.display_name, #1332); the page previews that object, and render() lays the same object out as a PDF (pdfdoc.py, standard
library only). The PDF is made in memory for each request and streamed: it is never written to disk or kept.

Sections, each optional (SECTIONS):
  allergies      the records' allergies (problems.allergies), as recorded, or the record of none known
  conditions     every condition the records list (problems.conditions), current first, then those not active under
                 their own heading, each left out on request (#1373)
  out_of_range   results since the "since" date that are out of range, each judged against the reference range
                 printed on its own report (the result's own low and high, or the lab's own flag): never one range
                 across results or labs. A result whose report gives no range and no flag is judged against the
                 range the person set in Settings for that lab and unit (#44, server/ranges.py), if one fits; the
                 range is then printed with "(settings)" after it, and the note under the table says what that is.
                 Every flag worked out from a range is by ranges.judge, the one rule (#752: "<15" against a low of 15 is
                 low). A result that came twice is one, with any range and flag either copy has; a lab in two units is a
                 row in each, every result in one (_series, #781). A result given in words is listed where its own report
                 flags it, in its words with its flag, and never judged (words(), #1236)
                 A result dated ahead of today (a year typed wrong) is never a row's latest where one up to today is, and
                 is never a trend's Then, Now, Change or line: the note under each table says which tests have one
  trends         the key labs (overview.keyLabs) and any the person picked: the last result on or before the
                 "since" date, the latest, the change (none from a value given as "<5", #718), and a sparkline of
                 the results between (each [day, value, flag, low, high, "settings" for a range from settings, the
                 value as given], drawn against their ranges, #299), and a
                 chart of them (#302) whose band has a step for each result with a range (none beside one without,
                 ranges.steps, #752), each said with its source ("on report", "from settings": #649, #717, #752); a
                 Then judged against a range other than its row's (its Now's) says so in its cell (#717, #752); under
                 each table and the charts, what their flags are judged against (notes(), the preview's and the PDF's)
  medications    current medications (status active, or no status and no end date)
  family         family history (#1134, family.summary_rows): each relative, their conditions with the onset ages,
                 and whether they have died, as the records and the person's own entries say; ticked unless unticked,
                 as first visits ask for it
  appointments   upcoming appointments
  prep           the visit's questions and notes (visitprep.print_rows: the chosen appointment's, or the general prep
                 with none chosen, as the person making it sees them, #1668): each question with a box to tick and a
                 line for its answer (and the answer, once asked), then the notes, then what to mention
  measures       the phone's and watch's measures and the newer kinds of record (#225, server/measures.py): home
                 blood pressure, glucose, temperature, blood oxygen, respiratory rate, VO2 max, immunizations, ECGs,
                 BMI and growth; each offered only when the profile has some, and unticked unless the person ticks it
                 (or Settings → Visit summary ticks it at first, #186)
  extra sections registered by other features (register_section), such as the journal's recent symptoms (#49)

The "since" point is the last visit before today, or another past visit's date the person picks; with no past
visit, 90 days back. The appointment it is for is the next upcoming one by default.

The questions and notes are the visit prep's (visitprep.py, #1668): shared with everyone who can see the profile, or
only their writer's, whose summary alone prints them. The old questions drafts (#219, summary_drafts: one per person
and profile; until #219 one per profile, the settings key summary.questions, which schema step 31 moved to the people
who saw it) moved into visit prep at schema step 68, each its writer's own.

Where something that belongs in the summary was left out because it couldn't be read (_unread), the summary says so
first, and a section with nothing in it says that it can't be said to be all, in place of its words for none
("unread": {"top", "none"}, there only then).

Sanguity shows what the records say. The summary doesn't interpret anything, and carries the "not medical advice"
notice on every page.
"""
import contextlib, contextvars, datetime, math, re

from . import clock, family, measures, medications, pdfdoc, problems, ranges, records, settings, units
from .importers import common

SECTIONS = [("allergies", "Allergies"), ("conditions", "Conditions"), ("out_of_range", "Out-of-range results"), ("trends", "Trends since the last visit"),
            ("medications", "Current medications"), ("family", "Family history"), ("appointments", "Upcoming appointments"),
            ("prep", "Questions and notes")]
NOTICE = ("Made by Sanguity from your own records. This isn't medical advice: it shows what the records say, and "
          "out-of-range results are flagged against the reference range printed on each result's own report "
          "(or, for a result whose report gives none, a range set under Labs and ranges, marked as such). "
          "Your care team interprets them in context.")
SETTINGS_NOTE = "(settings): a range from settings, set by you for results whose report gives none; not from the lab."
MAX_QUESTIONS, MAX_QUESTION_TEXT, MAX_PICKED = 30, 4000, 20   # (MAX_QUESTION_TEXT: the bound on an old page's ignored questions)
MAX_PAGES = 2
# (#1373) the conditions the person leaves out of one summary (never kept): at most so many names, each so long; the
# not-active conditions listed at most so many, the rest counted
MAX_LEAVE_OUT, MAX_LEAVE_OUT_NAME, MAX_OTHER_CONDITIONS = 200, 300, 15
CONDITIONS_NOTE = "As the records list them, with the status each gives."
ALLERGIES_NOTE = "As recorded; none listed doesn't mean none."
UNREAD_TOP = "Some of the records couldn't be read, so this summary may leave something out."
UNREAD_NONE = "Some of the records couldn't be read, so this can't be said to be all."
DEFAULT_DAYS = 90   # the "since" point with no past visit

# Other features add a section here (register_section): (id, label, rows(db, pid, data, since, today) -> [{"when",
# "title", "text"}]). The journal (#49) is meant to add "symptoms", recent symptoms; rows are shown as a list.
# A watch's ECGs and irregular rhythm notifications (#182) are watch data, not records: measures.py offers them, with
# the other phone and watch measures, as sections of their own, left unticked (#225).
EXTRA = []


def register_section(sid, label, rows):
    if sid in {s for s, _ in SECTIONS} or sid in measures.IDS or sid in {s for s, _, _ in EXTRA}:
        raise ValueError(f"summary section {sid} is registered twice")
    EXTRA.append((sid, label, rows))


def sections():
    return [*SECTIONS, *((s, l) for s, l, _ in measures.SECTIONS), *((s, l) for s, l, _ in EXTRA)]


class SummaryError(ValueError):
    pass


def today(db=None, uid=None):
    """Today for the person making the summary: in their own time zone (#42), else the server's."""
    return settings.local_now(db, uid).date() if db is not None and uid is not None else clock.today()


def date_format(db, uid):
    """The person's date format (#42): "mdy", "dmy", "ymd", or "" (not chosen: written as "Nov 15, 2026")."""
    return settings.effective(db, None, uid)["dates.format"][0] or ""


# the date format and the prepared year of the summary being drawn (render sets them; each request has its own)
_DATES = contextvars.ContextVar("summary_dates", default=("", None))


@contextlib.contextmanager
def dated(s):
    """Dates drawn in s's date format, this year's without the year, while a PDF of s is drawn (s: "date_format",
    "prepared"): the visit summary's and a lab day's (labday.py, #1258)."""
    token = _DATES.set((s.get("date_format") or "", int(str(s.get("prepared") or "0")[:4] or 0) or None))
    try:
        yield
    finally:
        _DATES.reset(token)


# ---------------------------------------------------------------- a questions draft's lines (visit prep reads a moved one)

def question_list(text, most=MAX_QUESTIONS):
    """The draft as a list of questions: one per line, any bullet or number in front taken off; at most `most` (None:
    every line, as visit prep reads a moved draft, #1668)."""
    out = []
    for line in (text or "").split("\n"):
        q = re.sub(r"^\s*(?:[-*•·]+|\d{1,2}[.)])\s*", "", line).strip()
        if q:
            out.append(" ".join(q.split()))
    return out if most is None else out[:most]


# ---------------------------------------------------------------- reading the records

def _day(t):
    t = str(t or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", t):
        return None
    try:
        datetime.date.fromisoformat(t[:10])   # (#1930) a day no calendar has ("2026-11-99") is no day: the point is left out
    except ValueError:
        return None
    return t[:10]


def local_day(t, tz=None):
    """A result's or an event's day as the page shows it (dates.js isoDay, hrzones._day): a time with "Z" or an offset
    in the person's time zone (tz: a tzinfo; None, the server's, as settings.local_now falls back), one without as
    written (its first 10 characters); None where it isn't a date (_day). (#1258: a result drawn at 02:00 UTC is the
    evening before's in Chicago, and its lab day's drawer says so.)"""
    try:
        x = datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except ValueError:
        return _day(t)
    try:
        return x.astimezone(tz).date().isoformat() if x.tzinfo else _day(t)
    except OverflowError:   # 9999-12-31T23:59:59Z in a zone east of UTC: not a day this zone has; the day it is written
        return _day(t)


def time_zone(db, uid):
    """The person's time zone (the "dates.timeZone" setting) as a tzinfo; None for the server's where it isn't set or
    the system has no time zone database (as settings.local_now)."""
    zone = settings.effective(db, None, uid)["dates.timeZone"][0]
    if zone:
        try:
            import zoneinfo
            return zoneinfo.ZoneInfo(zone)
        except Exception:
            pass
    return None


def days(db, uid):
    """local_day in this person's own time zone, for readers that take a day() (_series, _visits, _upcoming_rows,
    visitprep): an appointment at 23:00 UTC is the next morning's in Sydney (#1671)."""
    tz = time_zone(db, uid)

    def day(t):
        return local_day(t, tz)
    day.tz = tz
    return day


def moment(t, day=None):
    """What the times of one day are sorted by: the instant, a time without an offset read in the zone of day (days():
    the person's own), so 20:00 comes after what's written as 01:00Z that evening (#1671); a day alone, its start. One
    that isn't a time, as text before them all."""
    try:
        x = datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        x = x if x.tzinfo else x.replace(tzinfo=getattr(day, "tz", None)) if getattr(day, "tz", None) else x.astimezone()
        return (1, x.timestamp(), str(t))
    except (ValueError, OverflowError, OSError):
        return (0, 0.0, str(t))


def local_time(t, tz=None):
    """A time with "Z" or an offset as the wall clock said it in tz (None: the server's), without one: for a page that
    shows it as written (a share link's, in its maker's zone); any other, as it is."""
    try:
        x = datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        return x.astimezone(tz).replace(tzinfo=None).isoformat() if x.tzinfo else t
    except (ValueError, OverflowError):
        return t


def utc_offset(t, tz=None):
    """The offset local_time's wall clock had from UTC at t, "UTC−8" or "UTC+5:30"; "" for a time without one of its own,
    whose zone isn't known."""
    try:
        x = datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        if not x.tzinfo:
            return ""
        m = int(x.astimezone(tz).utcoffset().total_seconds() // 60)
    except (ValueError, OverflowError):
        return ""
    h, rest = divmod(abs(m), 60)
    return "UTC" + (f"{'+' if m > 0 else chr(0x2212)}{h}" + (f":{rest:02d}" if rest else "") if m else "")


def fmt_date(d):
    if not d:
        return ""
    try:
        x = datetime.date.fromisoformat(d[:10])
    except ValueError:
        return str(d)
    f = _DATES.get()[0]
    if f == "ymd":
        return x.isoformat()
    return f"{x.day} {x.strftime('%b')} {x.year}" if f == "dmy" else f"{x.strftime('%b')} {x.day}, {x.year}"


def fmt_num(v):
    if v is None:
        return ""
    a = abs(v)
    if 0 < a < 0.01:   # two places would leave a digit, or none
        return f"{v:.{1 - math.floor(math.log10(a))}f}".rstrip("0")
    if a >= 100:
        return f"{v:.0f}"
    s = f"{v:.1f}" if a >= 10 else f"{v:.2f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def stored(v):
    """A range's limit as it's stored, as Labs prints it (ranges.js rangeWords): "0.699", not fmt_num's "0.7", so a value
    of 0.699 never sits beside a range that seems to leave it out, nor 0.0041 High beside "< 0"."""
    return f"{v:.10g}"


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


OWN_UNIT = re.compile(r"(\S+)\s+([^\d\s-]\S*)")


def _apart(text, v):
    """A value reported with a unit of its own ("37 Cel", "72 /min": an import's vitals, put in the series' unit), as its
    number, or as none where that isn't v, the number in the series' unit (#1102: "37 Cel °F"); www/js/units.js
    saidApart is the same."""
    m = OWN_UNIT.fullmatch(text)
    if not m or v is None or ranges.common.value_number(text) is not None:
        return text
    n = ranges.common.value_number(m.group(1))
    return text if n is None else m.group(1) if n == v else text if ranges.comparator(text) else ""


def _pt(p):
    """A result point [time, value, low, high, flag, text, source tag, edge] as a dict (edge: whether its one-sided
    range leaves its limit's edge out, "<" or ">", #780), its flag as stored read as its report's (ranges.read_flag,
    #839: an older import's "N" is no flag, its ">" High, as the page reads them), before its copies are put together."""
    p = list(p) + [None] * (8 - len(p)) if isinstance(p, (list, tuple)) else [None] * 8
    v, lo, hi, text, edge = _num(p[1]), _num(p[2]), _num(p[3]), str(p[5] or "").strip(), str(p[7] or "")
    text = _apart(text, v)
    crit = {"critical": True} if ranges.common.flag_code(p[4]) in ("HH", "LL", "AA") else {}   # its lab's own word, beside its flag (a share link's page)
    return {"t": p[0], "d": _day(p[0]), "v": v, "lo": lo, "hi": hi, "flag": ranges.read_flag(p[4], v, lo, hi, text, edge), **crit,
            "text": text, "rs": "report", "edge": edge}


def convert(p, unit, to, a, b):
    """A result of _series (_pt's dict) from unit into to, the value in that unit being value x a + b (units.py: exact
    conversions only): its value, its text (its bound as printed), its range; what was reported kept as its "reported"
    text (www/js/units.js applyUnits), the first conversion's where it's converted again (#1540: joined to its test's
    first series, then put in this person's units), none where it says what's shown now. None where a number would
    pass the largest float (said in no unit)."""
    q = dict(p)
    if p["v"] is not None:
        x = p["v"] * a + b
        if not common.finite(x):
            return None
        shown = p["text"] or fmt_num(p["v"])
        q["reported"] = p.get("reported") or f"{shown} {units.said(unit)}".strip()
        q["v"] = x
        if p["text"] and ranges.common.value_number(p["text"]) is not None:   # its bound as printed ("<", "=<")
            bound = ranges.common.BOUND.match(p["text"])
            q["text"] = (bound.group(0).strip() if bound else "") + units.fmt(x, units.sig(shown))
        if q["reported"] == f"{value_text(q)} {units.said(to)}".strip():
            del q["reported"]
    for k in ("lo", "hi"):
        if p[k] is not None:
            y = p[k] * a + b
            if not common.finite(y):
                return None
            q[k] = float(units.fmt(y, units.sig(repr(p[k]))))
    return q


def _judged(p, name, unit, rcfg):
    """A result's range, flag and its range's source by the one rule (#752, server/ranges.py judge): its report's range and
    flag; where it gives a range and no flag, the flag worked out against it; where it gives neither, the range set in
    Settings that fits it (#44, rcfg: ranges.config()), its flag worked out against that."""
    own = p["v"] is None or ranges.has_own(p["lo"], p["hi"], p["flag"])
    lo, hi, f, rs = ranges.judge(p["v"], p["lo"], p["hi"], p["flag"], p["text"], None if own else ranges.find(rcfg, name, unit, p["d"]),
                                 p["edge"])
    return {**p, "lo": lo, "hi": hi, "flag": f, "rs": rs, "edge": p["edge"] if rs == ranges.REPORT else ""}


def out_of_range(p):
    """"High", "Low" or "Flagged" by the result's flag (its report's, read as stored by the one rule, else the one
    worked out against its range: _pt, _judged), or None. "Flagged" for one its report gives without saying which way
    (an "A"), as every page says ◆ (#819: the summary and share links said "Abnormal"). (#839: it read a stored flag by a
    list of its own, "N" as none and ">" as High where the page read both as ◆; the one reading, ranges.read_flag, gives
    "H", "L", "A" or "".)"""
    f = p["flag"].upper()
    return {"H": "High", "L": "Low"}.get(f[:1], "Flagged") if f else None


def range_words(lo, hi, edge="", num=stored):
    """"0.7–1.3", "≤ 5" or "≥ 60" ("" with neither); a limit that leaves its edge out (edge, #780) as printed, "< 5",
    "> 60" (ranges.js rangeWords). num: how a limit is printed (as stored)."""
    if lo is not None and hi is not None:
        return f"{num(lo)}–{num(hi)}"
    if hi is not None:
        return f"{'<' if '<' in (edge or '') else '≤'} {num(hi)}"
    return f"{'>' if '>' in (edge or '') else '≥'} {num(lo)}" if lo is not None else ""


def range_text(p, num=stored):
    w = range_words(p["lo"], p["hi"], p.get("edge"), num)
    return w + " (settings)" if w and p.get("rs") == ranges.SOURCE else w


def value_text(p):
    return p["text"] or fmt_num(p["v"])


NOT_WORKED_OUT = "not worked out"   # a trend's change from or to a value given as a bound (#718; lab-panel.js labStats)


def bound(p):
    """A result given as a bound, "<5" or ">90", not as the value measured: no change is worked out from it."""
    return bool(ranges.comparator(p["text"]))


def own_range(p, num=stored):
    """The range a result is judged against, in words with its source (#752): ["report range", "1.7–2.4"], ["settings
    range", "5–20"]; with none, ["flagged on its report", ""] or ["no range given", ""]. num: range_words'."""
    w = range_words(p["lo"], p["hi"], p.get("edge"), num)
    if w:
        return ["settings range" if p["rs"] == ranges.SOURCE else "report range", w]
    return ["flagged on its report" if p["flag"] else "no range given", ""]


def at_cell(p, row=False):
    """A trend's Then or Now: its value, day and flag in words (#649); and where the range it's judged against isn't the
    row's (row: its Now, whose range is the row's Now's range; None with none since, the row's range then blank), that
    range and its source, which its cell says ("own", #717, #752: a Then of 4 Low against 5–20 from settings sat beside
    the row's only range, the report's 3–17; a Then of 1.6 Low against its report's 1.7–2.4 beside 1.5–2.5 from settings)."""
    mine = own_range(p)
    other = row is not False and mine != (own_range(row) if row else ["no range given", ""])
    return {"value": value_text(p), "date": p["d"], "flag": out_of_range(p), **({"own": mine} if other else {}),
            **({"reported": p["reported"]} if p.get("reported") else {})}   # (#1540: shown in another unit, what was reported)


def _series(data, rcfg=None, day=_day, now=None):
    """{name: {"name", "unit", "pts": [point dict with its source], "also": [the name's series in other units]}}: every
    import's series of a name and unit put together (the same test from two sources is one trend), each result keeping
    its own range. Two copies of one result (the same time, value as given and unit: from two sources, or twice from
    one), which the records' crossmatch.copies gave the one result's range (its edge with it, #780) and flag (#781: a
    copy with no range beside one with its report's range and Low kept the first, and the summary and a share link
    said 3.2 with neither), are one, with the sources of both (a "Same result" link's too: crossmatch.apply). Then each
    result is judged by the one rule (#752). A series in a unit that converts exactly to its test's first series' (its
    "join", units.annotate: 131 g/L of hemoglobin beside g/dL) is put in that one's unit first, each result by convert,
    what was reported kept beside it, so it's that trend as on the page (#1540). Otherwise a lab in two units is a
    series in each, as the records page keeps it (#438), none left out (#781: only the latest result's unit was kept, and a Low in the other went unsaid): the one
    with the latest result under its name, the others in its "also", newest first (each() gives every one). rcfg:
    ranges.config(), for results whose report gives no range (#44). Copies crossmatch.copies keeps apart stay two, each
    with its own range and flag (the series' "apart": two the person said aren't the same, #833; two whose reports print
    different ranges, #847), as do two copies saying different things, never one's range beside the other's flag, a
    flagged one after an unflagged one at their time, so a trend's Now and its chart's latest dot are the flagged one.
    A point's "unlisted": its lab events (every copy's) were hidden by hand, so it's on no lab day (crossmatch.unlisted,
    #950), though it's in trends and charts still. day: a time's day (days(): the person's own), each result's "d"; its
    "w" the day as written, the same for everyone (a visit prep's reference, whoever reads it). now: today
    (YYYY-MM-DD): a result dated after it isn't a unit's latest while it has another (_latest, #2033); None: not asked."""
    imports = data.get("imports") or {}
    label = lambda imp: (imports.get(str(imp)) or {}).get("label") or ""
    by = {}
    for s in data.get("labs") or []:
        if not isinstance(s, dict) or not s.get("name") or not isinstance(s["name"], str) or s.get("watch"):
            continue
        unit, same = s.get("unit") or "", s.get("same") if isinstance(s.get("same"), dict) else {}
        apart = s.get("apart") if isinstance(s.get("apart"), dict) else {}
        unlisted = s.get("unlisted") if isinstance(s.get("unlisted"), dict) else {}
        pts, judged = [{**p, "w": p["d"], "d": p["d"] and day(p["t"])} for p in map(_pt, s.get("pts") or [])], False
        join = s.get("join")   # (#1540) in its test's first series' unit, as the page charts it (units.annotate)
        if isinstance(join, list) and len(join) == 2 and isinstance(join[0], str) and join[0] and _num(join[1]) \
                and common.finite(join[1]) and join[1] > 0:
            # each judged in the unit it came in first, a range from Settings by that unit's (as the page applies
            # them, before it converts: www/js/store.js), then converted with it
            moved = [convert(_judged(p, units.test_of(s), unit, rcfg), unit, join[0], join[1], 0.0) for p in pts]
            if all(q is not None for q in moved):
                pts, unit, judged = moved, join[0], True
        for n, p in enumerate(pts):
            if p["d"]:
                srcs = [label(s.get("imp")), *(label(x.get("imp")) for x in same.get(str(n)) or () if isinstance(x, dict))]
                by.setdefault((s["name"], unit), []).append({**p, "unit": unit, "src": srcs, "apart": apart.get(str(n)), "test": units.test_of(s),   # (#1648, popped below)
                                                             "unlisted": bool(unlisted.get(str(n))), "judged": judged})
    out, tests = {}, {k: {p["test"] for p in pts} for k, pts in by.items()}   # (#1648: what a pick matches, picked())
    for (name, unit), pts in by.items():
        pts.sort(key=lambda p: (p["d"], moment(p["t"], day)))   # (its day first: a date alone sorts among times with an offset)
        kept, at = [], {}
        for p in pts:   # (as the page's same.js isCopy compares them)
            key = (p["t"], p["v"], p["text"], p["lo"], p["hi"], p["flag"], p["edge"], p.pop("apart"))
            k = at.get(key)
            if k is None:
                at[key] = p
                kept.append(p)
            else:   # the same result again (crossmatch.copies made its copies one): once, from both sources
                k["src"] += p["src"]
                if p.get("critical"):
                    k["critical"] = True
                k["unlisted"] = k["unlisted"] and p["unlisted"]   # on a lab day while any copy is (util-app.js labDraws)
        pts = [{**(p if p.pop("judged") else _judged(p, test, unit, rcfg)), "src": "; ".join(dict.fromkeys(x for x in p["src"] if x))}
               for p in kept for test in [p.pop("test")]]   # (#1648) a range set in Settings is its test's
        pts.sort(key=lambda p: (p["d"], moment(p["t"], day)[:2], bool(p["flag"])))   # (#833) at one time, a flagged result last
        out.setdefault(name, []).append({"name": name, "unit": unit, "pts": pts, "tests": tests[(name, unit)]})
    for name, ss in out.items():
        last = {s["unit"]: _latest(s["pts"], now) if now else s["pts"][-1] for s in ss}
        ss.sort(key=lambda s: (not now or last[s["unit"]]["d"] <= now, last[s["unit"]]["d"], moment(last[s["unit"]]["t"], day)), reverse=True)   # the latest result's unit first
        out[name] = {**ss[0], "also": ss[1:]}
    return out


def each(series):
    """Every series of _series(): each name's, then its other units' (#781)."""
    for s in series.values():
        yield s
        yield from s["also"]


def text_flag(s, n):
    """(#1236) (the flag, "H", "L", "A" or "", and the range as printed) that text result n of a records' series has on
    its own report (crossmatch.word_flags): never judged here."""
    marks = s.get("txtFlags")
    m = marks.get(str(n)) if isinstance(marks, dict) else None
    return (str(m.get("flag") or ""), str(m.get("range") or "")) if isinstance(m, dict) else ("", "")


def unknown(s, n):
    """Whether it can't be told if text result n of series s is flagged on its own report (crossmatch.word_flags)."""
    marks = s.get("txtFlags")
    m = marks.get(str(n)) if isinstance(marks, dict) else None
    return isinstance(m, dict) and bool(m.get("unknown"))


def expects_other(s, n):
    """Whether the report of text result n of series s gives other words as its range and no flag (crossmatch.other_words)."""
    marks = s.get("txtFlags")
    m = marks.get(str(n)) if isinstance(marks, dict) else None
    return isinstance(m, dict) and bool(m.get("other"))


def flag_word(s, n):
    """{"flag": "High", "Low" or "Flagged"} of text result n of series s where its own report flags it, {"unknown": True}
    where that can't be told ("other": True too where its report expects other words), else {}."""
    f = out_of_range({"flag": text_flag(s, n)[0]})
    return {"flag": f} if f else {"unknown": True, **({"other": True} if expects_other(s, n) else {})} if unknown(s, n) else {}


def range_unknown(s, n):
    """Whether text result n of series s is flagged on its report, but which range is its can't be told (crossmatch.word_flags)."""
    marks = s.get("txtFlags")
    m = marks.get(str(n)) if isinstance(marks, dict) else None
    return isinstance(m, dict) and bool(m.get("rangeUnknown"))


def range_said(r):
    """An out-of-range row's range as said: "not given" where its report gives none, "not known" where whose can't be
    told (www/js/summary.js sumRange)."""
    return r["range"] or ("not known" if r.get("range_unknown") else "not given")


def not_judged(names):
    """The words for the tests with results in words that may be flagged or not (www/js/ranges.js wordsNotJudged)."""
    more = f" and {len(names) - 3:,} more" if len(names) > 3 else ""
    return f"{', '.join(names[:3])}{more}: given in words, not judged here"


def not_judged_said(names, expected):
    """The summary's sentence for them, in its preview and PDF: every one whose report expects other words (expected:
    [[label, [[words, day]], how many more]]: a day None only for the test's one such result with nothing later) by name
    with its words, then the rest (names holds all, those first) as not_judged names them."""
    if not expected:
        return f"{not_judged(names)}."
    said = [f"{label}: " + ", ".join(text + (f" on {fmt_date(d)}" if d else "") for text, d in results)
            + (f" and {more:,} more" if more else "") for label, results, more in expected]
    rest = names[len(expected):]
    said += rest[:3] + ([f"and {len(rest) - 3:,} more"] if len(rest) > 3 else [])
    return f"Given in words, not judged here: {'; '.join(said)}."


def none_out(s):
    """What the out-of-range list says with nothing in it: none are, but for the results that came with no range to be
    outside of and those in words that can't be told, and which tests have results dated ahead of today. Where some of
    the records couldn't be read, that in place of "none", and the same two sentences after it."""
    if s.get("unread"):
        return " ".join([s["unread"]["none"], *([s["not_judged_said"]] if s.get("not_judged") else []),
                         *([ahead_said(s["ahead"])] if s.get("ahead") else [])])
    numbers = " given in numbers" if s.get("not_judged") else ""
    bare, of = s.get("no_range") or (0, 0)
    if bare and bare == of:
        said = f"{of:,} result{'' if of == 1 else 's'}{numbers} since then, {'with no' if of == 1 else 'none with a'} reference range."
    else:
        said = (f"No results{numbers} since then are outside the reference range on their own report."
                + (f" {bare:,} of {of:,} results{numbers} came with no reference range." if bare else ""))
    return said + (f" {s['not_judged_said']}" if numbers else "") + (f" {ahead_said(s['ahead'])}" if s.get("ahead") else "")


def words(data, day=_day):
    """(#1236) The results given in words ("Detected", "No growth"), which _series leaves out (it reads numbers):
    {name: [{"t", "d", "w", "text", "flag", "range", "unknown", "other", "range_unknown", "src"}]}, each name's oldest first; one from two imports (the same
    time and words) once, with the flag either report gives it; where none does and either report expects other words,
    still "unknown". day: as _series'."""
    imports, by = data.get("imports") or {}, {}
    for s in data.get("labs") or []:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not s["name"] or s.get("watch") or not isinstance(s.get("txt"), list):
            continue
        src = (imports.get(str(s.get("imp"))) or {}).get("label") or ""
        for n, x in enumerate(s["txt"]):
            text = " ".join(str(x[1] or "").split()) if isinstance(x, list) and len(x) >= 2 else ""
            if not text or not _day(x[0]):
                continue
            f, rng = text_flag(s, n)
            p = by.setdefault(s["name"], {}).setdefault((str(x[0]), text), {"t": x[0], "d": day(x[0]), "w": _day(x[0]), "text": text, "flag": "", "range": "", "unknown": True, "other": False, "range_unknown": False, "srcs": {}})
            p["srcs"][src] = 1
            p["unknown"] = p["unknown"] and unknown(s, n)
            p["other"] = p["other"] or expects_other(s, n)
            if f and not p["flag"]:
                p["flag"], p["range"], p["range_unknown"] = f, rng, range_unknown(s, n)
    for ps in by.values():
        for p in ps.values():   # (a copy with no range beside it hides nothing; a flag either gives still wins)
            p["unknown"] = p["unknown"] or (p["other"] and not p["flag"])
    return {name: [{**p, "src": "; ".join(x for x in p.pop("srcs") if x)} for p in sorted(ps.values(), key=lambda p: (p["d"], moment(p["t"], day)[:2], bool(p["flag"])))]
            for name, ps in by.items()}


def picked(series, names):
    """(#1648) The names of _series()' series that picks (names: key labs, the labs picked for a summary) stand for, in
    their order: each pick's own, then its test's in units that can't be converted to its chart's, named for their unit
    (units.name_apart: "Vitamin D, 25-OH" brings "Vitamin D, 25-OH (nmol/L)" too, or its newer results went unsaid). A
    pick of the unit's own series brings that one alone."""
    return list(dict.fromkeys(x for n in names if isinstance(n, str)
                              for x in [*([n] if n in series else []), *(k for k, s in series.items() if any(n in u["tests"] for u in [s, *s["also"]]))]))


def _visits(data, now, day=_day):
    past = [(d, e) for e in data.get("events") or [] if e.get("k") == "visit" and not e.get("hidden") and (d := day(e.get("t")))
            and d < now]
    past.sort(key=lambda x: (x[0], moment(x[1].get("t"), day)), reverse=True)
    return [{"date": d, "title": e.get("title") or "Visit", "sub": e.get("sub") or ""} for d, e in past]


def _upcoming_rows(data, now, day=_day):
    """The records' appointments from today on, soonest first, as they are (visitprep.ident reads them). day: as _series'."""
    rows = [u for u in data.get("upcoming") or [] if isinstance(u, dict) and (day(u.get("t")) or "") >= now]
    rows.sort(key=lambda u: (day(u.get("t")), moment(u.get("t"), day)))
    return rows


def _upcoming(data, now, day=_day):
    return [{"date": day(u["t"]), "title": u.get("title") or "Appointment", "who": u.get("who") or "",
             "where": u.get("where") or ""} for u in _upcoming_rows(data, now, day)]


def _medications(data, now):
    """The current medications: the medications the page shows (records._assemble's, medications.py: your own among
    them, your changes made, those hidden left out, #1091), each listing of theirs that's taken now (medications.runs:
    started by now, not stopped or ended before it) and whose status, if it gives one, says it's taken: two strengths the
    records both list as active are two rows, one listed by two sources one (medications.one_each), one its source lists
    from one day in two sets of instructions two ("together"), the medication's own name
    on the one it's known by. Those are together, the newest first, each with the day its record is from ("listed"), all
    but the first with "more" (the medication counted once), and what's said with them ("note"); one alone has the day and a
    note too where a later strength was stopped (medications.unsure)."""
    rows = []
    for m in data.get("medications") or []:
        spans, mine = m.get("spans") or [], []
        known = medications.lead(spans) if spans else None
        taken = [s for s in reversed(spans) if str(s.get("from") or "") <= now and _taken(s, now) and _said_taken(s)]
        # (first the one it's known by, then the others, the longest current first: one of each strength)
        listed = medications.newest_first(medications.one_each(sorted(taken, key=lambda s: (s is known, medications.till(s)), reverse=True)), spans)
        for s in listed:
            # (#1358) the name with the strength typed in (an own entry's, or a change's to a record's listing), as the
            # drawer and share links show it, for the summary and the emergency card; a record's own is in its name already
            name = " ".join(x for x in (m.get("name") or "Medication", medications.typed_strength(m)) if x) if s is known else s.get("title") or "Medication"
            mine.append(({"name": name, "instructions": s.get("dose") or "", "since": s.get("from") or "",
                          "source": "Your own entry" if m.get("own") else ", ".join(s.get("sources") or [])}, medications.listed_on(s)))
        if note := medications.unsure(m, listed, now):
            mine = [({**r, "listed": day, "note": note, **({"more": True} if i else {})}, day) for i, (r, day) in enumerate(mine)]
        if mine:
            rows.append([r for r, _ in mine])
    return [r for g in sorted(rows, key=lambda g: g[0]["name"].lower()) for r in g]


def _said_taken(s):
    """Whether a listing's status, if it gives one, says it's taken (or stopped on a day to come: a stop planned)."""
    status = str(s.get("status") or "").strip().lower()
    return not status or status in medications.ACTIVE or bool(s.get("until") and status == "stopped")


def _taken(s, now):
    """Whether a listing begun is current: medications.runs, or till the day of a dose change dated ahead."""
    return medications.runs(s, now) or bool(not s.get("stopped") and s.get("to") and s["to"] > now)


def options(db, pid, uid):
    """What the page offers before building: appointments (each with its identity, visitprep.ident: the visit prep's,
    #1668), past visits, labs and the key labs."""
    from . import visitprep   # (here: visitprep imports this module)
    now, day = today(db, uid).isoformat(), days(db, uid)
    data = records.assemble(db, pid) or {"events": [], "labs": []}
    cfg = settings.merged(db, pid, uid)
    series = _series(data, day=day, now=now)
    nick, shown = cfg.get("labNicknames") or {}, data.get("labNames")   # (#1332) the user's names, then Sanguity's
    key_labs = picked(series, (cfg.get("overview") or {}).get("keyLabs") or [])
    have = set(measures.offered(measures.context(db, pid, data, cfg)))   # (#225) those with something, unticked ("off")
    ticked = set((cfg.get("summary") or {}).get("ticked") or [])   # unless Settings ticks them at first (#186)
    secs = [{"id": s, "label": l, **({"off": True} if s in measures.IDS and s not in ticked else {})} for s, l in sections()
            if s not in measures.IDS or s in have]
    return {"today": now, "upcoming": [{**u, "ident": visitprep.ident(r)} for u, r in zip(_upcoming(data, now, day), _upcoming_rows(data, now, day))],
            "visits": _visits(data, now, day)[:40],
            "labs": sorted(({"name": n, "label": common.display_name(n, nick, shown)} for n in series), key=lambda x: x["label"].lower()),
            "keyLabs": key_labs, "sections": secs,
            # (#1373) each condition the records list, for the page's list to leave some out of one summary
            "conditions": [{"name": c["name"], "status": c["status"]} for c in problems.conditions(data)],
            "notice": NOTICE, "has_records": bool(data.get("events") or data.get("labs"))}


MAX_MISMATCHES, MAX_WORDS = 3, 200   # of one test's results in words its reports expect otherwise, and of each's words


def _latest(ps, now):
    """The latest of results (oldest first) up to today, else, with all of them dated ahead, the last."""
    return next((p for p in reversed(ps) if p["d"] <= now), ps[-1])


def _ahead(late, label, ps, now):
    """Notes under label those of results ps dated ahead of today, each once (a result in words is in each unit's row)."""
    for p in ps:
        if p["d"] > now:
            late.setdefault(label, set()).add((p["t"], p.get("unit"), p.get("v"), p.get("text")))


def _counted(late):
    return [[label, len(x)] for label, x in sorted(late.items(), key=lambda x: x[0].lower())]


def _tests_said(late):
    """"Potassium (1 result), Sodium (2 results)": every test by name."""
    return ", ".join(f"{name} ({n:,} result{'' if n == 1 else 's'})" for name, n in late)


def ahead_said(late):
    """The sentence that names every test with results dated ahead of today (late: _counted)."""
    return f"Dated ahead of today: {_tests_said(late)}."


# the fields of a stored event and of its details that something in the summary is made from (kinds.py); a value of
# another one that couldn't be read leaves nothing out of it
_EVENT_READ = {"t", "end", "k", "title", "sub", "hidden", "src"}
_DETAIL_READ = {"type", "src", "status", "instructions", "end", "dose", "where", "performer", "rows", "ids", "prescriber", "rxnorm"}


def _belongs(at, wanted):
    """Whether a value records.assemble couldn't read (kinds.read's "left": (the part, then the fields down to it)) is one
    this summary, of the sections wanted, is made from."""
    part, field = at[0], at[1] if len(at) > 1 else None
    if part == "cost" or "ver" in at or "key" in at:
        return False
    if part == "meta":   # an import's profile-wide lists; field None: all of them
        of = {"problems": {"allergies", "conditions"}, "familyHistory": {"family"}, "clinicWeights": {"bmi"}, "upcoming": set(wanted)}
        return field is None or bool(of.get(field, set()) & set(wanted))
    if part in ("series", "point"):
        return field not in ("panel", "n", "records", "src_fmt") and bool({"out_of_range", "trends", "prep"} & set(wanted))
    if part == "event":
        return field is None or field in _EVENT_READ
    return field is None or field in _DETAIL_READ or part == "rows"


def _dated(t):
    """Whether a stored time says when: a day, or only a year or a month."""
    return bool(_day(t) or re.fullmatch(r"\d{4}(-\d\d)?", str(t or "")))


def _unread(data, left, wanted):
    """Whether something that belongs in this summary was left out because it couldn't be read: a value left out as the
    records were put together (left), or a record passed over here for want of the name or the day it's listed by."""
    asked = set(wanted)
    if any(_belongs(at, wanted) for at in left) or problems.unnamed(data) & asked or "family" in asked and family.unread(data):
        return True
    if any(isinstance(u, dict) and not _dated(u.get("t")) for u in data.get("upcoming") or []):
        return True
    of = {"visit": asked, "med": asked & {"medications", "medlog"}, "rx": asked & {"medications", "medlog"},
          "immunization": asked & {"immunizations"}}
    return any(isinstance(e, dict) and not e.get("hidden") and of.get(e.get("k"))
               and (not _dated(e.get("t")) or e["k"] in ("med", "rx") and not str(e.get("title") or "").strip())
               for e in data.get("events") or [])


def build(db, pid, uid, profile_name, opts):
    """The summary as a plain object (what the page previews and render() prints). opts: appointment (index into the
    upcoming appointments, or None for none), since (a past day, YYYY-MM-DD, or None for the last visit), sections
    (ids; "questions", the old id, read as "prep" for one release, #1668), labs (more lab names for the trends),
    leave_out (names of conditions to leave out of this summary, #1373: case and spacing aside, filtered before anything
    else; a name that matches none is ignored). The questions and notes are the visit prep's, as this person sees them
    (visitprep.print_rows): what's sent of them is ignored."""
    from . import visitprep   # (here: visitprep imports this module)
    now_d = today(db, uid)
    now, day = now_d.isoformat(), days(db, uid)
    left, lost = [], []   # what couldn't be read: of the records (kinds.read), and beside them
    data = records.assemble(db, pid, left=left) or {"events": [], "labs": []}
    cfg = settings.merged(db, pid, uid)
    nick, shown = cfg.get("labNicknames") or {}, data.get("labNames")   # (#1332) the user's names, then Sanguity's
    series = _series(data, ranges.config(cfg), day, now)   # the ranges set, with About this person's birth date and sex (#194)
    visits, upcoming = _visits(data, now, day), _upcoming(data, now, day)
    # (#1668) "questions", the old id, is "prep" for one release: a page from before sends it
    asked = {"prep" if x == "questions" else x for x in opts.get("sections") or []}   # (#1373) in the order sections() gives them, Allergies and Conditions first
    wanted = [s for s, _ in sections() if s in asked]
    # (#1373) a condition left out appears nowhere in this summary: filtered here, before the preview, the PDF and the log;
    # with every one the records list left out, the section is left out too, as if unticked (never "No conditions in the
    # records.", which would be untrue), the count kept for the log
    drop = {" ".join(n.split()).casefold() for n in opts.get("leave_out") or [] if isinstance(n, str)}
    every = problems.conditions(data) if "conditions" in wanted else []
    kept = [c for c in every if c["name"].casefold() not in drop]
    if every and not kept:
        wanted.remove("conditions")
        if not wanted:   # (the Conditions box still ticked: say what's wrong, not "Pick at least one section.")
            raise SummaryError("Every condition is unticked. Tick one, or pick another section.")
    if not wanted:
        raise SummaryError("Pick at least one section.")

    appt = opts.get("appointment")
    if appt is not None and not (isinstance(appt, int) and 0 <= appt < len(upcoming)):
        raise SummaryError("That appointment isn't one of the upcoming ones.")
    since = opts.get("since")
    if since:
        if not isinstance(since, str) or not _day(since) or since[:10] >= now:
            raise SummaryError("The “since” date must be a day before today.")
        since = since[:10]
        label = next((v["title"] for v in visits if v["date"] == since), "")
    elif visits:
        since, label = visits[0]["date"], visits[0]["title"]
    else:
        since, label = (now_d - datetime.timedelta(days=DEFAULT_DAYS)).isoformat(), f"the last {DEFAULT_DAYS} days"

    more = opts.get("labs") or []
    if not isinstance(more, list) or len(more) > MAX_PICKED:
        raise SummaryError(f"Pick at most {MAX_PICKED} more labs.")
    key_labs = picked(series, (cfg.get("overview") or {}).get("keyLabs") or [])
    trend_names = key_labs + [n for n in picked(series, more) if n not in key_labs]

    said = words(data, day)   # (#1236) results given in words: counted, and listed where their own report flags them

    out = {"profile": profile_name, "prepared": now, "date_format": date_format(db, uid), "for": upcoming[appt] if appt is not None else None,
           "since": {"date": since, "label": label}, "sections": wanted, "notice": NOTICE,
           # (#1567) how many lab results since then (up to today), and in all: with none since, both files say so first
           "results": {"since": sum(since < p["d"] <= now for ps in [*(s["pts"] for s in each(series)), *said.values()] for p in ps),
                       "all": sum(len(s["pts"]) for s in each(series)) + sum(map(len, said.values()))}}
    out["left_out_conditions"] = len(every) - len(kept)   # (#1373) how many, never which: the log's
    if "allergies" in wanted:
        rows, nka, nka_src = problems.allergies(data)
        a = {"rows": [{**r, "name": problems.noted(r["name"], r.get("note", ""), 200), "level": allergy_level(r)} for r in rows],   # (#2140)
             "nka": nka, "nka_src": nka_src}
        out["allergies"] = {**a, "empty": allergy_none(a)}
    if "conditions" in wanted:
        other = [c for c in kept if not c["active"]]
        out["conditions"] = {"current": [c for c in kept if c["active"]], "other": other[:MAX_OTHER_CONDITIONS],
                             "more": max(0, len(other) - MAX_OTHER_CONDITIONS), "unticked": len(every) - len(kept)}
    if {"out_of_range", "trends"} & set(wanted):   # said under either's table, so nothing reads as if every result was looked at
        ahead, names, expected = {}, [], []
        for s in each(series):
            _ahead(ahead, common.display_name(s["name"], nick, shown), s["pts"], now)
        for name, ps in said.items():
            label = common.display_name(name, nick, shown)
            _ahead(ahead, label, ps, now)
            if not any(p["unknown"] and p["d"] > since for p in ps):
                continue
            names.append(label)   # (#1236)
            others = [p for p in ps if p["unknown"] and p["other"] and since < p["d"] <= now]
            if others:   # the newest MAX_MISMATCHES of them, each with its day where there are several or a later result
                q, last = others[-1], _latest(ps, now)
                at = (q["d"], moment(q["t"], day)[:2])
                later = (q["d"], q["text"]) != (last["d"], last["text"]) or any(   # (in words, or a number)
                    p["d"] <= now and (p["d"], moment(p["t"], day)[:2]) > at
                    for s in each(series) if s["name"] == name or name in s["tests"] for p in s["pts"])
                expected.append([label, [[x["text"] if len(x["text"]) <= MAX_WORDS else x["text"][:MAX_WORDS - 1] + "…",
                                          x["d"] if later or len(others) > 1 else None] for x in others[-MAX_MISMATCHES:]],
                                 max(0, len(others) - MAX_MISMATCHES)])
        if ahead:
            out["ahead"] = _counted(ahead)
        if names:
            expected.sort(key=lambda x: x[0].lower())
            first = [x[0] for x in expected]
            out["not_judged"] = first + sorted((n for n in names if n not in first), key=str.lower)
            if expected:
                out["not_expected"] = expected
            with dated(out):
                out["not_judged_said"] = not_judged_said(out["not_judged"], expected)
    if "out_of_range" in wanted:
        rows = []
        for s in each(series):   # a lab in two units: each its own row (#781)
            name = s["name"]
            recent = [p for p in s["pts"] if p["d"] > since]
            flagged = [p for p in recent if out_of_range(p)]
            if not flagged:
                continue
            p = _latest(flagged, now)
            rows.append({"name": name, "label": common.display_name(name, nick, shown), "value": value_text(p), "unit": s["unit"],
                         "flag": out_of_range(p), "range": range_text(p), "date": p["d"], "source": p["src"],
                         "out": len(flagged), "of": len(recent), "key": name in key_labs,
                         **({"reported": p["reported"]} if p.get("reported") else {})})   # (#1540, as at_cell)
        for name, ps in said.items():   # (#1236) in their own words, with the flag their report gives
            recent = [p for p in ps if p["d"] > since]
            flagged = [p for p in recent if p["flag"]]
            if flagged:
                p = _latest(flagged, now)
                rows.append({"name": name, "label": common.display_name(name, nick, shown), "value": p["text"], "unit": "", "flag": out_of_range(p),
                             "range": p["range"], "date": p["d"], "source": p["src"], "out": len(flagged), "of": len(recent), "key": name in key_labs,
                             "words": True, **({"range_unknown": True} if p["range_unknown"] else {})})
        rows.sort(key=lambda r: r["label"].lower())
        rows.sort(key=lambda r: (r["date"] <= now, r["date"]), reverse=True)   # newest first (one dated ahead after them, #2033), the key labs before the rest
        rows.sort(key=lambda r: not r["key"])
        out["out_of_range"] = rows
        numbers = [p for s in each(series) for p in s["pts"] if since < p["d"] <= now]   # (not judged: said with none out)
        if bare := sum(p["lo"] is None and p["hi"] is None and not p["flag"] for p in numbers):
            out["no_range"] = [bare, len(numbers)]
    if "trends" in wanted:
        rows, late = [], {}
        for name, s in ((n, s) for n in trend_names for s in [series[n], *series[n]["also"]]):   # each unit its row (#781)
            before = [p for p in s["pts"] if p["d"] <= since]
            after = [p for p in s["pts"] if since < p["d"] <= now]   # one dated ahead (a year typed wrong) is never Now
            then = before[-1] if before else None
            last = after[-1] if after else None
            # (#1236) a newer result of the test in words ("Detected"): it is the Now, never an older number
            told = [p for x in dict.fromkeys([name, *sorted(t for t in s["tests"] if isinstance(t, str))]) for p in said.get(x) or [] if p["d"] > since]
            _ahead(late, common.display_name(name, nick, shown), [*s["pts"], *told], now)
            told = [p for p in told if p["d"] <= now]
            told.sort(key=lambda p: (p["d"], moment(p["t"], day)[:2], bool(p["flag"])))
            nums = len(after)
            if told and last and (told[-1]["d"], moment(told[-1]["t"], day)[:2]) > (last["d"], moment(last["t"], day)[:2]):
                last = None
            change = None
            if then and last and then["v"] is not None and last["v"] is not None:
                # never from a value given as "<5" or ">90" (#718: "<5" then 6 was "+1"), said as the lab panel says it
                change = NOT_WORKED_OUT if bound(then) or bound(last) else last["v"] - then["v"]
            line = ([then] if then else []) + after
            if len(line) < 2:   # too few since: the last few results, for some shape
                line = [p for p in s["pts"] if p["d"] <= now][-6:]
            # Then flagged as Now is, so the table and the chart agree on it (#649), saying the range it's judged against
            # where that isn't the row's (#717, #752); each spark point [day, value, flag, low, high, "settings" or None,
            # its value as given, its range's edge]: its range from settings where its report gave none (#44), the chart's
            # band marked so; its value as the table says it, "<5" (#718); "<" or ">" where its range leaves its limit's
            # edge out, "<5" (#780)
            now_ = last and {**at_cell(last), "range": range_text(last)}
            if told and not last:
                now_ = {"value": told[-1]["text"], "date": told[-1]["d"], "flag": out_of_range(told[-1]), "range": told[-1]["range"], "words": True}
            rows.append({"name": name, "label": common.display_name(name, nick, shown), "unit": s["unit"],
                         "then": then and at_cell(then, last), "now": now_,
                         "change": change if change in (None, NOT_WORKED_OUT) else ("+" if change > 0 else "") + fmt_num(0 if abs(change) < 1e-9 else change),
                         "since": nums + (0 if last else len(told)),
                         "spark": [[p["d"], p["v"], out_of_range(p), p["lo"], p["hi"], ranges.SOURCE if p["rs"] == ranges.SOURCE else None,
                                    value_text(p), p["edge"]] for p in line if p["v"] is not None]})
        out["trends"] = rows
        if late:
            out["trends_ahead"] = _counted(late)
    if "medications" in wanted:
        out["medications"] = _medications(data, now)
        if unsure := dict.fromkeys(r.pop("note") for r in out["medications"] if r.get("note")):
            out["medications_note"] = " ".join(unsure)
    if "family" in wanted:
        out["family"] = family.summary_rows(data)
    if "appointments" in wanted:
        out["appointments"] = [{**u, "this": i == appt} for i, u in enumerate(upcoming[:10])]
    if "prep" in wanted:   # (#1668) the chosen appointment's visit prep (by its identity), else the general one
        out["prep"] = visitprep.print_rows(db, pid, uid, visitprep.ident(_upcoming_rows(data, now, day)[appt]) if appt is not None else None,
                                           now_d, data=data, left=lost)
    mw = [x for x in wanted if x in measures.IDS]   # the phone's and watch's measures (#225): since the "since" day
    if mw:
        watch_left = []
        ctx = measures.context(db, pid, data, cfg, left=watch_left)
        out["measures"] = measures.blocks(ctx, mw, lambda d: since < d <= now, history=lambda d: d <= now, most=measures.SUMMARY_MOST)
        lost += measures.unread(db, pid, ctx, mw, watch_left)
    extra = []
    for sid, lbl, fn in EXTRA:
        if sid in wanted:
            with dated(out):
                extra.append({"id": sid, "label": lbl, "rows": list(fn(db, pid, data, since, now) or [])})
    out["extra"] = extra
    if "cycle" in wanted:
        from . import cycle_tracking   # (here: it imports this module)
        lost += ["cycle"] if cycle_tracking.unread(db, pid) else []
    if lost or _unread(data, left, wanted):
        out["unread"] = {"top": UNREAD_TOP, "none": UNREAD_NONE}
        if (a := out.get("allergies")) and not a["rows"]:   # never a record of none known as the answer then
            a.update(nka="", nka_src="", empty=UNREAD_NONE)
        for b in (out.get("measures") or {}).values():
            b["empty"] = UNREAD_NONE
    if any(map(from_settings, out.get("out_of_range") or [])) or any(map(uses_settings, out.get("trends") or [])):
        out["settings_note"] = SETTINGS_NOTE   # the page shows it under the tables, as the PDF does
    with dated(out):
        out["notes"] = notes(out)
        if "out_of_range" in out and not out["out_of_range"]:
            out["none_out"] = none_out(out)
        if not out["results"]["since"] and out.get("ahead") and {"out_of_range", "trends"} & set(wanted):
            # (with no result up to today, a section with nothing in it is left out: its names are said up top then)
            named = out.get("out_of_range") or ("out_of_range" not in out and out.get("trends"))
            n = sum(x[1] for x in out["ahead"])
            out["lead_ahead"] = (f"{n:,} result{' is' if n == 1 else 's are'} dated ahead of today." if named
                                 else ahead_said(out["ahead"]))
    return out


def allergy_level(r):
    """(#1373) An allergy's severity and criticality in one cell, as recorded ("Severe · Criticality: High"), the
    Overview's words; an empty one is left out, so never a label with nothing after it. Where records disagree, each
    word with the sources that give it, the worst first: "Severe (Clinic B), Mild (Clinic A)"; one that can't be put
    in that order says so."""
    def word(said, w, srcs):
        odd = problems.unranked(said, w)
        after = ", ".join([*srcs, *(["not ranked here"] if odd else [])])
        return (f"“{w}”" if odd else w) + (f" ({after})" if after else "")

    def words(k):
        said = (r.get("said") or {}).get(k)
        return ", ".join(word(said, w, srcs) for w, srcs in said) if said else r.get(k) or ""
    severity, criticality = words("severity"), words("criticality")
    return " · ".join(x for x in (severity, f"Criticality: {criticality}" if criticality else "",
                                  (lambda e: e[:1].upper() + e[1:])(problems.ended_words(r))) if x)


def allergy_none(a):
    """(#1373) What the Allergies section says with no allergy listed: the record of none known in its own words and
    its source, else "No allergies in the records."; "" when there are allergies (a "none known" record beside a
    listed allergy isn't printed)."""
    if a["rows"]:
        return ""
    if a["nka"]:
        return f"{a['nka']} (as recorded by {a['nka_src']})" if a["nka_src"] else f"{a['nka']} (as recorded)"
    return "No allergies in the records."


def no_results(s):
    """(#1567) What a summary with no lab results since its "since" day says first, the preview's (summary.js sumFind)
    words too: "No results in the records yet." or "No results since <date>."; "" with results since then, or with
    neither results section ticked, or where some of the records couldn't be read."""
    n = s.get("results") or {}
    if s.get("unread") or n.get("since", 1) or not {"out_of_range", "trends"} & set(s["sections"]):
        return ""
    return f"No results since {fmt_date(s['since']['date'])}." if n.get("all") else "No results in the records yet."


def from_settings(r):
    """Whether an out-of-range row's, or a trend's Now's, range is one from settings: never a result in words', whose range
    is its report's own as printed, whatever that says (#1236)."""
    return (r.get("range") or "").endswith("(settings)") and not r.get("words")


def flags_said(rows):
    """The flags of out-of-range rows for the words over them (ranges.flagged_words; summary.js sumFlags): a result in
    words is flagged on its report, a High one too, as it has no range to be outside of (#1236)."""
    return ["Flagged" if r.get("words") else r["flag"] for r in rows]


def uses_settings(r):
    """A trend whose Now's range, or its chart's and sparkline's band, is a range from settings somewhere (#44, #649)."""
    return from_settings(r["now"] or {}) or any(p[5] == ranges.SOURCE for p in r["spark"])


BOUND_NOTE = " A value given as a bound (“<15”) is out of range only where every value it stands for is."
# what a ◆ is, said where there's one (#819: the notes named only High and Low, "outside the range")
FLAGGED_NOTE = " Flagged: flagged on its own report without saying high or low, its value inside its range or with none given."


WORDS_NOTE = " A result given in words is listed where its own report flags it."   # (#1236)


def notes(s):
    """What the tables' and the charts' flags are judged against, said under each (#717, #752), in the preview and the
    PDF alike: {"out_of_range", "trends", "charts", "conditions", "allergies"} (each only with its section; the
    allergies' only with no allergy listed and no record of none known, #1373). A range from settings, a cell judged
    against a range other than its row's, a value given as a bound and a result flagged on its report without saying
    which way (#819, ranges.flagged_words) are said only where there's one."""
    out, oor, tr = {}, s.get("out_of_range"), s.get("trends")
    if "conditions" in s:   # (#1373) whenever the section is there
        out["conditions"] = CONDITIONS_NOTE
    a = s.get("allergies")
    if a is not None and not a["rows"] and not a["nka"]:
        out["allergies"] = ALLERGIES_NOTE
    if oor:
        flags = [r["flag"] for r in oor if not r.get("words")]
        out["out_of_range"] = (f"(2 of 3): how many of the results since then were {ranges.flagged_words(flags_said(oor), 'short')}. Each is "
                               "judged against the range printed on its own report" + (", or, where its report gives none, the range "
                                                                                      "from settings, its Range marked “(settings)”"
                                                                                      if any(map(from_settings, oor)) else "")
                               + "." + (FLAGGED_NOTE if any(map(ranges.says_neither, flags)) else "")
                               + (BOUND_NOTE if any(ranges.comparator(r["value"]) for r in oor if not r.get("words")) else "")
                               + (WORDS_NOTE if any(r.get("words") for r in oor) else "")
                               + (f" {s['not_judged_said']}" if s.get("not_judged") else "")
                               + (f" {ahead_said(s['ahead'])}" if s.get("ahead") else ""))
    if tr:
        sets = any(map(uses_settings, tr))   # its Now's range, or its sparkline's and chart's band (#649)
        flagged = any(ranges.says_neither((r[k] or {}).get("flag")) for r in tr for k in ("then", "now"))
        out["trends"] = ("Then: the last result on or before that day. Since: how many results since. High or Low (in red): "
                         "outside the range on that result's own report" + (", or, where its report gives none, outside the "
                                                                            "range from settings" if sets else "") + "."
                         + (FLAGGED_NOTE if flagged else "")
                         + (" A Then judged against a range other than its row's (its Now's) gives it in its cell (“report "
                            "range” or “settings range” and its numbers)." if any((r["then"] or {}).get("own") for r in tr) else "")
                         + (BOUND_NOTE if any(p[2] and ranges.comparator(p[6]) for r in tr for p in r["spark"]) else "")
                         + (" Change: not worked out from a value given as “<5” or “>90”." if any(r["change"] == NOT_WORKED_OUT for r in tr) else ""))
        drawn = [r for r in tr if sum(1 for p in r["spark"] if p[1] is not None) > 1]   # (_charts': two results or more)
        if drawn:
            out["charts"] = ("Charts: the last result on or before that day and each since (with none since, the last few), the "
                             + band_note(drawn))
    if "trends" in s:
        late = s.get("trends_ahead") or []
        more = [f"Dated ahead of today, so not in Then, Now or Change: {_tests_said(late)}."] if late else []
        if "out_of_range" not in s:   # (said there otherwise: never twice)
            more += [s["not_judged_said"]] if s.get("not_judged") else []
            rest = [x for x in s.get("ahead") or [] if x[0] not in {y[0] for y in late}]
            more += [ahead_said(rest)] if rest else []
        if more:
            out["trends"] = " ".join([*([out["trends"]] if "trends" in out else []), *more])
    return out


def band_note(drawn):
    """What a chart's band and marks are (#649, #752, #819), for charts of these rows (their "spark"): the visit
    summary's and a lab day's (labday.py, #1258). "shaded band each result's own reference range … ." """
    sets = any(p[5] == ranges.SOURCE for r in drawn for p in r["spark"])
    return ("shaded band each result's own reference range" + (" or, for a result whose report gives none, the range from "
                                                               "settings" if sets else "")
            + ", each step marked “on report”" + (" or “from settings”, none beside a result with neither" if sets
                                                  else ", none beside a result whose report gives none")
            + "; a red triangle pointing up or down, a result above or below it"
            + ("; a red diamond, one flagged on its report" if any(ranges.says_neither(p[2]) for r in drawn for p in r["spark"]) else "")
            + ".")


# ---------------------------------------------------------------- the PDF

MARGIN, TOP, FOOT = 46, 746, 64
INK, MUTED, RULE, SHADE, CRIT, BAND = 0.1, 0.42, 0.75, 0.95, (0.66, 0.11, 0.18), 0.86   # BAND: a sparkline's range (#299)


class _Full(Exception):
    pass


class _Layout:
    """A PDF's pages as they're filled, top down: the visit summary's (two at most) and a lab day's (labday.py, #1258:
    as many as it takes, most None). running: the line over every page after the first."""
    def __init__(self, doc, s, running=None, most=MAX_PAGES):
        self.doc, self.s, self.page, self.y = doc, s, None, 0
        # (plain: the name is said at its first place alone, pdfdoc.watched)
        self.running, self.most = pdfdoc.plain(running or f"Visit summary · {s['profile']}"), most
        self.left_out = {}
        self.new_page()

    def new_page(self):
        if self.most is not None and len(self.doc.pages) >= self.most:
            raise _Full()
        self.page = self.doc.page()
        self.y = TOP
        if len(self.doc.pages) > 1:
            self.page.text(MARGIN, self.y, self.running, 9, True, MUTED)
            self.page.text_right(pdfdoc.WIDTH - MARGIN, self.y, f"prepared {fmt_date(self.s['prepared'])}", 9, False, MUTED)
            self.y -= 22

    def need(self, h):
        if self.y - h < FOOT + 6:
            self.new_page()

    def heading(self, text, count=None):
        self.need(40)   # a heading with at least a row under it
        pdfdoc.part(text)
        self.y -= 8
        self.page.text(MARGIN, self.y, text + (f" ({count:,})" if count is not None else ""), 12, True, INK)
        self.y -= 5
        self.page.line(MARGIN, self.y, pdfdoc.WIDTH - MARGIN, self.y, 0.6, RULE)
        self.y -= 13

    def note(self, text, size=8.5, color=MUTED):
        for line in pdfdoc.wrap(text, size, pdfdoc.WIDTH - 2 * MARGIN):
            self.need(12)
            self.page.text(MARGIN, self.y, line, size, False, color)
            self.y -= 12

    def table(self, sid, cols, rows, cells, draw=None):
        """cols [(header, width)], the last width None for the rest; cells(row) -> [text]; draw(page, row, x, y, w)
        for a column whose text is None (a sparkline)."""
        right = pdfdoc.WIDTH - MARGIN
        xs, x = [], MARGIN
        for _, w in cols:
            xs.append((x, (w if w is not None else right - x)))
            x += w or 0

        def header():
            for (h, _), (cx, _w) in zip(cols, xs):
                self.page.text(cx + 2, self.y, h, 7.5, True, MUTED)
            self.y -= 12
        self.need(12 + 15)
        header()
        for i, r in enumerate(rows):
            # each cell wrapped to its column, never cut (#535): the row is as tall as its tallest cell
            texts = cells(r)
            lines = [None if t is None else pdfdoc.wrap(t[0] if isinstance(t, tuple) else t, 9, cw - 6, isinstance(t, tuple))
                     for (_, cw), t in zip(xs, texts)]
            extra = 11 * (max((len(x) for x in lines if x), default=1) - 1)
            try:
                if self.y - 15 - extra < FOOT + 6:
                    self.new_page()
                    header()
            except _Full:
                self.left_out[sid] = len(rows) - i
                raise
            if i % 2 == 0:
                self.page.rect(MARGIN, self.y - 4 - extra, right - MARGIN, 14 + extra, SHADE)
            for (cx, cw), text, cell in zip(xs, texts, lines):
                if text is None:
                    if draw:
                        draw(self.page, r, cx + 2, self.y - 2, cw - 6)
                    continue
                bold = isinstance(text, tuple)
                for n, line in enumerate(cell):
                    self.page.text(cx + 2, self.y - 11 * n, line, 9, bold, CRIT if bold else INK)
            self.y -= 15 + extra


def spark_span(vs, lo, hi):
    """A sparkline's value scale (#299, as chartkit.js ckSparkSpan): the reference band the middle 60% of it (a one-sided
    range's edge at the middle), else the values' own, widened for every value."""
    v0, v1 = min(vs), max(vs)
    if lo is not None and hi is not None and hi > lo:
        a, b = lo - (hi - lo) / 3, hi + (hi - lo) / 3
    elif lo is not None or hi is not None:
        e = hi if hi is not None else lo
        k = max(e - v0, v1 - e, abs(e) / 10) or 1
        a, b = e - k, e + k
    else:
        k = (v1 - v0) / 10 or abs(v0) / 10 or 1
        a, b = v0 - k, v1 + k
    m = (b - a) / 20
    return min(a, v0 - m), max(b, v1 + m)


def _spark(page, row, x, y, w, h=10):
    """The trends' sparkline, as the preview's (#299): scaled to the band, each result's own range shaded as steps; with
    fewer than three results only the latest, against its range (nothing without one). The latest dot red when out."""
    pts = row["spark"]
    if not pts:
        return
    line = len(pts) > 2
    use = pts if line else pts[-1:]
    days = [datetime.date.fromisoformat(p[0]).toordinal() for p in use]
    band = ranges.steps([(t, p[3], p[4], p[5], p[7]) for t, p in zip(days, use)], -math.inf, math.inf)   # (#752: none beside a result without one)
    if not line and not band:
        return
    los, his = [r[2] for r in band if r[2] is not None], [r[3] for r in band if r[3] is not None]
    v0, v1 = spark_span([p[1] for p in use], min(los) if los else None, max(his) if his else None)
    t0, t1 = (days[0], days[-1]) if line else (days[0] - 1, days[0])
    X = lambda t: x + 2 + (t - t0) / ((t1 - t0) or 1) * (w - 4)   # the latest dot over the band's end, not past it
    Y = lambda v: y + (v - v0) / (v1 - v0) * h
    for ta, tb, lo, hi, *_ in band:   # each result's step from halfway after the result before to halfway to the next
        a, b = max(x, X(ta)), min(x + w, X(tb))
        bot, top = Y(lo) if lo is not None else y, Y(hi) if hi is not None else y + h
        if b > a and top > bot:
            page.rect(a, bot, b - a, top - bot, BAND)
    if line:
        page.polyline([(X(t), Y(p[1])) for t, p in zip(days, use)], 0.8, MUTED)
    page.dot(X(days[-1]), Y(use[-1][1]), 1.5, CRIT if use[-1][2] else INK)


# the trends' charts (#302), under their table: four a row, each plot 34 pt tall, in the data blue (app.css --c-lab), the
# band the table's light shade with its edges (a band filling most of the plot, as each does, in BAND was a grey box)
CHART_COLS, CHART_H, LAB = 4, 34, (0.165, 0.471, 0.839)


def _ticks(lo, hi, n):
    """About n round numbers from lo to hi (chartkit.js niceTicks): steps of 1, 2, 2.5 or 5 times a power of ten."""
    span = hi - lo
    mag = 10 ** math.floor(math.log10(span / n))
    step = next((m * mag for m in (1, 2, 2.5, 5) if span / (m * mag) <= n), 10 * mag)
    out, v = [], math.ceil(lo / step) * step
    while v <= hi + 1e-9:
        out.append(round(v, 10))
        v += step
    return out


def _chart(page, row, names, x, top, w, h=CHART_H, mark=None, num=stored):
    """A trend's chart (#302), as the preview's (chartkit.js ckSolo): its name over it (names, its lines); the value axis
    (round numbers, a hairline each); each result's own range shaded as steps, with its edges; the line through its
    results (row["spark"]: the last one on or before the "since" day and each after) and a dot each, a red triangle
    pointing up or down for one above or below its range and a diamond for another flag (the fonts have no ▲ ▼); its
    first and last days under it (a lab day's, to the day marked). top: its box's top; it takes _chart_h(names, h).
    h: the plot's height; mark: a day (YYYY-MM-DD) drawn as a dashed upright line, inside the plot (a lab day's,
    #1258); num: how a band's limits are printed (range_words')."""
    pts = [p for p in row["spark"] if p[1] is not None]
    for n, line in enumerate(names):
        page.text(x, top - 8 - 9 * n, line, 8, True, INK)
    T = top - 8 - 9 * (len(names) - 1) - 7
    B = T - h
    days = [datetime.date.fromisoformat(p[0]).toordinal() for p in pts]
    m = datetime.date.fromisoformat(mark).toordinal() if mark else None
    ends = [*days[:1], *days[-1:], *([m] if m is not None else [])]
    pad = max((max(ends) - min(ends)) * 0.03, 15 if min(ends) == max(ends) else 1)
    t0, t1 = min(ends) - pad, max(ends) + pad
    bounds = [v for p in pts for v in (p[1], p[3], p[4]) if v is not None]
    lo, hi = min(bounds), max(bounds)
    if lo == hi:
        lo, hi = lo - (abs(lo) * 0.1 or 1), hi + (abs(hi) * 0.1 or 1)
    lo, hi = lo - (hi - lo) * 0.08, hi + (hi - lo) * 0.08
    ticks = _ticks(lo, hi, 3 if h < 60 else 5)
    L = x + max(pdfdoc.width(fmt_num(v), 6.5) for v in ticks) + 3
    R = x + w
    X = lambda t: L + (t - t0) / (t1 - t0) * (R - L)
    Y = lambda v: B + (v - lo) / (hi - lo) * h
    for v in ticks:
        page.line(L, Y(v), R, Y(v), 0.3, RULE)
        page.text_right(L - 2, Y(v) - 2.2, fmt_num(v), 6.5, False, MUTED)
    # the band's steps (server/ranges.py steps, as ranges.js rangeSteps): each result's range from halfway after the
    # result before it to halfway to the next, none beside a result whose report gave none (#752); neighbours with the
    # same range from the same source one ("<5" and "≤ 5" two, #780)
    steps = [[X(a), X(b), rlo, rhi, rs, e] for a, b, rlo, rhi, rs, e in ranges.steps([(t, p[3], p[4], p[5], p[7]) for t, p in zip(days, pts)], t0, t1)]
    for a, b, rlo, rhi, *_ in steps:
        bot, tp = Y(rlo) if rlo is not None else B, Y(rhi) if rhi is not None else T
        page.rect(a, bot, b - a, tp - bot, SHADE)
        for e in (rlo, rhi):
            if e is not None:
                page.line(a, Y(e), b, Y(e), 0.4, MUTED)
    page.line(L, B, R, B, 0.5, MUTED)
    if m is not None:
        page.line(X(m), B, X(m), T, 0.6, INK, dash=(2, 1.5))
    page.polyline([(X(t), Y(p[1])) for t, p in zip(days, pts)], 0.9, LAB)
    for t, p in zip(days, pts):
        cx, cy, f, s = X(t), Y(p[1]), p[2] or "", 2.8
        if f[:1].lower() == "h":
            page.shape([(cx, cy + s * 1.1), (cx + s, cy - s * 0.7), (cx - s, cy - s * 0.7)], CRIT)
        elif f[:1].lower() == "l":
            page.shape([(cx, cy - s * 1.1), (cx + s, cy + s * 0.7), (cx - s, cy + s * 0.7)], CRIT)
        elif f:
            page.shape([(cx, cy + s), (cx + s, cy), (cx, cy - s), (cx - s, cy)], CRIT)
        else:
            page.dot(cx, cy, 1.4, LAB)
    # each step said with its source, as the preview's (chartkit.js ckBandLabels, #649, #717, #752): the latest at the
    # plot's right where it reaches it, else over its own stretch, each before it over its own; then the rest clear of it
    marks, taken = [(X(t), Y(p[1])) for t, p in zip(days, pts)], []
    right = min(R, X(m) - 3) if m is not None else R   # (#1258: the words end left of a lab day's dashed line, not through it)
    for n, (a, b, rlo, rhi, rs, e) in [*enumerate(steps)][::-1]:
        last = n == len(steps) - 1
        box = _band_label(page, f"{range_words(rlo, rhi, e, num)} {band_source(rs)}", rlo, rhi, marks, L, right, T, B, Y,
                          span=None if b >= R - 0.5 else (a, b), taken=taken, alone=last or rs != steps[n + 1][4], src=band_source(rs))
        taken += [box] if box else []
    # the days it runs over: a lab day's to its dashed line (#1258: one whose last result was before it said that
    # result's day under the line); a chart of one result on that day says it once
    end = max(pts[-1][0], mark) if mark else pts[-1][0]
    if pts[0][0] != end:
        page.text(L, B - 9, _short(pts[0][0]), 6.5, False, MUTED)
    page.text_right(R, B - 9, _short(end), 6.5, False, MUTED)


def band_source(rs):
    """A band step's source in words (#752; ranges.js rangeSrc): "on report" or "from settings"."""
    return "from settings" if rs == ranges.SOURCE else "on report"


def _band_label(page, words, lo, hi, marks, L, R, T, B, Y, size=6.5, span=None, taken=(), alone=True, src=None):
    """A band step's words, its numbers and source (chartkit.js ckBandLabel, ckBandLabels): at the right of a chart's
    plot, inside the band under its top edge, else over its foot, else just over or under it, whichever is first clear
    of every result (marks) and inside the plot, B to T (y up); where the words are wider than the plot, its source (src)
    alone (as the preview's). span (a, b): a step that doesn't reach the plot's right end instead (#717, #752): centred
    on its stretch inside the plot; where its numbers don't fit there, its source alone ("on report", "from settings"),
    which may run past it if alone (the latest step, or one whose source isn't the next's), else only where it fits
    there. Never over a label placed already (taken: their boxes). -> its box (x0, x1, baseline), or None"""
    src = src or words
    if span:
        a, b = span
        if pdfdoc.width(words, size) > b - a - 4:
            words = src
        w = pdfdoc.width(words, size)
        if w > (R - L - 4 if alone else b - a - 4):
            return None
        x1 = max(L + 2, min(R - 2 - w, (a + b - w) / 2)) + w
    else:
        x1 = R - 2
        if x1 - pdfdoc.width(words, size) < L:
            words = src
    x0, cap = x1 - pdfdoc.width(words, size), size * 0.72
    top, foot = min(T, Y(hi)) if hi is not None else T, max(B, Y(lo)) if lo is not None else B
    at = [yb for yb in ([top - cap - 1.5, foot + 1.5] if top - foot >= cap + 4 else []) + [top + 1.5, foot - cap - 1.5]
          if B + 0.5 <= yb and yb + cap <= T and not any(p0 - 3 < x1 and x0 < p1 + 3 and abs(pb - yb) < cap + 3 for p0, p1, pb in taken)]
    clear = [yb for yb in at if not any(x0 - 3 < mx < x1 + 3 and yb - 3 < my < yb + cap + 3 for mx, my in marks)]
    if at:
        page.text_right(x1, (clear or at)[0], words, size, False, MUTED)
        return x0, x1, (clear or at)[0]
    return None


def _chart_h(names, h=CHART_H):
    return 8 + 9 * (len(names) - 1) + 7 + h + 16


def _charts(lay, rows, note, cols=CHART_COLS, h=CHART_H, mark=None, least=2, num=stored):
    """The trends' charts (#302), cols a row, each row kept whole on a page: those of least results or more (two; a
    lab day's one, #1258); note under them (notes()'s "charts"). h, mark, num: _chart's."""
    rows = [r for r in rows if sum(1 for p in r["spark"] if p[1] is not None) >= least]
    gap = 12
    lay.y -= 4
    cw = (pdfdoc.WIDTH - 2 * MARGIN - gap * (cols - 1)) / cols
    for i in range(0, len(rows), cols):
        part = rows[i:i + cols]
        names = [pdfdoc.wrap(r["label"] + units.unit_after(r["label"], units.said(r["unit"])), 8, cw, True)[:2] for r in part]   # (#1695: once)
        tall = max(_chart_h(n, h) for n in names)
        lay.need(tall)
        for j, (r, n) in enumerate(zip(part, names)):
            _chart(lay.page, r, n, MARGIN + j * (cw + gap), lay.y + 6, cw, h, mark, num)
        lay.y -= tall
    if rows and note:   # what the band is (#649, #752): a range from settings said as such, the band isn't the report's there
        lay.note(note, 7.5)


# the trends table's columns: Now is wide enough for a value with its flag in words and a date from an earlier year,
# "123.4 High  Sep 30, 2024", so a black-and-white print still shows which results were out of range (#213). The
# PDF's standard fonts have no ▲ ▼ (Windows-1252 lacks them), so the flag is said in words.
TREND_COLS = [("TEST", 114), ("THEN", 88), ("NOW", 112), ("CHANGE", 38), ("SINCE", 28), ("", 52), ("NOW'S RANGE", None)]


def now_cell(now, none="no new result"):
    """The trends table's Now cell, and its Then cell (#649): the value, its flag in words when out of range (bold and
    red: a tuple), the date, and the range it's judged against where that isn't the row's (#717, #752: at_cell's own,
    on a line of its own, "4 Low  Aug 15" over "(settings range 5–20)", so the date isn't broken)."""
    if not now:
        return none
    own = f"\n({' '.join(w for w in now['own'] if w)})" if now.get("own") else ""
    own += reported_line(now)
    if now.get("flag"):
        return (f"{now['value']} {now['flag']}  {_short(now['date'])}{own}",)
    return f"{now['value']}  {_short(now['date'])}{own}"


def reported_line(x):
    """(#1540) A cell's line saying what was reported where a result is shown in another unit ("(reported 131 g/L)"), as
    the lab-day PDF says it; "" otherwise."""
    return f"\n(reported {x['reported']})" if x.get("reported") else ""


def _when(d):
    return fmt_date(d) if d else ""


def render(s):
    """The summary object as a PDF: (bytes, {"pages", "fits", "left_out": {section: rows not shown}, "charts"}). The
    trends' charts (#302) only where everything fits with them: else it's made again without them (charts false), so
    they never push the medications or the questions off the pages; the preview follows. With them, what the PDF's fonts
    can't show as it is (pdfdoc.said)."""
    with dated(s):
        for charts in (True, False):
            with pdfdoc.watched() as w:
                pdf, fit = _render(s, charts)
            if fit["fits"]:
                break
        return pdf, {**fit, **pdfdoc.said(w)}


def _render(s, charts):
    from . import visitprep   # (here: visitprep imports this module)
    doc = pdfdoc.Document(title=f"Visit summary for {s['profile']}")
    lay = _Layout(doc, s)
    p, W = lay.page, pdfdoc.WIDTH
    p.text(MARGIN, lay.y, "Visit summary", 20, True, INK)
    p.text_right(W - MARGIN, lay.y + 4, f"Prepared {fmt_date(s['prepared'])}", 9, False, MUTED)
    p.text_right(W - MARGIN, lay.y - 8, "from the records in Sanguity", 9, False, MUTED)
    lay.y -= 20
    unread = s.get("unread")
    if unread:
        lay.note(unread["top"], 10, INK)
        lay.y -= 6

    def none(words):   # what a section with nothing in it says
        return unread["none"] if unread else words
    pdfdoc.part("Name")
    p.text(MARGIN, lay.y, s["profile"], 13, True, INK)
    lay.y -= 15
    pdfdoc.part("Appointment")
    a = s.get("for")
    who = " · ".join(x for x in ((a or {}).get("who"), (a or {}).get("where")) if x)
    since = s["since"]
    # each wrapped as a cell is, never cut (#540: "For: Pediatric hematology … on Nov 25, 2026 · Dr. Alexandra Rivera…"
    # lost the clinician and the place)
    for line in [*pdfdoc.wrap(f"For: {a['title']} on {fmt_date(a['date'])}" + (f" · {who}" if who else "") if a
                              else "For: no particular appointment", 10, W - 2 * MARGIN),
                 *pdfdoc.wrap(f"Since: {fmt_date(since['date'])}" + (f" ({since['label']})" if since.get("label") else ""),
                              10, W - 2 * MARGIN)]:
        p.text(MARGIN, lay.y, line, 10, False, INK)
        lay.y -= 13
    lay.y += 5
    lead = no_results(s)
    if lead:   # (#1567) said first; the results sections with nothing in them are left out
        lay.y -= 10
        p.text(MARGIN, lay.y, lead, 11, True, INK)
        lay.y -= 4
        if s.get("lead_ahead"):
            lay.y -= 10
            lay.note(s["lead_ahead"], 9, INK)

    labels, said = dict(sections()), s.get("notes") or notes(s)
    for sid in s["sections"]:
        if lead and sid in ("out_of_range", "trends") and not s[sid]:
            continue
        try:
            if sid == "allergies":   # (#1373) as recorded; with none listed, the record of none known or that there's none
                a = s["allergies"]
                lay.heading("Allergies", len(a["rows"]))
                if not a["rows"]:
                    lay.note(a["empty"], 9, INK)
                    if said.get("allergies"):
                        lay.note(said["allergies"], 7.5)
                    continue
                lay.table(sid, [("SUBSTANCE", 140), ("REACTIONS", 150), ("SEVERITY", 110), ("SOURCE", None)], a["rows"],
                          lambda r: [r["name"], ", ".join(r["reactions"]), r["level"], r["src"]])
            elif sid == "conditions":   # (#1373) current first, then those not active under their own heading
                c = s["conditions"]
                n = len(c["current"]) + len(c["other"]) + c["more"]
                lay.heading("Conditions", n)
                if not n:
                    lay.note(none("No conditions in the records."), 9, INK)   # as the allergies' none line
                    continue
                # SOURCE left 170 pt wide, so two sources ("Maple Street Clinic, Riverside Oncology") fit on a line
                cols = [("CONDITION", 190), ("STATUS", 90), ("SINCE", 70), ("SOURCE", None)]
                cells = lambda r: [r["name"], r["status"] or "not given", _when(r["since"]), r["source"]]   # noqa: E731
                # out of room: every row not drawn is counted, current, not active and "more" alike, and none drawn
                # (only the "and N more" line or the note cut: the "more" alone, or none)
                part = "current"
                try:
                    if c["current"]:
                        lay.table(sid, cols, c["current"], cells)   # (sets left_out to its rows not drawn, when cut)
                    part = "other"
                    if c["other"]:
                        lay.need(40)   # the sub-heading with a row under it
                        lay.page.text(MARGIN, lay.y, "Not active, as recorded", 10, True, INK)
                        lay.y -= 14
                        lay.table(sid, cols, c["other"], cells)
                    part = "more"
                    if c["more"]:
                        lay.note(f"and {c['more']} more in the records", 8.5)
                    part = "note"
                    lay.note(said["conditions"], 7.5)
                except _Full:
                    lay.left_out[sid] = {"current": lay.left_out.get(sid, len(c["current"])) + len(c["other"]) + c["more"],
                                         "other": lay.left_out.get(sid, len(c["other"])) + c["more"],
                                         "more": c["more"], "note": 0}[part]
                    raise
            elif sid == "out_of_range":
                rows = s["out_of_range"]
                flagged = ranges.flagged_words(flags_said(rows), "short")   # "Out of range or flagged" with a ◆ (#819)
                lay.heading(f"{flagged[0].upper()}{flagged[1:]} since {fmt_date(since['date'])}", len(rows))
                if not rows:
                    lay.note(none_out(s))
                    continue
                lay.table(sid, [("TEST", 140), ("RESULT", 72), ("FLAG", 42), ("RANGE", 96), ("DATE", 66), ("SOURCE", None)],
                          rows, lambda r: [r["label"] + (f"  ({r['out']} of {r['of']})" if r["of"] > 1 else ""),
                                           f"{r['value']} {units.said(r['unit'])}".strip() + reported_line(r), (r["flag"],), range_said(r),
                                           _when(r["date"]), r["source"]])
                lay.note(said["out_of_range"], 7.5)   # what each is judged against (#717, #752), as the preview says it
                if any(map(from_settings, rows)):
                    lay.note(SETTINGS_NOTE, 7.5)
            elif sid == "trends":
                rows = s["trends"]
                lay.heading(f"Trends since {fmt_date(since['date'])}", len(rows))
                if not rows:
                    lay.note(none("None of the key labs has results. Pick labs on the summary page, or set the key labs on the profile's page, under Dashboard."))
                    if said.get("trends"):
                        lay.note(said["trends"], 7.5)
                    continue
                lay.table(sid, TREND_COLS,
                          rows, lambda r: [r["label"] + units.unit_after(r["label"], units.said(r["unit"])),   # (#1695: once)
                                           now_cell(r["then"], "none before"),
                                           now_cell(r["now"]), r["change"] or "", str(r["since"]), None,
                                           (r["now"] or {}).get("range") or ""],
                          _spark)
                # what each flag is judged against (#717: "marked so", and none was; #752), and why a change isn't given (#718)
                lay.note(said["trends"], 7.5)
                if any(map(uses_settings, rows)):   # its Now's range, or its sparkline's and chart's band (#649)
                    lay.note(SETTINGS_NOTE, 7.5)
                if charts:
                    _charts(lay, rows, said.get("charts"))
            elif sid == "medications":
                rows = s["medications"]
                lay.heading("Current medications", sum(not r.get("more") for r in rows))   # (each once, in however many strengths)
                if not rows:
                    lay.note(none("No current medications in the records."))
                    continue
                lay.table(sid, [("MEDICATION", 180), ("INSTRUCTIONS", 150), ("SINCE", 66), ("SOURCE", None)], rows,
                          lambda r: [r["name"] + (f" (listed {fmt_date(r['listed'])})" if r.get("listed") else ""), r["instructions"], _when(r["since"]), r["source"]])
                if s.get("medications_note"):
                    lay.note(s["medications_note"])
            elif sid == "family":
                rows = s["family"]
                lay.heading("Family history", len(rows))
                if not rows:
                    lay.note(none("No family history in the records."))
                    continue
                lay.table(sid, [("RELATIVE", 120), ("CONDITIONS", 230), ("LIVING OR DECEASED", 96), ("SOURCE", None)], rows,
                          lambda r: [r["relative"], r["conditions"] or none("none recorded"), r["status"], r["source"]])
            elif sid == "appointments":
                rows = s["appointments"]
                lay.heading("Upcoming appointments", len(rows))
                if not rows:
                    lay.note(none("No upcoming appointments in the records."))
                    continue
                # this visit's date in ink, as the others: red (a cell's tuple) is for out of range only (#299)
                lay.table(sid, [("DATE", 72), ("APPOINTMENT", 170), ("WITH", 130), ("WHERE", None)], rows,
                          lambda r: [_when(r["date"]),
                                     r["title"] + ("  (this visit)" if r["this"] else ""), r["who"], r["where"]])
            elif sid == "prep":   # (#1668) the visit prep: questions with a box to tick and a line for what's said, notes, what to mention
                p = s.get("prep") or {}
                qs, ns, ms = p.get("questions") or [], p.get("notes") or [], p.get("mention") or []
                lay.heading("Questions and notes", len(qs) + len(ns) + len(ms))
                if not (qs or ns or ms):
                    lay.note(none("No questions or notes written down."))
                rows = [("q", i, x) for i, x in enumerate(qs)] + [("n", i, x) for i, x in enumerate(ns)] + [("m", i, x) for i, x in enumerate(ms)]
                for k, (kind, i, r) in enumerate(rows):
                    text = r["text"] if kind != "m" else visitprep.ref_line(r, fmt_date) + (f": {r['text']}" if r.get("text") else "")
                    lines = pdfdoc.wrap(text, 10, W - 2 * MARGIN - 28)
                    more = pdfdoc.wrap("Answer: " + r["answer"], 9, W - 2 * MARGIN - 28) if r.get("answer") else []
                    head = kind != "q" and i == 0   # a sub-heading, kept with its first row
                    try:
                        lay.need(13 * len(lines) + 11 * len(more) + (12 if kind == "q" else 3) + (16 if head else 0))
                    except _Full:
                        lay.left_out[sid] = len(rows) - k
                        raise
                    if head:
                        lay.y -= 2
                        lay.page.text(MARGIN, lay.y, "Notes" if kind == "n" else "To mention", 10, True, INK)
                        lay.y -= 14
                    if kind == "q":
                        lay.page.box(MARGIN + 2, lay.y - 1, 8, 8, 0.6, INK)   # an empty box to tick at the visit
                        lay.page.text(MARGIN + 14, lay.y, f"{i + 1}.", 10, True, INK)
                    else:
                        lay.page.text(MARGIN + 14, lay.y, "•", 10, False, INK)
                    for line in lines:
                        lay.page.text(MARGIN + 28, lay.y, line, 10, False, INK)
                        lay.y -= 13
                    for line in more:
                        lay.page.text(MARGIN + 28, lay.y, line, 9, False, MUTED)
                        lay.y -= 11
                    if kind == "q":   # a ruled line for what's said
                        lay.y -= 4
                        lay.page.line(MARGIN + 28, lay.y, W - MARGIN, lay.y, 0.4, RULE)
                        lay.y -= 8
                    else:
                        lay.y -= 3
            elif sid in measures.IDS:   # (#225) a block: its lead lines, a table, and a note under it, in words
                b = s["measures"][sid]
                lay.need(26 + 12 * len(b["lead"]) + 27)   # the heading, its lead lines and a row under them, together
                lay.heading(labels.get(sid, sid) + ("" if b["history"] else f" since {fmt_date(since['date'])}"), b["total"])
                for line in b["lead"]:
                    lay.note(line, 9, INK)
                if not b["rows"]:
                    lay.note(b["empty"])
                    continue
                kinds = [k for _, k, _ in b["cols"]]
                lay.table(sid, [(h.upper(), w) for h, _, w in b["cols"]], b["rows"],
                          lambda r, kinds=kinds: [_cell(k, v) for k, v in zip(kinds, r)])
                if b["total"] > len(b["rows"]):
                    lay.note(f"The latest {len(b['rows'])} of {b['total']:,}; Sanguity has them all.", 7.5)   # as the lead (#531)
                if b["note"]:
                    lay.note(b["note"], 7.5)
            else:
                ex = next(x for x in s["extra"] if x["id"] == sid)
                lay.heading(labels.get(sid, sid), len(ex["rows"]))
                if unread and not ex["rows"]:
                    lay.note(unread["none"], 9, INK)
                for i, r in enumerate(ex["rows"]):
                    text = " · ".join(x for x in (_when(r.get("when")), r.get("title"), r.get("text")) if x)
                    lines = pdfdoc.wrap(text, 9.5, W - 2 * MARGIN - 14)   # whole, as a cell is (#540: cut to one line)
                    try:
                        lay.need(13 * len(lines))
                    except _Full:
                        lay.left_out[sid] = len(ex["rows"]) - i
                        raise
                    lay.page.text(MARGIN + 2, lay.y, "•", 9.5, False, INK)
                    for line in lines:
                        lay.page.text(MARGIN + 12, lay.y, line, 9.5, False, INK)
                        lay.y -= 13
        except _Full:   # out of room on the last page: this section's remaining rows and every later section
            for x in s["sections"][s["sections"].index(sid):]:
                lay.left_out.setdefault(x, _count(s, x))
            break
    else:
        # room left on the last page: lines for notes taken at the visit
        if lay.y - FOOT > 70:
            lay.heading("Notes from the visit")
            while lay.y - 20 > FOOT + 6:
                lay.y -= 6
                lay.page.line(MARGIN, lay.y, W - MARGIN, lay.y, 0.4, RULE)
                lay.y -= 16

    footer(doc)
    return doc.output(), {"pages": len(doc.pages), "fits": not lay.left_out, "left_out": lay.left_out, "charts": charts}


def footer(doc):
    """Every page's foot: the notice (what the flags are judged against, and that it isn't medical advice) and "Page 1
    of 2"; the visit summary's and a lab day's (labday.py, #1258)."""
    n, W = len(doc.pages), pdfdoc.WIDTH
    for i, pg in enumerate(doc.pages, start=1):
        pg.line(MARGIN, FOOT - 6, W - MARGIN, FOOT - 6, 0.5, RULE)
        y = FOOT - 17
        for line in pdfdoc.wrap(NOTICE, 7.5, W - 2 * MARGIN - 60):
            pg.text(MARGIN, y, line, 7.5, False, MUTED)
            y -= 9.5
        pg.text_right(W - MARGIN, FOOT - 17, f"Page {i} of {n}", 7.5, False, MUTED)


def _count(s, sid):
    if sid == "allergies":   # (#1373)
        return len((s.get("allergies") or {}).get("rows") or [])
    if sid == "conditions":
        c = s.get("conditions") or {}
        return len(c.get("current") or []) + len(c.get("other") or []) + (c.get("more") or 0)
    if sid == "prep":   # (#1668) its questions, notes and what to mention
        p = s.get("prep") or {}
        return sum(len(p.get(k) or []) for k in ("questions", "notes", "mention"))
    if sid in ("out_of_range", "trends", "medications", "family", "appointments"):
        return len(s.get(sid) or [])
    if sid in measures.IDS:
        return len(((s.get("measures") or {}).get(sid) or {}).get("rows") or [])
    return len(next((x["rows"] for x in s.get("extra") or [] if x["id"] == sid), []))


def _short(d):
    """A result's date in a table cell: "Sep 3" this year, "Sep 3, 2024" before."""
    if not d:
        return ""
    x = datetime.date.fromisoformat(d)
    f, year = _DATES.get()
    if f == "ymd" or x.year != (year or today().year):
        return fmt_date(d)
    return f"{x.day} {x.strftime('%b')}" if f == "dmy" else f"{x.strftime('%b')} {x.day}"


def _cell(kind, v):
    """A measures block's cell (#225): a day or a local time written as the other dates are, else its text. A time is on
    the preview's clock (#549: it read "Nov 12 08:30" to the preview's "8:30 AM"), after a comma but in ymd (fmtDT)."""
    if kind == "day" and v:
        return _short(v[:10])
    if kind == "time" and v:
        h = int(v[11:13])
        return f"{_short(v[:10])}{' ' if _DATES.get()[0] == 'ymd' else ', '}{h % 12 or 12}:{v[14:16]} {'AM' if h < 12 else 'PM'}"
    return str(v if v is not None else "")


def slug(profile_name):
    """A profile's name in a file's name: "Robin (fictional)" "Robin-fictional"."""
    return re.sub(r"[^A-Za-z0-9]+", "-", profile_name).strip("-")[:40] or "profile"


def filename(profile_name, day):
    return f"visit-summary-{slug(profile_name)}-{day}.pdf"
