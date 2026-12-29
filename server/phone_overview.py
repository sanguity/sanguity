"""The phone app's Overview, in phone mode only: the latest draw in one sentence, the labs outside their range, today's doses,
what a file brought, the next appointment and the backup, in one answer, so the screen holds no rule.

What another screen says too is that screen's: a lab's value, flag and range are phone_labs' (series.ready's), today's doses
are phone_meds' rows with the ids a tap sends. What only the web page's Overview has is here, each named after its
script: the latest draw (overview.js ovLastDraw), its sentence (lab-ledger.js drawFinding, ovHeadline), which labs are
listed as outside their range (ovKeyLabs, ovLeftOut), the next appointment (ovHeadline, inDays), and an import's records
counted (news.js newsCountsLine). tests/test_phone_overview.py runs the page's own code beside it.

Its rules are the page's: every result from two days before the latest draw up to today is counted, each day they're from
named; a lab whose latest result is in words isn't outside by the number before it, which is said beside the list where it's
flagged; and results with no reference range are said to have none, as nothing says whether they're in or out. Said otherwise:
which of a lab's results of one day is its latest is Labs' to say (phone_labs._leads), not the time's alone; and more than three
days are said as the first to the last of them. One dated after today, in the person's zone, is never the latest, from midnight on.

The draw's results are taken as the corrections by hand have them (_from). Whatever that makes of it, two rules hold over the
finished answer, both in _headline:

1. That nothing is outside is said only when every flagged result near the draw is counted, hidden or not, in any import
   (_against). Else the headline is Labs' own sentence, over every lab at its latest result.
2. A lab whose latest result of the draw is outside or flagged is one the list names, by the same result. Else it's Labs'
   sentence too.

So it's the plainer sentence now and then where the page says that nothing from the draw is outside; never the other way.
Nothing here says what a result means.

Kinds of record this version has no screen for (NO_SCREEN) aren't here, but where there's nothing else: what the records
hold is said then, counted.
"""
import collections
import datetime
import functools
import math
import re

from . import crossmatch, edits, phone_backup, phone_labs, phone_meds, phone_more, plainwords, records, series, settings, units, whats_new
from .watch_store import import_counts

DAY_MS = series.DAY_MS
NEAR = 2               # days before the latest draw from which results are counted with it, and either side of it that speak against "nothing is outside"
NAMED_DAYS = 3         # days the headline names one by one
LISTED = 14            # labs outside their range in one answer (ovKeyLabs)
ROOM = 120_000         # bytes of today's doses: an answer is 200 KB at most
LINES = 200            # schedule lines that can't be read, named: all are counted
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
NOTHING = "Nothing outside its reference range at its latest result"
NONE_IN_NUMBERS = "No number is outside its reference range at its latest result"
NONE_RANGED = "No latest result here has a reference range to be outside of"
BEFORE_WORDS = "; flagged before a latest result in words:"
NO_BACKUP = "Backup: none yet"
ASK_FIRST, ASK_NEW = "No backup yet. If you lose this phone, the records on it are gone.", "New records aren't in your backup yet."


def _n(k, one, many):
    return f"{k:,} {one if k == 1 else many}"


def _text(v):
    return " ".join(plainwords.line(v).split())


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


def _expected_first(xs):
    """ranges.js expectedFirst, of (a lab's name, whether its report expects other words, how many results): phone_labs.in_all's, those first."""
    return phone_labs.in_all((name, n) for name, _, n in sorted(xs, key=lambda x: not x[1]))


def _reds(r):
    """How a lab's row counts: 2 outside its range, 1 flagged by its report alone, 0 neither (or no row)."""
    return 0 if r is None or not phone_labs._flagged(r) else 2 if not r.before and any(p.flag in ("low", "high") for p in r.last) else 1


def _corrections(b, *actions):
    """[(a correction by hand of a lab draw or report that found it, the entry as imported)] of these kinds (edits.apply's list)."""
    return [(e, e["was"]) for e in _list(b.data.get("edits")) if e.get("found") and e.get("action") in actions
            and isinstance(e.get("was"), dict) and e["was"].get("k") in edits.LAB_KINDS]


