"""The phone app's Overview, in phone mode only: the latest draw in one sentence, the labs outside their range, today's doses,
what a file brought, the next appointment and the backup, in one answer, so the screen holds no rule.

What another screen says too is that screen's: a lab's value, flag and range are phone_labs' (series.ready's), today's doses
are phone_meds' rows with the ids a tap sends. What only the web page's Overview has is here, each named after its
script: the latest draw (overview.js ovLastDraw), its sentence (lab-ledger.js drawFinding, ovHeadline), which labs are
listed as outside their range (ovKeyLabs, ovLeftOut), the next appointment (ovHeadline, inDays), and an import's records
counted (news.js newsCountsLine). tests/test_phone_overview.py runs the page's own code beside it.

Said otherwise than the page says it, so that it never says less than Labs does beside it: results with no reference range
are named as such, as nothing says whether they're in or out; which of a lab's results of one day is its latest is Labs' to
say (phone_labs._leads), not the time's alone; and a draw's results are those of its day, else within two days of it, not
every later one, nor one of a draw hidden or put on another day by hand in place of its own. One dated after today, in the
person's zone, is never the latest, from midnight on.

A day corrected by hand (_corrected) has a rule of its own, as what stands there can't always be told then: any flagged result
that may be of it counts, whatever came later that day and whatever leads on Labs, but for one hidden with its whole draw. One
too many is a look too many; one too few is a flagged result nobody sees. Each lab the sentence counts is named in the list, with
the day of the result it's counted by. Results put on that day from more than two days off that aren't flagged aren't in the
sentence's "of 3 results"; a flagged one is, as its lab is counted.
Nothing here says what a result means.

Kinds of record this version has no screen for (NO_SCREEN) aren't here, but where there's nothing else: what the records
hold is said then, counted.
"""
import collections
import datetime
import math
import re

from . import crossmatch, edits, phone_backup, phone_labs, phone_meds, records, series, settings, units, whats_new
from .watch_store import import_counts

DAY_MS = series.DAY_MS
NEAR = 2               # days either side of the latest draw a result is taken as its in, where the lab has none of its day
LISTED = 14            # labs outside their range in one answer (ovKeyLabs)
ROOM = 120_000         # bytes of today's doses: an answer is 200 KB at most
NAMED = 3              # imports named (news.js NEWS_NAMED)
NAME = phone_labs.SHORT
NO_SCREEN = frozenset(("claim", "exercise", "ecg", "rhythm", "journal", "mood", "cycle"))
# news.js NEWS_KIND (test_phone_overview holds them to it)
KINDS = {"visit": ("visit", "visits"), "imaging": ("imaging study", "imaging studies"), "procedure": ("procedure", "procedures"),
         "study": ("report", "reports"), "message": ("message", "messages"), "appt_msg": ("appointment message", "appointment messages"),
         "auto_msg": ("automated message", "automated messages"), "letter": ("letter", "letters"), "document": ("document", "documents"),
         "stay": ("hospital stay", "hospital stays"), "med": ("medication", "medications"), "rx": ("pharmacy fill", "pharmacy fills"),
         "claim": ("claim", "claims"), "immunization": ("immunization", "immunizations")}
EMPTY, EMPTY_UNDER = "There are no records here yet", "Lab results, visits, medications and the rest appear here once they're brought in."
NONE_IN_NUMBERS = "No result given in numbers is outside its reference range at its latest result"
NO_BACKUP = "Backup: none yet"


def _n(k, one, many):
    return f"{k:,} {one if k == 1 else many}"


def _text(v):
    return " ".join(v.split()) if isinstance(v, str) else ""


def _and(xs):
    """overview.js listOf: each once."""
    xs = list(dict.fromkeys(filter(None, xs)))
    return "".join(xs) if len(xs) < 2 else f"{', '.join(xs[:-1])} and {xs[-1]}"


def _no_year(said):
    return re.sub(r", \d{4}$", "", said)


def _list(v):
    return v if isinstance(v, list) else []


def _on(b, clock, t):
    """fmtD of an instant in ms: its day on the person's clock."""
    return b.dates.on(clock.day(t))


# ---------------------------------------------------------------- the latest draw