def _hidden(b, clock):
    """what(a lab, a result of it): whether it was hidden by hand with the report it's from. Not where the report of a result decided
    the same still shows it, which the records' own mark (crossmatch.unlisted) doesn't say. None where it may have been: a report
    of its day was, and those that stand have fewer rows of its name and value than the lab has results of it that day. Of
    those the flagged are taken to stand, the last first, then the others, the first first, so none in range covers a flagged one."""
    days, labs = {crossmatch._day(was.get("t")) for _, was in _corrections(b, "hide")}, b.data.get("labs") or []
    if not days:
        return lambda s, p: False
    rows = functools.cache(lambda: crossmatch._rows(b.data))
    shown = lambda lab, x, imp: len(crossmatch._rows_of(rows(), {**lab, "imp": imp}, x)[0])   # noqa: E731

    def before(lab, x, field, s, p):
        """how many of the results like it that day are taken to stand before it (like it as rows are told: "<0.5" isn't 0.5, "5.0" is 5)"""
        like = lambda y: crossmatch._day(y[0]) == crossmatch._day(x[0]) and (y[1] == x[1] if field == "txt" else crossmatch._value(y) == crossmatch._value(x))   # noqa: E731
        times = [t for y in lab[field] if isinstance(y, list) and len(y) > 1 and like(y) and (t := clock.instant(y[0])) is not None]
        red = {q.t for q in (*s.points, *s.texts) if q.flag and q.said == p.said}
        return sum(t in red and t > p.t if p.flag else t in red or t < p.t for t in times)

    def what(s, p):
        if isinstance(p, series.Text):
            of = [(labs[i], x, "txt", ()) for i in s.labs for x in _list(labs[i].get("txt")) if isinstance(x, list) and len(x) > 1
                  and clock.instant(x[0]) == p.t and str(x[1]).strip() == p.said]
        else:
            of = [(labs[i], labs[i]["pts"][n], "pts", (labs[i].get("same") or {}).get(str(n)) or ()) for i, n in p.copies]
        if p.hidden:
            return not any(shown(lab, x, other["imp"]) for lab, x, _, same in of for other in same)
        asked = any(crossmatch._day(x[0]) in days for _, x, _, _ in of)
        return None if asked and all(shown(lab, x, lab.get("imp")) <= before(lab, x, field, s, p) for lab, x, field, _ in of) else False
    return what


def _from(b, clock, s, draw, end, hidden):
    """(a lab's row (phone_labs.Row) over its results from the draw alone, so what leads is Labs' to say; {the id of each of
    those: it as Labs has it}), or None: those from two days before it up to today, as the corrections by hand have them. One
    that's hidden (_hidden's), or may be, isn't there, and one whose draw was put on another day is on that day, its time not known."""
    noon = lambda day: clock.from_wall((datetime.date.fromisoformat(day).toordinal() - series._EPOCH) * DAY_MS + DAY_MS // 2)   # noqa: E731
    put = [[(p if p.moved is None else p._replace(t=noon(p.moved), day=p.moved), p) for p in ps] for ps in (s.points, s.texts)]
    points, texts = near = [sorted((x for x in ps if draw - NEAR * DAY_MS <= x[0].t < end and hidden(s, x[1]) is False), key=lambda x: x[0].t)
                            for ps in put]
    if points or texts:
        s = s._replace(points=tuple(q for q, _ in points), texts=tuple(q for q, _ in texts))
        return phone_labs._rows([s], clock, b.today)[0], {id(q): p for ps in near for q, p in ps}


def _against(b, clock, ss, draw, counted):
    """Whether any flagged result stands near the latest draw but those the finding counts (counted: their ids). Near is dated,
    or with its draw put on a day, from two days before the draw up to today, two days after it, or two days either side
    of a report that a draw of its day lists, or of when anything a correction by hand put there was taken. All that the
    list and Labs show are these labs' results. So nothing they show as flagged from then on, nor any flagged result of
    the draw's own, is left out, whichever import, copy or day it's told by."""
    nth = lambda day: datetime.date.fromisoformat(day).toordinal()   # noqa: E731
    on, moves = lambda t: None if (t := clock.instant(t)) is None else nth(clock.day(t)), []   # moves: [(the day put on, the day it was taken)]
    for e, was in _corrections(b, "date", "merge"):
        value, other = (x if isinstance(x, dict) else {} for x in (e.get("value"), e.get("other")))
        known = value.get("other") if isinstance(value.get("other"), dict) else {}
        to, came = (value, [was]) if e["action"] == "date" else (was, [other, known])
        moves += [(on(to.get("t")), day) for x in came if (day := on(x.get("t"))) is not None]
    first = nth(clock.day(draw))
    listed = [i for e in b.events.values() if e.get("k") == "lab" and on(e.get("t")) == first
              for i in _list(((b.data.get("details") or {}).get(str(e["id"])) or {}).get("ids")) if isinstance(i, int)]
    days = {first, *(day for i in listed if (day := on(b.events.get(i, {}).get("t"))) is not None)}
    while more := {day for to, day in moves if to in days} - days:   # (one put on a day that was itself put there)
        days |= more
    near = lambda day: first <= day <= b.today.toordinal() or any(abs(day - d) <= NEAR for d in days)   # noqa: E731
    return any(p.flag and id(p) not in counted and (near(nth(p.day)) or p.moved and near(nth(p.moved))) for s in ss for p in (*s.points, *s.texts))


def _counted_by(r):
    """The flagged result a lab's row counts by, or None."""
    red = lambda p: min(phone_labs._red(p), 1) if isinstance(p, series.Text) else phone_labs._red(p)   # noqa: E731  (words count as 1, High or not)
    return next((p for p in (*([] if r.before else r.last), r.words) if p and _reds(r) and red(p) == _reds(r)), None)


def _finding(b, clock, rows, draw, against, before, named):
    """drawFinding: how many of the results counted with the latest draw are outside their range, or that none is; rows: _from's.
    against: whether anything speaks against "nothing is outside", which isn't said then. before: [(a series, its flagged number and the others
    at its time)] of the labs whose words are among them and that number, before those, isn't; named: the labs the list says have words
    nobody judged, not said again where it has all of these. None where that leaves nothing to say of the draw, or it has no result in numbers and none
    flagged."""
    numbers, texts = [p for r in rows for p in r.s.points], [p for r in rows for p in r.s.texts]
    unsure = _expected_first([(r.s.name, any(p.other for p in r.s.texts), n) for r in rows if (n := sum(p.unknown for p in r.s.texts))])
    n, out = len(numbers), sum(p.flag in ("low", "high") for p in numbers)
    odd = sum(p.flag == "flagged" for p in numbers) + sum(any(p.flag for p in r.s.texts) for r in rows)   # (words once a lab)
    bare, words = sum(not _ranged(p) for p in numbers), " in numbers" if texts else ""
    on = {clock.day(t): t for t in (draw, *(p.t for p in (*numbers, *texts)))}
    days = [_no_year(_on(b, clock, on[day])) for day in sorted(on)]
    whence = _and(days) if len(days) <= NAMED_DAYS else f"{days[0]} to {days[-1]}"
    flagged = f"{'is' if odd == 1 else 'are'} flagged on {'its' if odd == 1 else 'their'} report"
    unranged = phone_labs._bare_said(bare, n, (" result" if n == 1 else " results") + words) + phone_labs._unplaced_said(sum(map(phone_labs._unplaced, numbers)))
    more = (f"; {odd:,} {flagged}" if odd else "") + unranged
    if out:
        said = f"{'The one result' if n == 1 else f'{out:,} of {n:,} results'}{words} from {whence} {'is' if out == 1 else 'are'} outside {'its' if out == 1 else 'their'} reference range"
    elif odd and (against or not numbers):
        said, more = f"{_n(odd, 'result', 'results')} from {whence} {flagged}", unranged
    elif against or not numbers:
        return None
    elif bare == n and not odd:
        said, more = f"{_n(n, 'result', 'results')}{words} from {whence}, none with a reference range", ""
    else:
        said = f"{'No number' if unsure else 'Nothing'} from {whence} is outside its reference range"
    return said + more + phone_labs._flagged_before_said(before, b.dates.on) + ("" if set(unsure) <= set(named) else phone_labs._some_in_words(unsure))


def _headline(b, clock, ss, draw, rows, counted, named, before, unsure):
    """(the headline, the line under it): the latest draw's finding, where the module's two rules let it be said; else Labs' own
    sentence over every lab, and whether any of that is the draw's. rows: [_from's]; counted: [(a lab whose latest result of
    the draw is outside or flagged, that result)]; named: the ids of the results the list has; before: what _outside says
    of those flagged before their latest result; unsure: the labs with results it says are in words (in_all)."""
    drawn = {id(p) for _, as_labs in rows for p in as_labs.values()}
    rows = [r for r, _ in rows]
    under = draw is not None and f"Latest results {_on(b, clock, draw)}" or None
    if rows and all(id(p) in named for _, p in counted):
        passed = [(s, last) for s, last, words in before if id(words) in drawn and not any(id(p) in drawn for p in last)]
        if said := _finding(b, clock, rows, draw, _against(b, clock, ss, draw, drawn), passed, unsure):
            return said, under
    if under and not rows and not any(abs(p.t - draw) <= NEAR * DAY_MS for s in ss for p in (*s.points, *s.texts)):
        under += ", with no results here"
    elif rows and not any(r.last for r in rows):
        # (what Labs' sentence speaks of: the words that lead, those beside a flagged number, those nobody judged)
        worded = {id(x) for r in rows for x in r.s.texts}
        if not any(x and id(x) in worded for r in phone_labs._rows(ss, clock, b.today) for x in (phone_labs._worded(r), r.unsure)):
            under += ", all in words"
    said = phone_labs.labs_said(ss, clock, b.today, b.dates.on, named=unsure) or phone_labs.NO_LABS
    return (said if ". " in said else said.removesuffix(".")), under   # (a title, but for one of several sentences)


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


def _whence(b, clock, hidden):
    """what(a lab, a result of it in the list, whether it's the last of a run): what a correction by hand did to the draw it's from,
    in words that follow its day, or "", as Labs, and so the list, has it on its own day still."""
    days = {k: {clock.day(t) for _, was in _corrections(b, "hide") if was["k"] == k and (t := clock.instant(was.get("t"))) is not None} for k in edits.LAB_KINDS}
    whole = days["lab"] - days["labitem"]   # (where one report of that day was hidden by itself it can't be told which it's by)
    return lambda s, p, run=False: f", {'the last ' if run else ''}from lab results you hid" if p.day in whole and hidden(s, p) else \
        f", {"the last one's" if run else 'its'} results now on {b.dates.on(p.moved)}" if p.moved else ""


def _outside(b, clock, ss, cfg, draw, end, counted, hidden):
    """ovKeyLabs' list: each test outside its range, or flagged by its report, at its latest result up to today: a key lab however
    long ago, any other within two weeks of the latest draw. Then each lab the headline would count (counted: [(a lab, by which
    result)]) that has none there: one passed over by a result that was hidden or put elsewhere, or by one in another unit
    (which the page leaves out). ({"outside", "outside_said", "outside_notes"}, the ids of the results it names, [(the series of a
    flagged number, it and the others at its time, the test's latest result, words after them)],
    the names of the labs outside_notes says are in words)."""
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
    rows = {name: phone_labs._rows([phone_labs._as_one(of)], clock, b.today)[0] for name, of in tests.items()}
    before = [(name, whose[id(r.last[0])], r.last, r.words) for name, r in rows.items() if r.before and r.last[0].flag]
    whence = _whence(b, clock, hidden)
    critical = lambda p, run=False: f", {'the latest ' if run else ''}{phone_labs.CRITICAL}" if getattr(p, "critical", False) else ""   # noqa: E731
    # out: [{s, test, p, key, said, old}], with passed where only the headline has it; looked: the latest results looked at that are numbers
    out, unsure, looked = [], [], []
    for name, r in rows.items():
        x, p = phone_labs._worded(r), r.last[0] if r.last else None
        if p and not r.before:   # (else words stand for it)
            s = whose[id(p)]
            key = s.recorded in keys or name in keys
            if key or near(p.t):
                looked.append(p)
            if p.flag and (key or near(p.t)):
                # its run of one flag, over the test's results in every unit, that ends at what leads
                run, k = sorted((q for q in r.s.points if q.day <= p.day), key=lambda q: (q.day, q is p, q.t, bool(q.flag))), 1
                while k < len(run) and run[-k - 1].flag == p.flag:
                    k += 1
                flag = phone_labs.FLAG_SAID[p.flag]
                said = (f"{flag} on the last {k:,} results, since {_on(b, clock, run[-k].t)}" if k > 1 else f"{flag} on {_on(b, clock, p.t)}") + critical(p, k > 1) + whence(s, p, k > 1)
                out.append({"s": s, "test": name, "p": p, "key": key, "said": said,
                            "old": p.t < (draw or 0) - 2 * DAY_MS and not any(q.t > p.t for q in r.s.texts)})
        for q in dict.fromkeys(filter(None, (x and x.flag and x, r.unsure))):
            s = whose[id(q)]
            key = s.recorded in picks or name in picks
            if not (key or near(q.t)):
                continue
            if q is r.unsure:
                unsure.append((s.name, q.other, r.untold))
            # (nor words known to be earlier than a number that leads)
            if q.flag and (q is r.words or not (p and phone_labs._after([p], [q], clock))):
                out.append({"s": s, "test": name, "p": q, "key": key, "said": f"{phone_labs.FLAG_SAID[q.flag]} on {_on(b, clock, q.t)}{whence(s, q)}", "old": False})
    had = {(id(o["s"]), type(o["p"])) for o in out}   # (a lab has one row of each kind)
    out += [{"s": s, "test": test(s), "p": p, "key": s.recorded in picks or test(s) in picks, "old": False, "passed": True,
             "said": f"{phone_labs.FLAG_SAID[p.flag]} on {_on(b, clock, p.t)}{critical(p)}{whence(s, p)}"}
            for s, p in counted if (id(s), type(p)) not in had]
    out.sort(key=lambda o: (not o["key"], -len(o["s"].points)))
    # (those the headline alone names are kept, as Labs doesn't say them)
    fit = sorted(sorted(range(len(out)), key=lambda i: ("passed" not in out[i], i))[:LISTED])
    labs = lambda os: {id(o["s"]) for o in os}   # noqa: E731  (a lab with a number and words is one)
    shown = [out[i] for i in fit]
    beside = [(s, last) for name, s, last, words in before if s.recorded in picks or name in picks or near(words.t)]
    bare = sum(not _ranged(p) for p in looked)
    unranged = phone_labs._bare_said(bare, len(looked)) + phone_labs._unplaced_said(sum(map(phone_labs._unplaced, looked)))
    worded = _expected_first(unsure)
    # (#2033) a key lab whose results are all dated ahead has no latest one, so it's named; where every lab is, the headline says that
    ahead = [next((s.name for s in of if s.recorded == n), of[0].name) for n in keys if tests
             and (of := [s for s in ss if n in (s.recorded, test(s))]) and any(s.points for s in of) and not any(test(s) in tests for s in of)]
    notes = []
    if not tests and any(s.points or s.texts for s in ss):   # (all ahead: an empty list would say nothing is outside)
        notes.append("Every lab result is dated ahead of today.")
    elif not out and (unranged or beside or ahead):   # (else there's nothing to add to an empty list)
        notes.append((NONE_RANGED if looked and bare == len(looked) else f"{NONE_IN_NUMBERS if unsure else NOTHING}{unranged}")
                     + (BEFORE_WORDS if beside else "."))
    if ahead:
        notes.append(f"{_and([phone_labs._cut(n, phone_labs.NAME) for n in ahead])} {'has' if len(set(ahead)) == 1 else 'have'} only results dated ahead of today.")
    notes += [phone_labs._flagged_before_said([x], b.dates.on).removeprefix("; ") + "." for x in beside]
    if worded:
        notes.append(phone_labs.not_compared(worded))
    if out and unranged:
        notes.append(unranged.removeprefix("; ") + ".")
    left, others, flagged = _left_out(b, clock, upto, test, rows, out, len(before) - len(beside))
    # the heading's number is Labs' own; what of it neither the list nor a sentence here has is counted as Labs'
    every = len(phone_labs.outside(phone_labs._rows(ss, clock, b.today), phone_labs._flagged_before(ss, clock, b.today)))
    if more := len(labs(out) - labs(shown)) + max(0, every - len(labs(out)) - others - len(beside)):
        notes.append(f"{more:,} more in Labs.")
    if left:
        notes.append(left)
    odd = " or flagged" if flagged or any(isinstance(o["p"], series.Text) or o["p"].flag == "flagged" for o in out) else ""

    def row(o):
        s, p = o["s"], o["p"]
        return {"id": ids[id(s)] + ("-words" if isinstance(p, series.Text) else ""), "key": s.key, "name": phone_labs._cut(s.name, phone_labs.NAME),
                "value": phone_labs._value(s, p, b.today), "said": o["said"] + (", not repeated since" if o["old"] else "")}
    return {"outside": [row(o) for o in shown], "outside_notes": notes,
            "outside_said": f"Outside range{odd} ({max(every, len(labs(out))):,})" if out else None}, {id(o["p"]) for o in out}, [x[1:] for x in before], worded


def _left_out(b, clock, upto, test, rows, out, before):
    """(ovLeftOut: how many labs the list leaves out are outside their range at their latest result, or flagged on their report, in a
    sentence, or None; how many that names; whether one of them is only flagged). before: how many were flagged before a latest
    result in words."""
    had, listed = {(o["s"].recorded, o["s"].unit) for o in out}, {o["test"] for o in out}
    n = [_reds(r) for name, r in rows.items() if name not in listed and r.words and r.words.flag]
    for s in upto:
        r = rows.get(test(s))
        if not s.points or (s.recorded, s.unit) in had or r.before or r.words and r.words.flag:
            continue
        # (nor a unit's whose test has a later result in another)
        mine, last = phone_labs._rows([s], clock, b.today)[0].last[0], r.last[0]
        if mine.day == last.day and (mine is last or not phone_labs._after([last], [mine], clock)):
            n.append(2 if mine.flag in ("low", "high") else 1 if mine.flag else 0)
    k, said = sum(map(bool, n)), []
    if k:
        its, odd = "its" if k == 1 else "their", 1 in n
        said.append(f"{k:,} other lab{' is' if k == 1 else 's are'} outside {its} reference range{f' or flagged by {its} report' if odd else ''} "
                    f"at {its} latest result{'' if k == 1 else 's'}")
    if before:
        said.append(f"{before:,} other lab{' was' if before == 1 else 's were'} flagged before a latest result in words")
    return "; ".join(said) + "." if said else None, k + before, 1 in n


# ---------------------------------------------------------------- today's doses

def _doses(b, lost):
    """phone_meds' today, whole; where that's too long for this answer, the ones still open (never one with no dose today), as
    many as fit, and how many rows Medications has beside them. "none_said": why there's none, where there are medications (overview.js ovToday).
    "damaged": Medications' own, of the schedule lines that can't be read (lost: phone_meds.damaged's); there may be doses in
    those, so with any nothing says that there's none."""
    said = phone_meds._damaged_said(lost)
    day = {**phone_meds._today(b), "more": 0, "more_said": None, "none_said": None, "damaged": said and {**said, "lines": said["lines"][:LINES]}}
    if day["week_said"] is None and b.meds and not lost:
        ahead = sorted((m for m in b.meds if phone_meds._current(b, m)), key=lambda m: phone_meds._since(b, m))
        first = ahead and f"{phone_labs._cut(ahead[0]['called'], NAME)} {'starts' if len(ahead) == 1 else 'on'} {b.dates.date(phone_meds._since(b, ahead[0]))}."
        day["none_said"] = "None listed as current." if not ahead else \
            f"None started yet: {first}" if len(ahead) == 1 else f"None started yet: {len(ahead):,} start after today, the first {first}"
    if len(records._dumps(day)) <= ROOM:
        return day
    rows, room = len(day["today"]) + len(day["any_time"]), ROOM
    for k, is_open in (("today", lambda r: not r["state"]), ("any_time", lambda r: r["do_said"] and not r["logged"])):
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


def _attached(db, pid, b, shown, imports=None):
    """How many files the profile (imports: those they brought) has beside its records: one that's the own file of a record that's counted (shown: whether an
    event is) is that record, a letter, not another thing."""
    listed = (records.document_list(db, pid) or (None, {}))[1]
    mine = {e.get("id") for e in b.data.get("events") or [] if isinstance(e, dict) and not e.get("hidden") and shown(e)}
    return sum(1 for doc, imp in db.execute("SELECT id, import_id FROM documents WHERE profile_id=?", (pid,))
               if (imports is None or imp in imports) and mine.isdisjoint((listed.get(doc) or {}).get("events") or ()))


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
    newest, known, names, kinds, results = None, b.data.get("imports") or {}, [], collections.Counter(), 0
    for i in sorted(ids, reverse=True):
        mine = {k: n for k, n in got[i]["kinds"].items() if k not in NO_SCREEN}
        if mine or got[i]["results"] or rows[i]["documents"]:
            newest, x = newest or i, known.get(str(i)) or {}
            names.append(_text(x.get("name")) or _text(rows[i]["label"]) or _text(x.get("label")) or records.source_label(rows[i]["origin"], rows[i]["format"]))
            kinds.update(mine)
            results += got[i]["results"]
    if not names:
        return None
    documents = _attached(db, pid, b, lambda e: e.get("imp") in got and e.get("k") not in (*NO_SCREEN, *whats_new.NOT_COUNTED), set(ids))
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
    """ovHeadline's lead: the soonest appointments from today on, those of one day together. record: None, as the Timeline has no
    page for one: an import keeps them in a list beside its records, without an id."""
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
    return {"said": f"Next up: {_and(titles)}{f' with {who}' if who else ''}, {_no_year(b.dates.on(day))} ({_in_days(n)}).", "day": day, "record": None}


def _backup(db, b):
    """How old the last backup saved is, of the whole phone, and whether to ask for one (phone_backup.status)."""
    got = phone_backup.status(db)
    if got["saved"] is None:
        return {"said": ASK_FIRST if got["ask"] else NO_BACKUP, "asks": got["ask"]}
    age, _ = phone_labs._age(got["saved"], b.today)
    last = f"Last backup {age.removeprefix('last taken ')}"
    return {"said": f"{ASK_NEW} {last}." if got["ask"] else last, "asks": got["ask"]}


def _held(db, pid, b):
    """What the records hold where the Overview shows none of it, counted: "9 visits and 3 claims"; "" for nothing to count."""
    kinds = collections.Counter(str(e.get("k") or "other") for e in b.data.get("events") or []
                                if isinstance(e, dict) and not e.get("hidden") and e.get("k") != "labitem")
    draws, entries = kinds.pop("lab", 0), kinds.pop("journal", 0) + len(_list(b.data.get("journal")))
    watch, own = collections.Counter(), lambda k: len(_list(b.data.get(k)))
    for i in b.data.get("imports") or {}:
        watch.update(import_counts(pid, int(i)))
    files = _attached(db, pid, b, lambda e: e.get("k") not in whats_new.NOT_COUNTED)
    more = [(draws, "set of lab results", "sets of lab results"), *((n, *phone_more.WORDS[k]) for k, n in phone_more.problem_counts(b.data).items()),
            (own("familyHistory"), "relative in the family history", "relatives in the family history"), (entries, "journal entry", "journal entries")]
    return _and([*_counted(kinds, documents=files, **watch), *(_n(*x) for x in more if x[0])])


# ---------------------------------------------------------------- the answer

def overview(db, pid, uid):
    """The Overview, as routes_phone_overview.py says it. Whether they may is the caller's to check (main.need)."""
    with records._snapshot(db):   # one state of the records, though an import is saved meanwhile
        b, clock = phone_meds._Book(db, pid, uid), series.zone(db, uid)
        ss, cfg, end = series.ready(db, pid, b.today, uid), settings.merged(db, pid, uid), _day_end(clock, b.today)
        draw, coming = _last_draw(b, clock, end), _next(b, clock)
        under, empty, hidden, lost = None, False, _hidden(b, clock), phone_meds.damaged(db, pid, b)
        of = [] if draw is None else [(s, *x) for s in ss if (x := _from(b, clock, s, draw, end, hidden))]
        counted = [(s, as_labs[id(p)]) for s, r, as_labs in of if (p := _counted_by(r))]
        listed, named, before, unsure = _outside(b, clock, ss, cfg, draw, end, counted, hidden)
        if ss:
            head, under = _headline(b, clock, ss, draw, [x[1:] for x in of], counted, named, before, unsure)
        elif b.meds or coming:
            head = phone_labs.NO_LABS
        elif held := _held(db, pid, b):
            head = f"{held} so far"
        elif b.data.get("imports") or lost:
            head = phone_labs.NO_LABS
        else:
            head, under, empty = EMPTY, EMPTY_UNDER, True
        out = {"day": b.iso, "notices": [], "headline": head, "under": under, "empty": empty,
               **listed, "allergies": None, "doses": _doses(b, lost),
               "new": _new(db, pid, uid, b), "next": coming, "backup": _backup(db, b)}
    return {**out, "allergies": phone_more.allergies_said(db, pid, uid), "notices": phone_more.notices(db, uid)}   # (in no transaction: it may note the zone)