def _day_end(clock, today):
    """ovTodayEnd: the moment today ends, from its noon."""
    return clock.from_wall((today.toordinal() - series._EPOCH) * DAY_MS + DAY_MS // 2) + DAY_MS // 2


def _last_draw(b, clock, end):
    """ovLastDraw: when the latest lab draw up to today was, or None."""
    times = (clock.instant(e.get("t")) for e in b.data.get("events") or [] if isinstance(e, dict) and e.get("k") == "lab")
    return max((t for t in times if t is not None and t < end), default=None)


def _ranged(p):
    """lab-ledger.js labHasRange: a flag of its report's counts as one."""
    return p.low is not None or p.high is not None or bool(p.flag)


def _unranged_said(n):
    return f"; {n:,} {'has' if n == 1 else 'have'} no reference range" if n else ""


def _expected_first(xs):
    """ranges.js expectedFirst, of (a lab's name, whether its report expects other words): the names, those first."""
    return [name for name, other in sorted(xs, key=lambda x: not x[1])]


def _reds(r):
    """How a lab's row counts: 2 outside its range, 1 flagged by its report alone, 0 neither (or no row)."""
    return 0 if r is None or not phone_labs._flagged(r) else 2 if any(p.flag in ("low", "high") for p in r.last) else 1


def _touched(db, pid, b):
    """What the corrections by hand say of lab draws, reports and results hidden, put on another day or joined, as the records list
    them: ({a lab event's id: it as it was imported, its details and its import with it}, {the id of one hidden: whether its whole
    draw is}, [each time they name: as it was and as it's put])."""
    was, hidden, times = {}, {}, []

    def stored(i):
        """a lab event as imported; those it lists"""
        r = db.execute("SELECT import_id, body, detail FROM events WHERE id=? AND profile_id=?", (i, pid)).fetchone()
        body, detail = (d if r and isinstance(d := edits._dec(r[k]), dict) else {} for k in ("body", "detail"))
        if body.get("k") not in edits.LAB_KINDS:
            return []
        was[i] = {**body, "id": i, "imp": r["import_id"], "detail": detail}
        return _list(detail.get("ids"))
    for e in _list(b.data.get("edits")):
        value, before, other = (x if isinstance(x, dict) else {} for x in (e.get("value"), e.get("was"), e.get("other")))
        if not e["found"] or e["action"] not in ("result_day", "hide", "date", "merge") or before.get("k", "lab") not in edits.LAB_KINDS:
            continue
        times += [before.get("t"), value.get("t"), value.get("day"), other.get("t")]
        for i in e["ids"]:
            ids = [i, *stored(i)]
            for listed in ids[1:]:
                stored(listed)
            if e["action"] == "hide":
                hidden.update({x: was.get(i, {}).get("k") == "lab" or hidden.get(x, False) for x in ids})
    marks = [m for s in _list(b.data.get("labs")) if isinstance(s, dict) and isinstance(m := s.get(edits.EDITED_DAY), dict)]
    times += [x.get("t") for m in marks for x in m.values() if isinstance(x, dict)]
    times += [e.get("t") for e in was.values()]
    if alone := {i for i, whole in hidden.items() if not whole and i in was}:
        # (reports hidden one by one: a draw went with them where they're all it listed)
        for imp in {was[i]["imp"] for i in alone}:
            for i, in db.execute("SELECT id FROM events WHERE import_id=? AND profile_id=?", (imp, pid)).fetchall():
                if i not in b.events and i not in was:
                    ids = stored(i)
                    if ids and all(x in hidden for x in ids):
                        hidden.update(dict.fromkeys([i, *ids], True))
    return was, hidden, times


# On a day corrected by hand, of a result p of a lab s: may_stand(s, p), whether it may be of the draw's day; gone(s, p), whether
# its report is known to be hidden. A result's report is told by its import and day, its time, and its name and value, as far as
# those tell it (reports): crossmatch.unlisted's marks alone can't tell it from another lab's of its number and unit.
Corrected = collections.namedtuple("Corrected", "may_stand gone")
# a row of a report: at, the instant it came with; there: whether it stands on the draw's day; gone: whether it's hidden, and whole:
# with its whole draw
Report = collections.namedtuple("Report", "at there gone whole event place row")


def _corrected(touched, b, clock, draw):
    """None where no correction by hand (touched: _touched's) names the draw's day, one of the two either side or a later one up to
    today, as a later draw hidden or put elsewhere is why this one is the latest; else a Corrected.
    A result may be of that day where it's dated that day, but for one hidden with its whole draw. That can't be told, so it may,
    where a draw of its import and day that stands holds a result of its number, or words, and unit.
    And it may where its report, or the draw that lists that, was put there: where several may be its, any of them there will do."""
    day, labs = clock.day(draw), b.data.get("labs") or []
    on = lambda t: None if (t := clock.instant(t)) is None else clock.day(t)   # noqa: E731
    nth = lambda d: datetime.date.fromisoformat(d).toordinal()   # noqa: E731
    was, hidden, times = touched
    if not any(d and nth(day) - NEAR <= nth(d) and (nth(d) <= nth(day) + NEAR or d <= b.iso) for d in map(on, times)):
        return None
    drawn = [e for e in b.events.values() if e.get("k") in edits.LAB_KINDS]
    detail = lambda e: d if isinstance(d := (b.data.get("details") or {}).get(str(e["id"])), dict) else {}   # noqa: E731
    there = {e["id"] for e in drawn if on(e.get("t")) == day}
    there |= {i for e in drawn if e["k"] == "lab" and e["id"] in there for i in _list(detail(e).get("ids"))}
    came = collections.defaultdict(list)   # {(import, the day it came with): [Report]}

    def add(e, detail, there, gone=False, whole=False):
        rows = _list(detail.get("rows"))
        for n, (row, (imp, t)) in enumerate(zip(rows, edits.rows_from(e, detail)) if rows else [(None, (e.get("imp"), e.get("t")))]):
            if (at := clock.instant(t)) is not None:
                came[imp, clock.day(at)].append(Report(at, there, gone, whole, e["id"], n, row))
    for e in drawn:
        add({**e, "t": was.get(e["id"], e).get("t")}, detail(e), e["id"] in there)
    for i, e in was.items():
        if i not in b.events:   # (hidden, or joined to another: to which can't be told where it was put elsewhere first)
            add(e, e["detail"], i not in hidden, i in hidden, hidden.get(i, False))

    def rows_of(lab, x, among):
        """which of these reports show a result, by its name and value; else by its value and unit alone"""
        rows = {(lab.get("imp"), crossmatch._day(x[0])): [(r.event, r.place, r.row) for r in among if isinstance(r.row, list) and len(r.row) > 1]}
        return crossmatch._rows_of(rows, lab, x)

    def reports(s, p):
        """for each copy of a result, as the records hold it: (the reports that may be its, whether one that isn't hidden, of its
        import and day, has its number or words and its name or unit)"""
        of = [(labs[i], x) for i in s.labs for x in _list(labs[i].get("txt")) if isinstance(x, list) and len(x) > 1 and clock.instant(x[0]) == p.t
              and str(x[1]).strip() == p.said] if isinstance(p, series.Text) else [(labs[i], labs[i]["pts"][n]) for i, n in p.copies]
        for lab, x in of:
            of_day = came.get((lab.get("imp"), p.day)) or []
            may = [r for r in of_day if r.at == p.t] or of_day
            named = set(rows_of(lab, x, may)[0])
            yield [r for r in may if (r.event, r.place) in named] or may, any(rows_of(lab, x, [r for r in of_day if not r.gone]))

    def gone(s, p):
        of = [rs for rs, _ in reports(s, p)]
        return bool(of) and all(rs and all(r.gone for r in rs) for rs in of)

    def may_stand(s, p):
        of = list(reports(s, p))
        if p.day == day:
            return not of or any(twin or not rs or not all(r.whole for r in rs) for rs, twin in of)
        return any(r.there for rs, _ in of for r in rs)
    return Corrected(may_stand, gone)


def _from(b, clock, s, draw, end, fixed=None):
    """A lab's row (phone_labs.Row) over its results from the draw alone, so what leads is Labs' to say, or None: those of the
    draw's own day, else of a draw put on that day by hand, else those within two days of it; up to today, and none of a draw
    hidden or put elsewhere. fixed (_corrected): on a day corrected by hand any flagged one of those, or that may be of that
    day, stands for the lab, High or Low before one its report flags and says neither way."""
    day = clock.day(draw)
    near = [[p for p in ps if abs(p.t - draw) <= NEAR * DAY_MS and p.t < end] for ps in (s.points, s.texts)]
    stands = lambda p: not p.hidden and p.moved in (None, day) and not (fixed and fixed.gone(s, p))   # noqa: E731

    def row(*which):
        """over the results that are the first of which any is"""
        for f in which:
            points, texts = ([p for p in ps if f(p)] for ps in near)
            if points or texts:
                return phone_labs._rows([s._replace(points=tuple(points), texts=tuple(texts))], clock, b.today)[0]
    own = row(lambda p: stands(p) and p.day == day and not p.moved, lambda p: stands(p) and p.moved, stands)
    if not fixed:
        return own
    taken = {id(p) for p in (*own.s.points, *own.s.texts)} if own else ()
    flagged = [p for p in (*s.points, *s.texts) if p.flag and (id(p) in taken or fixed.may_stand(s, p))]
    red = max(flagged, key=lambda p: (phone_labs._red(p), p.t), default=None)
    if red is None or phone_labs._red(red) <= _reds(own):
        return own
    own = own or phone_labs.Row(s, [], None)
    return own._replace(ahead=False, **({"words": red} if isinstance(red, series.Text) else {"last": [red]}))


def _counted_by(r):
    """The flagged result a lab's row counts by, or None."""
    return next((p for p in (*r.last, r.words) if p and _reds(r) and phone_labs._red(p) == _reds(r)), None)


def _finding(b, clock, rows, draw, corrected):
    """drawFinding: how many of the latest draw's results are outside their range, or that none is; rows: _from's. A lab has
    one result, counted once, by what leads as on Labs. None with no result in numbers, but on a day corrected by hand how
    many are flagged in words, as Labs' sentence may go by a later result that was hidden."""
    drawn = [r for r in rows if r.last]
    unsure = _expected_first([(r.s.name, r.unsure.other) for r in rows if r.unsure])
    out, odd = (sum(_reds(r) == k for r in rows) for k in (2, 1))
    if not drawn and not (corrected and odd):
        return None
    n, bare, day = len(drawn), sum(not any(map(_ranged, r.last)) for r in drawn), _no_year(_on(b, clock, draw))
    if not drawn:
        said, odd = f"{_n(odd, 'result', 'results')} from the {day} draw {'is flagged on its' if odd == 1 else 'are flagged on their'} report", 0
    elif bare == n:
        said = f"{_n(n, 'result', 'results')} from the {day} draw, none with a reference range"
    elif out:
        said = f"{out:,} of {n:,} results from the {day} draw {'is' if out == 1 else 'are'} outside {'its' if out == 1 else 'their'} reference range"
    else:
        said = f"{'No result given in numbers' if unsure else 'Nothing'} from the {day} draw is outside its reference range"
    said += f"; {odd:,} {'is' if odd == 1 else 'are'} flagged on {'its' if odd == 1 else 'their'} report" if odd else ""
    said += (_unranged_said(bare) if bare < n else "") + (f"; {phone_labs._not_judged(unsure)}" if unsure else "")
    return re.sub(r"([^\W\d_]{3,}\.?) (\d{1,2})( draw)", "\\1\u00a0\\2\\3", said, count=1)   # (ovHeadline: a draw's month and day on one line)


def _headline(b, clock, ss, draw, end, fixed):
    """(the headline, the line under it, [(a lab it counts, by which result)]): the latest draw's finding; where it has no
    result in numbers, Labs' own sentence over every lab, and whether any of that is the draw's."""
    of = [] if draw is None else [(s, r) for s in ss if (r := _from(b, clock, s, draw, end, fixed))]
    rows, under = [r for _, r in of], draw is not None and f"Latest draw {_on(b, clock, draw)}" or None
    if said := _finding(b, clock, rows, draw, bool(fixed)):
        return said, under, [(s, p) for s, r in of if (p := _counted_by(r))]
    worded = {id(x) for r in rows for x in r.s.texts}
    # (what Labs' sentence speaks of: the words that lead, those beside a flagged number, those nobody judged)
    if under and not any(x and id(x) in worded for r in phone_labs._rows(ss, clock, b.today) for x in (phone_labs._worded(r), r.unsure)):
        under += ", with results in words alone" if worded else ", with no results here"
    said = phone_labs.labs_said(ss, clock, b.today) or phone_labs.NO_LABS
    return (said if ". " in said else said.removesuffix(".")), under, []   # (a title, but for one of several sentences)


# ---------------------------------------------------------------- the labs outside their range

def _key_labs(ss, cfg):
    """util-app.js keyLabTiles: the labs chosen for the Overview that have results; while the choice is still the default and
    few of it has, the most measured fill it."""
    chosen = (cfg.get("overview") or {}).get("keyLabs") or []
    has = {s.recorded for s in ss if s.points}
    out, default = [n for n in chosen if n in has], settings.get_def("overview.keyLabs").default
    if chosen == default and len(out) < min(6, math.ceil(len(chosen) / 2)):
        for s in sorted((s for s in ss if s.points), key=lambda s: (-len(s.points), phone_labs._order(s.recorded))):
            if len(out) >= len(chosen):
                break
            if s.recorded not in out:
                out.append(s.recorded)
    return out, set(out) | set(chosen)


def _outside(b, clock, ss, cfg, draw, end, counted=(), edited=False):
    """ovKeyLabs' list: each test outside its range, or flagged by its report, at its latest result up to today: a key lab however
    long ago, any other within two weeks of the latest draw. Then each lab the headline counts (counted: _headline's) that a later
    result keeps out of that: where any draw was corrected by hand (edited), or it's in another unit (which the page leaves out).
    {"outside", "outside_said", "outside_notes"}."""
    test_of = {s["name"]: units.test_of(s) for s in b.data.get("labs") or [] if isinstance(s, dict) and isinstance(s.get("name"), str)}
    ids, (keys, picks), recent = phone_labs._ids(ss), _key_labs(ss, cfg), None if draw is None else draw - 14 * DAY_MS
    test = lambda s: test_of.get(s.recorded, s.recorded)   # noqa: E731
    near = lambda t: recent is not None and t >= recent   # noqa: E731
    upto = [s._replace(points=tuple(p for p in s.points if p.t < end), texts=tuple(x for x in s.texts if x.t < end)) for s in ss]
    tests, whose = {}, {}   # tests: {test: its series}; whose: {a result: its series}
    for s, now in zip(ss, upto):
        if now.points or now.texts:
            tests.setdefault(test(s), []).append(now)
            whose.update((id(p), s) for p in (*now.points, *now.texts))
    # ovNewest, ovWords: {test: its row, over its results in every unit}, so what leads its latest day is Labs' to say
    rows = {name: phone_labs._rows([of[0]._replace(points=tuple(sorted((p for x in of for p in x.points), key=lambda p: p.t)),
                                                   texts=tuple(sorted((p for x in of for p in x.texts), key=lambda p: p.t)))], clock, b.today)[0]
            for name, of in tests.items()}
    # out: [{s, test, p, key, said, old}], with passed where only the headline has it; rated: whether any looked at had a range or a flag to go by
    out, unsure, rated = [], [], False
    for name, r in rows.items():
        x, p = phone_labs._worded(r), r.last[0] if r.last else None
        if p:
            s = whose[id(p)]
            key = s.recorded in keys or name in keys
            rated = rated or _ranged(p) and (key or near(p.t))
            # (not where flagged words known to be later stand for it)
            if p.flag and (key or near(p.t)) and not (x and x.flag and phone_labs._after([x], [p], clock)):
                # its run of one flag, over the test's results in every unit, that ends at what leads
                run, k = sorted((q for q in r.s.points if q.day <= p.day), key=lambda q: (q.day, q is p, q.t, bool(q.flag))), 1
                while k < len(run) and run[-k - 1].flag == p.flag:
                    k += 1
                flag = phone_labs.FLAG_SAID[p.flag]
                said = f"{flag} on the last {k:,} results, since {_on(b, clock, run[-k].t)}" if k > 1 else f"{flag} on {_on(b, clock, p.t)}"
                out.append({"s": s, "test": name, "p": p, "key": key, "said": said,
                            "old": p.t < (draw or 0) - 2 * DAY_MS and not any(q.t > p.t for q in r.s.texts)})
        for q in dict.fromkeys(filter(None, (x and x.flag and x, r.unsure))):
            s = whose[id(q)]
            key = s.recorded in picks or name in picks
            if not (key or near(q.t)):
                continue
            if q is r.unsure:
                unsure.append((s.name, q.other))
            # (nor words known to be earlier than a number that leads)
            if q.flag and (q is r.words or not (p and phone_labs._after([p], [q], clock))):
                out.append({"s": s, "test": name, "p": q, "key": key, "said": f"{phone_labs.FLAG_SAID[q.flag]} on {_on(b, clock, q.t)}", "old": False})
    had = {id(o["s"]) for o in out}
    out += [{"s": s, "test": test(s), "p": p, "key": s.recorded in picks or test(s) in picks, "old": False, "passed": True,
             "said": f"{phone_labs.FLAG_SAID[p.flag]} on {_on(b, clock, p.t)}"}
            for s, p in counted if id(s) not in had and (edited or len(tests.get(test(s), ())) > 1)]
    out.sort(key=lambda o: (not o["key"], -len(o["s"].points)))
    # (those the headline alone names are kept, as Labs doesn't say them)
    fit = sorted(sorted(range(len(out)), key=lambda i: ("passed" not in out[i], i))[:LISTED])
    labs = lambda os: {id(o["s"]) for o in os}   # noqa: E731  (a lab with a number and words is one)
    shown = [out[i] for i in fit]
    notes = [f"{NONE_IN_NUMBERS + '; ' if rated and not out else ''}{phone_labs._not_judged(_expected_first(unsure))}."] if unsure else []
    if more := len(labs(out) - labs(shown)):
        notes.append(f"{more:,} more in Labs.")
    if left := _left_out(b, clock, upto, test, rows, out):
        notes.append(left)
    odd = " or flagged on its report" if any(isinstance(o["p"], series.Text) or o["p"].flag == "flagged" for o in out) else ""

    def row(o):
        s, p = o["s"], o["p"]
        return {"id": ids[id(s)] + ("-words" if isinstance(p, series.Text) else ""), "key": s.key, "name": phone_labs._cut(s.name, phone_labs.NAME),
                "value": phone_labs._value(s, p, b.today), "said": o["said"] + (", not repeated since" if o["old"] else "")}
    # (whether each is so at its lab's latest: not where that has passed it over)
    of = {id(s): now for s, now in zip(ss, upto)}
    late = all(any(map(_reds, phone_labs._rows([of[id(o["s"])]], clock, b.today))) for o in out if "passed" in o)
    return {"outside": [row(o) for o in shown], "outside_notes": notes,
            "outside_said": f"Outside its reference range{odd}{' at its latest result' if late else ''} ({len(labs(out)):,})" if out else None}


def _left_out(b, clock, upto, test, rows, out):
    """ovLeftOut: how many labs the list leaves out are outside their range at their latest result, or flagged on their report."""
    had, listed = {(o["s"].recorded, o["s"].unit) for o in out}, {o["test"] for o in out}
    n = [_reds(r) for name, r in rows.items() if name not in listed and r.words and r.words.flag]
    for s in upto:
        r = rows.get(test(s))
        if not s.points or (s.recorded, s.unit) in had or r.words and r.words.flag:
            continue
        # (nor a unit's whose test has a later result in another)
        mine, last = phone_labs._rows([s], clock, b.today)[0].last[0], r.last[0]
        if mine.day == last.day and (mine is last or not phone_labs._after([last], [mine], clock)):
            n.append(2 if mine.flag in ("low", "high") else 1 if mine.flag else 0)
    k = sum(map(bool, n))
    if not k:
        return None
    its, odd = "its" if k == 1 else "their", 1 in n
    return f"{k:,} other lab{' is' if k == 1 else 's are'} outside {its} reference range{f' or flagged by {its} report' if odd else ''} " \
        f"at {its} latest result{'' if k == 1 else 's'}."


# ---------------------------------------------------------------- today's doses

def _doses(b):
    """phone_meds' today, whole; where that's too long for this answer, the ones still open, as many as fit, and how many
    rows Medications has beside them. "none_said": why there's none, where there are medications (overview.js ovToday)."""
    day = {**phone_meds._today(b), "more": 0, "more_said": None, "none_said": None}
    if day["week_said"] is None and b.meds:
        ahead = sorted((m for m in b.meds if phone_meds._current(m)), key=lambda m: phone_meds._since(b, m))
        first = ahead and f"{phone_labs._cut(ahead[0]['name'], NAME)} {'starts' if len(ahead) == 1 else 'on'} {b.dates.date(phone_meds._since(b, ahead[0]))}."
        day["none_said"] = "None listed as current." if not ahead else \
            f"None started yet: {first}" if len(ahead) == 1 else f"None started yet: {len(ahead):,} start after today, the first {first}"
    if len(records._dumps(day)) <= ROOM:
        return day
    rows, room = len(day["today"]) + len(day["any_time"]), ROOM
    for k, is_open in (("today", lambda r: not r["state"]), ("any_time", lambda r: not r["logged"])):
        fit = []
        for r in filter(is_open, day[k]):
            if (size := len(records._dumps(r)) + 1) <= room:
                room -= size
                fit.append(r)
        day[k] = fit
    more = rows - len(day["today"]) - len(day["any_time"])
    return {**day, "more": more, "more_said": f"{more:,} more on Medications"}


# ---------------------------------------------------------------- what's new, what's next, the backup

def _counted(kinds, results=0, documents=0, watch_days=0, workouts=0, readings=0):
    """newsCountsLine: records counted by kind, ["14 lab results", "2 visits"]."""
    kinds = collections.Counter(kinds)
    workouts += kinds.pop("exercise", 0)
    of = [(results, "lab result", "lab results"), *((kinds.pop(k, 0), *words) for k, words in KINDS.items())]
    of += [(sum(kinds.values()), "other record", "other records"), (documents, "attached file", "attached files"),
           (watch_days, "day of activity data", "days of activity data"), (workouts, "workout", "workouts"),
           (readings, "reading taken at home", "readings taken at home")]
    return [_n(*x) for x in of if x[0]]


def _new(db, pid, uid, b):
    """What came since the person last said they'd seen it here (whats_new's marker, PUT …/news/seen), but what they typed in
    themselves, as latest_seen has it: on a phone nobody else brings any. An import of kinds with no screen alone isn't said."""
    marker = whats_new.marker(db, uid, pid)
    if marker is None:
        return None
    ids = [r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? AND id>? AND origin!='build' AND created_by IS NOT ?",
                                    (pid, marker["import"], uid))]
    if not ids:
        return None
    rows, got = whats_new._rows(db, pid, ids), whats_new._brought(b.data, set(ids), b.today)
    newest, known, names, kinds, results, documents = None, b.data.get("imports") or {}, [], collections.Counter(), 0, 0
    for i in sorted(ids, reverse=True):
        mine = {k: n for k, n in got[i]["kinds"].items() if k not in NO_SCREEN}
        if mine or got[i]["results"] or rows[i]["documents"]:
            newest, x = newest or i, known.get(str(i)) or {}
            names.append(_text(x.get("name")) or _text(rows[i]["label"]) or _text(x.get("label")) or records.source_label(rows[i]["origin"], rows[i]["format"]))
            kinds.update(mine)
            results, documents = results + got[i]["results"], documents + rows[i]["documents"]
    if not names:
        return None
    more = len(names) - NAMED
    return {"said": "New: " + ", ".join(phone_labs._cut(n, NAME) for n in names[:NAMED]) + (f", and {more:,} more" if more > 0 else ""),
            "under": ", ".join(_counted(kinds, results, documents)), "import": newest}


def _in_days(n):
    """overview.js inDays"""
    r = lambda x: math.floor(x + .5)   # noqa: E731
    months, years = r(n / 30.4), r(n / 365.25)
    return "today" if n <= 0 else "tomorrow" if n == 1 else f"in {n} days" if n < 14 else f"in {r(n / 7)} weeks" if n < 61 else \
        f"in {months} months" if months <= 24 else f"in {years:,} year{'' if years == 1 else 's'}"


def _next(b, clock):
    """ovHeadline's lead: the soonest appointments from today on, those of one day together."""
    up = []
    for u in _list(b.data.get("upcoming")):
        at = u.get("t") if isinstance(u, dict) else None
        if isinstance(at, str) and clock.instant(at[:10] + "T12:00:00Z") is not None and (t := clock.instant(at)) is not None and clock.day(t) >= b.iso:
            up.append((t, clock.day(t), u))
    if not up:
        return None
    up.sort(key=lambda x: x[0])
    day, who = up[0][1], phone_labs._cut(_text(up[0][2].get("who")), NAME)
    titles = [phone_labs._cut(_text(u.get("title")), NAME) or "Appointment" for _, d, u in up if d == day]
    titles = list(dict.fromkeys(titles))
    titles = titles[:NAMED] + ([f"{len(titles) - NAMED:,} more"] if len(titles) > NAMED else [])
    n = (datetime.date.fromisoformat(day) - b.today).days
    return {"said": f"Next up: {_and(titles)}{f' with {who}' if who else ''}, {_no_year(b.dates.on(day))} ({_in_days(n)}).", "day": day}


def _backup(db, b):
    """How old the last backup saved is, of the whole phone, and whether to ask for one (phone_backup.status)."""
    got = phone_backup.status(db)
    if got["saved"] is None:
        return {"said": NO_BACKUP, "asks": got["ask"]}
    age, _ = phone_labs._age(got["saved"], b.today)
    return {"said": f"Last backup {age.removeprefix('last taken ')}", "asks": got["ask"]}


def _held(db, pid, b):
    """What the records hold where the Overview shows none of it, counted: "9 visits and 3 claims"; "" for nothing to count."""
    kinds = collections.Counter(str(e.get("k") or "other") for e in b.data.get("events") or []
                                if isinstance(e, dict) and not e.get("hidden") and e.get("k") != "labitem")
    draws, entries = kinds.pop("lab", 0), kinds.pop("journal", 0) + len(_list(b.data.get("journal")))
    watch, own = collections.Counter(), lambda k: len(_list(b.data.get(k)))
    for i in b.data.get("imports") or {}:
        watch.update(import_counts(pid, int(i)))
    files = db.execute("SELECT COUNT(*) FROM documents WHERE profile_id=?", (pid,)).fetchone()[0]
    more = [(draws, "lab draw", "lab draws"), (own("problems"), "problem or allergy", "problems and allergies"),
            (own("familyHistory"), "relative in the family history", "relatives in the family history"), (entries, "journal entry", "journal entries")]
    return _and([*_counted(kinds, documents=files, **watch), *(_n(*x) for x in more if x[0])])


# ---------------------------------------------------------------- the answer

def overview(db, pid, uid):
    """The Overview, as routes_phone_overview.py says it. Whether they may is the caller's to check (main.need)."""
    with records._snapshot(db):   # one state of the records, though an import is saved meanwhile
        b, clock = phone_meds._Book(db, pid, uid), series.zone(db, uid)
        ss, cfg, end = series.ready(db, pid, b.today, uid), settings.merged(db, pid, uid), _day_end(clock, b.today)
        draw, coming = _last_draw(b, clock, end), _next(b, clock)
        under, counted, touched = None, [], _touched(db, pid, b)
        fixed = None if draw is None else _corrected(touched, b, clock, draw)
        if ss:
            head, under, counted = _headline(b, clock, ss, draw, end, fixed)
        elif b.meds or coming:
            head = phone_labs.NO_LABS.removesuffix(".")
        elif held := _held(db, pid, b):
            head = f"The records here hold {held}"
        elif b.data.get("imports"):
            head = phone_labs.NO_LABS.removesuffix(".")
        else:
            head, under = EMPTY, EMPTY_UNDER
        return {"day": b.iso, "notices": [], "headline": head, "under": under,
                **_outside(b, clock, ss, cfg, draw, end, counted, bool(touched[2])), "doses": _doses(b),
                "new": _new(db, pid, uid, b), "next": coming, "backup": _backup(db, b)}
